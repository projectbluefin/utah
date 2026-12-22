#!/usr/bin/env bash
# Install kernel-devel for the base image's own kernel and leave the verified
# RPM in OUT_DIR for /utah-cache (Containerfile.kernel).
#
#   fetch-fedora-kernel-devel.sh OUT_DIR
#
# fedora-44-updates carries only the newest kernel, so between a Fedora kernel
# update and the next BASE_IMAGE bump the base kernel's kernel-devel is in no
# repository the builder enables, and dnf reports "No match for argument".
# The exact build is still on Koji, so that is the fallback: the copy Fedora
# signed with its Fedora 44 key (data/signed/<key id>/), never Koji's unsigned
# one, accepted only when rpm reports a good signature from that key.
set -euo pipefail

out="${1:?usage: fetch-fedora-kernel-devel.sh OUT_DIR}"
koji="${UTAH_KOJI_URL:-https://kojipkgs.fedoraproject.org/packages}"
key="${UTAH_FEDORA_KEY:-/etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-44-primary}"
dnf_cache="${UTAH_DNF_CACHE:-/var/cache/libdnf5}"
# Short id of packages/RPM-GPG-KEY-fedora-44-primary (fingerprint
# 36F612DCF27F7D1A48A835E4DBFCF71C6D9F90A6); tests/test_fetch_fedora_kernel_devel.py
# checks the two still agree.
key_id=6d9f90a6

read -r version release arch < <(rpm -q --qf '%{VERSION} %{RELEASE} %{ARCH}\n' kernel-core)
kernel="${version}-${release}.${arch}"
rpm_file="kernel-devel-${kernel}.rpm"
mkdir -p "$out"

if dnf -y --setopt=keepcache=1 install "kernel-devel-${kernel}"; then
  find "$dnf_cache" -name "$rpm_file" -exec cp {} "$out/" \;
else
  url="${koji}/kernel/${version}/${release}/data/signed/${key_id}/${arch}/${rpm_file}"
  echo "fetch-fedora-kernel-devel: kernel-devel-${kernel} is not in the enabled repositories; fetching ${url}" >&2
  # Koji prunes the signed copies of superseded builds in time, so this path
  # only bridges the weeks until the next BASE_IMAGE bump; when it is gone,
  # say so instead of leaving a bare curl error.
  if ! curl -fsSL --retry 5 --retry-all-errors -o "$out/$rpm_file" "$url"; then
    rm -f "$out/$rpm_file"
    echo "fetch-fedora-kernel-devel: Koji no longer serves the signed ${rpm_file}; move BASE_IMAGE to an image with a current Fedora kernel" >&2
    exit 1
  fi
  rpm --import "$key"
  # --define _pkgverify_level all fails a package with no signature at all;
  # the key id check pins which key made it.
  if ! check="$(rpm -Kv --define '_pkgverify_level all' "$out/$rpm_file")" ||
     ! grep -qi "key ID ${key_id}: OK" <<<"$check"; then
    echo "fetch-fedora-kernel-devel: ${rpm_file} from Koji is not signed by the Fedora 44 key ${key_id}:" >&2
    echo "$check" >&2
    rm -f "$out/$rpm_file"
    exit 1
  fi
  dnf -y install "$out/$rpm_file"
fi

test -f "$out/$rpm_file"
