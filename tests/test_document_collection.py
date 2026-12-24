"""Verify the editable native Blink-8M collection across SDKs."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

if os.environ.get("VDB_LIBRARY"):
    from vector_db import DocumentCollection, VectorDBError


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

    def test_open_or_create_preserves_existing_data(self):
        with self.assertRaises(ValueError):
            DocumentCollection.open(self.path, chunk_tokens=0)
        with DocumentCollection.open(self.path, chunk_tokens=32) as docs:
            docs.upsert(101, "Restore the database from a backup.")
        before = self.path.read_bytes()
        with DocumentCollection.open_or_create(self.path) as docs:
            self.assertEqual(docs.search("restore")[0].id, 101)
        self.assertEqual(self.path.read_bytes(), before)
        self.path.write_bytes(b"invalid collection")
        with self.assertRaises(VectorDBError):
            DocumentCollection.open(self.path)
        self.assertEqual(self.path.read_bytes(), b"invalid collection")

    @unittest.skipUnless(os.environ.get("VDB_NODE_ADDON"), "requires a Node-API build")
    def test_node_open_or_create(self):
        self.run_node("""
          const assert = require('node:assert/strict');
          const { DocumentCollection } = require('./bindings/node');
          const file = process.argv[1];
          assert.throws(() => DocumentCollection.open(file, { chunkTokens: 0 }), RangeError);
          const first = DocumentCollection.open(file, { chunkTokens: 32 });
          first.upsert(101, 'Restore a backup.');
          first.close();
          const second = DocumentCollection.openOrCreate(file);
          assert.equal(second.search('restore')[0].id, 101n);
          second.close();
        """)

    def test_chunk_offsets_duplicate_create_and_empty_input(self):
        text = ("Archive reports and monthly exports. " * 10) + "Café 東京. Restore the database backup."
        with DocumentCollection.create(self.path, chunk_tokens=12) as collection:
            self.assertEqual(collection.search("backup"), [])
            collection.upsert(1, text, tag=0)
            with self.assertRaises(VectorDBError):
                collection.upsert(1, "   ", tag=2)
            with self.assertRaises(ValueError):
                collection.upsert(1, "embedded\0NUL")
            with self.assertRaises(VectorDBError) as exists:
                DocumentCollection.create(self.path).close()
            self.assertEqual(exists.exception.status, 9)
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

    def test_compaction_removes_interrupted_tail_and_all_deleted_records(self):
        with DocumentCollection.create(self.path) as collection:
            collection.upsert(1, "Reset your account password.", tag=1)
            collection.delete(1)
            collection.upsert(2, "Restore the database backup.", tag=2)
        self.path.write_bytes(self.path.read_bytes()[:-7])
        before = self.path.stat().st_size
        with DocumentCollection(self.path) as collection:
            stats = collection.compact()
            self.assertEqual(stats.before_bytes, before)
            self.assertEqual(stats.after_bytes, self.path.stat().st_size)
            self.assertLess(stats.after_bytes, before)
            self.assertEqual(collection.search("database backup"), [])
            self.assertEqual(collection.compact().before_bytes, stats.after_bytes)
        with DocumentCollection(self.path) as reopened:
            self.assertEqual(reopened.search("password"), [])
            reopened.upsert(1, "Use a recovery code.", tag=1)
            self.assertEqual(reopened.search("recovery code")[0].id, 1)

    def test_compaction_leaves_corrupt_log_in_place(self):
        with DocumentCollection.create(self.path) as reader:
            reader.upsert(1, "Reset your account password.")
            with DocumentCollection(self.path) as writer:
                writer.upsert(1, "Use an account recovery code.")
            complete = self.path.read_bytes()
            damaged = complete[:-1] + bytes([complete[-1] ^ 1])
            self.path.write_bytes(damaged)
            with self.assertRaises(VectorDBError) as corrupt:
                reader.compact()
            self.assertEqual(corrupt.exception.status, 8)
            self.assertEqual(self.path.read_bytes(), damaged)

    @unittest.skipIf(os.name == "nt", "creating symlinks on Windows may require developer mode")
    def test_compaction_uses_the_collection_target_when_opened_through_a_symlink(self):
        with DocumentCollection.create(self.path) as db:
            db.upsert(4, "Restore the database backup.")
            db.upsert(4, "Restore the staging snapshot.")
            alias = self.path.with_name("alias.vdbcol")
            alias.symlink_to(self.path)
            with DocumentCollection(alias) as other:
                stats = other.compact()
                self.assertLess(stats.after_bytes, stats.before_bytes)
                self.assertEqual(self.path.stat().st_size, stats.after_bytes)
                self.assertTrue(alias.is_symlink())
                self.assertEqual(db.search("Restore the staging snapshot.")[0].squared_distance, 0.0)

    def test_automatic_compaction_checks_both_thresholds(self):
        with DocumentCollection.create(self.path) as db:
            db.set_auto_compaction(1)
            for id in range(3):
                db.upsert(id, "Recovery code alpha.")
            original = self.path.stat().st_size
            db.upsert(0, "Recovery code bravo.")
            grown = self.path.stat().st_size
            self.assertGreater(grown, original)
            db.upsert(1, "Recovery code gamma.")
            self.assertGreater(self.path.stat().st_size, grown)
            db.upsert(2, "Recovery code delta.")
            self.assertEqual(self.path.stat().st_size, original)
            self.assertEqual(db.search("Recovery code delta.")[0].id, 2)

            db.set_auto_compaction(original)
            db.upsert(0, "Recovery code alpha.")
            db.upsert(1, "Recovery code bravo.")
            db.upsert(2, "Recovery code gamma.")
            self.assertGreater(self.path.stat().st_size, original)
            db.set_auto_compaction(0)
            db.delete(1)
            db.delete(2)
            self.assertGreater(self.path.stat().st_size, original)
        with DocumentCollection(self.path) as reopened:
            self.assertEqual([hit.id for hit in reopened.search("recovery code")], [0])

    def test_compaction_batches_small_records_around_a_large_record(self):
        with DocumentCollection.create(self.path, chunk_tokens=1) as db:
            db.upsert(1, "Snapshot.")
            db.upsert(2, "Recovery " * 1100)
            db.upsert(3, "Database.")
            db.upsert(1, "Backup.")
            before = db.search("recovery")
            stats = db.compact()
            self.assertGreater(stats.after_bytes, 1024 * 1024)
            self.assertLess(stats.after_bytes, stats.before_bytes)
        with DocumentCollection(self.path) as reopened:
            self.assertEqual(reopened.search("recovery"), before)

    def test_write_survives_failed_automatic_compaction(self):
        with DocumentCollection.create(self.path) as db:
            db.set_auto_compaction(1)
            db.upsert(1, "Recovery code alpha.")
            before = self.path.stat().st_size
            alias = self.path.with_name("hardlink.vdbcol")
            os.link(self.path, alias)
            db.upsert(1, "Recovery code bravo.")
            self.assertGreater(self.path.stat().st_size, before)
            with self.assertRaises(VectorDBError):
                db.compact()
            self.assertEqual(db.search("Recovery code bravo.")[0].squared_distance, 0)
            alias.unlink()
            self.assertEqual(db.compact().after_bytes, before)

    @unittest.skipUnless(os.environ.get("VDB_NODE_ADDON"), "requires a Node-API build")
    def test_automatic_compaction_reloads_the_other_sdk(self):
        with DocumentCollection.create(self.path) as python:
            python.upsert(1, "Recovery code alpha.", tag=7)
            with DocumentCollection(self.path) as stale:
                self.run_node("""
                  const assert = require('node:assert/strict');
                  const { statSync } = require('node:fs');
                  const { DocumentCollection } = require('./bindings/node');
                  const path = process.argv[1];
                  const db = new DocumentCollection(path);
                  const size = statSync(path).size;
                  db.setAutoCompaction(0);
                  db.upsert(1, 'Recovery code bravo.', { tag: 7 });
                  assert.ok(statSync(path).size > size);
                  db.setAutoCompaction(1n);
                  db.upsert(1, 'Recovery code delta.', { tag: 8 });
                  assert.equal(statSync(path).size, size);
                  const before = db.search('Recovery code delta.', { tag: 8 });
                  assert.equal(before[0].squaredDistance, 0);
                  db.close();
                  const reopened = new DocumentCollection(path);
                  assert.deepEqual(reopened.search('Recovery code delta.', { tag: 8 }), before);
                  assert.deepEqual(reopened.search('Recovery code alpha.', { tag: 7 }), []);
                  reopened.close();
                """)
                self.assertEqual(stale.search("Recovery code delta.", tag=8)[0].squared_distance, 0)
                self.assertEqual(stale.search("Recovery code alpha.", tag=7), [])

    @unittest.skipUnless(os.environ.get("VDB_NODE_ADDON"), "requires a Node-API build")
    def test_cross_sdk_compaction_invalidates_live_replay_cursor(self):
        query = "Restore the database backup."
        with DocumentCollection.create(self.path) as writer:
            writer.upsert(9, "Old backup instruction.", tag=2)
            stale_size = self.path.stat().st_size
            with DocumentCollection(self.path) as stale:
                writer.delete(9)
                writer.upsert(2**64 - 1, query, tag=7)
                writer.upsert(8, "Review snapshot retention rules.", tag=7)
                writer.upsert(7, "Reset the account password.", tag=7)
                expected = writer.search(query, k=10, tag=7)
                self.run_node("""
                  const assert = require('node:assert/strict');
                  const { DocumentCollection } = require('./bindings/node');
                  const db = new DocumentCollection(process.argv[1]);
                  const query = 'Restore the database backup.';
                  const before = db.search(query, { tag: 7 });
                  assert.equal(before[0].id, 2n**64n - 1n);
                  const { beforeBytes, afterBytes } = db.compact();
                  assert.ok(beforeBytes > afterBytes);
                  assert.deepEqual(db.search(query, { tag: 7 }), before);
                  assert.deepEqual(db.search(query, { tag: 2 }), []);
                  db.close();
                  const reopened = new DocumentCollection(process.argv[1]);
                  assert.deepEqual(reopened.search(query, { tag: 7 }), before);
                  reopened.close();
                """)
                # The replacement is larger than the stale cursor. Observing
                # file length alone would replay from within a frame.
                self.assertGreater(self.path.stat().st_size, stale_size)
                self.assertEqual(stale.search(query, k=10, tag=7), expected)
                self.assertEqual(stale.search(query, tag=2), [])
                self.assertEqual(writer.search(query, k=10, tag=7), expected)
                stale.delete(8)
                stats = stale.compact()
                self.assertLess(stats.after_bytes, stats.before_bytes)
                self.assertEqual(writer.search(query, k=10, tag=7), [hit for hit in expected if hit.id != 8])
        self.run_node("""
          const assert = require('node:assert/strict');
          const { DocumentCollection } = require('./bindings/node');
          const db = new DocumentCollection(process.argv[1]);
          const ids = db.search('Restore the database backup.', { tag: 7 }).map(hit => hit.id);
          assert.deepEqual(ids, [2n**64n - 1n, 7n]);
          const stats = db.compact();
          assert.equal(stats.beforeBytes, stats.afterBytes);
          db.close();
        """)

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
