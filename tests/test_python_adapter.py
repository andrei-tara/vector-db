"""Integration tests for the Python adapter and the native CLI."""

import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bindings.python.vector_db_cli import DatabaseInfo, ReadSession, SearchHit, VectorDB, VectorDBError


class AdapterLocationTests(unittest.TestCase):
    def test_default_binary_is_in_repository_build_directory(self):
        with patch.dict(os.environ):
            os.environ.pop("VECTOR_DB_BIN", None)
            db = VectorDB("unused.vdb")
        binary = "vector-db.exe" if os.name == "nt" else "vector-db"
        self.assertEqual(db.binary, Path(__file__).resolve().parents[1] / "build" / binary)


class PythonAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory(prefix="vector db adapter ")
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name) / "vectors.vdb"
        self.db = VectorDB(self.path)
        self.db.create(dimensions=2)

    def test_create_add_reopen_and_search(self) -> None:
        self.db.add(10, [1, 0], tag=7)
        self.db.add(20, [0, 1], tag=8)
        reopened = VectorDB(self.path)

        self.assertEqual(reopened.info(), DatabaseInfo(dimensions=2, records=2))
        self.assertEqual(reopened.search([1, 0], k=2), [
            SearchHit(id=10, squared_distance=0),
            SearchHit(id=20, squared_distance=2),
        ])
        self.assertEqual(reopened.search([1, 0], k=2, tag=8),
                         [SearchHit(id=20, squared_distance=2)])

    def test_batch_uses_hnsw_and_preserves_empty_results(self) -> None:
        self.db.add(10, [1, 0], tag=7)
        self.db.add(20, [0, 1], tag=7)
        queries = [[1, 0], [0, 1], [1, 0]]

        self.assertEqual(self.db.search_many(iter(queries), k=1, ef=16), [
            [SearchHit(id=10, squared_distance=0)],
            [SearchHit(id=20, squared_distance=0)],
            [SearchHit(id=10, squared_distance=0)],
        ])
        self.assertEqual(self.db.search_many(queries, k=1, tag=99, ef=16),
                         [[], [], []])
        self.assertEqual(self.db.search_many([], k=1), [])

    def test_policy_and_engine_errors(self) -> None:
        self.db.add(10, [1, 0])
        self.db.add(20, [0, 1])
        policy = self.path.with_suffix(".policy")
        policy.write_text("VDBPLAN1\n2 2 1 0.95\n0 0 0 0 0 0 0 2\n", encoding="ascii")
        self.assertEqual(self.db.search([0, 1], k=1, policy=policy),
                         [SearchHit(id=20, squared_distance=0)])
        with self.assertRaisesRegex(ValueError, "either ef or policy"):
            self.db.search([0, 1], ef=16, policy=policy)
        with self.assertRaisesRegex(ValueError, "finite"):
            self.db.search([float("inf"), 0])
        with self.assertRaisesRegex(VectorDBError, "already exists"):
            self.db.add(10, [0, 1])
        with self.assertRaisesRegex(VectorDBError, "finite float32"):
            self.db.search([1, 2, 3])

    def test_read_session_reuses_snapshot_and_refreshes_after_append(self) -> None:
        self.db.add(10, [1, 0], tag=7)
        self.db.add(20, [0, 1], tag=8)
        for future_id, flags in enumerate(({}, {"ef": 16}), start=30):
            with self.subTest(flags=flags), self.db.read_session(k=2, tag=7, **flags) as read:
                self.assertEqual(read.info, self.db.info())
                self.assertEqual(read.search([1, 0]), self.db.search([1, 0], k=2, tag=7, **flags))
                previous = read.search([5, 0])
                self.db.add(future_id, [5, 0], tag=7)
                self.assertEqual(read.search([5, 0]), previous)
                self.assertEqual(read.refresh(), self.db.info())
                self.assertEqual(read.search([5, 0]), self.db.search([5, 0], k=2, tag=7, **flags))
                self.assertIn(future_id, [hit.id for hit in read.search([5, 0])])
            read.close()
            with self.assertRaisesRegex(VectorDBError, "session is closed"):
                read.search([5, 0])

    def test_read_session_retains_snapshot_when_refresh_or_query_fails(self) -> None:
        self.db.add(10, [1, 0])
        with self.db.read_session(k=1, ef=16) as read:
            expected = read.search([1, 0])
            with self.assertRaisesRegex(VectorDBError, "finite float32"):
                read.search([1, 2, 3])
            self.assertEqual(read.search([1, 0]), expected)

            contents = self.path.read_bytes()
            self.path.write_bytes(contents[:-1] + bytes([contents[-1] ^ 1]))
            with self.assertRaisesRegex(VectorDBError, "Invalid checksum"):
                read.refresh()
            self.assertEqual(read.info, DatabaseInfo(dimensions=2, records=1))
            self.assertEqual(read.search([1, 0]), expected)
            self.path.write_bytes(contents)
            self.assertEqual(read.refresh(), self.db.info())

    def test_reordered_snapshot_survives_append_and_refresh(self) -> None:
        self.db.add(10, [1, 0], tag=7)
        self.db.add(20, [0, 1], tag=7)
        flags = ["--tag", "7", "--ef", "16", "--reorder-graph"]
        self.db._run("search", "1", "2,0", *flags)
        with ReadSession(self.db, k=1, flags=flags) as read:
            previous = read.search([2, 0])
            self.db.add(30, [2, 0], tag=7)
            self.assertEqual(self.db._run("search", "1", "2,0", *flags), "30\t0\n")
            self.assertEqual(read.info, DatabaseInfo(dimensions=2, records=2))
            self.assertEqual(read.search([2, 0]), previous)
            self.assertEqual(read.refresh(), DatabaseInfo(dimensions=2, records=3))
            self.assertEqual(read.search([2, 0]), [SearchHit(id=30, squared_distance=0)])

    def test_read_session_handles_empty_snapshot_and_policy_reload(self) -> None:
        policy = self.path.with_suffix(".policy")
        policy.write_text("VDBPLAN1\n2 2 2 0.95\n0 0 0 0 0 0 0 2\n", encoding="ascii")
        with self.db.read_session(k=2, policy=policy) as read:
            self.assertEqual(read.search([0, 0]), [])
            self.db.add(10, [1, 0])
            self.db.add(20, [0, 1])
            self.assertEqual(read.search([0, 0]), [])
            self.assertEqual(read.refresh(), DatabaseInfo(dimensions=2, records=2))
            self.assertEqual(read.search([0, 0]), self.db.search([0, 0], k=2, policy=policy))

    @unittest.skipUnless(hasattr(signal, "SIGSTOP"), "requires POSIX process signals")
    def test_read_session_timeout_closes_worker(self) -> None:
        self.db.timeout = 1
        with self.db.read_session() as read:
            read._process.send_signal(signal.SIGSTOP)
            with self.assertRaisesRegex(VectorDBError, "timed out"):
                read.search([1, 0])
            self.assertIsNotNone(read._process.poll())
            with self.assertRaisesRegex(VectorDBError, "session is closed"):
                read.refresh()
