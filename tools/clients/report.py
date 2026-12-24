"""Summarize paired SDK trials as Markdown using only the standard library."""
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


    extended = root / "extended/java.jsonl"
    if extended.exists():
        rows = list(map(json.loads, extended.read_text().splitlines()))
        if len(rows) != 480 or any(r["language"] != "java" for r in rows):
            raise ValueError("Unexpected Java measurements")
        print("\n| Java extended | Median p95 µs | Paired time change (95% interval) |")
        print("|---|---:|---:|")
        for ef in (34, 96):
            group = [r for r in rows if r["ef"] == ef]
            if sorted(r["round"] for r in group) != list(range(240)):
                raise ValueError("Incomplete extended Java run")
            values, change = summarize([(r["baseline"]["p95_us"], r["candidate"]["p95_us"]) for r in group])
            print(f"| ef={ef} | {values} | {change} |")

    if (root / "faiss.jsonl").exists() or (root / "direct.jsonl").exists():
        report_extra(root, audit)


def report_extra(root, audit):
    header, *trials = map(json.loads, (root / "faiss.jsonl").read_text().splitlines())
    engines = header["audits"]
    if engines["old"] != engines["new"] or len(trials) != 60:
        raise ValueError("Different SDK results or missing trials")
    print("\n| Recall target | SDK recall | Faiss recall (ef) | Baseline | Candidate | Faiss | Candidate batch | Faiss batch |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for ef, target in [(34, .95), (96, .99)]:
        index = engines["faiss"]["settings"][str(ef)]
        sdk = engines["new"][str(ef)]
        if (not index["previous_recall"] < target <= index["recall"] <= 1 or
                any(sdk[k] != v for k, v in audit[str(ef)].items())):
            raise ValueError("Inconsistent recall audit")
        values = [t for t in trials if t["ef"] == ef]
        if sorted(t["round"] for t in values) != list(range(30)):
            raise ValueError("Incomplete Faiss comparison")
        cells = []
        for key in ("old_single", "new_single", "faiss_single", "new_batch", "faiss_batch"):
            samples = [v[key] for v in values]
            if not all(math.isfinite(x) and x > 0 for x in samples):
                raise ValueError("Invalid throughput")
            cells.append(f"{median(samples):,.0f}")
        print(f"| {target:.0%} | {sdk['recall']:.3%} | {index['recall']:.3%} ({index['ef']}) | "
              + " | ".join(cells) + " |")

    header, *trials = map(json.loads, (root / "direct.jsonl").read_text().splitlines())
    if [t["round"] for t in trials] != list(range(16)):
        raise ValueError("Incomplete direct API comparison")
    print("\n| Repeated operation | Median µs | Paired time change (95% interval) |")
    print("|---|---:|---:|")
    for key, label in [("open_us", "Open and close"), ("info_us", "Info"),
                       ("direct_us", "Direct exact search"), ("session_us", "Pinned exact search")]:
        values, change = summarize([(t["old"][key], t["new"][key]) for t in trials])
        print(f"| {label} | {values} | {change} |")
    values, change = summarize([(t["new"]["session_us"], t["new"]["batch_us"]) for t in trials])
    print(f"| Candidate pinned single → direct batch, per query | {values} | {change} |")
    rss = []
    for name in ("old", "new"):
        samples = [s["readers_kib"] - s["before_kib"] for s in header["rss"][name]]
        if len(samples) != 5 or min(samples) <= 0:
            raise ValueError("Invalid reader memory samples")
        rss.append(median(samples) / 1024)
    print(f"\nEight exact readers added {rss[0]:.2f} MiB → {rss[1]:.2f} MiB of resident memory.")


if __name__ == '__main__':
    report(Path(sys.argv[1]))
