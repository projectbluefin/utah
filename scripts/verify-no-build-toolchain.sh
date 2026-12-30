#!/usr/bin/env bash
# Refuse to ship the build-only extension toolchain (#2104).
#
# configure-services.sh removes dbus-devel, glib2-devel, meson and sassc --
# the [build] packages build-gnome-extensions.sh needs, minus unzip, which
# ships to users -- and exits 1 if any remains. But that removal is not the
# last word: the NVIDIA/OGC/v4l2loopback flavor step installs packages
# after it, and the measured image decce641 shipped all four packages
# anyway, with nothing downstream re-checking the rpmdb. This assertion
# runs in the final layer, after the last step that installs anything, so
# whatever reinstalled the toolchain fails the build instead of shipping.
#
# The list is exactly configure-services.sh's removal list, not its
# closure: ninja-build and the *-devel dependencies are already gone with
# the autoremove in that step, and make/gcc/gcc-c++ stay for Homebrew.
# tests/test_verify_no_build_toolchain.py pins the three spellings of the
# list (this script, configure-services.sh, packages/utah.toml [build]
# minus unzip) together so they cannot drift.
#
# RPMDB_LIST_FILE points the check at a fixture listing of installed
# package names, one per line, instead of the live rpmdb; the unit tests
# use it. Builds leave it unset.
set -euo pipefail

FORBIDDEN=(dbus-devel glib2-devel meson sassc)

found=()
if [[ -n "${RPMDB_LIST_FILE:-}" ]]; then
    [[ -f "${RPMDB_LIST_FILE}" ]] || {
        echo "ERROR: build toolchain check: RPMDB_LIST_FILE ${RPMDB_LIST_FILE} is not a file" >&2
        exit 1
    }
    for pkg in "${FORBIDDEN[@]}"; do
        if grep -qx "${pkg}" "${RPMDB_LIST_FILE}"; then
            found+=("${pkg}")
        fi
    done
else
    for pkg in "${FORBIDDEN[@]}"; do
        if rpm -q "${pkg}" >/dev/null 2>&1; then
            found+=("${pkg}")
        fi
    done
fi

if [[ ${#found[@]} -gt 0 ]]; then
    echo "ERROR: build toolchain still installed after the last install step: ${found[*]} (#2104)" >&2
    echo "configure-services.sh removes these packages; a step after it reinstalled them." >&2
    exit 1
fi

echo "no build toolchain in image: ${FORBIDDEN[*]} absent"
