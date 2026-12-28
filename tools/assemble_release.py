"""Assemble GitHub assets from the native prefixes and Gradle standalone JAR."""

import hashlib
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from check_publication import check_paths
from package_sdks import (BLINK_LICENSE, PLATFORMS, ROOT, check_registry_wheels,
                          npm_package, release_versions, wheel)


def cli_archive(out, target, prefix, version):
    windows = target == "windows-x64"
    name = f"vector-db-v{version}-{target.removesuffix('-gnu')}-blink-8m"
    with TemporaryDirectory() as scratch:
        folder = Path(scratch) / name
        (folder / "examples").mkdir(parents=True)
        binary = shutil.copy(prefix / ("vector-db.exe" if windows else "vector-db"), folder)
        Path(binary).chmod(0o755)
        shutil.copy(ROOT / "LICENSE", folder)
        shutil.copy(BLINK_LICENSE, folder)
        for file in (ROOT / "tests/fixtures/document-search").glob("*.txt"):
            shutil.copy(file, folder / "examples")
        command = r".\vector-db.exe" if windows else "./vector-db"
        (folder / "README.txt").write_text(
            f"Vector DB {version} with offline Blink-8M ({target})\n\n"
            "Open a terminal in this extracted directory and run the following command.\n\n"
            f'{command} search-docs --builtin 1 128 "How does a database recover after an incomplete log write?" '
            "examples/recovery.txt examples/planner.txt\n\n"
            "Expect a passage from examples/recovery.txt. Use your own UTF-8 paths to search other files.\n"
            "See LICENSE and blink-8m.LICENSE for terms.\n"
            f"https://github.com/andrei-tara/vector-db/blob/v{version}/docs/quickstart.md#cli\n",
            encoding="utf-8")
        return Path(shutil.make_archive(str(out / name), "zip" if windows else "gztar", scratch, name))


def checksums(out, name, paths):
    with (out / name).open("w", encoding="ascii") as manifest:
        for file in sorted(paths):
            with file.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            print(digest, file.name, sep="  ", file=manifest)


def main():
    version, python_version = release_versions()
    out = ROOT / "dist"
    out.mkdir()
    libraries = {}
    sdk, cli = [], []
    for target, (_, _, _, relative) in PLATFORMS.items():
        prefix = ROOT / "prefixes" / target
        library = prefix / relative
        libraries[target] = library
        optimized = wheel(out, {target: library})
        if f"-{python_version}-cp311-abi3-" not in optimized.name:
            raise ValueError(f"Missing CPython extension or version mismatch for {target}")
        sdk.extend([optimized, wheel(out, {target: library}, prefer_extension=False),
                    npm_package(out, {target: library})])
        cli.append(cli_archive(out, target, prefix, version))
    jar = ROOT / f"bindings/java/build/libs/vector-db-{version}-standalone.jar"
    shutil.copy(jar, out)
    checksums(out, "JAVA-SDK-SHA256SUMS", [out / jar.name])
    checksums(out, "SDK-SHA256SUMS", sdk)
    checksums(out, "UNIVERSAL-SDK-SHA256SUMS", [wheel(out, libraries), npm_package(out, libraries)])
    checksums(out, "SHA256SUMS", cli)
    check_paths([out])
    check_registry_wheels(out, python_version, assembled=True)


if __name__ == "__main__":
    main()
