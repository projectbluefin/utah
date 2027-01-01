"""Workflow digest lookups must not list the repository's tags.

`skopeo inspect` fetches the full tag list unless given `--no-tags`, for digest
refs as well as tag refs. These repositories hold thousands of tags, so the
listing takes minutes, and a failed listing fails the step although the digest
was never in question.
"""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def digest_lookups() -> list[tuple[str, str, str]]:
    """(workflow, job, command) for every registry digest lookup in a `run:`."""
    found = []
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text())["jobs"].items():
            for step in job.get("steps", []):
                run = step.get("run", "").replace("\\\n", " ")
                for command in re.findall(r"skopeo\s+inspect\b.*", run):
                    if "docker://" in command and "{{.Digest}}" in command:
                        found.append((path.name, name, command))
    return found


class SkopeoInspectTests(unittest.TestCase):
    def test_every_digest_lookup_skips_the_tag_list(self):
        lookups = digest_lookups()
        self.assertTrue(lookups)
        for workflow, job, command in lookups:
            with self.subTest(workflow=workflow, job=job, command=command):
                self.assertIn("--no-tags", command.split())


if __name__ == "__main__":
    unittest.main()
