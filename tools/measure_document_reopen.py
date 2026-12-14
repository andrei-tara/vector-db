# /// script
# requires-python = ">=3.11"
# dependencies = ["lancedb==0.42.1", "numpy==2.4.6", "pyarrow==26.0.1"]
# ///
"""Compare exact SciFact document search after reopening local Vector DB and LanceDB stores."""

import argparse
import ctypes as c
import json
import math
import os
import platform
import random
import subprocess
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import perf_counter_ns

import numpy as np

K = 10
OPEN_TRIALS = 30
WARM_PASSES = 3
TABLE = "passages"
FLOATS = c.POINTER(c.c_float)
FINGERPRINT = b"vdb_embedding_fingerprint"


class Data(c.Structure):
    _fields_ = [("dimensions", c.c_size_t), ("count", c.c_size_t),
                ("ids", c.POINTER(c.c_uint64)), ("tags", c.POINTER(c.c_uint32)),
                ("vectors", FLOATS)]


class Passage(c.Structure):
    _fields_ = [("document", c.c_size_t), ("begin", c.c_size_t), ("end", c.c_size_t)]


class Document(c.Structure):
    _fields_ = [("source", c.c_char_p), ("text", c.c_void_p)]


class Index(c.Structure):
    _fields_ = [("vectors", Data), ("passages", c.POINTER(Passage)),
                ("document_count", c.c_size_t), ("capacity", c.c_size_t)]


class SavedIndex(c.Structure):
    _fields_ = [("index", Index), ("documents", c.POINTER(Document)), ("text", c.c_void_p),
                ("payload", c.c_void_p)]


class Hit(c.Structure):
    _fields_ = [("id", c.c_uint64), ("distance", c.c_double)]


def load_native(path):
    lib = c.CDLL(str(path.resolve()))
    signatures = {
        "vdb_embedding_open": (c.c_void_p, [c.c_char_p]),
        "vdb_embedding_close": (None, [c.c_void_p]),
        "vdb_embedding_fingerprint": (c.c_uint64, [c.c_void_p]),
        "vdb_embed_text": (c.c_int, [c.c_void_p, c.c_char_p, FLOATS]),
        "vdb_saved_document_index_open": (c.c_bool, [c.POINTER(SavedIndex), c.c_char_p, c.c_uint64]),
        "vdb_saved_document_index_close": (None, [c.POINTER(SavedIndex)]),
        "vdb_saved_document_load_vectors": (c.c_bool, [c.POINTER(SavedIndex)]),
        "vdb_saved_document_load_text": (c.c_bool, [c.POINTER(SavedIndex), c.c_size_t]),
        "vdb_saved_document_search": (c.c_size_t, [c.POINTER(SavedIndex), FLOATS, c.c_size_t, c.POINTER(Hit)]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


@contextmanager
def open_model(lib, path):
    model = lib.vdb_embedding_open(os.fsencode(path))
    if not model:
        raise RuntimeError(f"Cannot open model at {path}")
    try:
        fingerprint = lib.vdb_embedding_fingerprint(model)
        vector = np.empty(256, dtype=np.float32)
        pointer = vector.ctypes.data_as(FLOATS)

        def embed(query):
            if lib.vdb_embed_text(model, query.encode("utf-8"), pointer) != 0:
                raise RuntimeError(f"Cannot embed query {query!r}")
            return vector, pointer

        yield fingerprint, embed
    finally:
        lib.vdb_embedding_close(model)


@contextmanager
def open_snapshot(lib, path, fingerprint):
    saved = SavedIndex()
    if not lib.vdb_saved_document_index_open(c.byref(saved), os.fsencode(path), fingerprint):
        raise RuntimeError(f"Cannot open snapshot at {path}")
    try:
        yield saved
    finally:
        lib.vdb_saved_document_index_close(c.byref(saved))


def passage_fields(saved, passage):
    doc = saved.documents[passage.document]
    return (doc.source.decode("utf-8"), passage.begin, passage.end,
            c.string_at(doc.text + passage.begin, passage.end - passage.begin).decode("utf-8"))


def write_lance_table(lib, db, saved, fingerprint):
    import pyarrow as pa

    index = saved.index
    rows, dimensions = index.vectors.count, index.vectors.dimensions
    if not lib.vdb_saved_document_load_vectors(c.byref(saved)) or not all(
        lib.vdb_saved_document_load_text(c.byref(saved), doc) for doc in range(index.document_count)
    ):
        raise RuntimeError("Cannot export the vectors and text from the document snapshot")
    vectors = np.ctypeslib.as_array(index.vectors.vectors, (rows * dimensions,))
    doc_ids = [index.passages[row].document for row in range(rows)]
    fields = list(zip(*(passage_fields(saved, index.passages[row]) for row in range(rows))))
    table = pa.table({
        "passage_id": pa.array(np.arange(rows, dtype=np.int64)),
        "document_id": pa.array(doc_ids, type=pa.int64()),
        **{name: pa.array(values) for name, values in zip(("source", "begin", "end", "text"), fields)},
        "vector": pa.FixedSizeListArray.from_arrays(pa.array(vectors), dimensions),
    }).replace_schema_metadata({FINGERPRINT: str(fingerprint).encode("ascii")})
    db.create_table(TABLE, table)
    stored = db.open_table(TABLE).to_arrow().sort_by("passage_id")
    saved_vectors = stored["vector"].combine_chunks().values.to_numpy()
    if (not stored.equals(table, check_metadata=True) or
            not np.array_equal(vectors.view(np.uint32), saved_vectors.view(np.uint32))):
        raise RuntimeError("Persisted LanceDB passages or vectors differ from the C snapshot")

    # A prefix this long cannot come from fewer than K distinct documents.
    prefix = sum(sorted(Counter(doc_ids).values(), reverse=True)[:K - 1]) + 1
    return index.document_count, rows, dimensions, prefix


@contextmanager
def open_native_search(lib, path, fingerprint):
    with open_snapshot(lib, path, fingerprint) as saved:
        hits = (Hit * K)()
        snapshot = c.byref(saved)

        def search(query):
            _, pointer = query
            if lib.vdb_saved_document_search(snapshot, pointer, K, hits) != K:
                raise RuntimeError("Vector DB did not return ten distinct documents")
            return [(*passage_fields(saved, saved.index.passages[hit.id - 1]), hit.distance)
                    for hit in hits]

        yield search


def open_lance_search(lancedb, path, fingerprint, prefix):
    session = lancedb.Session()
    db = lancedb.connect(path, session=session)
    table = db.open_table(TABLE)
    metadata = table.schema.metadata or {}
    if metadata.get(FINGERPRINT) != str(fingerprint).encode("ascii"):
        raise RuntimeError("LanceDB table belongs to a different embedding model")

    def search(query):
        vector, _ = query
        rows = (table.search(vector, vector_column_name="vector").distance_type("l2")
                .bypass_vector_index().limit(prefix)
                .select(["passage_id", "document_id", "source", "begin", "end", "text", "_distance"])
                .to_arrow())
        distances, ids, documents = (rows[field].to_pylist()
                                     for field in ("_distance", "passage_id", "document_id"))
        order = sorted(range(len(rows)), key=lambda i: (distances[i], ids[i]))
        result_columns = [rows[field] for field in ("source", "begin", "end", "text")]
        seen, hits = set(), []
        for row in order:
            document = documents[row]
            if document not in seen:
                seen.add(document)
                hits.append((*[column[row].as_py() for column in result_columns], distances[row]))
                if len(hits) == K:
                    return hits
        raise RuntimeError("LanceDB did not return ten distinct documents")

    return search


def load_scifact(queries_path, qrels_path):
    judgments = defaultdict(dict)
    for row in qrels_path.read_text(encoding="utf-8").splitlines()[1:]:
        query, document, relevance = row.split("\t")
        if int(relevance) > 0:
            judgments[query][document] = int(relevance)
    queries = [(key, text) for key, text in
               (line.split("\t", 1) for line in queries_path.read_text(encoding="utf-8").split("\n")
                if line) if key in judgments]
    if len(queries) != 300 or len(judgments) != 300:
        raise ValueError("Expected the 300 labeled SciFact test queries")
    return queries, judgments


def verify(query_id, baseline, peer, *, exact_distances=False):
    max_delta = 0.0
    for rank, (left, right) in enumerate(zip(baseline, peer, strict=True), 1):
        distances_match = (left[-1] == right[-1] if exact_distances else
                           math.isclose(left[-1], right[-1], abs_tol=1e-6, rel_tol=1e-5))
        if left[:-1] != right[:-1] or not distances_match:
            raise RuntimeError(f"Result mismatch at rank {rank} for SciFact query {query_id}: "
                               f"{left[:3] + left[-1:]} vs {right[:3] + right[-1:]}")
        max_delta = max(max_delta, abs(left[-1] - right[-1]))
    return max_delta


def quality(ranked, judgments):
    ids = [Path(row[0]).stem for row in ranked]
    grades = [judgments.get(key, 0) for key in ids]

    def dcg(values):
        return sum((2 ** value - 1) / math.log2(rank + 2) for rank, value in enumerate(values))

    return (dcg(grades) / dcg(sorted(judgments.values(), reverse=True)[:K]),
            sum(grade > 0 for grade in grades) / len(judgments),
            next((1 / rank for rank, grade in enumerate(grades, 1) if grade > 0), 0))


def stats(samples):
    ordered = sorted(samples)
    return {"samples": len(samples),
            **{f"p{p}_ms": ordered[math.ceil(len(samples) * p / 100) - 1] / 1e6 for p in (50, 95)}}


def measure_cli(args, queries):
    command = [str(args.cli.resolve()), "search-doc-index", str(args.snapshot), str(args.model), str(K)]
    one_shot, expected = [], {}
    for key, query in queries[::len(queries) // OPEN_TRIALS]:
        started = perf_counter_ns()
        result = subprocess.run([*command, query], check=True, stdout=subprocess.PIPE, timeout=30)
        one_shot.append(perf_counter_ns() - started)
        expected[key] = result.stdout

    elapsed = []
    started = perf_counter_ns()
    with subprocess.Popen([*command, "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as session:
        for key, query in queries:
            session.stdin.write(query.encode("utf-8") + b"\n")
            session.stdin.flush()
            lines = []
            while (line := session.stdout.readline()) and line.strip():
                lines.append(line)
            elapsed.append(perf_counter_ns() - started)
            if not line or len(lines) != K + 1 or (key in expected and b"".join(lines) != expected[key]):
                raise RuntimeError(f"Resident CLI output changed for SciFact query {key}")
            started = perf_counter_ns()
        session.stdin.close()
        if session.wait(timeout=30) != 0:
            raise RuntimeError("Resident CLI exited with an error")
    return {"fresh_process": stats(one_shot), "resident_first_query_ms": elapsed[0] / 1e6,
            "resident_warm_queries": stats(elapsed[1:]), "identical_stdout_queries": len(expected)}


def measure(args, lancedb):
    lib = load_native(args.library)
    baseline = load_native(args.baseline_library) if args.baseline_library is not None else None
    queries, judgments = load_scifact(args.queries, args.qrels)
    with open_model(lib, args.model) as (fingerprint, _):
        with open_snapshot(lib, args.snapshot, fingerprint) as saved:
            db = lancedb.connect(args.lance_dir)
            documents, passages, dimensions, prefix = write_lance_table(lib, db, saved, fingerprint)
    del db

    native = {"vector_db": (lib, args.snapshot)}
    if baseline is not None:
        native["vector_db_baseline"] = (baseline, args.snapshot)
    if args.eager_snapshot is not None:
        native["vector_db_eager"] = (lib, args.eager_snapshot)
    engines = (*native, "lancedb")

    def open_search(stack, name, fingerprint):
        if name in native:
            library, path = native[name]
            return stack.enter_context(open_native_search(library, path, fingerprint))
        return open_lance_search(lancedb, args.lance_dir, fingerprint, prefix)

    def verify_engines(key, ranked):
        return max(verify(key, ranked["vector_db"], ranked[name], exact_distances=name in native)
                   for name in engines[1:])

    metrics = {name: defaultdict(list) for name in engines}
    max_delta = 0.0
    for trial in range(OPEN_TRIALS):
        key, query = queries[trial * len(queries) // OPEN_TRIALS]
        rotation = trial % len(engines)
        order = engines[rotation:] + engines[:rotation]
        ranked = {}
        for name in order:
            with ExitStack() as stack:
                started = perf_counter_ns()
                fingerprint, embed = stack.enter_context(open_model(lib, args.model))
                model_ready = perf_counter_ns()
                search = open_search(stack, name, fingerprint)
                opened = perf_counter_ns()
                ranked[name] = search(embed(query))
                finished = perf_counter_ns()
                metrics[name]["reopen_store"].append(opened - model_ready)
                metrics[name]["store_open_to_first_result"].append(finished - model_ready)
                metrics[name]["reopen_to_first_result"].append(finished - started)
            del search, embed
        max_delta = max(max_delta, verify_engines(key, ranked))

    scores = []
    with ExitStack() as stack:
        fingerprint, embed = stack.enter_context(open_model(lib, args.model))
        searchers = {name: open_search(stack, name, fingerprint) for name in engines}
        for _, query in queries[:10]:
            for search in searchers.values():
                search(embed(query))
        for run in range(WARM_PASSES):
            order = random.Random(run).sample(queries, len(queries))
            for turn, (key, query) in enumerate(order):
                ranked = {}
                rotation = (run + turn) % len(engines)
                for name in engines[rotation:] + engines[:rotation]:
                    started = perf_counter_ns()
                    ranked[name] = searchers[name](embed(query))
                    metrics[name]["warm_text_query"].append(perf_counter_ns() - started)
                max_delta = max(max_delta, verify_engines(key, ranked))
                if run == 0:
                    scores.append(quality(ranked["vector_db"], judgments[key]))

    return {
        "machine": platform.platform(), "lancedb_version": lancedb.__version__,
        "lancedb_threads": args.lance_threads,
        "corpus": {"documents": documents, "passages": passages, "dimensions": dimensions,
                   "queries": len(queries), "k": K, "lancedb_exact_prefix": prefix},
        "quality": dict(zip(("ndcg_at_10", "recall_at_10", "mrr_at_10"),
                            (sum(values) / len(scores) for values in zip(*scores)))),
        "parity": {"unique_queries": len(queries), "max_squared_l2_delta": max_delta,
                   **({"native_distances_identical": True} if baseline is not None else {})},
        "timing": {name: {metric: stats(values) for metric, values in timings.items()}
                   for name, timings in metrics.items()},
        "stored_bytes": {**{name: path.stat().st_size for name, (_, path) in native.items()},
                         "lancedb": sum(path.stat().st_size for path in args.lance_dir.rglob("*")
                                       if path.is_file())},
        **({"cli": measure_cli(args, queries)} if args.cli else {}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("library", "snapshot", "model", "queries", "qrels", "lance_dir"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--eager-snapshot", type=Path, help="include a version 1 snapshot of the same corpus")
    parser.add_argument("--baseline-library", type=Path, help="compare an earlier build on the same snapshot")
    parser.add_argument("--cli", type=Path, help="also time fresh and resident native CLI processes")
    parser.add_argument("--lance-threads", choices=("single", "default"), default="single")
    args = parser.parse_args()
    if args.lance_dir.exists():
        parser.error("use a new directory for the matching LanceDB table")
    for key in ("LANCE_CPU_THREADS", "LANCE_IO_THREADS"):
        if args.lance_threads == "single":
            os.environ[key] = "1"
        else:
            os.environ.pop(key, None)
    import lancedb

    print(json.dumps(measure(args, lancedb), indent=2))


if __name__ == "__main__":
    main()
