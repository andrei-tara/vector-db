# Vector DB 0.1.4 quickstart

Use this guide to reproduce an existing 0.1.4 installation. For a new project, follow the [current quickstart](quickstart.md).

Choose [Python](#python), [Node.js and TypeScript](#nodejs-and-typescript), [Java](#java) or the [CLI](#cli). The SDK examples search two documents locally. Run each example twice in the same writable directory to check that the collection reopens. Both runs should return document `101` and the passage `Restore the database from a scheduled backup.` Node.js prints the ID as `101n`.

## Python

Use a fresh virtual environment with CPython 3.11 or newer. Install [vector-db-py 0.1.4 from PyPI](https://pypi.org/project/vector-db-py/0.1.4/).

```sh
python -m pip install vector-db-py==0.1.4
```

Save this as `search_docs.py` and run `python search_docs.py`.

```python
from pathlib import Path
from vector_db import DocumentCollection

path = Path("help.vdbcol")
collection = DocumentCollection(path) if path.exists() else DocumentCollection.create(path)
with collection as docs:
    docs.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    docs.upsert(102, "Update your billing address in account settings.", tag=8)

with DocumentCollection(path) as docs:
    hit = docs.search("How do I restore a database backup?", k=1)[0]
    print(hit.id, hit.passage)
    # 101 Restore the database from a scheduled backup.
```

## Node.js and TypeScript

Use Node.js 18 or newer. The [0.1.4 npm package](https://www.npmjs.com/package/@andrei-tara/vector-db/v/0.1.4) includes TypeScript declarations. In an empty directory, run both commands. Skip the first one if you already have a `package.json`.

```sh
npm init -y
npm install --save-exact @andrei-tara/vector-db@0.1.4
```

Save this as `search-docs.cjs` and run `node search-docs.cjs`. Use a BigInt for the ID and a number for the tag.

```javascript
const { DocumentCollection } = require("@andrei-tara/vector-db");

const path = "help-node.vdbcol";
const docs = require("node:fs").existsSync(path)
  ? new DocumentCollection(path)
  : DocumentCollection.create(path);
try {
  docs.upsert(101n, "Restore the database from a scheduled backup.", { tag: 7 });
  docs.upsert(102n, "Update your billing address in account settings.", { tag: 8 });
  const [hit] = docs.search("How do I restore a database backup?", { k: 1 });
  console.log(hit.id, hit.passage);
  // 101n Restore the database from a scheduled backup.
} finally {
  docs.close();
}
```

## Java

Use JDK 17 or newer. For a Gradle 8.13 project, create an empty `settings.gradle` and save the following as `build.gradle`. Maven users can copy the [0.1.4 dependency declaration](https://github.com/andrei-tara/vector-db/blob/v0.1.4/bindings/java/README.md#install-from-maven-central). Both build tools resolve JNA from Maven Central.

```groovy
plugins { id 'application' }
repositories { mavenCentral() }
dependencies { implementation 'io.github.andrei-tara:vector-db:0.1.4' }
application { mainClass = 'SearchDocs' }
```

Save this as `src/main/java/SearchDocs.java` and run `gradle run`.

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import java.nio.file.Files;
import java.nio.file.Path;

public class SearchDocs {
    public static void main(String[] args) {
        Path path = Path.of("help-java.vdbcol");
        try (var docs = Files.exists(path) ? new DocumentCollection(path) : DocumentCollection.create(path)) {
            docs.upsert(101, "Restore the database from a scheduled backup.", 7);
            docs.upsert(102, "Update your billing address in account settings.", 8);
        }
        try (var docs = new DocumentCollection(path)) {
            var hit = docs.search("How do I restore a database backup?", 1).get(0);
            System.out.println(hit.id() + " " + hit.passage());
            // 101 Restore the database from a scheduled backup.
        }
    }
}
```

### Standalone JAR

For an offline installation, download `vector-db-0.1.4-standalone.jar` and `JAVA-SDK-SHA256SUMS` from the [0.1.4 release](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.4). [Verify the JAR](#verify-downloads) and place `SearchDocs.java` beside it. The standalone JAR includes JNA.

```sh
java --class-path vector-db-0.1.4-standalone.jar SearchDocs.java
```

## CLI

Download the matching CLI archive and `SHA256SUMS` from the [0.1.4 release](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.4). [Verify the archive](#verify-downloads), extract it and open a terminal in the directory containing the executable.

```sh
./vector-db search-docs --builtin 1 128 "How does a database recover after an incomplete log write?" examples/recovery.txt examples/planner.txt
```

On Windows, use `.\vector-db.exe` in place of `./vector-db`. The first result should identify `examples/recovery.txt`.

## Offline installation

### Python wheel

On a connected machine with the same OS, CPU architecture and Python version as the offline machine, download the wheel.

```sh
python -m pip download --only-binary=:all: --no-deps vector-db-py==0.1.4
```

Check the SHA-256 against the [PyPI file details](https://pypi.org/project/vector-db-py/0.1.4/#files). Transfer the wheel and run this command from its directory.

```sh
python -m pip install --no-index --no-deps --find-links=. vector-db-py==0.1.4
```

### Node.js tarball

On a connected machine, download the tarball and save the integrity value from npm.

```sh
npm pack @andrei-tara/vector-db@0.1.4
npm view @andrei-tara/vector-db@0.1.4 dist.integrity
```

Copy the tarball into the offline project. Run the following command there and check that the entire `sha512-` value matches the one from npm.

```sh
node -e "const data = require('node:fs').readFileSync('andrei-tara-vector-db-0.1.4.tgz'); console.log('sha512-' + require('node:crypto').createHash('sha512').update(data).digest('base64'))"
```

If the values match, install the tarball and keep it in the project for reinstalls. Other dependencies in an existing project must already be cached.

```sh
npm install --offline --ignore-scripts --no-audit --no-fund ./andrei-tara-vector-db-0.1.4.tgz
```

## Verify downloads

Use the checksums below only for files downloaded from GitHub. PyPI and npm can serve different builds with the same filenames. For [registry downloads](#offline-installation), use the SHA-256 from PyPI or the integrity value from npm.

The 0.1.4 builds support Windows x64, macOS 11+ on Intel and Apple silicon, and Linux x64 and ARM64 with glibc 2.28+. The [GitHub release](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.4) provides these checksums.

| Download | Checksum file |
| --- | --- |
| CLI ZIP or tar.gz | `SHA256SUMS` |
| Platform-specific Python wheel or Node.js tarball | `SDK-SHA256SUMS` |
| Universal Python wheel or Node.js tarball | `UNIVERSAL-SDK-SHA256SUMS` |
| Standalone Java JAR | `JAVA-SDK-SHA256SUMS` |

Match the original filename in the checksum file. Replace `FILE` with the downloaded path and run `shasum -a 256 FILE` on macOS, `sha256sum FILE` on Linux or `Get-FileHash FILE -Algorithm SHA256` in PowerShell. Only extract or run the file if the SHA-256 values match.
