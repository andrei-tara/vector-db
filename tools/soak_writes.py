"""Long-running durability and search exercise for the native Python SDK.

Use a fresh output directory, 96-dimensional DEEP base file (50,000 raw
float32 rows), matching small.vdb and optional canonical graph. One logical
second adds eight records, split across two independent handles. The fixed
query workload runs against a live snapshot, reloaded at each checkpoint.
"""
import argparse
from array import array
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import time

import numpy as np

if __package__:
    from .benchmark_sdk import load_sdk
else:
    from benchmark_sdk import load_sdk

VectorDB = load_sdk().VectorDB


def emit(**fields):
    print(json.dumps(dict(timestamp=time.time(), **fields)), flush=True)


def append_group(db, ids, vectors, tags):
    if hasattr(db, 'add_batch'):
        db.add_batch(ids, vectors, tags=tags)
    else:
        for key, vector, tag in zip(ids, vectors, tags, strict=True):
            db.add(key, vector, tag=tag)


def crash_probe(path):
    # An acknowledged group must survive abrupt process exit. Inject the
    # torn start of the next frame before exit to exercise tail repair.
    script = f"""
from {VectorDB.__module__} import VectorDB
import sys, os
db = VectorDB(sys.argv[1])
db.create(dimensions=2)
if hasattr(db, 'add_batch'):
    db.add_batch(range(64), [[1,2]] * 64)
else:
    for i in range(64):
        db.add(i, [1,2])
with open(sys.argv[1], 'ab', buffering=0) as f:
    f.write(b'partial')
os._exit(71)
"""
    result = subprocess.run([sys.executable, "-c", script, path], timeout=30)
    if result.returncode != 71:
        raise RuntimeError("Crash probe did not reach the acknowledged batch")
    db = VectorDB(path)
    append_group(db, [64, 65], [[2, 3], [3, 4]], [0, 0])
    with db.read_session() as r:
        assert {h.id for h in r.search([1, 2], k=66)} == set(range(66))
    db.close_writer()
    path.unlink()


def check_log(path, rows):
    # Independently check every frame's identity and payload. An exact
    # reader additionally verifies checksums and finite coordinates.
    with VectorDB(path).read_session() as r:
        assert r.info.records == rows
    dtype = np.dtype([('id', '<u8'), ('tag', '<u4'), ('v', '<f4', 96), ('crc', '<u4')])
    assert path.stat().st_size == 16 + rows * dtype.itemsize
    records = np.memmap(path, mode='r', dtype=dtype, offset=16)
    assert np.array_equal(np.sort(records['id']), np.arange(1, rows+1))
    for start in range(50000, rows, 16384):
        part = records[start:start+16384]
        assert np.all(part['v'][:, 0] == part['id'])
        assert np.all(part['v'][:, 1:] == 0)
        assert np.all(part['tag'] == part['id'] % 2)


def main():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('--seconds', type=int, default=86400)
    p.add_argument('--checkpoint', type=int, default=900)
    p.add_argument('--inspect', type=int, metavar='MIN_ROWS',
                   help='validate an interrupted log without modifying it')
    args = p.parse_args()
    if min(args.seconds, args.checkpoint) < 1:
        p.error("Positive duration and checkpoint required")
    if args.inspect is not None:
        path = args.out/'live.vdb'
        rows, tail = divmod(path.stat().st_size - 16, 400)
        assert rows >= args.inspect >= 50000
        with VectorDB(path).read_session() as reader:
            assert reader.info.records == rows
        # Two writers interleave even and odd IDs. Only the final tick may
        # be incomplete, so validate each complete group and the last subset.
        records = np.memmap(path, mode='r', dtype=np.dtype([
            ('id','<u8'), ('tag','<u4'), ('v','<f4',96), ('crc','<u4')]),
            offset=16, shape=(rows,))
        assert np.array_equal(np.sort(records['id'][:50000]), np.arange(1, 50001))
        for start in range(50000, rows, 16384):
            part = records[start:start+16384]
            ids = part['id']
            assert np.all(part['v'][:, 0] == ids) and np.all(part['v'][:, 1:] == 0)
            assert np.all(part['tag'] == ids % 2)
            assert np.all((ids - 1)//8 == np.arange(start, start+len(ids))//8)
            assert len(np.unique(ids)) == len(ids)
        emit(event='recovered', rows=rows, partial_bytes=tail)
        return
    args.out.mkdir()
    path = args.out / "live.vdb"
    for suffix in ('', '.hnsw'):
        src = args.inputs / ('small.vdb' + suffix)
        if src.exists():
            shutil.copyfile(src, str(path) + suffix)
    queries = np.fromfile(args.inputs/'varied.bin', '<f4').reshape(2048, 96)
    truth = np.fromfile(args.inputs/'exact.bin', '<u4').reshape(2048, 10)
    # Append far-away sentinels so the exact top ten cannot change.
    base = np.fromfile(args.inputs/'base', '<f4').reshape(50000, 96)
    assert np.max(np.linalg.norm(base, axis=1)) + 2*np.max(np.linalg.norm(queries, axis=1)) < 50001
    del base
    qs = [array('f', q) for q in queries]
    writers = [VectorDB(path), VectorDB(path)]
    db = VectorDB(path)
    assert db._native
    rows = 50000
    searches = 0
    started = time.monotonic()
    checkpoint = started + args.checkpoint
    crash_probe(args.out/'probe.vdb')
    emit(event="started", seconds=args.seconds, pid=os.getpid(), batch=hasattr(db, "add_batch"))

    def write(which, first):
        ids = list(range(first, first+8, 2))
        append_group(writers[which], ids, [[key]+[0]*95 for key in ids], [key%2 for key in ids])

    with ThreadPoolExecutor(2) as pool, db.read_session(ef=34, reorder_graph=True) as low, \
            db.read_session(ef=96, reorder_graph=True) as high:
        readers = (low, high)
        reference = {}
        def audit():
            for ef, reader in zip((34, 96), readers):
                assert reader.refresh().records == rows
                found = [tuple(h.id for h in reader.search(q, k=10)) for q in qs]
                score = sum(len(set(ids).intersection(t)) for ids, t in zip(found, truth))/20480
                digest = hashlib.sha256(np.asarray(found, dtype='<u8').tobytes()).hexdigest()
                reference.setdefault(ef, score)
                emit(event="recall", ef=ef, recall=score, initial=reference[ef],
                     rows=rows, digest=digest)
                assert all(len(set(ids)) == 10 and max(ids) <= 50000 for ids in found)
                if score < (.95 if ef == 34 else .99):
                    emit(event="recall_below_target", ef=ef, recall=score)
                    raise RuntimeError(f"ef={ef} recall fell below target at {rows} rows")
        audit()
        while time.monotonic()-started < args.seconds:
            tick = time.monotonic()
            futures = [pool.submit(write, i, rows+1+i) for i in range(2)]
            for _ in range(256):
                hits = readers[searches % 2].search(qs[searches % len(qs)], k=10)
                assert len(hits) == 10 and all(h.id <= 50000 for h in hits)
                searches += 1
            for future in futures:
                future.result(timeout=60)
            rows += 8
            if time.monotonic() >= checkpoint:
                check_log(path, rows)
                audit()
                crash_probe(args.out/'probe.vdb')
                emit(event="checkpoint", elapsed=time.monotonic()-started, rows=rows,
                     searches=searches, peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                     // (1024 if sys.platform == "darwin" else 1),
                     fds=len(os.listdir('/proc/self/fd')) if sys.platform=='linux' else None)
                checkpoint = time.monotonic()+args.checkpoint
            time.sleep(max(0, tick + 1 - time.monotonic()))
        audit()
    for writer in writers:
        writer.close_writer()
    check_log(path, rows)
    emit(event="complete", elapsed=time.monotonic()-started, rows=rows, searches=searches)


if __name__ == '__main__':
    main()
