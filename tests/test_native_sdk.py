"""Exercise the public embedded SDK and the shared Python/Node file format."""

from array import array
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import asdict, FrozenInstanceError
import os
import pickle
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

if os.environ.get("VDB_LIBRARY"):
    from vector_db import DatabaseInfo, DocumentCollection, SearchHit, VectorDB, VectorDBError


@unittest.skipUnless(os.environ.get("VDB_LIBRARY"), "requires the shared SDK build")
class NativeSDKTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="vector-db-sdk-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "embeddings-é-日本.vdb"
        self.db = VectorDB(self.path)
        self.db.create(dimensions=2)

    @unittest.skipUnless(sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 11),
                         "None is reference counted on CPython 3.11")
    def test_native_add_owns_none(self):
        if self.db._native is None:
            self.skipTest("requires the CPython extension")
        vector = array("f", [1, 2])
        self.db.add(1, vector)
        before = sys.getrefcount(None)
        for record_id in range(2, 66):
            self.db.add(record_id, vector)
        # Allow incidental interpreter activity, but catch losing one reference per call.
        self.assertGreater(sys.getrefcount(None), before - 32)

    def test_batch_float32_views(self):
        source = array("f", [0, 1, 2, 3, 4, 5])
        view = memoryview(source)
        self.db.add_batch([1, 2, 3], [view[1:3], view[3:5].toreadonly(), view[1:5:2]])
        before = self.path.read_bytes()
        source[2] = float("nan")
        with self.assertRaises((ValueError, VectorDBError)):
            self.db.add_batch([4, 5], [view[3:5], view[1:3]])
        self.assertEqual(self.path.read_bytes(), before)
        with self.db.read_session() as reader:
            for key, coords in enumerate(([1, 2], [3, 4], [1, 3]), 1):
                self.assertEqual(reader.search(coords, k=1), [SearchHit(key, 0)])

    def test_batch_views_match_matrix_writes_and_reject_malformed_rows(self) -> None:
        values = array("f", [i / 7 for i in range(1024)])
        view = memoryview(values)
        rows = [view[i:i+2].toreadonly() for i in range(0, len(view), 2)]
        self.db.add_batch(range(512), rows, tags=range(512))
        other = self.path.with_suffix(".matrix")
        with VectorDB.open(other, dimensions=2) as db:
            db.add_batch(range(512), view.cast("B").cast("f", (512, 2)), tags=range(512))
        saved = self.path.read_bytes()
        self.assertEqual(saved, other.read_bytes())
        self.assertEqual(self.db.search_batch(tuple(rows[:2]), k=1),
                         [[SearchHit(0, 0)], [SearchHit(1, 0)]])
        for invalid in ([rows[0], view[:1]], [view[:3], view[:1]], [view[:0], view[:0]],
                        [rows[0], memoryview(array("f", [1, float("nan")]))]):
            with self.assertRaises((ValueError, VectorDBError)):
                self.db.add_batch([512, 513], invalid)
            self.assertEqual(saved, self.path.read_bytes())
        # A row with another format must be converted by value.
        self.db.add_batch([512, 513], (rows[0], memoryview(array("i", [9, 20]))))
        self.assertEqual(self.db.search([9, 20], k=1), [SearchHit(513, 0)])

    def test_batch_integer_bounds_and_iterators(self):
        for ids, tags in [([-1], [0]), ([2**64], [0]), ([0], [-1]), ([0], [2**32])]:
            with self.assertRaises(ValueError):
                self.db.add_batch(ids, [[1, 2]], tags=tags)
        self.db.add_batch(iter([0, 2**64 - 1]), iter([[1, 2], [3, 4]]), tags=iter([0, 2**32 - 1]))
        with self.db.read_session() as reader:
            self.assertEqual(reader.search([3, 4], k=1, tag=2**32 - 1)[0].id, 2**64 - 1)

    def test_contiguous_matrix_batch(self):
        matrix = memoryview(array("f", [1, 2, 3, 4])).cast("B").cast("f", (2, 2))
        self.db.add_batch([1, 2], matrix, tags=[7, 8])
        self.db.add_batch([3, 4], matrix.toreadonly(), tags=[9, 10])
        with self.assertRaises(ValueError):
            self.db.add_batch([5], matrix)
        with self.db.read_session() as reader:
            self.assertEqual(reader.search([3, 4], k=1, tag=10), [SearchHit(4, 0)])
            self.assertEqual(reader.info.records, 4)

    def test_interleaved_writers_replay_tail_and_reject_changed_prefix(self):
        peer = VectorDB(self.path)
        self.addCleanup(peer.close_writer)
        self.db.add(0, [1, 2])
        peer.add(5, [3, 4])
        with self.assertRaises(VectorDBError):
            self.db.add(5, [0, 0])
        self.db.add(6, [4, 5])
        with self.assertRaises(VectorDBError):
            peer.add(6, [1, 2])
        peer.add(7, [0, 1])
        log = self.path.read_bytes()
        self.path.write_bytes(log[:17] + bytes([log[17] ^ 1]) + log[18:])
        with self.assertRaises(VectorDBError):
            self.db.add(8, [1, 2])
        self.path.write_bytes(log)
        self.db.add(8, [1, 2])
        with self.db.read_session() as reader:
            self.assertEqual(reader.info.records, 5)

    def test_reordered_odd_and_even_layout_growth(self):
        self.db.add_batch(range(64), [[i, i] for i in range(64)])
        for count in range(64, 68):
            with self.db.read_session(ef=64, reorder_graph=True) as reader:
                self.db.add(count, [count, count])
                self.assertEqual(reader.refresh().records, count + 1)
                self.assertEqual(reader.search([count, count], k=1), [SearchHit(count, 0)])
                with self.db.read_session(ef=64, reorder_graph=True) as reopened:
                    self.assertEqual(reopened.search([30, 31]), reader.search([30, 31]))

    def test_refresh_across_deferred_graph_limit(self):
        # One reader advances through the deferred sidecar limit. Its peer
        # must keep the original graph until it explicitly refreshes.
        base = 64
        self.db.add_batch(range(base), [[i, i % 11] for i in range(base)])
        with self.db.read_session(ef=96, reorder_graph=True) as peer, \
                self.db.read_session(ef=394, reorder_graph=True) as reader:
            original = peer.search([63, 8])
            start = base
            for added in (2047, 2048, 2049):
                stop = base + added
                ids = range(start, stop)
                self.db.add_batch(ids, [[i, i % 11] for i in ids])
                key = stop - 1
                point = [key, key % 11]
                self.assertEqual(reader.info.records, start)
                self.assertLess(reader.search(point, k=1)[0].id, start)
                self.assertEqual(reader.refresh().records, stop)
                self.assertEqual(reader.search(point, k=1), [SearchHit(key, 0)])
                self.assertEqual(peer.info.records, base)
                self.assertEqual(peer.search([63, 8]), original)
                start = stop
            self.assertEqual(peer.refresh().records, stop)
            self.assertEqual(peer.search(point, k=1), [SearchHit(key, 0)])
        self.db.close_writer()
        with VectorDB.open(self.path) as reopened:
            self.assertEqual(reopened.info.records, stop)
            self.assertEqual(reopened.search(point, k=1), [SearchHit(key, 0)])
            with self.assertRaises(VectorDBError):
                reopened.add(key, point)
            self.assertEqual(reopened.info.records, stop)

    def test_batch_validation_recovery_and_refresh(self):
        vector = [1, 2]
        high = 2**64 - 1
        self.db.add_batch([0, high], [vector, [4, 5]], tags=[2, 9])
        original = self.path.read_bytes()
        for ids, values in [([7, 7], [vector]*2), ([7, 0], [vector]*2),
                            ([7, high], [vector]*2), ([7, 8], [vector, [1, float("nan")]])]:
            with self.assertRaises(VectorDBError):
                self.db.add_batch(ids, values)
            self.assertEqual(self.path.read_bytes(), original)
        for ids, values in [([], []), ([8], []), ([8, 9], [vector, [1]])]:
            with self.assertRaises(ValueError):
                self.db.add_batch(ids, values)
        for ef, reorder in [(0, False), (32, False), (32, True)]:
            key = 7 + ef + int(reorder) * 1000
            with self.db.read_session(ef=ef, reorder_graph=reorder) as r:
                old = r.info
                self.assertEqual(r.refresh(), old)
                self.assertEqual(r.search([4, 5], k=1, tag=9)[0].id, high)
                with self.path.open("ab") as log:
                    log.write(b"partial")
                self.db.add_batch(range(key, key+20), ([i, i] for i in range(20)))
                intact = self.path.read_bytes()
                self.path.write_bytes(intact[:-1] + bytes([intact[-1] ^ 1]))
                with self.assertRaises(VectorDBError):
                    r.refresh()
                self.assertEqual(r.info, old)
                self.assertEqual(r.search(vector, k=1)[0].id, 0)
                self.path.write_bytes(intact)
                self.assertEqual(r.refresh().records, old.records + 20)
                self.assertEqual(r.refresh().records, old.records + 20)

    def test_batch_writers_coordinate_across_file_aliases(self):
        alias = self.path.with_name("alias.vdb")
        os.link(self.path, alias)
        def write(i):
            writer = VectorDB(alias if i % 2 else self.path)
            writer.add_batch(range(i*20, i*20+20), [[i, 0]]*20)
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(write, range(24)))
        with self.db.read_session() as r:
            self.assertEqual({h.id for h in r.search([0, 0], k=480)}, set(range(480)))

    @unittest.skipIf(os.name == "nt", "requires POSIX record locks")
    def test_blocked_file_does_not_block_unrelated_writer(self):
        other = VectorDB(self.path.with_name("independent.vdb"))
        other.create(dimensions=2)
        # A different process must own this lock. POSIX locks in this
        # process would be released when the writer closes its descriptor.
        child = """
import fcntl, sys
with open(sys.argv[1], 'rb+') as f:
    fcntl.lockf(f, fcntl.LOCK_EX)
    print('locked', flush=True)
    sys.stdin.read(1)
"""
        with subprocess.Popen([sys.executable, "-c", child, self.path],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            with ThreadPoolExecutor(max_workers=2) as pool:
                try:
                    self.assertEqual(proc.stdout.readline().strip(), b"locked")
                    blocked = pool.submit(self.db.add, 1, [1, 2])
                    with self.assertRaises(TimeoutError):
                        blocked.result(timeout=0.2)
                    pool.submit(other.add, 1, [3, 4]).result(timeout=5)
                    def independent_documents():
                        with DocumentCollection.open(self.path.with_suffix(".vdbcol")) as docs:
                            docs.upsert(7, "Independent document")
                            return docs.search("Independent")[0].id
                    self.assertEqual(pool.submit(independent_documents).result(timeout=5), 7)
                    self.assertFalse(blocked.done())
                finally:
                    proc.stdin.close()
                blocked.result(timeout=5)

    def test_exclusive_create_failure_must_not_impersonate_a_race(self):
        from unittest.mock import patch

        for collection in [False, True]:
            cls = DocumentCollection if collection else VectorDB
            path = self.path.with_name("late-commit")
            kwargs = {} if collection else {"dimensions": 2}
            def late_failure(*args, **options):
                path.touch()
                raise VectorDBError(3, "directory sync failed")
            with patch.object(cls, "create", side_effect=late_failure):
                with self.assertRaisesRegex(VectorDBError, "directory sync failed"):
                    cls.open(path, **kwargs)
            path.unlink()
        with self.assertRaises(VectorDBError) as collision:
            self.db.create(dimensions=2)
        self.assertEqual(collision.exception.status, 9)

    def test_session_survives_visited_marker_wrap(self):
        self.db.add_batch(range(400), [[i, 0] for i in range(400)])
        with self.db.read_session(ef=34, reorder_graph=True) as reader:
            # 255 distinct generations followed by two complete resets.
            queries = [[(i * 31) % 400, 0] for i in range(255)]
            first = reader.search_batch(queries, k=10)
            for _ in range(2):
                self.assertEqual(reader.search_batch(queries, k=10), first)

    def test_rare_tag_fallback_uses_pinned_snapshot(self):
        self.db.add_batch(range(128), [[i, 0] for i in range(128)],
                          tags=[int(i >= 124) for i in range(128)])
        for reorder in (False, True):
            with self.db.read_session(ef=34, reorder_graph=reorder, filter_fallback=True) as r:
                hits = r.search([0, 0], tag=1, k=3)
                self.assertEqual([h.id for h in hits], [124, 125, 126])
                self.assertEqual(r.search_batch([[0, 0]] * 2, tag=1, k=3), [hits, hits])
                self.assertEqual(r.search([0, 0], tag=4), [])
                self.assertEqual(len(r.search([0, 0], tag=1, k=9)), 4)
        with self.db.read_session(ef=96, filter_fallback=True) as r:
            self.db.add(128, [0, 0], tag=1)
            self.assertEqual(r.search([0, 0], tag=1)[0].id, 124)
            r.refresh()
            self.assertEqual(r.search([0, 0], tag=1)[0].id, 128)

    def test_writer_revalidates_changes_and_recovers_short_tail(self):
        maximum = 2**64 - 1
        self.db.add(0, [1, 2])
        other = VectorDB(self.path)
        other.add(maximum, [3, 4])
        for key in (maximum, 0):
            with self.assertRaises(VectorDBError):
                self.db.add(key, [0, 0])
        with self.path.open("ab") as log:
            log.write(b"short")
        self.db.add(7, [5, 6])
        with other.read_session() as reader:
            self.assertEqual(reader.info.records, 3)
        replacement = VectorDB(self.path.with_name("replacement.vdb"))
        replacement.create(dimensions=2)
        for key in (8, 9, 10):
            replacement.add(key, [1, 1])
        replacement.path.replace(self.path)
        with self.assertRaises(VectorDBError):
            self.db.add(8, [0, 0])
        self.db.add(0, [0, 0])
        damaged = bytearray(self.path.read_bytes())
        damaged[-1] ^= 1
        self.path.write_bytes(damaged)
        with self.assertRaises(VectorDBError):
            self.db.add(12, [1, 1])
        self.assertEqual(self.path.read_bytes(), damaged)

    def test_incremental_graph_matches_clean_build(self):
        cache = Path(str(self.path) + ".hnsw")
        for key in range(150):
            self.db.add(key, [key % 17, key // 17])
            if key in (0, 33, 88):
                with self.db.read_session(ef=32) as reader:
                    self.assertEqual(reader.info.records, key + 1)
        self.db.close_writer()
        self.db.close_writer()
        with self.assertRaises(VectorDBError):
            self.db.add(89, [0, 0])
        with self.db.read_session(ef=32, reorder_graph=True) as reader:
            hits = reader.search([3, 4], k=10)
        extended = cache.read_bytes()
        cache.unlink()
        with self.db.read_session(ef=32) as reader:
            self.assertEqual(reader.search([3, 4], k=10), hits)
        self.assertEqual(cache.read_bytes(), extended)

    def test_vector_backend_and_float_buffers(self):
        if os.environ.get("VDB_EXPECT_EXTENSION"):
            self.assertIsNotNone(self.db._native)
            self.assertIsNone(self.db._sdk)
        unaligned = memoryview(bytearray(9))[1:].cast("f")
        unaligned[0] = 1
        self.db.add(2**64 - 1, unaligned, tag=2**32 - 1)
        with self.db.read_session() as reader:
            for query in (unaligned.toreadonly(), array("d", [1, 0]),
                          memoryview(array("f", [1, 5, 0, 5]))[::2]):
                self.assertEqual(reader.search(query, tag=2**32 - 1), [SearchHit(2**64 - 1, 0)])
                self.assertEqual(reader.search_pairs(query), [(2**64 - 1, 0)])
            with self.assertRaises(ValueError):
                reader.search(memoryview(bytearray(8)).cast("f", (1, 2)))
            with self.assertRaises(VectorDBError):
                reader.search(array("f"))
            for tag in (-1, 2**32):
                with self.assertRaises(ValueError):
                    reader.search(unaligned, tag=tag)

    def test_search_integer_protocol_and_overflow(self):
        class Index:
            def __index__(self):
                return 1

        self.db.add(7, [0, 0], tag=1)
        with self.db.read_session() as reader:
            self.assertEqual(reader.search([0, 0], k=Index(), tag=Index()), [SearchHit(7, 0)])
            with self.assertRaises(TypeError):
                reader.search([0, 0], k=1.0)
            if self.db._native:
                search = self.db._native.search
                query = array("f", [0, 0])
                with self.assertRaises(TypeError):
                    search(reader._reader, query, 1)
                for k in (-1, 2**64):
                    with self.assertRaises(OverflowError):
                        search(reader._reader, query, k, None)
                self.assertEqual(reader.search_pairs(query, k=1), [(7, 0)])

    def test_empty_reader_refresh_and_checked_inputs(self):
        with self.db.read_session(ef=8, reorder_graph=True) as reader:
            self.assertEqual(reader.search([1, 0]), [])
            self.db.add(42, array("f", [1, 0]), tag=7)
            self.assertEqual(reader.search([1, 0]), [])
            self.assertEqual(reader.refresh(), DatabaseInfo(2, 1))
            self.assertEqual(reader.search([1, 0], tag=7), [SearchHit(42, 0)])
            self.assertEqual(reader.search([1, 0], tag=8), [])
            with self.assertRaises(VectorDBError):
                reader.search([0])
            with self.assertRaises(VectorDBError):
                reader.search([float("nan"), 0])
        reader.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            reader.search([1, 0])
        with self.assertRaises(VectorDBError):
            self.db.add(42, [0, 1])
        with self.assertRaises(ValueError):
            self.db.add(2**64, [0, 1])

    def test_reused_search_buffer_returns_independent_hits(self):
        largest_id = 2**64 - 1
        self.db.add(largest_id, [0, 0], tag=1)
        self.db.add(2, [1, 0], tag=2)
        with self.db.read_session() as reader:
            first = reader.search((0.5, 0.25), k=10**9)
            self.assertEqual(first, [SearchHit(2, 0.3125), SearchHit(largest_id, 0.3125)])
            self.assertEqual(reader.search(array("f", [0, 0]), k=1), [SearchHit(largest_id, 0)])
            self.assertEqual(reader.search([1, 0], k=2, tag=2), [SearchHit(2, 0)])
            self.assertEqual(reader.search([1, 0], k=2, tag=3), [])
            with self.assertRaises(VectorDBError):
                reader.search([float("inf"), 0], k=2)
            self.db.add(3, [2, 0])
            self.assertEqual(reader.refresh().records, 3)
            self.assertEqual(reader.search(iter([2, 0]), k=3),
                             [SearchHit(3, 0), SearchHit(2, 1), SearchHit(largest_id, 4)])
            self.assertEqual(first, [SearchHit(2, 0.3125), SearchHit(largest_id, 0.3125)])
        with self.assertRaisesRegex(RuntimeError, "closed"):
            reader.search([0, 0], k=1)

    def test_search_returns_frozen_dataclass_hits(self):
        self.db.add(2**64 - 1, [0, 0])
        with self.db.read_session() as reader:
            hit, = reader.search([0.25, 0.5])
        expected = SearchHit(2**64 - 1, 0.3125)
        self.assertIs(type(hit), SearchHit)
        self.assertEqual(asdict(hit), asdict(expected))
        self.assertEqual(hash(hit), hash(expected))
        self.assertEqual(pickle.loads(pickle.dumps(hit)), expected)
        with self.assertRaises(FrozenInstanceError):
            hit.id = 1

    def test_native_hit_decoder_rejects_partial_rows_and_propagates_errors(self):
        with self.db.read_session() as reader:
            decode = reader._decode_hits
            if decode is None:
                self.skipTest("requires native hit decoding")
            with self.assertRaises(ValueError):
                decode(b"x", object.__new__, (SearchHit,), "id", "squared_distance")

            def fail():
                raise MemoryError("allocation failed")

            with self.assertRaisesRegex(MemoryError, "allocation failed"):
                decode(bytes(16), fail, (), "id", "squared_distance")

            class RejectDistance:
                __slots__ = ("id",)

            with self.assertRaises(AttributeError):
                decode(bytes(16), RejectDistance, (), "id", "squared_distance")

    def test_search_decoder_matches_python_fallback(self):
        for i in range(16):
            self.db.add(2**64 - 1 - i, [i, -i], tag=i % 2)
        with self.db.read_session() as reader:
            decode = reader._decode_hits
            if os.environ.get("VDB_EXPECT_EXTENSION"):
                self.assertIsNotNone(decode)
            for k, tag in [(1, None), (10, None), (100, 1), (5, 9)]:
                with self.subTest(k=k, tag=tag):
                    reader._decode_hits = decode
                    actual = reader.search([0.25, 0.5], k=k, tag=tag)
                    reader._decode_hits = None
                    expected = reader.search([0.25, 0.5], k=k, tag=tag)
                    self.assertEqual(actual, expected)
                    for hit, other in zip(actual, expected):
                        self.assertEqual(vars(hit), vars(other))
                        self.assertIsNot(hit, other)

    def test_search_pairs_preserves_order_precision_and_snapshot(self):
        largest = 2**64 - 1
        query = memoryview(array("f", [0.25, 0.5]))
        with self.db.read_session() as reader:
            self.db.add(largest, [0, 0], tag=7)
            self.db.add(2, [1, 0], tag=8)
            self.assertEqual(reader.search_pairs(query), [])
            reader.refresh()
            pairs = reader.search_pairs(query, k=10**9)
            self.assertEqual(pairs, [(h.id, h.squared_distance) for h in reader.search(query)])
            self.assertEqual(reader.search_pairs(query, k=1, tag=8), [(2, 0.8125)])
            self.assertEqual(reader.search_pairs(query, tag=9), [])
            self.assertEqual(pairs, [(largest, 0.3125), (2, 0.8125)])
            with self.assertRaises(ValueError):
                reader.search_pairs(query, k=0)
            with self.assertRaises(VectorDBError):
                reader.search_pairs([0])
        with self.assertRaisesRegex(RuntimeError, "closed"):
            reader.search_pairs(query)

    def test_float32_queries_and_short_result_batches(self):
        for dimensions in (96, 256, 257, 768):
            db = VectorDB(self.path.with_name(f"{dimensions}.vdb"))
            db.create(dimensions=dimensions)
            query = array("f", [0.0]) * dimensions
            db.add(1, query, tag=1)
            query[-1] = 3
            db.add(2, query, tag=2)
            with db.read_session() as reader:
                both = [SearchHit(2, 0), SearchHit(1, 9)]
                self.assertEqual(reader.search(query, k=2), both)
                self.assertEqual(reader.search(memoryview(query).toreadonly(), k=2), both)
                self.assertEqual(reader.search(query, k=2, tag=1), both[1:])
                query[-1] = 0
                self.assertEqual(reader.search(query, k=1), [SearchHit(1, 0)])
                for k in (-1, 0, 2**64):
                    with self.assertRaises(ValueError):
                        reader.search(query, k=k)

    def test_shared_reader_keeps_concurrent_results_separate(self):
        for i in range(1, 9):
            self.db.add(i, [i, 0])
        with self.db.read_session() as reader, ThreadPoolExecutor(max_workers=4) as pool:
            queries = list(range(1, 9)) * 20
            results = pool.map(lambda i: reader.search([i, 0], k=i), queries)
            for i, hits in zip(queries, results):
                self.assertEqual(len(hits), i)
                self.assertEqual(hits[0], SearchHit(i, 0))

    def test_shortlist_distances_match_ordered_exact_search(self):
        # Cover full batches, a scalar tail, and the filtered path.
        for dimensions in (2, 96, 256):
            with self.subTest(dimensions=dimensions):
                db = VectorDB(self.path.with_name(f"levels-{dimensions}.vdb"))
                db.create(dimensions=dimensions)
                vector = array("f", [0]) * dimensions
                for i in range(1, 97):
                    vector[-1] = i
                    db.add(i, vector, tag=i % 3)
                with db.read_session() as exact, db.read_session(ef=96, reorder_graph=True) as graph:
                    for x in (96, 1, 47.5, 96):
                        vector[-1] = x
                        for k, tag in ((3, None), (4, None), (10, None), (96, None), (96, 1)):
                            self.assertEqual(graph.search(vector, k=k, tag=tag),
                                             exact.search(vector, k=k, tag=tag))

    def test_shortlist_expansion_order_matches_heap(self) -> None:
        # Zero padding preserves the graph and exact distances while selecting
        # the SIMD shortlist instead of the scalar heap. Exercise evictions and
        # insertions before the next unexpanded row in both graph layouts.
        rng = Random(7)
        rows = [[rng.randrange(-4, 5) for _ in range(12)] for _ in range(310)]
        ids = range(300)
        tags = [i % 3 for i in ids]

        def searches(dimensions: int) -> list[list[SearchHit]]:
            vectors = [row + [0] * (dimensions - len(row)) for row in rows]
            hits = []
            with VectorDB.open(self.path.with_suffix(f".{dimensions}"), dimensions=dimensions) as db:
                db.add_batch(ids, vectors[:300], tags=tags)
                for reorder in (False, True):
                    for ef in (1, 3, 34, 64, 96, 256, 257, 288):
                        with db.read_session(ef=ef, reorder_graph=reorder) as reader:
                            for query in vectors[300:]:
                                hits.append(reader.search(query, k=ef))
                                hits.append(reader.search(query, k=min(10, ef), tag=1))
            return hits

        expected = searches(12)
        for dimensions in (96, 256):
            with self.subTest(dimensions=dimensions):
                self.assertEqual(searches(dimensions), expected)

    def test_shortlist_ambiguous_insertions(self):
        # The second coordinate orders near ties that round to the same float.
        # Include ties resolved by ID and squared distances that overflow float.
        rng = Random(111)
        ids = list(range(131))
        rng.shuffle(ids)
        for dimensions in (96, 256):
            with self.subTest(dimensions=dimensions):
                path = self.path.with_name(f"bounds-{dimensions}.vdb")
                with VectorDB.open(path, dimensions=dimensions) as db:
                    rows = [[float(i % 3), (i % 7) / 65536] + [0] * (dimensions - 2)
                            for i in ids]
                    db.add_batch(ids, rows)
                    with db.read_session() as exact:
                        for ef in (31, 32, 33, 63, 64, 95, 96, 97, 131):
                            with db.read_session(ef=ef, reorder_graph=True) as reader:
                                for x in (1.5, 1e20):
                                    q = [x] + [0] * (dimensions - 1)
                                    # HNSW can miss rows when ef is below the row count.
                                    hits = reader.search(q, k=ef)
                                    self.assertTrue(hits)
                                    self.assertEqual(hits, sorted(
                                        hits, key=lambda h: (h.squared_distance, h.id)))
                                    if ef == len(ids):
                                        self.assertEqual(hits, exact.search(q, k=ef))

    def test_graph_distance_reduction_covers_all_lanes(self):
        # Each run puts a different coordinate in the leading SIMD block.
        # The other blocks carry smaller contributions and change the order.
        for dimensions in (96, 256):
            with self.subTest(dimensions=dimensions):
                db = VectorDB(self.path.with_name(f"lanes-{dimensions}.vdb"))
                db.create(dimensions=dimensions)
                for i in range(16):
                    vector = array("f", [0]) * dimensions
                    for j in range(0, dimensions, 16):
                        vector[j + i] = 1 if j == 0 else (16 - i) / 128
                    db.add(i + 1, vector)
                with db.read_session() as exact, db.read_session(ef=16) as graph:
                    for i in range(16):
                        query = array("f", [0]) * dimensions
                        query[i] = 0.5
                        self.assertEqual(graph.search(query, k=16), exact.search(query, k=16))

    def test_batch_search_matches_single_queries(self):
        queries = [[i % 7, 4 - i] for i in range(19)]
        self.assertEqual(self.db.search_batch(queries), [[] for _ in queries])
        self.db.add_batch(range(100), [[i % 7, i - 10] for i in range(100)],
                          tags=[i % 3 for i in range(100)])
        matrix = memoryview(array("f", (v for q in queries for v in q)))
        matrix = matrix.cast("B").cast("f", (len(queries), 2))
        for ef, reorder in ((0, False), (34, False), (96, True)):
            with self.db.read_session(ef=ef, reorder_graph=reorder) as reader:
                self.assertEqual(reader.search_batch([]), [])
                for k, tag in ((1, None), (10, 1), (64, 2), (65, None), (200, 100)):
                    expected = [reader.search(q, k=k, tag=tag) for q in queries]
                    self.assertEqual(reader.search_batch(matrix, k=k, tag=tag), expected)
                    if not ef:
                        self.assertEqual(self.db.search_batch(iter(queries), k=k, tag=tag), expected)
            with self.assertRaises(RuntimeError):
                reader.search_batch([])
        for bad in ([[1, 2], [3]], [[1]], [[1, 2], [float("inf"), 2]]):
            with self.assertRaises((ValueError, VectorDBError)):
                self.db.search_batch(bad)
        with self.assertRaises(ValueError):
            self.db.search_batch(queries, k=0)

    def test_direct_reader_and_metadata_never_return_failed_refresh(self):
        query = [1, 2]
        self.db.add(1, query)
        self.db.close_writer()
        with self.db.read_session() as pinned:
            self.assertEqual(self.db.search(query), [SearchHit(1, 0)])
            self.assertEqual(self.db.info, DatabaseInfo(2, 1))
            other = self.path.with_suffix(".replacement")
            with VectorDB.open(other, dimensions=2) as replacement:
                replacement.add(9, query)
            other.replace(self.path)
            self.assertEqual(self.db.search_batch([query]), [[SearchHit(9, 0)]])
            self.assertEqual(self.db.info.records, 1)
            valid = self.path.read_bytes()
            self.path.write_bytes(valid[:-1] + bytes([valid[-1] ^ 1]))
            with self.assertRaises(VectorDBError):
                _ = self.db.info
            with self.assertRaises(VectorDBError):
                self.db.search(query)
            with self.assertRaises(VectorDBError):
                pinned.refresh()
            self.assertEqual(pinned.search(query), [SearchHit(1, 0)])
            self.path.write_bytes(valid + b"partial")
            self.assertEqual(self.db.info.records, 1)
            self.assertEqual(self.db.search(query), [SearchHit(9, 0)])
            with VectorDB.open(self.path) as other_db:
                other_db.add(10, [1, 3])
            self.assertEqual(self.db.info.records, 2)
            self.assertEqual(self.db.search([1, 3], k=1), [SearchHit(10, 0)])
            self.db.close()
            self.assertEqual(pinned.search(query), [SearchHit(1, 0)])

    def test_acknowledged_batch_survives_abrupt_process_exit(self):
        self.db.add(1, [0, 0])
        self.assertEqual(self.db.info.records, 1)
        self.assertEqual(self.db.search([2, 3], k=1)[0].id, 1)
        child = """
from array import array
import os, sys
from vector_db import VectorDB
db = VectorDB.open(sys.argv[1])
reader = db.read_session(ef=34, reorder_graph=True)
values = memoryview(array("f", [2, 3, 4, 5]))
db.add_batch([2, 3], [values[:2], values[2:]])
reader.refresh()
os._exit(0)
"""
        subprocess.run([sys.executable, "-c", child, str(self.path)], check=True, timeout=30)
        self.assertEqual(self.db.info.records, 3)
        self.assertEqual(self.db.search_batch([[2, 3], [4, 5]], k=1),
                         [[SearchHit(2, 0)], [SearchHit(3, 0)]])
        with self.db.read_session(ef=34, reorder_graph=True) as recovered:
            self.assertEqual(recovered.search([2, 3], k=1), [SearchHit(2, 0)])
        with self.assertRaises(VectorDBError):
            self.db.add(3, [3, 3])

    def test_batch_exact_distance_order_across_blocks(self):
        for width in (64, 96, 256, 4096):
            path = self.path.with_suffix(f".{width}.vdb")
            with VectorDB.open(path, dimensions=width) as db:
                rows = [[float((i + j) % 29) for j in range(width)] for i in range(165)]
                db.add_batch(range(165, 0, -1), rows, tags=[i % 2 for i in range(165)])
                queries = rows[:9] + [[1e30] * width]
                for tag in (None, 1):
                    expected = [db.search(q, k=10, tag=tag) for q in queries]
                    self.assertEqual(db.search_batch(queries, k=10, tag=tag), expected)

    def test_shared_graph_refresh_matches_rebuild(self):
        queries = [[i, i % 9] for i in range(0, 150, 7)]
        for reorder in (False, True):
            path = self.path.with_suffix(f".{reorder}.vdb")
            with VectorDB.open(path, dimensions=2) as db:
                db.add_batch(range(100), [[i, i % 9] for i in range(100)])
                with db.read_session(ef=34, reorder_graph=reorder) as low, \
                        db.read_session(ef=96, reorder_graph=reorder) as high:
                    pinned = low.search_batch(queries)
                    for start in (100, 115, 130):
                        keys = range(start, start + 15)
                        db.add_batch(keys, [[i, i % 9] for i in keys])
                        self.assertEqual(high.refresh().records, start + 15)
                        self.assertEqual(low.info.records, 100)
                        self.assertEqual(low.search_batch(queries), pinned)
                    rebuilt = path.with_suffix(".rebuilt")
                    rebuilt.write_bytes(path.read_bytes())
                    with VectorDB(rebuilt).read_session(ef=96, reorder_graph=reorder) as fresh:
                        self.assertEqual(high.search_batch(queries), fresh.search_batch(queries))
                    low.refresh()
                    high.close()
                    self.assertEqual(low.search([144, 0], k=1), [SearchHit(144, 0)])

    def test_independent_reader_workspaces(self):
        self.db.add_batch(range(256), [[i, i] for i in range(256)])
        def run(ef):
            with self.db.read_session(ef=ef, reorder_graph=True) as reader:
                for key in range(32):
                    self.assertEqual(reader.search([key, key], k=1), [SearchHit(key, 0)])
                    self.assertEqual(reader.refresh().records, 256)
        with self.db.read_session(ef=34, reorder_graph=True), ThreadPoolExecutor(4) as pool:
            list(pool.map(run, [34, 96] * 6))

    def test_concurrent_layout_growth_matches_cold_tagged_graph(self):
        # Use a mapped layout, unsorted IDs, distance ties and different
        # tags. Multiple refreshers must keep their own query workspaces.
        def add(start, stop):
            self.db.add_batch([10000-i for i in range(start, stop)],
                              [[i % 17, i % 23] for i in range(start, stop)],
                              tags=[i % 3 for i in range(start, stop)])

        add(0, 513)
        with self.db.read_session(ef=64, reorder_graph=True):
            pass
        layout = Path(str(self.path) + ".hnsw.layout")
        before = layout.read_bytes()
        queries = [[i % 17, i % 23] for i in range(501, 570, 2)]

        def results(reader):
            return [reader.search_batch(queries, k=10, tag=t) for t in (None, 0, 2)]

        with self.db.read_session(ef=64, reorder_graph=True) as peer, \
                self.db.read_session(ef=64, reorder_graph=True) as first, \
                self.db.read_session(ef=64, reorder_graph=True) as second, \
                ThreadPoolExecutor(2) as pool:
            pinned = results(peer)
            for start, stop in ((513, 528), (528, 559), (559, 570)):
                add(start, stop)
                barrier = Barrier(2)

                def advance(reader):
                    barrier.wait(timeout=10)
                    self.assertEqual(reader.refresh().records, stop)
                    return results(reader)

                a, b = pool.map(advance, (first, second))
                self.assertEqual(a, b)
                self.assertEqual(peer.info.records, 513)
                self.assertEqual(results(peer), pinned)
                self.assertEqual(layout.read_bytes(), before)
                cold = self.path.with_suffix(f".{stop}.vdb")
                cold.write_bytes(self.path.read_bytes())
                with VectorDB(cold).read_session(ef=64, reorder_graph=True) as rebuilt:
                    self.assertEqual(a, results(rebuilt))
            self.assertNotEqual(a, pinned)
            self.assertEqual(peer.refresh().records, 570)
            self.assertEqual(results(peer), a)

    def test_incremental_refresh_rejects_corrupt_prefix_and_tail(self):
        self.db.add_batch(range(64), [[i, i] for i in range(64)])
        with self.db.read_session(ef=64, reorder_graph=True) as reader:
            self.db.add(64, [64, 64])
            self.db.close_writer()
            log = self.path.read_bytes()
            for offset in (20, len(log)-1):
                damaged = bytearray(log)
                damaged[offset] ^= 1
                self.path.write_bytes(damaged)
                with self.assertRaises(VectorDBError):
                    reader.refresh()
                self.assertEqual(reader.info.records, 64)
                self.assertEqual(reader.search([63, 63], k=1), [SearchHit(63, 0)])
            self.path.write_bytes(log + b"torn")
            self.assertEqual(reader.refresh().records, 65)
            self.assertEqual(reader.search([64, 64], k=1), [SearchHit(64, 0)])
            self.db.add(65, [65, 65])
            self.assertEqual(reader.refresh().records, 66)
            self.assertEqual(reader.search([65, 65], k=1), [SearchHit(65, 0)])

    def test_reordered_refresh_rejects_unrelated_prefix(self):
        self.db.add_batch(range(65), [[i, 0] for i in range(65)])
        other = VectorDB(self.path.with_name("replacement.vdb"))
        other.create(dimensions=2)
        other.add_batch(range(100, 167), [[(i * 17) % 67, i] for i in range(67)])
        other.close_writer()
        self.db.close_writer()
        with self.db.read_session(ef=34, reorder_graph=True) as reader:
            self.path.write_bytes(other.path.read_bytes())
            self.assertEqual(reader.refresh().records, 67)
            with other.read_session(ef=34, reorder_graph=True) as clean:
                for i in range(67):
                    self.assertEqual(reader.search([i, i]), clean.search([i, i]))
            self.assertEqual(Path(str(self.path)+".hnsw").read_bytes(),
                             Path(str(other.path)+".hnsw").read_bytes())

    def test_failed_refresh_keeps_snapshot(self):
        self.db.add(10, [1, 0])
        with self.db.read_session() as reader:
            log = self.path.read_bytes()
            self.path.write_bytes(log[:-1] + bytes([log[-1] ^ 1]))
            with self.assertRaises(VectorDBError):
                reader.refresh()
            self.assertEqual(reader.search([1, 0]), [SearchHit(10, 0)])
            self.path.write_bytes(log)
            self.assertEqual(reader.refresh(), DatabaseInfo(2, 1))

    def test_direct_vector_search(self):
        path = self.path.with_name("direct.vdb")
        with self.assertRaisesRegex(ValueError, "dimensions"):
            VectorDB.open(path)
        self.assertFalse(path.exists())
        with VectorDB.open(path, dimensions=2) as db:
            self.assertEqual(db.search([0, 0]), [])
            with db.read_session() as snapshot:
                db.add_batch([1, 2], [[1, 2], [8, 9]], tags=[0, 7])
                self.assertEqual(db.search([1, 3], k=1), [SearchHit(1, 1)])
                self.assertEqual(db.search([1, 3], tag=7), [SearchHit(2, 85)])
                db.close()
                self.assertEqual(snapshot.search([1, 3]), [])
                snapshot.refresh()
                self.assertEqual(snapshot.search([1, 3]), db.search([1, 3]))
        with self.assertRaisesRegex(ValueError, "dimensions"):
            VectorDB.open(path, dimensions=3)
        with VectorDB.open_or_create(path, dimensions=2) as reopened:
            self.assertEqual(reopened.search([1, 3], tag=0), [SearchHit(1, 1)])
        with VectorDB.open(path) as existing:
            self.assertEqual(existing.info, DatabaseInfo(2, 2))
            self.assertEqual(existing.search([1, 3], k=1), [SearchHit(1, 1)])
        path.write_bytes(b"invalid")
        with self.assertRaises(VectorDBError):
            VectorDB.open(path, dimensions=2)
        self.assertEqual(path.read_bytes(), b"invalid")

    def test_writes_from_threads_keep_each_record(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda id: self.db.add(id, [1, 1]), range(1, 9)))
        with self.db.read_session() as reader:
            self.assertEqual(reader.search([1, 1], k=8), [SearchHit(id, 0) for id in range(1, 9)])

    @unittest.skipUnless(os.environ.get("VDB_NODE_ADDON"), "requires a Node-API build")
    def test_node_and_python_share_file_and_uint64_ids(self):
        self.db.add(10, [1, 0], tag=7)
        self.db.add(2**64 - 1, [0, 1], tag=8)
        script = """
          const assert = require('node:assert/strict');
          const { VectorDB } = require('./bindings/node');
          const db = new VectorDB(process.argv[1]);
          const reader = db.readSession({ ef: 8, reorderGraph: true });
          assert.deepEqual(reader.info, { dimensions: 2, records: 2 });
          assert.deepEqual(reader.search(new Float32Array([0, 1]), { k: 1, tag: 8 }),
            [{ id: 18446744073709551615n, squaredDistance: 0 }]);
          assert.throws(() => reader.search([0]), { code: 'VDB_1' });
          assert.throws(() => db.add(9007199254740993, [1, 2]), TypeError);
          db.add(9007199254740993n, [3, 0], { tag: 7 });
          assert.throws(() => db.add(9007199254740993n, [3, 0]));
          db.closeWriter();
          db.closeWriter();
          assert.throws(() => db.add(9007199254740993n, [3, 0]));
          assert.equal(reader.search([3, 0], { k: 1 }).at(0).id, 10n);
          assert.equal(reader.refresh().records, 3);
          assert.throws(() => db.addBatch([4, 4], [[1, 2], [2, 1]]));
          assert.throws(() => db.addBatch([-1n], [[1, 2]]), RangeError);
          db.addBatch([4, 5n], [[1, 2], [2, 1]], { tags: [4, 5] });
          assert.equal(reader.refresh().records, 5);
          const keys = new BigUint64Array([6n, 7n]);
          const tags = new Uint32Array([11, 12]);
          const flat = new Float32Array([99, 4, 0, 5, 0, 99]).subarray(1, 5);
          assert.throws(() => db.addBatch(keys, flat.subarray(1)), RangeError);
          assert.throws(() => db.addBatch(keys, flat, {tags: tags.subarray(1)}), RangeError);
          assert.throws(() => db.addBatch(keys, [[4,0]]), RangeError);
          assert.throws(() => db.addBatch(keys, [[4,0],[5,0],[6,0]]), RangeError);
          db.addBatch(keys, flat, {tags});
          function* rows() {
            const row = new Float32Array([6, 0]);
            yield row;
            row[0] = 7;
            yield row;
          }
          db.addBatch([8n,9n], rows());
          assert.equal(reader.refresh().records, 9);
          assert.equal(reader.search([4,0], {k:1,tag:11})[0].id, 6n);
          assert.equal(reader.search([6,0], {k:1})[0].id, 8n);
          assert.equal(reader.search([3, 0], { k: 1 }).at(0).id, 9007199254740993n);
          reader.close();
          reader.close();
          assert.throws(() => reader.search([0, 1]), /closed/);
        """
        with self.db.read_session(ef=8, reorder_graph=True) as reader:
            result = subprocess.run([os.environ["VDB_NODE_EXECUTABLE"], "-e", script, str(self.path)],
                                    capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(reader.search([3, 0], k=1), [SearchHit(10, 4)])
            self.assertEqual(reader.refresh().records, 9)
            self.assertEqual(reader.search([3, 0], k=1), [SearchHit(9007199254740993, 0)])

    @unittest.skipUnless(os.environ.get("VDB_NODE_ADDON"), "requires a Node-API build")
    def test_node_buffered_vector_search(self):
        script = Path(__file__).with_name("node_vector_search.cjs")
        subprocess.run([os.environ["VDB_NODE_EXECUTABLE"], str(script),
                        str(self.path.with_name("buffered.vdb"))], check=True, timeout=30)
