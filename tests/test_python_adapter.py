"""Integration tests for the Python adapter and the native CLI."""

import tempfile
import unittest
from pathlib import Path

from vector_db import DatabaseInfo, SearchHit, VectorDB, VectorDBError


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
