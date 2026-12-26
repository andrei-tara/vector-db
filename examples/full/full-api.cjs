const assert = require("node:assert/strict");
const { mkdtempSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { DocumentCollection, VectorDB } = require("@andrei-tara/vector-db");

function documents(path) {
  const docs = DocumentCollection.open(path, { chunkTokens: 128 });
  try {
    docs.setAutoCompaction(1024 * 1024);
    docs.upsert(101n, "Old backup instructions.", { tag: 7 });
    docs.upsert(102n, "Update your billing address.", { tag: 8 });
    docs.upsert(101n, "Restore the database from a backup.", { tag: 7 });
    docs.delete(102n);
    const stats = docs.compact();
    console.log("Bytes reclaimed:", stats.beforeBytes - stats.afterBytes);
  } finally {
    docs.close();
  }

  const saved = DocumentCollection.open(path);
  try {
    const [hit] = saved.search("restore", { k: 1, tag: 7 });
    console.log("Document:", hit.id, hit.passage);
    assert.equal(hit.id, 101n);
    assert.deepEqual(saved.search("billing", { tag: 8 }), []);
  } finally {
    saved.close();
  }
}

function vectors(path) {
  const query = [1, 3];
  const db = VectorDB.open(path, { dimensions: 2 });
  try {
    db.add(1n, [1, 2], { tag: 7 });
    db.addBatch([2n, 3n], [[8, 9], [1, 3]], { tags: [7, 8] });
  } finally {
    db.closeWriter();
  }

  const store = VectorDB.open(path);
  try {
    console.log("Closest:", store.search(query, { k: 1 })[0].id); // 3n
    const rows = store.searchBatch([query, [8, 9]], { k: 1 });
    assert.deepEqual(rows.map(row => row[0].id), [3n, 2n]);
    const reader = store.readSession();
    try {
      console.log("Snapshot:", reader.info.dimensions, reader.info.records);
      store.add(4n, query, { tag: 7 });
      const options = { k: 1, tag: 7 };
      assert.equal(reader.search(query, options)[0].id, 1n);
      assert.equal(store.search(query, options)[0].id, 4n);
      console.log("After refresh:", reader.refresh().records);
      const [hit] = reader.search(query, options);
      console.log("Exact:", hit.id, hit.squaredDistance);
      assert.equal(hit.id, 4n);
    } finally {
      reader.close();
    }

    const index = store.readSession({ ef: 32, reorderGraph: true });
    try {
      const [hit] = index.search(query, { k: 1, tag: 7 });
      console.log("HNSW:", hit.id, hit.squaredDistance);
    } finally {
      index.close();
    }
  } finally {
    store.close();
  }
}

const folder = mkdtempSync(join(tmpdir(), "vector-db-"));
try {
  documents(join(folder, "help.vdbcol"));
  vectors(join(folder, "items.vdb"));
} finally {
  rmSync(folder, { recursive: true, force: true });
}
