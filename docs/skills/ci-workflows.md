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
  the external-image provenance verifier. DEBUG=0 media keeps the existing
  SELinux-permissive live-media caveat; green is not release-ready evidence.

- `.github/workflows/build.yml` -- pull requests, merge queue groups
  (`merge_group`), pushes to `testing`, a manual dispatch. Top-level
  `permissions: {}`; each job grants its own. Cancels in-progress runs per
  workflow and ref for pull requests only. The independent `pinned_fetches`
  job runs the shared download-pinning gate in fail mode, including on merge
  groups and dispatches. Its documented substring exceptions live in
  `.github/pinned-fetches-allowlist.txt`; review them when their fetches change.
  The contract checkout fetches extension submodules in a separate
  five-attempt, serialized retry step because external hosts can transiently
  return 5xx responses. CI passes `--force` so an interrupted clone that left an
  empty submodule worktree is re-checked out. The same helper is used by the
  local `just check` preflight without `--force`; it fills in only submodules
  an interrupted clone left without files and preserves custom submodule URLs
  and uncommitted extension changes.
  Every flavor, including main, uses the kernel cache image as its base;
  keep workflow comments in sync with the artifacts `Containerfile.kernel`
  actually produces when the cache changes.
  A merge group also runs `contract`, but `kernel_cache`, `build_main` and
  `build_kernel` skip it because they push and sign (see `merge-queue.yml`
  below). A dispatch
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
  the local path `review_vm` uses, with `REGISTRY_CACHE_WRITE=0` and a token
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
  A successful image build is not proof of a reported rendering/CPU fix:
  retain #992/#997 until actual runtime evidence addresses them.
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
  flavor) and testsuite jobs; fisherman's jobs and the tacklebox ISO left
  the pipeline (#1569). Only when all pass does it record per-digest evidence and move
  `:testing` through a monotonic ratchet; a red testsuite leg blocks
  promotion, with no override (#1329). The promotion to `main` sets
  `run_e2e: false`; the release gate requires that evidence for the exact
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
  manual dispatch, from `main` only (the signing identity is bound to that
  ref). Ships the experimental
  image-based installer's live medium to ghcr so people outside CI can try it
  (docs/adr/0001-image-based-installer.md): per flavor it builds the same
  live-capable layer and raw medium on the exact `:testing` digest as the
  E2E track, but with no debug kargs, bakes the Flatpaks into the medium's
  stateful /var, shrinks it, compresses the finished medium with
  `zstd -19 --long=31`, writes a SHA-256 checksum, pushes both with oras
  (v1.4.0) as an OCI artifact to the `staging` tag of
  `ghcr.io/projectbluefin/<image>-installer`, signs the digest the registry
  accepted with keyless `cosign sign` and verifies it against
  `publish-installer.yml@refs/heads/main` -- the identity the README's
  `cosign verify` names (#1726) -- and only then moves `testing` and
  `testing-YYYYMMDD` to that digest. The checksum inside the artifact cannot
  vouch for it: whoever replaces the artifact replaces the checksum too.
  Like the E2E track it is deliberately non-blocking: not a required check,
  not in `promote-to-testing`'s needs, no OS image tag moves. Top-level
  `permissions: {}`; only the publish job gets `packages: write` and
  `id-token: write`. `tests/test_image_installer.py` holds that.
- `.github/workflows/execute-release.yml` -- promotion pushes to `main`,
  manual dispatch and a daily 06:00 UTC check retag `:stable`. The daily run
  releases whenever `:testing` points at a different digest than `:stable` (or
  `:stable` is missing) that has not been rolled back since the last release,
  with no minimum age. A skip posts a `::notice` explaining why.
  `scripts/release-trigger.py` dates the last release by the retag step of
  past runs, for the rollback check
  ([release-cadence](ci-workflows/references/release-cadence.md)). Its
  `e2e-evidence` job gates every release on
  the E2E evidence recorded for the exact digests `:testing` points at, not on
  the `testing` branch tip, then hands the reusable release the
  commit-addressed source tags it verified.
- `.github/workflows/rollback-stable.yml` -- manual dispatch from trusted
  `main` only. Leave `dry_run=true` to preview every active flavor's current
  stable digest and proposed target. Supply a previous `testing-<yyyymmdd>-<sha>`
  tag and a non-empty reason; a `sha256` digest is also accepted, but is applied
  to every flavor, so normally use the shared dated tag. The read-only preflight
  resolves each target once, verifies cosign with the same anchored reusable-build
  identity as execute-release, and requires both trusted per-digest post-testing
  and testsuite statuses through `promotion-ratchet.py`'s shared `require_status`.
  Older images lacking either status are refused; no override is provided.
  It does not require the dated tag still to name an old digest when given a
  digest directly. Only explicitly disabling dry-run enables the write job.
  All flavors must verify before any copy; copies use `--preserve-digests --all`
  and the verified digest, never the input tag. Only the live write job shares
  `utah-stable-release` concurrency with execute-release, so previews do not
  queue behind releases or displace pending ones. Under that lock, the write
  job checks that stable has not changed since preflight, then publishes a
  non-latest audit prerelease with actor, reason, run link, build commits and
  planned before/after digests before any copies. If publication fails, no
  stable tag moves. It then copies and checks every destination. Registry
  updates are not atomic: a failed copy or post-check may leave a partial set.
  The audit records intent, not success; inspect the linked run and current
  digests before retrying. It remains a conservative hold even if no copy
  succeeds. Before a scheduled release, the daily check reads published rollback
  prereleases. If any flavor's current `:testing` digest matches a `From`
  digest for that flavor in an audit published after the last execute-release
  retag, the check skips the release and links to the audit. An unreadable
  audit history fails the check. A new digest can release on the normal
  weekly schedule. Manual dispatch and promotion releases can still move
  stable forward through the usual release gates. Tests live in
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
  fs-verity fix fails the gate rather than silently falling back to `ostree`,
  while the graduation check still measures that workflow's own runs.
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

Both required checks report on `merge_group`, so the ruleset's strict "branch
must be up to date" policy can be replaced by a merge queue: the queue tests
each pull request on top of `main` and the entries ahead of it instead of
making every open pull request rebase and rebuild after each merge.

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
| Renovate (`renovate.json`, `local>projectbluefin/renovate-config` = `config:recommended`, plus the org-wide `org-inherited-config.json` that every repository inherits) | Automerges digest, pin, patch and minor updates once checks pass (`automergeType: pr`, squash); a major update never automerges and waits for a person. `renovate.json` turns automerge off for the `utah-packages` digest group and for the 10 human-merge-path workflows | Works: Renovate's own merge enqueues the pull request as `mergeraptor[bot]` (for example #1556 and #1563), and Hive enqueues Renovate pull requests too (#1669, #1671). On the human-merge paths Hive merges only a pin-only update; anything else there waits for a maintainer |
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

## Unattended landing with strict freshness

Arm GitHub's **native auto-merge** on a PR to land it unattended: Hive, a
Renovate rule with platform automerge enabled, or a maintainer can do this.
Merely opening a PR does not arm it. Required checks, reviews and the merge
queue still apply; this automation does not bypass or relax them.

`.github/workflows/update-armed-prs.yml` runs on every push to `main`, manual
dispatch on `main`, and at minutes 17 and 47 each hour. It paginates open PRs
targeting `main` and requests a **merge update**, never a rebase, only when
native auto-merge is armed and `mergeStateStatus` is `BEHIND`. It skips drafts,
`hold`, `do-not-merge` and `do-not-merge/*` labels, conflicted (`DIRTY`) PRs
and other merge states. The fallback schedule catches auto-merge armed after
the last push and mergeability still `UNKNOWN` when a push run inspected it.
A newer run cancels its predecessor in a repository-wide concurrency group.

Updates use a mergeraptor App installation token, not `GITHUB_TOKEN`: App
updates trigger PR CI, whereas `GITHUB_TOKEN` updates suppress that event.
The organization must expose `MERGERAPTOR_APP_ID` and
`MERGERAPTOR_PRIVATE_KEY` to this repository and install the App with contents
and pull-request write access. The workflow requests only those permissions,
explicitly scopes the token to this repository (no organization-wide
`owner`), leaves the job's `GITHUB_TOKEN` permissions empty, and lets the
pinned token action revoke the token afterward. Only trusted main triggers
can mint it; there is **no checkout or execution of PR code**, and PR metadata
is handled as data by inline code, not interpolated into a shell command.

The update API receives the observed head SHA, so an intervening author push
rejects the stale request. One PR's update failure, including a fork that
disallows maintainer edits, is recorded in the job summary without blocking
other PRs. Discovery/authentication failure still fails the job. Conflicts,
fork access and persistent update failures need the author or Hive to resolve;
this job neither resolves conflicts nor arms auto-merge or merges a PR.
Strict freshness stays on. Behavioral coverage lives in
`tests/test_update_armed_prs.py`, which executes the workflow body against a
fake API client without using live credentials.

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

Python packages installed by CI must use exact `==` versions, directly or
through a pinned requirements file. `just check` enforces this for workflow
run steps and Justfile recipes with `tests/test_python_install_pins.py`; see
[the contract gate](ci-workflows/references/contract-gate.md#python-install-pins)
for supported command forms and requirements-file rules.

```bash
just check
~/.local/bin/pre-commit run actionlint --all-files
```

Front-matter presence checks feed `grep -q` with a here-string. With
`pipefail`, an early reader exit can make a successful matching pipeline
look unsuccessful when its writer receives SIGPIPE.
