#!/usr/bin/bash
# Put the packaged SELinux policy modules into the store the policy is built from.
#
# selinux-policy-targeted ships its modules under /var/lib/selinux/targeted
# (priority 100), the default store. Hummingbird moves the store to
# /usr/lib/selinux (store-root= in /etc/selinux/semanage.conf), so it survives
# on read-only /usr (#551). An RPM upgrade of the policy therefore writes the
# new modules where nothing reads them. Its own %posttrans then runs
# `semodule --refresh`, and Utah's later `semodule -n -B` and `semodule -n -i`
# calls rebuild policy.35 and file_contexts from /usr/lib/selinux, which
# still holds the modules the base image was built with. The image reports the
# new selinux-policy-targeted version and enforces the old policy.
#
# That is how the upgrade to 45.34 (#2309) changed nothing at boot: the rules
# 45.27 added for systemd 263 (hostnamed listing /var, logind mapping
# /run/systemd/login-counters, the systemd-keyring-setup domain) were all
# still denied, and every desktop leg of Post-Testing E2E run 51294568874
# failed the SELinux gate (#2313).
#
# This runs before utah-relocate-selinux-store moves the store to /etc/selinux
# (#551), so it still finds the store under /usr/lib/selinux.
#
# Replace the store's priority-100 modules with the packaged ones and rebuild.
# Other priorities are left alone: flatpak-selinux and other packages install
# into the store through semodule, and Utah's own modules are added later.
#
# A base image that already has the newest policy leaves dnf nothing to upgrade,
# and the base ships without the package's /var/lib/selinux copy: its build
# moved those files into the store. There is nothing to copy then, so check the
# store against the package's own file digests instead. A mismatch still fails.
set -euo pipefail

conf=/etc/selinux/semanage.conf
packaged=/var/lib/selinux/targeted/active/modules/100

store_root=$(sed -n 's/^[[:space:]]*store-root[[:space:]]*=[[:space:]]*//p' "$conf" | tail -n 1)
store_root=${store_root:-/var/lib/selinux}
store="${store_root%/}/targeted/active/modules/100"

if [[ ! -d "$store" ]]; then
    echo "ERROR: ${store} is missing; ${conf} names a store with no targeted policy" >&2
    exit 1
fi
if [[ ! -d "$packaged" ]]; then
    # "<sha256>  <module>/<file>" for every module file the package owns.
    digests=$(rpm -q --qf '[%{FILEDIGESTS}  %{FILENAMES}\n]' selinux-policy-targeted |
        awk -v dir="${packaged}/" 'NF == 2 && index($2, dir) == 1 { print $1 "  " substr($2, length(dir) + 1) }')
    if [[ -z "$digests" ]] ||
       ! (cd "$store" && sha256sum --check --strict --quiet <<<"$digests") >&2 ||
       ! diff <(awk '{ sub("/.*", "", $2); print $2 }' <<<"$digests" | sort -u) <(ls -1 "$store" | sort) >&2; then
        echo "ERROR: ${packaged} is missing; selinux-policy-targeted did not install its modules, and ${store} does not hold them" >&2
        exit 1
    fi
    echo "SELinux store already holds the installed selinux-policy-targeted's modules"
    exit 0
fi
if [[ "$(realpath "$packaged")" == "$(realpath "$store")" ]]; then
    echo "SELinux store is ${store_root}; the packaged modules are already in it"
    exit 0
fi

rm -rf "$store"
cp -a "$packaged" "$store"
# -n: no policy reload; an image build has no selinuxfs to load it into.
semodule -n -B

# The rebuild commits through a fresh copy of the store; check it still holds
# exactly the packaged module set.
if ! diff <(ls -1 "$packaged") <(ls -1 "$store") >/dev/null; then
    echo "ERROR: ${store} does not hold the modules in ${packaged} after the rebuild; the image would enforce a policy other than the packaged one" >&2
    exit 1
fi
echo "Synced $(find "$store" -mindepth 1 -maxdepth 1 -type d | wc -l) packaged policy modules into ${store}"
