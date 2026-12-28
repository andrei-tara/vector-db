"""Linux DEEP mixed comparisons. Run from a fresh, private scratch workspace."""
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
import resource
import subprocess
import sys
import threading
from time import perf_counter_ns as clock

import numpy as np

from scale_readers import CG, CPUS, D, LIBC, check, cookie, pin, send

ARMS = ("old", "new", "faiss")
WRITER = CPUS[-1] + 1
ROUNDS = 12
BATCH = 4
PRIME = 31
REFERENCE = Path(__file__).resolve().parents[1] / "results/v0.1.8/linux-x64-search"
DTYPE = np.dtype([("id", "<u8"), ("tag", "<u4"), ("v", "<f4", 96), ("crc", "<u4")])


def digest(path, length=None):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        while length is None or length:
            buf = stream.read(2**20 if length is None else min(length, 2**20))
            if not buf:
                check(length is None, "short database")
                break
            h.update(buf)
            if length is not None:
                length -= len(buf)
    return h.hexdigest()


def inputs(size):
    data = np.load(D / f"{size}m-final.npz")
    ids = data["ids"]
    public = np.fromfile(D / "query.public.10K.fbin", "<f4", offset=8).reshape(-1, 96)
    check(len(set(ids)) == 4096 and np.array_equal(public[ids], data["q"]), "query split")
    extra = np.setdiff1d(np.arange(len(public)), ids)
    return data["q"][2048:], data["truth"][2048:], public[extra[:2049]].copy()


def files(size, arm):
    name = "1m" if size == 1 else "deep-10m"
    return D / (name + ".vdb"), Path("scratch") / arm / (name + ".vdb")


def validate_copy(source, output):
    check(output.is_file() and not output.is_symlink() and output.stat().st_nlink == 1 and
          output.resolve().is_relative_to(Path("scratch").resolve()) and
          not output.samefile(source) and output.stat().st_size == source.stat().st_size,
          "expected an independent, fresh database copy")


def reopen(size, arm):
    from vector_db import VectorDB, VectorDBError
    _, _, extra = inputs(size)
    n = size * 1_000_000
    source, path = files(size, arm)
    with VectorDB.open(path) as db:
        with db.read_session() as exact:
            check(exact.info.records == n + len(extra), "reopen count")
        try:
            db.add(n + 1, extra[0])
        except VectorDBError:
            pass
        else:
            raise ValueError("duplicate accepted")
    frames = np.memmap(path, mode="r", offset=16, dtype=DTYPE)
    check(len(frames) == n + len(extra) and np.array_equal(frames[n:]["v"], extra)
          and np.array_equal(frames[n:]["id"], np.arange(n+1, n+len(extra)+1))
          and np.all(frames[n:]["tag"] == 0), "reopen payload")
    expected = {name: h for h, name in (line.split() for line in
                (REFERENCE.parent / "linux-x64/inputs.sha256").read_text().splitlines())}
    check(digest(path, source.stat().st_size) == expected[str(source)], "base record changed")
    send(event="reopen", arm=arm, rows=len(frames), log_sha256=digest(path))


def worker(size, arm):
    from vector_db import VectorDB
    pin(WRITER)
    q, truth, extra = inputs(size)
    n = size * 1_000_000
    source, path = files(size, arm)
    validate_copy(source, path)
    db = VectorDB(path)
    check(db._native, "native SDK required")
    is_faiss = arm == "faiss"
    build = "old" if is_faiss else arm
    lib = Path(build, "python/vector_db/libvector_db.so.1")
    check(lib.resolve().is_relative_to(Path(build).resolve()) and
          Path(db._native.__file__).resolve().parent == lib.resolve().parent, "SDK path")
    reference = next(row for row in map(json.loads, (REFERENCE / f"{size}m.jsonl").read_text().splitlines())
                     if row["event"] == "calibrated" and row["arm"] == ("faiss" if is_faiss else "new"))
    widths = {int(k): v["ef"] for k, v in reference["settings"].items()}
    sessions, audits = {}, {}
    with ExitStack() as stack:
        stack.callback(db.close_writer)
        if is_faiss:
            import faiss
            faiss.omp_set_num_threads(1)
            index = faiss.read_index(str(source.with_suffix(".faiss")))
            check(index.ntotal == n and index.d == 96 and faiss.__version__ == reference["version"],
                  "unexpected Faiss fixture")
            queries = [row.reshape(1, 96) for row in q]
        else:
            queries = list(map(lambda row: array("f", row), q))

        def search(reader, i):
            if is_faiss:
                return index.search(queries[i], 10)
            return reader.search(queries[i], k=10)

        def ids(result):
            return result[1][0]+1 if is_faiss else [hit.id for hit in result]

        for target, ef in widths.items():
            if is_faiss:
                index.hnsw.efSearch = ef
                readers = [index]*8
            else:
                readers = [stack.enter_context(db.read_session(ef=ef, reorder_graph=True)) for _ in CPUS]
                check(all(r.info.records == n for r in readers), "wrong snapshot")
            sessions[target] = readers
            ranked = np.array([ids(search(readers[0], i)) for i in range(2048)], dtype="<i8")
            strict = float((ranked[:, :, None] == truth[:, None, :]).any(axis=2).mean())
            key = hashlib.sha256(ranked.tobytes()).hexdigest()
            check(key == reference["settings"][str(target)]["digest"] and strict >= target/100,
                  f"rank or recall mismatch at {target}")
            audits[target] = dict(ef=ef, strict=strict, digest=key)
        written = 0

        def append(count):
            nonlocal written
            start = clock()
            db.add_batch(range(n+written+1, n+written+count+1), extra[written:written+count])
            end = clock()
            written += count
            return start, end

        start, end = append(PRIME)
        send(event="ready", arm=arm, native=digest(lib), audit=audits,
             prime_ms=(end-start)/1e6, faiss=faiss.__version__ if is_faiss else None)
        gc.disable()

        def lane(slot):
            pin(CPUS[slot])
            if is_faiss:
                faiss.omp_set_num_threads(1)
            reader = sessions[target][slot]
            tasks = order[slot::readers]
            for i in tasks[:16]:
                search(reader, i)
            times = []
            section = len(tasks)//8
            gate.wait(timeout=90)
            begin = clock()
            for j, i in enumerate(tasks):
                if slot == 0 and j and j % section == 0:
                    signals[j//section-1].set()
                t = clock()
                result = search(reader, i)
                times.append(clock()-t)
                if trial == -1:
                    # Warm-up only. Concurrent readers must retain their original view.
                    warm_ids[i] = ids(result)
            return begin, clock(), times

        def writer():
            pin(WRITER)
            gate.wait(timeout=90)
            stamps = []
            for signal in signals:
                check(signal.wait(timeout=90), "writer stalled")
                stamps.append(append(BATCH))
            return stamps

        with ThreadPoolExecutor(9) as pool:
            for line in sys.stdin:
                if line.strip() == "refresh":
                    break
                target, readers, trial = map(int, line.split())
                if is_faiss:
                    index.hnsw.efSearch = widths[target]
                order = np.random.default_rng(3060+trial).permutation(2048).tolist()
                warm_ids = np.empty((2048, 10), dtype="<i8")
                signals = [threading.Event() for _ in range(7)]
                gate = threading.Barrier(readers + (trial >= 0))
                if trial >= 0:
                    job = pool.submit(writer)
                rows = list(pool.map(lane, range(readers)))
                if trial < 0:
                    check(hashlib.sha256(warm_ids.tobytes()).hexdigest() == audits[target]["digest"],
                          "concurrent snapshot ranking")
                    send(event="warm", arm=arm, readers=readers, target=target)
                    continue
                stamps = job.result()
                begin, finish = min(r[0] for r in rows), max(r[1] for r in rows)
                latency = np.array([t for _, _, times in rows for t in times])/1e3
                check(len(latency) == 2048 and written <= 2047, "wrong workload")
                if not is_faiss:
                    check(all(r.info.records == n for r in sessions[target][:readers]), "unpinned")
                elapsed = max(finish, stamps[-1][1]) - begin
                ack = sum(begin <= a < b <= finish for a, b in stamps)
                check(ack > 0, "no concurrent acknowledgement")
                send(event="window", arm=arm, target=target, readers=readers, trial=trial,
                     queries=len(latency), qps=2048e9/elapsed, rows_s=7*BATCH*1e9/elapsed,
                     p95_us=float(np.percentile(latency, 95)), p99_us=float(np.percentile(latency, 99)),
                     sync_us=[(b-a)/1e3 for a, b in stamps], overlap=ack, added=written)
        check(written == 2047, "incomplete workload")
        for goal in (2047, 2048, 2049):
            if goal > written:
                _, end = append(1)
            else:
                end = stamps[-1][1]
            start = clock()
            if is_faiss:
                # All searches have stopped. Incorporate the durable tail in this private index.
                index.add(extra[index.ntotal-n:goal])
                check(index.ntotal == n+goal, "Faiss refresh count")
                index.hnsw.efSearch = widths[99]
                hit = int(index.search(extra[goal-1:goal], 1)[1][0, 0])+1
            else:
                primary = sessions[99][0]
                check(primary.refresh().records == n+goal, "refresh count")
                hit = primary.search(extra[goal-1], k=1)[0].id
            visible = clock()
            check(hit == n+goal, "new ID missing after refresh")
            if not is_faiss:
                for group in sessions.values():
                    for r in group:
                        if r is not primary:
                            check(r.refresh().records == n+goal, "peer refresh")
            send(event="refresh", arm=arm, added=goal, refresh_ms=(visible-start)/1e6,
                 since_ack_ms=(visible-end)/1e6, peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        send(event="finished", arm=arm)


def limits():
    values = {}
    for name in ("memory.min", "memory.max", "memory.swap.max"):
        values[name] = int((CG / name).read_text())
    check(values == {"memory.min": 8 << 30, "memory.max": 96 << 30, "memory.swap.max": 0},
          "memory limits")
    return values


def snapshot():
    mem = dict(line.split() for line in (CG / "memory.events").read_text().splitlines())
    check(int(mem["max"]) == int(mem["oom"]) == int((CG / "memory.swap.current").read_text()) == 0,
          "memory pressure or swap")
    full = (CG / "cpu.pressure").read_text().splitlines()[1].split("total=")[1]
    return int(full), clock()//1000


def quotas():
    counters = []
    for parent in (CG, *CG.parents):
        upper = parent / "cpu.max"
        if upper.exists():
            check(upper.read_text().split()[0] == "max", "CPU quota")
        stats = dict(row.split() for row in (parent / "cpu.stat").read_text().splitlines())
        counters.append(int(stats["nr_throttled"]) if "nr_throttled" in stats else None)
        if parent == Path("/sys/fs/cgroup"):
            break
    check(any(c is not None for c in counters), "no quota accounting")
    return counters


def run(size):
    cpus = [*CPUS, WRITER]
    check(size in (1, 10) and os.sched_getaffinity(0) == set(cpus), "taskset or scale")
    siblings = [Path(f"/sys/devices/system/cpu/cpu{i}/topology/thread_siblings_list").read_text().strip()
                for i in cpus]
    check(len(set(siblings)) == len(cpus), "SMT overlap")
    check(LIBC.prctl(62, 1, 0, 0, 0) == 0, "private core group")
    os.environ["CORE_KEY"] = str(cookie())
    before = quotas()
    snapshot()
    send(event="start", size=size, cpus=cpus, siblings=siblings, limits=limits(), core_group=True,
         quota_observed=[x is not None for x in before])
    children = {}
    envs = {}
    try:
        def receive(arm, event):
            line = children[arm].stdout.readline()
            check(line, f"lost {arm} during {event}")
            row = json.loads(line)
            check((row["arm"], row["event"]) == (arm, event), "out of order")
            return row

        audits = {}
        for arm in ARMS:
            build = "old" if arm == "faiss" else arm
            envs[arm] = dict(os.environ, PYTHONPATH=str(Path(build, "python").resolve()))
            children[arm] = subprocess.Popen([sys.executable, "-Bu", __file__, str(size), arm],
                                             env=envs[arm], text=True, stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE)
            cfg = receive(arm, "ready")
            send(**cfg)
            audits[arm] = cfg["audit"]
        check(audits["old"] == audits["new"], "rank disagreement")
        orders = list(itertools.permutations(ARMS))
        for readers, target in itertools.product((1, 4, 8), (95, 99)):
            for trial in range(-1, ROUNDS):
                for arm in orders[trial % 6]:
                    pressure, start = snapshot()
                    print(target, readers, trial, file=children[arm].stdin, flush=True)
                    result = receive(arm, "warm" if trial < 0 else "window")
                    full, end = snapshot()
                    send(pressure=(full-pressure)/(end-start), **result)
        for arm, child in children.items():
            print("refresh", file=child.stdin, flush=True)
            for _ in range(3):
                send(**receive(arm, "refresh"))
            receive(arm, "finished")
            child.stdin.close()
            check(child.wait(timeout=120) == 0, "worker exit")
    finally:
        for child in children.values():
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
    hashes = set()
    for arm in ARMS:
        audit = json.loads(subprocess.check_output([sys.executable, "-B", __file__, str(size), arm, "reopen"],
                                                  env=envs[arm], text=True))
        hashes.add(audit["log_sha256"])
        send(**audit)
    check(len(hashes) == 1 and quotas() == before, "log mismatch or throttling")
    snapshot()
    send(event="complete", size=size, peak_bytes=int((CG / "memory.peak").read_text()),
         throttle_delta=[0 if x is not None else None for x in before], swap=0, memory_hits=0)


if __name__ == "__main__":
    size = int(sys.argv[1])
    if len(sys.argv) == 2:
        run(size)
    elif len(sys.argv) == 3:
        worker(size, sys.argv[2])
    else:
        reopen(size, sys.argv[2])
