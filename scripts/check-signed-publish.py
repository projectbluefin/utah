#!/usr/bin/env python3
"""Fail when a workflow job publishes without signing, or signs unverified input.

Utah publishes OCI images and OCI artifacts from GitHub Actions. Pushing is not
proof of authorship: anyone who obtains `packages: write` on the package can
replace a published artifact, and a checksum pushed next to it authenticates
nothing, because the same hand replaces the checksum. A keyless signature bound
to the workflow file and ref that produced the artifact is the only evidence a
download carries that this repository's CI built it. #1726 found the weekly
installer medium published that way -- `oras push`, no `id-token`, no cosign --
after the same gap had been fixed by hand four times elsewhere in the factory.

So: a job publishes when one of its `run:` steps runs a publishing command.
That job must then grant `id-token: write` (job or workflow level) and sign what
it pushed -- `cosign sign`, `cosign sign-blob`, or
`actions/attest-build-provenance` -- so the signature is minted for the exact
artifact the job just uploaded. Exceptions live in
`.github/signed-publish-allowlist.txt`, one substring per line beside the reason
it is safe, like the pinned-fetches allowlist. The usual exception is a retag:
`skopeo copy --preserve-digests` of an already-signed digest keeps that digest's
signature, because the registry stores signatures by digest, not by tag.

This is a static guard over the committed workflows, not a registry audit: it
fails the pull request that introduces the gap instead of finding the gap weeks
after it shipped. A job that publishes by calling a reusable workflow is not
covered here -- the signing step belongs to that workflow's own job, which
`reusable-build.yml` does.

A signature also vouches for what went into the artifact (#2541). So a job that
signs must run a verification (`cosign verify`, `gh attestation verify` or
`verify-image-provenance.sh`) before it first pulls an image or artifact:
`podman pull`, `docker pull`, `oras pull`, `skopeo copy` from a registry, or
`--cache-from`. A step with `if:` or `continue-on-error:` does not count as
verification. The check reads the order of commands only: it cannot tell that
the verification covers the same reference as the pull.
"""

from __future__ import annotations

import re
import shlex
import sys
from pathlib import Path

import yaml

WORKFLOW_DIR = Path(".github/workflows")
ALLOWLIST = Path(".github/signed-publish-allowlist.txt")

# Commands that put bytes somewhere other users can fetch them. Each entry is
# the name printed in a finding and the pattern that recognises it.
PUBLISH_COMMANDS = (
    ("oras push", re.compile(r"\boras\s+push\b")),
    ("podman push", re.compile(r"\bpodman\s+(?:(?:manifest|image)\s+)?push\b")),
    ("docker push", re.compile(r"\bdocker\s+(?:(?:manifest|image)\s+)?push\b")),
    ("gh release", re.compile(r"\bgh\s+release\s+(?:create|upload)\b")),
    ("goreleaser release", re.compile(r"\bgoreleaser\s+release\b")),
    ("rclone", re.compile(r"\brclone\s+(?:copy|copyto|sync|move|moveto)\b")),
    ("aws s3", re.compile(r"\baws\s+s3\s+(?:cp|sync|mv)\b")),
)
SKOPEO_COPY = re.compile(r"\bskopeo\s+(?:-\S+\s+)*copy\b")
# A shell redirection word: `>`, `2>&1`, `>>log`, `&>log`.
REDIRECT = re.compile(r"(?:\d*|&)[<>]+[&|]?")
# A `skopeo copy` operand: a `transport:` reference, or a variable holding one.
IMAGE = re.compile(r"\$|[a-z-]+:")

# A signature the job mints for the artifact it just pushed. `cosign sign`
# covers sign-blob and sign-attestation as prefixes of one command family.
SIGNING_COMMANDS = (
    re.compile(r"\bcosign\s+sign\b"),
    re.compile(r"\bcosign\s+attest\b"),
)
SIGNING_ACTIONS = ("actions/attest-build-provenance",)

# Commands that bring bytes in from a registry, and those that check who made them.
PULL_COMMANDS = (
    ("podman pull", re.compile(r"\bpodman\s+(?:image\s+)?pull\b")),
    ("docker pull", re.compile(r"\bdocker\s+(?:image\s+)?pull\b")),
    ("oras pull", re.compile(r"\boras\s+pull\b")),
    ("--cache-from", re.compile(r"--cache-from\b")),
)
VERIFY_COMMANDS = (
    re.compile(r"\bcosign\s+verify(?:-attestation)?\s"),
    re.compile(r"\bgh\s+attestation\s+verify\b"),
    re.compile(r"\bverify-image-provenance\.sh\b"),
)

# Shell operators that end one command and start the next.
SEPARATORS = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")


def logical_lines(text: str) -> list[str]:
    """Join backslash continuations so a command is inspected as one line."""
    joined: list[str] = []
    parts: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.endswith("\\"):
            parts.append(stripped[:-1].strip())
            continue
        parts.append(stripped)
        joined.append(" ".join(part for part in parts if part))
        parts = []
    if parts:
        joined.append(" ".join(part for part in parts if part))
    return joined


def commands(text: str) -> list[str]:
    """Every command in a `run:` block, one per shell segment."""
    found: list[str] = []
    for line in logical_lines(text):
        if line.startswith("#"):
            continue
        for segment in SEPARATORS.split(line):
            segment = segment.strip()
            if segment and not segment.startswith("#"):
                found.append(segment)
    return found


def skopeo_operands(command: str) -> list[str] | None:
    """The image operands of a `skopeo copy`, or None when it cannot be parsed."""
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        return None
    operands: list[str] = []
    skip_target = False
    for word in words[1:]:
        if skip_target:
            skip_target = False
            continue
        if word.startswith("#"):
            break  # a trailing comment; `${x#y}` is not one
        redirect = REDIRECT.match(word)
        if redirect:
            # A bare `>` takes the next word as its target; `>log` and `2>&1` do not.
            skip_target = redirect.end() == len(word)
        elif IMAGE.match(word):
            operands.append(word)
    return operands


def skopeo_publishes(command: str) -> bool:
    """True when a `skopeo copy` writes to a registry (`docker://` destination)."""
    operands = skopeo_operands(command)
    if operands is None:
        return True  # unparseable: fail closed rather than guess
    # The first image is the source. Anything after it may be the destination,
    # wherever it sits; one held in a variable cannot be read: fail closed.
    return any(word.startswith(("docker://", "$")) for word in operands[1:])


def publishing_command(command: str) -> str | None:
    """The publishing command this shell segment runs, if it runs one."""
    for name, pattern in PUBLISH_COMMANDS:
        if pattern.search(command):
            return name
    if SKOPEO_COPY.search(command) and skopeo_publishes(command):
        return "skopeo copy"
    return None


def pulling_command(command: str) -> str | None:
    """The command this shell segment pulls from a registry with, if it does."""
    for name, pattern in PULL_COMMANDS:
        if pattern.search(command):
            return name
    if SKOPEO_COPY.search(command):
        operands = skopeo_operands(command)
        if operands is None or (operands and operands[0].startswith(("docker://", "$"))):
            return "skopeo copy"
    return None


def unverified_pull(job: dict) -> str | None:
    """The first pull the job runs before it has verified anything."""
    for step in job.get("steps") or []:
        enforced = "if" not in step and not step.get("continue-on-error")
        for command in commands(str(step.get("run", ""))):
            if enforced and any(p.search(command) for p in VERIFY_COMMANDS):
                return None
            pull = pulling_command(command)
            if pull:
                return pull
    return None


def signs(job: dict) -> bool:
    """True when the job runs a signing command or a provenance attestation."""
    for step in job.get("steps") or []:
        if any(action in str(step.get("uses", "")) for action in SIGNING_ACTIONS):
            return True
        for command in commands(str(step.get("run", ""))):
            if any(pattern.search(command) for pattern in SIGNING_COMMANDS):
                return True
    return False


def grants_oidc(workflow: dict, job: dict) -> bool:
    """True when `id-token: write` reaches the job.

    A job-level `permissions:` block replaces the workflow-level one entirely,
    so a job that declares its own scopes does not inherit OIDC from the
    workflow. Only a job without its own block reads the workflow's.
    """
    if "permissions" in job:
        block = job.get("permissions")
    else:
        block = workflow.get("permissions")
    return isinstance(block, dict) and block.get("id-token") == "write"


def allowlist(root: Path) -> list[str]:
    path = root / ALLOWLIST
    if not path.is_file():
        return []
    entries: list[str] = []
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            entries.append(stripped)
    return entries


def check(root: Path) -> tuple[list[str], int, int]:
    """Findings, workflows checked, and declaring jobs that passed."""
    allowed = allowlist(root)
    findings: list[str] = []
    checked = 0
    signed = 0
    for path in sorted((root / WORKFLOW_DIR).glob("*.yml")):
        document = yaml.safe_load(path.read_text()) or {}
        checked += 1
        for name, job in (document.get("jobs") or {}).items():
            if not isinstance(job, dict):
                continue
            pull = unverified_pull(job) if signs(job) else None
            if pull:
                finding = (
                    f"{path.relative_to(root)}: job {name}: {pull} runs before "
                    f"any verification in a job that signs"
                )
                if not any(entry in finding for entry in allowed):
                    findings.append(finding)
            published = []
            for step in job.get("steps") or []:
                for command in commands(str(step.get("run", ""))):
                    publish = publishing_command(command)
                    if publish and publish not in published:
                        published.append(publish)
            if not published:
                continue
            if grants_oidc(document, job) and signs(job):
                signed += not pull
                continue
            finding = (
                f"{path.relative_to(root)}: job {name}: {', '.join(published)} "
                f"publishes without a signature in the same job"
            )
            if any(entry in finding for entry in allowed):
                continue
            findings.append(finding)
    return findings, checked, signed


def main(argv: list[str] | None = None) -> int:
    root = Path(argv[0] if argv else ".").resolve()
    findings, checked, signed = check(root)
    if findings:
        print("Signing problems:", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        print(
            "Add `id-token: write` and run `cosign sign` (or sign-blob, or\n"
            "actions/attest-build-provenance) in that job, or add the job to\n"
            f"{ALLOWLIST} with the reason its publish is already verifiable.\n"
            "A job that signs must verify who made an image before it pulls it.",
            file=sys.stderr,
        )
        return 1
    print(
        f"checked {checked} workflows: all {signed} publishing jobs sign what they publish"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
