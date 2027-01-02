#!/usr/bin/env bash
# Every kernel module in a lockdown image must carry a signature. This checks
# presence, not trust: the kernel refuses an untrusted key at load time.
set -euo pipefail

root="${1:-}"
find_root="${root:-/}"
modules_root="${find_root}/usr/lib/modules"

if [ ! -d "$modules_root" ]; then
  echo "No kernel module directory at ${modules_root}" >&2
  exit 1
fi

found=0
while IFS= read -r -d '' module; do
  found=1
  signer="$(modinfo -F signer "$module" 2>/dev/null || true)"
  if [ -z "$signer" ]; then
    echo "Unsigned kernel module: ${module#"$find_root"}" >&2
    exit 1
  fi
done < <(find "$modules_root" -type f \( \
  -name '*.ko' -o -name '*.ko.gz' -o -name '*.ko.xz' -o -name '*.ko.zst' \
  \) -print0)

if [ "$found" -eq 0 ]; then
  echo "No kernel modules found under ${modules_root}" >&2
  exit 1
fi
