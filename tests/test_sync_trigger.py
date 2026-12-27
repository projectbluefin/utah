"""sync-main-to-testing syncs every push but rebuilds only for image changes."""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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

GH_STUB = """#!/usr/bin/env bash
set -e
for arg in "$@"; do
  case "$arg" in
    *commits/testing*)
      if [ "${GH_FAIL_COMMITS:-0}" = 1 ]; then exit 1; fi
      printf '%s\\n' "${GH_SHA:-abc123}"
      exit 0
      ;;
    *compare*)
      if [ "${GH_FAIL_COMPARE:-0}" = 1 ]; then exit 1; fi
      printf '%s' "${GH_COMPARE_JSON:-}"
      exit 0
      ;;
  esac
done
exit 1
"""


def step_run(job, needle):
    return next(step["run"] for step in WORKFLOW["jobs"][job]["steps"]
                if needle in step.get("run", ""))


BEFORE_RUN = step_run("before", "commits/testing")
DECIDE_RUN = step_run("build", "EVENT")


def output_value(text, key):
    for line in text.splitlines():
        if line.startswith(key + "="):
            return line[len(key) + 1:]
    raise AssertionError(f"no {key}= in GITHUB_OUTPUT:\n{text}")


class SyncFallbackTests(unittest.TestCase):
    """The workflow must fail open: an unreadable decision rebuilds."""

    def run_step(self, script, env, extra_binaries=None):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            (repo / "scripts").mkdir(parents=True)
            (repo / "scripts" / "sync_needs_build.py").symlink_to(SCRIPT)
            bin_dir = base / "bin"
            bin_dir.mkdir()
            (bin_dir / "gh").write_text(GH_STUB)
            for name, body in (extra_binaries or {}).items():
                (bin_dir / name).write_text(body)
            for binary in bin_dir.iterdir():
                binary.chmod(0o755)
            output = base / "output"
            output.touch()
            merged = {
                **os.environ,
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "GITHUB_OUTPUT": str(output),
                "REPOSITORY": "projectbluefin/utah",
            }
            merged.update(env)
            result = subprocess.run(["bash", "-e", "-c", script], cwd=repo,
                                    env=merged, capture_output=True, text=True)
            return result, output.read_text()

    def test_failed_pre_sync_lookup_records_empty_sha(self):
        result, output = self.run_step(BEFORE_RUN, {"GH_FAIL_COMMITS": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "sha"), "")
        self.assertIn("could not read testing", result.stdout)

    def test_unknown_pre_sync_sha_builds(self):
        result, output = self.run_step(
            DECIDE_RUN, {"EVENT": "push", "BEFORE": "", "GH_FAIL_COMPARE": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "build"), "true")

    def test_failed_compare_builds(self):
        result, output = self.run_step(
            DECIDE_RUN, {"EVENT": "push", "BEFORE": "abc123", "GH_FAIL_COMPARE": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "build"), "true")

    def test_unreadable_compare_builds(self):
        result, output = self.run_step(
            DECIDE_RUN,
            {"EVENT": "push", "BEFORE": "abc123", "GH_COMPARE_JSON": "not json"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "build"), "true")

    def test_truncated_compare_builds(self):
        files = [{"filename": "README.md"}] * 300
        result, output = self.run_step(
            DECIDE_RUN,
            {"EVENT": "push", "BEFORE": "abc123",
             "GH_COMPARE_JSON": json.dumps({"files": files})})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "build"), "true")

    def test_helper_failure_builds(self):
        result, output = self.run_step(
            DECIDE_RUN,
            {"EVENT": "push", "BEFORE": "abc123",
             "GH_COMPARE_JSON": json.dumps({"files": [{"filename": "README.md"}]})},
            extra_binaries={"python3": "#!/usr/bin/env bash\nexit 1\n"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "build"), "true")

    def test_docs_only_push_skips_the_build(self):
        result, output = self.run_step(
            DECIDE_RUN,
            {"EVENT": "push", "BEFORE": "abc123",
             "GH_COMPARE_JSON": json.dumps({"files": [{"filename": "README.md"},
                                                       {"filename": "docs/skills/ci-workflows.md"}]})})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "build"), "false")

    def test_image_push_builds(self):
        result, output = self.run_step(
            DECIDE_RUN,
            {"EVENT": "push", "BEFORE": "abc123",
             "GH_COMPARE_JSON": json.dumps({"files": [{"filename": "README.md"},
                                                       {"filename": "Containerfile"}]})})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output_value(output, "build"), "true")

    def test_compare_helper_fails_open(self):
        cases = {
            "unreadable": "not json",
            "missing files": json.dumps({}),
            "truncated": json.dumps({"files": [{"filename": "README.md"}] * 300}),
            "docs only": json.dumps({"files": [{"filename": "README.md"}]}),
            "image": json.dumps({"files": [{"filename": "Containerfile"}]}),
        }
        expected = {"unreadable": True, "missing files": True, "truncated": True,
                    "docs only": False, "image": True}
        with tempfile.TemporaryDirectory() as tmp:
            for name, payload in cases.items():
                with self.subTest(name):
                    compare = Path(tmp) / "compare.json"
                    compare.write_text(payload)
                    self.assertEqual(MODULE.from_compare(str(compare)), expected[name])
        self.assertTrue(MODULE.from_compare(str(Path(tmp) / "missing.json")))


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
                     ".claude/settings.json", ".claude/skills/kernel-cache/SKILL.md",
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
                MODULE.main([])
            self.assertEqual(out.getvalue().strip(), expected)


if __name__ == "__main__":
    unittest.main()
