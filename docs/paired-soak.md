# Running paired endurance and search tests

Use a Python 3.11+ environment with NumPy and two separate CMake builds
with VDB_BUILD_PYTHON enabled. The paths below refer to the directories
containing each Python package. Use a separate build directory for each version
so the tools can identify the correct SDK. Use a local POSIX filesystem.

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
across languages. The CI threshold check covers writes, refresh and short
Python trials. Review the sustained and other client results separately.
