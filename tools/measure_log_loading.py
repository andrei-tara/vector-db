"""Compare log loading and cache-hit startup across two engine builds."""

import argparse
import hashlib
import json
import math
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from tools.measure_cli import HNSW_EF, K, make_fixture
from tools.measure_graph_cache import QUERY_COUNT, open_and_search, verify_cache_hit
from tools.measure_read_session import milliseconds
from vector_db import DatabaseInfo, VectorDB


def measure(before, after, cache, queries, info, repeats):
    reference = before.search_many(queries, k=K, ef=HNSW_EF)
    stamp = cache.stat().st_mtime_ns
    samples = {label: [] for label in ("before", "after")}
    builds = [("before", before), ("after", after)]
    for turn in range(repeats + 3):
        for label, database in builds[turn % 2:] + builds[:turn % 2]:
            start = perf_counter_ns()
            result = database.info()
            info_time = milliseconds(start)
            if result != info:
                raise RuntimeError(f"{label} reported different log contents")
            ready, first, answers = open_and_search(database, queries, info.records)
            if answers != reference or cache.stat().st_mtime_ns != stamp:
                raise RuntimeError(f"{label} changed results or rewrote the shared cache")
            if turn >= 3:
                samples[label].append({"info_ms": info_time, "ready_ms": ready,
                                       "first_response_ms": first})
    report = {}
    for label, rows in samples.items():
        report[label] = {"samples": rows}
        for name in rows[0]:
            values = sorted(row[name] for row in rows)
            report[label][name] = {"p50": median(values), "p95": values[math.ceil(0.95 * repeats) - 1]}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("embeddings", type=Path)
    parser.add_argument("--baseline-binary", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--passes", type=int, default=21)
    args = parser.parse_args()
    if args.passes < 1:
        parser.error("expected at least one pass")

    raw = args.embeddings.read_bytes()
    with TemporaryDirectory(prefix="vdb-log-bench-") as directory:
        path = Path(directory) / "glove.vdb"
        dimensions, count, query_csv = make_fixture(raw, path)
        info = DatabaseInfo(dimensions=dimensions, records=count)
        queries = [tuple(map(float, csv.split(","))) for csv in query_csv[:QUERY_COUNT]]
        before = VectorDB(path, binary=args.baseline_binary, timeout=120)
        after = VectorDB(path, binary=args.binary, timeout=120)
        if before.binary == after.binary:
            parser.error("use a different executable for the baseline")

        cache = Path(f"{path}.hnsw")
        timings = measure(before, after, cache, queries, info, args.passes)
        for database in (before, after):
            verify_cache_hit(database, query_csv[0], count, dimensions)
        cache_bytes = cache.stat().st_size
        database_bytes = path.stat().st_size

    print(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(),
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "rows": count,
        "dimensions": dimensions, "passes": args.passes, "queries_checked_per_pass": QUERY_COUNT,
        "k": K, "hnsw_ef": HNSW_EF, "database_bytes": database_bytes,
        "cache_bytes": cache_bytes, "matching_results": True, "shared_baseline_cache_hit": True,
        "timings": timings,
    }, indent=2))


if __name__ == "__main__":
    main()
