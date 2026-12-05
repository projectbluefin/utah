#!/usr/bin/env bash
# Build openrazer/openrazer kernel modules and install udev/sysusers integration
# for the OGC gaming kernel (gaming and nvidia-gaming).
#
# Bluefin/Bazzite ship kmod-openrazer from Terra/akmods for standard Fedora
# kernels. Utah forbids unapproved third-party repositories and boots the OGC
# kernel on gaming flavors, so this compiles the four kernel drivers directly
# from a release-pinned, SHA-256-verified upstream archive against the OGC
# build tree and installs the upstream udev rules, razer_mount helper, and
# plugdev sysusers.d fragment.
#
#   install-openrazer.sh ogc
#       Build and register the OpenRazer modules against the OGC kernel build
#       tree preserved by install-ogc-kernel.sh. Does not remove that build
#       tree: install-v4l2loopback.sh ogc retires it last in the layer.
#
# The userspace daemon (openrazer-daemon) and optional GUI frontends are
# installed per-user via `ujust install-openrazer`, matching Bazzite's rootless
# user-service setup.
set -euo pipefail

usage() {
  echo "usage: install-openrazer.sh ogc" >&2
  exit 2
}

target="${1:-}"
[ "$target" = "ogc" ] && [ "$#" -eq 1 ] || usage

# UTAH_OPENRAZER_ROOT relocates the image root for the host-side unit tests.
root="${UTAH_OPENRAZER_ROOT:-}"
DNF="$(command -v dnf5 || command -v dnf)"

OPENRAZER_VERSION="${UTAH_OPENRAZER_VERSION:-3.12.5}"
OPENRAZER_SHA256="${UTAH_OPENRAZER_SHA256:-d82e2b18d1f9abe5ab5f0565c0ffee5fe0eeecd406134749db921093b23f515b}"

if [ ! -s "${root}/usr/lib/utah/ogc-kernel-release" ]; then
  echo "No OGC kernel release recorded at ${root}/usr/lib/utah/ogc-kernel-release" >&2
  exit 1
fi
release="$(cat "${root}/usr/lib/utah/ogc-kernel-release")"

if [ -z "$release" ] || [ ! -d "${root}/usr/lib/modules/${release}" ]; then
  echo "No ogc kernel module tree to build openrazer for" >&2
  ls -1 "${root}/usr/lib/modules" >&2 || true
  exit 1
fi

tree="${root}/usr/lib/modules/${release}/build"
moddir="usr/lib/modules/${release}/extra/openrazer"
udev_rules="usr/lib/udev/rules.d/99-razer.rules"
razer_mount="usr/lib/udev/razer_mount"
sysusers_conf="usr/lib/sysusers.d/openrazer.conf"
modules=(
  razerkbd
  razermouse
  razerkraken
  razeraccessory
)

all_staged() {
  local mod
  [ -f "${root}/${udev_rules}" ] || return 1
  [ -x "${root}/${razer_mount}" ] || return 1
  [ -f "${root}/${sysusers_conf}" ] || return 1
  for mod in "${modules[@]}"; do
    [ -f "${root}/${moddir}/${mod}.ko" ] || return 1
  done
}

added_toolchain=()
build() {
  local pkg src="/tmp/openrazer-${OPENRAZER_VERSION}" mod
  if [ ! -d "$tree" ]; then
    echo "No OGC kernel build tree at $tree" >&2
    exit 1
  fi
  for pkg in gcc make; do
    rpm -q "$pkg" >/dev/null 2>&1 || added_toolchain+=("$pkg")
  done
  if [ "${#added_toolchain[@]}" -gt 0 ]; then
    "$DNF" -y install "${added_toolchain[@]}"
  fi

  curl --retry 3 --retry-all-errors -fsSLo /tmp/openrazer.tar.gz \
    "https://github.com/openrazer/openrazer/archive/refs/tags/v${OPENRAZER_VERSION}.tar.gz"
  echo "${OPENRAZER_SHA256}  /tmp/openrazer.tar.gz" | sha256sum --check --strict
  tar -C /tmp -xzf /tmp/openrazer.tar.gz

  make -j"$(nproc)" -C "$tree" M="${src}/driver" modules
  for mod in "${modules[@]}"; do
    install -Dm0644 "${src}/driver/${mod}.ko" "${root}/${moddir}/${mod}.ko"
  done
  install -Dm0644 "${src}/install_files/udev/99-razer.rules" "${root}/${udev_rules}"
  install -Dm0755 "${src}/install_files/udev/razer_mount" "${root}/${razer_mount}"
  install -d "${root}/usr/lib/sysusers.d"
  cat >"${root}/${sysusers_conf}" <<'EOF'
# The udev rules shipped by openrazer assign Razer devices to the plugdev
# group so unprivileged users can be granted access to them.
g plugdev -
EOF
  chmod 0644 "${root}/${sysusers_conf}"
  rm -rf "$src" /tmp/openrazer.tar.gz
}

if all_staged; then
  echo "openrazer for ${release} is already staged; not rebuilding"
else
  build
fi

if [ "${#added_toolchain[@]}" -gt 0 ]; then
  "$DNF" -y remove "${added_toolchain[@]}"
fi

depmod ${root:+-b "$root"} -a "$release"

for need in "${root}/${udev_rules}" "${root}/${sysusers_conf}"; do
  if [ ! -f "$need" ]; then
    echo "openrazer is incomplete for ${release}: ${need} is missing" >&2
    exit 1
  fi
done
if [ ! -x "${root}/${razer_mount}" ]; then
  echo "openrazer is incomplete for ${release}: ${root}/${razer_mount} is missing or not executable" >&2
  exit 1
fi
for mod in "${modules[@]}"; do
  need="${root}/${moddir}/${mod}.ko"
  if [ ! -f "$need" ]; then
    echo "openrazer is incomplete for ${release}: ${need} is missing" >&2
    exit 1
  fi
  modinfo ${root:+-b "$root"} -k "$release" "$mod" >/dev/null
done

echo "openrazer ${OPENRAZER_VERSION} installed for ${release}"
