"""The boot gates kept from the fisherman harness: fastfetch OCR and OGC kernel config."""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

from test_iso_ci import ROOT


class FastfetchOcrGateTests(unittest.TestCase):
    """The gate runs against tesseract output, which drops and mangles glyphs."""

    GATE = ROOT / "iso/scripts/fastfetch-ocr-match.sh"

    # Verbatim from _temp/utah-luks-e2e/fastfetch-ocr.txt in the
    # iso-diagnostics-utah artifact of run 35374557822, whose screenshot showed
    # fastfetch but which the previous gate rejected.
    REAL_TRANSCRIPT = """TAH-E2E-FASTFETCH
[utahtest@utah-luks-test ~]$

utah: testing-20260918-2216657 &
Utah (Version: testing-20260918-2216657)
Linux 7.1.8-100.fc43.x86_64

2 mins

KVM/QEMU Standard PC (Q35 + ICH9, 2009) (pc-q35-10.2)
GNOME 51.beta
Mutter (Wayland)
"""

    # Verbatim excerpt from fastfetch-ocr.txt in the iso-diagnostics-utah-nvidia
    # artifact of run 36769782907. Tesseract substituted inside the sentinel
    # fragment itself ("E2E" read as "£26") while reading the "-FASTFETCH"
    # suffix and the whole fastfetch body cleanly -- the same misread failed
    # four consecutive flavors and runs (#375), and identical sentinel pixels
    # read clean the rest of the time.
    SUBSTITUTED_TRANSCRIPT = """\\‘uran-£26-FASTFETCH
[utahtest@utah-luks-test ~]$

Utah (Version: testing-20260930-9f3baa2)
Linux 7.2.7-200.fc44.x86_64

GNOME 51.0
Mutter (Wayland)
"""

    # Verbatim excerpt from fastfetch-ocr.txt in the iso-diagnostics-utah-nvidia
    # artifact of run 44741850768: the kernel line came back garbled. The
    # screenshot showed all of fastfetch.
    GARBLED_KERNEL_TRANSCRIPT = """ujust bluefin-c
brey
ujust
+ DReport an issue
+ B Documentation h
UTAH-E2E-FASTFETCH
[utahtest@utah-luk
FriNov 20 1:52PM
Q Typeto search
utahtest@utah-luks-test:~
» Bluefin (Version:
> Linu 200.1.utah1.fc4:
Forged on Nov 20 2026
KVM/QEMU Standard PC (Q35 + ICH9
» GNOME 51.1
» Mutter (Wa
» bash
» ghostty 1.3.2-HEAD-+ef7edc4
"""

    # Verbatim excerpt from fastfetch-ocr.txt in the
    # iso-diagnostics-utah-nvidia-gaming artifact of run 44719832822: no
    # kernel line at all, on a screenshot that showed "Linux 7.1.8-ogc1".
    MISSING_KERNEL_TRANSCRIPT = """UTAH-E2E-FASTFETCH
[utahtest@utah-luks-test ~
Forged on Nov
KVM/QEMU
AMD EPYC 7763 64-Core (2) @ 2.
» GNOME 51.1
» Mutter (Wa
» ghostty 1.
» 44 (Flatpa
"""

    # Verbatim from fastfetch-ocr.txt in the iso-diagnostics-utah-nvidia artifact
    # of run 45636142672: the kernel line is garbled and no desktop, terminal or
    # shell field was read. The screenshot showed all of fastfetch.
    TRUNCATED_BODY_TRANSCRIPT = """ujust bluefin-c
brey
ujust
+ DReport an issue
+ B Documentation h
UTAH-E2E-FASTFETCH
[utahtest@utah-luk
Wed Nov 25 3:35PM
Q Type to search
utahtest@utah-luks-test:~
Enable terminal bling
Manage command line packages
Report an issue to the contri
> uti
> Bluefin (Version: testing-
> Linu 200.1.utah1.fc4:
nin
Forged on Nov 25 2026
KVM/QEMU Standard PC (Q35 + ICH9,
Intel(R) Xeon(R) 6973P-C (2) @ 2
troll
60
e95e91)
109) (pe
GHz
2
” oO
"""

    # Two reads of one screenshot, 14-first-boot-fastfetch.png in the
    # image-installer-utah-nvidia artifact of run 48075493839, which shows all
    # of fastfetch and the UTAH-E2E-FASTFETCH line under its colour blocks
    # (#1979). Excerpts, lines kept in order. The default read (--psm 3, what
    # the harness logged) has no sentinel line at all; --psm 6 reads it.
    DEFAULT_MODE_TRANSCRIPT = """UTAH-E2E-TERMINAL -DONE
bash-5.3$

Tue Dec 8 10:25 AM

: Bluefin (Version: testing-20261208-1a3ef8d) x86_64

: KVM/QEMU Standard PC (Q35 + ICH9, 2009) (pc-q35-10.2)
: Linux 7.3.5-200.1.utah1. fc44.x86_64
: 4 mins
: 11 (brew), 2 (brew-cask), 38 (flatpak), 1539 (xpm)
: bash 5.3.20
: 1920x1080 in 22", 75 Hz
: GNOME 51.2
: Mutter (Wayland)
"""
    BLOCK_MODE_TRANSCRIPT = """: Bluefin (Version: testing-20261208-1la3ef8d) x86_64
: KVM/QEMU Standard PC (Q35 + ICH9, 2009) (pc-q35-10.2)
widddl:. : Linux 7.3.5-200.1.utah1. fc44.x86_64
OWMKOOXMWd : 4 mins
. OMMKxdd: -MMMkddc . : Mutter (Wayland)
Ss : en_US.UTF-8
~ Ww. on onl
= GUTAH-E2E-
> vig UTAH-E2E-FASTFETCH
UTAH-E2E-TERMINAL -DONE A
bash-5.3$
"""

    def matches(self, transcript):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fastfetch-ocr.txt"
            path.write_text(transcript)
            return subprocess.run(["bash", str(self.GATE), str(path)]).returncode == 0

    def test_accepts_the_transcript_that_previously_failed_a_good_screenshot(self):
        self.assertTrue(self.matches(self.REAL_TRANSCRIPT))

    def test_accepts_a_clean_transcript_with_readable_field_labels(self):
        self.assertTrue(self.matches("UTAH-E2E-FASTFETCH\nKernel: 7.1.8-100.fc43.x86_64\n"))

    def test_rejects_a_desktop_with_no_terminal_on_it(self):
        self.assertFalse(self.matches("Activities\nSep 18  19:04\nutahtest\n"))

    def test_rejects_the_sentinel_without_any_fastfetch_body(self):
        self.assertFalse(self.matches("UTAH-E2E-FASTFETCH\n[utahtest@utah-luks-test ~]$\n"))

    def test_rejects_fastfetch_body_without_the_sentinel(self):
        self.assertFalse(self.matches("Kernel: 7.1.8-100.fc43.x86_64\nGNOME 51.beta\n"))

    def test_accepts_transcript_with_substituted_sentinel_fragment(self):
        self.assertTrue(self.matches(self.SUBSTITUTED_TRANSCRIPT))

    def test_accepts_the_sentinel_with_a_garbled_kernel_line(self):
        self.assertTrue(self.matches(self.GARBLED_KERNEL_TRANSCRIPT))

    def test_accepts_the_sentinel_with_no_kernel_line(self):
        self.assertTrue(self.matches(self.MISSING_KERNEL_TRANSCRIPT))

    def test_accepts_the_sentinel_with_only_the_hardware_block(self):
        self.assertTrue(self.matches(self.TRUNCATED_BODY_TRANSCRIPT))

    def test_the_default_read_that_dropped_the_sentinel_line_is_rejected(self):
        # Why the harness reads in more than one mode: this read alone cannot
        # tell the screenshot from a fastfetch that failed before its sentinel.
        self.assertFalse(self.matches(self.DEFAULT_MODE_TRANSCRIPT))

    def test_the_block_mode_read_of_the_same_screenshot_is_accepted(self):
        self.assertTrue(self.matches(self.BLOCK_MODE_TRANSCRIPT))

    def test_the_harness_reads_each_shot_in_default_block_and_sparse_modes(self):
        # The block-mode read above is what accepts the screenshot; dropping
        # --psm 6 from the harness would bring the #1979 false failure back.
        spec = importlib.util.spec_from_file_location("raw_e2e", ROOT / "iso/raw/raw_e2e.py")
        raw_e2e = importlib.util.module_from_spec(spec)
        sys.modules["raw_e2e"] = raw_e2e
        spec.loader.exec_module(raw_e2e)
        self.assertEqual(raw_e2e.FASTFETCH_OCR_MODES,
                         ((), ("--psm", "6"), ("--psm", "11")))

    def test_rejects_suffix_with_kernel_but_no_second_body_token(self):
        self.assertFalse(self.matches(
            "uran-£26-FASTFETCH\nLinux 7.2.7-200.fc44.x86_64\n2 mins\n"))

    def test_rejects_suffix_with_body_but_no_kernel_token(self):
        self.assertFalse(self.matches(
            "uran-£26-FASTFETCH\nGNOME 51.0\nMutter (Wayland)\n"))

    def test_rejects_an_empty_or_missing_transcript(self):
        self.assertFalse(self.matches(""))
        self.assertFalse(
            subprocess.run(["bash", str(self.GATE), "/nonexistent/ocr.txt"]).returncode == 0)


class OgcKernelConfigGateTests(unittest.TestCase):
    """The OGC kernel must be rejected if it cannot mount Utah's root filesystem.

    Utah installs to btrfs on LUKS, and x86_64_defconfig has no BTRFS_FS -- I
    checked upstream's own defconfig, where DM_CRYPT is likewise absent and
    VFAT_FS is present. The gaming flavors therefore formatted a root volume and
    then failed to mount it, in run 35432516418:

        mkfs.btrfs -f -L root /dev/mapper/fisherman-root       (ok)
        mount -t btrfs /dev/mapper/fisherman-root /mnt/...
        mount: unknown filesystem type 'btrfs'

    A full kernel build is the only complete proof, and it takes 45 minutes. The
    gate itself is a shell function, so its contract can be tested in
    milliseconds: it must reject a config missing any required symbol, and name
    the one it rejected.
    """

    SCRIPT = ROOT / "scripts/install-ogc-kernel.sh"

    def gate(self, config_body: str) -> subprocess.CompletedProcess:
        """Run the real required_config/verify_config against a fake .config."""
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / ".config"
            config.write_text(config_body)
            harness = f"""
            set -uo pipefail
            eval "$(sed -n '/^required_config=(/,/)$/p' {self.SCRIPT})"
            eval "$(sed -n '/^verify_config() {{/,/^}}/p' {self.SCRIPT})"
            verify_config "{config}"
            """
            return subprocess.run(["bash", "-c", harness],
                                  capture_output=True, text=True)

    def required_symbols(self) -> list[str]:
        block = self.SCRIPT.read_text().split("required_config=(", 1)[1]
        block = block.split(")", 1)[0]
        return block.split()

    def test_btrfs_is_required(self):
        self.assertIn("BTRFS_FS", self.required_symbols())

    def test_flatpak_user_namespaces_and_tailscale_tun_are_required(self):
        symbols = self.required_symbols()
        for symbol in ("USER_NS", "TUN"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                body = "".join(f"CONFIG_{item}=y\n" for item in symbols
                               if item != symbol)
                result = self.gate(body)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"missing CONFIG_{symbol}", result.stderr)

    def test_uinput_is_required_for_testsuite_key_combos(self):
        # smoke-b "Settings closes cleanly via Ctrl+Q" errors on the gaming
        # flavors because the OGC guest has no /dev/uinput even after
        # `modprobe uinput` (#741). The gate must reject a config without it.
        symbols = self.required_symbols()
        self.assertIn("INPUT_UINPUT", symbols)
        body = "".join(f"CONFIG_{s}=y\n" for s in symbols
                       if s != "INPUT_UINPUT")
        result = self.gate(body)
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing CONFIG_INPUT_UINPUT", result.stderr)
        self.assertRegex(
            self.SCRIPT.read_text(), r"--module INPUT_UINPUT(?:\s|$)")

    def test_the_tpm_drivers_are_required_and_built_in(self):
        # Without them the gaming kernel sees no TPM 2.0: gnome-setup asks for
        # a passphrase and TPM2 unlock cannot work (hanthor/utah run
        # 45742479307). Built in, so the initrd needs no module for it.
        symbols = self.required_symbols()
        for symbol in ("TCG_TPM", "TCG_TIS", "TCG_CRB"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                self.assertRegex(self.SCRIPT.read_text(), rf"--enable {symbol}(?:\s|$)")

    def test_guest_vsock_is_required_and_built_in(self):
        # The E2E harnesses reach the live session over AF_VSOCK (#1508); on a
        # kernel without it the gaming legs never get SSH (run 45858480299).
        symbols = self.required_symbols()
        for symbol in ("VSOCKETS", "VIRTIO_VSOCKETS"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                self.assertRegex(self.SCRIPT.read_text(), rf"--enable {symbol}(?:\s|$)")

    def test_the_firewall_backend_is_required(self):
        # firewalld loads its rules through nf_tables. Without it the daemon
        # exits 0 soon after boot and the gaming flavors have no firewall.
        symbols = self.required_symbols()
        for symbol in ("NF_TABLES", "NF_TABLES_INET", "NFT_CT", "NFT_FIB_INET",
                       "NFT_REJECT_INET", "NFT_LOG", "NFT_LIMIT", "NFT_NAT",
                       "NFT_MASQ", "NFT_REDIR", "NFT_COMPAT",
                       "NF_CONNTRACK_NETBIOS_NS"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                # NFT_REJECT_INET has no prompt; it follows NFT_REJECT.
                asked = symbol.removesuffix("_INET") if symbol == "NFT_REJECT_INET" else symbol
                self.assertRegex(self.SCRIPT.read_text(),
                                 rf"--(?:enable|module) {asked}(?:\s|$)")
                body = "".join(f"CONFIG_{s}=m\n" for s in symbols if s != symbol)
                result = self.gate(body)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"missing CONFIG_{symbol}", result.stderr)

    def test_the_tftp_helper_is_required_for_vm_networking(self):
        # libvirt's firewalld zone lists the tftp service, which asks for the
        # tftp conntrack helper (#2454). Kconfig hides it without
        # NETFILTER_ADVANCED.
        symbols = self.required_symbols()
        script = self.SCRIPT.read_text()
        self.assertIn("NF_CONNTRACK_TFTP", symbols)
        self.assertRegex(script, r"--enable NETFILTER_ADVANCED(?:\s|$)")
        self.assertRegex(script, r"--module NF_CONNTRACK_TFTP(?:\s|$)")

    def test_the_bridge_is_required_for_vm_networking(self):
        # libvirt's default network is a Linux bridge (#2454).
        self.assertIn("BRIDGE", self.required_symbols())
        self.assertRegex(self.SCRIPT.read_text(),
                         r"--module BRIDGE(?:\s|$)")

    def test_the_dhcp_checksum_rule_is_required_for_vm_networking(self):
        # libvirt's nftables backend runs tc with these when a network starts.
        symbols = self.required_symbols()
        script = self.SCRIPT.read_text()
        for symbol in ("NET_SCH_HTB", "NET_CLS_U32", "NET_ACT_CSUM"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                self.assertRegex(script, rf"--module {symbol}(?:\s|$)")

    def test_kvm_is_required_for_accelerated_virtual_machines(self):
        symbols = self.required_symbols()
        script = self.SCRIPT.read_text()
        for symbol in ("KVM", "KVM_INTEL", "KVM_AMD"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                self.assertRegex(script, rf"--module {symbol}(?:\s|$)")

    def test_netfilter_advanced_keeps_the_options_it_would_drop(self):
        # These are on only through `default ... if NETFILTER_ADVANCED=n`, so
        # olddefconfig drops any that is not asked for by name.
        symbols = self.required_symbols()
        script = self.SCRIPT.read_text()
        for symbol in ("NETFILTER_XT_MARK", "NETFILTER_XT_MATCH_ADDRTYPE",
                       "NETFILTER_XT_TARGET_CONNSECMARK",
                       "NETFILTER_XT_TARGET_LOG",
                       "NETFILTER_XT_TARGET_MASQUERADE", "NF_CONNTRACK_SECMARK",
                       "NF_LOG_ARP", "NF_LOG_IPV4", "NF_LOG_IPV6",
                       "NF_LOG_SYSLOG", "IP_NF_TARGET_REJECT",
                       "IP6_NF_TARGET_REJECT"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                self.assertRegex(script, rf"--(?:enable|module) {symbol}(?:\s|$)")

    def test_zswap_and_zstd_are_required_for_the_zswap_kargs(self):
        # kargs.d/20-zswap.toml ships on every image (#1224); without these the
        # gaming kernel ignores zswap.* and the swapfile runs uncompressed.
        symbols = self.required_symbols()
        for symbol in ("ZSWAP", "CRYPTO_ZSTD"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                body = "".join(f"CONFIG_{s}=y\n" for s in symbols if s != symbol)
                result = self.gate(body)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"missing CONFIG_{symbol}", result.stderr)
        self.assertIn("--enable ZSWAP --enable CRYPTO_ZSTD", self.SCRIPT.read_text())

    def test_a_config_missing_btrfs_is_rejected_by_name(self):
        body = "".join(f"CONFIG_{s}=y\n" for s in self.required_symbols()
                       if s != "BTRFS_FS")
        result = self.gate(body)
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing CONFIG_BTRFS_FS", result.stderr)

    def test_a_complete_config_passes(self):
        body = "".join(f"CONFIG_{s}=y\n" for s in self.required_symbols())
        self.assertEqual(self.gate(body).returncode, 0, self.gate(body).stderr)

    def test_a_module_satisfies_the_gate_as_well_as_builtin(self):
        # BTRFS_FS is enabled with --module, so =m has to count.
        body = "".join(f"CONFIG_{s}=m\n" for s in self.required_symbols())
        self.assertEqual(self.gate(body).returncode, 0, self.gate(body).stderr)

    def test_every_required_symbol_is_actually_checked(self):
        # A symbol in the list that verify_config never looks at would be
        # documentation pretending to be a gate.
        for symbol in self.required_symbols():
            with self.subTest(symbol=symbol):
                body = "".join(f"CONFIG_{s}=y\n" for s in self.required_symbols()
                               if s != symbol)
                result = self.gate(body)
                self.assertEqual(result.returncode, 1, f"{symbol} is not gated")
                self.assertIn(f"missing CONFIG_{symbol}", result.stderr)

    def test_hardening_options_are_required_and_enabled(self):
        # Parity with the Fedora kernel on the other flavors (#2451).
        hardening = (
            "SECURITY_YAMA",
            "SECURITY_LANDLOCK",
            "HARDENED_USERCOPY",
            "FORTIFY_SOURCE",
            "SLAB_FREELIST_HARDENED",
            "SLAB_FREELIST_RANDOM",
            "INIT_ON_ALLOC_DEFAULT_ON",
            "SECURITY_DMESG_RESTRICT",
        )
        symbols = self.required_symbols()
        script = self.SCRIPT.read_text()
        for symbol in hardening:
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, symbols)
                self.assertRegex(script, rf"--enable {symbol}(?:\s|$)")

    def test_localversion_follows_ogc_tag_instead_of_hardcoding_ogc1(self):
        script = self.SCRIPT.read_text()
        self.assertNotIn('--set-str LOCALVERSION "-ogc1"', script)
        self.assertIn('--set-str LOCALVERSION "$ogc_localversion"', script)

    def test_werror_is_disabled_for_resolve_btfids(self):
        # x86_64_defconfig sets WERROR=y, making resolve_btfids warnings fatal
        # when built-in i915 and modular xe share Intel display trace types (#2453).
        self.assertRegex(self.SCRIPT.read_text(), r"--disable WERROR(?:\s|$)")

    def test_renovate_tracks_ogc_tag_and_commit_together(self):
        renovate = json.loads((ROOT / "renovate.json").read_text())
        manager = next(m for m in renovate["customManagers"]
                       if m.get("depNameTemplate") == "OpenGamingCollective/linux")
        self.assertEqual(manager.get("datasourceTemplate"), "git-tags")
        self.assertEqual(manager.get("packageNameTemplate"),
                         "https://github.com/OpenGamingCollective/linux")
        rel = "scripts/install-ogc-kernel.sh"
        self.assertTrue(any(re.search(p.strip("/"), rel)
                            for p in manager["managerFilePatterns"]))
        script = self.SCRIPT.read_text()
        patterns = [re.sub(r"\(\?<(\w+)>", "(?P<\\1>", s) for s in manager["matchStrings"]]
        matches = [m for p in patterns for m in re.finditer(p, script)]
        self.assertEqual(len(matches), 1)
        self.assertRegex(matches[0]["currentValue"], r"^v\d+\.\d+(?:\.\d+)?-ogc\d+$")
        self.assertRegex(matches[0]["currentDigest"], r"^[0-9a-f]{40}$")
        # Extract and versioning patterns must accept standard OGC tags
        # (including 2-part .0 releases and multi-digit -ogcN) and skip RCs,
        # LTS tags and plain upstream Linux tags.
        extract_re = re.sub(r"\(\?<(\w+)>", "(?P<\\1>", manager["extractVersionTemplate"])
        version_re = re.sub(r"\(\?<(\w+)>", "(?P<\\1>",
                            manager["versioningTemplate"].removeprefix("regex:"))
        for good in ("v7.3.9-ogc2", "v7.3.4-ogc10", "v7.4-ogc1"):
            with self.subTest(good=good):
                m = re.match(extract_re, good)
                self.assertIsNotNone(m)
                vm = re.match(version_re, m["version"])
                self.assertIsNotNone(vm)
        for bad in ("v7.2-rc7-ogc1", "v6.18.68-lts-ogc1", "v7.3.11", "v7.4-rc1"):
            with self.subTest(bad=bad):
                self.assertIsNone(re.match(extract_re, bad))
        rules = [
            r for r in renovate.get("packageRules", [])
            if "OpenGamingCollective/linux" in r.get("matchDepNames", [])
        ]
        self.assertTrue(rules)
        self.assertIs(rules[-1].get("automerge"), False)
        self.assertIn("needs-owner-merge", rules[-1].get("addLabels", []))
