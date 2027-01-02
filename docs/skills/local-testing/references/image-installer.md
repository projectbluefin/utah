# Image-based installer track

The GNOME OS-style install path of
[ADR-0001](../../../adr/0001-image-based-installer.md), Utah's only install
path since the fisherman live ISO was removed (#1569). Post-Testing E2E's
`gnome-setup` job runs this workflow on every tested digest and
`promote-to-testing` needs it; `publish-installer.yml` publishes the medium
without the CI debug kargs and signs the digest it pushes (#1726). Tracking
issue: #1403. History: spike #1399.

## What it builds

| Piece | File |
|---|---|
| Live-capable layer on a published digest: gnome-setup and systemd-sysinstall from pinned `hanthor/gnome-setup` and `hanthor/systemd` commits (`GS_REF`, `SYSTEMD_REF`, fetched by commit and compared after checkout), `utah.live` units, initramfs with `systemd-volatile-root` and the live overlay ordered before both root setups (`ostree-prepare-root`, `bootc-root-setup`) | `iso/raw/Containerfile`, `iso/raw/src/` |
| Raw medium: GPT BIOS-BOOT, 512 MiB ESP, 1 GiB ext4 `/boot`, btrfs root; one `bootc install to-filesystem --generic-image --karg rhgb --karg quiet`, with `--composefs-backend` when the image's kernel has the btrfs fs-verity fix (`UTAH_RAW_BACKEND=auto`, `scripts/kernel_verity.py`; ostree otherwise); "Utah Live" BLS entry as GRUB default; removable path `EFI/BOOT/BOOTX64.EFI` (shim) + `EFI/BOOT/grubx64.efi`, without shim's fallback `fbx64.efi` ([gotcha](#gotchas-found-on-the-way)) | `iso/raw/build-raw-image.sh`, `iso/raw/medium.py`, `scripts/kernel_verity.py` |
| Offline Flatpaks in the medium's stateful `/var` (`state/os/default/var` on composefs, the stateroot's `var` on ostree), never in an image: the set the ISO bakes (`system-flatpaks.Brewfile` apps via `scripts/verify-desktop-contract.py --flatpaks`, `--no-related`, listed runtimes pinned) plus `flatpak preinstall` of the image's `preinstall.d`, run in the image with that directory bind-mounted, then `setfiles` with the image's contexts | `iso/raw/bake-flatpaks.sh` |
| Shrink to content: fstrim, btrfs balance + resize to minimum (+256 MiB, stepping up while btrfs refuses), fstrim again, cut the root partition and the file, rewrite the backup GPT; `size-breakdown.txt` shows what takes the space | `iso/raw/shrink-raw-image.sh`, `medium.py shrink-plan` |
| Hybrid ISO (#1404, main flavor, Secure Boot off): the shrunk medium plus systemd-boot on its ESP and an El Torito catalog for it, written by the medium's own `systemd-repart --el-torito`; GPT, partitions and filesystems unchanged ([below](#hybrid-iso)) | `iso/raw/build-hybrid-iso.sh`, `medium.py iso-entry`/`eltorito-rba` |
| End to end with screenshots and `evidence/results.json`; on composefs, fs-verity checks on every installed boot; the fisherman harness's installed-system checks ([below](#installed-system-checks-ported-from-the-fisherman-harness)) | `iso/raw/raw_e2e.py`, `composefs_check.py`, `atspi_drive.py`, `vte_term.py` |
| Size per step (raw, allocated, zstd -3, zstd -19 --long, xz -9, pack/unpack time) | `iso/raw/measure_medium.py` |

The installer's post-copy fixups (new filesystem UUIDs and their references,
drop the live entry, `rd.luks.uuid` + crypttab, grow root; deployments under
`ostree/deploy` or composefs's `state/deploy`) are
`iso/raw/src/usr/libexec/utah-sysinstall-post`; the partitions to copy are
written at boot by `utah-live-definitions`. The live session's app is named
"Install Bluefin", as on Dakota's live media; the logo and product name on the
pages come from os-release (`LOGO`, `NAME`). OS-Installer, the first frontend,
was removed once gnome-setup passed every stage nightly (ADR-0001 decision 4).

### gnome-setup (installer=gnome-setup, experimental)

The live layer also carries [gnome-setup](https://gitlab.gnome.org/Teams/STF/setup)
(GNOME STF), built from the [hanthor/gnome-setup](https://github.com/hanthor/gnome-setup)
mirror's `bluefin` branch, shared with Dakota (`GS_REF`), driving `systemd-sysinstall` and
`systemd-cryptenroll` over Varlink. Hummingbird's systemd 261 has neither
Varlink API (v262+), and v262 cannot mount an encrypted root (systemd#44337),
so `systemd-sysinstall`, `systemd-repart` and `systemd-cryptenroll` come from
a pinned [hanthor/systemd](https://github.com/hanthor/systemd) commit
(`SYSTEMD_REF`: systemd main plus `--install-kernel=`/`--install-boot-loader=`),
installed under `/usr/libexec/utah-sysinstall` next to the system's systemd.
The installer adds a drop-in for `ublue-boot-timeout.service` that skips
`bootctl set-timeout 5` when the kernel command line contains `utah.live`.
This preserves the firmware's boot menu timeout during a live session.
The service can still set the timeout on the first installed systemd-boot run.

The live entry carries `utah.live.installer=gnome-setup` (set by
`build-raw-image.sh`), which starts:

| Piece | File |
|---|---|
| Varlink sockets on the standard paths, live + gnome-setup only; sysinstall with the kernel and boot loader steps off (the copied ESP carries shim and GRUB) | `src/usr/lib/systemd/system/utah-{sysinstall,cryptenroll}.socket`, `@.service` |
| repart.d written at boot: every medium partition but BIOS boot by PARTUUID with `CopyBlocks=`, root into LUKS2 (`key-file+tpm2`, `TPM2PCRs=7` with a TPM 2.0, else `key-file`); gnome-setup's definitions dir links to it. `repart-unencrypted.d` next to it: the same partitions, the root without `Encrypt=`/`TPM2PCRs=` | `src/usr/libexec/utah-live-definitions` |
| The post-copy fixups, started by gnome-setup after sysinstall (`[page:installer] post-install-unit=`) and before its recovery key page wipes the empty passphrase. For encrypted installs the first run stages the entire EFI tree. After recovery enrollment, gnome-setup runs the unit again to verify the slots and reject a blank password before restoring the tree and creating the firmware entry. A plain btrfs root (no `crypto_LUKS` partition) publishes boot files in one run and gets the same fixups minus the LUKS unlock, crypttab and `rd.luks.*` kargs | `src/usr/libexec/utah-sysinstall-post`, `utah-sysinstall-post@.service` |
| Pages (language, keyboard, try-or-install, disk with the "Encrypt Disk" switch, disk passphrase without a TPM, recovery key, done), the unencrypted definitions (`[page:installer] unencrypted-definitions=`), live user's polkit grants | `src/usr/share/utah/gnome-setup/pages.conf`, `src/usr/share/polkit-1/rules.d/50-utah-live-gnome-setup.rules` |

The recorded encryption policy and the limits of the merged CI evidence
are in [ADR-0001's TPM2 update](../../../adr/0001-image-based-installer.md#update-tpm2-enrollment-and-recovery-key-1405).
PCR 7 unlock is not proof of Secure Boot support: retain the separate
upstream-signing requirement and retest recovery after firmware policy
changes. Recovery-page screenshots contain a working disk key; keep them
confined to disposable test installs, never real user disks.

Encryption is the default: the disk page's "Encrypt Disk" switch
(`Adw.SwitchRow`, accessible name `Encrypt Disk`, role switch) is on unless
the user turns it off, and gnome-setup shows it only because `pages.conf`
sets `unencrypted-definitions`. Off, gnome-setup runs sysinstall with
`/run/utah-live/repart-unencrypted.d`, skips the disk passphrase and recovery
key pages and enrolls nothing; the confirmation says whether the disk will
be encrypted. Keys on an encrypted root: with a TPM 2.0, the TPM (PCR 7) plus
the recovery key. Without one, gnome-setup's disk passphrase page (shown only
then) enrolls the passphrase the user picks, and the recovery key is a second
slot; the recovery key is never the only boot key.

The E2E (`--tpm`, workflow input `tpm`, default on)
runs the VMs with swtpm: the first boot and the rollback boot must unlock
through the TPM2 with no prompt, and the bootc switch boot runs without the
TPM and is unlocked with the recovery key read from gnome-setup's recovery
key page. Without `--tpm` (`tpm: false`) the harness fills the disk
passphrase page, checks the slots are exactly password + recovery (the
passphrase opens the root, the empty one no longer does), unlocks the first
boot and the rollback boot with the passphrase and the bootc switch boot with
the recovery key. Scheduled and PR CI runs always enable TPM; the TPM-less
path requires a manual workflow dispatch with `tpm: false` or a local run
without `--tpm`. Do not cite a default CI pass as TPM-less coverage.

`--encryption off` (workflow input `encryption`, default `on`) checks the
switch is on by default, toggles it off through AT-SPI before it selects the
target row (selecting the row opens the confirmation), and fails on a disk
passphrase or recovery key page or on a confirmation that says the disk will
be encrypted. The live target must hold a plain btrfs root and no
`crypto_LUKS` (`evidence/target-filesystems.txt`); every installed boot must
come up with no prompt, its root on no dm-crypt device, no `/etc/crypttab`
entry and no `rd.luks.*` karg (`plain_root_problems`,
`evidence/plain-root-*.txt`, screenshots `12-first-boot-no-prompt`,
`14-first-boot-plain-root`). Pull requests and the nightly run add this as a
second matrix leg for the main flavor (`e2e (<image>, unencrypted)`, raw
medium only, artifact `image-installer-<image>-unencrypted`); the
Post-Testing gate (`workflow_call`) runs only the encrypted leg.

The GUI harness waits up to 300 seconds for any recognized setup page before
sending Esc (to leave the Activities overview GNOME opens at login), settling for three seconds, and maximizing
the installer window. Keep this startup budget separate from the page loop's
shorter unknown-page timeout: an empty accessibility snapshot during slow
application startup must not trigger clicks against fallback window offsets.

`iso/raw/raw_e2e.py` classifies visible gnome-setup pages on each poll. The
target (`install.qcow2`, `/dev/vdb`) is created fresh and all-zero, so the one
accepted route is the empty-disk one: the target's row (picked by its
`51.5 GB` size) reads "This disk is fully empty" when AT-SPI exposes it, and
selecting it opens the nondestructive "Begin Installation?" dialog, confirmed
with "Install". That dialog names no disk, so the harness confirms it only
after it selected the target row itself. "Existing Data Found", any "Erase and
Install" confirmation (after "Use Entire Disk", or forced as "Insufficient
Free Space" or "Disk is Full"), or a target row reading "This disk contains
existing data" fails the run with "gnome-setup reported existing data on the
blank target disk (empty-disk detection regressed)" before anything is
pressed. Emptiness comes from the `partitionCount` systemd-sysinstall forwards on
`ListCandidateDevices` (0 for a zeroed disk or an empty GPT; absent when
libblkid finds a whole-disk signature); gnome-setup calls a fitting disk empty
only when it is 0. Its old test, `currentSizeBytes == 0`, never held:
systemd-repart reports the whole device there, so every disk read as data.
Recovery keys come from the key-shaped label; the page must also show its QR
code (`Recovery Key QR Code`, a picture under the key: behind the old icon-only
button nobody found it). Each distinct page gets one screenshot in the manifest.
Run `python3 -m unittest discover -s tests -p 'test_setup_pages.py'` for
host-only route replays; these do not replace a VM run.
Unknown pages time out after 60 seconds, interactive pages after 120 seconds,
and progress after an hour, within a 70-minute total budget. Missing controls
save `atspi-gs-miss.json` and log button names and showing/sensitive states.
Failures save `atspi-gs-failure.json` (including hidden nodes), a
`fail-setup-failure` screenshot, the installer log, and the sysinstall journal.
Treat evidence as sensitive: recovery pages and snapshots contain the disk key.

### composefs backend

The medium is built with bootc's composefs backend when the image's kernel
reads btrfs fs-verity data correctly, and with ostree otherwise (see
[Backend selection](#backend-selection)). On composefs: the
repository in `/composefs` (fs-verity on every object), the deployment's
`etc` and `.origin` in `/state/deploy/<verity digest>`, the shared `/var` in
`/state/os/default/var`, Type #1 entries with a `composefs=<digest>` karg and
the kernel in `/boot/bootc_composefs-<digest>/`. The live overlay
(`utah-live-root.service`) runs before `bootc-root-setup.service`, which then
assembles the composefs root from the overlaid `/sysroot`. The repository
itself is bound from the medium back over the overlay: erofs cannot mount
the deployment's image from an overlayfs file ("Block device required"), and
overlayfs does not pass fs-verity through. So the live entry keeps the strict
`composefs=<digest>` karg like the installed ones, and the live root sits at
overlay depth 1. The build fails if
any object lacks verity (`composefs-verity.json`), and so does the shrink
step if compression drops it. Every installed boot of the E2E checks the
strict karg, the `composefs:<digest>` root and verity on every object; the
first boot reads every object end to end and fails on a read error or a
`FILE CORRUPTED` report.

composefs costs space that ostree does not: btrfs keeps each object's
fs-verity Merkle tree (SHA-512, at least one 4 KiB block per object over
4 KiB) in metadata, which is DUP. The no-Flatpak root of run 44910214722 had
514 MB of metadata against 215 MB on ostree (run 44897756832), so about
0.6 GB more on disk, and the hashes do not compress. The full metadata also
makes the shrink step's first resize fail with ENOSPC on composefs; it steps
up and then trims again, or the chunks the resize moved stay allocated in
the file.

The live layer's `RUN` leaves podman's empty, mode 0700 `/etc/resolv.conf`
and `/etc/hostname` mount targets in the image (buildah#4242). ostree's
import deletes them; bootc's composefs backend copied them into the
deployment's `/etc`, so tmpfiles never linked resolved's stub,
NetworkManager wrote its own file into the 0700 one, and resolved logged
"Failed to open /etc/resolv.conf: Permission denied" on every live and
installed boot (run 44923414875). `build-raw-image.sh` removes them when
empty, and the E2E fails a boot that logs it. The live session also skips
`flatpak-preinstall.service`: it would download into the RAM overlay. It
skips `ublue-booted-image.service` too: the live medium is not a bootc host,
`bootc status` (root included) remounts `/sysroot` read-write first, and the
live root's read-only overlay refuses that ("overlay: No changes allowed in
reconfigure"), so the unit failed every live boot (run 45918946265). Its
`/run/ublue-os/booted-image` is optional: fastfetch falls back to
`image-info.json`.

The live user's installer grants come from
`50-utah-live-gnome-setup.rules`, by user name. gnome-setup's own
`20-gnome-setup.rules` would grant them when polkitd's
`cat /run/gnomeos/is-live` succeeds, but polkitd's cat runs as
`policykit_t`, which SELinux denies reading a `var_run_t` file: the marker
granted nothing and logged an AVC denial per authorization check (run
45918946265), so `utah-live-setup` does not create it. Without it the cat
fails with ENOENT and no denial, as on installed systems.

bootc labels the `/boot` filesystem root only on its ostree path, and
nothing labels the `/boot/efi` mountpoint or the live entry the build writes
from the (SELinux-less) CI host. On composefs, logind was denied getattr on
the `unlabeled_t` `/boot` root on every installed boot (#1368,
tuna-os/fisherman#504; run 44923414875). After its last write to `/boot`,
`build-raw-image.sh` runs `setfiles` from the image's own policy over the
whole `/boot` filesystem (the ESP is vfat, labeled at mount), records the
labels in `boot-labels.txt` and fails unless the root is `boot_t`. The
install block-copies `/boot`, so the labels carry over, and the E2E fails a
boot with any SELinux denial on a `/boot` path.

The same trap sits under `/var`. `bake-flatpaks.sh` creates
`var/lib/flatpak` from the host, and on a fresh stateroot that `install -d`
creates `var/lib` too, with no label. On first boot systemd (`init_t`) was
then denied `add_name` in the `unlabeled_t` `/var/lib`, and
`systemd-timesyncd` failed its `StateDirectory` until `start-limit-hit`
(Post-Testing E2E run 45858480299, every flavor). The bake runs `setfiles`
over all of `var/lib`, records `/var`, `/var/lib` and `/var/lib/flatpak` in
`var-labels.txt`, and fails unless `/var/lib` is `var_lib_t`. Anything the
medium build writes from the host needs the same treatment.

### Backend selection

Since 7.2, btrfs reads data through large folios, and without mainline
`254e15591ee4` fs-verity then reports intact files as corrupt
(`docs/skills/kernel-cache.md`, "The Fedora kernel"). A composefs root
is nothing but fs-verity objects, so `UTAH_RAW_BACKEND=auto` (the default,
and what scheduled and PR runs use) asks `scripts/kernel_verity.py`, run in
the image against its own kernel and rpm database, before `bootc install`.
The kernel counts as fixed if its package changelog names the fix (Fedora's
7.3.6 and later: main and nvidia), its release carries the former rebuild's
marker (`.utah1`), it is 7.3.8 or newer (7.4-rc1 excepted; the gaming flavors'
OGC 7.3.9), or it is older than 7.2 without `CONFIG_BTRFS_EXPERIMENTAL` (btrfs
there only uses large data folios under that option). A fixed kernel gets composefs, any
other kernel ostree; `composefs` forced on an unfixed kernel fails the build.
The decision is in `raw-evidence/backend.json`, `results.json` (`backend`)
and the job summary. This keeps composefs safe on `auto` if a later base
kernel lacks the fix. Post-Testing E2E's
`gnome-setup` caller passes `backend: composefs` explicitly because
`composefs_lifecycle` is a blocking gate in `.github/green-criteria.yml`
(#2270), so an unfixed kernel fails promotion rather than passing the composefs
gate on `ostree`; demote that gate before moving to an unfixed kernel. Dispatch
with `backend=ostree` for the ostree medium on any kernel.

### Offline Flatpaks

The published image and the live layer stay Flatpak-free; the workflow
fails if either has content in `/var/lib/flatpak`. bootc copies an image's
`/var` only at the first deployment and never touches it again, so Flatpaks
in the medium's stateroot `/var` reach the installed disk through the block
copy and can never be re-added or overwritten by an update. The set is the
image's `system-flatpaks.Brewfile` apps plus its `preinstall.d`,
which `flatpak preinstall` records as preinstalled, so
flatpak-preinstall.service has nothing to fetch on first boot and a removed
app stays removed. The E2E proves
both: every installed boot checks the baked list (`flatpak-apps.txt`), and an
app removed after first boot (`--remove-flatpak`, default
`org.gnome.Calculator`) must still be absent after switch and rollback, once
flatpak-preinstall.service has run with the network up. The one exception: an
app the baseline image lists in `preinstall.d` and a later booted image no
longer does is uninstalled by flatpak-preinstall.service (BudsLink after
#1950), so the E2E reads each boot's `preinstall.d` and lets such an app go.

Each run also measures the same medium without Flatpaks (`size-2-no-flatpaks.json`)
so the comparison shows what the offline set costs in download size.

### Hybrid ISO

`build-hybrid-iso.sh RAW OUT_ISO` (root, from the repository root, after the
bake and the shrink) turns the medium into an El Torito hybrid, the layout
GNOME OS builds with `systemd-repart --el-torito=yes` (gnome-build-meta
`elements/gnomeos/live-image.bst`). The ISO is the raw medium byte for byte
except:

- **The ESP also boots systemd-boot.** Firmware booting El Torito media
  exposes only the El Torito image (the ESP), and GRUB reads the kernel from
  the separate ext4 `/boot`, so the kernel has to move to the ESP. shim
  stays on the removable path (`EFI/BOOT/BOOTX64.EFI`) and starts the
  image's unsigned systemd-boot (`systemd-boot-unsigned-x64`; Secure Boot off
  until #1380 brings a signed one) as its second stage
  `EFI/BOOT/grubx64.efi`; `loader/entries/utah-live.conf` is GRUB's live
  entry with the same options and the kernel and initrd copied to
  `/utah-live` (`medium.py iso-entry`), `loader/loader.conf` makes it the
  default with a 5 s menu, and the medium's own `EFI/BOOT/grubx64.efi` waits
  in `/utah-live/BOOT` (the raw medium has no `fbx64.efi`; the build fails
  if one is there, since shim would start the fallback instead). shim
  has to stay first: it extends PCR 7 (SBAT, MOK state) even with Secure
  Boot off, and gnome-setup seals the TPM2 policy (PCR 7) in the live
  session. With systemd-boot itself on the removable path, the first
  installed boot (shim -> GRUB) asked for the recovery key instead of
  unlocking (run 45940409726, `fail-tpm-unlock-first-boot.png`).
- **An El Torito catalog** (EFI platform, no emulation, sector count 0 =
  "to the end of the medium") pointing at the ESP's first 2048-byte block,
  written into the gap between the GPT and the first partition (ISO9660
  descriptors at block 16 = 32 KiB, BIOS-BOOT at 1 MiB). The build feeds
  repart one definition matching the existing ESP at its exact size, so
  repart changes no partition and only writes the catalog; the other
  partitions are foreign to it. It then reads the catalog back
  (`eltorito-rba` must be the ESP's block), diffs `sfdisk --dump` against
  the raw medium and compares every other partition byte for byte.

No container and no ISO tools: `systemd-repart` (261 has `--el-torito`) and
systemd-boot come from the medium's own deployment, mounted read-only (on
composefs the deployment's erofs image over `composefs/objects` as an
overlayfs data-only layer, the way bootc's initramfs-setup mounts it), and
repart runs in a private mount namespace chrooted into it. The host needs
util-linux, coreutils, diffutils, python3 and udev, plus the kernel's loop,
vfat, ext4, btrfs, erofs and overlay drivers (all on GitHub's Ubuntu runners).
Evidence: `raw-evidence/iso.json` (`iso_bytes`, `build_seconds`),
`iso-entry.conf`, `iso-loader.conf`, `iso-esp-files.txt`, `iso-repart.json`.

How the root is found:

- **USB disk** (or `dd` to any disk): 512-byte sectors, the kernel reads the
  GPT as on the raw medium; `root=UUID=` is found as before.
- **CD-ROM**: the drive has 2048-byte sectors and the GPT is written for 512,
  and Linux does not partition-scan optical drives anyway. systemd 261
  covers that (systemd NEWS, 261: "udev's blkid builtin will now set
  ID_PART_GPT_AUTO_ROOT_DISK_NEEDS_LOOP=1 ... systemd-loop@.service ...
  booting a fully valid GPT disk image on a block device with a
  non-matching sector size will now just work"): systemd-boot finds the
  ESP's PARTUUID from the El Torito device path (`part-discovery.c`
  `disk_get_part_uuid_eltorito`, also 261) and exports it as
  `LoaderDevicePartUUID`; udev's blkid builtin sees a GPT holding that ESP on
  a drive whose sector size does not match, and `99-systemd.rules` pulls in
  `systemd-loop@dev-sr0.service`, which runs `systemd-dissect --attach` to
  create a partitioned loop device with the GPT's sector size. Hummingbird's
  dracut leaves both out of the initramfs, so `60-utah-live.conf` adds
  `systemd-dissect`, the unit and the `loop` module; `root=UUID=` then
  resolves to `loop0p4`. A drop-in
  (`systemd-loop@.service.d/50-utah-live.conf`) keeps the live system from
  attaching a second loop device when udev replays the drive after
  switch-root: the same PARTUUIDs twice would leave the installer's
  `CopyBlocks=` sources ambiguous. GNOME OS itself does not need this: its
  live root is a zram device.

The install path is unchanged: `utah-live-definitions` reads the GPT of the
disk holding the root (`loop0` from a CD), and the block copy puts the ISO's
ESP on the target. `utah-sysinstall-post` then moves `/utah-live/BOOT/*`
back to `EFI/BOOT/` and deletes `/utah-live` and `/loader`, so the installed
ESP is the raw medium's again (shim -> GRUB -> ext4 `/boot`, the same bytes
`bootupd-state.json` records) and fails if the live entry survives.

The E2E runs the hybrid ISO for the main flavor only (the resolve job's
`iso` matrix field), after the raw leg: `raw_e2e.py --iso medium.iso
--boot-as cdrom` (AHCI `ide-cd`, `media=cdrom`) and `--boot-as usb`
(`usb-storage` on the VM's xHCI), each a full install with its own work
directory (`e2e-iso-cdrom/`, `e2e-iso-usb/`). Stage 1 presses `x` (no
systemd-boot hotkey, names no entry) between screendumps: systemd-boot drops
keys typed before its menu, but one typed while it shows stops the 5 s
countdown. It reads the menu back with tesseract (`sdboot_frame`: the live
title plus "Reboot Into Firmware Interface", GRUB's "UEFI Firmware Settings"
or "GNU GRUB" fails) and keeps it as `00-systemd-boot-menu.png`
(`evidence/sdboot-menu-ocr.txt`). The live system must report systemd-boot
in `LoaderInfo`, a `LoaderDevicePartUUID`, and its root on one loop device
backed by `/dev/sr0` (CD-ROM) or on a disk with transport `usb`
(`iso_boot_problems`, `evidence/iso-boot.txt`). After the install the
target's ESP must have `EFI/BOOT/BOOTX64.EFI` and an `EFI/BOOT/grubx64.efi`
identical to the vendor GRUB, and no `utah-live/` or `loader/`
(`target_esp_problems`, `evidence/target-esp-files.txt`).
`results.json` records the medium under `medium`. The target is `/dev/vda`
in the ISO legs: virtio disks are named in PCI order and the ISO is no
virtio disk.

### Installed-system checks (ported from the fisherman harness)

Everything the removed fisherman harness (`luks-e2e.sh`) asserted on the
system it installed is asserted by `raw_e2e.py` too, with the same
pass/fail. `Harness.check_installed` runs every check, records each one's
problems under `installed_checks` in `results.json` and fails the boot with
all of them together. The guest-side checks are scripts in `iso/scripts/`
that the fisherman harness also used, run from there rather than copied
(`tests/test_image_installer_verify.py` `InstalledSystemCheckTests` fails if one
goes):

| Check | How | First boot | Rollback boot |
|---|---|---|---|
| No emergency mode (root is locked, so the boot carries on to `graphical.target`) | `emergency.target`/`emergency.service` started this boot (`emergency_entered`) | yes | |
| `/efi` exists, `efi.automount`/`efi.mount` not failed (#1330) | `EFI_CHECK` | yes | |
| No denied bootc SELinux probe (`comm="chcon"`/`"bootc"`, #1198) | `bootc_probe_denials`; caller diagnostics in `bootc-probe-diag-*.log` | yes | |
| logrotate's `/var/lib` state and service | `LOGROTATE_CHECK` | yes | |
| Flavor: image-info `image-flavor`, OGC kernel booted on gaming (and not elsewhere), `tun` on gaming, NVIDIA module `vermagic` = booted kernel, module file and `nvidia-smi` on nvidia | `iso/scripts/verify-installed-flavor.py` in the guest | yes | |
| Unprivileged user namespaces (Flatpak sandboxes), `gnome-rounded-blur` installed and `-devel` absent | `unshare` as the user; `rounded_blur_problems` | yes | |
| CountMe: timer enabled and active, a mocked report names `utah/<flavor>:`, the opt-out marker stops the service | `iso/scripts/verify-countme-runtime.sh` in the guest | yes | |
| GNOME extensions (`EXTENSIONS`, gsconnect) reach ACTIVE within two minutes | `iso/scripts/extension-state.sh` | yes | |
| fastfetch in a terminal, read back by tesseract, and that frame differs from the clean desktop's. The shell left open afterwards is `bash --norc`: Bluefin's uwelcome banner otherwise scrolls fastfetch's kernel/desktop/shell lines out of the window and the OCR gate fails on a correct desktop (run 45858480299). Each shot is read in three page segmentation modes (`FASTFETCH_OCR_MODES`: default, `--psm 6`, `--psm 11`) before the next: the default read left the `UTAH-E2E-FASTFETCH` line under fastfetch's colour blocks out entirely on screenshots that showed it (run 48075493839, #1979), and `--psm 6` read it | `vte_term.py` + `iso/scripts/fastfetch-ocr-match.sh` | yes | |
| System Flathub remote configured | `flathub_configured` | yes | yes |
| Setup units ran, every `[services]` unit of the installed contract still enabled and not failed, `firewall-cmd --state` is `running` | `iso/scripts/e2e-services.sh` `verify_setup_state` + `scripts/verify-desktop-contract.py`, in the guest as the user | yes | yes |

The flavor is `--flavor`, or the configured flavor that publishes
`--candidate`'s repository (`scripts/flavors.py flavor IMAGE`): the switch
target is always the same repository as the image under test. The rollback
boot is the repeat boot (#19). The bootc switch boot runs another image and
gets none of these checks: an older `:testing` cannot meet rules this
checkout added later (#1343). The live session, desktop and greeter
screenshots must draw (retaken for a minute, then the run fails), the live
one below the top bar too (#786). `00-grub-menu` must be GRUB's menu
listing the live entry, read back by tesseract (`boot_frame`, transcripts in
`evidence/grub-menu-ocr.txt`): the harness holds `x` (no meaning in GRUB's
menu) over QMP from power-on so GRUB's 1 s countdown stops, then presses
Enter; shim's fallback screen or no menu within 180 s fails the live stage.
The harness needs `tesseract` on the host.

Not ported, because they test fisherman's path rather than the installed
system: the ISO's `media-input.json` receipt and the booted manifest/config
tie to it (the medium is a derived live layer installed by block copy, so its
digest is not the published one; `bootc switch` and `bootc rollback` check
digests instead), fisherman's lost-Flatpak warning, the boot-entry `rhgb`
patch, the live `btrfs` modprobe, and the `docs/verification` record.
Unlike the fisherman VM, these VMs have network: the CountMe check still
stubs curl, but the shipped timer can reach the real endpoint at boot.

## Running it

`.github/workflows/image-installer.yml` runs nightly (07:41 UTC, after the
testing build and Post-Testing E2E), on `workflow_dispatch`, and on pull
requests that touch the paths in its `pull_request` filter. Dispatch inputs: `image_ref` (exact
`ghcr.io/projectbluefin/<image>@sha256:...`), `all_flavors`, `install`
(`gui` drives gnome-setup's window through a QEMU USB tablet at AT-SPI
extents; `script` runs the same sysinstall call over SSH), `backend`
(`auto`, the default and what scheduled and PR runs use; `composefs`, which
fails on an unfixed kernel; or `ostree`),
`btrfs_compress`
(default `zstd:3`, also on scheduled and PR runs; `off` turns it off, and an
empty value means the default, because GitHub substitutes the default for an
empty dispatch input: the
shrink step rewrites every file on the root compressed after the Flatpak
bake; mounting with `compress-force` alone does nothing, because ostree and
flatpak fallocate their objects), `flatpaks` (default on: bake
the set above into the medium's `/var`; off leaves the image's `preinstall.d`
to the online first-boot flatpak-preinstall.service), `formats`.

The `image-installer-<image>` artifact holds screenshots,
`contact-sheet.png`, evidence and raw-evidence. The comparison with the
fisherman `luks` job (`compare_paths.py`) left with that job (#1569). The medium and the disks are
never uploaded: CI media carry a root SSH key, `utah.live.debug` (live user
password `live`, sshd) and the test passphrase.

Locally, with a published digest and root (KVM, podman, qemu, OVMF, zstd, xz;
the E2E also needs tesseract and ffmpeg).
The build takes about 10-15 minutes; `bake-flatpaks.sh` is optional (about
5 GB more raw, needs Flathub; without it the installed system preinstalls
them online on first boot):

```bash
sudo podman pull ghcr.io/projectbluefin/utah:testing
sudo podman build --layers=false -t localhost/utah-raw:local \
  --build-arg SOURCE_IMAGE=ghcr.io/projectbluefin/utah:testing \
  -f iso/raw/Containerfile iso/raw
sudo bash iso/raw/build-raw-image.sh localhost/utah-raw:local \
  output/medium.raw ghcr.io/projectbluefin/utah:testing
sudo bash iso/raw/bake-flatpaks.sh localhost/utah-raw:local output/medium.raw   # optional
sudo env UTAH_RAW_BTRFS_COMPRESS=zstd:3 \
  bash iso/raw/shrink-raw-image.sh localhost/utah-raw:local output/medium.raw
sudo chown -R "$USER" output
```

`dd` the shrunk `medium.raw` to a USB stick (UEFI only), or build the hybrid
ISO from it and write or burn that:

```bash
sudo bash iso/raw/build-hybrid-iso.sh output/medium.raw output/medium.iso
```

Without `UTAH_RAW_LIVE_KARGS=utah.live.debug` the live user has no
password and there is no sshd. The ISO needs Secure Boot off.

### Publishing and verifying

`publish-installer.yml` (weekly Monday 09:41 UTC, dispatch from `main`)
publishes the same medium to `ghcr.io/projectbluefin/<image>-installer` as an
OCI artifact: `medium.zst` compressed `zstd -19 --long=31` plus
`medium.zst.sha256`, pushed by oras to a `staging` tag. It signs the digest
oras reported with keyless `cosign sign` (the job holds `packages: write` and
`id-token: write`) and verifies the signature against
`publish-installer.yml@refs/heads/main`. Only after that verification passes
does it move the documented `testing` and `testing-YYYYMMDD` tags to the same
digest, so a failed sign or verify leaves neither tag pointing at an unsigned
medium (#1726). The run refuses any ref but `refs/heads/main`: that identity
is what the README's verify command checks, so publishing from another branch
would produce a medium no documented command can vouch for.

A consumer verifies before pulling, because the checksum travels inside the
artifact it is meant to vouch for:

```bash
# Resolve the tag once; verify and pull that digest, so a tag moved between the
# two commands cannot swap the artifact after the signature was checked.
ref=ghcr.io/projectbluefin/utah-installer@$(oras resolve ghcr.io/projectbluefin/utah-installer:testing)
cosign verify "$ref" \
  --certificate-identity https://github.com/projectbluefin/utah/.github/workflows/publish-installer.yml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
oras pull "$ref"
sha256sum -c medium.zst.sha256
zstd -dc --long=31 medium.zst | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
```

`scripts/check-signed-publish.py` in `just check` fails a workflow job that
publishes without granting `id-token: write` and signing in that same job, so
the next publishing step cannot land unsigned
(`.github/signed-publish-allowlist.txt` holds the exceptions, with reasons).

### Try it in a VM

Boot the medium read-only next to a blank target disk of at least 48 GB
(the medium's partitions must fit). This needs a graphical session for
`-display gtk`. Over SSH, replace `-device virtio-vga-gl -display gtk,gl=on`
in the command with `-device virtio-vga -display vnc=:1`: QEMU refuses the
`-gl` device on a display without OpenGL, and VNC has none. The firmware
paths are Homebrew's QEMU (`brew install qemu`, the usual one on
Bluefin/Utah hosts); on Fedora use `/usr/share/edk2/ovmf/OVMF_CODE.fd` and
`OVMF_VARS.fd`:

```bash
cd output
Q=/home/linuxbrew/.linuxbrew/share/qemu
cp $Q/edk2-i386-vars.fd vars.fd
qemu-img create -f qcow2 target.qcow2 64G
qemu-system-x86_64 -enable-kvm -machine q35 -cpu host -smp 4 -m 8192 \
  -drive if=pflash,format=raw,readonly=on,file=$Q/edk2-x86_64-code.fd \
  -drive if=pflash,format=raw,file=vars.fd \
  -drive file=medium.raw,format=raw,if=virtio,readonly=on \
  -drive file=target.qcow2,format=qcow2,if=virtio \
  -device virtio-vga-gl -display gtk,gl=on \
  -nic user,model=virtio-net-pci
```

1. GRUB boots "Utah Live (try or install)" by default; the live session
   autologs in and gnome-setup starts.
2. Pick the 64 GB disk, install, back up the recovery key. "Installation Complete!"
   appears in about one to two minutes.
3. Power off, then run the same command without the `medium.raw` line. The
   installed disk boots through the "Utah" firmware entry the installer
   wrote (no GRUB menu): branded passphrase prompt, gnome-initial-setup,
   desktop. `bootc status` shows it tracking `ghcr.io/projectbluefin/utah:testing`;
   `sudo bootc upgrade`, `bootc switch` and `bootc rollback` work as on any
   installed Utah.

Keep `vars.fd` between boots: the installer's firmware entry lives there.
Recreate `target.qcow2` (and copy a fresh `vars.fd`) to install again.

To boot the hybrid ISO instead, as a CD-ROM, replace the `medium.raw` line
with `-drive file=medium.iso,format=raw,if=none,id=cd,media=cdrom,readonly=on
-device ide-cd,drive=cd,bootindex=1` (the target is then `/dev/vda`);
systemd-boot shows "Utah Live (try or install)" for 5 seconds.

## Gotchas found on the way

- `systemd.volatile=overlay` disables ostree's generated `var.mount`
  (`ConditionKernelCommandLine=!systemd.volatile`), so `/var` stays read-only
  and D-Bus fails. `utah-live-root.service` runs `systemd-volatile-root
  overlay /sysroot` behind the Utah-only karg `utah.live` instead.
- dracut in a container build needs `--tmpdir /tmp`, and Utah's initramfs
  lacks `systemd-volatile-root` until `60-utah-live.conf` adds it.
- `bootc install to-disk --filesystem btrfs` puts `/boot` inside the root;
  GRUB cannot unlock repart's LUKS2 (argon2id), so the medium is partitioned
  by hand with a separate ext4 `/boot`.
- Without `rhgb quiet` on the deployment the installed disk asks for the
  passphrase in Plymouth's text mode; `kargs.d` sets neither, so
  `build-raw-image.sh` passes them to `bootc install`
  (`desktop-contract/references/boot-splash.md`).
- GNOME Shell does not focus a window that maps under the login overview,
  and GTK 4 has no AT-SPI `GrabFocus` or actions on list rows: the harness
  clicks with a USB tablet at AT-SPI extents. GTK 4 reports extents relative
  to the window, so the window is maximized first (it then starts under the
  32 px top bar).
- gnome-initial-setup's Time Zone page keeps Next insensitive until it has a
  location: GeoClue's network geolocation or its city search. CI runners do
  not always get one (run 45926390728: two of four flavors), so the harness
  searches a city when Next is insensitive. A GTK button's inner label stays
  sensitive while the button is not: match Next/Skip by button role.
- The pinned-fetches gate scans workflow text: say "bootc switch" only in
  comments, and fetch git sources by commit (`git fetch <url> <sha>`), not
  `git clone`.
- shim on the removable path (`EFI/BOOT/BOOTX64.EFI`) starts `fbx64.efi`
  when it sits beside it, and bootupd installs it there. The fallback writes
  a firmware boot entry from `EFI/<vendor>/BOOTX64.CSV`, shows "Boot Option
  Restoration ... Press any key to stop system reset" and resets: every USB
  boot left a stray NVRAM entry and an extra reset before GRUB. The E2E's
  `00-grub-menu.png` showed that screen in every flavor of Post-Testing run
  45918946265, and `live-serial.log` booted Boot0002 "UEFI Misc Device", then
  the fallback's Boot0004 "Fedora". `build-raw-image.sh` deletes
  `EFI/BOOT/fbx64.efi` (and its key in `/boot/bootupd-state.json`, kept as
  `raw-evidence/bootupd-state.json`) and fails the build if either remains,
  so shim starts `EFI/BOOT/grubx64.efi`, whose embedded `/EFI/<vendor>`
  prefix finds the vendor `grub.cfg`. The installed disk keeps that ESP: it
  boots through utah-sysinstall-post's efibootmgr entry, its removable path
  still reaches GRUB, and a later `bootupctl update` restores `fbx64.efi`
  there (Fedora's stock layout on an installed disk).
- repart's El Torito primary descriptor declares a 21-block volume and its
  boot entry a sector count of 0 ("to the end of the medium" per the UEFI
  spec). OVMF boots it as a CD-ROM all the same (local TCG boot of a 9.5 GB
  ISO). The ESP must start on a 2048-byte block: `build-hybrid-iso.sh` and
  repart both refuse otherwise.
- After a CD-ROM boot, `losetup` in the live system names the loop device's
  backing device `/sr0`: it was attached in the initrd. `iso_boot_problems`
  accepts any path ending in `srN`.
- The host kernel decides whether `build-raw-image.sh` can build a composefs
  medium: bootc mounts the erofs image from a file, which needs file-backed
  erofs (Linux 6.12+). Ubuntu 24.04's 6.8 fails with "Block device required";
  build with `UTAH_RAW_BACKEND=ostree` there. `build-hybrid-iso.sh` mounts
  the composefs image through a loop device instead.
- `raw_e2e.py` needs a writable `/dev/kvm`. Under CI (`GITHUB_ACTIONS`/`CI`)
  it fails at VM start without one (`accel_args`, #1632); locally it falls
  back to TCG with a warning. CI jobs grant it with `sudo chmod a+rw
  /dev/kvm`; a `setfacl` grant was gone by the second VM. Before #1632 that
  failed silently: in the Common candidate (run 45950837602) the live VM ran
  `-accel kvm` and the installed VM `-accel tcg`, whose first boot missed
  /boot's 90 s device timeout and dropped to emergency mode (#1631).
