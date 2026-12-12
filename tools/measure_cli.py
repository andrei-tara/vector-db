"""Measure process startup, checked file loading, and graph rebuild on GloVe."""

import argparse
import hashlib
import json
import os
import platform
import struct
import subprocess
import zlib
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

K = 10
BATCH_SIZE = 128
HNSW_EF = 64
PASSES = 5
EMBEDDING_HEADER = struct.Struct("<8sIIII")


def make_fixture(raw: bytes, path: Path) -> tuple[int, int, list[str]]:
    magic, dimensions, rows, calibration, evaluation = EMBEDDING_HEADER.unpack_from(raw)
    width = dimensions * 4
    if (magic != b"VDBEMB1\0" or not 1 <= dimensions <= 4096
            or rows < K or evaluation < BATCH_SIZE
            or len(raw) != EMBEDDING_HEADER.size + width * (rows + calibration + evaluation)):
        raise ValueError(f"Expected a complete VDBEMB1 dataset with {BATCH_SIZE} evaluation queries")

    # Write a checked fixture once. The benchmark measures read commands only.
    header = struct.pack("<8sI", b"VDBLOG\x01\0", dimensions)
    with path.open("xb") as output:
        output.write(header + struct.pack("<I", zlib.crc32(header)))
        for row in range(rows):
            offset = EMBEDDING_HEADER.size + row * width
            record = struct.pack("<QI", row + 1, 0) + raw[offset:offset + width]
            output.write(record + struct.pack("<I", zlib.crc32(record)))

    vector = struct.Struct(f"<{dimensions}f")
    queries = []
    for row in range(rows + calibration, rows + calibration + BATCH_SIZE):
        offset = EMBEDDING_HEADER.size + row * width
        queries.append(",".join(map(str, vector.unpack_from(raw, offset))))
    return dimensions, rows, queries


def measure(binary: Path, database: Path, dimensions: int, rows: int, queries: list[str]) -> dict:
    common = [str(binary.resolve())]
    search = ["search", str(database), str(K)]
    hnsw = ["--ef", str(HNSW_EF)]
    batch = "\n".join(queries) + "\n"
    commands = [
        ("info", ["info", str(database)], None),
        ("exact_single", [*search, queries[0]], None),
        ("exact_batch", [*search, "-"], batch),
        ("hnsw_single", [*search, queries[0], *hnsw], None),
        ("hnsw_batch", [*search, "-", *hnsw], batch),
    ]

    def run(arguments, text):
        start = perf_counter_ns()
        result = subprocess.run(
            [*common, *arguments], input=text, capture_output=True, text=True, check=True,
        )
        return (perf_counter_ns() - start) / 1e6, result.stdout

    warmup = {name: run(arguments, text)[1] for name, arguments, text in commands}
    if warmup["info"] != f"dimensions={dimensions}\nrecords={rows}\n":
        raise ValueError("CLI did not read the complete fixture")
    for mode in ("exact", "hnsw"):
        groups = warmup[f"{mode}_batch"].strip().split("\n\n")
        if (len(groups) != BATCH_SIZE or len(groups[0].splitlines()) != K
                or groups[0] != warmup[f"{mode}_single"].strip()):
            raise ValueError(f"{mode} batch and single-query output did not agree")

    samples = {name: [] for name, _, _ in commands}
    for turn in range(PASSES):
        for name, arguments, text in commands[turn:] + commands[:turn]:
            elapsed, _ = run(arguments, text)
            samples[name].append(round(elapsed, 6))
    return {name: {"samples_ms": values, "median_ms": median(values)}
            for name, values in samples.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("embeddings", type=Path)
    executable = "vector-db.exe" if os.name == "nt" else "vector-db"
    parser.add_argument("--binary", type=Path, default=Path("build") / executable)
    args = parser.parse_args()
    raw = args.embeddings.read_bytes()
    with TemporaryDirectory(prefix="vdb-cli-bench-") as directory:
        database = Path(directory) / "glove.vdb"
        dimensions, rows, queries = make_fixture(raw, database)
        results = measure(args.binary, database, dimensions, rows, queries)
    print(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(),
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "rows": rows,
        "dimensions": dimensions, "batch_size": BATCH_SIZE, "k": K, "hnsw_ef": HNSW_EF,
        "results": results,
    }, indent=2))


if __name__ == "__main__":
    main()
