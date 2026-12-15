"""Exercise the public embedded SDK and the shared Python/Node file format."""

from array import array
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

if os.environ.get("VDB_LIBRARY"):
    from vector_db_native import DatabaseInfo, SearchHit, VectorDB, VectorDBError


@unittest.skipUnless(os.environ.get("VDB_LIBRARY"), "requires the shared SDK build")
class NativeSDKTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="vector-db-sdk-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "embeddings-é-日本.vdb"
        self.db = VectorDB(self.path)
        self.db.create(dimensions=2)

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
          assert.equal(reader.search([3, 0], { k: 1 }).at(0).id, 10n);
          assert.equal(reader.refresh().records, 3);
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
            self.assertEqual(reader.refresh().records, 3)
            self.assertEqual(reader.search([3, 0], k=1), [SearchHit(9007199254740993, 0)])
