"""Every cosign this repository installs is the same, explicitly chosen release."""

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class CosignVersionTests(unittest.TestCase):
    def test_every_install_names_the_justfile_version(self):
        # cosign-installer's own default lags behind cosign's security releases.
        found = re.findall(r"sigstore/cosign/releases/download/(v[0-9.]+)/", (ROOT / "Justfile").read_text())
        self.assertEqual(len(found), 1)
        steps = 0
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            for job in yaml.safe_load(path.read_text())["jobs"].values():
                for step in job.get("steps", []):
                    if step.get("uses", "").startswith("sigstore/cosign-installer@"):
                        steps += 1
                        with self.subTest(workflow=path.name):
                            self.assertEqual((step.get("with") or {}).get("cosign-release"), found[0])
        self.assertGreater(steps, 0)


if __name__ == "__main__":
    unittest.main()
