"""Paired Python search latency with and without an independent durable writer."""
import argparse
from array import array
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time

if __package__:
    from .benchmark_sdk import load_sdk, verify_linux_engine
else:
    from benchmark_sdk import load_sdk, verify_linux_engine


def audit(reader, queries, truth):
    digest = hashlib.sha256()
    hits = 0
    for q, expected in zip(queries, truth, strict=True):
        result = reader.search(q, k=10)
        assert len(set(h.id for h in result)) == 10
        hits += len(expected.intersection(h.id for h in result))
        for h in result:
            digest.update(struct.pack('<Qd', h.id, h.squared_distance))
    return dict(digest=digest.hexdigest(), recall=hits / (10 * len(queries)))


def pin(cpu):
    # The controller creates a private Linux core group before spawning workers.
    # Each worker and its writer must inherit the same scheduling cookie.
    if __package__:
        from .scale_readers import pin as pin_thread
    else:
        from scale_readers import pin as pin_thread
    pin_thread(cpu)


def write(db, first, started, stop, writer_cpu=None):
    if writer_cpu is not None:
        pin(writer_cpu)
    count = 0
    while not stop.is_set():
        key = first + count
        db.add_batch(range(key, key + 8), ([i] + [0]*95 for i in range(key, key + 8)))
        count += 8
        started.set()
        stop.wait(.002)
    return count


def worker(data, seconds, cores=None):
    if cores:
        pin(cores[0])
    VectorDB = load_sdk().VectorDB
    queries = [array('f', q) for q in struct.iter_unpack('<96f', (data/'varied.bin').read_bytes())]
    truth = [set(t) for t in struct.iter_unpack('<10I', (data/'exact.bin').read_bytes())]
    assert len(queries) == len(truth) == 2048
    with TemporaryDirectory() as tmp, ThreadPoolExecutor(1) as pool:
        path = Path(tmp)/'small.vdb'
        for suffix in ('', '.hnsw'):
            shutil.copyfile(data/(path.name + suffix), str(path) + suffix)
        db = VectorDB(path)
        assert db._native
        if cores:
            lib = Path(os.environ['PYTHONPATH']) / 'vector_db' / 'libvector_db.so.1'
            print(verify_linux_engine(lib), flush=True)
        readers = {ef: db.read_session(ef=ef, reorder_graph=True) for ef in (34, 96)}
        expected = {ef: audit(r, queries, truth) for ef, r in readers.items()}
        print(json.dumps(expected), flush=True)
        rows = 50000
        for line in sys.stdin:
            mode, ef = line.split()
            r = readers[int(ef)]
            for q in queries[:128]:
                r.search(q, k=10)
            stop, started = Event(), Event()
            if mode == 'mixed':
                future = pool.submit(write, db, rows + 1, started, stop, cores[1] if cores else None)
                if not started.wait(10):
                    stop.set()
                    future.result()
                    raise TimeoutError('writer did not start')
            dt = []
            clock = time.perf_counter_ns
            try:
                start = clock()
                while True:
                    for q in queries:
                        t = clock()
                        r.search(q, k=10)
                        dt.append(clock() - t)
                    elapsed = clock() - start
                    if elapsed >= seconds * 1_000_000_000:
                        break
            finally:
                stop.set()
            added = future.result() if mode == 'mixed' else 0
            rows += added
            assert (mode != 'mixed' or added > 8) and r.info.records == 50000
            dt.sort()
            print(json.dumps(dict(qps=len(dt)*1e9/elapsed, queries=len(dt),
                                  p95_us=dt[(95*len(dt)-1)//100]/1000,
                                  p99_us=dt[(99*len(dt)-1)//100]/1000, inserts=added)), flush=True)
        db.close_writer()
        with db.read_session() as exact:
            assert exact.info.records == rows
        for ef, reader in readers.items():
            assert audit(reader, queries, truth) == expected[ef]
            assert reader.refresh().records == rows
            assert audit(reader, queries, truth)['recall'] >= (.95 if ef == 34 else .99)
            reader.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('data', type=Path)
    p.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--baseline', type=Path)
    p.add_argument('--candidate', type=Path)
    p.add_argument('--rounds', type=int, default=24)
    p.add_argument('--seconds', type=int, default=0, help='minimum duration per timed window')
    p.add_argument('--mixed-only', action='store_true')
    p.add_argument('--cores', type=int, nargs=2, metavar=('READER', 'WRITER'),
                   help='Linux only. Pin the reader and writer to distinct physical cores.')
    p.add_argument('--ef', type=int, choices=(34, 96), help='time just one width, still audit both')
    args = p.parse_args()
    if args.seconds < 0:
        p.error('negative window duration')
    if not __debug__:
        p.error('Assertions must be enabled')
    if args.worker:
        return worker(args.data, args.seconds, args.cores)
    if not args.baseline or not args.candidate or args.rounds < 1:
        p.error('Supply both Python package directories and a positive round count')
    placement = []
    if args.cores:
        if sys.platform != 'linux' or not set(args.cores) <= os.sched_getaffinity(0):
            p.error('Supply two allowed Linux CPUs')
        siblings = [(Path(f'/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list')
                     .read_text().strip()) for c in args.cores]
        if len(set(siblings)) != 2:
            p.error('Reader and writer need separate physical cores')
        if __package__:
            from .scale_readers import LIBC, cookie
        else:
            from scale_readers import LIBC, cookie
        if LIBC.prctl(62, 1, 0, 0, 0) != 0:
            p.error('Cannot create a private core group')
        os.environ['CORE_KEY'] = str(cookie())
        placement = ['--cores', *map(str, args.cores)]
    workers = []
    try:
        for package in (args.baseline, args.candidate):
            workers.append(subprocess.Popen([sys.executable, __file__, str(args.data), '--worker',
                                             '--seconds', str(args.seconds), *placement],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                env=dict(os.environ, PYTHONPATH=str(package.resolve()))))
        if args.cores:
            engines = [w.stdout.readline().strip() for w in workers]
            if len(set(engines)) != 2 or any(len(h) != 64 for h in engines):
                raise RuntimeError('Expected two distinct verified Linux engine builds')
        old, new = [json.loads(w.stdout.readline()) for w in workers]
        assert old == new and old['34']['recall'] >= .95 and old['96']['recall'] >= .99
        header = dict(audit=old)
        if args.cores:
            header.update(cores=args.cores, siblings=siblings, private_core_group=True, engines=engines)
        print(json.dumps(header), flush=True)
        for i in range(args.rounds):
            for ef in ((34, 96) if i % 4 < 2 else (96, 34)):
                if args.ef and ef != args.ef:
                    continue
                for mode in (('warm', 'mixed') if i % 8 < 4 else ('mixed', 'warm')):
                    if args.mixed_only and mode != 'mixed':
                        continue
                    row = dict(round=i, ef=ef, mode=mode)
                    for j in (i % 2, 1 - i % 2):
                        w = workers[j]
                        print(mode, ef, file=w.stdin, flush=True)
                        row[('baseline','candidate')[j]] = json.loads(w.stdout.readline())
                    print(json.dumps(row), flush=True)
    finally:
        for w in workers:
            w.stdin.close()
        codes = [w.wait() for w in workers]
        if any(codes):
            raise RuntimeError(f'Worker status {codes}')


if __name__ == '__main__':
    main()
