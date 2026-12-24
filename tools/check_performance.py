"""Check paired measurements from bench_mixed.py and bench_batch.py."""
import argparse
import json
from math import isfinite
from pathlib import Path
from statistics import median
import sys


def regression(name, pairs, limit):
    ratios = []
    for old, new in pairs:
        if not all(isfinite(x) and x > 0 for x in (old, new)):
            raise ValueError(f'Invalid sample for {name}')
        ratios.append(new / old)
    delta = median(ratios) - 1
    worse = sum(r < 1 if limit < 0 else r > 1 for r in ratios)
    failed = (delta < limit if limit < 0 else delta > limit) and worse * 4 >= len(pairs) * 3
    print(f'| {name} | {delta:+.2%} | {worse}/{len(pairs)} | {"FAIL" if failed else "pass"} |')
    return failed


def validate_window(row, sustained=False):
    """The worker completes whole passes and syncs eight rows per writer call."""
    if row.get("mode") not in ("mixed", "warm"):
        raise ValueError("Unknown mode")
    for side in ("baseline", "candidate"):
        sample = row[side]
        queries, inserts = sample.get("queries"), sample.get("inserts")
        if (type(queries) is not int or queries <= 0 or queries % 2048 or
                (not sustained and queries != 2048)):
            raise ValueError(f"Invalid {side} query count")
        if (type(inserts) is not int or inserts % 8 or
                (inserts <= 8 if row["mode"] == "mixed" else inserts != 0)):
            raise ValueError(f"Invalid {side} insert count")


def check_extended(directory, audit, java_rows, sustained_rounds, seconds):
    """Use identical correctness checks for CI and the longer isolated run."""
    header, *sustained = map(json.loads, (directory / 'sustained.jsonl').read_text().splitlines())
    if header['audit'] != audit['audit']:
        raise ValueError("Different sustained rankings")
    failed = False
    name = 'extended/java.jsonl' if java_rows == 240 else 'java.jsonl'
    java = list(map(json.loads, (directory / name).read_text().splitlines()))
    for label, rows, n in [('Java', java, java_rows), ('sustained', sustained, sustained_rounds)]:
        if len(rows) != 2 * n:
            raise ValueError(f"Incomplete {label} measurements")
        for ef in (34, 96):
            group = [row for row in rows if row['ef'] == ef]
            if sorted(row['round'] for row in group) != list(range(n)):
                raise ValueError(f"Invalid {label} rounds for ef={ef}")
            for row in group:
                if label == 'Java':
                    if row.get('language') != 'java':
                        raise ValueError("Expected Java measurements")
                else:
                    validate_window(row, sustained=True)
                    if row['mode'] != 'mixed' or any(
                        row[s]['queries'] / row[s]['qps'] < seconds - 1e-6 for s in ('baseline', 'candidate')
                    ):
                        raise ValueError("Short or inactive sustained window")
            for metric, limit in [('qps', -.10), ('p95_us', .15), ('p99_us', .25)]:
                pairs = [(r['baseline'][metric], r['candidate'][metric]) for r in group]
                failed |= regression(f'{label} ef={ef} {metric}', pairs, limit)
    return failed


def check(directory, rounds, profile=None):
    batch = json.loads((directory / 'batch.json').read_text())
    audit, *rows = map(json.loads, (directory / 'mixed.jsonl').read_text().splitlines())
    for ef, floor in [('34', .95), ('96', .99)]:
        recall = audit['audit'][ef]['recall']
        if not floor <= recall <= 1:
            raise ValueError(f'Recall below target or invalid for ef={ef}')
        print(f'ef={ef} recall@10 {recall:.3%}\n')
    if rounds < 1 or len(rows) != 4 * rounds:
        raise ValueError('Incomplete search run')
    print('| Metric | Median change | Slower pairs | Result |')
    print('|---|---:|---:|---|')
    for row in rows:
        validate_window(row)
    failures = []
    for name in ('python', 'node', 'flat', 'refresh'):
        if len(batch[name]) != (16 if name == 'refresh' else 48):
            raise ValueError(f'Incomplete {name} run')
        failures.append(regression(name + ' ms', batch[name], .15))
    for ef in (34, 96):
        for mode in ('warm', 'mixed'):
            group = [r for r in rows if r['ef'] == ef and r['mode'] == mode]
            if sorted(r['round'] for r in group) != list(range(rounds)):
                raise ValueError(f'Missing or duplicate round for {mode} ef={ef}')
            if mode == "mixed":
                rates = [[r[side]["inserts"] * r[side]["qps"] / (8 * r[side]["queries"])
                          for side in ("baseline", "candidate")] for r in group]
                failures.append(regression(f"mixed ef={ef} writer batches/s", rates, -.10))
            for metric, limit in [('qps', -.10), ('p95_us', .15), ('p99_us', .25)]:
                pairs = [(r['baseline'][metric], r['candidate'][metric]) for r in group]
                failures.append(regression(f'{mode} ef={ef} {metric}', pairs, limit))
    if profile:
        spec = (16, 4, 2) if profile == "ci" else (240, 12, 5)
        failures.append(check_extended(directory, audit, *spec))
    return any(failures)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('rounds', type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--ci', dest='profile', action='store_const', const='ci')
    mode.add_argument('--release', dest='profile', action='store_const', const='release')
    args = parser.parse_args()
    sys.exit(check(args.directory, args.rounds, args.profile))
