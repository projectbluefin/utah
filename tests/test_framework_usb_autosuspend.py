"""The Framework USB rule parses and is limited to the affected laptops."""
import shutil
import subprocess
import unittest
from pathlib import Path

RULES = (Path(__file__).resolve().parents[1]
         / "system_files/shared/usr/lib/udev/rules.d/61-framework-usb-autosuspend.rules")


class FrameworkUsbAutosuspendTests(unittest.TestCase):
    def test_rule_disables_autosuspend_only_on_intel_core_ultra_frameworks(self):
        lines = [line for line in RULES.read_text().splitlines()
                 if line and not line.startswith("#")]
        self.assertEqual(len(lines), 1)
        for key in ('ATTR{[dmi/id]chassis_vendor}=="Framework"',
                    'ATTR{[dmi/id]product_name}=="*Intel Core Ultra*"',
                    'ENV{DEVTYPE}=="usb_device"',
                    'ATTR{power/autosuspend_delay_ms}="-1"'):
            self.assertIn(key, lines[0])

    @unittest.skipUnless(shutil.which("udevadm"), "udevadm is not installed")
    def test_rule_parses(self):
        result = subprocess.run(["udevadm", "verify", str(RULES)],
                                capture_output=True, text=True)
        if "Unknown command verb" in result.stderr:
            self.skipTest("this udevadm has no verify command")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
