# Desktop contract verifiers

The same verifier runs in the Containerfile and on demand, so a local image
or a CI artifact can be checked after the fact (recipe comment, `Justfile`,
`check-desktop-contract`):

- **In the image build** — the desktop RUN step ends with
  `utah-verify-desktop-contract /usr/share/utah/bluefin-desktop.toml`, after
  branding and services are configured; a contract failure fails the build.
  The extension verifier runs earlier in the same step.
  It also loads each `[media].decoders` element with `gst-inspect-1.0` and
  checks `ffmpeg -hide_banner -decoders` lists each `[media].ffmpeg_decoders`
  name; a missing element or decoder, or a missing `gst-inspect-1.0` or
  `ffmpeg`, fails the build. `[gsettings]`
  checks that every schema override section resolves, checks that every
  `[section]` in `[gsettings].dconf_files` resolves to an installed schema
  `path=` (modulo `[gsettings.unresolved_dconf_sections]`;
  [extension dconf defaults](extension-dconf-defaults.md)), and reads the
  `[gsettings.values]` with `gsettings get` ([extension schemas](extension-schemas.md)).
  `[selinux]` lists the policy modules `semodule -l` must report; the build
  loads them just before the verifier, and a missing module or a missing or
  failing `semodule` fails the build ([SELinux modules](selinux-modules.md)).
- **On demand** — `just check-desktop-contract <ref>` (default
  `localhost/utah:testing`) podman-runs both verifiers inside an
  already-composed image: both verifiers and the desktop contract are
  bind-mounted read-only from the working tree under `/tmp`. The extension
  verifier uses installed mode to check the image's bundled extensions.
  Build-time helpers under `/usr/local/libexec` are unavailable after
  `clean-stage.sh` removes `/var/usrlocal` (the target of `/usr/local`), so
  on-demand checks must not depend on those helpers surviving cleanup.
- **Off-image** — `verify-desktop-contract.py --check` validates the contract
  TOML itself in source-only CI and is part of `just check`; it asserts
  nothing about any image.
- **Preflight (`just check-repos`)** — `verify-desktop-contract.py
  --compare-flatpaks BREWFILE contracts/bluefin-desktop.toml` runs the same
  strict ordered equality against Common's
  `/system_files/bluefin/usr/share/ublue-os/homebrew/system-flatpaks.Brewfile`
  (copied out of the pinned `COMMON_IMAGE_REF` with `podman create` +
  `podman cp`) after applying Utah's `configure-services.sh` appends
  (`UTAH_FLATPAK_APPENDS`, empty since BudsLink was dropped in #1950). A Common digest bump whose app list differs
  from `[flatpak].apps` fails here with the exact `missing:` / `extra:` diff
  before any flavor build starts (#1921).

## Verification

```bash
python3 scripts/verify-desktop-contract.py --check contracts/bluefin-desktop.toml
python3 scripts/verify-desktop-contract.py --compare-flatpaks <common-brewfile> contracts/bluefin-desktop.toml
python3 scripts/verify-gnome-extensions.py --source
just check-desktop-contract localhost/utah:testing  # requires a locally built image
```
