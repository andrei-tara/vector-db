import { strict as assert } from "node:assert";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DocumentCollection, VectorDB } from "@andrei-tara/vector-db";
import type { CompactionStats, DatabaseInfo, DocumentHit, ReadSession,
              SearchHit, SearchOptions } from "@andrei-tara/vector-db";

function documents(path: string): void {
  const docs = DocumentCollection.open(path, { chunkTokens: 128 });
  try {
    docs.setAutoCompaction(1024 * 1024);
    docs.upsert(101n, "Old backup instructions.", { tag: 7 });
    docs.upsert(102n, "Update your billing address.", { tag: 8 });
    docs.upsert(101n, "Restore the database from a backup.", { tag: 7 });
    docs.delete(102n);
    const stats: CompactionStats = docs.compact();
    console.log("Bytes reclaimed:", stats.beforeBytes - stats.afterBytes);
  } finally {
    docs.close();
  }

  const saved = DocumentCollection.open(path);
  try {
    const hits: DocumentHit[] = saved.search("restore", { k: 1, tag: 7 });
    const hit = hits[0];
    assert(hit && hit.id === 101n);
    console.log("Document:", hit.id, hit.passage);
    assert.deepEqual(saved.search("billing", { tag: 8 }), []);
  } finally {
    saved.close();
  }
}

function vectors(path: string): void {
  const query = new Float32Array([1, 3]);
  const db = VectorDB.open(path, { dimensions: 2 });
  try {
    db.add(1n, [1, 2], { tag: 7 });
    // Two contiguous rows, two coordinates per row.
    db.addBatch([2n, 3n], new Float32Array([8, 9, 1, 3]), { tags: [7, 8] });
  } finally {
    db.closeWriter();
  }

  const store = VectorDB.open(path);
  const options: SearchOptions = { k: 1, tag: 7 };
  try {
    console.log("Closest:", store.search(query, { k: 1 })[0]?.id);
    const rows: SearchHit[][] = store.searchBatch([query, [8, 9]], { k: 1 });
    assert.deepEqual(rows.map(row => row[0]?.id), [3n, 2n]);
    const reader: ReadSession = store.readSession();
    try {
      const info: DatabaseInfo = reader.info;
      console.log("Snapshot:", info.dimensions, info.records);
      store.add(4n, query, { tag: 7 });
      assert.equal(reader.search(query, options)[0]?.id, 1n);
      assert.equal(store.search(query, options)[0]?.id, 4n);
      console.log("After refresh:", reader.refresh().records);
      const hits: SearchHit[] = reader.search(query, options);
      assert.equal(hits[0]?.id, 4n);
      console.log("Exact:", hits[0]?.id, hits[0]?.squaredDistance);
    } finally {
      reader.close();
    }

    const index = store.readSession({ ef: 32, reorderGraph: true });
    try {
      const [hit] = index.search(query, options);
      console.log("HNSW:", hit?.id, hit?.squaredDistance);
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
