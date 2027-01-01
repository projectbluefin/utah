"""The required checks' checkouts retry transient failures from extension hosts."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
BUILD = yaml.safe_load((ROOT / ".github/workflows/build.yml").read_text())
QUEUE = yaml.safe_load((ROOT / ".github/workflows/merge-queue.yml").read_text())
SCRIPT_PATH = ROOT / ".github/scripts/update-submodules-with-retry.sh"
SCRIPT = SCRIPT_PATH.read_text()
JUSTFILE = (ROOT / "Justfile").read_text()


class ContractSubmoduleCheckoutTests(unittest.TestCase):
    def test_checkout_defers_submodules_to_retry_step(self):
        steps = BUILD["jobs"]["contract"]["steps"]
        checkout = next(step for step in steps if step.get("name") == "Checkout")
        self.assertFalse(checkout["with"]["submodules"])
        retry = next(step for step in steps if step.get("name") == "Checkout submodules with retry")
        self.assertEqual(retry["run"], "bash .github/scripts/update-submodules-with-retry.sh --force")
        self.assertIn(
            'bash .github/scripts/update-submodules-with-retry.sh --force', JUSTFILE
        )
        self.assertIn(
            'bash .github/scripts/update-submodules-with-retry.sh\n', JUSTFILE
        )

    def test_queue_image_build_defers_submodules_to_retry_step(self):
        steps = QUEUE["jobs"]["image"]["steps"]
        names = [step.get("name") for step in steps]
        checkout = steps[names.index("Checkout")]
        self.assertFalse(checkout["with"]["submodules"])
        retry = names.index("Checkout submodules with retry")
        self.assertEqual(
            steps[retry]["run"], "bash .github/scripts/update-submodules-with-retry.sh --force"
        )
        self.assertLess(names.index("Checkout"), retry)
        self.assertLess(retry, names.index("Build the image locally, publishing nothing"))

    def test_retry_script_serializes_and_retries_submodule_fetches(self):
        self.assertIn("max_attempts=5", SCRIPT)
        self.assertIn("submodule.fetchJobs=1", SCRIPT)
        self.assertIn("submodule update --init --recursive", SCRIPT)
        self.assertIn("sleep \"$delay\"", SCRIPT)
        self.assertIn("force=(--force)", SCRIPT)
        self.assertIn("usage: $0 [--force]", SCRIPT)

    def check_retry_fills_interrupted_submodules(self, *args):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env.update(
                GIT_CONFIG_NOSYSTEM="1",
                GIT_CONFIG_GLOBAL=os.devnull,
                GIT_ALLOW_PROTOCOL="file",
                GIT_AUTHOR_NAME="Test",
                GIT_AUTHOR_EMAIL="test@example.com",
                GIT_COMMITTER_NAME="Test",
                GIT_COMMITTER_EMAIL="test@example.com",
            )

            def git(cwd, *args, check=True):
                return subprocess.run(
                    ["git", *args], cwd=cwd, env=env, check=check, capture_output=True
                )

            names = ("a", "c", "d", "e", "f", "g", "b")
            for name in (*names, "parent"):
                (root / name).mkdir()
                git(root / name, "init", "-q")
            for name in names:
                (root / name / "content").write_text(name)
                git(root / name, "add", "content")
                git(root / name, "commit", "-qm", "initial")
                git(root / "parent", "submodule", "add", "-q", str(root / name), name)
            git(root / "parent", "commit", "-qam", "add submodules")
            git(root, "clone", "-q", str(root / "parent"), "checkout")
            checkout = root / "checkout"
            modules = checkout / ".gitmodules"
            original = modules.read_text()
            modules.write_text(original.replace(str(root / "b"), str(root / "missing")))
            failed = git(checkout, "submodule", "update", "--init", "--recursive", check=False)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse((checkout / "a" / "content").exists())
            git(checkout, "config", "submodule.b.url", str(root / "b"))
            modules.write_text(original)

            done = subprocess.run(
                ["bash", str(SCRIPT_PATH), *args],
                cwd=checkout,
                env=env,
                check=True,
                capture_output=True,
            )
            # More interrupted submodules than attempts; none may cost a retry.
            self.assertNotIn(b"retrying", done.stderr)
            for name in names:
                self.assertEqual((checkout / name / "content").read_text(), name)
                git(checkout / name, "diff", "--exit-code", "HEAD")
            if not args:
                (checkout / "a" / "content").write_text("local edit")
                subprocess.run(
                    ["bash", str(SCRIPT_PATH)],
                    cwd=checkout,
                    env=env,
                    check=True,
                    capture_output=True,
                )
                self.assertEqual((checkout / "a" / "content").read_text(), "local edit")

    def test_unforced_retry_fills_interrupted_submodules(self):
        self.check_retry_fills_interrupted_submodules()

    def test_forced_retry_fills_interrupted_submodules(self):
        self.check_retry_fills_interrupted_submodules("--force")


if __name__ == "__main__":
    unittest.main()
