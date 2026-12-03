"""An ostree install must keep every update it stages.

Since #1129 the image's /boot is empty, as bootc lint requires. On the ostree
backend, gpt-auto's ESP automount (TimeoutIdleSec=120) used to stack over
ostree's /boot bind, and ostree-finalize-staged then failed at shutdown with
"Remounting /boot read-write: Invalid argument", silently dropping the staged
deployment (bootc-dev/bootc#2622). ostree 2026.7 fixes it (ostreedev/ostree#3690).
Utah takes ostree from the factory (#1853) and no longer carries a
boot.automount drop-in.
"""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DROPIN = ROOT / "system_files/shared/usr/lib/systemd/system/boot.automount.d/40-utah-ostree.conf"


class UpdatesAreNotDroppedAtShutdown(unittest.TestCase):
    def manifest(self) -> dict:
        return tomllib.loads((ROOT / "packages/utah.toml").read_text(encoding="utf-8"))

    def test_the_boot_automount_drop_in_is_gone(self):
        self.assertFalse(DROPIN.exists(), "ostree 2026.7 makes this drop-in unnecessary")
        contract = (ROOT / "contracts/bluefin-desktop.toml").read_text(encoding="utf-8")
        self.assertNotIn("40-utah-ostree.conf", contract)

    def test_ostree_comes_from_the_factory(self):
        manifest = self.manifest()
        for name in ("ostree", "ostree-libs"):
            self.assertIn(name, manifest["parity"]["packages"])
            self.assertIn(name, manifest["factory"]["parity"])

    def test_the_readme_has_no_dropped_update_workaround(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("systemctl mask boot.automount", readme)


if __name__ == "__main__":
    unittest.main()
