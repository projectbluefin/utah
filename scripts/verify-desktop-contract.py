#!/usr/bin/env python3
"""Verify Utah's non-RPM desktop contract.

The checker runs inside a composed image for runtime verification, while
``--check`` validates the contract itself in source-only CI. RPM parity remains
in verify-rpm-contract.py; this covers Utah identity, Bluefin desktop defaults,
GSettings overrides, Flatpak policy, and required service enablement.
"""

from __future__ import annotations

import argparse
import configparser
import json
import re
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Any


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)


def read_os_release(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key] = value.strip().strip('"')
    return values


def verify_values(
    name: str, actual: dict[str, Any], expected: dict[str, str], patterns: dict[str, str]
) -> list[str]:
    errors: list[str] = []
    for key, value in expected.items():
        if actual.get(key) != value:
            errors.append(f"{name} {key} must be {value!r}, got {actual.get(key)!r}")
    for key, pattern in patterns.items():
        value = str(actual.get(key, ""))
        if not re.fullmatch(pattern, value):
            errors.append(f"{name} {key} must match {pattern!r}, got {value!r}")
    return errors


# Apps configure-services.sh appends to Common's Brewfile. None today: Dakota
# dropped BudsLink and its companion extension (#1950).
UTAH_FLATPAK_APPENDS: tuple[str, ...] = ()


def parse_brewfile(path: Path) -> list[str]:
    app_pattern = re.compile(r'^flatpak\s+"([^"]+)"\s*$')
    apps: list[str] = []
    for line in path.read_text().splitlines():
        match = app_pattern.match(line.strip())
        if match:
            apps.append(match.group(1))
    return apps


def apply_utah_flatpak_appends(apps: list[str]) -> list[str]:
    """Return apps with Utah's configure-services.sh Brewfile appends applied."""
    result = list(apps)
    for app in UTAH_FLATPAK_APPENDS:
        if app not in result:
            result.append(app)
    return result


def compare_flatpaks(actual_apps: list[str], expected_apps: list[str]) -> str | None:
    """Return an error string if actual_apps differs from expected_apps, else None."""
    if actual_apps == expected_apps:
        return None
    missing = [app for app in expected_apps if app not in actual_apps]
    extra = [app for app in actual_apps if app not in expected_apps]
    return (
        "Flatpak Brewfile differs from the contract"
        f" (missing: {', '.join(missing) or 'none'}; extra: {', '.join(extra) or 'none'})"
    )


def unit_enabled(unit: str) -> bool:
    try:
        result = subprocess.run(
            ["systemctl", "is-enabled", unit], capture_output=True, text=True, check=False
        )
        return result.returncode == 0 and result.stdout.strip() in {"enabled", "enabled-runtime"}
    except FileNotFoundError:
        return False


def user_unit_enabled(unit: str) -> bool:
    """Enabled for every user (systemctl --global), where desktop audio lives."""
    try:
        result = subprocess.run(
            ["systemctl", "--global", "is-enabled", unit], capture_output=True, text=True, check=False
        )
        return result.returncode == 0 and result.stdout.strip() in {"enabled", "enabled-runtime"}
    except FileNotFoundError:
        return False


def user_unit_wanted_by(target: str, unit: str) -> bool:
    """True when `unit` is linked into `<target>.wants/` under a user unit dir.

    Matches static vendor links such as GNOME OS's
    `/usr/lib/systemd/user/gnome-session.target.wants/oo7-daemon.service`.
    Rejects missing, dangling, non-symlink, wrong-target or masked entries.
    """
    etc_override = Path("/etc/systemd/user") / unit
    if etc_override.is_symlink() and etc_override.resolve() == Path("/dev/null"):
        return False
    for base in ("/etc/systemd/user", "/usr/lib/systemd/user"):
        link = Path(base) / f"{target}.wants" / unit
        if not link.is_symlink():
            continue
        resolved = link.resolve()
        if resolved == Path("/dev/null"):
            continue
        if resolved.is_file() and resolved.name == unit:
            return True
    return False


def unit_masked(unit: str, root: Path = Path("/")) -> bool:
    usr_lib_path = root / "usr/lib/systemd/system" / unit
    if usr_lib_path.is_symlink() and usr_lib_path.resolve() == Path("/dev/null"):
        return True
    etc_path = root / "etc/systemd/system" / unit
    if etc_path.is_symlink() and etc_path.resolve() == Path("/dev/null"):
        return True
    if root == Path("/"):
        try:
            result = subprocess.run(
                ["systemctl", "is-enabled", unit], capture_output=True, text=True, check=False
            )
            return result.stdout.strip() == "masked"
        except FileNotFoundError:
            return False
    return False


def unit_disabled(unit: str, root: Path = Path("/")) -> bool:
    """True when a unit is deliberately kept off: masked, disabled, static or absent.

    This is the negative half of the service contract: the enabled/user_enabled
    and masked lists assert what must be on, this asserts what must stay off. A
    unit that is merely absent (its package not installed) is also off, so it
    counts here. A static unit has no [Install] section, so it cannot be enabled
    at all (ipp-usb.service is started only by udev on device hotplug).
    """
    if unit_masked(unit, root):
        return True
    try:
        result = subprocess.run(
            ["systemctl", "is-enabled", unit], capture_output=True, text=True, check=False
        )
        return result.stdout.strip() in {"disabled", "static", "not-found"}
    except FileNotFoundError:
        return False


def decoder_load_error(element: str) -> str | None:
    """Return why a GStreamer element does not load, or None when it does.

    Fails closed: a missing gst-inspect-1.0 is an error, not a pass.
    """
    try:
        probe = subprocess.run(
            ["gst-inspect-1.0", element], capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return f"media decoder {element!r} cannot be probed: gst-inspect-1.0 is missing"
    if probe.returncode != 0:
        return f"media decoder {element!r} failed to load: {probe.stderr.strip()}"
    return None


def missing_ffmpeg_decoders(names: list[str]) -> list[str]:
    """Return an error for each declared decoder `ffmpeg -decoders` lacks.

    Fails closed: a missing or failing ffmpeg is an error, not a pass.
    """
    try:
        probe = subprocess.run(
            ["ffmpeg", "-hide_banner", "-decoders"], capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return ["FFmpeg decoders cannot be listed: ffmpeg is missing"]
    if probe.returncode != 0:
        return [f"FFmpeg decoders cannot be listed: {probe.stderr.strip()}"]
    # Each decoder line is "<capability flags> <name> <description>", below a
    # " ------" rule that ends the flag legend.
    _, _, table = probe.stdout.partition(" ------\n")
    listed = {fields[1] for fields in (line.split() for line in table.splitlines()) if len(fields) > 1}
    return [f"FFmpeg does not list native decoder {name!r}" for name in names if name not in listed]


def missing_selinux_modules(modules: list[str]) -> list[str]:
    """Return an error for each declared policy module `semodule -l` lacks.

    Fails closed: a missing or failing semodule is an error, not a pass.
    """
    try:
        probe = subprocess.run(["semodule", "-l"], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return ["SELinux modules cannot be listed: semodule is missing"]
    if probe.returncode != 0:
        return [f"SELinux modules cannot be listed: {probe.stderr.strip()}"]
    loaded = {line.split()[0] for line in probe.stdout.splitlines() if line.strip()}
    return [f"SELinux policy module is not loaded: {module}" for module in modules if module not in loaded]


OVERRIDE_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")
GSETTINGS_VALUE_KEY = re.compile(r"^[A-Za-z0-9_.-]+ [A-Za-z0-9-]+$")


def override_section_errors(schema_dir: Path, allowed: dict[str, str]) -> tuple[list[str], int]:
    """Check that every override section in schema_dir names an installed schema.

    glib-compile-schemas drops an override section whose schema no
    *.gschema.xml in the directory declares, and ignores a second file that
    declares an existing schema id, both without a message or a non-zero exit.
    `allowed` maps schema ids that may stay unresolved to the reason; an entry
    that resolves, or that no override names, is stale and also an error.
    Returns the errors and the number of override sections that resolved.
    """
    errors: list[str] = []
    declared: dict[str, list[str]] = {}
    for schema_file in sorted(schema_dir.glob("*.gschema.xml")):
        try:
            schemalist = ElementTree.parse(schema_file).getroot()
        except (OSError, ElementTree.ParseError) as exc:
            errors.append(f"unreadable GSettings schema {schema_file}: {exc}")
            continue
        for schema in schemalist.iter("schema"):
            if schema.get("id"):
                declared.setdefault(schema.get("id"), []).append(schema_file.name)
    for schema_id, files in sorted(declared.items()):
        if len(files) > 1:
            errors.append(
                f"GSettings schema {schema_id} is declared by {', '.join(files)};"
                " glib-compile-schemas keeps one and silently ignores the rest"
            )

    overridden: dict[str, list[str]] = {}
    for override in sorted(schema_dir.glob("*.gschema.override")):
        for line in override.read_text().splitlines():
            match = OVERRIDE_SECTION.match(line)
            if match:
                # [schema:DESKTOP] limits a section to one desktop.
                schema_id = match.group(1).split(":", 1)[0].strip()
                overridden.setdefault(schema_id, []).append(override.name)

    resolved = 0
    for schema_id, files in sorted(overridden.items()):
        if schema_id in declared:
            resolved += len(files)
        elif schema_id not in allowed:
            errors.append(
                f"{', '.join(files)} overrides {schema_id}, but no installed schema declares it;"
                " glib-compile-schemas silently drops the section"
            )
    for schema_id in sorted(allowed):
        if schema_id in declared:
            errors.append(f"allowed unresolved override {schema_id} is installed now; remove it from the allowlist")
        elif schema_id not in overridden:
            errors.append(f"allowed unresolved override {schema_id} is not overridden any more; remove it from the allowlist")
    return errors, resolved


def dconf_section_path_errors(
    schema_dir: Path, dconf_files: list[str], allowed: dict[str, str]
) -> tuple[list[str], int]:
    """Check that every [section] in each dconf keyfile matches an installed schema path.

    dconf silently ignores a section header whose path no installed schema
    declares, so keys under a mistyped or retired path fall back to compiled
    defaults without error. Fails closed on missing, unreadable, or empty
    keyfiles rather than letting `configparser.read` skip them silently.
    `allowed` maps unresolved section paths to the reason; an entry that
    resolves, or that no checked file names any more, is stale and also an
    error. Returns the errors and the number of dconf sections that resolved.
    """
    errors: list[str] = []
    declared_paths: set[str] = set()
    for schema_file in sorted(schema_dir.glob("*.gschema.xml")):
        try:
            schemalist = ElementTree.parse(schema_file).getroot()
        except (OSError, ElementTree.ParseError):
            # Unreadable schemas are reported by override_section_errors.
            continue
        for schema in schemalist.iter("schema"):
            schema_path = schema.get("path")
            if schema_path:
                declared_paths.add(schema_path.strip("/"))

    seen_sections: dict[str, list[str]] = {}
    for dconf_file in dconf_files:
        path = Path(dconf_file)
        if not path.is_file():
            errors.append(f"dconf file is missing: {dconf_file}")
            continue
        config = configparser.ConfigParser(interpolation=None)
        try:
            config.read_string(path.read_text(encoding="utf-8"), source=dconf_file)
        except (OSError, configparser.Error) as exc:
            errors.append(f"unreadable dconf file {dconf_file}: {exc}")
            continue
        sections = config.sections()
        if not sections:
            errors.append(f"dconf file has no sections: {dconf_file}")
            continue
        for section in sections:
            normalized = section.strip("/")
            seen_sections.setdefault(normalized, []).append(dconf_file)

    normalized_allowed = {key.strip("/"): reason for key, reason in allowed.items()}
    resolved = 0
    for section_path, files in sorted(seen_sections.items()):
        if section_path in declared_paths:
            resolved += len(files)
        elif section_path not in normalized_allowed:
            errors.append(
                f"{', '.join(files)} sets section [{section_path}], but no installed schema"
                f" declares path '/{section_path}/'; dconf silently ignores its keys"
            )
    for section_path in sorted(normalized_allowed):
        if section_path in declared_paths:
            errors.append(
                f"allowed unresolved dconf section {section_path} matches an installed schema now;"
                " remove it from the allowlist"
            )
        elif section_path not in seen_sections:
            errors.append(
                f"allowed unresolved dconf section {section_path} is not in any checked dconf file"
                " any more; remove it from the allowlist"
            )
    return errors, resolved


def gsettings_value_error(schema: str, key: str, expected: str) -> str | None:
    """Return why `gsettings get schema key` does not print expected, or None.

    Fails closed: a missing gsettings is an error, not a pass.
    """
    try:
        probe = subprocess.run(["gsettings", "get", schema, key], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return f"GSettings {schema} {key} cannot be read: gsettings is missing"
    if probe.returncode != 0:
        return f"GSettings {schema} {key} cannot be read: {probe.stderr.strip()}"
    actual = probe.stdout.strip()
    if actual != expected:
        return f"GSettings {schema} {key} is {actual}, expected {expected}"
    return None


def validate_contract(contract: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for section in ("branding", "configuration", "flatpak", "services"):
        if section not in contract:
            errors.append(f"missing [{section}] section")
    for section in ("branding", "configuration", "flatpak"):
        for file_name in contract.get(section, {}).get("files", []):
            if not Path(file_name).is_absolute():
                errors.append(f"{section} file must be absolute: {file_name}")
    flatpak = contract.get("flatpak", {})
    apps = flatpak.get("apps", [])
    if not apps:
        errors.append("Flatpak app contract must not be empty")
    if len(apps) != len(set(apps)):
        errors.append("Flatpak app contract contains duplicate IDs")
    if not str(flatpak.get("brewfile", "")).startswith("/"):
        errors.append("Flatpak Brewfile path must be absolute")
    gsettings = contract.get("gsettings")
    if gsettings is not None:
        if not str(gsettings.get("schema_dir", "")).startswith("/"):
            errors.append("GSettings schema_dir must be absolute")
        dconf_files = gsettings.get("dconf_files")
        if dconf_files is not None:
            if not isinstance(dconf_files, list) or not all(
                isinstance(file_name, str) and Path(file_name).is_absolute() for file_name in dconf_files
            ):
                errors.append("GSettings dconf_files must be a list of absolute paths")
            elif len(dconf_files) != len(set(dconf_files)):
                errors.append("GSettings dconf_files contains duplicate paths")
        for schema_id, reason in gsettings.get("unresolved_overrides", {}).items():
            if not isinstance(reason, str) or not reason.strip():
                errors.append(f"allowed unresolved override {schema_id} needs a reason")
        for section_path, reason in gsettings.get("unresolved_dconf_sections", {}).items():
            if not isinstance(reason, str) or not reason.strip():
                errors.append(f"allowed unresolved dconf section {section_path} needs a reason")
        for name, value in gsettings.get("values", {}).items():
            if not GSETTINGS_VALUE_KEY.match(name) or not isinstance(value, str):
                errors.append(f"GSettings value must be 'schema key' = \"value\": {name!r}")
    selinux = contract.get("selinux")
    if selinux is not None:
        modules = selinux.get("modules")
        if not isinstance(modules, list) or not modules or not all(
            isinstance(module, str) and module for module in modules
        ):
            errors.append("SELinux modules must be a non-empty list of module names")
        elif len(modules) != len(set(modules)):
            errors.append("SELinux module contract contains duplicate names")
    user_wants = contract.get("services", {}).get("user_wants")
    if user_wants is not None:
        if not isinstance(user_wants, dict) or not user_wants:
            errors.append("services.user_wants must be a non-empty table of target -> unit list")
        else:
            for target, units in user_wants.items():
                if not isinstance(target, str) or not target.endswith(".target"):
                    errors.append(f"services.user_wants target must end with .target: {target!r}")
                if not isinstance(units, list) or not units or not all(
                    isinstance(unit, str) and unit for unit in units
                ):
                    errors.append(f"services.user_wants[{target!r}] must be a non-empty list of unit names")
                elif len(units) != len(set(units)):
                    errors.append(f"services.user_wants[{target!r}] contains duplicate unit names")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="validate contract syntax only")
    modes.add_argument("--flatpaks", type=Path, metavar="BREWFILE", help="print declared Flatpak IDs")
    modes.add_argument(
        "--compare-flatpaks",
        type=Path,
        metavar="BREWFILE",
        help="compare a Common Brewfile (plus Utah appends) with [flatpak].apps in the contract",
    )
    modes.add_argument(
        "--services",
        choices=("enabled", "user_enabled", "disabled"),
        help="print one [services] list of the contract, one unit per line",
    )
    parser.add_argument("contract", type=Path, nargs="?")
    args = parser.parse_args()
    if args.flatpaks is not None:
        if args.contract is not None:
            parser.error("--flatpaks does not take a contract argument")
        try:
            apps = parse_brewfile(args.flatpaks)
        except OSError as exc:
            fail(str(exc))
            return 1
        for app in apps:
            print(app)
        return 0
    if args.contract is None:
        parser.error("contract is required unless --flatpaks is given")

    contract = tomllib.loads(args.contract.read_text())
    if args.services is not None:
        for unit in contract.get("services", {}).get(args.services, []):
            print(unit)
        return 0
    errors = validate_contract(contract)
    if args.check:
        for error in errors:
            fail(error)
        if not errors:
            print("desktop contract syntax is valid")
        return int(bool(errors))
    if args.compare_flatpaks is not None:
        if errors:
            for error in errors:
                fail(error)
            return 1
        try:
            common_apps = parse_brewfile(args.compare_flatpaks)
        except OSError as exc:
            fail(str(exc))
            return 1
        actual_apps = apply_utah_flatpak_appends(common_apps)
        expected_apps = contract["flatpak"]["apps"]
        error = compare_flatpaks(actual_apps, expected_apps)
        if error:
            fail(error)
            return 1
        print(f"Flatpak contract matches: {len(expected_apps)} Flatpaks")
        return 0

    branding = contract["branding"]
    configuration = contract["configuration"]
    flatpak = contract["flatpak"]
    services = contract["services"]

    for section in (branding, configuration, flatpak):
        for file_name in section.get("files", []):
            if not Path(file_name).is_file():
                errors.append(f"required file is missing: {file_name}")

    # /usr/lib/os-release is the canonical file; /etc/os-release is what the
    # GNOME About panel reads. On bases where it is a regular file rather than a
    # symlink, it can keep the base identity, so both must satisfy the contract.
    for os_release_path in ("/usr/lib/os-release", "/etc/os-release"):
        if not Path(os_release_path).is_file():
            errors.append(f"required file is missing: {os_release_path}")
            continue
        errors.extend(
            verify_values(
                os_release_path,
                read_os_release(Path(os_release_path)),
                branding.get("os_release", {}),
                branding.get("os_release_patterns", {}),
            )
        )

    image_info_path = Path("/usr/share/ublue-os/image-info.json")
    if image_info_path.is_file():
        try:
            image_info = json.loads(image_info_path.read_text())
        except json.JSONDecodeError as exc:
            errors.append(f"invalid image-info.json: {exc}")
        else:
            errors.extend(
                verify_values(
                    "image-info",
                    image_info,
                    branding.get("image_info", {}),
                    branding.get("image_info_patterns", {}),
                )
            )

    for file_name, expected_lines in configuration.get("file_contains", {}).items():
        path = Path(file_name)
        if not path.is_file():
            continue
        content = path.read_text()
        for expected in expected_lines:
            if expected not in content:
                errors.append(f"{file_name} is missing required setting: {expected!r}")

    brewfile = Path(flatpak["brewfile"])
    if brewfile.is_file():
        error = compare_flatpaks(parse_brewfile(brewfile), flatpak["apps"])
        if error:
            errors.append(error)

    remote = Path(flatpak["remote"])
    if remote.is_file() and f"Url={flatpak['remote_url']}" not in remote.read_text():
        errors.append(f"{remote} does not configure {flatpak['remote_url']}")

    for unit in services.get("enabled", []):
        if not unit_enabled(unit):
            errors.append(f"required service is not enabled: {unit}")

    for unit in services.get("user_enabled", []):
        if not user_unit_enabled(unit):
            errors.append(f"required user service is not enabled globally: {unit}")

    user_wants = services.get("user_wants", {})
    user_wants_count = 0
    if isinstance(user_wants, dict):
        for target, units in user_wants.items():
            if not isinstance(units, list):
                continue
            for unit in units:
                user_wants_count += 1
                if not user_unit_wanted_by(target, unit):
                    errors.append(f"required user service is not wanted by {target}: {unit}")

    # Opt-in per-user daemons: shipped, but no user gets them unasked.
    for unit in services.get("user_disabled", []):
        if user_unit_enabled(unit):
            errors.append(f"user service must not be enabled globally: {unit}")

    for unit in services.get("masked", []):
        if not unit_masked(unit):
            errors.append(f"required service is not masked: {unit}")

    for unit in services.get("disabled", []):
        if not unit_disabled(unit):
            errors.append(f"service must be disabled: {unit}")

    media = contract.get("media", {})
    decoders = media.get("decoders", [])
    for element in decoders:
        error = decoder_load_error(element)
        if error:
            errors.append(error)
    ffmpeg_decoders = media.get("ffmpeg_decoders", [])
    if ffmpeg_decoders:
        errors.extend(missing_ffmpeg_decoders(ffmpeg_decoders))

    # Malformed [selinux] entries are already in errors from validate_contract.
    selinux_modules = contract.get("selinux", {}).get("modules", [])
    if isinstance(selinux_modules, list) and selinux_modules:
        errors.extend(missing_selinux_modules(selinux_modules))

    # Malformed [gsettings] entries are already in errors from validate_contract.
    gsettings = contract.get("gsettings")
    resolved_overrides = 0
    resolved_dconf = 0
    dconf_files: list[str] = []
    gsettings_values = {}
    if gsettings is not None:
        schema_dir = Path(str(gsettings.get("schema_dir", "")))
        raw_dconf_files = gsettings.get("dconf_files", [])
        if isinstance(raw_dconf_files, list) and all(isinstance(f, str) for f in raw_dconf_files):
            dconf_files = raw_dconf_files
        unresolved_dconf = gsettings.get("unresolved_dconf_sections", {})
        if schema_dir.is_absolute() and schema_dir.is_dir():
            override_errors, resolved_overrides = override_section_errors(
                schema_dir, gsettings.get("unresolved_overrides", {})
            )
            errors.extend(override_errors)
            if dconf_files or unresolved_dconf:
                dconf_errors, resolved_dconf = dconf_section_path_errors(
                    schema_dir, dconf_files, unresolved_dconf
                )
                errors.extend(dconf_errors)
        elif schema_dir.is_absolute():
            errors.append(f"GSettings schema directory is missing: {schema_dir}")
        gsettings_values = gsettings.get("values", {})
        for name, expected in gsettings_values.items():
            if not GSETTINGS_VALUE_KEY.match(name) or not isinstance(expected, str):
                continue
            schema, key = name.split(" ", 1)
            error = gsettings_value_error(schema, key, expected)
            if error:
                errors.append(error)

    for error in errors:
        fail(error)
    if errors:
        return 1
    masked_count = len(services.get("masked", []))
    masked_msg = f", {masked_count} masked services" if masked_count else ""
    disabled_count = len(services.get("disabled", []))
    disabled_msg = f", {disabled_count} disabled services" if disabled_count else ""
    user_wants_msg = f", {user_wants_count} user target wants" if user_wants_count else ""
    decoder_msg = f", {len(decoders)} media decoders" if decoders else ""
    ffmpeg_msg = f", {len(ffmpeg_decoders)} FFmpeg decoders" if ffmpeg_decoders else ""
    selinux_msg = f", {len(selinux_modules)} SELinux modules" if selinux_modules else ""
    dconf_msg = f", {resolved_dconf} dconf sections" if dconf_files else ""
    gsettings_msg = (
        f", {resolved_overrides} GSettings override sections, {len(gsettings_values)} GSettings values{dconf_msg}"
        if gsettings is not None
        else ""
    )
    print(
        f"Utah desktop contract passed: {len(flatpak['apps'])} Flatpaks, "
        f"{len(services.get('enabled', []))} enabled services, "
        f"{len(services.get('user_enabled', []))} user services{user_wants_msg}{masked_msg}{disabled_msg}{decoder_msg}"
        f"{ffmpeg_msg}{selinux_msg}{gsettings_msg}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
