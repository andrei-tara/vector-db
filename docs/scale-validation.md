# Reproduce the v0.1.8 reader and recovery baseline

The [December 26 run](../results/v0.1.8/linux-x64/README.md) compares the v0.1.7
tag with the engine at `4fb1d67`. The runner checks that these builds
produce the same ranked IDs. The reporter checks for identical native library
hashes because this experiment measures the variation between two builds
before optimization. Change that check deliberately for a future engine
comparison.

## Set up the comparison

Use an empty Linux x86-64 scratch directory. Let `repo` point to the checkout
containing these tools. Use Bash with `set -euo pipefail`, CMake 3.26 or newer,
GCC and a Python 3.12 environment with development headers, NumPy 2.5.5,
faiss-cpu 1.16.1 and sqlite-vec 0.1.9. The fixture utilities import sqlite-vec.
The [environment record](../results/v0.1.8/linux-x64/environment.txt) identifies the tested
versions.

```bash
mkdir base work data evidence
git -C "$repo" archive v0.1.7 | tar -x -C base
git -C "$repo" archive 4fb1d672bc02ec358fddd3aaa33483a322b95d86 | tar -x -C work
git -C "$repo" archive 2d8b8f04bf04cdb4bff28c481fde9217b9d2e6dd \
    tools/{scale_readers.py,scale_truth.py,guest_recovery.c,vm_recovery.py} | tar -x -C work
# Match the original tool hashes before installing the current logging code.
for path in work/tools/{scale_readers.py,guest_recovery.c,vm_recovery.py}; do
    printf '\n' >> "$path"
done
grep '  work/tools/' "$repo/results/v0.1.8/linux-x64/tools.sha256" | sha256sum -c -
cp "$repo/tools/scale_readers.py" work/tools/
py=$(command -v python3)
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1
for pair in base/old work/new; do
    cmake -S "${pair%/*}" -B "${pair#*/}" -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_TESTING=ON -DVDB_BUILD_PYTHON=ON -DPython3_EXECUTABLE="$py" -DVDB_BUILTIN_BLINK=ON
    cmake --build "${pair#*/}" --parallel 4
done
ctest --test-dir new --no-tests=error --output-on-failure
sha256sum old/libvector_db.so new/libvector_db.so
```

Follow the [DEEP10M download instructions](performance.md#deep10m) for the
three input files, placing them in `data/`. The first 1M rows form the smaller
corpus. The original run reused the [independently built 10M graphs](performance.md#independently-built-graphs)
as `data/deep-10m.vdb.hnsw` and `data/deep-10m.faiss`. For an exact replay
check the [input hashes](../results/v0.1.8/linux-x64/inputs.sha256).
If those files are missing the commands below construct replacements.
Faiss parallel graph construction can change the index, recall and timings.
The original 10M graph used Faiss 1.13.2 with six construction threads,
while both sizes were searched with 1.16.1.

```bash
"$py" -B work/tools/scale_truth.py
PYTHONPATH=work "$py" -B - <<'PY'
from pathlib import Path
from tools.measure_deep10m import base_vectors, make_database, build_faiss

d = Path("data")
x = base_vectors(d)
for name, corpus, threads in (("1m", x[:1_000_000], 4), ("deep-10m", x, 6)):
    make_database(d / (name + ".vdb"), corpus)
    build_faiss(d / (name + ".faiss"), corpus, threads)
PY
for name in 1m deep-10m; do
    new/vector-db session "data/$name.vdb" 10 --ef 96 --reorder-graph </dev/null
done
```

## Time the readers

Use a systemd user manager with cgroup v2, CPU pressure reporting,
core scheduling and memory controls. The runner checks its CPU affinity,
physical core topology, scheduling cookie and memory limits. On another
machine adapt both `CPUS` and `taskset` together. Run one group at a time.
The runner records whether the core scheduling check passed. It omits the
scheduling identifier and the local control group path. The published
measurement files use this format. Their checksums cover the published
bytes. The original tool manifests describe the scripts used for timing,
so the current reader script has a different hash.

```bash
run_readers() {
    systemd-run --user --wait --pipe --collect --working-directory="$PWD" \
        -p MemoryMin=8G -p MemoryMax=64G -p MemorySwapMax=0 \
        taskset -c 24-31 /usr/bin/env OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
        OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 "$py" -u "$@"
}
run_readers work/tools/scale_readers.py 10 > evidence/10m.jsonl
run_readers work/tools/scale_readers.py 1 > evidence/1m.jsonl
```

## Run the guest tests and repeat the 95% comparison

The host needs KVM access, a static `/bin/busybox`, glibc, gcc, cpio, gzip
and mkfs.ext4. Use a short temporary directory path for Unix sockets.
The guest kernel needs built-in virtio block and ext4 support. The following
example extracts packages into a local directory on Ubuntu. If the running
kernel has no matching package, select a compatible guest image instead. No
host filesystem is attached to the guest. Run only the Python driver on the
host. It compiles the C probe on the host and executes it only in the guest.

```bash
mkdir -p vm/packages vm/root
(
    cd vm/packages
    apt-get download "linux-image-$(uname -r)" qemu-system-x86 \
        qemu-system-common qemu-system-data seabios libaio1t64 libdaxctl1 \
        libfdt1 libndctl6 libpmem1 librdmacm1t64 libslirp0
    for package in *.deb; do dpkg-deb -x "$package" ../root; done
)
taskset -c 18-19 /usr/bin/python3 -Bu work/tools/vm_recovery.py 3 > evidence/recovery.jsonl
sed 's/^FLOORS = .*/FLOORS = {95: .956}/' work/tools/scale_readers.py > control10.py
run_readers control10.py 10 > evidence/control10.jsonl
"$py" -B "$repo/tools/report_scale.py" evidence > evidence/report.md
```

## Verify the saved run offline

From the repository root with Python 3.11 or later, run the rejection tests,
verify the raw data and regenerate the report without a benchmark machine.

```bash
python3 -B tools/test_scale.py
d=results/v0.1.8/linux-x64
(cd "$d" && sha256sum -c evidence.sha256)
python3 -B tools/report_scale.py "$d" | diff -u "$d/report.md" -
```

## Reproduce the optimized search comparison

The [reader optimization](../results/v0.1.8/linux-x64-search/README.md) changes only the
search implementation in the engine. Use the procedure above with the following
changes.

1. Export `2d8b8f04bf04cdb4bff28c481fde9217b9d2e6dd` into `work` in place of
   `4fb1d67`. It already contains the four scale and recovery tools. Skip the
   archive command that extracts just the tools. Restore the same three trailing blank lines if
   checking the original script hashes. Copy the current reader script into
   the working directory as shown below. Reuse the data, indexes and
   reference files. Enable `-DVDB_BUILD_NODE=ON` for the additional SDK checks.
2. Save the library hashes with the command below. Run the 1M comparison
   first, followed by 10M. Use the same `run_readers` function. Let all other
   jobs in this experiment finish before each timing run.
3. Run the same 24 guest cases. Replace the separate 10M control with the
   36-round, eight-reader 1M repeat shown below. It changes only the reader
   counts and number of rounds. Both recall targets and all engines stay enabled.

```bash
cp "$repo/tools/scale_readers.py" work/tools/
sha256sum work/src/hnsw.c base/src/hnsw.c {old,new}/libvector_db.so \
    {old,new}/python/vector_db/{__init__.py,_native.abi3.so,libvector_db.so.1} \
    work/tools/{scale_readers.py,vm_recovery.py,guest_recovery.c} > evidence/build.sha256
run_readers work/tools/scale_readers.py 1 > evidence/1m.jsonl
run_readers work/tools/scale_readers.py 10 > evidence/10m.jsonl
taskset -c 18-19 /usr/bin/python3 -Bu work/tools/vm_recovery.py 3 > evidence/recovery.jsonl
sed -e 's/^ROUNDS = 12$/ROUNDS = 36/' -e 's/for concurrency in (1,4,8):/for concurrency in (8,):/' \
    work/tools/scale_readers.py > repeat1.py
run_readers repeat1.py 1 > evidence/repeat1.jsonl
"$py" -B "$repo/tools/report_scale.py" --optimized evidence > evidence/report.md
```

The extra [50K SDK checks](../results/v0.1.8/linux-x64-search/sdk/checks.md)
use a separate comparison directory with the same builds and the
[small fixture, Java and Node dependencies](paired-soak.md). Pin the process
tree to one CPU with a private core scheduling cookie, a cgroup minimum and
maximum of 2 GiB, and no swap. Run the following from that directory.

```bash
python3 work/tools/bench_batch.py . > batch.json
python3 work/tools/bench_batch.py . --equal-inputs > equal.json
python3 work/tools/bench_mixed.py data --baseline old/python --candidate new/python \
    --rounds 48 > mixed.jsonl
python3 work/tools/bench_mixed.py data --baseline old/python --candidate new/python \
    --rounds 4 --seconds 2 --mixed-only > sustained.jsonl
python3 work/tools/clients/compare.py --language java --rounds 16 > java.jsonl
python3 work/tools/clients/compare.py --language node --rounds 48 > node.jsonl
python3 work/tools/check_performance.py . 48 --ci > checks.md
python3 work/tools/clients/compare.py --language java --rounds 240 > java240.jsonl
```

To verify the optimized evidence offline, run from the repository root.

```bash
d=results/v0.1.8/linux-x64-search
(cd "$d" && sha256sum -c evidence.sha256)
(cd "$d/sdk" && sha256sum -c sdk.sha256)
python3 -B tools/report_scale.py --optimized "$d" | diff -u "$d/report.md" -
python3 -B tools/check_performance.py "$d/sdk" 48 --ci | diff -u "$d/sdk/checks.md" -
```
