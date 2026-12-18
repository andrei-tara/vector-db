# Vector DB for Java

Use the [document search quickstart](../../docs/quickstart.md#java) with JDK 17 or later. The standalone JAR contains JNA and the Blink-8M engine for Windows x64, macOS Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. JNA extracts the matching library at startup. Use a writable temporary directory that permits native code execution.

## Build and install locally

Stage the [four native install prefixes](../../docs/sdk.md#build-release-archives) with Blink-8M enabled. Java only needs the shared libraries. From the repository root, use Gradle 8.13 and JDK 17.

```sh
gradle -p bindings/java build publishToMavenLocal
```

Pass `-PsdkInstalls=/absolute/path/to/prefixes` to override `build/sdk-installs`. The build tests document and vector search against the standalone JAR in `bindings/java/build/libs`. To use the regular JAR, resolve JNA transitively through Maven or Gradle. These coordinates require local publication.

```xml
<dependency>
  <groupId>io.github.andrei-tara</groupId>
  <artifactId>vector-db-native</artifactId>
  <version>0.1.3</version>
</dependency>
```

```groovy
repositories {
    mavenLocal()
    mavenCentral()
}
dependencies {
    implementation 'io.github.andrei-tara:vector-db-native:0.1.3'
}
```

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
