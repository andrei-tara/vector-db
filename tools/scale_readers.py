"""Linux paired, closed-loop warm Python search with independent HNSW graphs."""
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes
import gc
import hashlib
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from time import perf_counter_ns as clock

import numpy as np

D = Path("data")
ARMS = ("old", "new", "faiss")
FLOORS = {95: .956, 99: .9935}
ROUNDS = 12
CPUS = tuple(range(24, 32))
LIBC = ctypes.CDLL(None, use_errno=True)
CG = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("0::/")[1]


def check(test, what):
    if not test:
        raise RuntimeError(what)


def cookie():
    key = ctypes.c_ulonglong()
    check(LIBC.prctl(62, 0, 0, 0, ctypes.byref(key)) == 0 and key.value, "core scheduling")
    return key.value


def pin(cpu):
    os.sched_setaffinity(0, {cpu})
    check(os.sched_getaffinity(0) == {cpu} and cookie() == int(os.environ["CORE_KEY"]), "affinity")


def snapshot():
    cpu = dict(row.split() for row in (CG / "cpu.stat").read_text().splitlines())
    mem = dict(row.split() for row in (CG / "memory.events").read_text().splitlines())
    pressure = (CG / "cpu.pressure").read_text().splitlines()
    return dict(throttled=int(cpu.get("nr_throttled", 0)), maximum=int(mem["max"]),
                swap=int((CG / "memory.swap.current").read_text()),
                peak=int((CG / "memory.peak").read_text()),
                full=int(pressure[1].split("total=")[1]), wall=clock() // 1000)


def send(**data):
    print(json.dumps(data), flush=True)


def worker(size, arm):
    pin(CPUS[ARMS.index(arm)])
    dataset = np.load(D / f"{size}m-final.npz")
    q, truth, cutoff = (dataset[k] for k in ("q", "truth", "cutoff"))
    check(len(set(dataset["ids"])) == 4096, "query split")
    n = size * 1_000_000
    prefix = D / ("1m" if size == 1 else "deep-10m")
    x = np.memmap(D / "base.first-10m.fbin", dtype="<f4", offset=8, mode="r", shape=(n, 96))
    single = [row.reshape(1, -1) for row in q]
    vectors = [array("f", row) for row in q]
    train, test = slice(0, 2048), slice(2048, None)
    with ExitStack() as stack:
        if arm == "faiss":
            import faiss

            faiss.omp_set_num_threads(1)
            index = faiss.read_index(str(prefix.with_suffix(".faiss")))
            check(isinstance(index, faiss.IndexHNSWFlat) and index.ntotal == n and
                  index.d == 96 and index.hnsw.efConstruction == 96 and
                  index.hnsw.nb_neighbors(0) == 24, "Faiss HNSW parameters")
            version = faiss.__version__
            for i in range(0, n, 32768):
                block = x[i:i+32768]
                check(np.array_equal(index.reconstruct_n(i, len(block)), block), "Faiss rows")
        else:
            from vector_db import VectorDB

            path = prefix.with_suffix(".vdb")
            frames = np.memmap(path, mode="r", offset=16, dtype=[
                ("id", "<u8"), ("tag", "<u4"), ("v", "<f4", 96), ("crc", "<u4")])
            check(len(frames) == n, "database size")
            for i in range(0, n, 32768):
                block = frames[i:i+32768]
                check(np.array_equal(block["v"], x[i:i+32768]) and
                      np.array_equal(block["id"], np.arange(i+1, i+1+len(block))), "VDB rows")
            db = stack.enter_context(VectorDB.open(path))
            anchor = stack.enter_context(db.read_session(ef=32, reorder_graph=True))
            check(db._native and anchor.info.records == n, "native reader")
            with Path(arm, "libvector_db.so").open("rb") as f:
                version = hashlib.file_digest(f, "sha256").hexdigest()

        def score(ids, part):
            check(ids.shape == truth[part].shape and ids.min() >= 1 and ids.max() <= n and
                  np.all(np.diff(np.sort(ids, axis=1), axis=1) > 0), "invalid results")
            delta = x[ids-1].astype(np.float64) - q[part, None, :]
            sq = np.einsum("ijk,ijk->ij", delta, delta)
            recall = np.mean(sq <= cutoff[part, None] + 1e-12)
            strict = (ids[:, :, None] == truth[part, None, :]).any(axis=2).mean()
            return float(recall), float(strict)

        def convert(result):
            return result[1][0] + 1 if arm == "faiss" else [h.id for h in result]

        def search(handle, i):
            return handle.search(single[i], 10) if arm == "faiss" else handle.search(vectors[i], k=10)

        scores = {}

        def recall(ef):
            if ef not in scores:
                if arm == "faiss":
                    index.hnsw.efSearch = ef
                    ids = index.search(q[train], 10)[1] + 1
                else:
                    with db.read_session(ef=ef, reorder_graph=True) as r:
                        ids = np.array([[h.id for h in row] for row in r.search_batch(q[train], k=10)])
                scores[ef] = min(score(ids, train))
            return scores[ef]

        settings, sessions, expected = {}, {}, {}
        for target, floor in FLOORS.items():
            low, high = 9, 128
            while recall(high) < floor:
                high *= 2
                check(high <= 4096, "unreachable recall")
            while high - low > 1:
                mid = (high + low) // 2
                if recall(mid) >= floor:
                    high = mid
                else:
                    low = mid
            check(recall(low) < floor <= recall(high), "invalid calibration")
            if arm == "faiss":
                index.hnsw.efSearch = high
                handles = [index] * 8
            else:
                handles = [stack.enter_context(db.read_session(ef=high, reorder_graph=True)) for _ in CPUS]
            ids = np.array([convert(search(handles[0], i)) for i in range(2048, 4096)], dtype="<i8")
            actual, strict = score(ids, test)
            settings[target] = dict(ef=high, floor=floor, previous=recall(low), train=recall(high),
                                    recall=actual, strict=strict,
                                    digest=hashlib.sha256(ids.tobytes()).hexdigest())
            check(min(actual, strict) >= target/100, (arm, target, settings[target]))
            sessions[target], expected[target] = handles, ids
        send(arm=arm, version=version, settings=settings, scores=scores)
        gc.disable()

        def lane(slot):
            pin(CPUS[slot])
            if arm == "faiss":
                faiss.omp_set_num_threads(1)
            r = sessions[target][slot]
            tasks = order[slot::concurrency]
            times = []
            if verify:
                out = np.array([convert(search(r, i)) for i in tasks])
                check(np.array_equal(out, expected[target][np.array(tasks)-2048]), "concurrent ranking")
            else:
                for i in tasks[:16]:
                    search(r, i)
            barrier.wait(timeout=120)
            start = clock()
            for i in tasks:
                before = clock()
                search(r, i)
                times.append(clock()-before)
            end = clock()
            return start, end, times

        with ThreadPoolExecutor(8) as pool:
            for line in sys.stdin:
                target, concurrency, trial = map(int, line.split())
                verify = trial == -2
                if arm == "faiss":
                    index.hnsw.efSearch = settings[target]["ef"]
                order = np.random.default_rng(3060+trial).permutation(2048).tolist()
                order = [i+2048 for i in order]
                barrier = threading.Barrier(concurrency)
                rows = list(pool.map(lane, range(concurrency)))
                duration = max(row[1] for row in rows) - min(row[0] for row in rows)
                lat = np.array([t for _, _, ts in rows for t in ts])/1000
                check(len(lat) == 2048, "incomplete window")
                p50, p95, p99 = np.percentile(lat, [50, 95, 99])
                send(arm=arm, size=size, target=target, readers=concurrency, trial=trial,
                     qps=len(lat)*1e9/duration, p50_us=p50, p95_us=p95, p99_us=p99)


def run(size):
    check(os.sched_getaffinity(0) == set(CPUS), "taskset")
    siblings = [Path(f"/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list").read_text().strip()
                for i in CPUS]
    check(len(set(siblings)) == 8, "SMT overlap")
    check(LIBC.prctl(62, 1, 0, 0, 0) == 0, "cannot create private core group")
    core_group = cookie()
    os.environ["CORE_KEY"] = str(core_group)
    limits = {f: (CG / f).read_text().strip() for f in ("memory.min","memory.max","memory.swap.max")}
    check(limits == {"memory.min": str(8 << 30), "memory.max": str(64 << 30), "memory.swap.max": "0"}, limits)
    send(event="start", size=size, cpus=CPUS, siblings=siblings, private_core_group=bool(core_group),
         limits=limits, snapshot=snapshot())
    children = {}
    try:
        for arm in ARMS:
            env = dict(os.environ, PYTHONPATH=str(Path(arm, "python").resolve()) if arm != "faiss" else "")
            children[arm] = subprocess.Popen([sys.executable, "-u", __file__, str(size), arm],
                                             env=env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        settings = {}
        for arm, proc in children.items():
            message = proc.stdout.readline()
            check(message, f"{arm} calibration failed, see stderr")
            cfg = json.loads(message)
            send(event="calibrated", size=size, **cfg)
            settings[arm] = cfg["settings"]
        check(settings["old"] == settings["new"], "v0.1.7 / candidate ranking disagreement")
        orders = list(itertools.permutations(ARMS))
        for concurrency in (1,4,8):
            for target in FLOORS:
                for trial in range(-2, ROUNDS):
                    for arm in orders[trial % 6]:
                        proc = children[arm]
                        before = snapshot()
                        print(target, concurrency, trial, file=proc.stdin, flush=True)
                        message = proc.stdout.readline()
                        check(message, f"{arm} window failed, see stderr")
                        row = json.loads(message)
                        after = snapshot()
                        check(after["throttled"] == after["maximum"] == after["swap"] == 0, after)
                        send(event="window", pressure=(after["full"]-before["full"])/
                             (after["wall"]-before["wall"]), **row)
        for proc in children.values():
            proc.stdin.close()
            check(proc.wait(timeout=90) == 0, "worker failed")
        send(event="complete", size=size, snapshot=snapshot())
    finally:
        for proc in children.values():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        worker(int(sys.argv[1]), sys.argv[2])
    else:
        run(int(sys.argv[1]))
