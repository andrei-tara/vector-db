# Full API examples

Choose one program. Each runs independently and uses the same data. The examples
target **Vector DB 0.1.7**. Check [package availability](../../docs/package-delivery.md)
or [build the matching SDK locally](../../docs/sdk.md#build-release-archives).
For 0.1.4, see the [earlier quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.4/docs/quickstart.md).

| Language | Source | Run from the directory containing the file |
|---|---|---|
| Python 3.10+ | [full_api.py](full_api.py) | `python full_api.py` |
| Node.js 18+ | [full-api.cjs](full-api.cjs) | `node full-api.cjs` |
| TypeScript | [full-api.cts](full-api.cts) | Compile and run as shown below |
| Java 17+ | [FullApi.java](FullApi.java) | `java --class-path vector-db-0.1.7-standalone.jar FullApi.java` |
| C | [full_api.c](full_api.c) | Build and run as shown below |

For Python, [install the corrected 0.1.7.post1 package](../../docs/quickstart.md#python) with `python -m pip install vector-db-py`.
For npm, place the example in the project where you installed
`@andrei-tara/vector-db`. For Maven or Gradle, put `FullApi.java` in
`src/main/java` and run `FullApi.main` with the [Java dependency](../../bindings/java/README.md#install-from-maven-central).
The standalone JAR command assumes the JAR is beside the source file.

## What to look for

1. **Document search.** Replace document 101, delete 102, compact the collection
   and reopen it. Searching tag 7 returns “Restore the database from a backup.”
   The reclaimed byte count depends on the stored data.
2. **Vector search.** Write one vector and a batch of two. The nearest vector
   to `[1, 3]` is ID 3. It has tag 8, so filtering by tag 7 changes the answer
   to ID 1.
3. **Snapshot visibility.** Add ID 4 with tag 7 after opening a reader.
   A fresh search sees ID 4 immediately. The existing reader still sees ID 1
   until refresh. Its record count then increases from three to four.
4. **Approximate search.** A reordered HNSW session returns ID 4 at squared
   distance zero. The example uses `ef=32` for four rows. Tune this setting
   on your own data before relying on a particular recall target.

The bindings create and clean up temporary files. To keep data in an application,
choose permanent paths, use `open` and insert each vector ID
only once. Document upserts can replace existing IDs. Direct searches reuse an up-to-date
snapshot. Use a read session for a fixed snapshot or HNSW.

## TypeScript

Run these commands in the npm project containing the example.

```sh
npm install --save-dev typescript@5 @types/node@18
npx tsc full-api.cts --strict --target es2020 --module node16 --types node --outDir dist
node dist/full-api.cjs
```

The TypeScript example uses a contiguous Float32Array. The JavaScript example
uses ordinary rows. Both store two coordinates per vector. Node.js prints
64-bit IDs as bigint values such as `4n`.

## C on Linux or macOS

From the repository root, build the shared SDK with the bundled text model.
Use a new directory for each run. The C program leaves the databases in that
directory for inspection and refuses to overwrite existing files.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DVDB_BUILTIN_BLINK=ON
cmake --build build --target vdb-sdk
example_dir=$(mktemp -d)
cc -std=c17 -Iinclude examples/full/full_api.c -L"$PWD/build" -lvector_db \
  -Wl,-rpath,"$PWD/build" -o "$example_dir/full_api"
(cd "$example_dir" && ./full_api)
echo "$example_dir"
```

The C example checks the ABI, releases owned search results and closes each
handle. See [vector_db.h](../../include/vector_db.h) for ownership rules and
batch recovery behavior.
