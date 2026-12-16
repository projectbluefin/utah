# Utah — Agent Operating Contract

Utah composes [Bluefin](https://projectbluefin.io) on the Fedora Hummingbird
`os-minimal` base. Its parity target is
[Dakota](https://github.com/projectbluefin/dakota) (`ghcr.io/projectbluefin/dakota:testing`,
Bluefin on GNOME OS): `baselines/GAP.md` measures what Dakota ships that Utah
lacks, and structural differences are tracked under #1236. Experimental
pre-alpha: it has a build, not users, and nothing is ready for real machines.
It publishes `:testing` container images, a gnome-setup install medium
(`utah-installer-latest.raw.xz`) built monthly from `:stable` by
`projectbluefin/dakota-iso`, and a rolling `:stable` tag that
`execute-release.yml` releases once the release gate passes: on a promotion
merge, a manual run, or the daily 06:00 UTC check whenever `:testing` has
moved on, with no minimum age and no human step (#336; see
`docs/skills/ci-workflows/references/release-cadence.md`).

## Read order

1. This file — repo rules, build commands, and boundaries.
2. [`docs/SKILL.md`](docs/SKILL.md) — task → source router.
   `docs/skills/index.json` / `docs/skills/index.md` are the generated catalog
   of the skills it routes to.
3. [`projectbluefin/common`](https://github.com/projectbluefin/common)
   `AGENTS.md` and `docs/skills/factory-onboarding.md` — the shared-contract
   sidecar. Factory-wide rules; never overrides this repository's local
   authority.

## Build, test, and lint

```bash
just check                            # full static validation (run before every commit)
just baselines                        # re-measure Dakota vs Utah, rewrite baselines/GAP.md (podman, gh)
just check-repos                      # release names, Common Flatpak list, and package resolution (network)
just build-ghcr utah testing main     # local image build -> localhost/utah:testing
just check-desktop-contract           # in-image verifiers against a built image
just generate-bootable-image testing  # bootc install to-disk -> output/bootable.raw
just boot-vm                          # QEMU/noVNC; confirm GDM + GNOME Shell render
sudo just medium testing              # gnome-setup install medium -> output/medium.raw (docs/skills/local-testing.md)
```

`just check` is the gate CI runs first; a change that fails it fails the whole
matrix. It needs the GNOME extension submodules initialized
(`git submodule update --init --recursive`) or the extension contract check
fails with missing `metadata.json` errors. It also runs the skill catalog
checks (`scripts/check-skill-frontmatter.sh`, `scripts/check-skill-index.sh`,
`python3 scripts/generate_skill_index.py --check`). Run `just check` and
`pre-commit run --all-files` before every commit.

## Invariants — do not break

- **`packages/base.toml` is Utah's own base manifest.** It was frozen from
  `projectbluefin/bluefin` `build_files/packages/base.toml` and is edited by
  hand; nothing syncs it from Bluefin classic. Dakota is the only parity
  target: every item in `baselines/GAP.md` needs an entry in
  `baselines/triage.toml` (`just check`), and adds or removes follow from it.
- **Utah's overlay lives in `packages/utah.toml`** (`[gnome]`, `[parity]`,
  `[build]`, `[unavailable]`). Every `[unavailable]` entry MUST carry a
  tracking issue. A missing contract package is a build failure, never a
  silent skip.
- **`config/flavors.json` is the single source of the flavor set.** No
  workflow or Justfile recipe may name `utah-nvidia` or `utah-gaming`
  literally — `just check` fails on it. Retire a flavor by moving it under
  `retired` with the reason.
- **Containerfile ARG digests are pinned** (`BASE_IMAGE`, `PACKAGE_IMAGE_SHA`,
  `COMMON_IMAGE_SHA`, `BREW_IMAGE_SHA`, `WALLPAPERS_IMAGE_SHA`,
  `ARTWORK_BUILDER_IMAGE`). Do not bump them by hand unless the task is exactly
  that. All six pins are Renovate-managed. `ARTWORK_BUILDER_IMAGE` is a signed
  Red Hat Hardened Images builder (`registry.access.redhat.com/hi/`); CI
  verifies it with `just verify-rhhi-signatures`. Utah's regex managers discover
  `COMMON_IMAGE_SHA` independently and group `PACKAGE_IMAGE_SHA` with the
  repository's `# factory-pin:` stamp as one Docker digest update, preserving
  the package ARG indirection and local image override. `Containerfile` and
  `Containerfile.kernel` must share the same `BASE_IMAGE` line; `just check`
  asserts it. A `PACKAGE_IMAGE_SHA` bump must also move the `# factory-pin:`
  stamp in `packages/utah-packages.repo` — the stamp is the transaction's
  layer-cache key, the ARG alone does not bust it (#371).
- **Artwork comes from `projectbluefin/artwork`, pinned.** Wallpapers come from
  the `bluefin-wallpapers-gnome` image (`WALLPAPERS_IMAGE_SHA`, above) and
  overlay Common's copy. The installer mascot, the GDM greeter logo source and
  the command-menu icon are fetched at the one commit in `config/artwork.lock`
  and verified against its sha256 by `scripts/fetch-artwork.sh`. That lock is
  moved by hand, commit and checksums together: Renovate cannot recompute the
  checksums. Do not commit art blobs for these paths.
- **Layer discipline.** Read the comment block at the top of `Containerfile`
  before editing it: sources arrive in as few COPYs as origins allow, small
  RUN steps fold into neighbours, and per-image ARGs are declared late because
  an ARG is part of the cache key of every layer below it.
- **The kernel cache tag** is a hash of `Containerfile.kernel` (whole file),
  `scripts/install-fedora-kernel.sh`, `scripts/install-ogc-kernel.sh`,
  `scripts/install-nvidia.sh`, `packages/kernel-patches/*.patch`, the two repo
  files and the two RPM keys (`scripts/kernel-cache-tag.sh`). Any edit to
  those files — comments included — forces a cache rebuild of a couple of
  hours. That is deliberate; just know it before you touch them.
- **Every flavor builds on the kernel cache image**, `main` included: its
  distribution kernel is Fedora's rebuilt with the btrfs fs-verity fix, a
  temporary measure (`docs/skills/kernel-cache.md`). The Containerfile fails a
  build on the pristine Hummingbird base.
- **Build-time Utah scripts install as `/usr/local/libexec/utah-*`** via one
  staged COPY and a rename loop in the Containerfile. Runtime helpers install
  under `/usr/libexec/` because cleanup removes `/var/usrlocal`.
- **`ENABLE_SSHD=1` is local-diagnostic only.** Never in a published image.
- **Fedora repositories are never enabled at runtime.** Packages come from the
  pinned `utah-packages` OCI repository and Hummingbird's own repository.

## What agents must not touch

- Any `ublue-os/*` repository — read-only, no writes of any kind.
- GNOME Shell extension submodules under
  `system_files/shared/usr/share/gnome-shell/extensions/` — vendored, managed
  through `.gitmodules` pins.

## PR rules

- Conventional Commits title (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`).
- One logical change per PR; run `just check` before every commit.
- AI-authored commits include both attribution trailers:
  ```
  Assisted-by: <Model> via GitHub Copilot
  Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>
  ```
- Ask before opening PRs autonomously; prepare the branch and diff first.

## Self-Improvement

Every session: ship the work AND update the relevant skill file in
`docs/skills/`. Same PR. Not a follow-up.

`docs/SKILL.md` (the router) and `docs/skills/index.json` (the generated
catalog) are canonical. When skills change — added, removed, or front-matter
edited — regenerate the catalog with
`python3 scripts/generate_skill_index.py --write`; `just check` and pre-commit
fail on a stale catalog.

Banned:
- No changelog files. Delete `IMPROVEMENTS.md`, `CHANGELOG.md`, `SESSION.md`
  if found.
- No session notes committed to the repo (`NOTES.md`, `PLAN.md`, `TODO.md`).
- No "append here" docs. Route to `docs/skills/` instead.

Before marking work done:
- [ ] Discovered a workaround, pattern, or convention?
- [ ] Skill file updated (or created)?
- [ ] Committed in this same PR?

## Installed agent guidance

Running images ship a separate, device-focused entry point at
`/usr/share/utah/agent/AGENTS.md`, sourced from `docs/agent/`. See the
[diagnosis skill](docs/skills/diagnosis.md) for its catalog and maintenance gate.

## See also

- [`README.md`](README.md) — user-facing overview and honest gap list.
- [`docs/building.md`](docs/building.md) — the contributor build quickstart.
- [`docs/skills/`](docs/skills/) — the canonical deep documentation, plus the
  generated catalog (`index.json` / `index.md`).
