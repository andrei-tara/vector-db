# Embedded SDK

The embedded SDK calls Vector DB’s shared C library in the application
process. Python, Node.js, and C can share a vector database or an editable
document collection. The vector API works with the same `.vdb` files as
the CLI and supports reusable read sessions.

## Install SDK archives offline

Use Python 3.10 or newer for the wheel, and Node.js 18 or newer for the
npm package. Each archive contains the native library and embedded
Blink-8M model. Download the archive matching your platform before
going offline.

| Platform | Python wheel suffix | Node.js package name |
| --- | --- | --- |
| Windows x64 | `win_amd64.whl` | `vector-db-native-windows-x64` |
| macOS Universal | `macosx_11_0_universal2.whl` | `vector-db-native-macos-universal` |
| Linux x64 with glibc 2.28+ | `manylinux_2_28_x86_64.whl` | `vector-db-native-linux-x64-gnu` |
| Linux ARM64 with glibc 2.28+ | `manylinux_2_28_aarch64.whl` | `vector-db-native-linux-arm64-gnu` |

For example, install the Windows x64 files from a local directory.

```sh
python -m pip install --no-index --no-deps ./vector_db_native-0.1.0-py3-none-win_amd64.whl
npm install --offline --ignore-scripts --no-audit --no-fund ./vector-db-native-windows-x64-0.1.0.tgz
```

Python imports `DocumentCollection` from `vector_db_native`. Node.js
and TypeScript import it from the package name in the table. Either SDK
can open the same editable collection file.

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

To create SDK archives, build with the Node.js addon enabled and set
`CMAKE_INSTALL_LIBDIR=lib`. Select the target build and its matching
package label from `tools/package_sdks.py --help`. For Linux wheels with
the tags above, target glibc 2.28. For the macOS Universal wheel, build
both architectures with a macOS 11.0 deployment target.

```sh
cmake --install build --config Release --prefix build/staged-sdk
python3 tools/package_sdks.py macos-universal build/staged-sdk build/sdk-packages
python3 tools/verify_sdk_packages.py \
  build/sdk-packages/vector_db_native-0.1.0-py3-none-macosx_11_0_universal2.whl \
  build/sdk-packages/vector-db-native-macos-universal-0.1.0.tgz
```

The archive builder uses Python 3.11 or newer and npm. The verification
script installs into fresh temporary directories and tests search,
compaction, and reopening across the two SDKs.

## Create and query a database in Python

Install the Python client from the checkout with Python 3.10 or newer.
Set `VDB_LIBRARY` to the absolute path to the built shared library
(`libvector_db.so`, `libvector_db.dylib`, or `vector_db.dll`).

```sh
python -m pip install ./bindings/python
```

```python
from vector_db_native import VectorDB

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
contiguous float32 buffers. For offline use straight from the checkout,
add `bindings/python` to `PYTHONPATH` to use the client without installing it.

## Query the same file in Node.js

Run this example from the checkout that contains the build, in the
same working directory as the Python example. When using
`npm install ./bindings/node` in another application, set
`VDB_NODE_ADDON` to the absolute path to the built
`vector-db-native.node` and import `vector-db-native`.

```javascript
const { VectorDB } = require("./bindings/node");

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
Call `refresh()` after writes to see the latest committed snapshot.
Separate sessions can search concurrently. Serialize operations on a
single session.

```sh
cmake --install build --config Release --prefix ./install
```

The installation provides `include/vector_db.h` and the shared library
with C ABI version 1. C and C++ callers can link it directly. Rust, .NET,
and Java can bind the same API through their native interop mechanisms.
Keep the Node addon and shared library together when deploying them.

## Editable offline document collections

On Windows, Linux, and macOS the shared library includes the checked-in
Blink-8M model. Once built, the SDK chunks and embeds text locally. Use
the library with the Python or Node.js binding from the same checkout.
The collection can move between these platforms as a single `.vdbcol` file.

Create a collection and add help-center documents in Python.

```python
from vector_db_native import DocumentCollection

with DocumentCollection.create("help.vdbcol", chunk_tokens=128) as help_center:
    help_center.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    help_center.upsert(102, "Reset your password using the account recovery email.", tag=8)
```

Open the file in Node.js, search within one tag, then update and delete
documents.

```javascript
const { DocumentCollection } = require("./bindings/node");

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
with DocumentCollection("help.vdbcol") as help_center:
    hit, = help_center.search("Restore the snapshot to a staging database first.", tag=7)
    assert hit.id == 101
    assert help_center.search("password recovery", tag=8) == []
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
[CLI text snapshot commands](usage.md) use a separate file format.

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
