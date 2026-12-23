# Vector DB for Node.js

Search documents or numeric vectors in a local file. The packaged Node-API addon includes the native engine and Blink-8M model. After installation you can search without a network connection.

> **0.1.5 preview** — The commands below apply once the package is published. For the current release, use the [0.1.4 quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.4/docs/quickstart.md#nodejs-and-typescript).

## Install

Use Node.js 18 or newer. In a new project, run `npm init -y` first.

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

## Offline installation

On a connected machine, run `npm pack @andrei-tara/vector-db@0.1.5`. Transfer the resulting archive to the target project and run the following command.

```sh
npm install --offline --ignore-scripts --no-audit --no-fund ./andrei-tara-vector-db-0.1.5.tgz
```

Keep the tarball at this path for reinstalls.

## Compatibility

The universal package supports Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. If the addon cannot load, check `node -p "process.platform + ' ' + process.arch"` and reinstall the package for the Node.js runtime on that machine. Keep the addon and its shared library together.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/main/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The package includes the MIT license for Blink-8M.
