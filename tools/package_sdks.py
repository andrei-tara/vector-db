"""Build single-platform or universal Python and Node.js SDK packages."""

import argparse
import base64
import csv
from email.parser import BytesParser
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
LICENSE = ROOT / "LICENSE"
BLINK_LICENSE = ROOT / "models/blink-8m.LICENSE"
PLATFORMS = {
    # Wheel tag, npm OS, npm CPU types, native library location.
    "windows-x64": ("win_amd64", "win32", ["x64"], "bin/vector_db.dll"),
    "macos-universal": ("macosx_11_0_universal2", "darwin", ["arm64", "x64"], "lib/libvector_db.1.dylib"),
    "linux-x64-gnu": ("manylinux_2_28_x86_64", "linux", ["x64"], "lib/libvector_db.so.1"),
    "linux-arm64-gnu": ("manylinux_2_28_aarch64", "linux", ["arm64"], "lib/libvector_db.so.1"),
}


def release_versions(root=ROOT):
    """A Python packaging correction may add a post-release to the same engine version."""
    version = json.loads((root / "bindings/node/package.json").read_text(encoding="utf-8"))["version"]
    project = tomllib.loads((root / "bindings/python/pyproject.toml").read_text(encoding="utf-8"))["project"]
    python_version = project["version"]
    if not re.fullmatch(re.escape(version) + r"(?:\.post(?:0|[1-9][0-9]*))?", python_version):
        raise ValueError(f"Python version {python_version} does not match release {version}")
    return version, python_version


def wheel(output, libraries, *, prefer_extension=True):
    python = ROOT / "bindings/python"
    config = tomllib.loads((python / "pyproject.toml").read_text(encoding="utf-8"))
    project = config["project"]
    name, version = project["name"], project["version"]
    module, = config["tool"]["setuptools"]["packages"]
    distribution = name.replace("-", "_")
    dist = f"{distribution}-{version}.dist-info"
    platform_tags = sorted(PLATFORMS[target][0] for target in libraries)
    # Platform wheels can link the stable ABI extension to the SDK beside
    # it. Multi-platform archives retain the portable Python adapter.
    extension = None
    if prefer_extension and len(libraries) == 1:
        target, library = next(iter(libraries.items()))
        suffix = ".pyd" if target == "windows-x64" else ".abi3.so"
        candidate = library.with_name("_native" + suffix)
        if candidate.is_file():
            extension = candidate
    abi = "cp311-abi3" if extension else "py3-none"
    tag = f"{abi}-{'.'.join(platform_tags)}"
    # PyPI uses the first upload's Requires-Python for the entire release.
    # The cp311-abi3 tag already excludes the extension on Python 3.10.
    requires = project["requires-python"]
    metadata = (
        f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n"
        f"Summary: {project['description']}\nRequires-Python: {requires}\n"
        f"License-Expression: {project['license']}\n"
        "License-File: LICENSE\n"
        "License-File: blink-8m.LICENSE\n"
        f"Keywords: {','.join(project['keywords'])}\n"
        + "".join(f"Project-URL: {label}, {url}\n" for label, url in project["urls"].items())
        + "Description-Content-Type: text/markdown\n\n"
        + (python / project["readme"]).read_text(encoding="utf-8")
    )
    wheel_metadata = (
        "Wheel-Version: 1.0\nGenerator: Vector DB\nRoot-Is-Purelib: false\n"
        + "".join(f"Tag: {abi}-{platform_tag}\n" for platform_tag in platform_tags)
    )
    files = {
        f"{module}/__init__.py": python / module / "__init__.py",
        f"{dist}/METADATA": metadata.encode(),
        f"{dist}/WHEEL": wheel_metadata.encode(),
        f"{dist}/licenses/LICENSE": LICENSE,
        f"{dist}/licenses/blink-8m.LICENSE": BLINK_LICENSE,
    }
    for target, library in libraries.items():
        if extension:
            files[f"{module}/{extension.name}"] = extension
            files[f"{module}/{library.name}"] = library
            continue
        # The Python binding locates the library by its unversioned filename.
        library_name = library.name.replace(".so.1", ".so").replace(".1.dylib", ".dylib")
        directory = f"{module}/native/{target}" if len(libraries) > 1 else module
        files[f"{directory}/{library_name}"] = library
    record = io.StringIO(newline="")
    rows = csv.writer(record)
    path = output / f"{distribution}-{version}-{tag}.whl"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for filename, payload in files.items():
            content = payload.read_bytes() if isinstance(payload, Path) else payload
            archive.writestr(filename, content)
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
            rows.writerow((filename, f"sha256={digest}", len(content)))
        rows.writerow((f"{dist}/RECORD", "", ""))
        archive.writestr(f"{dist}/RECORD", record.getvalue())
    return path


def npm_package(output, libraries):
    bindings = ROOT / "bindings/node"
    with TemporaryDirectory(prefix="vector-db-npm-") as directory:
        scratch = Path(directory)
        stage = scratch / "package"
        stage.mkdir()
        manifest = json.loads((bindings / "package.json").read_text(encoding="utf-8"))
        universal = len(libraries) > 1
        if not universal:
            manifest["name"] += f"-{next(iter(libraries))}"
        manifest["os"] = sorted({PLATFORMS[target][1] for target in libraries})
        manifest["cpu"] = sorted({cpu for target in libraries for cpu in PLATFORMS[target][2]})
        # npm also checks libc on macOS and Windows for multi-OS packages.
        if manifest["os"] == ["linux"]:
            manifest["libc"] = ["glibc"]
        for file in (bindings / "index.cjs", bindings / "index.d.ts", bindings / "README.md", LICENSE, BLINK_LICENSE):
            shutil.copyfile(file, stage / file.name)
        for target, library in libraries.items():
            directory = stage / "native" / target if universal else stage
            directory.mkdir(parents=True, exist_ok=True)
            # The addon locates the native library beside it by its versioned name.
            addon = library.with_name("vector-db.node")
            shutil.copyfile(library, directory / library.name)
            shutil.copyfile(addon, directory / addon.name)
        (stage / "package.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        result = subprocess.run(
            ["npm", "pack", str(stage), "--offline", "--ignore-scripts", "--json",
             "--cache", str(scratch / "cache"), "--pack-destination", str(output)],
            check=True, capture_output=True, text=True,
        )
    return output / json.loads(result.stdout)[0]["filename"]


def registry_wheels(version):
    return {f"vector_db_py-{version}-{abi}-{platform}.whl": (target, abi, platform)
            for target, (platform, *_) in PLATFORMS.items()
            for abi in ("py3-none", "cp311-abi3")}


def check_registry_wheels(directory, python_version, *, assembled=False):
    """Check actual payloads and metadata, including the Python 3.10 fallback."""
    expected = registry_wheels(python_version)
    actual = {p.name for p in directory.glob("*.whl")}
    if assembled:
        # Only the GitHub download set contains the combined platform wheel.
        tags = ".".join(sorted(info[0] for info in PLATFORMS.values()))
        actual.discard(f"vector_db_py-{python_version}-py3-none-{tags}.whl")
    if actual != set(expected):
        raise ValueError("Expected exactly the four portable and four native registry wheels")
    dist = f"vector_db_py-{python_version}.dist-info"
    for name, (target, abi, platform) in expected.items():
        library = Path(PLATFORMS[target][3]).name
        native = abi == "cp311-abi3"
        if not native:
            library = library.replace(".so.1", ".so").replace(".1.dylib", ".dylib")
        with ZipFile(directory / name) as z:
            names = z.namelist()
            modules = {n for n in names if n.startswith("vector_db/_native")}
            extension = "vector_db/_native" + (".pyd" if target == "windows-x64" else ".abi3.so")
            if len(names) != len(set(names)) or modules != ({extension} if native else set()):
                raise ValueError("Wrong extension payload or duplicate wheel member")
            for member in [f"vector_db/{library}", *modules]:
                if z.getinfo(member).file_size == 0:
                    raise ValueError("Empty SDK binary")
            info = BytesParser().parsebytes(z.read(f"{dist}/METADATA"))
            wheel_info = BytesParser().parsebytes(z.read(f"{dist}/WHEEL"))
            if (info.get_all("Name") != ["vector-db-py"] or
                    info.get_all("Version") != [python_version] or
                    info.get_all("Requires-Python") != [">=3.10"] or
                    wheel_info.get_all("Tag") != [f"{abi}-{platform}"]):
                raise ValueError("Registry wheel metadata does not match the supported matrix")


def main():
    from check_publication import check_paths

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=[*PLATFORMS, "universal", "registry"])
    parser.add_argument("install", type=Path,
                        help="CMake install prefix, or a directory of target-named prefixes for universal or registry")
    parser.add_argument("output", type=Path, help="Directory for the wheel and npm tarball")
    args = parser.parse_args()
    multi_target = args.target in ("universal", "registry")
    install = args.install.resolve()
    libraries = {}
    for target in PLATFORMS if multi_target else [args.target]:
        prefix = install / target if multi_target else install
        library = prefix / PLATFORMS[target][3]
        for path in (library, library.with_name("vector-db.node")):
            if not path.is_file():
                parser.error(f"Missing installed binary at {path}")
        if args.target == "registry":
            extension = library.with_name("_native.pyd" if target == "windows-x64" else "_native.abi3.so")
            if not extension.is_file() or not extension.stat().st_size:
                parser.error(f"Missing CPython extension for {target}")
        libraries[target] = library
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    packages = []
    if args.target == "registry":
        # pip selects one wheel by platform. npm uses a single package name.
        version, python_version = release_versions()
        if any(output.iterdir()):
            parser.error("Use an empty output directory for registry packages")
        for target, library in libraries.items():
            packages.append(wheel(output, {target: library}))
            packages.append(wheel(output, {target: library}, prefer_extension=False))
    else:
        packages.append(wheel(output, libraries))
    packages.append(npm_package(output, libraries))
    check_paths([output])
    if args.target == "registry":
        check_registry_wheels(output, python_version)
        expected = set(registry_wheels(python_version)) | {f"andrei-tara-vector-db-{version}.tgz"}
        if {p.name for p in output.iterdir()} != expected:
            parser.error("Unexpected registry contents")
    for package in packages:
        print(package.name)


if __name__ == "__main__":
    main()
