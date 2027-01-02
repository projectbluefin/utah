# Secure Boot: what is unsigned and where it gets signed

Owner decision (2026-11-20, #1225): Utah does **not** sign anything with a key
of its own, and users never enroll a Utah MOK, unlike Dakota. Everything on the
Secure Boot path must be signed by the chain the base image already trusts,
which means getting each piece upstream.

That chain is **Fedora's**, not Hummingbird's. `os-minimal` takes `shim-x64`,
`grub2-efi-x64` and `kernel` from `fedora-44-updates`. Its README says
"Fedora complements the kernel and lower-level stack", and Hummingbird's rpms
repository has no kernel, shim or GRUB package and signs no EFI binary.
Hummingbird builds `systemd` (including `systemd-boot` and `systemd-boot-unsigned-x64`). Its kernel
import is a draft (redhat/hummingbird/rpms!4636).

## Inventory (ghcr.io/projectbluefin/utah:testing, sha256:0578bcb6, 2026-11-19)

Collected with `sbverify --list` on the EFI binaries and `modinfo` plus the
module signature trailer on `.ko` files. Run the same against a new image to
re-check. The November image shipped `systemd-bootx64.efi` in
`systemd-boot-unsigned` with systemd 261. Starting with systemd 263,
Hummingbird ships the x86_64 binary in `systemd-boot-unsigned-x64` (#2295).
To identify the installed RPM that owns the file on the image being checked,
run `rpm -qf /usr/lib/systemd/boot/efi/systemd-bootx64.efi` inside that image.

| Component | Flavors | Signed by | Shim / lockdown verdict |
| --- | --- | --- | --- |
| `shimx64.efi` (`shim-x64` 16.1-7, Fedora) | all, installed | Microsoft UEFI CA 2011 | OK |
| `grubx64.efi` (`grub2-efi-x64` 2.12-66.fc44, Fedora) | all, installed | Fedora Secure Boot CA 20250530 | OK |
| Kernel `7.3.8-200.fc44` (Fedora's, as `BASE_IMAGE` ships it; carries the btrfs fix since #2026 retired Utah's rebuild) | main, nvidia | Fedora Secure Boot Signer (Fedora Secure Boot CA 20200709), read from the PE signature 2026-12-10 | OK |
| In-tree modules of that kernel | main, nvidia | Fedora's per-build module key | follow the kernel |
| OGC kernel `7.3.9-ogc2` (inventoried as 7.1.8-ogc1, same unsigned path; `scripts/install-ogc-kernel.sh`) | gaming, nvidia-gaming | none; `CONFIG_MODULE_SIG` unset | **refused by shim** |
| NVIDIA open `nvidia*.ko` 595.99.02 (`scripts/install-nvidia.sh`) | nvidia, nvidia-gaming | none | **refused by lockdown** |
| `v4l2loopback.ko` 0.15.4 (`scripts/install-v4l2loopback.sh`) | all, except `main` built with `KERNEL_LOCKDOWN=true` (loaded on demand) | none | **refused by lockdown** (OBS virtual camera only; boot unaffected) |
| `systemd-bootx64.efi` (`systemd-boot-unsigned` 261.2-1.1.hum1, Hummingbird) | all (bootctl updates); live ISO `EFI/BOOT/BOOTX64.EFI` | none | **refused by firmware** |
| UKIs | none shipped | n/a | n/a |

The installed chain is shim → GRUB → kernel, as `bootc install` writes it and
the gnome-setup medium copies it. On the gaming flavors it breaks at the OGC
kernel; on `nvidia`, lockdown refuses the NVIDIA module. The retired
fisherman ISO (dakota-iso's `utah-live.iso`) broke at its first binary.

## Route per piece

| Piece | Route | Submission | Tracking |
| --- | --- | --- | --- |
| btrfs fs-verity fix (drop Utah's kernel rebuild) | **Done.** Fedora 44 carries the fix since `7.3.6` (stable has it since v7.3.8) and names it in the package changelog. Utah's rebuild was retired once `BASE_IMAGE` moved to such a kernel (#2026) | [cki-project/kernel-ark!4899](https://gitlab.com/cki-project/kernel-ark/-/merge_requests/4899) (merged into `fedora-7.3`) | #1379, #2026 |
| Signed systemd-boot | Hummingbird imports Fedora's `systemd-boot` signing wrapper and signs it with a CA its shim trusts. As filed, the build signs with pesign's Red Hat Test Certificate and puts the `grubx64.efi` hardlink that shim loads in `EFI/hummingbird/` while the shim is in `EFI/fedora/`, so it needs a real Hummingbird signing step (ADR-0005). Open question to Hummingbird: is a signed systemd-boot in scope, and with which CA, or do derived images wait for Fedora 45's `systemd-boot-x64`? Fallback: Fedora's signed `systemd-boot-x64` once the base is Fedora 45, or an ISO ESP of Fedora shim + GRUB | [redhat/hummingbird/rpms!5683](https://gitlab.com/redhat/hummingbird/rpms/-/merge_requests/5683) (open; staged as the closed mirror PR [hanthor/hummingbird-rpms#3](https://github.com/hanthor/hummingbird-rpms/pull/3)) | #1380 |
| NVIDIA open and v4l2loopback modules; signing a Hummingbird kernel | Hummingbird decides whether it signs kernels and kmods (ADR-0005). Kmod packages need a Hummingbird kernel with a persistent module key first. Open question to Hummingbird: will it package and sign these two kmods once it owns a kernel, or do derived images keep building them? | [redhat/hummingbird/documentation!61](https://gitlab.com/redhat/hummingbird/documentation/-/merge_requests/61) (open; staged as the closed mirror PR [hanthor/hummingbird-documentation#2](https://github.com/hanthor/hummingbird-documentation/pull/2)) | #1381 |
| OGC kernel | Not acceptable upstream: a third-party fork that neither Fedora nor Hummingbird signs. Stays unsigned and Secure-Boot-off. The open alternative is to boot Fedora's signed kernel, which has sched_ext, ntsync and Rust binder | none | #1225 |

The GitHub repositories are hand-refreshed mirrors of the GitLab ones, used to
stage the proposals. When a proposal is filed on GitLab its mirror PR is
closed, and its row should link the GitLab MR, which is where review happens.

## What a running machine reports

`ujust secure-boot-status` prints the chain as booted, read from firmware
state, the ESP and the running kernel, never from a manifest. It replaced a
stub that told users to enroll a key Utah does not have:

| Line | Read from | What it says |
| --- | --- | --- |
| Firmware | `mokutil --sb-state`, else the `SecureBoot` EFI variable | Whether firmware verification is on. `setup mode` means no platform key, so nothing is verified. |
| Boot loader | `bootctl status` (`Product:`), else `LoaderInfo` | The loader that handed over: `GRUB 2.12` on an installed Utah system. |
| Kernel | `sbverify --list` when installed, else the PE certificate table of `/usr/lib/modules/$(uname -r)/vmlinuz`, falling back to `/boot/vmlinuz-$(uname -r)` | Whether the booted kernel carries a signature. bootc deploys the kernel from the first path; an installed system's `/boot` holds the deployment (`/bootc_composefs-<digest>/vmlinuz` on the composefs backend) and the image ships it otherwise empty. Fedora's kernel (`main`, `nvidia`) is signed; the OGC kernel is not. |
| Lockdown | `/sys/kernel/security/lockdown`, `lockdown=` in `/proc/cmdline` | The active lockdown level, and whether a karg asked for it. |
| Modules | `lsmod`, `modinfo -n`, `modinfo -F signer` | Every loaded module outside `.../kernel/` and its signer; the in-tree ones are signed with the kernel image. `nvidia` and `v4l2loopback` are unsigned today. |

`ujust check-anticheat` reads the first and fourth of those and names whichever
of Easy Anti-Cheat for Linux v2's two requirements -- Secure Boot on, kernel
lockdown active -- is missing. Both commands exit 0 on a machine that fails:
they report the machine, they do not gate it.

`ujust enroll-secure-boot-key` still exits 1 on purpose. There is no Utah key
to enroll, and it says that instead of naming one.

`ujust reseal-tpm-unlock` re-seals a LUKS2 root's TPM2 keyslot to PCR 7, the
policy the gnome-setup medium installs (`TPM2PCRs=7`, [ADR-0001](../../../adr/0001-image-based-installer.md#update-tpm2-enrollment-and-recovery-key-1405)),
so it is the reseal to run after the firmware's Secure Boot policy moves. It
reads the encrypted filesystem from `/sysroot`, where an installed composefs
(or ostree) system keeps it -- `/` itself is the composefs mount, so reading
the root device from `/` found no block device and did nothing on exactly the
installs the command exists for -- the same way `iso/raw/raw_e2e.py` does. It
refuses before touching the disk when the root is not LUKS2 or no TPM 2.0 is
present, and asks before it wipes the slot. If `systemd-cryptenroll` fails,
the old slot's state is unknown: it tells you to check
`cryptsetup luksDump` before rebooting and to keep the recovery key at hand,
rather than claiming the slot was wiped.

All three are `scripts/secure-boot.sh`, installed as
`/usr/libexec/utah-secure-boot`. Its tests
(`tests/test_secure_boot.py`) drive it against a fixture tree standing in for
`/sys`, `/boot` and `/proc`.

## When a piece lands

- **Fedora kernel with `254e15591ee4`**: landed. `kernel-7.3.8-200.fc44`
  reached `BASE_IMAGE` and Utah's rebuild was removed (#2026,
  [kernel-cache.md](../../kernel-cache.md#the-fedora-kernel)); `main` and
  `nvidia` boot Fedora's signed kernel through Fedora's shim, with sched_ext.
  On every later `BASE_IMAGE` move, `scripts/kernel_verity.py select --root
  <base rootfs>` must still report `"fixed": true`.
- **Signed systemd-boot** is available: replace `systemd-boot-unsigned-x64` in
  `packages/utah.toml`, drop `ConditionSecurity=!uefi-secureboot` from
  `systemd-boot-update.service.d/10-only-on-systemd-boot.conf`, and give the
  live ISO a shim-first ESP.
- **Signed kmods** exist: replace `install-nvidia.sh`'s module build and
  `install-v4l2loopback.sh` with the packages.
- Update the README's "Disable Secure Boot" bullet and this table each time.

## Kernel lockdown rollout

`main` boots Fedora's signed kernel, so it can run locked down, but lockdown is
off by default and no published image enables it. Building `main` with
`KERNEL_LOCKDOWN=true` adds the `lockdown=integrity` karg, omits the unsigned
`v4l2loopback.ko` (so no OBS virtual camera), and runs
`scripts/verify-module-signatures.sh`, which fails the build if any shipped
module has no signature. It checks that a signature is present, not that the
kernel trusts its key; the kernel refuses an untrusted module at load time.

CI builds this variant without publishing it (`build_lockdown` in `build.yml`).
Booting it has not been tested, and turning it on by default is a separate
decision. NVIDIA flavors stay out of lockdown until the NVIDIA module is signed
under #1381, and gaming flavors stay out because their OGC kernel is unsigned.
