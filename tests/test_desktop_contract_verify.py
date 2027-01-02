"""Executed coverage for verify-desktop-contract.py's in-image verify mode.

`tests/test_desktop_contract.py` covers the helpers and `--check`. The verify
branch of `main()` -- everything after the `--check` early return -- had no
executed coverage at all. It runs exactly once, inside the Containerfile
against a composed image, and only ever on the path where the contract holds:
if any assertion in it silently stopped rejecting things, the build would still
go green and ship an image that does not match the contract.

These tests run that branch against a synthetic image root. `main()` reaches
the image through module-level `Path(...)` calls on absolute paths, so the
tests redirect the three image prefixes (`/usr`, `/etc`, `/var`) into a
temporary directory and leave every other path -- notably the contract file
itself -- alone. `unit_enabled`, `unit_masked` and `unit_disabled` shell out
to systemctl and are covered by their own tests, so they are replaced here with
declared sets. The `[media].decoders` probe shells out to gst-inspect-1.0, and
the `[gsettings].values` probe to gsettings, so their tests patch
`subprocess.run` directly. The `[gsettings]` override guard reads the schema
fixtures in `tests/fixtures/gsettings/`.
"""

import json
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from test_desktop_contract import ROOT, load

desktop = load("verify-desktop-contract")

REDIRECTED_PREFIXES = ("/usr", "/etc", "/var")
GSETTINGS_FIXTURES = ROOT / "tests/fixtures/gsettings"
SCHEMA_DIR = "/usr/share/glib-2.0/schemas"

OS_RELEASE = {
    "NAME": "Utah",
    "ID": "utah",
    "PRETTY_NAME": "Utah (Version: 44)",
}
OS_RELEASE_PATTERNS = {"PRETTY_NAME": r"^Utah \(Version: .+\)$"}
IMAGE_INFO = {"image-name": "utah", "image-flavor": "main"}
APPS = ["org.gnome.Calculator", "org.mozilla.firefox"]
BREWFILE = "/usr/share/ublue-os/system-flatpaks.Brewfile"
REMOTE = "/etc/flatpak/remotes.d/flathub.flatpakrepo"
REMOTE_URL = "https://dl.flathub.org/repo/"


def image_path_factory(root):
    """Return a `Path` stand-in that redirects image paths under `root`."""

    def factory(*parts):
        path = Path(*parts)
        text = str(path)
        for prefix in REDIRECTED_PREFIXES:
            if text == prefix or text.startswith(prefix + "/"):
                return root / text.lstrip("/")
        return path

    return factory


def toml_value(value):
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(json.dumps(item) for item in value) + "]"
    raise TypeError(value)


def to_toml(contract):
    """Serialize the small dict shapes these tests use into TOML text."""
    lines = []
    for section, body in contract.items():
        lines.append(f"[{section}]")
        tables = {}
        for key, value in body.items():
            if isinstance(value, dict):
                tables[key] = value
            else:
                lines.append(f"{json.dumps(key)} = {toml_value(value)}")
        for name, table in tables.items():
            lines.append(f"[{section}.{name}]")
            for key, value in table.items():
                lines.append(f"{json.dumps(key)} = {toml_value(value)}")
    return "\n".join(lines) + "\n"


def base_contract():
    return {
        "branding": {
            "files": ["/usr/share/ublue-os/bluefin.png"],
            "os_release": dict(OS_RELEASE),
            "os_release_patterns": dict(OS_RELEASE_PATTERNS),
            "image_info": dict(IMAGE_INFO),
            "image_info_patterns": {"image-flavor": r"^(main|nvidia)$"},
        },
        "configuration": {
            "files": ["/etc/dconf/db/distro.d/01-bluefin-folders"],
            "file_contains": {"/etc/dconf/db/distro.d/01-bluefin-folders": ["Bazaar"]},
        },
        "flatpak": {
            "files": [REMOTE],
            "brewfile": BREWFILE,
            "remote": REMOTE,
            "remote_url": REMOTE_URL,
            "apps": list(APPS),
        },
        "services": {"enabled": ["gdm.service"], "masked": ["bootc-fetch-apply-updates.timer"]},
    }


class VerifyModeTests(unittest.TestCase):
    """Run `main()` without `--check` against a synthetic composed image."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "image"
        self.write("/usr/lib/os-release", self.os_release_text(OS_RELEASE))
        self.write("/etc/os-release", self.os_release_text(OS_RELEASE))
        self.write("/usr/share/ublue-os/image-info.json", json.dumps(IMAGE_INFO))
        self.write("/usr/share/ublue-os/bluefin.png", "png")
        self.write("/etc/dconf/db/distro.d/01-bluefin-folders", "Bazaar App Store\n")
        self.write(BREWFILE, "".join(f'flatpak "{app}"\n' for app in APPS))
        self.write(REMOTE, f"[Flatpak Remote]\nUrl={REMOTE_URL}\n")
        self.enabled = {"gdm.service"}
        self.user_enabled = {"pipewire.socket", "wireplumber.service"}
        self.masked = {"bootc-fetch-apply-updates.timer"}
        self.disabled = {"dnsmasq.service"}

    @staticmethod
    def os_release_text(values):
        return "".join(f'{key}="{value}"\n' for key, value in values.items())

    def write(self, image_path, text):
        path = self.root / image_path.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def remove(self, image_path):
        (self.root / image_path.lstrip("/")).unlink()

    def verify(self, contract=None):
        """Return (exit code, stdout, stderr) for one verify-mode run."""
        contract = base_contract() if contract is None else contract
        path = Path(self.tmp.name) / "contract.toml"
        path.write_text(to_toml(contract))
        with patch.object(desktop, "Path", image_path_factory(self.root)), patch.object(
            desktop, "unit_enabled", lambda unit: unit in self.enabled
        ), patch.object(
            desktop, "user_unit_enabled", lambda unit: unit in self.user_enabled
        ), patch.object(desktop, "unit_masked", lambda unit: unit in self.masked), patch.object(
            desktop, "unit_disabled", lambda unit: unit in self.disabled
        ), patch.object(
            desktop.sys, "argv", ["verify", str(path)]
        ):
            with patch("sys.stdout") as out, patch.object(desktop.sys, "stderr") as err:
                code = desktop.main()
        joined = lambda stream: "".join(
            str(call.args[0]) for call in stream.write.call_args_list if call.args
        )
        return code, joined(out), joined(err)

    def assert_rejected(self, contract=None, *, naming):
        code, _, errors = self.verify(contract)
        self.assertEqual(code, 1, f"verifier accepted the image; stderr was {errors!r}")
        self.assertIn(naming, errors)
        return errors


class UserServiceTests(VerifyModeTests):
    """Hummingbird's user preset disables every per-user service but dbus, so
    an installed Utah had no audio server. The contract's user_enabled list
    is checked with systemctl --global."""

    def contract_with_user_units(self, *units):
        contract = base_contract()
        contract["services"] = dict(contract["services"], user_enabled=list(units))
        return contract

    def test_globally_enabled_user_services_pass_and_are_counted(self):
        code, out, errors = self.verify(self.contract_with_user_units("pipewire.socket", "wireplumber.service"))
        self.assertEqual(code, 0, errors)
        self.assertIn("2 user services", out)

    def test_a_disabled_audio_service_is_rejected_by_name(self):
        self.user_enabled.discard("wireplumber.service")
        self.assert_rejected(
            self.contract_with_user_units("pipewire.socket", "wireplumber.service"),
            naming="required user service is not enabled globally: wireplumber.service",
        )

    def test_an_opt_in_user_service_enabled_globally_is_rejected(self):
        contract = base_contract()
        contract["services"] = dict(contract["services"], user_disabled=["syncthing.service"])
        code, _, errors = self.verify(contract)
        self.assertEqual(code, 0, errors)
        self.user_enabled.add("syncthing.service")
        self.assert_rejected(contract, naming="user service must not be enabled globally: syncthing.service")


class UserTargetWantsTests(VerifyModeTests):
    """[services.user_wants] asserts static `<target>.wants/<unit>` symlinks
    under `/usr/lib/systemd/user` or `/etc/systemd/user` (#2580)."""

    def contract_with_wants(self, wants):
        contract = base_contract()
        contract["services"] = dict(contract["services"], user_wants=wants)
        return contract

    def install_user_unit(self, unit="oo7-daemon.service"):
        return self.write(f"/usr/lib/systemd/user/{unit}", "[Service]\nExecStart=/usr/libexec/oo7-daemon\n")

    def link_wants(self, target="gnome-session.target", unit="oo7-daemon.service", dest="../oo7-daemon.service", base="/usr/lib/systemd/user"):
        wants_dir = self.root / base.lstrip("/") / f"{target}.wants"
        wants_dir.mkdir(parents=True, exist_ok=True)
        link = wants_dir / unit
        link.symlink_to(dest)
        return link

    def test_valid_usr_lib_wants_symlink_passes_and_is_counted(self):
        self.install_user_unit()
        self.link_wants()
        code, out, errors = self.verify(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]})
        )
        self.assertEqual(code, 0, errors)
        self.assertIn("1 user target wants", out)

    def test_valid_etc_wants_symlink_passes(self):
        unit = self.install_user_unit()
        self.link_wants(base="/etc/systemd/user", dest=str(unit))
        code, out, errors = self.verify(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]})
        )
        self.assertEqual(code, 0, errors)
        self.assertIn("1 user target wants", out)

    def test_missing_wants_symlink_is_rejected_by_target_and_unit(self):
        self.install_user_unit()
        self.assert_rejected(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]}),
            naming="required user service is not wanted by gnome-session.target: oo7-daemon.service",
        )

    def test_dangling_wants_symlink_is_rejected(self):
        self.link_wants()
        self.assert_rejected(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]}),
            naming="required user service is not wanted by gnome-session.target: oo7-daemon.service",
        )

    def test_regular_file_instead_of_symlink_is_rejected(self):
        self.install_user_unit()
        self.write("/usr/lib/systemd/user/gnome-session.target.wants/oo7-daemon.service", "[Service]\n")
        self.assert_rejected(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]}),
            naming="required user service is not wanted by gnome-session.target: oo7-daemon.service",
        )

    def test_symlink_to_wrong_unit_or_dev_null_is_rejected(self):
        self.install_user_unit("other.service")
        self.link_wants(dest="../other.service")
        self.assert_rejected(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]}),
            naming="required user service is not wanted by gnome-session.target: oo7-daemon.service",
        )
        (self.root / "usr/lib/systemd/user/gnome-session.target.wants/oo7-daemon.service").unlink()
        self.link_wants(dest="/dev/null")
        self.assert_rejected(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]}),
            naming="required user service is not wanted by gnome-session.target: oo7-daemon.service",
        )

    def test_masked_user_unit_rejects_wants_link(self):
        self.install_user_unit()
        self.link_wants()
        etc_user = self.root / "etc/systemd/user"
        etc_user.mkdir(parents=True, exist_ok=True)
        (etc_user / "oo7-daemon.service").symlink_to("/dev/null")
        self.assert_rejected(
            self.contract_with_wants({"gnome-session.target": ["oo7-daemon.service"]}),
            naming="required user service is not wanted by gnome-session.target: oo7-daemon.service",
        )

    def test_check_mode_rejects_malformed_user_wants(self):
        for wants, message in (
            ({}, "services.user_wants must be a non-empty table of target -> unit list"),
            ({"gnome-session.service": ["oo7-daemon.service"]}, "target must end with .target"),
            ({"gnome-session.target": []}, "must be a non-empty list of unit names"),
            ({"gnome-session.target": ["oo7-daemon.service", "oo7-daemon.service"]}, "duplicate unit names"),
        ):
            with self.subTest(wants=wants):
                errors = desktop.validate_contract(self.contract_with_wants(wants))
                self.assertTrue(any(message in err for err in errors), errors)

    def test_shipped_contract_requires_oo7_wanted_by_gnome_session(self):
        services = tomllib.loads((ROOT / "contracts/bluefin-desktop.toml").read_text())["services"]
        self.assertIn("oo7-daemon.service", services["user_enabled"])
        self.assertIn("oo7-daemon.service", services["user_wants"]["gnome-session.target"])


class MediaDecoderTests(VerifyModeTests):
    """[media].decoders must load via gst-inspect-1.0, not merely be installed
    (#1116). The probe fails closed when gst-inspect-1.0 itself is missing."""

    def contract_with_decoders(self, *elements):
        contract = base_contract()
        contract["media"] = {"decoders": list(elements)}
        return contract

    def probe(self, *, returncode=0, stderr="", missing=False):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if missing:
                raise FileNotFoundError(argv[0])
            return subprocess.CompletedProcess(argv, returncode, stdout="", stderr=stderr)

        return calls, patch.object(desktop.subprocess, "run", run)

    def test_a_loadable_decoder_passes_and_is_counted(self):
        calls, patched = self.probe(returncode=0)
        with patched:
            code, out, errors = self.verify(self.contract_with_decoders("openh264dec"))
        self.assertEqual(code, 0, errors)
        self.assertEqual(calls, [["gst-inspect-1.0", "openh264dec"]])
        self.assertIn("1 media decoders", out)

    def test_a_decoder_that_fails_to_load_is_rejected_by_name(self):
        _, patched = self.probe(returncode=1, stderr="No such element or plugin 'openh264dec'")
        with patched:
            errors = self.assert_rejected(
                self.contract_with_decoders("openh264dec"),
                naming="media decoder 'openh264dec' failed to load",
            )
        self.assertIn("No such element or plugin", errors)

    def test_a_missing_gst_inspect_fails_closed(self):
        _, patched = self.probe(missing=True)
        with patched:
            self.assert_rejected(
                self.contract_with_decoders("openh264dec"),
                naming="media decoder 'openh264dec' cannot be probed: gst-inspect-1.0 is missing",
            )

    def test_the_decoder_count_is_omitted_when_none_are_declared(self):
        code, out, errors = self.verify()
        self.assertEqual(code, 0, errors)
        self.assertNotIn("media decoders", out)


class FfmpegDecoderTests(VerifyModeTests):
    """[media].ffmpeg_decoders must be listed by `ffmpeg -decoders` (#12): a
    curated allowlist FFmpeg drops h264/hevc/vc1/vvc while still installing.
    The probe fails closed when ffmpeg is missing or cannot list."""

    # Trimmed `ffmpeg -hide_banner -decoders` output: the flag legend ends at
    # the rule, and its "V..... = Video" line must not count as a decoder.
    LISTING = (
        "Decoders:\n"
        " V..... = Video\n"
        " A..... = Audio\n"
        " ------\n"
        " V....D h264                 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10\n"
        " V....D hevc                 HEVC (High Efficiency Video Coding)\n"
        " A....D aac                  AAC (Advanced Audio Coding)\n"
    )

    def contract_with(self, *names):
        contract = base_contract()
        contract["media"] = {"ffmpeg_decoders": list(names)}
        return contract

    def probe(self, *, returncode=0, stdout=LISTING, stderr="", missing=False):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if missing:
                raise FileNotFoundError(argv[0])
            return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr=stderr)

        return calls, patch.object(desktop.subprocess, "run", run)

    def test_listed_native_decoders_pass_and_are_counted(self):
        calls, patched = self.probe()
        with patched:
            code, out, errors = self.verify(self.contract_with("h264", "hevc"))
        self.assertEqual(code, 0, errors)
        self.assertEqual(calls, [["ffmpeg", "-hide_banner", "-decoders"]])
        self.assertIn("2 FFmpeg decoders", out)

    def test_an_unlisted_decoder_is_rejected_by_name(self):
        _, patched = self.probe()
        with patched:
            errors = self.assert_rejected(
                self.contract_with("h264", "vvc"),
                naming="FFmpeg does not list native decoder 'vvc'",
            )
        self.assertNotIn("'h264'", errors)

    def test_a_legend_letter_is_not_mistaken_for_a_decoder(self):
        _, patched = self.probe()
        with patched:
            self.assert_rejected(
                self.contract_with("="), naming="FFmpeg does not list native decoder '='"
            )

    def test_a_missing_ffmpeg_fails_closed(self):
        _, patched = self.probe(missing=True)
        with patched:
            self.assert_rejected(
                self.contract_with("h264"), naming="FFmpeg decoders cannot be listed: ffmpeg is missing"
            )

    def test_a_failing_ffmpeg_fails_closed(self):
        _, patched = self.probe(returncode=1, stdout="", stderr="libavcodec.so.62: cannot open")
        with patched:
            self.assert_rejected(
                self.contract_with("h264"),
                naming="FFmpeg decoders cannot be listed: libavcodec.so.62: cannot open",
            )


class SelinuxModuleTests(VerifyModeTests):
    """[selinux].modules must be loaded in the image's policy store, as
    `semodule -l` lists it. The build is the only place to load one (#551),
    so the check fails closed when semodule is missing or cannot list."""

    def contract_with_modules(self, *modules):
        contract = base_contract()
        contract["selinux"] = {"modules": list(modules)}
        return contract

    def probe(self, *, stdout="", returncode=0, stderr="", missing=False):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if missing:
                raise FileNotFoundError(argv[0])
            return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr=stderr)

        return calls, patch.object(desktop.subprocess, "run", run)

    def test_a_loaded_module_passes_and_is_counted(self):
        calls, patched = self.probe(stdout="abrt\nutah_bootc_probe\nzosremote\n")
        with patched:
            code, out, errors = self.verify(self.contract_with_modules("utah_bootc_probe"))
        self.assertEqual(code, 0, errors)
        self.assertEqual(calls, [["semodule", "-l"]])
        self.assertIn("1 SELinux modules", out)

    def test_a_module_missing_from_the_store_is_rejected_by_name(self):
        _, patched = self.probe(stdout="abrt\nutah_bootc_probe_old\n")
        with patched:
            self.assert_rejected(
                self.contract_with_modules("utah_bootc_probe"),
                naming="SELinux policy module is not loaded: utah_bootc_probe",
            )

    def test_a_failing_semodule_fails_closed(self):
        _, patched = self.probe(returncode=1, stderr="Could not open direct read lock")
        with patched:
            errors = self.assert_rejected(
                self.contract_with_modules("utah_bootc_probe"),
                naming="SELinux modules cannot be listed",
            )
        self.assertIn("Could not open direct read lock", errors)

    def test_a_missing_semodule_fails_closed(self):
        _, patched = self.probe(missing=True)
        with patched:
            self.assert_rejected(
                self.contract_with_modules("utah_bootc_probe"),
                naming="SELinux modules cannot be listed: semodule is missing",
            )

    def test_no_probe_runs_when_no_modules_are_declared(self):
        calls, patched = self.probe()
        with patched:
            code, out, errors = self.verify()
        self.assertEqual(code, 0, errors)
        self.assertEqual(calls, [])
        self.assertNotIn("SELinux modules", out)

    def test_check_mode_rejects_malformed_module_lists(self):
        for modules, message in (
            ([], "SELinux modules must be a non-empty list of module names"),
            (["utah_bootc_probe", ""], "SELinux modules must be a non-empty list of module names"),
            (["utah_bootc_probe", "utah_bootc_probe"], "SELinux module contract contains duplicate names"),
        ):
            with self.subTest(modules=modules):
                self.assertIn(message, desktop.validate_contract(self.contract_with_modules(*modules)))

    def test_shipped_contract_requires_the_utah_selinux_modules(self):
        selinux = tomllib.loads((ROOT / "contracts/bluefin-desktop.toml").read_text())["selinux"]
        self.assertEqual(selinux["modules"], ["utah_bootc_probe", "utah_coredumpd"])


class CompliantImageTests(VerifyModeTests):
    def test_a_compliant_image_passes_and_reports_its_counts(self):
        code, out, errors = self.verify()
        self.assertEqual(code, 0, errors)
        self.assertIn("Utah desktop contract passed", out)
        self.assertIn(f"{len(APPS)} Flatpaks", out)
        self.assertIn("1 enabled services", out)
        self.assertIn("1 masked services", out)

    def test_the_masked_count_is_omitted_when_nothing_is_masked(self):
        contract = base_contract()
        contract["services"] = {"enabled": ["gdm.service"]}
        code, out, errors = self.verify(contract)
        self.assertEqual(code, 0, errors)
        self.assertNotIn("masked services", out)

    def test_verify_mode_reads_the_image_not_the_build_tree(self):
        self.remove("/usr/lib/os-release")
        self.assert_rejected(naming="required file is missing: /usr/lib/os-release")


class RequiredFileTests(VerifyModeTests):
    def test_a_missing_branding_file_is_named(self):
        self.remove("/usr/share/ublue-os/bluefin.png")
        self.assert_rejected(naming="required file is missing: /usr/share/ublue-os/bluefin.png")

    def test_a_missing_flatpak_file_is_named(self):
        self.remove(REMOTE)
        self.assert_rejected(naming=f"required file is missing: {REMOTE}")

    def test_a_declared_directory_does_not_satisfy_a_required_file(self):
        self.remove("/usr/share/ublue-os/bluefin.png")
        (self.root / "usr/share/ublue-os/bluefin.png").mkdir(parents=True)
        self.assert_rejected(naming="required file is missing: /usr/share/ublue-os/bluefin.png")


class OsReleaseTests(VerifyModeTests):
    def test_a_wrong_os_release_value_is_reported(self):
        values = dict(OS_RELEASE, ID="bluefin")
        self.write("/usr/lib/os-release", self.os_release_text(values))
        self.assert_rejected(naming="os-release ID must be 'utah', got 'bluefin'")

    def test_an_os_release_pattern_must_match(self):
        values = dict(OS_RELEASE, PRETTY_NAME="Utah")
        self.write("/usr/lib/os-release", self.os_release_text(values))
        self.assert_rejected(naming="os-release PRETTY_NAME must match")

    def test_an_absent_os_release_key_is_reported_not_skipped(self):
        values = {key: value for key, value in OS_RELEASE.items() if key != "ID"}
        self.write("/usr/lib/os-release", self.os_release_text(values))
        self.assert_rejected(naming="os-release ID must be 'utah', got None")

    def test_a_stale_etc_os_release_is_reported(self):
        # The About panel reads /etc/os-release; a base that ships it as a
        # regular file keeps showing the base identity if it is not synced.
        values = dict(OS_RELEASE, NAME="Fedora Linux", ID="fedora")
        self.write("/etc/os-release", self.os_release_text(values))
        errors = self.assert_rejected(naming="/etc/os-release ID must be 'utah', got 'fedora'")
        self.assertNotIn("/usr/lib/os-release", errors)

    def test_a_stale_usr_lib_os_release_is_reported_with_its_path(self):
        values = dict(OS_RELEASE, ID="fedora")
        self.write("/usr/lib/os-release", self.os_release_text(values))
        errors = self.assert_rejected(naming="/usr/lib/os-release ID must be 'utah', got 'fedora'")
        self.assertNotIn("/etc/os-release", errors)

    def test_a_symlinked_etc_os_release_follows_the_canonical_file(self):
        # Symlink bases: /etc/os-release -> ../usr/lib/os-release.
        (self.root / "etc/os-release").unlink()
        (self.root / "etc/os-release").symlink_to("../usr/lib/os-release")
        code, _, errors = self.verify()
        self.assertEqual(code, 0, errors)
        values = dict(OS_RELEASE, ID="fedora")
        self.write("/usr/lib/os-release", self.os_release_text(values))
        errors = self.assert_rejected(naming="/etc/os-release ID must be 'utah', got 'fedora'")
        self.assertIn("/usr/lib/os-release ID must be 'utah', got 'fedora'", errors)

    def test_a_missing_etc_os_release_is_reported(self):
        self.remove("/etc/os-release")
        self.assert_rejected(naming="required file is missing: /etc/os-release")


class ImageInfoTests(VerifyModeTests):
    def test_a_wrong_image_info_value_is_reported(self):
        self.write(
            "/usr/share/ublue-os/image-info.json",
            json.dumps(dict(IMAGE_INFO, **{"image-name": "bluefin"})),
        )
        self.assert_rejected(naming="image-info image-name must be 'utah', got 'bluefin'")

    def test_an_image_info_pattern_must_match(self):
        self.write(
            "/usr/share/ublue-os/image-info.json",
            json.dumps(dict(IMAGE_INFO, **{"image-flavor": "gaming"})),
        )
        self.assert_rejected(naming="image-info image-flavor must match")

    def test_unparseable_image_info_is_reported_rather_than_raising(self):
        self.write("/usr/share/ublue-os/image-info.json", "{not json")
        self.assert_rejected(naming="invalid image-info.json")

    def test_an_absent_image_info_is_tolerated(self):
        # Documented, deliberate: image-info.json is not in branding.files, so
        # an image that never wrote one is accepted and its branding assertions
        # are skipped entirely. Change the contract, not this test, to gate it.
        self.remove("/usr/share/ublue-os/image-info.json")
        code, _, errors = self.verify()
        self.assertEqual(code, 0, errors)


class FileContainsTests(VerifyModeTests):
    def test_a_missing_required_setting_is_named_with_its_file(self):
        self.write("/etc/dconf/db/distro.d/01-bluefin-folders", "nothing useful\n")
        self.assert_rejected(
            naming="/etc/dconf/db/distro.d/01-bluefin-folders is missing required setting: 'Bazaar'"
        )

    def test_every_missing_setting_is_reported_not_only_the_first(self):
        contract = base_contract()
        contract["configuration"]["file_contains"] = {
            "/etc/dconf/db/distro.d/01-bluefin-folders": ["Bazaar", "Ptyxis"]
        }
        self.write("/etc/dconf/db/distro.d/01-bluefin-folders", "nothing useful\n")
        errors = self.assert_rejected(contract, naming="'Bazaar'")
        self.assertIn("'Ptyxis'", errors)

    def test_file_contains_is_skipped_for_a_file_absent_from_the_image(self):
        contract = base_contract()
        contract["configuration"]["files"] = []
        contract["configuration"]["file_contains"] = {"/etc/absent": ["anything"]}
        code, _, errors = self.verify(contract)
        self.assertEqual(code, 0, errors)


class BrewfileTests(VerifyModeTests):
    def test_a_missing_flatpak_is_named_as_missing(self):
        self.write(BREWFILE, 'flatpak "org.gnome.Calculator"\n')
        errors = self.assert_rejected(naming="Flatpak Brewfile differs from the contract")
        self.assertIn("missing: org.mozilla.firefox", errors)
        self.assertIn("extra: none", errors)

    def test_an_unexpected_flatpak_is_named_as_extra(self):
        self.write(BREWFILE, "".join(f'flatpak "{app}"\n' for app in APPS + ["com.example.Rogue"]))
        errors = self.assert_rejected(naming="Flatpak Brewfile differs from the contract")
        self.assertIn("extra: com.example.Rogue", errors)
        self.assertIn("missing: none", errors)

    def test_brewfile_comparison_is_order_sensitive(self):
        self.write(BREWFILE, "".join(f'flatpak "{app}"\n' for app in reversed(APPS)))
        errors = self.assert_rejected(naming="Flatpak Brewfile differs from the contract")
        self.assertIn("missing: none", errors)
        self.assertIn("extra: none", errors)

    def test_an_absent_brewfile_is_skipped(self):
        contract = base_contract()
        contract["flatpak"]["brewfile"] = "/usr/share/ublue-os/absent.Brewfile"
        code, _, errors = self.verify(contract)
        self.assertEqual(code, 0, errors)


class RemoteTests(VerifyModeTests):
    def test_a_remote_pointing_elsewhere_is_rejected(self):
        self.write(REMOTE, "[Flatpak Remote]\nUrl=https://example.invalid/repo/\n")
        self.assert_rejected(naming=f"does not configure {REMOTE_URL}")

    def test_an_absent_remote_file_is_skipped(self):
        contract = base_contract()
        contract["flatpak"]["files"] = []
        contract["flatpak"]["remote"] = "/etc/flatpak/remotes.d/absent.flatpakrepo"
        code, _, errors = self.verify(contract)
        self.assertEqual(code, 0, errors)


class ServiceTests(VerifyModeTests):
    def test_a_service_that_is_not_enabled_is_named(self):
        self.enabled = set()
        self.assert_rejected(naming="required service is not enabled: gdm.service")

    def test_a_service_that_is_not_masked_is_named(self):
        self.masked = set()
        self.assert_rejected(
            naming="required service is not masked: bootc-fetch-apply-updates.timer"
        )

    def test_every_unsatisfied_unit_is_reported(self):
        contract = base_contract()
        contract["services"] = {"enabled": ["gdm.service", "sshd.service"], "masked": []}
        self.enabled = set()
        errors = self.assert_rejected(contract, naming="not enabled: gdm.service")
        self.assertIn("not enabled: sshd.service", errors)

    def disabled_contract(self, *units):
        contract = base_contract()
        contract["services"] = dict(contract["services"], disabled=list(units))
        return contract

    def test_held_off_services_pass_and_are_counted(self):
        code, out, errors = self.verify(self.disabled_contract("dnsmasq.service"))
        self.assertEqual(code, 0, errors)
        self.assertIn("1 disabled services", out)

    def test_a_service_that_is_not_disabled_is_named(self):
        self.disabled = set()
        self.assert_rejected(
            self.disabled_contract("dnsmasq.service"),
            naming="service must be disabled: dnsmasq.service",
        )


class GSettingsTests(VerifyModeTests):
    """[gsettings] guards common's schema overrides (a dash-to-dock section
    was once silently dropped) and the values they set.

    The fixture override names org.example.dock, a desktop-qualified
    org.example.dock.blur:GNOME, and org.example.store, which no schema
    declares."""

    ALLOWED = {"org.example.store": "not shipped"}
    VALUE = "org.example.dock disable-overview-on-startup"

    def setUp(self):
        super().setUp()
        self.schemas = self.root / SCHEMA_DIR.lstrip("/")
        shutil.copytree(GSETTINGS_FIXTURES, self.schemas)

    def contract(self, allowed=None, values=None, dconf_files=None, unresolved_dconf=None):
        contract = base_contract()
        gsettings = {
            "schema_dir": SCHEMA_DIR,
            "unresolved_overrides": dict(self.ALLOWED if allowed is None else allowed),
            "values": dict(values or {}),
        }
        if dconf_files is not None:
            gsettings["dconf_files"] = list(dconf_files)
        if unresolved_dconf is not None:
            gsettings["unresolved_dconf_sections"] = dict(unresolved_dconf)
        contract["gsettings"] = gsettings
        return contract

    def gsettings(self, *, stdout="true\n", returncode=0, stderr="", missing=False):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if missing:
                raise FileNotFoundError(argv[0])
            return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr=stderr)

        return calls, patch.object(desktop.subprocess, "run", run)

    def test_resolved_and_allowed_overrides_pass_and_are_counted(self):
        code, out, errors = self.verify(self.contract())
        self.assertEqual(code, 0, errors)
        self.assertIn("2 GSettings override sections, 0 GSettings values", out)

    def test_a_section_for_a_missing_schema_is_rejected_by_name(self):
        (self.schemas / "org.example.dock.gschema.xml").unlink()
        errors = self.assert_rejected(
            self.contract(),
            naming="zz0-example.gschema.override overrides org.example.dock, but no installed schema declares it",
        )
        self.assertIn("overrides org.example.dock.blur,", errors)

    def test_an_unlisted_unresolved_section_is_rejected(self):
        self.assert_rejected(self.contract(allowed={}), naming="overrides org.example.store")

    def test_an_allowed_schema_that_is_installed_is_stale(self):
        self.assert_rejected(
            self.contract(allowed=dict(self.ALLOWED, **{"org.example.dock": "stale"})),
            naming="allowed unresolved override org.example.dock is installed now",
        )

    def test_an_allowed_schema_no_override_names_is_stale(self):
        self.assert_rejected(
            self.contract(allowed=dict(self.ALLOWED, **{"org.example.gone": "stale"})),
            naming="allowed unresolved override org.example.gone is not overridden any more",
        )

    def test_a_schema_id_declared_twice_is_rejected(self):
        # glib-compile-schemas ignores the second file and still exits 0.
        shutil.copyfile(self.schemas / "org.example.dock.gschema.xml", self.schemas / "org.example.copy.gschema.xml")
        self.assert_rejected(
            self.contract(),
            naming="GSettings schema org.example.dock is declared by org.example.copy.gschema.xml, org.example.dock.gschema.xml",
        )

    def test_an_unparseable_schema_is_rejected(self):
        self.write(f"{SCHEMA_DIR}/org.example.broken.gschema.xml", "<schemalist>")
        self.assert_rejected(self.contract(), naming="unreadable GSettings schema")

    def test_a_missing_schema_directory_is_rejected(self):
        shutil.rmtree(self.schemas)
        self.assert_rejected(self.contract(), naming=f"GSettings schema directory is missing: {self.schemas}")

    def test_a_matching_value_passes(self):
        calls, patched = self.gsettings(stdout="true\n")
        with patched:
            code, out, errors = self.verify(self.contract(values={self.VALUE: "true"}))
        self.assertEqual(code, 0, errors)
        self.assertEqual(calls, [["gsettings", "get", "org.example.dock", "disable-overview-on-startup"]])
        self.assertIn("1 GSettings values", out)

    def test_a_different_value_is_rejected(self):
        _, patched = self.gsettings(stdout="false\n")
        with patched:
            self.assert_rejected(
                self.contract(values={self.VALUE: "true"}),
                naming="GSettings org.example.dock disable-overview-on-startup is false, expected true",
            )

    def test_an_unknown_schema_is_rejected_with_gsettings_error(self):
        _, patched = self.gsettings(stdout="", returncode=1, stderr="No such schema “org.example.dock”\n")
        with patched:
            self.assert_rejected(
                self.contract(values={self.VALUE: "true"}),
                naming="GSettings org.example.dock disable-overview-on-startup cannot be read: No such schema",
            )

    def test_a_missing_gsettings_fails_closed(self):
        _, patched = self.gsettings(missing=True)
        with patched:
            self.assert_rejected(
                self.contract(values={self.VALUE: "true"}),
                naming="cannot be read: gsettings is missing",
            )

    def test_matching_dconf_sections_pass_and_are_counted(self):
        dconf_path = "/etc/dconf/db/distro.d/08-dakota-extension-defaults"
        self.write(
            dconf_path,
            "[org/example/dock]\n"
            "disable-overview-on-startup=true\n\n"
            "[org/example/dock/blur]\n"
            "blur=true\n\n"
            "[org/example/retired]\n"
            "enabled=false\n",
        )
        code, out, errors = self.verify(
            self.contract(
                dconf_files=[dconf_path],
                unresolved_dconf={"org/example/retired": "dropped upstream"},
            )
        )
        self.assertEqual(code, 0, errors)
        self.assertIn("2 GSettings override sections, 0 GSettings values, 2 dconf sections", out)

    def test_a_dconf_section_without_an_installed_schema_path_is_rejected(self):
        dconf_path = "/etc/dconf/db/distro.d/08-dakota-extension-defaults"
        self.write(dconf_path, "[org/example/orphan]\nfoo=true\n")
        self.assert_rejected(
            self.contract(dconf_files=[dconf_path]),
            naming="sets section [org/example/orphan], but no installed schema declares path '/org/example/orphan/'",
        )

    def test_a_missing_dconf_file_fails_closed(self):
        dconf_path = "/etc/dconf/db/distro.d/08-dakota-extension-defaults"
        self.assert_rejected(
            self.contract(dconf_files=[dconf_path]),
            naming=f"dconf file is missing: {dconf_path}",
        )

    def test_an_empty_dconf_file_fails_closed(self):
        dconf_path = "/etc/dconf/db/distro.d/08-dakota-extension-defaults"
        self.write(dconf_path, "# comment only\n")
        self.assert_rejected(
            self.contract(dconf_files=[dconf_path]),
            naming=f"dconf file has no sections: {dconf_path}",
        )

    def test_an_unparseable_dconf_file_fails_closed(self):
        dconf_path = "/etc/dconf/db/distro.d/08-dakota-extension-defaults"
        self.write(dconf_path, "not-a-section-header=1\n")
        self.assert_rejected(
            self.contract(dconf_files=[dconf_path]),
            naming=f"unreadable dconf file {dconf_path}",
        )

    def test_an_allowed_dconf_section_whose_schema_is_installed_is_stale(self):
        dconf_path = "/etc/dconf/db/distro.d/08-dakota-extension-defaults"
        self.write(dconf_path, "[org/example/dock]\ndisable-overview-on-startup=true\n")
        self.assert_rejected(
            self.contract(
                dconf_files=[dconf_path],
                unresolved_dconf={"org/example/dock": "stale"},
            ),
            naming="allowed unresolved dconf section org/example/dock matches an installed schema now",
        )

    def test_an_allowed_dconf_section_no_longer_present_is_stale(self):
        dconf_path = "/etc/dconf/db/distro.d/08-dakota-extension-defaults"
        self.write(dconf_path, "[org/example/dock]\ndisable-overview-on-startup=true\n")
        self.assert_rejected(
            self.contract(
                dconf_files=[dconf_path],
                unresolved_dconf={"org/example/gone": "stale"},
            ),
            naming="allowed unresolved dconf section org/example/gone is not in any checked dconf file any more",
        )

    def test_check_mode_rejects_malformed_gsettings_entries(self):
        contract = self.contract(
            allowed={"org.example.store": " "},
            values={"no-key": "true"},
            dconf_files=["etc/dconf/relative"],
            unresolved_dconf={"org/example/retired": " "},
        )
        contract["gsettings"]["schema_dir"] = "usr/share/glib-2.0/schemas"
        errors = desktop.validate_contract(contract)
        self.assertIn("GSettings schema_dir must be absolute", errors)
        self.assertIn("GSettings dconf_files must be a list of absolute paths", errors)
        self.assertIn("allowed unresolved override org.example.store needs a reason", errors)
        self.assertIn("allowed unresolved dconf section org/example/retired needs a reason", errors)
        self.assertIn("GSettings value must be 'schema key' = \"value\": 'no-key'", errors)

        dup_contract = self.contract(dconf_files=["/etc/dconf/a", "/etc/dconf/a"])
        self.assertIn("GSettings dconf_files contains duplicate paths", desktop.validate_contract(dup_contract))

    def test_shipped_contract_allowlist_and_values(self):
        gsettings = tomllib.loads((ROOT / "contracts/bluefin-desktop.toml").read_text())["gsettings"]
        self.assertEqual(gsettings["schema_dir"], SCHEMA_DIR)
        self.assertEqual(
            gsettings["dconf_files"],
            [
                "/etc/dconf/db/distro.d/04-bluefin-custom-command-menu",
                "/etc/dconf/db/distro.d/08-dakota-extension-defaults",
            ],
        )
        self.assertEqual(
            set(gsettings["unresolved_dconf_sections"]),
            {"org/gnome/shell/extensions/BudsLink-Companion"},
        )
        self.assertEqual(
            set(gsettings["unresolved_overrides"]),
            {"org.gnome.software", "com.github.stunkymonkey.nautilus-open-any-terminal"},
        )
        self.assertEqual(
            gsettings["values"],
            {
                # GTK3 reads gtk-theme, not color-scheme (#1342).
                "org.gnome.desktop.interface gtk-theme": "'adw-gtk3'",
                # Dakota's default-enabled set, in Dakota's order
                # (projectbluefin/dakota elements/bluefin/shell-extensions/disable-ext-validator.bst).
                "org.gnome.shell enabled-extensions": "['caffeine@patapon.info', "
                "'appindicatorsupport@rgcjonas.gmail.com', 'bazaar-integration@kolunmi.github.io', "
                "'blur-my-shell@aunetx', 'dash-to-dock@micxgx.gmail.com', "
                "'fuzzy-application-search@mkhl.codeberg.page', "
                "'gradia-integration@alexandervanhee.github.io', 'gsconnect@andyholmes.github.io', "
                "'custom-command-list@storageb.github.com', "
                "'tilingshell@ferrarodomenico.com']",
            },
        )

    def test_shipped_contract_omits_settings_common_removed(self):
        # common#1830 and common#1831 dropped the Ptyxis palette and the
        # dash-to-dock startup-overview override; requiring them fails every
        # build that picks up the new common digest.
        contract = tomllib.loads((ROOT / "contracts/bluefin-desktop.toml").read_text())
        self.assertNotIn(
            "/etc/dconf/db/distro.d/03-bluefin-ptyxis-palette", contract["configuration"]["files"]
        )
        self.assertNotIn(
            "org.gnome.shell.extensions.dash-to-dock disable-overview-on-startup",
            contract["gsettings"]["values"],
        )


class FailClosedTests(VerifyModeTests):
    def test_unrelated_failures_are_all_reported_in_one_run(self):
        self.remove("/usr/share/ublue-os/bluefin.png")
        self.write("/usr/lib/os-release", self.os_release_text(dict(OS_RELEASE, ID="bluefin")))
        self.enabled = set()
        errors = self.assert_rejected(naming="required file is missing")
        self.assertIn("os-release ID must be", errors)
        self.assertIn("required service is not enabled", errors)

    def test_a_failing_run_prints_no_success_summary(self):
        self.enabled = set()
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertNotIn("contract passed", out)

    def test_the_shipped_contract_is_rejected_against_an_empty_image(self):
        # The shipped contract is a real input; an image with none of it must
        # not pass. This is the assertion the Containerfile relies on.
        contract_text = (ROOT / "contracts/bluefin-desktop.toml").read_text()
        path = Path(self.tmp.name) / "shipped.toml"
        path.write_text(contract_text)
        self.write("/usr/lib/os-release", 'NAME="Not Utah"\n')
        self.enabled = set()
        self.masked = set()
        with patch.object(desktop, "Path", image_path_factory(self.root)), patch.object(
            desktop, "unit_enabled", lambda unit: False
        ), patch.object(desktop, "unit_masked", lambda unit: False), patch.object(
            desktop, "unit_disabled", lambda unit: False
        ), patch.object(
            desktop.sys, "argv", ["verify", str(path)]
        ):
            with patch("sys.stdout"), patch.object(desktop.sys, "stderr"):
                self.assertEqual(desktop.main(), 1)


class FlatpaksModeTests(unittest.TestCase):
    """`--flatpaks BREWFILE` prints refs to stdout, one per line.

    The install medium's Flatpak bake (iso/raw/bake-flatpaks.sh) consumes this
    to share the parser with the build-time contract check instead of
    carrying its own awk; without a contract in hand the mode is parser-only
    and exits 0.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.brewfile = Path(self.tmp.name) / "system-flatpaks.Brewfile"
        self.brewfile.write_text(
            'flatpak "org.gnome.Calculator"\n'
            'tap "homebrew/cask"\n'
            'flatpak "org.mozilla.firefox"\n'
        )

    def test_prints_refs_one_per_line(self):
        with patch.object(desktop.sys, "argv", ["verify", "--flatpaks", str(self.brewfile)]):
            with patch("sys.stdout") as out, patch.object(desktop.sys, "stderr"):
                code = desktop.main()
        self.assertEqual(code, 0)
        self.assertEqual(
            "".join(call.args[0] for call in out.write.call_args_list if call.args),
            "org.gnome.Calculator\norg.mozilla.firefox\n",
        )

    def test_missing_brewfile_exits_nonzero(self):
        missing = Path(self.tmp.name) / "absent.Brewfile"
        with patch.object(desktop.sys, "argv", ["verify", "--flatpaks", str(missing)]):
            with patch("sys.stdout"), patch.object(desktop.sys, "stderr") as err:
                code = desktop.main()
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
