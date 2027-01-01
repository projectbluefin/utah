"""Dakota's zswap and /var/swap/swapfile swap, adapted to Utah (#1224).

Dakota fronts a disk-backed swapfile with zswap instead of zram
(elements/bluefin/zswap-config.bst, swapfile.bst). Utah copies the files and
adds the two pieces Dakota does not need: the zstd module in the initramfs
(Hummingbird builds it as a module) and the swapfile_t SELinux label.
"""
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "system_files/shared"
UNITS = SHARED / "usr/lib/systemd/system"


class ZswapSwapfileTests(unittest.TestCase):
    def test_kargs_match_dakota(self):
        kargs = tomllib.loads((SHARED / "usr/lib/bootc/kargs.d/20-zswap.toml").read_text())
        self.assertEqual(kargs["kargs"], [
            "zswap.enabled=1",
            "zswap.compressor=zstd",
            "zswap.max_pool_percent=20",
            "zswap.shrinker_enabled=1",
        ])

    def test_sysctls_match_dakota(self):
        lines = [line for line in (SHARED / "usr/lib/sysctl.d/60-zswap.conf").read_text().splitlines()
                 if line and not line.startswith("#")]
        self.assertEqual(lines, [
            "vm.swappiness = 100",
            "vm.watermark_scale_factor = 200",
            "vm.watermark_boost_factor = 0",
        ])

    def test_swap_unit_is_wanted_statically(self):
        # Presets only apply on first boot; Dakota's static wants link reaches
        # machines installed before the swapfile shipped.
        link = UNITS / "swap.target.wants/var-swap-swapfile.swap"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "../var-swap-swapfile.swap")
        swap = (UNITS / "var-swap-swapfile.swap").read_text()
        self.assertIn("What=/var/swap/swapfile", swap)
        self.assertIn("Requires=bluefin-swapfile-init.service", swap)
        self.assertIn("ConditionPathExists=/var/swap/swapfile", swap)
        init = (UNITS / "bluefin-swapfile-init.service").read_text()
        self.assertIn("ExecStart=/usr/libexec/bluefin-swapfile-init", init)
        self.assertIn("DefaultDependencies=no", init)

    def test_init_script_is_executable_and_labels_the_file(self):
        script = SHARED / "usr/libexec/bluefin-swapfile-init"
        self.assertTrue(os.access(script, os.X_OK))
        text = script.read_text()
        # Label before the data lands; the inode keeps it through dd and mkswap.
        self.assertLess(text.index('restorecon "${SWAPFILE}"'), text.index("dd if=/dev/zero"))

    def run_init(self, existing_type: str | None = None, *, mem_mib: int = 8192,
                 free_mib: int = 1048576, fstype: str = "btrfs", failing: str = ""):
        """Run the script on a made-up machine; return its result, the swapfile and the writes.

        existing_type: what blkid reports for a swapfile already there; None for no file.
        failing: the command that runs out of disk, "dd" or "mkswap".
        The swapfile is returned as (content, mode), or None when there is none.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            swapdir = root / "swap"
            swapdir.mkdir()
            swapfile = swapdir / "swapfile"
            if existing_type is not None:
                swapfile.write_text("old")
            meminfo = root / "meminfo"
            meminfo.write_text(f"MemTotal: {mem_mib * 1024} kB\n")
            stubs = root / "bin"
            stubs.mkdir()
            log = root / "calls"
            log.touch()
            for name, body in {
                "blkid": f"echo '{existing_type or ''}'; [ -n '{existing_type or ''}' ]",
                "stat": f'case "$3" in %T) echo {fstype} ;; %a) echo {free_mib} ;; *) echo 1048576 ;; esac',
                "selinuxenabled": "exit 1",
                "chattr": "exit 0",
                "dd": f"for a; do case $a in count=*) echo dd $a >>'{log}' ;; esac; done; echo new >'{swapfile}'",
                "mkswap": f"echo mkswap >>'{log}'",
            }.items():
                stub = stubs / name
                stub.write_text(f"#!/bin/sh\n{body}\n" + ("exit 1\n" if name == failing else ""))
                stub.chmod(0o755)
            text = (SHARED / "usr/libexec/bluefin-swapfile-init").read_text()
            for old, replacement in (("SWAPDIR=/var/swap\n", f"SWAPDIR='{swapdir}'\n"),
                                     (" /proc/meminfo)", f" '{meminfo}')")):
                self.assertIn(old, text)
                text = text.replace(old, replacement)
            script = root / "init"
            script.write_text(text)
            result = subprocess.run(["sh", str(script)], capture_output=True, text=True,
                                    env={**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}"})
            found = ((swapfile.read_text().strip(), swapfile.stat().st_mode & 0o777)
                     if swapfile.exists() else None)
            return result, found, log.read_text().splitlines()

    def test_finished_swapfile_is_kept(self):
        result, swapfile, writes = self.run_init("swap")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((swapfile[0], writes), ("old", []))

    def test_swapfile_cut_off_by_a_power_loss_is_created_again(self):
        result, swapfile, writes = self.run_init("")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((swapfile[0], writes), ("new", ["dd count=4096", "mkswap"]))

    def test_new_swapfile_is_private_and_half_of_memory_up_to_8_gib(self):
        for mem_mib, size_mib in ((8192, 4096), (65536, 8192)):
            with self.subTest(mem_mib=mem_mib):
                result, swapfile, writes = self.run_init(mem_mib=mem_mib)
                self.assertEqual(result.returncode, 0, result.stderr)
                # Swapped-out memory can hold secrets: only root may read it.
                self.assertEqual(swapfile, ("new", 0o600))
                self.assertEqual(writes, [f"dd count={size_mib}", "mkswap"])

    def test_nearly_full_disk_is_left_alone(self):
        # 8 GiB of memory asks for a 4096 MiB swapfile plus the 1 GiB margin.
        result, swapfile, writes = self.run_init(free_mib=5119)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("5119 MiB free on /var, need 5120 MiB; skipping", result.stdout)
        self.assertEqual((swapfile, writes), (None, []))
        self.assertEqual(self.run_init(free_mib=5120)[2], ["dd count=4096", "mkswap"])

    def test_filesystem_that_cannot_hold_swap_is_skipped(self):
        for fstype in ("xfs", "btrfs", "ext2/ext3"):
            with self.subTest(fstype=fstype):
                self.assertEqual(self.run_init(fstype=fstype)[2], ["dd count=4096", "mkswap"])
        result, swapfile, writes = self.run_init(fstype="overlayfs")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("overlayfs does not support swapfiles; skipping", result.stdout)
        self.assertEqual((swapfile, writes), (None, []))

    def test_failed_write_leaves_no_partial_swapfile(self):
        for failing in ("dd", "mkswap"):
            with self.subTest(failing=failing):
                result, swapfile, _ = self.run_init(failing=failing)
                self.assertNotEqual(result.returncode, 0)
                self.assertIsNone(swapfile)

    def test_selinux_module_labels_the_swapfile(self):
        cil = (SHARED / "usr/share/selinux/packages/utah-swapfile.cil").read_text()
        self.assertIn('(filecon "/var/swap/swapfile" file (system_u object_r swapfile_t', cil)
        services = (ROOT / "scripts/configure-services.sh").read_text()
        self.assertIn("semodule -n -i /usr/share/selinux/packages/utah-swapfile.cil", services)
        self.assertIn("matchpathcon /var/swap/swapfile", services)

    def test_zram_is_gone(self):
        for manifest in ("base.toml", "utah.toml"):
            data = tomllib.loads((ROOT / "packages" / manifest).read_text())
            names = {pkg for section in data.values() if isinstance(section, dict)
                     for pkg in section.get("packages", [])}
            self.assertNotIn("zram-generator", names, manifest)
            self.assertNotIn("zram-generator-defaults", names, manifest)

    def test_contract_asserts_the_swap_files(self):
        contract = tomllib.loads((ROOT / "contracts/bluefin-desktop.toml").read_text())
        files = contract["configuration"]["files"]
        for path in ("/usr/lib/bootc/kargs.d/20-zswap.toml",
                     "/usr/lib/sysctl.d/60-zswap.conf",
                     "/usr/lib/dracut/dracut.conf.d/50-utah-zswap-zstd.conf",
                     "/usr/lib/systemd/system/swap.target.wants/var-swap-swapfile.swap",
                     "/usr/share/selinux/packages/utah-swapfile.cil"):
            self.assertIn(path, files)


if __name__ == "__main__":
    unittest.main()
