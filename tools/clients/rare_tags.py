"""Measure the cost of filling a sparse tagged top three on DEEP."""
from array import array
from contextlib import ExitStack
import json
from pathlib import Path
import shutil
import struct
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from vector_db import VectorDB


def run(data):
    queries = [array("f", row) for row in struct.iter_unpack("<96f", (data / "varied.bin").read_bytes())]
    if not __debug__ or len(queries) != 2048:
        raise ValueError("Use 2,048 queries and enable assertions")
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / "tagged.vdb"
        for suffix in ("", ".hnsw"):
            shutil.copyfile(data / ("small.vdb" + suffix), str(path) + suffix)
        db = stack.enter_context(VectorDB.open(path))
        # Use an absent tag for the four new rows. Keep their vectors distinct
        # and distant so the approximate candidate list is underfilled.
        tag = 0x12345678
        ids = range(50001, 50005)
        db.add_batch(ids, [[i] + [0] * 95 for i in ids], tags=[tag] * 4)
        readers = {"exact": stack.enter_context(db.read_session())}
        assert readers["exact"].info.records == 50004
        for ef in (34, 96):
            for fallback in (False, True):
                name = ("fallback" if fallback else "approx") + str(ef)
                readers[name] = stack.enter_context(db.read_session(
                    ef=ef, reorder_graph=True, filter_fallback=fallback))
        names = list(readers)
        durations = {name: [] for name in names}
        for i in range(-40, len(queries)):
            start = i % len(names)
            order = names[start:] + names[:start]
            if i % 2:
                order.reverse()
            for name in order:
                before = perf_counter_ns()
                hits = readers[name].search(queries[i], tag=tag, k=3)
                elapsed = perf_counter_ns() - before
                expected = [] if name.startswith("approx") else [50001, 50002, 50003]
                assert [hit.id for hit in hits] == expected
                if i >= 0:
                    durations[name].append(elapsed)
        for name, samples in durations.items():
            ordered = sorted(samples)
            print(json.dumps(dict(mode=name, queries=len(samples), rows=50004,
                                  hits_per_query=0 if name.startswith("approx") else 3,
                                  p50_us=(ordered[1023] + ordered[1024]) / 2000,
                                  p95_us=ordered[1945] / 1000, p99_us=ordered[2027] / 1000)))


if __name__ == "__main__":
    run(Path("data"))
