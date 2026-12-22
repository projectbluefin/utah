# Common's 00-entry.just imports this file ahead of 00-common.just, so these
# recipes sit at a shallower depth than Common's default.just and system.just,
# and win. Utah ships no default.just or system.just of its own: the recipes it
# used to vendor from Dakota (#1231) now come from Common, which dispatches the
# Secure Boot recipes to /usr/libexec/utah-secure-boot, refuses
# enroll-secure-boot-key on Utah, and routes confirm and verify to
# projectbluefin/utah (projectbluefin/common#1855).

# Show device diagnostics locally; optionally upload when fpaste is installed
[group('System')]
device-info:
    #!/usr/bin/bash
    set -euo pipefail
    report="$(mktemp "${TMPDIR:-/tmp}/utah-device-info.XXXXXX")"
    trap 'rm -f "$report"' EXIT
    {
        echo '--#--# bootc status --verbose:'
        bootc status --verbose
        if command -v fpaste >/dev/null; then
            echo '--#--# fpaste --sysinfo --printonly:'
            fpaste --sysinfo --printonly
        else
            echo '--#--# OS:'
            cat /etc/os-release
            echo '--#--# Kernel:'
            uname -a
            echo '--#--# CPU:'
            lscpu
            echo '--#--# Block devices:'
            lsblk
            echo '--#--# Memory:'
            free -h
        fi
        echo '--#--# flatpak list --columns=application,version,options:'
        flatpak list --columns=application,version,options
    } > "$report"
    cat "$report"
    if ! command -v fpaste >/dev/null; then
        echo 'fpaste is unavailable on Utah; diagnostics are shown above. Review them before sharing.' >&2
    elif gum confirm 'Submit this information to the CentOS pastebin?'; then
        fpaste < "$report"
    fi

# Show release notes, using plain text when glow is unavailable
changelogs:
    #!/usr/bin/bash
    set -euo pipefail
    IMAGE_INFO_FILE="${IMAGE_INFO_FILE:-/usr/share/ublue-os/image-info.json}"
    TAG="$(jq -r '.["image-tag"]' < "$IMAGE_INFO_FILE")"
    IMAGE_NAME="$(jq -r '.["image-name"] // empty' < "$IMAGE_INFO_FILE")"
    # Resolve the owning repo through ublue-image-repo. utah is not in the
    # shared grammar, so it falls through to --default; that default must be
    # Utah's own repo, not bluefin's (otherwise ujust changelogs opens
    # projectbluefin/bluefin releases). See projectbluefin/utah#466.
    REPO="$("${UBLUE_IMAGE_REPO_BIN:-/usr/libexec/ublue-image-repo}" \
        --default 'projectbluefin/utah' "$IMAGE_NAME" "$TAG")"
    CONTENT=''
    if [[ "$TAG" =~ gts$|stable$|^lts ]]; then
        DATE="$(grep -oP 'OSTREE_VERSION=.*\d{2}\.\K\d{8}[.0-9]*' /etc/os-release || true)"
        CONTENT="$(curl -fsSL "https://api.github.com/repos/${REPO}/releases" | \
            jq -r --arg tag "${TAG}-${DATE}" '.[] | select(.tag_name == $tag) | .body // empty')"
    fi
    if [[ -z "$CONTENT" ]]; then
        echo 'WARN: Could not find a release specific to your image' >&2
        CONTENT="$(curl -fsSL "https://api.github.com/repos/${REPO}/releases/latest" | jq -er '.body // empty')"
    fi
    if command -v glow >/dev/null; then
        printf '%s\n' "$CONTENT" | glow -p
    else
        printf '%s\n' "$CONTENT"
    fi

# Install gdb and elfutils until reboot to diagnose shell hangs
[group('System')]
install-debug-tools:
    #!/usr/bin/bash
    set -euo pipefail
    if [[ "$(id -u)" -ne 0 ]]; then
        exec sudo "$0" "$@"
    fi
    # /usr is read-only on a bootc system; the overlay is discarded on reboot.
    # bootc refuses when an overlay already exists, so only that case is
    # tolerated; any other failure leaves /usr read-only and stops here.
    if ! overlay_err="$(bootc usr-overlay 2>&1)"; then
        if [[ ! -w /usr ]]; then
            printf '%s\n' "$overlay_err" >&2
            echo 'error: could not unlock /usr with bootc usr-overlay.' >&2
            exit 1
        fi
        echo 'Using the existing /usr overlay.' >&2
    fi
    DNF="$(command -v dnf5 || command -v dnf)"
    "$DNF" install -y gdb-headless elfutils
    echo 'Installed until the next reboot. Attach with: sudo gdb -p $(pgrep -u "$USER" -x gnome-shell)'

# Set up VMM and local libvirt together, or disable activation without removing data
[group('System')]
manage-virtualization: (_virtualization "virtualization")

# Install Virtual Machine Manager together with its working system libvirt backend
[group('System')]
setup-virtualization: (_virtualization "setup")

# Dakota's recipes (files/just-overrides/system.just) run its devmode helper
# directly; it drives the libvirt the image ships, off by preset (#1232).
_virtualization action:
    #!/usr/bin/bash
    set -euo pipefail
    exec "${DAKOTA_DEVMODE:-/usr/libexec/dakota-devmode}" "{{ action }}"

# Turn the Bluefin CLI terminal experience on or off for your shell
[group('System')]
[no-exit-message]
bluefin-cli:
    #!/usr/bin/bash
    set -euo pipefail
    # bluefin-cli replaces Common's ublue-bling and bling.sh/bling.fish. It
    # writes one marked line into the rc file and removes bling's lines.
    # uwelcome stays the greeting; bluefin-cli's init greets through it.
    shell="${SHELL##*/}"
    case "$shell" in
        bash) rc="${HOME}/.bashrc" ;;
        zsh) rc="${HOME}/.zshrc" ;;
        fish) rc="${HOME}/.config/fish/config.fish" ;;
        *) echo "error: unsupported shell: ${shell:-unknown}" >&2; exit 1 ;;
    esac
    if [[ -f "$rc" ]] && grep -qF '# bluefin-cli shell-config' "$rc"; then
        bluefin-cli shell "$shell" off
    else
        bluefin-cli shell "$shell" on
        bluefin-cli install cli
    fi

# Utah-only recipes. Common ships the rest of what Utah used to vendor from
# Dakota in default.just and system.just (projectbluefin/common#1855).

clean-system:
    #!/usr/bin/bash
    if gum confirm "Prune all Podman images and volumes?"; then
        podman image prune -af
        podman volume prune -f
    fi

    if command -v docker >/dev/null 2>&1; then
      if gum confirm "Prune all Docker images and volumes?"; then
        docker image prune -af
        docker volume prune -f
      fi
    fi

    flatpak uninstall --unused
    if [ -x /home/linuxbrew/.linuxbrew/bin/brew ]; then
        brew autoremove
        brew cleanup
    fi

# Open the Utah issue tracker in your browser.
# Usage: ujust file-issue
file-issue:
    #!/usr/bin/bash
    TEMPLATE=$(gum choose "Bug report" "Feature request" "Help this project")
    case "$TEMPLATE" in
        Bug*|Feature*|Help*) URL="https://github.com/projectbluefin/utah/issues/new" ;;
    esac
    echo "Opening: $URL"
    xdg-open "$URL" 2>/dev/null || echo "Could not open browser. Visit: $URL"

# alias for toggle-devmode
[group('System')]
devmode:
    @ujust toggle-devmode

# Manage Dakota developer tools (legacy name; never automatically disables them)
[group('System')]
toggle-devmode:
    @/usr/libexec/dakota-devmode menu

# Explicitly choose installed developer apps to remove, keeping their user data
[group('System')]
uninstall-dev-apps:
    @/usr/libexec/dakota-devmode uninstall

# Add or retry optional tools, including combined VMM/libvirt setup
[group('System')]
install-dev-tools:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Utah ships Podman, Distrobox, Git and Skopeo in every image."
    echo "This setup offers optional IDEs, development apps, virtualization, and fonts; it does not install Docker."
    echo "No image switch, group changes, or reboot is needed."
    if [[ ! -t 0 || ! -t 1 ]]; then
        echo "Run ujust install-dev-tools in a terminal to choose optional tools." >&2
        exit 1
    fi
    # Keep optional installs independent so one failure does not block the other.
    status=0
    ujust install-dev-ides || status=$?
    ujust install-dev-flatpaks || status=$?
    if gum confirm "Include virtualization (Virtual Machine Manager + system libvirt)?"; then
        ujust setup-virtualization || status=$?
    fi
    ujust install-dev-fonts || status=$?
    if [ "$status" -ne 0 ]; then
        echo "Some optional tools could not be installed; use the retry commands above." >&2
        exit "$status"
    fi
    echo "Optional developer setup finished. Run ujust devmode again to add tools or retry."

# Compatibility entry point: Dakota no longer applies blanket developer groups
[group('System')]
dx-group:
    @echo "Rootless Podman does not require docker group membership."
    @echo "No group memberships were changed; no reboot is needed for this command."

# Choose optional IDEs from Homebrew and GNOME Builder from Flathub
[group('System')]
install-dev-ides:
    #!/usr/bin/env bash
    set -euo pipefail
    if [[ ! -t 0 || ! -t 1 ]]; then
        echo "Run ujust install-dev-ides in a terminal to choose IDEs." >&2
        exit 1
    fi
    echo "Use the arrow keys to navigate and x to select IDEs, then Enter to install."
    echo "Nothing is preselected. Press Escape or submit an empty selection to skip."
    echo "Homebrew options use ublue-os/tap; GNOME Builder uses the existing system Flathub remote."
    echo "JetBrains Toolbox manages IDE installations; it is not itself an IDE."
    options=("Visual Studio Code (Homebrew)" "Visual Studio Code Insiders (Homebrew)"
        "VSCodium (Homebrew)" "Antigravity IDE (Homebrew)")
    # These tap casks currently download x86_64-only builds.
    if [[ "$(uname -m)" == x86_64 ]]; then
        options+=("Zed (Homebrew)" "JetBrains Toolbox (Homebrew)")
    else
        echo "Zed and JetBrains Toolbox are omitted: their tap casks currently target x86_64."
    fi
    options+=("GNOME Builder (Flatpak)")
    if selections=$(gum choose --no-limit --selected="" --header="Choose optional IDEs" "${options[@]}"); then
        [[ -n "$selections" ]] || { echo "IDE installation skipped."; exit 0; }
    else
        choice_status=$?
        case "$choice_status" in
            1|130) echo "IDE installation skipped."; exit 0 ;;
            *) echo "IDE selection failed. Retry with: ujust install-dev-ides" >&2; exit "$choice_status" ;;
        esac
    fi
    failed=()
    while IFS= read -r selection; do
        case "$selection" in
            "Visual Studio Code (Homebrew)") cask=visual-studio-code-linux ;;
            "Visual Studio Code Insiders (Homebrew)") cask=visual-studio-code-linux@insiders ;;
            "VSCodium (Homebrew)") cask=vscodium-linux ;;
            "Antigravity IDE (Homebrew)") cask=antigravity-ide-linux ;;
            "Zed (Homebrew)") cask=zed-linux ;;
            "JetBrains Toolbox (Homebrew)") cask=jetbrains-toolbox-linux ;;
            "GNOME Builder (Flatpak)")
                if flatpak info --system org.gnome.Builder >/dev/null 2>&1 || flatpak info --user org.gnome.Builder >/dev/null 2>&1; then
                    echo "GNOME Builder is already installed; leaving it unchanged."
                elif ! /usr/libexec/dakota-devmode flatpak-install org.gnome.Builder; then
                    failed+=("$selection")
                fi
                continue
                ;;
            *) echo "Unknown IDE selection: $selection" >&2; failed+=("$selection"); continue ;;
        esac
        if /home/linuxbrew/.linuxbrew/bin/brew list --cask "ublue-os/tap/$cask" >/dev/null 2>&1; then
            echo "$selection is already installed; leaving it unchanged."
        elif ! /home/linuxbrew/.linuxbrew/bin/brew install --cask "ublue-os/tap/$cask"; then
            failed+=("$selection")
        fi
    done <<< "$selections"
    if [[ ${#failed[@]} -ne 0 ]]; then
        printf 'Could not install: %s\n' "${failed[@]}" >&2
        echo "Other selections were still attempted. Retry with: ujust install-dev-ides" >&2
        exit 1
    fi
    echo "Selected IDE setup finished. Existing IDEs and user settings were not removed."

# Install optional development Flatpaks (IDEs and virtualization are chosen separately)
[group('System')]
install-dev-flatpaks:
    @ADD_DEVMODE=1 ujust install-system-flatpaks 1 1

# Install optional accessibility, office, and other fonts through Homebrew
[group('System')]
install-dev-fonts:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Includes OpenDyslexic Nerd Font (different family names from original OpenDyslexic)."
    echo "This does not remove original OpenDyslexic fonts or change application font selections."
    gum confirm "Install optional extra fonts through Homebrew?" || exit 0
    if brew bundle install --file=/usr/share/ublue-os/homebrew/fonts.Brewfile; then
        echo "Optional fonts installed."
    else
        status=$?
        echo "Optional font installation failed; some fonts may have installed." >&2
        echo "Developer tools are unaffected. Retry with: ujust install-dev-fonts" >&2
        exit "$status"
    fi

# Install system flatpaks for rebasers
[group('System')]
install-system-flatpaks $confirm="1" $dx_only="0":
    #!/usr/bin/env bash
    set -euo pipefail
    case "$confirm:$dx_only" in
        0:0|0:1|1:0|1:1) ;;
        *) echo "confirm and dx_only must be 0 or 1" >&2; exit 2 ;;
    esac
    if [ "${ADD_DEVMODE:-0}" == "1" ] || [ "$dx_only" == 1 ] ; then
        if [ "$confirm" != 0 ] ; then
            gum confirm "Install optional development Flatpaks?" || exit 0
        fi
        # Not brew bundle: its forced `flatpak install -y` forbids polkit from
        # asking for a password, which fails every install in a seatless session.
        if /usr/libexec/dakota-devmode flatpak-install --file "${TARGET_FLATPAK_FILE:-/usr/share/ublue-os/homebrew/dakota-dev-flatpaks.Brewfile}"; then
            echo "Optional development Flatpaks installed."
        else
            status=$?
            echo "Optional development Flatpak installation failed; some apps may have installed." >&2
            echo "Developer tools are unaffected. Retry with: ujust install-dev-flatpaks" >&2
            exit "$status"
        fi
    fi
    [ "$dx_only" == 1 ] && exit 0
    if [ "$confirm" != 0 ] ; then
        gum confirm "Install system flatpaks?" || exit 0
    fi
    /usr/libexec/dakota-devmode flatpak-install --file "${TARGET_FLATPAK_FILE:-/usr/share/ublue-os/homebrew/system-flatpaks.Brewfile}"

# Install default system flatpaks (alias for install-system-flatpaks)
# For additional applications, use ChairLift (Applications page)
[group('System')]
bluefin-apps:
    echo "Installing default system flatpaks..."
    @ujust install-system-flatpaks

alias switch-stream := rebase-helper
alias switch-streams := rebase-helper
alias rollback-helper := rebase-helper

# Switch Utah stream or variant, or roll back to the previous deployment
[group('System')]
rebase-helper:
    #!/usr/bin/bash
    set -euo pipefail
    if [[ ! -t 0 || ! -t 1 ]]; then
        echo "Run ujust rebase-helper in a terminal." >&2
        exit 1
    fi

    REGISTRY="ghcr.io/projectbluefin"
    # Written once per boot by ublue-booted-image.service; unprivileged
    # bootc status cannot report the booted ref.
    BOOTED_REF=""
    [[ -r /run/ublue-os/booted-image ]] && read -r BOOTED_REF < /run/ublue-os/booted-image

    CUR_VARIANT=""
    CUR_STREAM=""
    if [[ "${BOOTED_REF}" =~ ^${REGISTRY}/(utah(-nvidia)?(-gaming)?):(stable|testing)$ ]]; then
        CUR_VARIANT="${BASH_REMATCH[1]}"
        CUR_STREAM="${BASH_REMATCH[4]}"
        echo "Current image: ${CUR_VARIANT}:${CUR_STREAM}"
    else
        echo "Current image: ${BOOTED_REF:-unknown} (not a Utah stream)"
    fi

    reboot_prompt() {
        if gum confirm "Reboot now to finish?"; then
            systemctl reboot
        else
            echo "The change takes effect on the next reboot."
        fi
    }

    ACTION="$(gum choose --header="What would you like to do?" \
        "Switch stream" "Switch variant" "Roll back to the previous deployment" "Cancel")" || exit 0
    case "${ACTION}" in
        "Roll back to the previous deployment")
            gum confirm "Boot the previous deployment on next reboot?" || exit 0
            sudo bootc rollback
            reboot_prompt
            exit 0
            ;;
        "Switch stream"|"Switch variant") ;;
        *) exit 0 ;;
    esac

    NEW_VARIANT="${CUR_VARIANT:-utah}"
    NEW_STREAM="${CUR_STREAM:-stable}"

    if [[ "${ACTION}" == "Switch stream" ]]; then
        CHOICE="$(gum choose --header="Choose a stream" \
            "stable: tested releases promoted from testing" \
            "testing: daily builds that feed stable")" || exit 0
        NEW_STREAM="${CHOICE%%:*}"
    else
        CHOICE="$(gum choose --header="Choose a variant" \
            "utah: standard" \
            "utah-nvidia: NVIDIA driver" \
            "utah-gaming: gaming stack" \
            "utah-nvidia-gaming: gaming stack with NVIDIA driver")" || exit 0
        NEW_VARIANT="${CHOICE%%:*}"

        # PCI vendor 0x10de is NVIDIA; class 0x03xxxx is a display controller.
        HAS_NVIDIA=0
        for dev in /sys/bus/pci/devices/*; do
            if [[ "$(cat "${dev}/vendor" 2>/dev/null)" == "0x10de" && "$(cat "${dev}/class" 2>/dev/null)" == 0x03* ]]; then
                HAS_NVIDIA=1
                break
            fi
        done
        if [[ "${NEW_VARIANT}" == *-nvidia* && "${HAS_NVIDIA}" == 0 ]]; then
            gum confirm "No NVIDIA GPU detected. Switch to an NVIDIA variant anyway?" || exit 0
        elif [[ "${NEW_VARIANT}" != *-nvidia* && "${HAS_NVIDIA}" == 1 ]]; then
            gum confirm "An NVIDIA GPU is present. Without the NVIDIA variant it falls back to the open-source driver. Continue?" || exit 0
        fi
    fi

    if [[ "${NEW_VARIANT}" == "${CUR_VARIANT}" && "${NEW_STREAM}" == "${CUR_STREAM}" ]]; then
        echo "Already on ${CUR_VARIANT}:${CUR_STREAM}; nothing to do."
        exit 0
    fi

    TARGET="${REGISTRY}/${NEW_VARIANT}:${NEW_STREAM}"
    gum confirm "Switch to ${TARGET}?" || exit 0
    sudo bootc switch "${TARGET}"
    reboot_prompt

# Allow per-process network statistics (Mission Center, nethogs) for all users
[group('System')]
toggle-network-monitoring:
    #!/usr/bin/env bash
    echo "Utah does not ship nethogs or its capability mount unit yet." >&2
    exit 1

# Show current kernel parameters and explain how to add persistent ones
[group('System')]
kargs:
    #!/usr/bin/env bash
    echo "=== Current kernel parameters ==="
    tr ' ' '\n' < /proc/cmdline
    echo ""
    echo "=== Adding persistent kernel parameters ==="
    echo "Utah uses bootc — /usr is read-only so you cannot"
    echo "write to /usr/lib/bootc/kargs.d/ at runtime."
    echo ""
    echo "Options:"
    echo "  1. For a one-time test (lost on next upgrade):"
    echo "     Edit the current BLS entry in /boot/loader/entries/ and add"
    echo "     your parameter to the 'options' line, then reboot."
    echo ""
    echo "  2. For persistent kargs across upgrades, create a local image layer"
    echo "     with a file at /usr/lib/bootc/kargs.d/99-custom.toml containing:"
    echo "     [kargs]"
    echo "     append = [\"your.karg=value\"]"

# Mount a drive persistently using a systemd.mount unit
[group('System')]
mount-drive:
    #!/usr/bin/env bash
    set -e
    echo "This creates a systemd .mount unit in /etc/systemd/system/"
    echo "which survives upgrades. GNOME Disks cannot write /etc/fstab on Utah."
    echo ""

    DEVICE=$(gum input --placeholder "/dev/nvme1n1p1 or UUID=xxxx-xxxx")
    [[ -z "$DEVICE" ]] && echo "No device entered." && exit 1

    MOUNTPOINT=$(gum input --placeholder "/mnt/data")
    [[ -z "$MOUNTPOINT" ]] && echo "No mountpoint entered." && exit 1

    FSTYPE=$(gum choose --header="Filesystem type?" "auto" "ext4" "btrfs" "xfs" "vfat" "ntfs")

    # systemd unit name is derived from mount point (/ → -, leading - dropped)
    UNIT_NAME="$(systemd-escape --path --suffix=mount "$MOUNTPOINT")"

    sudo mkdir -p "$MOUNTPOINT"
    sudo tee "/etc/systemd/system/${UNIT_NAME}" > /dev/null <<EOF
    [Unit]
    Description=Mount $DEVICE at $MOUNTPOINT

    [Mount]
    What=$DEVICE
    Where=$MOUNTPOINT
    Type=$FSTYPE
    Options=defaults

    [Install]
    WantedBy=multi-user.target
    EOF

    sudo systemctl daemon-reload
    sudo systemctl enable --now "$UNIT_NAME"
    echo "Mounted $DEVICE at $MOUNTPOINT and enabled on boot."
