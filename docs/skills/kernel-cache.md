---
name: kernel-cache
version: "1.0"
last_updated: "2026-11-29"
id: kernel-cache
one_line_purpose: Understand and rebuild the kernel cache image (OGC kernel and NVIDIA module).
entry_point: docs/skills/kernel-cache.md
category: image-build
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: []
tags: [kernel, nvidia, ogc, cache, btrfs, fsverity, secure-boot]
description: >-
  The kernel cache image, its content-hash tag, and unpack-or-compile
  behavior. Use when touching install-ogc-kernel.sh, install-nvidia.sh, Containerfile.kernel,
  flavored builds, or Secure Boot status.
metadata:
  type: reference
---

# Kernel Cache

Every flavor builds on the kernel cache image. It carries three things built once
because they are not shipped by the base image:

- **The OGC kernel** for `gaming` and `nvidia-gaming`.
- **NVIDIA's open module** for `nvidia` and `nvidia-gaming`.
- **Fedora's `kernel-devel` package** for the base kernel, so module builds do
  not depend on Fedora retaining superseded kernels in its repositories.

The OGC build takes about half an hour and the module takes several minutes.
Neither depends on what the image build does -- only on the pinned base image
and the two install scripts.

So it is paid once, in a separate image built from `Containerfile.kernel` and
tagged with a hash of exactly those inputs:

```bash
just kernel-cache-tag     # the hash
just kernel-cache-ref     # ghcr.io/<owner>/utah-kernel-cache:<hash>
just build-kernel-cache
```

CI reuses a published cache only when its digest is signed by this repository's
`build.yml` (GitHub OIDC issuer; `refs/heads/testing` and same-repo PR merge
refs only).
Misses and unsigned or wrongly signed hits are built, pushed, signed and
verified. The consumer resolves the content tag once, requires cosign, verifies
that immutable digest with the same identity regexp, and passes only those
verified bytes as `BASE_IMAGE`. A missing verifier is an error, not a skip.
A fork pull request cannot publish the cache, so no flavor is built for it.

## Fedora's signed distribution kernel

Fedora 44's `kernel-7.3.6-200.fc44` includes the btrfs fs-verity fix
("btrfs: fix the fsverity callback where unexpected range is verified") and is
signed by Fedora. The pinned `os-minimal` base therefore supplies the kernel
used by `main` and `nvidia`. The kernel itself is Secure Boot compatible and
keeps `CONFIG_SCHED_CLASS_EXT`, but the NVIDIA and `v4l2loopback` modules and
the OGC kernel are still unsigned, so Utah as a whole does not yet support
Secure Boot (see `kernel-cache/references/secure-boot.md`).

The image installer recognizes this kernel from its package changelog. If a
future base image moves to a release without the fix, it will select ostree
instead of composefs; update `scripts/kernel_verity.py` only when Fedora uses a
new marker for the same backport.

The cache build stores the base kernel's `kernel-devel` in
`/utah-cache/fedora-kernel/`, where `install-nvidia.sh` and
`install-v4l2loopback.sh` take it after `rpmkeys --checksig` against the
committed Fedora 44 key. `Containerfile.kernel` builds that copy from Koji's
unsigned `<arch>/<rpm>` plus its `data/sigcache/<key id>/<arch>/<rpm>.sig`
signature header, spliced and checked against the same key, and
`install-v4l2loopback.sh` falls back to the same splice, because Koji prunes
`data/signed/` for superseded kernels (#1835).

## What the tag hashes

The tag must change whenever anything the cache image contains would change,
and not otherwise, so it is a hash of exactly those inputs (header comment,
`scripts/kernel-cache-tag.sh`):

- `Containerfile.kernel`, whole file -- the recipe that builds the cache. Its
  `ARG BASE_IMAGE=` line names the base image, but its body is what decides
  what the image ends up containing: the repo files copied into the builder,
  and the single `RUN` that fills `/cache-out`, and the final stage's
  `COPY --from=builder`. Hashing only the `ARG` line would leave an edit to
  any of that invisible to the key, and since CI builds the cache image only
  when its tag is not already published, every flavor would silently take an
  image built from the previous recipe.
- `scripts/install-ogc-kernel.sh` and `scripts/install-nvidia.sh`, whole files,
  comments included -- the scripts that do the building.
- `packages/hummingbird.repo` and `packages/fedora-44.repo` -- the repositories
  the toolchain comes from (Fedora 44 is builder-only); a different compiler
  produces a different kernel.
- `packages/RPM-GPG-KEY-redhat-release-2` and
  `packages/RPM-GPG-KEY-fedora-44-primary` -- the keys the builder verifies
  Hummingbird's and Fedora's builder RPMs with.

Editing any of them changes the hash and forces a rebuild, comment-only
edits included. That is deliberate: the key can only ever rebuild something
that did not need rebuilding, never reuse something stale. A cheaper key
that hashed just the version pins would miss a change to how the kernel is
configured or how the module is linked (header comment,
`scripts/kernel-cache-tag.sh`).

`tests/test_kernel_cache_tag.py` holds the key to that contract: it asserts
that mutating a non-`ARG` line of `Containerfile.kernel`, or any of the six
other hashed files, moves the tag.

The `BASE_IMAGE` in `Containerfile.kernel` must match the one in
`Containerfile`, or the prebuilt NVIDIA module would be linked against a
kernel the image never boots. Two literals, one invariant, so `just check`
asserts it with a diff of both `ARG BASE_IMAGE=` lines rather than trusting
it (recipe comment, `Justfile`, `check`).

That hashed list used to be maintained by hand against a second list --
what `Containerfile.kernel` actually builds from -- with nothing tying the
two together. A `COPY` added there without a matching line in the hash
script yields a key that does not move when that input does, and because CI
skips the rebuild whenever the tag is already published, the three flavors
that consume the cache keep unpacking a kernel and a module built from the
old input for as long as the tag stays put.

`tests/test_kernel_cache_key.py` closes that: it derives the input set from
`Containerfile.kernel` (the `ARG BASE_IMAGE=` line and every non-`--from`
`COPY` source) rather than restating it, then mutates a copy of the tree and
re-runs `scripts/kernel-cache-tag.sh` to assert each derived input moves the
key, that an unrelated file (`scripts/flavors.py`) does not, and that the key
is deterministic. Add a `COPY` to `Containerfile.kernel` and the suite fails
until `scripts/kernel-cache-tag.sh` hashes it too. It runs in `just test`,
and so in `just check`.

## Unpack or compile

The cache image is the same base image plus a `/utah-cache` directory of
archives (comment, `Containerfile.kernel`). The install scripts find the
archives under `/utah-cache` and unpack them. The Fedora `kernel-devel` RPM is
captured while the cache image is built, before Fedora can retire it from the
repository. With no cache present -- a local `just build-ghcr`, or the cache
image's own build -- the same scripts compile from source, so there is no
second implementation to drift.

`nvidia-gaming` is the superset: it produces a module for the base kernel
and one for the OGC kernel, so a single cache image serves all three flavors
(comment, `Containerfile.kernel`).

The vendor installer is verified against `NVIDIA_RUN_SHA256`, a digest
committed in `install-nvidia.sh`, on both the
download path and the `/utah-cache` path — the cache image is addressed by an
input-hash tag, not an immutable digest, so a cached installer gets the same
check as a fresh one. Bumping `UTAH_NVIDIA_DRIVER_VERSION` means updating
`NVIDIA_RUN_SHA256` with it, from NVIDIA's published
`NVIDIA-Linux-x86_64-<version>.run.sha256sum` (comment, `install-nvidia.sh`).

## Verification

The OGC kernel must satisfy the live ISO and installed-root contract, not only
gaming features. `x86_64_defconfig` omits OverlayFS and SquashFS; dracut's
`dmsquash-live` depends on `overlayfs`, and Utah's live image uses zstd SquashFS.
The installer also exercises LUKS/device-mapper, while OSTree needs its
filesystem support. `install-ogc-kernel.sh` enables these explicitly and checks
the same `required_config` list after `olddefconfig`, after installation, and
on cache extraction. Never omit a dracut module to work around a missing kernel
feature.

The installer also needs btrfs: the LUKS ISO test formats and mounts the root
on `btrfs`, and the OGC kernel's `x86_64_defconfig` omits `CONFIG_BTRFS_FS`, so
the gaming flavors' live kernel had no btrfs module -- `mkfs.btrfs` succeeded
and the mount then failed with `unknown filesystem type 'btrfs'`, the same
missing `/dev/btrfs-control` as a bare module, which looked like a bad
filesystem at install time. `install-ogc-kernel.sh` enables `BTRFS_FS` as a
module beside SquashFS/EROFS and asserts it in `required_config`, so the
absence fails the build rather than the install. Changes to this contract
invalidate the cache through the existing script hash and require a real
kernel rebuild plus the install tests.

Containers need `CGROUP_BPF`. Cgroup v2 enforces device access with a BPF
program that crun loads for every container (systemd does the same for
`DevicePolicy=`). defconfig turns on `BPF_SYSCALL` but not `CGROUP_BPF`, so on
the OGC kernel every `podman run` failed with `crun: bpf create: Invalid
argument`. That included the composefs installer's containerized
`bootc install` on the gaming flavors (#1129). The option is in
`required_config`.

The gaming desktop also depends on two OGC config options that the x86_64
defconfig omits: Flatpak's Bubblewrap sandbox needs unprivileged user
namespaces (`CONFIG_USER_NS`), and Tailscale needs the TUN device
(`CONFIG_TUN`). A gaming VM boot exposed both gaps in `7.1.8-ogc1`: user
namespace creation returned `EINVAL`, and Tailscale could not load `tun`.
`install-ogc-kernel.sh` now checks both in `required_config`, so a cached or
fresh OGC kernel fails during image build instead of losing these desktop
features at runtime.

The testsuite drives key combos through `/dev/uinput`, which the defconfig
also omits: the guest has no uinput device even after `modprobe uinput`, so
every uinput step errors (smoke-b "Settings closes cleanly via Ctrl+Q" on the
gaming flavors, #741). The script builds it as a module, as Fedora ships it,
and gates on it like the options above.

zswap is missing too, but nothing errors: `kargs.d/20-zswap.toml` sets
`zswap.enabled=1 zswap.compressor=zstd` on every image (#1224), the defconfig
kernel ignores them, and `/var/swap/swapfile` runs as plain uncompressed swap.
`ZSWAP` and `CRYPTO_ZSTD` are built in with `ZSMALLOC`, gated. zram is not
built: Utah dropped zram-generator for Dakota's zswap swapfile.

Two more options came out of E2E failures, both built in and gated. With no
TPM driver (`TCG_TPM`, `TCG_TIS`, `TCG_CRB`) the gaming kernel sees no TPM
2.0, so gnome-setup asks for a passphrase and TPM2 unlock cannot work
(#1579); the gnome-setup install passed on both gaming flavors once they
were in. Guest vsock (`VSOCKETS`, `VIRTIO_VSOCKETS`, #1595) was added for the
fisherman harness's AF_VSOCK login, but it was not sufficient: the gaming
`luks` legs still failed `no SSH from the live ISO` with it (run
45900706077), cause not found, and #1578 removed that harness. When only the
gaming legs fail an E2E step, check the OGC config against
`x86_64_defconfig` first, and prove a fix with a gaming run before calling
it the cause.

The contract also covers the display. `x86_64_defconfig` enables DRM and the
Intel i915 driver and nothing else, so on any other GPU, QEMU's included, the
OGC kernel registered no DRM device: GDM started, mutter had no KMS device to
open, and the gaming flavors failed the ISO test on a black screen with
`no gnome-shell running for liveuser` while `main`, on the distribution
kernel, came up through `simpledrm`. The script enables `SYSFB_SIMPLEFB` and
`DRM_SIMPLEDRM` (the firmware framebuffer as a KMS device on any hardware),
plus `DRM_VIRTIO_GPU` and `DRM_BOCHS` for VMs, and gates on `DRM_SIMPLEDRM`
like the filesystem options.

Native GPU drivers for real gaming hardware are built as modules: `DRM_AMDGPU`
(with Display Core, `DRM_AMD_DC`) for AMD GPUs and `DRM_XE` for Intel Arc and
Battlemage, both gated in `required_config`. `DRM_NOUVEAU` is omitted because
the NVIDIA flavors use the proprietary open module. `DRM_CLIENT_SELECTION` and
`DRM_FBDEV_EMULATION` are enabled so `drm_fb_helper` exports
`drm_fb_helper_set_suspend_unlocked`, maintaining build compatibility with the
out-of-tree NVIDIA driver module when `DRM_TTM_HELPER` is selected by amdgpu/xe.
At runtime, these drivers require their corresponding firmware (`amd-gpu-firmware`,
`intel-gpu-firmware`), which the image carries via `linux-firmware` in `packages/utah.toml`.
When diagnosing display issues on real hardware, verify that the installed gaming
flavor initializes its native driver (`[drm] Initialized amdgpu` in the journal)
rather than falling back to `simpledrm`. When diagnosing a black live session,
compare `live-serial.log` for `[drm] Initialized` lines between the `main` and `gaming`
diagnostics artifacts before reading GDM logs.

```bash
just kernel-cache-tag
just check
```
