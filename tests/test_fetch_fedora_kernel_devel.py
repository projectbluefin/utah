"""scripts/fetch-fedora-kernel-devel.sh: kernel-devel for the base kernel, from
fedora-44-updates or, once updates has moved on, from Koji's signed copy.

The kernel cache build broke when fedora-44-updates replaced the pinned base
image's kernel (dnf: "No match for argument: kernel-devel-7.3.8-200.fc44").
These tests run the real script against stub dnf, rpm and curl to pin the
outcomes: the repository has it, Koji has a copy signed by the Fedora 44
key, and Koji's copy is unsigned or signed by another key (refused, nothing
installed, nothing left for /utah-cache), or Koji has pruned it (a hint to move
BASE_IMAGE).
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "fetch-fedora-kernel-devel.sh"
KEY = ROOT / "packages" / "RPM-GPG-KEY-fedora-44-primary"
KERNEL = "7.3.8-200.fc44.x86_64"
RPM_FILE = f"kernel-devel-{KERNEL}.rpm"
SIGNED_URL = (
    "https://kojipkgs.fedoraproject.org/packages/kernel/7.3.8/200.fc44/"
    f"data/signed/6d9f90a6/x86_64/{RPM_FILE}"
)

GOOD_CHECK = (
    f"{RPM_FILE}:\n"
    "    Header V4 RSA/SHA256 Signature, key ID 6d9f90a6: OK\n"
    "    Header SHA256 digest: OK\n"
    "    V4 RSA/SHA256 Signature, key ID 6d9f90a6: OK\n"
    "    Payload SHA256 digest: OK\n"
)
OTHER_KEY_CHECK = GOOD_CHECK.replace("6d9f90a6", "31645531")


def key_id(armored: str) -> str:
    """Short id (last 8 hex digits of the v4 fingerprint) of an armored public key."""
    body = armored.split("\n\n", 1)[1].split("-----END", 1)[0]
    data = base64.b64decode("".join(l for l in body.splitlines() if l and not l.startswith("=")))
    tag = data[0]
    if tag & 0x40:
        length, packet = data[1], data[2:]
        if length >= 192:
            raise AssertionError("unexpected long new-format key packet")
    else:
        size = (1, 2, 4)[tag & 3]
        length, packet = int.from_bytes(data[1 : 1 + size], "big"), data[1 + size :]
    packet = packet[:length]
    return hashlib.sha1(b"\x99" + len(packet).to_bytes(2, "big") + packet).hexdigest()[-8:]


class FetchFedoraKernelDevelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        self.cache = self.tmp / "dnf-cache"
        self.out = self.tmp / "out" / "fedora-kernel"

    def stub(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\n" f'echo "{name} $*" >> "{self.log}"\n' + textwrap.dedent(body))
        path.chmod(0o755)

    def run_script(
        self, *, repo_has_it: bool, check_output: str = GOOD_CHECK, check_rc: int = 0, koji_has_it: bool = True
    ):
        self.stub(
            "dnf",
            f"""
            case "$*" in
              *"install kernel-devel-{KERNEL}")
                {'mkdir -p "' + str(self.cache) + '/x/packages" && touch "' + str(self.cache) + '/x/packages/' + RPM_FILE + '"' if repo_has_it else 'echo "No match for argument: kernel-devel-' + KERNEL + '" >&2; exit 1'} ;;
              *) exit 0 ;;
            esac
            """,
        )
        self.stub(
            "rpm",
            f"""
            case "$1" in
              -q) echo "7.3.8 200.fc44 x86_64" ;;
              --import) exit 0 ;;
              -Kv) printf '%s' '{check_output}'; exit {check_rc} ;;
              *) exit 2 ;;
            esac
            """,
        )
        self.stub(
            "curl",
            """
            while [ $# -gt 0 ]; do [ "$1" = -o ] && { touch "$2"; shift; }; shift; done
            """
            + ("" if koji_has_it else "echo 'curl: (22) The requested URL returned error: 404' >&2; exit 22\n"),
        )
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", UTAH_DNF_CACHE=str(self.cache),
                   UTAH_FEDORA_KEY=str(KEY))
        result = subprocess.run(["bash", str(SCRIPT), str(self.out)], capture_output=True, text=True, env=env)
        calls = self.log.read_text().splitlines() if self.log.exists() else []
        return result, calls

    def test_repository_copy_is_used_when_updates_still_has_it(self):
        result, calls = self.run_script(repo_has_it=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.out / RPM_FILE).is_file())
        self.assertFalse(any(c.startswith("curl") for c in calls), calls)

    def test_koji_signed_copy_is_fetched_verified_and_installed(self):
        result, calls = self.run_script(repo_has_it=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.out / RPM_FILE).is_file())
        curl = next(c for c in calls if c.startswith("curl"))
        self.assertIn(SIGNED_URL, curl)
        self.assertIn(f"rpm --import {KEY}", calls)
        self.assertTrue(any(c.startswith("rpm -Kv --define _pkgverify_level all") for c in calls), calls)
        self.assertEqual(calls[-1], f"dnf -y install {self.out / RPM_FILE}")
        order = [c.split()[0] + " " + c.split()[1] for c in calls]
        self.assertLess(order.index("curl -fsSL"), order.index("rpm -Kv"))

    def test_koji_copy_signed_by_another_key_is_refused(self):
        result, calls = self.run_script(repo_has_it=False, check_output=OTHER_KEY_CHECK)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not signed by the Fedora 44 key", result.stderr)
        self.assertFalse((self.out / RPM_FILE).exists())
        self.assertNotIn(f"dnf -y install {self.out / RPM_FILE}", calls)

    def test_unsigned_koji_copy_is_refused(self):
        result, calls = self.run_script(
            repo_has_it=False, check_output=f"{RPM_FILE}:\n    Payload SHA256 digest: OK\n", check_rc=1
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.out / RPM_FILE).exists())
        self.assertNotIn(f"dnf -y install {self.out / RPM_FILE}", calls)

    def test_pruned_koji_copy_fails_with_a_base_image_hint(self):
        result, calls = self.run_script(repo_has_it=False, koji_has_it=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("move BASE_IMAGE", result.stderr)
        self.assertFalse((self.out / RPM_FILE).exists())
        self.assertFalse(any(c.startswith("rpm -Kv") for c in calls), calls)
        self.assertNotIn(f"dnf -y install {self.out / RPM_FILE}", calls)

    def test_pinned_key_id_matches_the_committed_fedora_44_key(self):
        pinned = re.search(r"^key_id=([0-9a-f]{8})$", SCRIPT.read_text(), re.M)
        self.assertIsNotNone(pinned)
        self.assertEqual(pinned.group(1), key_id(KEY.read_text()))

    def test_containerfile_kernel_runs_the_script(self):
        text = (ROOT / "Containerfile.kernel").read_text()
        self.assertIn("COPY scripts/fetch-fedora-kernel-devel.sh /usr/local/libexec/utah-fetch-fedora-kernel-devel", text)
        self.assertIn("/usr/local/libexec/utah-fetch-fedora-kernel-devel /cache-out/fedora-kernel", text)


if __name__ == "__main__":
    unittest.main()
