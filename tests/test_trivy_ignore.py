"""Scan suppressions stay reviewed, dated and short-lived (#1852).

.trivyignore silences CVE findings the image scan would otherwise auto-file
as critical issues. The shared scan step runs Trivy from the root of this
repository's checkout and Trivy reads ./.trivyignore by default, so the file
must stay at the repository root. Each entry must expire on its own (Trivy's
exp: syntax) and cite the issue it was reviewed in, so nothing is hidden for
good.
"""

import re
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IGNORE = ROOT / ".trivyignore"
ENTRY = re.compile(
    r"^(CVE-\d{4}-\d+|GHSA-[0-9a-z-]+)\s+exp:(\d{4}-\d{2}-\d{2})$"
)
REVIEW = re.compile(
    r"https://github\.com/projectbluefin/utah/issues/\d+ \((\d{4}-\d{2}-\d{2})\)"
)
MAX_DAYS = 183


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
    def test_file_sits_where_trivy_looks_by_default(self):
        self.assertTrue(IGNORE.is_file(), "Trivy reads ./.trivyignore from the checkout root")

    def test_every_entry_expires(self):
        entries = [entry for _, entry in _blocks()]
        self.assertTrue(entries, ".trivyignore has no entries")
        for entry in entries:
            self.assertRegex(entry, ENTRY)

    def test_every_entry_cites_a_dated_review_issue(self):
        for comments, entry in _blocks():
            reviews = [m for c in comments if (m := REVIEW.search(c))]
            self.assertTrue(
                reviews,
                f"{entry} needs 'https://github.com/projectbluefin/utah/issues/N (YYYY-MM-DD)' above it",
            )
            reviewed = date.fromisoformat(reviews[-1].group(1))
            expires = date.fromisoformat(ENTRY.match(entry).group(2))
            self.assertGreater(expires, reviewed, f"{entry} expires before its review")
            self.assertLessEqual(
                (expires - reviewed).days,
                MAX_DAYS,
                f"{entry} is set aside for more than {MAX_DAYS} days; re-review sooner",
            )


if __name__ == "__main__":
    unittest.main()
