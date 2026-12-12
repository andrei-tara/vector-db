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

## Log loading on a graph-cache hit

On an Apple M4, two Apple Clang 21 builds at `-O3` reopened the same 25,000
GloVe vectors using a graph cache created by the earlier build (`6a27d08`).
The fixture's files were warm in the operating system. Across 21 paired
passes, both builds returned the same IDs and distances on four held-out
queries. They reused the same graph cache file.

| Operation | Before, p50 / p95 | After, p50 / p95 | Median speedup |
| --- | ---: | ---: | ---: |
| `info` with log validation | 29.39 / 30.53 ms | 4.35 / 5.50 ms | 6.76× |
| HNSW cache-hit startup | 36.13 / 36.72 ms | 12.02 / 13.55 ms | 3.01× |
| HNSW first response | 36.52 / 37.03 ms | 12.28 / 13.89 ms | 2.97× |

A separate instrumented build recorded nine openings per version with a
monotonic timer around individual load phases. The table reports their
medians. These timings include timer overhead and exclude the file header,
process startup, and graph decoding.

| Log loading phase | Before | After |
| --- | ---: | ---: |
| Frame-read calls | 25,000 | 45 |
| Time in frame reads | 7.82 ms | 0.23 ms |
| Frame checksum validation | 18.63 ms | 0.98 ms |
| Snapshot fingerprint | 2.16 ms | 3.03 ms |
| Record decoding | 0.90 ms | 0.89 ms |

The loader now reads consecutive complete frames in blocks of up to 64 KiB.
A table-driven slicing-by-eight implementation calculates the same IEEE CRC-32
on each frame. Validation still rejects a complete frame with a bad checksum
and ignores an incomplete tail. The log and graph-cache formats are
compatible across both builds.

After [preparing the GloVe holdout](../results/engine-comparison.md#reproduce),
run the benchmark from the repository root.

```sh
git worktree add --detach build/log-loading-before 6a27d08
git worktree add --detach build/log-loading-after 3614d53
make -C build/log-loading-before
make -C build/log-loading-after
python3 -m tools.measure_log_loading build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --baseline-binary build/log-loading-before/build/vector-db \
  --binary build/log-loading-after/build/vector-db
```

[Raw benchmark and profiling samples](../results/glove25-log-loading.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## Cache-hit startup on 100000 NYTimes vectors

This run used 100,000 normalized 256-dimensional NYTimes vectors, four times
as many vectors and over ten times as many dimensions as the GloVe-25 run.
The seeded sample skips zero rows and selects disjoint query vectors.
[ANN-Benchmarks dataset table](https://github.com/erikbern/ann-benchmarks#data-sets)

Phase timers in a separate build measured nine cache-hit reopens per version
on an Apple M4. The baseline was commit `3614d53`.

| Instrumented phase, median | Before | After |
| --- | ---: | ---: |
| Log fingerprint | 182.84 ms | 19.66 ms |
| Graph loading and validation | 34.74 ms | 39.55 ms |
| Log reads | 10.65 ms | 12.39 ms |
| Record checksums and decoding | 87.02 ms | 95.74 ms |

Fingerprinting took 5.26× as long as graph loading in the baseline. The
engine now uses streaming XXH64 for the complete log prefix, with the same
per-frame CRC-32 checks. Both builds produced identical graph edges and
returned the same IDs and distances for the measured queries and an
additional check of 32 held-out queries. [XXH64 specification](https://github.com/Cyan4973/xxHash/blob/dev/doc/xxhash_spec.md#xxh64-algorithm-description)

| Operation | Before, p50 / p95 | After, p50 / p95 | Median speedup |
| --- | ---: | ---: | ---: |
| Cache-hit startup | 350.14 / 400.12 ms | 171.56 / 185.58 ms | 2.04× |
| First HNSW response | 352.30 / 403.36 ms | 173.51 / 187.86 ms | 2.03× |
| `info` with log validation | 115.23 / 132.83 ms | 115.44 / 125.80 ms | 1.00× |

The end-to-end results are from 21 paired runs using Apple Clang 21 at
`-O3`, `ef=64`, fresh processes, warm filesystem caches, and prebuilt
sidecars for each version. A separate upgrade check opened a valid version 1
sidecar and migrated its existing graph in about 0.78 s. Upgrade time is
outside the cache-hit measurements.

```sh
uv run --script tools/prepare_embeddings.py --dataset nytimes256 --download \
  --corpus-count 100000 --calibration-count 32 --evaluation-count 128 --seed 20261217 \
  --expected-input-sha256 6ad5d2cde6d6a6f21528d541901304ebfd40885d6ce6afae37bccbe278254a93
git worktree add --detach build/large-cache-before 3614d53
make -C build/large-cache-before
make
python3 -m tools.measure_log_loading build/datasets/nytimes256-100000.vdbemb \
  --baseline-binary build/large-cache-before/build/vector-db --separate-caches
```

[Raw benchmark and profiling samples](../results/nytimes256-cache-hit.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## CRC-32 and record decoding on wide logs

On the [100,000-vector NYTimes workload](#cache-hit-startup-on-100000-nytimes-vectors),
phase timers separated the record checksum and decode loops on an Apple M4.
Ten alternating cache-hit reopens per build followed a warmup. The phase
times include timer overhead. The baseline was `b244236`.

| Instrumented phase, median | Before | After |
| --- | ---: | ---: |
| Record CRC-32 validation | 38.85 ms | 9.25 ms |
| Record decoding | 15.88 ms | 15.32 ms |

CRC-32 took about 2.4× as long as decoding in the baseline. The optimized
build uses the Arm IEEE CRC-32 instructions when the compiler target exposes
them. Other targets use the existing slicing-by-eight algorithm, and both
paths produce the same on-disk checksum. [Arm CRC-32 intrinsics](https://arm-software.github.io/acle/main/acle.html#crc32-intrinsics)

| Operation | Before, p50 / p95 | After, p50 / p95 | Median speedup |
| --- | ---: | ---: | ---: |
| `info` with log validation | 63.51 / 65.31 ms | 34.81 / 36.50 ms | 1.82× |
| Cache-hit startup | 93.86 / 118.54 ms | 63.98 / 72.34 ms | 1.47× |
| First HNSW response | 95.05 / 121.41 ms | 64.97 / 74.30 ms | 1.46× |

The end-to-end results are from 21 paired runs using Apple Clang 21 at
`-O3` and `ef=64`, with fresh processes and warm filesystem caches. Both
binaries read a byte-identical log and reused the same graph cache. The
benchmark also compared 32 held-out queries and found identical IDs and
distances in both builds.

After [preparing the NYTimes sample](#cache-hit-startup-on-100000-nytimes-vectors),
run from the repository root on an Arm target with CRC-32 support.

```sh
git worktree add --detach build/record-crc-before b244236
make -C build/record-crc-before
make
python3 -m tools.measure_log_loading build/datasets/nytimes256-100000.vdbemb \
  --baseline-binary build/record-crc-before/build/vector-db
```

[Raw profiles and benchmark samples](../results/nytimes256-record-crc.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## Cache-hit startup scaling

Three seeded samples from the NYTimes corpus held vector width at 256
dimensions. Each size used 21 paired fresh-process reopens with warm
filesystem caches, a prebuilt HNSW sidecar shared by both builds, and
`k=10`, `ef=64`. Both builds used Apple Clang 21 at `-O3` on an Apple M4.
The baseline was `6c8f6fa`, which already used Arm CRC-32.

| Vectors | Log + graph (MB) | Ready, before p50 / p95 | Ready, after p50 / p95 | First response p50, before → after |
| ---: | ---: | ---: | ---: | ---: |
| 50,000 | 52.0 + 4.0 | 31.74 / 47.70 ms | 25.93 / 32.05 ms | 32.71 → 26.87 ms |
| 100,000 | 104.0 + 7.9 | 61.35 / 66.27 ms | 49.23 / 51.64 ms | 62.41 → 50.29 ms |
| 200,000 | 208.0 + 15.7 | 120.82 / 136.35 ms | 98.10 / 105.53 ms | 121.89 → 99.36 ms |

The optimized build reduced median startup by 18–20% across the three sizes.
Doubling from 100,000 to 200,000 rows nearly doubled median startup. The
engine still reads and validates the entire log and graph on every reopen.
At each size, both builds reused a byte-identical sidecar and returned the
same IDs and distances for 32 held-out queries.

Separate instrumentation measured nine reopens per build and size. At
200,000 vectors, median log snapshot loading fell from 79.39 to 65.65 ms
after vectorizing finite-value checks and copying each validated row in
bulk on little-endian systems. Graph loading fell from 44.13 to 30.36 ms
after parsing directly from buffered reads and checking duplicate links
with a bitmap. Within graph loading, parsing and allocation fell from
24.94 to 12.30 ms, while the graph digest took about 16 ms in both builds.
These phase medians were measured separately from the end-to-end results.

From the repository root, build both versions and run the same startup
benchmark for each corpus size.

```sh
git worktree add --detach build/cache-scale-before 6c8f6fa
make -C build/cache-scale-before
make
for rows in 50000 100000 200000; do
  uv run --script tools/prepare_embeddings.py --dataset nytimes256 --download \
    --corpus-count "$rows" --calibration-count 32 --evaluation-count 128 --seed 20261217 \
    --expected-input-sha256 6ad5d2cde6d6a6f21528d541901304ebfd40885d6ce6afae37bccbe278254a93
  python3 -m tools.measure_log_loading "build/datasets/nytimes256-$rows.vdbemb" \
    --baseline-binary build/cache-scale-before/build/vector-db --passes 21
done
```

[Raw profiles and benchmark samples](../results/nytimes256-cache-hit-scaling.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## Exact search at larger scales

Exact search keeps the best `k` rows in distance and ID order. Once the
list is full, the scan uses vectorizable float32 accumulators to test
64-coordinate prefixes against a conservatively padded cutoff. Rows that
could still place in the top `k` use the original double-precision distance
function. Direct tag-filtered scans and the planner's eligible-row scans
use the same path.

Measurements used one query thread on an Apple M4 with Apple Clang 21 at
`-O3`, Faiss 1.13.2, and top 10 squared-L2 results. Indexes and vectors
were resident before timing. Three passes used the same 128 held-out
queries per build and corpus. Exact scans returned identical IDs and
distances before and after and agreed with the independent float64 oracle.

| Corpus | Exact before p50 / p95 | Exact after p50 / p95 | Faiss FlatL2 p50 / p95 | Exact p95 speedup |
| --- | ---: | ---: | ---: | ---: |
| NYTimes, 200,000 × 256 | 19.19 / 20.62 ms | 5.11 / 6.69 ms | 3.56 / 4.22 ms | 3.08× |
| SIFT1M, 1,000,000 × 128 | 45.13 / 46.71 ms | 9.05 / 11.83 ms | 9.27 / 11.53 ms | 3.95× |

For each corpus, an unfiltered calibration compared exact p95 with HNSW
at a minimum mean recall@10 of 95%. The search breadth was frozen before
evaluation. The NYTimes policy moved from HNSW at `ef=4096` to exact,
improving held-out p95 from 14.22 to 6.69 ms and recall from 98.67% to 100%.
On SIFT1M, both builds selected HNSW at `ef=64`, which achieved 95.00%
held-out recall at 0.27 ms p95. At `ef=128` the same graph reached 98.28%
recall at 0.46 ms p95. Corpus geometry and dimension affect these
trade-offs along with row count.

To reproduce, prepare both datasets and build the benchmark libraries
from the repository root. The comparison creates the database and graph
if the supplied files are missing and checks that reused indexes contain
the same vectors. Index construction is outside the search timings.

```sh
uv run --script tools/prepare_embeddings.py --dataset nytimes256 --download \
  --corpus-count 200000 --calibration-count 32 --evaluation-count 128 --seed 20261217 \
  --expected-input-sha256 6ad5d2cde6d6a6f21528d541901304ebfd40885d6ce6afae37bccbe278254a93
uv run --script tools/prepare_embeddings.py --dataset sift128 --download \
  --corpus-count 1000000 --calibration-count 64 --evaluation-count 128 --seed 20261217 \
  --expected-input-sha256 dd6f0a6ed6b7ebb8934680f861a33ed01ff33991eaee4fd60914d854a0ca5984
git worktree add --detach build/exact-before 3ddf643
make -C build/exact-before benchmark-lib
make benchmark-lib
for data in nytimes256-200000 sift128-1000000; do
  PYTHONPATH="$PWD" uv run --script tools/measure_exact_search.py "build/datasets/$data.vdbemb" \
    --baseline-library build/exact-before/build/libvdb-benchmark.so \
    --library build/libvdb-benchmark.so --database "build/datasets/$data.vdb" \
    --faiss-index "build/datasets/$data.faiss"
done
```

[ANN-Benchmarks datasets](https://github.com/erikbern/ann-benchmarks#data-sets) ·
[NYTimes results](../results/nytimes256-exact-search.json) ·
[SIFT1M results](../results/sift1m-exact-search.json) ·
[Benchmark source](../tools/measure_exact_search.py)

## Optimization order

| Priority | Proposed change | How to judge it |
| --- | --- | --- |
| 1 | Add bulk ingestion through one store handle. Index existing IDs to avoid a linear duplicate check on every row. Define per-record or explicit group durability semantics before changing sync behavior. | Compare rows/s and p95 at 1k, 25k, and 100k inserts. Record sync boundaries. Interrupt writers and verify the resulting file, duplicate handling, and old-format compatibility. |
| 2 | Reuse HNSW visit markers and candidate heaps per read session or worker. Profile the distance loop at realistic dimensions, then try AVX2 on x86-64 and NEON on arm64 with a scalar fallback. Keep a float64 oracle for top-k correctness and near ties. | Compare warm p95/p99, allocations per query, peak RSS, and graph build time. Keep exact top-k, deterministic tie handling, and the same held-out ANN recall target. |
| 3 | Build per-tag posting lists so a selective query can read the eligible rows directly. Compare a bounded HNSW expansion step with exact fallback, using eligible count, vector dimension, and measured candidate yield to choose. | Compare recall, latency, visited rows, and fallback rate per filter bucket on both independent tags and embedding-correlated tags. Calibrate on separate queries and report short results. |
| 4 | After measuring memory bandwidth, test float16 or int8 candidate distances with float32 reranking, and cache-friendly batching or parallel query execution. | Compare recall–latency curves, queries/s, bytes per vector, build cost, and peak RSS. Report single-thread latency separately from batched and concurrent throughput. |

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
