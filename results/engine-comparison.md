# Unfiltered vector search comparison

Apple M4, 32 GB RAM, macOS arm64, Apple Clang 21 with `-O3`, Python 3.12.
All engines searched the same 25,000 normalized 25-dimensional GloVe vectors.
Each HNSW configuration was evaluated on 512 held-out queries after tuning
on a separate set of 512 queries. All runs used squared L2 or its equivalent
ranking under L2, float32 embeddings, one CPU thread, and top 10 results.

| Engine and search | Recall@10 | p50 | p95 | p95 range across passes |
| --- | ---: | ---: | ---: | ---: |
| Vector DB exact | 100% | 157.2 µs | 352.8 µs | 312.1–425.6 µs |
| Faiss FlatL2 | 100% | 93.3 µs | 238.4 µs | 186.8–245.8 µs |
| SQLite / sqlite-vec exact | 100% | 366.6 µs | 936.9 µs | 810.8–975.6 µs |
| Vector DB HNSW, calibrated `ef=64` | 98.38% | 46.6 µs | 159.8 µs | 156.4–180.8 µs |
| Faiss HNSW, calibrated `ef=32` | 95.08% | 22.2 µs | 61.4 µs | 53.4–67.1 µs |
| Faiss HNSW, `ef=64` | 98.75% | 35.2 µs | 84.3 µs | 76.2–126.7 µs |

The p95 latency of sqlite-vec exact search was **2.66×** that of Vector DB.
Vector DB exact search took **1.48×** as long as Faiss FlatL2 at p95. Vector DB
HNSW cut its own exact p95 by **2.21×** at 98.38% recall. At comparable recall,
Vector DB HNSW took **1.90×** as long as Faiss HNSW at `ef=64`. The single-threaded graph build took
9.03 s for Vector DB and 4.56 s for Faiss.

## Method

The harness measures warm, single-query API latency from Python. Calls use
ctypes for the C engine, the Python binding for Faiss, and an in-memory SQL
connection for sqlite-vec. Timings include those call paths and exclude dataset
loading, index construction, and scoring against the oracle. For each method,
it takes the median of three passes' p50 and p95 values, with 32 warmup calls
and a fixed shuffled query order per pass. Index construction times cover one
build each from prepared inputs. The oracle is an independent float64 full
scan and accepts tied IDs at the tenth-neighbor distance.

Both HNSW graphs use `M=12` and construction breadth 96. Each independently
chooses the lowest calibration p95 with at least 95% mean recall@10 from
`ef=16,32,64,128,256`. The selected settings are frozen before held-out
evaluation. One recorded run shows the results for this host and corpus.
The separate [planner benchmark](../docs/benchmarks.md#filter-aware-query-planner)
covers metadata filters. The comparison here measures unfiltered in-memory
retrieval. File I/O, durability, memory use, and RAG generation are outside
its scope.

[Faiss index types](https://github.com/facebookresearch/faiss/wiki/Faiss-indexes) ·
[sqlite-vec Python API](https://alexgarcia.xyz/sqlite-vec/python.html) ·
[Full CSV](glove25-engine-comparison.csv) ·
[Environment and build times](glove25-engine-comparison.json)

## Reproduce

Prepare the dataset and then run the benchmark from the repository root.
The second preparation command retains the original corpus and calibration
split and samples the same fresh evaluation queries.

```sh
uv run --script tools/prepare_embeddings.py --download \
  --expected-input-sha256 51004cb0ae962159f0db507a51fec2b395de14b166f55976c89f16bd2f8b6391
uv run --script tools/prepare_embeddings.py \
  --prior-manifest build/datasets/glove25-25000.manifest.json \
  --output build/datasets/glove25-25000-fresh-holdout.vdbemb --seed 20261212
make benchmark-lib
uv run --python 3.12 --script tools/compare_engines.py \
  build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --library build/libvdb-benchmark.so --metadata build/engine-comparison.json \
  > build/engine-comparison.csv
```

Choose a fresh output path for each run. The benchmark requires a Python
installation that supports SQLite loadable extensions, such as uv's Python
3.12.
