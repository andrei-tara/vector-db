"""The complete examples in package guides must match the runnable sources."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ApiExampleTests(unittest.TestCase):
    def test_package_guides_match_examples(self):
        for binding, filename, language in (
            ("python", "full_api.py", "python"),
            ("node", "full-api.cjs", "javascript"),
            ("node", "full-api.cts", "typescript"),
            ("java", "FullApi.java", "java"),
        ):
            with self.subTest(binding=binding, filename=filename):
                guide = ROOT / "bindings" / binding / "README.md"
                source = ROOT / "examples" / "full" / filename
                code = source.read_text(encoding="utf-8")
                block = f"```{language}\n{code}```"
                self.assertTrue(block in guide.read_text(encoding="utf-8"),
                                f"Update the {filename} example in {guide}")
