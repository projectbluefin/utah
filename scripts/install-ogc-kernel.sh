#!/usr/bin/env bash
# Put the OGC kernel used by Dakota's gaming images into this image.  Hummingbird
# publishes no OGC RPM, so this is intentionally a source build rather than a
# silently substituted Fedora kernel.
#
# Compiling it takes about half an hour, and it depends on nothing this image
# does -- only on the base image and the pin below.  Rebuilding it on every push
# was pure waste, so the compile is hoisted into a cache image built from
# Containerfile.kernel and keyed by those two inputs; see `just kernel-cache-tag`.
# When that image is the base, the kernel arrives as a tarball and this script
# unpacks it.  With no cache present -- a local `just build`, or the cache image's
# own build -- it falls through to the source build, so both paths stay exercised
# and neither can rot unnoticed.
set -euo pipefail

CACHE_DIR="${UTAH_KERNEL_CACHE_DIR:-/utah-cache}"
DNF="$(command -v dnf5 || command -v dnf)"

# dracut's dmsquash-live requires overlayfs and reads a zstd squashfs through
# a loop device. Installed OSTree roots and the LUKS ISO test need the other
# filesystem/device-mapper features too; x86 defconfig is not a live-OS config.
#
# A display, too. x86_64 defconfig turns on DRM and i915 and nothing else, so
# on any machine whose GPU is not an Intel iGPU -- every QEMU guest included --
# the kernel registered no DRM device at all. GDM started, mutter found no KMS
# device to open, and the gaming flavors failed the ISO end-to-end test on a
# black screen with "no gnome-shell running for liveuser", while main, on the
# distribution kernel, came up through simpledrm on the firmware framebuffer.
# SYSFB_SIMPLEFB makes sysfb hand the EFI/VESA framebuffer to a
# simple-framebuffer device, and DRM_SIMPLEDRM drives it: an unaccelerated but
# real KMS device on any hardware, until a native driver takes over.
#
# The root filesystem, too. Utah installs to btrfs on LUKS, and x86_64
# defconfig has no BTRFS_FS, so the gaming flavors could format a root
# volume and then not mount it. The installer got all the way to
#
#     mkfs.btrfs -f -L root /dev/mapper/fisherman-root     (ok)
#     mount -t btrfs /dev/mapper/fisherman-root /mnt/fisherman-target
#     mount: unknown filesystem type 'btrfs'
#     fisherman: fatal: mounting root: ... exit status 32
#
# and the ISO test failed at phase 3 on both gaming flavors. It had never
# reached that phase before: the missing KMS device below stopped it at
# phase 2, so this list was written for the live-boot and LUKS paths and
# nobody had yet needed the filesystem the disk is actually made of.
# BTRFS_FS selects its own crc, zlib, lzo, zstd, raid6 and xor helpers, so
# naming it is enough for olddefconfig to pull the rest in.
#
# VIDEO_DEV is the V4L2 core, which v4l2loopback (install-v4l2loopback.sh)
# is built against: x86_64 defconfig has no media support at all, so without
# it the gaming flavors could have no virtual camera, nor any camera (#291).
#
# CGROUP_BPF is how cgroup v2 enforces device access: crun loads a
# BPF_PROG_TYPE_CGROUP_DEVICE program for every container it starts, and
# systemd does the same for DevicePolicy=. defconfig enables BPF_SYSCALL
# (below) but not CGROUP_BPF, so on the OGC kernel every podman run failed
# with "crun: bpf create ``: Invalid argument". That broke the composefs
# installer on the gaming flavors, which runs bootc install in a container
# (#1129).
#
# NF_TABLES and the NFT_* expressions are what firewalld loads its rules with
# (FirewallBackend=nftables), and what the image's iptables command uses too.
# defconfig has none of them, so firewalld exited seconds after boot, with
# status 0, and the gaming flavors ran without a firewall.
required_config=(SCHED_CLASS_EXT NTSYNC ANDROID_BINDERFS
                 OVERLAY_FS SQUASHFS SQUASHFS_ZSTD EROFS_FS BTRFS_FS
                 BLK_DEV_LOOP ISO9660_FS BLK_DEV_DM DM_SNAPSHOT DM_CRYPT
                 CRYPTO_XTS FUSE_FS FS_VERITY
                 SYSFB_SIMPLEFB DRM_SIMPLEDRM VIDEO_DEV USER_NS TUN
                 INPUT_UINPUT ZSWAP CRYPTO_ZSTD CGROUP_BPF
                 DRM_AMDGPU DRM_XE TCG_TPM TCG_TIS TCG_CRB
                 VSOCKETS VIRTIO_VSOCKETS
                 NF_TABLES NF_TABLES_INET NFT_CT NFT_FIB_INET NFT_REJECT_INET
                 NFT_LOG NFT_LIMIT NFT_NAT NFT_MASQ NFT_REDIR NFT_COMPAT
                 NF_CONNTRACK_NETBIOS_NS NF_CONNTRACK_TFTP
                 NETFILTER_XT_MARK NETFILTER_XT_MATCH_ADDRTYPE
                 NETFILTER_XT_TARGET_CONNSECMARK NETFILTER_XT_TARGET_LOG
                 NETFILTER_XT_TARGET_MASQUERADE NF_CONNTRACK_SECMARK
                 NF_LOG_ARP NF_LOG_IPV4 NF_LOG_IPV6 NF_LOG_SYSLOG
                 IP_NF_TARGET_REJECT IP6_NF_TARGET_REJECT
                 BRIDGE NET_SCH_HTB NET_CLS_U32 NET_ACT_CSUM
                 KVM KVM_INTEL KVM_AMD
                 SECURITY_YAMA SECURITY_LANDLOCK HARDENED_USERCOPY
                 FORTIFY_SOURCE SLAB_FREELIST_HARDENED SLAB_FREELIST_RANDOM
                 INIT_ON_ALLOC_DEFAULT_ON SECURITY_DMESG_RESTRICT)
verify_config() {
  local config="$1" symbol
  for symbol in "${required_config[@]}"; do
    if ! grep -Eq "^CONFIG_${symbol}=(y|m)$" "$config"; then
      echo "OGC kernel config $config is missing CONFIG_${symbol}" >&2
      return 1
    fi
  done
}

if [ -f "${CACHE_DIR}/ogc.tar" ]; then
  echo "Unpacking the prebuilt OGC kernel from ${CACHE_DIR}/ogc.tar"
  tar -C / -xf "${CACHE_DIR}/ogc.tar"
  release="$(cat /usr/lib/utah/ogc-kernel-release)"
  # modules.dep and friends are in the tarball, but the base kernel this image
  # carries may differ from the one the cache was built on.  Regenerating is
  # cheap and makes the outcome independent of that.
  depmod -a "$release"
  ln -sfn "vmlinuz-${release}" /boot/vmlinuz
  test -s /usr/lib/utah/ogc-kernel-release
  verify_config /usr/lib/utah/ogc-kernel.config
  exit 0
fi

# The pin was written as a `git describe --long` string --
#   v7.1.8-ogc1-0-g86a4e13f16fb876282a12cc7680b3eb73d990e6b
# -- and handed to `git clone --branch`, which takes a ref, not a description.
# No such ref exists, so every gaming build died on
#   fatal: Remote branch v7.1.8-ogc1-0-g86a4... not found in upstream origin
# The tag is the part before the -0-g suffix, and the suffix is the commit it
# pointed at. Both are kept: the tag is what git can clone, and the commit is
# checked afterwards so a moved tag is caught rather than silently built.
# Both lines are tracked together by renovate.json (customManagers). Keep them
# adjacent so Renovate moves the tag and its pinned commit in one update.
OGC_TAG="${OGC_KERNEL_TAG:-v7.3.9-ogc2}"
OGC_COMMIT="${OGC_KERNEL_COMMIT:-108021c9c8854664cea8dc7617c4f23dedcc39b3}"
builddir=/usr/src/utah-ogc

# perl-interpreter, not the `perl` metapackage: the kernel build only runs the
# interpreter, and `perl` drags in perl-CPAN -> perl(Module::Build), which the
# Fedora 44 buildroot only has built against an older libperl than
# Hummingbird's, so dnf could not resolve it and the cache build died there.
toolchain=(bc bison cpio elfutils-libelf-devel flex gcc git make openssl-devel
           pahole perl-interpreter python3 rsync xz zstd)
# Which of those the image did not already have.  The unconditional `dnf remove`
# this used to end with would happily take out git, python3 or perl when they
# were part of the package contract rather than something we pulled in.
absent=()
for pkg in "${toolchain[@]}"; do
  rpm -q "$pkg" >/dev/null 2>&1 || absent+=("$pkg")
done

"$DNF" -y install "${toolchain[@]}"
git clone --depth 1 --branch "$OGC_TAG" https://github.com/OpenGamingCollective/linux.git "$builddir"
pushd "$builddir"
# A tag is mutable. Refuse to build anything other than the commit we pinned.
actual_commit="$(git rev-parse HEAD)"
if [ "$actual_commit" != "$OGC_COMMIT" ]; then
  echo "OGC tag $OGC_TAG resolves to $actual_commit, expected $OGC_COMMIT" >&2
  exit 1
fi
# A shallow clone does not fetch the tag object, so scripts/setlocalversion
# decides the tree is not at a release and appends "+" -- the kernel came out as
# 7.1.8-ogc1+, which reads as a modified tree. It is not: the commit is checked
# against the pin immediately above.
#
# An empty .scmversion was tried for this and did not work; the kernel still
# built as 7.1.8-ogc1+. setlocalversion only appends the plus when the
# LOCALVERSION *environment variable* is unset --
#     elif [ "${LOCALVERSION+set}" != "set" ]; then
# -- so exporting it empty is what actually suppresses it. CONFIG_LOCALVERSION
# in .config is a different thing and still supplies the -ogcN suffix derived
# from OGC_TAG.
export LOCALVERSION=

make defconfig
# Each of these three needs its dependencies enabled too, or olddefconfig drops
# it again without a word:
#
#   SCHED_CLASS_EXT depends on BPF_SYSCALL && BPF_JIT && DEBUG_INFO_BTF
#   DEBUG_INFO_BTF  depends on BPF_SYSCALL, !DEBUG_INFO_REDUCED, pahole >= 1.22,
#                   and on DEBUG_INFO, which is not settable directly -- it is
#                   selected by picking a DWARF format out of a choice whose
#                   default is DEBUG_INFO_NONE
#   ANDROID_BINDERFS depends on ANDROID_BINDER_IPC, which is default n
#
# x86_64 defconfig has none of them, so asking only for the three features got
# all three silently discarded: no sched_ext for the gaming scheduler, and no
# binderfs. Enabling DEBUG_INFO makes the build slower and the tree much larger,
# which is the price of BTF; the kernel that ships is unaffected, since only
# bzImage is installed and modules go through INSTALL_MOD_STRIP=1.
scripts/config --enable BPF_SYSCALL --enable BPF_JIT --enable CGROUP_BPF \
               --disable DEBUG_INFO_NONE \
               --enable DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT \
               --enable DEBUG_INFO_BTF \
               --enable SCHED_CLASS_EXT \
               --enable ANDROID_BINDER_IPC --enable ANDROID_BINDERFS \
               --enable NTSYNC
scripts/config --module OVERLAY_FS --module SQUASHFS --enable SQUASHFS_ZSTD \
               --module EROFS_FS --module BTRFS_FS --enable BLK_DEV_LOOP \
               --enable ISO9660_FS --enable BLK_DEV_DM --module DM_SNAPSHOT \
               --module DM_CRYPT --module CRYPTO_XTS --module FUSE_FS \
               --enable FS_VERITY
# The firmware framebuffer as a KMS device (see required_config above), plus
# the two paravirtual GPUs QEMU offers, so a VM gets a proper display rather
# than the boot framebuffer. Native GPU drivers for real gaming hardware:
# amdgpu (with Display Core) for AMD GPUs and xe for Intel Arc / Battlemage,
# backed by linux-firmware in packages/utah.toml. DRM_NOUVEAU is omitted
# because the nvidia flavors use the proprietary open module.
# DRM_CLIENT_SELECTION and DRM_FBDEV_EMULATION are enabled so drm_fb_helper
# exports drm_fb_helper_set_suspend_unlocked, which the out-of-tree NVIDIA
# kernel module builds against when DRM_TTM_HELPER is selected by amdgpu/xe.
scripts/config --enable SYSFB --enable SYSFB_SIMPLEFB \
               --enable DRM --enable DRM_SIMPLEDRM \
               --module DRM_VIRTIO_GPU --module DRM_BOCHS \
               --module DRM_AMDGPU --enable DRM_AMD_DC --module DRM_XE \
               --enable DRM_CLIENT_SELECTION --enable DRM_FBDEV_EMULATION
# GNOME's Flatpak sandbox needs unprivileged user namespaces, and Tailscale
# needs the TUN device. x86_64_defconfig leaves both off in the OGC kernel.
scripts/config --enable NAMESPACES --enable USER_NS --module TUN
# The testsuite drives key combos through /dev/uinput, and x86_64_defconfig
# leaves that off too: without it the guest has no uinput device even after
# `modprobe uinput`, and every uinput step errors (#741, smoke-b "Settings
# closes cleanly via Ctrl+Q" on the gaming flavors). Module, as Fedora ships
# it (CONFIG_INPUT_UINPUT=m); the harness modprobes it before use.
scripts/config --module INPUT_UINPUT
# The TPM: x86_64_defconfig has no TPM driver, so on the OGC kernel a machine's
# TPM 2.0 was invisible. gnome-setup then saw no TPM and asked for a disk
# passphrase instead of binding the root to it, and an install made on another
# kernel could not unlock with TPM2 (hanthor/utah run 45742479307, both
# gaming flavors). Built in, as Fedora ships them, so the initrd's
# systemd-cryptsetup finds /dev/tpmrm0 without loading a module: TIS for
# discrete and firmware TPMs (and QEMU's tpm-tis), CRB for Intel PTT and
# AMD fTPM.
scripts/config --enable TCG_TPM --enable TCG_TIS --enable TCG_CRB --enable HW_RANDOM_TPM
# AF_VSOCK over virtio, the guest side of QEMU's vhost-vsock-pci: the E2E
# harnesses log in to the live session over vsock with a per-run key (#1508),
# and systemd's ssh generator only listens there when the kernel has it.
# x86_64_defconfig has neither, so both gaming legs of Post-Testing E2E failed
# "no SSH from the live ISO" (run 45858480299) while main and nvidia, on the
# Fedora kernel, passed. Built in, as Fedora ships them.
scripts/config --enable VSOCKETS --enable VIRTIO_VSOCKETS
# The firewall (see required_config). Modules, as Fedora ships them; the kernel
# loads each one when a rule first uses it. NFT_FIB_INET is firewalld's IPv6
# reverse-path filter and needs both per-family halves. NFT_REJECT_INET has no
# prompt and follows NFT_REJECT. NFT_COMPAT carries the xt matches that iptables
# rules use. NF_CONNTRACK_NETBIOS_NS is the helper of the samba-client service
# in the default lax zone: without it firewalld cannot apply that zone.
scripts/config --module NF_TABLES --enable NF_TABLES_INET \
               --module NFT_CT --module NFT_FIB_IPV4 --module NFT_FIB_IPV6 \
               --module NFT_FIB_INET --module NFT_REJECT \
               --module NFT_LOG --module NFT_LIMIT --module NFT_NAT \
               --module NFT_MASQ --module NFT_REDIR --module NFT_COMPAT \
               --module NF_CONNTRACK_NETBIOS_NS
# The tftp helper, which libvirt's firewalld zone asks for through its tftp
# service: without it VM networking cannot join the zone (#2454). Kconfig only
# offers it under NETFILTER_ADVANCED, which the defconfig turns off. Turning
# that on also drops the `default ... if NETFILTER_ADVANCED=n` of the options
# below, so they are named to keep them, and NF_CT_PROTO_SCTP, which would
# newly default on, stays off.
scripts/config --enable NETFILTER_ADVANCED --module NF_CONNTRACK_TFTP \
               --module NETFILTER_XT_MARK --module NETFILTER_XT_MATCH_ADDRTYPE \
               --enable NETFILTER_XT_TARGET_CONNSECMARK \
               --module NETFILTER_XT_TARGET_LOG \
               --module NETFILTER_XT_TARGET_MASQUERADE \
               --enable NF_CONNTRACK_SECMARK --module NF_LOG_ARP \
               --module NF_LOG_IPV4 --module NF_LOG_IPV6 --module NF_LOG_SYSLOG \
               --module IP_NF_TARGET_REJECT --module IP6_NF_TARGET_REJECT \
               --disable NF_CT_PROTO_SCTP
# libvirt's default NAT network is a Linux bridge, which the defconfig also
# omits: without it the network cannot start, whatever its firewall zone.
scripts/config --module BRIDGE
# Its nftables backend also adds a tc rule on that bridge that fixes DHCP
# checksums (an htb qdisc, a u32 filter, a csum action), and the network does
# not start if tc fails.
scripts/config --module NET_SCH_HTB --module NET_CLS_U32 --module NET_ACT_CSUM
# KVM, for hardware-accelerated virtual machines: without it there is no
# /dev/kvm and QEMU falls back to software emulation. Modules, as Fedora ships
# them.
scripts/config --module KVM --module KVM_INTEL --module KVM_AMD
# Swap is a /var/swap/swapfile fronted by zswap, as on Dakota (#1224):
# kargs.d/20-zswap.toml sets zswap.enabled=1 zswap.compressor=zstd on every
# image, and x86_64_defconfig has neither, so the kargs would be ignored and
# the swapfile would run uncompressed. Both built in: zswap initialises before
# the initramfs could load a zstd module, and regenerate-initramfs.sh only has
# to carry zstd when it is modular.
scripts/config --enable ZSMALLOC --enable ZSWAP --enable CRYPTO_ZSTD
# The V4L2 core for v4l2loopback (see required_config). VIDEO_DEV sits inside
# `if MEDIA_SUPPORT`, in a menu that MEDIA_SUPPORT_FILTER (on by default
# without EXPERT) hides, so it takes its default -- which is on only when a
# media class such as MEDIA_CAMERA_SUPPORT is chosen. These are the values
# Fedora's own f44 x86_64 config carries: MEDIA_SUPPORT=m, MEDIA_SUPPORT_FILTER
# =y, MEDIA_CAMERA_SUPPORT=y, VIDEO_DEV=m. verify_config below checks the
# outcome before anything is compiled.
scripts/config --module MEDIA_SUPPORT --enable MEDIA_CAMERA_SUPPORT \
               --module VIDEO_DEV
# Kernel hardening parity with the Fedora kernel on the other flavors (#2451):
# x86_64_defconfig leaves these off, though it already enables SECURITY=y and
# includes landlock and yama in the default CONFIG_LSM list.
scripts/config --enable SECURITY_YAMA --enable SECURITY_LANDLOCK \
               --enable HARDENED_USERCOPY --enable FORTIFY_SOURCE \
               --enable SLAB_FREELIST_HARDENED --enable SLAB_FREELIST_RANDOM \
               --enable INIT_ON_ALLOC_DEFAULT_ON --enable SECURITY_DMESG_RESTRICT
if [[ "$OGC_TAG" == *-* ]]; then
  ogc_localversion="-${OGC_TAG#*-}"
else
  ogc_localversion="-ogc"
fi
# x86_64_defconfig sets WERROR=y, which also makes resolve_btfids warnings
# fatal. Built-in i915 and modular xe share Intel display trace types, so
# xe.ko fails on "multiple IDs found" (#2453).
scripts/config --disable WERROR
scripts/config --set-str LOCALVERSION "$ogc_localversion" --disable LOCALVERSION_AUTO
make olddefconfig

# Check the config the moment it is settled, not after the compile. The build
# below takes about half an hour, and these options are the only reason this
# kernel exists rather than Fedora's -- discovering afterwards that one of them
# is missing wastes the whole run. `scripts/config --enable` writes the line
# whether or not the option is reachable; olddefconfig is what decides.
require_config() {
  if ! grep -Eq "$1" .config; then
    echo "OGC kernel: olddefconfig dropped $2. Related settings:" >&2
    grep -E "^# ?CONFIG_(SCHED_CLASS_EXT|NTSYNC|ANDROID_BINDER|DEBUG_INFO|BPF_SYSCALL|BPF_JIT)" .config >&2 || true
    grep -E "^CONFIG_(SCHED_CLASS_EXT|NTSYNC|ANDROID_BINDER|DEBUG_INFO|BPF_SYSCALL|BPF_JIT)" .config >&2 || true
    exit 1
  fi
}
require_config '^CONFIG_SCHED_CLASS_EXT=y$' CONFIG_SCHED_CLASS_EXT
require_config '^CONFIG_NTSYNC=(y|m)$' CONFIG_NTSYNC
require_config '^CONFIG_ANDROID_BINDERFS=y$' CONFIG_ANDROID_BINDERFS
require_config '^CONFIG_DRM_SIMPLEDRM=y$' CONFIG_DRM_SIMPLEDRM
require_config '^CONFIG_DRM_AMDGPU=(y|m)$' CONFIG_DRM_AMDGPU
require_config '^CONFIG_DRM_AMD_DC=y$' CONFIG_DRM_AMD_DC
require_config '^CONFIG_DRM_XE=(y|m)$' CONFIG_DRM_XE
require_config '^CONFIG_DRM_FBDEV_EMULATION=y$' CONFIG_DRM_FBDEV_EMULATION
require_config '^CONFIG_INPUT_UINPUT=(y|m)$' CONFIG_INPUT_UINPUT
require_config '^CONFIG_ZSWAP=y$' CONFIG_ZSWAP
require_config '^CONFIG_CRYPTO_ZSTD=y$' CONFIG_CRYPTO_ZSTD
verify_config .config

make modules_prepare
make -j"$(nproc)" bzImage modules
release="$(make -s kernelrelease)"
make modules_install INSTALL_MOD_PATH=/usr INSTALL_MOD_STRIP=1
install -Dm0644 arch/x86/boot/bzImage "/boot/vmlinuz-${release}"
ln -sfn "vmlinuz-${release}" /boot/vmlinuz
install -Dm0644 .config "/usr/lib/modules/${release}/config"
# Preserve the minimal external-module build tree.  NVIDIA's open module is
# compiled against this exact tree for the nvidia-gaming flavor.
kernel_build="/usr/src/linux-${release}"
install -d "$kernel_build/arch"
cp -a Makefile Module.symvers .config include scripts "$kernel_build/"
# arch/x86 needs its own copy, into an arch/ that exists. Listing it beside the
# others put it at $kernel_build/x86, because cp names the destination after the
# last path component when the parent is absent -- so arch/x86/Makefile was not
# there, and the NVIDIA module build against this tree died on
#   No rule to make target /usr/src/linux-.../arch/x86/Makefile
cp -a arch/x86 "$kernel_build/arch/"
# objtool is run for external modules whenever CONFIG_OBJTOOL is set, and it
# lives outside every directory copied above.
if grep -qx "CONFIG_OBJTOOL=y" .config; then
  install -d "$kernel_build/tools/objtool"
  cp -a tools/objtool/. "$kernel_build/tools/objtool/"
fi
# An incomplete tree does not fail here, it fails later inside an unrelated
# module build, as a missing path with no hint of which copy left it out.
for need in Makefile Module.symvers .config arch/x86/Makefile include scripts; do
  test -e "$kernel_build/$need" || {
    echo "OGC external-module build tree is missing $need" >&2
    find "$kernel_build" -maxdepth 2 >&2
    exit 1
  }
done
ln -sfn "$kernel_build" "/usr/lib/modules/${release}/build"
depmod -a "$release"
install -Dm0644 .config /usr/lib/utah/ogc-kernel.config
printf '%s\n' "$release" >/usr/lib/utah/ogc-kernel-release
popd
rm -rf "$builddir"

# Everything the cache image needs to hand a later build, in one archive so no
# caller has to know the release string or which paths a kernel install touches.
if [ -n "${UTAH_KERNEL_CACHE_OUT:-}" ]; then
  tar -C / -cf "${UTAH_KERNEL_CACHE_OUT}" \
    "boot/vmlinuz-${release}" \
    "usr/lib/modules/${release}" \
    "usr/src/linux-${release}" \
    usr/lib/utah/ogc-kernel.config \
    usr/lib/utah/ogc-kernel-release
fi

if [ "${#absent[@]}" -gt 0 ]; then
  "$DNF" -y remove "${absent[@]}"
fi
"$DNF" clean all
# The same three, re-checked against what was actually installed. These cannot
# fail once the pre-build check passes, which is the point: a failure here would
# mean the config that shipped is not the config that was built.
test -s /usr/lib/utah/ogc-kernel-release
verify_config /usr/lib/utah/ogc-kernel.config
