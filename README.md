# Vector DB

When does a metadata filter make an approximate vector index slower and less
accurate than an exact scan? This embedded C17 prototype makes that trade-off
measurable. It implements its vector file format, exact search, and multilayer
HNSW index in C17, with native file handling on Linux, macOS, and Windows.

## Run it

Use CMake 3.20+ and a C17 compiler. On Linux and macOS, use GCC or Clang.
On Windows, install Visual Studio 2022 with the Desktop development with C++
workload. Python 3.10+ runs the integration tests and the adapter.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

These commands work in PowerShell as well. The executable is
`build/vector-db.exe` on Windows and `build/vector-db` elsewhere. For a C-only
build, configure with `-DBUILD_TESTING=OFF`. The POSIX Makefile also supports
`make` and `make test`.

### CLI example on Linux or macOS

```sh
vector_db_dir="$(mktemp -d)"
db="$vector_db_dir/vectors.vdb"
./build/vector-db init "$db" 3
./build/vector-db add "$db" 101 7 '1,0,0'
./build/vector-db add "$db" 102 8 '0,1,0'
./build/vector-db add "$db" 103 7 '2,0,0'
./build/vector-db search "$db" 2 '1,0,0' --tag 7
./build/vector-db search "$db" 2 '1,0,0' --tag 7 --ef 32
```

Both searches return IDs 101 and 103 at squared L2 distances 0 and 1, one
tab-separated result per line. The default is exact search. `--ef` selects
HNSW and sets its retained candidate breadth.
Use `-` in place of a single query to read CSV queries from stdin, build the
graph once, and separate the result sets with blank lines.

## Use it from Python

After building the C executable, run the help-center example from this
directory. Use `python` on Windows.

```sh
python3 -B -m examples.document_search
```

The example uses normalized word counts so it runs offline with the Python
standard library. It searches for two backup articles using a storage tag,
then retrieves an account article and assembles a cited passage for a RAG
prompt. [Example source](examples/document_search.py)

If you already have embeddings, pass them directly to the adapter.

```python
from vector_db import VectorDB

db = VectorDB("docs.vdb")
db.create(dimensions=3)
db.add(101, [1.0, 0.0, 0.0], tag=7)
db.add(102, [0.8, 0.2, 0.0], tag=7)

hits = db.search([0.9, 0.1, 0.0], k=2, tag=7)
for hit in hits:
    print(hit.id, hit.squared_distance)
```

Create the file once and reopen it by constructing another `VectorDB` with
the same path. Keep the source text or records in your application and look
them up by the returned IDs. For semantic search, use the same embedding model
for documents and queries. The database ranks by squared L2 distance.

The adapter uses exact search by default. Pass `ef=64` for HNSW or
`policy="my-corpus.policy"` for a policy calibrated on your corpus. Use
`search_many` to send several queries with the same options in one process
and reuse its in-memory graph. An individual write or search call starts its
own process. Use `binary=` or the `VECTOR_DB_BIN` environment variable to
select another build. [Adapter source](vector_db.py)

### Run RAG with local models

The [local RAG example](examples/local_rag.py) indexes this README and the
Python 3.11.9 documentation for `sqlite3`, `subprocess`, and `pathlib`.
MPNet embeds the passages and questions. The C database shortlists 32 hits,
and a local MiniLM cross-encoder reranks them. Qwen2.5 1.5B Instruct answers
from the best paragraph in the highest-ranked passage. The script prints raw
database ranks, the top two reranked passages, and the answer context. [MPNet](https://huggingface.co/sentence-transformers/all-mpnet-base-v2) · [MiniLM reranker](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) · [Qwen](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct)

```sh
uv run --no-project --python 3.12 --with 'sentence-transformers==5.1.2' \
  --with 'transformers==4.57.1' --with 'torch==2.9.1' \
  python -B -m examples.local_rag --download
```

The first run downloads the public docs and about 4 GB of model weights. After
setup, omit `--download` and add uv's `--offline` flag to use cached packages
and weights. Pass quoted questions as arguments to query the same documentation.
Use `--retrieval-only` to inspect results without loading the answer model.

## Query planner

`search FILE K VECTOR_CSV --policy POLICY [--tag TAG] --explain` applies a
calibrated policy and prints the selected route, eligible count, bucket, and
search breadth on stderr. Results remain on stdout. The planner counts eligible
rows once per search session and chooses the closest calibrated percentage at
or below that share. It defaults to exact search below 1%, when the policy's
corpus size, dimension or requested `K` differs, or when fewer than `K` rows
are eligible. A graph plan falls back to exact search when it returns too few
eligible results.

The policy checks corpus shape. Recall depends on the vectors, filters, and
queries used to calibrate it. A full set of HNSW results can still omit true
neighbors, so the recall target is an average measured during calibration.

## Compare with other engines

On 25,000 real GloVe embeddings, Vector DB exact search used 353 µs at p95,
compared with 937 µs for sqlite-vec and 238 µs for Faiss FlatL2. Vector DB
HNSW reached 98.38% recall@10 at 160 µs p95. At similar recall, Faiss HNSW
reached 98.75% at 84 µs. [Method, full results, and reproduction steps](results/engine-comparison.md)

## Benchmark on real embeddings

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

[Plot](results/glove25-planner.png) · [Full calibration and evaluation CSV](results/glove25-planner.csv) · [Calibrated policy](results/glove25.policy)

### Follow-up with a recall buffer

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

Both calibration runs picked exact search through 20% and HNSW starting at
35%, with the same breadth in each bucket. The buffered policy cleared 95%
recall on all eight evaluation buckets without any short-result fallback.
These figures are from the second run. At 100% eligibility, prior-policy p95
ranged from 17 to 56 µs and buffered-policy p95 from 28 to 39 µs. The
experiment measures the combined effect of the recall buffer and repeated
timing on this corpus. The buffer is a heuristic for held-out recall.

[Full follow-up CSV](results/glove25-guarded.csv) · [Buffered policy](results/glove25-guarded.policy)

## What the engine owns

- The append-only file stores a versioned header and fixed-size, checksummed
  records with unsigned IDs, tags, and little-endian float32 vectors. A writer
  takes an exclusive file lock and syncs each append. Linux and macOS use
  POSIX locks. Windows uses a Win32 byte-range lock. Reads recover the
  complete prefix of a short final frame. The next append drops the incomplete
  bytes. A checksum failure in a full frame stops the read.
- Exact search checks the tag before computing distance. HNSW builds a
  deterministic multilayer graph over the stored vectors. It traverses graph
  neighbors irrespective of tag, then filters the retained candidates. Each
  query process rebuilds its in-memory index from the file. [HNSW paper](https://arxiv.org/abs/1603.09320)
- A recovery test stops the writer on Linux and macOS with `SIGXFSZ` three
  bytes into a new record. All three platforms test that a reader recovers
  from a partial tail and the next writer repairs it. A failed sync can leave the outcome
  uncertain, so reopen and look for the ID before retrying. The prototype uses
  insert-only records and one file on a local filesystem.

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
