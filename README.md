# Vector DB

Vector DB is an embedded database for vector and document search. Use the CLI to search local files or integrate the C engine into a Python, Node.js, Java, or C application. The release packages include Blink-8M for offline text embedding.

[Python](docs/quickstart.md#python) · [Node.js and TypeScript](docs/quickstart.md#nodejs-and-typescript) · [Java](docs/quickstart.md#java) · [CLI](docs/quickstart.md#cli) · [C](docs/sdk.md#sessions-and-c-integration) · [Benchmarks](#performance)

**Version 0.1.11** speeds up [HNSW search with concurrent writes](docs/sdk.md#changes-in-0111). Existing databases work without migration. The C ABI and sync policy are unchanged. See the [release notes](docs/v0.1.11.md) and [complete examples](examples/full/README.md).

Use `DocumentCollection.open(path)` for text or `VectorDB.open(path)` for an existing vector file. Supply dimensions to create a vector file. The [SDK guide](docs/sdk.md) covers filtered search, vector batches, snapshot refresh and HNSW.

## Quickstart

These packages use **Vector DB v0.1.11**. For a reproducible Python install, use `python -m pip install vector-db-py==0.1.11`.

| Client | Package | Get started |
| --- | --- | --- |
| Python 3.10+ | [PyPI 0.1.11](https://pypi.org/project/vector-db-py/0.1.11/) | `python -m pip install vector-db-py`, then `from vector_db import VectorDB` |
| Java 17+ | [Maven Central 0.1.11](https://central.sonatype.com/artifact/io.github.andrei-tara/vector-db/0.1.11) | `io.github.andrei-tara:vector-db:0.1.11` · [Maven or Gradle](docs/quickstart.md#java) |
| Node.js 18+ and TypeScript | [npm 0.1.11](https://www.npmjs.com/package/@andrei-tara/vector-db/v/0.1.11) | `npm install @andrei-tara/vector-db@0.1.11` |
| CLI | [GitHub archives v0.1.11](https://github.com/andrei-tara/vector-db/releases/tag/v0.1.11) | [Choose a platform and verify the checksum](docs/quickstart.md#download-vector-db) |

[Delivery status and supported platforms](docs/package-delivery.md) · [Build the SDKs locally](docs/sdk.md#build-release-archives) · [Migrating from v0.1.3](docs/sdk.md#registry-installation)

[Build a searchable help center](docs/quickstart.md) in Python, Node.js, or Java. Add two documents, search by meaning, then reopen the collection from disk. The model runs locally without an API key or server.

To search files from the terminal, download and extract the [CLI archive](docs/quickstart.md#download-vector-db). In the extracted directory, run a search against the bundled example documents.

```sh
./vector-db search-docs --builtin 1 128 "How does a database recover after an incomplete log write?" examples/recovery.txt examples/planner.txt
```

In PowerShell, start the command with `.\vector-db.exe`. The result includes the matching passage from `examples/recovery.txt`, its byte range, and its distance.

## Performance

### v0.1.11 compared with v0.1.10 and Faiss

In the [sustained mixed benchmark](results/v0.1.11/linux-x64-sdk/README.md) at `ef=96`, paired Python search throughput rose 2.94% and p95 latency fell 3.84% compared with v0.1.10. With eight readers at 99% recall, throughput after refresh rose 2.73% on DEEP1M and 2.60% on DEEP10M. See the [full comparison with Faiss](results/v0.1.11/linux-x64-live/README.md) for both recall targets, live refresh timings and variation across workloads.

### v0.1.10 compared with v0.1.9 and Faiss

In the Linux live refresh benchmark with one, four and eight readers, peak worker memory fell by 38% on DEEP1M and 33% on DEEP10M. Median time to catch up with a concurrent append fell by 49% and 55%, respectively. Both Vector DB versions returned identical ranked IDs. See the [95% and 99% recall results](results/v0.1.10/linux-x64-live/README.md) and [recovery tests](results/v0.1.10/recovery/README.md).

### v0.1.9 compared with v0.1.8 and Faiss

With 1, 4 and 8 readers, median synced write latency during incremental refresh fell from 917 ms to 86 ms on DEEP1M and from 14.48 s to 740 ms on DEEP10M. Both versions returned identical ranked IDs at the 95% and 99% recall targets. The [live refresh results](results/v0.1.9/linux-x64-live/README.md) include search latency, time to visibility and the Faiss comparison on Linux x86-64.

### v0.1.8 compared with v0.1.7 and Faiss

With eight readers at the 99% recall target on Linux x86-64, v0.1.8 served 35.69% more queries per second on DEEP1M and 38.63% more on DEEP10M than v0.1.7. The paired p99 latency fell by 22.80% and 28.22%, respectively. See the [95% and 99% recall results, Faiss comparison and recovery tests](results/v0.1.8/linux-x64-search/README.md).

### v0.1.7 compared with v0.1.6 and Faiss

See the [isolated v0.1.6 and Faiss comparison](results/v0.1.7/linux-x64/README.md) for both recall targets, including a separate held-out query set and a durable read/write workload.

### v0.1.6 compared with v0.1.5 and Faiss

At 99% recall, Python searches during concurrent writes gained **8.81%**
throughput in short trials and **11.34%** in sustained trials against
v0.1.5. Short-window p95 fell 8.97%. Both writers synced about 455 batches
per second. Writing 512 float32 rows per batch took **30.75% less time**
in a separate test, with one sync per batch.

| Recall@10 target | v0.1.5 QPS | v0.1.6 QPS | Faiss 1.16.1 QPS |
|---|---:|---:|---:|
| 95% | 26,105 | 27,775 | 16,206 |
| 99% | 12,113 | 13,630 | 8,353 |

These are median single-query rates without writes across 30 interleaved
rounds on one Linux CPU using the Python APIs. Both SDKs reached 95.107%
and 99.019% recall with identical rankings on 50,000 DEEP vectors. Faiss
reached 95.142% and 99.004% on the same queries.

[Full results and raw samples](results/v0.1.6/linux-x64-mixed/README.md) ·
[Reproduce the comparison](docs/paired-soak.md#reproduce-the-v016-comparison-on-linux-x64)

### v0.1.5 compared with v0.1.4

All three SDKs handled more queries per second at both recall targets in the December 21 Linux benchmark. Both versions returned the same top ten IDs and distances for all 2,048 queries over 50,000 DEEP vectors of 96 dimensions.

| Warm HNSW session | 95.11% recall@10 | 99.02% recall@10 |
| --- | ---: | ---: |
| Python | +9.32% | +7.04% |
| Node.js | +11.80% | +8.64% |
| Java | +9.59% | +9.66% |

With concurrent writes, Python search throughput rose **8.54%** and **11.89%** at the same two recall levels. At 95.11% recall, p99 latency during these short mixed trials was essentially unchanged.

| Operation | v0.1.4 median | v0.1.5 median | Paired time change |
| --- | ---: | ---: | ---: |
| Python batch of 512 vectors | 0.491 ms | 0.353 ms | −27.67% |
| Node.js batch of 512 vectors | 0.297 ms | 0.262 ms | −14.31% |
| Reordered reader refresh after 100 additions | 110.748 ms | 101.296 ms | −8.77% |

Each batch used the same row inputs and one sync. The two builds produced byte-identical write logs. Percentages are median changes within pairs, so they can differ from the change between the two medians.

These measurements used a pinned CPU, a 2 GiB memory limit and no swap on one Linux x64 host. They cover warm read sessions and short write trials. In v0.1.5, direct `db.search()` calls loaded a fresh snapshot. Long-running endurance tests are separate.

[Full results and confidence intervals](results/v0.1.5/linux-x64/README.md) · [Reproduce the comparison](docs/paired-soak.md#reproduce-the-v015-comparison-on-linux-x64) · [Earlier benchmarks](docs/performance.md#v014-isolated-linux-comparison) · [Batch recovery](docs/sdk.md#durable-batch-writes)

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
