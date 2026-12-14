# /// script
# requires-python = ">=3.11"
# dependencies = ["model2vec-rs==0.6.1", "numpy==2.4.6"]
# ///
"""Compare two 256-dimensional models over the same SciFact passages and exact ranker."""

import argparse
import ctypes as c
import hashlib
import importlib.metadata
import json
import os
import platform
import random
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import perf_counter_ns

import numpy as np
from model2vec_rs import StaticModel

from measure_document_reopen import (
    Document, FLOATS, Index, K, OPEN_TRIALS, WARM_PASSES, load_native, load_scifact,
    open_model, open_native_search, open_snapshot, passage_fields, quality, stats,
)

BLINK_FILES = ("config.json", "model.safetensors", "tokenizer.json")
MODEL_INFO = {
    "packed": {"name": "Vector DB", "checkpoint": "sentence-transformers/static-retrieval-mrl-en-v1",
               "runtime": "Vector DB C, packed FP32 at 256 dimensions"},
    "blink": {"name": "Blink-8M", "checkpoint": "minishlab/blink-8M", "runtime": "Model2Vec Rust"},
}
NATIVE_INFO = {"name": "Vector DB with Blink-8M", "checkpoint": "minishlab/blink-8M",
               "runtime": "Vector DB C, packed FP32 at 256 dimensions"}
DIMENSIONS = 256


def blink_identity(path):
    hashes = {}
    for name in BLINK_FILES:
        with (path / name).open("rb") as file:
            hashes[name] = hashlib.file_digest(file, "sha256").hexdigest()
    # Identify the benchmark snapshot and its normalized FP32 embeddings.
    digest = hashlib.sha256(b"blink-8m/model2vec-rs-0.6.1/l2/256\0")
    for name in BLINK_FILES:
        digest.update(bytes.fromhex(hashes[name]))
    return int.from_bytes(digest.digest()[:8], "little"), hashes


def save_snapshot(lib, path, fingerprint, saved, vectors):
    lib.vdb_document_index_save.argtypes = [c.c_char_p, c.POINTER(Index), c.POINTER(Document), c.c_uint64]
    lib.vdb_document_index_save.restype = c.c_bool
    index = saved.index
    # Borrow the original text and passage ranges. Only the embeddings and
    # model identity differ between the benchmark snapshots.
    peer = Index(index.vectors, index.passages, index.document_count, 0)
    peer.vectors.vectors = vectors.ctypes.data_as(FLOATS)
    if not lib.vdb_document_index_save(os.fsencode(path), c.byref(peer), saved.documents, fingerprint):
        raise RuntimeError(f"Cannot save the benchmark index {path}")


def native_blink_snapshot(lib, args, saved, blink, passages, rust_vectors, queries):
    with open_model(lib, args.native_blink_model) as (fingerprint, embed):
        native_vectors = np.empty_like(rust_vectors)
        for i, passage in enumerate(passages):
            native_vectors[i] = embed(passage)[0]
        expected = blink.encode([query for _, query in queries])
        actual = np.stack([embed(query)[0].copy() for _, query in queries])
    if not np.array_equal(native_vectors.view(np.uint32), rust_vectors.view(np.uint32)):
        raise RuntimeError("Native and Rust Blink passage embeddings differ")
    if not np.array_equal(actual.view(np.uint32), expected.view(np.uint32)):
        raise RuntimeError("Native and Rust Blink query embeddings differ")
    save_snapshot(lib, args.native_blink_snapshot, fingerprint, saved, native_vectors)
    return {"bit_identical_passage_embeddings": len(passages), "bit_identical_query_embeddings": len(queries)}


def build_blink_snapshots(lib, args, fingerprint, queries):
    with open_model(lib, args.packed) as (packed_fingerprint, _):
        with open_snapshot(lib, args.snapshot, packed_fingerprint) as saved:
            index = saved.index
            rows = index.vectors.count
            if (index.document_count, rows, index.vectors.dimensions) != (5183, 16205, DIMENSIONS):
                raise ValueError("Expected the 128-token SciFact snapshot with 5,183 documents and 16,205 passages")
            if not all(lib.vdb_saved_document_load_text(c.byref(saved), doc)
                       for doc in range(index.document_count)):
                raise RuntimeError("Cannot read the SciFact source documents from the snapshot")
            texts = [passage_fields(saved, index.passages[row])[-1] for row in range(rows)]
            blink = StaticModel.from_pretrained(args.blink, normalize=True)
            vectors = np.ascontiguousarray(blink.encode(texts, batch_size=512))
            if (vectors.dtype != np.float32 or vectors.shape != (rows, DIMENSIONS) or
                    not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5, rtol=0)):
                raise RuntimeError("Expected one finite, L2-normalized FP32 Blink vector per passage")

            save_snapshot(lib, args.blink_snapshot, fingerprint, saved, vectors)
            parity = {}
            if args.native_blink_model is not None:
                parity = native_blink_snapshot(lib, args, saved, blink, texts, vectors, queries)
            return {"documents": index.document_count, "passages": rows, "dimensions": DIMENSIONS}, parity


@contextmanager
def open_encoder(lib, args, name, blink_fingerprint):
    if name != "blink":
        path = args.packed if name == "packed" else args.native_blink_model
        with open_model(lib, path) as engine:
            yield engine
        return
    model = StaticModel.from_pretrained(args.blink, normalize=True)

    def embed(query):
        vector = model.encode(query)
        return vector, vector.ctypes.data_as(FLOATS)

    yield blink_fingerprint, embed


def compare_quality(scores):
    names = ("ndcg_at_10", "recall_at_10", "mrr_at_10")
    packed, blink = (np.asarray(scores[name]) for name in ("packed", "blink"))
    deltas = blink - packed
    rng = np.random.default_rng(20261214)
    boot = deltas[rng.integers(0, len(deltas), size=(4000, len(deltas)))].mean(axis=1)
    paired = {}
    for i, metric in enumerate(names):
        delta = deltas[:, i]
        paired[metric] = {"blink_minus_packed": float(delta.mean()),
                          "bootstrap_ci95": np.quantile(boot[:, i], [0.025, 0.975]).tolist(),
                          "blink_wins": int(np.count_nonzero(delta > 0)),
                          "ties": int(np.count_nonzero(delta == 0)),
                          "packed_wins": int(np.count_nonzero(delta < 0))}
    return {**{name: dict(zip(names, np.asarray(values).mean(axis=0).tolist()))
               for name, values in scores.items()}, "paired": paired}


def measure(args):
    lib = load_native(args.library)
    queries, judgments = load_scifact(args.queries, args.qrels)
    blink_fingerprint, blink_hashes = blink_identity(args.blink)
    corpus, parity = build_blink_snapshots(lib, args, blink_fingerprint, queries)
    snapshots = {"packed": args.snapshot, "blink": args.blink_snapshot}
    model_info = dict(MODEL_INFO)
    stored_bytes = {"packed": args.packed.stat().st_size,
                    "blink": sum((args.blink / name).stat().st_size for name in BLINK_FILES)}
    if args.native_blink_model is not None:
        snapshots["blink_native"] = args.native_blink_snapshot
        model_info["blink_native"] = NATIVE_INFO
        stored_bytes["blink_native"] = args.native_blink_model.stat().st_size
    models = tuple(snapshots)
    timings = {name: {key: [] for key in ("model_open", "open_to_first_result", "warm_encode", "warm_text_query")}
               for name in models}

    for trial, (_, query) in enumerate(queries[::len(queries) // OPEN_TRIALS]):
        rotation = trial % len(models)
        for name in models[rotation:] + models[:rotation]:
            with ExitStack() as stack:
                start = perf_counter_ns()
                fingerprint, embed = stack.enter_context(open_encoder(lib, args, name, blink_fingerprint))
                opened = perf_counter_ns()
                search = stack.enter_context(open_native_search(lib, snapshots[name], fingerprint))
                search(embed(query))
                finished = perf_counter_ns()
            timings[name]["model_open"].append(opened - start)
            timings[name]["open_to_first_result"].append(finished - start)
            del embed, search

    scores = {name: [] for name in models}
    with ExitStack() as stack:
        engines = {}
        for name in models:
            fingerprint, embed = stack.enter_context(open_encoder(lib, args, name, blink_fingerprint))
            engines[name] = embed, stack.enter_context(open_native_search(lib, snapshots[name], fingerprint))
        for _, query in queries[:10]:
            for embed, search in engines.values():
                search(embed(query))
        for turn in range(WARM_PASSES):
            for i, (key, query) in enumerate(random.Random(turn).sample(queries, len(queries))):
                ranked = {}
                rotation = (turn + i) % len(models)
                for name in models[rotation:] + models[:rotation]:
                    embed, search = engines[name]
                    start = perf_counter_ns()
                    vector = embed(query)
                    encoded = perf_counter_ns()
                    hits = search(vector)
                    finished = perf_counter_ns()
                    timings[name]["warm_encode"].append(encoded - start)
                    timings[name]["warm_text_query"].append(finished - start)
                    ranked[name] = hits
                    if turn == 0:
                        scores[name].append(quality(hits, judgments[key]))
                if "blink_native" in ranked and ranked["blink_native"] != ranked["blink"]:
                    raise RuntimeError(f"Native and Rust Blink rankings or distances differ for query {key}")

    return {
        "machine": platform.platform(), "python": platform.python_version(), "numpy": np.__version__,
        "model2vec_rs": importlib.metadata.version("model2vec-rs"), "blink_asset_sha256": blink_hashes,
        "models": model_info,
        "corpus": {**corpus, "queries": len(queries), "k": K, "chunk_tokens": 128},
        "stored_model_bytes": stored_bytes,
        **({"native_blink_parity": {**parity, "identical_rankings_and_distances": len(queries)}} if parity else {}),
        "quality": compare_quality(scores),
        "timing": {name: {stage: stats(samples) for stage, samples in metrics.items()}
                   for name, metrics in timings.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("library", "snapshot", "packed", "blink", "blink_snapshot", "queries", "qrels"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--native-blink-model", type=Path, help="compare a native packed Blink-8M model")
    parser.add_argument("--native-blink-snapshot", type=Path, help="output path for the native Blink benchmark index")
    args = parser.parse_args()
    if args.blink_snapshot.exists():
        parser.error("use a new path for the Blink benchmark snapshot")
    if (args.native_blink_model is None) != (args.native_blink_snapshot is None):
        parser.error("provide both native Blink arguments together")
    if args.native_blink_snapshot is not None and args.native_blink_snapshot.exists():
        parser.error("use a new path for the native Blink benchmark snapshot")
    os.environ["RAYON_NUM_THREADS"] = "1"
    print(json.dumps(measure(args), indent=2))


if __name__ == "__main__":
    main()
