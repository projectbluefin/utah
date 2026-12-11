# Image details in fastfetch

Common's `/usr/bin/ublue-image-info.sh` guards its legacy rpm-ostree lock
glyph with a command availability check. Hummingbird does not ship rpm-ostree,
so no glyph is shown; the probe does not describe bootc signature verification.
Utah leaves the script unchanged.

Common's script asks `/usr/libexec/ublue-booted-image` for the tag, and that
reader falls back to the boot-time snapshot (`/run/ublue-os/booted-image`) when
unprivileged `bootc status` fails. The build patches nothing there; it fails if
image-info stops calling the reader or the reader loses the snapshot fallback.
`tests/test_image_info_patch.py` exercises these paths without a composed image.
Never suppress fastfetch stderr to clean up a
screenshot. Historical verification screenshots remain evidence of their
run; the next successful E2E capture refreshes the README hero.
