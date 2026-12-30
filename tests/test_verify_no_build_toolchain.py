"""The shipped image must not carry the build-only extension toolchain.

`configure-services.sh` removes dbus-devel, glib2-devel, meson and sassc
(and exits 1 if any remains) in the middle of the build, but packages are
installed after it: the NVIDIA/OGC/v4l2loopback flavor step. The measured
image in utah#2104 finding 2 shipped all four anyway, and nothing after
the removal re-checked the rpmdb. This drives the end-of-build guard
`scripts/verify-no-build-toolchain.sh` against fixture rpmdb listings
(one installed package name per line, the `rpm -qa --queryformat
'%{NAME}\\n'` shape the guard consumes through RPMDB_LIST_FILE), for a
listing carrying meson and for a clean one.

The guard lives in a dedicated script rather than inside
verify-rpm-contract.py because that verifier also runs in the main
package transaction, before configure-services.sh has removed the
toolchain the extension build still needs; a forbidden-package check
there would fail every correct build unless it were made opt-in on the
second call only.
"""
import os
import re
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/verify-no-build-toolchain.sh"
CONTAINERFILE = ROOT / "Containerfile"
CONFIGURE_SERVICES = ROOT / "scripts/configure-services.sh"

FORBIDDEN = ("dbus-devel", "glib2-devel", "meson", "sassc")


class VerifyNoBuildToolchainTests(unittest.TestCase):
    def run_guard(self, installed):
        """installed: iterable of package names in the fixture rpmdb listing."""
        with tempfile.TemporaryDirectory() as tmp:
            listing = Path(tmp) / "rpmdb.txt"
            listing.write_text("".join(f"{name}\n" for name in installed))
            env = dict(os.environ, RPMDB_LIST_FILE=str(listing))
            return subprocess.run(
                ["bash", str(SCRIPT)], capture_output=True, text=True, env=env
            )

    def test_a_listing_carrying_meson_fails_and_names_it(self):
        result = self.run_guard(["bash", "meson", "glib2"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("meson", result.stderr)
        self.assertIn("build toolchain", result.stderr)

    def test_each_forbidden_package_fails_on_its_own(self):
        for pkg in FORBIDDEN:
            with self.subTest(pkg=pkg):
                result = self.run_guard([pkg])
                self.assertNotEqual(result.returncode, 0, pkg)
                self.assertIn(pkg, result.stderr)

    def test_a_clean_listing_passes(self):
        result = self.run_guard(["bash", "glib2", "filesystem", "unzip"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no build toolchain", result.stdout)

    def test_retained_toolchain_does_not_trip_the_guard(self):
        # unzip ships to users (it is in [parity] as well as [build]) and
        # make/gcc/gcc-c++ back Homebrew native compilation; only the
        # four packages configure-services.sh removes are forbidden.
        result = self.run_guard(["unzip", "make", "gcc", "gcc-c++"])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_names_merely_containing_a_forbidden_name_pass(self):
        # Exact package names only: meson-srpm-macros is closure residue
        # configure-services.sh already autoremoves with meson, and a
        # substring match would also condemn unrelated packages.
        result = self.run_guard(["meson-srpm-macros", "dbus-devel-extra", "sassc2"])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_empty_listing_passes(self):
        result = self.run_guard([])
        self.assertEqual(result.returncode, 0, result.stderr)


class ForbiddenListSyncTests(unittest.TestCase):
    """The guard's list must not drift from what configure-services removes."""

    def guard_list(self):
        text = SCRIPT.read_text()
        match = re.search(r"FORBIDDEN=\(([^)]*)\)", text)
        self.assertIsNotNone(match, "verify-no-build-toolchain.sh must spell out FORBIDDEN=(...)")
        return tuple(match.group(1).split())

    def test_matches_the_configure_services_removal_list(self):
        removed = (
            CONFIGURE_SERVICES.read_text()
            .split("$DNF", 1)[1]
            .split("for pkg in", 1)[0]
            .split()
        )
        # The quoted "$DNF" -y remove line, minus its own flag words.
        removed = [
            w.strip('"') for w in removed
            if w.strip('"') not in ('-y', 'remove', '')
        ]
        self.assertEqual(self.guard_list(), tuple(removed))

    def test_matches_the_build_manifest_minus_unzip(self):
        build = tomllib.loads((ROOT / "packages/utah.toml").read_text())["build"]["packages"]
        self.assertEqual(set(self.guard_list()), set(build) - {"unzip"})
        self.assertNotIn("unzip", self.guard_list())


class ContainerfileWiringTests(unittest.TestCase):
    def setUp(self):
        self.text = CONTAINERFILE.read_text()

    def test_the_script_is_staged_installed_and_called(self):
        self.assertIn("scripts/verify-no-build-toolchain.sh", self.text)
        self.assertIn(
            "verify-no-build-toolchain.sh:utah-verify-no-build-toolchain", self.text
        )
        self.assertIn("/usr/local/libexec/utah-verify-no-build-toolchain", self.text)

    def test_the_call_is_after_the_last_install_and_before_clean_stage(self):
        # The flavor RUN (OGC/NVIDIA/v4l2loopback) is the last step that
        # installs anything, regenerate-initramfs follows it, and
        # clean-stage removes the utah-* helpers -- so the assertion
        # belongs in the final RUN, before clean-stage, exactly where
        # fix-home-labels --check already runs for the same reason.
        regenerate = self.text.index("utah-regenerate-initramfs &&")
        guard = self.text.index("/usr/local/libexec/utah-verify-no-build-toolchain")
        clean = self.text.index("/usr/local/libexec/utah-clean-stage")
        self.assertGreater(guard, regenerate)
        self.assertLess(guard, clean)


if __name__ == "__main__":
    unittest.main()
