# Quickstart

Use PyPI for Python, npm for Node.js and Maven Central for Java. Download the CLI from
the [GitHub release](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.7).
Check [delivery status](package-delivery.md) for versions and supported platforms.

Build a searchable help center with two documents. Ask how to restore a database and get back the backup instructions. Vector DB embeds the text locally with Blink-8M and saves it in a collection file. You can disconnect after installation.

These instructions and the [complete API examples](../examples/full/README.md) use 0.1.7. For version 0.1.6, see the [previous quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.6/docs/quickstart.md).

The [new filter fallback](sdk.md#search-with-selective-tags) is optional. Python 3.10 uses the ctypes adapter. The native Python extension requires CPython 3.11 or newer.

## Install directly

Choose one SDK and follow its three steps in an empty directory. Each example uses the same data and query.

[Python 3.10+](#python) · [Node.js 18+ and TypeScript](#nodejs-and-typescript) · [Java 17+](#java)

To search existing files, use the [CLI](#cli). For an offline machine, [download the archives](#download-vector-db) first.

## Python

### 1. Install with pip

In a virtual environment on **Python 3.11 or newer**, run the following command.
On compatible CPython builds, pip selects the native extension.

```sh
python -m pip install vector-db-py==0.1.7
```

On **Python 3.10**, use the PyPI release page for 0.1.7. The index lists
3.11+ for every file, but the `py3-none` wheels support 3.10. This command
lets pip select the correct platform wheel and check its own metadata.

```sh
python -m pip install --no-index --find-links https://pypi.org/project/vector-db-py/0.1.7/ vector-db-py==0.1.7
```

If your network blocks the release page, [install the wheel locally](#offline-python-installation).

### 2. Save as `search_docs.py`

```python
from pathlib import Path
from vector_db import DocumentCollection

path = Path("help.vdbcol")
collection = DocumentCollection(path) if path.exists() else DocumentCollection.create(path)
with collection as docs:
    docs.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    docs.upsert(102, "Reset your password using your recovery email.", tag=8)

with DocumentCollection(path) as docs:
    hit = docs.search("How do I restore a database backup?", k=1)[0]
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

Use Node.js 18 or newer. Skip `npm init -y` if your project already has a `package.json`.

```sh
npm init -y
npm install @andrei-tara/vector-db@0.1.7
```

The [npm package](https://www.npmjs.com/package/@andrei-tara/vector-db) includes the native libraries, model and TypeScript declarations. For disconnected machines, see [offline installation](#offline-nodejs-installation).

### 2. Save as `search-docs.cjs`

```javascript
const { DocumentCollection } = require("@andrei-tara/vector-db");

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

### 1. Resolve the library from Maven Central

Use JDK 17+ and Gradle 8.13. In an empty directory, create an empty `settings.gradle` and save this as `build.gradle`. Existing projects can use the [Maven XML or Gradle dependency](https://github.com/andrei-tara/vector-db/blob/v0.1.7/bindings/java/README.md#install-from-maven-central) directly.

```groovy
plugins { id 'application' }
repositories { mavenCentral() }
dependencies { implementation 'io.github.andrei-tara:vector-db:0.1.7' }
application { mainClass = 'SearchDocs' }
```

### 2. Save as `src/main/java/SearchDocs.java`

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import java.nio.file.Files;
import java.nio.file.Path;

public class SearchDocs {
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
gradle run
```

[Check the result](#understand-the-result) · [Standalone JAR](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.7)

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

Choose the [v0.1.7 release assets](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.7)
for the CLI and offline SDKs. For Node.js 0.1.7, [use npm](#nodejs-and-typescript). For Python 0.1.7, [download the matching PyPI wheel](https://pypi.org/project/vector-db-py/0.1.7/#files).
For Java 0.1.7, [use Maven Central](#java). The [standalone JAR](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.7) includes JNA.

| Platform | CLI | Python wheel platform | Node.js tarball |
| --- | --- | --- | --- |
| Windows x64 | ZIP | win_amd64 | windows-x64 |
| macOS Universal | tar.gz | universal2 | macos-universal |
| Linux x64 | tar.gz | manylinux x86_64 | linux-x64-gnu |
| Linux ARM64 | tar.gz | manylinux aarch64 | linux-arm64-gnu |

Use macOS 11+ or Linux with glibc 2.28+. For GitHub releases match the **original filename**
against `SHA256SUMS` for CLI archives, `SDK-SHA256SUMS` for platform SDKs,
`UNIVERSAL-SDK-SHA256SUMS` for universal Python and Node.js archives, or
`JAVA-SDK-SHA256SUMS` for the standalone JAR. For PyPI, use the wheel's file details.
Run `shasum -a 256 FILE` on macOS, `sha256sum FILE` on Linux or
`Get-FileHash FILE -Algorithm SHA256` in PowerShell. Stop if the SHA-256 values differ.

### Offline Python installation

For Python 3.11 or newer, use a connected machine with the same OS, architecture and Python version. Run
`python -m pip download --only-binary=:all: --no-deps vector-db-py==0.1.7`.

For Python 3.10, pip skips version 0.1.7 during index resolution because the index lists Python 3.11 as the minimum. Download the matching platform-specific `py3-none` wheel from the [release files](https://pypi.org/project/vector-db-py/0.1.7/#files) and verify its SHA-256. The wheel itself supports Python 3.10 via ctypes. Choose the file for your operating system and CPU from the platform table above.

Put the verified wheel in an empty directory on the target machine. From that directory, run the following command.

```sh
python -m pip install --no-index --no-deps --find-links=. vector-db-py==0.1.7
```

### Offline Node.js installation

Run `npm pack @andrei-tara/vector-db@0.1.7` on a connected machine. Copy the archive to the offline project and run the following command.

```sh
npm install --offline --ignore-scripts --no-audit --no-fund ./andrei-tara-vector-db-0.1.7.tgz
```

Keep the archive for reinstalls. If your project has other dependencies, npm also needs those dependencies cached for offline use.
