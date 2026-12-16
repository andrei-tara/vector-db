"""Build single-platform or universal Python and Node.js SDK packages."""

import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
BLINK_LICENSE = ROOT / "models/blink-8m.LICENSE"
PLATFORMS = {
    # Wheel tag, npm OS, npm CPU types, native library location.
    "windows-x64": ("win_amd64", "win32", ["x64"], "bin/vector_db.dll"),
    "macos-universal": ("macosx_11_0_universal2", "darwin", ["arm64", "x64"], "lib/libvector_db.1.dylib"),
    "linux-x64-gnu": ("manylinux_2_28_x86_64", "linux", ["x64"], "lib/libvector_db.so.1"),
    "linux-arm64-gnu": ("manylinux_2_28_aarch64", "linux", ["arm64"], "lib/libvector_db.so.1"),
}


def wheel(output, libraries):
    python = ROOT / "bindings/python"
    project = tomllib.loads((python / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    name, version = project["name"], project["version"]
    module = name.replace("-", "_")
    dist = f"{module}-{version}.dist-info"
    platform_tags = sorted(PLATFORMS[target][0] for target in libraries)
    tag = f"py3-none-{'.'.join(platform_tags)}"
    metadata = (
        f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n"
        f"Summary: {project['description']}\nRequires-Python: {project['requires-python']}\n"
        "License-File: blink-8m.LICENSE\n"
    )
    wheel_metadata = (
        "Wheel-Version: 1.0\nGenerator: Vector DB\nRoot-Is-Purelib: false\n"
        + "".join(f"Tag: py3-none-{platform_tag}\n" for platform_tag in platform_tags)
    )
    files = {
        f"{module}/__init__.py": python / module / "__init__.py",
        f"{dist}/METADATA": metadata.encode(),
        f"{dist}/WHEEL": wheel_metadata.encode(),
        f"{dist}/licenses/blink-8m.LICENSE": BLINK_LICENSE,
    }
    for target, library in libraries.items():
        # The Python binding locates the library by its unversioned filename.
        library_name = library.name.replace(".so.1", ".so").replace(".1.dylib", ".dylib")
        directory = f"{module}/native/{target}" if len(libraries) > 1 else module
        files[f"{directory}/{library_name}"] = library
    record = io.StringIO(newline="")
    rows = csv.writer(record)
    path = output / f"{module}-{version}-{tag}.whl"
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
        for file in (bindings / "index.cjs", bindings / "index.d.ts", BLINK_LICENSE):
            shutil.copyfile(file, stage / file.name)
        for target, library in libraries.items():
            directory = stage / "native" / target if universal else stage
            directory.mkdir(parents=True, exist_ok=True)
            # The addon locates the native library beside it by its versioned name.
            addon = library.with_name("vector-db-native.node")
            shutil.copyfile(library, directory / library.name)
            shutil.copyfile(addon, directory / addon.name)
        (stage / "package.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        result = subprocess.run(
            ["npm", "pack", str(stage), "--offline", "--ignore-scripts", "--json",
             "--cache", str(scratch / "cache"), "--pack-destination", str(output)],
            check=True, capture_output=True, text=True,
        )
    return output / json.loads(result.stdout)[0]["filename"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=[*PLATFORMS, "universal"])
    parser.add_argument("install", type=Path,
                        help="CMake install prefix, or a directory of target-named prefixes for universal")
    parser.add_argument("output", type=Path, help="Directory for the wheel and npm tarball")
    args = parser.parse_args()
    universal = args.target == "universal"
    install = args.install.resolve()
    libraries = {}
    for target in PLATFORMS if universal else [args.target]:
        prefix = install / target if universal else install
        library = prefix / PLATFORMS[target][3]
        for path in (library, library.with_name("vector-db-native.node")):
            if not path.is_file():
                parser.error(f"Missing installed binary at {path}")
        libraries[target] = library
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    print(wheel(output, libraries), flush=True)
    print(npm_package(output, libraries))


if __name__ == "__main__":
    main()
