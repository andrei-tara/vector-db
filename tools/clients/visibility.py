"""Write true near neighbors while a second reader queries a pinned snapshot."""
from array import array
from concurrent.futures import ThreadPoolExecutor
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
    if sys.argv[1:] == ["--paired"]:
        paired()
    elif len(sys.argv) == 1:
        for setting, floor in [(34, .95), (96, .99)]:
            measure(setting, floor)
    else:
        raise SystemExit("usage: visibility.py [--paired]")
