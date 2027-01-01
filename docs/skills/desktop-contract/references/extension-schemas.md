# Extension schemas are global; overrides from common must resolve

Common sets extension defaults in
`zz0-bluefin-modifications.gschema.override`; until projectbluefin/common#1830
removed it, that included
`[org.gnome.shell.extensions.dash-to-dock] disable-overview-on-startup=true`.
The build used to compile each extension's schemas inside its own
`<uuid>/schemas/`, so the Containerfile's global `glib-compile-schemas` never
saw them and dropped the dash-to-dock section and two blur-my-shell sections
(`.dash-to-dock`, `.popup`). glib 2.90 prints nothing and exits 0 when an
override names a missing schema, so the build stayed green while the
defaults were lost. `Extension.getSettings()` also prefers an
extension's own `schemas/` over the system directory when it exists, so a
global copy beside the local one would still be masked. Fedora's extension
RPMs install the schema globally and ship no local directory. Bluefin builds
dash-to-dock from source and has the same gap (its image has no global
dash-to-dock schema); its blur-my-shell comes from an RPM.

The rule: every extension schema is installed in `/usr/share/glib-2.0/schemas`
and no extension keeps a `schemas/` directory; every override section must
name a schema installed there.

## Enforcement

- `scripts/build-gnome-extensions.sh` ends by validating each
  `<uuid>/schemas/` with `glib-compile-schemas --strict --dry-run`, installing
  each `*.gschema.xml` into the system directory (it never overwrites an
  existing file), and removing the local directory with its compiled cache.
  The per-extension compiles are gone. GSConnect's meson install already uses
  the system directory.
- Installed-mode `scripts/verify-gnome-extensions.py` fails if any
  `<uuid>/schemas` remains.
- `[gsettings]` in `contracts/bluefin-desktop.toml`, checked by
  `scripts/verify-desktop-contract.py` after the global compile (and by
  `just check-desktop-contract`), fails the build when an override section
  (`[schema]` or `[schema:DESKTOP]`) in `*.gschema.override` names no schema a
  `*.gschema.xml` there declares. It also fails when two files declare one
  schema id: glib ignores the second file and still exits 0.
- `[gsettings.unresolved_overrides]` is the commented allowlist, one reason
  per schema. An entry that becomes installed, or that no override names any
  more, fails too, so the list cannot go stale:
  - `org.gnome.software`: the base manifest excludes GNOME Software
    (`packages/base.toml` `[excluded]`), Dakota does not ship it, and Utah
    ships Bazaar.
  - `com.github.stunkymonkey.nautilus-open-any-terminal`: neither
    `packages/base.toml` nor Dakota ships the package, so there is
    no parity gap and no `[unavailable]` entry to track.
- `[gsettings].dconf_files` checks that every `[section]` in the listed
  dconf keyfiles matches a schema `path=` installed there, with its own
  `[gsettings.unresolved_dconf_sections]` allowlist
  ([extension dconf defaults](extension-dconf-defaults.md)).
- `[gsettings.values]` asserts what `gsettings get SCHEMA KEY` prints in the
  composed image: `org.gnome.desktop.interface gtk-theme` is the adw-gtk3 variant, and
  `org.gnome.shell enabled-extensions` is exactly Dakota's default set.

Tests: `GSettingsTests` in `tests/test_desktop_contract_verify.py` (fixtures in
`tests/fixtures/gsettings/`) and `ExtensionSchemaTests` in
`tests/test_gnome_extensions.py`.

## Startup overview: stock GNOME since common#1830

Common's override once set dash-to-dock `disable-overview-on-startup=true`,
and Utah and Dakota carried `patches/dash-to-dock` so the dock closed the
overview when it was enabled after `startup-complete`
(micheleg/dash-to-dock#2582). Maintainers chose stock GNOME behaviour:
projectbluefin/common#1830 removed the override, projectbluefin/dakota#1993
reverted the patch, and Utah dropped the `[gsettings.values]` assertion (#1970),
the patch and the image-installer E2E's startup-overview check (#1972). GNOME
now opens the Activities overview at login; the E2E harness leaves it with
Escape (`close_overview`) before its desktop screenshots.

Shell's first-login welcome dialog ("Take Tour") is not reliably dismissed by
the Escape meant for the overview, and it covered the fastfetch terminal (run
46065121091, when the overview was still kept closed). Neither Return nor Escape from the
harness dismissed it (run 46094671535: 24 presses per leg), so at every desktop
login, and when fastfetch's frame shows it, the harness reads Skip's position
with tesseract (`word_center`) and clicks it, as a user would.

## Checking an image or a machine

```bash
gsettings list-schemas | grep -x org.gnome.shell.extensions.dash-to-dock
ls -d /usr/share/gnome-shell/extensions/*/schemas  # nothing
```

A user's own dconf value still wins over the override; `gsettings reset` the
key to see the image default.
