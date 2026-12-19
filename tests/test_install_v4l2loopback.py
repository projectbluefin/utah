"""install-v4l2loopback.sh must hand the module from builder to image intact.

The module is compiled in a throwaway builder stage and registered in the image
by a second run of the same script (projectbluefin/utah#291). The failure modes
that matter are in that hand-off: the builder writing a partial modules.dep the
image would inherit, the image run picking the OGC kernel as the "base" one,
and an image that lacks the module or v4l2loopback-ctl passing anyway. These
drive the real script against a synthetic root with stub dnf/depmod/modinfo;
the compile itself needs a kernel tree and is exercised by the image build.
"""
import hashlib
import io
import os
import struct
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/install-v4l2loopback.sh"
BASE = "7.2.5-200.fc44.x86_64"
# Sorts above BASE, so picking the newest tree without excluding OGC is caught.
OGC = "7.9.0-ogc1"
MODULE = "usr/lib/modules/{}/extra/v4l2loopback/v4l2loopback.ko"


class InstallV4l2loopbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "root"
        for release in (BASE, OGC):
            (self.root / "usr/lib/modules" / release).mkdir(parents=True)
        (self.root / "usr/lib/utah").mkdir(parents=True)
        (self.root / "usr/lib/utah/ogc-kernel-release").write_text(OGC + "\n")
        self.calls = self.tmp / "calls"
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for tool in ("dnf", "depmod", "modinfo"):
            stub = bin_dir / tool
            stub.write_text(f'#!/bin/sh\necho "{tool} $*" >>"{self.calls}"\n')
            stub.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}",
                        UTAH_V4L2LOOPBACK_ROOT=str(self.root))

    def put(self, base: Path, rel: str) -> None:
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")

    def run_script(self, *args):
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True,
                              text=True, env=self.env)

    def called(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_builder_run_with_a_staged_module_never_touches_modules_dep(self):
        stage = self.tmp / "out"
        self.put(stage, MODULE.format(BASE))
        result = self.run_script("base", str(stage))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"v4l2loopback for {BASE} is already staged", result.stdout)
        self.assertEqual(self.called(), [])

    def test_image_run_registers_the_base_kernel_not_ogc(self):
        self.put(self.root, MODULE.format(BASE))
        self.put(self.root, "usr/bin/v4l2loopback-ctl")
        result = self.run_script("base")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"installed for {BASE}", result.stdout)
        self.assertIn(f"depmod -b {self.root} -a {BASE}", self.called())

    def test_image_run_fails_when_ctl_is_missing(self):
        self.put(self.root, MODULE.format(BASE))
        result = self.run_script("base")
        self.assertEqual(result.returncode, 1)
        self.assertIn("usr/bin/v4l2loopback-ctl is missing", result.stderr)

    def test_image_run_without_a_staged_module_fails_instead_of_compiling(self):
        # Compiling here would pull kernel-devel into a shipped layer.
        result = self.run_script("base")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"No staged v4l2loopback module for {BASE}", result.stderr)
        self.assertEqual(self.called(), [])

    def test_ogc_without_its_build_tree_fails_before_fetching_anything(self):
        result = self.run_script("ogc")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"No OGC kernel build tree at {self.root}/usr/lib/modules/{OGC}/build",
                      result.stderr)
        self.assertEqual(self.called(), [])

    def stage_cached_kernel_devel(self, verdict: str) -> Path:
        rpm = self.root / f"utah-cache/fedora-kernel/kernel-devel-{BASE.removesuffix('.x86_64')}.x86_64.rpm"
        self.put(self.root, str(rpm.relative_to(self.root)))
        bin_dir = self.tmp / "bin"
        # rpmkeys exits 0 for an unsigned package, so only the verdict text differs.
        for tool, body in (("rpm", "exit 0"),
                           ("rpmkeys", f'echo "rpmkeys $*" >>"{self.calls}"; '
                                       f'[ "$1" = --checksig ] && echo "$1: {verdict}"; exit 0'),
                           ("curl", "exit 22")):
            stub = bin_dir / tool
            stub.write_text(f"#!/bin/sh\n{body}\n")
            stub.chmod(0o755)
        return rpm

    def test_cached_kernel_devel_is_installed_only_when_signed(self):
        rpm = self.stage_cached_kernel_devel("digests signatures OK")
        self.run_script("base", str(self.tmp / "out"))
        self.assertIn(f"dnf -y install {rpm}", self.called())

    def test_unsigned_cached_kernel_devel_is_rejected_before_install(self):
        rpm = self.stage_cached_kernel_devel("digests OK")
        result = self.run_script("base", str(self.tmp / "out"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("kernel-devel signature check failed", result.stderr)
        self.assertNotIn(f"dnf -y install {rpm}", self.called())

    def put_ogc_build_tree(self) -> tuple[Path, Path]:
        # What install-ogc-kernel.sh leaves behind: the external-module tree
        # under /usr/src and the modules/<release>/build symlink pointing at it,
        # absolute, as it is in the image.
        src = self.root / f"usr/src/linux-{OGC}"
        self.put(src, "arch/x86/boot/bzImage")
        link = self.root / "usr/lib/modules" / OGC / "build"
        link.symlink_to(f"/usr/src/linux-{OGC}")
        return src, link

    def test_ogc_run_removes_the_build_tree_once_the_module_is_verified(self):
        # 286 MiB of built objects shipped in every gaming image until the run
        # that last needs the tree started removing it (#684).
        src, link = self.put_ogc_build_tree()
        self.put(self.root, MODULE.format(OGC))
        self.put(self.root, "usr/bin/v4l2loopback-ctl")
        result = self.run_script("ogc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"installed for {OGC}", result.stdout)
        self.assertIn(f"Removed the OGC external-module build tree for {OGC}", result.stdout)
        self.assertFalse(src.exists(), "/usr/src tree must not ship")
        self.assertFalse(link.is_symlink(), "build symlink must not dangle")
        self.assertTrue((self.root / MODULE.format(OGC)).is_file())
        self.assertTrue((self.root / "usr/lib/modules" / OGC).is_dir())

    def test_ogc_run_keeps_the_build_tree_when_the_module_is_incomplete(self):
        # A failed run leaves the tree for diagnosis, and for a rerun.
        src, link = self.put_ogc_build_tree()
        self.put(self.root, MODULE.format(OGC))
        result = self.run_script("ogc")
        self.assertEqual(result.returncode, 1)
        self.assertIn("usr/bin/v4l2loopback-ctl is missing", result.stderr)
        self.assertTrue(src.is_dir())
        self.assertTrue(link.is_symlink())

    def test_base_run_never_touches_the_ogc_build_tree(self):
        src, link = self.put_ogc_build_tree()
        self.put(self.root, MODULE.format(BASE))
        self.put(self.root, "usr/bin/v4l2loopback-ctl")
        result = self.run_script("base")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(src.is_dir())
        self.assertTrue(link.is_symlink())

    def test_ogc_cannot_be_staged(self):
        result = self.run_script("ogc", str(self.tmp / "out"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_a_missing_kernel_tree_fails(self):
        (self.root / "usr/lib/utah/ogc-kernel-release").unlink()
        (self.root / "usr/lib/modules" / OGC).rmdir()
        (self.root / "usr/lib/modules" / BASE).rmdir()
        result = self.run_script("base")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No base kernel module tree", result.stderr)

    def _build_rpm_parts(self) -> tuple[bytes, bytes, bytes]:
        lead = b"\xed\xab\xee\xdb" + b"\x00" * 92
        # Signature header with 1 index entry and 5 data bytes -> 37 unpadded, 40 padded to 8 bytes.
        unsigned_nindex, unsigned_hsize = 1, 5
        unsigned_sig = (
            b"\x8e\xad\xe8\x01\x00\x00\x00\x00"
            + struct.pack(">II", unsigned_nindex, unsigned_hsize)
            + b"U" * (16 * unsigned_nindex + unsigned_hsize + 3)
        )
        # Cached sig header with 2 index entries and 12 data bytes -> 60 unpadded, 64 padded.
        sig_nindex, sig_hsize = 2, 12
        sigcache_hdr = (
            b"\x8e\xad\xe8\x01\x00\x00\x00\x00"
            + struct.pack(">II", sig_nindex, sig_hsize)
            + b"S" * (16 * sig_nindex + sig_hsize + 4)
        )
        payload = b"MAIN_HEADER_AND_PAYLOAD_BYTES"
        return lead + unsigned_sig + payload, sigcache_hdr, lead + sigcache_hdr + payload

    def _setup_fallback_env(
        self,
        unsigned_rpm: bytes,
        sigcache_hdr: bytes,
        checksig_stdout: str = "kernel-devel.rpm: digests signatures OK",
        checksig_rc: int = 0,
    ) -> tuple[Path, Path, Path]:
        bin_dir = self.tmp / "bin"
        workdir = self.tmp / "work"
        workdir.mkdir()
        self.env["TMPDIR"] = str(workdir)
        version = f"0.15.4-test-{os.getpid()}"
        self.env["UTAH_V4L2LOOPBACK_VERSION"] = version

        tar_buf = io.BytesIO()
        with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
            for rel in (f"v4l2loopback-{version}/Makefile", f"v4l2loopback-{version}/utils/Makefile"):
                info = tarfile.TarInfo(rel)
                info.size = 0
                tf.addfile(info, io.BytesIO(b""))
        tar_bytes = tar_buf.getvalue()
        self.env["UTAH_V4L2LOOPBACK_SHA256"] = hashlib.sha256(tar_bytes).hexdigest()

        fixtures = self.tmp / "fixtures"
        fixtures.mkdir()
        (fixtures / "unsigned.rpm").write_bytes(unsigned_rpm)
        (fixtures / "header.sig").write_bytes(sigcache_hdr)
        (fixtures / "v4l2loopback.tar.gz").write_bytes(tar_bytes)
        (self.root / "etc/pki/rpm-gpg").mkdir(parents=True, exist_ok=True)
        (self.root / "etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-primary").write_text("KEY")

        checked_copy = self.tmp / "checked.rpm"
        installed_copy = self.tmp / "installed.rpm"

        rpm_stub = bin_dir / "rpm"
        rpm_stub.write_text("#!/bin/sh\nexit 0\n")
        rpm_stub.chmod(0o755)

        curl_stub = bin_dir / "curl"
        curl_stub.write_text(
            f"""#!/usr/bin/env python3
import sys
args = sys.argv[1:]
print("curl " + " ".join(args), file=open({str(self.calls)!r}, "a"))
out = args[args.index("-o") + 1] if "-o" in args else args[args.index("-fsSLo") + 1]
url = args[-1]
if url.endswith("/x86_64/kernel-devel-7.2.5-200.fc44.x86_64.rpm"):
    data = open({str(fixtures / "unsigned.rpm")!r}, "rb").read()
elif url.endswith("/data/sigcache/6d9f90a6/x86_64/kernel-devel-7.2.5-200.fc44.x86_64.rpm.sig"):
    data = open({str(fixtures / "header.sig")!r}, "rb").read()
elif url.endswith(".tar.gz"):
    data = open({str(fixtures / "v4l2loopback.tar.gz")!r}, "rb").read()
else:
    sys.stderr.write(f"unexpected curl url: {{url}}\\n")
    sys.exit(22)
with open(out, "wb") as f:
    f.write(data)
"""
        )
        curl_stub.chmod(0o755)

        rpmkeys_stub = bin_dir / "rpmkeys"
        rpmkeys_stub.write_text(
            f"""#!/usr/bin/env python3
import shutil, sys
args = sys.argv[1:]
with open({str(self.calls)!r}, "a") as f:
    f.write("rpmkeys " + " ".join(args) + "\\n")
if args[0] == "--checksig":
    shutil.copyfile(args[1], {str(checked_copy)!r})
    print({checksig_stdout!r})
    sys.exit({checksig_rc})
"""
        )
        rpmkeys_stub.chmod(0o755)

        dnf_stub = bin_dir / "dnf"
        dnf_stub.write_text(
            f"""#!/usr/bin/env python3
import os, shutil, sys
args = sys.argv[1:]
with open({str(self.calls)!r}, "a") as f:
    f.write("dnf " + " ".join(args) + "\\n")
pkg = args[-1]
if pkg.endswith(".rpm"):
    shutil.copyfile(pkg, {str(installed_copy)!r})
    os.makedirs({str(self.root / "usr/lib/modules" / BASE / "build")!r}, exist_ok=True)
"""
        )
        dnf_stub.chmod(0o755)

        make_stub = bin_dir / "make"
        make_stub.write_text(
            f"""#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open({str(self.calls)!r}, "a") as f:
    f.write("make " + " ".join(args) + "\\n")
for a in args:
    if a.startswith("M="):
        src = a[2:]
        open(os.path.join(src, "v4l2loopback.ko"), "wb").write(b"KO")
    elif a == "-C":
        idx = args.index("-C")
        target = args[idx + 1]
        if target.endswith("/utils"):
            open(os.path.join(target, "v4l2loopback-ctl"), "wb").write(b"CTL")
"""
        )
        make_stub.chmod(0o755)
        return workdir, checked_copy, installed_copy

    def test_base_fallback_splices_sigcache_and_checks_signature(self):
        unsigned_rpm, sigcache_hdr, expected_rpm = self._build_rpm_parts()
        workdir, checked_copy, installed_copy = self._setup_fallback_env(
            unsigned_rpm, sigcache_hdr
        )
        stage = self.tmp / "out"
        result = self.run_script("base", str(stage))
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.called()
        self.assertFalse(any("data/signed/" in c for c in calls), calls)
        self.assertTrue(
            any("/x86_64/kernel-devel-7.2.5-200.fc44.x86_64.rpm" in c for c in calls), calls
        )
        self.assertTrue(
            any(
                "/data/sigcache/6d9f90a6/x86_64/kernel-devel-7.2.5-200.fc44.x86_64.rpm.sig"
                in c
                for c in calls
            ),
            calls,
        )
        key_path = f"{self.root}/etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-primary"
        self.assertIn(f"rpmkeys --import {key_path}", calls)
        self.assertEqual(checked_copy.read_bytes(), expected_rpm)
        self.assertEqual(installed_copy.read_bytes(), expected_rpm)
        self.assertTrue((stage / MODULE.format(BASE)).is_file())
        self.assertTrue((stage / "usr/bin/v4l2loopback-ctl").is_file())
        self.assertEqual(list(workdir.iterdir()), [])

    def test_base_fallback_prefers_kernel_cache_over_koji(self):
        unsigned_rpm, sigcache_hdr, _ = self._build_rpm_parts()
        workdir, _, _ = self._setup_fallback_env(unsigned_rpm, sigcache_hdr)
        cached = self.root / f"utah-cache/fedora-kernel/kernel-devel-{BASE}.rpm"
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(b"CACHED")
        stage = self.tmp / "out"
        result = self.run_script("base", str(stage))
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.called()
        self.assertIn(f"dnf -y install {cached}", calls)
        self.assertIn(f"rpmkeys --checksig {cached}", calls)
        self.assertFalse(any("kojipkgs.fedoraproject.org" in c for c in calls), calls)
        self.assertEqual(list(workdir.iterdir()), [])

    def test_base_fallback_fails_closed_when_rpmkeys_reports_unsigned(self):
        unsigned_rpm, sigcache_hdr, _ = self._build_rpm_parts()
        workdir, _, installed_copy = self._setup_fallback_env(
            unsigned_rpm,
            sigcache_hdr,
            checksig_stdout="kernel-devel.rpm: digests OK",
            checksig_rc=0,
        )
        result = self.run_script("base", str(self.tmp / "out"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("kernel-devel signature check failed", result.stderr)
        self.assertFalse(installed_copy.exists())
        self.assertEqual(list(workdir.iterdir()), [])

    def test_base_fallback_fails_when_rpmkeys_errors(self):
        unsigned_rpm, sigcache_hdr, _ = self._build_rpm_parts()
        workdir, _, installed_copy = self._setup_fallback_env(
            unsigned_rpm,
            sigcache_hdr,
            checksig_stdout="error: bad signature",
            checksig_rc=1,
        )
        result = self.run_script("base", str(self.tmp / "out"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("kernel-devel signature check failed", result.stderr)
        self.assertFalse(installed_copy.exists())
        self.assertEqual(list(workdir.iterdir()), [])

    def test_base_fallback_fails_on_truncated_rpm_and_cleans_up(self):
        _, sigcache_hdr, _ = self._build_rpm_parts()
        workdir, _, installed_copy = self._setup_fallback_env(b"short", sigcache_hdr)
        result = self.run_script("base", str(self.tmp / "out"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Malformed RPM header", result.stderr)
        self.assertFalse(installed_copy.exists())
        self.assertFalse(any(c.startswith("rpmkeys ") for c in self.called()))
        self.assertEqual(list(workdir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
