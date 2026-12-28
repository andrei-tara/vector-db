"""Time the large visit table and wide SIMD shortlist against the release SDK."""
from array import array
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
from time import perf_counter_ns as clock

if __package__:
    from .check_performance import regression
else:
    from check_performance import regression

ROWS, QUERIES, WIDTH, PAIRS = 70000, 1536, 394, 12


def worker(directory, build):
    from vector_db import VectorDB
    import vector_db
    if not Path(vector_db.__file__).resolve().is_relative_to(build):
        raise RuntimeError("SDK import from wrong build")
    if not directory.exists():
        from perf_fixture import generate
        generate(directory, ROWS, QUERIES)
    queries = [array('f', row) for row in struct.iter_unpack('<96f', (directory/'varied.bin').read_bytes())]
    truth = list(struct.iter_unpack('<10I', (directory/'exact.bin').read_bytes()))
    if len(queries) != QUERIES or len(truth) != QUERIES:
        raise ValueError("Incomplete fixture")
    with VectorDB.open(directory/'small.vdb') as db, db.read_session(ef=WIDTH, reorder_graph=True) as r:
        if not db._native or r.info.records != ROWS:
            raise RuntimeError("Unexpected SDK or dataset")
        digest, hits = hashlib.sha256(), 0
        for q, expected in zip(queries, truth):
            ids = [hit.id for hit in r.search(q, k=10)]
            if len(set(ids)) != 10:
                raise ValueError("Invalid hits")
            digest.update(struct.pack('<10Q', *ids))
            hits += len(set(ids).intersection(expected))
        print(json.dumps([digest.hexdigest(), hits/(10*QUERIES)]), flush=True)
        for line in sys.stdin:
            order = queries.copy()
            random.Random(int(line)).shuffle(order)
            times = []
            start = clock()
            for q in order:
                before = clock()
                r.search(q, k=10)
                times.append(clock()-before)
            elapsed = clock()-start
            times.sort()
            print(json.dumps([QUERIES*1e9/elapsed, times[math.ceil(.95*QUERIES)-1]/1000,
                              times[math.ceil(.99*QUERIES)-1]/1000]), flush=True)


def assess(audits, samples):
    if (len(audits) != 2 or audits[0] != audits[1] or len(audits[0][0]) != 64
            or not .99 <= audits[0][1] <= 1):
        raise ValueError("Wide search changed rankings or missed 99% recall")
    if len(samples) != PAIRS or any(len(pair) != 2 or any(len(row) != 3 for row in pair)
                                    for pair in samples):
        raise ValueError("Incomplete wide comparison")
    print(f"### {ROWS:,} rows, ef={WIDTH}, recall@10 {audits[0][1]:.3%} vs v0.1.8\n")
    print("| Metric | Median change | Slower pairs | Result |\n|---|---:|---:|---|")
    failures = []
    for i, (metric, limit) in enumerate([("QPS", -.10), ("p95 µs", .15), ("p99 µs", .25)]):
        failures.append(regression(metric, [(a[i], b[i]) for a, b in samples], limit))
    return any(failures)


def compare(directory, builds):
    if directory.exists() or len(builds) != 2 or builds[0].resolve() == builds[1].resolve():
        raise ValueError("Use a fresh fixture and two distinct builds")
    with ExitStack() as stack:
        procs, audits, samples = [], [], []
        for build in builds:
            env = dict(os.environ, PYTHONPATH=str(build.resolve()))
            p = stack.enter_context(subprocess.Popen(
                [sys.executable, __file__, "--worker", str(directory), str(build.resolve())],
                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
            procs.append(p)
            audits.append(json.loads(p.stdout.readline()))
        for trial in range(-2, PAIRS):
            pair = [None, None]
            for slot in (trial % 2, 1 - trial % 2):
                p = procs[slot]
                print(3000 + trial, file=p.stdin, flush=True)
                pair[slot] = json.loads(p.stdout.readline())
            if trial >= 0:
                samples.append(pair)
        for p in procs:
            p.stdin.close()
            if p.wait(timeout=30):
                raise RuntimeError("Wide comparison worker failed")
    return assess(audits, samples)


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit(compare(Path(sys.argv[1]), list(map(Path, sys.argv[2:]))))
