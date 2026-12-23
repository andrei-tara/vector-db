# Vector DB

Vector DB is an embedded database for vector and document search. Use the CLI to search local files or integrate the C engine into a Python, Node.js, Java, or C application. The release packages include Blink-8M for offline text embedding.

[Python](docs/quickstart.md#python) · [Node.js and TypeScript](docs/quickstart.md#nodejs-and-typescript) · [Java](docs/quickstart.md#java) · [CLI](docs/quickstart.md#cli) · [C](docs/sdk.md#sessions-and-c-integration) · [Benchmarks](#performance)

**0.1.5 preview** · [Run a complete example](examples/full/README.md) in Python, Node.js, TypeScript, Java or C. Each covers document editing, vector batches, filtered search, snapshot refresh and HNSW.

## Quickstart

| Client | Available package | Get started |
| --- | --- | --- |
| Python 3.11+ | [PyPI 0.1.4](https://pypi.org/project/vector-db-py/) | `python -m pip install vector-db-py`, then `from vector_db import VectorDB` |
| Java 17+ | [Maven Central 0.1.4](https://repo.maven.apache.org/maven2/io/github/andrei-tara/vector-db/0.1.4/) | [Add the Maven or Gradle dependency](bindings/java/README.md#install-from-maven-central) |
| Node.js 18+ and TypeScript | [npm 0.1.4](https://www.npmjs.com/package/@andrei-tara/vector-db) | `npm install @andrei-tara/vector-db` |
| CLI | [GitHub archives v0.1.4](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.4) | [Choose a platform and verify the checksum](docs/quickstart.md#download-vector-db) |

[Delivery status and supported platforms](docs/package-delivery.md) · [Migrating from v0.1.3](docs/sdk.md#registry-installation)

[Build a searchable help center](docs/quickstart.md) in Python, Node.js, or Java. Add two documents, search by meaning, then reopen the collection from disk. The model runs locally without an API key or server.

To search files from the terminal, download and extract the [CLI archive](docs/quickstart.md#download-vector-db). In the extracted directory, run a search against the bundled example documents.

```sh
./vector-db search-docs --builtin 1 128 "How does a database recover after an incomplete log write?" examples/recovery.txt examples/planner.txt
```

In PowerShell, start the command with `.\vector-db.exe`. The result includes the matching passage from `examples/recovery.txt`, its byte range, and its distance.

## Performance

### v0.1.4 batch writes and search

On a Linux server with 50,000 DEEP vectors, synced batches of 512 vectors took **79% less time in Python** and **28% less time with Node.js typed rows** than the v0.1.3 baseline. Search rankings matched at 95.11% and 99.02% recall. The throughput measurements leave room for small regressions.

[Isolated Linux results and regression checks](docs/performance.md#v014-isolated-linux-comparison)

### P1 batch writes (v0.1.3)

On Linux with 50,000 DEEP vectors, one batch of 100 rows reached **3,654 writes/s** versus **150 writes/s** for 100 individually synced calls in v0.1.2. The batch shares one sync before returning success. Individual writes stayed near 151/s. Peak process memory in the reordered reader trial fell from **81.7 to 50.3 MiB**.

[Benchmark data and search recall](docs/performance.md#p1-batch-writes-and-refresh-memory) · [Batch APIs and recovery](docs/sdk.md#durable-batch-writes)

### Durable vector writes in v0.1.2

On 50,000 DEEP vectors, reusing a Python `VectorDB` instance increased throughput from **38.7 to 151.5 individually synced writes per second**. Refreshing a reordered HNSW reader after 100 additions took **150 ms**, down from 12.64 s. We detected no significant change in warm search throughput at 95% or 99% recall@10.

[Write trials and paired search results](docs/performance.md#durable-vector-writes-and-refresh)

### Earlier SDK comparison with Faiss on 50,000 vectors

On a shared Linux server with AVX-512, Python’s default `search()` measured **30.16 µs at 95% recall@10** and **62.53 µs at 99%** in a warm read session. These are median round p95 elapsed times, 27% and 26% lower than Faiss on the same 96-dimensional DEEP sample. Node.js and Java also recorded lower median p95 times than Faiss at both targets.

[Compare all three SDKs, AVX2 and AVX-512](docs/performance.md#sdk-search-on-50000-deep-vectors) · [Per-round estimates](results/deep96-sdk-rounds.csv)

### DEEP10M engine comparison

| DEEP10M search | Estimated p95 at 95% recall@10 | Estimated p95 at 99% recall@10 |
| --- | ---: | ---: |
| **Vector DB** | 0.39 ms | 1.30 ms |
| Faiss | 0.55 ms | 2.20 ms |
| hnswlib | 0.62 ms | 2.46 ms |
| USearch | 3.16 ms | 7.07 ms |
| LanceDB | 21.03 ms | 69.01 ms |

![DEEP10M estimated p95 search latency for Vector DB, Faiss, hnswlib, USearch, and LanceDB at 95% and 99% recall@10](results/vector-db-deep10m.png)

[Reproduce this chart](docs/performance.md#reproduce-the-deep10m-chart)

These are warm vector searches after index setup. They exclude text embedding, SDK startup, and document search. All five engines searched the same 10 million vectors with one worker each. The p95 figures are interpolated at the two recall targets. Vector DB used its optional reordered HNSW layout. [DEEP10M methodology](docs/performance.md#five-engine-deep10m-comparison)

On SciFact, Vector DB’s HNSW search had **18% lower p95 latency** than Faiss at the same 94.97% recall@10, measuring 22.5 µs and 27.5 µs respectively. [SciFact benchmark](docs/native-embedding-research.md#a-sorted-candidate-list-for-low-ef-hnsw)

## Documentation

- [Search text files](docs/native-text-search.md) and save a reusable CLI snapshot.
- [Create an editable document collection](docs/sdk.md#editable-offline-document-collections) with tag filters, updates, deletes, and compaction.
- [Search with your own vectors](docs/usage.md#command-line) using exact search or HNSW.
- [Integrate the C engine](docs/sdk.md#sessions-and-c-integration) or [build and test from source](docs/usage.md#build-and-test).

## When the planner switches

Vector search defaults to exact. Use `--ef` to select HNSW directly or `--policy` to choose between them using a calibrated policy. A narrow tag filter can leave few enough candidates for an exact scan to be faster. Broader queries can benefit from HNSW. Use `--explain` to see the chosen route and eligible count.

The planner switched to HNSW at the 35% eligibility bucket on the recorded GloVe workload. The crossover depends on the dataset, filters, and recall target. Editable document collections use exact search. [Planner design](docs/architecture.md#query-planner) · [Planner benchmark](docs/benchmarks.md#filter-aware-query-planner)

## License

Vector DB and its SDKs are licensed under the [Apache License 2.0](LICENSE).
The bundled Blink-8M model retains its [MIT license](models/blink-8m.LICENSE).
The standalone Java JAR also includes JNA and its license in `META-INF`.
