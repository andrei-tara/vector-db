# Vector DB for Python

Search text and numeric vectors inside your application. Vector DB stores data in local files and bundles the native engine and Blink-8M text model. Search works offline after installation.

## Install

Use Python 3.11 or newer in a virtual environment. Install **vector-db-py** and import **vector_db**.

```sh
python -m pip install vector-db-py
```

## Save and retrieve a document

Run this example twice in the same directory. It reopens the collection and updates the same ID.

```python
from pathlib import Path
from vector_db import DocumentCollection

path = Path("help.vdbcol")
open_docs = DocumentCollection if path.exists() else DocumentCollection.create
with open_docs(path) as docs:
    docs.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    hit, = docs.search("restore", k=1, tag=7)
    print(hit.id, hit.passage)
```

Expected output is `101 Restore the database from a scheduled backup.` The context manager closes the collection. Keep the file to reuse it.

For your own float vectors, use `from vector_db import VectorDB`. A vector store uses a separate `.vdb` file with a fixed dimension.

## Compatibility

Wheels cover Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. pip selects the stable ABI extension on compatible CPython builds. The portable adapter also bundles a platform-specific native library.

If pip finds no compatible wheel, check `python --version`, update pip in your virtual environment and check your OS and CPU architecture. Alpine Linux uses musl and cannot use the glibc wheels.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/packaging/v0.1.4-vector-db/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The bundled Blink-8M model is licensed under MIT. Both notices ship in the wheel.
