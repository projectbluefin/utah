---
name: containerfile
version: "1.0"
last_updated: "2026-11-27"
id: containerfile
one_line_purpose: Edit the Containerfile without regressing layer count or cache hits.
entry_point: docs/skills/containerfile.md
category: image-build
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: []
tags: [containerfile, layers, caching, build-time]
description: >-
  Layer discipline: COPY folding, late per-image ARGs, script staging,
  clean+lint in one layer. Use when modifying the Containerfile, adding a
  script, or investigating build time.
metadata:
  type: policy
---

# Containerfile

Layer discipline is explained once, in the "Layer discipline" comment block in
`Containerfile`. Read it before editing. Sources are now copied only into
throwaway stages (`inputs`, `artwork`, `v4l2loopback`) and bind mounted from
there, so an extra COPY in one of those costs little; an extra RUN in the final
stage still costs a full layer commit. More rules that the build depends on:

- The package repository is bind mounted, never copied:
  `RUN --mount=type=bind,from=packages,source=/repository,target=/etc/utah-packages,ro`
  on the two steps that install from it. A `COPY --from=packages` used to put
  the whole 4 GB repository into the image, nothing removed it, and it was two
  thirds of every published image and of every ISO (#130). `just check`
  refuses a `COPY --from=packages`. `packages/utah-packages.repo` is committed
  with `enabled=1`, because the two mounted steps install from it; the flavor
  step, the last one that installs anything, flips it to `enabled=0` so a later
  dnf call on the finished image -- the live ISO build among them -- does not
  fail on a baseurl that is no longer mounted (comment, the repo file itself).
  The flip also appends a comment line so the file's size changes; see
  "Same-size edits after an mtime pin" below for why (#735).
- `ARG PACKAGE_IMAGE_REF=${PACKAGE_IMAGE}@${PACKAGE_IMAGE_SHA}` defaults to
  the digest-pinned OCI package repository for reproducible CI builds, while
  allowing local composition to inject a local image from containers-storage
  via `just build-local`.
- A `PACKAGE_IMAGE_SHA` bump must also move the `# factory-pin:` stamp in
  `packages/utah-packages.repo`. The transaction reads the `packages` stage
  through a bind mount, which is not part of the RUN cache key, and the ARG
  change alone does not bust the layer on CI's buildah -- a pin-only commit
  rebuilt nothing and shipped the previous factory's packages (#371). The
  stamp also gives `verify-rpm-contract.py` its record of the factory digest. A
  test fails the build when the two disagree.
- Renovate's built-in Dockerfile extraction skips the composed package ARG.
  The repository's regex manager instead discovers the digest directly in
  `PACKAGE_IMAGE_SHA` and in the `.repo` stamp, with both occurrences grouped
  as `ghcr.io/projectbluefin/utah-packages:latest`. This retains the local
  `PACKAGE_IMAGE_REF` override and the digest-only OCI factory label.
  Renovate 44.132.2 extraction and real replacement were exercised against
  both files: they change to one digest while preserving unrelated content.
  The duplicate scheduled updater is retired; the grouped PR must still
  pass the package transaction and cache-stamp equality checks.
- External executable release assets (such as `uupd`) are pinned by version
  and verified with explicit sha256 checksums (`UUPD_SHA256`) before
  extraction. `UUPD_VERSION` follows Dakota's `elements/bluefin/uupd.bst`
  and is bumped by hand with `UUPD_SHA256` (no Renovate manager tracks it).
  The units come from the factory's `dakota-config-uupd` package, not from
  the release; see `docs/skills/desktop-contract/references/uupd.md`.
- `COMMON_IMAGE_SHA` follows Common's latest published image: Renovate's regex
  manager extracts the digest directly from the ARG, and each bump passes the
  desktop contract before it lands. The built-in Dockerfile manager cannot
  follow the composed `COMMON_IMAGE_REF` used for candidate image overrides;
  after that override was introduced (#1214), Common disappeared from the
  Dependency Dashboard and its pin stopped moving (#1766). If updates stop,
  check the dashboard's regex section and the registry's `latest` digest.
  Dakota instead builds Common at a release tag (`v2026.11`, `07d6b3e`). Utah
  keeps tracking the digest on purpose (#1267): Common fixes Utah depends on,
  such as the PipeWire drop-in that now parses, would otherwise wait for a
  Common release. Compare against Dakota's tag only when a Common file differs
  between the two images. Drop a Utah override of a Common file once the
  pinned Common ships the fix itself.
- Artwork reaches the image through the throwaway `artwork` stage, which keeps
  the fetch tooling and unprocessed sources out of every layer.
  `WALLPAPERS_IMAGE`/`WALLPAPERS_IMAGE_SHA` pin the multi-arch index digest of
  `ghcr.io/projectbluefin/bluefin-wallpapers-gnome`; Renovate's built-in
  Dockerfile manager updates the ARG used directly in the `FROM`. The stage
  applies Common's own normalization to that image (flat `*.jxl`/`*.svg`/`*.xml` into
  `/usr/share/backgrounds/bluefin`, `~/.local/share` rewritten to
  `/usr/share` in the XML), then fails if any path an XML names is missing.
  Its `/out/overlay` is copied after Common's files in the first RUN, so the
  direct pin **wins** over Common's transitively pinned copy; files only Common
  has (`bluefin-hidamari.webm`) are left alone. `/out/branding` is bind
  mounted into the branding RUN, which rasterizes the GDM logo.
  Everything else comes from `config/artwork.lock` through
  `scripts/fetch-artwork.sh` (one commit, one sha256 per path, fails closed).
  Renovate does not touch the lock, because it cannot recompute checksums:
  bump the commit and the checksums together by hand.
- The `artwork` stage runs on `ARTWORK_BUILDER_IMAGE`, a Red Hat Hardened
  Images builder (`registry.access.redhat.com/hi/core-runtime:latest-builder`,
  `tag@sha256` of the multi-arch index), not on `BASE_IMAGE`: it only needs a
  shell, curl and coreutils, and off the base it no longer rebuilds with every
  kernel cache or base bump. The image runs as UID 65532 and ships no awk, so
  the stage sets `USER 0` and installs `gawk` with the image's dnf before
  `fetch-artwork.sh` runs. The contract job verifies every `/hi` pin's
  signature against Red Hat's key in `config/redhat-hi-cosign.pub` (`just
  verify-rhhi-signatures`); Renovate's Dockerfile manager bumps the ARG,
  grouped and weekly (`renovate.json`). Use `/hi` (signed), never the unsigned
  `quay.io/hummingbird/` mirror. Do not move a stage onto an RHHI image unless
  the image provides what the stage runs: check for a shell, dnf, the user,
  and each tool. The shared pinned-fetches gate exempts only
  `:latest@sha256:`, so a new `:latest-builder@sha256:` pin also needs a line
  in `.github/pinned-fetches-allowlist.txt`.
- Images kept off RHHI, and why: `BASE_IMAGE` (`os-minimal` is a
  hummingbird-community bootc image, not in `/hi`) and the `v4l2loopback`
  stage, which compiles against the base's kernel; `iso/raw/Containerfile`'s
  Fedora builder, because the Hummingbird repositories lack
  the GTK4/libadwaita/gnome-desktop4 `-devel` packages gnome-setup builds
  against; `ghcr.io/qemus/qemu` (no RHHI equivalent); and every image that
  runs Utah itself (`check-repos`, `check-desktop-contract`, the install
  medium).

## Clock synchronization and TLS failures

Time sync is `systemd-timesyncd`, as on GNOME OS and Dakota (#1228): chrony
is in `packages/base.toml` `[excluded]`, `85-utah-desktop.preset` enables
timesyncd over Hummingbird's `90-default.preset` disable, and
`/usr/lib/systemd/timesyncd.conf.d/10-gnome-os-fallback-ntp.conf` sets
`FallbackNTP=gnome.pool.ntp.org`, the server gnome-build-meta compiles in
(`core-deps/systemd-base.bst`). Hummingbird's compiled-in
`*.hummingbird.pool.ntp.org` does not resolve publicly, and NetworkManager
does not pass DHCP NTP servers to timesyncd, so without the drop-in a fresh VM
clock can sit behind certificate validity dates (#594). Before treating a TLS
"not yet valid" failure as missing CA certificates, check
`timedatectl timesync-status` on the booted machine. Dakota's
`ublue-firstboot-date.path` starts the install-date stamp only once
`/run/systemd/timesync/synchronized` exists. A source-string assertion alone
cannot prove time sync; confirm it on a booted VM.

## Where the build time goes

The package transaction is the most expensive layer, and every layer commit in
the final stage after it costs roughly forty seconds more. On 2026-12-21 a
testing build with a kernel cache hit took 33 minutes for both `main` and
`nvidia-gaming`. Read the step timings of a recent run before deciding what is
worth changing.

## Why the image is not sharded across runners

The four flavors already run on four runners; that is the parallel dimension,
and it is exhausted. Within one flavor, every step mutates the same root
filesystem and depends on the one before it -- packages, then the desktop
configured on top of them, then the flavor's kernel work, then cleanup and
lint -- so there is nothing left to hand to a second machine. Building the
shared prefix once and having the flavors start from it was costed and
rejected: pushing and pulling that layer takes about as long as the four
runners take to rebuild it side by side, and pull-request builds cannot push
to GHCR at all. It would reduce compute minutes, which the free tier does not
charge public repositories for, and not wall clock, which it does not help.

The one genuinely serial dependency in the workflow, the kernel cache, is
handled by splitting the matrix (see `docs/skills/flavors.md`) rather than by
splitting the build.

## No registry layer cache

`just build-ghcr` passes neither `--cache-from` nor `--cache-to`. Its output can
be published and signed (the reusable build and `candidate-common.yml`), and
podman reuses a cached layer without checking who pushed it, so a registry cache
would let anyone with `packages: write` put content under our signature (#2541).
Check the source of a layer before adding one back. Removing it cost no time:
the builds sampled for #2541 never had a cache hit.

Local builds and retries on the same machine still use podman's own layer cache.
The transaction's cache key is its COPY'd inputs: the manifests, the repo
files (the `# factory-pin:` stamp among them, #371) and the install script,
plus every ARG declared above it. `SOURCE_DATE_EPOCH` is one: `build-ghcr` sets
it to the last commit that touched a build input (`scripts/`, `system_files/`,
`config/` and others), so such a commit reruns the transaction even when the
manifests did not change.
Hummingbird's own repository is unpinned and rolling, so none of those move
when it publishes. `build-ghcr` therefore resolves the repository's
`repomd.xml` `<revision>` -- a publish timestamp -- and passes its UTC day as
`ARG HUMMINGBIRD_REPO_DAY`, declared directly above the transaction. The day,
not the raw revision: Hummingbird republishes several times a day, and keying
on every publish would rebuild the most expensive layer on nearly every run.
Unresolvable metadata warns and builds with `unresolved`; `build-local` and
direct builds keep the `unset` default.

## Adding a script

All of Utah's scripts arrive in one COPY, staged under `/tmp/utah-scripts/`
because a multi-source COPY cannot rename. Build-time scripts are installed
into `/usr/local/libexec/` by the rename loop in the same RUN. Runtime helpers
must instead install into `/usr/libexec/`: `/usr/local` points into
`/var/usrlocal`, which clean-stage removes. The Secure Boot helper is one such
runtime helper, and the desktop contract requires its installed path.

1. Add the file to the `COPY scripts/... /tmp/utah-scripts/` list.
2. For a build-time script, add a `source:utah-<name>` pair to the rename loop.
   For a runtime helper, install it under `/usr/libexec/` and add it to the
   desktop contract. Keep the `utah-` prefix in either case.
3. Run `just check`.

The destination directory may be absent in the Hummingbird base. Use
`install -Dm 0755` in the loop, retaining `${pair%%:*}` for the source and
`${pair##*:}` for the destination. `${pair##:*}` does not strip the source
name: it installs a filename containing the entire colon-separated pair.

## Build-only dependencies go in a builder stage

When a step needs a package the image must not ship, compile it in a stage of
its own and hand over only the result. The `v4l2loopback` stage is the example
(#291): it installs kernel-devel (from the kernel cache, else from Koji,
signature-checked against the committed
`packages/RPM-GPG-KEY-fedora-44-primary`) plus Fedora 44 to resolve
its build dependencies, compiles the module and `v4l2loopback-ctl` into
`/out`, and the final stage bind mounts `/out` into the flavor step
(`RUN --mount=type=bind,from=v4l2loopback,...`) instead of COPYing it, so no
layer is added. The builder never runs `depmod` against `/out`: a partial
`modules.dep` would be laid over the image's. Unless `main` is built with
`KERNEL_LOCKDOWN=true`, the flavor step copies the staged files in and
`utah-install-v4l2loopback base` only registers and asserts them;
`utah-install-v4l2loopback ogc` compiles against the OGC tree that
`install-ogc-kernel.sh` preserves, which needs `CONFIG_VIDEO_DEV` in that
kernel (enforced by its `required_config`). That `ogc` run is the tree's last
consumer, so once its module is verified it removes `/usr/src/linux-<ogc>` and
the `modules/<ogc>/build` symlink (#684). The tree is 286 MiB uncompressed --
`cp -a arch/x86` carries the built objects and boot images -- and cost about
150 MiB of the live ISO's zstd-3 squashfs on every gaming flavor. The removal
lives in `install-v4l2loopback.sh` and not in `install-ogc-kernel.sh` for two
reasons: that script is in the kernel cache tag, and the cache tarball still
has to carry the tree for the NVIDIA and v4l2loopback compiles; and it lands
in the same RUN layer that unpacked the tree, where a deletion actually
shrinks the layer. A later layer's whiteout only helps after chunkah
rechunks, and a local `just medium` installs the un-rechunked layers as they are.

The staged base module is copied into the image in the flavor step, except on
`main` built with `KERNEL_LOCKDOWN=true`. Keeping it out of the shared prefix is
required because that build enables kernel lockdown and fails on any module
without a signature, and the staged `v4l2loopback.ko` is unsigned. `main`
already boots Fedora's signed kernel, whose in-tree modules are signed.
Lockdown is still off by default; turning it on is a separate decision. The
`just build-ghcr` recipe forwards `KERNEL_LOCKDOWN` to the build, and the
Containerfile rejects values other than `true` or `false` rather than silently
selecting the unhardened path. `build.yml`'s `build_lockdown` job builds this
variant on pull requests that touch its inputs.

After the final NVIDIA, OGC, and v4l2loopback package steps, the flavor layer
runs `utah-regenerate-initramfs`. The helper selects the exact bootc kernel,
promotes the OGC kernel for gaming flavors, rebuilds that release's initramfs,
and verifies early microcode plus the installed TPM/passkey/smart-card unlock
modules, the Plymouth theme, and (where the kernel builds it as a module) the
zstd driver `zswap.compressor=zstd` needs at init (#1224), before the image
can commit.

## The SELinux module store lives under `/etc/selinux`

Hummingbird keeps the libsemanage store under read-only `/usr/lib/selinux`,
so on a booted system `setsebool -P`, `semanage` and `semodule` cannot write
or even lock it (#551). `utah-relocate-selinux-store`
(`scripts/relocate-selinux-store.sh`) moves `targeted/active` and `final` to
`/etc/selinux` and rewrites `store-root`, as Fedora atomic and Bluefin do. It
runs in the package transaction RUN immediately before `utah-fix-home-labels`,
so that script's `semodule -n -B` rebuilds into the final location, and it
fails the build rather than guess on an unexpected layout
(`tests/test_selinux_store.py`). Why updates still deliver policy, the
trade-offs, recovery and the OSTree-only scope are in
`desktop-contract/references/selinux-modules.md`, "The module store lives
under `/etc/selinux`".

## Clean and lint share a layer

Everything above writes build-time residue that bootc lint rejects: dnf logs
under `/var/log`, cockpit and dnf state under `/run`, ~45 `/var`
directories with no tmpfiles.d entry, and kernel files under `/boot`.
`utah-clean-stage` must run after the last package install, which is the
NVIDIA and OGC step, not after the main transaction. The lint that checks the
result runs in the same layer (`bootc container lint --fatal-warnings`, every
check enabled): nothing can change between the two (comment, `Containerfile`).

`/boot` ships empty. bootc deploys the kernel and initramfs from
`/usr/lib/modules/<kver>/`; the image's `/boot` is masked by the ostree
backend but not by the composefs backend, whose composefs-boot reads
`/boot/loader/entries/*.conf` as Type #1 boot entries. bootc then refuses a
BLS install with `Setting up BLS boot: Found Type1 entries in /boot` (#1129).
The entry came from the kernel cache's former Fedora kernel rebuild: its
`rpm -U` ran kernel-core's `%posttrans` `kernel-install add`, and
grub2-common's `20-grub.install` ignores `layout=ostree` and writes
`/boot/loader/entries/<machine-id>-<kver>.conf` (options taken from the build
runner's `/proc/cmdline`) plus copies of vmlinuz, initramfs, System.map,
config and symvers. The OGC installer adds `/boot/vmlinuz-<release>`, which
`regenerate-initramfs.sh` has already hardlinked into `/usr/lib/modules`.
`utah-clean-stage` empties `/boot`, and the lint's `nonempty-boot` check (it
was skipped from the first commit until #1129) fails the build on anything
left. To check a published image: `podman run --rm --network=none <image>
find /boot` must print only `/boot`.

The one deliberate exception is `/var/home`, created after clean-stage but
before lint in that same RUN. useradd ships `HOME=/home` (#576) and `/home`
is Hummingbird's `/home -> var/home` symlink, so
the homes live in `/var/home`, where the live medium's
`utah-live-setup` creates liveuser's home (#602). clean-stage strips all of `/var` except cache,
so the mkdir cannot go earlier; placing it before lint keeps lint proving
the directory is covered by the `utah-home.conf` tmpfiles entry.

The same RUN keeps `/home` the `var/home` symlink (recreating it from an
empty directory, failing on anything else). Do not replace it with Dakota's
bind mount of `/var/home` over an empty `/home` (#1234, reverted): an
Anaconda-installed machine (every Bluefin user who rebases) carries an
`/etc/fstab` line for its home subvolume at `/home`. Behind the symlink
systemd mounts it at `/var/home`; over a real directory the fstab-generated
`home.mount` overrides the image's unit, the subvolume lands on `/home`, and
every stored `/var/home/...` path (bookmarks, wallpaper `picture-uri`,
`.desktop` `Exec=`) dangles after the update. A fresh `bootc install` has no
fstab line, so no fresh-install E2E sees it; reproduce with an fstab line
(`tests/test_upgrades_keep_home_paths_working.py` has the measured run).
Build-time code that creates a home should still name `/var/home/<user>`.

The image also ships an empty `/efi` directory: GRUB can report the EFI system
partition to systemd, whose generator selects `/efi` when `/boot` is occupied.
An immutable root cannot create that mountpoint on boot. The installed-system
ISO test checks the directory and that `efi.automount` has not failed; a GRUB
`bootc install to-disk` VM should also be checked when changing this behavior.

With `/boot` empty, gpt-auto chooses `/boot` (not `/efi`) for the ESP when
nothing claims it at generator time, and on the ostree backend that stacks
its automount over ostree's `/sysroot/boot` bind. Before ostree 2026.7, after
the 120 s idle timeout `ostree-finalize-staged` could not remount it and
dropped the staged deployment (bootc-dev/bootc#2622). ostreedev/ostree#3690
(2026.7) finalizes through the boot fd instead. Hummingbird now publishes
ostree 2026.8, so Utah no longer takes ostree from the factory (`[parity]`,
`[factory].parity`) and upgrades `ostree` and `ostree-libs` from
`public-hummingbird-x86_64-rpms` in `Containerfile` until `BASE_IMAGE` carries
>= 2026.7. The `boot.automount.d` stopgap from #1823 is gone: `just
upgrade-lifecycle` with the 150 s idle passed on an image with ostree 2026.7
and no drop-in (#1853). Do not reintroduce a mask or condition on
`boot.automount` in the installed image; composefs boots mount the ESP there.
The live ISO's `iso/raw/src/usr/lib/systemd/system/boot.automount.d/50-utah-live.conf`
is separate and stays; `tests/test_image_installer.py` requires it.

## Flavor-only files

`system_files/shared` reaches every flavor through the script-staging RUN.
`system_files/nvidia` is staged in the same `inputs` stage but bind mounted
only into the flavor step, which copies it in the NVIDIA arm right after
`utah-install-nvidia`, so its drop-ins land beside the packages they adjust
and never on `main` or `gaming`. Put a file there only when it is meaningless
without the NVIDIA packages; `tests/test_boot_noise.py` pins the wiring.

## `just` override and the 1.56 floor

Utah's overrides ship as `90-distro.just`. Common's `00-entry.just` imports
that optional file before `00-common.just`, and `00-common.just` imports the
shared recipe files one level deeper (projectbluefin/common#1825), so Utah's
recipes are shallower than Common's. The override wins on `just` >= 1.56,
which stopped deduplicating an AST across nested imports of the same file;
earlier versions deduplicated, Common's deeper import shadowed ours, and every
override silently reverted to Common's recipe (issue #449). Do not ship,
rename or move Common's `00-entry.just` or `00-common.just`: an earlier
Containerfile renamed the entry onto `00-common.just`, which then imported
itself and broke every `ujust` call (#1979).

Utah ships no `default.just` or `system.just` of its own. It used to vendor
Dakota's (`files/just-overrides/` at `bf271777`, #1231) over Common's by path;
Common now ships those recipes with Utah's behaviour (projectbluefin/common#1855):
the Secure Boot recipes dispatch to `/usr/libexec/utah-secure-boot`,
`enroll-secure-boot-key` refuses on Utah, and `confirm`/`verify` route to
projectbluefin/utah through `ublue-image-repo`. Utah-only recipes (developer
tools, `rebase-helper`, `clean-system`, and `file-issue`, `kargs`, `mount-drive`
and `toggle-network-monitoring`, which Common retired) live in `90-distro.just`,
with the dev-flatpaks Brewfile they read from `/usr/share/ublue-os/homebrew/`
(fonts come from Common's `fonts.Brewfile`). Do not reintroduce a local copy of
a Common recipe file: it would overwrite Common's by path.
`tests/test_ujust_overrides.py` loads `90-distro.just`, so a recipe that
breaks parsing or loses an override fails there, and it fails if
`90-distro.just` redefines a recipe Common now owns.

The shipped image is already past the floor: `baselines/utah/rpms.tsv` records
`just 1.57.0-1.hum1.bfin`. The `just` package comes from the base manifest and
its version is not pinned here. Two checks keep it that way:
`tests/test_ujust_overrides.py` asserts the baseline NEVR stays >= 1.56 so an
image regression below the floor fails the suite, and the same module's
host-side override tests skip with a message naming issue #449 when the
developer's own `just` is below the floor. `just` is listed in
`packages/base.toml` -- do not pin or override its version there or in
`packages/utah.toml`.

## Verification

```bash
just check
```

A new RUN in the final stage needs a reason: it adds a layer commit.

### Native layer reproducibility

Final cleanup does not repair earlier native layers. Stage COPY origins in a
scratch input stage and bind it into the existing overlay RUN; normalize
generated metadata before each runtime layer commits. Preserve unchanged RPM
payload mtimes, symlink targets, and read-only mounts. Clear transaction logs,
SQLite state, machine-id and random seed in their producing layer.

Deletion-marker headers are invisible in the merged filesystem. Canonical
Just recipes use Podman >= 5.5 timestamp rewriting with an epoch derived from
the latest commit to build input paths; documentation-only commits retain the
cache key. Before export, reject an epoch older than any RPM payload so Python
timestamp bytecode is never invalidated. Keep the final helper on a read-only
mount outside /tmp, because cleanup removes installed helpers and clears /tmp.

Run `just check-reproducible main` to compare two uncached builds with fixed
arguments and every ordered native layer. The combined review candidate at
e44e438 matched all 37 layers and image IDs in run 37576445666. Published
chunkah ordering and non-main flavor acceptance need separate evidence.

### Same-size edits after an mtime pin

A file rewritten in a later layer must differ from the earlier layer's copy
in size or mtime, not only in content. Every runtime layer ends with
`utah-pin-build-mtimes`, which stamps each path RPM does not own with
`SOURCE_DATE_EPOCH` -- the same value the earlier layer's copy already
carries. containers/storage's naive layer diff, which buildah uses on kernels
with `CONFIG_OVERLAY_FS_REDIRECT_DIR` (the hosted runners among them),
decides "modified" from mode, owner, mtime and size alone and never reads
content. An in-place edit that keeps the byte count is therefore dropped from
the layer, and the merged image -- and so chunkah's rechunked output -- keeps
the old bytes while the RUN's own assertions passed.

That is how #735 shipped: the flavor step's `sed` from `enabled=1` to
`enabled=0` in `utah-packages.repo` keeps the length, the pin followed it, and
the published image carried the repository enabled with a `file://` baseurl
that exists only during the build; the live ISO build's first `dnf5 install`
failed on it. The flip now appends a comment line to the file and greps for
it, so the diff cannot miss the change and the build fails closed if the
added bytes go missing (`tests/test_package_resolution.py`). Apply the same
rule to any future `sed -i` on a file an earlier layer already committed:
add or remove bytes, or do the edit in the layer that first writes the file.

The RPM database has the same problem when SQLite deletes rows but keeps its
allocated pages. In the build behind #2104 the desktop layer recorded
whiteouts for `meson` and `sassc` but omitted the updated `rpmdb.sqlite`, so
the published image still reported the removed tools as installed. Give each
RPM-changing layer its own `UTAH_RPMDB_EPOCH_OFFSET` below the build epoch.
Layers that do not change the database retain its timestamp.

### Image provenance

Canonical build recipes pass the full Utah commit and extension provenance
through late build arguments. `verify-gnome-extensions.py --print-provenance`
resolves each installed UUID to `.gitmodules` and the index gitlink, rejecting
mismatched or modified checkouts. Resolve this in a standalone shell assignment
before invoking the build engine, so `set -e` stops on a failed pin check;
command substitutions inside build arguments do not propagate their failure.
Two Bluefin Bling extensions share one pin.
Release-archive extensions record the verified download URL and SHA256 as
well as their reference source commit; that commit does not identify the
archive's built bytes.

After extension installation, `--record-provenance` writes
`/usr/share/utah/provenance.json`, including installed metadata versions and
the image references actually passed to the build. For every flavor,
`build-ghcr` and `check-reproducible-build.sh` replace `BASE_IMAGE` with the
cosign-verified kernel cache, so `base_image` identifies `utah-kernel-cache`,
not the Hummingbird pin declared at the top of the Containerfile. The declared
Hummingbird pin is not recorded separately in this file; inspect
`Containerfile.kernel` at the recorded Utah commit (`utah.commit`) to find it.
Local unpinned image references have a null digest rather than
borrowing the production pin.
The `built` timestamp uses `SOURCE_DATE_EPOCH` (the reproducible build-input
time), not wall-clock time. Keep this in the existing desktop RUN before
mtime normalization. Direct Containerfile callers must provide `SHA_HEAD`
and `GNOME_EXTENSION_PROVENANCE`; missing provenance fails the build.
