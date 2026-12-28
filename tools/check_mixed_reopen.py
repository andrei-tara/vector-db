"""Rebuild the Faiss tail from the verified log and re-score the expanded corpus."""
import hashlib
import json
import os
import sys

import numpy as np

from mixed_scale import ARMS, CPUS, DTYPE, REFERENCE, files, inputs
from scale_readers import LIBC, check, cookie, pin, send


def expanded_truth(x, q, truth, tail):
    """Merge the original exact top ten with every inserted row, original IDs first on ties."""
    out = np.empty_like(truth)
    cutoffs = np.empty(len(q), dtype=np.float64)
    tail_ids = np.arange(len(x)+1, len(x)+len(tail)+1)
    for begin in range(0, len(q), 32):
        batch = slice(begin, begin+32)
        queries = q[batch, None, :].astype(np.float64)
        old = x[truth[batch]-1] - queries
        new = tail - queries
        distances = np.concatenate([np.einsum("ijk,ijk->ij", d, d) for d in (old, new)], axis=1)
        candidates = np.concatenate([truth[batch], np.broadcast_to(tail_ids, (len(queries), len(tail)))], axis=1)
        indices = distances.argsort(axis=1, kind="stable")[:, :10]
        out[batch] = np.take_along_axis(candidates, indices, axis=1)
        cutoffs[batch] = np.take_along_axis(distances, indices, axis=1)[:, -1]
    return out, cutoffs


def main(size, arm):
    check(arm in ARMS and size in (1, 10), "unexpected corpus")
    check(LIBC.prctl(62, 1, 0, 0, 0) == 0, "private core scheduling")
    os.environ["CORE_KEY"] = str(cookie())
    pin(CPUS[0])
    source, path = files(size, arm)
    q, initial, extra = inputs(size)
    n = size*1_000_000
    frames = np.memmap(path, mode="r", offset=16, dtype=DTYPE)
    tail = frames[n:]["v"].copy()
    check(np.array_equal(extra, tail), "unexpected tail")
    truth, cutoff = expanded_truth(frames[:n]["v"], q, initial, tail)
    is_faiss = arm == "faiss"
    reference = next(row for row in map(json.loads, (REFERENCE / f"{size}m.jsonl").read_text().splitlines())
                     if row["event"] == "calibrated" and row["arm"] == ("faiss" if is_faiss else "new"))
    if is_faiss:
        import faiss
        faiss.omp_set_num_threads(1)
        index = faiss.read_index(str(source.with_suffix(".faiss")))
        for start, end in [(0, 2047), (2047, 2048), (2048, 2049)]:
            index.add(tail[start:end])
        check(index.ntotal == n+len(tail), "wrong Faiss size")
    else:
        from vector_db import VectorDB
        db = VectorDB(path)
        check(db._native, "native SDK required")
    for target in (95, 99):
        ef = reference["settings"][str(target)]["ef"]
        if is_faiss:
            index.hnsw.efSearch = ef
            ids = index.search(q, 10)[1]+1
        else:
            with db.read_session(ef=ef, reorder_graph=True) as reader:
                check(reader.info.records == n+len(tail), "wrong database size")
                ids = np.array([[hit.id for hit in row] for row in reader.search_batch(q, k=10)], dtype="<i8")
        check(ids.shape == truth.shape and ids.min() > 0 and ids.max() <= len(frames)
              and np.all(np.diff(np.sort(ids, axis=1), axis=1) > 0), "invalid reopened IDs")
        strict = float((ids[:, :, None] == truth[:, None, :]).any(axis=2).mean())
        delta = frames["v"][ids-1].astype(np.float64)-q[:, None, :]
        actual = float((np.einsum("ijk,ijk->ij", delta, delta) <= cutoff[:, None]+1e-12).mean())
        send(size=size, arm=arm, target=target, ef=ef, strict=strict, recall=actual,
             ranked=hashlib.sha256(ids.astype("<i8").tobytes()).hexdigest(),
             truth=hashlib.sha256(truth.astype("<i8").tobytes()).hexdigest(),
             new_hits=int((ids > n).sum()), rows=len(frames))
        check(min(actual, strict) >= target/100, "post-refresh recall below target")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
