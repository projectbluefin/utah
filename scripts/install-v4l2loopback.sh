#!/usr/bin/env bash
# Build v4l2loopback -- the virtual-camera module OBS and friends write into --
# for the kernels this image boots (projectbluefin/utah#291).
#
# Bluefin ships it as kmod-v4l2loopback from UBlue's akmods bundle, and that
# bundle is as unusable here as it is for NVIDIA (see install-nvidia.sh): it is
# published per exact Fedora kernel NEVR and never for Hummingbird's. Neither
# Hummingbird nor the Utah package factory carries a kmod either. What remains
# is the upstream source, which is one C file and compiles in seconds.
#
#   install-v4l2loopback.sh base [stagedir]
#       The distribution kernel. Every flavor boots it. Run with a stagedir by
#       the `v4l2loopback` builder stage in the Containerfile, which is where
#       kernel-devel gets installed, so the image never carries it. Run again
#       without one in the image itself, where the module the builder staged
#       is already present: that run only registers it with depmod and checks
#       it is there.
#   install-v4l2loopback.sh ogc
#       The OGC kernel on the gaming flavors. Its build tree is preserved in
#       the image by install-ogc-kernel.sh, the same tree NVIDIA's module is
#       compiled against, so no kernel-devel is involved. This is the last
#       module built against that tree (the Containerfile orders it after
#       install-nvidia), so once the module is verified the tree is removed
#       again -- see the end of this script.
#
# The userspace half of Bluefin's v4l2loopback package is v4l2loopback-ctl,
# the only user-visible file it owns; it is built with the base module. The
# module is not loaded at boot, matching Bluefin: OBS loads it on demand
# (`pkexec modprobe v4l2loopback ...`) when its virtual camera is started.
#
# The module is unsigned, like every other module Utah compiles (the OGC kernel
# and NVIDIA's). With Secure Boot enabled, kernel lockdown refuses to load it;
# see docs/skills/local-testing.md.
set -euo pipefail

usage() {
  echo "usage: install-v4l2loopback.sh base [stagedir] | ogc" >&2
  exit 2
}

target="${1:-}"
# stagedir: where a builder stage collects its output. Empty means the image
# itself. UTAH_V4L2LOOPBACK_ROOT relocates the image root for the unit tests.
stage="${2:-}"
root="${UTAH_V4L2LOOPBACK_ROOT:-}"
dest="${stage:-$root}"
DNF="$(command -v dnf5 || command -v dnf)"
_kdevel_tmpdir=""
cleanup_tmpdir() {
  [ -z "${_kdevel_tmpdir:-}" ] || rm -rf "$_kdevel_tmpdir"
}
trap cleanup_tmpdir EXIT

# Upstream's own release tag and the SHA-256 of GitHub's archive of it. Fedora
# 44 (and therefore Bluefin) ships 0.15.4 as well. Both move together.
V4L2LOOPBACK_VERSION="${UTAH_V4L2LOOPBACK_VERSION:-0.15.4}"
V4L2LOOPBACK_SHA256="${UTAH_V4L2LOOPBACK_SHA256:-21a17702648aa6a937b88a93bd71ef9f547815ead28719cafcfcc247396643dc}"

# kernel-devel is not in Hummingbird's repository at all, and Fedora's updates
# repository only carries the newest kernel, which a digest-pinned base stops
# matching within days (7.2.5 is pinned, updates had already moved to 7.2.7
# when this was written). Koji keeps every build, though it prunes
# data/signed/ for superseded kernels and retains the unsigned RPM alongside
# its signature header under data/sigcache/. Splicing that signature header
# onto the unsigned RPM reconstructs the signed copy, and checking its
# signature against the Fedora 44 key committed in packages/ trusts the same
# key the fedora-44 repository does; unlike a recorded hash it does not go
# stale when BASE_IMAGE moves. The key is per Fedora release: a base on fc45
# needs the fc45 key and its ID here.
FEDORA_KEY="${root}/etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-primary"
FEDORA_KEY_ID="6d9f90a6"

ogc_release=""
if [ -f "${root}/usr/lib/utah/ogc-kernel-release" ]; then
  ogc_release="$(cat "${root}/usr/lib/utah/ogc-kernel-release")"
fi

case "$target" in
  base)
    # The newest module tree that is not the OGC kernel, as install-nvidia.sh
    # identifies it.
    release="$(for d in "${root}"/usr/lib/modules/*/; do
                 d="${d%/}"; d="${d##*/}"
                 [ "$d" = "$ogc_release" ] || echo "$d"
               done | sort -V | tail -n1)"
    ;;
  ogc)
    [ -z "$stage" ] || usage
    release="$ogc_release"
    ;;
  *) usage ;;
esac

if [ -z "$release" ] || [ ! -d "${root}/usr/lib/modules/${release}" ]; then
  echo "No ${target} kernel module tree to build v4l2loopback for" >&2
  ls -1 "${root}/usr/lib/modules" >&2 || true
  exit 1
fi

module="usr/lib/modules/${release}/extra/v4l2loopback/v4l2loopback.ko"
tree="${root}/usr/lib/modules/${release}/build"

# Write RPM $1 with its signature header replaced by the header in file $2 to
# $3. An RPM is a 96-byte lead, the signature header (a 16-byte preamble whose
# last 8 bytes are the index entry count and data size, 16 bytes per entry, the
# data, padded to 8 bytes), then the main header and payload, which the
# signature covers and which stay as they are. Koji writes its signed copies
# the same way.
splice_signature() {
  local hex size
  if ! hex="$(od -An -tx1 -j104 -N8 "$1" 2>/dev/null | tr -d ' \n')" || [ "${#hex}" -ne 16 ]; then
    echo "Malformed RPM header in $1" >&2
    return 1
  fi
  size=$(( (16 + 16 * 16#${hex:0:8} + 16#${hex:8:8} + 7) / 8 * 8 ))
  { head -c 96 "$1"; cat "$2"; tail -c +$((96 + size + 1)) "$1"; } >"$3"
}

provide_kernel_devel() {
  local arch nv ver rel rpmfile koji sig cached
  arch="${release##*.}"; nv="${release%.*}"; ver="${nv%%-*}"; rel="${nv#*-}"
  rpmfile="kernel-devel-${ver}-${rel}.${arch}.rpm"
  # The base kernel is Utah's patched rebuild of Fedora's (install-fedora-kernel.sh),
  # which Koji has never seen. Its kernel-devel ships in the kernel cache image
  # this stage is built FROM, whose digest the build verified with cosign.
  cached="${root}/utah-cache/fedora-kernel/${rpmfile}"
  if [ -f "$cached" ]; then
    echo "Taking kernel-devel for ${release} from the kernel cache"
    "$DNF" -y install "$cached"
    return
  fi
  koji="https://kojipkgs.fedoraproject.org/packages/kernel/${ver}/${rel}"
  # Koji prunes the signed copy (data/signed/) once a newer kernel supersedes
  # this one, but keeps the unsigned RPM and the signature header it cut the
  # signed copy from (data/sigcache/). Splicing the two rebuilds the signed
  # copy byte for byte, so the signature check below still gates it against
  # the committed Fedora 44 key.
  echo "Taking kernel-devel for ${release} from ${koji}/${arch}/ with its ${FEDORA_KEY_ID} signature from data/sigcache/"
  _kdevel_tmpdir="$(mktemp -d)"
  curl --retry 3 --retry-all-errors -fsSLo "${_kdevel_tmpdir}/${rpmfile}.unsigned" \
    "${koji}/${arch}/${rpmfile}"
  curl --retry 3 --retry-all-errors -fsSLo "${_kdevel_tmpdir}/${rpmfile}.sig" \
    "${koji}/data/sigcache/${FEDORA_KEY_ID}/${arch}/${rpmfile}.sig"
  splice_signature "${_kdevel_tmpdir}/${rpmfile}.unsigned" "${_kdevel_tmpdir}/${rpmfile}.sig" \
    "${_kdevel_tmpdir}/${rpmfile}"
  rm -f "${_kdevel_tmpdir}/${rpmfile}.unsigned" "${_kdevel_tmpdir}/${rpmfile}.sig"
  rpmkeys --import "$FEDORA_KEY"
  # rpmkeys exits 0 for an unsigned package ("digests OK"), so the word
  # "signatures" has to be in the verdict, not just a zero status.
  if ! sig="$(rpmkeys --checksig "${_kdevel_tmpdir}/${rpmfile}")" || [[ "$sig" != *"signatures OK"* ]]; then
    echo "kernel-devel signature check failed: ${sig:-no output}" >&2
    exit 1
  fi
  "$DNF" -y install "${_kdevel_tmpdir}/${rpmfile}"
  rm -rf "$_kdevel_tmpdir"
  _kdevel_tmpdir=""
}

added_toolchain=()
build() {
  local pkg src=/tmp/v4l2loopback-${V4L2LOOPBACK_VERSION}
  # Only the distribution kernel's tree can be supplied from Koji; a missing
  # OGC tree means install-ogc-kernel.sh went wrong, so stop before installing
  # or fetching anything.
  if [ ! -d "$tree" ] && [ "$target" != base ]; then
    echo "No OGC kernel build tree at $tree" >&2
    exit 1
  fi
  for pkg in gcc make; do
    rpm -q "$pkg" >/dev/null 2>&1 || added_toolchain+=("$pkg")
  done
  if [ "${#added_toolchain[@]}" -gt 0 ]; then
    "$DNF" -y install "${added_toolchain[@]}"
  fi
  [ -d "$tree" ] || provide_kernel_devel
  test -d "$tree"

  curl --retry 3 --retry-all-errors -fsSLo /tmp/v4l2loopback.tar.gz \
    "https://github.com/v4l2loopback/v4l2loopback/archive/refs/tags/v${V4L2LOOPBACK_VERSION}.tar.gz"
  echo "${V4L2LOOPBACK_SHA256}  /tmp/v4l2loopback.tar.gz" | sha256sum --check --strict
  tar -C /tmp -xzf /tmp/v4l2loopback.tar.gz

  # Kbuild directly: the source's Kbuild names obj-m, so unlike NVIDIA's tree
  # there is no wrapper Makefile computing the module list. The .ko is asserted
  # below regardless, because an empty obj-m would still exit 0.
  make -j"$(nproc)" -C "$tree" M="$src" modules
  install -Dm0644 "$src/v4l2loopback.ko" "${dest}/${module}"
  if [ "$target" = base ]; then
    make -C "$src/utils"
    install -Dm0755 "$src/utils/v4l2loopback-ctl" "${dest}/usr/bin/v4l2loopback-ctl"
  fi
  rm -rf "$src" /tmp/v4l2loopback.tar.gz
}

if [ -f "${dest}/${module}" ]; then
  echo "v4l2loopback for ${release} is already staged; not rebuilding"
elif [ "$target" = base ] && [ -z "$stage" ]; then
  # The image run only registers what the builder stage staged. Compiling here
  # would install kernel-devel into a shipped layer, which is what the builder
  # stage exists to prevent.
  echo "No staged v4l2loopback module for ${release} at ${dest}/${module};" >&2
  echo "the Containerfile's v4l2loopback stage should have provided it." >&2
  exit 1
else
  build
fi

# A staging run stops here: modules.dep belongs to the image, and a depmod
# against the stagedir would write a partial one for the image to inherit.
[ -z "$stage" ] || exit 0

if [ "${#added_toolchain[@]}" -gt 0 ]; then
  "$DNF" -y remove "${added_toolchain[@]}"
fi
depmod ${root:+-b "$root"} -a "$release"
for need in "${root}/${module}" "${root}/usr/bin/v4l2loopback-ctl"; do
  if [ ! -f "$need" ]; then
    echo "v4l2loopback is incomplete for ${release}: ${need} is missing" >&2
    exit 1
  fi
done
modinfo ${root:+-b "$root"} -k "$release" v4l2loopback >/dev/null
echo "v4l2loopback ${V4L2LOOPBACK_VERSION} installed for ${release}"

# The OGC external-module build tree is build input, not image content. It is
# needed only to compile against, and this is its last consumer: the
# Containerfile runs the OGC v4l2loopback build after install-nvidia, and
# nothing at runtime reads it (the v4l2loopback stage removes kernel-devel for
# the base kernel on the same reasoning). Left in place it shipped in every
# gaming image: 286 MiB uncompressed, about 150 MiB in the live ISO's zstd-3
# squashfs, most of it the built arch/x86 objects and the boot images that
# `cp -a arch/x86` carried along (#684). It is removed here, after the module
# is verified, rather than in install-ogc-kernel.sh, so the kernel cache tag
# does not move and the removal lands in the same layer that unpacked the
# tree -- a later layer's whiteout would not shrink an un-rechunked image.
# The modules/<release>/build symlink goes with it, as kernel-devel's would.
if [ "$target" = ogc ]; then
  rm -rf "${root}/usr/src/linux-${release}" "$tree"
  echo "Removed the OGC external-module build tree for ${release}"
fi
