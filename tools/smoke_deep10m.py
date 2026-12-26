"""Exercise the DEEP10M harness on a deterministic, bounded CI fixture."""

import argparse
import ctypes as c
import json
import struct
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools import compare_engines, measure_deep10m as benchmark
from tools.compare_engines import np


def verify_large_offsets(root, library):
    count, dimensions = benchmark.COUNTS
    base = root / "base.first-10m.fbin"
    base.write_bytes(struct.pack("<II", 1_000_000_000, dimensions))
    if sys.platform == "win32":
        subprocess.run(["fsutil", "sparse", "setflag", str(base)], check=True)
    # Only populate the final row. The file has the real DEEP10M size but stays sparse.
    offset = 8 + (count - 1) * dimensions * 4
    assert offset > 2**31
    last = np.arange(dimensions, dtype="<f4")
    with base.open("r+b") as output:
        output.seek(offset)
        output.write(last.tobytes())
    mapped = benchmark.base_vectors(root)
    try:
        assert mapped.shape == (10_000_000, 96)
        np.testing.assert_array_equal(mapped[-1], last)
    finally:
        mapped._mmap.close()

    dll = c.CDLL(str(library))
    file_type = c.c_void_p if sys.platform == "win32" else c.c_int
    dll.vdb_file_open.argtypes = [c.c_char_p, c.c_bool]
    dll.vdb_file_open.restype = file_type
    dll.vdb_file_read_at.argtypes = [file_type, c.c_void_p, c.c_size_t, c.c_int64]
    dll.vdb_file_read_at.restype = c.c_bool
    dll.vdb_file_close.argtypes = [file_type]
    dll.vdb_file_close.restype = c.c_bool
    handle = dll.vdb_file_open(bytes(base), False)
    assert handle != (c.c_void_p(-1).value if sys.platform == "win32" else -1)
    try:
        result = c.create_string_buffer(last.nbytes)
        assert dll.vdb_file_read_at(handle, result, len(result), offset)
        assert result.raw == last.tobytes()
    finally:
        if not dll.vdb_file_close(handle):
            raise OSError("Failed to close the DEEP10M fixture")
    print("DEEP10M shape and native file reads above 2 GiB passed", flush=True)


def write_fixture(root, count, dimensions):
    rng = np.random.default_rng(2134)
    corpus = rng.standard_normal((count, dimensions), dtype=np.float32)
    queries = rng.standard_normal((10_000, dimensions), dtype=np.float32)
    with (root / "base.first-10m.fbin").open("wb") as output:
        output.write(struct.pack("<II", 1_000_000_000, dimensions))
        output.write(corpus.astype("<f4", copy=False).tobytes())
    with (root / "query.public.10K.fbin").open("wb") as output:
        output.write(struct.pack("<II", len(queries), dimensions))
        output.write(queries.astype("<f4", copy=False).tobytes())
    corpus64 = corpus.astype(np.float64)
    norm = np.einsum("ij,ij->i", corpus64, corpus64)
    ids = np.empty((len(queries), benchmark.K), dtype="<i4")
    distances = np.empty(ids.shape, dtype="<f4")
    for start in range(0, len(queries), 256):
        batch = queries[start:start + 256].astype(np.float64)
        scores = norm + np.einsum("ij,ij->i", batch, batch)[:, None] - 2 * (batch @ corpus64.T)
        best = np.argpartition(scores, benchmark.K - 1, axis=1)[:, :benchmark.K]
        ids[start:start + len(batch)] = best
        distances[start:start + len(batch)] = np.take_along_axis(scores, best, axis=1)
    with (root / "deep-10M.gt").open("wb") as output:
        output.write(struct.pack("<II", len(queries), benchmark.K))
        output.write(ids.tobytes())
        output.write(distances.tobytes())


def run(root, library, action, *options):
    argv = [benchmark.__name__, str(root), action, "--library", str(library), *options]
    stdout = StringIO()
    with patch.object(sys, "argv", argv), redirect_stdout(stdout):
        benchmark.main()
    return json.loads(stdout.getvalue() or "{}")


def verify_harness(root, library, binary):
    count, dimensions = 1_000, 96
    write_fixture(root, count, dimensions)
    breadths = (16, 64, 128, 1024)
    counts = {
        "COUNTS": (count, dimensions),
        "CALIBRATION_QUERIES": 16,
        "EVALUATION_QUERIES": 32,
        "UNFILTERED_BREADTHS": breadths,
        "FILTERED_BREADTHS": breadths,
    }
    with patch.multiple(benchmark, **counts), patch.object(compare_engines, "PASSES", 1):
        run(root, library, "fixture")
        database = root / "deep-10m.vdb"
        built = subprocess.run([binary, "session", database, "10", "--ef", "64"],
                               input="", text=True, capture_output=True, check=True, timeout=120)
        assert built.stdout.strip() == f"ready\t{dimensions}\t{count}", built.stderr
        assert database.with_suffix(".vdb.hnsw").is_file()
        run(root, library, "faiss-build", "--build-threads", "1")
        run(root, library, "oracle")
        exact = run(root, library, "exact")
        assert set(exact["evaluation"]) == {"vdb", "faiss"}
        assert all(rows["0"]["recall_at_10"] == 1.0 for rows in exact["evaluation"].values())
        for topology, extra in (("independent", ()), ("shared", ("--shared-faiss-graph",))):
            comparison = run(root, library, "compare", *extra)
            assert set(comparison["evaluation"]) == {"vdb", "faiss"}
            assert comparison["shared_faiss_graph"] == (topology == "shared")
            assert all(rows["0"]["recall_at_10"] == 1.0 for rows in comparison["evaluation"].values())
            assert all(rows["1024"]["recall_at_10"] >= 0.95
                       for rows in comparison["evaluation"].values())
            path = root / f"{topology}.json"
            path.write_text(json.dumps(comparison), encoding="utf-8")
            report = run(root, library, "planner", *extra, "--comparison", str(path))
            assert tuple(map(int, report["planner"])) == benchmark.BUCKETS
            assert all(row["evaluation"]["0"]["recall_at_10"] == 1.0
                       for row in report["planner"].values())
            assert report["planner"]["1"]["calibration"]["16"]["fallback_queries"] > 0
            print(f"DEEP10M {topology} graph harness passed with all eight planner buckets", flush=True)


def main():
    if not __debug__:
        sys.exit("Run this smoke test with Python assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="vdb-windows-deep10m-") as directory:
        root = Path(directory)
        verify_large_offsets(root, args.library.resolve())
        verify_harness(root, args.library.resolve(), args.binary.resolve())


if __name__ == "__main__":
    main()
