"""Summarize the v0.1.5 paired trials as Markdown using only the standard library."""
import json
import math
from pathlib import Path
import random
from statistics import median
import sys


def summarize(pairs, digits=2):
    old, new = zip(*pairs, strict=True)
    if not all(math.isfinite(x) and x > 0 for x in old + new):
        raise ValueError("Expected positive finite samples")
    ratios = [(b / a - 1) * 100 for a, b in pairs]
    rng = random.Random(150)
    samples = sorted(median(rng.choices(ratios, k=len(pairs))) for _ in range(10000))
    values = f'{median(old):,.{digits}f} → {median(new):,.{digits}f}'
    change = f'{median(ratios):+.2f}% ({samples[249]:+.2f} to {samples[9749]:+.2f}%)'
    return values, change


def report(root):
    batches = json.loads((root / 'batch.json').read_text())
    print('| Operation | Median ms | Paired time change (95% interval) |')
    print('|---|---:|---:|')
    for name, label in [('python', 'Python rows'), ('node', 'Node.js rows'),
                        ('flat', 'Node.js rows → flat'), ('refresh', 'Reordered refresh')]:
        if len(batches[name]) != (16 if name == 'refresh' else 48):
            raise ValueError(f'Incomplete {name} series')
        values, change = summarize(batches[name], 3)
        print(f'| {label} | {values} | {change} |')
    print('\n| Client and workload | Recall@10 | Median QPS | Paired QPS change (95% interval) |')
    print('|---|---:|---:|')
    tails = []
    audit = None
    for source, count, groups in [('mixed', 96, ['warm', 'mixed']),
                                  ('sustained', 12, ['mixed']), ('clients', 48, ['node', 'java'])]:
        rows = list(map(json.loads, (root / (source + '.jsonl')).read_text().splitlines()))
        if source != 'clients':
            current = rows.pop(0)['audit']
            if audit and current != audit:
                raise ValueError('Different ranking audits')
            audit = current
        if len(rows) != count * 2 * len(groups):
            raise ValueError(f'Unexpected {source} sample count')
        for group in groups:
            label = {'node': 'Node.js warm', 'java': 'Java warm'}.get(group, 'Python ' + group)
            if source == 'sustained':
                label = 'Python sustained'
            for ef in (34, 96):
                selected = [r for r in rows if r['ef'] == ef and r.get('language', r.get('mode')) == group]
                if sorted(r['round'] for r in selected) != list(range(count)):
                    raise ValueError(f'Invalid {group} rounds')
                recall = audit[str(ef)]['recall']
                if not (.95 if ef == 34 else .99) <= recall <= 1:
                    raise ValueError('Recall below target')
                prefix = f'| {label} | {recall:.2%} |'
                tail = prefix
                for metric in ('qps', 'p95_us', 'p99_us'):
                    pairs = [(r['baseline'][metric], r['candidate'][metric]) for r in selected]
                    values, change = summarize(pairs, 0 if metric == 'qps' else 2)
                    if metric == 'qps':
                        print(f'{prefix} {values} | {change} |')
                    else:
                        tail += f' {values} | {change} |'
                tails.append(tail)
    print('\n| Client and workload | Recall@10 | p95 µs | Paired p95 change (95% interval) | p99 µs | Paired p99 change (95% interval) |')
    print('|---|---:|---:|---:|---:|---:|')
    print(*tails, sep='\n')


if __name__ == '__main__':
    report(Path(sys.argv[1]))
