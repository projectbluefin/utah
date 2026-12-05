# Gaming-flavor hardware peripheral recipes (only shipped on gaming / nvidia-gaming).

# Download and install Xbox Wireless Adapter firmware into /var/lib/firmware
[group('Hardware')]
install-xone-firmware ACTION="":
    #!/usr/bin/bash
    set -euo pipefail

    FW_DIR="${UTAH_XONE_FW_DIR:-/var/lib/firmware}"
    MODPROBE_DIR="${UTAH_XONE_MODPROBE_DIR:-/etc/modprobe.d}"
    BLACKLIST_CONF="${MODPROBE_DIR}/xone-blacklist.conf"
    OPTION="{{ ACTION }}"

    urls=(
        'https://catalog.s.download.windowsupdate.com/d/msdownload/update/driver/drvs/2017/03/2ea9591b-f751-442c-80ce-8f4692cdc67b_6b555a3a288153cf04aec6e03cba360afe2fce34.cab'
        'https://catalog.s.download.windowsupdate.com/c/msdownload/update/driver/drvs/2017/07/1cd6a87c-623f-4407-a52d-c31be49e925c_e19f60808bdcbfbd3c3df6be3e71ffc52e43261e.cab'
        'https://catalog.s.download.windowsupdate.com/c/msdownload/update/driver/drvs/2017/06/1dbd7cb4-53bc-4857-a5b0-5955c8acaf71_9081931e7d664429a93ffda0db41b7545b7ac257.cab'
        'https://catalog.s.download.windowsupdate.com/d/msdownload/update/driver/drvs/2017/08/aeff215c-3bc4-4d36-a3ea-e14bfa8fa9d2_e58550c4f74a27e51e5cb6868b10ff633fa77164.cab'
    )
    cab_hashes=(
        'd89a72e8dc10b7c4f16d5c887fe7f54c34c22005ac1f360704d5d9462258ef32'
        '65736a84ff4036645b8f8ec602bed91ab6353019c9cb3233decab9feec0f6f04'
        '90dd91fb67460d387407fd8109c0e7d0f18f4b659be0f62db858a1849ead2ee0'
        '5a8fbad9521e58cc697a8734720ca497673098022d61d91a88be433002ccd8f2'
    )
    bin_hashes=(
        '080ce4091e53a4ef3e5fe29939f51fd91f46d6a88be6d67eb6e99a5723b3a223'
        '48084d9fa53b9bb04358f3bb127b7495dc8f7bb0b3ca1437bd24ef2b6eabdf66'
        '0023a7bae02974834500c665a281e25b1ba52c9226c84989f9084fa5ce591d9b'
        'e2710daf81e7b36d35985348f68a81d18bc537a2b0c508ffdfde6ac3eae1bad7'
    )
    filenames=('FW_ACC_00U.bin' 'FW_ACC_00U.bin' 'FW_ACC_CL.bin' 'FW_ACC_BR.bin')
    pids=('02e6' '02fe' '02f9' '091e')

    status() {
        local pid present=0
        for pid in "${pids[@]}"; do
            if [ -f "${FW_DIR}/xone_dongle_${pid}.bin" ]; then
                echo "Present: ${FW_DIR}/xone_dongle_${pid}.bin"
                present=$((present + 1))
            else
                echo "Missing: ${FW_DIR}/xone_dongle_${pid}.bin"
            fi
        done
        if [ "$present" -eq "${#pids[@]}" ]; then
            echo "Status: All ${#pids[@]} xone dongle firmware files installed."
        else
            echo "Status: ${present}/${#pids[@]} xone dongle firmware files installed."
        fi
        if [ -f "$BLACKLIST_CONF" ]; then
            echo "Modprobe blacklist: present (${BLACKLIST_CONF})"
        else
            echo "Modprobe blacklist: absent (${BLACKLIST_CONF})"
        fi
    }

    if [ "$OPTION" = "help" ]; then
        echo "Usage: ujust install-xone-firmware [status|install|uninstall|--yes]"
        exit 0
    elif [ "$OPTION" = "status" ]; then
        status
        exit 0
    elif [ "$OPTION" = "uninstall" ]; then
        for pid in "${pids[@]}"; do
            sudo rm -f "${FW_DIR}/xone_dongle_${pid}.bin"
        done
        sudo rm -f "$BLACKLIST_CONF"
        echo "Removed xone dongle firmware files from ${FW_DIR} and modprobe blacklist ${BLACKLIST_CONF}."
        exit 0
    elif [ "$OPTION" != "" ] && [ "$OPTION" != "install" ] && [ "$OPTION" != "--yes" ]; then
        echo "Unknown option: $OPTION" >&2
        exit 2
    fi

    echo "Microsoft Xbox Wireless Adapter firmware is subject to Microsoft's Terms of Use:"
    echo "https://www.microsoft.com/en-us/legal/terms-of-use"
    if [ "$OPTION" != "install" ] && [ "$OPTION" != "--yes" ]; then
        if command -v gum >/dev/null 2>&1; then
            gum confirm "Download and install Microsoft xone dongle firmware into ${FW_DIR}?" || exit 0
        else
            read -r -p "Press Enter to accept and continue, or Ctrl-C to abort..." _
        fi
    fi

    tmpdir="$(mktemp -d "${TMPDIR:-/tmp}/utah-xone-fw.XXXXXX")"
    trap 'rm -rf "$tmpdir"' EXIT

    sudo install -d -m 0755 "$FW_DIR"
    for i in "${!urls[@]}"; do
        pid="${pids[$i]}"
        dest="${FW_DIR}/xone_dongle_${pid}.bin"
        cab="${tmpdir}/driver_${pid}.cab"
        bin="${tmpdir}/${filenames[$i]}"
        echo "Downloading xone_dongle_${pid}.bin..."
        curl -fsSL --retry 3 --retry-all-errors "${urls[$i]}" -o "$cab"
        echo "${cab_hashes[$i]}  ${cab}" | sha256sum --check --strict --quiet
        bsdtar -C "$tmpdir" -xf "$cab" "${filenames[$i]}"
        echo "${bin_hashes[$i]}  ${bin}" | sha256sum --check --strict --quiet
        sudo install -m 0644 "$bin" "$dest"
        if command -v chcon >/dev/null 2>&1 && command -v selinuxenabled >/dev/null 2>&1 && selinuxenabled; then
            sudo chcon -t lib_t "$dest" || true
        fi
        rm -f "$cab" "$bin"
    done

    printf '%s\n' \
        '# Opt-in modprobe blacklist installed by `ujust install-xone-firmware`.' \
        '# Prevents in-tree `xpad` and `mt76x2u` from claiming Xbox One/Series' \
        '# peripherals or the Microsoft Xbox Wireless Adapter ahead of `xone`.' \
        '# Remove with `ujust install-xone-firmware uninstall`.' \
        'blacklist xpad' \
        'blacklist mt76x2u' \
        >"${tmpdir}/xone-blacklist.conf"
    sudo install -d -m 0755 "$MODPROBE_DIR"
    sudo install -m 0644 "${tmpdir}/xone-blacklist.conf" "$BLACKLIST_CONF"

    if [ -d /sys/module/mt76x2u ]; then
        echo "Unloading mt76x2u kernel module..."
        sudo modprobe -r mt76x2u || true
    fi
    if [ -d /sys/module/xone_dongle ]; then
        echo "Reloading xone_dongle kernel module..."
        sudo modprobe -r xone_dongle || true
        sudo modprobe xone_dongle || true
    fi
    echo "Xbox Wireless Adapter firmware installed to ${FW_DIR}."
    echo "Installed opt-in modprobe blacklist at ${BLACKLIST_CONF} (remove with: ujust install-xone-firmware uninstall)."

# Install OpenRazer daemon and optional GUI frontend in user space
[group('Hardware')]
install-openrazer ACTION="":
    #!/usr/bin/bash
    set -euo pipefail

    OPENRAZER_VERSION="3.12.5"
    OPENRAZER_SHA256="d82e2b18d1f9abe5ab5f0565c0ffee5fe0eeecd406134749db921093b23f515b"
    DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/openrazer"
    VENV_DIR="${DATA_DIR}/venv"
    BIN_DIR="${HOME}/.local/bin"
    UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/openrazer"
    DBUS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/dbus-1/services"
    OPTION="{{ ACTION }}"

    flatpak_installed() {
        flatpak list --system --columns=application 2>/dev/null | grep -Fx "$1" >/dev/null
    }

    get_status() {
        if [ ! -x "${BIN_DIR}/openrazer-daemon" ] || [ ! -f "${UNIT_DIR}/openrazer-daemon.service" ]; then
            echo "Not Installed"
        elif flatpak_installed xyz.z3ntu.razergenie; then
            echo "Installed (Razer Genie)"
        elif flatpak_installed app.polychromatic.controller; then
            echo "Installed (Polychromatic)"
        else
            echo "Installed"
        fi
    }

    ensure_plugdev() {
        if ! grep -q '^plugdev:' /etc/group; then
            if grep -q '^plugdev:' /usr/lib/group; then
                sudo bash -c 'grep "^plugdev:" /usr/lib/group >> /etc/group'
            else
                sudo groupadd -r plugdev
            fi
        fi
        sudo usermod -a -G plugdev "$USER"
    }

    install_openrazer() {
        local frontend="${1:-}"
        if [ -z "$frontend" ]; then
            if command -v gum >/dev/null 2>&1; then
                frontend="$(gum choose "Razer Genie" "Polychromatic" "None")"
            else
                frontend="None"
            fi
        fi
        case "${frontend,,}" in
            "razer genie"|install-razer-genie)
                flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
                flatpak --system install -y flathub xyz.z3ntu.razergenie
                ;;
            "polychromatic"|install-polychromatic)
                flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
                flatpak --system install -y flathub app.polychromatic.controller
                ;;
            *)
                echo "Installing OpenRazer daemon without a GUI frontend."
                ;;
        esac

        tmpdir="$(mktemp -d "${TMPDIR:-/tmp}/utah-openrazer.XXXXXX")"
        trap 'rm -rf "$tmpdir"' EXIT

        echo "Downloading OpenRazer v${OPENRAZER_VERSION}..."
        curl -fsSL --retry 3 --retry-all-errors \
            "https://github.com/openrazer/openrazer/archive/refs/tags/v${OPENRAZER_VERSION}.tar.gz" \
            -o "${tmpdir}/openrazer.tar.gz"
        echo "${OPENRAZER_SHA256}  ${tmpdir}/openrazer.tar.gz" | sha256sum --check --strict --quiet
        tar -C "$tmpdir" -xzf "${tmpdir}/openrazer.tar.gz"
        src="${tmpdir}/openrazer-${OPENRAZER_VERSION}"

        install -d -m 0755 "$DATA_DIR" "$BIN_DIR" "$UNIT_DIR" "$CONF_DIR" "$DBUS_DIR"
        if [ ! -d "$VENV_DIR" ]; then
            python3 -m venv --system-site-packages "$VENV_DIR"
        fi
        cat >"${VENV_DIR}/requirements.txt" <<'EOF'
    setuptools==80.10.2 \
        --hash=sha256:95b30ddfb717250edb492926c92b5221f7ef3fbcc2b07579bcd4a27da21d0173 \
        --hash=sha256:8b0e9d10c784bf7d262c4e5ec5d4ec94127ce206e8738f29a437945fbc219b70
    daemonize==2.5.0 \
        --hash=sha256:9b6b91311a9d934ff3f5f766666635ca280d3de8e7137e4cd7d3f052543b989f \
        --hash=sha256:dd026e4ff8d22cb016ed2130bc738b7d4b1da597ef93c074d2adb9e4dea08bc3
    pyudev==0.24.5 \
        --hash=sha256:a9c62d04a83472fb05ad5e014ef85933e5cf2fef193caf8b77bb7a9e8ded4812 \
        --hash=sha256:4e7faaec419b81a902d057568101819f448972c0cf448bb9c22203e4fc6a8eb9
    setproctitle==1.3.8 \
        --hash=sha256:d4289e209e805d7d276a534f062092974fbe6814889d4c132c247205ebb49a65 \
        --hash=sha256:8bb543b4b58ad839f7f0d335a7f4b40cef6989952e7239de3532de0b7771607e \
        --hash=sha256:4d6a0245679b74e0fda974edb672cd1f2351b0d762279b6776ca3a065c9322a4 \
        --hash=sha256:394aca04e9f11c469f4f29d25a40a79eb4b8c9a72f438ba6390b776590f89757 \
        --hash=sha256:8879d303d4e3559efdba033ff198c6869010f7958412ec2047674881859fdd7f \
        --hash=sha256:f7de4da27fa4481e8a7a4ef58c908ffd2b996847c3d7fbf27b5c53ce0984c408 \
        --hash=sha256:38310d9cf94959e39d22fdc0154c66c8bdbadfa790c524b04cb36da6333c7507 \
        --hash=sha256:a279b136ed97407209d2dc9c30d1e65405d1a4a06ab162cedd9c4159b51f8f20 \
        --hash=sha256:322b4643f98c824b17dbf2ddb07ea7a37def8cc9e18adee320befce4bdffa271 \
        --hash=sha256:9e36ee7300584a53fd7ac5f3853323411bde1cf6c081921bd3754a73b4071245 \
        --hash=sha256:cafe209d064a6efb88cb45a03e97981ff8832802b2b5d009dde0197a3b7b41c8
    numpy==2.5.5 \
        --hash=sha256:ae2b8285d0b4eed24739c3ca9ec0fa424a0247489c01e1d5fe2815a599e11d33 \
        --hash=sha256:824025655df929268bfe6b47ed91a00d14209a6f760847cf150be446829e1ce4 \
        --hash=sha256:cc6eb7502facce90349b4097a26821af224aaa0ab36e78304711cdb544352882 \
        --hash=sha256:c48960d420e90cf305cb1fde0d4e6082cc90512cda87a9acf0b6e04e91cf4abe \
        --hash=sha256:e99bf8a3d54693f2063fa6c7d13955d460a9f543d9dbc80e69a92da288259b28 \
        --hash=sha256:479e43c183049ec1a820eeb36549e493924f56b3e893a1d5865d0fff12abad47 \
        --hash=sha256:a207eb88a18e30add597c366c1db7e79f48fc94084b8e7dbd0eefb95a645db12 \
        --hash=sha256:9c3e1ac3cd5d3329f4d38709ff4c21f0621bbe8779c094d6de8ec8347246fcdc \
        --hash=sha256:178cb1eaed819b2cb4e398c554b0776d1499f307e30cb58b9bae1921de35dae6 \
        --hash=sha256:b6e30929e3443f46aa7be2749fb003fefbbad6b6a1e2168bf8850a55b657914a \
        --hash=sha256:5cddc243c75114ba845f01b1f87aca1572dbf7b6c2d88636ed3e1d2bccd7f1bf
    EOF
        "${VENV_DIR}/bin/python3" -m pip install -q --upgrade --require-hashes --no-deps \
            -r "${VENV_DIR}/requirements.txt"
        "${VENV_DIR}/bin/python3" -m pip install -q --no-deps --no-build-isolation \
            "${src}/daemon" "${src}/pylib"

        install -m 0644 "${src}/daemon/resources/razer.conf" "${DATA_DIR}/razer.conf.example"
        if [ ! -f "${CONF_DIR}/razer.conf" ]; then
            install -m 0644 "${DATA_DIR}/razer.conf.example" "${CONF_DIR}/razer.conf"
        fi
        {
            printf '#!%s/bin/python3\n' "$VENV_DIR"
            tail -n +2 "${src}/daemon/run_openrazer_daemon.py"
        } >"${BIN_DIR}/openrazer-daemon"
        chmod 0755 "${BIN_DIR}/openrazer-daemon"

        sed "s|##PREFIX##|${HOME}/.local|g" \
            "${src}/daemon/resources/openrazer-daemon.systemd.service.in" \
            >"${UNIT_DIR}/openrazer-daemon.service"
        sed "s|##PREFIX##|${HOME}/.local|g" \
            "${src}/daemon/resources/org.razer.service.in" \
            >"${DBUS_DIR}/org.razer.service"

        ensure_plugdev
        systemctl --user daemon-reload
        if id -nG | grep -qw plugdev && systemctl --user enable --now openrazer-daemon.service 2>/dev/null; then
            echo "OpenRazer daemon installed and running."
        else
            systemctl --user enable openrazer-daemon.service
            echo "OpenRazer daemon installed and enabled. Please re-login or reboot for plugdev group membership to apply."
        fi
    }

    uninstall_openrazer() {
        systemctl --user disable --now openrazer-daemon.service || true
        rm -f "${BIN_DIR}/openrazer-daemon" \
              "${UNIT_DIR}/openrazer-daemon.service" \
              "${DBUS_DIR}/org.razer.service"
        rm -rf "$VENV_DIR" "${DATA_DIR}/razer.conf.example"
        if flatpak_installed xyz.z3ntu.razergenie; then
            flatpak --system remove -y xyz.z3ntu.razergenie
        fi
        if flatpak_installed app.polychromatic.controller; then
            flatpak --system remove -y app.polychromatic.controller
        fi
        systemctl --user daemon-reload || true
        echo "OpenRazer user daemon uninstalled."
    }

    case "$OPTION" in
        help)
            echo "Usage: ujust install-openrazer [status|install|install-razer-genie|install-polychromatic|uninstall]"
            ;;
        status)
            get_status
            ;;
        install)
            install_openrazer "None"
            ;;
        install-razer-genie)
            install_openrazer "Razer Genie"
            ;;
        install-polychromatic)
            install_openrazer "Polychromatic"
            ;;
        uninstall)
            uninstall_openrazer
            ;;
        "")
            echo "OpenRazer status: $(get_status)"
            if command -v gum >/dev/null 2>&1; then
                choice="$(gum choose "Install" "Uninstall" "Exit")"
            else
                choice="Install"
            fi
            case "$choice" in
                Install) install_openrazer ;;
                Uninstall) uninstall_openrazer ;;
                *) echo "No changes made." ;;
            esac
            ;;
        *)
            echo "Unknown option: $OPTION" >&2
            exit 2
            ;;
    esac
