# /// script
# requires-python = ">=3.11"
# dependencies = ["faiss-cpu==1.13.2", "numpy==2.4.6", "sqlite-vec==0.1.9"]
# ///
"""Benchmark squared-L2 exact search, HNSW, and planner routes on Big ANN DEEP10M."""

import argparse
import ctypes as c
import hashlib
import json
import mmap
import platform
import struct
import sys
import zlib
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from tools.compare_engines import Data, FLOATS, Hit, K, NativeIndex, faiss, measure, np
from tools.measure_exact_search import open_graph


COUNTS = (10_000_000, 96)
CALIBRATION_QUERIES = 64
EVALUATION_QUERIES = 128
SEED = 20261217
BUCKETS = (1, 5, 10, 20, 35, 50, 75, 100)
UNFILTERED_BREADTHS = (16, 24, 32, 48, 64, 80, 96, 128, 160, 192, 256,
                       320, 384, 512, 768, 1024, 1536, 2048, 4096, 8192)
FILTERED_BREADTHS = (16, 32, 64, 96, 128, 192, 256, 384, 512, 768, 1024, 1536, 2048, 4096)
RECALL_TARGETS = (0.95, 0.99)
ROW_POINTER = c.POINTER(c.c_size_t)


def base_vectors(directory):
    path = directory / "base.first-10m.fbin"
    rows, dimensions = map(int, np.fromfile(path, dtype="<u4", count=2))
    count, expected_dimensions = COUNTS
    if ((rows, dimensions) != (1_000_000_000, expected_dimensions)
            or path.stat().st_size != 8 + count * dimensions * 4):
        raise ValueError("Expected the first 10,000,000 rows of the original DEEP base file")
    return np.memmap(path, mode="r", dtype="<f4", shape=COUNTS, offset=8)


def benchmark_queries(directory, corpus):
    path = directory / "query.public.10K.fbin"
    rows, dimensions = map(int, np.fromfile(path, dtype="<u4", count=2))
    if (rows, dimensions) != (10_000, COUNTS[1]) or path.stat().st_size != 8 + rows * dimensions * 4:
        raise ValueError("Expected the public DEEP query file")
    all_queries = np.memmap(path, mode="r", dtype="<f4", shape=(rows, dimensions), offset=8)
    generator = np.random.default_rng(SEED)
    query_ids = generator.choice(rows, CALIBRATION_QUERIES + EVALUATION_QUERIES, replace=False)
    queries = all_queries[query_ids]

    path = directory / "deep-10M.gt"
    truth_rows, neighbors = map(int, np.fromfile(path, dtype="<u4", count=2))
    if truth_rows != rows or neighbors < K or path.stat().st_size != 8 + rows * neighbors * 8:
        raise ValueError("Expected official DEEP10M top-k ground truth")
    official = np.memmap(path, mode="r", dtype="<i4", shape=(rows, neighbors), offset=8)[query_ids]
    distances = np.memmap(path, mode="r", dtype="<f4", shape=(rows, neighbors),
                          offset=8 + rows * neighbors * 4)[query_ids]
    if official.min() < 0 or official.max() >= len(corpus):
        raise ValueError("Official neighbor IDs are outside the cropped corpus")
    deltas = corpus[official].astype(np.float64) - queries[:, None, :]
    squared = np.einsum("qrd,qrd->qr", deltas, deltas)
    if not np.allclose(distances, squared, rtol=1e-4, atol=1e-5):
        raise ValueError("Official neighbor distances do not match the supplied vectors and queries")
    truth = boundary_sets(official, squared)
    return query_ids, queries, truth


def boundary_sets(rows, distances):
    limits = np.partition(distances, K - 1, axis=1)[:, K - 1]
    return [set((ids[values <= limit + 1e-12] + 1).tolist())
            for ids, values, limit in zip(rows, distances, limits)]


def make_database(path, corpus):
    if path.exists():
        return
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        with temporary.open("xb", buffering=1 << 20) as output:
            header = struct.pack("<8sI", b"VDBLOG\x01\x00", corpus.shape[1])
            output.write(header + struct.pack("<I", zlib.crc32(header)))
            size = corpus.shape[1] * 4
            frame = bytearray(size + 16)
            body = memoryview(frame)[:-4]
            for row, vector in enumerate(corpus, 1):
                struct.pack_into("<Q", frame, 0, row)
                frame[12:-4] = vector.tobytes()
                struct.pack_into("<I", frame, len(frame) - 4, zlib.crc32(body))
                output.write(frame)
        temporary.replace(path)


def build_faiss(path, corpus, threads):
    if path.exists():
        return
    faiss.omp_set_num_threads(threads)
    index = faiss.IndexHNSWFlat(corpus.shape[1], 12)
    index.hnsw.efConstruction = 96
    start = monotonic()
    index.add(corpus)
    print(f"Faiss built {index.ntotal:,} rows in {monotonic() - start:.2f}s", file=sys.stderr)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        faiss.write_index(index, str(temporary))
        temporary.replace(path)


def read_faiss(path, corpus):
    graph = faiss.read_index(str(path))
    if not isinstance(graph, faiss.IndexHNSWFlat) or (graph.ntotal, graph.d) != corpus.shape:
        raise ValueError("Faiss index shape differs from the corpus")
    flat = faiss.downcast_index(graph.storage)
    for offset in range(0, len(corpus), 32768):
        batch = corpus[offset:offset + 32768]
        if not np.array_equal(flat.reconstruct_n(offset, len(batch)), batch):
            raise ValueError("Faiss index vectors differ from the corpus")
    release_mapped_pages(corpus)
    return graph, flat


@contextmanager
def shared_graph(index, graph, flat):
    """Give both search engines the same vectors and Faiss adjacency lists."""
    loader = index.library.vdb_import_faiss_graph
    integers = c.POINTER(c.c_int)
    offsets = c.POINTER(c.c_uint64)
    loader.argtypes = [c.POINTER(Data), integers, offsets, integers,
                       c.c_uint64, c.c_size_t, c.c_uint]
    loader.restype = c.c_void_p
    hnsw = graph.hnsw
    levels = faiss.rev_swig_ptr(hnsw.levels.data(), hnsw.levels.size())
    locations = faiss.rev_swig_ptr(hnsw.offsets.data(), hnsw.offsets.size())
    neighbors = faiss.rev_swig_ptr(hnsw.neighbors.data(), hnsw.neighbors.size())
    tags = np.zeros(index.data.count, dtype=np.uint32)
    index.data.vectors = c.cast(int(flat.get_xb()), FLOATS)
    index.data.tags = tags.ctypes.data_as(c.POINTER(c.c_uint32))
    try:
        index.graph = loader(index.data_ref, levels.ctypes.data_as(integers),
                             locations.ctypes.data_as(offsets), neighbors.ctypes.data_as(integers),
                             len(neighbors), hnsw.entry_point, hnsw.max_level)
        if not index.graph:
            raise RuntimeError("Could not import the shared Faiss topology")
        yield index.data
    finally:
        index.close()
        index.data.vectors = index.corpus.ctypes.data_as(FLOATS)
        index.data.tags = None


def filter_ranks(count):
    return np.random.default_rng(SEED + 1).permutation(count)


def prepare_filtered_truth(path, corpus, queries):
    """Compute exact float64 neighbors by processing disjoint eligibility bands."""
    if path.exists():
        return
    width = K + 16
    ranks = filter_ranks(len(corpus))
    queries64 = queries.astype(np.float64)
    query_norms = np.einsum("ij,ij->i", queries64, queries64)[:, None]
    best_ids = np.full((len(queries), width), -1, dtype=np.int64)
    best_distances = np.full(best_ids.shape, np.inf)
    previous = 0
    output = {}
    for bucket in BUCKETS[:-1]:
        limit = len(corpus) * bucket // 100
        band = np.flatnonzero((ranks >= previous) & (ranks < limit))
        for offset in range(0, len(band), 32768):
            rows = band[offset:offset + 32768]
            batch = corpus[rows].astype(np.float64)
            norms = np.einsum("ij,ij->i", batch, batch)
            distances = queries64 @ batch.T
            distances *= -2.0
            distances += norms
            distances += query_norms
            count = min(width, len(rows))
            positions = np.argpartition(distances, count - 1, axis=1)[:, :count]
            candidate_ids = rows[positions]
            delta = corpus[candidate_ids].astype(np.float64) - queries64[:, None, :]
            candidate_distances = np.einsum("qrd,qrd->qr", delta, delta)
            joined_ids = np.concatenate((best_ids, candidate_ids), axis=1)
            joined_distances = np.concatenate((best_distances, candidate_distances), axis=1)
            order = np.lexsort((joined_ids, joined_distances), axis=1)[:, :width]
            best_ids = np.take_along_axis(joined_ids, order, axis=1)
            best_distances = np.take_along_axis(joined_distances, order, axis=1)
        output[f"ids_{bucket}"] = best_ids
        output[f"distances_{bucket}"] = best_distances
        previous = limit
        print(f"Computed float64 truth for {bucket}% eligible", file=sys.stderr, flush=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        np.savez(temporary, **output)
        temporary.replace(path)


def native_ids(index, count):
    return [hit.id for hit in index.hits[:count]]


def faiss_ids(result):
    return result[1][0] + 1


def choose(calibration, target):
    candidates = [(row["p95_us"], int(ef)) for ef, row in calibration.items()
                  if row["recall_at_10"] + 1e-12 >= target]
    return min(candidates)[1] if candidates else None


def matched_settings(calibration, evaluation):
    """Freeze the fastest HNSW setting meeting each shared calibration target."""
    results = {}
    for target in RECALL_TARGETS:
        results[target] = {}
        for engine, rows in calibration.items():
            ef = choose({ef: row for ef, row in rows.items() if ef}, target)
            results[target][engine] = None if ef is None else {
                "ef": ef, "calibration": rows[ef], "evaluation": evaluation[engine][ef],
            }
    return results


def interpolated_p95(evaluation, target):
    """Estimate p95 at a shared recall on the measured HNSW frontier."""
    frontier = []
    fastest = float("inf")
    for recall, p95, ef in sorted(
        ((row["recall_at_10"], row["p95_us"], int(ef)) for ef, row in evaluation.items() if int(ef)),
        key=lambda point: (-point[0], point[1]),
    ):
        if p95 < fastest:
            frontier.append((recall, p95, ef))
            fastest = p95
    frontier.reverse()
    for recall, p95, ef in frontier:
        if recall == target:
            return {"p95_us": p95, "bracketing_ef": [ef, ef]}
    for low, high in zip(frontier, frontier[1:]):
        if low[0] < target < high[0]:
            fraction = (target - low[0]) / (high[0] - low[0])
            return {"p95_us": low[1] + fraction * (high[1] - low[1]),
                    "bracketing_ef": [low[2], high[2]]}
    return None


def release_mapped_pages(corpus):
    if hasattr(corpus._mmap, "madvise"):
        corpus._mmap.madvise(mmap.MADV_DONTNEED)


@contextmanager
def native_workspace(index):
    library = index.library
    library.vdb_search_workspace_create.argtypes = [c.c_size_t]
    library.vdb_search_workspace_create.restype = c.c_void_p
    library.vdb_search_workspace_free.argtypes = [c.c_void_p]
    library.vdb_search_workspace_free.restype = None
    workspace = library.vdb_search_workspace_create(index.data.count)
    if not workspace:
        raise RuntimeError("Could not allocate HNSW query workspace")
    try:
        yield workspace
    finally:
        library.vdb_search_workspace_free(workspace)


def native_unfiltered(index, queries, truth):
    pointers = [query.ctypes.data_as(FLOATS) for query in queries]
    result = {0: measure(lambda q: index.library.vdb_exact(index.data_ref, q, K, None, index.hits),
                         lambda n: native_ids(index, n), pointers, truth, index.data.count)}
    if result[0]["recall_at_10"] != 1.0:
        raise RuntimeError(f"Vector DB exact did not match the DEEP10M truth: {result[0]}")
    if index.graph:
        search = index.library.vdb_graph_search_with_workspace
        search.argtypes = [c.c_void_p, *index.library.vdb_graph_search.argtypes]
        search.restype = c.c_size_t
        with native_workspace(index) as workspace:
            for ef in UNFILTERED_BREADTHS:
                result[ef] = measure(
                    lambda q: search(index.graph, workspace, q, K, ef, None, index.hits),
                    lambda n: native_ids(index, n), pointers, truth, index.data.count,
                )
    return result


def faiss_unfiltered(flat, graph, queries, truth):
    matrices = [query.reshape(1, -1) for query in queries]
    result = {0: measure(lambda q: flat.search(q, K), faiss_ids, matrices, truth, flat.ntotal)}
    if result[0]["recall_at_10"] != 1.0:
        raise RuntimeError(f"Faiss FlatL2 did not match the DEEP10M truth: {result[0]}")
    if graph is not None:
        for ef in UNFILTERED_BREADTHS:
            graph.hnsw.efSearch = ef
            result[ef] = measure(lambda q: graph.search(q, K), faiss_ids, matrices, truth, graph.ntotal)
    return result


def planner_case(index, stored, rows, queries, truth, breadths, workspace):
    pointers = [query.ctypes.data_as(FLOATS) for query in queries]
    selector = c.c_uint32(1)
    selected = rows.ctypes.data_as(ROW_POINTER)
    data = c.byref(stored)
    run = index.library.vdb_plan_search_with_workspace
    run.argtypes = [c.POINTER(Data), c.c_void_p, c.c_void_p, FLOATS, c.c_size_t, c.POINTER(c.c_uint32),
                    ROW_POINTER, c.c_size_t, c.c_size_t, c.POINTER(Hit), c.POINTER(c.c_bool)]
    run.restype = c.c_size_t
    output = {}
    for ef in breadths:
        fallback = c.c_bool(False)
        fallback_queries = 0

        def search(query):
            return run(data, index.graph, workspace, query, K, c.byref(selector), selected, len(rows), ef,
                       index.hits, c.byref(fallback))

        def decode(found):
            nonlocal fallback_queries
            fallback_queries += fallback.value
            return native_ids(index, found)

        output[ef] = measure(search, decode, pointers, truth, stored.count)
        output[ef]["fallback_queries"] = fallback_queries
    return output


def planner(index, stored, queries, oracle, unfiltered_tune, unfiltered_test, workspace):
    results = {}
    ranks = filter_ranks(stored.count)
    tags = np.ctypeslib.as_array(stored.tags, shape=(stored.count,))
    for bucket in BUCKETS:
        if bucket == 100:
            tune = unfiltered_tune
            test = unfiltered_test
            eligible = stored.count
        else:
            eligible = stored.count * bucket // 100
            mask = ranks < eligible
            tags[:] = mask
            rows = np.flatnonzero(mask).astype(np.uintp, copy=False)
            truth = boundary_sets(oracle[f"ids_{bucket}"], oracle[f"distances_{bucket}"])
            tune = planner_case(index, stored, rows, queries[:CALIBRATION_QUERIES],
                                truth[:CALIBRATION_QUERIES], (0, *FILTERED_BREADTHS), workspace)
            if tune[0]["recall_at_10"] != 1.0:
                raise RuntimeError(f"Filtered calibration disagrees with float64 truth at {bucket}%")
            settings = {choose(tune, target) for target in RECALL_TARGETS}
            test = planner_case(index, stored, rows, queries[CALIBRATION_QUERIES:],
                                truth[CALIBRATION_QUERIES:], sorted({0, *settings}), workspace)
            if test[0]["recall_at_10"] != 1.0:
                raise RuntimeError(f"Filtered holdout disagrees with float64 truth at {bucket}%")
        results[bucket] = {"eligible": eligible, "calibration": tune, "evaluation": test,
                           "selected_ef": {target: choose(tune, target) for target in RECALL_TARGETS}}
        print(f"Planner measured at {bucket}% eligible", file=sys.stderr, flush=True)
    return results


def summarize_comparison(report, vdb_tune, vdb_test, faiss_tune, faiss_test):
    report["calibration"] = {"vdb": vdb_tune, "faiss": faiss_tune}
    report["evaluation"] = {"vdb": vdb_test, "faiss": faiss_test}
    report["matched_recall_settings"] = matched_settings(report["calibration"], report["evaluation"])
    report["interpolated_hnsw_p95"] = {
        target: {engine: interpolated_p95(rows, target)
                 for engine, rows in report["evaluation"].items()}
        for target in RECALL_TARGETS
    }


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("action", choices=("fixture", "faiss-build", "oracle", "exact", "compare", "planner"))
    parser.add_argument("--library", type=Path, default=Path("build/libvdb-benchmark.so"))
    parser.add_argument("--build-threads", type=int, default=6)
    parser.add_argument("--comparison", type=Path, help="Output of the compare action for the planner run")
    parser.add_argument("--shared-faiss-graph", action="store_true",
                        help="Use Faiss adjacency and vector storage in both engines with the benchmark adapter")
    args = parser.parse_args()
    root = args.directory
    corpus = base_vectors(root)
    database = root / "deep-10m.vdb"
    faiss_path = root / "deep-10m.faiss"
    oracle = root / "planner-float64-truth.npz"
    if args.action == "fixture":
        make_database(database, corpus)
        return
    if args.action == "faiss-build":
        if args.build_threads < 1:
            parser.error("--build-threads must be positive")
        build_faiss(faiss_path, corpus, args.build_threads)
        return
    query_ids, queries, truth = benchmark_queries(root, corpus)
    if args.action == "oracle":
        prepare_filtered_truth(oracle, corpus, queries)
        return

    split = CALIBRATION_QUERIES
    inputs = {name: checksum(root / name)
              for name in ("base.first-10m.fbin", "query.public.10K.fbin", "deep-10M.gt")}
    report = {"rows": COUNTS[0], "dimensions": COUNTS[1], "threads": 1, "k": K,
              "python": platform.python_version(), "platform": platform.platform(),
              "faiss": faiss.__version__, "seed": SEED, "calibration_ids": query_ids[:split].tolist(),
              "evaluation_ids": query_ids[split:].tolist(), "input_sha256": inputs,
              "shared_faiss_graph": args.shared_faiss_graph,
              "vdb_reuses_graph_workspace": args.action != "exact"}
    faiss.omp_set_num_threads(1)
    index = NativeIndex(args.library, corpus)
    if args.action in ("compare", "planner") and not args.shared_faiss_graph:
        if not database.with_suffix(".vdb.hnsw").is_file():
            raise ValueError("Build the Vector DB HNSW cache before timing")
    if args.action == "planner":
        if args.comparison is None:
            parser.error("planner requires --comparison")
        prior = json.loads(args.comparison.read_text())
        provenance = ("input_sha256", "calibration_ids", "evaluation_ids", "shared_faiss_graph")
        if any(prior[key] != report[key] for key in provenance):
            raise ValueError("Planner and unfiltered comparison must use the same data and query splits")
        tune = prior["calibration"]["vdb"]
        test = prior["evaluation"]["vdb"]
        if args.shared_faiss_graph:
            graph, flat = read_faiss(faiss_path, corpus)
            store = shared_graph(index, graph, flat)
        else:
            store = open_graph(index, database, corpus)
        with store as stored, np.load(oracle) as filtered_truth, native_workspace(index) as workspace:
            report["planner"] = planner(index, stored, queries, filtered_truth, tune, test, workspace)
    elif args.action == "compare" and args.shared_faiss_graph:
        graph, flat = read_faiss(faiss_path, corpus)
        with shared_graph(index, graph, flat):
            vdb_tune = native_unfiltered(index, queries[:split], truth[:split])
            faiss_tune = faiss_unfiltered(flat, graph, queries[:split], truth[:split])
            vdb_test = native_unfiltered(index, queries[split:], truth[split:])
            faiss_test = faiss_unfiltered(flat, graph, queries[split:], truth[split:])
        summarize_comparison(report, vdb_tune, vdb_test, faiss_tune, faiss_test)
    elif args.action == "compare":
        with open_graph(index, database, corpus) as stored:
            index.data_ref = c.byref(stored)
            release_mapped_pages(corpus)
            print("Measuring Vector DB calibration and held-out queries", file=sys.stderr, flush=True)
            vdb_tune = native_unfiltered(index, queries[:split], truth[:split])
            vdb_test = native_unfiltered(index, queries[split:], truth[split:])
        index.data_ref = c.byref(index.data)
        graph, flat = read_faiss(faiss_path, corpus)
        print("Measuring Faiss calibration and held-out queries", file=sys.stderr, flush=True)
        faiss_tune = faiss_unfiltered(flat, graph, queries[:split], truth[:split])
        faiss_test = faiss_unfiltered(flat, graph, queries[split:], truth[split:])
        summarize_comparison(report, vdb_tune, vdb_test, faiss_tune, faiss_test)
    else:
        native = native_unfiltered(index, queries[split:], truth[split:])
        flat = faiss.IndexFlatL2(corpus.shape[1])
        flat.add(corpus)
        release_mapped_pages(corpus)
        report["evaluation"] = {"vdb": native, "faiss": faiss_unfiltered(flat, None, queries[split:], truth[split:])}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
