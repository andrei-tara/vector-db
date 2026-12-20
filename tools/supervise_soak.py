"""Run a matched pair of soak tests. Never splice time across attempts."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

if __package__:
    from .benchmark_sdk import sdk_name
else:
    from benchmark_sdk import sdk_name

SOAK = Path(__file__).with_name('soak_writes.py').resolve()
SIDES = ('baseline', 'candidate')


def save(path, data):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w') as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def audit(log, seconds, checkpoint, complete):
    """A missed recall target or worker exception is never a retryable outage."""
    events = []
    for line in log.read_text().splitlines():
        if line.startswith('Traceback'):
            raise ValueError('worker exception')
        if not line.startswith('{'):
            continue
        event = json.loads(line)
        if event['event'] == 'recall_below_target' or (
            event['event'] == 'recall' and not {34: .95, 96: .99}[event['ef']] <= event['recall'] <= 1
        ):
            raise ValueError('recall below target')
        events.append(event)
    points = [e for e in events if e['event'] in ('checkpoint', 'complete')]
    for point in points:
        if point['searches'] != 32 * (point['rows'] - 50000) or point['searches'] <= 0:
            raise ValueError('inconsistent counts')
    if complete:
        if not events or events[0]['event'] != 'started' or events[0]['seconds'] != seconds:
            raise ValueError('missing start')
        if seconds > 2*checkpoint and len(points) < 2:
            raise ValueError('missing checkpoint')
        if events[-1]['event'] != 'complete' or events[-1]['elapsed'] < seconds:
            raise ValueError('incomplete attempt')
        times = [0] + [p['elapsed'] for p in points]
        if any(not 0 < b-a < 2*checkpoint+5 for a, b in zip(times, times[1:])):
            raise ValueError('checkpoint gap')
        expected = [(n, ef) for n in [50000]+[p['rows'] for p in points] for ef in (34, 96)]
        actual = [(e['rows'], e['ef']) for e in events if e['event'] == 'recall']
        if actual != expected:
            raise ValueError('incomplete recall audits')
    return points[-1]['rows'] if points else 50000


def run_pair(args, folder, lock):
    processes = {}
    try:
        for side in SIDES:
            command = [sys.executable, str(SOAK), str(args.inputs), str(folder/side),
                       '--seconds', str(args.seconds), '--checkpoint', str(args.checkpoint)]
            cpu = getattr(args, side+'_cpu')
            if cpu is not None:
                command = ['taskset', '-c', str(cpu)] + command
            with (folder/(side+'.log')).open('x') as log:
                processes[side] = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                    env=dict(os.environ, PYTHONPATH=str(getattr(args, side))),
                    pass_fds=(lock.fileno(),))
        while True:
            codes = [p.poll() for p in processes.values()]
            if all(code == 0 for code in codes):
                return True
            for code in codes:
                if code and code not in (-signal.SIGTERM, -signal.SIGHUP):
                    raise RuntimeError(f'worker failure {codes}')
            if any(codes):
                return False
            time.sleep(1)
    finally:
        for p in processes.values():
            if p.poll() is None:
                p.terminate()
        for p in processes.values():
            p.wait()


def supervise(args, lock):
    config = args.out/'config.json'
    settings = {k: str(v) for k, v in vars(args).items()}
    if config.exists() and json.loads(config.read_text()) != settings:
        raise ValueError('Use a fresh output directory for changed settings')
    save(config, settings)
    state = args.out/'state.json'
    current = json.loads(state.read_text()) if state.exists() else {'attempt': 0}
    if current.get('status') in ('passed', 'failed'):
        return 0 if current['status'] == 'passed' else 1
    attempt = current['attempt']
    try:
        while True:
            if attempt:
                previous = args.out/str(attempt)
                for side in SIDES:
                    log = previous/(side+'.log')
                    rows = audit(log, args.seconds, args.checkpoint, False) if log.exists() else 50000
                    path = previous/side/'live.vdb'
                    if path.exists():
                        subprocess.run([sys.executable, str(SOAK), str(args.inputs),
                                        str(previous/side), '--inspect', str(rows)], check=True,
                                       env=dict(os.environ, PYTHONPATH=str(getattr(args, side))))
                    elif rows > 50000:
                        raise ValueError('missing acknowledged database')
            if attempt > args.retries:
                raise RuntimeError('retry limit reached')
            attempt += 1
            folder = args.out/str(attempt)
            save(state, dict(status='running', attempt=attempt))
            folder.mkdir()
            if run_pair(args, folder, lock):
                for side in SIDES:
                    audit(folder/(side+'.log'), args.seconds, args.checkpoint, True)
                save(state, dict(status='passed', attempt=attempt))
                return 0
    except Exception as exc:
        save(state, dict(status='failed', attempt=attempt, error=str(exc)))
        raise


def main():
    import fcntl
    p = argparse.ArgumentParser(description=__doc__)
    for field in ('inputs', 'out', *SIDES):
        p.add_argument(field, type=Path)
    for side in SIDES:
        p.add_argument('--'+side+'-cpu', type=int)
    p.add_argument('--seconds', type=int, default=86400)
    p.add_argument('--checkpoint', type=int, default=900)
    p.add_argument('--retries', type=int, default=2)
    args = p.parse_args()
    if args.retries < 0 or min(args.seconds, args.checkpoint) <= 0:
        p.error('invalid retry count or times')
    for field in ('inputs', 'out', *SIDES):
        setattr(args, field, getattr(args, field).resolve())
    if args.baseline_cpu is not None and args.baseline_cpu == args.candidate_cpu:
        p.error('use distinct CPUs')
    for side in SIDES:
        try:
            sdk_name(getattr(args, side))
        except ValueError as exc:
            p.error(str(exc))
    if args.baseline == args.candidate:
        p.error('provide two distinct SDK directories')
    args.out.mkdir(parents=True, exist_ok=True)
    # Ensure supervisor-only termination stops its workers too. The state stays
    # running so the next service start inspects the interrupted files first.
    def shutdown(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGHUP, shutdown)
    with (args.out/'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return supervise(args, lock)


if __name__ == '__main__':
    sys.exit(main())
