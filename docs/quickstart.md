# Quickstart

**v0.1.4 preview.** Use [locally built archives](sdk.md#build-release-archives)
for the examples on this branch. For published downloads and the original
package names, see the [v0.1.3 quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.3/docs/quickstart.md).
See [registry installation](sdk.md#registry-installation) for migration instructions.

Build a searchable help center with two documents. Ask how to restore a database and get back the backup instructions. Vector DB embeds the text locally with Blink-8M and saves it in a collection file. You can disconnect after installation.

## Install directly

Choose one SDK and follow its three steps in an empty directory. Each example uses the same data and query.

[Python 3.10+](#python) · [Node.js 18+ and TypeScript](#nodejs-and-typescript) · [Java 17+](#java)

To search existing files, use the [CLI](#cli). For an offline machine, [download the archives](#download-vector-db) first.

## Python

### 1. Install with pip

Use Python 3.10 or newer in a virtual environment. For faster vector search on CPython 3.11+, install the [platform wheel](#download-vector-db) labeled `cp311-abi3`. Place the wheel in the current directory. The universal wheel uses the portable ctypes adapter.

```sh
python -m pip install --no-index --find-links=. vector-db-py==0.1.4
```

### 2. Save as `search_docs.py`

```python
from pathlib import Path
from vector_db import DocumentCollection

path = Path("help.vdbcol")
open_docs = DocumentCollection if path.exists() else DocumentCollection.create
with open_docs(path) as docs:
    docs.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    docs.upsert(102, "Reset your password using your recovery email.", tag=8)

with DocumentCollection(path) as docs:
    hit, = docs.search("How do I restore a database backup?", k=1)
    print(hit.id, hit.passage)
    # 101 Restore the database from a scheduled backup.
```

### 3. Run the search

```sh
python search_docs.py
```

[Check the result](#understand-the-result) · [Edit a collection](sdk.md#editable-offline-document-collections)

## Node.js and TypeScript

### 1. Install with npm

Copy the universal tarball to your project directory. Use Node.js 18 or newer. Skip `npm init` if you already have a project.

```sh
npm init -y
npm install ./vector-db-0.1.4.tgz
```

### 2. Save as `search-docs.cjs`

```javascript
const { DocumentCollection } = require("vector-db");

const path = "help-node.vdbcol";
const docs = require("node:fs").existsSync(path)
  ? new DocumentCollection(path)
  : DocumentCollection.create(path);
try {
  docs.upsert(101n, "Restore the database from a scheduled backup.", { tag: 7 });
  docs.upsert(102n, "Reset your password using your recovery email.", { tag: 8 });
  const [hit] = docs.search("How do I restore a database backup?", { k: 1 });
  console.log(hit.id, hit.passage);
  // 101n Restore the database from a scheduled backup.
} finally {
  docs.close();
}
```

### 3. Run the search

```sh
node search-docs.cjs
```

[Check the result](#understand-the-result) · [TypeScript declarations](../bindings/node/index.d.ts)

## Java

### 1. Get the JAR

Use JDK 17 or newer. [Build the standalone JAR](../bindings/java/README.md) and place `vector-db-0.1.4-standalone.jar` beside `SearchDocs.java`. The JAR includes JNA, Blink-8M, and the native libraries for all four targets.

### 2. Save as `SearchDocs.java`

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import java.nio.file.Files;
import java.nio.file.Path;

class SearchDocs {
    public static void main(String[] args) {
        Path path = Path.of("help-java.vdbcol");
        try (var docs = Files.exists(path) ? new DocumentCollection(path) : DocumentCollection.create(path)) {
            docs.upsert(101, "Restore the database from a scheduled backup.", 7);
            docs.upsert(102, "Reset your password using your recovery email.", 8);
        }
        try (var docs = new DocumentCollection(path)) {
            var hit = docs.search("How do I restore a database backup?", 1).get(0);
            System.out.println(hit.id() + " " + hit.passage());
            // 101 Restore the database from a scheduled backup.
        }
    }
}
```

### 3. Run the search

```sh
java --enable-native-access=ALL-UNNAMED -cp vector-db-0.1.4-standalone.jar SearchDocs.java
```

[Check the result](#understand-the-result) · [Use Maven or Gradle locally](../bindings/java/README.md)

## Understand the result

```text
101 Restore the database from a scheduled backup.
```

Node.js prints `101n` because IDs are BigInts. The ID identifies the document you added. The passage is the part that best matches your question. The search asks for one result, so the password instructions stay out of the output.

**Try a different question.** Replace the query with `How do I reset my password?` and rerun the same command. Expect document `102`.

**Keep your data.** Each example reopens its `.vdbcol` file on later runs. An upsert replaces the text and tag for an existing ID, so repeating the example keeps two documents. Remove the two upserts to query the saved data without rewriting it.

**Filter by tag.** To search only backup instructions, use one of these calls inside the open collection.

| SDK | Search within tag 7 |
| --- | --- |
| Python | `docs.search("restore", k=1, tag=7)` |
| Node.js | `docs.search("restore", { k: 1, tag: 7 })` |
| Java | `docs.search("restore", 1, 7)` |

Next, [update or delete documents](sdk.md#editable-offline-document-collections), [search your own vectors](usage.md#command-line), or [use passages in a local RAG app](local-rag.md).

## CLI

Extract the [CLI archive for your platform](#download-vector-db) and open a terminal in the extracted directory. Run a query against the included examples.

```sh
./vector-db search-docs --builtin 1 128 "How does a database recover after an incomplete log write?" examples/recovery.txt examples/planner.txt
```

On Windows, use `.\vector-db.exe` in the same command. The first result points to `examples/recovery.txt` and includes its matching passage and byte range. The `--builtin` flag selects the bundled model, `1` asks for one result, and `128` sets the maximum passage size in WordPiece tokens.

To search the same files repeatedly, create a snapshot at a new path and reopen it for queries.

```sh
./vector-db index-docs manual.vdbdoc --builtin 128 examples/recovery.txt examples/planner.txt
./vector-db search-doc-index manual.vdbdoc --builtin 1 "When does the query planner choose HNSW?"
```

The second query returns the planner passage. Replace the examples with your own UTF-8 files when ready. [CLI text search guide](native-text-search.md)

## Download Vector DB

Use the universal Python wheel or Node.js tarball. Each covers all four targets below and selects the bundled native library automatically. Both archives are about 137 MiB. `UNIVERSAL-SDK-SHA256SUMS` · [Build the universal archives](sdk.md#build-release-archives)

For the CLI or a smaller SDK download, choose the matching build target. The macOS CLI and SDKs contain both Apple Silicon and Intel code. The Linux binaries require glibc 2.28 or newer.

| Platform | CLI | CPython 3.11+ wheel | Node.js tarball |
| --- | --- | --- | --- |
| Windows x64 | ZIP | win_amd64 | windows-x64 |
| macOS Universal | tar.gz | universal2 | macos-universal |
| Linux x64 | tar.gz | manylinux x86_64 | linux-x64-gnu |
| Linux ARM64 | tar.gz | manylinux aarch64 | linux-arm64-gnu |

For Python 3.10 or other interpreters, use the universal wheel or the smaller `py3-none` wheel for your platform.

Compare the SHA-256 of your download with its entry in SHA256SUMS for the CLI or SDK-SHA256SUMS for the platform-specific SDKs. Pass the file path to `shasum -a 256` on macOS, `sha256sum` on Linux, or `Get-FileHash -Algorithm SHA256` in PowerShell.

For Java, use the [standalone JAR](#java) on all four platforms.

### Offline Python installation

From the directory containing the wheel, run the following command. pip selects the compatible wheel.

```sh
python -m pip install --no-index --no-deps --find-links=. vector-db-py==0.1.4
```

### Offline Node.js installation

Copy the universal tarball to your Node.js project directory and install offline.

```sh
npm install --offline --ignore-scripts --no-audit --no-fund ./vector-db-0.1.4.tgz
```

To use a platform-specific tarball instead, save it as `vector-db.tgz`. Run `npm pkg set dependencies.vector-db=file:./vector-db.tgz`, then run `npm install --offline --ignore-scripts --no-audit --no-fund`. This gives both packages the same import name in the application.
