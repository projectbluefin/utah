---
name: kernel-cache
version: "1.0"
last_updated: "2026-12-10"
id: kernel-cache
one_line_purpose: Understand and rebuild the kernel cache image (base kernel-devel, OGC kernel, NVIDIA module).
entry_point: docs/skills/kernel-cache.md
category: image-build
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: []
tags: [kernel, nvidia, ogc, cache, btrfs, fsverity, secure-boot]
description: >-
  The kernel cache image, its content-hash tag, and unpack-or-compile
  behavior. Use when touching the base kernel or its btrfs fs-verity fix,
  install-ogc-kernel.sh, install-nvidia.sh, Containerfile.kernel,
  flavored builds, or Secure Boot status.
metadata:
  type: reference
---

# Kernel Cache

Every flavor builds on the kernel cache image. It carries three things no
repository the image enables ships for this base:

- **`kernel-devel` for the base kernel**, which the v4l2loopback and NVIDIA
  module builds compile against. See [The Fedora kernel](#the-fedora-kernel).
  `main` needs this as much as the rest.
- **The OGC kernel** for `gaming` and `nvidia-gaming`.
- **NVIDIA's open module** for `nvidia` and `nvidia-gaming`.

That is about half an hour for the OGC kernel and several minutes for the
module, and none of it depends on what the image build does -- only on the
pinned base image and the two install scripts.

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

## The Fedora kernel

`btrfs_verify_folio()` asked fs-verity to verify the whole folio when a read
completed only part of it. Since 7.2 btrfs uses large data folios by default,
so the partial read is common: verification hashes blocks that have not
arrived, the kernel logs `fs-verity (dm-0, inode N): FILE CORRUPTED!` with
`real_hash` equal to the hash of a zero block, and the read is retried --
usually successfully, sometimes as `EIO` in userspace. A composefs root is
nothing but fs-verity objects, so a composefs install on btrfs (`bootc install
--composefs-backend`, or bootc-migrate's OSTree to composefs conversion) reads
its own system files through the bug. The fix ("btrfs: fix the fsverity
callback where unexpected range is verified") is mainline `254e15591ee4`, first
in v7.4-rc2 (linux-next `dcf8811f63af`), and stable v7.3.8. Fedora carries it
from `7.3.6` on (kernel-ark `fedora-7.3`, 2026-11-23) and names it in the
package changelog.

Until then the cache rebuilt Fedora's own source RPM with the patch and
installed it in place of the base kernel (`7.3.5-200.1.utah1.fc44`). A/B
evidence for the patch (2026-11-07, VM, 6700 fs-verity files on btrfs, 10
cold-read passes each): Fedora `7.2.15-200.fc44` logged 18 `FILE CORRUPTED`
reports, at least one on every pass; the rebuild logged none. Once the base
image moved to 7.3.8 the patch no longer applied (`%prep`: `patch does not
apply` at `fs/btrfs/extent_io.c`), so the rebuild was retired (#2026): every
flavor boots the base image's Fedora-signed kernel, with Fedora's
`CONFIG_DEBUG_INFO_BTF` and sched_ext.

The builder installs that kernel's `kernel-devel` before the NVIDIA step, so
the module is built for the kernel the images boot, and keeps the verified
package in `/utah-cache/fedora-kernel/`, where `install-v4l2loopback.sh` and
`install-nvidia.sh` take it (`scripts/fetch-fedora-kernel-devel.sh`). It comes
from `fedora-44-updates` (`gpgcheck=1` against the Fedora 44 key) while the
base kernel is current there. The Fedora mirrors drop the package once a newer
kernel supersedes it, and Koji deletes its signed copy (`data/signed/`) within
days: 7.3.8's was gone by 2026-12-27. Koji keeps the unsigned RPM and the
signature header (`data/sigcache/6d9f90a6/`), so the script joins those two,
which gives back the signed RPM byte for byte, and installs it only when
`rpm -Kv` reports a good signature from the Fedora 44 key. A superseded base
kernel therefore still builds, and moving `BASE_IMAGE` (Renovate does) is how
to follow a new Fedora kernel, not a repair. `install-v4l2loopback.sh` has the
same join for builds without the cache; a test keeps the two copies equal.

The image-based installer builds a composefs medium only on a kernel with the
fix and falls back to ostree on any other (`scripts/kernel_verity.py`: the
fix in the package changelog, 7.3.8 or newer except 7.4-rc1, older than 7.2
without `CONFIG_BTRFS_EXPERIMENTAL`, or the former rebuild's `.utah1` release
marker). A base kernel without the fix therefore moves that medium back to
ostree instead of breaking it; teach the selector the new kernel's marker if
Fedora carries a backport under another name.

## What the tag hashes

`scripts/kernel-cache-tag.sh` hashes every file the cache is built from; its
header lists them. Whole files are hashed, comments included, so a comment-only
edit costs a rebuild of a couple of hours. That is deliberate: the key may
rebuild something needlessly but never reuses something stale. Batch edits to
these files.

CI skips the build when the tag is already published, so an input missing from
the hash would silently leave every flavor on the old kernel. When you add a
`COPY` to `Containerfile.kernel`, hash its source too;
`tests/test_kernel_cache_key.py` derives the inputs from that file and fails
until you do.

The `BASE_IMAGE` in `Containerfile.kernel` must match the one in
`Containerfile`, or the prebuilt NVIDIA module would be linked against a
kernel the image never boots. Two literals, one invariant, so `just check`
asserts it with a diff of both `ARG BASE_IMAGE=` lines rather than trusting
it (recipe comment, `Justfile`, `check`).

## Unpack or compile

The cache image is the same base image plus a `/utah-cache` directory of
archives (comment, `Containerfile.kernel`). The install scripts find the
archives under `/utah-cache` and unpack them. In the cache image's own build
there is no cache yet, so the same scripts compile from source and there is no
second implementation to drift. `just build-ghcr` never compiles a kernel: it
resolves and verifies the published cache and stops if it cannot.

`nvidia-gaming` is the superset: it produces a module for the base kernel
and one for the OGC kernel, so a single cache image serves all four flavors
(comment, `Containerfile.kernel`).

The vendor installer is verified against `NVIDIA_RUN_SHA256`, a digest
committed in `install-nvidia.sh`, on both the
download path and the `/utah-cache` path — the cache image is addressed by an
input-hash tag, not an immutable digest, so a cached installer gets the same
check as a fresh one. Bumping `UTAH_NVIDIA_DRIVER_VERSION` means updating
`NVIDIA_RUN_SHA256` with it, from NVIDIA's published
`NVIDIA-Linux-x86_64-<version>.run.sha256sum` (comment, `install-nvidia.sh`).

## Verification

The OGC kernel must satisfy the install medium and installed-root contract, not
only gaming features. `x86_64_defconfig` omits OverlayFS and SquashFS; dracut's
`dmsquash-live` depends on `overlayfs`.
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

firewalld needs nf_tables (`NF_TABLES` and the `NFT_*` expressions), which the
defconfig omits as well. Without it firewalld exits seconds after boot with
status 0, so systemd reports `Result=success` while nothing is filtered. The
options are built as modules and gated, and `e2e-services.sh` asks
`firewall-cmd --state` on the installed system.

libvirt's firewalld zone lists the `tftp` service, which asks for the `tftp`
conntrack helper (`NF_CONNTRACK_TFTP`, #2454). Kconfig offers it only under
`NETFILTER_ADVANCED`, and turning that on silently drops every option that was
on only through `default ... if NETFILTER_ADVANCED=n` (masquerade, packet
logging, mark and address-type matches, and the IPv4 and IPv6 iptables
REJECT targets). The script names them and gates them.
`NF_CT_PROTO_SCTP` would newly default on, so it is disabled. After changing
netfilter options, compare the whole resolved config before and after, not only
the option you added.

The default libvirt network is a Linux bridge, and the defconfig has no
`BRIDGE`. The script builds it as a module and gates on it. libvirt's nftables
backend also runs `tc` on that bridge to fix DHCP checksums, which needs
`NET_SCH_HTB`, `NET_CLS_U32` and `NET_ACT_CSUM`; they are built and gated too.

The defconfig has no KVM either, so virtual machines would be emulated in
software. `KVM`, `KVM_INTEL` and `KVM_AMD` are built as modules and gated.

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

The OGC kernel also turns on the kernel hardening options that `x86_64_defconfig`
omits and Fedora's kernel enables (`SECURITY_YAMA`, `SECURITY_LANDLOCK`,
`HARDENED_USERCOPY`, `FORTIFY_SOURCE`, `SLAB_FREELIST_HARDENED`,
`SLAB_FREELIST_RANDOM`, `INIT_ON_ALLOC_DEFAULT_ON`, `SECURITY_DMESG_RESTRICT`),
all gated in `required_config`. `renovate.json` tracks `OGC_TAG` and `OGC_COMMIT`
together weekly against `OpenGamingCollective/linux` (review required; not
automerged), and `install-ogc-kernel.sh` derives `CONFIG_LOCALVERSION` from
`OGC_TAG` so the kernel release tracks the tag automatically.

```bash
just kernel-cache-tag
just check
```
