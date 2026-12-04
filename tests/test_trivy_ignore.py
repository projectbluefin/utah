"""Scan suppressions stay reviewed, dated and actually wired in (#1852).

.trivyignore silences CVE findings the image scan would otherwise auto-file
as critical issues. Each entry must expire on its own (Trivy's exp: syntax)
and cite the issue it was reviewed in, so nothing is hidden for good, and
both reusable-build calls must pass the file, or one image family would keep
reporting what the other suppresses.
"""

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
IGNORE = ROOT / ".trivyignore"
BUILD = yaml.safe_load((ROOT / ".github" / "workflows" / "build.yml").read_text())
ENTRY = re.compile(r"^(CVE-\d{4}-\d+|GHSA-[0-9a-z-]+)\s+exp:\d{4}-\d{2}-\d{2}$")
ISSUE = re.compile(r"https://github\.com/projectbluefin/utah/issues/\d+")


def _blocks():
    """Yield (comment lines, entry line) for each entry in the ignore file."""
    comments = []
    for raw in IGNORE.read_text().splitlines():
        line = raw.strip()
        if not line:
            comments = []
        elif line.startswith("#"):
            comments.append(line)
        else:
            yield comments, line
            comments = []


class TrivyIgnoreTest(unittest.TestCase):
    def test_every_entry_expires(self):
        entries = [entry for _, entry in _blocks()]
        self.assertTrue(entries, ".trivyignore has no entries")
        for entry in entries:
            self.assertRegex(entry, ENTRY)

    def test_every_entry_cites_its_review_issue(self):
        for comments, entry in _blocks():
            self.assertTrue(
                any(ISSUE.search(c) for c in comments),
                f"{entry} has no review issue link in the comment above it",
            )

    def test_both_reusable_build_calls_pass_the_ignore_file(self):
        calls = [
            job
            for job in BUILD["jobs"].values()
            if "/reusable-build.yml@" in str(job.get("uses", ""))
        ]
        self.assertEqual(len(calls), 2)
        for job in calls:
            self.assertEqual(job["with"].get("scan-ignore-file"), ".trivyignore")


if __name__ == "__main__":
    unittest.main()
