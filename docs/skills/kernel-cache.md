---
name: kernel-cache
version: "1.0"
last_updated: "2026-11-29"
id: kernel-cache
one_line_purpose: Understand and rebuild the kernel cache image (patched Fedora kernel, OGC kernel, NVIDIA module).
entry_point: docs/skills/kernel-cache.md
category: image-build
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: []
tags: [kernel, nvidia, ogc, cache, btrfs, fsverity, secure-boot]
description: >-
  The kernel cache image, its content-hash tag, and unpack-or-compile
  behavior. Use when touching install-fedora-kernel.sh, kernel-patches,
  install-ogc-kernel.sh, install-nvidia.sh, Containerfile.kernel,
  flavored builds, or Secure Boot status.
metadata:
  type: reference
---

# Kernel Cache

Every flavor builds on the kernel cache image. It carries three things no
repository ships for this base:

- **The distribution kernel, patched.** Hummingbird takes its kernel from
  Fedora 44 (`fedora-44-updates`), and every kernel from 7.2 on -- 7.3.x and
  7.4-rc1 included -- reports intact btrfs fs-verity data as corrupt. See
  [The patched Fedora kernel](#the-patched-fedora-kernel). `main` needs this as
  much as the rest.
- **The OGC kernel** for `gaming` and `nvidia-gaming`.
- **NVIDIA's open module** for `nvidia` and `nvidia-gaming`.

That is about an hour for the Fedora kernel rebuild, half an hour for the OGC
kernel and several minutes for the module, and none of it depends on what the
image build does -- only on the pinned base image, the patches in
`packages/kernel-patches/` and the three install scripts.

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

## The patched Fedora kernel

`btrfs_verify_folio()` asks fs-verity to verify the whole folio when a read
completes only part of it. Since 7.2 btrfs uses large data folios by default,
so the partial read is common: verification hashes blocks that have not
arrived, the kernel logs `fs-verity (dm-0, inode N): FILE CORRUPTED!` with
`real_hash` equal to the hash of a zero block, and the read is retried --
usually successfully, sometimes as `EIO` in userspace. A composefs root is
nothing but fs-verity objects, so a composefs install on btrfs (`bootc install
--composefs-backend`, or bootc-migrate's OSTree to composefs conversion) reads
its own system files through the bug. The fix ("btrfs: fix the fsverity
callback where unexpected range is verified") is mainline `254e15591ee4`, first
in v7.4-rc2. The patch file carries its linux-next id, `dcf8811f63af`. It has
no `Cc: stable`, so no 7.3.y release and no Fedora 44 kernel carries it yet
(bootc-dev/bootc#2471). The stable and kernel-ark `fedora-7.3` backports are
tracked in [Secure Boot](kernel-cache/references/secure-boot.md).

`scripts/install-fedora-kernel.sh build` rebuilds Fedora's own source RPM for
the base image's kernel (Koji's copy signed with the Fedora 44 key, also
checked against a recorded SHA-256) with `packages/kernel-patches/*.patch`
concatenated into the spec's `linux-kernel-test.patch` hook. Base variant only:
no debug kernels, debuginfo, UKI, tools or headers. The release gains
`.1.utah1` (`7.3.5-200.1.utah1.fc44`), which sorts above Fedora's build and
below any later one.

Koji deletes the signed copy once a newer kernel supersedes it (7.3.3's was
gone by 2026-11-24), so the pinned kernel can then only be a cache hit: any
edit that changes the cache tag fails with `curl: (22) ... 404`. A Renovate
`BASE_IMAGE` bump that changes the kernel cannot pass by itself. Move
`FEDORA_KERNEL_VERSION`, `FEDORA_KERNEL_RELEASE` and the SRPM SHA-256 (after
`rpmkeys --checksig` against the committed key) in the same pull request.

The builder installs the result, with its `kernel-devel`, before the NVIDIA
step, so the module is built for the kernel the images boot. The final stage
installs it into the base image itself (`install`, which also removes Fedora's
tree), so everything built `FROM` the cache -- the Containerfile's
v4l2loopback stage included -- sees it as the base kernel. `kernel-devel`
stays in `/utah-cache/fedora-kernel/`, where `install-v4l2loopback.sh` and
`install-nvidia.sh` take it. `install-v4l2loopback.sh` falls back to Koji's
signed path; `install-nvidia.sh` has no Koji fallback and fails if the cache
lacks it. The Containerfile runs `utah-install-fedora-kernel check` first, so
a build on the pristine Hummingbird base fails instead of shipping the bug.

A/B evidence for the patch (2026-11-07, VM, 6700 fs-verity files on btrfs, 10
cold-read passes each): Fedora `7.2.15-200.fc44` logged 18 `FILE CORRUPTED`
reports, at least one on every pass; the rebuild logged none.

The image-based installer builds a composefs medium only on a kernel with the
fix and falls back to ostree on any other (`scripts/kernel_verity.py`: the
`.utah1` release marker, the fix in the package changelog, 7.4 or newer, or
older than 7.2 without `CONFIG_BTRFS_EXPERIMENTAL`). Dropping this rebuild for
a Fedora kernel without the fix therefore moves that medium back to ostree
instead of breaking it; teach the selector the new kernel's marker if Fedora
carries the backport under another name.

Remove it when the fix is in the base image's kernel: delete the patch (and the
script, its `COPY`s, the `check` in the Containerfile and the
`/utah-cache/fedora-kernel` lookups), and `main` can return to the pristine
base. Moving `BASE_IMAGE` to a new kernel before then means moving
`FEDORA_KERNEL_VERSION`, `FEDORA_KERNEL_RELEASE` and
`FEDORA_KERNEL_SRPM_SHA256` in the same transaction. Otherwise the builder
compiles the old kernel successfully, then `rpm -U` rejects replacing the
newer base kernel. Never use `--oldpackage` to hide a stale source pin; rebuild
the base's exact Fedora version and retain source signature and digest checks.
The `check` also rejects a cache with the wrong module tree.

Two costs of the rebuild go away with it. First, it is signed with pesign's
Red Hat Test Certificate, not Fedora's key, so with Secure Boot enforcing, shim
refuses it just as it refuses the OGC kernel. Second, `--without debuginfo`
drops `CONFIG_DEBUG_INFO_BTF` and with it `CONFIG_SCHED_CLASS_EXT`, so `main`
and `nvidia` lack the sched_ext that Fedora's own kernel has. Getting the fix
into a Fedora-signed kernel, rather than signing Utah's rebuild, is the plan:
[Secure Boot](kernel-cache/references/secure-boot.md).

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
- `scripts/install-fedora-kernel.sh`, `scripts/install-ogc-kernel.sh` and
  `scripts/install-nvidia.sh`, whole files, comments included -- the scripts
  that do the building. The Fedora kernel's version, release and source RPM
  digest are pinned in the first.
- `packages/kernel-patches/*.patch` -- what the Fedora kernel is rebuilt with.
- `packages/hummingbird.repo` and `packages/fedora-44.repo` -- the repositories
  the toolchain comes from (Fedora 44 is builder-only); a different compiler
  produces a different kernel.
- `packages/RPM-GPG-KEY-redhat-release-2` and
  `packages/RPM-GPG-KEY-fedora-44-primary` -- the keys the builder verifies
  Hummingbird's RPMs and the Fedora kernel source RPM with.

Editing any of them changes the hash and forces a rebuild, comment-only
edits included. That is deliberate: the key can only ever rebuild something
that did not need rebuilding, never reuse something stale. A cheaper key
that hashed just the version pins would miss a change to how the kernel is
configured or how the module is linked (header comment,
`scripts/kernel-cache-tag.sh`).

`tests/test_kernel_cache_tag.py` holds the key to that contract: it asserts
that mutating a non-`ARG` line of `Containerfile.kernel`, or any of the four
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
archives under `/utah-cache` and unpack them. With no cache present -- a
local `just build-ghcr`, or the cache image's own build -- the same scripts
compile from source, so there is no second implementation to drift.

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

### Gaming peripheral drivers (`xone` and `openrazer`)

The gaming flavors (`gaming`, `nvidia-gaming`) build two additional out-of-tree
driver sets against the OGC kernel's `/usr/src/linux-<release>` tree before
`install-v4l2loopback.sh ogc` retires that tree:

- **`xone` (`scripts/install-xone.sh`):** Builds all nine `dlundqvist/xone`
  kernel modules from a commit-pinned, SHA-256-verified archive and deliberately
  omits upstream's `modprobe.conf` (`blacklist xpad` / `blacklist mt76x2u`) so
  Xbox 360 / third-party XInput controllers and `mt76x2u` USB Wi-Fi are not
  disabled image-wide (the OGC kernel already leaves both in-tree drivers
  unset). Because `xone_gip` calls `crypto_ecdh_key_len()`,
  `crypto_ecdh_encode_key()`, and `crypto_alloc_kpp("ecdh-nist-p256")`,
  `install-ogc-kernel.sh` enables and gates `CONFIG_CRYPTO_ECDH=y`. Proprietary
  Microsoft wireless dongle firmware is kept out of the image; `system_files/gaming/`
  sets `firmware_class.path=/var/lib/firmware` (`kargs.d/30-utah-xone-firmware.toml`)
  and ships `ujust install-xone-firmware`, which installs both the verified
  runtime blobs into root-only `/var/lib/firmware` (`0755 root root` via
  `tmpfiles.d`) and the opt-in `/etc/modprobe.d/xone-blacklist.conf`. Because
  `firmware_class.path` is searched before `/usr/lib/firmware` for all devices,
  the trade-off is recorded in `kargs.d/30-utah-xone-firmware.toml` and scoped
  strictly to the gaming flavors (already outside Secure Boot lockdown).
- **`openrazer` (`scripts/install-openrazer.sh`):** Builds `razerkbd`,
  `razermouse`, `razerkraken`, and `razeraccessory` from a release-pinned,
  SHA-256-verified `openrazer/openrazer` archive and installs `99-razer.rules`,
  `razer_mount`, and `sysusers.d/openrazer.conf` (`g plugdev -`). Userspace
  daemon setup with hash-verified PyPI dependencies (`--require-hashes`) is
  provided per-user via `ujust install-openrazer`.

Like `v4l2loopback` and the OGC kernel itself, these out-of-tree modules are
unsigned and stay scoped to the gaming flavors (out of `lockdown=integrity`
scope; see [Secure Boot](kernel-cache/references/secure-boot.md)).

```bash
just kernel-cache-tag
just check
```
