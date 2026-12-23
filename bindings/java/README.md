# Vector DB for Java

Search documents and numeric vectors with JDK 17 or newer. The library includes the native engine and Blink-8M. It supports Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+.

> **0.1.5 preview** — The commands below apply once the package is published. For the current release, use the [0.1.4 quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.4/docs/quickstart.md#java).

## Install from Maven Central

Choose one build tool for your project. Maven and Gradle resolve JNA automatically. Keep the hyphen in the group ID and the underscore in Java imports.

### Maven

Add this dependency inside `<dependencies>` in `pom.xml`.

```xml
<dependency>
  <groupId>io.github.andrei-tara</groupId>
  <artifactId>vector-db</artifactId>
  <version>0.1.5</version>
</dependency>
```

### Gradle

In `build.gradle` use the following repository and dependency.

```groovy
repositories { mavenCentral() }
dependencies { implementation 'io.github.andrei-tara:vector-db:0.1.5' }
```

## Search a document

Save this as `SearchDocs.java` in your Java source directory. Run its `main` method twice from your IDE or use the [Gradle quickstart](../../docs/quickstart.md#java). The second run opens the same file and updates document 101.

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import java.nio.file.Path;

public class SearchDocs {
    public static void main(String[] args) {
        Path path = Path.of("help.vdbcol");
        try (var docs = DocumentCollection.openOrCreate(path)) {
            docs.upsert(101L, "Restore the database from a scheduled backup.", 7);
            var hit = docs.search("restore", 1, 7).get(0);
            System.out.println(hit.id() + " " + hit.passage());
        }
    }
}
```

Expect `101 Restore the database from a scheduled backup.` The tag restricts the search to group 7. The collection closes when the block ends.

## Run without a build tool

Download `vector-db-0.1.5-standalone.jar` and `JAVA-SDK-SHA256SUMS` from the same [GitHub release](https://github.com/andrei-tara/vector-db/releases). [Verify the checksum](../../docs/quickstart.md#download-vector-db), then put the JAR beside `SearchDocs.java`. Run this command with JDK 17 or newer.

```sh
java --class-path vector-db-0.1.5-standalone.jar SearchDocs.java
```

The standalone JAR includes JNA. If Java reports a missing `com/sun/jna/Pointer`, check that you downloaded the standalone JAR or use a dependency manager. JNA needs a writable temporary directory that allows native code execution.

## Search numeric vectors

Start with a new file. Each row has two coordinates. To run the example again, skip the batch insertion because vector IDs must be unique.

```java
import io.github.andrei_tara.vectordb.VectorDB;
import java.nio.file.Path;

class SearchVectors {
    public static void main(String[] args) {
        try (var db = VectorDB.openOrCreate(Path.of("items.vdb"), 2)) {
            db.addBatch(new long[]{1, 2}, new float[][]{{1, 2}, {8, 9}});
            var hit = db.search(new float[]{1, 3}, 1).get(0);
            System.out.println(hit.id() + " " + hit.squaredDistance()); // 1 1.0
        }
    }
}
```

Opening an existing file validates its contents and dimensions. Each `db.search()` loads a fresh snapshot and searches it exactly. For repeated queries, reuse a reader from `db.readSession()` and close it when finished.

Use `reader.info()` for dimensions and record count. Call `reader.refresh()` to see subsequent writes. Both search APIs default to five hits. Pass a third argument to filter by tag. IDs and tags use the raw bits of Java `long` and `int` respectively.

For a batch, pass rows to `db.addBatch(ids, rows)`. If your vectors already form one row-major `float[]`, use `db.addBatch(ids, flat, dimensions)` or `db.addBatch(ids, flat, dimensions, tags)`. Keep inputs unchanged until the call completes.

## Edit collections

Use `DocumentCollection.create(path, chunkTokens)` to set the chunk size (default 128). Reopen an existing collection with `new DocumentCollection(path)`. Call `upsert(id, text, tag)` to insert or replace a document, `delete(id)` to remove it, and `compact()` to reclaim space. Use `setAutoCompaction(minObsoleteBytes)` to configure automatic compaction. Passage offsets refer to UTF-8 bytes. Close handles with try-with-resources. Keep the sibling lock file in place while any process uses the collection.

## Build and install locally

For source development, stage the [four native install prefixes](../../docs/sdk.md#build-release-archives) with Blink-8M enabled. From the repository root, run the following with Gradle 8.13 and JDK 17.

```sh
gradle -p bindings/java build publishToMavenLocal
```

Use `-PsdkInstalls=/absolute/path/to/prefixes` for a custom location. To test the local publication, add `mavenLocal()` before `mavenCentral()` in a separate test project. Remove it before verifying a public release.
