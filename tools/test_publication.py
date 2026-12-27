"""Offline publication checks. Build fake sensitive strings only in memory."""

import gzip
from hashlib import sha256
import io
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import check_publication as checks


def zipped(name, content):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr(name, content)
    return stream.getvalue()


def packed(name, content):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        item = tarfile.TarInfo(name)
        item.size = len(content)
        archive.addfile(item, io.BytesIO(content))
    return stream.getvalue()


class PublicationTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.marker = "synthetic" + "OnlyValue"
        self.credential = ("demo_api_key" + '="' + self.marker + '"').encode()

    def rejected(self, name, content, reason):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        with self.assertRaisesRegex(checks.PublicationError, reason) as failure:
            checks.check_paths([self.root])
        self.assertNotIn(self.marker, str(failure.exception))
        path.unlink()

    def test_private_text(self):
        host = self.marker + "." + "internal"
        for text, kind in [
            ("https://" + host + "/results", "internal host"),
            ("HOSTNAME=" + self.marker, "internal host"),
            ("DB_HOST=" + self.marker, "internal host"),
            ('{"host": "' + self.marker + '"}', "internal host"),
            ("ssh " + self.marker, "internal host"),
            ("10." + "42.0.6", "network address"),
            ("172." + "31.50.9", "network address"),
            ("192." + "168.0.8", "network address"),
            ("/" + "home/" + self.marker, "private path"),
            ("C:" + "\\\\Users\\\\" + self.marker, "private path"),
            ("%2FUsers" + "%2F" + self.marker, "private path"),
            ("user@" + "123.service", "private path"),
            ('{"pid"' + ": 123}", "process metadata"),
            ('{"cookie"' + ": 23}", "process metadata"),
            ("-----BEGIN " + "OPENSSH PRIVATE KEY-----", "private key"),
            ("https://name:" + self.marker + "@example.com", "credential"),
            ("Authorization: Bearer " + self.marker, "credential"),
            ("?access_token=" + self.marker, "credential"),
            ("AWS_SECRET_ACCESS_KEY=" + self.marker, "credential"),
            ('{"password": "' + self.marker + '"}', "credential"),
            ("<password>" + self.marker + "</password>", "credential"),
            ("ghp_" + "X" * 36, "access key"),
            ("npm_" + "A" * 36, "access key"),
            ("pypi-" + "x" * 64, "access key"),
        ]:
            with self.subTest(kind=kind):
                self.rejected("results/report.log", text.encode(), kind)

    def test_retired_host_family_in_paths_and_prose(self):
        # Exercise an invented label so CI never needs historical data.
        with patch.object(checks, "RETIRED_LABEL", sha256(b"demo").hexdigest()):
            self.rejected("results/Demo12-readers/a.csv", b"", "machine label")
            self.rejected("notes.md", b"on DEMO9 at 99% recall", "machine label")
            checks.check_text("demonstration", "notes")

    def test_positive_controls(self):
        text = (
            "https://github.com/public/repo\nscm:git:ssh://git@github.com/public/repo.git\n"
            "Reset your password. Use a token from the environment.\n"
            "GH_TOKEN: " + "$" + "{{ github.token }}\n"
            "password=$" + "{PASSWORD}\n"
            'QEMU 10.2.1, 99% recall, {"private_core_group": true}\n'
            "https://example.com, localhost, 127.0.0.1, 172.32.1.1\n"
        )
        (self.root / "report.md").write_text(text, encoding="utf-8")
        (self.root / "sdk.jar").write_bytes(zipped("Example.java", text))
        checks.check_paths([self.root])

    def test_paths_and_names_are_scanned_before_display(self):
        name = self.marker + "." + "lan"
        self.rejected(name + "/empty.csv", b"", "internal host")
        self.rejected("cli.zip", zipped(name + "/README", ""), "internal host")
        self.rejected("package.tgz", packed("package/.npmrc", b""), "private or invalid")
        self.rejected("source.zip", zipped("../outside", ""), "private or invalid")

    def test_archive_comments_and_links(self):
        file = self.root / "release.zip"
        with ZipFile(file, "w") as archive:
            archive.comment = self.credential
        with self.assertRaisesRegex(checks.PublicationError, "credential"):
            checks.check_paths([file])
        file = self.root / "release.tgz"
        with tarfile.open(file, "w:gz") as archive:
            link = tarfile.TarInfo("alias")
            link.type = tarfile.SYMTYPE
            link.linkname = "config"
            archive.addfile(link)
        with self.assertRaisesRegex(checks.PublicationError, "unsupported archive entry"):
            checks.check_paths([file])

    def test_nested_packages_and_non_markdown_metadata(self):
        for name, data in [
            ("sdk.whl", zipped("sdk.dist-info/METADATA", self.credential)),
            ("sdk.tgz", packed("package/package.json", self.credential)),
            ("cli.tar.gz", packed("cli/examples/demo.txt", self.credential)),
            ("benchmark.log.gz", gzip.compress(self.credential)),
            ("sdk.jar", zipped("package-info.java", self.credential)),
            ("central.zip", zipped("sdk.pom", self.credential)),
            ("central.zip", zipped("javadoc.jar", zipped("index.html", self.credential))),
            ("archives.zip", zipped("node.tgz", packed("package/index.cjs", self.credential))),
            ("native.dll", b"MZ\0" + self.credential + b"\0"),
            ("windows.log", self.credential.decode().encode("utf-16")),
        ]:
            with self.subTest(archive=name):
                self.rejected(name, data, "credential")

    def test_malformed_and_over_limit_inputs_fail_closed(self):
        self.rejected("broken.whl", self.credential, "invalid archive")
        self.rejected("broken.tgz", self.credential, "invalid archive")
        with patch.object(checks, "MAX_FILE", 8):
            self.rejected("large.zip", zipped("data", "X" * 9), "size limit")
        with patch.object(checks, "MAX_DEPTH", 1):
            self.rejected("nested.zip", zipped("sdk.jar", zipped("file", "test")), "limits")

    def test_cli_fails_without_logging_values_or_paths(self):
        path = self.root / "notes.md"
        path.write_bytes(b"Title\n" + self.credential)
        result = subprocess.run([sys.executable, "-O", checks.__file__, path],
                                text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("notes.md:2: credential", result.stderr)
        for value in (self.marker, str(self.root), "Traceback"):
            self.assertNotIn(value, result.stdout + result.stderr)

    def test_staged_content_is_independent_of_the_working_tree(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=True)

        git("init", "-q")
        path = self.root / "README.md"
        path.write_bytes(self.credential)
        git("add", "README.md")
        path.write_bytes(b"clean")
        with patch.object(checks, "ROOT", self.root):
            checks.check_git()
            with self.assertRaisesRegex(checks.PublicationError, "credential"):
                checks.check_git(staged=True)


if __name__ == "__main__":
    unittest.main()
