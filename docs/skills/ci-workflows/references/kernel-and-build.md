# Kernel cache and build matrix

The kernel cache job runs whenever `needs_kernel` is `true`, which is whenever
any flavor is active: every flavor builds on the cache image (comment,
`.github/workflows/build.yml`). When it does run, it
frees runner disk, logs in to GHCR with `GITHUB_TOKEN`, and probes the
content-hash tag with `podman pull`. A published tag is a cache hit only if
its digest verifies; unsigned or wrongly signed hits are rebuilt from the
checkout, pushed, signed and verified just like misses. What the tag hashes
and why lives in [kernel-cache.md](../../kernel-cache.md).

A published tag is adopted only when its signature verifies; a miss is
pushed, signed, and verified before the job calls itself done. Two
boundaries decide whether that can work (job `env:` and the same step):

- podman and cosign must share one credential store. `podman login` by
  default writes `${XDG_RUNTIME_DIR}/containers/auth.json`, which cosign
  never reads -- it uses the Docker keychain at
  `${DOCKER_CONFIG}/config.json`. The job points both `DOCKER_CONFIG` and
  `REGISTRY_AUTH_FILE` at one `${RUNNER_TEMP}/utah-registry/config.json`,
  outside the image build context, and removes it in an always-run step.
  The image push and signature upload then authenticate with the same token;
  without it the push succeeds and `cosign sign` fails UNAUTHORIZED (#316).
- the signed digest must be the one the registry stored. After a push,
  `podman image inspect ... RepoDigests` reports the *local* manifest
  digest, which differs from the registry's, so the job signs the digest
  `podman push --digestfile` reports instead. The cache-hit path needs no
  such care: there the inspect runs after `podman pull`, which records the
  registry digest.

`cosign verify` pins the issuer and identity to this workflow and accepts
only `refs/heads/testing` and `refs/pull/N/merge`. Manual dispatches may
publish only from `testing`; branch previews must set `contract_only` and
therefore skip the kernel cache and reusable image publishers. A same-repo
pull request may still publish a kernel-cache image under its `pull/N/merge`
identity (#316).

The consumer (`build-ghcr`) also fails closed: CI downloads cosign v3.1.4
with its platform SHA-256 pinned (the release's `cosign_checksums.txt`),
outside the context under `${RUNNER_TEMP}/utah-tools`, and invokes its absolute
path because the reusable builder uses `sudo` with `secure_path`. Local kernel
builds require cosign on PATH. The tag is resolved once through `skopeo`, the
same issuer/ref regexp verifies the resulting immutable digest, and only that
digest reaches `BASE_IMAGE`. Registry credentials use a private temporary
Docker keychain outside the checkout and are removed at recipe exit.

The verifier's cosign major version must match the signer's. Since #1540,
`sigstore/cosign-installer` v4 gives `kernel_cache` cosign 3, which stores
the signature as a bundle in an OCI referrer, with no `sha256-<digest>.sig`
tag. cosign 2 cannot see it and fails with `no signatures found`. cosign 3
still verifies the older `.sig` signatures, so the bump is safe for caches
signed before #1540 (checked 2026-11-26 on both generations). Every
kernel-cache rebuild after #1540 failed this way until the pin moved (#1574).

## The build matrix calls reusable-build.yml twice

`build_main` and `build_kernel` both need `contract` and `kernel_cache`: every
flavor builds FROM the cache image, `main` for Fedora's signed distribution
kernel ([kernel-cache.md](../../kernel-cache.md#fedoras-signed-distribution-kernel)).
Both call
`reusable-build.yml@ae7d740d261d56354aeaf0a72af6f87e442e0472 # v1`, and
`just check` asserts that pin with
`grep -qE 'reusable-build\.yml@(v1|[0-9a-f]{40} # v1)$' .github/workflows/build.yml`
(recipe, `Justfile`, `check`). Both pass `publish_stream_tag: "false"` --
testing is advanced only after post-testing-e2e validates the build
(comment, `.github/workflows/build.yml`). Both set `rechunk: "true"` to
opt the testing stream into rechunking and build SBOMs, which
reusable-build skips by default. That opt-in requires the reusable
workflow's `rechunk` input added in projectbluefin/actions#557 (which
ae7d740d261d56354aeaf0a72af6f87e442e0472 includes); `workflow_call` validates
the caller's `with:` against the declared inputs.

The image scan (`bootc-build/scan-image`, inside reusable-build) runs Trivy
from the root of Utah's checkout, and Trivy reads `./.trivyignore` there by
default. That file is Utah's reviewed list of set-aside findings: each entry
carries a justification, the issue it was reviewed in with a date, and an
`exp:` date no more than six months out, after which Trivy reports the
finding again (`tests/test_trivy_ignore.py`). Keep the file at the
repository root; no reusable-build input is needed for it.

The two calls carry different `brand_name` values on purpose. The reusable
workflow keys its own cancel-in-progress concurrency group on `brand_name`
and `stream_name`, so two calls carrying the same pair would cancel each
other. Utah's Justfile ignores `base_name` when naming images -- image names
come from the flavor alone -- so the only visible effect is the name of the
digest artifact, which post-testing-e2e matches by glob (comment,
`.github/workflows/build.yml`).

## The pushed image's revision label is read back from the registry

`just build-ghcr` fails when the local image's
`org.opencontainers.image.revision` differs from `HEAD` (#1400), but the
reusable build rechunks the image after that check and pushes the result.
`verify_revision` (`.github/workflows/build.yml`) therefore reads the label
back from ghcr.io by the exact digests both calls report in their `digests`
output, and fails the run if any pushed image names a commit other than
`inputs.sha || github.sha` (#1468). `scripts/verify-pushed-revision.py` does
the comparison (`tests/test_pushed_revision.py`); a skipped call reports an
empty string and is ignored, but a run that reports no pushed image at all
fails. `dispatch-iso` needs `verify_revision` to succeed, so a mislabeled
image never reaches E2E or promotion. Pull requests push nothing, so the job
is skipped there.

## Registry caches are read-only on pull requests

The kernel cache image and the layer cache are both published private by
default, and the reusable build workflow only logs in to GHCR for non-PR
events -- so pulling either would 401 on exactly the runs that need them
most. It passes `GITHUB_TOKEN` through to the recipe, and `build-ghcr` uses
it to log in (comment, `Justfile`, `build-ghcr`).

`build-ghcr` passes `--cache-from` for the image's own GHCR package always,
and `--cache-to` only when `REGISTRY_CACHE_WRITE=1`, which the reusable
workflow sets for non-PR events only. Pull-request and local builds read the
cache and never write it, so nothing a PR does can poison what testing
builds from (comment, `Justfile`, `build-ghcr`). The full registry layer
cache narrative lives in [containerfile.md](../../containerfile.md).

## promote-testing-to-main

A `variants` job reads the same `scripts/flavors.py images` list the build
matrix does -- promoting an image the build no longer produces fails late
and confusingly, so this reads the same list (comment,
`.github/workflows/promote-testing-to-main.yml`). The `promote` job calls
`reusable-promote-squash.yml@v1` (same SHA pin) against
`ghcr.io/<owner>`, with a cosign identity regexp pinned to
`reusable-build.yml@[0-9a-f]{40}` and `run_e2e: false`. `run_e2e` stays false
deliberately: the pinned reusable gate reads the `e2e/post-testing` commit
status of the `testing` branch tip, which main outruns during every E2E run.
The E2E requirement is enforced against the promoted digests in
`execute-release.yml` (`e2e-evidence`); see `release-cadence.md`.

## sync-main-to-testing

Source pushes to `main` and the nightly schedule call
`reusable-sync-branches.yml@v1`, then explicitly dispatch `build.yml` on
`testing` with `actions: write`. Every push to `main` syncs `testing`; the
`build` job dispatches `build.yml` only when the commits the sync brought in
touch something that can change the image (`scripts/sync_needs_build.py`).
Nightly and manual runs always build. The image paths are everything except
`README.md`, `docs/` (except `docs/agent/`, which ships in the image), `site/`,
`baselines/`, `tests/` and the image-installer track (`iso/raw/`,
`image-installer.yml`, `publish-installer.yml`). Without the gate the pipeline
fed itself: a build promotes `:testing`, Renovate repins that digest in
`iso/raw/Containerfile` and the E2E refreshes the README link, each push
rebuilt the image, and Post-Testing E2E (one concurrency group, one pending
run) replaced its queued run until `:testing` stopped moving (2026-11-25).
A path that feeds the image (`Containerfile`, `packages/`, `system_files/`,
`scripts/`, `config/`, `contracts/`, `.gitmodules`, `docs/agent/`, the
`source_date_epoch` list in the Justfile) must never be excluded;
`tests/test_sync_trigger.py` holds this. A `concurrency` group keeps one run's
build dispatch ahead of the next run's sync, and the `before` job records where
`testing` pointed so the compare covers a run GitHub may have dropped.

The sync workflow passes the current full `testing` SHA. Before checkout, the
contract job rejects any non-empty `sha` input that differs from the run's
immutable `github.sha`, and rejects publisher dispatches from refs other than
`testing`. Therefore the `inputs.sha` preflight/cache tree and the reusable
build's `github.sha` tree cannot diverge; if the branch moves during dispatch,
the contract fails before either image publisher can run.

## Build- and publish-time download retries

Every `curl` download in Utah's build and publish recipes (`Containerfile*`,
`Justfile`, `scripts/*.sh`, `iso/raw/*`, and `.github/workflows/*.yml`) must
pass both `--retry` and `--retry-all-errors`. GitHub release downloads from
hosted runners intermittently return non-standard HTTP status codes such as
`618` across minutes (for example testing build run 46552345608 hit `618` on
`uupd` across two whole-build attempts over six minutes apart), which plain
`curl --retry` treats as permanent without `--retry-all-errors`. Avoid
`--retry-delay` on GitHub release downloads (`uupd`, `cosign`, `oras`,
`tilingshell`) because it disables curl's exponential backoff; use
`--retry 8 --retry-all-errors --retry-max-time 600` (~255 s backoff) instead.
`tests/test_check_download_integrity.py` dynamically scans those recipe and
workflow globs for both flag-first and URL-first `curl` invocations.
