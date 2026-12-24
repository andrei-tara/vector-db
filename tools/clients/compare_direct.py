"""Repeated exact queries, metadata and live reader RSS on the paired Linux builds."""
from array import array
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from time import perf_counter_ns


def rss_kib():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    raise RuntimeError("Missing RSS")


def worker(candidate):
    from vector_db import VectorDB

    path = Path("data/small.vdb")
    queries = [array("f", values) for values in struct.iter_unpack(
        "<96f", Path("data/varied.bin").read_bytes())][:16]
    digest = hashlib.sha256()
    with VectorDB.open(path) as db:
        assert db._native and db.info.records == 50000
        expected = [db.search(q, k=10) for q in queries]
        for row in expected:
            for hit in row:
                digest.update(struct.pack("<Qd", hit.id, hit.squared_distance))
        if candidate:
            assert db.search_batch(queries, k=10) == expected
        with db.read_session() as reader:
            def measure():
                start = perf_counter_ns()
                for _ in queries:
                    info = db.info
                info_us = (perf_counter_ns() - start) / 1e3 / len(queries)
                assert info.records == 50000
                start = perf_counter_ns()
                for _ in queries:
                    with VectorDB.open(path):
                        pass
                open_us = (perf_counter_ns() - start) / 1e3 / len(queries)
                start = perf_counter_ns()
                direct = [db.search(q, k=10) for q in queries]
                direct_us = (perf_counter_ns() - start) / 1e3 / len(queries)
                start = perf_counter_ns()
                single = [reader.search(q, k=10) for q in queries]
                session_us = (perf_counter_ns() - start) / 1e3 / len(queries)
                assert direct == single == expected
                row = dict(info_us=info_us, open_us=open_us, direct_us=direct_us, session_us=session_us)
                if candidate:
                    start = perf_counter_ns()
                    batch = db.search_batch(queries, k=10)
                    row["batch_us"] = (perf_counter_ns() - start) / 1e3 / len(queries)
                    assert batch == expected
                return row

            print(digest.hexdigest(), flush=True)
            for _ in sys.stdin:
                print(json.dumps(measure()), flush=True)


def memory():
    from vector_db import VectorDB

    db = VectorDB("data/small.vdb")
    with ExitStack() as stack:
        before = rss_kib()
        readers = [stack.enter_context(db.read_session()) for _ in range(8)]
        assert all(r.info.records == 50000 for r in readers)
        print(json.dumps(dict(before_kib=before, readers_kib=rss_kib())))


def compare():
    with ExitStack() as stack:
        workers, measurements = {}, {}
        for name in ("old", "new"):
            env = dict(os.environ, PYTHONPATH=str(Path(name, "python").resolve()))
            measurements[name] = [json.loads(subprocess.check_output(
                [sys.executable, __file__, "memory"], env=env)) for _ in range(5)]
            worker = stack.enter_context(subprocess.Popen([sys.executable, __file__, name],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env))
            stack.callback(worker.stdin.close)
            workers[name] = worker
        old, new = (proc.stdout.readline().strip() for proc in workers.values())
        assert old == new and len(new) == 64
        print(json.dumps(dict(digest=new, rss=measurements)), flush=True)
        for i in range(-1, 16):
            row = dict(round=i)
            for name in (("old", "new") if i % 2 else ("new", "old")):
                proc = workers[name]
                print("run", file=proc.stdin, flush=True)
                row[name] = json.loads(proc.stdout.readline())
            if i >= 0:
                print(json.dumps(row), flush=True)
    assert all(w.returncode == 0 for w in workers.values())


if __name__ == "__main__":
    if not __debug__ or len(os.sched_getaffinity(0)) != 1:
        raise RuntimeError("Pin one CPU and enable assertions")
    if len(sys.argv) == 1:
        compare()
    elif sys.argv[1] == "memory":
        memory()
    else:
        worker(sys.argv[1] == "new")
