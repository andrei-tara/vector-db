# Embedded SDK

The embedded SDK calls Vector DB’s shared C library in the application
process. Python, Node.js, Java, and C can share a vector database or an editable
document collection. The vector API works with the same `.vdb` files as
the CLI and supports reusable read sessions.

## Registry installation

Follow the [quickstart](quickstart.md) to save and search your first document in Python, Node.js or Java.
Check [delivery status](package-delivery.md) before choosing an archive, or [build the SDK archives](#build-release-archives) to test locally.

| Client | Installation |
| --- | --- |
| Python 3.10+ | `python -m pip install vector-db-py==0.1.11` |
| Node.js 18+ | `npm install @andrei-tara/vector-db@0.1.11` |
| Java 17+ | `implementation("io.github.andrei-tara:vector-db:0.1.11")` with `mavenCentral()` |

**Migrating from v0.1.3.** Update Python imports to `from vector_db import VectorDB`
and Node.js imports to `require("@andrei-tara/vector-db")`. Replace the Java dependency
in your build file and keep the existing `io.github.andrei_tara.vectordb` imports.
The CLI command stays `vector-db`.

Python 3.10 uses the ctypes adapter. On compatible CPython 3.11+ installations, pip selects the native extension. Both ship the same 0.1.11 engine. See the [Python quickstart](quickstart.md#python) for an unpinned installation.
The Java dependency includes the native engines and resolves JNA transitively.
See the [Maven XML and Gradle examples](https://github.com/andrei-tara/vector-db/blob/v0.1.11/bindings/java/README.md#install-from-maven-central).

## Install SDK archives offline

Install the universal Python wheel or Node.js tarball to use the same archive across Windows x64, macOS, Linux x64, and Linux ARM64. See the [offline Python](quickstart.md#offline-python-installation) and [offline Node.js](quickstart.md#offline-nodejs-installation) instructions. For a platform-specific Node.js build, append its target to the import name, for example `require("@andrei-tara/vector-db-macos-universal")`. Both package formats contain the C engine and Blink-8M.

For Java, use the [standalone JAR](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.11) or [build a local Maven package](../bindings/java/README.md).

See the [API reference links](README.md#api-reference) for Python, TypeScript, and C signatures.

## Changes in 0.1.11

HNSW search uses distance bounds to find a candidate's place in the shortlist with fewer comparisons. It resolves overlapping bounds with the existing exact ordering. The C ABI, SDK interfaces, database format, refresh validation and durable write policy are unchanged.

See the [release notes](v0.1.11.md), [mixed search results](../results/v0.1.11/linux-x64-sdk/README.md) and [DEEP benchmarks](../results/v0.1.11/linux-x64-live/README.md).

## Changes in 0.1.10

Incremental HNSW refresh can reuse immutable rows across reader generations. POSIX builds can validate two ranges of a large committed log concurrently. Every byte of the committed prefix is still checked under lock. Each reader keeps its original snapshot until a successful refresh. The public APIs, storage format and write acknowledgement rules are unchanged.

See the [release notes](v0.1.10.md) and [refresh measurements](../results/v0.1.10/linux-x64-live/README.md).

## Changes in 0.1.9

During incremental HNSW refresh, Vector DB checks the log under lock, then builds the replacement graph in private memory while writers continue. A write acknowledged during graph construction can require one more refresh to become visible. The log format, sync policy, C ABI and SDK APIs remain compatible.

See the [release notes](v0.1.9.md) and [live refresh results](../results/v0.1.9/linux-x64-live/README.md).

## Changes in 0.1.8

HNSW readers use a smaller visit array above 65,536 rows. At ten million rows the array uses 2.5 MB per reader, down from 40 MB. On SIMD builds with 32-bit row indices, 96-dimensional search can reuse a sorted list for up to 1,536 candidates. You can keep your current search settings and reopen existing files without migration.

See the [release notes](v0.1.8.md) and [measured throughput and latency](../results/v0.1.8/linux-x64-search/README.md).

## Changes in 0.1.7

Upgrade the binding and its bundled library together. The file format and ABI version are unchanged.

### Search with selective tags

An HNSW reader traverses all tags and filters its retained candidates. It can return fewer than `k` hits, even zero, for a rare tag. Unfiltered recall targets do not predict filtered recall. With a positive search breadth, enable the following option to scan the same pinned snapshot exactly if the approximate search returns too few tagged results. Single queries and batches use the same setting.

| Client | Reader configuration |
|---|---|
| Python | `db.read_session(ef=96, filter_fallback=True)` |
| Node.js and TypeScript | `db.readSession({ ef: 96, filterFallback: true })` |
| Java | `db.readSession(96, false, true)` |
| C | `vdb_sdk_open(path, 96, VDB_FILTER_FALLBACK, &reader)` |

The fallback can cost a full scan. If the tag is very rare, starting with exact search can be faster. See [selective tag timings](../results/v0.1.7/linux-x64/README.md#selective-tag-latency). It guarantees up to `k` eligible hits when available. When HNSW fills `k` slots the ranking remains approximate. For exact ranking every time, use `ef=0` with both flags off. In C, combine `VDB_REORDER_GRAPH` and `VDB_FILTER_FALLBACK` with bitwise OR to enable both.

### Durable publication and recovery

On POSIX the engine syncs a new file, links it without overwriting an existing name, removes the temporary name and syncs the parent directory. Windows uses write-through publication. A successful ordinary append or explicit batch still needs one file sync. Automatic compaction can perform additional work. On a filesystem that cannot sync directories, creation can report an error after the file becomes visible.

Only status `VDB_ALREADY_EXISTS` (9) permits an open-or-create helper to retry as an open. If a write or sync fails, treat the outcome as uncertain. Reopen, check the records and reconcile IDs before retrying. A visible name after a failed directory sync does not establish persistence across power loss.

Existing readers retain their snapshot during refresh. POSIX document operations coordinate by database inode and stable lock path, so a vector writer stalled on another file does not block a collection search. Keep the collection and its lock together during use.

## Changes in 0.1.6

The [Python](../bindings/python/README.md), [Node.js](../bindings/node/README.md) and [Java](../bindings/java/README.md) guides show how to open a store and search batches of queries.

| Task | Python | Node.js | Java |
| --- | --- | --- | --- |
| Open or create a text collection | `DocumentCollection.open(path)` | `DocumentCollection.open(path)` | `DocumentCollection.open(path)` |
| Open or create a vector store | `VectorDB.open(path, dimensions=2)` | `VectorDB.open(path, { dimensions: 2 })` | `VectorDB.open(path, 2)` |
| Reopen a vector store | `VectorDB.open(path)` | `VectorDB.open(path)` | `VectorDB.open(path)` |
| Inspect dimensions and record count | `db.info` | `db.info` | `db.info()` |
| Find one nearest vector | `db.search(query, k=1)` | `db.search(query, { k: 1 })` | `db.search(query, 1)` |
| Search several vectors | `db.search_batch(rows, k=1)` | `db.searchBatch(rows, { k: 1 })` | `db.searchBatch(rows, 1)` |
| Reuse a snapshot | `db.read_session()` | `db.readSession()` | `db.readSession()` |
| Add many vectors | `db.add_batch(ids, rows)` | `db.addBatch(ids, rows)` | `db.addBatch(ids, rows)` |

**Choosing a search method.** A direct vector search checks for file changes and reuses the cached exact snapshot when current. It returns up to five matches by default. A batch returns a list of hits per query, in input order, with one optional tag filter across all rows. A read session pins an exact or HNSW snapshot until `refresh()` succeeds. Independent readers can share immutable data and still use separate search workspaces.

**Opening and closing.** In all three bindings, `VectorDB.open(path)` reads the saved dimensions. Pass dimensions to create a missing file or validate its width. A mismatch raises an error and leaves the file intact. If you already know the file exists, the constructor skips this extra read. Use Python's `with`, Java's try-with-resources or a Node.js `finally` block. Closing the database releases its cached reader and writer. Later writes reopen it. Close independent read sessions separately.

The collection helper uses the saved chunk size or creates a file with a 128-token limit. An invalid existing file raises an error. Choose a different limit for new files with `DocumentCollection.open(path, chunk_tokens=32)` in Python, `DocumentCollection.open(path, { chunkTokens: 32 })` in Node.js or `DocumentCollection.open(path, 32)` in Java. Each vector batch shares one sync. Keep buffers unchanged during the call.

### Method references

[Python](../bindings/python/README.md#api-reference) · [Node.js and TypeScript](../bindings/node/README.md#api-reference) · [Java](../bindings/java/README.md#api-reference)

### Complete API examples

[Run instructions and expected results](../examples/full/README.md) · [Python](../examples/full/full_api.py) · [Node.js](../examples/full/full-api.cjs) · [TypeScript](../examples/full/full-api.cts) · [Java](../examples/full/FullApi.java) · [C](../examples/full/full_api.c)

Each program creates a collection, replaces and deletes documents, compacts the file, and searches it after reopening. It then writes numeric vectors individually and in a batch, compares a filtered snapshot before and after refresh, and runs an HNSW query.

## Editable offline document collections

Use a `.vdbcol` file when you want to add, edit, delete, and search text. The SDK chunks and embeds documents locally with Blink-8M. This workflow uses the [Python wheel](quickstart.md#python) and [Node.js package](quickstart.md#nodejs-and-typescript) to edit the same collection.

Use a new `help.vdbcol` path to create a collection and add help-center documents in Python.

```python
from vector_db import DocumentCollection

with DocumentCollection.create("help.vdbcol", chunk_tokens=128) as help_center:
    help_center.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    help_center.upsert(102, "Update your billing address in account settings.", tag=8)
```

Open the file in Node.js, search within one tag, then update and delete documents.

```javascript
const { DocumentCollection } = require("@andrei-tara/vector-db");

const help = new DocumentCollection("help.vdbcol");
try {
    const [hit] = help.search("How do I restore a database backup?", { k: 1, tag: 7 });
    console.log(hit.passage);
    help.upsert(101, "Restore the snapshot to a staging database first.", { tag: 7 });
    help.delete(102);
} finally {
    help.close();
}
```

Reopen the file in Python. The same `upsert` and `delete` operations are
available in either client.

```python
from vector_db import DocumentCollection

with DocumentCollection("help.vdbcol") as help_center:
    hit, = help_center.search("Restore the snapshot to a staging database first.", tag=7)
    assert hit.id == 101
    assert help_center.search("billing address", tag=8) == []
```

The same exchange is available as runnable [Python](../examples/editable_collection.py)
and [TypeScript](../examples/editable_collection.cts) examples. With the shared
library and addon built under `build`, run these from the checkout with Python
3.10+ and Node.js 22.7+. Set `PYTHONPATH` to `bindings/python` as shown, or
install the Python wrapper first. Start with a new `help.vdbcol` path.

```sh
PYTHONPATH=bindings/python python -m examples.editable_collection create help.vdbcol
node --experimental-strip-types examples/editable_collection.cts help.vdbcol
PYTHONPATH=bindings/python python -m examples.editable_collection verify help.vdbcol
```

In PowerShell, set `$env:PYTHONPATH = "bindings/python"` once, then run the
Python commands starting with `python`.

An upsert replaces the text, tag, and all chunks for that ID. Deleting an
absent ID is safe to retry. Search uses exact squared L2 on the selected
tag (or all tags when omitted). Each result contains the document ID,
tag, score, and best passage with byte offsets in the original UTF-8
text. Query text is limited to Blink-8M's 254 WordPiece tokens. Document
text can span multiple chunks, using the chunk size saved at creation.

Each write appends and syncs a checksummed record. Open clients see newly
committed records on their next operation. Close all clients before moving
or replacing a collection file yourself. The
[CLI text snapshot commands](native-text-search.md#reopen-a-document-index) use a separate file format.

### Compact a collection

Automatic compaction runs after a committed upsert or delete when at
least half of the log's record bytes are obsolete and at least **8 MiB**
can be reclaimed. The triggering write performs the
rewrite, so it can take longer and briefly delay queries waiting on the
collection lock. Queries do not trigger compaction. If the rewrite
fails, the committed write stays valid and that handle retries after
another threshold's worth of bytes has been appended.

Configure the minimum on a writer with
`help_center.set_auto_compaction(min_obsolete_bytes)` in Python or
`help.setAutoCompaction(minObsoleteBytes)` in Node.js. Use zero to
disable automatic compaction on that handle and compact on demand.
The setting lasts until the handle closes.

Call `help_center.compact()` in Python or `help.compact()` in Node.js.
Python returns `before_bytes` and `after_bytes` as integers. Node.js
returns `beforeBytes` and `afterBytes` as BigInts.

Compaction writes the live documents and their existing embeddings to a
temporary file in the same directory, then swaps it into place. It reclaims
obsolete versions, deletion markers, and any incomplete final record.
Compaction requires free space for the live data during the rewrite.
An already compact file stays in place.

Other open clients reload the new log on their next operation. The SDK
uses a sibling `.vdbcol.lock` file to serialize changes across processes.
Keep that lock file in place while any client is using the collection.
The collection data is still stored in the single `.vdbcol` file. Update
all SDK clients before compacting an older collection. An actual rewrite
uses a new header version to identify the replacement.

[Manual compaction benchmark](benchmarks.md#document-collection-compaction) ·
[Automatic compaction benchmark](benchmarks.md#automatic-compaction-under-load)

With `-DBUILD_TESTING=ON -DVDB_BUILD_NODE=ON`, CTest exercises edits and
reopening from both languages, as well as incomplete-tail recovery and
corruption detection.

## Create and query a database in Python

Install the [Python wheel](quickstart.md#python) or [build the SDK](#build). Create a new vector store with fixed dimensions, then add and search vectors with an optional integer tag.

```python
from vector_db import VectorDB

db = VectorDB("articles.vdb")
db.create(dimensions=3)
db.add(101, [1.0, 0.0, 0.0], tag=7)
db.add(102, [0.0, 1.0, 0.0], tag=8)

with db.read_session() as reader:
    print(reader.search([1.0, 0.0, 0.0], k=1, tag=7))
    # [SearchHit(id=101, squared_distance=0.0)]
```

Run the example against a new path. Creation is exclusive. The
Python client uses the standard library and accepts iterables or
contiguous float32 buffers. Use the same embedding model for stored vectors and queries.

For repeated writes, reuse one `VectorDB` instance in Python, Node.js or Java.
The first `add` validates the file and builds an ID table. Subsequent calls
reuse it while the file is unchanged by other writers. Every successful add
is synced individually. To release the table early, use `db.close_writer()`
in Python or `db.closeWriter()` in Node.js and Java. The next add recreates it.
In C, use `vdb_sdk_writer_open`, `vdb_sdk_writer_add` and
`vdb_sdk_writer_close` for a sequence of writes. The one-shot `vdb_sdk_add`
remains available. Refresh existing readers to see new rows.

### Durable batch writes

Batch writes share one sync per call. Use the same database
handle for successive groups. For example, on a new three-dimensional store
choose the call for your language.

```python
db.add_batch([101, 102], [[1, 0, 0], [0, 1, 0]], tags=[7, 8])
```

```js
db.addBatch([101n, 102n], [[1, 0, 0], [0, 1, 0]], { tags: [7, 8] })
```

```java
db.addBatch(new long[]{101, 102}, new float[][]{{1, 0, 0}, {0, 1, 0}}, new int[]{7, 8});
```

Since v0.1.4, Node.js also accepts a single row-major
`Float32Array`. Each ID must have the same number of components. Pass
`BigUint64Array` IDs and `Uint32Array` tags to avoid converting ordinary
JavaScript values. Keep these buffers unchanged until the call returns.

```js
db.addBatch(new BigUint64Array([103n, 104n]),
            new Float32Array([1, 0, 0, 0, 1, 0]),
            { tags: new Uint32Array([7, 8]) })
```

For Python, pass an iterable of contiguous native float32 rows, such as a
two-dimensional NumPy float32 array. The wrapper copies each row in bulk.

C callers use `vdb_sdk_writer_add_batch(writer, ids, tags, vectors, count, dimensions)`
with row-major float32 values. Tags are optional and default to zero. Pass
a nonempty batch with one vector per unique ID. The SDK stages the entire
group, so bound the batch size to fit available memory.

Invalid inputs and duplicate IDs leave the file untouched. A successful call
syncs every record in the group before returning. Individual `add` calls
still sync separately. A batch has **no all-or-nothing rollback** on a crash
or I/O error. Reopen the database and reconcile the IDs before retrying.
Refresh an existing reader to see the new records.

### Repeated searches

For repeated searches, open one read session and pass contiguous float32
queries. For example, if your model returns a list, convert it once before
repeating a query. The CPython extension reads aligned, contiguous float32
buffers directly and copies unaligned inputs. Keep the input unchanged while
the call runs.

A platform wheel tagged `cp311-abi3` uses the compiled extension automatically
on compatible CPython 3.11+ installations. Both `search()` and `search_pairs()`
use the same engine. The portable wheel, source-only installs and explicit
overrides pointing to another SDK library use ctypes. Document collections
also use ctypes.

```python
from array import array

query = array("f", [1.0, 0.0, 0.0])
with db.read_session() as reader:
    nearest = reader.search(query, k=2)
    tagged = reader.search(query, k=1, tag=7)
    for record_id, squared_distance in reader.search_pairs(query, k=2):
        print(record_id, squared_distance)
```

Use `search_pairs()` to skip creating a `SearchHit` object for each match.
It returns a list of `(id, squared_distance)` tuples with the same ordering,
precision and tag filtering as `search()`.

Each call returns an independent list. Use `reader.refresh()` to see later
writes. For approximate search on large stores, [choose an HNSW search
breadth](usage.md#repeated-queries-in-a-read-session) based on the recall
your application needs.

## Query the same file in Node.js

Run this in the same application directory as the Python example, after [installing the SDK](quickstart.md#nodejs-and-typescript).

```javascript
const { VectorDB } = require("@andrei-tara/vector-db");

const db = new VectorDB("articles.vdb");
const reader = db.readSession();
try {
    console.log(reader.search(new Float32Array([1, 0, 0]), { k: 1, tag: 7 }));
    // [ { id: 101n, squaredDistance: 0 } ]
} finally {
    reader.close();
}
```

Node.js represents result IDs as `bigint` to preserve the full unsigned
64-bit range. The Node.js calls are synchronous. Use a worker thread
for long-running queries on a request-serving path.

## Sessions and C integration

Exact search is the session default. Set `ef` to a positive value to
select HNSW. Within an HNSW session, `reorder_graph=True` in Python
or `reorderGraph: true` in Node.js enables the persisted reordered layout.
Call `refresh()` after a write is acknowledged to include it in the next snapshot.
A write that races refresh can finish while the graph is being built. In
that case, refresh again to see the later write. A failed refresh leaves
the previous snapshot usable.

Refresh can read the entire log and temporarily hold two graphs. After
checking the old log prefix and validating new frames, an indexed reader
can extend its graph in private memory while writers continue. The
[deferred cache limit](architecture.md#shared-snapshots-and-refresh)
ranges from 2,048 to 16,384 accumulated additions. Reopening may need to
catch up the derived indexes. Each successful batch still syncs the log.

Use `vdb_sdk_inspect(path, &info)` to validate metadata without retaining a snapshot. `vdb_sdk_search_batch` takes contiguous row-major float32 queries, a shared optional tag and storage for `count * k` results. Read `written[i]` hits starting at `results + i * k` after success. See the [C example](../examples/full/full_api.c).

The 95% and 99% recall targets apply to approximate vector search. Editable text collections scan passages exactly. Recall@10 is the average fraction of the exact ten nearest neighbors found by approximate search. To tune HNSW, compare the top ten IDs against exact search on representative queries. Try several `ef` values and verify the chosen setting on fresh queries, including your common tag filters. The values 34 and 96 in the [50,000-vector benchmark](performance.md#v014-isolated-linux-comparison) are specific to that dataset.

Separate sessions can search concurrently. Serialize operations on a
single session.

```sh
cmake --install build --config Release --prefix ./install
```

Build the SDK from source for C integration. The installation provides [`include/vector_db.h`](../include/vector_db.h) and the shared library
with C ABI version 1. C and C++ callers can link it directly. Rust, .NET,
and Java can bind the same API through their native interop mechanisms.
Keep the Node addon and shared library together when deploying them.

## Build

Use CMake 3.20+ and a C17 compiler. Enable the Node.js addon if you need it.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DVDB_BUILD_NODE=ON
cmake --build build --config Release
```

Use Node.js 18 or newer. The addon uses Node-API v8. Set
`VDB_NODE_INCLUDE_DIR` at CMake configure
time if CMake cannot find `node_api.h`. On Windows also set
`VDB_NODE_IMPORT_LIBRARY` to the `node.lib` matching the target
architecture. For C and Python alone, the default build configuration
is sufficient.

### Use the bindings from a checkout

For the CPython extension, use CMake 3.26+ with CPython 3.11+ development
headers. Run the following from the repository root.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DVDB_BUILD_PYTHON=ON
cmake --build build --config Release
PYTHONPATH=build/python python -c "from vector_db import _native; print(_native.__file__)"
```

On Windows set `$env:PYTHONPATH = "build/python"` in PowerShell before
running the Python command.

For the portable Python adapter, run `python -m pip install ./bindings/python` or add `bindings/python` to `PYTHONPATH`. Use `VDB_LIBRARY` to point to the absolute path to a custom build of the shared library. The source loader also checks the checkout’s default `build` directory.

For Node.js, import `./bindings/node` from the checkout. To use a source build in another application, install the bindings directory with `npm install /path/to/vector-db/bindings/node` and import `@andrei-tara/vector-db`. Set `VDB_NODE_ADDON` to the absolute path to the built `vector-db.node` for a custom build or an installed source copy.

### Build release archives

Build with the Node.js addon enabled and set `CMAKE_INSTALL_LIBDIR=lib`.
Enable `VDB_BUILD_PYTHON` for platform-specific CPython wheels. The
multi-platform wheel always uses the portable adapter.
On Linux, target glibc 2.28. On macOS, build both architectures with a
macOS 11.0 deployment target. Stage the CMake installs in these directories
under a common parent.

| Target | Install prefix |
| --- | --- |
| Windows x64 | `build/sdk-installs/windows-x64` |
| macOS Apple Silicon and Intel | `build/sdk-installs/macos-universal` |
| Linux x64 | `build/sdk-installs/linux-x64-gnu` |
| Linux ARM64 | `build/sdk-installs/linux-arm64-gnu` |

Build one wheel and one npm tarball from the four prefixes.

```sh
python3 tools/package_sdks.py universal build/sdk-installs build/sdk-packages
```

Each archive carries all four native builds. The Python wheel lists the
supported platform tags, and the runtime loaders select the native library
for the current interpreter. No model or library is fetched during install
or use.

For a smaller SDK archive, pass a single target and its CMake install prefix.

```sh
cmake --install build --config Release --prefix build/staged-sdk
python3 tools/package_sdks.py macos-universal build/staged-sdk build/sdk-packages
python3 tools/verify_sdk_packages.py \
  build/sdk-packages/vector_db_py-0.1.11-cp311-abi3-macosx_11_0_universal2.whl \
  build/sdk-packages/andrei-tara-vector-db-macos-universal-0.1.11.tgz
```

The archive builder uses Python 3.11 or newer and npm. The verification
script installs into fresh temporary directories and tests search,
compaction, and reopening across the two SDKs.

### Prepare packages for PyPI and npm

Follow the [release checklist](package-delivery.md#release-checklist) before publishing. Use the same four install prefixes as the universal build. Start with an empty output directory to keep other release files out of the upload.

```sh
python3 tools/package_sdks.py registry build/sdk-installs build/registry
python3 -m twine check --strict build/registry/*.whl
npm publish --dry-run --access public build/registry/andrei-tara-vector-db-0.1.11.tgz
```

The registry command requires all four CPython extensions and an empty output directory.
It checks eight wheels (portable and stable ABI per platform) and one universal
npm package. It rejects missing extensions, mismatched wheel tags and inconsistent
Python requirements. For a portable-only local build, use an individual platform target.

Run `python tools/verify_pip.py build/registry` on Python 3.10, 3.11 and 3.12
before uploading. The release workflow does this for each supported platform.
The check uses a clean environment and asks pip for the package by name from
the staged wheels. It verifies the installed version, backend and a write/reopen
round trip. Python 3.10 selects ctypes. Supported CPython 3.11 and 3.12
environments select the stable ABI extension.

Run the verification script on each supported platform with its matching wheel and the universal tarball. The commands below are for maintainers preparing a new version. Publish each registry independently. Never upload an already published version. Replace the tarball version with the new version before running npm.

```sh
python3 -m twine upload build/registry/*.whl
npm publish --access public build/registry/andrei-tara-vector-db-VERSION.tgz
```

Only after confirming each registry lists the intended release, verify that exact version in a clean virtual environment and a fresh Node.js project. Replace VERSION below.

```sh
python -m pip install vector-db-py==VERSION
npm install @andrei-tara/vector-db@VERSION
```

### Prepare the Maven Central bundle

Use JDK 17, Gradle 8.13, Python 3.11+ for the [publication checks](package-delivery.md#check-files-before-sharing),
the same four SDK prefixes and the publisher's configured GPG signing key.
The POM declares [Apache-2.0](../LICENSE) for Vector DB.
The library JAR also includes the [Blink-8M MIT license](../models/blink-8m.LICENSE).

```sh
gradle -p bindings/java check centralBundle -PcentralBundle \
  -PsdkInstalls="$PWD/build/sdk-installs"
```

The ZIP in `bindings/java/build/distributions/` contains the library, sources,
Javadoc, POM, signatures and checksums. Upload it under the verified
`io.github.andrei-tara` namespace in the
[Central Publisher Portal](https://central.sonatype.org/publish/publish-portal-upload/).
Verify the dependency in a fresh project with only `mavenCentral()` configured.
