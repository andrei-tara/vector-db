"""Validate raw v0.1.8 evidence and render the paired throughput and latency tables."""
import argparse
from collections import Counter
import itertools
import json
from math import isfinite
from pathlib import Path
import random
import re
from statistics import median

ARMS = ("old", "new", "faiss")
TARGETS = (95, 99)
READERS = (1, 4, 8)
TRIALS = 12
SIZES = (1, 10)


def check(ok, description):
    if not ok:
        raise ValueError(description)


def load(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def paired(a, b):
    changes = [100*(x/y-1) for x, y in zip(a, b, strict=True)]
    rng = random.Random(20261226)
    draws = sorted(median(rng.choices(changes, k=len(changes))) for _ in range(10000))
    return f"{median(changes):+.2f}% [{draws[249]:+.2f}, {draws[9749]:+.2f}]"


def read_runs(directory, size, *, control=False):
    targets = (95,) if control else TARGETS
    data = load(directory / ("control10.jsonl" if control else f"{size}m.jsonl"))
    check(len(data) >= 5, "missing run or calibration records")
    begin, end = data[0], data[-1]
    check(begin["event"] == "start" and end["event"] == "complete", "incomplete run")
    check(begin["size"] == end["size"] == size, "wrong scale")
    check(len(begin["siblings"]) == len(begin["cpus"]) == 8 and begin["cookie"], "CPU group")
    occupied = set()
    for cpu, siblings in zip(begin["cpus"], begin["siblings"], strict=True):
        group = set()
        for part in siblings.split(","):
            first, _, last = part.partition("-")
            group.update(range(int(first), int(last or first) + 1))
        check(cpu in group and group.isdisjoint(occupied), "CPU sibling overlap")
        occupied.update(group)
    check(begin["limits"] == {"memory.min": str(8 << 30), "memory.max": str(64 << 30),
                              "memory.swap.max": "0"}, "unexpected limits")
    check(all(end["snapshot"][k] == 0 for k in ("swap", "maximum", "throttled")), "resource limit")
    checks = data[1:4]
    check([c["arm"] for c in checks] == list(ARMS), "missing calibration")
    check(checks[0]["settings"] == checks[1]["settings"], "inconsistent rankings")
    check(checks[0]["version"] == checks[1]["version"], "different engines in baseline experiment")
    for c in checks:
        check(c["event"] == "calibrated" and c["size"] == size, "calibration metadata")
        check(set(c["settings"]) == {str(t) for t in targets}, "missing or extra recall level")
        for t in targets:
            setting = c["settings"][str(t)]
            check(setting["floor"] == {95: .956, 99: .9935}[t], "wrong calibration floor")
            check(0 <= setting["previous"] < setting["floor"] <= setting["train"] <= 1, "calibration")
            check(re.fullmatch("[0-9a-f]{64}", setting["digest"]), "ranking digest")
            check(all(t/100 <= setting[k] <= 1 for k in ("strict", "recall")), "recall floor")
            check(all(c["scores"][str(setting["ef"]-i)] == setting[key]
                      for i, key in enumerate(("train", "previous"))), "calibration evidence")
    orders = list(itertools.permutations(ARMS))
    expected = [(n, t, trial, arm) for n in READERS for t in targets
                for trial in range(-2, TRIALS) for arm in orders[trial % 6]]
    windows = data[4:-1]
    for row, key in zip(windows, expected, strict=True):
        check(row["event"] == "window" and row["size"] == size, "window metadata")
        check(tuple(row[k] for k in ("readers", "target", "trial", "arm")) == key, "order or pairing")
        check(all(isfinite(row[k]) and row[k] > 0 for k in ("qps", "p50_us", "p95_us", "p99_us")),
              "invalid performance sample")
        check(row["p50_us"] <= row["p95_us"] <= row["p99_us"], "percentile order")
        check(0 <= row["pressure"] <= 1.01, "invalid CPU pressure")
    return checks, [r for r in windows if r["trial"] >= 0], end["snapshot"]


def verify_recovery(data):
    cases = ("after", "during", "space", "full")
    counts = Counter((r["arm"], r["fault"]["scenario"], r["trial"]) for r in data)
    check(counts == Counter(itertools.product(ARMS[:2], cases, range(3))), "incomplete fault matrix")

    def observed(phase):
        return [(int(n), int(t)) for n, t in re.findall(r"VERIFIED rows=(\d+) tail=(\d+)",
                                                        "\n".join(phase["events"]))]

    for r in data:
        f, recovery = r["fault"], r["recovery"]
        case = f["scenario"]
        check(recovery["scenario"] == "recover", "wrong guest phase")
        check((r["repair"] is not None) == (case == "full"), "missing or extra repair boot")
        for phase in [f, recovery] + ([r["repair"]] if case == "full" else []):
            check(phase["writes"] > 0 and phase["flushes"] > 0 and "GUEST_MOUNTED" in phase["events"],
                  "no guest flush or mount")
            check(not any(s.startswith(("FAIL", "ERROR", "UNEXPECTED", "GUEST_EXIT")) for s in phase["events"]),
                  "guest failure")
        check("ACK 256" in f["events"] and "RECOVERED" in recovery["events"], "missing acknowledgement")
        check("Vector ID already exists." in recovery["events"], "duplicate check")
        n = 256 if case == "during" else 8448
        check(observed(recovery) == [(n, 0), (n+1, 0)], "unexpected replay")
        if case == "after":
            check("ACK 8448" in f["events"], "missing second acknowledgement")
        if case == "during":
            check("ARM" in f["events"] and "ACK 8448" not in f["events"], "cut timing")
            check("CUT_PENDING" in f["events"] and f["pending_bytes"] >= 65536, "missing write interruption")
        if case in ("full", "space"):
            check(any("No space left on device" in line for line in f["events"]), "missing ENOSPC")
            phase = r["repair"] if case == "full" else f
            check(any(line.startswith("ENOSPC free=") for line in f["events"]), "missing space check")
            observations = observed(phase)
            check(len(observations) == 2 and observations[1] == (8448, 0), "tail repair")
            n, tail = observations[0]
            check(256 <= n < 8448 and 0 < tail < 400, "missing partial record")
            check("Vector ID already exists." in phase["events"], "duplicate check before retry")
            if case == "full":
                check("CUT_FULL" in f["events"] and "REPAIRED" in phase["events"]
                      and phase["scenario"] == "resume", "power cut")
            else:
                check("SPACE_OK" in phase["events"], "missing in-place recovery")
    return len(data)


def report(directory):
    runs = {size: read_runs(directory, size) for size in SIZES}
    check([c["version"] for c in runs[1][0]] == [c["version"] for c in runs[10][0]],
          "changed engine between scales")
    lines = ["# Scale comparison", "",
             "Each timed window covers the same 2,048 held-out queries. Values are medians across 12 rounds. "
             "Each engine runs first, second and third four times apiece. "
             "QPS is total throughput across readers. Latencies are per request in microseconds.", "",
             "## Recall at 10", "",
             "| Rows | Target | Engine | ef | Calibration | Held-out | Strict ID overlap |",
             "|---|---|---|---:|---:|---:|---:|"]
    for size, (checks, _, _) in runs.items():
        for t in TARGETS:
            for config, label in zip(checks[1:], ("Both Vector DB builds", "Faiss")):
                s = config["settings"][str(t)]
                lines.append(f"| {size}M | {t}% | {label} | {s['ef']} | {s['train']:.3%} | "
                             f"{s['recall']:.3%} | {s['strict']:.3%} |")
    lines += ["", "## Throughput and tail latency", "",
              "Each engine cell shows QPS / p95 µs / p99 µs. Speedup is relative to one reader "
              "on the development build for that scale and target.", "",
              "| Rows | Target | Readers | v0.1.7 | Development | Faiss | Speedup |",
              "|---|---|---:|---:|---:|---:|---:|"]
    ratios = []
    for size, (_, windows, _) in runs.items():
        for t in TARGETS:
            for n in READERS:
                groups = [[r for r in windows if r["target"] == t and r["readers"] == n and r["arm"] == arm]
                          for arm in ARMS]
                qps = [[r["qps"] for r in group] for group in groups]
                fields = [" / ".join(f"{median(r[k] for r in group):,.0f}"
                                     for k in ("qps", "p95_us", "p99_us")) for group in groups]
                if n == 1:
                    single = median(qps[1])
                speedup = median(qps[1])/single
                key = f"| {size}M | {t}% | {n} |"
                lines.append(f"{key} {' | '.join(fields)} | {speedup:.2f}× |")
                ratios.append(f"{key} {paired(qps[1], qps[0])} | {paired(qps[1], qps[2])} |")
    lines += ["", "## Paired QPS changes", "",
              "The point estimate is the median of within-round percentage changes. Brackets show "
              "descriptive 95% percentile intervals from 10,000 paired bootstrap draws. Shared host load "
              "and serial dependence limit inference from these intervals.", "",
              "| Rows | Target | Readers | Development vs v0.1.7 | Development vs Faiss |",
              "|---|---|---:|---:|---:|", *ratios, "", "## Resource checks", ""]
    for size, (_, windows, snap) in runs.items():
        pressure = [r["pressure"] for r in windows]
        lines.append(f"- {size}M recorded {len(windows)} timed windows. Median full CPU pressure was "
                     f"{median(pressure):.2%}, maximum {max(pressure):.2%}. The cgroup memory peak was "
                     f"{snap['peak']/(1<<30):.2f} GiB.")
    control, windows, snap = read_runs(directory, 10, control=True)
    for c, original in zip(control, runs[10][0], strict=True):
        check(c["version"] == original["version"] and c["settings"]["95"] == original["settings"]["95"],
              "control engine or ranking changed")
    lines += ["", "## Separate 10M control at 95%", "",
              "The 1M index build finished on another core near the first single-reader windows. "
              "This repeat followed all fixture preparation and fault tests. The main results above "
              "retain every original window. Each cell shows median QPS / p95 µs / p99 µs.", "",
              "| Readers | v0.1.7 | Development | Faiss |", "|---:|---:|---:|---:|"]
    for n in READERS:
        cells = [" / ".join(f"{median(r[k] for r in windows if r['readers'] == n and r['arm'] == a):,.0f}"
                            for k in ("qps", "p95_us", "p99_us")) for a in ARMS]
        lines.append(f"| {n} | " + " | ".join(cells) + " |")
    lines += ["", f"The repeat recorded {len(windows)} timed windows. Median full CPU pressure was "
              f"{median(r['pressure'] for r in windows):.2%}, maximum {max(r['pressure'] for r in windows):.2%}. "
              f"The cgroup memory peak was {snap['peak']/(1<<30):.2f} GiB.", "",
              "All three runs ended with zero swap usage, memory-limit hits and CPU quota throttles. "
              "The cgroup peak includes charged memory only. Already cached shared pages can be charged elsewhere.",
              "", "## Recovery", ""]
    count = verify_recovery(load(directory / "recovery.jsonl"))
    lines.append(f"All {count} fault cases passed. See [the test design and limits](README.md#recovery).")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    print(report(parser.parse_args().directory), end="")
