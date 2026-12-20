"""Choose the Python SDK from the requested build, including pre-0.1.4 builds."""
from importlib import import_module
import os
from pathlib import Path


def sdk_name(directory):
    for name in ('vector_db', 'vector_db_native'):
        if (directory / name / '__init__.py').is_file():
            return name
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
