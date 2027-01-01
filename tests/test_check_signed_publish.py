"""Tests for scripts/check-signed-publish.py.

The gate fails a workflow job that publishes bytes without signing them in the
same job, so the next publishing step cannot land the way the weekly installer
medium did (#1726): pushed, unsigned, with a checksum that only proves the
download matches whatever the registry served.

These tests cover what counts as publishing (a push to a registry, a release
upload, a bucket copy, but not a pull or a local storage copy), what counts as
a signature (cosign sign, sign-blob, or a build-provenance attestation), the
`id-token: write` requirement, the allowlist, and the shipped tree.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-signed-publish.py"

COSIGN_INSTALLER = "sigstore/cosign-installer@881c63bd87e38389154debd8331404ce7ca8a3ab"


def load_module():
    spec = importlib.util.spec_from_file_location("check_signed_publish", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def publish_workflow(run: str, permissions: dict | None = None, steps: str | None = None,
                     job_permissions: dict | None = None) -> str:
    """A one-job workflow whose step runs `run`, with optional signing steps."""
    job = {
        "runs-on": "ubuntu-26.04",
        "steps": [{"name": "publish", "run": run}],
    }
    if job_permissions is not None:
        job["permissions"] = job_permissions
    if steps:
        job["steps"] += yaml.safe_load(steps)
    document = {"name": "test", "on": {"workflow_dispatch": None}, "jobs": {"publish": job}}
    if permissions is not None:
        document["permissions"] = permissions
    return yaml.safe_dump(document, sort_keys=False)


class SignedPublishTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".github/workflows").mkdir(parents=True)

    def write_workflow(self, text: str, name: str = "publish.yml") -> Path:
        target = self.root / ".github/workflows" / name
        target.write_text(text)
        return target

    def write_allowlist(self, text: str) -> None:
        (self.root / ".github/signed-publish-allowlist.txt").write_text(text)

    def find(self) -> list[str]:
        module = load_module()
        findings, _checked, _signed = module.check(self.root)
        return findings

    def run_script(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root)],
            capture_output=True,
            text=True,
        )


class VerifiedInputTests(SignedPublishTestCase):
    """A job that signs must verify before it pulls (#2541)."""

    SIGN = "- run: cosign sign --yes ghcr.io/org/app@sha256:aa\n"

    def findings_for(self, *steps: dict) -> list[str]:
        job = {"runs-on": "ubuntu-26.04", "steps": [*steps, *yaml.safe_load(self.SIGN)]}
        self.write_workflow(yaml.safe_dump({"on": {"workflow_dispatch": None}, "jobs": {"publish": job}}))
        return self.find()

    def test_every_unverified_pull_fails(self):
        for command in (
            'sudo podman pull -q "$SOURCE_REF"',
            "docker pull ghcr.io/org/img:testing",
            "oras pull ghcr.io/org/app:testing",
            'skopeo copy "docker://$REF" dir:out',
            "podman build --cache-from ghcr.io/org/img .",
        ):
            with self.subTest(command):
                findings = self.findings_for({"run": command})
                self.assertEqual(len(findings), 1, findings)
                self.assertIn("before any verification", findings[0])

    def test_a_verification_before_the_pull_passes(self):
        for command in (
            'bash iso/scripts/verify-image-provenance.sh "$REF"',
            'gh attestation verify "oci://$REF" --repo org/repo',
            'cosign verify "$REF" --certificate-identity x',
        ):
            with self.subTest(command):
                self.assertEqual(self.findings_for({"run": command}, {"run": 'podman pull "$REF"'}), [])

    def test_a_verification_that_cannot_stop_the_job_does_not_count(self):
        verify = 'bash iso/scripts/verify-image-provenance.sh "$REF"'
        pull = {"run": 'podman pull "$REF"'}
        for steps in (
            (pull, {"run": verify}),
            ({"run": verify, "continue-on-error": True}, pull),
            ({"run": verify, "if": "github.event_name == 'push'"}, pull),
        ):
            with self.subTest(steps=steps):
                self.assertEqual(len(self.findings_for(*steps)), 1)

    def test_the_installer_workflow_fails_without_its_verification(self):
        document = yaml.safe_load((ROOT / ".github/workflows/publish-installer.yml").read_text())
        job = document["jobs"]["publish"]
        job["steps"] = [s for s in job["steps"] if "verify-image-provenance.sh" not in s.get("run", "")]
        self.write_workflow(yaml.safe_dump(document, sort_keys=False), "publish-installer.yml")
        self.assertEqual(self.find(), [
            ".github/workflows/publish-installer.yml: job publish: podman pull "
            "runs before any verification in a job that signs"
        ])


class PublishDetectionTests(SignedPublishTestCase):
    def test_an_unsigned_oras_push_fails(self):
        # The instance from #1726, in miniature.
        self.write_workflow(publish_workflow("oras push ghcr.io/org/app:tag file.zst:application/zstd"))
        self.assertEqual(self.find(), [
            ".github/workflows/publish.yml: job publish: oras push "
            "publishes without a signature in the same job"
        ])

    def test_every_publishing_command_family_is_recognised(self):
        for command in (
            "podman push localhost/img docker://ghcr.io/org/img:tag",
            "podman image push localhost/img docker://ghcr.io/org/img:tag",
            "podman manifest push localhost/img docker://ghcr.io/org/img:tag",
            "docker push ghcr.io/org/img:tag",
            "docker image push ghcr.io/org/img:tag",
            "oras push ghcr.io/org/app:tag file.zst:application/zstd",
            "gh release upload v1 app.tar.gz",
            "gh release create v1 --notes x",
            "goreleaser release --clean",
            "rclone copy output/ remote:bucket/utah",
            "aws s3 cp output/bootable.raw s3://bucket/utah",
            "skopeo copy --all --preserve-digests docker://ghcr.io/org/img@sha256:aa docker://ghcr.io/org/img:tag",
        ):
            with self.subTest(command):
                self.write_workflow(publish_workflow(command))
                self.assertEqual(len(self.find()), 1, command)

    def test_a_skopeo_destination_behind_a_redirection_or_variable_is_publishing(self):
        # The destination is not always the last literal word. Redirections,
        # comments, subshells and global flags must still be seen: missing one
        # would let a job push unsigned while `just check` passes.
        for command in (
            "skopeo copy docker://org/src docker://ghcr.io/org/img:t > log",
            "skopeo copy docker://org/src docker://ghcr.io/org/img:t >>log",
            "skopeo copy docker://org/src docker://ghcr.io/org/img:t 2>&1 | tee log",
            "skopeo copy docker://org/src docker://ghcr.io/org/img:t # note",
            "skopeo copy docker://org/src docker://ghcr.io/org/img:t &",
            "skopeo copy docker://org/src docker://ghcr.io/org/img:t --authfile f",
            "( skopeo copy docker://org/src docker://ghcr.io/org/img:t )",
            "skopeo --debug copy dir:a docker://ghcr.io/org/img:t",
            "skopeo copy dir:${x##*/} docker://ghcr.io/org/img:t",
            'skopeo copy docker://org/src "$dest"',
            'skopeo copy docker://org/src "${dest}" &> log',
        ):
            with self.subTest(command):
                self.write_workflow(publish_workflow(command))
                self.assertEqual(len(self.find()), 1, command)

    def test_pulls_and_local_copies_are_not_publishing(self):
        for command in (
            "oras pull ghcr.io/org/app:tag",
            "podman pull ghcr.io/org/img:tag",
            "skopeo inspect docker://ghcr.io/org/img:tag",
            "skopeo copy containers-storage:localhost/img dir:/tmp/img",
            "skopeo copy docker://ghcr.io/org/img:tag dir:/tmp/img",
            "skopeo copy docker://ghcr.io/org/img:tag dir:/tmp/img > log",
            "skopeo copy docker://ghcr.io/org/img:tag dir:/tmp/img 2>&1 | tee log",
            "skopeo copy docker://ghcr.io/org/img:tag dir:/tmp/img &",
            "skopeo copy docker://ghcr.io/org/img:tag dir:/tmp/img --authfile f",
            "skopeo copy docker://ghcr.io/org/img:tag dir:/tmp/img # docker://x",
            "skopeo --debug copy docker://ghcr.io/org/img:tag dir:/tmp/img",
            "git push origin HEAD",
        ):
            with self.subTest(command):
                self.write_workflow(publish_workflow(command))
                self.assertEqual(self.find(), [], command)

    def test_a_comment_is_not_a_publish(self):
        # Prose that names the command, and a commented-out one, publish nothing.
        self.write_workflow(publish_workflow("# oras push is done elsewhere\n# podman push x dock"))
        self.assertEqual(self.find(), [])

    def test_every_workflow_file_is_scanned(self):
        self.write_workflow(publish_workflow("podman pull ghcr.io/org/img"), name="a.yml")
        self.write_workflow(publish_workflow("oras push ghcr.io/org/app:tag f"), name="b.yml")
        self.assertEqual(len(self.find()), 1)


class SignatureRequirementTests(SignedPublishTestCase):
    SIGNED_STEP = f"""
- name: Install cosign
  uses: {COSIGN_INSTALLER} # v4.1.4
- name: Sign
  run: |
    cosign sign --yes "ghcr.io/org/app@sha256:aa"
"""

    def test_id_token_and_cosign_sign_clear_a_publish(self):
        self.write_workflow(publish_workflow(
            "oras push ghcr.io/org/app:tag file.zst:application/zstd",
            job_permissions={"contents": "read", "packages": "write", "id-token": "write"},
            steps=self.SIGNED_STEP,
        ))
        self.assertEqual(self.find(), [])

    def test_cosign_sign_without_oidc_is_not_a_signature(self):
        # Keyless signing needs the OIDC token; a job that never grants it can
        # only fail at the sign step, after the bytes are already published.
        self.write_workflow(publish_workflow(
            "oras push ghcr.io/org/app:tag file.zst:application/zstd",
            steps=self.SIGNED_STEP,
        ))
        self.assertEqual(len(self.find()), 1)

    def test_oidc_without_a_signature_is_not_signed(self):
        self.write_workflow(publish_workflow(
            "podman push localhost/img docker://ghcr.io/org/img:tag",
            job_permissions={"contents": "read", "packages": "write", "id-token": "write"},
        ))
        self.assertEqual(len(self.find()), 1)

    def test_a_workflow_level_id_token_grants_a_job_without_its_own_block(self):
        self.write_workflow(publish_workflow(
            "oras push ghcr.io/org/app:tag f",
            permissions={"id-token": "write"},
            steps=self.SIGNED_STEP,
        ))
        self.assertEqual(self.find(), [])

    def test_a_job_permissions_block_replaces_workflow_level_oidc(self):
        # GitHub Actions replaces the workflow-level permissions with the
        # job's own block. A job that lists only contents/packages gets no
        # OIDC token even when the workflow grants id-token: write.
        self.write_workflow(publish_workflow(
            "oras push ghcr.io/org/app:tag f",
            permissions={"id-token": "write"},
            job_permissions={"contents": "read", "packages": "write"},
            steps=self.SIGNED_STEP,
        ))
        self.assertEqual(len(self.find()), 1)

    def test_workflow_level_read_does_not_grant_oidc(self):
        # A job that only reads at workflow level and inherits it cannot sign.
        self.write_workflow(publish_workflow(
            "oras push ghcr.io/org/app:tag f",
            permissions={"id-token": "read"},
            job_permissions=None,
            steps=self.SIGNED_STEP,
        ))
        self.assertEqual(len(self.find()), 1)

    def test_cosign_sign_blob_and_attestation_steps_count(self):
        for step in (
            '- name: Sign\n  run: cosign sign-blob --yes medium.zst --bundle medium.zst.sigstore.json\n',
            "- uses: actions/attest-build-provenance@v1\n  with:\n    subject-path: medium.zst\n",
        ):
            with self.subTest(step[:30]):
                self.write_workflow(publish_workflow(
                    "oras push ghcr.io/org/app:tag f",
                    job_permissions={"id-token": "write", "packages": "write", "attestations": "write"},
                    steps=step,
                ))
                self.assertEqual(self.find(), [])

    def test_signing_in_another_job_does_not_clear_the_publish(self):
        # Same-job is the rule: a signature minted by a later job signs a digest
        # it read from an output, after the unsigned bytes were already public.
        document = yaml.safe_load(publish_workflow("oras push ghcr.io/org/app:tag f"))
        document["jobs"]["sign"] = {
            "runs-on": "ubuntu-26.04",
            "permissions": {"id-token": "write"},
            "steps": [{"name": "Sign", "run": "cosign sign --yes ghcr.io/org/app@sha256:aa"}],
        }
        self.write_workflow(yaml.safe_dump(document, sort_keys=False))
        self.assertEqual(len(self.find()), 1)
        self.assertIn("job publish", self.find()[0])


class AllowlistTests(SignedPublishTestCase):
    def setUp(self):
        super().setUp()
        self.write_workflow(publish_workflow(
            'skopeo copy --all --preserve-digests "docker://$ref" "docker://${ref%@*}:testing"'
        ))

    def test_an_allowlisted_job_is_exempt(self):
        self.write_allowlist("# a signed digest retag\npublish.yml: job publish\n")
        self.assertEqual(self.find(), [])

    def test_a_command_scoped_entry_does_not_exempt_a_second_publisher(self):
        # The entry names the command it excuses, so another publishing step
        # added to the same job changes the finding text and fails the gate.
        self.write_workflow(publish_workflow(
            'skopeo copy --all --preserve-digests "docker://$ref" "docker://${ref%@*}:testing"\n'
            "gh release upload v1 medium.zst"
        ))
        self.write_allowlist(
            "# a signed digest retag\npublish.yml: job publish: skopeo copy publishes\n"
        )
        self.assertEqual(len(self.find()), 1)

    def test_a_comment_in_the_allowlist_is_not_an_entry(self):
        self.write_allowlist("# publish.yml: job publish because it is a retag\n")
        self.assertEqual(len(self.find()), 1)

    def test_no_allowlist_file_still_fails_the_finding(self):
        self.assertEqual(len(self.find()), 1)


class ShippedTreeTests(unittest.TestCase):
    """The real tree: every publisher signs, and the exceptions are named."""

    def test_the_shipped_tree_passes(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"checked \d+ workflows: all \d+ publishing jobs sign")

    def test_the_publishing_jobs_are_the_ones_this_repo_has(self):
        # A new unsigned publisher must move this number deliberately, never by
        # accident, and the kernel cache, installer and candidate pushes are the
        # three jobs that publish today.
        module = load_module()
        _findings, checked, signed = module.check(ROOT)
        self.assertGreaterEqual(checked, 10)
        self.assertEqual(signed, 3)

    def test_the_allowlist_holds_only_the_signed_digest_retags(self):
        # Both entries are retags: promote-to-testing moves :testing, rollback
        # moves :stable. Each copies a digest the build already signed, so the
        # signature (stored by digest) comes along.
        entries = [
            line for line in (ROOT / ".github/signed-publish-allowlist.txt").read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertEqual(
            entries,
            [
                "post-testing-e2e.yml: job promote-to-testing: skopeo copy publishes",
                "rollback-stable.yml: job rollback: gh release, skopeo copy publishes",
            ],
        )
        run = yaml.safe_load((ROOT / ".github/workflows/post-testing-e2e.yml").read_text())
        step = "\n".join(
            s.get("run", "") for s in run["jobs"]["promote-to-testing"]["steps"]
        )
        self.assertIn("skopeo copy --all --preserve-digests", step)
        self.assertIn(':testing"', step)
        rollback = yaml.safe_load((ROOT / ".github/workflows/rollback-stable.yml").read_text())
        copy = "\n".join(s.get("run", "") for s in rollback["jobs"]["rollback"]["steps"])
        self.assertIn("skopeo copy --preserve-digests --all", copy)
        self.assertIn(':stable"', copy)
        # The release in that job is the audit record of the rollback, not an
        # uploaded artifact.
        self.assertIn("gh release create", copy)
        self.assertNotIn("gh release upload", copy)

    def test_the_allowlisted_jobs_do_not_push_new_bytes(self):
        # The reason the entries are safe: they copy an existing signed digest,
        # so the signature (stored by digest) comes along. A job that builds or
        # pushes new bytes would not qualify and must sign instead.
        for workflow, job in (
            ("post-testing-e2e.yml", "promote-to-testing"),
            ("rollback-stable.yml", "rollback"),
        ):
            with self.subTest(workflow):
                document = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text())
                steps = "\n".join(s.get("run", "") for s in document["jobs"][job]["steps"])
                for command in (
                    "podman push",
                    "oras push",
                    "docker push",
                    "build-ghcr",
                    "gh release upload",
                    "aws s3 cp",
                    "rclone copy",
                ):
                    self.assertNotIn(command, steps)


if __name__ == "__main__":
    unittest.main()
