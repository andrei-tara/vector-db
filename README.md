# Vector DB

Vector DB is an embedded database for vector and document search. Use the CLI to search local files or integrate the C engine into a Python, Node.js, Java, or C application. The release packages include Blink-8M for offline text embedding.

[Java 17+](docs/quickstart.md#java) · [Downloads](docs/quickstart.md#download-vector-db) · [Quickstart](docs/quickstart.md) · [Documentation](docs/README.md) · [Benchmarks](docs/benchmarks.md)

## Performance

| DEEP10M search | Estimated p95 at 95% recall@10 | Estimated p95 at 99% recall@10 |
| --- | ---: | ---: |
| **Vector DB** | 0.39 ms | 1.30 ms |
| Faiss | 0.55 ms | 2.20 ms |
| hnswlib | 0.62 ms | 2.46 ms |
| USearch | 3.16 ms | 7.07 ms |
| LanceDB | 21.03 ms | 69.01 ms |

![DEEP10M estimated p95 search latency for Vector DB, Faiss, hnswlib, USearch, and LanceDB at 95% and 99% recall@10](results/vector-db-deep10m.png)

[Reproduce this chart](docs/performance.md#reproduce-the-deep10m-chart)

All five engines searched the same 10 million vectors with one worker each. The p95 figures are interpolated at the two recall targets. Vector DB used its optional reordered HNSW layout. [DEEP10M methodology](docs/performance.md#five-engine-deep10m-comparison)

On SciFact, Vector DB’s HNSW search had **18% lower p95 latency** than Faiss at the same 94.97% recall@10, measuring 22.5 µs and 27.5 µs respectively. [SciFact benchmark](docs/native-embedding-research.md#a-sorted-candidate-list-for-low-ef-hnsw)

## Quickstart

Download and extract the [CLI archive](docs/quickstart.md#download-vector-db). In the extracted directory, run a search against the bundled example documents.

```sh
./vector-db search-docs --builtin 1 128 "How does a database recover after an incomplete log write?" examples/recovery.txt examples/planner.txt
```

In PowerShell, start the command with `.\vector-db.exe`. The result includes the matching passage from `examples/recovery.txt`, its byte range, and its distance. See the [Python](docs/quickstart.md#python) and [Node.js and TypeScript](docs/quickstart.md#nodejs-and-typescript) guides to run local search in an application.

## Documentation

- [Search text files](docs/native-text-search.md) and save a reusable CLI snapshot.
- [Create an editable document collection](docs/sdk.md#editable-offline-document-collections) with tag filters, updates, deletes, and compaction.
- [Search with your own vectors](docs/usage.md#command-line) using exact search or HNSW.
- [Integrate the C engine](docs/sdk.md#sessions-and-c-integration) or [build and test from source](docs/usage.md#build-and-test).

## When the planner switches

Vector search defaults to exact. Use `--ef` to select HNSW directly or `--policy` to choose between them using a calibrated policy. A narrow tag filter can leave few enough candidates for an exact scan to be faster. Broader queries can benefit from HNSW. Use `--explain` to see the chosen route and eligible count.

The planner switched to HNSW at the 35% eligibility bucket on the recorded GloVe workload. The crossover depends on the dataset, filters, and recall target. Editable document collections use exact search. [Planner design](docs/architecture.md#query-planner) · [Planner benchmark](docs/benchmarks.md#filter-aware-query-planner)
