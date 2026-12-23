"""Behaviour of scripts/check-doc-links.py against scratch documentation trees."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("check_doc_links", ROOT / "scripts/check-doc-links.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BrokenLinksTests(unittest.TestCase):
    def check(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs/skills").mkdir(parents=True)
            (root / "docs/other.md").write_text("# Other\n")
            (root / "docs/skills/page.md").write_text(text)
            return MODULE.broken_links(root)

    def test_reports_a_link_resolved_from_the_wrong_directory(self):
        self.assertEqual(self.check("[x](other.md#part)\n"),
                         ["docs/skills/page.md: broken link other.md#part"])

    def test_accepts_live_links_anchors_urls_and_fenced_examples(self):
        self.assertEqual(self.check(
            "[a](../other.md#part) [b](#here) [c](https://example.org/x) [d](mailto:a@b.c)\n"
            "```md\n[e](missing.md)\n```\n"), [])


if __name__ == "__main__":
    unittest.main()
