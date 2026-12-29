"""Alternate two SDK builds and compare durable log contents after each series."""
from array import array
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

if __package__:
    from .benchmark_sdk import load_sdk
else:
    from benchmark_sdk import load_sdk


def refresh(data, rows, logs):
    VectorDB = load_sdk().VectorDB
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / 'small.vdb'
        for suffix in ('', '.hnsw'):
            shutil.copyfile(data / (path.name + suffix), str(path) + suffix)
        db = VectorDB(path)
        with db.read_session(ef=34, reorder_graph=True) as reader:
            db.add_batch(range(50001, 50101), rows[:100])
            start = time.perf_counter_ns()
            count = reader.refresh().records
            elapsed = time.perf_counter_ns() - start
            if count != 50100 or reader.search(rows[0], k=1)[0].squared_distance != 0:
                raise RuntimeError('Refresh failed to expose the new rows')
            # A second refresh of the same indexed session exercises tail
            # reuse. Time only refresh, leaving the durable write outside.
            db.add_batch([50101], rows[:1])
            start = time.perf_counter_ns()
            count = reader.refresh().records
            catchup = time.perf_counter_ns() - start
            db.close_writer()
            if count != 50101:
                raise RuntimeError('Catch-up missed a committed row')
            logs.update(path.read_bytes())
            return [elapsed / 1e6, catchup / 1e6]


def worker(path, data):
    VectorDB = load_sdk().VectorDB
    values = memoryview(array('f', [i / 96 for i in range(96)] * 512))
    rows = [values[i:i+96] for i in range(0, len(values), 96)]
    db = VectorDB(path)
    db.create(dimensions=96)
    logs = hashlib.sha256()
    for i, mode in enumerate(sys.stdin):
        if mode.strip() == 'refresh':
            print(json.dumps(refresh(data, rows, logs)), flush=True)
        else:
            start = time.perf_counter_ns()
            db.add_batch(range(i * 512, (i + 1) * 512), rows)
            elapsed = time.perf_counter_ns() - start
            print(elapsed / 1e6, flush=True)
    db.close_writer()
    logs.update(path.read_bytes())
    print(logs.hexdigest())


def measure(root, mode, tmp, *, equal_inputs=False, rounds=48):
    workers = []
    pairs = []
    try:
        for build, source in [('old', 'base'), ('new', 'work')]:
            dest = tmp / build
            if mode in ('node', 'flat'):
                cmd = ['node', Path(__file__).with_suffix('.cjs'), root / source / 'bindings/node', dest]
            else:
                cmd = [sys.executable, __file__, dest, root / 'data']
            env = dict(os.environ, PYTHONPATH=str(root / build / 'python'))
            if mode in ('node', 'flat'):
                # The native addon filename omits the npm organization scope.
                manifest = root / source / 'bindings/node/package.json'
                name = json.loads(manifest.read_text(encoding='utf-8'))['name'].rsplit('/', 1)[-1]
                env['VDB_NODE_ADDON'] = str(root / build / (name + '.node'))
            workers.append(subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, text=True))
        for i in range(4 + (16 if mode == 'refresh' else rounds)):
            pair = [None, None]
            for index in (i % 2, 1 - i % 2):
                proc = workers[index]
                command = 'node' if index == 0 and mode == 'flat' and not equal_inputs else mode
                print(command, file=proc.stdin, flush=True)
                pair[index] = json.loads(proc.stdout.readline())
            if i >= 4:
                pairs.append(pair)
    finally:
        for proc in workers:
            proc.stdin.close()
        digests = [proc.stdout.readline().strip() for proc in workers]
        codes = [proc.wait() for proc in workers]
    if any(codes) or len(set(digests)) != 1 or len(digests[0]) != 64:
        raise RuntimeError(f'{mode} worker failure or divergent logs ({codes})')
    return pairs


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[2] == "--equal-inputs":
        results = {}
        for name in ("python", "node", "flat"):
            with TemporaryDirectory() as directory:
                results[name] = measure(Path(sys.argv[1]).resolve(), name, Path(directory),
                                        equal_inputs=True, rounds=240)
        print(json.dumps(results))
    elif len(sys.argv) == 3:
        worker(Path(sys.argv[1]), Path(sys.argv[2]))
    else:
        results = {}
        for name in ('python', 'node', 'flat', 'refresh'):
            with TemporaryDirectory() as directory:
                pairs = measure(Path(sys.argv[1]).resolve(), name, Path(directory))
                if name == 'refresh':
                    for index, phase in enumerate(('refresh', 'catchup')):
                        results[phase] = [[a[index], b[index]] for a, b in pairs]
                else:
                    results[name] = pairs
        print(json.dumps(results))
