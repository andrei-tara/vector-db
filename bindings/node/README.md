# Vector DB for Node.js

Search text or numeric vectors in a local file from JavaScript or TypeScript. The npm package includes TypeScript declarations, the native Node-API addon and Blink-8M for offline text search.

Use `DocumentCollection` for text and `VectorDB` for vectors you already have. Store them in separate files.

[Complete API example](#complete-api-example) · [Supported platforms](#compatibility) · [Using 0.1.4?](https://github.com/andrei-tara/vector-db/blob/v0.1.4/docs/quickstart.md#nodejs-and-typescript)

## Install

Use Node.js 18 or later. In an empty project directory, run `npm init -y` first.

```sh
npm install @andrei-tara/vector-db@0.1.5
```

## Search a collection

Save as `search.cjs` and run `node search.cjs`. The `n` in `101n` makes the ID a BigInt. The numeric tag limits the search to group 7.

```javascript
const { DocumentCollection } = require("@andrei-tara/vector-db");
const docs = DocumentCollection.openOrCreate("help.vdbcol");
try {
  docs.upsert(101n, "Restore the database from a scheduled backup.", { tag: 7 });
  const [hit] = docs.search("restore", { k: 1, tag: 7 });
  console.log(hit.id, hit.passage);
} finally {
  docs.close();
}
```

Expect `101n Restore the database from a scheduled backup.` Run the example again to reopen the same file. For precomputed vectors, use the exported `VectorDB` class. TypeScript declarations ship in `index.d.ts`.

For ES modules and TypeScript, use `import { DocumentCollection } from "@andrei-tara/vector-db"`. Use `DocumentCollection.create(path)` to require a new file or `new DocumentCollection(path)` to require an existing one.

## Search numeric vectors

Start with a new file. Each row has two coordinates. To run the example again, skip the batch insertion because vector IDs must be unique.

```javascript
const { VectorDB } = require("@andrei-tara/vector-db");
const db = VectorDB.openOrCreate("items.vdb", { dimensions: 2 });
try {
  db.addBatch([1n, 2n], [[1, 2], [8, 9]]);
  const [hit] = db.search([1, 3], { k: 1 });
  console.log(hit.id, hit.squaredDistance); // 1n 1
} finally {
  db.close();
}
```

Opening an existing file validates its contents and dimensions. Each `db.search()` loads a fresh snapshot and searches it exactly. For repeated queries, reuse a reader from `db.readSession()` and close it when finished.

For batch writes, `db.addBatch(ids, rows, { tags })` accepts ordinary rows or one row-major `Float32Array`. Keep inputs unchanged until the call returns. Use `reader.refresh()` to see new writes in an existing vector read session.

The SDK runs synchronously. For a server, move long searches and writes to a worker thread to keep the event loop responsive.

## Complete API example

Run this example as often as you like. It uses temporary files and cleans them up on exit. First it edits and compacts a collection, then reopens it and retrieves document 101. Next it inserts three vectors, opens a snapshot and adds a fourth vector. With tag 7, the reader returns ID 1 before refresh and ID 4 afterward. HNSW also returns ID 4 at squared distance zero.

### JavaScript

Save as `full-api.cjs` in your npm project and run `node full-api.cjs`.

```javascript
const assert = require("node:assert/strict");
const { mkdtempSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { DocumentCollection, VectorDB } = require("@andrei-tara/vector-db");

function documents(path) {
  const docs = DocumentCollection.create(path, { chunkTokens: 128 });
  try {
    docs.setAutoCompaction(1024 * 1024);
    docs.upsert(101n, "Old backup instructions.", { tag: 7 });
    docs.upsert(102n, "Reset your password.", { tag: 8 });
    docs.upsert(101n, "Restore the database from a backup.", { tag: 7 });
    docs.delete(102n);
    const stats = docs.compact();
    console.log("Bytes reclaimed:", stats.beforeBytes - stats.afterBytes);
  } finally {
    docs.close();
  }

  const saved = DocumentCollection.openOrCreate(path);
  try {
    const [hit] = saved.search("restore", { k: 1, tag: 7 });
    console.log("Document:", hit.id, hit.passage);
    assert.equal(hit.id, 101n);
    assert.deepEqual(saved.search("password", { tag: 8 }), []);
  } finally {
    saved.close();
  }
}

function vectors(path) {
  const query = [1, 3];
  const db = new VectorDB(path);
  db.create({ dimensions: 2 });
  try {
    db.add(1n, [1, 2], { tag: 7 });
    db.addBatch([2n, 3n], [[8, 9], [1, 3]], { tags: [7, 8] });
  } finally {
    db.closeWriter();
  }

  const store = VectorDB.openOrCreate(path, { dimensions: 2 });
  try {
    console.log("Closest:", store.search(query, { k: 1 })[0].id); // 3n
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
```

### TypeScript

Save as `full-api.cts` in your npm project. This version uses typed results and a flat vector batch.

```sh
npm install --save-dev typescript@5 @types/node@18
npx tsc full-api.cts --strict --target es2020 --module node16 --types node --outDir dist
node dist/full-api.cjs
```

```typescript
import { strict as assert } from "node:assert";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DocumentCollection, VectorDB } from "@andrei-tara/vector-db";
import type { CompactionStats, DatabaseInfo, DocumentHit, ReadSession,
              SearchHit, SearchOptions } from "@andrei-tara/vector-db";

function documents(path: string): void {
  const docs = DocumentCollection.create(path, { chunkTokens: 128 });
  try {
    docs.setAutoCompaction(1024 * 1024);
    docs.upsert(101n, "Old backup instructions.", { tag: 7 });
    docs.upsert(102n, "Reset your password.", { tag: 8 });
    docs.upsert(101n, "Restore the database from a backup.", { tag: 7 });
    docs.delete(102n);
    const stats: CompactionStats = docs.compact();
    console.log("Bytes reclaimed:", stats.beforeBytes - stats.afterBytes);
  } finally {
    docs.close();
  }

  const saved = DocumentCollection.openOrCreate(path);
  try {
    const hits: DocumentHit[] = saved.search("restore", { k: 1, tag: 7 });
    const hit = hits[0];
    assert(hit && hit.id === 101n);
    console.log("Document:", hit.id, hit.passage);
    assert.deepEqual(saved.search("password", { tag: 8 }), []);
  } finally {
    saved.close();
  }
}

function vectors(path: string): void {
  const query = new Float32Array([1, 3]);
  const db = new VectorDB(path);
  db.create({ dimensions: 2 });
  try {
    db.add(1n, [1, 2], { tag: 7 });
    // Two contiguous rows, two coordinates per row.
    db.addBatch([2n, 3n], new Float32Array([8, 9, 1, 3]), { tags: [7, 8] });
  } finally {
    db.closeWriter();
  }

  const store = VectorDB.openOrCreate(path, { dimensions: 2 });
  const options: SearchOptions = { k: 1, tag: 7 };
  try {
    console.log("Closest:", store.search(query, { k: 1 })[0]?.id);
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
```

## Offline installation

On a connected machine, run `npm pack @andrei-tara/vector-db@0.1.5`. Transfer the resulting archive to the target project and run the following command.

```sh
npm install --offline --ignore-scripts --no-audit --no-fund ./andrei-tara-vector-db-0.1.5.tgz
```

Keep the tarball at this path for reinstalls. The package needs no post-install download.

## Compatibility

The universal package supports Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. If the addon cannot load, check `node -p "process.platform + ' ' + process.arch"` and reinstall the package for the Node.js runtime on that machine. Keep the addon and its shared library together.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/main/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The package includes the MIT license for Blink-8M.
