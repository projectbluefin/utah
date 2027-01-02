import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify-module-signatures.sh"


class VerifyModuleSignaturesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "root"
        (self.root / "usr/lib/modules/6.1").mkdir(parents=True)
        self.tools = Path(self.tmp.name) / "bin"
        self.tools.mkdir()
        self.modinfo = self.tools / "modinfo"
        self.env = {**os.environ, "PATH": f"{self.tools}:{os.environ['PATH']}"}

    def add_module(self, name="example.ko"):
        module = self.root / "usr/lib/modules/6.1" / name
        module.write_bytes(b"module")
        return module

    def run_script(self):
        return subprocess.run(
            ["bash", str(SCRIPT), str(self.root)],
            capture_output=True,
            text=True,
            env=self.env,
        )

    def test_signed_modules_pass(self):
        module = self.add_module()
        self.modinfo.write_text(
            f'#!/bin/sh\n[ "$3" = "{module}" ] && printf "Fedora\\n"\n'
        )
        self.modinfo.chmod(0o755)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsigned_module_fails(self):
        module = self.add_module("unsigned.ko.xz")
        self.modinfo.write_text("#!/bin/sh\nexit 0\n")
        self.modinfo.chmod(0o755)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unsigned kernel module: /usr/lib/modules/6.1/unsigned.ko.xz", result.stderr)

    def test_empty_module_tree_fails(self):
        self.modinfo.write_text("#!/bin/sh\nprintf 'unused\\n'\n")
        self.modinfo.chmod(0o755)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("No kernel modules found", result.stderr)


class LockdownBuildJobTests(unittest.TestCase):
    """Only build_lockdown runs the signature check on a real image."""

    def setUp(self):
        self.jobs = yaml.safe_load((ROOT / ".github/workflows/build.yml").read_text())["jobs"]
        self.job = self.jobs["build_lockdown"]

    def test_it_builds_main_with_lockdown_on_pull_requests_only(self):
        self.assertTrue(self.job["if"].startswith("github.event_name == 'pull_request' &&"))
        build = next(s for s in self.job["steps"] if "build-ghcr" in s.get("run", ""))
        self.assertEqual(build["env"]["KERNEL_LOCKDOWN"], "true")
        self.assertIn("just build-ghcr utah testing main", build["run"])

    def test_it_cannot_publish(self):
        self.assertEqual(self.job["permissions"], {"contents": "read", "packages": "read"})

    def test_a_failed_lockdown_build_withholds_the_required_check(self):
        main = self.jobs["build_main"]
        self.assertIn("build_lockdown", main["needs"])
        self.assertIn(
            "&& (needs.build_lockdown.result == 'success' || needs.build_lockdown.result == 'skipped') &&",
            main["if"],
        )

    def test_lockdown_stays_off_by_default(self):
        self.assertIn("\nARG KERNEL_LOCKDOWN=false\n", (ROOT / "Containerfile").read_text())
        self.assertIn('KERNEL_LOCKDOWN="${KERNEL_LOCKDOWN:-false}"', (ROOT / "Justfile").read_text())

    def test_every_watched_path_exists(self):
        step = next(s for s in self.jobs["contract"]["steps"] if s.get("id") == "lockdown")
        paths = step["run"].split(" -- ", 1)[1].split(')"', 1)[0].replace("\\", " ").split()
        self.assertIn("system_files/lockdown", paths)
        for path in paths:
            self.assertTrue((ROOT / path).exists(), path)


if __name__ == "__main__":
    unittest.main()
