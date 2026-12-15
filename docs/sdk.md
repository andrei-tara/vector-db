# Embedded SDK

The embedded SDK calls Vector DB’s shared C library in the application
process. Python, Node.js, and C applications can write and query the same
`.vdb` files as the CLI. Version 1 supports creating a database, appending
vectors with a numeric tag, and opening a reusable read session.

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

The SDK is available as a source build. The [native text commands](usage.md)
cover local document indexing and Blink-8M text search. They use a document
index distinct from the SDK's vector files.
