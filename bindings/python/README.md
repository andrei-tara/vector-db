# Vector DB for Python

Search text or numeric vectors in a local file from Python. The wheel includes the native database and Blink-8M model, so text search works offline without a server or API key.

**0.1.7.post1** corrects the Python version requirement on PyPI so Python 3.10 can install the package directly. The Python code and native libraries are identical to those in [Vector DB 0.1.7](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.7).

`open` creates a missing file or reuses the data already on disk. Use `DocumentCollection` for text and `VectorDB` for vectors you already have. Store them in separate files.

[API reference](#api-reference) · [Complete API example](#complete-api-example) · [Supported platforms](#compatibility) · [Using 0.1.4?](https://github.com/andrei-tara/vector-db/blob/main/docs/quickstart-0.1.4.md#python)

## Rare tag filters

A tagged approximate search can return fewer than `k` eligible hits. Use `db.read_session(ef=96, filter_fallback=True)` to retry an underfilled query with an exact scan on the same snapshot. This can increase latency. A full approximate result still has approximate ranking. Use the default exact reader for guaranteed ranking.

## Install

Use Python 3.10 or newer in a virtual environment. Install `vector-db-py` from PyPI and import it as `vector_db`.

```sh
python -m pip install vector-db-py
```

Python 3.10 uses the ctypes adapter. On compatible CPython 3.11+ installations, pip selects the native extension. Both include the same database engine.

To upgrade an existing installation or pin this release, run the following command.

```sh
python -m pip install vector-db-py==0.1.7.post1
```

To check the installed version, run `python -m pip show vector-db-py` in the same environment.

## Save and retrieve a document

Save this as `search_docs.py` in a writable directory. Run `python search_docs.py` twice. The first run creates the collection. The second opens it and updates the same ID.

```python
from vector_db import DocumentCollection

with DocumentCollection.open("help.vdbcol") as docs:
    docs.upsert(101, "Restore the database from a scheduled backup.", tag=7)
    hit = docs.search("restore", k=1, tag=7)[0]
    print(hit.id, hit.passage)
```

The tag limits the search to documents in group 7. Expected output is `101 Restore the database from a scheduled backup.` The context manager closes the collection. Keep the file to reuse it.

## Search numeric vectors

Use a separate file for these two-dimensional vectors. The example seeds an empty store once. Vector IDs must be unique.

```python
from vector_db import VectorDB

with VectorDB.open("items.vdb", dimensions=2) as db:
    if db.info.records == 0:
        db.add_batch([1, 2], [[1, 2], [8, 9]])
    hit = db.search([1, 3], k=1)[0]
    print(hit.id, hit.squared_distance)  # 1 1.0
```

Opening an existing file validates its contents and dimensions. Direct searches check for changes and reuse the exact snapshot while it stays current. Use a read session to pin a snapshot or enable HNSW.

Pass rows or a contiguous two-dimensional float32 matrix to `db.search_batch(queries, k=5, tag=None)`. Each input row gets its own list of hits in input order. The batch uses one snapshot and one optional tag filter. Keep input buffers unchanged until the call returns.

For batch writes, `db.add_batch(ids, rows, tags=tags)` accepts ordinary rows or a two-dimensional NumPy array. Contiguous native float32 matrices avoid a row-by-row conversion. Keep buffers unchanged until the call returns. Call `reader.refresh()` to see new writes in an existing vector read session.

## API reference

Pass a string or a `pathlib.Path`. Use `with` for stores, collections and readers. Both objects expose their absolute path as `.path`. A search returns up to five hits by default. Check for an empty result before taking the first hit. Omit the tag to search all groups. Writes default to tag zero.

### Text collections

| Call | Behavior |
| --- | --- |
| `DocumentCollection.open(path)` | Open the saved collection or create one with 128 tokens per passage. |
| `DocumentCollection.open(path, chunk_tokens=128)` | Set the passage limit for new files. Existing files keep their saved limit. |
| `docs.upsert(id, text, tag=7)` | Insert a document or replace its text and tag. |
| `docs.search(query, k=5, tag=None)` | Return matching passages with document IDs, tags, distances and UTF-8 byte offsets. |
| `docs.delete(id)` | Remove the document from search results. |
| `docs.set_auto_compaction(bytes)` | Compact automatically at the obsolete-byte threshold. Zero disables it. |
| `docs.compact()` | Reclaim space and return `before_bytes` and `after_bytes`. |
| `docs.close()` | Release the collection handle. |

A document hit includes `byte_start` and `byte_end`. The start is inclusive and the end is exclusive.

### Vector stores

| Call | Behavior |
| --- | --- |
| `VectorDB.open(path, dimensions=2)` | Create a two-dimensional store or check that the saved width matches. A mismatch leaves existing data intact. |
| `VectorDB.open(path)` | Read the dimensions from an existing store. A missing file requires dimensions. |
| `db.info` | Validate dimensions and count records without loading the vectors. |
| `db.add(id, vector, tag=7)` | Append one vector with a unique ID. |
| `db.add_batch(ids, rows, tags=tags)` | Append one row per ID in a single batch. Tags are optional. |
| `db.search(vector, k=5, tag=None)` | Search the latest committed snapshot exactly. Each hit includes an ID and `squared_distance`. |
| `db.search_batch(queries, k=5, tag=None)` | Search multiple queries on one current exact snapshot. |
| `db.close_writer()`, `db.close()` | Both release the writer. `close()` also releases the direct search snapshot. Independent readers stay open. |

Python accepts rows or a contiguous two-dimensional float32 buffer. Keep inputs unchanged until the write completes.

### Repeated vector searches

| Call | Behavior |
| --- | --- |
| `db.read_session()` | Open a reusable exact snapshot. |
| `db.read_session(ef=32, reorder_graph=True)` | Open an approximate HNSW reader. A positive `ef` controls search breadth. |
| `reader.info` | Get the dimensions and record count visible to this reader. |
| `reader.search(vector, k=5, tag=None)` | Search the current snapshot. |
| `reader.search_batch(queries, k=5, tag=None)` | Search multiple queries on the pinned exact or HNSW snapshot. |
| `reader.search_pairs(vector, k=5, tag=None)` | Return pairs of ID and squared distance. |
| `reader.refresh()` | Include later writes and return updated metadata. |
| `reader.close()` | Release the snapshot. |

### Explicit creation and compatibility

Use `DocumentCollection.create(path)` to require a new file or `DocumentCollection(path)` to require an existing one. The same passage limit option is available on `create`. For vectors, `VectorDB(path)` selects a path and `db.create(dimensions=2)` explicitly creates the store. The earlier `DocumentCollection.open_or_create(path)` and `VectorDB.open_or_create(path, dimensions=2)` still work.

Both constructors and their `open` methods accept `library=...` for a custom native library. `DocumentCollection.create` accepts it too. Native failures raise `VectorDBError` with a `status` code.

## Complete API example

Run this example as often as you like. It uses temporary files and cleans them up on exit. First it edits and compacts a collection, then reopens it and retrieves document 101. Next it inserts three vectors, opens a snapshot and adds a fourth vector. With tag 7, the reader returns ID 1 before refresh and ID 4 afterward. HNSW also returns ID 4 at squared distance zero.

Save as `full_api.py` and run `python full_api.py`.

```python
"""Run with Python 3.10+ and vector-db-py 0.1.7.post1."""
from pathlib import Path
from tempfile import TemporaryDirectory

from vector_db import DocumentCollection, VectorDB


def documents(path: Path) -> None:
    with DocumentCollection.open(path, chunk_tokens=128) as docs:
        docs.set_auto_compaction(1024 * 1024)
        docs.upsert(101, "Old backup instructions.", tag=7)
        docs.upsert(102, "Reset your password.", tag=8)
        docs.upsert(101, "Restore the database from a backup.", tag=7)
        docs.delete(102)
        stats = docs.compact()
        print("Bytes reclaimed:", stats.before_bytes - stats.after_bytes)

    with DocumentCollection.open(path) as docs:
        hit = docs.search("restore", k=1, tag=7)[0]
        print("Document:", hit.id, hit.passage)
        assert hit.id == 101 and hit.tag == 7
        assert not docs.search("password", tag=8)


def vectors(path: Path) -> None:
    query = [1, 3]
    with VectorDB.open(path, dimensions=2) as db:
        db.add(1, [1, 2], tag=7)
        db.add_batch([2, 3], [[8, 9], [1, 3]], tags=[7, 8])
        db.close_writer()  # Optional. A later write opens a new writer.

    with VectorDB.open(path) as db:
        print("Closest:", db.search(query, k=1)[0].id)  # 3, across all tags
        rows = db.search_batch([query, [8, 9]], k=1)
        assert [row[0].id for row in rows] == [3, 2]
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

## Offline installation

On a connected machine with the same Python version, OS and CPU, download the wheel. Copy the `wheels` directory to the offline machine and run the second command there.

```sh
python -m pip download --only-binary=:all: --dest wheels vector-db-py==0.1.7.post1
python -m pip install --no-index --find-links wheels vector-db-py==0.1.7.post1
```

## Compatibility

Wheels cover Windows x64, macOS 11+ on Intel and Apple Silicon, and Linux x64 and ARM64 with glibc 2.28+. pip selects the stable ABI extension on compatible CPython builds. The portable adapter also bundles a platform-specific native library.

If pip finds no compatible wheel, check `python --version`, update pip in your virtual environment and check your OS and CPU architecture. Alpine Linux uses musl and cannot use the glibc wheels.

[SDK guide](https://github.com/andrei-tara/vector-db/blob/main/docs/sdk.md) · [Report an issue](https://github.com/andrei-tara/vector-db/issues)

Vector DB is licensed under Apache-2.0. The bundled Blink-8M model is licensed under MIT. Both notices ship in the wheel.
