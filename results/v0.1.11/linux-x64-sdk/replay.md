# Reproduce the mixed search comparison

## Verify the recorded comparison

From the repository root, run the following with Python 3.11 or newer.

```bash
set -euo pipefail
d=results/v0.1.11/linux-x64-sdk
(cd "$d" && sha256sum -c evidence.sha256)
python3 -B tools/report_ef96.py "$d" | diff -u "$d/ef96.md" -
python3 -B tools/check_performance.py "$d" 96 --release | diff -u "$d/comparison.md" -
```

## Prepare a new run

Use Linux x86-64, Python 3.12 with NumPy, and the same Release options as
the [scale runs](../../../docs/refresh-validation.md). Set `repo` to the
checkout containing these results. Work in a new directory. Finish other
timed work before starting. The controller and all workers run in a cgroup
with a 2 GiB memory minimum, a 12 GiB maximum and no swap.

```bash
set -euo pipefail
umask 077
mkdir base prev work sdk
git -C "$repo" archive v0.1.9 | tar -xf - -C prev
git -C "$repo" archive v0.1.10 | tar -xf - -C base
git -C "$repo" archive 78138df | tar -xf - -C work
py=$(command -v python3)
for pair in prev/prior base/old work/new; do
    cmake -S "${pair%/*}" -B "${pair#*/}" -DCMAKE_BUILD_TYPE=Release \
        -DVDB_BUILD_PYTHON=ON -DVDB_BUILD_NODE=ON -DVDB_BUILTIN_BLINK=ON \
        -DPython3_EXECUTABLE="$py"
    cmake --build "${pair#*/}" --parallel 4 --target vdb-python vdb-node
done
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1
PYTHONPATH="$PWD/old/python" "$py" base/tools/perf_fixture.py sdk/data
cd sdk
for name in old new base work prior; do ln -s "../$name" "$name"; done
```

Use two Linux CPU IDs on different physical cores. The following values
correspond to the recorded run. The controller creates a private core
scheduling group. Each worker checks that the library loaded by the
dynamic linker matches its own package. Startup and correctness checks
are outside the measured windows.

```bash
pair() {
    "$py" -Bu work/tools/bench_mixed.py data --rounds 12 --seconds 5 \
        --mixed-only --ef 96 --cores "$2" "$3" --baseline "$4/python" \
        --candidate "$5/python" > "$1.jsonl"
}
pair current-forward 24 25 old new
pair prior-reverse 25 24 new prior
pair current-reverse 25 24 new old
pair prior-forward 24 25 prior new
```

The reverse files put the development build in the raw `baseline` field.
The [report generator](../../../tools/report_ef96.py) restores the direction
using the recorded binary hashes and verifies that the core assignments
swap. It requires 12 complete windows in each direction. To compare new
binaries, retain the matching build manifests in the same directory
structure as the saved evidence.

## Extended checks

For the Java and Node checks, use JDK 21, Node 24
and JNA 5.14.0. Place the verified JNA JAR in the SDK comparison directory.
The writer and reader use separate cores for concurrent work. Both builds
use the same core for sequential tests.

```bash
echo '34ed1e1f27fa896bca50dbc4e99cf3732967cec387a7a0d5e3486c09673fe8c6  jna.jar' | sha256sum -c -
mkdir extended
taskset -c 26 "$py" work/tools/bench_batch.py "$PWD" > batch.json
taskset -c 26 "$py" work/tools/bench_batch.py "$PWD" --equal-inputs > extended/batch.json
"$py" -Bu work/tools/bench_mixed.py data --rounds 96 --cores 26 27 \
    --baseline old/python --candidate new/python > mixed.jsonl
"$py" -Bu work/tools/bench_mixed.py data --mixed-only --rounds 12 --seconds 5 \
    --cores 26 27 --baseline old/python --candidate new/python > sustained.jsonl
for lang in java node; do
    taskset -c 26 "$py" -Bu work/tools/clients/compare.py --language "$lang" \
        --rounds 240 > "extended/$lang.jsonl"
done
"$py" -B "$repo/tools/check_performance.py" . 96 --release
```
