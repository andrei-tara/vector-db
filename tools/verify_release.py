"""Test the assembled archives on the runner's native architecture."""

import hashlib
import json
from email.parser import BytesParser
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tomllib
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from check_publication import check_paths
from package_sdks import PLATFORMS, ROOT, check_registry_wheels, release_versions
from verify_sdk_packages import verify


def check_licenses(directory):
    for name, source in [("LICENSE", ROOT / "LICENSE"), ("blink-8m.LICENSE", ROOT / "models/blink-8m.LICENSE")]:
        assert (directory / name).read_text(encoding="utf-8") == source.read_text(encoding="utf-8"), name


def check_package_docs(wrapper, metadata):
    node = ROOT / "bindings/node"
    python = ROOT / "bindings/python"
    manifest = json.loads((wrapper / "package.json").read_text(encoding="utf-8"))
    source = json.loads((node / "package.json").read_text(encoding="utf-8"))
    for field in ("version", "publishConfig", "homepage", "bugs", "repository", "keywords", "types", "license"):
        assert manifest[field] == source[field], field
    assert (wrapper / manifest["types"]).is_file()
    assert (wrapper / "README.md").read_text(encoding="utf-8") == (node / "README.md").read_text(encoding="utf-8")

    project = tomllib.loads((python / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    info = BytesParser().parsebytes((metadata / "METADATA").read_bytes())
    assert info.get_all("Requires-Python") == [project["requires-python"]], metadata
    assert info["Description-Content-Type"] == "text/markdown"
    assert info["Version"] == project["version"]
    assert set(info.get_all("Project-URL", [])) == {f"{k}, {v}" for k, v in project["urls"].items()}
    assert info.get_payload(decode=True).decode("utf-8") == (python / project["readme"]).read_text(encoding="utf-8")
    return info


def expected_assets(version, python_version):
    """Derive the complete release inventory independently of the files present."""
    sdk, cli = set(), set()
    for target, (tag, *_) in PLATFORMS.items():
        ext = 'zip' if target == 'windows-x64' else 'tar.gz'
        cli.add(f"vector-db-v{version}-{target.removesuffix('-gnu')}-blink-8m.{ext}")
        sdk.add(f"andrei-tara-vector-db-{target}-{version}.tgz")
        sdk.update(f"vector_db_py-{python_version}-{abi}-{tag}.whl" for abi in ("py3-none", "cp311-abi3"))
    tags = ".".join(sorted(info[0] for info in PLATFORMS.values()))
    return {"SHA256SUMS": cli, "SDK-SHA256SUMS": sdk,
            "JAVA-SDK-SHA256SUMS": {f"vector-db-{version}-standalone.jar"},
            "UNIVERSAL-SDK-SHA256SUMS": {f"vector_db_py-{python_version}-py3-none-{tags}.whl",
                                         f"andrei-tara-vector-db-{version}.tgz"}}


def verify_manifests(dist, version, python_version):
    expected = expected_assets(version, python_version)
    inventory = set(expected).union(*expected.values())
    actual = {p.name for p in dist.iterdir()}
    if inventory != actual:
        raise ValueError(f"Missing files {sorted(inventory - actual)}, unexpected {sorted(actual - inventory)}")
    for manifest, required in expected.items():
        seen = set()
        for line in (dist / manifest).read_text(encoding="utf-8").splitlines():
            checksum, name = line.split()
            if name not in required or name in seen:
                raise ValueError(f"{manifest} has duplicate or unexpected entry {name}")
            seen.add(name)
            with (dist / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                    raise ValueError(f"Checksum mismatch for {name}")
        if required != seen:
            raise ValueError(f"{manifest} missing entries {sorted(required - seen)}")


def main():
    dist = ROOT / "dist"
    # Check even the final manifests-only pass, before logging any file names.
    check_paths([dist])
    version, python_version = release_versions()
    verify_manifests(dist, version, python_version)
    check_registry_wheels(dist, python_version, assembled=True)
    # A passing smoke test on one machine cannot verify the other native loaders.
    with ZipFile(next(dist.glob("*-standalone.jar"))) as jar:
        platforms = {name.split("/")[-2] for name in jar.namelist()
                     if name.startswith("com/sun/jna/") and "jnidispatch." in name}
        if platforms != {"linux-aarch64", "linux-x86-64", "darwin-aarch64",
                         "darwin-x86-64", "win32-x86-64"}:
            raise ValueError("Unexpected set of JNA platforms in standalone JAR")
    if sys.argv[1:] == ["--manifests-only"]:
        return
    if not __debug__:
        raise RuntimeError("Enable Python assertions for package smoke checks")
    target = {"darwin": "macos-universal", "win32": "windows-x64",
              "linux": "linux-arm64-gnu" if platform.machine() == "aarch64" else "linux-x64-gnu"}[sys.platform]
    tag, _, _, library = PLATFORMS[target]
    node = shutil.which("node")
    tarball, = dist.glob(f"andrei-tara-vector-db-{target}-*.tgz")
    universal, = dist.glob("andrei-tara-vector-db-[0-9]*.tgz")
    portable, = dist.glob("*-py3-none-*universal2.*win_amd64.whl")
    native, = dist.glob(f"*-cp311-abi3-{tag}.whl")
    fallback, = dist.glob(f"*-py3-none-{tag}.whl")
    native_only = sys.argv[1:] == ["--native-only"]
    packages = [(native, tarball)]
    if not native_only:
        packages.extend([(fallback, tarball), (portable, universal)])
    for package, npm in packages:
        with TemporaryDirectory() as scratch:
            tmp = Path(scratch)
            verify(package, npm, node, None, tmp)
            wrapper = tmp / "node/node_modules/@andrei-tara" / ("vector-db" if npm == universal else f"vector-db-{target}")
            check_licenses(wrapper)
            assert json.loads((wrapper / "package.json").read_text())["license"] == "Apache-2.0"
            metadata, = (tmp / "python").glob("*.dist-info")
            check_licenses(metadata / "licenses")
            info = check_package_docs(wrapper, metadata)
            assert info["Name"] == "vector-db-py"
            assert package.name.startswith(f"vector_db_py-{info['Version']}-")
            assert (tmp / "python/vector_db/__init__.py").is_file()
            assert info["License-Expression"] == "Apache-2.0"
            env = dict(os.environ, VDB_NODE_PACKAGE=str(wrapper))
            subprocess.run([node, "tests/node_vector_search.cjs", tmp / "node.vdb"], env=env, check=True)
            if npm == universal:
                # Resolve the public package name from the clean install.
                script = tmp / "node" / "full-api.cjs"
                shutil.copyfile(ROOT / "examples/full/full-api.cjs", script)
                subprocess.run([node, script], cwd=script.parent, check=True)
            if package == native:
                env.update(PYTHONPATH=str(tmp / "python"), VDB_EXPECT_EXTENSION="1",
                           VDB_LIBRARY=str(tmp / "python/vector_db" / Path(library).name))
                subprocess.run([sys.executable, ROOT / "examples/full/full_api.py"],
                               cwd=tmp, env=dict(os.environ, PYTHONPATH=str(tmp / "python")), check=True)
                subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests",
                                "-p", "test_native_sdk.py"], env=env, check=True)
    if native_only:
        return
    jar, = dist.glob("vector-db-[0-9]*-standalone.jar")
    with ZipFile(jar) as archive:
        assert archive.read("META-INF/LICENSE") == (ROOT / "LICENSE").read_text().encode()
        assert archive.read("META-INF/blink-8m.LICENSE") == (ROOT / "models/blink-8m.LICENSE").read_text().encode()
        assert b"Java Native Access" in archive.read("META-INF/JNA-LICENSE")
    with TemporaryDirectory() as scratch:
        subprocess.run(["javac", "-encoding", "UTF-8", "-cp", jar, "-d", scratch,
                        "bindings/java/src/smoke/java/Smoke.java"], check=True)
        subprocess.run(["java", "-ea", "-cp", scratch + os.pathsep + str(jar), "Smoke"], check=True)
        subprocess.run(["java", "-cp", jar, ROOT / "examples/full/FullApi.java"],
                       cwd=scratch, check=True)
        archive, = dist.glob(f"vector-db-v*-{target.removesuffix('-gnu')}-blink-8m.*")
        shutil.unpack_archive(archive, scratch)
        folder, = Path(scratch).glob("vector-db-v*")
        check_licenses(folder)
        cli = folder / ("vector-db.exe" if os.name == "nt" else "vector-db")
        result = subprocess.check_output([cli, "search-docs", "--builtin", "1", "128",
                                          "How does a database recover after an incomplete log write?",
                                          "examples/recovery.txt", "examples/planner.txt"], cwd=folder)
        assert b"examples/recovery.txt" in result, result


if __name__ == "__main__":
    main()
