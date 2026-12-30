"""utah_coredumpd.cil must grant systemd_coredump_t rw_dir_perms on its run dir (#2308).

systemd 263's systemd-coredumpd.service binds /run/systemd/coredumpd/kernel.
Upstream fedora-selinux/selinux-policy grants manage_sock_file_perms on
systemd_coredump_var_run_t:sock_file but omits rw_dir_perms on
systemd_coredump_var_run_t:dir (manage_sock_files_pattern), so bind() fails
with EACCES and trips the desktop testsuite's SELinux denial gate on all four
flavors (Post-Testing E2E run 51224290782).

The image ships the module from the build (the store lives under /etc/selinux
since #551), and the desktop contract's [selinux] list makes the build fail if it is
not loaded (`semodule -l`, tests/test_desktop_contract_verify.py).
"""
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE_PATH = "/usr/share/selinux/packages/utah/utah_coredumpd.cil"
MODULE = ROOT / "system_files/shared" / IMAGE_PATH.lstrip("/")
CONTAINERFILE = ROOT / "Containerfile"
CONTRACT = ROOT / "contracts/bluefin-desktop.toml"
RULES = [
    "(allow systemd_coredump_t systemd_coredump_var_run_t "
    "(dir (add_name getattr ioctl lock open read remove_name search write)))",
]


def statements(text: str) -> list[str]:
    """The module's CIL with `;` comments and blank lines removed."""
    lines = (line.split(";", 1)[0].strip() for line in text.splitlines())
    return [line for line in lines if line]


class CoredumpdModuleTests(unittest.TestCase):
    def test_the_module_is_exactly_the_coredumpd_dir_rule(self):
        self.assertEqual(statements(MODULE.read_text()), RULES)

    def test_the_module_names_its_removal_condition(self):
        self.assertIn("manage_sock_files_pattern", MODULE.read_text())

    def test_the_build_loads_the_module_before_the_contract_checks_it(self):
        text = CONTAINERFILE.read_text()
        install = f"semodule -n -i {IMAGE_PATH} && \\"
        self.assertIn(install, text)
        verify = text.index("/usr/local/libexec/utah-verify-desktop-contract /usr/share/utah/bluefin-desktop.toml")
        self.assertLess(text.index(install), verify)
        # Same RUN step: no instruction starts between the two.
        between = text[text.index(install):verify]
        self.assertIsNone(re.search(r"^(RUN|COPY|FROM|ARG)\b", between, re.M))

    def test_the_contract_requires_the_module(self):
        contract = tomllib.loads(CONTRACT.read_text())
        self.assertIn(MODULE.stem, contract["selinux"]["modules"])


if __name__ == "__main__":
    unittest.main()
