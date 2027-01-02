# Utahraptor

<!-- BEGIN E2E VERIFICATION -->
[![Verified install: fastfetch on first boot](https://raw.githubusercontent.com/projectbluefin/utah/098da1b23555a8c6c2ddd298c19e21b5044ba63d/screenshots/14-first-boot-fastfetch.png)](https://github.com/projectbluefin/utah/tree/098da1b23555a8c6c2ddd298c19e21b5044ba63d)

*gnome-setup install test passed for commit `24f6bd114445`. [CI run](https://github.com/projectbluefin/utah/actions/runs/53244281396) also runs independent desktop tests, an update-and-rollback test and the :testing promotion, none of which gates this record; every flavor installed, booted, switched and rolled back; [screenshots and provenance](https://github.com/projectbluefin/utah/tree/098da1b23555a8c6c2ddd298c19e21b5044ba63d).*
<!-- END E2E VERIFICATION -->

†Utahraptor ostrommaysi

Bluefin built on Fedora Hummingbird. The more ... civilized murder machine.

> Your day keeps getting worse. Why are there more.

**Experimental pre-alpha** — the image builds, boots, and installs end to
end in QEMU validation: the live medium boots, GNOME STF's gnome-setup
installs it by block copy into a LUKS2 disk, and every flavor's installed
system boots to gnome-initial-setup and a GNOME session, then switches and
rolls back with bootc (verified record: [verification](https://github.com/projectbluefin/utah/tree/verification)).
Testing container images and install media are available for hardware testing,
but nothing here is ready to run on a machine you care about yet. [Filing
issues](https://github.com/projectbluefin/utah/issues) is the whole point.

## What it is

[Bluefin](https://projectbluefin.io) built on
[Fedora Hummingbird](https://fedoramagazine.org/fedora-hummingbird-linux-taking-the-hummingbird-model-to-the-full-os/) —
a minimal, hardened bootable container base that ships without a desktop. Utah
adds the Bluefin experience and a GNOME 51 desktop compiled from upstream
source.

![Utahraptor size comparison: three specimen silhouettes compared with a human](https://github.com/user-attachments/assets/56428338-54a0-4376-a53b-5f02f8b101a1)

Utah is built across two repositories:

| Repository | What it does |
| --- | --- |
| [`projectbluefin/utah`](https://github.com/projectbluefin/utah) | Assembles the bootable OS image and live ISO. |
| [`projectbluefin/utah-packages`](https://github.com/projectbluefin/utah-packages) | Compiles GNOME 51 and desktop packages from source into an OCI repository. |

## Download and image streams

- **Install medium (gnome-setup, AMD / Intel, Secure Boot off):** [`utah-installer-latest.raw.xz`](https://projectbluefin.dev/utah-installer-latest.raw.xz) ([SHA-256 checksum](https://projectbluefin.dev/utah-installer-latest.raw.xz-CHECKSUM), [checksum signature](https://projectbluefin.dev/utah-installer-latest.raw.xz-CHECKSUM.sigstore.json)), built monthly from `:stable` by projectbluefin/dakota-iso and published only after its GUI install test passes on that digest — an xz-compressed raw disk image that boots live and installs with GNOME STF's gnome-setup ([docs/adr/0001](https://github.com/projectbluefin/utah/blob/main/docs/adr/0001-image-based-installer.md)), baked Flatpaks included.

  Write it to a USB stick (everything on the stick is erased) with
  [Fedora Media Writer](https://flathub.org/apps/org.fedoraproject.MediaWriter):
  choose "Select .iso file" and pick the `.raw.xz`; it decompresses the xz
  itself. GNOME Disks ("Restore Disk Image") and
  [Impression](https://flathub.org/apps/io.gitlab.adhami3310.Impression) take
  the `.raw.xz` too. To verify the download and write it from a terminal:

  ```sh
  # Download the medium, its checksum and the checksum's keyless signature.
  base=https://projectbluefin.dev/utah-installer-latest.raw.xz
  curl -L -O "$base" -O "$base-CHECKSUM" -O "$base-CHECKSUM.sigstore.json"
  # The checksum was signed by dakota-iso's publish workflow on main.
  cosign verify-blob utah-installer-latest.raw.xz-CHECKSUM \
    --bundle utah-installer-latest.raw.xz-CHECKSUM.sigstore.json \
    --certificate-identity https://github.com/projectbluefin/dakota-iso/.github/workflows/publish-utah-installer.yml@refs/heads/main \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com
  sha256sum -c utah-installer-latest.raw.xz-CHECKSUM
  # Decompress straight onto the USB stick (replace /dev/sdX).
  xz -dc utah-installer-latest.raw.xz | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
  ```
- **Same medium as an ISO (Secure Boot off):** [`utah-installer-latest.iso`](https://projectbluefin.dev/utah-installer-latest.iso) ([SHA-256 checksum](https://projectbluefin.dev/utah-installer-latest.iso-CHECKSUM), [checksum signature](https://projectbluefin.dev/utah-installer-latest.iso-CHECKSUM.sigstore.json)), published with the `.raw.xz` after its install test passes booted as a CD-ROM and as a USB disk. It is a hybrid ISO (El Torito, shim → systemd-boot; #1404) for tools and virtual machines that expect an ISO; write it to a USB stick as-is with Fedora Media Writer or `sudo dd if=utah-installer-latest.iso of=/dev/sdX bs=4M status=progress conv=fsync`. It is uncompressed and about 9.5 GB, so it does not fit on a DVD. Verify its checksum the same way as the `.raw.xz` (`cosign verify-blob` and `sha256sum -c` with `iso` in place of `raw.xz`).
- **Testing-channel install medium:** [`ghcr.io/projectbluefin/utah-installer`](https://github.com/projectbluefin/utah/pkgs/container/utah-installer) (`testing` tag), the same medium built weekly and on demand from `:testing`, published as a zstd-compressed OCI artifact. The GUI writers above do not decode zstd, so write it from a terminal; `--long=31` is required because it was compressed with it. The artifact carries a keyless signature made by the workflow that published it, so verify it before pulling; the checksum inside the artifact cannot do this job, because whoever replaces the artifact replaces the checksum with it:

  ```sh
  # Resolve the tag once, then verify and pull that digest, so a tag moved
  # between the two commands cannot swap the artifact after the check.
  ref=ghcr.io/projectbluefin/utah-installer@$(oras resolve ghcr.io/projectbluefin/utah-installer:testing)
  # Refuse a medium this repository's publish workflow did not sign.
  cosign verify "$ref" \
    --certificate-identity https://github.com/projectbluefin/utah/.github/workflows/publish-installer.yml@refs/heads/main \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com
  oras pull "$ref"
  sha256sum -c medium.zst.sha256
  zstd -dc --long=31 medium.zst | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
  ```
- **Retired live ISO:** `utah-live-latest.iso` (fisherman installer) is retired: Utah removed fisherman in #1578 (#1569), so the ISO is no longer tested and dakota-iso no longer rebuilds it on schedule. Use the install medium above.
- **Live versions & downloads:** [docs.projectbluefin.io/utah](https://docs.projectbluefin.io/utah)

Downloads on projectbluefin.dev are built by
[`projectbluefin/dakota-iso`](https://github.com/projectbluefin/dakota-iso), the
repository that builds the install media for Utah and Dakota. Verify every
download against its checksum before use.

Like Bluefin, Utah builds four hardware flavors (`utah`, `utah-nvidia`,
`utah-gaming`, `utah-nvidia-gaming`) from `config/flavors.json`:

| Tag | Stream | Status |
| ---: | ---: | :--- |
| `:testing` | Testing | Published at `ghcr.io/projectbluefin/utah:testing` after every flavor passes the gnome-setup install test and the testsuite. |
| `:stable` | Stable | Rolling tag, moved from `:testing` on each promotion to `main` after the release gate passes on the exact candidate digests, and by a daily check whenever `:testing` has moved on. After a rollback, both paths pause until a maintainer releases by hand. Pre-alpha like everything here. |

## Parity with Dakota

Utah's parity target is [Dakota](https://github.com/projectbluefin/dakota), the
Bluefin built on GNOME OS (`ghcr.io/projectbluefin/dakota:testing`).
[`baselines/GAP.md`](baselines/GAP.md) lists every user-visible file Dakota
ships that Utah lacks, and each one is triaged in `baselines/triage.toml`;
structural differences (bootloader, security framework, swap, shells, service
policy) are tracked under [#1236](https://github.com/projectbluefin/utah/issues/1236).

`packages/base.toml` is Utah's own base manifest. It started as a copy of
Bluefin's `base.toml` and is now edited by hand as Dakota parity work lands.

| | count |
| --- | --- |
| Base manifest installed | **57** |
| Utah additions (GNOME 51, base-image parity, device firmware, desktop services) | 377 |
| Genuinely unavailable | **4** |

## Known gaps

Why this is still pre-alpha:

- **Disable Secure Boot.** No flavor is tested with Secure Boot on yet. `main` and `nvidia` now boot Fedora's own signed kernel, but the gaming flavors' OGC kernel, the NVIDIA module and `v4l2loopback` are unsigned. Utah will not sign them with its own key or ask you to enroll a MOK. Signing comes from upstream instead: signed systemd-boot and kernel modules through Hummingbird (#1225, #1380, #1381). Kernel lockdown (`lockdown=integrity`) is off in every published image; a local build of `main` can opt in with `KERNEL_LOCKDOWN=true`, which leaves out `v4l2loopback` and has not been boot-tested. Boot via UEFI with Secure Boot off, and write the install medium straight to the USB stick with Fedora Media Writer, GNOME Disks, Impression or `dd` (Ventoy and legacy BIOS are unsupported). The live session and installed systems run SELinux Enforcing. Run `ujust secure-boot-status` on an installed system to see what it actually trusts, and `ujust check-anticheat` to see which anti-cheat requirement it misses.
- **Gaming images are missing common PC drivers.** `utah-gaming` and `utah-nvidia-gaming` currently ship an OGC kernel built from a minimal configuration without drivers for NVMe internal drives, Wi-Fi, Bluetooth, game controllers, and other common PC hardware, so they may not install or start on many PCs (including after switching from another Utah image). Use `utah` or `utah-nvidia` on physical hardware until the gaming kernel is built from Fedora's configuration (#2517).
- **Switching from another `bootc` image.** Ostree's 3-way `/etc` merge can carry over `bootc-fetch-apply-updates.timer` from another image. Utah masks `bootc-fetch-apply-updates` so background updates go through `uupd` instead of silently undoing a `bootc rollback`. After switching, check `systemctl is-enabled bootc-fetch-apply-updates.timer`.
- **Coming from Bluefin: two tools are gone.** Utah follows Dakota, so two things Bluefin ships are not in the image. Time sync is `systemd-timesyncd`, not chrony: there is no `chronyc`, so use `timedatectl timesync-status` (#1228). Input Remapper is replaced by [kanata](https://github.com/jtroo/kanata) and `ydotool` (#1222), and your Input Remapper presets do not carry over. Kanata has no GUI: write a config to `/etc/kanata/kanata.kbd`, then run `sudo systemctl enable --now kanata`.
- **Updates from `testing-20261202` are silently dropped on ostree installs.** On that image, an update or `bootc switch` is staged, then lost at shutdown (bootc-dev/bootc#2622). If `/proc/cmdline` contains `ostree=`, run `sudo systemctl mask boot.automount && systemctl reboot` once, then update; once you are on a newer image, `sudo systemctl unmask boot.automount`. Composefs installs (`composefs=` in `/proc/cmdline`) are not affected; do not mask there.
- **Bootloader updates.** Systems on `systemd-boot` update their EFI partition via `bootctl` (`systemd-boot-update.service`), so `bootupctl status` intentionally shows no components. Check `bootctl status` instead.
- **Hardware, codecs, and drivers need real-world testing.** Intel/Linux Wi-Fi firmware and Intel media drivers are included, and the OGC kernel (`sched_ext`, `binderfs`) and open NVIDIA module compile, but hardware video decoding, Wi-Fi, and gaming flavors still need testing on physical machines (#383).
- **The Wi-Fi password prompt can freeze the desktop on some laptops.** On at least one Intel AX201 machine, typing into the desktop's Wi-Fi password dialog stops GNOME Shell responding; the kernel and Wi-Fi stack keep running. Connect from a terminal instead: `sudo nmcli --ask device wifi connect <SSID>` (#354).
- **CUDA is excluded** to save 7.68 GB in the base image. Use the included NVIDIA Container Toolkit to run CUDA inside containers.
- **Dakota parity is incomplete.** Dakota boots through systemd-boot with a signed chain, which Utah does not have yet (#1225), and it confines with AppArmor where Utah keeps SELinux by owner decision (#1226). For the smaller gaps that remain, see [`baselines/GAP.md`](baselines/GAP.md) and #1236.

See the [open issues](https://github.com/projectbluefin/utah/issues) to track progress or report bugs.

## Persistent SELinux changes

The update and recovery procedure below applies to OSTree installs.
Composefs installs remain experimental (#1129); SELinux policy persistence
and update verification on that backend are not established by this change.

SELinux stays enforcing on Utah, and lasting policy changes are made with the
same commands as on Bluefin: `sudo setsebool -P` for a boolean,
`sudo semanage fcontext` for a file-labelling rule, `sudo semanage port` for a
port label, and `sudo semodule -i` for a local module built with `audit2allow`.
Each of those survives a reboot.

Hummingbird's base image keeps the SELinux policy store under `/usr`, which is
read-only on a running system, so all of those commands used to fail — the
first of them silently. Utah moves the store to `/etc/selinux`, where Fedora
atomic and Bluefin keep it (links #551).

What happens on an update: the system rebuilds the policy in the new
deployment from the new image's policy plus your local changes, so both take
effect after the reboot. Nothing you changed is lost, and new policy shipped
in the image still reaches your machine.

One case needs attention: a local module the new image's policy can no longer
satisfy (for example, one that refers to a type the new policy removed) stops
that update from being applied. The machine simply keeps running the image it
had; nothing breaks. To recognise it, `bootc status` still shows the old image
after a reboot, and the log of the step that finalises updates names the
failed policy rebuild:

```bash
journalctl -b -1 -u ostree-finalize-staged.service
```

To recover, remove the module (`sudo semodule -r <name>`) and update again.
If you would rather discard every local SELinux change, restore the image's
own copy of the store and reboot:

```bash
sudo mv /etc/selinux /etc/selinux.local && sudo cp -a /usr/etc/selinux /etc/selinux
```

Changes carried in from another image (for example, a machine switched to
Utah from Bluefin) are kept, but are not promised to take effect on Utah.

## Contributing

See [docs/building.md](docs/building.md) to build locally, [docs/skills/](docs/skills/) for architecture docs, and [AGENTS.md](AGENTS.md) for agent rules.
