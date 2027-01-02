"""Validate both live refresh runs, then summarize all samples with the standard library."""
import argparse
from math import isfinite
from pathlib import Path
from statistics import median

if __package__:
    from . import report_mixed as mixed
    from .report_scale import engine_hashes
else:
    import report_mixed as mixed
    from report_scale import engine_hashes

ARMS, check, load = mixed.ARMS, mixed.check, mixed.load
GOALS = (31, 63, 95, 127, 2046, 2048)
ROUNDS = 12
BASELINES = ("v0.1.8", "v0.1.9", "v0.1.10")


def audit(size, records, libraries, repeat=None, *,
          control=False, initial=False, dual=False, focus=False, full_repeat=False):
    cells, goals = mixed.CELLS, GOALS
    rounds = [36 if size == 10 and n == 8 and not control else ROUNDS for n, _ in cells]
    offset = 0
    if focus and size == 1:
        check(dual and repeat in range(12), "unexpected latency follow-up")
        cells, goals, rounds, offset = cells[:4], goals[:4], [0]*4, repeat % 6
    elif focus:
        check(size == 10 and dual and repeat is None, "unexpected four-reader follow-up")
        cells, goals, rounds = cells[:3], goals[:3], [0, 0, 48]
    elif repeat is not None:
        check(size == 1 and repeat in range(6), "unexpected repeat")
        if full_repeat:
            check(dual and not initial, "unexpected full repeat")
            rounds, offset = [6 if n == 8 else 0 for n, _ in cells], repeat
        elif initial:
            cells, goals, rounds, offset = cells[:1], goals[:1], [0], repeat
        else:
            cells, goals, rounds, offset = cells[-2:], goals[-2:], [6, 6], repeat
    check(len(records) == 8 + 3*sum(n+2 for n in rounds), "incomplete live run")
    start, *middle, end = records
    ready = middle[:3]
    mixed.verify_environment(size, start, end, ready, 11 if dual else 10)
    peaks = {}
    if dual:
        for r in ready:
            peak = r.get("initial_rss_peak")
            check(r.get("controllers") == start["cpus"][-2:] and type(peak) is int
                  and 0 < peak <= start["limits"]["memory.max"], "controller affinity or initial RSS")
            peaks[r["arm"]] = peak
    check([r["native"] for r in ready] == [*libraries, libraries[0]], "wrong engine or external log")
    events = iter(middle[3:])
    windows, scores = [], {}
    for case, ((readers, target), goal) in enumerate(zip(cells, goals, strict=True)):
        for trial in range(-1, rounds[case]):
            for arm in mixed.ORDERS[(case+trial+1+offset) % 6]:
                r = next(events)
                live = trial == -1
                check(tuple(r[k] for k in ("event", "case", "trial", "arm", "readers", "target", "goal"))
                      == ("live" if live else "steady", case, trial, arm, readers, target, goal),
                      "window order or workload changed")
                check((r["queries"] >= readers if live else r["queries"] == 2048)
                      and 0 <= r["pressure"] <= 1.01 and 0 < r["qps"] < float("inf")
                      and 0 < r["p95_us"] <= r["p99_us"] < float("inf"), "invalid search metrics")
                windows.append(r)
                if not live:
                    continue
                if dual:
                    peak = r.get("peak_rss_bytes")
                    check(type(peak) is int and peaks[arm] <= peak <= start["limits"]["memory.max"],
                          "invalid RSS high-water mark")
                    peaks[arm] = peak
                times = [r[k+"_ms"] for k in ("seed", "refresh", "writer", "offset", "visible",
                                               "catchup", "probe_visible", "adopt")]
                check(all(isfinite(v) and v > 0 for v in times), "invalid timing")
                lead = r["refresh_ms"] - r["offset_ms"] - r["writer_ms"]
                check(10 <= r["offset_ms"] < r["refresh_ms"] <= r["visible_ms"]
                      and r["ack_before_visible"] is (lead > 0)
                      and r["probe_visible_ms"]+1e-6 >= r["catchup_ms"]+max(0, lead),
                      "write missed refresh or inconsistent visibility")
                score = next(events)
                check((score["event"], score["arm"], score["case"], score["added"]) ==
                      ("audit", arm, case, goal+1), "wrong adopted generation")
                targets = ("95", "99") if goal == goals[-1] else (str(target),)
                check(set(score["audit"]) == set(targets), "missing recall verification")
                for t, config in score["audit"].items():
                    check(config["ef"] == ready[ARMS.index(arm)]["audit"][t]["ef"]
                          and int(t)/100 <= config["strict"] <= 1 and mixed.valid_hash(config["digest"]),
                          "live recall, ranking or breadth")
                scores[case, arm] = score["audit"]
        check(scores[case, "old"] == scores[case, "new"], "different post-refresh rankings")
    log_hashes = set()
    for arm in ARMS:
        r = next(events)
        check((r["event"], r["arm"], r["rows"]) == ("reopen", arm, size*10**6+goals[-1]+1)
              and mixed.valid_hash(r["log_sha256"]), "missing durable rows")
        log_hashes.add(r["log_sha256"])
    check(len(log_hashes) == 1 and not list(events), "durable logs differ")
    return ready, windows, scores


def table(title, description, header, rows):
    return "\n".join([f"## {title}", "", description, "", "| " + " | ".join(header) + " |",
                      "|---" + "|---:"*(len(header)-1) + "|", *rows])


def repeat_summary(directory, libraries, scores, log_hash, *, dual=False, full=False):
    rows, initial_hashes = [], set()
    for trial in range(6):
        records = load(directory / f"repeat-{trial}.jsonl")
        _, windows, followup = audit(1, records, libraries, repeat=trial, dual=dual, full_repeat=full)
        check(records[-2]["log_sha256"] == log_hash, "different repeat log")
        if full:
            check(followup == scores, "different repeated ranking")
        else:
            for arm in ARMS[:2]:
                for index in (0, 1):
                    check(followup[index, arm] == scores[len(GOALS)-2+index, arm], "different repeated ranking")
        rows.extend(windows)
        if dual:
            continue
        start = load(directory / f"initial-{trial}.jsonl")
        _, cold, ranks = audit(1, start, libraries, repeat=trial, initial=True)
        initial_hashes.add(start[-2]["log_sha256"])
        for arm in ARMS:
            check(ranks[0, arm]["95"] == scores[0, arm]["95"], "different first refresh")
        rows.extend(cold)
    cases = [(8, 99, "live"), (8, 99, "steady")]
    if full:
        cases = [(n, t, "live") for n, t in mixed.CELLS] + [(8, t, "steady") for t in (95, 99)]
    if not dual:
        check(len(initial_hashes) == 1, "inconsistent first writes")
        cases.insert(0, (1, 95, "live"))
    summary = []
    for readers, target, event in cases:
        groups = [[r for r in rows if (r["event"], r["arm"], r["target"], r["readers"])
                   == (event, arm, target, readers)] for arm in ARMS]
        label = f"| {readers} | {target}% | {event} | {len(groups[0])} | "
        timings = " | ".join(map(mixed.cell, groups))
        changes = [mixed.paired(mixed.values(groups[1], k), mixed.values(groups[0], k))
                   for k in ("qps", "p95_us", "p99_us")]
        summary.append(label + timings + " | " + " | ".join(changes) + " |")
    return summary, refresh_summary(rows, mixed.CELLS) if full else []


def refresh_summary(rows, cells):
    summary = []
    for readers, target in (*cells, (None, None)):
        groups = [[r for r in rows if r["event"] == "live" and r["arm"] == arm
                   and (readers is None or (r["readers"], r["target"]) == (readers, target))]
                  for arm in ARMS[:2]]
        fields = ("refresh_ms", "writer_ms", "catchup_ms", "probe_visible_ms")
        deltas = [mixed.paired(mixed.values(groups[1], k), mixed.values(groups[0], k)) for k in fields]
        elapsed = [[r["writer_ms"] + r["probe_visible_ms"] for r in g] for g in groups]
        deltas.append(mixed.paired(elapsed[1], elapsed[0]))
        label = f"{readers} | {target}%" if readers else "All | Both"
        summary.append(f"| {label} | {len(groups[0])} | " + " | ".join(deltas) + " |")
    return summary


def latency_summary(directory, libraries, scores):
    rows, hashes = [], set()
    for trial in range(12):
        records = load(directory / f"latency-{trial}.jsonl")
        _, windows, followup = audit(1, records, libraries, repeat=trial, dual=True, focus=True)
        hashes.add(records[-2]["log_sha256"])
        if trial == 0:
            reference = followup
        check(followup == reference, "inconsistent repeated latency rankings")
        for case in range(4):
            for arm in ARMS:
                for target, config in scores[case, arm].items():
                    check(followup[case, arm][target] == config, "changed latency follow-up ranking")
        rows.extend(windows)
    check(len(hashes) == 1, "inconsistent latency follow-up writes")
    return refresh_summary(rows, mixed.CELLS[:4])


def four_reader_summary(directory, libraries, scores):
    records = load(directory / "focus.jsonl")
    _, windows, followup = audit(10, records, libraries, dual=True, focus=True)
    for case in range(3):
        for arm in ARMS:
            for target, config in scores[case, arm].items():
                check(followup[case, arm][target] == config, "changed four-reader rankings")
    groups = [[r for r in windows if r["event"] == "steady" and r["arm"] == arm] for arm in ARMS]
    timing = " | ".join(map(mixed.cell, groups))
    change = " | ".join(mixed.paired(mixed.values(groups[1], key), mixed.values(groups[0], key))
                       for key in ("qps", "p95_us", "p99_us"))
    pressure = " / ".join(f"{max(mixed.values(rows, 'pressure')):.2%}" for rows in groups)
    return [f"| 48 | {timing} | {change} | {pressure} |"]


def report(directory, *, baseline_tag="v0.1.8"):
    libraries = engine_hashes(directory)
    post = load(directory / "reopen.jsonl")
    check(len(post) == 12, "missing reopen measurements")
    check(baseline_tag in BASELINES, "unknown baseline")
    dual = baseline_tag != "v0.1.8"
    names = (baseline_tag, *mixed.NAMES[1:])
    memory = []
    if dual:
        reference = mixed.ROOT / "results" / baseline_tag / "linux-x64-live"
        check(libraries[0] == engine_hashes(reference)[1], f"unexpected {baseline_tag} baseline")
        check(post == load(reference / "reopen.jsonl"), f"changed replay from {baseline_tag}")
    else:
        control = directory / "aligned"
        baseline = engine_hashes(control)
        check(baseline[0] == libraries[0] and baseline[1] != libraries[1], "wrong control builds")
        check(load(control / "reopen.jsonl") == post, "different replay results")
    timings, active, fixed, changes, recall, resources, earlier = [], [], [], [], [], [], []
    for size in mixed.SIZES:
        records = load(directory / f"{size}m.jsonl")
        ready, windows, scores = audit(size, records, libraries, dual=dual)
        if not dual:
            prior = load(control / f"{size}m.jsonl")
            _, first, old_scores = audit(size, prior, baseline, control=True)
            check(old_scores == scores and prior[-2]["log_sha256"] == records[-2]["log_sha256"],
                  "control rankings or payload changed")
        if size == 1:
            repeated, refresh = repeat_summary(directory, libraries, scores, records[-2]["log_sha256"],
                                               dual=dual, full=baseline_tag == "v0.1.10")
            if refresh:
                latency = latency_summary(directory, libraries, scores)
        elif dual:
            focused = four_reader_summary(directory, libraries, scores)
        reopened = [row for row in post if row["size"] == size]
        mixed.rescore(size, ready, reopened)
        for r in reopened:
            last = scores[len(GOALS)-1, r["arm"]][str(r["target"])]
            if r["arm"] != "faiss":
                check(last["digest"] == r["ranked"] and last["strict"] == r["strict"],
                      "live and cold vector rankings disagree")
            name = names[ARMS.index(r["arm"])]
            recall.append(f"| {size}M | {name} | {r['target']}% | {r['ef']} | {last['strict']:.3%} | "
                          f"{r['strict']:.3%} | {r['new_hits']} |")
        for i, (readers, target) in enumerate(mixed.CELLS):
            label = f"| {size}M | {readers} | {target}% | "
            if not dual:
                previous = [[r for r in first if r["case"] == i and r["arm"] == arm and r["trial"] >= 0]
                            for arm in ARMS[:2]]
                earlier.append(label + " | ".join(mixed.paired(mixed.values(previous[1], key),
                                                              mixed.values(previous[0], key))
                                                  for key in ("qps", "p95_us", "p99_us")) + " |")
            groups = [[r for r in windows if r["case"] == i and r["arm"] == arm] for arm in ARMS]
            live = [rows[0] for rows in groups]
            steady = [rows[1:] for rows in groups]
            active.append(label + " | ".join(mixed.cell([r]) for r in live) + " |")
            fixed.append(label + " | ".join(map(mixed.cell, steady)) + " |")
            metrics = [mixed.paired(mixed.values(steady[1], key), mixed.values(steady[0], key))
                       for key in ("qps", "p95_us", "p99_us")]
            changes.append(label + " | ".join(metrics) + " |")
            for r, name in zip(live, names):
                fields = ("refresh_ms", "writer_ms", "catchup_ms", "probe_visible_ms", "adopt_ms")
                timings.append(label + f"{name} | {r['goal']:,} | " +
                               " | ".join(f"{r[k]:,.2f}" for k in fields) + " |")
        for arm, name in zip(ARMS, names):
            rows = [r for r in windows if r["arm"] == arm]
            live = [r for r in rows if r["event"] == "live"]
            if dual:
                initial = ready[ARMS.index(arm)]["initial_rss_peak"]
                peak = max(mixed.values(live, "peak_rss_bytes"))
                phases = ("refresh_ms", "writer_ms", "catchup_ms", "probe_visible_ms")
                times = " | ".join(f"{median(mixed.values(live, k)):,.2f}" for k in phases)
                memory.append(f"| {size}M | {name} | {initial/2**30:.3f} | {peak/2**30:.3f} | {times} |")
            pressure = [r["pressure"] for r in rows if r["event"] == "steady"]
            resources.append(f"| {size}M | {name} | {sum(r['queries'] for r in live):,} | "
                             f"{sum(r['ack_before_visible'] for r in live)}/6 | "
                             f"{median(pressure):.2%} | {max(pressure):.2%} | "
                             f"{records[-1]['peak_bytes']/2**30:.2f} |")
    keys = ["Rows", "Readers", "Target"]
    units = "Each cell gives QPS / p95 / p99. Latencies are in microseconds."
    supplement = [
        table("1M follow-up", units + " Six fresh runs per workload rotate arm order. "
              + ("" if dual else "The first-write check ends at 32 additions. ")
              + ("Each run repeats all live windows and six fixed-work rounds at each eight-reader target. "
                 if refresh else "The eight-reader comparison includes "
                 "one live window at the 2,048-row boundary and six fixed-work rounds per run. ")
              + f"Paired changes compare the candidate with {baseline_tag}. Original measurements remain above.",
              ["Readers", "Target", "Phase", "Pairs", *names, "QPS change", "p95 change", "p99 change"],
              repeated)]
    if refresh:
        columns = ["Readers", "Target", "Pairs", "Refresh", "Writer", "Catch-up", "Ack to visible",
                   "Write start to visible"]
        supplement.append(table(
            "Repeated 1M refresh and writer timings",
            f"Median paired change from {baseline_tag} with descriptive 95% bootstrap intervals. "
            "Each workload ran once in each of the six engine orders. Negative values mean less time.",
            columns, refresh))
        supplement.append(table(
            "Independent 1M latency check through 128 additions",
            "Twelve more runs repeated the first four live windows with each engine order twice. "
            "These paired changes use the same units and baseline as above. The pooled rows combine "
            "different workloads and the intervals do not account for shared run conditions.",
            columns, latency))
    if dual:
        supplement.append(table(
            "10M follow-up at four readers and 95% recall",
            units + " Fresh copies reached the same 96 additions before timing. "
            "The last column shows maximum full CPU pressure in engine order. "
            f"Paired changes compare the candidate with {baseline_tag}.",
            ["Pairs", *names, "QPS change", "p95 change", "p99 change", "Max pressure"], focused))
    else:
        supplement.append(table(
            "Before the Linux memory hint", "The [earlier run](aligned/10m.jsonl) used "
            "cache-aligned private copies without the huge-page hint. These are its paired changes "
            "from v0.1.8 over 12 fixed-work rounds. It is a separate experiment.",
            [*keys, "QPS", "p95", "p99"], earlier))
    overview = [table(
        "Worker memory and refresh times",
        "Linux process peak RSS in GiB after setup and through the last catch-up. "
        "Timings are medians in milliseconds across six different workloads per scale.",
        ["Rows", "Engine", "Initial GiB", "Peak GiB", "Refresh", "Writer", "Catch-up", "Visibility"],
        memory)] if dual else []
    return "\n\n".join([
        "# Live refresh results on Linux x86-64",
        "See the [method and interpretation](README.md). All six workloads per scale are included.",
        *overview,
        table("Refresh and writer timings", "Milliseconds. The writer starts during the first refresh. "
              "Catch-up includes the first lookup of the racing row. Visibility runs from "
              "that write’s acknowledgement to its first successful lookup. Adoption moves all peers.",
              [*keys, "Engine", "Added before probe", "Refresh", "Writer", "Catch-up", "Visibility", "Adoption"],
              timings),
        table("Search while refreshing", units + " One observation per cell covers both writes and "
              "both refreshes. Readers hold their prior snapshot. Observation lengths differ by engine.",
              [*keys, *names], active),
        table("Search after adoption", units + " Medians of 2,048-query rounds. Both 10M cases with "
              "eight readers use 36 rounds. All others use 12.",
              [*keys, *names], fixed),
        table("Paired changes after adoption", f"Median candidate change from {baseline_tag} across paired rounds "
              "with descriptive 95% bootstrap intervals. Positive latency changes mean slower responses.",
              [*keys, "QPS", "p95", "p99"], changes),
        *supplement,
        table("Strict recall at ten", "All 2,049 additions are included in the exact answers. "
              "Cold Faiss uses the original three-batch replay. New hits count appended IDs in cold top tens.",
              ["Rows", "Engine", "Target", "ef", "Live", "Cold", "New hits"], recall),
        table("Isolation and overlap", "Early acknowledgements precede the first refresh lookup. "
              "Full CPU pressure covers fixed-work windows. Peak memory covers the entire scale.",
              ["Rows", "Engine", "Live searches", "Early acks", "Median pressure", "Max pressure",
               "Peak GiB"], resources)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--baseline", choices=BASELINES, default="v0.1.8")
    args = parser.parse_args()
    print(report(args.directory, baseline_tag=args.baseline))
