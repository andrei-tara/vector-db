"""Check paired measurements from bench_mixed.py and bench_batch.py."""
import argparse
import json
from math import isfinite
from pathlib import Path
from statistics import median
import sys


def regression(name, pairs, limit, *, precise=False):
    ratios = []
    for old, new in pairs:
        if not all(isfinite(x) and x > 0 for x in (old, new)):
            raise ValueError(f'Invalid sample for {name}')
        ratios.append(new / old)
    delta = median(ratios) - 1
    worse = sum(r < 1 if limit < 0 else r > 1 for r in ratios)
    failed = (delta < limit if limit < 0 else delta > limit) and worse * 4 >= len(pairs) * 3
    verdict = "FAIL" if failed else "pass"
    if precise:
        # Release trials have many more pairs than shared CI. Use an exact
        # two-sided sign test on the paired direction, excluding ties.
        from math import comb
        n = sum(r != 1 for r in ratios)
        probability = min(1, 2 * sum(comb(n, i) for i in range(min(worse, n - worse) + 1)) / (2 ** n))
        small_loss = delta < -.02 if limit < 0 else delta > .05
        if small_loss and probability < .05:
            failed = True
            verdict = "FAIL"
        elif small_loss and not failed:
            verdict = "review"
    print(f'| {name} | {delta:+.2%} | {worse}/{len(pairs)} | {verdict} |')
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


def writer_rates(group):
    return [[r[side]["inserts"] * r[side]["qps"] / (8 * r[side]["queries"])
             for side in ("baseline", "candidate")] for r in group]


def check_extended(directory, audit, profile):
    """Use identical correctness checks for CI and the longer isolated run."""
    precise = profile in ("release", "historical")
    java_rows, sustained_rounds, seconds = (240, 12, 5) if precise else (16, 4, 2)
    if profile == "refresh-ci":
        sustained_rounds = 12
    header, *sustained = map(json.loads, (directory / 'sustained.jsonl').read_text().splitlines())
    if header['audit'] != audit['audit']:
        raise ValueError("Different sustained rankings")
    failed = False
    name = 'extended/java.jsonl' if precise else 'java.jsonl'
    java = list(map(json.loads, (directory / name).read_text().splitlines()))
    series = [('Java', java, java_rows), ('sustained', sustained, sustained_rounds)]
    node = directory / 'extended/node.jsonl'
    if profile == "release":
        series.append(('Node', list(map(json.loads, node.read_text().splitlines())), 240))
    for label, rows, n in series:
        if len(rows) != 2 * n:
            raise ValueError(f"Incomplete {label} measurements")
        for ef in (34, 96):
            group = [row for row in rows if row['ef'] == ef]
            if sorted(row['round'] for row in group) != list(range(n)):
                raise ValueError(f"Invalid {label} rounds for ef={ef}")
            for row in group:
                if label != 'sustained':
                    if row.get('language') != label.lower():
                        raise ValueError(f"Expected {label} measurements")
                else:
                    validate_window(row, sustained=True)
                    if row['mode'] != 'mixed' or any(
                        row[s]['queries'] / row[s]['qps'] < seconds - 1e-6 for s in ('baseline', 'candidate')
                    ):
                        raise ValueError("Short or inactive sustained window")
            if label == "sustained" and profile in ("refresh-ci", "release"):
                failed |= regression(f"sustained ef={ef} writer batches/s", writer_rates(group), -.10,
                                     precise=precise)
            for metric, limit in [('qps', -.10), ('p95_us', .15), ('p99_us', .25)]:
                pairs = [(r['baseline'][metric], r['candidate'][metric]) for r in group]
                failed |= regression(f'{label} ef={ef} {metric}', pairs, limit, precise=precise)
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
    precise = profile in ("release", "historical")
    controls = directory / "extended/batch.json"
    if profile == "release":
        writes = json.loads(controls.read_text())
        for key in ("python", "node", "flat"):
            if len(writes[key]) != 240:
                raise ValueError("Expected 240 equal-input write pairs")
            failures.append(regression(f"{key} equal input ms", writes[key], .15, precise=True))
    counts = dict(python=48, node=48, flat=48, refresh=16)
    if profile == "refresh-ci" or "catchup" in batch:
        counts["catchup"] = 16
    for name, count in counts.items():
        if len(batch.get(name, [])) != count:
            raise ValueError(f'Incomplete {name} run')
        failures.append(regression(name + ' ms', batch[name], .15, precise=precise))
    for ef in (34, 96):
        for mode in ('warm', 'mixed'):
            group = [r for r in rows if r['ef'] == ef and r['mode'] == mode]
            if sorted(r['round'] for r in group) != list(range(rounds)):
                raise ValueError(f'Missing or duplicate round for {mode} ef={ef}')
            if mode == "mixed":
                rates = writer_rates(group)
                failures.append(regression(f"mixed ef={ef} writer batches/s", rates, -.10, precise=precise))
            for metric, limit in [('qps', -.10), ('p95_us', .15), ('p99_us', .25)]:
                pairs = [(r['baseline'][metric], r['candidate'][metric]) for r in group]
                failures.append(regression(f'{mode} ef={ef} {metric}', pairs, limit, precise=precise))
    if profile:
        if precise and rounds != 96:
            raise ValueError("Expected 96 short release pairs")
        failures.append(check_extended(directory, audit, profile))
    return any(failures)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('rounds', type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--ci', dest='profile', action='store_const', const='ci',
                      help='replay four-pair sustained CI runs through v0.1.9')
    mode.add_argument('--refresh-ci', dest='profile', action='store_const', const='refresh-ci',
                      help='require catch-up and 12 sustained pairs per setting')
    mode.add_argument('--historical', dest='profile', action='store_const', const='historical',
                      help='replay older trials without the extended Node and equal-input controls')
    mode.add_argument('--release', dest='profile', action='store_const', const='release')
    args = parser.parse_args()
    sys.exit(check(args.directory, args.rounds, args.profile))
