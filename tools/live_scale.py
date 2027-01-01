"""Run isolated DEEP live refresh and fixed-work post-refresh search on Linux."""
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import gc
import hashlib
import itertools
import json
import os
import resource
from pathlib import Path
import subprocess
import sys
import threading
from time import perf_counter_ns as clock, sleep

import numpy as np

from benchmark_sdk import verify_linux_engine
from check_mixed_reopen import expanded_truth
from mixed_scale import (ARMS, DTYPE, REFERENCE, WRITER, files, inputs, limits,
                         quotas, reopen, snapshot, validate_copy)
from scale_readers import CG, CPUS, LIBC, check, cookie, pin, send

REFRESH = WRITER + 1
# Each goal is followed by a single synced row racing the refresh.
CASES = [(1, 95, 31), (1, 99, 63), (4, 95, 95), (4, 99, 127),
         (8, 95, 2046), (8, 99, 2048)]
ROUNDS = 12


def worker(size, arm):
    from vector_db import VectorDB
    # The optional extra physical core belongs only to the controller
    # and its validation helper. Use the same mask for every engine.
    allowed = os.sched_getaffinity(0)
    pin(REFRESH)
    controllers = {REFRESH, REFRESH+1} & allowed
    os.sched_setaffinity(0, controllers)
    check(os.sched_getaffinity(0) == controllers, "controller affinity")
    q, truth, extra = inputs(size)
    n = size * 1_000_000
    source, path = files(size, arm)
    validate_copy(source, path)
    base = np.memmap(source, mode="r", offset=16, dtype=DTYPE)["v"]
    db = VectorDB(path)
    is_faiss = arm == "faiss"
    build = "old" if is_faiss else arm
    lib = Path(build, "python/vector_db/libvector_db.so.1")
    check(db._native and lib.resolve().is_relative_to(Path(build).resolve()) and
          Path(db._native.__file__).resolve().parent == lib.resolve().parent, "wrong SDK")
    engine = verify_linux_engine(lib)
    ref = next(row for row in map(json.loads, (REFERENCE / f"{size}m.jsonl").read_text().splitlines())
               if row["event"] == "calibrated" and row["arm"] == ("faiss" if is_faiss else "new"))
    widths = {int(k): v["ef"] for k, v in ref["settings"].items()}
    with ExitStack() as stack:
        stack.callback(db.close_writer)
        active = None
        if is_faiss:
            import faiss
            faiss.omp_set_num_threads(1)
            active = faiss.read_index(str(source.with_suffix(".faiss")))
            check(active.ntotal == n and active.d == 96 and faiss.__version__ == ref["version"],
                  "Faiss fixture")
            queries = [row.reshape(1, 96) for row in q]
        else:
            sessions = {target: [stack.enter_context(db.read_session(ef=ef, reorder_graph=True))
                                 for _ in range(len(CPUS)+1)] for target, ef in widths.items()}
            queries = [array("f", row) for row in q]

        def audit(target, added):
            if is_faiss:
                active.hnsw.efSearch = widths[target]
                ranks = active.search(q, 10)[1] + 1
            else:
                r = sessions[target][0]
                check(r.info.records == n+added, "wrong generation")
                ranks = np.array([[h.id for h in row] for row in r.search_batch(q, k=10)])
            expected = expanded_truth(base, q, truth, extra[:added])[0] if added else truth
            strict = float((ranks[:, :, None] == expected[:, None, :]).any(axis=2).mean())
            check(strict >= target/100 and ranks.min() >= 1 and ranks.max() <= n+added and
                  np.all(np.diff(np.sort(ranks, axis=1), axis=1) > 0), "recall or IDs")
            key = hashlib.sha256(ranks.astype("<i8").tobytes()).hexdigest()
            if not added:
                check(key == ref["settings"][str(target)]["digest"], "initial ranking")
            return dict(ef=widths[target], strict=strict, digest=key)

        def append(start, stop):
            begin = clock()
            db.add_batch(range(n+start+1, n+stop+1), extra[start:stop])
            return begin, clock()

        def probe():
            pin(WRITER)
            check(started.wait(90), "refresh did not start")
            sleep(.010)
            return append(goal, goal+1)

        def lane(slot):
            pin(CPUS[slot])
            if is_faiss:
                faiss.omp_set_num_threads(1)
                reader = active

                def query(i):
                    reader.search(queries[i], 10)
            else:
                reader = sessions[target][slot]

                def query(i):
                    reader.search(queries[i], k=10)
            tasks = order[slot::readers]
            for i in tasks[:16]:
                query(i)
            times = []
            barrier.wait(90)
            begin = clock()
            for i in itertools.cycle(tasks) if live else tasks:
                if live and done.is_set():
                    break
                t = clock()
                query(i)
                times.append(clock()-t)
            end = clock()
            count = reader.ntotal if is_faiss else reader.info.records
            check(times and count == n+current, "reader moved during search")
            return begin, end, times

        def advance(index, stop):
            if is_faiss:
                # Never add to an index being searched. Retain the first clone
                # for the second insertion while readers still use the original.
                if index is active:
                    index = faiss.clone_index(index)
                index.add(extra[index.ntotal-n:stop])
                check(index.ntotal == n+stop, "Faiss refresh")
                hit = int(index.search(extra[stop-1:stop], 1)[1][0, 0])+1
            else:
                check(index.refresh().records == n+stop, "wrong refresh cut")
                hit = index.search(extra[stop-1], k=1)[0].id
            check(hit == n+stop, "new ID missing")
            return index, clock()

        def measure():
            nonlocal active
            jobs = [pool.submit(lane, slot) for slot in range(readers)]
            stats = {}
            try:
                if live:
                    pending = pool.submit(probe)
                    index = active if is_faiss else sessions[target][-1]
                barrier.wait(90)
                if live:
                    a, ack = append(current, goal)
                    begin = clock()
                    started.set()
                    index, first = advance(index, goal)
                    w, end = pending.result(timeout=120)
                    check(begin < w < first, "write missed refresh")
                    catch = clock()
                    index, last = advance(index, goal+1)
                    stats = dict(seed_ms=(ack-a)/1e6, refresh_ms=(first-begin)/1e6,
                                 visible_ms=(first-ack)/1e6, offset_ms=(w-begin)/1e6,
                                 writer_ms=(end-w)/1e6, catchup_ms=(last-catch)/1e6,
                                 probe_visible_ms=(last-end)/1e6, ack_before_visible=end < first)
            finally:
                done.set()
            runs = [job.result() for job in jobs]
            elapsed = max(r[1] for r in runs) - min(r[0] for r in runs)
            times = [t for r in runs for t in r[2]]
            if live:
                # Kernel process high-water mark, including any transient
                # third generation during catch-up. Sample outside timing.
                stats["peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
                switch = clock()
                if is_faiss:
                    active = index
                else:
                    for group in sessions.values():
                        for reader in group:
                            check(reader.refresh().records == n+goal+1, "peer failed to adopt")
                stats["adopt_ms"] = (clock()-switch)/1e6
            return dict(queries=len(times), qps=len(times)*1e9/elapsed,
                        p95_us=float(np.percentile(times, 95)/1000), p99_us=float(np.percentile(times, 99)/1000),
                        **stats)

        pool = stack.enter_context(ThreadPoolExecutor(len(CPUS)+1))
        send(event="ready", arm=arm, native=engine, audit={t: audit(t, 0) for t in widths},
             faiss=faiss.__version__ if is_faiss else None, controllers=sorted(controllers),
             initial_rss_peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024)
        current = 0
        gc.disable()
        for line in sys.stdin:
            case, trial = map(int, line.split())
            readers, target, goal = CASES[case]
            live = trial < 0
            check(current < goal if live else current == goal+1, "generation order")
            if is_faiss:
                active.hnsw.efSearch = widths[target]
            order = np.random.default_rng(3060+trial).permutation(len(q)).tolist()
            barrier = threading.Barrier(readers+1)
            started, done = threading.Event(), threading.Event()
            pressure, begin = snapshot()
            result = measure()
            full, end = snapshot()
            send(event="live" if live else "steady", arm=arm, case=case, trial=trial, readers=readers,
                 target=target, goal=goal, pressure=(full-pressure)/(end-begin), **result)
            if live:
                current = goal + 1
                targets = widths if current == len(extra) else [target]
                send(event="audit", arm=arm, case=case, added=current,
                     audit={t: audit(t, current) for t in targets})
        check(current == len(extra), "incomplete workload")


def run(size):
    cpus = [*CPUS, WRITER, REFRESH]
    if REFRESH+1 in os.sched_getaffinity(0):
        cpus.append(REFRESH+1)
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
    children, envs, audits = {}, {}, {}

    def receive(arm, event):
        line = children[arm].stdout.readline()
        check(line, f"lost {arm} during {event}")
        row = json.loads(line)
        check((row["arm"], row["event"]) == (arm, event), "out of order")
        send(**row)
        if "audit" in row:
            audits[arm] = row["audit"]

    try:
        for arm in ARMS:
            build = "old" if arm == "faiss" else arm
            envs[arm] = dict(os.environ, PYTHONPATH=str(Path(build, "python").resolve()))
            children[arm] = subprocess.Popen([sys.executable, "-Bu", __file__, str(size), arm],
                                             env=envs[arm], text=True, stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE)
            receive(arm, "ready")
        check(audits["old"] == audits["new"], "initial ranking disagreement")
        orders = list(itertools.permutations(ARMS))
        for case in range(len(CASES)):
            rounds = 36 if size == 10 and CASES[case][0] == 8 else ROUNDS
            for trial in range(-1, rounds):
                for arm in orders[(case+trial+1) % len(orders)]:
                    print(case, trial, file=children[arm].stdin, flush=True)
                    if trial < 0:
                        receive(arm, "live")
                        receive(arm, "audit")
                    else:
                        receive(arm, "steady")
                check(audits["old"] == audits["new"], "post-refresh ranking disagreement")
        for child in children.values():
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
