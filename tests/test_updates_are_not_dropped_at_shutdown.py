"""An ostree install must keep every update it stages.

Since #1129 the image's /boot is empty, as bootc lint requires. On the ostree
backend, ostree-system-generator bind-mounts /sysroot/boot on /boot; when
GRUB reports LoaderDevicePartUUID, systemd-gpt-auto-generator sees an empty
/boot and stacks the ESP automount (TimeoutIdleSec=120) over that bind.
Before ostree 2026.7, once it idled out, ostree-finalize-staged failed at
shutdown and the staged deployment was silently dropped. Measured on
Karnataka on 2026-12-02 with scripts/upgrade-lifecycle.py,
testing-20261202-70c671d -> candidate, after 150 s idle:

    boot_b failed [staged-deployment-lost]
    ostree[3362]: error: Remounting /boot read-write: Invalid argument
    systemd[1]: ostree-finalize-staged.service: Failed with result 'exit-code'.

ostreedev/ostree#3690 (ostree 2026.7) finalizes through the boot fd instead.
With it, the same 150 s-idle lifecycle passed on an image with no
boot.automount drop-in (#1853), so the #1823 stopgap was removed. Hummingbird
now publishes ostree 2026.8, so Utah no longer takes ostree from the factory
and upgrades ostree and ostree-libs directly from Hummingbird until the pinned
os-minimal base ships >= 2026.7. Composefs boots mount the ESP through
gpt-auto's /boot, so nothing may mask or condition boot.automount.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTAINERFILE = ROOT / "Containerfile"
UNIT_DIRS = [
    ROOT / "system_files/shared/usr/lib/systemd/system",
    ROOT / "system_files/shared/etc/systemd/system",
]


class UpdatesAreNotDroppedAtShutdown(unittest.TestCase):
    def test_ostree_comes_from_hummingbird_not_the_factory(self):
        # Hummingbird now publishes ostree 2026.8, so the factory override is
        # gone from packages/utah.toml and Containerfile upgrades ostree and
        # ostree-libs from Hummingbird so the pinned os-minimal base's 2026.4
        # does not return.
        manifest = tomllib.loads((ROOT / "packages/utah.toml").read_text(encoding="utf-8"))
        for name in ("ostree", "ostree-libs"):
            self.assertNotIn(name, manifest["parity"]["packages"])
            self.assertNotIn(name, manifest["factory"]["parity"])

        text = CONTAINERFILE.read_text(encoding="utf-8")
        install = text.index("/usr/local/libexec/utah-install-packages")
        verify = text.index("/usr/local/libexec/utah-verify-rpm-contract", install)
        upgrade = re.search(
            r"--repo=public-hummingbird-x86_64-rpms --best upgrade \\\n\s+ostree ostree-libs\b",
            text,
        )
        self.assertIsNotNone(upgrade, "Containerfile must upgrade ostree and ostree-libs from Hummingbird")
        self.assertGreater(upgrade.start(), install)
        self.assertLess(upgrade.end(), verify)

        # dnf upgrade exits 0 with "Nothing to do" if the repo ever stops
        # offering >= 2026.7, so Containerfile must fail the build unless
        # rpm reports ostree >= 2026.7.
        guard = re.search(
            r'OSTREE_VER="\$\(rpm -q --qf \'%\{VERSION\}\' ostree\)" && \\\n'
            r'\s+printf \'%s\\n\' 2026\.7 "\$OSTREE_VER" \| sort -VC\b',
            text,
        )
        self.assertIsNotNone(guard, "Containerfile must enforce ostree >= 2026.7 after the upgrade")
        self.assertGreater(guard.start(), upgrade.end())
        self.assertLess(guard.end(), verify)

        for version, expected_ok in (
            ("2026.4", False),
            ("", False),
            ("2026.7", True),
            ("2026.8", True),
            ("2026.10", True),
        ):
            result = subprocess.run(
                ["sort", "-VC"],
                input=f"2026.7\n{version}\n",
                text=True,
                capture_output=True,
            )
            self.assertEqual(
                result.returncode == 0,
                expected_ok,
                f"sort -VC for ostree {version!r}: rc={result.returncode}",
            )

    def test_nothing_masks_or_conditions_boot_automount(self):
        # Composefs boots mount the ESP on /boot through gpt-auto. A mask or
        # drop-in here would take it away from them.
        for unit_dir in UNIT_DIRS:
            self.assertFalse((unit_dir / "boot.automount").exists(), f"{unit_dir}/boot.automount")
            self.assertFalse((unit_dir / "boot.automount.d").exists(), f"{unit_dir}/boot.automount.d")

    def test_the_readme_workaround_is_for_ostree_installs_only(self):
        # Users still on testing-20261202 need the one-time mask to update
        # off it. A mask in /etc outlives every later image, so it must stay
        # scoped to ostree installs and say how to undo it.
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        line = next(l for l in readme.splitlines() if "systemctl mask boot.automount" in l)
        self.assertIn("`ostree=`", line)
        self.assertIn("do not mask there", line)
        self.assertIn("systemctl unmask boot.automount", line)


if __name__ == "__main__":
    unittest.main()
