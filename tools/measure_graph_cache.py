"""Measure HNSW session startup with a pre-cache binary, a miss, and a hit."""

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from tools.measure_cli import HNSW_EF, K, make_fixture
from tools.measure_read_session import milliseconds
from bindings.python.vector_db_cli import VectorDB

QUERY_COUNT = 4


def open_and_search(database, queries, rows):
    start = perf_counter_ns()
    with database.read_session(k=K, ef=HNSW_EF) as reader:
        startup = milliseconds(start)
        if reader.info.records != rows:
            raise RuntimeError("The session opened an unexpected snapshot")
        first = reader.search(queries[0])
        first_response = milliseconds(start)
        answers = [first, *(reader.search(query) for query in queries[1:])]
    return startup, first_response, answers


def verify_cache_hit(database, query, rows, dimensions):
    policy = database.path.with_suffix(".policy")
    policy.write_text(f"VDBPLAN1\n{rows} {dimensions} {K} 0.95\n0 0 0 0 0 0 0 {HNSW_EF}\n",
                      encoding="ascii")
    result = subprocess.run(
        [str(database.binary), "search", str(database.path), str(K), query,
         "--policy", str(policy), "--explain"],
        capture_output=True, text=True, check=True, timeout=120,
    )
    if "graph_cache=hit" not in result.stderr:
        raise RuntimeError(f"Expected the engine to report a cache hit. {result.stderr}")


def compare(before, after, cache, queries, rows, passes):
    samples = {name: [] for name in ("before", "cache_miss", "cache_hit")}
    reference = None
    for turn in range(passes + 1):
        def record(name, database):
            nonlocal reference
            startup, first_response, answers = open_and_search(database, queries, rows)
            if reference is None:
                reference = answers
            elif answers != reference:
                raise RuntimeError(f"{name} changed search IDs or distances")
            if turn != 0:
                samples[name].append({"ready_ms": startup, "first_response_ms": first_response})

        if turn % 2 == 0:
            record("before", before)
        cache.unlink(missing_ok=True)
        record("cache_miss", after)
        stamp = cache.stat()
        record("cache_hit", after)
        if cache.stat().st_mtime_ns != stamp.st_mtime_ns:
            raise RuntimeError("The warm session rewrote the cache")
        if turn % 2 != 0:
            record("before", before)

    return {
        name: {"ready_median_ms": median(item["ready_ms"] for item in values),
               "first_response_median_ms": median(item["first_response_ms"] for item in values),
               "samples": values}
        for name, values in samples.items()
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("embeddings", type=Path)
    parser.add_argument("--baseline-binary", required=True, type=Path)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--passes", type=int, default=7)
    args = parser.parse_args()
    if args.passes < 1:
        parser.error("expected one or more passes")
    raw = args.embeddings.read_bytes()
    with TemporaryDirectory(prefix="vdb-graph-cache-") as directory:
        path = Path(directory) / "glove.vdb"
        dimensions, rows, query_csv = make_fixture(raw, path)
        queries = [tuple(map(float, query.split(","))) for query in query_csv[:QUERY_COUNT]]
        before = VectorDB(path, binary=args.baseline_binary, timeout=120)
        after = VectorDB(path, binary=args.binary, timeout=120)
        if before.binary == after.binary:
            parser.error("use a separate pre-cache executable for the baseline")
        cache = Path(f"{path}.hnsw")
        timings = compare(before, after, cache, queries, rows, args.passes)
        verify_cache_hit(after, query_csv[0], rows, dimensions)
        cache_size = cache.stat().st_size

        after.add(rows + 1, queries[0])
        ready, first, expanded = open_and_search(after, queries, rows + 1)
        if expanded[0][0].id != rows + 1 or expanded[0][0].squared_distance != 0:
            raise RuntimeError("The reopened graph did not see the appended nearest vector")
        verify_cache_hit(after, query_csv[0], rows + 1, dimensions)

    print(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(),
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "rows": rows,
        "dimensions": dimensions, "passes": args.passes, "queries_checked_per_pass": QUERY_COUNT,
        "k": K, "hnsw_ef": HNSW_EF, "cache_bytes": cache_size,
        "matching_results": True, "verified_graph_cache_hit": True, "timings": timings,
        "after_append": {"rows": rows + 1, "ready_ms": ready, "first_response_ms": first},
    }, indent=2))


if __name__ == "__main__":
    main()
