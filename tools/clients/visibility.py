"""Write true near neighbors while a second reader queries a pinned snapshot."""
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns as clock


def measure(ef, target):
    from vector_db import VectorDB

    data = Path("data")
    queries = [array("f", q) for q in struct.iter_unpack("<96f", (data / "varied.bin").read_bytes())]
    if len(queries) != 2048 or not __debug__:
        raise ValueError("Use 2,048 queries and enable assertions")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "live.vdb"
        for suffix in ("", ".hnsw"):
            shutil.copyfile(data / ("small.vdb" + suffix), str(path) + suffix)
        with VectorDB.open(path) as db, db.read_session(ef=ef, reorder_graph=True) as reader, \
                db.read_session(ef=ef, reorder_graph=True) as pinned, ThreadPoolExecutor(1) as pool:
            stop, ready = Event(), Event()
            def load():
                # The pinned reader must stay on its original generation.
                count = 0
                while not stop.is_set():
                    hits = pinned.search(queries[count % len(queries)], k=10)
                    assert len(hits) == 10 and all(h.id <= 50000 for h in hits)
                    count += 1
                    ready.set()
                return count

            worker = pool.submit(load)
            try:
                if not ready.wait(10):
                    raise RuntimeError("Pinned reader did not start")
                delays = []
                for start in range(0, 64, 8):
                    ids = range(50001 + start, 50009 + start)
                    rows = queries[start:start + 8]
                    db.add_batch(ids, rows)
                    ack = clock()
                    assert reader.info.records == 50000 + start
                    assert reader.refresh().records == 50008 + start
                    for key, query in zip(ids, rows, strict=True):
                        hits = reader.search(query, k=10)
                        assert any(h.id == key and h.squared_distance == 0 for h in hits)
                    delays.append((clock() - ack) / 1e6)
            finally:
                stop.set()
            background = worker.result()
            durations, found = [], []
            for q in queries:
                start = clock()
                hits = reader.search(q, k=10)
                durations.append((clock() - start) / 1e3)
                found.append({h.id for h in hits})
            durations.sort()
            fds = len(list(Path("/proc/self/fd").iterdir()))
        # Reopen from disk and recompute the complete oracle after all writes.
        with VectorDB.open(path) as reopened, reopened.read_session() as exact:
            assert exact.info.records == 50064
            correct = 0
            for i in range(0, len(queries), 32):
                for j, hits in enumerate(exact.search_batch(queries[i:i + 32], k=10), start=i):
                    if j < 64:
                        assert any(h.id == 50001 + j and h.squared_distance == 0 for h in hits)
                    correct += len(found[j].intersection(h.id for h in hits))
            recall = correct / 20480
            print(json.dumps(dict(ef=ef, recall=recall, rows=50064, background=background,
                                  visibility_ms=delays, p95_us=durations[1945], p99_us=durations[2027],
                                  peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                                  open_fds=fds)), flush=True)
            if recall < target:
                raise ValueError("Recall below target after refresh")


def post_refresh_worker():
    """Separate refresh setup from repeated query timing on the new generation."""
    from vector_db import VectorDB

    data = Path("data")
    queries = [array("f", q) for q in struct.iter_unpack("<96f", (data / "varied.bin").read_bytes())]
    if not __debug__ or len(queries) != 2048:
        raise ValueError("Expected assertions and 2,048 DEEP queries")
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / "updated.vdb"
        for suffix in ("", ".hnsw"):
            shutil.copyfile(data / ("small.vdb" + suffix), str(path) + suffix)
        db = stack.enter_context(VectorDB.open(path))
        readers = {ef: stack.enter_context(db.read_session(ef=ef, reorder_graph=True)) for ef in (34, 96)}
        for start in range(0, 64, 8):
            db.add_batch(range(50001 + start, 50009 + start), queries[start:start + 8])
            for reader in readers.values():
                assert reader.refresh().records == 50008 + start
        with db.read_session() as exact:
            truth = [{h.id for h in row} for row in exact.search_batch(queries, k=10)]
        checks = {}
        for ef, reader in readers.items():
            digest = hashlib.sha256()
            correct = 0
            for i, q in enumerate(queries):
                hits = reader.search(q, k=10)
                assert len(hits) == 10
                correct += len(truth[i].intersection(h.id for h in hits))
                for hit in hits:
                    digest.update(struct.pack("<Qd", hit.id, hit.squared_distance))
            recall = correct / 20480
            assert recall >= (.95 if ef == 34 else .99)
            checks[ef] = dict(recall=recall, digest=digest.hexdigest())
        print(json.dumps(checks), flush=True)
        for line in sys.stdin:
            reader = readers[int(line)]
            samples = []
            start = clock()
            for q in queries:
                t = clock()
                reader.search(q, k=10)
                samples.append(clock() - t)
            qps = len(queries) * 1e9 / (clock() - start)
            samples.sort()
            print(json.dumps(dict(qps=qps, p95_us=samples[1945] / 1e3,
                                  p99_us=samples[2027] / 1e3)), flush=True)


def post_refresh(reverse=False):
    with ExitStack() as stack:
        workers = {}
        for build in (("new", "old") if reverse else ("old", "new")):
            env = dict(os.environ, PYTHONPATH=str(Path(build, "python").resolve()))
            proc = stack.enter_context(subprocess.Popen([sys.executable, __file__, "--worker"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env))
            stack.callback(proc.stdin.close)
            workers[build] = proc
        workers = [workers["old"], workers["new"]]
        audits = [json.loads(proc.stdout.readline()) for proc in workers]
        if audits[0] != audits[1]:
            raise ValueError("Refreshed rankings differ")
        print(json.dumps(dict(audit=audits[0])), flush=True)
        for i in range(-4, 96):
            for ef in ((34, 96) if i % 4 < 2 else (96, 34)):
                row = dict(round=i, ef=ef)
                first = (i + reverse) % 2
                for index in (first, 1 - first):
                    proc = workers[index]
                    print(ef, file=proc.stdin, flush=True)
                    row[("baseline", "candidate")[index]] = json.loads(proc.stdout.readline())
                if i >= 0:
                    print(json.dumps(row), flush=True)
    if any(proc.returncode for proc in workers):
        raise RuntimeError("Post-refresh worker failed")


def paired():
    for i in range(12):
        trials = {}
        for build in (("old", "new") if i % 2 == 0 else ("new", "old")):
            env = dict(os.environ, PYTHONPATH=str(Path(build, "python").resolve()))
            proc = subprocess.run([sys.executable, __file__], env=env, capture_output=True, text=True)
            if proc.returncode:
                raise RuntimeError(proc.stderr)
            results = [json.loads(line) for line in proc.stdout.splitlines()]
            if [r["ef"] for r in results] != [34, 96]:
                raise ValueError("Incomplete visibility trial")
            trials[build] = results
        for old, new in zip(trials["old"], trials["new"], strict=True):
            print(json.dumps(dict(round=i, ef=old["ef"], baseline=old, candidate=new)), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        post_refresh_worker()
    elif sys.argv[1:] in (["--post-refresh"], ["--post-refresh", "--reverse"]):
        post_refresh("--reverse" in sys.argv)
    elif sys.argv[1:] == ["--paired"]:
        paired()
    elif len(sys.argv) == 1:
        for setting, floor in [(34, .95), (96, .99)]:
            measure(setting, floor)
    else:
        raise SystemExit("usage: visibility.py [--paired | --post-refresh [--reverse]]")
