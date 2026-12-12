#!/usr/bin/env bash
# Report what this machine's Secure Boot chain actually is, and reseal the
# TPM2 keyslot when the firmware's policy moves.
#
# Utah ships no signing key of its own (owner decision 2026-11-20, #1225). The
# chain is Fedora's: shim and GRUB come from `fedora-44-updates`, and main and
# nvidia use Fedora's signed kernel. Signing systemd-boot and out-of-tree
# modules is being taken upstream in Hummingbird (#1380, #1381). Utah has no
# key to enroll, and these commands only read firmware and boot state:
#
#   utah-secure-boot status      the chain as booted  (ujust secure-boot-status)
#   utah-secure-boot anticheat   Easy Anti-Cheat v2's two checks (ujust check-anticheat)
#   utah-secure-boot reseal      re-seal the LUKS TPM2 keyslot (ujust reseal-tpm-unlock)
#
# Both reports exit 0 on a machine that fails the checks: they report the
# machine, they do not gate it. The two that must still fail are the recipes
# that would write firmware state, and Utah has nothing to write.
#
# Every absolute path is read under ${UTAH_ROOT:-} so tests/test_secure_boot.py
# can drive the report against a fixture tree. The default, empty root, is the
# live system.
set -uo pipefail

ROOT="${UTAH_ROOT:-}"
EFIVARS="${ROOT}/sys/firmware/efi/efivars"
EFI_FIRMWARE="${ROOT}/sys/firmware/efi"
BOOT="${ROOT}/boot"
LOCKDOWN="${ROOT}/sys/kernel/security/lockdown"
CMDLINE="${ROOT}/proc/cmdline"
TPM_DEVICE="${ROOT}/sys/class/tpm/tpm0"

# The gnome-setup install medium seals the LUKS keyslot to PCR 7 (repart.d
# `TPM2PCRs=7`, see docs/adr/0001-image-based-installer.md). A reseal has to
# use the same policy, or the next boot asks for the recovery key instead of
# unlocking.
TPM2_PCRS=7

# The EFI variable names are firmware constants, not paths.
SECURE_BOOT_VARIABLE="SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
LOADER_INFO_VARIABLE="LoaderInfo-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"

die() {
    echo "error: $*" >&2
    exit 1
}

pe_signature() {
    # Fedora's kernel is a PE image (the EFI stub) and a signed one carries a
    # certificate table in its optional header. sbsigntools is not in the
    # image, and adding a package to read a header would be a bigger change
    # than reading the header.
    python3 - "$1" <<'PY' 2>/dev/null || echo unknown
import struct
import sys

try:
    with open(sys.argv[1], "rb") as handle:
        data = handle.read(8192)
except OSError:
    print("unknown")
    raise SystemExit

if len(data) < 0x40 or data[:2] != b"MZ":
    print("unknown")
    raise SystemExit

pe = struct.unpack_from("<I", data, 0x3C)[0]
if data[pe:pe + 4] != b"PE\0\0":
    print("unknown")
    raise SystemExit

optional = pe + 4 + 20
magic = struct.unpack_from("<H", data, optional)[0]
# PE32+ has 0x70 bytes before its data directories, PE32 has 0x60.
directories = optional + (0x70 if magic == 0x20B else 0x60)
security = directories + 4 * 8          # entry 4 is the certificate table
if security + 8 > len(data):
    print("unknown")
    raise SystemExit

print("signed" if struct.unpack_from("<I", data, security + 4)[0] else "unsigned")
PY
}

loaded_modules() {
    if command -v lsmod >/dev/null 2>&1; then
        lsmod | tail -n +2 | cut -d' ' -f1
    elif [[ -r "${ROOT}/proc/modules" ]]; then
        cut -d' ' -f1 "${ROOT}/proc/modules"
    fi
}

sb_state="unknown"
sb_detail=""

probe_firmware() {
    local output=""
    if command -v mokutil >/dev/null 2>&1; then
        output="$(mokutil --sb-state 2>&1)"
    fi
    case "$output" in
        *"SecureBoot enabled"*) sb_state="enabled" ;;
        *"SecureBoot disabled"*) sb_state="disabled" ;;
    esac
    if [[ "$sb_state" != "unknown" ]]; then
        sb_detail="Secure Boot ${sb_state}"
        [[ "$output" == *"Setup Mode"* ]] && \
            sb_detail+=", setup mode (no platform key enrolled)"
        return
    fi
    if [[ -r "${EFIVARS}/${SECURE_BOOT_VARIABLE}" ]]; then
        # Four attribute bytes, then the value: 1 is on, 0 is off.
        local value=""
        value="$(od -An -t u1 -j 4 -N 1 "${EFIVARS}/${SECURE_BOOT_VARIABLE}" 2>/dev/null \
            | tr -d '[:space:]')"
        case "$value" in
            1) sb_state="enabled" ;;
            0) sb_state="disabled" ;;
        esac
        if [[ "$sb_state" != "unknown" ]]; then
            sb_detail="Secure Boot ${sb_state} (from the SecureBoot EFI variable)"
            return
        fi
    fi
    if [[ -d "$EFI_FIRMWARE" ]]; then
        sb_detail="unknown (mokutil reported nothing and the SecureBoot variable is unreadable)"
    else
        sb_detail="not checked (not booted through UEFI: no ${EFI_FIRMWARE})"
    fi
}

loader="unknown"

probe_loader() {
    local output="" product=""
    if command -v bootctl >/dev/null 2>&1; then
        output="$(bootctl status 2>/dev/null)"
        product="$(sed -n 's/^ *Product: *//p' <<<"$output" | head -n1)"
    fi
    if [[ -n "$product" ]]; then
        loader="$product"
        return
    fi
    # A loader that implements systemd's boot loader interface publishes its
    # own name; GRUB does. Four attribute bytes, then UTF-16LE.
    if [[ -r "${EFIVARS}/${LOADER_INFO_VARIABLE}" ]] && command -v python3 >/dev/null 2>&1; then
        product="$(python3 -c 'import sys; print(open(sys.argv[1], "rb").read()[4:].decode("utf-16-le", "replace").rstrip(chr(0)))' \
            "${EFIVARS}/${LOADER_INFO_VARIABLE}" 2>/dev/null)"
        if [[ -n "$product" ]]; then
            loader="$product"
            return
        fi
    fi
    if [[ ! -d "$EFI_FIRMWARE" ]]; then
        loader="unknown (not booted through UEFI)"
    else
        loader="unknown (the running boot loader published no LoaderInfo)"
    fi
}

kernel_detail=""

probe_kernel() {
    local image="" verdict="" release="" candidate=""
    release="$(uname -r)"
    # bootc deploys the kernel it boots from /usr/lib/modules/<release>/vmlinuz.
    # An installed system's /boot is the boot partition the installer writes
    # (composefs keeps `linux /bootc_composefs-<digest>/vmlinuz` there), and the
    # image ships /boot empty (scripts/clean-stage.sh), so /boot/vmlinuz-<release>
    # only exists outside a bootc deployment, such as the ISO's OGC kernel.
    for candidate in "${ROOT}/usr/lib/modules/${release}/vmlinuz" \
                     "${BOOT}/vmlinuz-${release}"; do
        if [[ -r "$candidate" ]]; then
            image="$candidate"
            break
        fi
    done
    if [[ -z "$image" ]]; then
        kernel_detail="not checked (no kernel image for ${release} under /usr/lib/modules or /boot)"
        return
    fi
    if command -v sbverify >/dev/null 2>&1; then
        if sbverify --list "$image" >/dev/null 2>&1; then
            verdict="signed"
        else
            verdict="unsigned"
        fi
    elif command -v python3 >/dev/null 2>&1; then
        verdict="$(pe_signature "$image")"
    fi
    case "$verdict" in
        signed|unsigned) kernel_detail="${image} is ${verdict}" ;;
        *) kernel_detail="${image}: signature not checked (no sbverify or python3)" ;;
    esac
}

module_count=0
module_detail=""
module_lines=()

probe_modules() {
    local name path signer
    if ! command -v modinfo >/dev/null 2>&1; then
        module_detail="not checked (modinfo is not installed)"
        return
    fi
    while read -r name; do
        [[ -n "$name" ]] || continue
        path="$(modinfo -n "$name" 2>/dev/null)" || continue
        [[ -n "$path" ]] || continue
        # In-tree modules are signed as part of the kernel image, so they say
        # nothing about what Utah added on top of it.
        case "$path" in
            */kernel/*) continue ;;
        esac
        signer="$(modinfo -F signer "$path" 2>/dev/null)"
        module_count=$((module_count + 1))
        module_lines+=("$(printf '%s: %s' "$name" "${signer:-unsigned}")")
    done < <(loaded_modules)
    if (( module_count == 0 )); then
        module_detail="no out-of-tree modules loaded"
    else
        module_detail="${module_count} out-of-tree loaded"
    fi
}

lockdown_state=""
lockdown_detail=""

probe_lockdown() {
    local value="" karg=""
    if [[ -r "$LOCKDOWN" ]]; then
        # `[integrity] none confidentiality`: the brackets mark the active one.
        value="$(sed -n 's/.*\[\([^]]*\)\].*/\1/p' "$LOCKDOWN")"
    fi
    if [[ -n "$value" ]]; then
        lockdown_state="$value"
        lockdown_detail="$value"
    else
        lockdown_state=""
        lockdown_detail="unknown (${LOCKDOWN} is unreadable; securityfs is not mounted)"
    fi
    karg="$(grep -o 'lockdown=[^ ]*' "$CMDLINE" 2>/dev/null | head -n1)"
    if [[ -n "$karg" ]]; then
        lockdown_detail+=", from ${karg} on the kernel command line"
    else
        lockdown_detail+=", no lockdown= on the kernel command line"
    fi
}

status() {
    probe_firmware
    probe_loader
    probe_kernel
    probe_modules
    probe_lockdown

    local line
    echo "Secure Boot on this Utah machine"
    echo
    echo "  Firmware:    ${sb_detail}"
    echo "  Boot loader: ${loader}"
    echo "  Kernel:      ${kernel_detail}"
    echo "  Lockdown:    ${lockdown_detail}"
    echo "  Modules:     ${module_detail}"
    for line in "${module_lines[@]}"; do
        echo "                 - ${line}"
    done
    echo
    echo "Utah has no Secure Boot key of its own, so there is nothing here to enroll:"
    echo "shim and GRUB are Fedora's, and main and nvidia use Fedora's signed kernel."
    echo "Signing systemd-boot and out-of-tree modules is being taken upstream in"
    echo "Hummingbird (projectbluefin/utah#1380, #1381)."
}

anticheat() {
    probe_firmware
    probe_lockdown

    local -a missing=()
    local line
    echo "Easy Anti-Cheat for Linux v2 requirements on this machine"
    echo
    echo "  Firmware:    ${sb_detail}"
    echo "  Lockdown:    ${lockdown_detail}"
    echo

    if [[ "$sb_state" != "enabled" ]]; then
        if [[ "$sb_state" == "disabled" ]]; then
            missing+=("Secure Boot is off. No Utah flavor is tested with it on yet: main and nvidia boot Fedora's signed kernel, but the gaming flavors' OGC kernel and the NVIDIA and v4l2loopback modules are unsigned (projectbluefin/utah#1225, #1381).")
        else
            missing+=("Secure Boot state could not be read, so it cannot be counted as on.")
        fi
    fi
    case "$lockdown_state" in
        integrity|confidentiality) ;;
        none) missing+=("Kernel lockdown is not active. Boot with lockdown=integrity to add it; ujust kargs explains how to make that survive upgrades.") ;;
        *) missing+=("Kernel lockdown state could not be read, so it cannot be counted as active.") ;;
    esac

    if (( ${#missing[@]} == 0 )); then
        echo "This machine meets both requirements."
        return 0
    fi
    echo "This machine does not meet them yet:"
    for line in "${missing[@]}"; do
        echo "  - ${line}"
    done
    echo
    echo "Run ujust secure-boot-status for the rest of the chain."
}

root_source() {
    # An installed Utah system mounts a composefs image (or an ostree
    # deployment) as /, so the encrypted filesystem sits under /sysroot. The
    # project's own E2E reads it the same way (iso/raw/raw_e2e.py), and -v
    # drops btrfs's `[/subvol]` suffix, which cryptsetup does not take.
    local target="" source=""
    for target in /sysroot /; do
        source="$(findmnt -nvo SOURCE "$target" 2>/dev/null)"
        if [[ -n "$source" ]]; then
            printf '%s' "$source"
            return 0
        fi
    done
}

reseal() {
    local source="" status_output="" device=""
    source="$(root_source)"
    if [[ -z "$source" ]]; then
        echo "Cannot tell which device the root filesystem is on, so there is no LUKS keyslot to reseal."
        return 0
    fi
    if [[ "$source" != /dev/* ]]; then
        echo "The root filesystem is not on a block device (${source}), so there is no LUKS keyslot to reseal."
        return 0
    fi
    if [[ "$source" != /dev/mapper/* ]]; then
        echo "${source} is not an unlocked LUKS volume, so this machine's root is not encrypted and there is no TPM2 keyslot to reseal."
        return 0
    fi
    status_output="$(sudo cryptsetup status "$source" 2>/dev/null)"
    device="$(sed -n 's/^ *device: *//p' <<<"$status_output" | head -n1)"
    if [[ -z "$device" ]]; then
        die "cannot find the device behind ${source}; cryptsetup status reported nothing"
    fi
    if ! grep -Eq '^ *type: *LUKS2' <<<"$status_output"; then
        echo "${device} is not LUKS2, so there is no TPM2 keyslot to reseal."
        return 0
    fi
    if [[ ! -e "$TPM_DEVICE" ]]; then
        echo "No TPM 2.0 was found. This machine unlocks with its passphrase or recovery key, so there is no TPM2 keyslot to reseal."
        return 0
    fi

    cat <<EOF
Resealing the TPM2 keyslot of ${device} to PCR ${TPM2_PCRS}.

The gnome-setup install medium seals that keyslot to PCR ${TPM2_PCRS}, the firmware's
Secure Boot policy, so this is the reseal to run after changing Secure Boot,
its keys or the SBAT level in the firmware. Anything else about the firmware
can change PCR ${TPM2_PCRS} and require it again.

Your recovery key (or disk passphrase, on a machine without a TPM) is the only
other way in. If this reseal fails, that may be what you need to boot.
EOF

    local answer=""
    if command -v gum >/dev/null 2>&1; then
        if ! gum confirm "Reseal the TPM2 keyslot now?"; then
            echo "Left the TPM2 keyslot alone."
            return 0
        fi
    else
        printf 'Reseal the TPM2 keyslot now? [y/N] '
        read -r answer
        case "$answer" in
            [yY]*) ;;
            *) echo "Left the TPM2 keyslot alone."; return 0 ;;
        esac
    fi

    if ! sudo systemd-cryptenroll --wipe-slot=tpm2 --tpm2-device=auto \
        --tpm2-pcrs="$TPM2_PCRS" "$device"; then
        # systemd-cryptenroll wipes the old TPM2 slot only after the new
        # enrollment succeeds, so a failure leaves the slot's state unknown;
        # say that instead of claiming the disk lost it.
        die "systemd-cryptenroll failed; check 'sudo cryptsetup luksDump ${device}' before rebooting, and keep this disk's recovery key at hand"
    fi

    if sudo cryptsetup luksDump "$device" 2>/dev/null | grep -q 'systemd-tpm2'; then
        echo "TPM2 keyslot of ${device} resealed to PCR ${TPM2_PCRS}."
        return 0
    fi
    echo "warning: no systemd-tpm2 token is on ${device} after the reseal." >&2
    echo "Do not reboot without the recovery key for this disk." >&2
    return 1
}

case "${1:-}" in
    status) status ;;
    anticheat) anticheat ;;
    reseal) reseal ;;
    *)
        echo "usage: ${0##*/} status|anticheat|reseal" >&2
        exit 2
        ;;
esac
