"""Offline tests for scripts/upgrade-lifecycle.py and its guest script.

The lifecycle exists because two update-only regressions shipped on
2026-12-02 that no fresh-install E2E could see: the /home bind mount
stranding /var/home paths on Anaconda layouts, and staged updates being
dropped at shutdown when gpt-auto put the ESP automount over ostree's /boot.
The runtime run needs root, KVM and two images; these tests use a fake
backend (as tunaOS's installed-lifecycle pilot tests do) and prove what the
harness promises without opening a disk:

* the stages run A -> B -> A in order, and cleanup always runs;
* a reboot that lands on any digest but the staged one is a failure of its
  own category, not a pass -- the silent-drop bug looked like a clean boot;
* after the first failure every later stage reports skipped, never passed;
* the guest's `check` really fails on a dangling path (run, not read).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("upgrade_lifecycle", ROOT / "scripts/upgrade-lifecycle.py")
assert SPEC and SPEC.loader
LC = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LC
SPEC.loader.exec_module(LC)
GUEST = ROOT / "iso/scripts/lived-in-home.sh"

A = "ghcr.io/projectbluefin/utah@sha256:" + "a" * 64
B = "ghcr.io/projectbluefin/utah@sha256:" + "b" * 64
DA, DB = "sha256:" + "a" * 64, "sha256:" + "b" * 64


class FakeBackend:
    """Plays a guest whose booted/staged state follows the commands it gets."""

    def __init__(self, *, drop_staged: bool = False, verify_fails_on: str = "",
                 boot_raises: bool = False):
        self.calls: list[str] = []
        self.booted, self.staged, self.rollback = DA, None, None
        self.drop_staged = drop_staged
        self.verify_fails_on = verify_fails_on
        self.boot_raises = boot_raises

    def prepare_disk(self, image):
        self.calls.append(f"prepare_disk {image}")

    def boot(self):
        self.calls.append("boot")
        if self.boot_raises:
            raise OSError("qemu-system-x86_64: not found")

    def wait_ready(self, timeout):
        self.calls.append("wait_ready")

    def upload(self, local, remote):
        self.calls.append(f"upload {remote}")

    def reboot(self, timeout):
        self.calls.append("reboot")
        if self.staged and not self.drop_staged:
            self.rollback, self.booted, self.staged = self.booted, self.staged, None
        self.staged = None if self.drop_staged else self.staged

    def cleanup(self, keep_disk):
        self.calls.append("cleanup")

    def run(self, command, timeout=900):
        self.calls.append(f"run {command}")
        if command == "bootc status --json":
            staged = {"image": {"imageDigest": self.staged}} if self.staged else None
            return 0, json.dumps({"status": {"booted": {"image": {"imageDigest": self.booted}},
                                             "staged": staged}})
        if command.startswith("bootc switch"):
            self.staged = DB
            return 0, "Queued for next boot"
        if command == "bootc rollback":
            self.staged = self.rollback
            return 0, "Next boot: rollback deployment"
        if command.endswith(" verify"):
            if self.verify_fails_on and self.booted == self.verify_fails_on:
                return 1, "FAIL bob dir /var/home/bob/Projects"
            return 0, "ok alice dir /home/alice/Projects"
        if command.startswith("journalctl"):
            return 0, "ostree: error: Remounting /boot read-write: Invalid argument"
        return 0, ""


def lifecycle(backend, tmp: Path) -> "LC.Lifecycle":
    config = LC.Config(image_a=A, image_b=B, workdir=tmp, evidence=tmp / "evidence.json")
    ticks = iter(range(10_000))
    return LC.Lifecycle(backend, config, clock=lambda: float(next(ticks)))


def statuses(evidence: dict) -> dict[str, str]:
    return {s["id"]: s["status"] for s in evidence["stages"]}


class AnUpdateKeepsALivedInMachineWorking(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)

    def test_every_stage_has_an_implementation(self):
        for stage in LC.STAGES:
            self.assertTrue(callable(getattr(LC.Lifecycle, stage, None)), stage)
        self.assertEqual(LC.STAGES[-1], "cleanup")

    def test_a_good_update_passes_a_to_b_to_a(self):
        backend = FakeBackend()
        evidence = lifecycle(backend, self.path).run()
        self.assertEqual(evidence["result"], "passed", evidence)
        self.assertEqual(set(statuses(evidence).values()), {"passed"})
        self.assertEqual(evidence["digests"], {"a": DA, "b": DB})
        order = [c.split(" ", 1)[1] if c.startswith("run bootc") else c for c in backend.calls
                 if c.startswith(("run bootc switch", "run bootc rollback", "reboot", "cleanup"))]
        self.assertEqual(order, ["reboot", "bootc switch " + B, "reboot", "bootc rollback",
                                 "reboot", "cleanup"])
        self.assertEqual(json.loads((self.path / "evidence.json").read_text()), evidence)

    def test_the_machine_idles_past_the_esp_automount_before_updating(self):
        # bootc-dev/bootc#2622 only fires once /boot's automount has expired;
        # a harness that updates straight after boot passed on a broken image.
        backend = FakeBackend()
        lifecycle(backend, self.path).run()
        sleep = next(i for i, c in enumerate(backend.calls) if c.startswith("run sleep "))
        switch = next(i for i, c in enumerate(backend.calls) if c.startswith("run bootc switch"))
        self.assertLess(sleep, switch)
        self.assertGreater(int(backend.calls[sleep].split()[-1]), 120)

    def test_the_seed_uses_the_anaconda_layout_by_default(self):
        backend = FakeBackend()
        lifecycle(backend, self.path).run()
        self.assertTrue(any("lived-in-home.sh seed --anaconda" in c for c in backend.calls))

    def test_an_update_dropped_at_shutdown_is_a_failure_not_a_clean_boot(self):
        backend = FakeBackend(drop_staged=True)
        evidence = lifecycle(backend, self.path).run()
        self.assertEqual(evidence["result"], "failed")
        self.assertEqual(evidence["category"], "staged-deployment-lost")
        s = statuses(evidence)
        self.assertEqual(s["boot_b"], "failed")
        for later in ("verify_b", "rollback", "boot_a2", "verify_a2"):
            self.assertEqual(s[later], "skipped", later)
        self.assertEqual(s["cleanup"], "passed")
        detail = next(x["detail"] for x in evidence["stages"] if x["id"] == "boot_b")
        self.assertIn("Remounting /boot read-write", detail)

    def test_a_dangling_home_path_on_b_fails_and_stops_the_run(self):
        backend = FakeBackend(verify_fails_on=DB)
        evidence = lifecycle(backend, self.path).run()
        self.assertEqual(evidence["category"], "home-paths")
        s = statuses(evidence)
        self.assertEqual((s["boot_b"], s["verify_b"], s["rollback"]), ("passed", "failed", "skipped"))
        self.assertEqual(backend.calls[-1], "cleanup")

    def test_an_infra_error_still_cleans_up(self):
        backend = FakeBackend(boot_raises=True)
        evidence = lifecycle(backend, self.path).run()
        self.assertEqual(evidence["category"], "infra")
        self.assertEqual(statuses(evidence)["seed"], "skipped")
        self.assertIn("cleanup", backend.calls)

    def test_images_must_be_pinned(self):
        self.assertEqual(LC.validate_image(A, "--image-a"), A)
        with self.assertRaises(LC.LifecycleFailure):
            LC.validate_image("ghcr.io/projectbluefin/utah:testing", "--image-a")
        with self.assertRaises(LC.LifecycleFailure):
            LC.validate_image(f"oci-archive:{self.path / 'missing.tar'}", "--image-b")
        archive = self.path / "b.oci.tar"
        archive.write_text("")
        self.assertEqual(LC.validate_image(f"oci-archive:{archive}", "--image-b"), f"oci-archive:{archive}")


class TheCiJobCannotFreezePromotion(unittest.TestCase):
    """Evidence-only means the step cannot fail the run; a gate means it can.

    scripts/e2e-infra-rerun.py retries a failed E2E only when every failed job
    matches an infra signature. A red evidence-only job never does, so it
    would switch off that retry for the real gates. The job is a gate now, so
    continue-on-error must stay off and promotion must wait for it.
    """

    def test_continue_on_error_exactly_while_it_is_not_a_gate(self):
        yaml = __import__("yaml")
        workflow = yaml.safe_load((ROOT / ".github/workflows/post-testing-e2e.yml").read_text())
        jobs = workflow["jobs"]
        needs = jobs["promote-to-testing"]["needs"]
        gate = "upgrade-lifecycle" in (needs if isinstance(needs, list) else [needs])
        step = next(s for s in jobs["upgrade-lifecycle"]["steps"] if s.get("id") == "lifecycle")
        self.assertEqual(bool(step.get("continue-on-error")), not gate)

    def test_it_gates_promotion(self):
        yaml = __import__("yaml")
        promote = yaml.safe_load((ROOT / ".github/workflows/post-testing-e2e.yml").read_text())["jobs"]["promote-to-testing"]
        self.assertIn("upgrade-lifecycle", promote["needs"])
        self.assertIn("needs.upgrade-lifecycle.result == 'success'", promote["if"])


    def test_the_job_outlives_its_steps(self):
        # A job-level timeout fails the job however continue-on-error is set.
        yaml = __import__("yaml")
        job = yaml.safe_load((ROOT / ".github/workflows/post-testing-e2e.yml").read_text())["jobs"]["upgrade-lifecycle"]
        steps = sum(int(s.get("timeout-minutes", 0)) for s in job["steps"])
        self.assertGreater(int(job["timeout-minutes"]), steps)


class TheGuestCheckReallyChecks(unittest.TestCase):
    """`lived-in-home.sh check` is run here, against a real tree."""

    def run_check(self, manifest: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "Projects").mkdir()
            (home / "file.txt").write_text("data")
            hello = home / "hello"
            hello.write_text("#!/bin/sh\necho lived-in-home.hello\n")
            hello.chmod(0o755)
            (home / "abs-link").symlink_to(home / "Projects")
            path = home / "manifest"
            user = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
            path.write_text(manifest.replace("@HOME@", str(home)).replace("@USER@", user))
            return subprocess.run(["bash", str(GUEST), "check", str(path)], capture_output=True,
                                  text=True, env={**os.environ, "HOME": str(home)})

    def test_resolving_paths_pass(self):
        result = self.run_check("@USER@\tdir\t@HOME@/Projects\n@USER@\tfile\t@HOME@/file.txt\n"
                                "@USER@\texec\t@HOME@/hello\n@USER@\tdir\t@HOME@/abs-link\n"
                                "@USER@\thome\t@HOME@\nsomeone-else\tdir\t/nonexistent\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("ok "), 5)

    def test_a_dangling_path_fails(self):
        result = self.run_check("@USER@\tdir\t@HOME@/Projects\n@USER@\tdir\t/var/home/nobody/Projects\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL", result.stdout)

    def test_a_wrong_program_fails_the_exec_check(self):
        result = self.run_check("@USER@\texec\t/bin/true\n")
        self.assertNotEqual(result.returncode, 0)

    def test_home_accepts_either_spelling_of_the_same_directory(self):
        # bob's passwd says /var/home/bob until the migration rewrites it; both
        # spellings name one directory, and the check must not care which.
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "var/home/me"
            real.mkdir(parents=True)
            (Path(tmp) / "home").symlink_to("var/home")
            user = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
            manifest = Path(tmp) / "manifest"
            manifest.write_text(f"{user}\thome\t{tmp}/home/me\n")
            ok = subprocess.run(["bash", str(GUEST), "check", str(manifest)], capture_output=True,
                                text=True, env={**os.environ, "HOME": str(real)})
            self.assertEqual(ok.returncode, 0, ok.stdout)
            (Path(tmp) / "other").mkdir()
            bad = subprocess.run(["bash", str(GUEST), "check", str(manifest)], capture_output=True,
                                 text=True, env={**os.environ, "HOME": f"{tmp}/other"})
            self.assertNotEqual(bad.returncode, 0)

    def test_the_guest_script_parses(self):
        subprocess.run(["bash", "-n", str(GUEST)], check=True)


if __name__ == "__main__":
    unittest.main()
