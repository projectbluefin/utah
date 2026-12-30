## uupd (Dakota parity)

Utah's update stack matches Dakota's `elements/bluefin/uupd.bst`:

- The Containerfile pins the uupd release Dakota uses (`UUPD_VERSION`, with
  the tarball digest) and installs only the binary.
- The factory's `dakota-config-uupd` (#1265) installs Dakota's units as the
  element writes them: `uupd.service` with `--disable-module-distrobox`, the
  daily 04:00 `uupd.timer` and `uupd-manual.service` (static,
  `--hw-check=false`). The package's units replace Common's four-a-day timer,
  which is copied in before the package transaction; Dakota resolves the same
  overlap by staging `bluefin/uupd.bst` after `bluefin/common.bst`.
- `/etc/uupd/config.json` (hardware checks, distrobox off) is Common's
  (common#1857). rpm keeps it and writes the package's older copy as
  `.rpmnew`, which `scripts/configure-services.sh` deletes.
- The polkit rule ships from Common at `/usr/share/polkit-1/rules.d/uupd.rules`
  (common#1857; narrowed to local active sessions and wheel by common#1869,
  #2061). polkit reads an `/etc` file of the same name instead, so
  `scripts/configure-services.sh` removes the package's unrestricted
  `/etc/polkit-1/rules.d/uupd.rules` (common#1730) until dakota#2102 drops it.
- Common's `uupd-resume.timer`, `uupd-on-ac.service`, udev rule and
  `uupd.service.d/10-bluefin.conf` stay, as on Dakota.

`[configuration]` requires these files and pins the timer schedule, the
service flag, the hardware-check config and the narrowed polkit rule, so the
build fails if the wrong copy wins. `test_dakota_uupd_files_come_from_the_factory_and_are_required` in
`tests/test_desktop_contract_services.py` covers the contract entries.
