## oo7 is the Secret Service (#1227)

Dakota uses GNOME OS's oo7 in place of gnome-keyring. GNOME OS builds it in
gnome-build-meta `core-deps/oo7-daemon.bst`, `oo7-pam.bst` and
`oo7-portal.bst`, and Dakota adds `bluefin/oo7-passwd-pam.bst`. Utah
installs the factory's `oo7-daemon`, `pam_oo7`, `oo7-portal` and `oo7-cli`
(utah-packages `packages/oo7`, a Rawhide import).

- **Packages.** `pam_oo7` and `oo7-daemon` obsolete `gnome-keyring-pam` and
  `gnome-keyring` below 51. `packages/base.toml` `[excluded]` removes both
  anyway. The factory's gdm requires `pam_oo7`, as Rawhide's does
  (utah-packages#1156). A gdm that still requires `gnome-keyring-pam` can't
  be installed next to oo7.
- **Login.** gdm 51's `gdm-password` and `gdm-autologin` stacks already call
  `-auth`, `-password` and `-session optional pam_oo7.so`, so Utah edits no
  gdm PAM file. The contract checks `gdm-password`.
- **Password changes.** shadow-utils' `/etc/pam.d/passwd` calls
  `-password optional pam_gnome_keyring.so use_authtok` after its
  `system-auth` substack. `configure-services.sh` points that line at
  `pam_oo7.so`, so `passwd` and Settings re-encrypt the login keyring, which
  is what Dakota's override does. The edit is guarded: already switched is a
  no-op, and any other shape fails the build.
- **Session.** GNOME OS links `oo7-daemon.service` statically into
  `/usr/lib/systemd/user/gnome-session.target.wants` (`core-deps/oo7-daemon.bst`).
  Enabling it globally into `default.target` alone broke logout/login when
  linger (or another session) kept `user@<uid>.service` alive (#2580):
  `default.target` is reached once per user-manager lifetime, while
  `oo7-daemon` exits 0 on D-Bus connection loss and its upstream unit sets
  `Restart=on-failure`, so nothing started it for the next graphical session
  and libsecret consumers failed with `The name is not activatable`. Utah
  wires both in `scripts/configure-services.sh` (requiring
  `/usr/lib/systemd/user/oo7-daemon.service` so the build fails if the unit is
  missing):
  - Static `/usr/lib/systemd/user/gnome-session.target.wants/oo7-daemon.service`
    `-> ../oo7-daemon.service`, matching GNOME OS so every graphical login
    starts `oo7-daemon` fresh (and pairs with `pam_oo7`'s login helper).
    Asserted by `[services.user_wants]` in `contracts/bluefin-desktop.toml`.
  - Global `default.target` enablement (`85-utah-desktop.preset`,
    `systemctl --global enable oo7-daemon.service`, and
    `[services].user_enabled`) so non-graphical logins (SSH, VT, lingering user
    manager before a graphical login) also start the daemon and `systemctl
    --global is-enabled` / E2E `user_enabled` checks keep passing.
  - Utah does not add a `Restart=always` drop-in: upstream `oo7-daemon`
    intentionally exits 0 on `IncorrectSecret` from `ImportCredential`, which
    `Restart=always` would turn into a `start-limit-hit` loop, and restarting
    at logout time races ahead of the next login's PAM unlock.
- **Portal.** gnome-session 51's `gnome-portals.conf` already prefers
  `org.freedesktop.impl.portal.Secret=oo7-portal`, which the contract checks.
