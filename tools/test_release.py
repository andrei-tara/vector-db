"""Check release manifests and wheel metadata without compiling native code."""
from email.parser import BytesParser
import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from build_release import download
from check_publication import check_paths
from package_sdks import PLATFORMS, check_registry_wheels, release_versions, wheel
from verify_release import expected_assets, verify_manifests


class DownloadTest(unittest.TestCase):
    @patch("build_release.time.sleep")
    @patch("build_release.run")
    def test_node_download_checks_bytes_after_retries(self, run, sleep):
        failure = subprocess.CalledProcessError(6, "curl")
        with TemporaryDirectory() as directory:
            sdk = Path(directory)
            name, digest = "win-x64/node.lib", hashlib.sha256(b"valid").hexdigest()
            (sdk / "node.lib").write_bytes(b"wrong")
            run.side_effect = [failure, None]
            with self.assertRaisesRegex(ValueError, "checksum"):
                download(sdk, name, digest)
            sleep.assert_called_once_with(1)
            self.assertEqual(run.call_count, 2)
            run.reset_mock()
            run.side_effect = failure
            with self.assertRaises(subprocess.CalledProcessError):
                download(sdk, name, digest)
            self.assertEqual(run.call_count, 4)


class PublicDocumentationTest(unittest.TestCase):
    def test_public_files_omit_local_identifiers_and_credentials(self):
        root = Path(__file__).resolve().parents[1]
        check_paths([root / "README.md", root / "docs", root / "results",
                     *root.glob("bindings/*/README.md"), *(root / "models").rglob("*.md"),
                     *(root / "examples").rglob("*.md")])


class WheelMetadataTest(unittest.TestCase):
    def test_only_post_releases_of_the_same_version_are_allowed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            node = root / "bindings/node/package.json"
            python = root / "bindings/python/pyproject.toml"
            node.parent.mkdir(parents=True)
            python.parent.mkdir(parents=True)
            node.write_text('{"version": "0.1.7"}')
            for version in ("0.1.7", "0.1.7.post1", "0.1.7.post10"):
                python.write_text(f'[project]\nversion = "{version}"\n')
                self.assertEqual(release_versions(root), ("0.1.7", version))
            for invalid in ("0.1.8", "0.1.6.post1", "0.1.7rc1", "0.1.7.post", "0.1.7.post1.dev1"):
                with self.subTest(version=invalid):
                    python.write_text(f'[project]\nversion = "{invalid}"\n')
                    with self.assertRaises(ValueError):
                        release_versions(root)

    def test_python_minimum_is_independent_of_upload_order(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            for target, (platform, _, _, relative) in PLATFORMS.items():
                library = out / target / relative
                library.parent.mkdir(parents=True)
                library.touch()
                extension = "_native.pyd" if target == "windows-x64" else "_native.abi3.so"
                library.with_name(extension).touch()
                for native, abi in ((True, "cp311-abi3"), (False, "py3-none")):
                    with self.subTest(target=target, abi=abi):
                        path = wheel(out, {target: library}, prefer_extension=native)
                        tag = f"{abi}-{platform}"
                        self.assertTrue(path.name.endswith(f"-{tag}.whl"))
                        with ZipFile(path) as archive:
                            metadata, = (n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
                            info = BytesParser().parsebytes(archive.read(metadata))
                            self.assertEqual(info.get_all("Requires-Python"), [">=3.10"])
                            self.assertEqual(f"vector_db/{extension}" in archive.namelist(), native)

    def test_registry_failure_modes(self):
        _, py = release_versions()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "dist"
            out.mkdir()
            for target, (_, _, _, relative) in PLATFORMS.items():
                lib = root / target / relative
                lib.parent.mkdir(parents=True)
                lib.write_bytes(b"library")
                lib.with_name("vector-db.node").write_bytes(b"addon")
                ext = lib.with_name("_native.pyd" if target == "windows-x64" else "_native.abi3.so")
                ext.write_bytes(b"extension")
                wheel(out, {target: lib}, prefer_extension=False)
                last = wheel(out, {target: lib})
            check_registry_wheels(out, py)
            stale = out / "stale.whl"
            stale.touch()
            with self.assertRaises(ValueError):
                check_registry_wheels(out, py)
            stale.unlink()
            with ZipFile(last) as archive:
                contents = [(n, archive.read(n)) for n in archive.namelist()]
            for remove in (False, True):
                with ZipFile(last, "w") as archive:
                    for name, data in contents:
                        if remove and "_native" in name:
                            continue
                        if not remove and name.endswith("METADATA"):
                            data = data.replace(b">=3.10", b">=3.11")
                        archive.writestr(name, data)
                with self.assertRaises(ValueError):
                    check_registry_wheels(out, py)
            last.unlink()
            with self.assertRaises(ValueError):
                check_registry_wheels(out, py)

            def rejected(message):
                result = subprocess.run([sys.executable, Path(__file__).with_name("package_sdks.py"),
                                         "registry", root, out], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
            rejected("empty output")
            ext.unlink()
            rejected("Missing CPython extension")


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.version = "0.1.7"
        self.python_version = "0.1.7.post1"
        self.groups = expected_assets(self.version, self.python_version)
        for manifest, names in self.groups.items():
            lines = []
            for name in sorted(names):
                payload = name.encode()
                (self.root / name).write_bytes(payload)
                lines.append(f"{hashlib.sha256(payload).hexdigest()}  {name}\n")
            (self.root / manifest).write_text("".join(lines))

    def check(self):
        verify_manifests(self.root, self.version, self.python_version)

    def test_post_release_affects_only_wheel_filenames(self):
        base = expected_assets(self.version, self.version)
        for manifest, names in self.groups.items():
            expected = {name.replace("0.1.7-", "0.1.7.post1-") if name.endswith(".whl") else name
                        for name in base[manifest]}
            self.assertEqual(names, expected)
        with self.assertRaises(ValueError):
            verify_manifests(self.root, self.version, self.version)

    def test_require_complete_release(self):
        self.assertEqual(len(list(self.root.iterdir())), 23)
        self.check()
        for manifest in self.groups:
            path = self.root / manifest
            contents = path.read_bytes()
            path.unlink()
            with self.assertRaises(ValueError):
                self.check()
            path.write_bytes(contents)
        for manifest in self.groups:
            (self.root / manifest).unlink()
        with self.assertRaises(ValueError):
            self.check()

    def test_require_exact_coverage(self):
        manifest = self.root / "SHA256SUMS"
        lines = manifest.read_text().splitlines(keepends=True)
        for bad in (lines[:-1], lines + lines[:1], [lines[0]] * len(lines),
                    lines + [(self.root / "SDK-SHA256SUMS").read_text().splitlines()[0]]):
            manifest.write_text("".join(bad))
            with self.assertRaises(ValueError):
                self.check()

    def test_changed_and_unexpected_files(self):
        extra = self.root / "extra"
        extra.touch()
        with self.assertRaises(ValueError):
            self.check()
        extra.unlink()
        (self.root / next(iter(self.groups["SHA256SUMS"]))).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()
