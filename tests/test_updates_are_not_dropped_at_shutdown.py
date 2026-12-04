"""An ostree install must keep every update it stages.

Since #1129 the image's /boot is empty, as bootc lint requires. On the ostree
backend, ostree-system-generator bind-mounts /sysroot/boot on /boot; when
GRUB reports LoaderDevicePartUUID, systemd-gpt-auto-generator sees an empty
/boot and stacks the ESP automount (TimeoutIdleSec=120) over that bind. Once
it idles out, ostree-finalize-staged fails at shutdown and the staged
deployment is silently dropped. Measured on Karnataka on 2026-12-02 with
scripts/upgrade-lifecycle.py (#1821), testing-20261202-70c671d -> candidate, after
150 s idle:

    boot_b failed [staged-deployment-lost]
    ostree[3362]: error: Remounting /boot read-write: Invalid argument
    systemd[1]: ostree-finalize-staged.service: Failed with result 'exit-code'.

The fix is ostreedev/ostree#3690 (ostree 2026.7), which Utah now takes from
the factory (#1853). Until an upgrade-lifecycle run confirms it on an image
with 2026.7, Utah also keeps skipping the automount on ostree boots only.
Composefs boots rely on gpt-auto's /boot (see iso/raw's boot.automount.d), so
the condition must name the ostree= karg and nothing broader.
"""

from __future__ import annotations

import configparser
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DROPIN = ROOT / "system_files/shared/usr/lib/systemd/system/boot.automount.d/40-utah-ostree.conf"


class UpdatesAreNotDroppedAtShutdown(unittest.TestCase):
    def parsed(self) -> configparser.ConfigParser:
        parser = configparser.ConfigParser(strict=False, interpolation=None)
        parser.read_string(DROPIN.read_text(encoding="utf-8"))
        return parser

    def test_gpt_autos_boot_automount_is_skipped_on_ostree_boots(self):
        self.assertTrue(DROPIN.is_file(), f"{DROPIN} is missing")
        self.assertEqual(self.parsed().get("Unit", "ConditionKernelCommandLine"), "!ostree")

    def test_the_drop_in_does_nothing_else(self):
        # A mask or a broader condition would take /boot away from composefs
        # boots, which mount the ESP there through gpt-auto.
        parser = self.parsed()
        self.assertEqual(parser.sections(), ["Unit"])
        self.assertEqual(list(parser["Unit"]), ["conditionkernelcommandline"])
        unit_dir = DROPIN.parent.parent
        self.assertFalse((unit_dir / "boot.automount").exists(), "do not mask boot.automount")

    def test_the_contract_requires_it(self):
        contract = (ROOT / "contracts/bluefin-desktop.toml").read_text(encoding="utf-8")
        self.assertIn('"/usr/lib/systemd/system/boot.automount.d/40-utah-ostree.conf"', contract)

    def test_the_readme_workaround_is_for_ostree_installs_only(self):
        # A mask in /etc outlives every later image. On a composefs install it
        # would take away the gpt-auto /boot those boots mount the ESP on.
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        line = next(l for l in readme.splitlines() if "systemctl mask boot.automount" in l)
        self.assertIn("`ostree=`", line)
        self.assertIn("do not mask there", line)

    def test_it_says_when_to_delete_it(self):
        text = DROPIN.read_text(encoding="utf-8")
        self.assertIn("ostree 2026.7", text)
        self.assertIn("Delete this file once `just upgrade-lifecycle`", text)

    def test_ostree_comes_from_the_factory(self):
        manifest = tomllib.loads((ROOT / "packages/utah.toml").read_text(encoding="utf-8"))
        for name in ("ostree", "ostree-libs"):
            self.assertIn(name, manifest["parity"]["packages"])
            self.assertIn(name, manifest["factory"]["parity"])


if __name__ == "__main__":
    unittest.main()
