# Verify incremental refresh on DEEP1M and DEEP10M

[Results](../results/v0.1.10/linux-x64-live/README.md) · [Paired measurements](../results/v0.1.10/linux-x64-live/report.md)

## Check the saved evidence

Run these commands from the repository with Python 3.11 or newer.

```sh
d=results/v0.1.10/linux-x64-live
(cd "$d" && sha256sum -c evidence.sha256)
(cd "$d/../recovery" && sha256sum -c evidence.sha256)
python3 -B tools/report_live.py "$d" --baseline v0.1.9 | diff -u "$d/report.md" -
python3 -B tools/test_scale.py
```

The report checks the v0.1.9 engine against the previous Linux build,
then verifies calibrated search breadth, strict recall, identical Vector DB
rankings, replay, workload order and isolation. It requires the same two
controller CPUs for every engine and a nondecreasing process high-water
mark. The tests also match the two native binaries to the guest fault runs.

## Run from a fresh directory

Use the [DEEP fixtures](mixed-validation.md#prepare-isolated-copies) in
`data` and set `repo` to the checkout containing this report. Use Bash
on Linux x86-64 with Python, NumPy and Faiss CPU 1.16.1. The recorded run
uses 11 physical cores, one hardware thread from each. Search uses CPUs
24–31, the writer uses 32 and all refresh controllers can use 33–34.
The second controller CPU lets the validation helper run alongside the
caller. Adapt the CPU list and runner constants together on other systems.
The saved reference requires matching engine bytes and ranked IDs, so
different toolchains can require separate calibration.

```bash
set -euo pipefail
umask 077
mkdir base work logs
git -C "$repo" archive v0.1.9 | tar -xf - -C base
git -C "$repo" archive 75578fa | tar -xf - -C work
py=$(command -v python3)
inputs=work/results/v0.1.8/linux-x64/inputs.sha256
sha256sum -c "$inputs"
for pair in base/old work/new; do
    cmake -S "${pair%/*}" -B "${pair#*/}" -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_TESTING=ON -DVDB_BUILD_PYTHON=ON -DVDB_BUILTIN_BLINK=ON \
        -DPython3_EXECUTABLE="$py"
    cmake --build "${pair#*/}" --parallel 5
    ctest --test-dir "${pair#*/}" --output-on-failure --no-tests=error
done
sha256sum {old,new}/libvector_db.so \
    {old,new}/python/vector_db/{__init__.py,_native.abi3.so,libvector_db.so.1} \
    work/tools/{live_scale,mixed_scale,scale_readers,check_mixed_reopen}.py \
    work/src/{graph_cache.c,store.c,sdk.c,vdb.h,platform.c,log_hash.c} > logs/build.sha256
mkdir -p scratch/{old,new,faiss}
for prefix in 1m deep-10m; do
    for arm in old new faiss; do
        cp --reflink=auto "data/$prefix.vdb" "scratch/$arm/"
        if [[ "$arm" != faiss ]]; then
            cp --reflink=auto "data/$prefix.vdb.hnsw"{,.layout} "scratch/$arm/"
        fi
    done
done

isolated() {
    systemd-run --user --quiet --wait --pipe --collect --working-directory="$PWD" \
        -p MemoryMin=8G -p MemoryMax=96G -p MemorySwapMax=0 \
        taskset -c 24-34 /usr/bin/env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
        MKL_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 "$@"
}
for size in 1 10; do
    isolated "$py" -Bu work/tools/live_scale.py "$size" \
        > "logs/${size}m.jsonl" 2> "logs/${size}m.err"
    grep -q '"event": "complete"' "logs/${size}m.jsonl"
done
for size in 1 10; do
    for arm in old new faiss; do
        build=$arm
        if [[ "$arm" == faiss ]]; then build=old; fi
        isolated env PYTHONPATH="$PWD/$build/python" "$py" -Bu \
            work/tools/check_mixed_reopen.py "$size" "$arm" \
            >> logs/reopen.jsonl 2>> logs/reopen.err
    done
done
sha256sum -c logs/build.sha256
sha256sum -c "$inputs"
```

## Repeat the eight-reader comparison

Continue in the same shell after primary timing and recovery tests finish.
Each repeat uses the last two workloads, six rounds per target and a fresh
set of workers and copies. The first live window adds 2,046 rows before
the writer races refresh. The second adds one row before the racing write,
bringing the total to 2,049. Across six repeats each possible arm order
runs once for each live window.

```bash
root=$PWD
for trial in 0 1 2 3 4 5; do
    mkdir "repeat-$trial"
    (
        cd "repeat-$trial"
        for p in data old new; do ln -s "../$p" "$p"; done
        mkdir -p work/tools scratch/{old,new,faiss}
        ln -s ../../work/results work/results
        cp ../work/tools/{mixed_scale,check_mixed_reopen,scale_readers}.py work/tools/
        sed -e "s/^ROUNDS = 12$/CASES = CASES[-2:]\nROUNDS = 6/" \
            -e "s/case+trial+1/case+trial+1+$trial/" ../work/tools/live_scale.py > work/tools/live_scale.py
        for arm in old new faiss; do cp --reflink=auto data/1m.vdb "scratch/$arm/"; done
        for arm in old new; do cp --reflink=auto data/1m.vdb.hnsw{,.layout} "scratch/$arm/"; done
        isolated "$py" -Bu work/tools/live_scale.py 1 \
          > "$root/logs/repeat-$trial.jsonl" 2> "$root/logs/repeat-$trial.err"
        grep -q '"event": "complete"' "$root/logs/repeat-$trial.jsonl"
    )
done
sha256sum --quiet -c logs/build.sha256
sha256sum --quiet -c work/results/v0.1.8/linux-x64/inputs.sha256
```

## Check the four-reader result at 10M

Use fresh copies to replay the first three live workloads in the same
order. At 96 additions, run 48 paired rounds at 95% recall. The checker
verifies the audited rankings against the primary run. Keep all 12
original rounds, including those with high CPU pressure.

```bash
mkdir focus
(
    cd focus
    for p in data old new; do ln -s "../$p" "$p"; done
    mkdir -p work/tools scratch/{old,new,faiss}
    ln -s ../../work/results work/results
    cp ../work/tools/{mixed_scale,check_mixed_reopen,scale_readers}.py work/tools/
    sed -i 's/extra\[:2049\]/extra[:96]/' work/tools/mixed_scale.py
    sed -e 's/^ROUNDS = 12$/CASES = CASES[:3]\nROUNDS = 48/' \
        -e 's/rounds = 36 if .* else ROUNDS/rounds = ROUNDS if case == 2 else 0/' \
        ../work/tools/live_scale.py > work/tools/live_scale.py
    for arm in old new faiss; do cp --reflink=auto data/deep-10m.vdb "scratch/$arm/"; done
    for arm in old new; do cp --reflink=auto data/deep-10m.vdb.hnsw{,.layout} "scratch/$arm/"; done
    systemd-run --user --quiet --wait --pipe --collect --working-directory="$PWD" \
        -p MemoryMin=8G -p MemoryMax=96G -p MemorySwapMax=0 \
        taskset -c 24-34 /usr/bin/env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
        MKL_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 "$py" -Bu work/tools/live_scale.py 10 \
        > "$root/logs/focus.jsonl" 2> "$root/logs/focus.err"
    grep -q '"event": "complete"' "$root/logs/focus.jsonl"
)
sha256sum --quiet -c logs/build.sha256
sha256sum --quiet -c work/results/v0.1.8/linux-x64/inputs.sha256
python3 -B "$repo/tools/report_live.py" logs --baseline v0.1.9 > logs/report.md
```

Run the [guest fault tests](../results/v0.1.10/recovery/README.md)
separately from all timed work. Keep the private copies and original
inputs separate. The benchmark writes to the copies.
