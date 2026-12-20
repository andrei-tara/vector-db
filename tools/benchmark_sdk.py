"""Choose the Python SDK from the requested build, including pre-0.1.4 builds."""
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
