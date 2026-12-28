# Benchmarks

| Experiment | What it measures |
| --- | --- |
| [Live refresh during DEEP search](../results/v0.1.9/linux-x64-live/README.md) | Time to see a synced write, overlapping writer latency and search before and after reader adoption on 1M and 10M |
| [Mixed DEEP search and synced writes](../results/v0.1.9/linux-x64-mixed/README.md) | 1M and 10M with 1, 4 and 8 readers, durable batches, refresh and verification after reopen |
| [Filter-aware query planner](#filter-aware-query-planner) | Exact search, fixed HNSW, and adaptive routing over the same eligible sets |
| [SDK search on 50,000 DEEP vectors](performance.md#sdk-search-on-50000-deep-vectors) | Python, Node.js and Java against Faiss and hnswlib, with CPU and elapsed p95 at 95% and 99% recall@10 |
| [Unfiltered engine comparison](../results/engine-comparison.md) | Warm latency and recall against Faiss and sqlite-vec |
| [SciFact chunk-size comparison](native-text-search.md#scifact-chunk-size-comparison) | How four chunk sizes affect document retrieval quality with fixed embeddings and exact search |
| [Document collection compaction](#document-collection-compaction) | File size and reopen latency after reclaiming SciFact update and delete history |
| [Automatic compaction under load](#automatic-compaction-under-load) | File growth and operation latency during concurrent document updates and queries |
| [Exact search at 200,000 and 1,000,000 vectors](performance.md#exact-search-at-larger-scales) | Exact-scan speedup and the HNSW crossover at a 95% recall target |
| [DEEP10M](performance.md#deep10m) | Exact search, HNSW at shared recall targets, and planner routing by filter selectivity |
| [Five-engine DEEP10M comparison](performance.md#five-engine-deep10m-comparison) | Vector DB, Faiss, hnswlib, USearch, and LanceDB at 95% and 99% recall@10 |
| [DEEP10M HNSW workspaces](performance.md#hnsw-workspaces-on-deep10m) | Paired workspace timings and filtered comparisons against Faiss |
| [DEEP10M HNSW distance screening](performance.md#hnsw-distance-screening-on-deep10m) | Warm latency at identical results with and without distance screening |
| [DEEP10M compact HNSW adjacency](performance.md#compact-hnsw-adjacency-on-deep10m) | Graph allocation, process RSS, and paired warm query latency |
| [Synthetic smoke benchmark](#synthetic-smoke-benchmark) | Fast local check of search, recall, and selective tags |
| [End-to-end CLI baseline](performance.md#cli-baseline) | Process startup, checked file loading, and graph construction on the user path |
| [Persistent read-session benchmark](performance.md#persistent-read-session-benchmark) | Repeated Python queries with a resident snapshot, a fresh process, or a single batch |
| [HNSW cache startup benchmark](performance.md#hnsw-cache-startup-benchmark) | Fresh process startup before persistence, on a cache miss, and on a cache hit |
| [Log-loading benchmark](performance.md#log-loading-on-a-graph-cache-hit) | File reads, checksum validation, and startup with an existing graph cache |
| [Higher-dimensional cache-hit benchmark](performance.md#cache-hit-startup-on-100000-nytimes-vectors) | Graph loading and log fingerprinting on 100,000 NYTimes vectors |
| [Wide-record CRC-32 benchmark](performance.md#crc-32-and-record-decoding-on-wide-logs) | Separate checksum and decode timings plus cache-hit startup with Arm CRC-32 |
| [Cache-hit startup scaling](performance.md#cache-hit-startup-scaling) | Startup and first-response latency from 50,000 to 200,000 NYTimes vectors |

The recorded timings are specific to the host, corpus, query distribution, and
timing boundaries of each experiment.

## Document collection compaction

The benchmark ingests all 5,183 SciFact abstracts, updates every document
four times, and deletes 1,331 IDs divisible by four. The two files contain
the same 3,852 live documents and use Blink-8M with 128-token chunks.
The compacted copy retains the stored chunks and embeddings.

On macOS arm64, 11 paired reopens alternate file order with the OS file
cache warm. Each timed open includes model loading, checksum validation,
and replay. Compaction itself takes 133 ms in this run.

| Metric | Before compaction | After compaction |
| --- | ---: | ---: |
| Collection file | 117.1 MB | 17.4 MB |
| Median reopen | 144.0 ms | 32.6 ms |

Python and Node.js compare 200 ranked hits on 20 queries,
including tag-filtered queries. IDs, tags, distances, byte offsets, and
passage text match before and after compaction in both SDKs.

To reproduce, build the [embedded SDK with Node.js enabled](sdk.md#build)
and [prepare the SciFact fixture](native-text-search.md#reproduce).

```sh
PYTHONPATH=bindings/python python tools/measure_collection_compaction.py \
  build/scifact/scifact --output build/scifact-collection-compaction.json
```

[Raw timings and corpus checksum](../results/scifact-collection-compaction.json)

## Automatic compaction under load

The automatic compaction workload starts from the same 5,183 SciFact
documents with 128-token Blink-8M chunks. Each trial updates the entire
corpus four times and deletes 1,331 records. One Python handle applies
the writes while another queries the same file. The query handle waits
10 ms after each query and alternates between unfiltered and tag-filtered
queries. Warm queries are sampled again after all writes have finished.
The manual-only baseline disables automatic compaction and leaves the
obsolete records in place. Two trials reverse the order of the modes.

The macOS arm64 run produced the same file sizes in both trials. Latency
ranges show the two measured percentiles for each mode.

| Metric | Automatic compaction disabled | Automatic compaction enabled |
| --- | ---: | ---: |
| Peak collection file | 117.1 MB | 46.9 MB |
| Final collection file | 117.1 MB | 23.4 MB |
| Update p95 | 0.69–0.78 ms | 0.64–1.02 ms |
| Delete p95 | 0.28–0.82 ms | 0.28–0.46 ms |
| Warm query p95 | 4.46–6.40 ms | 4.25–7.39 ms |
| Concurrent query p95 | 7.83–12.62 ms | 12.30–12.40 ms |
| Concurrent query p99 | 19.54–29.04 ms | 34.14–66.49 ms |

Automatic compaction ran four times per trial. Writes that triggered a
compaction took 45–193 ms, including the original mutation. The scratch
file consumes additional space during a rewrite. Python and Node.js
agreed on all 200 ranked hits in each trial, including IDs, tags,
distances, offsets, and passage text.

Reproduce with the [embedded SDK and Node.js addon](sdk.md#build) and the
[SciFact fixture](native-text-search.md#reproduce).

```sh
PYTHONPATH=bindings/python python tools/measure_collection_auto_compaction.py \
  build/scifact/scifact --output build/scifact-auto-compaction.json
```

[Raw timings and corpus checksum](../results/scifact-auto-compaction.json)

## Filter-aware query planner

```sh
make
uv run --script tools/prepare_embeddings.py --download \
  --expected-input-sha256 51004cb0ae962159f0db507a51fec2b395de14b166f55976c89f16bd2f8b6391
run_dir="$(mktemp -d)"
./build/vector-db bench-real build/datasets/glove25-25000.vdbemb "$run_dir/glove.policy" \
  > "$run_dir/glove-planner.csv"
uv run --no-project --with matplotlib python tools/plot_benchmark.py \
  "$run_dir/glove-planner.csv" "$run_dir/glove-planner.png" \
  --title 'Vector search on GloVe-25'
```

The preparation script samples 25,000 pretrained 25-dimensional Twitter GloVe
vectors from the ANN-Benchmarks training split and takes 512 calibration and
512 held-out queries from disjoint rows in the test split. It normalizes the
vectors so squared L2 follows cosine ranking, up to float32 rounding. It writes
a manifest with checksums, seeds, and source indices. The C benchmark
recomputes exact top-10 on the sampled corpus. [Stanford GloVe](https://nlp.stanford.edu/projects/glove/) · [ANN-Benchmarks datasets](https://github.com/erikbern/ann-benchmarks#data-sets)

Stable hash tags yield nested eligible shares from 1% to 100%. The same queries
and eligible set are used by every method within a share. Calibration keeps the
lowest-p95 HNSW plan with at least 95% mean recall@10 and a lower p95 than
exact search. The benchmark freezes that policy and evaluates it alongside
exact search and fixed HNSW at `ef=128` on held-out queries. Recall is the
share of exact top-10 IDs recovered. The fixed graph search can return fewer
than ten results for selective tags.

Measurements cover warm, single-threaded search calls and include per-query
allocations and any exact fallback. They exclude data loading, eligibility-list
and graph construction, calibration, and output. The tags are controlled
assignments independent of vector meaning. This experiment measures one corpus
and tag assignment.

### Held-out results

In the recorded macOS arm64 run, exact recall was 100% in each bucket. Values
below pair recall@10 with p95 query latency.

| Eligible | Exact p95 | Fixed HNSW recall / p95 | Planner route | Planner recall / p95 |
| ---: | ---: | ---: | --- | ---: |
| 1% | 4 µs | 12.81% / 53 µs | Exact | 100% / 4 µs |
| 5% | 11 µs | 61.27% / 58 µs | Exact | 100% / 11 µs |
| 10% | 21 µs | 94.86% / 58 µs | Exact | 100% / 18 µs |
| 20% | 36 µs | 98.40% / 51 µs | Exact | 100% / 34 µs |
| 35% | 59 µs | 99.24% / 57 µs | HNSW, `ef=64` | 96.95% / 28 µs |
| 50% | 75 µs | 99.47% / 57 µs | HNSW, `ef=128` | 99.47% / 60 µs |
| 75% | 115 µs | 99.69% / 60 µs | HNSW, `ef=64` | 98.26% / 35 µs |
| 100% | 161 µs | 99.69% / 66 µs | HNSW, `ef=32` | 94.59% / 18 µs |

Across three runs, the planner chose exact through the 20% bucket and HNSW
starting at 35%. The selected breadths at 50% and 75% varied with the measured
latency. In the unfiltered case, the chosen breadth reached 95.27% recall
during calibration and fell to 94.59% on held-out queries. It returned ten
hits per query, so the short-result fallback never fired. Graph construction
took 1.35 seconds in the recorded run.

[Plot](../results/glove25-planner.png) · [Full calibration and evaluation CSV](../results/glove25-planner.csv) · [Calibrated policy](../results/glove25.policy)

### Buffered policy on a fresh holdout

`bench-real-guarded` uses a two-percentage-point buffer above the 95% target.
It chooses the fastest approximate setting with mean calibration recall of at
least 97% and a lower median p95 across three timing passes than exact search.
The original benchmark mode continues to run the one-pass calibration.

```sh
make
uv run --script tools/prepare_embeddings.py \
  --prior-manifest build/datasets/glove25-25000.manifest.json \
  --output build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --seed 20261212
run_dir="$(mktemp -d)"
./build/vector-db bench-real-guarded build/datasets/glove25-25000-fresh-holdout.vdbemb \
  "$run_dir/guarded.policy" --baseline results/glove25.policy > "$run_dir/guarded.csv"
```

The comparison retains the original 25,000 corpus rows and 512 calibration
queries byte for byte. The new 512-query evaluation split excludes source
rows and duplicate vectors from the original evaluation and calibration
splits. Both policies are frozen when measured on the new queries. The
prepared binary has SHA-256
`149f219d127c559cc9cb2c657d51e759f19a0957e14b1ed3d16d811ff3ab0520`.

| Eligible | Prior policy recall / p95 | Buffered policy recall / p95 | Exact p95 |
| ---: | ---: | ---: | ---: |
| 35% | 96.72% / 32 µs | 99.10% / 52 µs | 56 µs |
| 50% | 99.41% / 52 µs | 97.54% / 29 µs | 81 µs |
| 75% | 97.89% / 28 µs | 97.89% / 27 µs | 116 µs |
| 100% | 94.63% / 17 µs | 98.38% / 28 µs | 153 µs |

In the recorded GloVe runs, the buffered planner switched from exact search to
HNSW at 35% eligibility. Both calibration runs chose the same breadth in each
bucket. The buffered policy cleared 95%
recall on all eight evaluation buckets without any short-result fallback.
These figures are from the second run. At 100% eligibility, prior-policy p95
ranged from 17 to 56 µs and buffered-policy p95 from 28 to 39 µs. The
experiment measures the combined effect of the recall buffer and repeated
timing on this corpus. The buffer is a heuristic for held-out recall.

[Full follow-up CSV](../results/glove25-guarded.csv) · [Buffered policy](../results/glove25-guarded.policy)

## Synthetic smoke benchmark

```sh
./build/vector-db bench 10000 128 64
```

This builds a graph over 10,000 synthetic 64-dimensional vectors and measures
128 independently sampled queries. Exact results for the same query and tag are
the recall baseline. The timings cover warm, single-threaded searches, including
their allocations. File I/O and index construction are outside the timing.
[ANN-Benchmarks paper](https://arxiv.org/abs/1807.05614)

One local arm64 macOS run with Apple Clang 21 at `-O3` yielded these results.

| Eligible vectors | Search | Recall@10 | p95 |
| --- | --- | ---: | ---: |
| 100% | Exact | 100% | 183 µs |
| 100% | HNSW, `ef=64` | 99.77% | 32 µs |
| 5% | Exact | 100% | 14 µs |
| 5% | HNSW, `ef=256` | 97.73% | 78 µs |

With a selective tag, graph traversal spends much of its candidate budget on
vectors it later discards. A scan computes distance only for eligible vectors.
