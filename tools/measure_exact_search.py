# /// script
# requires-python = ">=3.11"
# dependencies = ["faiss-cpu==1.13.2", "numpy==2.4.6", "sqlite-vec==0.1.9"]
# ///
"""Measure exact search before and after an engine change and find the HNSW crossover."""

import argparse
import ctypes as c
import json
import platform
import sys
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from tools.compare_engines import (
    EF_VALUES, FLOATS, K, PASSES, RECALL_TARGET, Data, NativeIndex, exact_truth,
    faiss, load_embeddings, measure, np, percentile,
)
from tools.measure_cli import make_fixture


@contextmanager
def open_graph(index, database, corpus, *, peer=None):
    library = index.library
    library.vdb_store_snapshot.argtypes = [c.c_char_p, c.c_bool]
    library.vdb_store_snapshot.restype = c.c_void_p
    library.vdb_store_data.argtypes = [c.c_void_p]
    library.vdb_store_data.restype = c.POINTER(Data)
    library.vdb_store_close.argtypes = [c.c_void_p]
    library.vdb_store_close.restype = None
    path = bytes(database.resolve())
    snapshot = library.vdb_store_snapshot(path, True)
    if not snapshot:
        raise RuntimeError(f"Cannot open {database}")
    try:
        stored = library.vdb_store_data(snapshot).contents
        if (stored.count, stored.dimensions) != corpus.shape:
            raise ValueError("Database shape differs from the embeddings")
        matrix = np.ctypeslib.as_array(stored.vectors, shape=(stored.count * stored.dimensions,))
        ids = np.ctypeslib.as_array(stored.ids, shape=(stored.count,))
        matrix = matrix.reshape(corpus.shape)
        if not np.array_equal(ids, index.ids) or any(
            not np.array_equal(matrix[start:start + 32768], corpus[start:start + 32768])
            for start in range(0, len(corpus), 32768)
        ):
            raise ValueError("Database rows differ from the embeddings")
        # Layout comparisons load both representations over one immutable snapshot.
        for engine in (index,) if peer is None else (index, peer):
            load = engine.library.vdb_graph_cached
            load.argtypes = [c.c_void_p, c.c_char_p, c.c_bool]
            load.restype = c.c_void_p
            engine.graph = load(snapshot, path, True)
            if not engine.graph:
                raise RuntimeError("Cannot open the HNSW graph")
        yield stored
    finally:
        if peer is not None:
            peer.close()
        index.close()
        library.vdb_store_close(snapshot)


def faiss_graph(path, corpus):
    if path.exists():
        graph = faiss.read_index(str(path))
        if (not isinstance(graph, faiss.IndexHNSWFlat) or graph.ntotal != len(corpus)
                or graph.d != corpus.shape[1]):
            raise ValueError("Expected a Faiss HNSW Flat index with the same shape as the embeddings")
        for start in range(0, len(corpus), 32768):
            batch = corpus[start:start + 32768]
            if not np.array_equal(graph.reconstruct_n(start, len(batch)), batch):
                raise ValueError("Faiss index rows differ from the embeddings")
        return graph
    graph = faiss.IndexHNSWFlat(corpus.shape[1], 12)
    graph.hnsw.efConstruction = 96
    graph.add(corpus)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        faiss.write_index(graph, str(temporary))
        temporary.replace(path)
    return graph


def exact(index, query):
    count = index.library.vdb_exact(index.data_ref, query, K, None, index.hits)
    return tuple((hit.id, hit.distance) for hit in index.hits[:count])


def measure_exact_pair(before, after, queries, truth):
    pointers = [query.ctypes.data_as(FLOATS) for query in queries]
    builds = {"before": before, "after": after}
    samples = {label: [] for label in builds}
    for turn in range(PASSES):
        order = np.random.default_rng(turn).permutation(len(queries))
        for row in order[:8]:
            for index in builds.values():
                exact(index, pointers[row])
        times = {label: [] for label in builds}
        labels = list(builds)
        for position, row in enumerate(order):
            orientation = labels if (turn + position) % 2 == 0 else reversed(labels)
            results = {}
            for label in orientation:
                start = perf_counter_ns()
                count = builds[label].library.vdb_exact(
                    builds[label].data_ref, pointers[row], K, None, builds[label].hits)
                times[label].append(perf_counter_ns() - start)
                results[label] = tuple((hit.id, hit.distance) for hit in builds[label].hits[:count])
            if results["before"] != results["after"]:
                raise RuntimeError(f"Exact top-{K} changed for query {row}")
            ids = {key for key, _ in results["after"]}
            if len(ids) != K or not ids.issubset(truth[row]):
                raise RuntimeError(f"Exact search disagrees with the float64 oracle for query {row}")
        for label, values in times.items():
            samples[label].append({"p50_us": percentile(values, 0.50),
                                   "p95_us": percentile(values, 0.95)})
    return {label: {metric: median(row[metric] for row in values)
                    for metric in ("p50_us", "p95_us")} | {"recall_at_10": 1.0, "passes": values}
            for label, values in samples.items()}


def measure_split(queries, truth, before, after, flat, graph):
    pointers = [query.ctypes.data_as(FLOATS) for query in queries]
    matrices = [query.reshape(1, -1) for query in queries]
    corpus_size = after.data.count

    def native_search(query, ef):
        return after.library.vdb_graph_search(after.graph, query, K, ef, None, after.hits)

    def native_ids(count):
        return [hit.id for hit in after.hits[:count]]

    def faiss_ids(result):
        return result[1][0] + 1

    result = {"exact": measure_exact_pair(before, after, queries, truth),
              "faiss_exact": measure(lambda q: flat.search(q, K), faiss_ids, matrices, truth, corpus_size),
              "vdb_hnsw": {}, "faiss_hnsw": {}}
    for ef in sorted({min(n, corpus_size) for n in (*EF_VALUES, 512, 1024, 2048, 4096)}):
        graph.hnsw.efSearch = ef
        result["vdb_hnsw"][ef] = measure(lambda q: native_search(q, ef), native_ids,
                                         pointers, truth, corpus_size)
        result["faiss_hnsw"][ef] = measure(lambda q: graph.search(q, K), faiss_ids,
                                           matrices, truth, corpus_size)
    return result


def choose_ef(calibration, exact):
    eligible = [(row["p95_us"], ef) for ef, row in calibration["vdb_hnsw"].items()
                if row["recall_at_10"] >= RECALL_TARGET and row["p95_us"] < exact["p95_us"]]
    return min(eligible)[1] if eligible else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("embeddings", type=Path)
    parser.add_argument("--baseline-library", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--faiss-index", type=Path, required=True)
    args = parser.parse_args()
    corpus, calibration, evaluation, checksum = load_embeddings(args.embeddings)
    if args.baseline_library.resolve() == args.library.resolve():
        parser.error("use a different library for the baseline")
    if not args.database.exists():
        with TemporaryDirectory(dir=args.database.parent) as directory:
            temporary = Path(directory) / args.database.name
            make_fixture(args.embeddings.read_bytes(), temporary)
            temporary.replace(args.database)
    before = NativeIndex(args.baseline_library, corpus)
    after = NativeIndex(args.library, corpus)
    faiss.omp_set_num_threads(1)
    flat = faiss.IndexFlatL2(corpus.shape[1])
    flat.add(corpus)
    graph = faiss_graph(args.faiss_index, corpus)
    with open_graph(after, args.database, corpus):
        print(f"Calibrating {len(calibration)} queries on {len(corpus)} vectors", file=sys.stderr)
        tune = measure_split(calibration, exact_truth(corpus, calibration), before, after, flat, graph)
        selected = {label: choose_ef(tune, row) for label, row in tune["exact"].items()}
        print(f"Measuring {len(evaluation)} held-out queries", file=sys.stderr)
        test = measure_split(evaluation, exact_truth(corpus, evaluation), before, after, flat, graph)

    print(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(),
        "faiss": faiss.__version__, "numpy": np.__version__, "threads": 1,
        "rows": len(corpus), "dimensions": corpus.shape[1], "k": K, "passes": PASSES,
        "embeddings_sha256": checksum, "calibration_queries": len(calibration),
        "evaluation_queries": len(evaluation), "target_recall_at_10": RECALL_TARGET,
        "planner_ef_by_build": selected, "calibration": tune, "evaluation": test,
        "exact_ids_and_distances_identical": True,
    }, indent=2))


if __name__ == "__main__":
    main()
