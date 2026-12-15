"""Measure editable collection compaction with the BEIR SciFact corpus."""

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from vector_db_native import DocumentCollection


NODE_QUERY = """
const { readFileSync } = require('node:fs');
const { DocumentCollection } = require(process.argv[1]);
const { paths, queries } = JSON.parse(readFileSync(0, 'utf8'));
const output = paths.map((path) => {
  const db = new DocumentCollection(path);
  try {
    return queries.map(({ text, tag }) => db.search(text, { tag, k: 10 }).map((hit) => ({
      id: hit.id.toString(), tag: hit.tag, squared_distance: hit.squaredDistance,
      byte_start: hit.byteStart, byte_end: hit.byteEnd, passage: hit.passage
    })));
  } finally {
    db.close();
  }
});
process.stdout.write(JSON.stringify(output));
"""


def read_jsonl(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source]


def build_history(path, documents, rounds):
    with DocumentCollection.create(path, chunk_tokens=128) as db:
        db.set_auto_compaction(0)
        for revision in range(rounds + 1):
            for id, text in documents:
                content = text if revision == 0 else f"{text}\nRevision {revision}."
                db.upsert(id, content, tag=id % 11)
        deleted = [id for id, _ in documents if id % 4 == 0]
        for id in deleted:
            db.delete(id)
    return len(deleted)


def python_results(path, queries):
    with DocumentCollection(path) as db:
        return [
            [{**asdict(hit), "id": str(hit.id)} for hit in db.search(query["text"], tag=query["tag"], k=10)]
            for query in queries
        ]


def verify_sdk_results(paths, queries):
    python = [python_results(path, queries) for path in paths]
    module = Path(__file__).resolve().parents[1] / "bindings" / "node"
    node = subprocess.run(
        [os.environ.get("VDB_NODE_EXECUTABLE", "node"), "-e", NODE_QUERY, str(module)],
        input=json.dumps({"paths": [str(path) for path in paths], "queries": queries}),
        check=True, capture_output=True, encoding="utf-8", timeout=120,
    )
    node_before, node_after = json.loads(node.stdout)
    if not python[0] == python[1] == node_before == node_after:
        raise RuntimeError("Python and Node.js rankings or passages differ")
    return sum(map(len, python[0]))


def measure_open(paths, trials):
    samples = [[], []]
    for trial in range(trials):
        order = (0, 1) if trial % 2 == 0 else (1, 0)
        for index in order:
            start = perf_counter()
            db = DocumentCollection(paths[index])
            samples[index].append((perf_counter() - start) * 1000)
            db.close()
    return samples


def benchmark(args, directory):
    corpus_path = args.dataset / "corpus.jsonl"
    corpus = read_jsonl(corpus_path)
    documents = [(int(row["_id"]), f'{row["title"]}\n{row["text"]}') for row in corpus]
    query_rows = read_jsonl(args.dataset / "queries.jsonl")[:20]
    queries = [{"text": row["text"], "tag": None if i % 2 == 0 else i % 11}
               for i, row in enumerate(query_rows)]
    before, after = directory / "before.vdbcol", directory / "after.vdbcol"
    deleted = build_history(before, documents, args.update_rounds)
    shutil.copyfile(before, after)
    with DocumentCollection(after) as collection:
        start = perf_counter()
        stats = collection.compact()
        compaction_ms = (perf_counter() - start) * 1000
    if not stats.after_bytes < stats.before_bytes == before.stat().st_size:
        raise RuntimeError("The measured collection did not shrink")
    if stats.after_bytes != after.stat().st_size:
        raise RuntimeError("Compaction returned the wrong file size")
    paths = [before, after]
    compared_hits = verify_sdk_results(paths, queries)
    # Parity opens both copies before timing. Alternate their order to
    # reduce drift. Reopen includes a fresh model load and checksum replay.
    samples = measure_open(paths, args.trials)
    return {
        "host": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()},
        "corpus": {
            "name": "BEIR SciFact", "corpus_sha256": hashlib.sha256(corpus_path.read_bytes()).hexdigest(),
            "documents": len(documents), "updates": args.update_rounds * len(documents),
            "deletes": deleted, "live_documents": len(documents) - deleted, "chunk_tokens": 128,
        },
        "before_bytes": stats.before_bytes,
        "after_bytes": stats.after_bytes,
        "compaction_ms": compaction_ms,
        "reopen": {
            "cache": "warm OS file cache",
            "before_ms": samples[0], "after_ms": samples[1],
            "median_before_ms": median(samples[0]), "median_after_ms": median(samples[1]),
            "median_speedup": median(samples[0]) / median(samples[1]),
        },
        "parity": {"queries": len(queries), "matching_hits": compared_hits, "sdks": ["Python", "Node.js"]},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="folder with the SciFact corpus and queries JSONL")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--update-rounds", type=int, default=4)
    parser.add_argument("--trials", type=int, default=11)
    args = parser.parse_args()
    if args.update_rounds < 0 or args.trials < 1:
        parser.error("update rounds must be nonnegative and trials must be positive")
    with TemporaryDirectory(prefix="vdb-compaction-", dir=args.output.resolve().parent) as scratch:
        result = benchmark(args, Path(scratch))
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
