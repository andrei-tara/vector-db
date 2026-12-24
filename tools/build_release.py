"""Build the release prefix on a native runner from the repository root."""

import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile


def run(*args):
    subprocess.run(args, check=True)


def download(name, digest):
    path = Path("build") / Path(name).name
    run("curl", "-fsSL", "--retry", "3", f"https://nodejs.org/dist/v22.14.0/{name}", "-o", path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Unexpected checksum for {name}")
    return path.resolve()


def main():
    Path("build").mkdir(exist_ok=True)
    headers = download("node-v22.14.0-headers.tar.gz",
                       "715aedf641a024efdeeccd545ce4acdc4759155e08c32efdfe9069921fcfa86b")
    with tarfile.open(headers) as archive:
        archive.extractall("build", filter="data")
    include = Path("build/node-v22.14.0/include/node").resolve()
    options = ["-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_INSTALL_LIBDIR=lib",
               "-DVDB_BUILTIN_BLINK=ON", "-DVDB_BUILD_NODE=ON", "-DVDB_BUILD_PYTHON=ON",
               f"-DPython3_EXECUTABLE={sys.executable}", f"-DVDB_NODE_INCLUDE_DIR={include}"]
    if sys.platform == "win32":
        lib = download("win-x64/node.lib", "65e45757c026c93a170743a811ef1b921ae12d6d9dd62d258bbbca0626687626")
        options.extend(["-A", "x64", f"-DVDB_NODE_IMPORT_LIBRARY={lib}"])
    elif sys.platform == "darwin":
        options.extend(["-DCMAKE_OSX_ARCHITECTURES=arm64;x86_64", "-DCMAKE_OSX_DEPLOYMENT_TARGET=11.0"])
    run("cmake", "-S", ".", "-B", "build", *options)
    run("cmake", "--build", "build", "--config", "Release", "--parallel", "3")
    run("cmake", "--install", "build", "--config", "Release", "--prefix", str(Path("stage").resolve()))
    cli = "vector-db.exe" if sys.platform == "win32" else "vector-db"
    shutil.copy2(Path("build") / cli, "stage")
    if sys.platform == "darwin":
        for binary in [Path("stage") / cli, *Path("stage/lib").glob("*")]:
            if not binary.is_symlink():
                # Some lipo versions parse a second architecture as another file.
                for arch in ("arm64", "x86_64"):
                    run("lipo", binary, "-verify_arch", arch)
                run("codesign", "--force", "--sign", "-", binary)


if __name__ == "__main__":
    main()
