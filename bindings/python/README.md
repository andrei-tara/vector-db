# Vector DB for Python

Search text and numeric vectors inside your application. Vector DB stores data in local files and bundles the native engine and Blink-8M text model. Search works offline after installation.

> **0.1.5 preview** — The commands below apply once the package is published. For the current release, use the [0.1.4 quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.4/docs/quickstart.md#python).

## Install

Use Python 3.11+ in a virtual environment. The package name is `vector-db-py`. Import it as `vector_db`. The wheel includes the model and native library.

```sh
python -m pip install vector-db-py==0.1.5
```

To confirm the installation, run `python -m pip show vector-db-py` with the same Python interpreter you use for your app.

## Save and retrieve a document

Save this as `search_docs.py` in a writable directory. Run `python search_docs.py` twice. The first run creates the collection. The second opens it and updates the same ID.

```python
from vector_db import DocumentCollection

with DocumentCollection.open_or_create("help.vdbcol") as docs:
    docs.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    hit = docs.search("restore", k=1, tag=7)[0]
    print(hit.id, hit.passage)
```

The tag limits the search to documents in group 7. Expected output is `101 Restore the database from a scheduled backup.` The context manager closes the collection. Keep the file to reuse it.

Use `DocumentCollection.create(path)` to require a new file or `DocumentCollection(path)` to require an existing one.

## Search numeric vectors

Start with a new file. Each row has two coordinates. To run the example again, skip the batch insertion because vector IDs must be unique.

```python
from vector_db import VectorDB

with VectorDB.open_or_create("items.vdb", dimensions=2) as db:
    db.add_batch([1, 2], [[1, 2], [8, 9]])
    hit = db.search([1, 3], k=1)[0]
    print(hit.id, hit.squared_distance)  # 1 1.0
```

Opening an existing file validates its contents and dimensions. Each `db.search()` loads a fresh snapshot and searches it exactly. For repeated queries, reuse a reader from `db.read_session()` and close it when finished.

For batch writes, `db.add_batch(ids, rows, tags=tags)` accepts ordinary rows or a two-dimensional NumPy array. Contiguous native float32 matrices avoid a row-by-row conversion. Keep buffers unchanged until the call returns. Call `reader.refresh()` to see new writes in an existing vector read session.

## Compatibility

Wheels cover Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. pip selects the stable ABI extension on compatible CPython builds. The portable adapter also bundles a platform-specific native library.

If pip finds no compatible wheel, check `python --version`, update pip in your virtual environment and check your OS and CPU architecture. Alpine Linux uses musl and cannot use the glibc wheels.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/main/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The bundled Blink-8M model is licensed under MIT. Both notices ship in the wheel.
