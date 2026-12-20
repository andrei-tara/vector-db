"""Make a repeatable smoke-test corpus with the baseline SDK."""
from array import array
from pathlib import Path
from random import Random
import struct
import sys

if __package__:
    from .benchmark_sdk import load_sdk
else:
    from benchmark_sdk import load_sdk


def generate(directory):
    VectorDB = load_sdk().VectorDB
    directory.mkdir()
    rng = Random(140)

    def vector():
        # Repeat eight independent coordinates to keep recall stable at low ef.
        return array('f', [rng.random() for _ in range(8)] * 12)

    db = VectorDB(directory / 'small.vdb')
    db.create(dimensions=96)
    for start in range(1, 50001, 1000):
        db.add_batch(range(start, start + 1000), (vector() for _ in range(1000)))
    db.close_writer()
    with db.read_session() as exact, (directory / 'varied.bin').open('wb') as queries, \
            (directory / 'exact.bin').open('wb') as truth:
        for _ in range(2048):
            q = vector()
            queries.write(struct.pack('<96f', *q))
            truth.write(struct.pack('<10I', *(h.id for h in exact.search(q, k=10))))
    with db.read_session(ef=34, reorder_graph=True):
        pass


if __name__ == '__main__':
    generate(Path(sys.argv[1]))
