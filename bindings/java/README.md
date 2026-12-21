# Vector DB for Java

Search documents and numeric vectors with JDK 17 or newer. The library includes the native engine and Blink-8M. It supports Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+.

## Install from Maven Central

Use [the published artifacts](https://repo.maven.apache.org/maven2/io/github/andrei-tara/vector-db/0.1.4/) in an existing project. Maven and Gradle resolve JNA automatically. Keep the hyphen in the group ID and the underscore in Java imports.

### Maven

Add this dependency inside `<dependencies>` in `pom.xml`.

```xml
<dependency>
  <groupId>io.github.andrei-tara</groupId>
  <artifactId>vector-db</artifactId>
  <version>0.1.4</version>
</dependency>
```

### Gradle

In `build.gradle` use the following repository and dependency.

```groovy
repositories { mavenCentral() }
dependencies { implementation 'io.github.andrei-tara:vector-db:0.1.4' }
```

## Search a document

Save this as `SearchDocs.java` in your Java source directory. Run its `main` method twice from your IDE or use the [Gradle quickstart](../../docs/quickstart.md#java). The second run opens the same file and updates document 101.

```java
import io.github.andrei_tara.vectordb.DocumentCollection;
import java.nio.file.Files;
import java.nio.file.Path;

public class SearchDocs {
    public static void main(String[] args) {
        Path path = Path.of("help.vdbcol");
        try (var docs = Files.exists(path) ? new DocumentCollection(path) : DocumentCollection.create(path)) {
            docs.upsert(101L, "Restore the database from a scheduled backup.", 7);
            var hit = docs.search("restore", 1, 7).get(0);
            System.out.println(hit.id() + " " + hit.passage());
        }
    }
}
```

Expect `101 Restore the database from a scheduled backup.` The tag restricts the search to group 7. The collection closes when the block ends.

## Run without a build tool

Download [vector-db-0.1.4-standalone.jar](https://github.com/andrei-tara/vector-db/releases/download/v0.1.4/vector-db-0.1.4-standalone.jar) and [JAVA-SDK-SHA256SUMS](https://github.com/andrei-tara/vector-db/releases/download/v0.1.4/JAVA-SDK-SHA256SUMS). [Verify the checksum](../../docs/quickstart.md#download-vector-db), then put the JAR beside `SearchDocs.java`. Run this command with JDK 17 or newer.

```sh
java --class-path vector-db-0.1.4-standalone.jar SearchDocs.java
```

The standalone JAR includes JNA. If Java reports a missing `com/sun/jna/Pointer`, check that you downloaded the standalone JAR or use a dependency manager. JNA needs a writable temporary directory that allows native code execution.

## Search vectors

```java
import io.github.andrei_tara.vectordb.VectorDB;
import java.nio.file.Path;

class SearchVectors {
    public static void main(String[] args) {
        Path path = Path.of("items.vdb");
        var db = new VectorDB(path);
        if (!java.nio.file.Files.exists(path)) {
            db.create(2);
            try {
                db.add(1, new float[]{1, 2}, 7);
            } finally {
                db.closeWriter();
            }
        }
        try (var reader = db.readSession()) {
            var hit = reader.search(new float[]{1, 3}, 1, 7).get(0);
            System.out.println(hit.id() + " " + hit.squaredDistance()); // 1 1.0
        }
    }
}
```

Use `reader.info()` for dimensions and record count. Call `reader.refresh()` to see subsequent writes. Both search APIs default to five hits. Pass a third argument to filter by tag. IDs and tags use the raw bits of Java `long` and `int` respectively.

## Edit collections

Use `DocumentCollection.create(path, chunkTokens)` to set the chunk size (default 128). Reopen an existing collection with `new DocumentCollection(path)`. Call `upsert(id, text, tag)` to insert or replace a document, `delete(id)` to remove it, and `compact()` to reclaim space. Use `setAutoCompaction(minObsoleteBytes)` to configure automatic compaction. Passage offsets refer to UTF-8 bytes. Close handles with try-with-resources. Keep the sibling lock file in place while any process uses the collection.

## Build and install locally

For source development, stage the [four native install prefixes](../../docs/sdk.md#build-release-archives) with Blink-8M enabled. From the repository root, run the following with Gradle 8.13 and JDK 17.

```sh
gradle -p bindings/java build publishToMavenLocal
```

Use `-PsdkInstalls=/absolute/path/to/prefixes` for a custom location. To test the local publication, add `mavenLocal()` before `mavenCentral()` in a separate test project. Remove it before verifying a public release.
