"""sync-selinux-store.sh must put the packaged policy modules into Hummingbird's store (#2313).

selinux-policy-targeted installs its modules under /var/lib/selinux, but
Hummingbird builds the policy from the store under /usr/lib/selinux
(store-root= in semanage.conf). Without the sync, upgrading the policy RPM
leaves the image enforcing the old modules: the 45.34 upgrade of #2309 left
every systemd 263 denial in place and failed the SELinux gate on every
desktop leg of Post-Testing E2E.

These drive the real script with a stub semodule. Its absolute paths are
pointed at a temporary tree, so the test never touches the host's policy.
"""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/sync-selinux-store.sh"
CONTAINERFILE = ROOT / "Containerfile"
CONF = "/etc/selinux/semanage.conf"
PACKAGED = "/var/lib/selinux/targeted/active/modules/100"


class SyncSelinuxStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.calls = self.tmp / "calls"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.conf = self.tmp / "semanage.conf"
        self.packaged = self.tmp / "var-lib-selinux/targeted/active/modules/100"
        self.store_root = self.tmp / "usr-lib-selinux"
        self.store = self.store_root / "targeted/active/modules/100"

        text = SCRIPT.read_text()
        self.assertIn(CONF, text)
        self.assertIn(PACKAGED, text)
        self.script = self.tmp / "sync-selinux-store.sh"
        self.script.write_text(text.replace(CONF, str(self.conf))
                               .replace(PACKAGED, str(self.packaged)))

        self.conf.write_text(f"module-store = direct\nstore-root = {self.store_root}\n")
        # The store holds the base image's policy: an old systemd module and
        # one the newer package dropped. A local module sits at priority 200.
        self.module(self.store, "systemd", "old")
        self.module(self.store, "dropped", "old")
        self.module(self.store_root / "targeted/active/modules/200", "flatpak", "local")
        self.module(self.packaged, "systemd", "new")
        self.module(self.packaged, "hostname", "new")
        self.stub("semodule", "")

    @staticmethod
    def module(base, name, content):
        path = base / name
        path.mkdir(parents=True)
        (path / "cil").write_text(content)

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >>"{self.calls}"\n{body}\n')
        path.chmod(0o755)

    def run_script(self):
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run(["bash", str(self.script)],
                              capture_output=True, text=True, env=env)

    def called(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_packaged_modules_replace_the_stale_store_and_rebuild(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.store / "systemd/cil").read_text(), "new")
        self.assertEqual((self.store / "hostname/cil").read_text(), "new")
        self.assertFalse((self.store / "dropped").exists())
        # -n: an image build has no selinuxfs, so the policy must not load.
        self.assertEqual(self.called(), ["semodule -n -B"])
        self.assertIn("Synced 2 packaged policy modules", result.stdout)

    def test_other_priorities_are_kept(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        local = self.store_root / "targeted/active/modules/200/flatpak/cil"
        self.assertEqual(local.read_text(), "local")

    def test_store_that_is_the_package_location_is_left_alone(self):
        # Where the store is where the package already put its modules
        # (the stock /var/lib/selinux), there is nothing to copy or rebuild.
        self.conf.write_text(f"store-root = {self.tmp / 'var-lib-selinux'}\n")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already in it", result.stdout)
        self.assertEqual(self.called(), [])
        self.assertEqual((self.packaged / "systemd/cil").read_text(), "new")

    def drop_packaged(self):
        """Remove the /var copy; rpm still lists its files and digests."""
        lines = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path}"
                 for path in sorted(self.packaged.rglob("cil"))]
        # Directories have an empty digest; other files are not modules.
        lines += [f"  {self.packaged}/systemd", f"{'0' * 64}  /etc/selinux/targeted/seusers"]
        shutil.rmtree(self.packaged)
        listing = self.tmp / "rpm-files"
        listing.write_text("\n".join(lines) + "\n")
        self.stub("rpm", f'cat "{listing}"')

    def test_missing_packaged_modules_fail_when_the_store_is_stale(self):
        self.drop_packaged()
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("selinux-policy-targeted did not install its modules", result.stderr)
        self.assertNotIn("semodule -n -B", self.called())
        self.assertEqual((self.store / "systemd/cil").read_text(), "old")

    def test_base_that_already_has_the_packaged_policy_passes(self):
        # Nothing to upgrade: the base image's store was built from this very
        # package, and the base ships without the /var copy.
        shutil.rmtree(self.store)
        shutil.copytree(self.packaged, self.store)
        self.drop_packaged()
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already holds", result.stdout)
        self.assertNotIn("semodule -n -B", self.called())

    def test_missing_packaged_modules_fail_when_the_store_has_an_extra_module(self):
        shutil.rmtree(self.store)
        shutil.copytree(self.packaged, self.store)
        self.module(self.store, "dropped", "old")
        self.drop_packaged()
        self.assertNotEqual(self.run_script().returncode, 0)

    def test_missing_packaged_modules_fail_when_rpm_lists_none(self):
        self.drop_packaged()
        self.stub("rpm", "")
        self.assertNotEqual(self.run_script().returncode, 0)

    def test_missing_store_fails(self):
        self.conf.write_text(f"store-root = {self.tmp / 'nowhere'}\n")
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("names a store with no targeted policy", result.stderr)
        self.assertEqual(self.called(), [])

    def test_rebuild_that_changes_the_module_set_fails(self):
        self.stub("semodule", f'rm -rf "{self.store}/hostname"')
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("would enforce a policy other than the packaged one", result.stderr)

    def test_containerfile_syncs_after_the_policy_upgrade(self):
        text = CONTAINERFILE.read_text()
        self.assertIn("sync-selinux-store.sh:utah-sync-selinux-store", text)
        self.assertRegex(text, r"scripts/sync-selinux-store\.sh \\")
        upgrade = re.search(r"upgrade \\\n\s+selinux-policy selinux-policy-targeted", text)
        self.assertIsNotNone(upgrade)
        sync = text.find("/usr/local/libexec/utah-sync-selinux-store &&", upgrade.end())
        labels = text.find("/usr/local/libexec/utah-fix-home-labels &&", upgrade.end())
        self.assertNotEqual(sync, -1)
        # Before the home-label rebuild and Utah's own modules, so both
        # compile against the packaged policy.
        self.assertLess(sync, labels)


if __name__ == "__main__":
    unittest.main()
