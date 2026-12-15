"""Verify the editable native Blink-8M collection across SDKs."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

if os.environ.get("VDB_LIBRARY"):
    from vector_db_native import DocumentCollection, VectorDBError


@unittest.skipUnless(os.environ.get("VDB_LIBRARY"), "requires the shared SDK build")
class DocumentCollectionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="vector-db-collection-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "help-é-日本.vdbcol"

    def run_node(self, script):
        result = subprocess.run(
            [os.environ["VDB_NODE_EXECUTABLE"], "-e", script, str(self.path)],
            capture_output=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_chunk_offsets_duplicate_create_and_empty_input(self):
        text = ("Archive reports and monthly exports. " * 10) + "Café 東京. Restore the database backup."
        with DocumentCollection.create(self.path, chunk_tokens=12) as collection:
            self.assertEqual(collection.search("backup"), [])
            collection.upsert(1, text, tag=0)
            with self.assertRaises(VectorDBError):
                collection.upsert(1, "   ", tag=2)
            with self.assertRaises(ValueError):
                collection.upsert(1, "embedded\0NUL")
            with self.assertRaises(VectorDBError):
                DocumentCollection.create(self.path).close()
            hits = collection.search("Restore the database backup.", tag=0)
            self.assertEqual(len(hits), 1)
            self.assertGreater(hits[0].byte_start, 0)
            self.assertEqual(text.encode()[hits[0].byte_start:hits[0].byte_end].decode(), hits[0].passage)
            self.assertEqual(collection.search("backup", tag=2), [])
        with DocumentCollection(self.path) as reopened:
            self.assertEqual(reopened.search("Restore the database backup.", tag=0), hits)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            reopened.delete(1)

    def test_interrupted_append_and_corruption(self):
        with DocumentCollection.create(self.path) as collection:
            collection.upsert(1, "Restart the application.", tag=1)
            before = self.path.read_bytes()
            collection.upsert(2, "Restore the database backup.", tag=2)
        complete = self.path.read_bytes()
        self.path.write_bytes(complete[:-7])
        with DocumentCollection(self.path) as collection:
            self.assertEqual(collection.search("Restore the database backup.", tag=2), [])
            collection.upsert(3, "Recover a deleted project.", tag=3)
        self.assertEqual(self.path.read_bytes()[:len(before)], before)
        with DocumentCollection(self.path) as reopened:
            self.assertEqual(reopened.search("Restore the database backup.", tag=2), [])
            self.assertEqual(reopened.search("Recover a deleted project.", tag=3)[0].id, 3)
        persisted = self.path.read_bytes()
        self.path.write_bytes(persisted[:-1] + bytes([persisted[-1] ^ 1]))
        with self.assertRaises(VectorDBError) as corrupt:
            DocumentCollection(self.path).close()
        self.assertEqual(corrupt.exception.status, 8)

    @unittest.skipUnless(os.environ.get("VDB_NODE_ADDON"), "requires a Node-API build")
    def test_python_and_node_edit_filter_and_reopen(self):
        large_id = 2**64 - 1
        with DocumentCollection.create(self.path) as python:
            python.upsert(large_id, "Restore the database backup.", tag=10)
            python.upsert(2, "Reset your account password by email.", tag=20)
            python.upsert(3, "Set the backup retention period.", tag=30)
            python.upsert(4, "Check the status of a data export.", tag=40)
            self.run_node("""
              const assert = require('node:assert/strict');
              const { DocumentCollection } = require('./bindings/node');
              const db = new DocumentCollection(process.argv[1]);
              const query = 'Restore the database backup.';
              assert.deepEqual(db.search(query, { tag: 10 }), [{
                id: 2n**64n - 1n, tag: 10, squaredDistance: 0,
                byteStart: 0, byteEnd: query.length, passage: query
              }]);
              assert.equal(db.search(query, { tag: 20 })[0].id, 2n);
              db.upsert(2, 'Recover your account with a recovery code.', { tag: 21 });
              db.delete(3);
              db.close();
              const reopened = new DocumentCollection(process.argv[1]);
              assert.deepEqual(reopened.search('backup retention', { tag: 30 }), []);
              assert.equal(reopened.search('recovery code', { tag: 21 })[0].id, 2n);
              reopened.close();
            """)
            self.assertEqual(python.search("backup retention", tag=30), [])
            self.assertEqual(python.search("account password", tag=20), [])
            self.assertEqual(python.search("recovery code", tag=21)[0].id, 2)
            python.upsert(large_id, "Restore the snapshot to a staging database.", tag=11)
            python.delete(4)
            python.delete(4)

        self.run_node("""
          const assert = require('node:assert/strict');
          const { DocumentCollection } = require('./bindings/node');
          const db = new DocumentCollection(process.argv[1]);
          assert.deepEqual(db.search('backup', { tag: 10 }), []);
          assert.deepEqual(db.search('data export', { tag: 40 }), []);
          const hit = db.search('Restore the snapshot to a staging database.', { tag: 11 })[0];
          assert.equal(hit.id, 2n**64n - 1n);
          assert.equal(hit.squaredDistance, 0);
          db.close();
        """)
        with DocumentCollection(self.path) as final:
            hits = final.search("database backup", k=10)
            self.assertEqual({hit.id for hit in hits}, {large_id, 2})
            self.assertEqual({hit.tag for hit in hits}, {11, 21})
