# Vector DB

On SciFact, Vector DB's HNSW search had **18% lower p95 latency than Faiss**
at the same 94.97% recall@10. Vector DB measured **22.5 µs** and Faiss measured
**27.5 µs**. [SciFact benchmark](docs/native-embedding-research.md#a-sorted-candidate-list-for-low-ef-hnsw)

| DEEP10M search | Estimated p95 at 95% recall@10 | Estimated p95 at 99% recall@10 |
| --- | ---: | ---: |
| **Vector DB** | 0.39 ms | 1.30 ms |
| Faiss | 0.55 ms | 2.20 ms |
| hnswlib | 0.62 ms | 2.46 ms |
| USearch | 3.16 ms | 7.07 ms |
| LanceDB | 21.03 ms | 69.01 ms |

![DEEP10M estimated p95 search latency for Vector DB, Faiss, hnswlib, USearch, and LanceDB at 95% and 99% recall@10](results/vector-db-deep10m.png)

[Reproduce this chart](docs/performance.md#reproduce-the-deep10m-chart)

All five engines searched the same 10 million vectors with one search worker
each. Vector DB used its optional `--reorder-graph` layout. The p95 values
are interpolated at the two recall targets.
[DEEP10M methodology and chart](docs/performance.md#five-engine-deep10m-comparison)

A local C17 vector database for semantic search over embeddings and
integer tags. It combines a checksummed append-only store, exact squared L2
search, and HNSW. A query planner can select a search path using the number of
rows that match a filter, and `--explain` shows the decision.

## Native text search

The checkout includes the pinned Blink-8M weights and vocabulary. The C CLI
can search documents offline as soon as it is built. [Native text search](docs/native-text-search.md)

| Command | What it does |
| --- | --- |
| `pack-model` | Saves the vocabulary and 256-dimensional weights in one file for faster startup. |
| `embed` | Converts a text string into a 256-dimensional CSV vector. |
| `search-docs` | Chunks UTF-8 documents, embeds the passages, and returns the best matching passage per document with its source and byte range. |
| `index-docs` | Saves document text, passage offsets, and embeddings in one reusable index file. |
| `search-doc-index` | Reopens a saved index for one query or a batch of queries. |
| `bench-chunks` | Compares retrieval quality across chunk sizes using labeled queries. |

An optional Windows, Linux, or macOS build embeds Blink-8M in the executable.
Use `--builtin` in the model position to search with just the executable and
your documents. [Build with embedded Blink-8M](docs/native-text-search.md#build-with-embedded-blink-8m)

```sh
./build/vector-db search-docs models/blink-8m.vdbmodel 2 128 \
  'What happens if a write is interrupted before a complete record is written?' \
  docs/architecture.md docs/usage.md docs/local-rag.md
```

For repeated queries, build the index once with `index-docs` and reopen it
with `search-doc-index`. Both commands run in C without Python.
[Saved-index quickstart and benchmark](docs/native-text-search.md#reopen-a-document-index)

The CLI and Python adapter accept precomputed vectors. The
[Python RAG tutorial](docs/local-rag.md) shows how to retrieve and rerank
passages and generate answers from them.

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

To keep searches in-process, use the [embedded SDK](docs/sdk.md). Python,
Node.js, and C can open the same database files and reuse a read session
across queries. The [editable document collection](docs/sdk.md#editable-offline-document-collections)
adds local Blink-8M text search, tag filters, updates, and deletes.

## When the planner switches

In a help center, a search scoped to one product category may match a small
fraction of the catalog. Exact search scores only those matching vectors. A
broader search may benefit from HNSW. With `--policy`, the planner selects the
largest calibrated eligibility bucket at or below the share of rows that match
the filter. The policy selects exact search or an HNSW search breadth for each
bucket based on measured latency and recall.

Exact search is the default. The planner also uses exact search when fewer
than 1% of rows match, when fewer than `k` rows match, or when the policy's row
count, dimensions, or `k` differ from the query and index. If HNSW returns too
few matching hits, the planner falls back to exact search. Use `--explain` with
`--policy` to see the selected route. [Planner design](docs/architecture.md#query-planner)

On 25,000 GloVe embeddings, the calibrated planner chose exact search through
the 20% eligibility bucket and switched to HNSW at **35%** on that workload.
On a fresh holdout at 75% eligibility, the buffered policy reached **97.89%
recall@10 at 27 µs p95**. Exact search took **116 µs p95**. These are warm,
in-process timings. [GloVe planner benchmark](docs/benchmarks.md#filter-aware-query-planner) ·
[Filtered DEEP10M benchmark](docs/performance.md#hnsw-workspaces-on-deep10m)

## Documentation

| Guide | What you’ll find |
| --- | --- |
| [Build and use Vector DB](docs/usage.md) | Platform setup, CLI and Python examples, batch search, persistent read sessions |
| [Embedded SDK](docs/sdk.md) | Shared C library, Python and Node.js bindings, and application integration |
| [Local RAG tutorial](docs/local-rag.md) | Index real documents, rerank passages, and generate answers from cited passages offline after setup |
| [Engine design](docs/architecture.md) | File format, recovery, HNSW, and planner behavior |
| [Benchmarks](docs/benchmarks.md) | Filtered and unfiltered results, recall, and reproduction |
| [Performance roadmap](docs/performance.md) | Application-path baseline, optimization order, and reference projects |

This is an insert-only prototype for local files. The [engine design](docs/architecture.md#scope)
describes its durability and index lifetime.
