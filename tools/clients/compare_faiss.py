"""One-core Python API comparison for the 50k DEEP fixture in docs/paired-soak.md.

Run from the directory containing data/, old/python and new/python with NumPy
and faiss-cpu installed. The two SDK builds run in separate interpreters.
"""
import argparse
from array import array
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from time import perf_counter_ns

import numpy as np

DATA = Path("data")
TARGETS = {34: .95, 96: .99}
ROWS = 2048
BATCH = 32


def audit(ids, truth):
    if ids.shape != truth.shape or (ids < 1).any() or (ids > 50000).any():
        raise ValueError("Invalid top ten")
    if (np.diff(np.sort(ids, axis=1), axis=1) == 0).any():
        raise ValueError("Repeated ID")
    return float((ids[:, :, None] == truth[:, None, :]).any(axis=2).mean())


def calibration(queries, truth):
    if "--held-out" in sys.argv:
        return (np.fromfile(DATA / "varied.bin", "<f4").reshape(ROWS, 96),
                np.fromfile(DATA / "exact.bin", "<u4").reshape(ROWS, 10))
    return queries, truth


def tune(recall, target):
    # Freeze the safety margins before the separate evaluation. A held-out
    # miss fails the run instead of moving the goalposts on the test queries.
    floor = target
    if "--held-out" in sys.argv:
        floor += .003 if target == .95 else .0015
    lo, hi = 0, 256
    while hi - lo > 1:
        mid = (hi + lo) // 2
        if recall(mid) >= floor:
            hi = mid
        else:
            lo = mid
    previous, score = recall(hi - 1), recall(hi)
    if not previous < floor <= score:
        raise ValueError("Failed calibration")
    return dict(ef=hi, previous_recall=previous, calibration=score, floor=floor)


def faiss_worker(queries, truth):
    import faiss

    faiss.omp_set_num_threads(1)
    base = np.fromfile(DATA / "base", "<f4").reshape(50000, 96)
    # Confirm indexing and point identity before converting Faiss offsets to IDs.
    rows = np.fromfile(DATA / "small.vdb", dtype=[("id", "<u8"), ("tag", "<u4"),
                       ("v", "<f4", 96), ("crc", "<u4")], offset=16)
    assert np.array_equal(rows["v"], base)
    assert np.array_equal(rows["id"], np.arange(1, 50001))
    index = faiss.IndexHNSWFlat(96, 12)
    index.hnsw.efConstruction = 96
    index.add(base)
    single = [q.reshape(1, -1) for q in queries]
    batches = list(queries.reshape(-1, BATCH, 96))

    train, train_truth = calibration(queries, truth)
    def recall(ef):
        index.hnsw.efSearch = ef
        return audit(index.search(train, 10)[1] + 1, train_truth)

    settings = {key: tune(recall, target) for key, target in TARGETS.items()}
    for key, target in TARGETS.items():
        index.hnsw.efSearch = settings[key]["ef"]
        actual = audit(index.search(queries, 10)[1] + 1, truth)
        if actual < target:
            raise ValueError(f"Faiss recall {actual} below {target}")
        ids = np.concatenate([index.search(q, 10)[1] for q in single]) + 1
        assert audit(ids, truth) == actual
        assert np.array_equal(ids, np.concatenate([index.search(b, 10)[1] for b in batches]) + 1)
        settings[key]["recall"] = actual
    print(json.dumps(dict(version=faiss.__version__, options=faiss.get_compile_options(),
                          settings=settings)), flush=True)
    for line in sys.stdin:
        key, mode = line.split()
        index.hnsw.efSearch = settings[int(key)]["ef"]
        blocks = single if mode == "single" else batches
        start = perf_counter_ns()
        for block in blocks:
            index.search(block, 10)
        print(ROWS * 1e9 / (perf_counter_ns() - start), flush=True)


def sdk_worker(queries, truth, candidate):
    from vector_db import VectorDB

    vectors = [array("f", q) for q in queries]
    batches = list(queries.reshape(-1, BATCH, 96))
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / "small.vdb"
        for suffix in ("", ".hnsw"):
            shutil.copyfile(DATA / (path.name + suffix), str(path) + suffix)
        db = stack.enter_context(VectorDB.open(path))
        assert db._native and db.info.records == 50000
        train, train_truth = calibration(queries, truth)
        def recall(ef):
            with db.read_session(ef=ef, reorder_graph=True) as reader:
                ids = [[h.id for h in row] for block in train.reshape(-1, BATCH, 96)
                       for row in reader.search_batch(block, k=10)]
                return audit(np.array(ids), train_truth)

        settings = {key: (tune(recall, target) if "--held-out" in sys.argv else dict(ef=key))
                    for key, target in TARGETS.items()}
        readers = {}
        for key, target in TARGETS.items():
            reader = stack.enter_context(db.read_session(ef=settings[key]["ef"], reorder_graph=True))
            readers[key] = reader
            hits = [reader.search(q, k=10) for q in vectors]
            if candidate or "--held-out" in sys.argv:
                assert hits == [row for b in batches for row in reader.search_batch(b, k=10)]
            actual = audit(np.array([[h.id for h in row] for row in hits]), truth)
            if actual < target:
                raise ValueError(f"SDK recall {actual} below {target}")
            digest = hashlib.sha256()
            for row in hits:
                for h in row:
                    digest.update(struct.pack("<Qd", h.id, h.squared_distance))
            settings[key].update(recall=actual, digest=digest.hexdigest())
        print(json.dumps(settings), flush=True)
        for line in sys.stdin:
            key, mode = line.split()
            reader = readers[int(key)]
            start = perf_counter_ns()
            if mode == "single":
                for q in vectors:
                    reader.search(q, k=10)
            else:
                for block in batches:
                    reader.search_batch(block, k=10)
            print(ROWS * 1e9 / (perf_counter_ns() - start), flush=True)


def compare(rounds):
    with ExitStack() as stack:
        workers, audits = {}, {}
        for name in ("old", "new", "faiss"):
            env = dict(os.environ, PYTHONPATH=str(Path(name, "python").resolve()))
            worker = stack.enter_context(subprocess.Popen([sys.executable, __file__, name, *sys.argv[1:]],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env))
            stack.callback(worker.stdin.close)
            workers[name] = worker
            audits[name] = json.loads(worker.stdout.readline())
        assert audits["old"] == audits["new"]
        print(json.dumps(dict(audits=audits)), flush=True)
        modes = [("old", "single"), ("new", "single"), ("faiss", "single"),
                 ("new", "batch"), ("faiss", "batch")]
        if "--held-out" in sys.argv:
            modes.insert(3, ("old", "batch"))
        for i in range(-2, rounds):
            for ef in (list(TARGETS) if i % 2 == 0 else list(reversed(TARGETS))):
                offset = i % len(modes)
                order = modes[offset:] + modes[:offset]
                row = dict(round=i, ef=ef)
                for name, mode in order if i % 2 else reversed(order):
                    worker = workers[name]
                    print(ef, mode, file=worker.stdin, flush=True)
                    row[name + "_" + mode] = float(worker.stdout.readline())
                if i >= 0:
                    print(json.dumps(row), flush=True)
    assert all(w.returncode == 0 for w in workers.values())


if __name__ == "__main__":
    if not __debug__ or len(os.sched_getaffinity(0)) != 1:
        raise RuntimeError("Pin one CPU and enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--held-out", action="store_true")
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("worker", nargs="?", choices=("old", "new", "faiss"))
    args = parser.parse_args()
    if args.rounds <= 0:
        parser.error("rounds must be positive")
    if not args.worker:
        compare(args.rounds)
    else:
        queries = np.fromfile(DATA / "varied.bin", "<f4").reshape(ROWS, 96)
        truth = np.fromfile(DATA / "exact.bin", "<u4").reshape(ROWS, 10)
        if "--held-out" in sys.argv:
            train = {q.tobytes() for q in queries}
            queries = np.fromfile(DATA / "heldout.bin", "<f4").reshape(ROWS, 96)
            truth = np.fromfile(DATA / "heldout-exact.bin", "<u4").reshape(ROWS, 10)
            if any(q.tobytes() in train for q in queries):
                raise ValueError("Evaluation and calibration overlap")
        if args.worker == "faiss":
            faiss_worker(queries, truth)
        else:
            sdk_worker(queries, truth, args.worker == "new")
