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

The [document search quickstart](../../docs/quickstart.md#java) includes a runnable application. JNA extracts the matching library at startup. Use a writable temporary directory that permits native code execution.

## Build and install locally

For source development, stage the [four native install prefixes](../../docs/sdk.md#build-release-archives) with Blink-8M enabled. From the repository root, run the following with Gradle 8.13 and JDK 17.

```sh
gradle -p bindings/java build publishToMavenLocal
```

Use `-PsdkInstalls=/absolute/path/to/prefixes` for a custom location. To test the local publication, add `mavenLocal()` before `mavenCentral()` in a separate test project. Remove it before verifying a public release.

For offline use, the standalone JAR in `bindings/java/build/libs` includes JNA. The regular Maven library JAR requires JNA on the runtime classpath. A missing `com/sun/jna/Pointer` usually means the regular JAR was used on its own.

## Search vectors

```java
import io.github.andrei_tara.vectordb.VectorDB;
import java.nio.file.Path;

class SearchVectors {
    public static void main(String[] args) {
        var db = new VectorDB(Path.of("items.vdb"));
        db.create(2);
        db.add(1, new float[]{1, 2}, 7);
        try (var reader = db.readSession()) {
            var hit = reader.search(new float[]{1, 3}, 1, 7).get(0);
            System.out.println(hit.id() + " " + hit.squaredDistance()); // 1 1.0
        }
    }
}
```

Use `reader.info()` for dimensions and record count. Call `reader.refresh()` to see subsequent writes. Both search APIs default to five hits. Pass a third argument to filter by tag. IDs and tags use the raw bits of Java `long` and `int` respectively.

## Edit collections

Use `DocumentCollection.create(path, chunkTokens)` to set the chunk size (default 128). Reopen an existing collection with `new DocumentCollection(path)`. Call `upsert(id, text, tag)` to insert or replace a document, `delete(id)` to remove it, and `compact()` to reclaim space. Use `setAutoCompaction(minObsoleteBytes)` to configure automatic compaction. Passage offsets refer to UTF-8 bytes. Close each handle before opening the same collection in another process.
