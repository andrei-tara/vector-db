"""Linux x64 and macOS warm search. Use the paired-soak build tree, mixed.jsonl and jna.jar."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def launch(stack, language, tmp, source, build):
    path = tmp / (build + '.vdb')
    for suffix in ('', '.hnsw'):
        shutil.copyfile('data/small.vdb' + suffix, str(path) + suffix)
    sdk = Path(source).resolve() / 'bindings'
    env = os.environ.copy()
    if language == 'node':
        env['VDB_NODE_ADDON'] = str(Path(build).resolve() / 'vector-db.node')
        cmd = ['node', HERE / 'bench.cjs', sdk / 'node', path]
    else:
        classes = tmp / build
        target, library = (('macos-universal', 'libvector_db.1.dylib') if sys.platform == 'darwin'
                           else ('linux-x64-gnu', 'libvector_db.so.1'))
        native = classes / 'native' / target
        native.mkdir(parents=True)
        shutil.copyfile(Path(build) / library, native / library)
        subprocess.run(['javac', '--release', '17', '-cp', 'jna.jar', '-d', classes,
                        *sorted((sdk / 'java/src/main/java').rglob('[!.]*.java')), HERE / 'Bench.java'],
                       check=True)
        cmd = ['java', '-Xmx256m', '-cp', f'{classes}:jna.jar', 'Bench', path]
    proc = stack.enter_context(subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                env=env, text=True))
    stack.callback(proc.stdin.close)
    return proc


def compare(language, audit, rounds):
    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        workers = []
        for source, build in [('base', 'old'), ('work', 'new')]:
            proc = launch(stack, language, Path(directory), source, build)
            workers.append(proc)
            for ef in ('34', '96'):
                if proc.stdout.readline().strip() != audit[ef]['digest']:
                    raise RuntimeError(f'{language} {build} ef={ef} ranking or distance mismatch')
        for i in range(-6, rounds):
            for ef in ((34, 96) if i % 4 < 2 else (96, 34)):
                row = dict(language=language, ef=ef, round=i)
                for j in (i % 2, 1 - i % 2):
                    worker = workers[j]
                    print(ef, file=worker.stdin, flush=True)
                    qps, p95, p99 = map(float, worker.stdout.readline().split())
                    row[('baseline', 'candidate')[j]] = dict(qps=qps, p95_us=p95, p99_us=p99)
                if i >= 0:
                    print(json.dumps(row), flush=True)
    if any(w.returncode for w in workers):
        raise RuntimeError(f'{language} worker failed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language', choices=('node', 'java'))
    parser.add_argument('--rounds', type=int, default=48)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error('rounds must be positive')
    with open('mixed.jsonl') as stream:
        audit = json.loads(next(stream))['audit']
    for language in ([args.language] if args.language else ['node', 'java']):
        compare(language, audit, args.rounds)
