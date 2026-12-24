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


    extended = root / "extended"
    if (extended / "batch.json").exists():
        print("\n| Same input format | Median ms | Paired change (95% interval) |")
        print("|---|---:|---:|")
        writes = json.loads((extended / "batch.json").read_text())
        for name in ("python", "node", "flat"):
            if len(writes[name]) != 240:
                raise ValueError("Incomplete extended write comparison")
            values, change = summarize(writes[name], 3)
            print(f"| {name} | {values} | {change} |")

    if (extended / "java.jsonl").exists():
        print("\n| Extended client | ef | Metric | Baseline → candidate | Paired change (95% interval) |")
        print("|---|---:|---|---:|---:|")
        for lang in ("java", "node"):
            path = extended / (lang + ".jsonl")
            if lang == "node" and not path.exists():
                continue
            rows = list(map(json.loads, path.read_text().splitlines()))
            if len(rows) != 480 or any(r["language"] != lang for r in rows):
                raise ValueError(f"Unexpected {lang} measurements")
            for ef in (34, 96):
                group = [r for r in rows if r["ef"] == ef]
                if sorted(r["round"] for r in group) != list(range(240)):
                    raise ValueError(f"Incomplete extended {lang} run")
                for metric in ("qps", "p95_us", "p99_us"):
                    values, change = summarize([(r["baseline"][metric], r["candidate"][metric]) for r in group])
                    print(f"| {lang} | {ef} | {metric} | {values} | {change} |")

    if (root / "faiss.jsonl").exists() or (root / "direct.jsonl").exists():
        report_extra(root, audit)

    if (root / "heldout.jsonl").exists():
        report_heldout(root)
    if (extended / "faiss.jsonl").exists():
        report_precision(root)
    if (extended / "visibility.jsonl").exists():
        report_visibility(root)
    if (extended / "post-refresh.jsonl").exists():
        report_post_refresh(root)


def report_post_refresh(root):
    directory = root / "extended"
    runs = [directory / "post-refresh.jsonl"]
    if (directory / "post-refresh-2.jsonl").exists():
        runs.extend(directory / f"post-refresh-{n}.jsonl" for n in range(2, 5))
    expected = None
    groups = []
    for run in runs:
        header, *rows = map(json.loads, run.read_text().splitlines())
        if len(rows) != 192 or (expected is not None and expected != header):
            raise ValueError("Expected 96 post-refresh pairs per target with matching rankings")
        expected = header
        for ef, target in [(34, .95), (96, .99)]:
            recall = header["audit"][str(ef)]["recall"]
            order = sorted(r["round"] for r in rows if r["ef"] == ef)
            if not target <= recall <= 1 or order != list(range(96)):
                raise ValueError("Invalid post-refresh measurements")
        groups.append(rows)

    print("\n| Warm on 50,064 rows | Trial | Metric | Baseline → candidate | Paired change (95% interval) |")
    print("|---:|---|---|---:|---:|")
    series = [(str(i), rows) for i, rows in enumerate(groups, start=1)]
    if len(groups) > 1:
        series.append(("All", [row for trial in groups for row in trial]))
    for ef in (34, 96):
        recall = expected["audit"][str(ef)]["recall"]
        for label, rows in series:
            group = [r for r in rows if r["ef"] == ef]
            for key in ("qps", "p95_us", "p99_us"):
                values, change = summarize([(r["baseline"][key], r["candidate"][key]) for r in group])
                print(f"| {recall:.3%} | {label} | {key} | {values} | {change} |")


def report_visibility(root):
    rows = list(map(json.loads, (root / "extended/visibility.jsonl").read_text().splitlines()))
    if len(rows) != 24:
        raise ValueError("Expected 12 visibility pairs per target")
    print("\n| Refreshed recall | Metric | Baseline → candidate | Paired change (95% interval) |")
    print("|---:|---|---:|---:|")
    for ef, target in [(34, .95), (96, .99)]:
        group = [r for r in rows if r["ef"] == ef]
        if sorted(r["round"] for r in group) != list(range(12)):
            raise ValueError("Incomplete visibility rounds")
        recalls = set()
        for row in group:
            for side in ("baseline", "candidate"):
                sample = row[side]
                delays = sample["visibility_ms"]
                if (sample["rows"] != 50064 or sample["ef"] != ef or sample["background"] <= 0
                        or len(delays) != 8 or not all(math.isfinite(t) and t > 0 for t in delays)
                        or not target <= sample["recall"] <= 1):
                    raise ValueError("Incomplete or invalid visibility audit")
                sample["batch visibility ms"] = median(delays)
                recalls.add(sample["recall"])
        if len(recalls) != 1:
            raise ValueError("Mismatched refreshed recall")
        for key in ("batch visibility ms", "p95_us", "p99_us"):
            values, change = summarize([(r["baseline"][key], r["candidate"][key]) for r in group])
            print(f"| {min(recalls):.3%} | {key} | {values} | {change} |")


def report_precision(root):
    print("\n| Query set | Target | Mode | Baseline QPS | Candidate QPS | Paired change (95% interval) | Faiss QPS |")
    print("|---|---|---|---:|---:|---:|---:|")
    for name in ("faiss.jsonl", "heldout.jsonl"):
        header, *rows = map(json.loads, (root / "extended" / name).read_text().splitlines())
        reference = json.loads((root / name).read_text().splitlines()[0])
        if header != reference or len(rows) != 240:
            raise ValueError(f"Different recall audit or incomplete extended {name}")
        label = "Original" if name == "faiss.jsonl" else "Held-out"
        for key, target in ((34, .95), (96, .99)):
            group = [r for r in rows if r["ef"] == key]
            if sorted(r["round"] for r in group) != list(range(120)):
                raise ValueError("Incomplete extended comparison")
            for mode in (("single",) if name == "faiss.jsonl" else ("single", "batch")):
                old, new, ref = [[r[f"{b}_{mode}"] for r in group] for b in ("old", "new", "faiss")]
                if not all(math.isfinite(x) and x > 0 for x in ref):
                    raise ValueError("Invalid Faiss throughput")
                _, change = summarize(list(zip(old, new, strict=True)), 0)
                print(f"| {label} | {target:.0%} | {mode} | {median(old):,.0f} | "
                      f"{median(new):,.0f} | {change} | {median(ref):,.0f} |")


    print("\n| Single-query paired QPS change | 30 pairs | 120 pairs | All 150 pairs |")
    print("|---|---:|---:|---:|")
    for name, label in (("faiss.jsonl", "Original"), ("heldout.jsonl", "Held-out")):
        trials = [list(map(json.loads, (parent / name).read_text().splitlines()[1:]))
                  for parent in (root, root / "extended")]
        for key, target in ((34, .95), (96, .99)):
            changes = []
            for series in (*trials, trials[0] + trials[1]):
                pairs = [(r["old_single"], r["new_single"]) for r in series if r["ef"] == key]
                changes.append(summarize(pairs)[1])
            print(f"| {label} {target:.0%} | " + " | ".join(changes) + " |")


def report_heldout(root):
    header, *rows = map(json.loads, (root / "heldout.jsonl").read_text().splitlines())
    engines = header["audits"]
    if engines["old"] != engines["new"] or len(rows) != 60:
        raise ValueError("Mismatched held-out rankings or sample count")
    print("\n| Held-out target | Mode | SDK recall (ef) | Faiss recall (ef) | Baseline QPS | Candidate QPS | Paired change (95% interval) | Faiss QPS |")
    print("|---|---|---:|---:|---:|---:|---:|---:|")
    for label, target, floor in [(34, .95, .953), (96, .99, .9915)]:
        sdk = engines["new"][str(label)]
        faiss = engines["faiss"]["settings"][str(label)]
        for info in (sdk, faiss):
            if not (0 <= info["previous_recall"] < info["floor"] <= info["calibration"] <= 1
                    and math.isclose(info["floor"], floor) and target <= info["recall"] <= 1):
                raise ValueError("Invalid held-out calibration or recall")
        group = [row for row in rows if row["ef"] == label]
        if sorted(row["round"] for row in group) != list(range(30)):
            raise ValueError("Missing held-out pairs")
        for mode in ("single", "batch"):
            old, new, ref = [[r[f"{b}_{mode}"] for r in group] for b in ("old", "new", "faiss")]
            if not all(math.isfinite(x) and x > 0 for x in ref):
                raise ValueError("Invalid Faiss throughput")
            _, change = summarize(list(zip(old, new, strict=True)), 0)
            print(f"| {target:.0%} | {mode} | {sdk['recall']:.3%} ({sdk['ef']}) | "
                  f"{faiss['recall']:.3%} ({faiss['ef']}) | {median(old):,.0f} | "
                  f"{median(new):,.0f} | {change} | {median(ref):,.0f} |")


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
