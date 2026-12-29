# Vector DB for Java

Search text or numeric vectors in a local file from Java 17 or later. The JAR includes the native database and Blink-8M for offline text search. Maven and Gradle resolve JNA automatically.

This guide covers **Vector DB 0.1.10**. Check [package availability](https://github.com/andrei-tara/vector-db/blob/main/docs/package-delivery.md) for your platform.

`open` creates a missing file or reuses the data already on disk. Use `DocumentCollection` for text and `VectorDB` for vectors you already have. Store them in separate files.

[API reference](#api-reference) · [Complete API example](#complete-api-example) · [Supported platforms](#compatibility) · [Using 0.1.4?](https://github.com/andrei-tara/vector-db/blob/main/docs/quickstart-0.1.4.md#java)

## Rare tag filters

A tagged approximate search can return fewer than `k` eligible hits. Use `db.readSession(96, false, true)` to retry an underfilled query with an exact scan on the same snapshot. This can increase latency. A full approximate result still has approximate ranking. Use the default exact reader for guaranteed ranking.

## Install from Maven Central

Choose Maven or Gradle. The group ID is `io.github.andrei-tara`. Java imports use `io.github.andrei_tara.vectordb` with an underscore.

### Maven

Add this dependency inside `<dependencies>` in `pom.xml`.

```xml
<dependency>
  <groupId>io.github.andrei-tara</groupId>
  <artifactId>vector-db</artifactId>
  <version>0.1.10</version>
</dependency>
```

### Gradle

In `build.gradle` use the following repository and dependency.

```groovy
repositories { mavenCentral() }
dependencies { implementation 'io.github.andrei-tara:vector-db:0.1.10' }
```

## Search a document

Save this as `SearchDocs.java` in your Java source directory. Run its `main` method twice from your IDE with the dependency above. The second run opens the same file and updates document 101.

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import java.nio.file.Path;

public class SearchDocs {
    public static void main(String[] args) {
        Path path = Path.of("help.vdbcol");
        try (var docs = DocumentCollection.open(path)) {
            docs.upsert(101L, "Restore the database from a scheduled backup.", 7);
            var hit = docs.search("restore", 1, 7).get(0);
            System.out.println(hit.id() + " " + hit.passage());
        }
    }
}
```

Expect `101 Restore the database from a scheduled backup.` The tag restricts the search to group 7. The collection closes when the block ends.

## Run without a build tool

Download `vector-db-0.1.10-standalone.jar` and `JAVA-SDK-SHA256SUMS` from the same [GitHub release](https://github.com/andrei-tara/vector-db/releases). [Verify the checksum](../../docs/quickstart.md#download-vector-db), then put the JAR beside `SearchDocs.java`. Run this command with JDK 17 or newer.

```sh
java --class-path vector-db-0.1.10-standalone.jar SearchDocs.java
```

The standalone JAR includes JNA. If Java reports a missing `com/sun/jna/Pointer`, check that you downloaded the standalone JAR or use a dependency manager. JNA needs a writable temporary directory that allows native code execution.

## Search numeric vectors

Use a separate file for these two-dimensional vectors. The example seeds an empty store once. Vector IDs must be unique.

```java
import io.github.andrei_tara.vectordb.VectorDB;
import java.nio.file.Path;

class SearchVectors {
    public static void main(String[] args) {
        try (var db = VectorDB.open(Path.of("items.vdb"), 2)) {
            if (db.info().records() == 0) {
                db.addBatch(new long[]{1, 2}, new float[][]{{1, 2}, {8, 9}});
            }
            var hit = db.search(new float[]{1, 3}, 1).get(0);
            System.out.println(hit.id() + " " + hit.squaredDistance()); // 1 1.0
        }
    }
}
```

Opening an existing file validates its contents and dimensions. Direct searches check for changes and reuse the exact snapshot while it stays current. Use a read session to pin a snapshot or enable HNSW.

Pass a rectangular `float[][]` matrix to `db.searchBatch(queries, 5, null)`. Each input row gets its own list of hits in input order. The batch uses one snapshot and one optional tag filter. Keep input buffers unchanged until the call returns.

Use `reader.info()` for dimensions and record count. Call `reader.refresh()` to see subsequent writes. Both search APIs default to five hits. Pass a third argument to filter by tag. IDs and tags use the raw bits of Java `long` and `int` respectively.

For a batch, pass rows to `db.addBatch(ids, rows)`. If your vectors already form one row-major `float[]`, use `db.addBatch(ids, flat, dimensions)` or `db.addBatch(ids, flat, dimensions, tags)`. Keep inputs unchanged until the call completes.

## Edit collections

Use `DocumentCollection.open(path, chunkTokens)` to choose the chunk size for new files (default 128). Call `upsert(id, text, tag)` to insert or replace a document, `delete(id)` to remove it, and `compact()` to reclaim space. Use `setAutoCompaction(minObsoleteBytes)` to configure automatic compaction. Passage offsets refer to UTF-8 bytes. Close handles with try-with-resources. Keep the sibling lock file in place while any process uses the collection.

## API reference

Pass a `java.nio.file.Path`. Use try-with-resources for stores, collections and readers. Use `db.path()` for the absolute store path. A search returns up to five hits by default. Check for an empty result before taking the first hit. Omit the tag to search all groups. Writes default to tag zero.

### Text collections

| Call | Behavior |
| --- | --- |
| `DocumentCollection.open(path)` | Open the saved collection or create one with 128 tokens per passage. |
| `DocumentCollection.open(path, 128)` | Set the passage limit for new files. Existing files keep their saved limit. |
| `docs.upsert(id, text, 7)` | Insert a document or replace its text and tag. |
| `docs.search(query, 5, null)` | Return matching passages with document IDs, tags, distances and UTF-8 byte offsets. |
| `docs.delete(id)` | Remove the document from search results. |
| `docs.setAutoCompaction(bytes)` | Compact automatically at the obsolete-byte threshold. Zero disables it. |
| `docs.compact()` | Reclaim space and return `beforeBytes()` and `afterBytes()`. |
| `docs.close()` | Release the collection handle. |

A document hit includes `byteStart()` and `byteEnd()`. The start is inclusive and the end is exclusive.

### Vector stores

| Call | Behavior |
| --- | --- |
| `VectorDB.open(path, 2)` | Create a two-dimensional store or check that the saved width matches. A mismatch leaves existing data intact. |
| `VectorDB.open(path)` | Read the dimensions from an existing store. A missing file requires dimensions. |
| `db.info()` | Validate dimensions and count records without loading the vectors. |
| `db.add(id, vector, 7)` | Append one vector with a unique ID. |
| `db.addBatch(ids, rows, tags)` | Append one row per ID in a single batch. Tags are optional. |
| `db.search(vector, 5, null)` | Search the latest committed snapshot exactly. Each hit includes an ID and `squaredDistance()`. |
| `db.searchBatch(queries, 5, null)` | Search multiple queries on one current exact snapshot. |
| `db.closeWriter()`, `db.close()` | Both release the writer. `close()` also releases the direct search snapshot. Independent readers stay open. |

For a flat `float[]`, call `db.addBatch(ids, flat, width)` or `db.addBatch(ids, flat, width, tags)`. Keep inputs unchanged until the write completes.

### Repeated vector searches

| Call | Behavior |
| --- | --- |
| `db.readSession()` | Open a reusable exact snapshot. |
| `db.readSession(32, true)` | Open an approximate HNSW reader. A positive `ef` controls search breadth. |
| `reader.info()` | Get the dimensions and record count visible to this reader. |
| `reader.search(vector, 5, null)` | Search the current snapshot. |
| `reader.searchBatch(queries, 5, null)` | Search multiple queries on the pinned exact or HNSW snapshot. |
| `reader.refresh()` | Include later writes and return updated metadata. |
| `reader.close()` | Release the snapshot. |

### Explicit creation and compatibility

Use `DocumentCollection.create(path)` to require a new file or `new DocumentCollection(path)` to require an existing one. The same passage limit option is available on `create`. For vectors, `new VectorDB(path)` selects a path and `db.create(2)` explicitly creates the store. The earlier `DocumentCollection.openOrCreate(path)` and `VectorDB.openOrCreate(path, 2)` still work.

The one- and two-argument search overloads omit the tag filter. The single-argument overload uses five hits.

## Complete API example

Run this example as often as you like. It uses temporary files and cleans them up on exit. First it edits and compacts a collection, then reopens it and retrieves document 101. Next it inserts three vectors, opens a snapshot and adds a fourth vector. With tag 7, the reader returns ID 1 before refresh and ID 4 afterward. HNSW also returns ID 4 at squared distance zero.

Save as `src/main/java/FullApi.java` and run `FullApi.main` from your IDE. With the standalone JAR beside the source file, run `java --class-path vector-db-0.1.10-standalone.jar FullApi.java`.

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import io.github.andrei_tara.vectordb.VectorDB;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

public class FullApi {
    static void documents(Path path) {
        try (var docs = DocumentCollection.open(path, 128)) {
            docs.setAutoCompaction(1024 * 1024);
            docs.upsert(101, "Old backup instructions.", 7);
            docs.upsert(102, "Update your billing address.", 8);
            docs.upsert(101, "Restore the database from a backup.", 7);
            docs.delete(102);
            var stats = docs.compact();
            System.out.println("Bytes reclaimed: " + (stats.beforeBytes() - stats.afterBytes()));
        }

        try (var saved = DocumentCollection.open(path)) {
            var hit = saved.search("restore", 1, 7).get(0);
            System.out.println("Document: " + hit.id() + " " + hit.passage());
            if (hit.id() != 101 || !saved.search("billing", 1, 8).isEmpty()) {
                throw new IllegalStateException("Unexpected document after compaction");
            }
        }
    }

    static void vectors(Path path) {
        float[] query = {1, 3};
        try (var db = VectorDB.open(path, 2)) {
            db.add(1, new float[]{1, 2}, 7);
            db.addBatch(new long[]{2, 3}, new float[][]{{8, 9}, {1, 3}}, new int[]{7, 8});
            db.closeWriter();
        }

        try (var store = VectorDB.open(path)) {
            System.out.println("Closest: " + store.search(query, 1).get(0).id());
            var rows = store.searchBatch(new float[][]{query, {8, 9}}, 1);
            if (rows.get(0).get(0).id() != 3 || rows.get(1).get(0).id() != 2) {
                throw new IllegalStateException("Unexpected batch results");
            }
            try (var reader = store.readSession()) {
                System.out.println("Snapshot: " + reader.info());
                store.add(4, query, 7);
                if (reader.search(query, 1, 7).get(0).id() != 1 ||
                        store.search(query, 1, 7).get(0).id() != 4) {
                    throw new IllegalStateException("Unexpected snapshot visibility");
                }
                System.out.println("After refresh: " + reader.refresh().records());
                var hit = reader.search(query, 1, 7).get(0);
                System.out.println("Exact: " + hit.id() + " " + hit.squaredDistance());
            }
            try (var index = store.readSession(32, true, true)) {
                var hit = index.search(query, 1, 7).get(0);
                System.out.println("HNSW: " + hit.id() + " " + hit.squaredDistance());
            }
        }
    }

    public static void main(String[] args) throws IOException {
        Path folder = Files.createTempDirectory("vector-db-");
        try {
            documents(folder.resolve("help.vdbcol"));
            vectors(folder.resolve("items.vdb"));
        } finally {
            try (var files = Files.list(folder)) {
                for (var file : files.toList()) Files.delete(file);
            }
            Files.delete(folder);
        }
    }
}
```

## Compatibility

Use a 64-bit JDK 17+ on Windows x64, macOS 11+ on Intel or Apple Silicon, or Linux x64 or ARM64 with glibc 2.28+. The library selects the native engine for your JVM.

For offline API reference, download the Javadoc JAR for the same version from [Maven Central](https://central.sonatype.com/artifact/io.github.andrei-tara/vector-db). Extract it and open `index.html`. The package summary links to the complete Java example.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/main/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The JAR includes the MIT license for Blink-8M.

## Build and install locally

For source development, stage the [four native install prefixes](../../docs/sdk.md#build-release-archives) with Blink-8M enabled. From the repository root, run the following with Gradle 8.13 and JDK 17.

```sh
gradle -p bindings/java build publishToMavenLocal
```

Use `-PsdkInstalls=/absolute/path/to/prefixes` for a custom location. To test the local publication, add `mavenLocal()` before `mavenCentral()` in a separate test project. Remove it before verifying a public release.
