# Utah: guide for agents

Utah composes [Bluefin](https://projectbluefin.io) on the Fedora Hummingbird
`os-minimal` base. Its parity target is
[Dakota](https://github.com/projectbluefin/dakota) (Bluefin on GNOME OS):
`baselines/GAP.md` lists what Dakota ships that Utah lacks, and #1236 tracks
the structural differences. Utah is pre-alpha: it has a build, not users.

It publishes `:testing` images, a monthly gnome-setup install medium, and a
rolling `:stable` tag. **`:stable` releases automatically** after the release
gate passes, daily or on a promotion merge, so whatever merges to `main` can
reach it. After a rollback, both paths pause until a maintainer releases by hand
([release cadence](docs/skills/ci-workflows/references/release-cadence.md)).

[`docs/SKILL.md`](docs/SKILL.md) maps each task to the page that covers it.
Read that page before changing its area. Rules shared by all Bluefin
repositories are in
[common's `AGENTS.md`](https://github.com/projectbluefin/common/blob/main/AGENTS.md);
where they differ, this file wins.

## Commands

```bash
just check                            # static validation and unit tests; CI's first gate
just check-repos                      # package resolution against the pinned repositories (network, podman)
just build-ghcr utah testing main     # local image -> localhost/utah:testing (needs cosign)
just check-desktop-contract           # in-image verifiers against a built image
just generate-bootable-image testing  # -> output/bootable.raw
just boot-vm                          # QEMU with noVNC; look for GDM and GNOME Shell
sudo just medium testing              # install medium -> output/medium.raw
just baselines                        # re-measure Dakota against Utah, rewrite baselines/GAP.md
```

While you work, run the tests for what you changed
(`python3 -m unittest tests.test_<name>`). Run `just check`, and
`pre-commit run` on your staged changes, once before you commit: CI does not run
pre-commit. A change to the image is only proven by a build, and a change to
boot, login or the desktop only by a VM; say which of these you did.

Two traps:

- `generate-bootable-image` installs root's copy of `localhost/utah:testing`
  when there is one, even if your rootless build is newer. Remove it first with
  `sudo podman rmi localhost/utah:testing`.
- `just build-local` turns SSH on (`ENABLE_SSHD=1`). That is for diagnosis; a
  published image must never have it.

## Rules the code does not explain

Packages:

- `packages/base.toml` is Utah's own list. It began as a copy of Bluefin
  classic's and is not synced from it. `packages/utah.toml` holds everything
  added or replaced on top.
- Every item in `baselines/GAP.md` needs an entry in `baselines/triage.toml`,
  and every `[unavailable]` package needs a tracking issue. A missing package
  fails the build on purpose, so do not work around it by skipping the name.
- Fedora repositories are never enabled in the image. Packages come from the
  pinned `utah-packages` image and Hummingbird, because a Fedora build can
  silently replace the one Utah tests.

Pins:

- Renovate moves the image digests in `Containerfile`. Leave them alone unless
  the pin is the task.
- `PACKAGE_IMAGE_SHA` and the `# factory-pin:` line in
  `packages/utah-packages.repo` move together. So do the `BASE_IMAGE` lines in
  `Containerfile` and `Containerfile.kernel`: otherwise the NVIDIA module is
  built for a kernel the image does not boot.
- `config/artwork.lock` is moved by hand, commit and checksums together, since
  Renovate cannot compute the checksums. Do not commit the artwork itself.

Build:

- The files hashed by `scripts/kernel-cache-tag.sh` cost a kernel rebuild of a
  couple of hours on any edit, comments included. Batch changes to them.
- `config/flavors.json` is the only list of flavors. Workflows and recipes read
  it through `scripts/flavors.py`. To retire a flavor, move it under `retired`
  with the reason.
- Every flavor builds on the kernel cache image, `main` included: it carries the
  base kernel's `kernel-devel`. The kernel itself is the base image's
  Fedora-signed one ([kernel cache](docs/skills/kernel-cache.md)).
- Build-time scripts install as `/usr/local/libexec/utah-*`. Helpers needed at
  runtime go in `/usr/libexec/`, because cleanup removes `/var/usrlocal`, which
  `/usr/local` points to.
- Read the "Layer discipline" comment in `Containerfile` before editing it.

Off limits:

- `ublue-os/*` repositories are read-only: no issues, comments, pull requests
  or pushes.
- The GNOME Shell extensions under
  `system_files/shared/usr/share/gnome-shell/extensions/` are submodules of
  other projects. Do not edit their files; pins move through
  `update-gnome-extensions.yml`.

## Pull requests

- Prepare the branch and show the diff, then ask before opening a pull request,
  unless you were already told to open it.
- One logical change each, with a Conventional Commits title (`feat:`, `fix:`,
  `docs:`, `ci:`, `chore:`).
- Say in the commit which tool wrote it: `Assisted-by: <model> via <tool>`, plus
  that tool's own `Co-authored-by` line if it has one.
- Correct any page your change makes wrong, in the same pull request. Write down
  something new only if the next person could not learn it from the code, the
  tests or CI ([when to write a skill](docs/skills/skill-improvement.md)).
- No changelogs, plans or session notes in the repository. The history is in git
  and the issues.
- After changing the front matter of a page in `docs/skills/`, run
  `python3 scripts/generate_skill_index.py --write`. It rebuilds the catalog and
  the `.claude/skills/` pointers that let Claude Code find the pages.

Running images ship a separate guide for agents on the machine, built from
`docs/agent/`; see [diagnosis](docs/skills/diagnosis.md).
