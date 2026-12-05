#!/usr/bin/bash
# Give an installed Utah disk a lived-in /home, then prove an update kept it.
#
# Fresh-install E2E creates its user on the image under test, so it can never
# see an update move where homes live. This script runs inside the guest of
# scripts/upgrade-lifecycle.py, which seeds on image A and verifies on B and
# again after rolling back to A.
#
#   lived-in-home.sh seed [--anaconda]   as root, on image A
#   lived-in-home.sh verify              as root, after every boot
#   lived-in-home.sh check MANIFEST      checks MANIFEST as the calling user
#
# seed creates two accounts the way real machines have them: alice with
# HOME=/home/alice (useradd's default since #576) and bob with the legacy
# HOME=/var/home/bob that Bluefin and pre-#576 Utah installs carry. Each gets
# what users' files really record: absolute paths spelled through /var/home
# (Nautilus bookmarks, a wallpaper, a .desktop Exec line, an absolute symlink)
# and through $HOME, plus two user GNOME Shell extensions: one copied in, one
# symlinked to a source checkout as PaperWM's `make install` does.
#
# --anaconda moves the homes onto their own btrfs subvolume and mounts it from
# /etc/fstab at /home, as Anaconda installs (and so every Bluefin user who
# rebases) do. That layout is what broke on the #1234 bind mount: the fstab
# unit replaced it and left /var/home empty.
set -euo pipefail

STATE=/var/lib/utah-lived-in-home
MANIFEST="$STATE/manifest"
MARKER=lived-in-home.hello
USERS=(alice bob)

die() { echo "lived-in-home: $*" >&2; exit 1; }

# One line per check, tab separated: user, kind, path. Kinds:
#   dir   the path is a directory the user can list
#   file  the path is a file the user can read
#   exec  the path runs and prints $MARKER
#   home  $HOME resolves to the same directory as this path and is writable
#         (passwd may spell it /var/home/<user> or /home/<user>)
check() {
    local manifest=$1 me fails=0 user kind path
    me=$(id -un)
    while IFS=$'\t' read -r user kind path; do
        [ -n "$user" ] && [ "$user" = "$me" ] || continue
        case "$kind" in
            dir) ls "$path" >/dev/null 2>&1 ;;
            file) cat "$path" >/dev/null 2>&1 ;;
            exec) [ "$("$path" 2>/dev/null)" = "$MARKER" ] ;;
            home) [ -w "$HOME" ] && [ "$(readlink -f "$HOME")" = "$(readlink -f "$path")" ] ;;
            *) echo "unknown check kind '$kind'" >&2; false ;;
        esac && echo "ok $me $kind $path" || { echo "FAIL $me $kind $path"; fails=$((fails + 1)); }
    done <"$manifest"
    return $((fails > 0))
}

seed_user() {
    local user=$1 home real
    home=$(getent passwd "$user" | cut -d: -f6)
    real=$(readlink -f "$home")
    runuser -u "$user" -- env MARKER="$MARKER" REAL="$real" bash -euo pipefail -c '
        mkdir -p ~/Projects ~/.local/bin ~/.local/share/applications ~/.config/gtk-3.0 \
            ~/.local/share/backgrounds ~/.local/share/gnome-shell/extensions/probe@utah.test
        printf "#!/bin/sh\necho %s\n" "$MARKER" >~/.local/bin/hello
        chmod +x ~/.local/bin/hello
        printf "[Desktop Entry]\nType=Application\nName=Hello\nExec=%s/.local/bin/hello\n" \
            "$REAL" >~/.local/share/applications/hello.desktop
        printf "file://%s/Projects Projects\nfile://%s/Projects Home\n" "$REAL" "$HOME" \
            >~/.config/gtk-3.0/bookmarks
        echo wallpaper >~/.local/share/backgrounds/mine.jxl
        printf "{\"uuid\":\"probe@utah.test\",\"name\":\"probe\",\"description\":\"probe\",\"shell-version\":[\"49\",\"50\",\"51\"]}\n" \
            >~/.local/share/gnome-shell/extensions/probe@utah.test/metadata.json
        echo "export default class { enable() {} disable() {} }" \
            >~/.local/share/gnome-shell/extensions/probe@utah.test/extension.js
        echo data >~/Projects/file.txt
        ln -sfn "$REAL/Projects" ~/abs-link
        # An extension installed from a git checkout the way PaperWM'"'"'s
        # `make install` does it: ln -snf $PWD into the extensions dir. With
        # HOME=/var/home/<user> (Bluefin), $PWD and so the link start /var/home.
        mkdir -p ~/src/paperwm-probe
        printf "{\"uuid\":\"paperwm-probe@utah.test\",\"name\":\"paperwm-probe\",\"description\":\"probe\",\"shell-version\":[\"49\",\"50\",\"51\"]}\n" \
            >~/src/paperwm-probe/metadata.json
        (cd ~/src/paperwm-probe && ln -snf "$PWD" ~/.local/share/gnome-shell/extensions/paperwm-probe@utah.test)'
    {
        for base in "$real" "/home/$user"; do
            printf '%s\tdir\t%s\n' "$user" "$base/Projects"
            printf '%s\tfile\t%s\n' "$user" "$base/.local/share/backgrounds/mine.jxl"
            printf '%s\tfile\t%s\n' "$user" "$base/.local/share/gnome-shell/extensions/probe@utah.test/metadata.json"
            printf '%s\texec\t%s\n' "$user" "$base/.local/bin/hello"
        done
        printf '%s\tfile\t%s\n' "$user" "/home/$user/abs-link/file.txt"
        printf '%s\tfile\t%s\n' "$user" "/home/$user/.local/share/gnome-shell/extensions/paperwm-probe@utah.test/metadata.json"
        # What the user's own files recorded must still resolve.
        sed -n 's|^Exec=||p' "$real/.local/share/applications/hello.desktop" | sed "s|^|$user\texec\t|"
        sed -n 's|^file://\([^ ]*\) .*|\1|p' "$real/.config/gtk-3.0/bookmarks" | sed "s|^|$user\tdir\t|"
        # Wherever passwd points after an update, it must be a usable home.
        printf '%s\thome\t%s\n' "$user" "/home/$user"
    } >>"$MANIFEST"
}

anaconda_layout() {
    local dev uuid top
    dev=$(findmnt -no SOURCE /sysroot | sed 's/\[.*//')
    uuid=$(blkid -s UUID -o value "$dev")
    [ "$(findmnt -no FSTYPE /sysroot)" = btrfs ] || die "--anaconda needs a btrfs root"
    top=$(mktemp -d)
    mount -o subvolid=5 "$dev" "$top"
    btrfs subvolume create "$top/home" >/dev/null
    cp -a --reflink=auto /var/home/. "$top/home/"
    umount "$top" && rmdir "$top"
    # Leave /var/home as Anaconda's var subvolume would: empty underneath.
    find /var/home -mindepth 1 -maxdepth 1 -exec rm -rf {} +
    echo "UUID=$uuid /home btrfs subvol=home,compress=zstd:1,x-systemd.device-timeout=0 0 0" >>/etc/fstab
    echo anaconda >"$STATE/layout"
}

seed() {
    [ "$(id -u)" = 0 ] || die "seed runs as root"
    [ ! -e "$MANIFEST" ] || die "already seeded ($MANIFEST)"
    mkdir -p "$STATE"
    : >"$MANIFEST"
    getent passwd alice >/dev/null || useradd -m alice
    getent passwd bob >/dev/null || useradd -m -d /var/home/bob bob
    for user in "${USERS[@]}"; do seed_user "$user"; done
    chmod 0644 "$MANIFEST"
    echo bootc >"$STATE/layout"
    if [ "${1:-}" = --anaconda ]; then anaconda_layout; fi
    echo "seeded $(wc -l <"$MANIFEST") checks, layout $(cat "$STATE/layout")"
}

verify() {
    [ "$(id -u)" = 0 ] || die "verify runs as root"
    [ -r "$MANIFEST" ] || die "not seeded"
    local fails=0 user
    echo "layout $(cat "$STATE/layout"); /home -> $(readlink /home || echo '(directory)')"
    findmnt -no TARGET,SOURCE /home /var/home 2>/dev/null || true
    for user in "${USERS[@]}"; do
        runuser -u "$user" -- bash "$0" check "$MANIFEST" || fails=1
    done
    return "$fails"
}

case "${1:-}" in
    seed) shift; seed "$@" ;;
    verify) verify ;;
    check) check "${2:?manifest}" ;;
    *) die "usage: $0 seed [--anaconda] | verify | check MANIFEST" ;;
esac
