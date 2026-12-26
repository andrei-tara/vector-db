"""Generate disjoint DEEP calibration/evaluation sets and verify original fixture identities."""
import hashlib
from pathlib import Path
import struct
import numpy as np

D = Path("data")
ROWS = 2048
SEED = 20261226


def verify(name, expected):
    with (D / name).open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError(name)
    print("verified", name, expected, flush=True)


def exact(base, queries):
    base = np.asarray(base, dtype=np.float64)
    norms = np.einsum("ij,ij->i", base, base)
    out = []
    for i in range(0, len(queries), 128):
        q = queries[i:i+128].astype(np.float64)
        scores = q @ base.T
        scores *= -2
        scores += norms
        best = np.argpartition(scores, 10, axis=1)[:, :11].copy()
        distances = np.take_along_axis(scores, best, axis=1)
        ranks = distances.argsort(axis=1)
        out.append(np.take_along_axis(best, ranks[:, :10], axis=1))
        print(i + len(q), flush=True)
    return np.vstack(out)


def main():
    verify("base.first-10m.fbin", "4c0321f45905a25a5a95329e3a7c606315cbe00bbfbe0bcda06cd9fc2e9c0d93")
    verify("query.public.10K.fbin", "8438fc763f14e0f9741fda15b3e11215aef089ce17d1ad47d53b52a7c9fda5bb")
    verify("deep-10M.gt", "1143a372b9fb64170aa032e084d1659d9c090c57601f0aefdb3e2c2f79f51369")
    x = np.memmap(D / "base.first-10m.fbin", dtype="<f4", mode="r", offset=8, shape=(10_000_000, 96))
    order = np.random.default_rng(SEED).permutation(10_000)
    ids = np.concatenate((order[:2*ROWS:2], order[2*ROWS:3*ROWS]))
    q = np.fromfile(D / "query.public.10K.fbin", "<f4", offset=8).reshape(-1, 96)[ids]
    truth = D / "deep-10M.gt"
    with truth.open("rb") as f:
        n, k = struct.unpack("<II", f.read(8))
    neighbors = np.fromfile(truth, "<i4", count=n*k, offset=8).reshape(n,k)[ids]
    distances = np.fromfile(truth, "<f4", offset=8+n*k*4).reshape(n,k)[ids]
    if not (neighbors.min() >= 0 and neighbors.max() < len(x)):
        raise ValueError("Invalid neighbor ID")
    for i in range(0, len(q), 64):
        s = slice(i, i+64)
        delta = x[neighbors[s]].astype(np.float64) - q[s, None, :]
        sq = np.einsum("ijk,ijk->ij", delta, delta)
        np.testing.assert_allclose(sq, distances[s], rtol=1e-4, atol=1e-5)
        order = sq.argsort(axis=1)
        neighbors[s] = np.take_along_axis(neighbors[s], order, axis=1)
    for size in (10, 1):
        top = neighbors[:, :10] if size == 10 else exact(x[:1_000_000], q)
        delta = x[top].astype(np.float64) - q[:, None, :]
        cutoff = np.einsum("ijk,ijk->ij", delta, delta).max(axis=1)
        np.savez(D / f"{size}m-final.npz", ids=ids, q=q, truth=(top+1).astype("<i8"), cutoff=cutoff)
        print(size, "M", hashlib.sha256((top+1).astype("<i8").tobytes()).hexdigest(), flush=True)


if __name__ == "__main__":
    main()
