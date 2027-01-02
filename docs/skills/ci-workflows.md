---
name: ci-workflows
version: "1.8"
last_updated: "2026-12-21"
id: ci-workflows
one_line_purpose: Navigate Utah's build, promote, and sync workflow topology.
entry_point: docs/skills/ci-workflows.md
category: ci-ops
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: []
tags: [ci, workflows, actions, promotion]
description: >-
  Build and contract jobs, promotion, branch sync, parity and extension
  update workflows, reusable actions and Renovate pins. Use when editing
  GitHub Actions or debugging CI.
metadata:
  type: reference
---

# CI Workflows

This overview covers the build, promotion, branch-sync, parity-sync, and
post-build verification workflows, not the complete workflow inventory:

- `.github/workflows/candidate-common.yml` -- manual dispatch from trusted
  `main` only, with one full Common commit ID. That commit must be on Common
  `main` (`git merge-base --is-ancestor`; owner decision on #1214), so
  unreviewed Common code never reaches a job holding `packages: write`.
  Common is built once
  from its actual source in an isolated runner-temp checkout without inherited
  credentials or environment (`env -i`, so no user D-Bus session: that
  `podman build` names `--cgroup-manager=cgroupfs`, or crun asks the system
  bus for systemd cgroups and every `RUN` fails). Native flavors consume its local layer through
  `COMMON_IMAGE_REF`, with `COMMON_IMAGE`/`COMMON_IMAGE_SHA` naming that
  layer's digest so `provenance.json` records the candidate, not the pin
  (`just build-ghcr` refuses an override without them); ordinary builds
  retain the existing pin. Each job uses
  the verified kernel cache, canonicalizes gzip layer bytes before booting its
  real local candidate through the gnome-setup install medium (`iso/raw`:
  build, GUI install into LUKS2, first boot, initial setup, `bootc switch`
  and rollback; #1569). Publication follows
  these gates and rejects digest changes or existing candidate tags, then signs
  the pushed digest with keyless `cosign sign` and verifies it as
  `candidate-common.yml@refs/heads/main` (#1726), so a candidate image is
  published the way every other digest here is. The
  `candidate-manifest/candidate-manifest.json` artifact binds source commits,
  Common layer and native image digests; full configured testsuite suites use
  those digests. The testsuite call is pinned to the reviewed `# v1` commit
  post-testing-e2e.yml runs (Renovate moves `uses:` and `test_ref` together),
  and the manifest's `testsuite_sha` is read from that pin. No promotion tags or
  statuses move. Feature-branch dispatches fail closed: reviewed workflow code
  must land on main before proof. Same-job local ISO execution does not broaden
  the external-image provenance verifier. Green is not
  release-ready evidence.

- `.github/workflows/build.yml` -- pull requests, merge queue groups
  (`merge_group`), pushes to `testing`, a manual dispatch. Top-level
  `permissions: {}`; each job grants its own. Cancels in-progress runs per
  workflow and ref for pull requests only. The independent `pinned_fetches`
  job runs the shared download-pinning gate in fail mode, including on merge
  groups and dispatches. Its documented substring exceptions live in
  `.github/pinned-fetches-allowlist.txt`; review them when their fetches change.
  The `zizmor` job (`Audit GitHub Actions`) fails on a workflow-safety finding
  of medium severity and confidence or higher. Accept one only with an inline
  `# zizmor: ignore[rule]` and a comment that says why.
  The contract checkout fetches extension submodules in a separate
  five-attempt, serialized retry step because external hosts can transiently
  return 5xx responses. CI passes `--force` so an interrupted clone that left an
  empty submodule worktree is re-checked out. `merge-queue.yml`'s image job
  fetches them the same way. The same helper is used by the
  local `just check` preflight without `--force`; it fills in only submodules
  an interrupted clone left without files and preserves custom submodule URLs
  and uncommitted extension changes.
  Every flavor, including main, uses the kernel cache image as its base;
  keep workflow comments in sync with the artifacts `Containerfile.kernel`
  actually produces when the cache changes.
  A merge group also runs `contract`, but `kernel_cache`, `build_main` and
  `build_kernel` skip it because they push and sign (see `merge-queue.yml`
  below). `build_lockdown` builds `main` with `KERNEL_LOCKDOWN=true` on pull
  requests that touch an input listed in `contract`'s "Detect kernel lockdown
  inputs" step; it publishes nothing and is skipped everywhere else.
  `build_main` waits for it and does not run if it fails, so the required
  `build_main` check stays missing and the pull request cannot merge. A dispatch
  with `contract_only=true` skips the publication jobs and `dispatch-iso`.
  Publishing dispatches (`contract_only=false`) must target `testing`; a
  dispatch from any other ref, including the Actions UI default `main`,
  fails unless `contract_only=true`. An optional `sha` input must equal the
  dispatched ref's `github.sha`, so a sync race fails closed and `testing`
  waits for the next sync or nightly run.
  With the default `review_vm=false`, only the source checks run. Set
  `review_vm=true` as well to build a disposable image on the runner, build
  the gnome-setup medium (`iso/raw`) from it, install it with `raw_e2e.py`
  and retain test evidence (never the medium or the disk);
  `review_all_flavors` expands that job from main flavors to every flavor in
  `config/flavors.json`, and `review_backend` picks the medium's bootc
  backend (`auto`, `composefs` or `ostree`; #1129). This path has read-only
  registry access and never publishes or signs the review image. For
  kernel-cache consumers, first build the matching signed cache through the
  normal pipeline.
- `.github/workflows/merge-queue.yml` -- `merge_group` only. The `main`
  ruleset requires `contract` and `build_main / Check all testing builds
  successful`; the merge queue waits for both on its own commit. The second
  name is normally the aggregate of `build.yml`'s call to the pinned
  `projectbluefin/actions` reusable build, which pushes, signs, attests and
  opens issues for every event other than `pull_request`, so it must never
  run on a queue ref. This workflow reports the same name from a matrix of
  `just build-ghcr utah testing <flavor>` over `scripts/flavors.py list-main`,
  the local path `review_vm` uses, with a token
  limited to `contents: read` and `packages: read`. It is a separate file
  because a skipped job of the same name in `build.yml` would report a second
  `build_main / Check all testing builds successful` on every pull request.
  Rechunking, SBOM and signatures are publication steps and stay on
  `testing`. `tests/test_merge_queue.py` holds the name, the trigger, the
  read-only permissions, and the absence of any push, sign, attest, issue or
  dispatch step.
- `.github/workflows/sync-main-to-testing.yml` -- source pushes to `main`,
  nightly cron, and manual dispatch; syncs `testing` on every push and then
  explicitly dispatches the testing build when the synced commits touch an
  image input (`scripts/sync_needs_build.py`). Nightly and manual runs always
  build, and an unreadable or truncated compare rebuilds rather than guessing.
  Token-authenticated branch pushes alone do not start CI.
- `.github/workflows/update-gnome-extensions.yml` -- weekly and manual
  submodule updates. `prepare-gnome-extension-bumps.py` validates each
  tracked-branch head; missing or invalid metadata keeps that source pinned,
  warns in the run summary, and does not block other candidates. Extensions
  in `ARCHIVES` ship from a pinned, sha256-checked zip, so their gitlink is
  never bumped alone (#1290): move it by hand with the archive URL and digest.
  It uses the
  metadata paths in `scripts/verify-gnome-extensions.py`
  (`SOURCE_EXTENSIONS`); update that map when adding an extension. Paths are
  passed as argv and `shell-version` values are allow-listed in the report.
  Trusted `main` alone may mint a repository-scoped Mergeraptor App token,
  with contents and pull-request write permissions, after metadata
  preparation. The token creates or updates the proposal and is revoked
  afterward; it is never passed to extension code. App-authenticated PR
  events start the normal contract and image-build workflows on the exact
  proposed head, unlike the old `GITHUB_TOKEN` proposal followed by a
  contract-only dispatch (#1073). Do not dispatch a publishing build on the
  candidate branch or fabricate required-check statuses.
  Hive's authenticated review, required checks, holds and soak still govern
  landing; this producer does not arm native auto-merge or relax those gates.
  A successful image build is not proof of a reported rendering/CPU fix; keep
  such an issue open until runtime evidence addresses it.
- `.github/workflows/image-baselines.yml` -- weekly and manual
  re-measurement of the Dakota and Utah image baselines (Dakota is the only
  parity target; see `baselines/README.md`). Like the
  extension updater, trusted `main` alone mints a repository-scoped Mergeraptor
  App token after `just baselines` has run, and uses it only to create or
  update the proposal, so the normal contract and image-build checks run on
  the proposed head. The measurement step keeps the read-only job token.
- `.github/workflows/post-testing-e2e.yml` -- successful non-PR testing builds
  explicitly dispatch this, or manually supply a successful testing build run ID.
  Its `promote-to-testing` job needs the `gnome-setup` install (every
  flavor), `testsuite` and `upgrade-lifecycle` jobs. Only when all pass does it record per-digest evidence and move
  `:testing` through a monotonic ratchet; a red testsuite leg blocks
  promotion, with no override (#1329). The release gate requires that evidence for the exact
  `:testing` digests and re-runs `smoke,common`. Its `documentation` job
  opens the README evidence-link PR with a repository-scoped Mergeraptor App
  token, minted only on trusted `main`, like the extension updater.
  See [testsuite triage](ci-workflows/references/testsuite-triage.md) for
  known failures and [iso-e2e](ci-workflows/references/iso-e2e.md) for the
  ratchet.
- `.github/workflows/rerun-e2e-infra-failures.yml` -- after a failed first
  attempt of Post-Testing E2E, `scripts/e2e-infra-rerun.py` classifies every
  failed job, including `gnome-setup` installer jobs, against a short infra
  signature list. Only when all match does it re-run the failed jobs once,
  behind the `e2e-infra-retry-wait` environment's wait timer. Any unexplained
  failed job vetoes the re-run, including an installer failure alongside
  testsuite failures matching known infra signatures. See [infra re-run](ci-workflows/references/iso-e2e.md#infra-re-run).
- `.github/workflows/rerun-startup-failures.yml` -- every three hours,
  `scripts/rerun-startup-failures.py` re-dispatches sync-main-to-testing, the
  testing build and Post-Testing E2E when GitHub never started their newest
  run, which sends no `workflow_run` event for the re-run above to see. See
  [startup failures](ci-workflows/references/iso-e2e.md#startup-failures).
- `.github/workflows/image-installer.yml` -- nightly, manual dispatch,
  pull requests touching `iso/raw/**`, and called by Post-Testing E2E
  (`gnome-setup` job) on every tested digest; that job is the install gate
  for `:testing` (#1569). The experimental image-based installer
  of ADR-0001 (`docs/adr/0001-image-based-installer.md`): builds a raw bootc
  medium on each flavor's current `:testing` digest (main only unless
  `all_flavors`), shrinks it, drives gnome-setup through a LUKS2 install,
  first boot, gnome-initial-setup, bootc switch and rollback with
  screenshots. Read-only permissions and no tag moves of its own;
  `tests/test_image_installer.py` holds that, and fails any other workflow
  whose text (comments too) names `image-installer` besides
  post-testing-e2e.yml: say "the installer E2E" instead. Details:
  [image-installer](local-testing/references/image-installer.md).
- `.github/workflows/publish-installer.yml` -- weekly Monday 09:41 UTC and
  manual dispatch, from `main` only, because the signing identity users verify
  is bound to that ref. Builds the install medium on the exact `:testing`
  digest without debug kargs, pushes and signs it, and moves its tags only
  after verifying the signature. The checksum inside the artifact cannot vouch
  for it: whoever replaces the artifact replaces the checksum too (#1726). See
  [image-installer](local-testing/references/image-installer.md).
- `.github/workflows/execute-release.yml` -- promotion pushes to `main`,
  manual dispatch and a daily 06:00 UTC check retag `:stable`. The daily run
  releases whenever `:testing` points at a different digest than `:stable` (or
  `:stable` is missing) unless a rollback has paused releases. There is no minimum age.
  A skip posts a `::notice` explaining why.
  `scripts/release-trigger.py` checks for a successful manual retag after
  the latest rollback
  ([release-cadence](ci-workflows/references/release-cadence.md)). Its
  `e2e-evidence` job gates every release on
  the E2E evidence recorded for the exact digests `:testing` points at, not on
  the `testing` branch tip, then hands the reusable release the
  commit-addressed source tags it verified.
- `.github/workflows/rollback-stable.yml` -- manual dispatch from trusted
  `main` only; `dry_run=true` previews. Give it a previous
  `testing-<yyyymmdd>-<sha>` tag and a reason. A `sha256` digest is accepted
  too, but applies to every flavor, so normally use the shared dated tag.
  Images without both post-testing and testsuite evidence are refused, with no
  override. Registry updates are not atomic: a failed copy can leave a partial
  set. The audit prerelease is published before any copy, so it records intent,
  not success; inspect the linked run and current digests before retrying.
  Publishing the audit pauses the daily check and promotion pushes across
  all flavors, even if no copy succeeded. The rollback attempts the copies
  before opening or updating the issue, even if a copy fails. Run
  `execute-release.yml` by hand
  on `main` to resume. A successful manual retag closes the issue. Tests live in
  `tests/test_rollback_stable.py` and `tests/test_release_trigger.py`.
- `.github/workflows/graduation-check.yml` -- weekly and manual
  measurement of advisory gates. `scripts/graduation-check.py` grades only
  completed runs with a gate-job conclusion: missing jobs, cancelled runs,
  skipped jobs and neutral jobs are noise, while failures and both GitHub
  timeout spellings count against the bar. A ready report is advisory only;
  promotion still requires a maintainer to review and change enforcement.
  `scripts/green_contract.py` (in `just check`) then requires a blocking gate
  to be enforced by `promote-to-testing`: directly in `needs`, or, for a gate
  in a reusable workflow, through a `needs` job that calls that workflow with
  effective `with:` inputs matching any `with:` declared on the gate.
  `composefs_lifecycle` graduated to blocking in #2267 through the
  `gnome-setup` caller of `image-installer.yml`'s `e2e` job; `gnome-setup`
  passes `backend: composefs` explicitly (#2270) so a kernel without the btrfs
  fs-verity fix fails the gate rather than silently falling back to `ostree`.
  When a gate declares `with:` inputs on a reusable workflow, both
  `scripts/graduation-check.py` and `scripts/detect-dead-gates.py` resolve
  matching caller workflows and jobs via `scripts/green_gate_callers.py` and
  grade only the `<caller> / <job>` legs from callers whose effective `with:`
  inputs satisfy the gate, returning no runs instead of counting standalone
  runs of the reusable workflow when no caller matches (#2278).
- `.github/workflows/prow.yml` -- slash commands on issues and pull requests,
  roster authorization via `projectbluefin/.project/.github/workflows/prow-authorize.yml`,
  issue transfers via `prow-transfer.yml`, and label syncing via
  `cncf/prow-github-actions`. Labels and configuration are centrally defined in
  `projectbluefin/.project/prow.yaml`, and approvers are read from the root `OWNERS`
  file, kept in sync with `maintainers.yaml`. Run `label-sync` via manual
  `workflow_dispatch` on Actions → Prow after merge and after every change to
  `projectbluefin/.project/prow.yaml` to initialize or update repository labels.
  A separate Sunday 03:37 UTC cron also syncs labels. Merge reconciliation runs
  `sweep lgtm` every four hours at minute 37; other supported events run `lgtm`.
  The four-hour backstop trades scheduled runner use for up to four hours of
  reconciliation delay plus GitHub scheduling delays, not immediate CI-green
  handling. Existing review, check, and queue protections are unchanged.
- `.github/workflows/pages.yml` -- pushes to `main` touching `site/`, the
  two manifests or `scripts/generate-site-data.py`, and manual dispatch,
  publish the status page to GitHub Pages in one job: check the committed
  package data, run `tests.test_site`, upload `site/` once, deploy. Right
  after the upload, `actions/deploy-pages` can list no artifact (`Found 0
  artifact(s)` then `No artifacts named "github-pages"`; actions/deploy-pages#451,
  runs #83–#86 in November 2026), so the deploy step is retried after 5, 20
  and 60 s. Never retry the upload and never re-run the failed job: a second
  `github-pages` artifact in the run fails every later lookup with `Multiple
  artifacts`. Re-dispatch the workflow instead. `tests/test_site.py` holds
  the single upload and the retries; drop them once actions/deploy-pages#455
  is released.

CI delegates builds, vulnerability reporting, keyless signatures, provenance,
and caching to `projectbluefin/actions@v1` (originated as a `docs/building.md`
design bullet; now lives in this skill). The reusable workflow skips package
update-interval xattrs, rechunking, and SBOM steps on `testing` by default.
Both Utah image jobs explicitly set `rechunk: "true"`, opting the testing
stream into those steps (#226; actions#557). This does not settle published
chunkah layer order: `scripts/check-reproducible-build.sh` compares native
`RootFS.Layers`, not the post-rechunk image (#313; actions#591).

## Merge queue

Since 2026-11-18 `main` requires the merge queue (ruleset 22705160: squash,
groups of up to 5, 120-minute check timeout, merge only when every check
passes). Strict freshness is off since 2026-11-18, after the first queue group
the hive enqueued (#1335) passed: the queue tests each entry on top of `main`
and the entries ahead of it instead.

Automations that merge into `main`, and what each needs under a required
queue:

| Automation | How it merges | Under a required merge queue |
| --- | --- | --- |
| `prow.yml` (tide, `cncf/prow-github-actions` v3.5.0 run through `projectbluefin/.project`'s `prow-run.yml`; `tide.merge_queue: auto`, `merge_method: squash` in `projectbluefin/.project/prow.yaml`) | On `lgtm` + `approved`, enqueues with `enqueuePullRequest` on a mergeraptor App installation token, as `mergeraptor[bot]` | Works: App events start `merge_group` runs (chairlift#792 was queued this way on 2026-11-15, and its group checks started 18 s later). If the App token can't be created, `prow-run.yml` falls back to the job's `GITHUB_TOKEN`; a group enqueued that way gets no `merge_group` runs and times out, so a maintainer clicks "Merge when ready" |
| Renovate (`renovate.json`, `local>projectbluefin/renovate-config` = `config:recommended`, plus the org-wide `org-inherited-config.json` that every repository inherits) | Automerges digest, pin, patch and minor updates once checks pass (`automergeType: pr`, squash); a major update never automerges and waits for a person. `renovate.json` turns automerge off for the `utah-packages` digest group, the OGC gaming kernel (`OpenGamingCollective/linux`), and the 10 human-merge-path workflows | Works: Renovate's own merge enqueues the pull request as `mergeraptor[bot]` (for example #1556 and #1563), and Hive enqueues Renovate pull requests too (#1669, #1671). On the human-merge paths Hive merges only a pin-only update; anything else there waits for a maintainer |
| `update-gnome-extensions.yml`, `image-baselines.yml` | Open or maintain pull requests only | A maintainer (or prow) enqueues |
| `sync-main-to-testing.yml` | Pushes `testing`, not `main` | Unaffected |

Prow's App token asks for contents, issues, pull requests, commit statuses and
Actions write: `statuses:write` for exact-head LGTM binding and `actions:write`
for `/test`, `/retest` and `/ok-to-test`. The org's mergeraptor installation
grants all five (`statuses:write` accepted 2026-11-14,
projectbluefin/.project#36); chairlift and common run the same caller.

### A run that "likely failed because of a workflow file issue"

A run with no jobs and that banner means GitHub rejected the workflow file
itself, so nothing in it ran. The usual cause here is a `needs:` entry naming a
job that does not exist (2026-11-26: `gnome-setup` still needed
`production-iso`, an artifact name, after #1508 dropped that job; every
Post-Testing E2E run on `main` failed instantly and `:testing` stopped moving).
`tests/test_image_installer.py` now asserts every `needs` in
`post-testing-e2e.yml` names a real job, and `actionlint` reports `job-needs`
for it.

## Unattended landing

Arm GitHub's **native auto-merge** on a PR to land it unattended: Hive, a
Renovate rule with platform automerge enabled, or a maintainer can do this.
Merely opening a PR does not arm it. Required checks, reviews and the merge
queue still apply.

`.github/workflows/update-armed-prs.yml` updates armed PRs that GitHub reports
as `BEHIND`. It uses a mergeraptor App token because `GITHUB_TOKEN` updates
start no CI. With strict freshness off, GitHub does not normally report
`BEHIND`, so expect it to do nothing. Conflicts need the author or Hive.

## Detailed workflow references
- [Package snapshot proof](ci-workflows/references/package-snapshot.md)
- [Contract gate](ci-workflows/references/contract-gate.md)
- [Kernel cache and build matrix](ci-workflows/references/kernel-and-build.md)
- [ISO end-to-end verification](ci-workflows/references/iso-e2e.md)
- [Release cadence and factory pin](ci-workflows/references/release-cadence.md)
- [Testsuite triage runbook](ci-workflows/references/testsuite-triage.md)

## Verification

Every published artifact carries a keyless signature made by the job that
published it, and `scripts/check-signed-publish.py` (inside `just check`)
enforces that for new publishing steps: a workflow job whose `run:` block
pushes to a registry (`oras push`, `podman push`, `skopeo copy` to a
`docker://` destination) or to a release/bucket (`gh release`, `goreleaser`,
`rclone`, `aws s3`) must grant `id-token: write` and run `cosign sign`,
`cosign sign-blob` or `actions/attest-build-provenance` in that same job.
Exceptions go in `.github/signed-publish-allowlist.txt` with the reason, like
the pinned-fetches allowlist; today there are two, both retags: the `:testing`
promotion and the `:stable` rollback, each copying an already-signed digest
(`--preserve-digests`) so the signature travels with it (the rollback's
`gh release` is an audit note with no assets). A checksum pushed beside an
artifact is not a signature -- whoever can
replace the artifact replaces the checksum -- which is how the weekly installer
medium shipped unsigned until #1726.

The same script checks inputs (#2541): a job that signs must run `cosign verify`,
`gh attestation verify` or `verify-image-provenance.sh` before it first pulls
from a registry (`podman pull`, `docker pull`, `oras pull`, `skopeo copy`,
`--cache-from`). It reads command order only, not which reference was verified,
so keep a per-workflow test for that (`tests/test_image_installer.py`).

Python packages installed by CI must use exact `==` versions, directly or
through a pinned requirements file. `just check` enforces this for workflow
run steps and Justfile recipes with `tests/test_python_install_pins.py`; see
[the contract gate](ci-workflows/references/contract-gate.md#python-install-pins)
for supported command forms and requirements-file rules.

```bash
just check
pre-commit run actionlint --all-files
```
