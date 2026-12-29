"""Run with Python 3.10+ and vector-db-py 0.1.10."""
from pathlib import Path
from tempfile import TemporaryDirectory

from vector_db import DocumentCollection, VectorDB


def documents(path: Path) -> None:
    with DocumentCollection.open(path, chunk_tokens=128) as docs:
        docs.set_auto_compaction(1024 * 1024)
        docs.upsert(101, "Old backup instructions.", tag=7)
        docs.upsert(102, "Update your billing address.", tag=8)
        docs.upsert(101, "Restore the database from a backup.", tag=7)
        docs.delete(102)
        stats = docs.compact()
        print("Bytes reclaimed:", stats.before_bytes - stats.after_bytes)

    with DocumentCollection.open(path) as docs:
        hit = docs.search("restore", k=1, tag=7)[0]
        print("Document:", hit.id, hit.passage)
        assert hit.id == 101 and hit.tag == 7
        assert not docs.search("billing", tag=8)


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
