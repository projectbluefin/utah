"""install-openrazer.sh must build modules and install udev/sysusers for OGC."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/install-openrazer.sh"
BASE = "7.3.5-200.1.utah1.fc44.x86_64"
OGC = "7.1.8-ogc1"
MODULES = (
    "razerkbd",
    "razermouse",
    "razerkraken",
    "razeraccessory",
)


class InstallOpenrazerTests(unittest.TestCase):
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
            UTAH_OPENRAZER_ROOT=str(self.root),
        )

    def put(self, rel: str, content: bytes = b"", mode: int = 0o644) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        path.chmod(mode)

    def stage_all(self) -> None:
        self.put("usr/lib/udev/rules.d/99-razer.rules", b"# razer rules\n")
        self.put("usr/lib/udev/razer_mount", b"#!/bin/sh\n", mode=0o755)
        self.put("usr/lib/sysusers.d/openrazer.conf", b"g plugdev -\n")
        for mod in MODULES:
            self.put(f"usr/lib/modules/{OGC}/extra/openrazer/{mod}.ko")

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

    def test_registers_modules_for_ogc_and_preserves_build_tree(self):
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
        self.assertTrue(src.is_dir(), "install-openrazer must leave the OGC tree for v4l2loopback")
        self.assertTrue(link.is_symlink())


if __name__ == "__main__":
    unittest.main()
