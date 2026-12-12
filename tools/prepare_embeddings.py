# /// script
# requires-python = ">=3.11"
# dependencies = ["h5py==3.16.0", "numpy==2.4.6"]
# ///
"""Prepare a seeded, disjoint subset of public ANN-Benchmarks embeddings.

From the repository root:
    uv run --script tools/prepare_embeddings.py --download

The default source is Stanford's pretrained Twitter GloVe vectors. Use
--dataset nytimes256 for the 256-dimensional NYTimes corpus or --dataset
sift128 for 128-dimensional SIFT descriptors. The ANN-Benchmarks datasets
provide separate train/test arrays. Corpus rows come from train, and query
splits come from disjoint samples of test.
NYTimes sampling skips zero rows and overlapping query vectors. Selected
nonfinite vectors are rejected.

Use --prior-manifest PATH to retain its corpus and calibration rows in order
and sample fresh evaluation rows. The source checksum and split provenance
must match. Earlier evaluation and calibration row IDs remain excluded, also
when fresh manifests are chained. Use a distinct --output to retain old data.

Output: <8sIIII header followed by corpus, calibration and evaluation float32
rows in little-endian order. Tags are not included. Recompute ground truth for
the sampled corpus; the source's nearest-neighbor arrays do not apply to it.
"""

from __future__ import annotations

# region Imports And Format

import argparse
import hashlib
import json
import os
import platform
import shutil
import struct
import sys
from pathlib import Path
from urllib.request import Request, urlopen

try:
    import h5py
    import numpy as np
    from numpy.typing import NDArray
except ImportError as error:
    raise SystemExit(
        "NumPy and h5py are required. Run with: "
        "uv run --script tools/prepare_embeddings.py --download"
    ) from error

PROJECT_DIR = Path(__file__).resolve().parents[1]
DATASETS = {
    "glove25": ("glove-25-angular.hdf5", "https://github.com/stanfordnlp/GloVe"),
    "nytimes256": ("nytimes-256-angular.hdf5", "https://archive.ics.uci.edu/dataset/164/bag+of+words"),
    "sift128": ("sift-128-euclidean.hdf5", "https://corpus-texmex.irisa.fr/"),
}
MAGIC       = b"VDBEMB1\x00"
HEADER      = struct.Struct("<8sIIII")
CHUNK_ROWS  = 32_768
UINT32_MAX  = (1 << 32) - 1

FloatRows  = NDArray[np.float32]
RowIndices = NDArray[np.int64]

# endregion Imports And Format


# region Preparation

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_source(path: Path, source_url: str) -> None:
    """Fetch the public source without exposing a partial download as input."""
    path.parent.mkdir(
        parents  = True,
        exist_ok = True,
    )
    temporary = path.with_name(path.name + ".part")
    request = Request(
        source_url,
        headers = {"User-Agent": "Mozilla/5.0 vector-db-embedding-preparation"},
    )
    try:
        with urlopen(request, timeout=60) as response, temporary.open("wb") as destination:
            shutil.copyfileobj(
                response,
                destination,
                length = 1 << 20,
            )
            expected = response.headers.get("Content-Length")
        if expected is not None and temporary.stat().st_size != int(expected):
            raise ValueError("Source download was incomplete")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def sample_indices(
    pool      : int | RowIndices,
    count     : int,
    generator : np.random.Generator,
) -> RowIndices:
    total = pool if isinstance(pool, int) else len(pool)
    if count > total:
        raise ValueError(f"Requested {count} rows from a split containing {total}")
    return np.asarray(
        generator.choice(
            pool,
            size    = count,
            replace = False,
        ),
        dtype = np.int64,
    )


def nonzero_indices(source: h5py.Dataset) -> RowIndices:
    chunks = []
    for start in range(0, len(source), CHUNK_ROWS):
        values = source[start:start + CHUNK_ROWS]
        chunks.append(start + np.flatnonzero(np.any(values != 0, axis=1)))
    return np.concatenate(chunks).astype(np.int64, copy=False)


def prior_indices(
    manifest : dict,
    split    : str,
    total    : int,
) -> RowIndices:
    """Validate recorded row identities before using them with this source."""
    count  = manifest[f"{split}_count"]
    values = manifest[f"{split}_source_indices"]
    if type(count) is not int or not 0 < count <= UINT32_MAX:
        raise ValueError(f"Prior {split} count must be a positive uint32")
    if not isinstance(values, list) or len(values) != count:
        raise ValueError(f"Prior {split} row count does not match its indices")
    if any(type(value) is not int or not 0 <= value < total for value in values):
        raise ValueError(f"Prior {split} indices must be integers in the source split")
    if len(set(values)) != len(values):
        raise ValueError(f"Prior {split} indices contain duplicates")
    return np.asarray(values, dtype=np.int64)


def reuse_prior_split(
    manifest         : dict,
    input_sha256     : str,
    source_shapes    : dict,
    metric           : str,
    query_pool       : int | RowIndices,
) -> tuple[RowIndices, RowIndices, RowIndices, list[int]]:
    """Retain the fitted data and draw a holdout from unused test identities."""
    expected = {
        "input_sha256"        : input_sha256,
        "source_shapes"       : source_shapes,
        "source_distance"     : metric,
        "dimensions"          : source_shapes["train"][1],
        "l2_normalized"       : metric == "angular",
        "corpus_source_split" : "train",
        "query_source_split"  : "test",
        "header_format"       : "<8sIIII",
        "vector_dtype"        : "<f4",
    }
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise ValueError(f"Prior manifest does not match source/format: {key}")
    prior_output_sha256 = manifest.get("output_sha256")
    if not isinstance(prior_output_sha256, str) or len(prior_output_sha256) != 64 or any(
        char not in "0123456789abcdef" for char in prior_output_sha256
    ):
        raise ValueError("Prior manifest must record a valid output SHA256")
    corpus_indices = prior_indices(manifest, "corpus", source_shapes["train"][0])
    calibration_indices = prior_indices(manifest, "calibration", source_shapes["test"][0])
    prior_evaluation_indices = prior_indices(manifest, "evaluation", source_shapes["test"][0])
    if set(calibration_indices).intersection(prior_evaluation_indices):
        raise ValueError("Prior calibration and evaluation source indices overlap")
    historical = manifest.get("evaluation_excluded_source_indices", [])
    if not isinstance(historical, list) or any(
        type(value) is not int or not 0 <= value < source_shapes["test"][0]
        for value in historical
    ):
        raise ValueError("Prior evaluation exclusion history contains invalid test indices")
    if set(historical).intersection(prior_evaluation_indices):
        raise ValueError("Prior evaluation rows overlap its recorded exclusion history")
    excluded = sorted(set(historical).union(
        calibration_indices.tolist(),
        prior_evaluation_indices.tolist(),
    ))
    eligible = np.setdiff1d(
        np.arange(query_pool, dtype=np.int64) if isinstance(query_pool, int) else query_pool,
        np.asarray(excluded, dtype=np.int64),
        assume_unique=True,
    )
    return corpus_indices, calibration_indices, eligible, excluded


def read_rows(
    source    : h5py.Dataset,
    indices   : RowIndices,
    normalize : bool,
) -> FloatRows:
    """Read sequential chunks while preserving the randomized sample order."""
    rows = np.empty(
        (len(indices), source.shape[1]),
        dtype = "<f4",
    )
    for start in range(0, source.shape[0], CHUNK_ROWS):
        end       = min(start + CHUNK_ROWS, source.shape[0])
        positions = np.flatnonzero((indices >= start) & (indices < end))
        if not len(positions):
            continue
        chunk = np.asarray(
            source[start:end],
            dtype = np.float64,
        )
        selected = chunk[indices[positions] - start]
        with np.errstate(over="ignore", invalid="ignore"):
            norms = np.sqrt(np.einsum("ij,ij->i", selected, selected))
        valid = np.isfinite(selected).all(axis=1) & np.isfinite(norms) & (norms > 0)
        if not valid.all():
            bad_indices = indices[positions[~valid]].tolist()
            raise ValueError(f"{source.name} contains selected zero/nonfinite rows: {bad_indices}")
        if normalize:
            selected /= norms[:, None]
        with np.errstate(over="ignore", invalid="ignore"):
            converted = np.asarray(
                selected,
                dtype = "<f4",
            )
        if not np.isfinite(converted).all() or not np.any(converted != 0, axis=1).all():
            raise ValueError(f"{source.name} cannot be represented as nonzero finite float32")
        rows[positions] = converted
    return rows


def require_disjoint_vectors(
    corpus      : FloatRows,
    calibration : FloatRows,
    evaluation  : FloatRows,
) -> None:
    corpus_keys = {row.tobytes() for row in corpus}
    query_keys  = [row.tobytes() for row in calibration]
    query_keys.extend(row.tobytes() for row in evaluation)
    if len(set(query_keys)) != len(query_keys):
        raise ValueError("Selected queries contain duplicate vectors; choose another seed")
    if corpus_keys.intersection(query_keys):
        raise ValueError("Selected corpus and query vectors overlap; choose another seed")


def sample_query_rows(
    source: h5py.Dataset, pool: int | RowIndices, count: int, rng: np.random.Generator,
    normalize: bool, seen: set[bytes] | None,
) -> tuple[RowIndices, FloatRows]:
    if seen is None:
        indices = sample_indices(pool, count, rng)
        return indices, read_rows(source, indices, normalize)

    # NYTimes contains equal float32 vectors across and within source splits.
    # Walk a deterministic shuffled pool until both query splits can be unique.
    total = pool if isinstance(pool, int) else len(pool)
    indices = sample_indices(pool, total, rng)
    candidates = read_rows(source, indices, normalize)
    selected = []
    for position, vector in enumerate(candidates):
        key = vector.tobytes()
        if key not in seen:
            selected.append(position)
            seen.add(key)
            if len(selected) == count:
                return indices[selected], candidates[selected]
    raise ValueError("Too few distinct eligible query vectors")


def write_binary(
    path        : Path,
    corpus      : FloatRows,
    calibration : FloatRows,
    evaluation  : FloatRows,
) -> None:
    path.parent.mkdir(
        parents  = True,
        exist_ok = True,
    )
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("wb") as destination:
            destination.write(
                HEADER.pack(
                    MAGIC,
                    corpus.shape[1],
                    len(corpus),
                    len(calibration),
                    len(evaluation),
                )
            )
            for rows in (corpus, calibration, evaluation):
                destination.write(rows.tobytes(order="C"))
            destination.flush()
            os.fsync(destination.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

# endregion Preparation


# region Command Line

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=DATASETS, default="glove25")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--download",
        action = "store_true",
    )
    parser.add_argument(
        "--corpus-count",
        type    = int,
        help    = "Corpus rows (default: 25000, or the prior manifest's count)",
    )
    parser.add_argument(
        "--calibration-count",
        type    = int,
        help    = "Calibration rows (default: 512, or the prior manifest's count)",
    )
    parser.add_argument(
        "--evaluation-count",
        type    = int,
        default = 512,
    )
    parser.add_argument(
        "--seed",
        type    = int,
        default = 20_261_211,
    )
    parser.add_argument("--expected-input-sha256")
    parser.add_argument(
        "--prior-manifest",
        type = Path,
        help = "Preserve corpus/calibration rows and exclude all prior query IDs from evaluation",
    )
    args = parser.parse_args()
    source_name, upstream = DATASETS[args.dataset]
    source_url = f"https://ann-benchmarks.com/{source_name}"
    directory = PROJECT_DIR / "build" / "datasets"
    args.input = args.input or directory / source_name
    prior_manifest = None
    if args.prior_manifest:
        prior_manifest = json.loads(args.prior_manifest.read_text(encoding="utf-8"))
        if not isinstance(prior_manifest, dict):
            parser.error("Prior manifest must be a JSON object")
    for split, default in (("corpus", 25_000), ("calibration", 512)):
        requested = getattr(args, f"{split}_count")
        count = prior_manifest[f"{split}_count"] if prior_manifest is not None else default
        if requested is not None and prior_manifest is not None and requested != count:
            parser.error(f"--{split}-count must match the prior manifest")
        setattr(args, f"{split}_count", requested if requested is not None else count)
    for count in (args.corpus_count, args.calibration_count, args.evaluation_count):
        if type(count) is not int or not 0 < count <= UINT32_MAX:
            parser.error("Row counts must be positive uint32 values")
    default_rows = 25_000 if args.dataset == "glove25" else args.corpus_count
    args.output = args.output or directory / f"{args.dataset}-{default_rows}.vdbemb"
    if args.seed < 0:
        parser.error("Seed must be nonnegative")
    if args.input.resolve() == args.output.resolve():
        parser.error("Input and output must be different files")
    manifest_path = args.output.with_suffix(".manifest.json")
    if args.prior_manifest and args.prior_manifest.resolve() in {
        args.output.resolve(), manifest_path.resolve(),
    }:
        parser.error("Output must preserve the prior manifest; choose a different --output")
    if not args.input.exists():
        if not args.download:
            parser.error("Input does not exist; use --download to fetch the public source")
        download_source(args.input, source_url)

    input_sha256 = sha256_file(args.input)
    if args.expected_input_sha256 and input_sha256 != args.expected_input_sha256.lower():
        parser.error("Input SHA256 does not match --expected-input-sha256")

    streams    = np.random.SeedSequence(args.seed).spawn(2)
    corpus_rng = np.random.Generator(np.random.PCG64(streams[0]))
    query_rng  = np.random.Generator(np.random.PCG64(streams[1]))
    with h5py.File(args.input, "r") as source:
        train = source["train"]
        test  = source["test"]
        if train.ndim != 2 or test.ndim != 2 or train.shape[1] != test.shape[1]:
            raise ValueError("Expected matching two-dimensional train and test arrays")
        dimensions = int(train.shape[1])
        if not 0 < dimensions <= UINT32_MAX:
            raise ValueError("Dimensions must fit a positive uint32")
        metric = source.attrs.get("distance", "")
        metric = metric.decode("utf-8") if isinstance(metric, bytes) else str(metric)
        if metric not in {"angular", "euclidean"}:
            raise ValueError(f"Unsupported source distance: {metric!r}")
        source_shapes = {
            "train" : list(train.shape),
            "test"  : list(test.shape),
        }
        corpus_pool = nonzero_indices(train) if args.dataset == "nytimes256" else len(train)
        query_pool = nonzero_indices(test) if args.dataset == "nytimes256" else len(test)
        nonzero_query_count = query_pool if isinstance(query_pool, int) else len(query_pool)
        excluded_indices = None
        if prior_manifest is None:
            corpus_indices = sample_indices(
                corpus_pool,
                args.corpus_count,
                corpus_rng,
            )
        else:
            corpus_indices, calibration_indices, query_pool, excluded_indices = reuse_prior_split(
                prior_manifest,
                input_sha256,
                source_shapes,
                metric,
                query_pool,
            )
        corpus = read_rows(
            train,
            corpus_indices,
            normalize = metric == "angular",
        )
        seen = {row.tobytes() for row in corpus} if args.dataset == "nytimes256" else None
        if prior_manifest is None:
            query_indices, queries = sample_query_rows(
                test, query_pool, args.calibration_count + args.evaluation_count,
                query_rng, metric == "angular", seen,
            )
            calibration_indices = query_indices[:args.calibration_count]
            evaluation_indices = query_indices[args.calibration_count:]
            calibration = queries[:args.calibration_count]
            evaluation = queries[args.calibration_count:]
        else:
            calibration = read_rows(test, calibration_indices, normalize=metric == "angular")
            if seen is not None:
                seen.update(row.tobytes() for row in calibration)
            evaluation_indices, evaluation = sample_query_rows(
                test, query_pool, args.evaluation_count, query_rng, metric == "angular", seen,
            )
    require_disjoint_vectors(
        corpus,
        calibration,
        evaluation,
    )
    write_binary(
        args.output,
        corpus,
        calibration,
        evaluation,
    )
    output_sha256 = sha256_file(args.output)
    sampling_provenance = {
        "ann_benchmarks_generation"  : "https://github.com/erikbern/ann-benchmarks/blob/main/ann_benchmarks/datasets.py",
        "corpus_source_indices"      : corpus_indices.tolist(),
        "calibration_source_indices" : calibration_indices.tolist(),
        "evaluation_source_indices"  : evaluation_indices.tolist(),
        "source_ground_truth_used"   : False,
    }
    if args.dataset == "nytimes256":
        sampling_provenance["excluded_zero_rows"] = {
            "train": source_shapes["train"][0] - len(corpus_pool),
            "test": source_shapes["test"][0] - nonzero_query_count,
        }
        sampling_provenance["query_sampling"] = "Seeded order skipping duplicate normalized vectors"
    manifest = {
        "source_url"             : source_url,
        "upstream_vectors"       : upstream,
        "input_sha256"           : input_sha256,
        "output_sha256"          : output_sha256,
        "script_sha256"          : sha256_file(Path(__file__)),
        "source_shapes"          : source_shapes,
        "source_distance"        : metric,
        "l2_normalized"          : metric == "angular",
        "dimensions"             : dimensions,
        "corpus_count"           : len(corpus),
        "calibration_count"      : len(calibration),
        "evaluation_count"       : len(evaluation),
        "seed"                   : args.seed,
        "sampler"                : "PCG64 with separate SeedSequence child streams for corpus and queries",
        "corpus_source_split"    : "train",
        "query_source_split"     : "test",
        "cross_split_duplicates" : 0,
        "numpy_version"          : np.__version__,
        "h5py_version"           : h5py.__version__,
        "python_version"         : platform.python_version(),
        "header_format"          : "<8sIIII",
        "vector_dtype"           : "<f4",
        "tags_included"          : False,
        **sampling_provenance,
    }
    if args.prior_manifest:
        manifest.update({
            "prior_manifest_sha256"             : sha256_file(args.prior_manifest),
            "prior_output_sha256"               : prior_manifest["output_sha256"],
            "evaluation_excluded_source_indices" : excluded_indices,
            "sampler" : "Prior corpus/calibration order retained; PCG64 query child stream samples remaining test rows",
        })
    manifest_path.write_text(
        json.dumps(
            manifest,
            indent    = 2,
            sort_keys = True,
        ) + "\n",
        encoding = "utf-8",
    )
    summary = {
        "output"            : str(args.output),
        "manifest"          : str(manifest_path),
        "input_sha256"      : input_sha256,
        "output_sha256"     : output_sha256,
        "dimensions"        : dimensions,
        "corpus_count"      : len(corpus),
        "calibration_count" : len(calibration),
        "evaluation_count"  : len(evaluation),
    }
    print(json.dumps(
        summary,
        indent = 2,
    ))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError) as error:
        print(f"prepare_embeddings: {error}", file=sys.stderr)
        raise SystemExit(1) from error

# endregion Command Line
