#!/usr/bin/env bash
# Install kernel-devel for the base image's own kernel and leave the verified
# RPM in OUT_DIR for /utah-cache (Containerfile.kernel).
#
#   fetch-fedora-kernel-devel.sh OUT_DIR
#
# fedora-44-updates carries only the newest kernel, so between a Fedora kernel
# update and the next BASE_IMAGE bump the base kernel's kernel-devel is in no
# repository the builder enables, and dnf reports "No match for argument".
# Koji keeps every build, but deletes its signed copy (data/signed/) soon after
# a newer kernel supersedes it. What stays is the unsigned RPM and the signature
# header (data/sigcache/<key id>/), and joining the two gives back the signed
# RPM byte for byte. It is accepted only when rpm reports a good signature from
# the Fedora 44 key.
set -euo pipefail

out="${1:?usage: fetch-fedora-kernel-devel.sh OUT_DIR}"
koji="${UTAH_KOJI_URL:-https://kojipkgs.fedoraproject.org/packages}"
key="${UTAH_FEDORA_KEY:-/etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-primary}"
dnf_cache="${UTAH_DNF_CACHE:-/var/cache/libdnf5}"
# Short id of packages/RPM-GPG-KEY-fedora-44-primary (fingerprint
# 36F612DCF27F7D1A48A835E4DBFCF71C6D9F90A6); tests/test_fetch_fedora_kernel_devel.py
# checks the two still agree.
key_id=6d9f90a6

# Same function as in install-v4l2loopback.sh, which runs in another image
# stage; tests/test_fetch_fedora_kernel_devel.py fails if they differ.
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

read -r version release arch < <(rpm -q --qf '%{VERSION} %{RELEASE} %{ARCH}\n' kernel-core)
kernel="${version}-${release}.${arch}"
rpm_file="kernel-devel-${kernel}.rpm"
mkdir -p "$out"

if dnf -y --setopt=keepcache=1 install "kernel-devel-${kernel}"; then
  find "$dnf_cache" -name "$rpm_file" -exec cp {} "$out/" \;
else
  build="${koji}/kernel/${version}/${release}"
  echo "fetch-fedora-kernel-devel: kernel-devel-${kernel} is not in the enabled repositories; fetching it from ${build}" >&2
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  rpm --import "$key"
  curl -fsSL --retry 5 --retry-all-errors -o "$tmp/unsigned" "${build}/${arch}/${rpm_file}"
  curl -fsSL --retry 5 --retry-all-errors -o "$tmp/sig" "${build}/data/sigcache/${key_id}/${arch}/${rpm_file}.sig"
  splice_signature "$tmp/unsigned" "$tmp/sig" "$tmp/$rpm_file"
  # _pkgverify_level all fails a package with no signature; the key check pins
  # who signed it. rpm 6 prints "key fingerprint: <40 digits>: OK" for a good
  # signature, rpm 4 "key ID <8 digits>: OK".
  if ! check="$(rpm -Kv --define '_pkgverify_level all' "$tmp/$rpm_file")" ||
     ! grep -qiE "key (ID|fingerprint:) [0-9a-f]*${key_id}: OK" <<<"$check"; then
    echo "fetch-fedora-kernel-devel: ${rpm_file} from Koji is not signed by the Fedora 44 key ${key_id}:" >&2
    echo "$check" >&2
    exit 1
  fi
  mv "$tmp/$rpm_file" "$out/$rpm_file"
  dnf -y install "$out/$rpm_file"
fi

test -f "$out/$rpm_file"
