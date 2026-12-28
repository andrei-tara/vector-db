"""Exercise pip's normal version and platform selection against staged registry wheels."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

# Runs under 3.10 as well. Keep this independent of tomllib and the build tools.
SMOKE = """
from importlib.metadata import version
from pathlib import Path
import sys
from vector_db import VectorDB

if version('vector-db-py') != sys.argv[1]:
    raise RuntimeError('Unexpected distribution version')
path = Path('install.vdb')
db = VectorDB(path)
if bool(db._native) != (sys.version_info >= (3, 11)):
    raise RuntimeError('Unexpected Python backend')
db.create(dimensions=2)
db.add_batch([1, 2], [[1, 0], [0, 1]])
db.close_writer()
with VectorDB.open(path) as reopened:
    if reopened.search([0, 1], k=1)[0].id != 2:
        raise RuntimeError('Reopen check failed')
print('pip selection and reopen passed', sys.version.split()[0],
      'native' if db._native else 'ctypes')
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path("dist"))
    args = parser.parse_args()
    with TemporaryDirectory() as scratch:
        root = Path(scratch)
        stage = root / "registry"
        stage.mkdir()
        # Stage only the eight registry wheels. GitHub also ships a combined download.
        versions = set()
        for wheel in args.directory.glob("vector_db_py-*.whl"):
            if "." in wheel.stem.rsplit("-", 1)[-1]:
                continue
            versions.add(wheel.name.split("-")[1])
            shutil.copyfile(wheel, stage / wheel.name)
        if len(versions) != 1 or len(list(stage.iterdir())) != 8:
            raise ValueError("Expected one complete registry version")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "VDB_", "PYTHON"))}
        env["PIP_CONFIG_FILE"] = os.devnull

        def run(*cmd):
            subprocess.run(cmd, check=True, cwd=root, env=env)

        run(sys.executable, "-I", "-m", "venv", "clean")
        python = root / "clean" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(python, "-I", "-m", "pip", "install", "--no-cache-dir", "--no-index",
            "--find-links", stage, "vector-db-py")
        run(python, "-I", "-m", "pip", "check")
        run(python, "-I", "-c", SMOKE, versions.pop())


if __name__ == "__main__":
    main()
