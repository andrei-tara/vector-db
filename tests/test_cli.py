"""Exercise the vector database through fresh CLI processes and real files."""

from __future__ import annotations

# region Imports And Paths

import csv
import math
import os
import signal
import struct
import subprocess
import tempfile
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if os.name == "posix":
    import resource

PROJECT_DIR         = Path(__file__).resolve().parents[1]
CLI_NAME            = "vector-db.exe" if os.name == "nt" else "vector-db"
CLI_PATH            = Path(os.environ.get("VECTOR_DB_BIN", PROJECT_DIR / "build" / CLI_NAME))
CLI_TIMEOUT_SECONDS = 5

# endregion Imports And Paths


# region CLI Contract Tests

def _fnv1a(data: bytes | bytearray) -> int:
    digest = 14695981039346656037
    for byte in data:
        digest = ((digest ^ byte) * 1099511628211) & ((1 << 64) - 1)
    return digest


class VectorDatabaseCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CLI_PATH.is_file():
            raise FileNotFoundError(f"Build the CLI before running tests: {CLI_PATH}")

    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory(prefix="vector-db-cli-")
        self.addCleanup(workspace.cleanup)
        self.database = Path(workspace.name) / "vectors.vdb"
        self._run(
            "init",
            str(self.database),
            "2",
        )

    def _run(
        self,
        *arguments : str,
        succeeds   : bool | None = True,
        input_text : str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [str(CLI_PATH), *arguments],
            cwd            = PROJECT_DIR,
            capture_output = True,
            text           = True,
            input          = input_text,
            timeout        = CLI_TIMEOUT_SECONDS,
            check          = False,
        )
        if succeeds is True:
            self.assertEqual(result.returncode, 0, result.stderr)
        elif succeeds is False:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr.strip(), "A failed command should explain the error")
        return result

    def _add(
        self,
        record_id : int,
        vector    : str,
        *,
        tag       : int = 0,
        database  : Path | None = None,
    ) -> None:
        self._run(
            "add",
            str(database if database is not None else self.database),
            str(record_id),
            str(tag),
            vector,
        )

    def _search(
        self,
        count   : int,
        query   : str,
        *flags  : str,
    ) -> list[tuple[int, float]]:
        result = self._run(
            "search",
            str(self.database),
            str(count),
            query,
            *flags,
        )
        rows: list[tuple[int, float]] = []
        for line in result.stdout.splitlines():
            fields = line.split("\t")
            self.assertEqual(len(fields), 2, f"Expected ID and distance: {line!r}")
            distance = float(fields[1])
            self.assertTrue(math.isfinite(distance), line)
            rows.append((int(fields[0]), distance))
        return rows

    def _assert_info(self, records: int) -> None:
        result = self._run("info", str(self.database))
        self.assertEqual(result.stdout, f"dimensions=2\nrecords={records}\n")

    def _seed_search_corpus(self) -> None:
        records = {
            20 : (1, "1,0"),
            10 : (1, "-1,0"),
            30 : (2, "0,2"),
            40 : (1, "3,0"),
            5  : (2, "0,0"),
        }
        for record_id, (tag, vector) in records.items():
            self._add(
                record_id,
                vector,
                tag = tag,
            )

    def _write_policy(
        self,
        breadths   : tuple[int, ...],
        *,
        count      : int = 5,
        dimensions : int = 2,
        k          : int = 2,
    ) -> Path:
        path = self.database.with_suffix(".plan")
        entries = " ".join(map(str, breadths))
        path.write_text(
            f"VDBPLAN1\n{count} {dimensions} {k} 0.95\n{entries}\n",
            encoding="ascii",
        )
        return path

    def _cached_search(self, query: str, count: int) -> subprocess.CompletedProcess[str]:
        policy = self._write_policy((count,) * 8, count=count, k=2)
        return self._run("search", str(self.database), "2", query,
                         "--policy", str(policy), "--explain")

    def test_graph_cache_extends_only_after_complete_append(self) -> None:
        self._seed_search_corpus()
        cache = self.database.with_suffix(".vdb.hnsw")
        self._search(2, "4,4")
        self.assertFalse(cache.exists())

        original = self._cached_search("4,4", 5)
        self.assertIn("graph_cache=miss saved=yes", original.stderr)
        old_cache = cache.read_bytes()
        with self.database.open("ab") as log:
            log.write(b"\x01\x02\x03")
        warm = self._cached_search("4,4", 5)
        self.assertIn("graph_cache=hit", warm.stderr)
        self.assertEqual(warm.stdout, original.stdout)

        self._add(99, "4,4", tag=1)
        rebuilt = self._cached_search("4,4", 6)
        self.assertIn("graph_cache=miss saved=yes", rebuilt.stderr)
        self.assertEqual(rebuilt.stdout.splitlines()[0], "99\t0")
        self.assertIn("extended=1", rebuilt.stderr)
        self.assertNotEqual(cache.read_bytes(), old_cache)
        reopened = self._cached_search("4,4", 6)
        self.assertEqual(reopened.stdout, rebuilt.stdout)
        self.assertIn("graph_cache=hit", reopened.stderr)

    def test_graph_cache_rejects_unrelated_or_damaged_prefix(self):
        self._add(10, "0,0")
        self._add(11, "2,2")
        self._cached_search("0,0", 2)
        cache = self.database.with_suffix(".vdb.hnsw")
        original = cache.read_bytes()
        self._add(20, "1,1")
        cache.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        self.assertNotIn("extended=", self._cached_search("0,0", 2).stderr)
        replacement = self.database.with_name("replacement.vdb")
        self._run("init", str(replacement), "2")
        self._add(30, "3,3", database=replacement)
        self._add(40, "4,4", database=replacement)
        self._add(50, "5,5", database=replacement)
        replacement.replace(self.database)
        cache.write_bytes(original)
        result = self._cached_search("3,3", 2)
        self.assertNotIn("extended=", result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "30\t0")

    def test_graph_cache_checks_contents_when_record_count_is_unchanged(self) -> None:
        self._add(10, "20,20")
        self._add(20, "30,30")
        original = self._cached_search("0,0", 2)
        replacement = self.database.with_name("replacement.vdb")
        self._run("init", str(replacement), "2")
        self._add(10, "20,20", database=replacement)
        self._add(20, "0,0", database=replacement)
        self.assertEqual(self.database.stat().st_size, replacement.stat().st_size)
        replacement.replace(self.database)

        rebuilt = self._cached_search("0,0", 2)
        self.assertIn("graph_cache=miss saved=yes", rebuilt.stderr)
        self.assertEqual(rebuilt.stdout.splitlines()[0], "20\t0")
        self.assertNotEqual(rebuilt.stdout, original.stdout)

    def test_graph_cache_fingerprints_the_complete_log_and_migrates_v1(self) -> None:
        dimensions = 4095
        records = 5

        def checked(payload: bytes) -> bytes:
            return payload + struct.pack("<I", zlib.crc32(payload))

        log = checked(struct.pack("<8sI", b"VDBLOG\x01\x00", dimensions))
        for record in range(1, records + 1):
            log += checked(struct.pack("<QIf", record, 0, float(record)) + bytes(4 * (dimensions - 1)))
        self.database.write_bytes(log + b"\x01\x02\x03")
        policy = self._write_policy((records,) * 8, count=records, dimensions=dimensions, k=2)
        args = ("search", str(self.database), "2", "1" + ",0" * (dimensions - 1),
                "--policy", str(policy), "--explain")
        cold = self._run(*args)
        self.assertIn("graph_cache=miss saved=yes", cold.stderr)
        cache = self.database.with_suffix(".vdb.hnsw")
        sidecar = cache.read_bytes()
        self.assertEqual(sidecar[:8], b"VDBGRAF\x02")
        # Reference digest from xxhash.xxh64(log) over the complete CRC-32 frames.
        self.assertEqual(struct.unpack_from("<Q", sidecar, 16)[0], 0xCF30786713738103)
        warm = self._run(*args)
        self.assertIn("graph_cache=hit", warm.stderr)
        self.assertEqual(warm.stdout, cold.stdout)

        legacy = bytearray(sidecar[:-8])
        legacy[7] = 1
        struct.pack_into("<Q", legacy, 16, _fnv1a(log))
        cache.write_bytes(legacy + struct.pack("<Q", _fnv1a(legacy)))
        migrated = self._run(*args)
        self.assertIn("graph_cache=legacy_hit saved=yes", migrated.stderr)
        self.assertEqual(migrated.stdout, cold.stdout)
        self.assertEqual(cache.read_bytes(), sidecar)

    def test_graph_cache_recovers_from_a_bad_digest_or_truncated_file(self) -> None:
        self.database = self.database.with_name("vectors-é-検索.vdb")
        self._run("init", str(self.database), "2")
        self._seed_search_corpus()
        original = self._cached_search("0,0", 5)
        cache = self.database.with_suffix(".vdb.hnsw")
        valid = cache.read_bytes()
        for damaged in (valid[:-1], valid[:-1] + bytes([valid[-1] ^ 1])):
            with self.subTest(length=len(damaged)):
                cache.write_bytes(damaged)
                rebuilt = self._cached_search("0,0", 5)
                self.assertIn("graph_cache=miss saved=yes", rebuilt.stderr)
                self.assertEqual(rebuilt.stdout, original.stdout)
                self.assertEqual(cache.read_bytes(), valid)

    def test_graph_cache_rejects_duplicate_neighbors_with_valid_digest(self) -> None:
        self._seed_search_corpus()
        original = self._cached_search("0,0", 5)
        cache = self.database.with_suffix(".vdb.hnsw")
        valid = cache.read_bytes()
        body = bytearray(valid[:-8])
        first_list = struct.calcsize("<8sIIQIII")
        self.assertGreaterEqual(body[first_list], 2)
        second_neighbor = first_list + 1 + 4
        body[second_neighbor:second_neighbor + 4] = body[first_list + 1:second_neighbor]
        cache.write_bytes(body + struct.pack("<Q", _fnv1a(body)))

        rebuilt = self._cached_search("0,0", 5)
        self.assertIn("graph_cache=miss saved=yes", rebuilt.stderr)
        self.assertEqual(rebuilt.stdout, original.stdout)
        self.assertEqual(cache.read_bytes(), valid)

    def test_graph_search_works_when_cache_cannot_be_published(self) -> None:
        self._seed_search_corpus()
        cache = self.database.with_suffix(".vdb.hnsw")
        cache.mkdir()
        result = self._cached_search("0,0", 5)
        self.assertTrue(result.stdout.startswith("5\t0\n"))
        self.assertIn("graph_cache=miss saved=no", result.stderr)
        self.assertTrue(cache.is_dir())
        self.assertEqual(list(cache.parent.glob("*.hnsw.tmp.*")), [])

    def test_guarded_benchmark_compares_the_frozen_baseline(self) -> None:
        embeddings = self.database.with_suffix(".vdbemb")
        count = 100
        points = [(index / 100, (index % 7) / 7) for index in range(count)]
        calibration = [(0.15, 0.11), (0.84, 0.43)]
        evaluation = [(0.28, 0.09), (0.62, 0.68)]
        header = struct.pack("<8sIIII", b"VDBEMB1\x00", 2, count, 2, 2)
        vectors = b"".join(struct.pack("<ff", *row) for row in points + calibration + evaluation)
        embeddings.write_bytes(header + vectors)
        baseline = self._write_policy((count,) * 8, count=count, k=10)
        frozen = baseline.read_bytes()
        output = self.database.with_suffix(".guarded.plan")
        result = self._run(
            "bench-real-guarded", str(embeddings), str(output), "--baseline", str(baseline)
        )
        rows = list(csv.DictReader(result.stdout.splitlines()))
        selected = [row for row in rows if row["method"] == "selected"]
        self.assertEqual(len(selected), 8)
        self.assertTrue(all(float(row["recall_at_10"]) >= 0.97 for row in selected))
        evaluated = [row for row in rows if row["split"] == "evaluation"]
        self.assertEqual(
            {row["method"] for row in evaluated},
            {"exact", "fixed_graph", "planner", "baseline_planner"},
        )
        unfiltered = next(
            row for row in evaluated
            if row["method"] == "baseline_planner" and row["requested_percent"] == "100"
        )
        self.assertEqual(unfiltered["ef"], str(count))
        self.assertEqual(baseline.read_bytes(), frozen)
        self.assertTrue(output.read_text(encoding="ascii").startswith("VDBPLAN1\n"))

    @unittest.skipUnless(os.name == "posix" and hasattr(signal, "SIGXFSZ"), "requires POSIX file size limits")
    def test_process_exit_during_append_leaves_readable_prefix(self) -> None:
        self._add(1, "1,0")
        committed_end = self.database.stat().st_size
        limit = committed_end + 3

        def limit_output_size() -> None:
            signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

        interrupted = subprocess.run(
            [str(CLI_PATH), "add", str(self.database), "2", "0", "0,1"],
            capture_output = True,
            timeout        = CLI_TIMEOUT_SECONDS,
            preexec_fn     = limit_output_size,
            check          = False,
        )
        self.assertEqual(interrupted.returncode, -signal.SIGXFSZ, interrupted.stderr)
        self.assertEqual(self.database.stat().st_size, limit)
        self._assert_info(1)
        self.assertEqual(self._search(2, "0,1"), [(1, 2.0)])

        self._add(2, "0,1")
        self._assert_info(2)
        self.assertEqual(self._search(2, "0,1"), [(2, 0.0), (1, 2.0)])

    def test_init_is_exclusive_and_does_not_truncate_existing_records(self) -> None:
        self._assert_info(0)
        self._add(7, "1,2")
        stored = self.database.read_bytes()
        self._run(
            "init",
            str(self.database),
            "3",
            succeeds = False,
        )
        self.assertEqual(self.database.read_bytes(), stored)
        self._assert_info(1)
        self.assertEqual(self._search(1, "1,2"), [(7, 0.0)])

    def test_unicode_paths_work_with_search_and_policy(self) -> None:
        self.database = self.database.with_name("vec-émbeddings-検索.vdb")
        self._run("init", str(self.database), "2")
        self._add(12, "1,2")
        policy = self.database.with_suffix(".política")
        policy.write_text("VDBPLAN1\n1 2 1 0.95\n0 0 0 0 0 0 0 0\n", encoding="ascii")
        self.assertEqual(self._search(1, "1,2", "--policy", str(policy)), [(12, 0.0)])

    def test_exact_search_uses_squared_l2_and_breaks_ties_by_id(self) -> None:
        self._seed_search_corpus()
        self.assertEqual(self._search(3, "0,0"), [(5, 0.0), (10, 1.0), (20, 1.0)])
        self.assertEqual(
            self._search(99, "0,0"),
            [(5, 0.0), (10, 1.0), (20, 1.0), (30, 4.0), (40, 9.0)],
        )
        self._assert_info(5)

    def test_wide_exact_scan_preserves_tail_distances_ties_and_extreme_values(self) -> None:
        self.database = self.database.with_name("wide.vdb")
        dimensions = 129
        self._run("init", str(self.database), str(dimensions))

        def vector(*coordinates: tuple[int, float]) -> str:
            values = [0.0] * dimensions
            for axis, value in coordinates:
                values[axis] = value
            return ",".join(map(str, values))

        for record_id, coordinates in (
            (40, ((0, 1.0), (128, 2.0 ** -23))),
            (90, ((0, 2.0 ** 64),)),
            (20, ((128, 1.0),)),
            (10, ((128, -1.0),)),
            (30, ((0, 2.0 ** -126),)),
        ):
            self._add(record_id, vector(*coordinates), tag=7)
        self._add(1, vector(), tag=8)
        self._add(6, vector((1, 2.0 ** 100)), tag=9)
        self._add(4, vector((1, 2.0 ** 99)), tag=9)
        self._add(12, vector((0, 1.6)), tag=10)
        self._add(11, vector((0, -1.6)), tag=10)
        query = vector()
        self.assertEqual(self._search(3, query), [(1, 0.0), (30, 2.0 ** -252), (10, 1.0)])
        expected = [(30, 2.0 ** -252), (10, 1.0), (20, 1.0)]
        self.assertEqual(self._search(3, query, "--tag", "7"), expected)
        self.assertEqual(self._search(1, query, "--tag", "9"), [(4, 2.0 ** 198)])
        rounded = struct.unpack("<f", struct.pack("<f", 1.6))[0]
        self.assertEqual(self._search(1, query, "--tag", "10"), [(11, rounded * rounded)])

        policy = self.database.with_suffix(".policy")
        policy.write_text("VDBPLAN1\n10 129 3 0.95\n0 0 0 0 0 0 0 0\n", encoding="ascii")
        self.assertEqual(self._search(3, query, "--tag", "7", "--policy", str(policy)), expected)

    def test_wide_hnsw_screen_preserves_ties_tails_and_extreme_distances(self) -> None:
        self.database = self.database.with_name("wide-hnsw.vdb")
        dimensions = 97
        self._run("init", str(self.database), str(dimensions))

        def vector(first: float, last: float) -> str:
            return ",".join(map(str, [first, *([0] * (dimensions - 2)), last]))

        for record_id, first, last in (
            (40, 1, 2.0 ** -23),
            (90, 2.0 ** 100, 0),
            (20, 1, 0),
            (10, -1, 0),
            (30, 0, 2),
        ):
            self._add(record_id, vector(first, last))

        for query, expected in (
            (vector(0, 0), [(10, 1.0), (20, 1.0)]),
            (vector(0, 2), [(30, 0.0), (40, 1.0 + (2 - 2.0 ** -23) ** 2)]),
            (vector(2.0 ** 99, 0), [(10, 2.0 ** 198), (20, 2.0 ** 198)]),
            (vector(1, 2.0 ** -80), [(20, 2.0 ** -160), (40, 2.0 ** -46)]),
        ):
            for k in (1, 2):
                with self.subTest(query=query, k=k):
                    self.assertEqual(self._search(k, query, "--ef", str(k)), expected[:k])

    def test_simd_hnsw_ranks_overlapping_bounds_and_extreme_distances(self) -> None:
        for dimensions in (96, 256):
            with self.subTest(dimensions=dimensions):
                self.database = self.database.with_name(f"simd-{dimensions}.vdb")
                self._run("init", str(self.database), str(dimensions))

                def vector(first: float, last: float) -> str:
                    return ",".join(map(str, [first, *([0] * (dimensions - 2)), last]))

                for record_id in range(100, 140):
                    self._add(record_id, vector(3.0, record_id - 99), tag=2)
                for record_id, first, last in (
                    (1, 1.0, 2.0 ** -23),
                    (9, 1.0, 0.0),
                    (3, -1.0, 0.0),
                    (2, 0.0, 2.0 ** -80),
                    (12, 0.0, 0.0),
                    (90, 2.0 ** 100, 0.0),
                ):
                    self._add(record_id, vector(first, last), tag=1)

                # Exercise odd insertion spans and a full list with only one gap.
                breadths = (5, 7, 8, 31, 64)
                if dimensions == 96:
                    # Keep more than 257 rows so both sides of the local buffer
                    # limit exercise the requested breadth.
                    breadths += (256, 257)
                    with self.database.open("ab") as output:
                        for record_id in range(140, 360):
                            payload = struct.pack("<QI96f", record_id, 2, 3, *([0] * 94), record_id - 99)
                            output.write(payload + struct.pack("<I", zlib.crc32(payload)))

                query = vector(0.0, 0.0)
                expected = [(12, 0.0), (2, 2.0 ** -160), (3, 1.0), (9, 1.0), (1, 1.0 + 2.0 ** -46)]
                self.assertEqual(self._search(5, query), expected)
                self.assertEqual(self._search(1, query, "--ef", "1"), expected[:1])
                for ef in breadths:
                    with self.subTest(ef=ef):
                        self.assertEqual(self._search(5, query, "--ef", str(ef)), expected)
                        self.assertEqual(self._search(5, query, "--ef", str(ef), "--tag", "1"), expected)
                huge = vector(2.0 ** 99, 0.0)
                self.assertEqual(self._search(5, huge, "--ef", str(breadths[-1])), self._search(5, huge))

    def test_tag_filter_limits_eligibility_before_top_k(self) -> None:
        self._seed_search_corpus()
        self.assertEqual(
            self._search(
                3,
                "0,0",
                "--tag",
                "1",
            ),
            [(10, 1.0), (20, 1.0), (40, 9.0)],
        )
        self.assertEqual(
            self._search(
                3,
                "0,0",
                "--tag",
                "999",
            ),
            [],
        )

    def test_graph_search_matches_exact_on_small_corpus_with_sufficient_breadth(self) -> None:
        self._seed_search_corpus()
        for tag in (None, "1", "2", "999"):
            flags = [] if tag is None else ["--tag", tag]
            with self.subTest(tag=tag):
                exact = self._search(
                    5,
                    "0,0",
                    *flags,
                )
                graph = self._search(
                    5,
                    "0,0",
                    "--ef",
                    "64",
                    *flags,
                )
                self.assertEqual(graph, exact)

    def test_policy_selects_exact_or_hnsw_and_explains_the_decision(self) -> None:
        self._seed_search_corpus()
        policy = self._write_policy((0, 0, 0, 0, 0, 0, 0, 5))
        cases = (
            ("exact", ("--tag", "1"), 3, 50, 0),
            ("hnsw", (), 5, 100, 5),
        )
        for mode, tag_flags, eligible, bucket, ef in cases:
            with self.subTest(mode=mode):
                query    = ("search", str(self.database), "2", "0,0", *tag_flags)
                expected = self._run(*query)
                planned  = self._run(*query, "--policy", str(policy), "--explain")

                self.assertEqual(planned.stdout, expected.stdout)
                self.assertTrue(planned.stderr.startswith(f"plan={mode} "), planned.stderr)
                fields = dict(token.split("=", 1) for token in planned.stderr.splitlines()[0].split())
                self.assertEqual(fields["eligible"], str(eligible))
                self.assertEqual(fields["total"], "5")
                self.assertEqual(fields["bucket_min_pct"], str(bucket))
                self.assertEqual(fields["ef"], str(ef))
                self.assertAlmostEqual(float(fields["target_recall"]), 0.95)

    def test_policy_routes_mismatches_and_undersized_eligible_sets_to_exact(self) -> None:
        self._seed_search_corpus()
        cases = (
            ("count", {"count": 6}, 2, "1"),
            ("dimensions", {"dimensions": 3}, 2, "1"),
            ("requested K", {"k": 1}, 2, "1"),
            ("K above corpus", {"k": 5}, 99, None),
            ("eligible less than K", {"k": 3}, 3, "2"),
        )
        for mismatch, policy_arguments, k, tag in cases:
            with self.subTest(mismatch=mismatch):
                policy   = self._write_policy((5,) * 8, **policy_arguments)
                flags    = () if tag is None else ("--tag", tag)
                query    = ("search", str(self.database), str(k), "0,0", *flags)
                expected = self._run(*query)
                planned  = self._run(*query, "--policy", str(policy), "--explain")

                self.assertTrue(planned.stderr.startswith("plan=exact "), planned.stderr)
                self.assertEqual(planned.stdout, expected.stdout)

    def test_policy_falls_back_when_filtered_hnsw_returns_too_few_hits(self) -> None:
        self._seed_search_corpus()
        policy   = self._write_policy((2,) * 8)
        query    = ("search", str(self.database), "2", "0,0", "--tag", "1")
        expected = self._run(*query)
        planned  = self._run(*query, "--policy", str(policy), "--explain")

        self.assertTrue(planned.stderr.startswith("plan=hnsw "), planned.stderr)
        self.assertIn("fallback=exact reason=insufficient_hnsw_hits", planned.stderr)
        self.assertEqual(planned.stdout, expected.stdout)
        cache = self.database.with_suffix(".vdb.hnsw")
        saved = cache.read_bytes()
        reordered = self._run(*query, "--policy", str(policy), "--reorder-graph", "--explain")
        self.assertIn("graph_cache=hit", reordered.stderr)
        self.assertIn("graph_layout=reordered", reordered.stderr)
        self.assertIn("layout_cache=miss saved=yes", reordered.stderr)
        self.assertIn("fallback=exact reason=insufficient_hnsw_hits", reordered.stderr)
        self.assertEqual(reordered.stdout, expected.stdout)
        self.assertEqual(cache.read_bytes(), saved)
        reopened = self._run(*query, "--policy", str(policy), "--reorder-graph", "--explain")
        self.assertIn("layout_cache=hit", reopened.stderr)
        self.assertIn("fallback=exact reason=insufficient_hnsw_hits", reopened.stderr)
        self.assertEqual(reopened.stdout, expected.stdout)

    def test_layout_cache_invalidates_after_append_and_recovers_from_damage(self) -> None:
        self._seed_search_corpus()
        cache = self.database.with_suffix(".vdb.hnsw.layout")

        def search(count: int) -> subprocess.CompletedProcess[str]:
            policy = self._write_policy((count,) * 8, count=count)
            return self._run("search", str(self.database), "2", "4,4", "--policy", str(policy),
                             "--reorder-graph", "--explain")

        original = search(5)
        self.assertIn("layout_cache=miss saved=yes", original.stderr)
        saved = cache.read_bytes()
        self.assertEqual(saved[:8], b"VDBLAYT\x02")
        self.assertEqual(saved[52:128], bytes(76))
        self.assertCountEqual(struct.iter_unpack("<2f", saved[128:168]),
                              [(1, 0), (-1, 0), (0, 2), (3, 0), (0, 0)])
        # A cache from an older layout must be replaced without changing the log.
        log_bytes = self.database.read_bytes()
        cache.write_bytes(b"VDBLAYT\x01" + saved[8:])
        migrated = search(5)
        self.assertIn("layout_cache=miss saved=yes", migrated.stderr)
        self.assertEqual(migrated.stdout, original.stdout)
        self.assertEqual(self.database.read_bytes(), log_bytes)
        self.assertEqual(cache.read_bytes(), saved)
        with self.database.open("ab") as log:
            log.write(b"\x01\x02\x03")
        hit = search(5)
        self.assertIn("layout_cache=hit", hit.stderr)
        self.assertIn("layout_storage=mapped", hit.stderr)
        self.assertEqual(hit.stdout, original.stdout)
        self.assertEqual(cache.read_bytes(), saved)

        self._add(99, "4,4", tag=1)
        rebuilt = search(6)
        self.assertIn("layout_cache=miss saved=yes", rebuilt.stderr)
        self.assertEqual(rebuilt.stdout.splitlines()[0], "99\t0")
        self.assertNotEqual(cache.read_bytes(), saved)
        hit = search(6)
        self.assertIn("layout_cache=hit", hit.stderr)
        self.assertEqual(hit.stdout, rebuilt.stdout)

        damaged = bytearray(cache.read_bytes())
        damaged[len(damaged) // 2] ^= 1
        for payload in (damaged, damaged[:-1]):
            with self.subTest(length=len(payload)):
                cache.write_bytes(payload)
                recovered = search(6)
                self.assertIn("layout_cache=miss saved=yes", recovered.stderr)
                self.assertEqual(recovered.stdout, rebuilt.stdout)
                self.assertEqual(list(cache.parent.glob("*.hnsw.layout.tmp.*")), [])

        payload = struct.pack("<QI2f", 99, 1, 30, 30)
        frame = payload + struct.pack("<I", zlib.crc32(payload))
        length = self.database.stat().st_size
        with self.database.open("r+b") as log:
            log.seek(-len(frame), os.SEEK_END)
            log.write(frame)
        self.assertEqual(self.database.stat().st_size, length)
        updated = search(6)
        self.assertIn("layout_cache=miss saved=yes", updated.stderr)
        self.assertEqual(updated.stdout, self._run("search", str(self.database), "2", "4,4").stdout)

    def test_malformed_policy_is_rejected(self) -> None:
        self._seed_search_corpus()
        valid = self._write_policy((5,) * 8)
        contents = valid.read_text(encoding="ascii")
        invalid_policies = (
            contents.replace("VDBPLAN1", "VDBPLAN2"),
            "VDBPLAN1\n5 2 2 0.95\n5 5 5\n",
            contents.replace("0.95", "nan"),
            f"VDBPLAN1\n5 2 2 0.95{'0' * 60}\n5 5 5 5 5 5 5\n",
            "VDBPLAN1\n5 2 2 0.95\n5 5 5 5 5 5 5 1\n",
            "VDBPLAN1\n5 2 2 0.95\n5 5 5 5 5 5 5 6\n",
            contents + "trailing\n",
        )
        for malformed in invalid_policies:
            with self.subTest(policy=malformed):
                valid.write_text(malformed, encoding="ascii")
                result = self._run(
                    "search",
                    str(self.database),
                    "2",
                    "0,0",
                    "--policy",
                    str(valid),
                    succeeds = False,
                )
                self.assertIn("policy", result.stderr.lower())

    def test_policy_flags_reject_conflicting_arguments(self) -> None:
        self._seed_search_corpus()
        policy = self._write_policy((5,) * 8)
        invalid_flags = (
            ("--explain",),
            ("--policy", str(policy), "--ef", "5"),
            ("--ef", "5", "--policy", str(policy)),
            ("--reorder-graph",),
        )
        for flags in invalid_flags:
            with self.subTest(flags=flags):
                self._run(
                    "search",
                    str(self.database),
                    "2",
                    "0,0",
                    *flags,
                    succeeds = False,
                )

    def test_batch_queries_match_individual_queries_and_have_blank_separators(self) -> None:
        self._seed_search_corpus()
        policy = self.database.with_suffix(".policy")
        policy.write_text("VDBPLAN1\n5 2 2 0.95\n0 0 0 2 2 2 2 2\n", encoding="ascii")
        graph_flags = ("--ef", "64")
        tag_flags   = ("--tag", "1")
        policy_flags = ("--policy", str(policy))
        for flags in (
            (),
            graph_flags,
            tag_flags,
            graph_flags + tag_flags,
            policy_flags,
            policy_flags + tag_flags,
        ):
            with self.subTest(flags=flags):
                expected = "\n\n".join(
                    self._run(
                        "search",
                        str(self.database),
                        "2",
                        query,
                        *flags,
                    ).stdout.strip()
                    for query in ("0,0", "3,0")
                )
                batch = self._run(
                    "search",
                    str(self.database),
                    "2",
                    "-",
                    *flags,
                    input_text = "0,0\n3,0",
                )
                self.assertEqual(
                    batch.stdout.strip(),
                    expected,
                )

    def test_batch_rejects_embedded_nul_and_control_z(self) -> None:
        self._add(1, "1,0")
        for query in ("1,0\0garbage\n", "1,0\x1agarbage\n"):
            with self.subTest(query=query):
                self._run("search", str(self.database), "1", "-", input_text=query, succeeds=False)

    def test_reordered_session_preserves_filtered_hits_on_refresh(self) -> None:
        self._seed_search_corpus()
        args = ("session", str(self.database), "2", "--tag", "1", "--ef", "5")
        queries = "0,0\nrefresh\n3,0\n"
        original = self._run(*args, input_text=queries)
        reordered = self._run(*args, "--reorder-graph", input_text=queries)
        self.assertIn("hits\t2\n10\t1\n20\t1\n", original.stdout)
        self.assertEqual(reordered.stdout, original.stdout)

    def test_concurrent_unique_writers_preserve_every_record(self) -> None:
        with ThreadPoolExecutor(max_workers=4) as workers:
            futures = [
                workers.submit(
                    self._add,
                    101 + offset,
                    f"{offset},0",
                    tag = offset % 2,
                )
                for offset in range(4)
            ]
            for future in futures:
                future.result(timeout=CLI_TIMEOUT_SECONDS + 1)

        self._assert_info(4)
        self.assertEqual(
            self._search(4, "0,0"),
            [
                (101, 0.0),
                (102, 1.0),
                (103, 4.0),
                (104, 9.0),
            ],
        )

    def test_concurrent_duplicate_writers_have_one_winner(self) -> None:
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [
                workers.submit(
                    self._run,
                    "add",
                    str(self.database),
                    "99",
                    "7",
                    vector,
                    succeeds = None,
                )
                for vector in ("1,0", "2,0")
            ]
            results = [
                future.result(timeout=CLI_TIMEOUT_SECONDS + 1)
                for future in futures
            ]

        self.assertEqual(
            sum(result.returncode == 0 for result in results),
            1,
        )
        failed = next(result for result in results if result.returncode != 0)
        self.assertEqual(
            failed.stdout,
            "",
        )
        self.assertTrue(failed.stderr.strip())
        self._assert_info(1)
        self.assertIn(
            self._search(
                1,
                "0,0",
            ),
            (
                [(99, 1.0)],
                [(99, 4.0)],
            ),
        )

    def test_wrong_vector_dimensions_do_not_append(self) -> None:
        self._add(1, "1,0")
        stored = self.database.read_bytes()
        for vector in ("1", "1,2,3"):
            with self.subTest(vector=vector):
                self._run(
                    "add",
                    str(self.database),
                    "2",
                    "0",
                    vector,
                    succeeds = False,
                )
                self._run(
                    "search",
                    str(self.database),
                    "1",
                    vector,
                    succeeds = False,
                )
        self.assertEqual(self.database.read_bytes(), stored)
        self._assert_info(1)

    def test_duplicate_id_is_rejected_without_changing_the_original(self) -> None:
        self._add(9, "1,2")
        stored = self.database.read_bytes()
        self._run(
            "add",
            str(self.database),
            "9",
            "17",
            "8,8",
            succeeds = False,
        )
        self.assertEqual(self.database.read_bytes(), stored)
        self._assert_info(1)
        self.assertEqual(self._search(1, "1,2"), [(9, 0.0)])

    def test_unsigned_id_and_tag_limits(self) -> None:
        maximum_id  = (1 << 64) - 1
        maximum_tag = (1 << 32) - 1
        self._add(
            maximum_id,
            "2,3",
            tag = maximum_tag,
        )
        self.assertEqual(
            self._search(
                1,
                "2,3",
                "--tag",
                str(maximum_tag),
            ),
            [(maximum_id, 0.0)],
        )
        invalid_records = {
            "negative ID"  : ("-1", "0"),
            "overflow ID"  : (str(1 << 64), "0"),
            "invalid ID"   : ("12x", "0"),
            "negative tag" : ("1", "-1"),
            "overflow tag" : ("1", str(1 << 32)),
            "invalid tag"  : ("1", "tag"),
        }
        for label, (record_id, tag) in invalid_records.items():
            with self.subTest(case=label):
                self._run(
                    "add",
                    str(self.database),
                    record_id,
                    tag,
                    "0,0",
                    succeeds = False,
                )
        self._assert_info(1)

        self._add(0, "2,4", tag=maximum_tag)
        expected = [f"{maximum_id}\t0", "0\t1"]
        built = self._cached_search("2,3", 2)
        self.assertEqual(built.stdout.splitlines(), expected)
        reopened = self._cached_search("2,3", 2)
        self.assertIn("graph_cache=hit", reopened.stderr)
        self.assertEqual(reopened.stdout.splitlines(), expected)

    def test_invalid_search_flags_are_rejected(self) -> None:
        self._add(1, "0,0")
        invalid_flags = (
            ["--unknown"],
            ["--ef"],
            ["--ef", "breadth"],
            ["--tag"],
            ["--tag", "-1"],
            ["--tag", str(1 << 32)],
        )
        for flags in invalid_flags:
            with self.subTest(flags=flags):
                self._run(
                    "search",
                    str(self.database),
                    "1",
                    "0,0",
                    *flags,
                    succeeds = False,
                )
        self._assert_info(1)

    def test_incomplete_tail_is_ignored_by_readers_and_removed_on_append(self) -> None:
        self._add(1, "1,0")
        valid_prefix = self.database.read_bytes()
        garbage      = b"\xd3\x19\xa7"
        with self.database.open("ab") as handle:
            handle.write(garbage)

        self._assert_info(1)
        self.assertEqual(self._search(1, "1,0"), [(1, 0.0)])
        self.assertEqual(self.database.read_bytes(), valid_prefix + garbage)

        clean_database = self.database.with_name("clean.vdb")
        self._run(
            "init",
            str(clean_database),
            "2",
        )
        self._add(
            1,
            "1,0",
            database = clean_database,
        )
        for database in (self.database, clean_database):
            self._add(
                2,
                "0,1",
                database = database,
            )

        self.assertEqual(self.database.stat().st_size, clean_database.stat().st_size)
        self._assert_info(2)
        self.assertEqual(self._search(2, "0,0"), [(1, 1.0), (2, 1.0)])

    def test_block_reads_validate_late_frames_and_keep_log_compatible(self) -> None:
        dimensions = 4096

        def checked(payload: bytes) -> bytes:
            return payload + struct.pack("<I", zlib.crc32(payload))

        def frame(id: int) -> bytes:
            return checked(struct.pack("<QIf", id, 7, float(id)) + bytes(4 * (dimensions - 1)))

        header = checked(struct.pack("<8sI", b"VDBLOG\x01\x00", dimensions))
        prefix = header + b"".join(frame(id) for id in range(1, 14))
        self.database.write_bytes(prefix + b"\x19\x27\x3a")
        info = self._run("info", str(self.database))
        self.assertEqual(info.stdout, f"dimensions={dimensions}\nrecords=13\n")

        query = "14" + ",0" * (dimensions - 1)
        self._add(14, query, tag=7)
        self.assertEqual(self.database.read_bytes(), prefix + frame(14))
        self.assertEqual(self._search(2, query, "--tag", "7"), [(14, 0.0), (13, 1.0)])

        damaged = bytearray(self.database.read_bytes())
        damaged[len(header) + 12 * len(frame(13)) + 12] ^= 1
        self.database.write_bytes(damaged)
        failed = self._run("search", str(self.database), "1", query, succeeds=False)
        self.assertIn("Invalid checksum in vector record 13.", failed.stderr)

    def test_complete_record_corruption_fails_without_partial_output(self) -> None:
        self._add(1, "1,0")
        corrupted      = bytearray(self.database.read_bytes())
        corrupted[-1] ^= 0x01
        self.database.write_bytes(corrupted)

        self._run(
            "info",
            str(self.database),
            succeeds = False,
        )
        self._run(
            "search",
            str(self.database),
            "1",
            "0,0",
            succeeds = False,
        )
        self._run(
            "add",
            str(self.database),
            "2",
            "0",
            "0,1",
            succeeds = False,
        )
        self.assertEqual(self.database.read_bytes(), bytes(corrupted))

    def test_log_rejects_nonfinite_components_with_valid_crc(self) -> None:
        header = self.database.read_bytes()
        for encoded in (0x7F800000, 0xFF800000, 0x7FC00001):
            with self.subTest(encoded=encoded):
                frame = struct.pack("<QIII", 1, 0, 0, encoded)
                self.database.write_bytes(header + frame + struct.pack("<I", zlib.crc32(frame)))
                result = self._run("info", str(self.database), succeeds=False)
                self.assertIn("Non-finite component in vector record 1.", result.stderr)

# endregion CLI Contract Tests


if __name__ == "__main__":
    unittest.main()
