"""A kernel build must consume exactly the verified cache, or fail before build."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JUST = shutil.which("just")


@unittest.skipUnless(JUST, "just is required to execute the build recipe")
class KernelCacheSigningTests(unittest.TestCase):
    def run_recipe(self, *, verifier: bool = True, valid: bool = True, flavor: str = "gaming",
                   extra_env: dict | None = None):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            tools = base / "bin"
            tools.mkdir()
            for name in ("bash", "python3", "date", "git", "sha256sum", "cut", "cat", "dirname"):
                tools.joinpath(name).symlink_to(shutil.which(name))
            builds = base / "builds"
            verification = base / "verification"
            podman = tools / "podman"
            podman.write_text(
                '#!/bin/bash\n'
                'if [ "$1" = inspect ]; then\n'
                '  printf \'[{"Config":{"Labels":{"org.opencontainers.image.revision":"%s"}}}]\\n\' '
                '"$(git rev-parse HEAD)"\n'
                '  exit 0\n'
                'fi\n'
                'printf \'%s\\n\' "$*" >> "$BUILDS"\n')
            podman.chmod(0o755)
            skopeo = tools / "skopeo"
            skopeo.write_text(
                '#!/bin/bash\n'
                'if [ "$1" = inspect ]; then\n'
                '  printf \'%s\\n\' \'{"Digest":"sha256:accepted"}\'\n'
                'fi\n')
            skopeo.chmod(0o755)
            if verifier:
                cosign = tools / "cosign"
                cosign.write_text(
                    '#!/bin/bash\nprintf \'%s\\n\' "$*" > "$VERIFICATION"\n'
                    f'exit {0 if valid else 1}\n')
                cosign.chmod(0o755)
            rendered = subprocess.run(
                [JUST, "--justfile", str(ROOT / "Justfile"), "--working-directory",
                 str(ROOT), "--dry-run", "build-ghcr", "utah", "testing", flavor],
                check=True, capture_output=True, text=True)
            env = {
                "PATH": str(tools), "HOME": str(base), "GITHUB_ACTIONS": "false",
                "BUILDS": str(builds), "VERIFICATION": str(verification),
                **(extra_env or {}),
            }
            result = subprocess.run(
                ["/bin/bash", "-c", rendered.stdout + rendered.stderr],
                cwd=ROOT, env=env, capture_output=True, text=True)
            return (result, builds.read_text() if builds.exists() else "",
                    verification.read_text() if verification.exists() else "")

    def test_missing_verifier_stops_before_build(self):
        result, builds, _ = self.run_recipe(verifier=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cosign is required", result.stderr)
        self.assertEqual(builds, "")

    def test_untrusted_cache_stops_before_build(self):
        result, builds, verification = self.run_recipe(valid=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("utah-kernel-cache@sha256:accepted", verification)
        self.assertEqual(builds, "")

    def test_build_uses_verified_digest_not_mutable_tag(self):
        result, builds, verification = self.run_recipe()
        self.assertEqual(result.returncode, 0, result.stderr)
        accepted = "ghcr.io/projectbluefin/utah-kernel-cache@sha256:accepted"
        self.assertIn(f"verify {accepted}", verification)
        self.assertIn(f"--build-arg BASE_IMAGE={accepted}", builds)
        self.assertNotIn("BASE_IMAGE=ghcr.io/projectbluefin/utah-kernel-cache:", builds)

    def test_no_saved_layers_are_read_from_or_written_to_the_registry(self):
        # podman reuses a cached layer without checking who pushed it, and what
        # this recipe builds gets signed (#2541). The fake skopeo above says the
        # package is readable; "1" is what the publishing workflow sets.
        for write in ("0", "1"):
            with self.subTest(REGISTRY_CACHE_WRITE=write):
                result, builds, _ = self.run_recipe(extra_env={"REGISTRY_CACHE_WRITE": write})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("--file Containerfile", builds)
                self.assertNotIn("--cache-from", builds)
                self.assertNotIn("--cache-to", builds)

    def test_main_also_builds_on_the_verified_cache(self):
        # main's distribution kernel is the cache image's patched Fedora build;
        # the pristine Hummingbird base would ship the btrfs fs-verity bug.
        result, builds, verification = self.run_recipe(flavor="main")
        self.assertEqual(result.returncode, 0, result.stderr)
        accepted = "ghcr.io/projectbluefin/utah-kernel-cache@sha256:accepted"
        self.assertIn(f"verify {accepted}", verification)
        self.assertIn(f"--build-arg BASE_IMAGE={accepted}", builds)


class KernelCacheLookupTests(unittest.TestCase):
    def test_digest_lookups_skip_the_tag_list(self):
        # Without --no-tags, skopeo also lists every tag of the cache package,
        # and a failed listing stops the build although the digest is known.
        lookups = re.findall(r"skopeo inspect .*docker://.*", (ROOT / "Justfile").read_text())
        self.assertTrue(lookups)
        for command in lookups:
            with self.subTest(command=command):
                self.assertIn("--no-tags", command)


if __name__ == "__main__":
    unittest.main()
