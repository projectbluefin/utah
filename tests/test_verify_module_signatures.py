import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify-module-signatures.sh"


class VerifyModuleSignaturesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "root"
        (self.root / "usr/lib/modules/6.1").mkdir(parents=True)
        self.tools = Path(self.tmp.name) / "bin"
        self.tools.mkdir()
        self.modinfo = self.tools / "modinfo"
        self.env = {**os.environ, "PATH": f"{self.tools}:{os.environ['PATH']}"}

    def add_module(self, name="example.ko"):
        module = self.root / "usr/lib/modules/6.1" / name
        module.write_bytes(b"module")
        return module

    def run_script(self):
        return subprocess.run(
            ["bash", str(SCRIPT), str(self.root)],
            capture_output=True,
            text=True,
            env=self.env,
        )

    def test_signed_modules_pass(self):
        module = self.add_module()
        self.modinfo.write_text(
            f'#!/bin/sh\n[ "$3" = "{module}" ] && printf "Fedora\\n"\n'
        )
        self.modinfo.chmod(0o755)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsigned_module_fails(self):
        module = self.add_module("unsigned.ko.xz")
        self.modinfo.write_text("#!/bin/sh\nexit 0\n")
        self.modinfo.chmod(0o755)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unsigned kernel module: /usr/lib/modules/6.1/unsigned.ko.xz", result.stderr)

    def test_empty_module_tree_fails(self):
        self.modinfo.write_text("#!/bin/sh\nprintf 'unused\\n'\n")
        self.modinfo.chmod(0o755)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("No kernel modules found", result.stderr)


if __name__ == "__main__":
    unittest.main()
