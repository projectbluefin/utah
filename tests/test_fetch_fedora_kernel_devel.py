"""scripts/fetch-fedora-kernel-devel.sh: kernel-devel for the base kernel, from
fedora-44-updates or, once updates has moved on, from Koji.

The kernel cache build broke when fedora-44-updates replaced the pinned base
image's kernel (dnf: "No match for argument: kernel-devel-7.3.8-200.fc44").
These tests run the real script against stub dnf, rpm and curl to pin the
outcomes: the repository has it; Koji has the unsigned RPM and the signature
header, which are joined and checked; or the result is unsigned, signed by
another key, truncated or missing (refused, nothing installed, nothing left for
/utah-cache). Koji's own signed copy is never used: it is deleted within days.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import struct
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
BUILD_URL = "https://kojipkgs.fedoraproject.org/packages/kernel/7.3.8/200.fc44"
UNSIGNED_URL = f"{BUILD_URL}/x86_64/{RPM_FILE}"
SIG_URL = f"{BUILD_URL}/data/sigcache/6d9f90a6/x86_64/{RPM_FILE}.sig"

LEAD = b"\xed\xab\xee\xdb" + b"\x00" * 92
MAGIC = b"\x8e\xad\xe8\x01\x00\x00\x00\x00"
PAYLOAD = b"MAIN_HEADER_AND_PAYLOAD"
# One index entry and 5 data bytes, padded to 8; two entries and 12, padded.
UNSIGNED_RPM = LEAD + MAGIC + struct.pack(">II", 1, 5) + b"U" * (16 + 5 + 3) + PAYLOAD
SIG_HEADER = MAGIC + struct.pack(">II", 2, 12) + b"S" * (32 + 12 + 4)
SIGNED_RPM = LEAD + SIG_HEADER + PAYLOAD

# What rpm 6 prints; the builder ships 6.1.
GOOD_CHECK = (
    f"{RPM_FILE}:\n"
    "    Header OpenPGP V4 RSA/SHA256 signature, key fingerprint: "
    "36f612dcf27f7d1a48a835e4dbfcf71c6d9f90a6: OK\n"
    "    Header SHA256 digest: OK\n"
    "    Payload SHA256 digest: OK\n"
)
RPM4_CHECK = f"{RPM_FILE}:\n    Header V4 RSA/SHA256 Signature, key ID 6d9f90a6: OK\n"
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
        self, *, repo_has_it: bool, check_output: str = GOOD_CHECK, check_rc: int = 0,
        unsigned_rpm: bytes = UNSIGNED_RPM, missing: str = "",
    ):
        (self.tmp / "unsigned").write_bytes(unsigned_rpm)
        (self.tmp / "sig").write_bytes(SIG_HEADER)
        work = self.tmp / "work"
        work.mkdir()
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
            f"""
            url="${{!#}}"
            while [ $# -gt 0 ]; do [ "$1" = -o ] && dest="$2"; shift; done
            [ "$url" != "{missing}" ] || {{ echo 'curl: (22) The requested URL returned error: 404' >&2; exit 22; }}
            case "$url" in
              "{UNSIGNED_URL}") cp "{self.tmp}/unsigned" "$dest" ;;
              "{SIG_URL}") cp "{self.tmp}/sig" "$dest" ;;
              *) echo "unexpected url $url" >&2; exit 22 ;;
            esac
            """,
        )
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", UTAH_DNF_CACHE=str(self.cache),
                   UTAH_FEDORA_KEY=str(KEY), TMPDIR=str(work))
        result = subprocess.run(["bash", str(SCRIPT), str(self.out)], capture_output=True, text=True, env=env)
        calls = self.log.read_text().splitlines() if self.log.exists() else []
        self.assertEqual(list(work.iterdir()), [])
        return result, calls

    def test_repository_copy_is_used_when_updates_still_has_it(self):
        result, calls = self.run_script(repo_has_it=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.out / RPM_FILE).is_file())
        self.assertFalse(any(c.startswith("curl") for c in calls), calls)

    def assert_refused(self, result, calls):
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.out / RPM_FILE).exists())
        self.assertFalse(any(c.startswith("dnf -y install") for c in calls), calls)

    def test_koji_rpm_is_joined_with_its_signature_verified_and_installed(self):
        result, calls = self.run_script(repo_has_it=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.out / RPM_FILE).read_bytes(), SIGNED_RPM)
        self.assertFalse(any("data/signed/" in c for c in calls), calls)
        self.assertIn(f"rpm --import {KEY}", calls)
        self.assertTrue(calls[-2].startswith("rpm -Kv --define _pkgverify_level all"), calls)
        self.assertEqual(calls[-1], f"dnf -y install {self.out / RPM_FILE}")

    def test_rpm_4_signature_report_is_accepted_too(self):
        result, _ = self.run_script(repo_has_it=False, check_output=RPM4_CHECK)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_koji_copy_signed_by_another_key_is_refused(self):
        result, calls = self.run_script(repo_has_it=False, check_output=OTHER_KEY_CHECK)
        self.assert_refused(result, calls)
        self.assertIn("not signed by the Fedora 44 key", result.stderr)

    def test_unsigned_koji_copy_is_refused(self):
        for rc in (0, 1):
            with self.subTest(rc=rc):
                self.setUp()
                self.assert_refused(*self.run_script(
                    repo_has_it=False, check_output=f"{RPM_FILE}:\n    Payload SHA256 digest: OK\n", check_rc=rc
                ))

    def test_truncated_koji_rpm_is_refused(self):
        result, calls = self.run_script(repo_has_it=False, unsigned_rpm=b"short")
        self.assert_refused(result, calls)
        self.assertIn("Malformed RPM header", result.stderr)

    def test_missing_koji_file_fails_the_build(self):
        for url in (UNSIGNED_URL, SIG_URL):
            with self.subTest(url=url):
                self.setUp()
                self.assert_refused(*self.run_script(repo_has_it=False, missing=url))

    def test_splice_function_matches_install_v4l2loopback(self):
        def body(path):
            return re.search(r"^splice_signature\(\) \{\n.*?^\}\n", path.read_text(), re.S | re.M).group(0)

        self.assertEqual(body(SCRIPT), body(ROOT / "scripts" / "install-v4l2loopback.sh"))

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
