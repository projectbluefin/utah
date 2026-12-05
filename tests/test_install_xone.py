"""install-xone.sh must build and verify xone modules strictly for the OGC kernel."""
import hashlib
import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/install-xone.sh"
BASE = "7.3.5-200.1.utah1.fc44.x86_64"
OGC = "7.1.8-ogc1"
MODULES = (
    "xone_gip",
    "xone_wired",
    "xone_dongle",
    "xone_gip_gamepad",
    "xone_gip_headset",
    "xone_gip_chatpad",
    "xone_gip_madcatz_strat",
    "xone_gip_madcatz_glam",
    "xone_gip_pdp_jaguar",
)


class InstallXoneTests(unittest.TestCase):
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
        self.env = dict(
            os.environ,
            PATH=f"{bin_dir}:{os.environ['PATH']}",
            UTAH_XONE_ROOT=str(self.root),
        )

    def put(self, rel: str, content: bytes = b"") -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def stage_all(self, *, omit: str | None = None) -> None:
        for mod in MODULES:
            if mod != omit:
                self.put(f"usr/lib/modules/{OGC}/extra/xone/{mod}.ko")

    def run_script(self, *args):
        return subprocess.run(
            ["bash", str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=self.env,
        )

    def called(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_requires_ogc_target(self):
        for args in ((), ("base",), ("ogc", "extra")):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage:", result.stderr)

    def test_fails_when_ogc_release_file_is_missing(self):
        (self.root / "usr/lib/utah/ogc-kernel-release").unlink()
        result = self.run_script("ogc")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No OGC kernel release recorded", result.stderr)
        self.assertEqual(self.called(), [])

    def test_fails_before_fetching_when_ogc_build_tree_is_missing(self):
        result = self.run_script("ogc")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"No OGC kernel build tree at {self.root}/usr/lib/modules/{OGC}/build", result.stderr)
        self.assertEqual(self.called(), [])

    def test_registers_all_modules_for_ogc_and_preserves_build_tree(self):
        src = self.root / f"usr/src/linux-{OGC}"
        src.mkdir(parents=True)
        link = self.root / "usr/lib/modules" / OGC / "build"
        link.symlink_to(f"/usr/src/linux-{OGC}")
        self.stage_all()

        result = self.run_script("ogc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"installed for {OGC}", result.stdout)
        calls = self.called()
        self.assertIn(f"depmod -b {self.root} -a {OGC}", calls)
        for mod in MODULES:
            self.assertIn(f"modinfo -b {self.root} -k {OGC} {mod}", calls)
        self.assertTrue(src.is_dir(), "install-xone must leave the OGC tree for v4l2loopback")
        self.assertTrue(link.is_symlink())

    def test_rejects_image_wide_xone_modprobe_blacklist(self):
        src = self.root / f"usr/src/linux-{OGC}"
        src.mkdir(parents=True)
        link = self.root / "usr/lib/modules" / OGC / "build"
        link.symlink_to(f"/usr/src/linux-{OGC}")
        self.stage_all()
        self.put("usr/lib/modprobe.d/xone.conf", b"blacklist xpad\nblacklist mt76x2u\n")

        result = self.run_script("ogc")
        self.assertEqual(result.returncode, 1)
        self.assertIn("must not ship an image-wide modprobe blacklist", result.stderr)

    def test_build_does_not_install_upstream_modprobe_blacklist(self):
        src = self.root / f"usr/src/linux-{OGC}"
        src.mkdir(parents=True)
        link = self.root / "usr/lib/modules" / OGC / "build"
        link.symlink_to(src)

        commit = "62b42ed95944578c5c52912436259eec57b490e7"
        tarball = self.tmp / "xone-fixture.tar.gz"
        with tarfile.open(tarball, "w:gz") as tf:
            for rel, data in (
                (f"xone-{commit}/driver.c", b'const char *v = "#VERSION#";\n'),
                (f"xone-{commit}/install/modprobe.conf", b"blacklist xpad\nblacklist mt76x2u\n"),
            ):
                info = tarfile.TarInfo(rel)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        tar_sha = hashlib.sha256(tarball.read_bytes()).hexdigest()

        bin_dir = self.tmp / "bin"
        (bin_dir / "rpm").write_text("#!/bin/sh\nexit 0\n")
        (bin_dir / "rpm").chmod(0o755)
        (bin_dir / "curl").write_text(
            "#!/bin/sh\n"
            'out=""\n'
            'while [ "$#" -gt 0 ]; do\n'
            '  case "$1" in\n'
            '    -o|-fsSLo) out="$2"; shift 2 ;;\n'
            "    *) shift ;;\n"
            "  esac\n"
            "done\n"
            'cp "$TEST_XONE_TARBALL" "$out"\n'
        )
        (bin_dir / "curl").chmod(0o755)
        (bin_dir / "make").write_text(
            "#!/bin/sh\n"
            'mdir=""\n'
            'for arg in "$@"; do\n'
            '  case "$arg" in M=*) mdir="${arg#M=}" ;; esac\n'
            "done\n"
            f'for mod in {" ".join(MODULES)}; do\n'
            '  printf "ko\\n" > "${mdir}/${mod}.ko"\n'
            "done\n"
        )
        (bin_dir / "make").chmod(0o755)

        env = dict(
            self.env,
            TMPDIR=str(self.tmp),
            TEST_XONE_TARBALL=str(tarball),
            UTAH_XONE_SHA256=tar_sha,
        )
        result = subprocess.run(
            ["bash", str(SCRIPT), "ogc"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for mod in MODULES:
            self.assertTrue((self.root / f"usr/lib/modules/{OGC}/extra/xone/{mod}.ko").is_file())
        self.assertFalse((self.root / "usr/lib/modprobe.d/xone.conf").exists())
        modprobe_dir = self.root / "usr/lib/modprobe.d"
        if modprobe_dir.exists():
            for conf in modprobe_dir.iterdir():
                text = conf.read_text()
                self.assertNotIn("blacklist xpad", text)
                self.assertNotIn("blacklist mt76x2u", text)


if __name__ == "__main__":
    unittest.main()
