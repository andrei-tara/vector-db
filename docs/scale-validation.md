# Reproduce the v0.1.8 reader and recovery baseline

The [December 26 run](../results/v0.1.8/nest1/README.md) compares the v0.1.7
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
The [host record](../results/v0.1.8/nest1/host.txt) identifies the tested
versions.

```bash
mkdir base work data evidence
git -C "$repo" archive v0.1.7 | tar -x -C base
git -C "$repo" archive 4fb1d672bc02ec358fddd3aaa33483a322b95d86 | tar -x -C work
cp "$repo"/tools/{scale_readers.py,scale_truth.py,guest_recovery.c,vm_recovery.py} work/tools/
# Restore the trailing blank line present in these three files on nest1.
for path in work/tools/{scale_readers.py,guest_recovery.c,vm_recovery.py}; do
    printf '\n' >> "$path"
done
grep '  work/tools/' "$repo/results/v0.1.8/nest1/tools.sha256" | sha256sum -c -
py=$(command -v python3)
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1
for pair in base/old work/new; do
    cmake -S "${pair%/*}" -B "${pair#*/}" -DCMAKE_BUILD_TYPE=Release \
        -DVDB_BUILD_PYTHON=ON -DPython3_EXECUTABLE="$py" -DVDB_BUILTIN_BLINK=ON
    cmake --build "${pair#*/}" --parallel 4
done
ctest --test-dir new --output-on-failure
sha256sum old/libvector_db.so new/libvector_db.so
```

Follow the [DEEP10M download instructions](performance.md#deep10m) for the
three input files, placing them in `data/`. The first 1M rows form the smaller
corpus. The original run reused the [independently built 10M graphs](performance.md#independently-built-graphs)
as `data/deep-10m.vdb.hnsw` and `data/deep-10m.faiss`. For an exact replay
check the [input hashes](../results/v0.1.8/nest1/inputs.sha256).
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
The original jobs used transient user services with output directed to files.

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
extracts the Ubuntu packages used on nest1 into a local directory. Adjust
the kernel package to an available compatible version if necessary. No
host filesystem is attached to the guest. Run only the Python driver on the
host. It compiles the C probe on the host and executes it only in the guest.

```bash
mkdir -p vm/packages vm/root
(
    cd vm/packages
    apt-get download linux-image-7.0.0-48-generic qemu-system-x86 \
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
d=results/v0.1.8/nest1
(cd "$d" && sha256sum -c evidence.sha256)
python3 -B tools/report_scale.py "$d" | diff -u "$d/report.md" -
```
