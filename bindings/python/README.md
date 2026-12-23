# Vector DB for Python

Search text and numeric vectors inside your application. Vector DB stores data in local files and bundles the native engine and Blink-8M text model. Search works offline after installation.

> **0.1.5 preview** — The commands below apply once the package is published. For the current release, use the [0.1.4 quickstart](https://github.com/andrei-tara/vector-db/blob/v0.1.4/docs/quickstart.md#python).

[Jump to the complete API example](#complete-api-example)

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

## Complete API example

Run this example as often as you like. It uses temporary files and cleans them up on exit. First it edits and compacts a collection, then reopens it and retrieves document 101. Next it inserts three vectors, opens a snapshot and adds a fourth vector. With tag 7, the reader returns ID 1 before refresh and ID 4 afterward. HNSW also returns ID 4 at squared distance zero.

Save as `full_api.py` and run `python full_api.py`.

```python
"""Run with Python 3.11+ and vector-db-py 0.1.5."""
from pathlib import Path
from tempfile import TemporaryDirectory

from vector_db import DocumentCollection, VectorDB


def documents(path: Path) -> None:
    with DocumentCollection.create(path, chunk_tokens=128) as docs:
        docs.set_auto_compaction(1024 * 1024)
        docs.upsert(101, "Old backup instructions.", tag=7)
        docs.upsert(102, "Reset your password.", tag=8)
        docs.upsert(101, "Restore the database from a backup.", tag=7)
        docs.delete(102)
        stats = docs.compact()
        print("Bytes reclaimed:", stats.before_bytes - stats.after_bytes)

    with DocumentCollection.open_or_create(path) as docs:
        hit = docs.search("restore", k=1, tag=7)[0]
        print("Document:", hit.id, hit.passage)
        assert hit.id == 101 and hit.tag == 7
        assert not docs.search("password", tag=8)


def vectors(path: Path) -> None:
    query = [1, 3]
    with VectorDB(path) as db:
        db.create(dimensions=2)
        db.add(1, [1, 2], tag=7)
        db.add_batch([2, 3], [[8, 9], [1, 3]], tags=[7, 8])
        db.close_writer()  # Optional. A later write opens a new writer.

    with VectorDB.open_or_create(path, dimensions=2) as db:
        print("Closest:", db.search(query, k=1)[0].id)  # 3, across all tags
        with db.read_session() as reader:
            print("Snapshot:", reader.info.dimensions, reader.info.records)
            db.add(4, query, tag=7)
            assert reader.search(query, k=1, tag=7)[0].id == 1
            assert db.search(query, k=1, tag=7)[0].id == 4
            info = reader.refresh()
            print("After refresh:", info.records)
            pairs = reader.search_pairs(query, k=2, tag=7)
            print("ID and squared distance:", pairs)
            assert pairs == [(4, 0.0), (1, 1.0)]

        # A positive ef selects approximate HNSW search.
        with db.read_session(ef=32, reorder_graph=True) as index:
            hit = index.search(query, k=1, tag=7)[0]
            print("HNSW:", hit.id, hit.squared_distance)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        documents(Path(folder) / "help.vdbcol")
        vectors(Path(folder) / "items.vdb")
```

## Compatibility

Wheels cover Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. pip selects the stable ABI extension on compatible CPython builds. The portable adapter also bundles a platform-specific native library.

If pip finds no compatible wheel, check `python --version`, update pip in your virtual environment and check your OS and CPU architecture. Alpine Linux uses musl and cannot use the glibc wheels.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/main/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The bundled Blink-8M model is licensed under MIT. Both notices ship in the wheel.
