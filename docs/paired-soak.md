# Running paired endurance and search tests

Use a Python 3.11+ environment with NumPy and two separate CMake builds
with VDB_BUILD_PYTHON enabled. The paths below refer to the directories
containing each Python package. Use a separate build directory for each version
so the tools can identify the correct SDK. Use a local POSIX filesystem.

## Performance CI

The paired workflow builds the branch and pinned releases v0.1.9,
v0.1.8 and v0.1.6 with the same compiler. It also checks wide search
against the two most recent baselines. The batch test alternates the
build order. It times the first refresh after adding 100 rows to a
50,000-row index, then a second refresh of that same session after
one more synced append. Writes and log comparison run outside those
timers. The CI checker requires 16 pairs for each phase. Each worker
hashes the complete resulting logs, and a mismatch fails the run.

## Inputs

Prepare the same DEEP fixture for both workers. The directory needs small.vdb
(50,000 rows with IDs 1 through 50,000), its matching small.vdb.hnsw cache,
base (50,000 × 96 little-endian float32), varied.bin (2,048 × 96 float32
queries) and exact.bin (2,048 × 10 little-endian uint32 nearest-neighbor
IDs from exact search). Use the same ordered IDs throughout.

## Paired runs

```sh
python tools/supervise_soak.py data runs/soak1 old/python new/python
python tools/bench_mixed.py data --baseline old/python --candidate new/python \
  --rounds 48 > windows.jsonl
python tools/bench_mixed.py data --baseline old/python --candidate new/python \
  --rounds 6 --seconds 4 --mixed-only > sustained.jsonl
```

The supervisor starts two independent workers. On Linux, optionally add
`--baseline-cpu 2 --candidate-cpu 4` with two CPUs available to taskset.
Arrange memory limits and CPU isolation externally. Each attempt has a new
numbered folder. Keep sufficient space for previous attempts. The default
is 86,400 seconds with 900-second checkpoints and up to two fresh attempts
after the initial one. Use short durations only for tests.

If a worker receives TERM or HUP, the supervisor stops its peer, checks the
complete frames in each interrupted log and starts both runs from scratch.
Checks include CRC validation through the exact reader, checkpoint row counts,
payloads and IDs. Only the last tick may contain a subset of IDs. A partial
trailing frame is reported and preserved. No hours from earlier attempts
count toward the new attempt. Worker errors, corruption, missed recall targets
and exhausted retries stop the experiment. Inspect state.json and the numbered
logs before starting an independent experiment in a fresh directory.

To recover automatically after reboot, install a user systemd service on the
benchmark host with these settings adapted to the actual workspace. Enable
the service on boot and ensure the user manager runs without a login.
No release or publication action is part of this supervisor.

```ini
[Unit]
Description=Paired Vector DB endurance check
After=local-fs.target

[Service]
Type=simple
WorkingDirectory=/srv/vector-db
ExecStart=/srv/vector-db/env/bin/python tools/supervise_soak.py data runs/soak1 old/python new/python
Restart=on-abnormal
RestartSec=30
KillMode=control-group

[Install]
WantedBy=default.target
```

The latency benchmark alternates build order. Both readers use an immutable
50,000-row snapshot. A second thread appends groups of eight distant vectors
with a two-millisecond wait between synced batches during mixed windows.
Each window runs complete passes through all queries. The writer stops
before the next window. Output includes per-window QPS, p95 and p99 search
latencies in microseconds, inserts and query count. Refresh time is excluded.
The workers check that rankings and distances agree before timing, recheck
the frozen snapshots afterward and check recall again after refresh. The
test measures interference with snapshot search, not query freshness or
maximum ingestion throughput.

## Reproduce the v0.1.5 comparison on Linux x64

Start in a separate directory with the v0.1.4 source in `base`, the candidate
in `work`, and the DEEP fixture above in `data`. Build both in Release mode
with the same compiler and `VDB_BUILD_PYTHON`, `VDB_BUILD_NODE` and
`VDB_BUILTIN_BLINK` enabled. Name the build directories `old` and `new`.
Use Node.js 18+, a JDK 17+ and the Java binding's JNA 5.14.0 dependency
saved as `jna.jar` in the comparison directory.

Pin the process tree to one CPU with a private core scheduling group.
Use the same 2 GiB memory minimum and maximum with swap disabled for both
versions. Check the actual affinity, sibling isolation and cgroup counters.
Run the commands sequentially with Python assertions enabled.

```sh
python work/tools/bench_batch.py . > batch.json
python work/tools/bench_mixed.py data --baseline old/python --candidate new/python \
  --rounds 96 > mixed.jsonl
python work/tools/bench_mixed.py data --baseline old/python --candidate new/python \
  --rounds 12 --seconds 5 --mixed-only > sustained.jsonl
python work/tools/clients/compare.py > clients.jsonl
python work/tools/check_performance.py . 96
python work/tools/clients/report.py .
```

The Node.js and Java workers verify the complete ranked result digest from
`mixed.jsonl` before measuring warm reads. They run six warm-up pairs and
48 timed pairs per recall setting, alternating which build runs first.
Compare versions within each client. The timers and runtime warm-up differ
across languages. Current CI covers writes, refresh, short and sustained Python trials and Java latency. Use the isolated runs for small differences.

## Reproduce the v0.1.6 comparison on Linux x64

Follow the [v0.1.5 procedure](#reproduce-the-v015-comparison-on-linux-x64)
with baseline `c54e8340f4f0a72a105789e64830a562f6aad6dd` and the v0.1.6
candidate (`90acbbd` for the mixed workload rerun). Keep the same fixture,
CPU affinity, private core scheduling group and memory limits for each
trial. Use a Python environment with NumPy and `faiss-cpu==1.16.1`. Set
OpenMP and BLAS to one thread.

```sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
python work/tools/clients/compare_faiss.py > faiss.jsonl
python work/tools/clients/compare_direct.py > direct.jsonl
python work/tools/clients/report.py .
```

The Faiss trial builds an independent HNSW Flat L2 index with M=12 and
efConstruction=96. It checks the input vectors and one-based IDs, tunes
efSearch for each recall target and checks the immediately lower setting.
The evaluation uses the same query set for tuning and timing, so recall
describes this fixture. Single and batched calls must agree. Two warm-up
rounds precede 30 timed rounds per target. The runner rotates and reverses
the order of the Python clients. Both engines return their public result
types, Python hit objects for Vector DB and NumPy arrays for Faiss.

The direct API test measures 16 paired rounds of 16 queries after warm-up.
It checks exact hits and compares incremental resident memory for eight
simultaneously open exact readers in five fresh processes per build.

For the separate Java latency check use the current runner with both source trees.
The report keeps these samples separate from `clients.jsonl`.

```sh
mkdir -p extended
python work/tools/clients/compare.py --language java --rounds 240 > extended/java.jsonl
python work/tools/clients/report.py .
```

### Isolate the HNSW prefetch change

Build the previous v0.1.6 commit `59dc115` in a third directory called
`prior` with the same flags. For the independent checks, run the following
commands sequentially under the same isolation settings. Keep the previous
build in its own directory so its Python extension resolves the matching
shared library. Keep the main 96-pair trial against v0.1.5 unchanged.

```sh
mkdir -p control extended
python work/tools/bench_mixed.py data --baseline old/python --candidate prior/python \
  --rounds 40 --mixed-only > control/recheck.jsonl
python work/tools/bench_mixed.py data --baseline prior/python --candidate new/python \
  --rounds 96 --mixed-only > extended/mixed.jsonl
```

Compare the `audit` objects with the main trial. Group each file by ef and
use `summarize` on the pairs of baseline and candidate QPS in round order.
For an estimate of the writer's activity, divide inserts by eight and
multiply by QPS divided by query count. The first batch precedes the timer
and the last may finish after it stops. Treat this as a check on concurrent
load. Use the separate write benchmark for batch latency.

## Reproduce the v0.1.7 comparison on Linux x64

Follow the v0.1.5 build procedure with `e3809b3327cfe0b9afe233b791f52a9462cba2a3`
in `base` and the v0.1.7 candidate in `work`. Use the v0.1.6 settings for
the 96-pair short run, 12 sustained pairs, SDK comparisons, Faiss and the
240-pair Java trial. Keep each measured process tree single-threaded for BLAS
and OpenMP, pinned to one CPU in a private core scheduling group with 2 GiB
minimum and maximum memory and zero swap. Give independent experiments
separate physical cores.

Use the public 10,000-query DEEP file to generate a second fixture. This selects
2,048 distinct queries with seed 717, excluding every calibration query.
The reference uses a float64 scan and stable row order. Each engine tunes
on the original queries to 95.3% and 99.15% before scoring the held-out set.
The fixed margins allow sampling variation. A miss on the held-out 95% or 99%
target fails the run. JSON keys 34 and 96 label the original targets. Read
each engine's actual search breadth from `ef`.

```sh
python work/tools/clients/prep_heldout.py /path/to/query.public.10K.fbin
python work/tools/clients/compare_faiss.py --held-out > heldout.jsonl
for build in old new; do
  PYTHONPATH="$PWD/$build/python" python work/tools/clients/visibility.py > "visibility-$build.jsonl"
done
```

The extended runs use separate processes and keep the initial samples.
Run sequentially under the same limits. The equal-input option compares the same
Node.js format on both sides. The historical flat trial uses rows on the baseline.

```sh
mkdir -p extended
python work/tools/bench_batch.py . --equal-inputs > extended/batch.json
python work/tools/clients/compare.py --language node --rounds 240 > extended/node.jsonl
python work/tools/clients/compare_faiss.py --rounds 120 > extended/faiss.jsonl
python work/tools/clients/compare_faiss.py --rounds 120 --held-out > extended/heldout.jsonl
python work/tools/clients/visibility.py --paired > extended/visibility.jsonl
python work/tools/clients/visibility.py --post-refresh > extended/post-refresh.jsonl
python work/tools/clients/visibility.py --post-refresh --reverse > extended/post-refresh-2.jsonl
python work/tools/clients/visibility.py --post-refresh > extended/post-refresh-3.jsonl
python work/tools/clients/visibility.py --post-refresh --reverse > extended/post-refresh-4.jsonl
PYTHONPATH="$PWD/new/python" python work/tools/clients/rare_tags.py > extended/rare-tags.jsonl
python work/tools/check_performance.py . 96 --release
python work/tools/clients/report.py .
```

The visibility trial inserts 64 query vectors in batches of eight while another
thread searches the original snapshot. Each delay starts after the durable
batch returns and ends when all eight new IDs have been found after refresh.
It records a separate post-refresh latency pass, verifies all new IDs after
reopening and recomputes exact top tens against 50,064 rows. Treat this
eight-batch measurement as diagnostic. The paired run alternates
build order for 12 trials and compares the median delay within each trial.
Run the long-duration supervisor separately for the 12-hour durability trial.

```sh
python work/tools/supervise_soak.py data soak017 old/python new/python \
  --seconds 43200 --checkpoint 900 --baseline-cpu 29 --candidate-cpu 30
```

Choose two available physical cores on the test host. After a successful attempt,
use each build's own Python package with `soak_writes.py --inspect` and its
final row count. Check the recovered counts and require zero partial bytes.

The post-refresh comparison measures steady-state search after the same eight
batches. Both workers check recall against the updated exact reader and compare
all ordered hits and distances. Four warm-ups precede 96 alternating pairs per
target. Each trial starts new workers and databases. The `--reverse` flag
reverses process launch order and which build goes first. Keep these measurements
separate from the initial pass after refresh.
