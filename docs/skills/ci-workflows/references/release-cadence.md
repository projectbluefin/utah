# Release cadence and factory pin

The cadence is RFC'd in #336. What runs today:

- Open pull requests against `main`, never `testing`. `sync-main-to-testing.yml`
  fast-forwards `testing` to `main` on every push to `main` and again nightly on
  its own `20 22 * * *` schedule. The `build` job dispatches `build.yml` only when
  the commits the sync brought in touch an image path
  (`scripts/sync_needs_build.py`); nightly and manual runs always build. A push
  that touches only `README.md`, `docs/` (except `docs/agent/`), `site/`,
  `baselines/`, `tests/` or the installer track syncs `testing` without
  rebuilding the image (see
  [kernel-and-build](kernel-and-build.md#sync-main-to-testing)). A
  commit merged straight into `testing` makes the branches diverge. The sync
  then refuses to force-reset and fails, which stops every new testing build
  until someone resolves it. `build.yml` runs on
  every pull request and declares `push: branches: [testing]`, but that trigger
  is not how a `main` commit reaches the image tags: the sync pushes `testing`
  with the workflow's own `GITHUB_TOKEN`, and a `GITHUB_TOKEN` push starts no
  workflow. `sync-main-to-testing.yml`'s `build` job therefore dispatches the
  build explicitly (`gh workflow run build.yml --ref testing`) once the sync
  job returns, which is the path that actually produces the images.
- `:testing` is the latest E2E-green commit, not the branch tip, and it only
  moves forward. The tags move in `post-testing-e2e.yml`, after every flavor's
  `gnome-setup` install job (#1569), the testsuite matrix (#1329) and
  `upgrade-lifecycle` pass, and only if the tested
  commit is the promoted commit or a descendant of it
  (`scripts/promotion-ratchet.py`; see `iso-e2e.md`). Merges to `main` while an
  E2E runs are safe and never block it: contribution is never paused to
  promote. An out-of-order older run is refused with a warning and cannot move
  `:testing` backwards. There is no `testing` -> `main` promotion pull request:
  `promote-testing-to-main.yml`, which kept one open daily, was removed
  because releases never waited on it (the owner asked that releases not wait
  on them).
- `:stable` is released whenever `:testing` has moved on and passes. Releases
  wait on nobody outside a rollback pause: the owner's rule is "automate all releases, don't have them
  wait on me", which replaced the earlier seven-day minimum age, so a
  `:testing` that goes green overnight ships that morning.
  `execute-release.yml` checks daily at 06:00 UTC, after the nightly cycle
  (22:20 sync, the testing build it dispatches, then `post-testing-e2e`,
  usually done by about 02:30). It also runs on a manual dispatch, which
  requests a release, and recognises a promotion push to `main`. A scheduled
  run has no head commit, so
  `scripts/release-trigger.py` decides it from the registry and the release
  history instead: for every flavor of `scripts/flavors.py releases` it reads
  the `:stable` and `:testing` digests (`skopeo inspect --no-tags`; without
  `--no-tags` skopeo lists every tag, over half a minute per image). A flavor
  with no `:stable` (a first release, or a new flavor) releases. If
  `:testing` equals `:stable` everywhere, nothing is new and nothing is
  released. Otherwise it releases, however recently `:stable` moved. Before
  scheduled releases and promotion pushes, the check reads published rollback
  audits. The latest audit pauses both paths across all flavors, even after
  a rebuild. A preview publishes no audit. After publishing the audit, the live
  rollback attempts the copies and checks before opening or updating the
  issue, even if a copy fails. Closing it by hand has no effect on the pause.
  To resume, dispatch `execute-release.yml` on `main` and pass
  both gates. A successful manual retag closes the issue. An unreadable audit
  history fails the check. Each skip has a `::notice`.

  The pause ends at the completion of the reusable
  release's `Promote
  digests to target tags` step in a manual `execute-release.yml` run that
  ran it successfully, read in one GraphQL query per 100 runs (`checkType:
  ALL`, so a rerun cannot hide an earlier attempt that retagged). It is not the
  image config `created` (SOURCE_DATE_EPOCH, the last build-input commit; a
  `--preserve-digests` copy cannot carry a release time) and not the
  `testing-<yyyymmdd>-<sha7>` version label, which dates the build that was
  later released, per flavor and to the day. The retag step moves every flavor
  or fails, so one time dates them all; a failed step does not count, so the
  last full retag stays in force. The pause check scans manual runs on
  `main` from 31 days before the latest audit, allowing for reruns and queue time.
  The daily report looks back eight days for the last retag from any trigger.
  An unreadable registry or Actions API fails `check-trigger` rather than
  guessing. A run is serialized by the `utah-stable-release` concurrency group,
  shared with live rollbacks. Both set `queue: max`, so waiting entries run in
  turn instead of a newer one cancelling an older one. A rollback behind a
  release that moves `:stable` fails its "Check stable has not changed" step;
  dispatch it again.
  `just check-repos` fetches the reusable workflow at the caller's pinned
  commit and checks the job and step names used to read release history.
  A rename fails the contract; a fetch failure is reported separately.
  Every release, scheduled or not, then goes through the same two gates.
  First the `e2e-evidence` job runs `promotion-ratchet.py release-gate`: for
  each flavor it takes the digest `:testing` points at, recovers the commit it
  was built from, and requires the `e2e/post-testing/<image>` and
  `e2e/testsuite/<image>` success statuses that `post-testing-e2e.yml`
  recorded for exactly that digest on exactly that commit. No such evidence,
  no release; the testing branch tip is never
  consulted, so landing commits during a release can neither block nor bless
  it. The release then retags from the commit-addressed
  `testing-<yyyymmdd>-<sha7>` tag that gate verified (not `:testing` again) and
  runs `run_release_gate: true` over `smoke,common` against the exact
  candidate digests, with no scenarios excluded. `gate_test_ref` pins the
  gate to the testsuite commit `post-testing-e2e.yml` validated (`test_ref`,
  #773), which is the same commit as the pinned testsuite
  `e2e.yml` workflow (#946). Renovate tracks both the `uses:` digest and the
  `(gate_)?test_ref` lines under one `custom.regex` (`git-refs`) manager and
  disables `github-actions` for `projectbluefin/testsuite` so every pin comes
  from a single `v1` lookup instead of two managers that can drift (#1738).
  Both match strings capture a literal `v1`, so Renovate never proposes a
  testsuite major: bump majors by hand on every `uses:` and `(gate_)test_ref`
  pin together, then update that capture, the `# v1$` sed patterns that
  read `testsuite_sha` in `candidate-common.yml`, and the `currentValue`
  assertion in `tests/test_iso_ci.py` (#1740);
  `tests/test_iso_ci.py` enforces both the matching pins and the single-manager
  config. If a scenario group goes red
  for a reason outside this repo, scope it with `gate_extra_tags`
  (actions#655) plus the matching `extra-tags` in `post-testing-e2e.yml` and a
  tracking issue; never switch the whole gate off. A stale `:stable` whose
  `:testing` has no recorded E2E evidence for its digests fails the gate, so
  the scheduled release fails closed instead of skipping silently, and the
  next day's check tries again.

`ARG PACKAGE_IMAGE_SHA` is the digest of `ghcr.io/projectbluefin/utah-packages`,
the RPM repository every image installs from. The built-in Dockerfile manager
does not discover this ARG indirection, so Utah's local regex manager reads
both that pin and `packages/utah-packages.repo`'s `# factory-pin:` stamp as
occurrences of one Docker dependency tracking `latest`.

Digest updates are grouped into one Renovate PR. Both occurrences must change
to the same digest: the stamp invalidates the package transaction's layer
cache, while the ARG selects the repository and labels its provenance. The
existing equality and full transaction checks remain the adoption gates.

The extraction and real replacement were exercised with Renovate 44.132.2;
the inherited local preset is `config:recommended`. This replaces the separate
scheduled factory updater rather than running two bots over the same pins.
No `image-versions.yml` alias or second literal pin is introduced. Renovate's
PR event runs normal CI; every update still requires independent review.
