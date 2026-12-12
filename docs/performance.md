# Performance roadmap

The first optimization is **keeping the store and graph open across queries**.
The CLI currently loads and validates every record on each invocation. When
HNSW is selected, it builds the graph again. A faster distance function helps
warm queries and construction, but it still leaves that work on the first
query of each new process.

## CLI baseline

A release build on an Apple M4 with macOS arm64 and Apple Clang 21 measured
the following wall-clock times on 25,000 GloVe vectors. This is the process
boundary that a CLI user or the current Python adapter pays.

| Operation | Median | Range across five passes |
| --- | ---: | ---: |
| Open and validate the store via `info` | 31.6 ms | 29.4–36.5 ms |
| One exact query | 32.1 ms | 28.7–36.1 ms |
| 128 exact queries in one process | 53.5 ms | 49.5–65.0 ms |
| One HNSW query, including graph build | 1.60 s | 1.29–1.73 s |
| 128 HNSW queries in one process, including one graph build | 1.47 s | 1.31–1.69 s |

The two HNSW ranges overlap. Their similar totals show how strongly graph
construction dominates this workload. The exact-search median is close to
the `info` median, which points to process startup and checked file loading
as the main costs of a single exact query.

The store fixture uses the same GloVe corpus and held-out queries as the
[engine comparison](../results/engine-comparison.md). The harness writes the
fixture outside the clock, runs one warmup per operation, then rotates five
timed passes across the operations. Every sample launches a new process
on an already-accessed file. Search includes all reads, graph construction
when applicable, and output serialization. Batch totals cover 128 queries.
The totals represent time to finish the batch.

```sh
python3 tools/measure_cli.py build/datasets/glove25-25000-fresh-holdout.vdbemb
```

Prepare the input using the [GloVe reproduction steps](../results/engine-comparison.md#reproduce).
See [all CLI timing samples](../results/glove25-cli-baseline.json) and the
[measurement source](../tools/measure_cli.py).

## Optimization order

| Priority | Proposed change | How to judge it |
| --- | --- | --- |
| 1 | Add a persistent native read session and make it usable from Python. Open one immutable store snapshot and reuse its graph across searches. Later, add a versioned on-disk graph cache tied to the store’s committed contents and index parameters. Rebuild a missing, stale, or corrupt cache. | Report open/build, first response, and warm p50/p95/p99 separately. Compare repeated single queries with the same answers and recall. Test append visibility, invalidation, and recovery across all build platforms. |
| 2 | Add bulk ingestion through one store handle. Index existing IDs to avoid a linear duplicate check on every row. Define per-record or explicit group durability semantics before changing sync behavior. Profile checked file loading before choosing buffered reads and a compatible faster CRC32 implementation. | Compare rows/s and p95 at 1k, 25k, and 100k inserts. Record sync boundaries. Interrupt writers and verify the resulting file, duplicate handling, and old-format compatibility. |
| 3 | Reuse HNSW visit markers and candidate heaps per read session or worker. Profile the distance loop at realistic dimensions, then try AVX2 on x86-64 and NEON on arm64 with a scalar fallback. Keep a float64 oracle for top-k correctness and near ties. | Compare warm p95/p99, allocations per query, peak RSS, and graph build time. Keep exact top-k, deterministic tie handling, and the same held-out ANN recall target. |
| 4 | Build per-tag posting lists so a selective query can read the eligible rows directly. Compare a bounded HNSW expansion step with exact fallback, using eligible count, vector dimension, and measured candidate yield to choose. | Compare recall, latency, visited rows, and fallback rate per filter bucket on both independent tags and embedding-correlated tags. Calibrate on separate queries and report short results. |
| 5 | After measuring memory bandwidth, test float16 or int8 candidate distances with float32 reranking, and cache-friendly batching or parallel query execution. | Compare recall–latency curves, queries/s, bytes per vector, build cost, and peak RSS. Report single-thread latency separately from batched and concurrent throughput. |

### First implementation

Copy the validated records into a snapshot while holding the read lock, then
release it before building the graph. A session can search that immutable
snapshot while other processes append. Give callers an explicit refresh
operation and make the snapshot’s record count visible. This establishes
clear visibility rules and measures graph reuse before adding a cache file
or changing the durable log format.

### Benchmark expansion

- Keep the existing GloVe-25 run as a regression benchmark. Add a public
  128-dimensional SIFT workload and a 384- or 768-dimensional text-retrieval
  corpus. Begin with 25k and 100k vectors and report the largest tested scale.
  Preserve a separate calibration and evaluation split in each workload.
- For vector-library comparisons, retain Faiss and add hnswlib or USearch in
  the same process. For filtered search, compare SQLite with sqlite-vec
  partition keys on the identical eligible set. Add pgvector or Qdrant
  measurements with client round trips and durability settings reported
  separately.
- Capture clean-process starts, in-process single searches, batch throughput,
  durable ingest, index build time, peak RSS, and file/index size. Plot the
  recall–latency frontier and call out hardware, thread counts, data checksums,
  and timing boundaries. Compare approximate configurations at matched
  held-out recall. [ANN-Benchmarks](https://github.com/erikbern/ann-benchmarks) ·
  [Big ANN filtered-search track](https://big-ann-benchmarks.com/)

## Reference projects

| Project | Pattern to adopt |
| --- | --- |
| sqlite-vec | Lead with an executable local example and refer readers to dedicated usage docs. Its partition-key guidance is a concrete baseline for selective scans. [Repository](https://github.com/asg017/sqlite-vec) · [vec0 documentation](https://alexgarcia.xyz/sqlite-vec/features/vec0.html) |
| Faiss | Separate getting started, index choice, and experiments. Compare search speed together with quality, memory, and build cost. Measure batched throughput separately from single-query latency. [Repository](https://github.com/facebookresearch/faiss) · [Performance guide](https://github.com/facebookresearch/faiss/wiki/How-to-make-Faiss-run-faster) |
| LanceDB | Use an application-shaped quickstart that writes rows and runs a filtered query. Study how the search guide documents exact baselines and reranking knobs. [Repository](https://github.com/lancedb/lancedb) · [Lance search guide](https://lance.org/guide/vector_search/) |
| Qdrant | Document how eligible volume drives scan-versus-index decisions. Its payload indexes and filter-aware graph edges provide references for representing filters inside the search path. [Indexing guide](https://qdrant.tech/documentation/manage-data/indexing/) |
| pgvector | Study bounded iterative scans for highly selective filters and partial indexes for frequent categories. Expose the route and its costs in the docs. [Filtering guide](https://github.com/pgvector/pgvector#filtering) |
| hnswlib and USearch | Use hnswlib’s save/load API as a reference for index reuse. Evaluate USearch as a hardware-aware baseline for runtime SIMD dispatch and lower-precision distances. [hnswlib](https://github.com/nmslib/hnswlib) · [USearch](https://github.com/unum-cloud/usearch) |
