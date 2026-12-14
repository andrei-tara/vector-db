# Vector DB

A local C17 vector database for semantic search over embeddings and
integer tags. It combines a checksummed append-only store, exact squared L2
search, and HNSW. A query planner can select a search path using the number of
rows that match a filter, and `--explain` shows the decision.

The [native text quickstart](docs/native-text-search.md) shows how to embed
text and search documents from the C CLI without Python.

## Quickstart

Build from the repository root with CMake 3.20+ and a C17 compiler. The
example below uses Python 3.10+. The same commands work on Linux, macOS,
and Windows.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
python -m examples.document_search
```

Use `python3` if that is the name of your Python executable. The example
searches a small help center by category and prints source passages.
It uses the Python standard library and runs offline. With your own embeddings:

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from vector_db import VectorDB

with TemporaryDirectory() as directory:
    db = VectorDB(Path(directory) / "docs.vdb")
    db.create(dimensions=3)
    db.add(101, [1, 0, 0], tag=7)
    db.add(102, [0, 1, 0], tag=8)
    db.add(103, [2, 0, 0], tag=7)
    hits = db.search([1, 0, 0], k=2, tag=7)
    print([(hit.id, hit.squared_distance) for hit in hits])
    # [(101, 0.0), (103, 1.0)]
```

## Measured behavior

On 25,000 GloVe embeddings, the calibrated planner chose exact search through
the 20% eligibility bucket and HNSW starting at 35%. On a fresh holdout at 75%
eligibility, the buffered policy reached **97.89% recall@10 at 27 µs p95**.
Exact search took **116 µs p95**. These are warm, in-process timings on one
corpus. The comparison with Faiss and sqlite-vec reports the latency and recall
of each engine separately. [Benchmark results and reproduction](docs/benchmarks.md)

## Documentation

| Guide | What you’ll find |
| --- | --- |
| [Build and use Vector DB](docs/usage.md) | Platform setup, CLI and Python examples, batch search, persistent read sessions |
| [Local RAG tutorial](docs/local-rag.md) | Index real documents, rerank passages, and generate answers from cited passages offline after setup |
| [Engine design](docs/architecture.md) | File format, recovery, HNSW, and planner behavior |
| [Benchmarks](docs/benchmarks.md) | Filtered and unfiltered results, recall, and reproduction |
| [Performance roadmap](docs/performance.md) | Application-path baseline, optimization order, and reference projects |

This is an insert-only prototype for local files. The [engine design](docs/architecture.md#scope)
describes its durability and index lifetime.
