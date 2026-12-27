"""Reject private metadata in public files and nested release archives, offline."""

import argparse
import gzip
from hashlib import sha256
from html import unescape
import io
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
from urllib.parse import unquote
import zipfile

ROOT = Path(__file__).resolve().parents[1]
# Match the retired machine label (including numbered variants) without
# repeating it in the public repository. This is a regression check, not a secret.
RETIRED_LABEL = "75ef2e329bdb50d26a4ce73c2aaa567364e4ac5b5f79f7cf6d64b4cd547a863c"
LABEL = re.compile(r"(?<![a-z])([a-z]{4})\d*(?![a-z0-9])", re.I | re.ASCII)
RULES = {
    "internal host": (
        r"\b[\w-]+\.(?:internal|lan|local|localdomain|corp|home\.arpa|intranet)(?![\w-]|\.\w)"
        r"""|(?:\b(?:[\w-]+[_-])?(?:hostname|host|machine_name)["']?\s*[:=]\s*["']?|\bssh\s+(?:[\w.-]+@)?)"""
        r"(?!localhost\b|true\b|false\b|null\b)[a-z][\w-]*(?![\w.-])"
    ),
    "private network address": (
        r"(?<![\w.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254)"
        r"\.\d{1,3}\.\d{1,3}(?![\w.])"
        r"|(?<!\w)(?:f[cd][a-f0-9]{2}|fe80):[a-f0-9:]*:[a-f0-9:]+"
    ),
    "private path": (
        r"/(?:home|users|root|volumes|private/(?:tmp|var)|var/folders|tmp)/[\w.-]+"
        r"|/(?:\.ssh|\.gnupg|\.aws)/|/sys/fs/cgroup/user\.slice"
        r"|/(?:run/user|var/run/user)/\d+|(?<![:/])//[\w.-]+/(?:users|home|shares?)/"
        r"|user-\d+\.slice|user@\d+\.service|\brun-p\d+-i\d+\.scope"
    ),
    "local process metadata": r"""["'](?:pid|cookie|cgroup)["']\s*:\s*["'\d]""",
    "private key": r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----",
    "credential in URL": (
        r"\b[\w+.-]{2,16}://[^/\s:@]+:[^/\s@]+@|https?://[^/\s@]+@"
        r"|[?&](?:token|key|sig|signature|password|x-amz-signature|access_token|api_key)=[\w.+/-]+"
    ),
    "credential": (
        r"""\b(?:[\w-]+[_-])?(?:password|passwd|passphrase|(?:client)?secret|api[_-]?key"""
        r"""|(?:access|auth)?token|secret[_-]?(?:access[_-]?)?key)"""
        r"""["']?\s*[:=]\s*["']?(?!false\b|true\b|null\b|none\b)[\w./+!@-]{4,}"""
        r"""|\b(?:bearer|basic)\s+[a-z0-9_./+=-]{12,}"""
        r"""|<password>\s*[\w!@.+/-]+(?=\s*</password>)"""
    ),
    "access key": (
        r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
        r"|\b(?:gh[pousr]_|github_pat_|pypi-|npm_|sk-(?:proj-)?|xox[baprs]-|glpat-)[\w-]{18,}"
        r"|\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]+"
    ),
}
PATTERNS = [(kind, re.compile(pattern, re.I | re.ASCII)) for kind, pattern in RULES.items()]
PRIVATE_FILE = re.compile(r"(^|/)(?:\.env(?:\..*)?|\.npmrc|\.pypirc|\.netrc|id_rsa|id_ed25519|"
                          r"credentials\.json|[^/]+\.(?:p12|pfx|key|jks))$", re.I)
MAX_FILE = 256 * 1024**2
MAX_EXPANDED = 4 * 1024**3
MAX_ENTRIES = 20000
MAX_DEPTH = 4


class PublicationError(ValueError):
    """Only safe diagnostics go in this exception."""


def check_text(text, location):
    # Handle URL escapes, HTML entities and escaped Windows/JSON paths.
    text = unescape(unquote(text)).replace(r"\/", "/").replace(r"\\", "/").replace("\\", "/")
    for kind, pattern in PATTERNS:
        match = pattern.search(text)
        if match:
            line = text.count("\n", 0, match.start()) + 1
            raise PublicationError(f"{location}:{line}: {kind}")
    for label in {m.lower() for m in LABEL.findall(text)}:
        if sha256(label.encode()).hexdigest() == RETIRED_LABEL:
            raise PublicationError(f"{location}: internal machine label")


def check_name(name, parent):
    # Never report a file name until the name itself has passed.
    check_text("/" + name, parent)
    if (PRIVATE_FILE.search(name.replace("\\", "/")) or not name.isprintable() or "::" in name
            or name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/")):
        raise PublicationError(f"{parent}: private or invalid file name")
    return f"{parent}/{name}"


class Scanner:
    def __init__(self):
        self.entries = 0
        self.expanded = 0
        self.binaries = set()

    def file(self, stream, name, parent="input", depth=0):
        location = check_name(name, parent)
        self.entries += 1
        if depth > MAX_DEPTH or self.entries > MAX_ENTRIES:
            raise PublicationError("Exceeded publication scan limits")
        suffix = name.lower()
        if suffix.endswith((".whl", ".jar", ".zip")):
            with zipfile.ZipFile(stream) as archive:
                check_text(archive.comment.decode(errors="replace"), location)
                for item in archive.infolist():
                    if stat.S_ISLNK(item.external_attr >> 16):
                        raise PublicationError(f"{location}: archive link")
                    check_text(item.comment.decode(errors="replace"), location)
                    with archive.open(item) as member:
                        self.file(member, item.filename, location, depth + 1)
        elif suffix.endswith((".tgz", ".tar.gz", ".tar")):
            with tarfile.open(fileobj=stream, mode="r:*") as archive:
                for item in archive:
                    check_name(item.name, location)
                    for key, value in item.pax_headers.items():
                        check_text(f"{key}={value}", location)
                    if item.isdir():
                        continue
                    if not item.isfile():
                        raise PublicationError(f"{location}: unsupported archive entry")
                    with archive.extractfile(item) as member:
                        self.file(member, item.name, location, depth + 1)
        elif suffix.endswith(".gz"):
            with gzip.GzipFile(fileobj=stream) as member:
                self.file(member, name[:-3], location, depth + 1)
        else:
            data = stream.read(MAX_FILE + 1)
            self.expanded += len(data)
            if len(data) > MAX_FILE or self.expanded > MAX_EXPANDED:
                raise PublicationError(f"{location}: exceeded publication size limit")
            if data.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = data.decode("utf-16")
            elif b"\0" in data[:8192]:
                # CLI binaries, SDK libraries and model data recur in several packages.
                digest = sha256(data).digest()
                if digest in self.binaries:
                    return
                self.binaries.add(digest)
                text = b"\n".join(re.findall(rb"[ -~]{6,}", data)).decode("ascii")
            else:
                text = data.decode("utf-8", errors="replace")
            check_text(text, location)

    def path(self, path, name):
        if path.is_symlink() or not path.is_file():
            raise PublicationError("Expected a regular publication file")
        with path.open("rb") as stream:
            self.file(stream, name)


def check_paths(paths):
    scanner = Scanner()
    try:
        for path in paths:
            if path.is_dir() and not path.is_symlink():
                for file in sorted(path.rglob("*")):
                    # CMake installs a versionless alias next to the real SDK.
                    # Only a sibling file scanned by this same walk is safe.
                    if file.is_symlink():
                        target = file.readlink()
                        check_name(file.relative_to(path).as_posix(), "input")
                        if (target.parent == Path(".") and (file.parent / target).is_file()
                                and not (file.parent / target).is_symlink()):
                            continue
                    if file.is_dir() and not file.is_symlink():
                        continue
                    scanner.path(file, file.relative_to(path).as_posix())
            else:
                scanner.path(path, path.name)
    except PublicationError:
        raise
    except (OSError, ValueError, EOFError, RuntimeError, zipfile.BadZipFile, tarfile.TarError):
        raise PublicationError("Unreadable publication file or invalid archive") from None
    if not scanner.entries:
        raise PublicationError("No publication files found")


def check_git(staged=False):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)

    if staged:
        names = git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z")
    else:
        names = git("ls-files", "-z")
    scanner = Scanner()
    for raw in names.split(b"\0"):
        if raw:
            name = os.fsdecode(raw)
            if staged:
                scanner.file(io.BytesIO(git("cat-file", "blob", ":" + name)), name)
            else:
                scanner.path(ROOT / name, name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--tracked", action="store_true", help="check all tracked working tree files")
    group.add_argument("--staged", action="store_true", help="check staged changes using index contents")
    parser.add_argument("paths", nargs="*", type=Path, help="files, directories or release archives")
    args = parser.parse_args()
    if not (args.paths or args.staged or args.tracked):
        parser.error("provide paths, --staged or --tracked")
    try:
        if args.staged or args.tracked:
            check_git(args.staged)
        if args.paths:
            check_paths(args.paths)
    except PublicationError as exc:
        sys.exit(f"Publication blocked: {exc}")
    except Exception:
        # Parser and IO errors can include sensitive filenames or content.
        sys.exit("Publication blocked: could not inspect all inputs")
    print("Publication checks passed.")


if __name__ == "__main__":
    main()
