"""sync-main-to-testing syncs every push but rebuilds only for image changes."""
import importlib.util
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/sync-main-to-testing.yml").read_text())
SCRIPT = ROOT / "scripts/sync_needs_build.py"
SPEC = importlib.util.spec_from_file_location("sync_needs_build", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
PATTERNS = MODULE.PATTERNS
triggers = MODULE.triggers


class SyncTriggerTests(unittest.TestCase):
    def test_image_inputs_rebuild(self):
        for path in ("Containerfile", "Containerfile.kernel", "packages/utah.toml",
                     "system_files/shared/usr/bin/x", "scripts/install-packages.py",
                     "config/flavors.json", "contracts/bluefin-desktop.toml", ".gitmodules",
                     "docs/agent/skills/x.md", "Justfile", "iso/scripts/e2e-services.sh",
                     ".github/workflows/build.yml"):
            with self.subTest(path):
                self.assertTrue(triggers(path))

    def test_what_the_pipeline_writes_back_does_not(self):
        # Renovate's :testing repin, the E2E's README refresh, baseline refreshes.
        for path in ("iso/raw/Containerfile", "README.md", "docs/verification/index.md",
                     "docs/skills/ci-workflows.md", "baselines/GAP.md", "site/data/packages.json",
                     "tests/test_sync_trigger.py", ".github/workflows/image-installer.yml",
                     ".github/workflows/publish-installer.yml"):
            with self.subTest(path):
                self.assertFalse(triggers(path))

    def test_every_image_input_is_watched(self):
        justfile = (ROOT / "Justfile").read_text()
        line = next(l for l in justfile.splitlines() if "source_date_epoch=" in l and "git log" in l)
        inputs = line.split("-- ", 1)[1].split(")")[0].split()
        for path in inputs:
            with self.subTest(path):
                self.assertTrue(triggers(path) or triggers(path + "/x"))

    def test_the_nightly_sync_still_runs(self):
        self.assertIn("schedule", WORKFLOW[True])

    def test_every_push_syncs(self):
        push = WORKFLOW[True]["push"]
        self.assertEqual(push["branches"], ["main"])
        self.assertNotIn("paths", push)
        self.assertNotIn("paths-ignore", push)

    def test_runs_are_serialized(self):
        self.assertEqual(WORKFLOW["concurrency"],
                         {"group": "sync-main-to-testing", "cancel-in-progress": False})

    def test_build_dispatch_is_gated(self):
        steps = WORKFLOW["jobs"]["build"]["steps"]
        dispatch = next(s for s in steps if "gh workflow run build.yml" in s.get("run", ""))
        self.assertEqual(dispatch["if"], "steps.decide.outputs.build == 'true'")

    def test_build_waits_for_the_pre_sync_record(self):
        needs = WORKFLOW["jobs"]["build"]["needs"]
        self.assertEqual(sorted(needs), ["before", "sync"])

    def test_paths_decide_the_build(self):
        self.assertFalse(MODULE.needs_build(["README.md", "iso/raw/Containerfile"]))
        self.assertTrue(MODULE.needs_build(["README.md", "Containerfile"]))
        self.assertFalse(MODULE.needs_build([]))

    def test_main_prints_the_decision(self):
        for stdin, expected in (("README.md\n", "build=false"),
                                ("README.md\nContainerfile\n", "build=true"),
                                ("", "build=false")):
            with self.subTest(stdin=stdin), \
                    mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                    mock.patch.object(sys, "stdout", io.StringIO()) as out:
                MODULE.main()
            self.assertEqual(out.getvalue().strip(), expected)


if __name__ == "__main__":
    unittest.main()
