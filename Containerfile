ARG BASE_IMAGE=quay.io/hummingbird-community/os-minimal:latest@sha256:42d31a2cb38d2a42ef5e5647ba357262582132eb8b8da131d93e7e9f2153539f
# The package factory publishes a complete, digest-addressable RPM repository.
# Keep this pin in Utah so an image build is reproducible and can be reviewed
# against the exact package set it consumes.
ARG PACKAGE_IMAGE=ghcr.io/projectbluefin/utah-packages
ARG PACKAGE_IMAGE_SHA=sha256:c32d65fa490365fcda948ed059fcf7f1bb6c6f3ccc7425da0ece551c6f9a6128
# CI keeps PACKAGE_IMAGE_SHA pinned. PACKAGE_IMAGE_REF supports a local image
# in containers-storage, where no registry digest is available.
ARG PACKAGE_IMAGE_REF=${PACKAGE_IMAGE}@${PACKAGE_IMAGE_SHA}
ARG COMMON_IMAGE=ghcr.io/projectbluefin/common
ARG COMMON_IMAGE_SHA=sha256:97a84cc3c2e3d77e3afa73d9196f707092fcc259b0e62106f0569e28ffe94838
ARG COMMON_IMAGE_REF=${COMMON_IMAGE}@${COMMON_IMAGE_SHA}
ARG BREW_IMAGE=ghcr.io/ublue-os/brew
ARG BREW_IMAGE_SHA=sha256:4f76d1863640cfadda2a9ac44a7617b44df2422f68e3c2309e6b212676307ff6
# Bluefin wallpapers, taken straight from the artwork repository's own image
# rather than only through Common's pin of it, so wallpaper freshness does not
# wait on a Common release. It is the multi-arch index digest: the contents are
# architecture-independent. Renovate keeps it current like the pins above.
ARG WALLPAPERS_IMAGE=ghcr.io/projectbluefin/bluefin-wallpapers-gnome
ARG WALLPAPERS_IMAGE_SHA=sha256:ec191cf5f13b82c988e4cd24adccb21c534deea5e9cbf7df6c6e491d073f9e34
# Generic shell for the throwaway artwork stage: Red Hat Hardened Images'
# signed core-runtime builder (bash, curl, coreutils, dnf), pinned to its
# multi-arch index digest. CI verifies the signature against Red Hat's key
# (`just verify-rhhi-signatures`); Renovate bumps it like the pins above.
ARG ARTWORK_BUILDER_IMAGE=registry.access.redhat.com/hi/core-runtime:latest-builder@sha256:2229558ba86daff9148f4175ef164de2f86d5a28a18cc6a9564d5b4ff8755621

FROM ${COMMON_IMAGE_REF} AS common
FROM ${BREW_IMAGE}@${BREW_IMAGE_SHA} AS brew
FROM ${WALLPAPERS_IMAGE}@${WALLPAPERS_IMAGE_SHA} AS wallpapers
FROM ${PACKAGE_IMAGE_REF} AS packages

# v4l2loopback for the distribution kernel (#291). It is compiled here rather
# than in the image so that kernel-devel, which it needs and nothing else in
# the image does, never enters a layer that ships. Fedora 44 is enabled for
# the same reason and on the same terms as in Containerfile.kernel: to resolve
# kernel-devel's build dependencies, in a stage that is thrown away. Only the
# module and v4l2loopback-ctl are copied out, under /out.
FROM ${BASE_IMAGE} AS v4l2loopback
COPY packages/hummingbird.repo packages/fedora-44.repo /etc/yum.repos.d/
COPY packages/RPM-GPG-KEY-redhat-release-2 packages/RPM-GPG-KEY-fedora-44-primary /etc/pki/rpm-gpg/
COPY scripts/install-v4l2loopback.sh /usr/local/libexec/utah-install-v4l2loopback
RUN /usr/local/libexec/utah-install-v4l2loopback base /out

# Artwork from projectbluefin/artwork, prepared in a stage that is thrown away
# so neither the fetch tooling nor the unprocessed sources reach a layer.
#  - /out/overlay is applied to / after Common's files, so it wins. Its
#    wallpapers get the same normalization Common applies to the same image
#    (flat files into backgrounds/bluefin, ~/.local/share rewritten to
#    /usr/share), and the build fails if a path the XML names is missing.
#    Common's own copy is older whenever its pin lags this one; files it has
#    that this image lacks (bluefin-hidamari.webm) are untouched.
#  - ublue-logo-symbolic.svg is the command-menu icon (the icon name is part of
#    the desktop contract; the art is artwork's Utahraptor menu logo).
#  - /out/branding/bluefin-logo-dark.svg is the source for the GDM greeter logo,
#    which configure-branding.sh renders after the package transaction because
#    nothing in this stage can rasterize an SVG.
#  - img-logo-icon{,-dark,-text,-text-dark}.svg are the os-release LOGO icon
#    and the variants Settings looks up beside it: the light and dark Bluefin
#    wordmarks, as Dakota's common.bst installs them (#1266).
# Sources other than the wallpaper image are commit-pinned with sha256 in
# config/artwork.lock and verified by scripts/fetch-artwork.sh.
# The builder image runs as UID 65532 and has no awk, which fetch-artwork.sh
# reads the lock with, so the stage runs as root and installs gawk first.
FROM ${ARTWORK_BUILDER_IMAGE} AS artwork
USER 0
COPY scripts/fetch-artwork.sh /artwork/scripts/fetch-artwork.sh
COPY config/artwork.lock /artwork/config/artwork.lock
COPY --from=wallpapers / /wallpapers
RUN set -eu; \
    dnf -y -q install --setopt=install_weak_deps=False gawk; \
    bg=/out/overlay/usr/share/backgrounds/bluefin; \
    props=/out/overlay/usr/share/gnome-background-properties; \
    install -d "$bg" "$props"; \
    for f in /wallpapers/*.jxl /wallpapers/*.svg /wallpapers/*.xml; do install -Dm0644 "$f" "$bg/${f##*/}"; done; \
    for f in /wallpapers/gnome-background-properties/*.xml; do install -Dm0644 "$f" "$props/${f##*/}"; done; \
    sed -i 's|~/\.local/share|/usr/share|g' "$bg"/*.xml "$props"/*.xml; \
    if grep -l '~' "$bg"/*.xml "$props"/*.xml; then echo "wallpaper XML still names a home path" >&2; exit 1; fi; \
    grep -hoE '/usr/share/backgrounds/bluefin/[^<]+' "$bg"/*.xml "$props"/*.xml | sort -u | \
    while read -r p; do [ -f "/out/overlay$p" ] || { echo "wallpaper XML names missing file $p" >&2; exit 1; }; done; \
    /artwork/scripts/fetch-artwork.sh assets/vector/icons/logo-menu/logo-utahraptor-menu.svg \
      /out/overlay/usr/share/icons/hicolor/scalable/actions/ublue-logo-symbolic.svg; \
    /artwork/scripts/fetch-artwork.sh assets/vector/logos/bluefin/bluefin-logo-dark.svg \
      /out/branding/bluefin-logo-dark.svg; \
    pix=/out/overlay/usr/share/pixmaps; \
    /artwork/scripts/fetch-artwork.sh assets/vector/logos/bluefin/bluefin-logo-light.svg \
      "$pix/img-logo-icon.svg"; \
    install -m0644 "$pix/img-logo-icon.svg" "$pix/img-logo-icon-text.svg"; \
    install -m0644 /out/branding/bluefin-logo-dark.svg "$pix/img-logo-icon-dark.svg"; \
    install -m0644 /out/branding/bluefin-logo-dark.svg "$pix/img-logo-icon-text-dark.svg"

# Stage source origins without committing their COPY mtimes to the runtime image.
FROM scratch AS inputs
COPY docs/agent /usr/share/utah/agent
COPY Containerfile /usr/share/utah/agent/build-source.Containerfile
COPY .gitmodules /usr/share/utah/agent/gitmodules
COPY config/flavors.json /usr/share/utah/agent/flavors.json
COPY scripts/build-gnome-extensions.sh /usr/share/utah/agent/build-gnome-extensions.sh.txt
COPY packages/base.toml packages/utah.toml contracts/bluefin-desktop.toml /usr/share/utah/
COPY packages/hummingbird.repo packages/nvidia-container.repo packages/utah-packages.repo /etc/yum.repos.d/
COPY packages/RPM-GPG-KEY-redhat-release-2 /etc/pki/rpm-gpg/
COPY scripts/install-packages.py \
     scripts/verify-rpm-contract.py \
     scripts/build-gnome-extensions.sh \
     scripts/install-ogc-kernel.sh \
     scripts/install-nvidia.sh \
     scripts/clean-stage.sh \
     scripts/pin-build-mtimes.py \
     scripts/configure-services.sh \
     scripts/configure-branding.sh \
     scripts/verify-desktop-contract.py \
     scripts/verify-gnome-extensions.py \
     scripts/verify-no-build-toolchain.sh \
     scripts/mirror-shim.sh \
     scripts/verify-efi-chain.sh \
     scripts/fix-home-labels.sh \
     scripts/sync-selinux-store.sh \
     scripts/relocate-selinux-store.sh \
     scripts/regenerate-initramfs.sh \
     iso/scripts/live-kernel.py \
     scripts/install-v4l2loopback.sh \
     scripts/secure-boot.sh \
     scripts/verify-module-signatures.sh \
     /tmp/utah-scripts/
COPY --from=common /system_files/shared /tmp/utah-common
COPY --from=common /system_files/bluefin /tmp/utah-bluefin
COPY --from=brew /system_files /tmp/utah-brew
COPY --from=artwork /out/overlay /tmp/utah-artwork
COPY system_files/shared /tmp/utah-local
COPY system_files/lockdown /tmp/utah-lockdown
COPY system_files/nvidia /tmp/utah-nvidia

FROM ${BASE_IMAGE}

# RPM 6 uses SOURCE_DATE_EPOCH for INSTALLTIME and INSTALLTID. It must be
# available before the first transaction, not only for final font cleanup.
# Canonical build recipes pass a fixed epoch derived from the latest commit
# affecting build input paths; documentation-only pushes keep the cache key.
# They also enable guarded tar timestamp rewriting for generated whiteouts:
# the per-layer normalizer rejects an epoch older than any RPM payload before
# export, so unchanged packaged Python source/bytecode timestamps survive.
# Direct builds retain the legacy fallback unless their caller supplies args.
# ARG, not ENV: every RUN in this stage already sees it, and an ENV would
# persist in the image config and leak the epoch into the install medium,
# every `podman run`, and any downstream FROM.
ARG SOURCE_DATE_EPOCH=1704067200
ARG UTAH_REWRITE_TIMESTAMPS=0


# Layer discipline, because it is where the build time goes.
#
# Every instruction below commits a layer, and committing a layer means walking
# the whole root filesystem to produce the diff. On the hosted runner that is
# about ten seconds per layer before the package transaction and forty seconds
# per layer after it, when /usr is several gigabytes. The eighteen one-file
# COPYs this used to open with cost three minutes on their own, for a few
# kilobytes of scripts. So sources are copied in as few instructions as the
# distinct origins allow, and small RUN steps are folded into their neighbours.
#
# The per-image build arguments (name, flavor, version, commit) are declared
# late, immediately before the first step that reads them, and the labels
# that quote them come last. A build argument is part of the cache key of
# every RUN declared after it, whether that RUN uses it or not -- so with
# VERSION declared at the top, the package transaction missed the registry
# layer cache on every commit, since VERSION carries the date and the commit.
# Declared here, nothing above the branding step ever sees them.

# Manifests, the desktop contract, and the repository definitions the package
# transaction reads. These, the pinned package image and the install script
# are the whole input to the expensive layer, so everything else waits its
# turn below them.
# utah-packages.repo carries a `# factory-pin:` stamp mirroring
# PACKAGE_IMAGE_SHA. It is the transaction's cache key for the factory: the
# ARG change alone does not bust the layer on CI's buildah (#371).
# Hummingbird signs its RPMs with Red Hat's release key 2 (fd431d51); the key
# lets packages/hummingbird.repo run with gpgcheck=1 here and in the live ISO
# build on top of this image.
# The package image is an RPM repository, not a runtime dependency. It is
# bind mounted into the two RUN steps that install from it and never copied
# into a layer: a COPY used to put the whole ~4 GB repository at
# /etc/utah-packages, nothing ever removed it, and it was two thirds of every
# published image and of every live ISO, whose squashfs holds the image (#128).
# Reproducibility still comes from the digest-pinned `packages` stage, which is
# the only source the package transaction can see -- that is what the old
# comment meant by "does not depend on a mutable Pages mirror." The mount is a
# BuildKit RUN --mount, so it costs no layer and leaves nothing on disk.
# One layer for all of Utah's scripts. They are staged under /tmp and installed
# by name in the RUN below, because a multi-source COPY cannot rename and
# every downstream path expects the utah- prefix.
# Common publishes Bluefin artwork, desktop defaults, Brewfiles, and setup
# hooks in a separate profile from its shared system files. Both are required:
# copying only /system_files/shared leaves a functional GNOME desktop that is
# still visibly Hummingbird and has no default Flatpak set.


# Neutral login-screen artwork, Bluefin-LTS style (#378). generic-logos provides
# the same paths fedora-logos does, so system-logos dependents (gdm) stay
# satisfied; the transaction then erases the files while keeping the rpmdb
# record, which leaves GDM with no Fedora mark at all. Fedora repositories are
# never enabled at runtime, so the noarch data RPM comes from the release
# mirror directly: the signed build (kojipkgs ships the same payload unsigned),
# pinned and checksummed like uupd. URL and digest move together by hand; the
# RPM changes about yearly.
ARG GENERIC_LOGOS_URL=https://download.fedoraproject.org/pub/fedora/linux/releases/44/Everything/x86_64/os/Packages/g/generic-logos-18.0.0-27.fc44.noarch.rpm
ARG GENERIC_LOGOS_SHA256=2f9247f480788ef5cea4bc9f872bc5653ae0578fb7bec045f8b807cacc50699e
# Artwork's wallpapers and command-menu icon overlay Common's files, so they
# win; the `artwork` stage above says why and what it checks.
# Utah's ujust overrides ship as `90-distro.just`, the optional file Common's
# `00-entry.just` imports ahead of `00-common.just` (projectbluefin/common#1825).
# Common's entry and recipe files stay where Common puts them: renaming
# `00-entry.just` onto `00-common.just` makes it import itself, and every
# `ujust` call then fails with a circular-import error (#1979). On `just`
# >= 1.56 the shallower import wins duplicate resolution, so Utah's
# recipes override Common's. Earlier `just` releases deduplicated the shared
# AST to the deeper import and Common's recipes silently shadowed ours
# (issue #449). The `just` >= 1.56 floor and this layout are enforced by
# tests/test_ujust_overrides.py.
RUN --mount=type=bind,from=inputs,source=/,target=/tmp/utah-inputs,ro \
    cp -a /tmp/utah-inputs/usr/. /usr/ && \
    cp -a /tmp/utah-inputs/etc/. /etc/ && \
    for pair in install-packages.py:utah-install-packages \
                verify-rpm-contract.py:utah-verify-rpm-contract \
                build-gnome-extensions.sh:utah-build-gnome-extensions \
                install-ogc-kernel.sh:utah-install-ogc-kernel \
                install-nvidia.sh:utah-install-nvidia \
                clean-stage.sh:utah-clean-stage \
                pin-build-mtimes.py:utah-pin-build-mtimes \
                configure-services.sh:utah-configure-services \
                configure-branding.sh:utah-configure-branding \
                verify-desktop-contract.py:utah-verify-desktop-contract \
                verify-gnome-extensions.py:utah-verify-gnome-extensions \
                verify-no-build-toolchain.sh:utah-verify-no-build-toolchain \
                mirror-shim.sh:utah-mirror-shim \
                verify-efi-chain.sh:utah-verify-efi-chain \
                fix-home-labels.sh:utah-fix-home-labels \
                sync-selinux-store.sh:utah-sync-selinux-store \
                relocate-selinux-store.sh:utah-relocate-selinux-store \
                regenerate-initramfs.sh:utah-regenerate-initramfs \
                live-kernel.py:utah-live-kernel \
                install-v4l2loopback.sh:utah-install-v4l2loopback \
                verify-module-signatures.sh:utah-verify-module-signatures; do \
      install -Dm 0755 "/tmp/utah-inputs/tmp/utah-scripts/${pair%%:*}" "/usr/local/libexec/${pair##*:}" || exit 1; \
    done && \
    install -Dm 0755 /tmp/utah-inputs/tmp/utah-scripts/secure-boot.sh /usr/libexec/utah-secure-boot && \
    cp -a /tmp/utah-inputs/tmp/utah-common/. / && \
    cp -a /tmp/utah-inputs/tmp/utah-bluefin/. / && \
    cp -a /tmp/utah-inputs/tmp/utah-brew/. / && \
    cp -a /tmp/utah-inputs/tmp/utah-artwork/. / && \
    cp -a /tmp/utah-inputs/tmp/utah-local/. / && \
    rm -rf /tmp/utah-scripts /tmp/utah-common /tmp/utah-bluefin /tmp/utah-brew /tmp/utah-artwork /tmp/utah-local /tmp/utah-lockdown && \
    curl -fsSL --retry 5 --retry-all-errors "${GENERIC_LOGOS_URL}" -o /tmp/generic-logos.rpm && \
    echo "${GENERIC_LOGOS_SHA256}  /tmp/generic-logos.rpm" | sha256sum --check --strict && \
    /usr/local/libexec/utah-pin-build-mtimes

# This first check covers the flavor-independent contract only, which is why it
# pins IMAGE_FLAVOR=main. verify-rpm-contract.py reads IMAGE_FLAVOR from the
# environment, and the build sets it, so without this the nvidia flavors
# asserted here that nvidia-driver, nvidia-driver-cuda and
# nvidia-container-toolkit were installed -- several steps before
# utah-install-nvidia runs. The flavor-aware assertion is the second call,
# after the NVIDIA and OGC step.
#
# Utah keeps Bluefin's user-facing package contract.  Hummingbird supplies the
# bootable base; the pinned Utah package repository and Hummingbird's own
# repository supply the desktop and the rest.  Fedora repositories are never
# enabled at runtime -- they are bootstrap material for the package factory's
# buildroot, not a source of installed packages.
# A missing package is a build failure: silently skipping one would make parity
# claims meaningless.  The only exceptions are the packages listed under
# [unavailable] in packages/utah.toml, each of which carries a tracking issue.
#
# The package lists live in the manifests, not here.  When they were spelled
# out in this RUN as well, the two copies drifted and the contract check was
# asserting a different set than the install had asked for.
# Hummingbird's repository is not pinned: it is a rolling distribution and
# Utah takes its packages as they publish. But nothing in this layer's cache
# key moved when they did -- the manifests, the repo files and the factory
# stamp all stay put -- so the registry layer cache served the same
# transaction night after night, and new Hummingbird RPMs reached testing only
# when a base-image bump happened to bust it. `just build-ghcr` passes the UTC
# day of the repository's repomd <revision> (a publish timestamp), so the
# transaction picks up new Hummingbird packages once a day and same-day builds
# still share the cached layer. Local builds leave it unset.
# Each layer that changes the RPM database gives it a different timestamp
# below SOURCE_DATE_EPOCH; otherwise same-size SQLite changes can be lost.
ARG HUMMINGBIRD_REPO_DAY=unset
RUN --mount=type=bind,from=packages,source=/repository,target=/etc/utah-packages,ro \
    echo "Hummingbird repository day: ${HUMMINGBIRD_REPO_DAY}" && \
    # dracut's crypt generator exits 2 on crypttab-less boots: with no
    # /etc/crypttab it takes a bare top-level 'return 0', which bash
    # rejects outside a function (exit 2, logged as a failed generator).
    # An empty crypttab parses to zero entries and exits 0; the installer
    # overwrites it on LUKS installs. Seeded first in the transaction so
    # any dracut run (kernel install here, initramfs regeneration later)
    # picks it up into the initramfs (#590). NOTE: HUMMINGBIRD_REPO_DAY
    # must stay directly above this RUN, so the rationale lives here, not
    # above it (tests/test_hummingbird_repo_day.py).
    : > /etc/crypttab && \
    /usr/local/libexec/utah-install-packages \
      /usr/share/utah/base.toml /usr/share/utah/utah.toml && \
    DNF="$(command -v dnf5 || command -v dnf)" && \
    # The pinned kernel cache base (os-minimal 7ab39d8) still carries ostree
    # 2026.4, which drops staged updates once the /boot automount idles out
    # (bootc-dev/bootc#2622, #1853). Hummingbird now publishes ostree >= 2026.7
    # (2026.8), so upgrade ostree and ostree-libs directly from Hummingbird
    # instead of taking the factory build or regressing to the base's 2026.4.
    # Drop the upgrade once BASE_IMAGE ships ostree >= 2026.7; keep the version
    # guard so a repo or base regression cannot silently leave 2026.4 behind.
    "$DNF" -y --repo=public-hummingbird-x86_64-rpms --best upgrade \
      ostree ostree-libs && \
    OSTREE_VER="$(rpm -q --qf '%{VERSION}' ostree)" && \
    printf '%s\n' 2026.7 "$OSTREE_VER" | sort -VC && \
    # The kernel cache base can carry older policy while the package
    # transaction gets newer systemd through its split subpackages (#2308).
    # Update the base policy from Hummingbird before rebuilding Utah's labels
    # and adding Utah's local modules. The RPM writes its modules to
    # /var/lib/selinux, not Hummingbird's /usr/lib/selinux store, so copy
    # them into the store or every rebuild keeps the old policy (#2313).
    "$DNF" -y --repo=public-hummingbird-x86_64-rpms --best upgrade \
      selinux-policy selinux-policy-targeted && \
    /usr/local/libexec/utah-sync-selinux-store && \
    IMAGE_FLAVOR=main /usr/local/libexec/utah-verify-rpm-contract \
      /usr/share/utah/base.toml /usr/share/utah/utah.toml && \
    # The SELinux module store moves from Hummingbird's read-only
    # /usr/lib/selinux to /etc/selinux so setsebool -P, semanage and semodule
    # work on a booted system (#551). It runs before the home-label rebuild
    # below so the rebuilt policy lands in the store's final location.
    /usr/local/libexec/utah-relocate-selinux-store && \
    /usr/local/libexec/utah-fix-home-labels && \
    "$DNF" clean all && rm -rf /var/cache/libdnf5 /var/cache/dnf && \
    rm -f /usr/lib/sysimage/libdnf5/transaction_history.sqlite \
          /usr/lib/sysimage/libdnf5/transaction_history.sqlite-shm \
          /usr/lib/sysimage/libdnf5/transaction_history.sqlite-wal \
          /var/log/dnf5.log* /var/cache/ibus/bus/registry \
          /var/cache/ldconfig/aux-cache \
          /var/cache/swcatalog/cache/C-local-metainfo.xb && \
    : > /etc/machine-id && \
    rm -f /var/lib/systemd/random-seed && \
    UTAH_RPMDB_EPOCH_OFFSET=1 /usr/local/libexec/utah-pin-build-mtimes

# Per-image arguments. Nothing above this line may read them; see the note on
# layer discipline at the top.
# Re-declared without a default so the provenance label at the end can read
# the global pin's value: a global ARG is only in scope for FROM lines, and
# without this the label baked empty (#371 follow-up).
ARG PACKAGE_IMAGE_SHA
ARG BASE_IMAGE
ARG PACKAGE_IMAGE_REF
ARG COMMON_IMAGE
ARG COMMON_IMAGE_SHA
ARG BREW_IMAGE
ARG BREW_IMAGE_SHA
ARG WALLPAPERS_IMAGE
ARG WALLPAPERS_IMAGE_SHA
ARG IMAGE_NAME=utah
# Canonical OS identity, distinct from the repository name a flavor publishes
# under. Always utah; never flavored.
ARG IMAGE_ID=utah
ARG IMAGE_FLAVOR=main
# Off by default. `true` is accepted for main only: it adds lockdown=integrity,
# omits the unsigned v4l2loopback module, and fails the build on any unsigned
# module.
ARG KERNEL_LOCKDOWN=false
ARG IMAGE_VENDOR=projectbluefin
ARG VERSION=testing
ARG SHA_HEAD_SHORT=unknown
ARG SHA_HEAD
ARG IMAGE_CREATED
ARG GNOME_EXTENSION_PROVENANCE
# Production images keep SSH closed; local VM diagnostics can opt in with
# ENABLE_SSHD=1, following tunaOS's debug-image convention.
ARG ENABLE_SSHD=0
# This pinned release is bumped by hand: no Renovate manager tracks it.
# The version follows Dakota's elements/bluefin/uupd.bst (its x86_64 source),
# so bump it when Dakota does. UUPD_SHA256 is the x86_64 tarball digest from
# the release's published uupd_<version>_checksums.txt; a mutable download
# that executed in the image is otherwise unverified. Change both together.
ARG UUPD_VERSION=v1.6.0
ARG UUPD_SHA256=4d94be4db29b4fb939af054560b8cbfc6de5af1781c2acb154ca34a793ba57f3
# The units, uupd-manual.service, the polkit rule and /etc/uupd/config.json
# are Dakota's (elements/bluefin/uupd.bst), installed by the factory's
# dakota-config-uupd package; only the binary is downloaded here.

# Hummingbird defaults to a server preset that disables unlisted services;
# Utah's presets enable them instead, as Dakota does (#1233).
# configure-services is the Utah equivalent of bluefin-lts's 40-services.sh:
# it applies the desktop service policy, login defaults, update policy, and
# removes the extension build toolchain before the final cleanup.
#
# The shim mirroring and the EFI chain guard at the end belong to the same
# step. The guard fails the build when shim has no packaged GRUB with a
# matching prefix beside it: that shipped once, and only the post-testing
# install e2e noticed, three days later (scripts/verify-efi-chain.sh).
#
# The shim mirroring at the end belongs to the same step: it was a layer of its
# own and cost forty seconds to commit a few megabytes. It lives in
# scripts/mirror-shim.sh rather than inline, because as a bare && chain a
# failure printed nothing at all -- see the comment at the top of that script.
#
# Utah's SELinux policy modules load here, before the desktop contract that
# lists them under [selinux]. The store was relocated to /etc/selinux above
# (#551), so the modules land there and ship as image /etc. -n: no reload,
# the build has no selinuxfs. utah_bootc_probe dontaudits bootc's expected
# mac_admin probe from plain services (#1198; the .cil says why not allow),
# systemd_nsresourced_t's dac_read_search on its own domain (#1329), and
# sshd-session's libselinux 3.12 search of the module store (#1979).
# utah_coredumpd grants systemd_coredump_t rw_dir_perms on
# systemd_coredump_var_run_t:dir so systemd-coredumpd can bind
# /run/systemd/coredumpd/kernel (#2308).
RUN --mount=type=bind,from=artwork,source=/out/branding,target=/tmp/utah-artwork-branding,ro \
    --mount=type=bind,from=common,source=/system_files/bluefin/usr/share/plymouth,target=/tmp/utah-common-plymouth,ro \
    mkdir -p /tmp/uupd && \
    curl -fsSL --retry 8 --retry-all-errors --retry-max-time 600 \
      "https://github.com/ublue-os/uupd/releases/download/${UUPD_VERSION}/uupd_Linux_x86_64.tar.gz" \
      -o /tmp/uupd/uupd_Linux_x86_64.tar.gz && \
    echo "${UUPD_SHA256}  /tmp/uupd/uupd_Linux_x86_64.tar.gz" | sha256sum --check --strict && \
    tar -xzf /tmp/uupd/uupd_Linux_x86_64.tar.gz -C /tmp/uupd && \
    /usr/local/libexec/utah-build-gnome-extensions && \
    /usr/local/libexec/utah-verify-gnome-extensions --record-provenance && \
    glib-compile-schemas /usr/share/glib-2.0/schemas && \
    ENABLE_SSHD="${ENABLE_SSHD}" /usr/local/libexec/utah-configure-services && \
    /usr/local/libexec/utah-configure-branding && \
    semodule -n -i /usr/share/selinux/packages/utah/utah_bootc_probe.cil && \
    semodule -n -i /usr/share/selinux/packages/utah/utah_coredumpd.cil && \
    /usr/local/libexec/utah-verify-desktop-contract /usr/share/utah/bluefin-desktop.toml && \
    /usr/local/libexec/utah-mirror-shim && \
    /usr/local/libexec/utah-verify-efi-chain && \
    rm -f /usr/lib/sysimage/libdnf5/transaction_history.sqlite \
          /usr/lib/sysimage/libdnf5/transaction_history.sqlite-shm \
          /usr/lib/sysimage/libdnf5/transaction_history.sqlite-wal \
          /var/log/dnf5.log* /var/cache/ibus/bus/registry \
          /var/cache/ldconfig/aux-cache \
          /var/cache/swcatalog/cache/C-local-metainfo.xb && \
    UTAH_RPMDB_EPOCH_OFFSET=2 /usr/local/libexec/utah-pin-build-mtimes

# Dakota-compatible flavors: OGC is built and asserted before NVIDIA so the
# NVIDIA path can bind its module to the exact kernel tree it will boot.
# v4l2loopback comes last, after the NVIDIA installer, which may remove modules
# it takes for an earlier driver's. A main build with
# KERNEL_LOCKDOWN=true omits it because its module is unsigned; every other
# build registers the base module, and the gaming flavors compile one for OGC.
# Being last also makes the OGC v4l2loopback run the point where the OGC build
# tree under /usr/src is retired: install-v4l2loopback removes it once its
# module is verified, in this same layer, so the ~286 MiB tree never ships
# (#684).
# system_files/nvidia overlays the NVIDIA flavors only, after utah-install-nvidia
# has installed the packages whose units it adjusts; system_files/shared, staged
# in the step that copies Common's files, reaches every flavor.
# The v4l2loopback stage's output is bind mounted rather than copied: it is two
# files, and a COPY would be a layer of its own.
RUN --mount=type=bind,from=packages,source=/repository,target=/etc/utah-packages,ro \
    --mount=type=bind,from=inputs,source=/tmp/utah-nvidia,target=/tmp/utah-nvidia,ro \
    --mount=type=bind,from=v4l2loopback,source=/out,target=/tmp/utah-v4l2loopback,ro \
    --mount=type=bind,from=inputs,source=/tmp/utah-lockdown,target=/tmp/utah-lockdown,ro \
    case "${KERNEL_LOCKDOWN}:${IMAGE_FLAVOR}" in \
      true:main|false:main|false:nvidia|false:gaming|false:nvidia-gaming) ;; \
      true:*) echo "KERNEL_LOCKDOWN=true is supported only for IMAGE_FLAVOR=main" >&2; exit 2 ;; \
      *) echo "Invalid KERNEL_LOCKDOWN/IMAGE_FLAVOR combination: ${KERNEL_LOCKDOWN}:${IMAGE_FLAVOR} (KERNEL_LOCKDOWN must be true or false)" >&2; exit 2 ;; \
    esac && \
    case "${IMAGE_FLAVOR}" in \
      gaming|nvidia-gaming) /usr/local/libexec/utah-install-ogc-kernel ;; \
      main|nvidia) ;; \
      *) echo "Unknown Utah image flavor: ${IMAGE_FLAVOR}" >&2; exit 2 ;; \
    esac && \
    case "${IMAGE_FLAVOR}" in \
      nvidia|nvidia-gaming) /usr/local/libexec/utah-install-nvidia "${IMAGE_FLAVOR}" && \
        cp -a /tmp/utah-nvidia/. / ;; \
      main|gaming) ;; \
    esac && \
    case "${IMAGE_FLAVOR}" in \
      main) if [ "${KERNEL_LOCKDOWN}" = true ]; then \
          cp -a /tmp/utah-lockdown/. / && \
          /usr/local/libexec/utah-verify-module-signatures; \
        else \
          cp -a /tmp/utah-v4l2loopback/. / && \
          /usr/local/libexec/utah-install-v4l2loopback base; \
        fi ;; \
      nvidia|gaming|nvidia-gaming) cp -a /tmp/utah-v4l2loopback/. / && \
        /usr/local/libexec/utah-install-v4l2loopback base ;; \
      *) echo "Unknown Utah image flavor: ${IMAGE_FLAVOR}" >&2; exit 2 ;; \
    esac && \
    case "${IMAGE_FLAVOR}" in \
      gaming|nvidia-gaming) /usr/local/libexec/utah-install-v4l2loopback ogc ;; \
      main|nvidia) ;; \
    esac && \
    IMAGE_FLAVOR="${IMAGE_FLAVOR}" /usr/local/libexec/utah-verify-rpm-contract \
      /usr/share/utah/base.toml /usr/share/utah/utah.toml && \
    /usr/local/libexec/utah-regenerate-initramfs && \
    # The package repository is now only ever bind mounted, so it is absent from
    # the committed image. Flip it disabled here -- the last step that installs
    # anything -- so later dnf calls on the image (the live ISO build's included)
    # do not fail on a file:// baseurl that no longer exists.
    #
    # The flip must change the file's size, not only its bytes (#735). The
    # pin below stamps the rewritten file with the same epoch the earlier
    # layer's copy already carries, and `enabled=1` -> `enabled=0` keeps the
    # length. containers/storage's naive layer diff -- what buildah uses on
    # kernels with CONFIG_OVERLAY_FS_REDIRECT_DIR, the hosted runners among
    # them -- decides "modified" from mode, owner, mtime and size alone, never
    # content. Equal on all four, the flipped file was dropped from the layer
    # and the published image shipped enabled=1 with a dangling baseurl, and
    # every dnf call on it failed. Appending the comment adds bytes, so the
    # diff cannot miss it; the second grep proves the bytes were added.
    sed -i \
      -e 's/^enabled=1$/enabled=0/' \
      -e '/^enabled=0$/a # Disabled by the image build: the baseurl above is mounted only while the image is built.' \
      /etc/yum.repos.d/utah-packages.repo \
      && grep -q '^enabled=0$' /etc/yum.repos.d/utah-packages.repo \
      && grep -q '^# Disabled by the image build:' /etc/yum.repos.d/utah-packages.repo && \
    # The main flavor only registers the staged v4l2loopback module here, so
    # it keeps the RPM database's offset-2 timestamp. The other flavors change
    # installed RPMs and need a new timestamp for the layer diff to see it.
    case "${IMAGE_FLAVOR}" in \
      main) /usr/local/libexec/utah-pin-build-mtimes ;; \
      *) UTAH_RPMDB_EPOCH_OFFSET=3 /usr/local/libexec/utah-pin-build-mtimes ;; \
    esac

# Everything above writes build-time residue that bootc lint rejects: dnf logs
# under /var/log, cockpit and dnf state under /run, ~45 /var directories
# with no tmpfiles.d entry, and kernel files plus a BLS entry under /boot. This
# must run after the last package install, which is the NVIDIA and OGC step,
# not after the main transaction. The lint that checks the result runs in the
# same layer: nothing can change between the two. It runs every check,
# nonempty-boot included: a /boot/loader/entries file in the image is a Type #1
# entry to the composefs backend, which then refuses to install (#1129).
# The home-label check runs first: clean-stage removes the utah-* helpers.
# The build-toolchain check runs beside it, for the same reason and at the
# same point -- after the flavor step, the last step that installs anything,
# and regenerate-initramfs, before clean-stage removes the helpers -- so a
# package reinstalled after configure-services.sh removed it (#2104) fails
# this layer instead of shipping.
#
# /var/home is created after clean-stage (which strips all of /var except
# cache) but before lint, so lint still proves the directory is covered by a
# tmpfiles.d entry (utah-home.conf). The directory must ship in the image:
# useradd ships HOME=/home (#576) and /home is a symlink to var/home, so the
# homes live there -- the installer pre-creates it in the stateroot, and the
# install medium's live session creates liveuser's home in it (#602).
#
# GRUB can report the ESP to systemd, which chooses /efi when /boot is busy.
# The immutable root cannot create that mountpoint at boot (#1326).
#
# /home must stay Hummingbird's /home -> var/home symlink, as on Fedora
# Atomic and Bluefin. Dakota's bind mount of /var/home over an empty /home
# (#1234) was reverted: a machine installed by Anaconda keeps its home
# subvolume in /etc/fstab under /home; behind the symlink systemd mounts it
# at /var/home, but over a real directory the fstab unit replaced the bind
# mount, leaving /var/home empty and every stored /var/home/... path
# (bookmarks, wallpaper, .desktop Exec lines) dangling after the upgrade.
# tests/test_upgrades_keep_home_paths_working.py holds the rule.
RUN --mount=type=bind,from=inputs,source=/tmp/utah-scripts,target=/utah-build-tools,ro \
    /usr/local/libexec/utah-fix-home-labels --check && \
    /usr/local/libexec/utah-verify-no-build-toolchain && \
    /usr/local/libexec/utah-clean-stage && \
    mkdir -p /var/home /efi && \
    if [ ! -L /home ]; then rmdir /home && ln -s var/home /home; fi && \
    if [ "$(readlink /home)" != var/home ]; then \
      echo "ERROR: /home must be the symlink var/home, not $(readlink /home)" >&2; exit 1; \
    fi && \
    bootc container lint --fatal-warnings && \
    python3 /utah-build-tools/pin-build-mtimes.py

LABEL org.opencontainers.image.title="Utah"
LABEL org.opencontainers.image.description="A Hummingbird-based Bluefin GNOME workstation"
LABEL org.opencontainers.image.source="https://github.com/projectbluefin/utah"
LABEL io.projectbluefin.utah.factory-digest="${PACKAGE_IMAGE_SHA}"
LABEL org.opencontainers.image.vendor="${IMAGE_VENDOR}"
LABEL org.opencontainers.image.version="${VERSION}"
# The base image carries its own revision and created labels; set ours so they
# are never inherited stale (#1400).
LABEL org.opencontainers.image.revision="${SHA_HEAD}"
LABEL org.opencontainers.image.created="${IMAGE_CREATED}"
LABEL containers.bootc=1

CMD ["/sbin/init"]
