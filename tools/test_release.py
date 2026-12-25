"""Check release manifests and wheel metadata without compiling native code."""
from email.parser import BytesParser
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from package_sdks import PLATFORMS, wheel
from verify_release import expected_assets, verify_manifests


class WheelMetadataTest(unittest.TestCase):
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


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.version = "0.1.7"
        self.groups = expected_assets(self.version)
        for manifest, names in self.groups.items():
            lines = []
            for name in sorted(names):
                payload = name.encode()
                (self.root / name).write_bytes(payload)
                lines.append(f"{hashlib.sha256(payload).hexdigest()}  {name}\n")
            (self.root / manifest).write_text("".join(lines))

    def check(self):
        verify_manifests(self.root, self.version)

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
