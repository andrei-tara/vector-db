# Mixed search and durable append validation

[Recorded baseline](../results/v0.1.9/linux-x64-mixed/README.md) · [Tables](../results/v0.1.9/linux-x64-mixed/report.md)

For overlapping refreshes, use the separate [live refresh experiment](live-validation.md).

## Verify the saved evidence

Use Python 3.11 or newer from the repository root. This replay uses only the
standard library. It needs neither native builds nor a benchmark machine.

```sh
d=results/v0.1.9/linux-x64-mixed
(cd "$d" && sha256sum -c evidence.sha256)
(cd "$d/sdk" && sha256sum -c sdk.sha256)
for v in v0.1.6 v0.1.8; do
    { echo "### SDK comparisons against $v"
      python3 -B tools/check_performance.py "$d/sdk/$v" 16 --ci
    } | diff -u "$d/sdk/$v/comparison.md" -
done
python3 -B tools/report_mixed.py "$d" | diff -u "$d/report.md" -
python3 -B tools/test_scale.py
```

The scale checker expects a control experiment with the same engine bytes, query
rankings and recall settings as the v0.1.8 search study. A future experiment
with engine changes should identify both builds explicitly and check against
its own preregistered quality targets. Preserve the original replay.

## Prepare isolated copies

Use a fresh working directory on Linux x86-64, Bash, CMake 3.26 or newer,
GCC, Python 3.12 with development headers, NumPy 2.5.5 and Faiss CPU 1.16.1.
The previous [DEEP setup](scale-validation.md#set-up-the-comparison) describes
the input files and graph construction. Point `data` at the preserved inputs
and `repo` at this checkout. The runner requires the original input hashes
and ranked IDs. Rebuilding a parallel Faiss graph can change them.

The following setup assumes the original CPU layout. Reserve nine distinct
physical cores, check their sibling lists and adapt the CPU numbers in
the runner and launch commands together on another host. Use a systemd user
manager with cgroup v2, core scheduling, CPU pressure reporting, memory
limits, swap accounting and at least one visible CPU quota counter.
Allow room for approximately 26 GiB of writable copies plus inputs, builds
and temporary sidecars. Use independent copies for every repeat.

```bash
set -euo pipefail
umask 077
mkdir base work logs
git -C "$repo" archive v0.1.8 | tar -xf - -C base
git -C "$repo" archive f616ee46e3a811bce9e7e135431d63f24455b507 | tar -xf - -C work
cp "$repo"/tools/{mixed_scale,check_mixed_reopen}.py work/tools/
inputs=work/results/v0.1.8/linux-x64/inputs.sha256
sha256sum -c "$inputs"
py=$(command -v python3)
for pair in base/old work/new; do
    cmake -S "${pair%/*}" -B "${pair#*/}" -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_TESTING=ON -DVDB_BUILD_PYTHON=ON -DVDB_BUILTIN_BLINK=ON \
        -DPython3_EXECUTABLE="$py"
    cmake --build "${pair#*/}" --parallel 4
done
ctest --test-dir new --output-on-failure --no-tests=error
cmp old/libvector_db.so new/libvector_db.so
sha256sum {old,new}/libvector_db.so \
    {old,new}/python/vector_db/{__init__.py,_native.abi3.so,libvector_db.so.1} \
    work/tools/{mixed_scale,scale_readers,check_mixed_reopen}.py > logs/build.sha256
mkdir scratch
for arm in old new faiss; do
    mkdir "scratch/$arm"
    for prefix in 1m deep-10m; do
        cp --reflink=auto "data/$prefix.vdb" "scratch/$arm/"
        if [[ "$arm" != faiss ]]; then
            cp --reflink=auto "data/$prefix.vdb.hnsw"{,.layout} "scratch/$arm/"
        fi
    done
done
```

## Run the windows and reopen checks

Run the comparisons serially on an idle benchmark allocation. Each size
gets a separate cgroup. Record the result stream separately from private
diagnostics. A duplicate-ID warning during the deliberate negative test
is expected. A worker failure, incomplete stream or unexpected digest
invalidates the run.

```bash
isolated() {
    systemd-run --user --quiet --wait --pipe --collect --working-directory="$PWD" \
        -p MemoryMin=8G -p MemoryMax=96G -p MemorySwapMax=0 \
        taskset -c 24-32 /usr/bin/env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
        MKL_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 "$@"
}
for size in 1 10; do
    isolated "$py" -Bu work/tools/mixed_scale.py "$size" \
        > "logs/${size}m.jsonl" 2> "logs/${size}m.err"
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

## Repeat the noisy 10M case

Run this separately after all other work finishes. Use a fresh directory and
fresh copies of the 10M databases and sidecars under its own `scratch`.
Reuse the unchanged binaries and inputs through links. The original run changed
only the number of rounds and the reader and target combinations. Seventy-two
rounds of the same single cell produce the same total number of append batches
as twelve rounds across six cells.

```bash
mkdir repeat
for item in data old new; do ln -s "../$item" repeat/; done
for arm in old new faiss; do
    mkdir -p "repeat/scratch/$arm"
    cp --reflink=auto data/deep-10m.vdb "repeat/scratch/$arm/"
    if [[ "$arm" != faiss ]]; then
        cp --reflink=auto data/deep-10m.vdb.hnsw{,.layout} "repeat/scratch/$arm/"
    fi
done
sed -e 's/^ROUNDS = 12$/ROUNDS = 72/' \
    -e 's/itertools.product((1, 4, 8), (95, 99))/[(8, 95)]/' \
    work/tools/mixed_scale.py > work/tools/mixed_repeat.py
(cd repeat && isolated "$py" -Bu "$OLDPWD/work/tools/mixed_repeat.py" 10) \
    > logs/repeat10.jsonl 2> logs/repeat10.err
python3 -B "$repo/tools/report_mixed.py" logs > logs/report.md
python3 -B "$repo/tools/check_publication.py" logs/*.jsonl logs/build.sha256 logs/report.md
```

## Interpret the measurements

The writer appends to a durable Vector DB log in all three arms. Faiss
uses its own HNSW index and a separate v0.1.8 log as the external writer.
Reader sessions stay pinned during timed windows. The writer runs on a
ninth core. Seven progress signals from the first reader schedule seven
four-row batches, keeping the query-to-write ratio fixed. Each batch waits
for the normal SDK sync. The window ends when the last search and write
have both completed. This design measures a fixed work mix. A rows/s
figure follows the query rate and does not measure maximum ingestion.

The experiment measures the transition at 2,048 accumulated additions
after the timed queries. Vector DB refreshes its first session and looks
up the last inserted vector, then refreshes the other sessions. Faiss
adds the corresponding logged rows to its in-memory index while no
searches are active. The primary refresh clock excludes the wait for
other arms. The raw `since_ack_ms` at 2,047 includes scheduling delay and
should not be used to compare implementations.

The final verifier starts a fresh process for each arm, checks new IDs and
payloads, verifies the original log prefix, rejects a duplicate and compares
full log digests. A separate quality pass merges the original exact top ten
with distances to **all** 2,049 appended rows for every held-out query.
It reopens the Vector DB graph or reconstructs Faiss from its original
index and logged tail. The same search widths are used before and after
refresh. No query from the calibration or evaluation split is inserted.
