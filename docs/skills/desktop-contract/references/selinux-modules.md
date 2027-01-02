# SELinux policy modules

Utah's own policy modules live under
`system_files/shared/usr/share/selinux/packages/utah/` as CIL. The desktop RUN
step in the `Containerfile` loads each one with `semodule -n -i`, before
`utah-verify-desktop-contract` runs. `-n` skips the reload, because a build
has no selinuxfs. The contract's `[selinux] modules` list is checked with
`semodule -l`. If the module is missing, or semodule is missing or can't list
modules, the build fails.

`utah-swapfile.cil` is the exception: it sits one directory up,
`scripts/configure-services.sh` loads it, and the contract does not list it
([Dakota system defaults](dakota-system-defaults.md)).

Ship image modules from the build. `utah-relocate-selinux-store` moves the
store from Hummingbird's `/usr/lib/selinux` to `store-root=/etc/selinux` (#551),
so users can also add local modules on a booted system, but only the build's
modules are part of the image. On update, ostree's per-deployment
`semodule -N --refresh` rebuilds from the merged `/etc` store, and
`utah-fix-home-labels --check` proves that this rebuild leaves the
home-directory rules unchanged.

## The module store lives under `/etc/selinux` (#551)

Hummingbird's base relocates the libsemanage store to `/usr/lib/selinux` and
appends `store-root=/usr/lib/selinux` to `/etc/selinux/semanage.conf`, so
the store is image-managed and immutable. On a booted bootc system `/usr` is
read-only, so every tool that writes -- or even locks -- the store fails:
`setsebool -P` exits 255 with no message, `semanage` and `semodule -l` cannot
take the read lock. Users could not persist a boolean, add a file context or
port label, or load a local module, all of which work on Bluefin (#551).

`utah-relocate-selinux-store` (`scripts/relocate-selinux-store.sh`) moves
`targeted/active` and `final` to `/etc/selinux` and rewrites `store-root`,
the layout Fedora atomic and Bluefin use. It runs inside the package
transaction RUN, immediately before `utah-fix-home-labels`, so that script's
`semodule -n -B` rebuilds into the store's final location. The compiled
policy the kernel loads was always at `/etc/selinux/targeted/policy`; only
the module store moves. The script fails the build rather than guess when
`semanage.conf` names a different root or anything other than those two
entries remains under `/usr/lib/selinux`, and is a no-op when the store is
already under `/etc` (`tests/test_selinux_store.py`).

Why updates still deliver policy: ostree rebuilds the policy in every new
deployment after the 3-way `/etc` merge (`semodule -N --refresh` in
`ostree-finalize-staged`, ostree >= 2022.3, ostreedev/ostree#2569). The merge
carries the machine's local modules, booleans, file contexts and port labels
forward and the refresh combines them with the new image's modules. The
trade-off accepted in #551: about 18 MB and some 1,300 files join the `/etc`
merge, and a local module the new policy cannot resolve fails the refresh,
so ostree leaves the machine on its current deployment -- `bootc status`
keeps showing the old image and `journalctl -b -1 -u
ostree-finalize-staged.service` names the failure. Recovery is
`semodule -r <module>` or restoring the pristine store from
`/usr/etc/selinux`; both are documented for users in `README.md`.

These update and recovery semantics apply to the OSTree backend. Composefs
remains opt-in (#1129); neither its policy refresh nor a pristine-store path
is established here. The lifecycle verifier refuses a guest without
`/run/ostree-booted` before performing its OSTree-specific checks. A passing
image build or host fixture does not prove these semantics; the booted update
lifecycle below does.

The update lifecycle checks this on a booted OSTree guest
(`iso/scripts/verify-selinux-store.sh` run by `scripts/upgrade-lifecycle.py`,
see `local-testing.md`, "Update from the previous image"). A
`switch` from a pre-#551 image, whose `/etc/selinux` has no `active/`,
takes the new image's store whole; a machine switched in from Bluefin
carries whatever store files it changed there, which become live again at
its first update -- they are kept, not promised to work.

## Policy upgrades reach the store (#2313)

`selinux-policy-targeted` installs its modules into the default store,
`/var/lib/selinux/targeted`, where nothing reads them. Every rebuild
(the package's own `semodule --refresh`, `utah-fix-home-labels`, and each
`semodule -n -i` below) compiles the policy from the store `semanage.conf`
names (`/usr/lib/selinux` until the relocation, `/etc/selinux` after it), so a
policy upgrade alone leaves the image enforcing the base image's policy while
`rpm -q` reports the new one. After the build upgrades the policy,
`utah-sync-selinux-store` (`scripts/sync-selinux-store.sh`) replaces the
store's priority-100 modules with the packaged ones and rebuilds. It runs just
before `utah-relocate-selinux-store`, which moves the synced store. Without it
the 45.34 upgrade of #2309 changed nothing at boot, and the systemd 263
denials it was meant to fix kept failing the SELinux gate (#2313). When the
base image already has the newest policy, nothing is upgraded and there is no
`/var/lib/selinux` copy to sync; the script then checks the store against the
package's file digests and fails if they differ. Pinned by
`tests/test_sync_selinux_store.py`.

## utah_bootc_probe (#1198)

`bootc status` probes for `mac_admin` by running `chcon` with a label the
policy doesn't define (bootc `lsm.rs`, `selinux_ensure_install`). Outside
`install_t`, the probe is denied. bootc re-executes once, probes again, and
then carries on. When bootc runs from a plain service, the source domain is
`unconfined_service_t` and each boot logs two denials:

```
avc: denied { mac_admin } comm="chcon" capability=33
     scontext=system_u:system_r:unconfined_service_t:s0 tclass=capability2
```

The testsuite's SELinux gate counts these. Common's
`projectbluefin-countme` (`bootc status --json`, as root) was confirmed as the
boot-time source: with CountMe skipped, the review VM logged none (#1198,
#1247). Running bootc as a unit's bare `ExecStart` doesn't change the domain:
#1220's VM still logged both denials.

A unit whose `ExecStart` is a shell (`/bin/sh <script>`) runs in `initrc_t`
instead (`type_transition init_t shell_exec_t:process initrc_t`), and bootc
called from it logs the same two denials in `initrc_t`. bootc-installer
v2026.11.16 writes one such unit into every install:
`/etc/systemd/system/fisherman-boot-receipt.service`
(`ExecStart=/bin/sh /etc/fisherman/boot-receipt.sh`) runs `bootc status` once,
on the first boot. Every flavor of review run 44663789174 failed the gate on it
(#1129).

The module has four rules. One is for #1329:
`(dontaudit systemd_nsresourced_t self (capability (dac_read_search)))`.
systemd-nsresourced logs `{ dac_read_search } comm=systemd-nsresou` at boot,
carries on without the capability, and the gate counted it and failed the utah and
utah-nvidia flavors of Post-Testing E2E run 44791358885 (the gaming flavors passed).

Two are for the bootc probe, one per domain:
`(dontaudit unconfined_service_t self (capability2 (mac_admin)))` and
`(dontaudit initrc_t self (capability2 (mac_admin)))`.

- **dontaudit, not allow.** bootc treats the denial as the answer and works
  without the capability. An allow would let every such service write
  labels the policy doesn't know, and would change what the probe decides.
- **As narrow as the language allows.** A capability check has no target
  object except the process itself, so a domain plus one permission is the
  smallest rule. The cost: a `mac_admin` denial from any other
  `unconfined_service_t` or `initrc_t` process is hidden too.
- The kernel still logs `SELINUX_ERR op=setxattr
  invalid_context=...invalid_bootcinstall_testlabel_t` for the probe. That
  record is not an AVC, and the gate ignores it.

The last is for #1979:
`(dontaudit sshd_session_t policy_src_t (dir (search)))`. libselinux 3.12
looks every runtime file up under a list of configuration roots, `/etc/selinux`
then `/usr/lib/selinux`, and moves on to the next root on ENOENT or EACCES.
Hummingbird's `/usr/lib/selinux` was then the module store, labelled
`policy_src_t`, with no runtime file in it, so the fallback could never find
anything. Every ssh session's `sshd-session` still fell back to it and was
denied the search (`name="selinux" dev="overlay"`), hundreds of times per
testsuite leg. From Post-Testing E2E run 47940198582, the first image with
3.12 (`selinux-3.12.dist-info` in place of `3.11`, nothing else SELinux-related
changed), it failed the SELinux gate on every testsuite leg and `:testing`
stopped moving. dontaudit, not allow: the result is what 3.11 gave by looking
in `/etc` alone, and nothing is granted. The store has since moved to
`/etc/selinux` (#551) and the build removes the empty `/usr/lib/selinux`; the
rule stays and grants nothing. Another domain that starts hitting the
same fallback gets its own rule, with the run that shows it.

Pinned by `tests/test_selinux_bootc_probe.py`. The verifier side is covered
in `tests/test_desktop_contract_verify.py` (`SelinuxModuleTests`). On a booted
system, `iso/raw/raw_e2e.py` (Post-Testing E2E, `review_vm` and the
candidate run) records every boot's SELinux denials, but fails only on denials
from `bootc` or `chcon` and on `/boot`. A green run does not prove there were
no others.

## utah_coredumpd (#2308)

systemd 263's `systemd-coredumpd.service` binds an `AF_UNIX` socket at
`/run/systemd/coredumpd/kernel`. Upstream `fedora-selinux/selinux-policy`
(`policy/modules/system/systemd.fc`, `systemd.te`) labels
`/run/systemd/coredumpd(/.*)?` as `systemd_coredump_var_run_t` and grants
`allow systemd_coredump_t systemd_coredump_var_run_t:sock_file manage_sock_file_perms;`,
but omits the directory `rw_dir_perms` that `manage_sock_files_pattern` adds.
Without directory write access, `bind()` fails with `EACCES`,
`systemd-coredumpd.service` and `systemd-coredump-register.service` fail at
boot, and the desktop testsuite's SELinux denial gate failed on all four
flavors in Post-Testing E2E run 51224290782:

```
avc: denied { write } comm="systemd-coredum"
     scontext=system_u:system_r:systemd_coredump_t:s0
     tcontext=system_u:object_r:systemd_coredump_var_run_t:s0 tclass=dir
```

The module carries a single rule:
`(allow systemd_coredump_t systemd_coredump_var_run_t (dir (add_name getattr ioctl lock open read remove_name search write)))`.

- **allow, not dontaudit.** `systemd-coredumpd` cannot bind its socket without
  directory write access; hiding the denial would leave core-dump collection
  broken. It lives in its own module so `utah_bootc_probe.cil` remains
  strictly `dontaudit`-only.
- **Removal condition.** Drop `utah_coredumpd` once Hummingbird ships a
  `selinux-policy-targeted` whose `systemd.te` switches `systemd_coredump_t`
  on `systemd_coredump_var_run_t` to `manage_sock_files_pattern`.

Pinned by `tests/test_selinux_coredumpd.py`.
