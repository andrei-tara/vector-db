# /// script
# requires-python = ">=3.11"
# dependencies = ["faiss-cpu==1.13.2", "numpy==2.4.6", "sqlite-vec==0.1.9"]
# ///
"""Measure HNSW latency, process memory, and filtered search on DEEP10M."""

import argparse
import ctypes as c
import json
import os
import subprocess
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory, TemporaryFile
from time import perf_counter_ns

from tools.compare_engines import Data, FLOATS, Hit, K, PASSES, NativeIndex, faiss, measure, np, percentile
from tools.measure_deep10m import (
    CALIBRATION_QUERIES, RECALL_TARGETS, ROW_POINTER, base_vectors, benchmark_queries, boundary_sets, choose,
    filter_ranks, native_workspace, planner_case, read_faiss, release_mapped_pages,
)
from tools.measure_exact_search import open_graph


PAIRED_BREADTHS = (192, 320, 768, 1024, 1536)
FILTERED_BREADTHS = (256, 512, 768, 1024, 1536, 2048, 3072, 4096, 6144)
BUCKETS = (1, 5, 10)
LAYOUT_BREADTHS = {100: (192, 1024), 5: (4096,), 10: (6144,)}


def measure_pair(before, after, pointers, hits, case, truth=None, fallback=None):
    calls = {"before": before, "after": after}
    samples = {label: [] for label in calls}
    matches = fallback_queries = 0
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
                if count != K:
                    raise RuntimeError(f"Expected {K} hits, got {count} for {case}, query {row}")
                results.append((tuple((hit.id, hit.distance) for hit in hits),
                                fallback is not None and fallback.value))
            if results[0] != results[1]:
                raise RuntimeError(f"HNSW results changed for {case}, query {row}")
            if turn == 0 and truth is not None:
                ranked, used_fallback = results[0]
                matches += len({record_id for record_id, _ in ranked} & truth[row])
                fallback_queries += used_fallback
        if turn:
            for label, values in elapsed.items():
                samples[label].append({"p50_us": percentile(values, 0.50),
                                       "p95_us": percentile(values, 0.95)})
    report = {label: {key: median(row[key] for row in values) for key in values[0]}
              | {"passes": values} for label, values in samples.items()}
    if truth is not None:
        report.update(recall_at_10=matches / (len(pointers) * K), fallback_queries=fallback_queries)
    print(f"Verified identical hits for {case}", file=sys.stderr, flush=True)
    return report


def paired(index, workspace, baseline, queries):
    old = baseline.library.vdb_graph_search
    new = index.library.vdb_graph_search_with_workspace
    new.argtypes = [c.c_void_p, *old.argtypes]
    new.restype = c.c_size_t
    pointers = [query.ctypes.data_as(FLOATS) for query in queries]
    report = {}
    for ef in PAIRED_BREADTHS:
        report[ef] = measure_pair(
            lambda q: old(baseline.graph, q, K, ef, None, index.hits),
            lambda q: new(index.graph, workspace, q, K, ef, None, index.hits),
            pointers, index.hits, f"ef={ef}",
        )
    return report


def paired_workspaces(index, workspace, baseline, stored, queries, truth, oracle):
    split = CALIBRATION_QUERIES
    pointers = [query.ctypes.data_as(FLOATS) for query in queries[split:]]
    ranks = filter_ranks(stored.count)
    tags = np.ctypeslib.as_array(stored.tags, shape=(stored.count,))
    data = c.byref(stored)
    fallback = c.c_bool()
    selector = c.pointer(c.c_uint32(1))

    def bind(library):
        fn = library.vdb_plan_search_with_workspace
        fn.argtypes = [c.POINTER(Data), c.c_void_p, c.c_void_p, FLOATS, c.c_size_t,
                       c.POINTER(c.c_uint32), ROW_POINTER, c.c_size_t, c.c_size_t,
                       c.POINTER(Hit), c.POINTER(c.c_bool)]
        fn.restype = c.c_size_t
        return fn

    old, new = bind(baseline.library), bind(index.library)
    report = {}
    with native_workspace(baseline) as before_workspace:
        for bucket, breadths in LAYOUT_BREADTHS.items():
            eligible = stored.count * bucket // 100
            tag, selected, case_truth = None, None, truth
            if bucket != 100:
                mask = ranks < eligible
                tags[:] = mask
                rows = np.flatnonzero(mask).astype(np.uintp, copy=False)
                tag, selected = selector, rows.ctypes.data_as(ROW_POINTER)
                case_truth = boundary_sets(oracle[f"ids_{bucket}"], oracle[f"distances_{bucket}"])
            for ef in breadths:
                case = f"{bucket}% eligible, ef={ef}"
                report[case] = measure_pair(
                    lambda q: old(data, baseline.graph, before_workspace, q, K, tag, selected, eligible,
                                  ef, index.hits, c.byref(fallback)),
                    lambda q: new(data, index.graph, workspace, q, K, tag, selected, eligible,
                                  ef, index.hits, c.byref(fallback)),
                    pointers, index.hits, case, case_truth[split:], fallback,
                )
    return report


def single_layout(index, workspace, stored, queries, truth, oracle):
    split = CALIBRATION_QUERIES
    ranks = filter_ranks(stored.count)
    tags = np.ctypeslib.as_array(stored.tags, shape=(stored.count,))
    report = {}
    for bucket, breadths in LAYOUT_BREADTHS.items():
        mask = ranks < stored.count * bucket // 100
        tags[:] = mask
        rows = np.flatnonzero(mask).astype(np.uintp, copy=False)
        case_truth = truth if bucket == 100 else boundary_sets(
            oracle[f"ids_{bucket}"], oracle[f"distances_{bucket}"])
        report[bucket] = planner_case(index, stored, rows, queries[split:], case_truth[split:],
                                      breadths, workspace)
    return report


def layout_memory(database, before, after, rows, dimensions, query):
    binaries = {"before": before, "after": after}
    rss_scale = 1 if sys.platform == "darwin" else 1024
    query_text = ",".join(str(float(value)) for value in query)
    samples = {label: [] for label in binaries}
    cache = Path(f"{database}.hnsw")
    stamp = cache.stat().st_mtime_ns
    reference = None
    with TemporaryDirectory(prefix="vdb-layout-memory-") as directory:
        policy = Path(directory) / "query.policy"
        policy.write_text(f"VDBPLAN1\n{rows} {dimensions} {K} 0.99\n0 0 0 0 0 0 0 1024\n",
                          encoding="ascii")
        for turn in range(PASSES):
            labels = tuple(binaries) if turn % 2 == 0 else tuple(reversed(binaries))
            for label in labels:
                command = [str(binaries[label].resolve()), "search", str(database), str(K), query_text,
                           "--policy", str(policy), "--explain"]
                with TemporaryFile(mode="w+") as stdout, TemporaryFile(mode="w+") as stderr:
                    with subprocess.Popen(command, stdout=stdout, stderr=stderr) as child:
                        _, status, usage = os.wait4(child.pid, 0)
                        child.returncode = os.waitstatus_to_exitcode(status)
                    stdout.seek(0)
                    stderr.seek(0)
                    hits, log = stdout.read(), stderr.read()
                if child.returncode != 0 or "graph_cache=hit\n" not in log:
                    raise RuntimeError(f"Expected a successful cache-hit query for {label}: {log.strip()}")
                if len(hits.splitlines()) != K or (reference is not None and hits != reference):
                    raise RuntimeError(f"Unexpected query results for {label}")
                reference = hits
                samples[label].append(usage.ru_maxrss * rss_scale)
    if cache.stat().st_mtime_ns != stamp:
        raise RuntimeError("The memory benchmark rewrote the cache")
    return {label: {"peak_rss_bytes": values, "median_peak_rss_bytes": median(values)}
            for label, values in samples.items()}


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
    parser.add_argument("mode", choices=("paired", "paired-screen", "paired-layout", "single-layout",
                                         "layout-memory", "vdb-filter", "faiss-filter"))
    parser.add_argument("--library", type=Path, default=Path("build/libvdb-benchmark.so"))
    parser.add_argument("--baseline-library", type=Path)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--baseline-binary", type=Path)
    args = parser.parse_args()
    if args.mode.startswith("paired") and args.baseline_library is None:
        parser.error(f"{args.mode} requires --baseline-library from the previous engine build")
    if args.mode == "layout-memory":
        if sys.platform not in ("darwin", "linux"):
            parser.error("layout-memory supports macOS and Linux")
        if args.binary is None or args.baseline_binary is None:
            parser.error("layout-memory requires --binary and --baseline-binary")

    corpus = base_vectors(args.directory)
    ids, queries, truth = benchmark_queries(args.directory, corpus)
    faiss.omp_set_num_threads(1)
    if args.mode == "layout-memory":
        ids = ids[CALIBRATION_QUERIES:CALIBRATION_QUERIES + 1]
        measurements = layout_memory(args.directory / "deep-10m.vdb", args.baseline_binary, args.binary,
                                     *corpus.shape, queries[CALIBRATION_QUERIES])
    elif args.mode == "faiss-filter":
        graph, flat = read_faiss(args.directory / "deep-10m.faiss", corpus)

        def run(rows, mask, selected_queries, truth, breadths):
            return filtered_faiss(graph, flat, rows, mask, selected_queries, truth, breadths)

        with np.load(args.directory / "planner-float64-truth.npz") as oracle:
            measurements = filtered(oracle, queries, len(corpus), run)
    else:
        index = NativeIndex(args.library, corpus)
        baseline = NativeIndex(args.baseline_library, corpus) if args.mode.startswith("paired") else None
        with (
            open_graph(index, args.directory / "deep-10m.vdb", corpus, peer=baseline) as stored,
            native_workspace(index) as workspace,
        ):
            release_mapped_pages(corpus)
            if args.mode == "paired":
                measurements = paired(index, workspace, baseline, queries[CALIBRATION_QUERIES:])
            elif baseline is not None:
                with np.load(args.directory / "planner-float64-truth.npz") as oracle:
                    measurements = paired_workspaces(index, workspace, baseline, stored, queries, truth, oracle)
                ids = ids[CALIBRATION_QUERIES:]
            elif args.mode == "single-layout":
                with np.load(args.directory / "planner-float64-truth.npz") as oracle:
                    measurements = single_layout(index, workspace, stored, queries, truth, oracle)
                ids = ids[CALIBRATION_QUERIES:]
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
