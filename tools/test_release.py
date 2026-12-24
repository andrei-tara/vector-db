"""Check manifest completeness without building or publishing packages."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from verify_release import expected_assets, verify_manifests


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
