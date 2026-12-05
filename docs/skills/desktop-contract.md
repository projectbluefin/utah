---
name: desktop-contract
version: "1.0"
last_updated: "2026-11-27"
id: desktop-contract
one_line_purpose: Maintain Bluefin Utah identity, Bluefin desktop defaults, and first-boot Flatpak policy.
entry_point: docs/skills/desktop-contract.md
category: contracts
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: []
tags: [desktop, branding, gnome, flatpak]
description: >-
  The runtime desktop contract in contracts/bluefin-desktop.toml and its
  in-image verifiers. Use when changing branding, os-release, service
  presets, GNOME extensions, or first-boot Flatpak behavior.
on_device: docs/agent/skills/desktop-contract.md
metadata:
  type: policy
---

# Desktop Contract
`contracts/bluefin-desktop.toml` is the runtime contract for Utah's
Bluefin-derived desktop experience on top of Hummingbird. It is intentionally
separate from `packages/base.toml`: package parity proves RPMs; this file
proves Utah identity, Bluefin desktop defaults, and first-boot Flatpak policy
(header comment, `contracts/bluefin-desktop.toml`). The contract is data; two
verifiers enforce it — `scripts/verify-desktop-contract.py` for the TOML
itself and `scripts/verify-gnome-extensions.py` for the bundled extensions.

## What the contract asserts

The TOML's sections are the contract's table of contents:

- **`[branding]`** — files that must exist (Bluefin logos, backgrounds, the
  `zz0-bluefin-modifications` gschema override, fastfetch and Bazaar count
  files) plus the os-release identity. The identity fields are exact values:
  `NAME=Bluefin`, `ID=hummingbird`, `ID_LIKE=fedora`, `VERSION_CODENAME=Utahraptor`,
  `DEFAULT_HOSTNAME=bluefin`, `IMAGE_ID=utah`, and the projectbluefin.io URLs.
  `ID`, `VERSION_ID` and `CPE_NAME` are left at the Hummingbird base values
  (issue #377) so CVE scanners still recognise the image as Hummingbird-based;
  `CPE_NAME` is asserted as a base-identity pattern
  (`^cpe:/a:redhat:hummingbird:\d+$`) rather than a utah-branded exact value.
  `[branding.os_release_patterns]` shapes the fields the build generates:
  `PRETTY_NAME` is `Bluefin (Version: ...)`, `VERSION` carries `(Hummingbird)`,
  `VARIANT_ID` starts with `utah`. The verifier checks both `/usr/lib/os-release` and
  `/etc/os-release` (the file the GNOME About panel reads, which is a regular
  file rather than a symlink on some bases), and fails if either is missing or
  drifts from the contract.
- **`[branding.image_info]`** — `/usr/share/ublue-os/image-info.json` must
  name image `utah`, vendor `projectbluefin`, base `hummingbird`, with the
  flavor pattern `(main|nvidia|gaming|nvidia-gaming)` and the matching
  `ostree-image-signed` ref pattern.
- **`[configuration]`** — the dconf distro databases and locks under
  `/etc/dconf/db/distro.d/` must exist, and `/etc/dconf/profile/user` must
  select both `user-db:user` and `system-db:distro`. The factory `dconf` RPM
  ships that profile (including the `local` and `site` admin layers), so Utah
  must not overlay its own copy — a shorter file would silently drop the admin
  override layers even though the distro keyfiles keep working (#732 review).
  The GDM keyfile under `/etc/dconf/db/gdm.d/01-bluefin-gdm-logo` overrides
  `org.gnome.login-screen.logo` to point at the Bluefin mark; otherwise
  gnome-shell falls back to `fedora-logos`' Fedora wordmark at the greeter
  (#378). `file_contains` pins the live configuration: the gschema override
  references Bazaar and the Bluefin background path, the custom command menu
  points at `docs.projectbluefin.io`, the keybindings set `xdg-terminal-exec`,
  the GDM keyfile declares the login-screen schema and the Bluefin asset path.
  Common's container signature policy names `/etc/pki/rpm-gpg/RPM-GPG-KEY-redhat-release`;
  the pinned Hummingbird base supplies that key (fingerprint `567E…1D51`) alongside Utah's
  `RPM-GPG-KEY-redhat-release-2`, so no policy weakening or alias is needed.
- **`[flatpak]`** — first-boot policy: the Flathub and TunaOS remotes, the Bazaar,
  NautilusPreviewer (spacebar previews in Files), Ghostty and BudsLink preinstalls, the `99-flatpaks.sh`
  hook, and the system-flatpaks Brewfile whose app list the contract enumerates.
- **`[media]`** — GStreamer decoders that must load, not merely be installed: `openh264dec` and
  `dav1ddec` (gstreamer-plugins-rs, installed with its rsrtp/gif/hlssink3/spotify plugins as Dakota ships them; #12).
  The factory libav is built on `ffmpeg-free` (no H.264), so `avdec_h264` is not asserted (#1116).
- **`[selinux]`** — policy modules `semodule -l` must list, loaded by the build: `utah_bootc_probe` ([SELinux modules](desktop-contract/references/selinux-modules.md), #1198).
- **`[services]`** — Utah enables every unit no preset turns off, as GNOME OS and Dakota do
  (#1233): `98-utah-enable-default.preset` carries GNOME OS's and Dakota's disables, Utah's own
  disables, then `enable *`, outranking Hummingbird's `99-default-disable`; `85-utah-desktop.preset`
  overrides the base's `90-*` presets where Utah differs. `configure-services.sh` runs
  `systemctl preset-all`, and the contract's `enabled`/`disabled` lists assert key units in the image.
  [Dakota service presets](desktop-contract/references/dakota-services.md): the policy, user units, re-measuring.
  The Secret Service is oo7, not gnome-keyring ([oo7](desktop-contract/references/oo7.md), #1227).
  sudo-rs is `sudo` over C sudo's PAM and sudoers; coreutils stay GNU's (bootupd needs GNU `cp`) and uutils comes from Homebrew, `brew install uutils-coreutils` ([sudo-rs](desktop-contract/references/sudo-rs.md), #1229, #1433).
  Update policy delegates background updates to `uupd.timer`; `bootc-fetch-apply-updates.timer` and
  `bootc-fetch-apply-updates.service` are masked in `/etc` and `/usr/lib` (and disabled in
  `85-utah-desktop.preset`) so cross-vendor `/etc` 3-way merges (e.g. switching from Bluefin) do not
  carry active `timers.target.wants` symlinks that bypass uupd staging or undo manual rollbacks.
  Switchers can mask them by hand if a local `/etc` symlink survived. uupd matches Dakota ([uupd](desktop-contract/references/uupd.md)).

  The firstboot-date, booted-image and remove-installer units, from `dakota-config-firstboot-date`
  (#1265), are Dakota parity (#675): install-date stamping once timesyncd reports its first sync
  (`ublue-firstboot-date.path`, #1228) and the booted-image snapshot Common's
  `/usr/libexec/ublue-booted-image` falls back to.
  `configure-services.sh` applies [Dakota's edits to Common](desktop-contract/references/dakota-common-edits.md)
  (month units, weekly stats, Ghostty theme, logos; #1266),
  removes the bling helpers bluefin-cli replaces ([terminal experience](desktop-contract/references/bluefin-cli.md)), checks image-info ([bootc compatibility](desktop-contract/references/image-info.md)), and applies [Dakota's desktop defaults](desktop-contract/references/dakota-desktop-defaults.md).

  bootc applies presets on first boot, so a unit's state comes from the
  presets, never from a build-time `systemctl enable` (#98: `flatpak-preinstall`
  shipped "enabled" and booted disabled). `ServiceMaskParityTests` resolves the
  contract's units against the preset files. Check a booted VM with
  `systemctl is-enabled <unit>` when in doubt.

  The Flathub remote is a `/etc/flatpak/remotes.d` descriptor, applied to the
  repo once, when `/var/lib/flatpak/repo` is created. Flathub's descriptor has
  no collection ID, while common's preinstall entries pin
  `CollectionID=org.flathub.Stable`, and `flatpak preinstall` silently skips a
  remote whose ID differs ("Nothing to do."). `configure-services.sh` adds
  `DeployCollectionID=org.flathub.Stable` to the descriptor at build time.
  Editing the descriptor on a booted system changes nothing once the repo
  exists (`xa.applied-remotes`); use `flatpak remote-modify --collection-id`.

  FlatPark (common's `/usr/share/flatpak/remotes.d/flatpark.flatpakrepo`) has
  no collection ID, so its preinstall entries (`ghostty.preinstall`) name no
  `CollectionID` and use `Branch=stable`; flatpak takes the one remote that has
  the id. Utah uses no TunaOS OCI remote (`tunaos.org/flatpak`).

  Once enabled, the preinstall's Flathub download held `graphical.target` for
  60 s on first boot: common's unit is a oneshot wanted by `multi-user.target`.
  `flatpak-preinstall.service.d/10-utah-background.conf` sets
  `DefaultDependencies=no` with the equivalent explicit ordering, so it runs
  in the background (the unit keeps its own `network-online.target` ordering).

The common image pinned in `Containerfile` (`COMMON_IMAGE_SHA`) includes
`projectbluefin/common#1284`, which removed Warehouse and smile from Bluefin's
default Brewfile. Utah follows that set plus Dakota's BudsLink append ([Dakota desktop defaults](desktop-contract/references/dakota-desktop-defaults.md));
the ordered app contract otherwise changes with the pinned artifact.
Read the live pin from `Containerfile` — Renovate rewrites it there, so no
digest is repeated in this document. The verifier still compares the actual
inherited Brewfile.

The same pinned Common artifact owns ChairLift's alpha.4 helper and ublue
policy. Their payload matches the release and requires administrator
authentication for all nine actions.
The full Control Center integration follows Dakota: Common supplies the
all-user launcher/icons, distro config, trusted `projectbluefin/tap/chairlift`
Brewfile, bootc staging helper/policy, and three GSettings schemas. The desktop
contract checks those payloads and global enablement of
`brew-preinstall.service` and `ublue-user-setup.service`.

`brew-preinstall.service` installs the GUI into the shared Homebrew prefix
on graphical login after user setup; network access and a working brew are
required. Common's `01-brew-preinstall.preset` alone does not enable it on
Utah: bootc applies system presets, not global user presets. Enable this
required unit with `systemctl --global enable` during composition and fail
if it is absent. Keep Common's lifecycle/migration implementation intact.
On a fresh installed VM, check `systemctl --user status brew-preinstall`,
`brew list --cask chairlift`, and launch Control Center from GNOME. Confirm
settings persist and authenticated system update staging works; static gates
prove image wiring, not a completed first-login download or GUI behavior.
Homebrew native compilation invariants, the `/home` symlink and the brew prefix, and the polkit update-staging path are in the
[ChairLift reference](desktop-contract/references/chairlift-runtime-invariants.md); `packages/base.toml` `[fedora]` retains `make`, `gcc`, `gcc-c++`.

## NoNewPrivileges and SELinux domain transitions

Hummingbird's hardened units can set `NoNewPrivileges=yes` where Fedora's do
not. Under NNP a domain transition needs an explicit `nnp_transition`
permission, and when the targeted policy lacks one the daemon silently runs in
`init_t` and fails on its first labelled write. avahi-daemon (0.9~rc4) is the
known case (#443): it exited 255 every start, so mDNS never worked.
`avahi-daemon.service.d/10-utah-selinux.conf` sets `NoNewPrivileges=no`; the
daemon still runs confined as `avahi_t`. Spot others on a booted VM with
`journalctl -b | grep nnp_transition` and `ps -eZ` (a daemon showing
`init_t` is the symptom). Policy modules: [SELinux modules](desktop-contract/references/selinux-modules.md).

## First-boot work must not gate graphical.target

`systemd-analyze critical-chain graphical.target` on a fresh VM is the check.
A target orders itself `After=` every unit it `Wants` unless that unit sets
`DefaultDependencies=no`, so a `Type=oneshot` wanted by `multi-user.target`
holds both targets until it exits. `bootc-unified-storage.service` did that for
the full registry pull of the booted image (82 s of a 1 min 32 s boot on a
datacenter link), despite a comment claiming it needed no network. It now sets
`DefaultDependencies=no`, idle priority and 15 minute retries, but the pull
still starved first boot (geoclue start timeout, TuneD on the sysroot lock), so
it has no `[Install]`: `bootc-unified-storage.timer` starts it 15 minutes after
boot. Never wrap `bootc` in `sh -c`: its `install_exec_t` label is its SELinux
entrypoint (wrapped, `chcon` was denied). Pinned by `tests/test_unified_storage_unit.py`.

## Boot-error noise is a bug (#444)

`ujust report` attaches the current boot's error-priority journal, and on a
fresh Utah it was nearly all noise, which buried the stack traces in #444.
Each source was fixed at its root and is pinned by `tests/test_boot_noise.py`.
All but the `systemd-remount-fs` entry were verified on a booted VM; that
one is pending a composefs boot check (see below):

- `Failed to resolve group 'plugdev'` / `'nintendo_switch'`, about 100 lines:
  udev rules from libfido2 and common name groups nothing creates.
  `sysusers.d/bluefin-udev-groups.conf` (`dakota-config-udev-groups`, #1265) creates them.
- `fchmod() of / failed: Read-only file system`: systemd's `root.conf`
  (`z / 555`) cannot apply to the composefs root. `/etc/tmpfiles.d/root.conf`
  masks it by name with a comment-only file.
- `Creating mailbox file: No such file or directory` on every `useradd`:
  clean-stage drops `/var/spool/mail`. `tmpfiles.d/utah-mail.conf` recreates it.
- `error loading config '.../50-bluefin-bt-switch.conf': Invalid argument`:
  PipeWire 1.6 rejects a conf.d file with no assignment. Common's copy now
  carries `pulse.cmd = [ ]`, so Utah ships no override; the contract pins it (#1267).
- `systemd-remount-fs.service: mount: /: fsconfig() failed: overlay: No
  changes allowed in reconfigure` (#585): systemd-remount-fs unconditionally
  remounts `/` read-write, but the composefs root is `ro` (`findmnt /` shows
  `composefs overlay ro,...`), so the remount fails and the unit exits 1.
  `systemd-remount-fs.service.d/10-utah-composefs-skip.conf` adds
  `ConditionPathIsReadWrite=/`, which composefs's `ST_RDONLY` flag fails, so
  systemd skips the unit. The writable live ISO root still runs the remount.
  Limitation: any read-only `/` (non-composefs `ro` kargs, fsck fallback,
  incomplete ostree deployment) skips the unit too. Removing the drop-in
  restores it; `tests/test_boot_noise.py` keeps the drop-in in sync with the
  contract. Not yet boot-verified: on a composefs VM, confirm
  `systemctl show -p ActiveState,ConditionResult systemd-remount-fs` reports
  `inactive`/`no` and `systemctl is-system-running` reports `running`.
- `nvidia-cdi-refresh.{service,path}` failed (`start-limit-hit`) on the NVIDIA flavors with no NVIDIA GPU (E2E run 45918946265):
  `system_files/nvidia/.../nvidia-cdi-refresh.service.d/10-utah-require-gpu.conf` skips, not fails, the unit unless a PCI device
  `nvidia.ko` binds is present; its header says why (not `/dev/nvidiactl`: the unit creates it). Not yet boot-verified on an image.

When something new appears in `journalctl -b -p err` on a fresh VM, treat it
the same way rather than filtering it out of the report.

## Tolerating a non-zero exit in a unit file

Tolerate an expected non-zero exit per command with the `ExecStart=-` prefix
rather than with `SuccessExitStatus=`. `SuccessExitStatus=1` is unit-wide, so
it also masks a genuine exit 1 from a *later* command in the same unit — for
example the `touch` in `flatpak-nuke-fedora.service` that stamps
`/var/lib/flatpak/.fedora-initialized`, whose real failure would be reported as
success.

Two rules follow:

- A unit that must ignore something possibly being absent (a remote, a file)
  takes `ExecStart=-` on that one command. Nothing else in the unit is affected.
- Create the parent directory in an `ExecStartPre=` when the stamp target's
  directory is absent on a freshly installed image — `/var/lib/flatpak` is, so
  `flatpak-nuke-fedora.service` runs `mkdir -p` before `touch`.

Do not reach for `flatpak remote-delete --force` to make a re-run succeed: it
only changes the "remote has installed refs" guard, so on a non-interactive
rebase it deletes the `fedora` remote *along with* the apps installed from it,
leaving those refs with no origin to update from. The `-` prefix alone already
covers the missing-remote case.

This rule is enforced, not just documented:
`tests/test_systemd_exit_tolerance.py` scans every unit shipped under
`system_files/` and `iso/raw/` and fails if one carries a
`SuccessExitStatus=`, an unprefixed `remote-delete`, or a `--force` on one. It
runs inside `just test`, which `just check` invokes, so the `--force` variant
of a `remote-delete` fails the build instead of waiting to be caught in review.
The scan covers unit files only: a shell script may still use `--force` on a
throwaway remote it created itself.

## GNOME extensions are pinned submodules

Utah deliberately differs from Bluefin Classic's RPM path: selected GNOME Shell
extensions are pinned Git submodules and built into the image. `.gitmodules`
has 14 trees under `system_files/shared/usr/share/gnome-shell/extensions/`;
gitlinks pin exact commits. Weekly automation proposes valid tracked-branch
heads; missing or invalid metadata keeps that source pinned and does not block
other candidates. Only matching Utah submodules represent extensions; do not
add RPM recipes for an extension already covered here. A repository-scoped
App token is minted on trusted `main` only, after the preparer validates each
pin; that App opens or updates the proposal, so the normal `pull_request`
contract and image-build CI run on its exact head instead of a contract-only
dispatch. Hive review, required checks and the normal merge policy still
govern landing, and no automated merge is enabled. Source metadata alone does
not prove GNOME 51 runtime compatibility. Edit `.gitmodules` for source URL or branch changes; automation advances existing pins.
Search Light was dropped: GNOME 51 removed `set_shader_source`, which its shader code calls, so it failed ISO tests. Only Dakota's extension set is enabled by default, and the installed set is Dakota's plus two recorded extras ([Dakota desktop defaults](desktop-contract/references/dakota-desktop-defaults.md)).

`scripts/verify-gnome-extensions.py` checks GNOME 51 support and provenance:

- **Source mode** — `--source` checks the submodule metadata and indexed
  gitlinks in the working tree; this is what `just check` runs.
- **Installed mode** — checks `/usr/share/gnome-shell/extensions` under an image
  root. The Containerfile runs
  `/usr/local/libexec/utah-verify-gnome-extensions --record-provenance` after
  `utah-build-gnome-extensions`. Files must be world-readable and not
  group/world-writable: release zips kept `0600` metadata, so gnome-shell hit
  "Permission denied". The build normalizes with `chmod -R u+rwX,go+rX,go-w`.
- **Provenance** — `--print-provenance` (host, build recipes) resolves UUIDs to
  `.gitmodules` entries and indexed gitlinks; `--source` runs the same check.
  `--record-provenance` (image) writes `/usr/share/utah/provenance.json`.
  See [Image provenance](containerfile.md#image-provenance).

GSConnect's meson install skips `update_desktop_database`: Hummingbird and Utah lack `desktop-file-utils`.
Extension schemas are global and common's overrides must resolve: see [extension schemas](desktop-contract/references/extension-schemas.md).

Declaring GNOME 51 in `metadata.json` is necessary, not sufficient: the
GSConnect and Dash to Dock failures below passed the metadata check, built
cleanly, and only showed up in a booted session's journal
(`journalctl _UID=1000 | grep -i extension`). Blur my Shell's pin update is
separate and still needs boot testing.

- **Blur my Shell** is pinned to upstream `master` v77 (`b973ec8f`), beyond v76;
  it fixes popup first-open handling, modal blur, and excess allocation while
  painting. Metadata declares GNOME 51, but boot testing is still required.
- **GSConnect** tracks v74. v73 removed final
  `GjsPrivate.DBusImplementation` subclassing that had stopped its daemon at
  login; the build scans all sources for regressions. Upstream declares GNOME 51.
- **Dash to Dock** tracks v110 on `master` (no EGO branch past v106); v106's
  removed `pointerWatcher.js` import was replaced by `Meta.CursorTracker`.

`tests/test_gnome_extensions.py` checks the GSConnect and Dash to Dock pinned
sources. On a booted VM, copy the changed tree under `bootc usr-overlay`,
restart `gdm`, then verify
`gnome-extensions info <uuid>` reports `State: ACTIVE`; inspect the session
journal for load errors. At first login, poll for `ACTIVE` within the retry
budget; see [extension startup states](ci-workflows/references/iso-e2e.md#extension-startup-states).
For a persistent failure, query `org.gnome.Shell.Extensions.GetExtensionErrors`
with `gdbus call --session --dest org.gnome.Shell.Extensions --object-path
/org/gnome/Shell/Extensions --method` and the UUID (#969); the LUKS test
prints this diagnostic because the journal can miss it. SSH probes must
set `XDG_RUNTIME_DIR=/run/user/<uid>`
and `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus`, because SSH does
not inherit the graphical session's D-Bus environment. Extension dconf
defaults in `08-dakota-extension-defaults` use short schema paths, never the
UUID folder name, and GNOME applies a dconf key only when a shipped schema
declares that path. The guard in
[`references/extension-dconf-defaults.md`](references/extension-dconf-defaults.md)
(`tests/test_dakota_extension_defaults.py`) asserts every section header matches
a `path=` the extensions ship; it skips when the submodules are not checked out.

## The OS logo is an os-release key

GNOME Initial Setup's welcome page shows the icon named by os-release
`LOGO`. Distributor builds of Settings > About use the compiled PNG paths
described below. Hummingbird's os-release has no `LOGO`, so Utah showed the
generic GNOME foot. `configure-branding.sh` sets `LOGO=img-logo-icon` as
Dakota does, and the `artwork` stage installs Dakota's four
`/usr/share/pixmaps/img-logo-icon*.svg` wordmarks (#1266); the contract asserts
the key and the files. To check without a build: `bootc usr-overlay`, append the key to
`/usr/lib/os-release`, `systemctl restart gdm`, and look at Initial Setup.

## The GDM greeter logo is Bluefin, not Fedora (#378)

Without an `org.gnome.login-screen.logo` override, GDM shows the schema
default — `/usr/share/pixmaps/fedora-gdm-logo.png`, shipped by
`fedora-logos`. The greeter on every installed Utah therefore opened with
the Fedora wordmark.

A first attempt at the fix was a pixmap overlay: `common` already ships a
Bluefin-branded `system_files/bluefin/usr/share/pixmaps/fedora-gdm-logo.png`,
and Utah copies `common`'s full `system_files/bluefin/` tree into the
image at `Containerfile:118` (`cp -a /tmp/utah-bluefin/. /`). That overlay
would have replaced the Fedora wordmark without any dconf change. It is
not effective in practice, however: `utah-install-packages` runs
afterwards at `Containerfile:148-150`, and `baselines/utah/rpms.tsv` shows
`fedora-logos 42.0.1-6.hum1` in the image — the package reinstalls its
own `/usr/share/pixmaps/fedora-*.png` (GDM logo, plymouth logo,
about-dialog logo, system-logo-white), clobbering every overlaid
`pixmaps/fedora-*` file. The root-cause ticket is #398; this fix uses a
second mechanism, not the pixmap overlay.

GDM uses its own dconf profile (`/etc/dconf/profile/gdm`, provided by the
gdm RPM). Utah ships a single keyfile,
`system_files/shared/etc/dconf/db/gdm.d/01-bluefin-gdm-logo`, that sets
`logo` to `/usr/share/pixmaps/bluefin-gdm-logo.png`, a 150x61 rendering of
artwork's Bluefin wordmark. No PNG is committed: branding rasterizes the pinned
SVG after the transaction (see the [About artwork
reference](desktop-contract/references/about-artwork.md#gdm-greeter-logo)). It
has a Utah-owned name, so no logos RPM owns or erases it.

**Do not point `logo` at `bluefin-logos/bluefin.png`.** gnome-shell draws the
greeter logo at its natural size; that file is 372x493 and fills the login
screen. Bluefin-LTS uses Common’s 150x61 `fedora-gdm-logo.png`. A unit test
caps the render box (150x64) at 256x128.

`scripts/configure-branding.sh` runs `dconf update` after stamping the
contract files, so the greeter database is compiled at build time and a
malformed keyfile fails the build rather than the post-install E2E that
originally caught the regression. The compile is guarded on `/usr/bin/dconf`
so it is a no-op on a host without the gnome-desktop stack (CI without
`dnf install` of it).

`dconf update` compiles keyfiles but treats `logo` as an opaque string, so a
dangling path compiles cleanly; the image is guarded by the `[branding].files`
entry for `/usr/share/pixmaps/bluefin-gdm-logo.png` in
`contracts/bluefin-desktop.toml` via `utah-verify-desktop-contract`.

`[configuration].files` asserts the keyfile's path on disk;
`[configuration].file_contains` pins both the schema header and the
asset path so a stray edit that points `logo` somewhere else fails the
build.

## About artwork, the panel icon (#318), and the boot splash (#461)

[About artwork](desktop-contract/references/about-artwork.md): PNG paths, restoration after RPMs, panel icon.
[Boot splash](desktop-contract/references/boot-splash.md): graphical, branded Plymouth prompt and its gates.

## Services and login defaults

Hummingbird defaults to a server preset and disables unlisted services, so
the desktop policy is applied explicitly. `scripts/configure-services.sh`
mirrors bluefin-lts's `40-services.sh`: it applies the desktop presets,
enables GDM, firmware updates, Tailscale, uupd, user setup and resolved, keeps kanata opt-in,
configures authselect, and removes the extension build toolchain before
cleanup. Lid/sleep stay at logind defaults; Dakota-copied sysctl, WirePlumber
and polkit defaults: [Dakota system defaults](desktop-contract/references/dakota-system-defaults.md).

Hummingbird's base does not include `systemd-resolved` by default; it is listed
under `[services]` in `packages/utah.toml` and configured in
`scripts/configure-services.sh`, which also disables `PrivateTmp` on
`systemd-resolved.service` for bootc early-boot DNS resolution.

GTK3 apps follow the light/dark style through Bluefin's `adw-gtk3` default and
theme-sync user service ([GTK3 dark style](desktop-contract/references/gtk3-dark-style.md), #1342).

### Discovery and hybrid-GPU services (#387)

Enable-by-default turns these on (#1233); the contract asserts them. Bluefin's
and GNOME OS's `enable avahi-daemon.*` covers both the service and socket for
mDNS discovery. `switcheroo-control.service`
supports launching applications on a discrete GPU. `switcheroo-control` is
already in the copied Bluefin package contract; Avahi's client libraries
are not the daemon, so `[services]` in `packages/utah.toml` explicitly
requests `avahi` (#104). Require the full pinned-repository transaction to
resolve before building. The desktop contract checks all three units with
`systemctl is-enabled` in the composed image; discovery and discrete-GPU
launching still need runtime verification on the relevant network/hardware.

### The serial getty is masked (#103)

Two Hummingbird defaults compose into a desktop bug. The base declares the
serial console as a kernel argument in `/usr/lib/bootc/kargs.d/00-base.toml`
(`console=ttyS0,115200n8`), and systemd-getty-generator instantiates
`serial-getty@ttyS0.service` for every serial `console=` on the cmdline. On
hardware with no serial port the agetty dies on EIO and respawns roughly every
ten seconds for the whole session — 197 journal entries in one boot on the
ThinkPad X230 that filed it, and a pointless wakeup each time on battery.
Bluefin carries neither half, which is why it is silent.

The karg cannot be withdrawn from this repository. bootc's `kargs.d` is
additive only, and removing an argument the base image declared there is
documented undefined behavior — so Utah pins the outcome instead of the cause
and masks the unit from both directions the repo already uses:

- `scripts/configure-services.sh` runs `systemctl mask serial-getty@ttyS0.service`
  and writes the `/usr/lib/systemd/system/serial-getty@ttyS0.service` → `/dev/null`
  symlink, the same `/etc` + `/usr/lib` pair the update timer uses so a
  cross-vendor 3-way merge cannot resurrect it.
- `85-utah-desktop.preset` carries `disable serial-getty@ttyS0.service`.
  Presets are read in lexicographic order and the first match wins, so 85-*
  outranks the base's `90-systemd.preset`.
- `[services].masked` in `contracts/bluefin-desktop.toml` lists the unit, so
  the in-image verifier fails the build if the mask is dropped.

The mask names the instance, not `serial-getty@.service`: `ttyS0` is the port
the base names, and a genuinely attached serial device on another port still
gets its login. A mask is also the only lever that works here — the generator's
`getty.target.wants` symlink is created in `/run` at boot, so it cannot be
deleted at build time, and a preset entry alone would not stop it.

### The newly added network daemons are held disabled (#869)

The parity rollout (#868) added network daemons that must stay off. Under
enable-by-default (#1233) each needs a `disable` line in
`98-utah-enable-default.preset`, and the `disabled` list in
`contracts/bluefin-desktop.toml` (checked by `verify-desktop-contract.py`)
fails the build if `dnsmasq.service`, `rpcbind.service`/`.socket`,
`autofs.service`, `openvpn-{client,server}@.service`, `saned.socket`,
`ipp-usb.service`, `httpd.service`, `httpd.socket`, `httpd@.service` or
`htcacheclean.service` is enabled; masked, static or absent units count as
off (Apache httpd, #948: WebDAV runs its own per-session httpd, so port 80
stays closed). A newly installed daemon that must stay off needs both: the
preset line and the contract entry.

### The fwupd-refresh unit pins a static user (#385)

Hummingbird builds fwupd with `-Dsystemd_unit_user=""`, which expands the `@user@` template in `data/motd/fwupd-refresh.service.in` to `DynamicUser=yes`. Combined with the unit's `CacheDirectory=fwupdmgr`, every boot triggers systemd's pre-existing-public → `/var/cache/private/fwupdmgr` migration; in this bootc image the rename returns `EACCES` (a policy denial on `/var/cache`, not a plain-ownership problem), the unit exits 1, and firmware metadata never refreshes.

The fix pins the unit to a static user so the migration code never runs.
Both halves must land together — the drop-in alone leaves the service with no
user, and the sysusers fragment alone leaves the unit running as a dynamic
user and still failing:

- `system_files/shared/usr/lib/systemd/system/fwupd-refresh.service.d/10-utah-fwupd-refresh-user.conf`
  sets `User=fwupd-refresh` / `Group=fwupd-refresh` / `DynamicUser=no`,
  plus the hardening directives that `DynamicUser=yes` would have implied
  (`NoNewPrivileges=yes`, `PrivateTmp=yes`, `RemoveIPC=yes`,
  `RestrictSUIDSGID=yes`, `ProtectSystem=strict`). `DynamicUser=no` is the
  load-bearing directive: systemd's `exec_directory_is_private()`
  (`src/core/execute.c`) gates the pre-existing-public → `/var/cache/private`
  migration on `context->dynamic_user` alone, not on whether `User=` is set,
  so without it the migration still fires and the unit still fails the same
  way. `User=` + `DynamicUser=yes` is a documented legal combination
  (`systemd.exec(5)`), but it is not the combination we want here. The user
  name `fwupd-refresh` is load-bearing: upstream
  `policy/org.freedesktop.fwupd.rules` grants `refresh-remote` /
  `get-remotes` to `subject.user == "fwupd-refresh"` unconditionally, so
  renaming the user would break refresh at the polkit layer.
- `system_files/shared/usr/lib/sysusers.d/utah-fwupd-refresh.conf` allocates
  the user with auto-allocated UID/GID. systemd-sysusers runs from
  `systemd-sysusers.service` before `local-fs.target`, so by the time
  `fwupd-refresh.timer` fires the user exists. `sysusers.d(5)` defaults
  `HOME` to `/` when the HOME field is omitted.

The daemon (`fwupd.service`) is unaffected: it runs as root with no
`DynamicUser=` and uses `CacheDirectory=fwupd`, so its cache lives under
`/var/cache/fwupd` directly with no dynamic-user migration path. Firmware
flashing still goes through the daemon, which keeps its existing root
lifecycle. The pairing is asserted by `FwupdRefreshDropInTests` in `tests/test_desktop_contract_service_edits.py`.

## Verification

The source-only contract check runs in `just check`; the [verifier reference](desktop-contract/references/verifiers.md) describes the image-build and installed-image checks.
