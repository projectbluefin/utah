# Testsuite triage runbook

`post-testing-e2e.yml` runs the upstream `projectbluefin/testsuite` suites
(`smoke`, `common`) against each exact built digest, pinned via the
`test_ref` input. The image is passed as `name:testing@sha256:...`: the digest
picks the build, and the tag makes testsuite publish screenshots under
`<name>-testing`. These runs precede promotion, so a result there is not proof
the build was released. When legs go red, the failures are usually Utah image gaps,
not harness bugs. Triage in this order; each step names where its evidence
lives.

The testsuite matrix gates promotion (#1329): `promote-to-testing` needs
`resolve`, `gnome-setup`, `testsuite` and `upgrade-lifecycle`, so one red
leg leaves `:testing` where it is and records no E2E evidence for the run's
digests. `:stable` only releases digests that carry that evidence. There is
no override: fix the image, or fix or scope the scenario upstream.

Issue #1329 tracked a recurring red run with two causes. The common suite's
layered-RPM scenario invoked `rpm-ostree`, which Utah does not ship; the
testsuite now skips it on Utah as on Dakota (projectbluefin/testsuite#1268).
The `nvidia` suite is hardware-only: every scenario is `@hardware_blocked` in
the GPU-less CI VM, so the testsuite fails the leg as blocked. It is left out
of the `suites` map in `config/flavors.json` until the lab has GPU runners
(projectbluefin/lab#1182). Do not install `rpm-ostree` to turn CI green.

## Where the evidence is

- Per-leg `e2e-results-<image>-<suite>/results.json` artifacts: feature and
  scenario status plus the failing step's assertion text. Start here.
- `vm-serial-log-<image>-<suite>/vm-serial.log`: the guest journal. Failed
  systemd units, `bootupctl` errors, and service restart storms show up here.
- `screenshot_smoke_failed_*` PNGs in the same artifact: what the desktop
  actually showed when a GUI step failed.
- The job log's `::error::` lines: harness-level failures (e.g. no desktop
  screenshot, exit 125 loading the runner container).

Download with `gh run download <run-id> --repo projectbluefin/utah
--pattern 'e2e-results-*' --dir <dir>`.

## Failure taxonomy

**No `results.json`, runner-container load exits 125.** The testsuite loads
its runner container into the guest with podman; on the OGC kernel this fails
with `bwrap: Creating new namespace failed` or `cannot re-exec process`
because the kernel lacks `USER_NS` (likewise `/dev/uinput` missing means
`INPUT_UINPUT` is off). Fix in `scripts/install-ogc-kernel.sh`
(`required_config` + `scripts/config` + `require_config`), covered by
`OgcKernelConfigGateTests`. Editing that script invalidates the kernel-cache
tag and forces a rebuild of a couple of hours by design.

**`rpm -q` / missing binary.** The test expects an RPM Utah does not ship.
Look the path up in `baselines/dakota/surface.tsv` and `baselines/GAP.md`: if
Dakota ships it, it is parity debt with a `baselines/triage.toml` entry. Verify
the Fedora package with `just check-repos`: a `No
match` means no enabled repository provides it — record under
`packages/utah.toml [unavailable]` with a tracking issue (which must name the
factory request), never silently skip. If it resolves, add it to the install
contract.

**Extension "is not enabled" (state 99/6).** Distinguish installed from
enabled: Dakota deliberately ships some bling extensions installed-but-
disabled, and the testsuite asserts both states in different features. Do not
enable an extension to satisfy the test if that diverges from Dakota
behavior — file the inconsistency upstream (`projectbluefin/testsuite`)
instead, and keep the Utah decision recorded on the tracking issue.

**Failed systemd units at boot.** Read the unit names in the assertion, then
the serial log. Utah-specific causes seen so far: `bootupctl
adopt-and-update` failing on systemd-boot layouts (no `/boot/grub2` — guard
the hook to skip without committing), and burst-restart limiter trips on
exit-0 services during test unmask/reload storms (widen the window with a
drop-in, asserted in the desktop contract).

**Empty provider/feature lists despite shipped RPMs.** The RPM may be a
factory rebuild that omits data or backend files — verify in the published
image (`podman run ... rpm -ql <pkg>` and list the data dir), then file
against `projectbluefin/utah-packages` with the file-level evidence. No Utah
manifest change can fix a factory packaging gap.

## Scoping exclusions

When a failing scenario asserts something no enabled repository can provide
and the factory request is filed, scope it out with the upstream `extra-tags`
input (e.g. `extra-tags: "~@orca"`) on the `testsuite` call, with a comment
naming the tracking issue, the factory request, and the return condition
(remove the exclusion when the packages move into the install contract). The
input expands to a single `--tags` value, so one tag expression per call —
comma-separated negations OR together and exclude almost nothing. Pin the
scope with a unit test asserting the exact value plus its tracking
references, so the exclusion cannot silently widen or lose its return
condition. Never exclude a scenario to hide a Utah-side defect.

## Manual review-VM dispatch

If push-triggered PR builds stop firing for a branch (only `prow` runs),
dispatch explicitly: `gh workflow run build.yml --ref <branch> -f
contract_only=true -f review_vm=true -f sha=<head-sha>`. This runs the full
image build including `utah-verify-desktop-contract` plus a gnome-setup
install of it in a VM. `review_all_flavors=true` covers every flavor;
`review_backend` picks the medium's bootc backend.
