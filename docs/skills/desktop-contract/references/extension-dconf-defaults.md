# Extension dconf defaults must match shipped schema paths

`/etc/dconf/db/distro.d/08-dakota-extension-defaults` (installed at build time
by the factory's `dakota-config-custom-command-menu-dconf` subpackage, #1297)
and `system_files/shared/etc/dconf/db/distro.d/04-bluefin-custom-command-menu`
set defaults for shell extensions. The build installs their GSettings
schemas in `/usr/share/glib-2.0/schemas` ([extension schemas](extension-schemas.md)),
and GSettings resolves a key by the
schema's declared `path`, not by the extension's UUID folder name. A dconf
section header therefore only takes effect when it equals the `path=` of a
schema the extension actually ships.

The headers here use the short schema path, never the UUID folder:

- `org/gnome/shell/extensions/custom-command-list` (folder `custom-command-list@storageb.github.com`)
- `org/gnome/shell/extensions/tilingshell` (folder `tmp/tilingshell@ferrarodomenico.com`)
- `org/gnome/shell/extensions/syncthing-toggle` (schema inside `tmp/bluefin-bling`)
- `org/gnome/shell/extensions/blur-my-shell/popup` (a sub-path in `blur-my-shell@aunetx`)

A header that names a path no schema declares is silently ignored: the key
falls back to the extension's own compiled default, so the value written here
does nothing. That was the original complaint in issue #754 — the keys looked
like they were written to orphan `@domain` paths. They were not: GSettings
reads the schema `path`, and every shipped schema declares the short path the
file already uses, so the file is correct.

Every keyfile checked in under `system_files/shared/etc/dconf/db/distro.d/` must
also be listed in `[gsettings].dconf_files`, or the in-image check would skip
it; a unit test enforces this.

Two guards enforce this invariant and fail closed if a keyfile is missing,
unreadable, or empty (never relying on `configparser.read`, which silently
ignores a missing file — #2261):

- **In-image verification** (`[gsettings].dconf_files` in
  `contracts/bluefin-desktop.toml`, checked by
  `scripts/verify-desktop-contract.py`): parses every listed dconf keyfile in
  the composed image (including the RPM-installed
  `/etc/dconf/db/distro.d/08-dakota-extension-defaults` and
  `/etc/dconf/db/distro.d/04-bluefin-custom-command-menu`), collects every
  `<schema path="...">` from `/usr/share/glib-2.0/schemas/*.gschema.xml`, and
  fails if any section header matches no installed schema path. Known
  temporary exceptions live in `[gsettings.unresolved_dconf_sections]`, which
  also fails when an entry becomes installed or disappears from the checked
  files so the allowlist cannot go stale.
- **Host-side unit test** (`tests/test_dakota_extension_defaults.py`): verifies
  that `08-dakota-extension-defaults` is not duplicated in `system_files/`,
  stays supplied by `dakota-config-custom-command-menu-dconf`, and remains
  wired into `[gsettings].dconf_files`. When extension submodules are checked
  out (`just check` runs `git submodule update --init --recursive`), it also
  checks each section that starts with `org/gnome/shell/extensions/` in every
  checked-in keyfile under `system_files/shared/etc/dconf/db/distro.d/` against
  the submodules' `.gschema.xml` `path=` attributes (both sides normalized by
  stripping surrounding slashes, because a schema path is
  `/org/gnome/shell/extensions/tilingshell/` while the section header is
  `org/gnome/shell/extensions/tilingshell`). Sections outside that prefix, such
  as `org/gnome/desktop/interface`, are skipped by this test; the in-image
  verification above is what checks them.

Keep the invariant true when touching either side: if an extension's schema
`path=` moves, or a new extension default is added, the matching section header
must move with it or the build fails here instead of shipping a setting that
never applies.

## Blur my Shell release 81 renumbers its style enums

Blur my Shell moved from release 78 (`8b30a8f5`) to release 81 (`0c655b35`)
in #2256. Release 81 changes several visual defaults and renumbers the
component-style enums:

- `style-popup`: old `0 transparent, 1 light, 2 dark, 3 automatic`; new
  `0 light, 1 dark, 2 automatic`
- `style-components`: old `0 not styled, 1 light, 2 dark, 3 transparent,
  4 automatic`; new `0 light, 1 dark, 2 transparent, 3 automatic`
- `style-dialogs`: old `0 not styled, 1 transparent, 2 light, 3 dark,
  4 automatic`; new `0 light, 1 dark, 2 automatic`
- `style-dash-to-dock`: old `0 transparent, 1 light, 2 dark, 3 automatic`;
  new `0 light, 1 dark, 2 automatic`

Upstream's settings updater migrates values users set themselves. No system
default sets these keys: common's override and Dakota's
`08-dakota-extension-defaults` set only `blur=true` for the popup (common also
sets it for dash-to-dock), so no system default changes meaning and the image
does not break. Users see the new upstream look. The build script's
`pack`/`make` branch in `scripts/build-gnome-extensions.sh` already handles
release 81's Makefile.
