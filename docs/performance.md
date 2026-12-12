# Performance roadmap

[Read sessions](usage.md#repeated-queries-in-a-read-session) keep a validated
snapshot and its graph open across queries. A fresh HNSW process can reuse
the persisted graph after validating the database log. The measurements below
separate process startup from query latency.

## CLI baseline

Before graph persistence, a release build on an Apple M4 with macOS arm64 and Apple Clang 21 measured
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
python3 tools/measure_cli.py build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --binary build/graph-cache-before/build/vector-db
```

Build the earlier executable using the [startup benchmark commands](#hnsw-cache-startup-benchmark).
Prepare the input using the [GloVe reproduction steps](../results/engine-comparison.md#reproduce).
See [all CLI timing samples](../results/glove25-cli-baseline.json) and the
[measurement source](../tools/measure_cli.py).

## Persistent read-session benchmark

Before graph persistence, a release build on an Apple M4 with macOS arm64 and Apple Clang 21 compared
three Python paths on the same 25,000 GloVe vectors. Each pass used 24
held-out queries, with three timed passes and identical query order within
each pass. HNSW used `ef=64` and reached 98.33% recall@10 against exact
search on these queries. The benchmark compared the returned IDs and
distances across all three paths for every query.

| Search | Fresh process p50 / p95 | Open session p50 / p95 | Warm p50 speedup |
| --- | ---: | ---: | ---: |
| Exact | 29.93 / 35.27 ms | 0.242 / 0.595 ms | 124× |
| HNSW | 1,441.73 / 2,264.72 ms | 0.233 / 0.461 ms | 6,176× |

| Search | Session startup median | 24 separate calls | 24 calls in a session, including startup | One batch of 24 | Session total speedup |
| --- | ---: | ---: | ---: | ---: | ---: |
| Exact | 31.47 ms | 717.72 ms | 38.21 ms | 35.69 ms | 18.8× |
| HNSW | 1.57 s | 36.79 s | 1.58 s | 1.59 s | 23.3× |

The fresh measurements call `VectorDB.search` once per query. Session
per-query latencies begin after the worker reports ready and include the
Python call, pipe exchange, and response parsing. The total includes opening
the session. A first HNSW response in that build took about 1.57 s. `search_many` also
amortizes startup when all queries are available at once. The session supports
the same reuse for queries that arrive over time.

After [preparing the GloVe holdout](../results/engine-comparison.md#reproduce),
build the earlier executable as shown in the [startup benchmark](#hnsw-cache-startup-benchmark) and run from the repository root.

```sh
python3 -m tools.measure_read_session build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --binary build/graph-cache-before/build/vector-db
```

[Raw latency samples and environment](../results/glove25-read-session.json) ·
[Benchmark source](../tools/measure_read_session.py)

## HNSW cache startup benchmark

This comparison used the same 25,000 GloVe vectors, `ef=64`, and two Apple
Clang 21 release builds on an Apple M4. Every sample started a new Python
read session with warm filesystem caches. It timed from opening the session
to the ready response and then to the first query result. Seven timed passes
followed an untimed warmup. The older executable was built from `2825d40`.

| Path | Median startup | Median first response |
| --- | ---: | ---: |
| Before graph persistence | 1,208.85 ms | 1,209.01 ms |
| Cache miss, including rebuild and save | 1,223.59 ms | 1,223.76 ms |
| Cache hit, including log and cache validation | 35.99 ms | 36.20 ms |

A cache hit made median startup **33.6× faster**. The sidecar occupied
1.96 MiB. Four held-out queries returned identical IDs and distances in
all three paths on every pass. After appending a 25,001st vector, the first
reopen took 1,218.71 ms and returned that vector as the nearest hit. A
subsequent open reported a cache hit.

After [preparing the GloVe holdout](../results/engine-comparison.md#reproduce),
run from the repository root.

```sh
git worktree add --detach build/graph-cache-before 2825d40
make -C build/graph-cache-before
make
python3 -m tools.measure_graph_cache build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --baseline-binary build/graph-cache-before/build/vector-db
```

[Raw timings](../results/glove25-graph-cache.json) ·
[Benchmark source](../tools/measure_graph_cache.py)

## Optimization order

| Priority | Proposed change | How to judge it |
| --- | --- | --- |
| 1 | Profile checked file loading after a cache hit. Test buffered log reads and a faster compatible CRC32 implementation. | Compare open and first-response latency at several corpus sizes and verify corruption and partial-tail behavior. |
| 2 | Add bulk ingestion through one store handle. Index existing IDs to avoid a linear duplicate check on every row. Define per-record or explicit group durability semantics before changing sync behavior. | Compare rows/s and p95 at 1k, 25k, and 100k inserts. Record sync boundaries. Interrupt writers and verify the resulting file, duplicate handling, and old-format compatibility. |
| 3 | Reuse HNSW visit markers and candidate heaps per read session or worker. Profile the distance loop at realistic dimensions, then try AVX2 on x86-64 and NEON on arm64 with a scalar fallback. Keep a float64 oracle for top-k correctness and near ties. | Compare warm p95/p99, allocations per query, peak RSS, and graph build time. Keep exact top-k, deterministic tie handling, and the same held-out ANN recall target. |
| 4 | Build per-tag posting lists so a selective query can read the eligible rows directly. Compare a bounded HNSW expansion step with exact fallback, using eligible count, vector dimension, and measured candidate yield to choose. | Compare recall, latency, visited rows, and fallback rate per filter bucket on both independent tags and embedding-correlated tags. Calibrate on separate queries and report short results. |
| 5 | After measuring memory bandwidth, test float16 or int8 candidate distances with float32 reranking, and cache-friendly batching or parallel query execution. | Compare recall–latency curves, queries/s, bytes per vector, build cost, and peak RSS. Report single-thread latency separately from batched and concurrent throughput. |

### Read-session lifecycle

The engine copies validated records into a snapshot while holding the read
lock, then releases it before loading or building the graph. The session can search this
snapshot while other processes append. `refresh()` replaces the snapshot and
reports its record count once the replacement is ready.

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
