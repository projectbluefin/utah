# Extension schemas are global; overrides from common must resolve

Common sets extension defaults in
`zz0-bluefin-modifications.gschema.override`, among them
`[org.gnome.shell.extensions.dash-to-dock] disable-overview-on-startup=true`.
The build used to compile each extension's schemas inside its own
`<uuid>/schemas/`, so the Containerfile's global `glib-compile-schemas` never
saw them and dropped the dash-to-dock section and two blur-my-shell sections
(`.dash-to-dock`, `.popup`). glib 2.90 prints nothing and exits 0 when an
override names a missing schema, so the build stayed green and GNOME opened
the Activities overview at login. `Extension.getSettings()` also prefers an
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
- `[gsettings.values]` asserts what `gsettings get SCHEMA KEY` prints in the
  composed image: dash-to-dock's `disable-overview-on-startup` is `true`, and
  `org.gnome.shell enabled-extensions` is exactly Dakota's default set.

Tests: `GSettingsTests` in `tests/test_desktop_contract_verify.py` (fixtures in
`tests/fixtures/gsettings/`) and `ExtensionSchemaTests` in
`tests/test_gnome_extensions.py`.

## The key alone does not keep the overview closed

With the key `true`, the live session and installed logins still opened in the
overview. Since GNOME 50 (upstream 6103618b6, GNOME issue 8917),
`LayoutManager._doStartupAnimation()` reveals the session as soon as the
background loads. That is before `extensionSystem.js` has enabled any
extension, so dash-to-dock's `Main.sessionMode.hasOverview` override comes too
late. Before, a `PRIORITY_LOW` idle let extensions enable first.

Do not fix it in the dock. Utah briefly carried a dash-to-dock patch (#1654)
that closed the overview once the dock was enabled. That made every login flash
the overview open and shut for about a second (3 of 3 VM logins). The fix is in
GNOME Shell: projectbluefin/utah-packages carries
`gnome-shell-startup-wait-for-extensions.patch` (utah-packages#1414). It waits
up to 3 s for the startup extensions before showing the stage, and dash-to-dock
then applies the key on the normal `_startingUp` path. With the patched files
overlaid on a `:testing` VM, 0 of 4 logins opened the overview, and all 11
default extensions were active. Dakota carries the same dock patch and has the
same problem.

The image-installer E2E reads `OverviewActive` at the live login and at each
installed login (`check_no_startup_overview`: 20 s, with a 5 s D-Bus timeout
per query). It fails only on an image whose `libshell-*.so` contains the
patch's `_waitForExtensions`. The Shell's JavaScript is stored uncompressed, so
`grep` finds it. On other images it only records the result. An open overview
or an unreadable state saves `evidence/overview-<phase>.txt`: the key,
`gnome-extensions info`, the marker count, and the session journal. An
unreadable state also prints the session journal tail to the job log. A pull
request builds its medium from the `:testing` digest pinned in
`iso/raw/Containerfile`, which can predate the fix.

With the overview closed, Shell's first-login welcome dialog ("Take Tour") is
no longer dismissed by the Escape meant for the overview, and it covered the
fastfetch terminal (run 46065121091). Neither Return nor Escape from the
harness dismissed it (run 46094671535: 24 presses per leg), so at every desktop
login, and when fastfetch's frame shows it, the harness reads Skip's position
with tesseract (`word_center`) and clicks it, as a user would.

## Checking an image or a machine

```bash
gsettings list-schemas | grep -x org.gnome.shell.extensions.dash-to-dock
gsettings get org.gnome.shell.extensions.dash-to-dock disable-overview-on-startup  # true
ls -d /usr/share/gnome-shell/extensions/*/schemas  # nothing
```

A user's own dconf value still wins over the override; `gsettings reset` the
key to see the image default.
