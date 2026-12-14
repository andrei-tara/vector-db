"""Time original and packed model startup on the same SciFact snapshot."""

import argparse
import ctypes as c
import json
import os
import platform
import subprocess
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter_ns

DIMENSIONS = 256
TOP_K = 10
TRIALS = 60


def load_native(path):
    lib = c.CDLL(str(path.resolve()))
    lib.vdb_embedding_open.argtypes = [c.c_char_p]
    lib.vdb_embedding_open.restype = c.c_void_p
    lib.vdb_embedding_close.argtypes = [c.c_void_p]
    lib.vdb_embedding_close.restype = None
    lib.vdb_embedding_fingerprint.argtypes = [c.c_void_p]
    lib.vdb_embedding_fingerprint.restype = c.c_uint64
    lib.vdb_embed_text.argtypes = [c.c_void_p, c.c_char_p, c.POINTER(c.c_float)]
    lib.vdb_embed_text.restype = c.c_int
    return lib


@contextmanager
def open_model(lib, path):
    model = lib.vdb_embedding_open(os.fsencode(path))
    if not model:
        raise RuntimeError(f"Cannot load model {path}")
    try:
        yield model
    finally:
        lib.vdb_embedding_close(model)


def scifact_queries(path, qrels):
    labeled = {line.split(b"\t", 1)[0] for line in qrels.read_bytes().splitlines()[1:]}
    queries = [query for key, query in (line.split(b"\t", 1) for line in path.read_bytes().splitlines())
               if key in labeled]
    if len(queries) != 300:
        raise ValueError("Expected the 300 labeled SciFact test queries")
    return queries


def stats(samples):
    ordered = sorted(samples)
    return {"samples": len(samples),
            **{f"p{p}_ms": ordered[(len(samples) * p + 99) // 100 - 1] / 1e6 for p in (50, 95)}}


def check_embeddings(lib, original, packed, queries):
    vectors = [(c.c_float * DIMENSIONS)(), (c.c_float * DIMENSIONS)()]
    with open_model(lib, original) as left, open_model(lib, packed) as right:
        fingerprint = lib.vdb_embedding_fingerprint(left)
        if lib.vdb_embedding_fingerprint(right) != fingerprint:
            raise RuntimeError("The packed model fingerprint changed")
        for query in queries:
            for model, vector in zip((left, right), vectors):
                if lib.vdb_embed_text(model, query, vector) != 0:
                    raise RuntimeError(f"Cannot embed query {query!r}")
            if bytes(vectors[0]) != bytes(vectors[1]):
                raise RuntimeError(f"The packed model changed the vector for {query!r}")
    return fingerprint


def run_search(binary, snapshot, model, query, stdin=None):
    result = subprocess.run([str(binary.resolve()), "search-doc-index", str(snapshot), str(model),
                             str(TOP_K), query.decode("utf-8")], input=stdin,
                            stdout=subprocess.PIPE, check=True, timeout=30)
    return result.stdout


def measure(args):
    lib = load_native(args.library)
    models = {"original": args.original, "packed": args.packed}
    queries = scifact_queries(args.queries, args.qrels)
    fingerprint = check_embeddings(lib, *models.values(), queries)
    stdin = b"\n".join(queries) + b"\n"
    expected = run_search(args.binary, args.snapshot, args.original, b"-", stdin)
    if (len(expected.splitlines()) != len(queries) * (TOP_K + 2) or
            run_search(args.binary, args.snapshot, args.packed, b"-", stdin) != expected):
        raise RuntimeError("The packed model changed the resident CLI rankings")

    timings = {name: defaultdict(list) for name in models}
    names = tuple(models)
    for trial, query in enumerate(queries[::len(queries) // TRIALS]):
        order = names if trial % 2 == 0 else names[::-1]
        for name in order:
            started = perf_counter_ns()
            with open_model(lib, models[name]) as model:
                opened = perf_counter_ns()
                identity = lib.vdb_embedding_fingerprint(model)
                ready = perf_counter_ns()
            if identity != fingerprint:
                raise RuntimeError("The embedding model fingerprint changed on reopen")
            timings[name]["load_model"].append(opened - started)
            timings[name]["load_and_fingerprint"].append(ready - started)

        results = {}
        for name in order:
            started = perf_counter_ns()
            results[name] = run_search(args.binary, args.snapshot, models[name], query)
            timings[name]["fresh_cli_first_query"].append(perf_counter_ns() - started)
        if results["original"] != results["packed"]:
            raise RuntimeError(f"The packed model changed the CLI results for {query!r}")

    return {
        "machine": platform.platform(), "dimensions": DIMENSIONS,
        "stored_bytes": {"original": sum((args.original / name).stat().st_size
                                         for name in ("model.safetensors", "vocab.txt")),
                         "packed": args.packed.stat().st_size},
        "parity": {"bit_identical_query_embeddings": len(queries), "identical_ranked_queries": len(queries),
                   "fingerprint": f"{fingerprint:016x}"},
        "timing": {name: {stage: stats(samples) for stage, samples in metrics.items()}
                   for name, metrics in timings.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binary", "library", "snapshot", "original", "packed", "queries", "qrels"):
        parser.add_argument(name, type=Path)
    print(json.dumps(measure(parser.parse_args()), indent=2))


if __name__ == "__main__":
    main()
