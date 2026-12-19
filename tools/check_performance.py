"""Check paired measurements from bench_mixed.py and bench_batch.py."""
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


def check(directory, rounds):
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
            for metric, limit in [('qps', -.10), ('p95_us', .15), ('p99_us', .25)]:
                pairs = [(r['baseline'][metric], r['candidate'][metric]) for r in group]
                failures.append(regression(f'{mode} ef={ef} {metric}', pairs, limit))
    return any(failures)


if __name__ == '__main__':
    sys.exit(check(Path(sys.argv[1]), int(sys.argv[2])))
