"""Verify that the self-contained CLI works with only the executable and documents."""

import base64
import csv
import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest


class BuiltinBlinkTest(unittest.TestCase):
    def test_embeddings_and_document_search_match_reference(self):
        root = Path(__file__).resolve().parents[1]
        name = "vector-db.exe" if os.name == "nt" else "vector-db"
        cli = Path(os.environ.get("VECTOR_DB_BIN", root / "build" / name)).resolve()
        help_text = subprocess.check_output([cli, "--help"])
        if b"--builtin" not in help_text:
            self.skipTest("The CLI was built without an embedded model")
        reference = json.loads((root / "tests/fixtures/blink-rust-0.6.1.json").read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            executable = work / name
            shutil.copy2(cli, executable)
            env = {**os.environ, "PATH": str(work)}

            def run(*args):
                result = subprocess.run([executable, *args], cwd=work, env=env,
                                        capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                return result.stdout

            documents = []
            for document in reference["documents"]:
                path = work / document["file"]
                path.write_bytes(document["text"].encode("utf-8"))
                documents.append(path.name)

            samples = reference["documents"] + reference["queries"] + reference["edge_cases"]
            for sample in samples:
                with self.subTest(text=sample["text"]):
                    vector = [float(value) for value in run("embed", "--builtin", sample["text"]).split(b",")]
                    self.assertEqual(len(vector), reference["dimensions"])
                    self.assertEqual(struct.pack(f"<{len(vector)}f", *vector),
                                     base64.b64decode(sample["embedding_le_f32"]))

            snapshot = "saved.vdbdoc"
            run("index-docs", snapshot, "--builtin", "128", *documents)
            for query in reference["queries"]:
                with self.subTest(query=query["text"]):
                    k = str(len(query["ranked"]))
                    text = query["text"]
                    direct = run("search-docs", "--builtin", k, "128", text, *documents)
                    reopened = run("search-doc-index", snapshot, "--builtin", k, text)
                    self.assertEqual(direct, reopened)
                    rows = list(csv.DictReader(io.StringIO(reopened.decode("utf-8")), delimiter="\t"))
                    self.assertEqual(len(rows), len(query["ranked"]))
                    for row, expected in zip(rows, query["ranked"], strict=True):
                        self.assertEqual(row["source"], expected["file"])
                        self.assertEqual(int(row["byte_start"]), expected["byte_start"])
                        self.assertEqual(int(row["byte_end"]), expected["byte_end"])
                        self.assertEqual(row["passage"], expected["passage"])
                        self.assertTrue(math.isclose(float(row["distance"]), expected["squared_l2"],
                                                     rel_tol=0, abs_tol=1e-12))

            self.assertEqual({path.name for path in work.iterdir()}, {name, snapshot, *documents})
            file_model = root / "models" / "blink-8m.vdbmodel"
            file_snapshot = "file-model.vdbdoc"
            run("index-docs", file_snapshot, file_model, "128", *documents)
            self.assertEqual((work / file_snapshot).read_bytes(), (work / snapshot).read_bytes())
