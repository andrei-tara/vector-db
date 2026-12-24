"""One-core Python API comparison for the 50k DEEP fixture in docs/paired-soak.md.

Run from the directory containing data/, old/python and new/python with NumPy
and faiss-cpu installed. The two SDK builds run in separate interpreters.
"""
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

    def recall(ef):
        index.hnsw.efSearch = ef
        return audit(index.search(queries, 10)[1] + 1, truth)

    settings = {}
    for key, target in TARGETS.items():
        lo, hi = 0, 256
        while hi - lo > 1:
            mid = (hi + lo) // 2
            if recall(mid) >= target:
                hi = mid
            else:
                lo = mid
        prev = recall(hi - 1)
        actual = recall(hi)
        assert prev < target <= actual
        ids = np.concatenate([index.search(q, 10)[1] for q in single]) + 1
        assert audit(ids, truth) == actual
        assert np.array_equal(ids, np.concatenate([index.search(b, 10)[1] for b in batches]) + 1)
        settings[key] = dict(ef=hi, recall=actual, previous_recall=prev)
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
        readers, settings = {}, {}
        for ef, target in TARGETS.items():
            reader = stack.enter_context(db.read_session(ef=ef, reorder_graph=True))
            readers[ef] = reader
            hits = [reader.search(q, k=10) for q in vectors]
            if candidate:
                assert hits == [row for b in batches for row in reader.search_batch(b, k=10)]
            actual = audit(np.array([[h.id for h in row] for row in hits]), truth)
            assert actual >= target
            digest = hashlib.sha256()
            for row in hits:
                for h in row:
                    digest.update(struct.pack("<Qd", h.id, h.squared_distance))
            settings[ef] = dict(ef=ef, recall=actual, digest=digest.hexdigest())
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


def compare():
    with ExitStack() as stack:
        workers, audits = {}, {}
        for name in ("old", "new", "faiss"):
            env = dict(os.environ, PYTHONPATH=str(Path(name, "python").resolve()))
            worker = stack.enter_context(subprocess.Popen([sys.executable, __file__, name],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env))
            stack.callback(worker.stdin.close)
            workers[name] = worker
            audits[name] = json.loads(worker.stdout.readline())
        assert audits["old"] == audits["new"]
        print(json.dumps(dict(audits=audits)), flush=True)
        modes = [("old", "single"), ("new", "single"), ("faiss", "single"),
                 ("new", "batch"), ("faiss", "batch")]
        for i in range(-2, 30):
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
    if len(sys.argv) == 1:
        compare()
    else:
        queries = np.fromfile(DATA / "varied.bin", "<f4").reshape(ROWS, 96)
        truth = np.fromfile(DATA / "exact.bin", "<u4").reshape(ROWS, 10)
        if sys.argv[1] == "faiss":
            faiss_worker(queries, truth)
        else:
            sdk_worker(queries, truth, sys.argv[1] == "new")
