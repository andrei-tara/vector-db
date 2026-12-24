"""Build a disjoint DEEP evaluation fixture and compute exact top tens in float64."""
from hashlib import sha256
from pathlib import Path
import sys

import numpy as np


def prepare(root, public):
    rows, dims = 2048, 96
    if tuple(np.fromfile(public, "<u4", count=2)) != (10000, dims):
        raise ValueError("Expected DEEP query.public.10K.fbin")
    pool = np.fromfile(public, "<f4", offset=8).reshape(10000, dims)
    seen = {q.tobytes() for q in np.fromfile(root / "varied.bin", "<f4").reshape(rows, dims)}
    selected = []
    for idx in np.random.default_rng(717).permutation(len(pool)):
        key = pool[idx].tobytes()
        if key not in seen:
            seen.add(key)
            selected.append(idx)
            if len(selected) == rows:
                break
    queries = pool[selected]
    base = np.fromfile(root / "base", "<f4").reshape(50000, dims).astype("d")
    if len(queries) != rows or not np.isfinite(queries).all() or not np.isfinite(base).all():
        raise ValueError("Invalid DEEP inputs")
    norm = (base * base).sum(1)
    truth = []
    for block in np.split(queries, rows // 32):
        scores = norm - 2 * (block.astype("d") @ base.T)
        # Stable order resolves equal distances by one-based row ID.
        truth.append(np.argsort(scores, axis=1, kind="stable")[:, :10] + 1)
    for name, values in [("heldout.bin", queries),
                         ("heldout-exact.bin", np.vstack(truth).astype("<u4"))]:
        values.tofile(root / name)
        print(name, sha256(values.tobytes()).hexdigest())


if __name__ == "__main__":
    prepare(Path("data"), Path(sys.argv[1]))
