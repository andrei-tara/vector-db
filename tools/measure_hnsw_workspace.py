# /// script
# requires-python = ">=3.11"
# dependencies = ["faiss-cpu==1.13.2", "numpy==2.4.6", "sqlite-vec==0.1.9"]
# ///
"""Pair HNSW timings on one graph and compare both engines with the same DEEP10M tags."""

import argparse
import ctypes as c
import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from tools.compare_engines import FLOATS, K, PASSES, NativeIndex, faiss, measure, np, percentile
from tools.measure_deep10m import (
    CALIBRATION_QUERIES, RECALL_TARGETS, base_vectors, benchmark_queries, boundary_sets, choose,
    filter_ranks, native_workspace, planner_case, read_faiss, release_mapped_pages,
)
from tools.measure_exact_search import open_graph


PAIRED_BREADTHS = (192, 320, 768, 1024, 1536)
FILTERED_BREADTHS = (256, 512, 768, 1024, 1536, 2048, 3072, 4096, 6144)
BUCKETS = (1, 5, 10)


def paired(index, workspace, baseline, queries):
    old = c.CDLL(str(baseline.resolve())).vdb_graph_search
    old.argtypes = index.library.vdb_graph_search.argtypes
    old.restype = c.c_size_t
    new = index.library.vdb_graph_search_with_workspace
    new.argtypes = [c.c_void_p, *old.argtypes]
    new.restype = c.c_size_t
    pointers = [query.ctypes.data_as(FLOATS) for query in queries]
    report = {}
    for ef in PAIRED_BREADTHS:
        calls = {
            "before": lambda q: old(index.graph, q, K, ef, None, index.hits),
            "after": lambda q: new(index.graph, workspace, q, K, ef, None, index.hits),
        }
        samples = {label: [] for label in calls}
        for turn in range(PASSES + 1):
            order = np.random.default_rng(turn).permutation(len(pointers))
            elapsed = {label: [] for label in calls}
            for position, row in enumerate(order):
                labels = tuple(calls) if (turn + position) % 2 == 0 else tuple(reversed(calls))
                results = []
                for label in labels:
                    start = perf_counter_ns()
                    count = calls[label](pointers[row])
                    elapsed[label].append(perf_counter_ns() - start)
                    results.append(tuple((hit.id, hit.distance) for hit in index.hits[:count]))
                if len(results[0]) != K or results[0] != results[1]:
                    raise RuntimeError(f"HNSW results changed at ef={ef}, query {row}")
            if turn:
                for label, values in elapsed.items():
                    samples[label].append({"p50_us": percentile(values, 0.50),
                                           "p95_us": percentile(values, 0.95)})
        report[ef] = {label: {key: median(row[key] for row in values) for key in values[0]}
                      | {"passes": values} for label, values in samples.items()}
        print(f"Verified identical hits at ef={ef}", file=sys.stderr, flush=True)
    return report


def filtered_faiss(graph, flat, rows, mask, queries, truth, breadths):
    matrices = [query.reshape(1, -1) for query in queries]
    bitmap = np.packbits(mask, bitorder="little")
    graph_selector = faiss.IDSelectorBitmap(len(bitmap), faiss.swig_ptr(bitmap))
    ids = rows.astype(np.int64, copy=False)
    flat_selector = faiss.IDSelectorArray(len(ids), faiss.swig_ptr(ids))
    flat_params = faiss.SearchParameters()
    flat_params.sel = flat_selector
    params = faiss.SearchParametersHNSW()
    params.sel = graph_selector
    report = {}
    for ef in breadths:
        params.efSearch = ef
        fallback_queries = 0
        fallback = False

        def search(query):
            nonlocal fallback
            fallback = False
            if ef:
                result = graph.search(query, K, params=params)
                if result[1][0, -1] >= 0:
                    return result
                fallback = True
            return flat.search(query, K, params=flat_params)

        def decode(result):
            nonlocal fallback_queries
            fallback_queries += fallback
            selected = result[1][0]
            if selected.min() < 0 or not mask[selected].all():
                raise RuntimeError("Faiss returned an ineligible row")
            return selected + 1

        report[ef] = measure(search, decode, matrices, truth, flat.ntotal)
        report[ef]["fallback_queries"] = fallback_queries
    return report


def filtered(oracle, queries, count, run):
    ranks = filter_ranks(count)
    split = CALIBRATION_QUERIES
    report = {}
    for bucket in BUCKETS:
        eligible = count * bucket // 100
        mask = ranks < eligible
        rows = np.flatnonzero(mask).astype(np.uintp, copy=False)
        truth = boundary_sets(oracle[f"ids_{bucket}"], oracle[f"distances_{bucket}"])
        tune = run(rows, mask, queries[:split], truth[:split], (0, *FILTERED_BREADTHS))
        if tune[0]["recall_at_10"] != 1.0:
            raise RuntimeError("Filtered exact search disagrees with calibration ground truth")
        selected = {target: choose(tune, target) for target in RECALL_TARGETS}
        measured = sorted({0, *selected.values()})
        test = run(rows, mask, queries[split:], truth[split:], measured)
        if test[0]["recall_at_10"] != 1.0:
            raise RuntimeError("Filtered exact search disagrees with held-out ground truth")
        report[bucket] = {"eligible": eligible, "selected_ef": selected,
                           "calibration": tune, "evaluation": test}
        print(f"Measured {bucket}% eligibility", file=sys.stderr, flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("mode", choices=("paired", "vdb-filter", "faiss-filter"))
    parser.add_argument("--library", type=Path, default=Path("build/libvdb-benchmark.so"))
    parser.add_argument("--baseline-library", type=Path)
    args = parser.parse_args()
    if args.mode == "paired" and args.baseline_library is None:
        parser.error("paired requires --baseline-library from the previous engine build")

    corpus = base_vectors(args.directory)
    ids, queries, _ = benchmark_queries(args.directory, corpus)
    faiss.omp_set_num_threads(1)
    if args.mode == "faiss-filter":
        graph, flat = read_faiss(args.directory / "deep-10m.faiss", corpus)

        def run(rows, mask, selected_queries, truth, breadths):
            return filtered_faiss(graph, flat, rows, mask, selected_queries, truth, breadths)

        with np.load(args.directory / "planner-float64-truth.npz") as oracle:
            measurements = filtered(oracle, queries, len(corpus), run)
    else:
        index = NativeIndex(args.library, corpus)
        with (
            open_graph(index, args.directory / "deep-10m.vdb", corpus) as stored,
            native_workspace(index) as workspace,
        ):
            release_mapped_pages(corpus)
            if args.mode == "paired":
                measurements = paired(index, workspace, args.baseline_library, queries[CALIBRATION_QUERIES:])
            else:
                tags = np.ctypeslib.as_array(stored.tags, shape=(stored.count,))

                def run(rows, mask, selected_queries, truth, breadths):
                    tags[:] = mask
                    return planner_case(index, stored, rows, selected_queries, truth, breadths, workspace)

                with np.load(args.directory / "planner-float64-truth.npz") as oracle:
                    measurements = filtered(oracle, queries, len(corpus), run)
    print(json.dumps({"mode": args.mode, "rows": len(corpus), "dimensions": corpus.shape[1],
                      "threads": 1, "passes": PASSES, "query_ids": ids.tolist(),
                      "measurements": measurements}, indent=2))


if __name__ == "__main__":
    main()
