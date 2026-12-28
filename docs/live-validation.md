# Reproduce the live refresh comparison

[Findings](../results/v0.1.9/linux-x64-live/README.md) · [Tables](../results/v0.1.9/linux-x64-live/report.md)

## Check the saved evidence

From the repository root with Python 3.11 or newer, run

```sh
d=results/v0.1.9/linux-x64-live
(cd "$d" && sha256sum -c evidence.sha256)
python3 -B tools/report_live.py "$d" | diff -u "$d/report.md" -
python3 -B tools/test_scale.py
```

The checker verifies the two loaded engine digests, calibration, arm
order, thread isolation, resource limits, overlap, query counts and
recall. It requires both Vector DB versions to return the same ranked
IDs at every audited generation and after reopening. All three arms must
leave byte-identical logs for each size.

## Run the comparison

Use the [mixed baseline prerequisites](mixed-validation.md#prepare-isolated-copies)
and the original DEEP inputs. Reserve ten distinct physical cores. The
eight search lanes use logical CPUs 24–31, the racing writer uses 32
and the refresh controller uses 33. The controller also syncs each
initial batch. The CPU numbers are specific to the recorded topology.
Adapt them together in the launch command and runner for other machines.
The runs require the original ranked IDs and input hashes. Use separate
scratch paths for every run.

Run the following procedure first with commit `3004ffa` in place of
`2a9080f` to reproduce the earlier cache-alignment experiment. Stop
before the repeat section. Then run it with `2a9080f` in a separate
directory. Set `control` to the first run’s absolute logs directory.
The commands use Bash, a fresh directory with the input files under `data`, the repository path in
`repo` and a Python environment with NumPy and Faiss CPU.

```bash
set -euo pipefail
umask 077
mkdir base work logs
git -C "$repo" archive v0.1.8 | tar -xf - -C base
git -C "$repo" archive 2a9080f | tar -xf - -C work
py=$(command -v python3)
inputs=work/results/v0.1.8/linux-x64/inputs.sha256
sha256sum -c "$inputs"
for pair in base/old work/new; do
    cmake -S "${pair%/*}" -B "${pair#*/}" -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_TESTING=ON -DVDB_BUILD_PYTHON=ON -DVDB_BUILTIN_BLINK=ON \
        -DPython3_EXECUTABLE="$py"
    cmake --build "${pair#*/}" --parallel 5
done
ctest --test-dir new --output-on-failure --no-tests=error
sha256sum {old,new}/libvector_db.so \
    {old,new}/python/vector_db/{__init__.py,_native.abi3.so,libvector_db.so.1} \
    work/tools/{live_scale,mixed_scale,scale_readers,check_mixed_reopen}.py \
    work/src/{graph_cache.c,store.c,sdk.c,vdb.h} > logs/build.sha256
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
        taskset -c 24-33 /usr/bin/env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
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

## Repeat the two 1M workloads

The follow-up checks first-write latency with one reader at 95% recall
and eight-reader 99% tail latency at 2,048–2,049 additional rows.
For the first-write check, limit the input to 32 additions and reopen
after the live window. There are no post-adoption timing rounds there.

Run both checks after the primary measurements. Each repetition uses a
fresh copy and rotates the live arm order. In the eight-reader check,
the first phase brings each log to 2,047 rows beyond the base. Retain
six fixed-work rounds per case. The primary 10M run uses 36 rounds per
eight-reader target to investigate variation in tail latency. The report
keeps the earlier 12-round comparison separate.

```bash
root=$PWD
for series in repeat initial; do
    for trial in 0 1 2 3 4 5; do
        echo "starting $trial"
        mkdir "$series-$trial"
        (
            cd "$series-$trial"
            for p in data old new; do ln -s "../$p" "$p"; done
            mkdir -p work/tools scratch/{old,new,faiss}
            ln -s ../../work/results work/results
            cp ../work/tools/{mixed_scale,check_mixed_reopen,scale_readers}.py work/tools/
            case_list='CASES[-2:]'
            rounds=6
            if [[ "$series" == initial ]]; then
                sed -i 's/extra\[:2049\]/extra[:32]/' work/tools/mixed_scale.py
                case_list='CASES[:1]'
                rounds=0
            fi
            sed -e "s/^ROUNDS = 12$/CASES = $case_list\nROUNDS = $rounds/" \
                -e "s/case+trial+1/case+trial+1+$trial/" ../work/tools/live_scale.py > work/tools/live_scale.py
            for arm in old new faiss; do cp --reflink=auto data/1m.vdb "scratch/$arm/"; done
            for arm in old new; do cp --reflink=auto data/1m.vdb.hnsw{,.layout} "scratch/$arm/"; done
            isolated "$py" -Bu work/tools/live_scale.py 1 \
              > "$root/logs/$series-$trial.jsonl" 2> "$root/logs/$series-$trial.err"
            grep -q '"event": "complete"' "$root/logs/$series-$trial.jsonl"
        )
    done
done
sha256sum --quiet -c logs/build.sha256
mkdir logs/aligned
cp "$control"/{1m.jsonl,10m.jsonl,reopen.jsonl,build.sha256} logs/aligned/
python3 -B "$repo/tools/report_live.py" logs > logs/report.md
python3 -B "$repo/tools/check_publication.py" logs/*.jsonl logs/build.sha256 logs/report.md
```

Keep diagnostic streams separate. A duplicate-ID error is expected in
each fresh-process integrity check. A missing completion record, failed
quality check or unexpected exception invalidates that run.
