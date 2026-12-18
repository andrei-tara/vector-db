"""Compare Python one-shot search, a resident session, and batch search."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import random
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from tools.measure_cli import BATCH_SIZE, HNSW_EF, K, make_fixture
from bindings.python.vector_db_cli import VectorDB

DEFAULT_QUERIES = 24
DEFAULT_PASSES = 3


def milliseconds(start_ns: int) -> float:
    return (perf_counter_ns() - start_ns) / 1e6


def round_trip(search, queries):
    samples, answers = [], []
    for query in queries:
        start = perf_counter_ns()
        answer = search(query)
        samples.append(milliseconds(start))
        answers.append(answer)
    return samples, answers


def benchmark(database, queries, passes, mode, options):
    fresh_ms, resident_ms = [], []
    fresh_total, resident_total, batch_total, startup, first_response = [], [], [], [], []
    answers_by_pass = []
    for turn in range(passes):
        order = list(range(len(queries)))
        random.Random(turn).shuffle(order)
        ordered = [queries[index] for index in order]
        reference = None
        methods = ["fresh", "session", "batch"]
        for method in methods[turn % 3:] + methods[:turn % 3]:
            start = perf_counter_ns()
            if method == "fresh":
                samples, answers = round_trip(lambda q: database.search(q, **options), ordered)
                fresh_total.append(milliseconds(start))
                fresh_ms.extend(samples)
            elif method == "session":
                with database.read_session(**options) as session:
                    opened = milliseconds(start)
                    samples, answers = round_trip(session.search, ordered)
                    resident_total.append(milliseconds(start))
                    startup.append(opened)
                first_response.append(opened + samples[0])
                resident_ms.extend(samples)
            else:
                answers = database.search_many(ordered, **options)
                batch_total.append(milliseconds(start))
            if reference is None:
                reference = answers
            elif answers != reference:
                raise RuntimeError(f"{mode}: {method} returned different hits or distances")
        if any(len(hits) != K for hits in reference):
            raise RuntimeError(f"{mode}: incomplete result set")
        answers_by_pass.append(reference)
        print(f"{mode}: pass {turn + 1}/{passes} verified", file=sys.stderr, flush=True)

    def query_stats(values):
        p95 = sorted(values)[math.ceil(0.95 * len(values)) - 1]
        return {"p50": median(values), "p95": p95, "samples": values}

    def pass_stats(values):
        return {"median": median(values), "samples": values}

    metrics = {
        "fresh_query_ms": query_stats(fresh_ms),
        "session_query_ms": query_stats(resident_ms),
        "session_startup_ms": pass_stats(startup),
        "session_first_response_ms": pass_stats(first_response),
        "fresh_total_ms": pass_stats(fresh_total),
        "session_total_ms": pass_stats(resident_total),
        "batch_total_ms": pass_stats(batch_total),
    }
    return metrics, answers_by_pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("embeddings", type=Path)
    parser.add_argument("--binary", type=Path, help="use a different engine build")
    parser.add_argument("--queries", type=int, default=DEFAULT_QUERIES)
    parser.add_argument("--passes", type=int, default=DEFAULT_PASSES)
    args = parser.parse_args()
    if not 1 <= args.queries <= BATCH_SIZE or args.passes <= 0:
        parser.error(f"expected 1..{BATCH_SIZE} queries and at least one pass")
    raw = args.embeddings.read_bytes()
    with TemporaryDirectory(prefix="vdb-session-bench-") as directory:
        path = Path(directory) / "glove.vdb"
        dimensions, rows, query_csv = make_fixture(raw, path)
        queries = [tuple(map(float, text.split(","))) for text in query_csv[:args.queries]]
        database = VectorDB(path, binary=args.binary, timeout=120)
        if database.info().records != rows:
            raise RuntimeError("Engine did not read the complete fixture")
        exact, oracle = benchmark(database, queries, args.passes, "exact", {"k": K})
        hnsw, approximate = benchmark(database, queries, args.passes, "hnsw", {"k": K, "ef": HNSW_EF})

    matches = 0
    for exact_pass, hnsw_pass in zip(oracle, approximate, strict=True):
        for exact_hits, approx_hits in zip(exact_pass, hnsw_pass, strict=True):
            matches += len({hit.id for hit in exact_hits} & {hit.id for hit in approx_hits})
    print(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(),
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "rows": rows, "dimensions": dimensions,
        "queries_per_pass": len(queries), "passes": args.passes, "k": K, "hnsw_ef": HNSW_EF,
        "hnsw_recall_at_k": matches / (K * len(queries) * args.passes),
        "matching_results_across_paths": True, "exact": exact, "hnsw": hnsw,
    }, indent=2))


if __name__ == "__main__":
    main()
