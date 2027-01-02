"""Compare the sustained ef=96 runs in both orders against the two released engines."""
import argparse
from math import isfinite
from pathlib import Path
from statistics import median

if __package__:
    from .check_performance import validate_window, writer_rates
    from .report_mixed import valid_hash, verify_cores
    from .report_scale import check, engine_hashes, load, paired
else:
    from check_performance import validate_window, writer_rates
    from report_mixed import valid_hash, verify_cores
    from report_scale import check, engine_hashes, load, paired


def series(records, engines, cores, audit):
    header, *windows = records
    check(header["engines"] == engines and header["audit"] == audit, "wrong engines or rankings")
    check(header["private_core_group"] is True and len(cores) == 2
          and header["cores"] == cores, "unexpected placement")
    verify_cores(cores, header["siblings"])
    check([r["round"] for r in windows] == list(range(12)), "missing or reordered pairs")
    for r in windows:
        check(r["mode"] == "mixed" and r["ef"] == 96, "wrong workload")
        validate_window(r, sustained=True)
        for side in ("baseline", "candidate"):
            sample = r[side]
            check(all(isfinite(sample[k]) and sample[k] > 0 for k in ("qps", "p95_us", "p99_us"))
                  and sample["p95_us"] <= sample["p99_us"]
                  and sample["queries"]/sample["qps"] >= 5-1e-6, "short or invalid window")
    return windows


def report(directory):
    previous, baseline = engine_hashes(directory.parents[1] / "v0.1.10/linux-x64-live")
    old, candidate = engine_hashes(directory.parent / "linux-x64-live")
    check(old == baseline and previous != candidate, "incorrect builds")
    first = load(directory / "current-forward.jsonl")[0]
    audit, cores = first["audit"], first["cores"]
    for ef, floor in (("34", .95), ("96", .99)):
        check(floor <= audit[ef]["recall"] <= 1 and valid_hash(audit[ef]["digest"]), "recall or digest")

    lines = [
        "# Sustained search with a synced writer at ef=96",
        "",
        "Each pair compares the same 2,048 queries in windows of at least five seconds. "
        "The reverse run swaps the two cores and reverses worker startup order. "
        "Each run alternates which engine goes first.",
        "",
        "| Release | Run | Pairs | Release QPS | Candidate QPS | Paired QPS | p95 | p99 | Writer batches/s |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for version, name, engine in [("v0.1.10", "current", baseline), ("v0.1.9", "prior", previous)]:
        combined = []
        for run in ("forward", "reverse", "both"):
            if run != "both":
                swap = run == "reverse"
                data = load(directory / f"{name}-{run}.jsonl")
                rows = series(data, [candidate, engine] if swap else [engine, candidate],
                              cores[::-1] if swap else cores, audit)
                if swap:
                    for row in rows:
                        row["baseline"], row["candidate"] = row["candidate"], row["baseline"]
                combined.extend(rows)
            else:
                rows = combined
            metrics = [[(r["baseline"][k], r["candidate"][k]) for r in rows]
                       for k in ("qps", "p95_us", "p99_us")]
            metrics.append(writer_rates(rows))
            qps = [f"{median(column):,.0f}" for column in zip(*metrics[0])]
            changes = [paired(new, old) for old, new in (zip(*group) for group in metrics)]
            lines.append(f"| {version} | {run} | {len(rows)} | " + " | ".join(qps + changes) + " |")
    lines += ["", "QPS columns are medians. Changes are medians of paired ratios with descriptive "
              "95% bootstrap intervals. Lower latency and higher throughput are better. "
              "A writer batch adds eight rows and waits for synchronization. "
              "The two runs share a machine, so the intervals do not capture all host variation."]
    return "\n".join(lines)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    print(report(p.parse_args().directory.resolve()))
