# Quickstart

Search text locally with the CLI, or embed Vector DB in a Python, Node.js, or Java application. The release packages include Blink-8M. Once downloaded, they install and run offline without a model download, API key, or server.

## Download Vector DB

Download the [universal Python wheel][py-universal] or [universal Node.js tarball][node-universal]. Each covers all four targets below and selects the bundled native library automatically. Both archives are about 137 MiB. [Universal SDK checksums][universal-sums] · [Build the universal archives](sdk.md#build-release-archives)

For the CLI or a smaller SDK download, choose the matching archive from [Vector DB v0.1.0](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.0). The macOS CLI and SDKs contain both Apple Silicon and Intel code. The Linux SDKs require glibc 2.28 or newer.

| Platform | CLI | Python wheel | Node.js tarball |
| --- | --- | --- | --- |
| Windows x64 | [ZIP][cli-windows] | [win_amd64][py-windows] | [windows-x64][node-windows] |
| macOS Universal | [tar.gz][cli-mac] | [universal2][py-mac] | [macos-universal][node-mac] |
| Linux x64 | [tar.gz][cli-linux-x64] | [manylinux x86_64][py-linux-x64] | [linux-x64-gnu][node-linux-x64] |
| Linux ARM64 | [tar.gz][cli-linux-arm64] | [manylinux aarch64][py-linux-arm64] | [linux-arm64-gnu][node-linux-arm64] |

Compare the SHA-256 of your download with its entry in [SHA256SUMS][cli-sums] for the CLI or [SDK-SHA256SUMS][sdk-sums] for the platform-specific SDKs. Pass the file path to `shasum -a 256` on macOS, `sha256sum` on Linux, or `Get-FileHash -Algorithm SHA256` in PowerShell.

## CLI

Extract the CLI archive and open a terminal in the extracted directory. Run a query against the included examples.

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

## Python

Use Python 3.10 or newer. Run this command from the directory containing the universal wheel or the platform-specific wheels. pip checks the package’s tags against the active interpreter and platform.

```sh
python -m pip install --no-index --no-deps --find-links=. vector-db-native==0.1.0
```

Save this as `search_docs.py` and run `python search_docs.py` in a directory with no existing `help.vdbcol`. Use `python3` if that is the name of your Python executable.

```python
from vector_db_native import DocumentCollection

with DocumentCollection.create("help.vdbcol") as docs:
    docs.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    docs.upsert(102, "Reset your password using your recovery email.", tag=8)

with DocumentCollection("help.vdbcol") as docs:
    hit, = docs.search("How do I restore a database backup?", k=1)
    print(hit.id, hit.passage)
    # 101 Restore the database from a scheduled backup.
```

## Node.js and TypeScript

Use Node.js 18 or newer. In a fresh application directory, run `npm init -y` to create `package.json`. Copy the universal tarball to that directory and install it.

```sh
npm install --offline --ignore-scripts --no-audit --no-fund ./vector-db-native-0.1.0.tgz
```

To use a platform-specific tarball instead, save it as `vector-db-native.tgz`. Run `npm pkg set dependencies.vector-db-native=file:./vector-db-native.tgz`, then run `npm install --offline --ignore-scripts --no-audit --no-fund`. This gives both packages the same import name in the application.

Save this as `search-docs.cjs` and run `node search-docs.cjs`. Use a new `help-node.vdbcol` path.

```javascript
const { DocumentCollection } = require("vector-db-native");

const docs = DocumentCollection.create("help-node.vdbcol");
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

The tarball includes TypeScript declarations. In TypeScript, the same package also exposes the `DocumentHit` and `CompactionStats` types. [TypeScript declarations](../bindings/node/index.d.ts) · [Python and Node.js collection guide](sdk.md#editable-offline-document-collections)

## Java

Use JDK 17 or newer. [Download the standalone JAR](https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-native-0.1.0-standalone.jar) and place it beside `SearchDocs.java`. Verify the [SHA-256 checksum](https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/JAVA-SDK-SHA256SUMS) or [build from source](../bindings/java/README.md). The JAR includes JNA, Blink-8M, and the native libraries for all four targets. Use a fresh collection path.

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import java.nio.file.Path;

class SearchDocs {
    public static void main(String[] args) {
        Path path = Path.of("help-java.vdbcol");
        try (var docs = DocumentCollection.create(path)) {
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

```sh
java --enable-native-access=ALL-UNNAMED -cp vector-db-native-0.1.0-standalone.jar SearchDocs.java
```

[py-universal]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector_db_native-0.1.0-py3-none-macosx_11_0_universal2.manylinux_2_28_aarch64.manylinux_2_28_x86_64.win_amd64.whl
[node-universal]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-native-0.1.0.tgz
[universal-sums]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/UNIVERSAL-SDK-SHA256SUMS
[cli-windows]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-v0.1.0-windows-x64-blink-8m.zip
[cli-mac]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-v0.1.0-macos-universal-blink-8m.tar.gz
[cli-linux-x64]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-v0.1.0-linux-x64-blink-8m.tar.gz
[cli-linux-arm64]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-v0.1.0-linux-arm64-blink-8m.tar.gz
[py-windows]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector_db_native-0.1.0-py3-none-win_amd64.whl
[py-mac]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector_db_native-0.1.0-py3-none-macosx_11_0_universal2.whl
[py-linux-x64]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector_db_native-0.1.0-py3-none-manylinux_2_28_x86_64.whl
[py-linux-arm64]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector_db_native-0.1.0-py3-none-manylinux_2_28_aarch64.whl
[node-windows]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-native-windows-x64-0.1.0.tgz
[node-mac]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-native-macos-universal-0.1.0.tgz
[node-linux-x64]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-native-linux-x64-gnu-0.1.0.tgz
[node-linux-arm64]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/vector-db-native-linux-arm64-gnu-0.1.0.tgz
[cli-sums]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/SHA256SUMS
[sdk-sums]: https://github.com/andrei-tara/vector-db/releases/download/v0.1.0/SDK-SHA256SUMS
