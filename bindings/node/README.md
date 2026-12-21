# Vector DB for Node.js

Search documents or numeric vectors in a local file. The packaged Node-API addon includes the native engine and Blink-8M model. After installation you can search without a network connection.

## Install

Use `npm install vector-db` only for a version listed on npm under the [andrei-tara/vector-db repository](https://github.com/andrei-tara/vector-db). For the GitHub build, use the tarball instructions below.

### Install from a tarball

Use Node.js 18+ in a project with a `package.json`. Run `npm init -y` if you need one.
Download the universal Node.js tarball and its matching `UNIVERSAL-SDK-SHA256SUMS` from [GitHub Releases](https://github.com/andrei-tara/vector-db/releases). Verify the archive against the manifest before renaming it to `vector-db.tgz` in the project root.

```sh
npm pkg set dependencies.vector-db=file:./vector-db.tgz
npm install --offline --ignore-scripts --no-audit --no-fund
```

Keep the tarball at this path for reinstalls. A platform-specific archive works with the same commands on a matching machine. Verify those archives against `SDK-SHA256SUMS`.

## Search a collection

Save as `search.cjs` and run `node search.cjs`. IDs are JavaScript BigInts. Tags are numbers.

```javascript
const { DocumentCollection } = require("vector-db");
const path = "help.vdbcol";
const docs = require("node:fs").existsSync(path)
  ? new DocumentCollection(path)
  : DocumentCollection.create(path);
try {
  docs.upsert(101n, "Restore the database from a scheduled backup.", { tag: 7 });
  const [hit] = docs.search("restore", { k: 1, tag: 7 });
  console.log(hit.id, hit.passage);
} finally {
  docs.close();
}
```

Expect `101n Restore the database from a scheduled backup.` Run the example again to reopen the same file. For precomputed vectors, use the exported `VectorDB` class. TypeScript declarations ship in `index.d.ts`.

## Compatibility

The universal package supports Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. If the addon cannot load, check `node -p "process.platform + ' ' + process.arch"` and reinstall the matching archive. Keep the addon and its shared library together.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/packaging/v0.1.4-vector-db/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The package includes the MIT license for Blink-8M.
