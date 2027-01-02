"""Validate the complete fixed-work v0.1.9 baseline before printing any results."""
import argparse
import itertools
from math import ceil, isclose, isfinite
from pathlib import Path
import re
from statistics import median

if __package__:
    from .report_scale import check, load, paired
else:
    from report_scale import check, load, paired

ARMS = ("old", "new", "faiss")
NAMES = ("v0.1.8", "Candidate", "Faiss + log")
CELLS = tuple(itertools.product((1, 4, 8), (95, 99)))
SIZES = (1, 10)
ORDERS = tuple(itertools.permutations(ARMS))
ROOT = Path(__file__).resolve().parents[1]


def valid_hash(value):
    return bool(re.fullmatch("[0-9a-f]{64}", value))


def verify_cores(cpus, topology):
    seen = set()
    for cpu, siblings in zip(cpus, topology, strict=True):
        group = set()
        for part in siblings.split(","):
            a, b = int(part.split("-")[0]), int(part.split("-")[-1])
            group.update(range(a, b+1))
        check(cpu in group and group.isdisjoint(seen), "physical core overlap")
        seen.update(group)


def verify_environment(size, start, end, ready, cpu_count):
    check(start["event"] == "start" and end["event"] == "complete"
          and start["size"] == end["size"] == size, "invalid run boundaries")
    check(start["core_group"] is True and len(start["cpus"]) == len(start["siblings"]) == cpu_count,
          "reader and writer isolation")
    verify_cores(start["cpus"], start["siblings"])
    check(start["limits"] == {"memory.min": 8 << 30, "memory.max": 96 << 30, "memory.swap.max": 0}
          and end["memory_hits"] == end["swap"] == 0 and 0 < end["peak_bytes"] <= 96 << 30,
          "memory limits")
    observed = start["quota_observed"]
    check(any(observed) and all(isinstance(x, bool) for x in observed)
          and end["throttle_delta"] == [0 if x else None for x in observed], "quota accounting")

    reference = load(ROOT / "results/v0.1.8/linux-x64-search" / f"{size}m.jsonl")[1:4]
    for r, arm in zip(ready, ARMS, strict=True):
        check((r["event"], r["arm"]) == ("ready", arm) and valid_hash(r["native"]), "engine readiness")
        check(r["faiss"] == ("1.16.1" if arm == "faiss" else None), "Faiss version")
        ref = reference[2 if arm == "faiss" else 1]
        for t in (95, 99):
            cfg, prior = r["audit"][str(t)], ref["settings"][str(t)]
            check(cfg["ef"] == prior["ef"] and cfg["digest"] == prior["digest"]
                  and cfg["strict"] == prior["strict"] and t/100 <= cfg["strict"] <= 1,
                  "changed snapshot or missed recall")


def audit(size, records, *, repeat=False):
    cells, rounds = ([(8, 95)], 72) if repeat else (CELLS, 12)
    check(len(records) == 17 + 3*len(cells)*(rounds+1), "incomplete or unexpected record count")
    start, *middle, end = records
    ready = middle[:3]
    verify_environment(size, start, end, ready, 9)
    check(all(0 < r["prime_ms"] < float("inf") for r in ready), "invalid priming time")
    check(len({r["native"] for r in ready}) == 1, "this control requires byte-identical engines")
    rows = iter(middle[3:])
    windows, refresh = [], []
    counts = dict.fromkeys(ARMS, 31)
    for readers, target in cells:
        for trial in range(-1, rounds):
            for arm in ORDERS[trial % 6]:
                r = next(rows)
                check((r["arm"], r["readers"], r["target"]) == (arm, readers, target)
                      and 0 <= r["pressure"] <= 1.01, "order or pressure")
                if trial == -1:
                    check(r["event"] == "warm", "missing warm-up")
                    continue
                check(r["event"] == "window" and r["trial"] == trial and r["queries"] == 2048,
                      "incomplete window")
                counts[arm] += 28
                check(r["added"] == counts[arm] and len(r["sync_us"]) == 7
                      and 1 <= r["overlap"] <= 7, "missing concurrent write")
                metrics = [r["qps"], r["p95_us"], r["p99_us"], *r["sync_us"]]
                check(all(isfinite(x) and x > 0 for x in metrics) and r["p95_us"] <= r["p99_us"]
                      and isclose(r["rows_s"], r["qps"]*28/2048), "invalid measurements")
                windows.append(r)
    for arm in ARMS:
        for goal in (2047, 2048, 2049):
            r = next(rows)
            check((r["event"], r["arm"], r["added"]) == ("refresh", arm, goal)
                  and 0 < r["refresh_ms"] <= r["since_ack_ms"] < float("inf")
                  and r["peak_kib"] > 0, "missing visibility check")
            refresh.append(r)
    hashes = set()
    for arm in ARMS:
        r = next(rows)
        check((r["event"], r["arm"], r["rows"]) == ("reopen", arm, size*10**6+2049)
              and valid_hash(r["log_sha256"]), "missing reopen")
        hashes.add(r["log_sha256"])
    check(len(hashes) == 1 and not list(rows), "different logs or unexpected records")
    return ready, windows, refresh, end


def rescore(size, ready, rows):
    check(len(rows) == 6 and len({r["truth"] for r in rows}) == 1, "expanded ground truth")
    for r, (arm, t) in zip(rows, itertools.product(ARMS, (95, 99))):
        check((r["size"], r["arm"], r["target"], r["rows"]) == (size, arm, t, size*10**6+2049)
              and r["ef"] == ready[ARMS.index(arm)]["audit"][str(t)]["ef"], "reopen settings")
        check(valid_hash(r["truth"]) and valid_hash(r["ranked"]) and 0 < r["new_hits"] <= 20480
              and t/100 <= r["strict"] <= r["recall"] <= 1, "reopened recall or missing new IDs")
    for i in (0, 1):
        check(rows[i]["ranked"] == rows[i+2]["ranked"], "reopened rankings disagree")


def values(series, metric):
    return [r[metric] for r in series]


def cell(rows):
    return " / ".join(f"{median(values(rows, metric)):,.0f}" for metric in ("qps", "p95_us", "p99_us"))


def report(directory):
    post = load(directory/"reopen.jsonl")
    check(len(post) == 12, "missing post-refresh evidence")
    builds = {}
    for line in (directory/"build.sha256").read_text().splitlines():
        h, name = line.split()
        check(valid_hash(h) and name not in builds, "invalid build digest")
        builds[name] = h
    # Each extension embeds a different build path. The engine bytes must match.
    for arm in ARMS[:2]:
        check(valid_hash(builds[arm+"/python/vector_db/_native.abi3.so"]), "missing extension")
    for filename in ("libvector_db.so", "python/vector_db/__init__.py", "python/vector_db/libvector_db.so.1"):
        check(builds["old/"+filename] == builds["new/"+filename], "different controls")
    check(builds["old/libvector_db.so"] == builds["old/python/vector_db/libvector_db.so.1"],
          "library differs from Python load target")
    recall, timing, changes, writes, visibility, limits = [], [], [], [], [], []
    for size in SIZES:
        ready, windows, refresh, end = audit(size, load(directory / f"{size}m.jsonl"))
        check(ready[0]["native"] == builds["old/libvector_db.so"], "wrong engine")
        scores = [r for r in post if r["size"] == size]
        rescore(size, ready, scores)
        for r in scores:
            i = ARMS.index(r["arm"])
            cfg = ready[i]["audit"][str(r["target"])]
            recall.append(f"| {size}M | {r['target']}% | {NAMES[i]} | {r['ef']} | {cfg['strict']:.3%} | "
                          f"{r['strict']:.3%} | {r['recall']:.3%} | {r['new_hits']} |")
        for readers, target in CELLS:
            label = f"| {size}M | {target}% | {readers} |"
            series = [[r for r in windows if (r["readers"], r["target"], r["arm"]) ==
                       (readers, target, arm)] for arm in ARMS]
            timing.append(label + " " + " | ".join(map(cell, series)) + " |")
            old, new, faiss = series
            cells = [paired(values(new, metric), values(old, metric)) for metric in ("qps", "p95_us", "p99_us")]
            cells.append(paired(values(new, "qps"), values(faiss, "qps")))
            changes.append(label + " " + " | ".join(cells) + " |")
            for name, group in zip(NAMES, series):
                sync = sorted(t for r in group for t in r["sync_us"])
                writes.append(f"{label} {name} | {median(values(group, 'rows_s')):,.1f} | "
                              f"{median(sync):,.0f} | {sync[ceil(.95*len(sync))-1]:,.0f} | "
                              f"{sum(values(group, 'overlap'))}/{len(sync)} |")
        for i, name in enumerate(NAMES):
            group = refresh[3*i:3*i+3]
            times = " | ".join(f"{r['refresh_ms']:,.2f}" for r in group)
            visibility.append(f"| {size}M | {name} | {times} | {max(values(group, 'peak_kib'))/1024:,.0f} |")
        pressure = values(windows, "pressure")
        limits.append(f"- {size}M had {len(windows)} timed windows. Median full CPU pressure was "
                      f"{median(pressure):.2%}, maximum {max(pressure):.2%}. Cgroup peak was "
                      f"{end['peak_bytes']/2**30:.2f} GiB.")
    primary = load(directory/"10m.jsonl")
    followup = load(directory/"repeat10.jsonl")
    cfg, extra, extra_refresh, _ = audit(10, followup, repeat=True)
    check(cfg[0]["native"] == builds["old/libvector_db.so"] and
          followup[-2]["log_sha256"] == primary[-2]["log_sha256"], "different repeat workload")
    extra_series = [[row for row in extra if row["arm"] == arm] for arm in ARMS]
    extra_cells = " | ".join(map(cell, extra_series))
    extra_metrics = " | ".join(paired(values(extra_series[1], key), values(extra_series[0], key))
                               for key in ("qps", "p95_us", "p99_us"))
    extra_pressure = values(extra, "pressure")
    extra_visibility = " / ".join(f"{r['refresh_ms']/1000:.2f}" for r in extra_refresh if r["arm"] == "new")
    return "\n".join([
        "# Mixed search and synced append baseline", "",
        "[Method, scope and replay](README.md) · 12 rounds per cell · 2,048 held-out queries per window.", "",
        "## Recall at 10", "",
        "Strict recall counts exact ID overlap. The second pass includes all 2,049 new rows. "
        "New hits count top-ten results from those rows across 20,480 returned IDs.", "",
        "| Rows | Target | Engine | ef | Pinned strict | Reopened strict | Reopened tie-aware | New hits |",
        "|---|---|---|---:|---:|---:|---:|---:|", *recall, "",
        "## Mixed throughput and search tails", "",
        "Median QPS / p95 µs / p99 µs. Throughput includes waiting for the final synced write. "
        "Search latency covers the query call. All arms use synced Vector DB logs.", "",
        "| Rows | Target | Readers | v0.1.8 | Candidate | Faiss + log |",
        "|---|---|---:|---:|---:|---:|", *timing, "",
        "## Median paired changes", "",
        "Candidate relative to v0.1.8, except the last column. Brackets show descriptive 95% "
        "paired bootstrap intervals from 10,000 draws. Both Vector DB builds use identical engine bytes.", "",
        "| Rows | Target | Readers | QPS | p95 | p99 | QPS vs Faiss + log |",
        "|---|---|---:|---:|---:|---:|---:|", *changes, "",
        "## Additional 10M run at 95% with eight readers", "",
        "The follow-up uses 72 rounds with the same query set, engine bytes, write mix "
        "and final log digest. It leaves all 12 primary rounds in the tables above.", "",
        "| v0.1.8 | Candidate | Faiss + log |", "|---:|---:|---:|", f"| {extra_cells} |", "",
        "| Paired QPS | Paired p95 | Paired p99 |", "|---:|---:|---:|", f"| {extra_metrics} |", "",
        f"Full CPU pressure over the follow-up windows had a median of {median(extra_pressure):.2%} "
        f"and a maximum of {max(extra_pressure):.2%}.", "",
        "## Synced writer", "",
        "Rows/s reflects the offered mix. Batch time covers the four-row SDK call including sync. "
        "Overlap counts acknowledgements within the active search interval. All calls completed.", "",
        "| Rows | Target | Readers | Engine | Median rows/s | Batch p50 µs | Batch p95 µs | Overlap |",
        "|---|---|---:|---|---:|---:|---:|---:|", *writes, "",
        "## Refresh and visibility", "",
        "One sample per boundary in milliseconds from refresh start through the first successful "
        "lookup. The first column adds 2,047 rows, the next two add one each. "
        "Faiss incorporates the logged tail in memory with readers stopped. RSS is per process.", "",
        "| Rows | Engine | At 2,047 | At 2,048 | At 2,049 | Peak MiB |",
        "|---|---|---:|---:|---:|---:|", *visibility, "",
        f"The 10M repeat measured {extra_visibility} seconds for the same three candidate refreshes.", "",
        "## Isolation and log checks", "", *limits, "",
        "No memory-limit hits or swap. Available ancestor counters recorded no throttling. "
        "The leaf CPU counter was unavailable. The three full logs matched at each scale after reopening.",
    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(report(parser.parse_args().directory))
