"""`just check-repos` must survive a registry hiccup without masking a real one.

`check-repos` is the `contract` preflight in `.github/workflows/build.yml`, and
it gates the entire flavor matrix. It ends in `podman run` against the pinned
base image, which pulls that image, so a CDN that drops a blob mid-read fails
the gate before any package is evaluated -- the container engine reports exit
125, meaning it could not run the container at all.

Retrying that is worth it. Retrying a genuine package-resolution failure is
not: the resolve is slow, and the answer would not change, so a real failure
would only get later and quieter. The recipe therefore discriminates on 125,
and these tests pin both halves of that contract -- retry on 125, pass straight
through on everything else.

The recipe runs the gate twice: the full transaction resolve, then the
[unavailable]-entry probe against the already-cached base image. Each call
gets its own 125 retries, and a real failure in the first call stops the
recipe before the second runs.

The recipe body is extracted from the Justfile and executed with `python3` and
`sleep` stubbed on PATH, so the assertions are about what the shell actually
does rather than about the text of the recipe.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JUSTFILE = ROOT / "Justfile"
RECIPE = "check-repos"

STUB_PYTHON3 = """#!/usr/bin/env bash
if [ "$1" = "scripts/check-retag-names.py" ]; then exit 0; fi
if [ "$1" = "scripts/verify-desktop-contract.py" ]; then
  if [ "${REAL_COMPARE:-0}" = "1" ]; then
    exec "$REAL_PYTHON3" "$@"
  fi
  exit "${COMPARE_CODE:-0}"
fi
printf '%s\\n' "$*" >> "$CALLS"
attempt=$(wc -l < "$CALLS")
code=$(sed -n "${attempt}p" "$CODES")
exit "${code:-0}"
"""

STUB_PODMAN = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$PODMAN_CALLS"
case "$1" in
  create)
    count=$(grep -c '^create ' "$PODMAN_CALLS")
    code=$(sed -n "${count}p" "$PODMAN_CREATE_CODES")
    code="${code:-0}"
    if [ "$code" -eq 0 ]; then
      echo "fake-common-cid"
    fi
    exit "$code"
    ;;
  cp)
    code="${PODMAN_CP_CODE:-0}"
    if [ "$code" -eq 0 ]; then
      cp "$FIXTURE_BREWFILE" "$3"
    fi
    exit "$code"
    ;;
  rm)
    exit 0
    ;;
  *)
    echo "unexpected podman subcommand: $*" >&2
    exit 99
    ;;
esac
"""

STUB_SLEEP = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$SLEEPS"
exit 0
"""


def recipe_body(name: str) -> str:
    """Return the shell body of `name`, dedented, without the recipe header."""
    lines = JUSTFILE.read_text().splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"{name}:"):
            start = index + 1
            break
    else:
        raise AssertionError(f"{JUSTFILE} has no recipe named {name!r}")

    body: list[str] = []
    for line in lines[start:]:
        if line and not line.startswith((" ", "\t")):
            break
        body.append(line)
    while body and not body[-1].strip():
        body.pop()

    text = textwrap.dedent("\n".join(body))
    if not text.startswith("#!"):
        raise AssertionError(
            f"{name} is not a shebang recipe; this suite executes its body directly"
        )
    return text


class CheckReposBase(unittest.TestCase):
    def execute_recipe(
        self,
        exit_codes: list[int],
        *,
        brewfile_text: str = "",
        real_compare: bool = False,
        podman_create_codes: list[int] | None = None,
        podman_cp_code: int = 0,
    ) -> tuple[subprocess.CompletedProcess[str], list[str], list[str], int]:
        """Run the recipe with `python3`, `podman` and `sleep` stubbed."""
        with tempfile.TemporaryDirectory(prefix="utah-check-repos-") as tmp:
            scratch = Path(tmp)
            stub_dir = scratch / "bin"
            stub_dir.mkdir()
            for name, source in (
                ("python3", STUB_PYTHON3),
                ("podman", STUB_PODMAN),
                ("sleep", STUB_SLEEP),
            ):
                stub = stub_dir / name
                stub.write_text(source)
                stub.chmod(0o755)

            calls = scratch / "calls"
            podman_calls = scratch / "podman_calls"
            sleeps = scratch / "sleeps"
            codes = scratch / "codes"
            create_codes = scratch / "podman_create_codes"
            fixture_brewfile = scratch / "fixture.Brewfile"
            calls.touch()
            podman_calls.touch()
            sleeps.touch()
            codes.write_text("".join(f"{code}\n" for code in exit_codes))
            create_codes.write_text("".join(f"{code}\n" for code in (podman_create_codes or [0])))
            fixture_brewfile.write_text(brewfile_text)

            script = scratch / "recipe.sh"
            script.write_text(recipe_body(RECIPE))

            result = subprocess.run(
                ["bash", str(script)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                env={
                    "PATH": f"{stub_dir}:/usr/bin:/bin",
                    "CALLS": str(calls),
                    "PODMAN_CALLS": str(podman_calls),
                    "SLEEPS": str(sleeps),
                    "CODES": str(codes),
                    "PODMAN_CREATE_CODES": str(create_codes),
                    "PODMAN_CP_CODE": str(podman_cp_code),
                    "FIXTURE_BREWFILE": str(fixture_brewfile),
                    "REAL_COMPARE": "1" if real_compare else "0",
                    "REAL_PYTHON3": sys.executable,
                },
            )
            invoked = calls.read_text().splitlines()
            podman_invoked = podman_calls.read_text().splitlines()
            naps = len(sleeps.read_text().splitlines())

        for line in invoked:
            self.assertIn(
                "scripts/check-repo-availability.py", line,
                "the recipe must retry the availability gate itself",
            )
        return result, invoked, podman_invoked, naps


class CheckReposRetry(CheckReposBase):
    def run_recipe(self, exit_codes: list[int]) -> tuple[int, list[str], int]:
        """Run the recipe with `python3` yielding `exit_codes` in order.

        Returns (recipe exit status, python3 argument lines, sleep invocations).
        """
        result, invoked, _, naps = self.execute_recipe(exit_codes)
        return result.returncode, invoked, naps

    def test_success_runs_each_gate_exactly_once(self):
        status, calls, naps = self.run_recipe([0])
        self.assertEqual(status, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(naps, 0)
        self.assertNotIn("--check-unavailable", calls[0])
        self.assertIn("--check-unavailable", calls[1])

    def test_resolution_failure_is_not_retried(self):
        """A real failure must stay immediate: one run, its own exit status."""
        status, calls, naps = self.run_recipe([1])
        self.assertEqual(status, 1)
        self.assertEqual(len(calls), 1, "a resolution failure must not be retried")
        self.assertEqual(naps, 0)

    def test_first_gate_failure_skips_the_second_gate(self):
        status, calls, _ = self.run_recipe([1])
        self.assertEqual(status, 1)
        self.assertNotIn("--check-unavailable", calls[0])

    def test_engine_failure_that_clears_is_retried_to_success(self):
        status, calls, _ = self.run_recipe([125, 0])
        self.assertEqual(status, 0, "a transient engine failure must not fail the gate")
        self.assertEqual(len(calls), 3)
        self.assertNotIn("--check-unavailable", calls[0])
        self.assertNotIn("--check-unavailable", calls[1])
        self.assertIn("--check-unavailable", calls[2])

    def test_second_gate_engine_failure_is_retried_on_its_own(self):
        status, calls, naps = self.run_recipe([0, 125, 0])
        self.assertEqual(status, 0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(naps, 1)
        self.assertIn("--check-unavailable", calls[1])
        self.assertIn("--check-unavailable", calls[2])

    def test_second_gate_failure_reports_its_own_status(self):
        status, calls, _ = self.run_recipe([0, 1])
        self.assertEqual(status, 1)
        self.assertEqual(len(calls), 2)

    def test_engine_failure_gives_up_after_three_attempts(self):
        status, calls, naps = self.run_recipe([125, 125, 125])
        self.assertEqual(status, 125)
        self.assertEqual(len(calls), 3, "the gate must bound its retries")
        self.assertEqual(naps, 2, "no backoff is paid after the final attempt")

    def test_second_gate_gives_up_after_three_attempts(self):
        status, calls, naps = self.run_recipe([0, 125, 125, 125])
        self.assertEqual(status, 125)
        self.assertEqual(len(calls), 4)
        self.assertEqual(naps, 2, "no backoff is paid after the final attempt")

    def test_a_late_resolution_failure_still_surfaces_its_own_status(self):
        """125 then a real failure reports the real failure, not 125."""
        status, calls, _ = self.run_recipe([125, 3])
        self.assertEqual(status, 3)
        self.assertEqual(len(calls), 2)


class CheckReposCommonFlatpaks(CheckReposBase):
    """`just check-repos` compares the pinned Common image's Brewfile against
    contracts/bluefin-desktop.toml before any flavor build runs (#1921).
    """

    def pinned_common_ref(self) -> str:
        args = dict(
            re.findall(r"^ARG ([A-Z_]+)=(\S+)$", (ROOT / "Containerfile").read_text(), re.M)
        )
        return f"{args['COMMON_IMAGE']}@{args['COMMON_IMAGE_SHA']}"

    def matching_common_apps(self) -> list[str]:
        apps = tomllib.loads((ROOT / "contracts/bluefin-desktop.toml").read_text())["flatpak"]["apps"]
        return [app for app in apps if app != "io.github.maniacx.BudsLink"]

    def test_extracts_pinned_common_brewfile_and_cleans_up_container(self):
        brewfile = "".join(f'flatpak "{app}"\n' for app in self.matching_common_apps())
        result, calls, podman_calls, naps = self.execute_recipe(
            [0], brewfile_text=brewfile, real_compare=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(naps, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(podman_calls[0], f"create {self.pinned_common_ref()} true")
        self.assertIn(
            "fake-common-cid:/system_files/bluefin/usr/share/ublue-os/homebrew/system-flatpaks.Brewfile",
            podman_calls[1],
        )
        self.assertEqual(podman_calls[2], "rm -f fake-common-cid")

    def test_common_brewfile_drop_fails_before_repo_availability(self):
        apps = self.matching_common_apps()
        dropped = apps[-1]
        brewfile = "".join(f'flatpak "{app}"\n' for app in apps[:-1])
        result, calls, podman_calls, naps = self.execute_recipe(
            [0], brewfile_text=brewfile, real_compare=True
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"missing: {dropped}; extra: none", result.stderr)
        self.assertEqual(naps, 0)
        self.assertEqual(calls, [], "a Common Flatpak mismatch must stop before dnf resolution")
        self.assertIn("rm -f fake-common-cid", podman_calls)

    def test_common_brewfile_addition_fails_before_repo_availability(self):
        apps = self.matching_common_apps()
        extra = "org.gnome.SimpleScan"
        brewfile = "".join(f'flatpak "{app}"\n' for app in apps + [extra])
        result, calls, podman_calls, naps = self.execute_recipe(
            [0], brewfile_text=brewfile, real_compare=True
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"missing: none; extra: {extra}", result.stderr)
        self.assertEqual(naps, 0)
        self.assertEqual(calls, [], "a Common Flatpak mismatch must stop before dnf resolution")
        self.assertIn("rm -f fake-common-cid", podman_calls)

    def test_common_podman_create_engine_failure_is_retried(self):
        brewfile = "".join(f'flatpak "{app}"\n' for app in self.matching_common_apps())
        result, calls, podman_calls, naps = self.execute_recipe(
            [0],
            brewfile_text=brewfile,
            real_compare=True,
            podman_create_codes=[125, 0],
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(naps, 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(1 for c in podman_calls if c.startswith("create ")), 2)

    def test_common_podman_create_gives_up_after_three_attempts(self):
        result, calls, podman_calls, naps = self.execute_recipe(
            [0], podman_create_codes=[125, 125, 125]
        )
        self.assertEqual(result.returncode, 125)
        self.assertEqual(naps, 2)
        self.assertEqual(calls, [])
        self.assertEqual(sum(1 for c in podman_calls if c.startswith("create ")), 3)

    def test_common_podman_cp_failure_cleans_up_and_is_not_retried(self):
        result, calls, podman_calls, naps = self.execute_recipe(
            [0], podman_cp_code=125
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(naps, 0)
        self.assertEqual(calls, [])
        self.assertIn("rm -f fake-common-cid", podman_calls)


if __name__ == "__main__":
    unittest.main()
