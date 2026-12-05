#!/usr/bin/env bash
# Build dlundqvist/xone -- Xbox One and Xbox Series X|S wired and wireless
# dongle kernel modules -- for the OGC gaming kernel (gaming and nvidia-gaming).
#
# Bluefin/Bazzite ship kmod-xone from ublue-os/akmods, which publishes per
# exact Fedora kernel NEVR and depends on unapproved COPR repositories.
# Utah's gaming flavors boot the OGC kernel instead, so this compiles xone
# directly from a commit-pinned, SHA-256-verified upstream source archive
# against the OGC external-module build tree, matching install-v4l2loopback.sh.
#
#   install-xone.sh ogc
#       Build and register the xone modules against the OGC kernel build tree
#       preserved by install-ogc-kernel.sh. Does not remove that build tree:
#       install-openrazer.sh and install-v4l2loopback.sh ogc still consume it
#       afterward, and install-v4l2loopback.sh retires it last in the layer.
#
# Proprietary Microsoft wireless dongle firmware is intentionally NOT bundled
# in the image: users opt in to Microsoft's Terms of Use at runtime via
# `ujust install-xone-firmware`, which installs into /var/lib/firmware
# (configured via firmware_class.path=/var/lib/firmware).
#
# Upstream's `install/modprobe.conf` (`blacklist xpad`, `blacklist mt76x2u`) is
# intentionally NOT installed image-wide: it would disable Xbox 360 / third-party
# xpad controllers and MediaTek MT7612U USB Wi-Fi for every gaming-image user
# (including on the Fedora fallback kernel where `xone` is not built). Modprobe
# blacklisting is opt-in via `ujust install-xone-firmware`.
#
# The modules are unsigned, like the OGC kernel itself; see
# docs/skills/kernel-cache/references/secure-boot.md regarding Secure Boot.
set -euo pipefail

usage() {
  echo "usage: install-xone.sh ogc" >&2
  exit 2
}

target="${1:-}"
[ "$target" = "ogc" ] && [ "$#" -eq 1 ] || usage

# UTAH_XONE_ROOT relocates the image root for the host-side unit tests.
root="${UTAH_XONE_ROOT:-}"
DNF="$(command -v dnf5 || command -v dnf)"

# Pinned upstream commit on dlundqvist/xone (includes Linux 6.17+ workqueue
# and Linux 7.4 headset compatibility fixes) and SHA-256 of GitHub's archive.
XONE_COMMIT="${UTAH_XONE_COMMIT:-62b42ed95944578c5c52912436259eec57b490e7}"
XONE_SHA256="${UTAH_XONE_SHA256:-a9463d2e9d3053900b33dca21e6b20a8a0ae7786cd5f6a2ad53aa4cb00e8f66e}"

if [ ! -s "${root}/usr/lib/utah/ogc-kernel-release" ]; then
  echo "No OGC kernel release recorded at ${root}/usr/lib/utah/ogc-kernel-release" >&2
  exit 1
fi
release="$(cat "${root}/usr/lib/utah/ogc-kernel-release")"

if [ -z "$release" ] || [ ! -d "${root}/usr/lib/modules/${release}" ]; then
  echo "No ogc kernel module tree to build xone for" >&2
  ls -1 "${root}/usr/lib/modules" >&2 || true
  exit 1
fi

tree="${root}/usr/lib/modules/${release}/build"
moddir="usr/lib/modules/${release}/extra/xone"
modules=(
  xone_gip
  xone_wired
  xone_dongle
  xone_gip_gamepad
  xone_gip_headset
  xone_gip_chatpad
  xone_gip_madcatz_strat
  xone_gip_madcatz_glam
  xone_gip_pdp_jaguar
)

all_staged() {
  local mod
  for mod in "${modules[@]}"; do
    [ -f "${root}/${moddir}/${mod}.ko" ] || return 1
  done
}

added_toolchain=()
xone_tmpdir=""
cleanup_tmpdir() {
  [ -z "${xone_tmpdir:-}" ] || rm -rf "$xone_tmpdir"
}
trap cleanup_tmpdir EXIT

build() {
  local pkg src mod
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

  xone_tmpdir="$(mktemp -d "${TMPDIR:-/tmp}/xone-build.XXXXXX")"
  src="${xone_tmpdir}/xone-${XONE_COMMIT}"
  curl --retry 3 --retry-all-errors -fsSLo "${xone_tmpdir}/xone.tar.gz" \
    "https://github.com/dlundqvist/xone/archive/${XONE_COMMIT}.tar.gz"
  echo "${XONE_SHA256}  ${xone_tmpdir}/xone.tar.gz" | sha256sum --check --strict
  tar -C "$xone_tmpdir" -xzf "${xone_tmpdir}/xone.tar.gz"

  find "$src" -type f -name '*.c' -exec sed -i "s/#VERSION#/${XONE_COMMIT:0:8}/g" {} +
  make -j"$(nproc)" -C "$tree" M="$src" modules
  for mod in "${modules[@]}"; do
    install -Dm0644 "${src}/${mod}.ko" "${root}/${moddir}/${mod}.ko"
  done
  # Do NOT install upstream's install/modprobe.conf (`blacklist xpad` /
  # `blacklist mt76x2u`) into /usr/lib/modprobe.d/xone.conf: it disables
  # Xbox 360 / third-party XInput controllers and MediaTek MT7612U USB Wi-Fi
  # across every kernel in the image (including the Fedora fallback kernel
  # where xone is not built). The OGC kernel already leaves both in-tree
  # drivers disabled, and opt-in blacklisting lives in `ujust install-xone-firmware`.
  rm -rf "$xone_tmpdir"
  xone_tmpdir=""
}

if all_staged; then
  echo "xone for ${release} is already staged; not rebuilding"
else
  build
fi

if [ "${#added_toolchain[@]}" -gt 0 ]; then
  "$DNF" -y remove "${added_toolchain[@]}"
fi

depmod ${root:+-b "$root"} -a "$release"

if [ -e "${root}/usr/lib/modprobe.d/xone.conf" ]; then
  echo "xone must not ship an image-wide modprobe blacklist at ${root}/usr/lib/modprobe.d/xone.conf" >&2
  exit 1
fi
for mod in "${modules[@]}"; do
  need="${root}/${moddir}/${mod}.ko"
  if [ ! -f "$need" ]; then
    echo "xone is incomplete for ${release}: ${need} is missing" >&2
    exit 1
  fi
  modinfo ${root:+-b "$root"} -k "$release" "$mod" >/dev/null
done

echo "xone ${XONE_COMMIT:0:8} installed for ${release}"
