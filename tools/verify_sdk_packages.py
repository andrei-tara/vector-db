"""Install local SDK archives and exercise Blink-8M across both wrappers."""

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory


NODE_TEST = """
const assert = require('node:assert/strict');
const { DocumentCollection, VectorDB } = require(process.argv[2]);
const path = process.argv[3];
const vectors = VectorDB.open(path + '.vdb');
try {
    assert.equal(vectors.info.records, 1);
    assert.equal(vectors.search([1, 2])[0].id, 1n);
    vectors.add(2n, [3, 4]);
} finally {
    vectors.close();
}
const id = (1n << 64n) - 1n;
const updated = 'Restore the snapshot to a staging database first.';
const query = 'Restore the database from a scheduled backup.';
const db = DocumentCollection.open(path);
try {
    const [hit] = db.search(query, { k: 1, tag: 7 });
    assert.equal(hit.id, id);
    assert.equal(hit.squaredDistance, 0);
    db.upsert(id, updated, { tag: 7 });
    db.delete(102);
    const stats = db.compact();
    assert.ok(stats.beforeBytes > stats.afterBytes);
} finally {
    db.close();
}
const reopened = DocumentCollection.open(path);
try {
    const [hit] = reopened.search(updated, { k: 1, tag: 7 });
    assert.equal(hit.id, id);
    assert.equal(hit.squaredDistance, 0);
    assert.deepEqual(reopened.search('password recovery', { tag: 8 }), []);
} finally {
    reopened.close();
}
console.log(`Node.js ${process.platform} ${process.arch} verified offline Blink-8M search and reopen`);
"""

PYTHON_TEST = """
from pathlib import Path
from runpy import run_path
import sys

script, installed, node_app, node, name, collection = sys.argv[1:]
run_path(script)["verify_installed"](Path(installed), Path(node_app), node, name, Path(collection))
"""


def verify(wheel, tarball, node, npm_cli, scratch):
    env = os.environ.copy()
    for name in ("VDB_LIBRARY", "VDB_NODE_ADDON", "PYTHONPATH", "NODE_PATH", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH"):
        env.pop(name, None)
        os.environ.pop(name, None)
    env["PIP_CONFIG_FILE"] = os.devnull
    python = [sys.executable]
    if sys.platform == "darwin":
        python = ["/usr/bin/arch", f"-{platform.machine()}", *python]
    python_install = scratch / "python"
    subprocess.run(
        [*python, "-m", "pip", "install", "--no-index", "--no-deps", "--no-cache-dir",
         "--disable-pip-version-check", "--target", str(python_install), str(wheel)],
        env=env, cwd=scratch, check=True,
    )
    with tarfile.open(tarball, "r:gz") as archive:
        with archive.extractfile("package/package.json") as package:
            name = json.load(package)["name"]
    node_app = scratch / "node"
    node_app.mkdir()
    (node_app / "package.json").write_text('{"private":true}\n', encoding="utf-8")
    npm = [node, str(npm_cli)] if npm_cli else [shutil.which("npm") or "npm"]
    subprocess.run(
        [*npm, "install", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
         "--package-lock=false", "--no-save", "--cache", str(scratch / "npm-cache"), str(tarball)],
        env=env, cwd=node_app, check=True,
    )
    # The child must exit before cleanup so Windows can remove the loaded DLL.
    subprocess.run(
        [*python, "-c", PYTHON_TEST, str(Path(__file__).resolve()), str(python_install),
         str(node_app), node, name, str(scratch / "help.vdbcol")],
        env=env, cwd=scratch, check=True,
    )


def verify_installed(python_install, node_app, node, name, collection):
    sys.path.insert(0, str(python_install))
    import vector_db

    if not Path(vector_db.__file__).resolve().is_relative_to(python_install.resolve()):
        raise RuntimeError("Python imported a wrapper outside the wheel installation")
    store = str(collection) + ".vdb"
    with vector_db.VectorDB.open(store, dimensions=2) as vectors:
        vectors.add(1, [1, 2])
    document_id = (1 << 64) - 1
    text = "Restore the database from a scheduled backup."
    with vector_db.DocumentCollection.open(collection) as db:
        db.upsert(document_id, text, tag=7)
        db.upsert(102, "Recover your password using the account recovery email.", tag=8)
        hit, = db.search(text, k=1, tag=7)
        assert hit.id == document_id and hit.squared_distance == 0
    script = node_app / "smoke.cjs"
    script.write_text(NODE_TEST, encoding="utf-8")
    subprocess.run([node, str(script), name, str(collection)], cwd=node_app, check=True)
    with vector_db.VectorDB.open(store) as vectors:
        assert vectors.info.records == 2
        assert vectors.search([3, 4])[0].id == 2
    with vector_db.DocumentCollection.open(collection) as reopened:
        hit, = reopened.search("Restore the snapshot to a staging database first.", k=1, tag=7)
        assert hit.id == document_id and hit.squared_distance == 0
        assert not reopened.search("password recovery", tag=8)
    print(f"Python {platform.python_version()} {sys.platform} {platform.machine()} verified offline Blink-8M search and reopen")


if __name__ == "__main__":
    from check_publication import check_paths

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("tarball", type=Path)
    parser.add_argument("--node", default=shutil.which("node") or "node")
    parser.add_argument("--npm-cli", type=Path, help="npm-cli.js for the selected Node executable")
    parser.add_argument("--scratch", type=Path, help="Writable parent directory for fresh installations")
    args = parser.parse_args()
    check_paths([args.wheel, args.tarball])
    with TemporaryDirectory(prefix="vector-db-install-", dir=args.scratch) as directory:
        verify(args.wheel.resolve(), args.tarball.resolve(), args.node,
               args.npm_cli.resolve() if args.npm_cli else None, Path(directory))
