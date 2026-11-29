"""utah-secure-boot reports this machine's Secure Boot chain, and nothing else.

Utah ships no signing key of its own (2026-11-20 owner decision, projectbluefin/utah#1225):
shim and GRUB are Fedora's, and the kernel, signed systemd-boot and module
signing are taken upstream (#1379, #1380, #1381). The `ujust` commands that
wore Dakota's key names were placeholders that told users to enroll a key Utah
does not have. They now read firmware and boot state instead, and the report
must stay readable and exit 0 on the machine Utah ships today: Secure Boot off,
Fedora's GRUB, an unsigned rebuilt kernel, no out-of-tree modules signed.

These tests drive the real script. Every absolute path it reads is under
UTAH_ROOT, so a fixture tree stands in for /sys, /boot and /proc, and the
firmware tools (mokutil, bootctl, lsmod, modinfo, cryptsetup,
systemd-cryptenroll) are stubs on PATH. The reseal tests are the reason the
guards exist: it wipes the only TPM2 keyslot on an encrypted disk, so each
guard that refuses before touching the disk is asserted above the happy path.
"""

import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/secure-boot.sh"

SECURE_BOOT_VARIABLE = "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
LOADER_INFO_VARIABLE = "LoaderInfo-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"

# The tools the script itself shells out to. The firmware-facing ones are
# mocked per test; these are the real ones, so the report is produced by the
# code under test rather than by the fixture.
REAL_TOOLS = ("bash", "cat", "cut", "grep", "head", "od", "python3", "sed",
              "tail", "tr")


def pe_image(signed: bool) -> bytes:
    """A minimal PE32+ image, the shape Fedora's kernel has (the EFI stub).

    A signed one carries a certificate table, which is entry 4 of the
    optional header's data directories.
    """
    data = bytearray(1024)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x40)
    data[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<H", data, 0x44, 0x8664)          # Machine: x86-64
    struct.pack_into("<H", data, 0x44 + 16, 0xF0)       # SizeOfOptionalHeader
    optional = 0x44 + 20
    struct.pack_into("<H", data, optional, 0x20B)       # PE32+
    security = optional + 0x70 + 4 * 8                  # certificate table
    struct.pack_into("<I", data, security, 0x400 if signed else 0)
    struct.pack_into("<I", data, security + 4, 0x180 if signed else 0)
    return bytes(data)


class SecureBootTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "root"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for path in ("sys/firmware/efi/efivars", "sys/kernel/security", "boot", "proc"):
            (self.root / path).mkdir(parents=True)
        for name in REAL_TOOLS:
            (self.bin / name).symlink_to(shutil.which(name))
        self.log = self.tmp / "calls"
        self.env = dict(os.environ, PATH=str(self.bin),
                        UTAH_ROOT=str(self.root), CALLS=str(self.log))
        self.kernel_release = "7.3.5-200.1.utah1.fc44"
        self.mock("uname", f'echo {self.kernel_release}')
        # Everything not asked for by a test says "nothing to report", the way
        # a Secure-Boot-off VM with no out-of-tree module does.
        self.mock("mokutil", 'echo "SecureBoot disabled"')
        self.mock("bootctl", "exit 1")
        self.mock("lsmod", 'echo "Module Size Used by"')
        self.mock("modinfo", "exit 1")
        self.write_lockdown("none")
        self.write_cmdline("BOOT_IMAGE=/vmlinuz ro root=/dev/mapper/luks-test")

    # --- fixture helpers ---------------------------------------------------

    def mock(self, name, body):
        path = self.bin / name
        path.unlink(missing_ok=True)
        path.write_text("#!/usr/bin/bash\n" + body + "\n")
        path.chmod(0o755)

    def calls(self):
        return self.log.read_text() if self.log.exists() else ""

    def write_kernel(self, signed: bool, release: str | None = None, boot: bool = False):
        release = release or self.kernel_release
        if boot:
            image = self.root / "boot" / f"vmlinuz-{release}"
        else:
            # bootc deploys the kernel it boots from /usr/lib/modules/<release>/vmlinuz;
            # an installed system's /boot is its own partition and carries no
            # vmlinuz-<release> name.
            image = self.root / "usr/lib/modules" / release / "vmlinuz"
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(pe_image(signed))

    def mock_findmnt(self, mounts):
        """mounts: mountpoint -> source, as `findmnt -nvo SOURCE <mountpoint>` answers.

        A mountpoint the script does not ask about prints nothing (findmnt
        exits 1), so the fixture cannot make one branch stand in for another.
        """
        lines = ["#!/usr/bin/bash"]
        for target, source in mounts.items():
            lines.append(f'if [[ "${{@: -1}}" == "{target}" ]]; then echo "{source}"; exit 0; fi')
        lines.append("exit 1")
        self.mock("findmnt", "\n".join(lines))

    def write_secure_boot_variable(self, value: int):
        (self.root / "sys/firmware/efi/efivars" / SECURE_BOOT_VARIABLE).write_bytes(
            b"\x06\x00\x00\x00" + bytes([value]))

    def write_loader_info(self, name: str):
        (self.root / "sys/firmware/efi/efivars" / LOADER_INFO_VARIABLE).write_bytes(
            b"\x06\x00\x00\x00" + name.encode("utf-16-le") + b"\x00\x00")

    def write_lockdown(self, state: str):
        (self.root / "sys/kernel/security/lockdown").write_text(
            f"[none] integrity confidentiality\n" if state == "none"
            else f"none [{state}] confidentiality\n")

    def write_cmdline(self, line: str):
        (self.root / "proc/cmdline").write_text(line + "\n")

    def set_loaded(self, *names):
        body = "\n".join(f'echo "{name} 1234 0"' for name in names)
        self.mock("lsmod", 'echo "Module Size Used by"\n' + body)

    def set_modules(self, modules):
        """modules: name -> (path, signer or ""). In-tree paths stay unlisted."""
        lines = ["#!/usr/bin/bash"]
        for name, (path, signer) in modules.items():
            lines.append(f'if [[ "$1" == "-n" && "$2" == "{name}" ]]; then echo "{path}"; exit 0; fi')
            lines.append(f'if [[ "$1" == "-F" && "$2" == "signer" && "$3" == "{path}" ]]; '
                         f'then printf "%s\\n" "{signer}"; exit 0; fi')
        lines.append("exit 1")
        self.mock("modinfo", "\n".join(lines))

    def run_script(self, *args):
        return subprocess.run([str(SCRIPT), *args], env=self.env, text=True,
                              capture_output=True)

    # --- status ------------------------------------------------------------

    def test_status_on_a_secure_boot_off_machine(self):
        """The machine Utah installs today: Secure Boot off, GRUB, unsigned kernel."""
        self.write_loader_info("GRUB 2.12")
        self.write_kernel(signed=False)

        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Firmware:    Secure Boot disabled", result.stdout)
        self.assertIn("Boot loader: GRUB 2.12", result.stdout)
        self.assertIn("is unsigned", result.stdout)
        self.assertIn("Lockdown:    none, no lockdown=", result.stdout)
        self.assertIn("Modules:     no out-of-tree modules loaded", result.stdout)
        self.assertIn("there is nothing here to enroll", result.stdout)
        self.assertEqual(self.calls(), "", "status must not run a privileged command")

    def test_status_reports_the_boot_loader_bootctl_saw_before_the_efi_variable(self):
        self.mock("bootctl", 'echo "System:"\necho "Current Boot Loader:"\n'
                             'echo "      Product: GRUB 2.12"\necho "     Features: x"')
        self.write_loader_info("systemd-boot 261")
        self.write_kernel(signed=False)

        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Boot loader: GRUB 2.12", result.stdout)
        self.assertNotIn("systemd-boot 261", result.stdout)

    def test_status_reports_a_signed_kernel_and_what_signed_each_module(self):
        self.mock("mokutil", 'echo "SecureBoot enabled"')
        self.write_kernel(signed=True)
        self.write_lockdown("integrity")
        self.write_cmdline("BOOT_IMAGE=/vmlinuz lockdown=integrity")
        self.set_loaded("ext4", "nvidia", "v4l2loopback")
        self.set_modules({
            "ext4": (f"/lib/modules/{self.kernel_release}/kernel/fs/ext4/ext4.ko.xz", ""),
            "nvidia": (f"/lib/modules/{self.kernel_release}/extra/nvidia.ko.xz",
                       "Fedora kernel signing key"),
            "v4l2loopback": (f"/lib/modules/{self.kernel_release}/extra/v4l2loopback.ko.xz", ""),
        })

        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Firmware:    Secure Boot enabled", result.stdout)
        self.assertIn("is signed", result.stdout)
        self.assertIn("Lockdown:    integrity, from lockdown=integrity", result.stdout)
        self.assertIn("Modules:     2 out-of-tree loaded", result.stdout)
        self.assertIn("nvidia: Fedora kernel signing key", result.stdout)
        self.assertIn("v4l2loopback: unsigned", result.stdout)
        self.assertNotIn("ext4: ", result.stdout,
                         "in-tree modules are signed with the kernel image")

    def test_status_does_not_claim_uefi_when_it_was_not_booted_through_it(self):
        shutil.rmtree(self.root / "sys/firmware/efi")
        self.mock("mokutil", 'echo "EFI variables are not supported on this system."')

        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not checked (not booted through UEFI", result.stdout)
        self.assertIn("Boot loader: unknown (not booted through UEFI)", result.stdout)

    def test_status_falls_back_to_the_secure_boot_variable_without_mokutil(self):
        (self.bin / "mokutil").unlink()
        self.write_secure_boot_variable(1)

        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Secure Boot enabled (from the SecureBoot EFI variable)", result.stdout)

    def test_status_says_so_when_the_kernel_image_is_not_readable(self):
        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no kernel image for", result.stdout)

    def test_status_reads_the_kernel_bootc_deploys_from_usr_lib_modules(self):
        """The installed layout: bootc deploys /usr/lib/modules/<release>/vmlinuz."""
        self.write_kernel(signed=True)

        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"usr/lib/modules/{self.kernel_release}/vmlinuz is signed",
                      result.stdout)

    def test_status_falls_back_to_the_boot_kernel_outside_a_bootc_deployment(self):
        self.write_kernel(signed=False, boot=True)

        result = self.run_script("status")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"boot/vmlinuz-{self.kernel_release} is unsigned", result.stdout)

    def test_status_reports_setup_mode(self):
        self.mock("mokutil", 'echo "SecureBoot enabled"\necho "Platform is in Setup Mode"')

        result = self.run_script("status")

        self.assertIn("Secure Boot enabled, setup mode (no platform key enrolled)", result.stdout)

    def test_unknown_subcommand_is_a_usage_error(self):
        result = self.run_script("enroll")

        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    # --- check-anticheat ---------------------------------------------------

    def test_anticheat_names_each_missing_piece_on_a_secure_boot_off_machine(self):
        result = self.run_script("anticheat")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("does not meet them yet", result.stdout)
        self.assertIn("Secure Boot is off", result.stdout)
        self.assertIn("Kernel lockdown is not active", result.stdout)
        self.assertEqual(self.calls(), "", "check-anticheat must not run a privileged command")

    def test_anticheat_passes_when_secure_boot_and_lockdown_are_on(self):
        self.mock("mokutil", 'echo "SecureBoot enabled"')
        self.write_lockdown("integrity")
        self.write_cmdline("BOOT_IMAGE=/vmlinuz lockdown=integrity")

        result = self.run_script("anticheat")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("meets both requirements", result.stdout)
        self.assertNotIn("does not meet", result.stdout)

    def test_anticheat_does_not_promise_a_check_it_could_not_read(self):
        self.mock("mokutil", 'exit 1')

        result = self.run_script("anticheat")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Secure Boot state could not be read", result.stdout)

    # --- reseal-tpm-unlock -------------------------------------------------

    def setup_luks_root(self, luks_type="LUKS2", tpm=True, tokens="systemd-tpm2"):
        # An installed Utah system: / is the composefs mount and the encrypted
        # filesystem sits under /sysroot (iso/raw/raw_e2e.py reads it there).
        self.mock_findmnt({"/sysroot": "/dev/mapper/luks-test", "/": "composefs"})
        self.mock("sudo", 'echo "sudo $*" >> "$CALLS"\nexec "$@"')
        self.mock("cryptsetup",
                  f'if [[ "$1" == "status" ]]; then\n'
                  f'  echo "{luks_type} volume"\n'
                  '  echo "  type:    ' + luks_type + '"\n'
                  '  echo "  device:  /dev/vda4"\n'
                  '  exit 0\nfi\n'
                  'if [[ "$1" == "luksDump" ]]; then\n'
                  f'  echo "{tokens}"\n  exit 0\nfi\nexit 1')
        self.mock("systemd-cryptenroll", 'echo "cryptenroll $*" >> "$CALLS"')
        self.mock("gum", 'echo "confirm" >> "$CALLS"; exit 0')
        if tpm:
            (self.root / "sys/class/tpm/tpm0").mkdir(parents=True)

    def test_reseal_leaves_an_unencrypted_root_alone(self):
        self.mock_findmnt({"/sysroot": "/dev/vda3", "/": "composefs"})

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not an unlocked LUKS volume", result.stdout)
        self.assertNotIn("cryptenroll", self.calls())

    def test_reseal_leaves_a_root_that_is_not_a_block_device_alone(self):
        # A live session's overlay: no /sysroot mount and no LUKS keyslot.
        self.mock_findmnt({"/": "overlay"})

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not on a block device", result.stdout)
        self.assertNotIn("cryptenroll", self.calls())

    def test_reseal_reads_the_encrypted_root_from_sysroot_on_a_composefs_install(self):
        """The composefs install this command exists for: / is composefs, /sysroot is LUKS."""
        self.setup_luks_root()

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TPM2 keyslot of /dev/vda4 resealed to PCR 7", result.stdout)
        self.assertIn("cryptenroll", self.calls())

    def test_reseal_falls_back_to_slash_when_there_is_no_sysroot(self):
        self.setup_luks_root()
        self.mock_findmnt({"/": "/dev/mapper/luks-test"})

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TPM2 keyslot of /dev/vda4 resealed to PCR 7", result.stdout)

    def test_reseal_leaves_a_luks1_root_alone(self):
        self.setup_luks_root(luks_type="LUKS1")

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("is not LUKS2", result.stdout)
        self.assertNotIn("cryptenroll", self.calls())

    def test_reseal_without_a_tpm_explains_there_is_no_keyslot(self):
        self.setup_luks_root(tpm=False)

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No TPM 2.0 was found", result.stdout)
        self.assertNotIn("cryptenroll", self.calls())

    def test_reseal_uses_the_installer_pcr_policy_after_confirmation(self):
        self.setup_luks_root()

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TPM2 keyslot of /dev/vda4 resealed to PCR 7", result.stdout)
        self.assertIn("recovery key", result.stdout)
        self.assertIn("systemd-cryptenroll --wipe-slot=tpm2 --tpm2-device=auto "
                      "--tpm2-pcrs=7 /dev/vda4", self.calls())

    def test_reseal_does_nothing_when_the_confirmation_is_declined(self):
        self.setup_luks_root()
        self.mock("gum", 'echo "confirm" >> "$CALLS"; exit 1')

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Left the TPM2 keyslot alone", result.stdout)
        self.assertNotIn("cryptenroll", self.calls())

    def test_reseal_warns_when_the_new_keyslot_cannot_be_seen(self):
        self.setup_luks_root(tokens="systemd-recovery")

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 1)
        self.assertIn("Do not reboot without the recovery key", result.stderr)

    def test_reseal_does_not_claim_the_slot_was_wiped_when_enrollment_fails(self):
        """cryptenroll wipes the old slot only after enrolling, so a failure says so."""
        self.setup_luks_root()
        self.mock("systemd-cryptenroll",
                  'echo "enroll $*" >> "$CALLS"\necho "Failed to prepare TPM2 enrollment" >&2\nexit 1')

        result = self.run_script("reseal")

        self.assertEqual(result.returncode, 1)
        self.assertIn("systemd-cryptenroll failed", result.stderr)
        self.assertIn("luksDump", result.stderr)
        self.assertIn("recovery key", result.stderr)
        self.assertNotIn("keyslot is gone", result.stderr)


if __name__ == "__main__":
    unittest.main()
