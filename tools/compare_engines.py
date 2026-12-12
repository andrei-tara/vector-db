# /// script
# requires-python = ">=3.11"
# dependencies = ["faiss-cpu==1.13.2", "numpy==2.4.6", "sqlite-vec==0.1.9"]
# ///
"""Compare warm single-query kNN on the same unfiltered GloVe embeddings."""

from __future__ import annotations

import argparse
import csv
import ctypes as c
import hashlib
import json
import math
import os
import platform
import sqlite3
import struct
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

# Set before importing libraries that initialize thread pools.
for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[variable] = "1"

import faiss
import numpy as np
import sqlite_vec


K = 10
EF_VALUES = (16, 32, 64, 128, 256)
RECALL_TARGET = 0.95
PASSES = 3
FLOATS = c.POINTER(c.c_float)


class Data(c.Structure):
    _fields_ = [
        ("dimensions", c.c_size_t), ("count", c.c_size_t),
        ("ids", c.POINTER(c.c_uint64)), ("tags", c.POINTER(c.c_uint32)),
        ("vectors", FLOATS),
    ]


class Hit(c.Structure):
    _fields_ = [("id", c.c_uint64), ("distance", c.c_double)]


class NativeIndex:
    def __init__(self, library: Path, corpus: np.ndarray):
        self.library = c.CDLL(str(library.resolve()))
        data_ptr, hit_ptr = c.POINTER(Data), c.POINTER(Hit)
        self.library.vdb_exact.argtypes = [data_ptr, FLOATS, c.c_size_t, c.c_void_p, hit_ptr]
        self.library.vdb_exact.restype = c.c_size_t
        self.library.vdb_graph_build.argtypes = [data_ptr]
        self.library.vdb_graph_build.restype = c.c_void_p
        self.library.vdb_graph_search.argtypes = [
            c.c_void_p, FLOATS, c.c_size_t, c.c_size_t, c.c_void_p, hit_ptr,
        ]
        self.library.vdb_graph_search.restype = c.c_size_t
        self.library.vdb_graph_free.argtypes = [c.c_void_p]
        self.library.vdb_graph_free.restype = None
        self.corpus = corpus
        self.ids = np.arange(1, len(corpus) + 1, dtype=np.uint64)
        self.data = Data(corpus.shape[1], len(corpus), self.ids.ctypes.data_as(c.POINTER(c.c_uint64)),
                         None, corpus.ctypes.data_as(FLOATS))
        self.data_ref = c.byref(self.data)
        self.hits = (Hit * K)()
        self.graph = None

    def build(self):
        self.graph = self.library.vdb_graph_build(self.data_ref)
        if not self.graph:
            raise RuntimeError("Vector DB could not build its HNSW graph")

    def close(self):
        if self.graph:
            self.library.vdb_graph_free(self.graph)
            self.graph = None


def load_embeddings(path: Path):
    raw = path.read_bytes()
    header = struct.Struct("<8sIIII")
    magic, dimensions, count, calibration, evaluation = header.unpack_from(raw)
    if (magic != b"VDBEMB1\x00" or not 1 <= dimensions <= 4096 or count < K
            or not calibration or not evaluation
            or len(raw) != header.size + 4 * dimensions * (count + calibration + evaluation)):
        raise ValueError("Expected a complete VDBEMB1 dataset with both query splits")
    values = np.frombuffer(raw, dtype="<f4", offset=header.size).astype(np.float32, copy=False)
    if not np.isfinite(values).all():
        raise ValueError("Dataset contains nonfinite vectors")
    corpus, tune, test = np.split(values.reshape(-1, dimensions), [count, count + calibration])
    return corpus, tune, test, hashlib.sha256(raw).hexdigest()


def exact_truth(corpus: np.ndarray, queries: np.ndarray):
    corpus64 = corpus.astype(np.float64)
    truth = []
    for query in queries:
        delta = corpus64 - query
        distances = np.einsum("ij,ij->i", delta, delta)
        k_distance = np.partition(distances, K - 1)[K - 1]
        # Count equally distant boundary IDs as valid alternatives.
        truth.append(set(np.flatnonzero(distances <= k_distance + 1e-12) + 1))
    return truth


def percentile(samples: list[int], p: float) -> float:
    return sorted(samples)[math.ceil(len(samples) * p) - 1] / 1000


def measure(search, decode, queries, truth, corpus_size):
    orders = [np.random.default_rng(seed).permutation(len(queries)).tolist()
              for seed in range(PASSES)]
    matches = 0
    p50s, p95s = [], []
    for pass_number, order in enumerate(orders):
        for row in order[:32]:
            search(queries[row])
        samples = []
        for row in order:
            query = queries[row]
            start = perf_counter_ns()
            result = search(query)
            samples.append(perf_counter_ns() - start)
            if pass_number == 0:
                ids = list(decode(result))
                hits = set(ids)
                if len(ids) != K or len(hits) != K or min(hits) < 1 or max(hits) > corpus_size:
                    raise RuntimeError(f"Invalid top-{K} IDs: {ids!r}")
                matches += len(hits & truth[row])
        p50s.append(percentile(samples, 0.50))
        p95s.append(percentile(samples, 0.95))
    return {
        "recall_at_10": matches / (len(queries) * K), "p50_us": median(p50s),
        "p95_us": median(p95s), "p95_min_us": min(p95s), "p95_max_us": max(p95s),
    }


def run_comparison(corpus, calibration, evaluation, library):
    faiss.omp_set_num_threads(1)
    native = NativeIndex(library, corpus)
    sqlite = sqlite3.connect(":memory:")
    try:
        start = perf_counter_ns()
        native.build()
        native_build = (perf_counter_ns() - start) / 1e6

        start = perf_counter_ns()
        flat = faiss.IndexFlatL2(corpus.shape[1])
        flat.add(corpus)
        flat_build = (perf_counter_ns() - start) / 1e6
        start = perf_counter_ns()
        hnsw = faiss.IndexHNSWFlat(corpus.shape[1], 12)
        hnsw.hnsw.efConstruction = 96
        hnsw.add(corpus)
        hnsw_build = (perf_counter_ns() - start) / 1e6

        sqlite.enable_load_extension(True)
        sqlite_vec.load(sqlite)
        sqlite.enable_load_extension(False)
        sqlite_vec_version, = sqlite.execute("SELECT vec_version()").fetchone()
        start = perf_counter_ns()
        with sqlite:
            sqlite.execute(f"CREATE VIRTUAL TABLE vectors USING vec0(embedding float[{corpus.shape[1]}])")
            sqlite.executemany("INSERT INTO vectors(rowid, embedding) VALUES (?, ?)",
                               ((index, vector) for index, vector in enumerate(corpus, 1)))
        sqlite_build = (perf_counter_ns() - start) / 1e6

        def sqlite_exact(query):
            return sqlite.execute(
                "SELECT rowid, distance FROM vectors WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                (query, K),
            ).fetchall()

        def native_ids(hits):
            return [hit.id for hit in native.hits[:hits]]

        def faiss_ids(result):
            return result[1][0] + 1

        methods = [
            ("vector-db exact", 0, native.library.vdb_exact, native_ids),
            ("Faiss FlatL2", 0, flat.search, faiss_ids),
            ("sqlite-vec exact", 0, sqlite_exact, lambda rows: [row[0] for row in rows]),
        ]
        for ef in EF_VALUES:
            methods.append(("vector-db HNSW", ef, native.library.vdb_graph_search, native_ids))
            methods.append(("Faiss HNSW", ef, hnsw.search, faiss_ids))

        measured = []
        selected = {}
        for split, vectors in (("calibration", calibration), ("evaluation", evaluation)):
            truth = exact_truth(corpus, vectors)
            native_queries = [vector.ctypes.data_as(FLOATS) for vector in vectors]
            faiss_queries = [vector.reshape(1, -1) for vector in vectors]
            for name, ef, function, decode in methods:
                if name == "vector-db exact":
                    search = lambda query: function(native.data_ref, query, K, None, native.hits)
                    prepared = native_queries
                elif name == "vector-db HNSW":
                    search = lambda query: function(native.graph, query, K, ef, None, native.hits)
                    prepared = native_queries
                elif name.startswith("Faiss"):
                    if ef:
                        hnsw.hnsw.efSearch = ef
                    search = lambda query: function(query, K)
                    prepared = faiss_queries
                else:
                    search, prepared = function, vectors
                metrics = measure(search, decode, prepared, truth, len(corpus))
                if not ef and metrics["recall_at_10"] < 0.999:
                    raise RuntimeError(f"{name} exact recall fell below 99.9%: {metrics}")
                measured.append({"split": split, "method": name, "ef": ef, **metrics})

            if split == "calibration":
                for name in ("vector-db HNSW", "Faiss HNSW"):
                    eligible = [row for row in measured if row["method"] == name
                                and row["recall_at_10"] >= RECALL_TARGET]
                    best = min(eligible, key=lambda row: (row["p95_us"], row["ef"]), default=None)
                    selected[name] = best["ef"] if best else None

        metadata = {
            "build_ms": {"vector-db HNSW": native_build, "Faiss FlatL2": flat_build,
                         "Faiss HNSW": hnsw_build, "sqlite-vec exact": sqlite_build},
            "numpy": np.__version__, "faiss": faiss.__version__, "sqlite": sqlite3.sqlite_version,
            "sqlite_vec": sqlite_vec_version, "calibration_selected_ef": selected,
        }
        return measured, metadata
    finally:
        sqlite.close()
        native.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("embeddings", type=Path)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    args = parser.parse_args()
    corpus, calibration, evaluation, checksum = load_embeddings(args.embeddings)
    rows, metadata = run_comparison(corpus, calibration, evaluation, args.library)
    for row in rows:
        row["calibration_selected"] = row["ef"] != 0 and row["ef"] == metadata[
            "calibration_selected_ef"][row["method"]]
    metadata.update({
        "rows": len(corpus), "dimensions": corpus.shape[1], "k": K, "passes": PASSES,
        "calibration_queries": len(calibration), "evaluation_queries": len(evaluation),
        "recall_target": RECALL_TARGET, "embeddings_sha256": checksum,
        "platform": platform.platform(), "python": platform.python_version(),
    })
    with args.metadata.open("x", encoding="utf-8") as output:
        json.dump(metadata, output, indent=2, sort_keys=True)
        output.write("\n")
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    main()
