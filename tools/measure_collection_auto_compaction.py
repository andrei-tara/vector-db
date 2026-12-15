"""Compare automatic and manual-only collection compaction on SciFact."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import platform
import shutil
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

from measure_collection_compaction import read_jsonl, verify_sdk_results
from vector_db_native import DocumentCollection


def percentiles(samples):
    ordered = sorted(samples)

    def percentile(fraction):
        position = fraction * (len(ordered) - 1)
        low = int(position)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (position - low) * (ordered[high] - ordered[low])

    return {"samples": len(ordered), "p50_ms": percentile(0.5), "p95_ms": percentile(0.95),
            "p99_ms": percentile(0.99), "max_ms": ordered[-1]}


def query_once(db, query):
    start = perf_counter()
    db.search(query["text"], k=10, tag=query["tag"])
    return (perf_counter() - start) * 1000


def query_during_writes(path, queries, ready, finished):
    samples = []
    try:
        with DocumentCollection(path) as db:
            for query in queries:
                query_once(db, query)
            ready.set()
            while not finished.is_set():
                samples.append(query_once(db, queries[len(samples) % len(queries)]))
                finished.wait(0.01)
    finally:
        ready.set()
    return samples


def mutate_collection(db, path, documents, rounds):
    sizes = []
    events = []
    update_ms = []
    delete_ms = []
    previous = path.stat().st_size
    peak = previous

    def record(sample):
        nonlocal previous, peak
        size = path.stat().st_size
        peak = max(peak, size)
        if size < previous:
            events.append({"write_ms": sample, "previous_bytes": previous, "after_bytes": size})
        previous = size

    for revision in range(1, rounds + 1):
        for id, text in documents:
            content = f"{text}\nRevision {revision}."
            tag = id % 11
            start = perf_counter()
            db.upsert(id, content, tag=tag)
            sample = (perf_counter() - start) * 1000
            update_ms.append(sample)
            record(sample)
        sizes.append(previous)
    for id, _ in documents:
        if id % 4 == 0:
            start = perf_counter()
            db.delete(id)
            sample = (perf_counter() - start) * 1000
            delete_ms.append(sample)
            record(sample)
    return {
        "peak_bytes": peak, "after_update_rounds_bytes": sizes, "final_bytes": previous,
        "compactions": events, "updates": percentiles(update_ms), "deletes": percentiles(delete_ms),
    }


def compare(path, documents, queries, rounds, automatic):
    ready, finished = Event(), Event()
    with DocumentCollection(path) as writer, ThreadPoolExecutor(max_workers=1) as thread:
        if not automatic:
            writer.set_auto_compaction(0)
        sampler = thread.submit(query_during_writes, path, queries, ready, finished)
        try:
            if not ready.wait(120):
                raise RuntimeError("Concurrent query worker did not start")
            if sampler.done():
                sampler.result()
            metrics = mutate_collection(writer, path, documents, rounds)
        finally:
            finished.set()
        metrics["concurrent_queries"] = percentiles(sampler.result())
    with DocumentCollection(path) as reader:
        for query in queries:
            query_once(reader, query)
        metrics["warm_queries"] = percentiles([query_once(reader, query) for _ in range(6) for query in queries])
    return metrics


def benchmark(args, directory):
    corpus = args.dataset / "corpus.jsonl"
    documents = [(int(row["_id"]), f'{row["title"]}\n{row["text"]}') for row in read_jsonl(corpus)]
    query_rows = read_jsonl(args.dataset / "queries.jsonl")[:20]
    queries = [{"text": row["text"], "tag": None if i % 2 == 0 else i % 11}
               for i, row in enumerate(query_rows)]
    base = directory / "base.vdbcol"
    with DocumentCollection.create(base, chunk_tokens=128) as db:
        for id, text in documents:
            db.upsert(id, text, tag=id % 11)
    trials = []
    for trial in range(args.trials):
        paths = [directory / f"{trial}-{label}.vdbcol" for label in ("manual", "automatic")]
        measurements = {}
        for i in ((0, 1) if trial % 2 == 0 else (1, 0)):
            shutil.copyfile(base, paths[i])
            measurements["automatic" if i else "manual_only"] = compare(
                paths[i], documents, queries, args.update_rounds, automatic=bool(i),
            )
        if not measurements["automatic"]["compactions"]:
            raise RuntimeError("The automatic policy did not trigger on this workload")
        measurements["matching_hits"] = verify_sdk_results(paths, queries)
        trials.append(measurements)
    return {
        "host": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()},
        "corpus": {
            "name": "BEIR SciFact", "corpus_sha256": hashlib.sha256(corpus.read_bytes()).hexdigest(),
            "documents": len(documents), "updates_per_trial": args.update_rounds * len(documents),
            "deletes_per_trial": sum(id % 4 == 0 for id, _ in documents), "chunk_tokens": 128,
        },
        "policy": {"min_obsolete_bytes": 8 * 1024 * 1024, "min_obsolete_share": 0.5},
        "base_bytes": base.stat().st_size,
        "query_schedule": "Separate reader waits 10 ms after each query while writes run",
        "parity": {"queries_per_trial": len(queries), "sdks": ["Python", "Node.js"]},
        "trials": trials,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="folder with the SciFact corpus and queries JSONL")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--update-rounds", type=int, default=4)
    parser.add_argument("--trials", type=int, default=2)
    args = parser.parse_args()
    if args.update_rounds < 1 or args.trials < 1:
        parser.error("update rounds and trials must be positive")
    with TemporaryDirectory(prefix="vdb-auto-compaction-", dir=args.output.resolve().parent) as scratch:
        result = benchmark(args, Path(scratch))
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
