"""Choose the Python SDK from the requested build, including pre-0.1.4 builds."""
import hashlib
from importlib import import_module
import os
from pathlib import Path


def sdk_name(directory):
    if (directory / 'vector_db' / '__init__.py').is_file():
        return 'vector_db'
    # A historical CMake build contains one SDK with a stable-ABI extension.
    candidates = [p.parent.name for p in directory.glob('vector_db_*/__init__.py')
                  if (p.parent / '_native.abi3.so').is_file() or (p.parent / '_native.pyd').is_file()]
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        raise RuntimeError(f'Ambiguous SDK build in {directory}')
    raise ValueError(f'Missing Python SDK in {directory}')


def load_sdk():
    for entry in os.environ.get('PYTHONPATH', '').split(os.pathsep):
        if entry:
            try:
                name = sdk_name(Path(entry))
            except ValueError:
                continue
            return import_module(name)
    return import_module('vector_db')


def verify_linux_engine(expected, maps=Path('/proc/self/maps')):
    """Check the library the dynamic loader chose, including CMake RUNPATHs."""
    expected = Path(expected).resolve(strict=True)
    paths = set()
    for line in maps.read_text().splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) == 6 and Path(fields[-1]).name.startswith('libvector_db.so'):
            paths.add(Path(fields[-1]))
    if len(paths) != 1:
        raise RuntimeError('Expected one mapped Vector DB engine')
    actual, = paths

    # CMake also copies the engine next to the Python extension.
    def digest(path):
        with path.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()

    fingerprint = digest(actual)
    if fingerprint != digest(expected):
        raise RuntimeError('Loaded Vector DB engine differs from the benchmark build')
    return fingerprint
