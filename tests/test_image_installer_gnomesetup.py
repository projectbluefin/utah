"""Image-installer track tests: gnome-setup install medium checks.

Split from the former single tests/test_image_installer.py; see docs/adr/0001 and iso/raw/.
"""

import configparser
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "iso/raw"
WORKFLOW = ROOT / ".github/workflows/image-installer.yml"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


medium = load("raw_medium", RAW / "medium.py")
raw_e2e = load("raw_e2e", RAW / "raw_e2e.py")


class GnomeSetupTests(unittest.TestCase):
    """gnome-setup drives systemd-sysinstall on the live medium."""

    workflow = yaml.safe_load(WORKFLOW.read_text())

    def test_the_live_karg_starts_the_installer(self):
        build = (RAW / "build-raw-image.sh").read_text()
        self.assertIn("utah.live.installer=gnome-setup", build)
        for unit in ("utah-sysinstall.socket", "utah-cryptenroll.socket"):
            text = (RAW / "src/usr/lib/systemd/system" / unit).read_text()
            self.assertIn("ConditionKernelCommandLine=utah.live.installer=gnome-setup", text)

    def test_sysinstall_leaves_the_copied_boot_chain_alone(self):
        service = (RAW / "src/usr/lib/systemd/system/utah-sysinstall@.service").read_text()
        self.assertIn("--install-kernel=no --install-boot-loader=no", service)
        self.assertIn("SYSTEMD_REPART_PATH=/usr/libexec/utah-sysinstall/systemd-repart", service)

    def test_the_post_install_unit_is_the_one_gnome_setup_starts(self):
        pages = (RAW / "src/usr/share/utah/gnome-setup/pages.conf").read_text()
        self.assertIn("post-install-unit=utah-sysinstall-post@.service", pages)
        self.assertTrue((RAW / "src/usr/lib/systemd/system/utah-sysinstall-post@.service").exists())
        rules = (RAW / "src/usr/share/polkit-1/rules.d/50-utah-live-gnome-setup.rules").read_text()
        self.assertIn("utah-sysinstall-post@", rules)
        containerfile = (RAW / "Containerfile").read_text()
        self.assertIn("ln -s /run/utah-live/repart.d /out/usr/lib/gnome-setup/definitions", containerfile)
        self.assertIn("/usr/share/utah/gnome-setup/pages.conf /usr/lib/gnome-setup/pages.conf", containerfile)

    def test_the_live_user_is_authorized_by_name_not_by_a_marker_polkit_cannot_read(self):
        # gnome-setup's rule cats /run/gnomeos/is-live from polkitd, which
        # SELinux denies (policykit_t, var_run_t) on every check
        # (run 45918946265); the live user is granted by name instead.
        setup = (RAW / "src/usr/libexec/utah-live-setup").read_text()
        code = [line for line in setup.splitlines() if not line.lstrip().startswith("#")]
        self.assertFalse([line for line in code if "/run/gnomeos" in line])
        rules = (RAW / "src/usr/share/polkit-1/rules.d/50-utah-live-gnome-setup.rules").read_text()
        self.assertIn('subject.user != "liveuser"', rules)
        for action in ("io.systemd.sysinstall.Run", "io.systemd.sysinstall.ListCandidateDevices",
                       "io.systemd.cryptenroll.enroll", "io.systemd.cryptenroll.list-slots"):
            self.assertIn(f'action.id == "{action}"', rules)
        self.assertNotIn("polkit.spawn", rules)

    def test_without_a_tpm_the_user_picks_a_passphrase_next_to_the_recovery_key(self):
        pages = (RAW / "src/usr/share/utah/gnome-setup/pages.conf").read_text()
        flow = next(line for line in pages.splitlines() if line.startswith("live-initial-setup="))
        steps = flow.split("=", 1)[1].split(";")
        self.assertLess(steps.index("installer"), steps.index("disk-passphrase"))
        self.assertLess(steps.index("disk-passphrase"), steps.index("recovery-key"))
        inputs = self.workflow[True]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["tpm"]["type"], "boolean")
        self.assertTrue(inputs["tpm"]["default"])
        self.assertIn('[[ "$TPM" != true ]] || tpm=(--tpm)', WORKFLOW.read_text())

    def test_the_live_session_names_the_product_as_dakota_does(self):
        setup = (RAW / "src/usr/libexec/utah-live-setup").read_text()
        self.assertNotIn("Install Utah", setup)
        self.assertIn("\nName=Install Bluefin\n", setup)
        # The sed line itself, over a desktop file shaped like upstream's.
        line = setup[setup.index("sed -e '/^Name"):setup.index("# end of desktop entry")]
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "src.desktop", Path(d) / "dst.desktop"
            src.write_text("[Desktop Entry]\nName[de]=Einrichtung\nName=Setup\nExec=gnome-setup\n")
            line = line.replace("/usr/share/utah/gnome-setup/org.gnome.Setup.desktop", str(src))
            line = line.replace("/usr/local/share/applications/org.gnome.Setup.desktop", str(dst))
            subprocess.run(["bash", "-euc", line], check=True)
            self.assertEqual(dst.read_text(), "[Desktop Entry]\nName=Install Bluefin\n"
                             "Comment=Install Bluefin on this computer\nExec=gnome-setup\n")

    def test_installed_systems_do_not_offer_gnome_setup(self):
        containerfile = (RAW / "Containerfile").read_text()
        self.assertIn("mv /out/usr/share/applications/org.gnome.Setup.desktop", containerfile)
        self.assertIn("rm -rf /out/usr/lib/systemd/user", containerfile)

    def test_results_record_the_installer_and_encryption(self):
        results = raw_e2e.Results("gui")
        results.installer = "gnome-setup"
        out = results.as_dict()
        self.assertEqual(out["installer"], "gnome-setup")
        self.assertIn("encryption", out)

    @staticmethod
    def showing(*names, role="label"):
        return [{"path": f"0.{i}", "role": role, "name": name, "text": "",
                 "ext": [0, 0, 10, 10], "states": ["sensitive", "showing", "visible"]}
                for i, name in enumerate(names)]

    def test_installer_pages_classify_from_gnome_setup_text(self):
        # Headings and response labels of gnome-setup 80825ae's dialogs
        # (src/page/installer/disk/confirm.rs) and pages; the dialogs sit over
        # the still-showing disk page.
        disk = self.showing("Select a Disk", "Unknown Disk 51.5\u00a0GB", raw_e2e.DISK_EMPTY_TEXT)
        page = raw_e2e.Page
        for nodes, expected in (
            (disk, page.DISK),
            (disk + self.showing("Begin Installation?") + self.showing("Cancel", "Install", role="button"),
             page.CONFIRM),
            (self.showing("Existing Data Found", "Install to Free Space"), page.DATA_FOUND),
            (disk + self.showing("Begin Installation?") + self.showing("Cancel", "Erase and Install", role="button"),
             page.ERASE),
            (disk + self.showing("Insufficient Free Space") + self.showing("Erase and Install (3)", role="button"),
             page.ERASE),
            (disk + self.showing("Disk is Full") + self.showing("Erase and Install", role="button"), page.ERASE),
        ):
            with self.subTest(expected=expected, last=nodes[-1]["name"]):
                self.assertIs(raw_e2e.classify_setup_page(nodes), expected)

    def test_existing_data_on_the_blank_target_is_a_failure(self):
        # install.qcow2 is created fresh: the data page, any erase confirmation,
        # or a target row saying it holds data means empty-disk detection broke.
        page = raw_e2e.Page
        for p in (page.DATA_FOUND, page.ERASE):
            self.assertEqual(raw_e2e.blank_target_problem(p), raw_e2e.BLANK_TARGET_DATA)
        self.assertIn("existing data on the blank target disk", raw_e2e.BLANK_TARGET_DATA)
        data_row = self.showing("Unknown Disk 51.5\u00a0GB", raw_e2e.DISK_DATA_TEXT)
        self.assertEqual(raw_e2e.blank_target_problem(page.DISK, data_row), raw_e2e.BLANK_TARGET_DATA)
        for p in (page.DISK, page.CONFIRM, page.PROGRESS, page.UNKNOWN):
            self.assertIsNone(raw_e2e.blank_target_problem(p))
        empty_row = self.showing("Unknown Disk 51.5\u00a0GB", raw_e2e.DISK_EMPTY_TEXT)
        self.assertIsNone(raw_e2e.blank_target_problem(page.DISK, empty_row))

    def test_the_target_row_status_is_read_from_its_own_subtree(self):
        # The live medium's row says it holds data; only the target's row counts.
        nodes = [
            {"path": "1.0", "role": "table row", "name": "Unknown Disk 51.5\u00a0GB", "text": "",
             "ext": [0, 0, 100, 20], "states": ["showing"]},
            {"path": "1.0.1", "role": "label", "name": raw_e2e.DISK_EMPTY_TEXT, "text": "",
             "ext": [0, 0, 100, 20], "states": ["showing"]},
            {"path": "1.1", "role": "table row", "name": "Unknown Disk 9.7\u00a0GB", "text": "",
             "ext": [0, 30, 100, 20], "states": ["showing"]},
            {"path": "1.1.1", "role": "label", "name": raw_e2e.DISK_DATA_TEXT, "text": "",
             "ext": [0, 30, 100, 20], "states": ["showing"]},
        ]
        row = raw_e2e.row_containing(nodes, raw_e2e.TARGET_SIZE_TEXT)
        shown = raw_e2e.subtree(nodes, row)
        self.assertEqual([n["path"] for n in shown], ["1.0", "1.0.1"])
        self.assertIsNone(raw_e2e.blank_target_problem(raw_e2e.Page.DISK, shown))

    def test_recovery_key_read_from_label_shaped_like_a_key(self):
        # Run 44972858422's atspi-timeout-recovery-key.json: the key label's
        # accessible name IS the key, so named(nodes, 'Recovery Key') misses it.
        key = "reclhuld-icvnrelc-kjtnebnh-ucghgbnn-kffbvtuf-gbeuntuv-ukbkrgrk-kvhcerjg"
        nodes = [
            {"path": "0.1", "role": "label", "name": "Back Up Recovery Key",
             "text": "Back Up Recovery Key", "ext": [0, 0, 10, 10], "states": []},
            {"path": "0.2", "role": "label", "name": key, "text": key,
             "ext": [0, 0, 10, 10], "states": ["sensitive", "showing", "visible"]},
        ]
        self.assertIsNone(raw_e2e.named(nodes, "Recovery Key"))
        self.assertEqual(raw_e2e.Harness.recovery_key_text(nodes), key)

    def test_done_predicate_ignores_panel_before_checkbox_tick(self):
        # Run 44972858422's atspi-timeout-recovery-key.json: three nodes share
        # the name 'Done' (sensitive panel, insensitive button, sensitive
        # label). Without a role filter the predicate is already true before
        # 'I backed up my recovery key' is ticked, and act may target the panel.
        panel = {"path": "0.0.0.0.0.0.0", "role": "panel", "name": "Done",
                 "text": "", "ext": [0, 0, 1920, 977],
                 "states": ["sensitive", "showing", "visible"]}
        button = {"path": "0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.1.2",
                  "role": "button", "name": "Done", "text": "",
                  "ext": [909, 699, 102, 44],
                  "states": ["focusable", "showing", "visible"]}
        label = {"path": "0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.1.2.0",
                 "role": "label", "name": "Done", "text": "Done",
                 "ext": [909, 699, 38, 24],
                 "states": ["sensitive", "showing", "visible"]}
        nodes = [panel, button, label]
        self.assertTrue(raw_e2e.has_name(nodes, "Done", sensitive=True))
        self.assertFalse(raw_e2e.has_name(nodes, "Done", sensitive=True, role="button"))
        self.assertIsNone(raw_e2e.named(nodes, "Done", sensitive=True, role="button"))
        ticked = [dict(button, states=button["states"] + ["sensitive"])]
        self.assertTrue(raw_e2e.has_name(ticked, "Done", sensitive=True, role="button"))
        self.assertEqual(raw_e2e.named(ticked, "Done", sensitive=True, role="button")["role"], "button")

    def test_qr_dialog_done_is_the_dialogs_button(self):
        # Run 44978556102's atspi-timeout-qr-code-dialog-closed.json: with the QR
        # dialog open the page has a sensitive panel 'Done' (the whole window),
        # the still-insensitive main button 'Done' behind the modal, and the
        # dialog's own sensitive button 'Done'. The press must land on the last.
        nodes = [
            {"path": "0", "role": "panel", "name": "Done", "text": "",
             "ext": [0, 0, 1920, 977], "states": ["sensitive", "showing"]},
            {"path": "0.1", "role": "button", "name": "Done", "text": "",
             "ext": [909, 699, 102, 44], "states": ["focusable", "showing"]},
            {"path": "0.2", "role": "dialog", "name": "QR Code", "text": "",
             "ext": [0, 0, 1920, 977], "states": ["sensitive", "showing"]},
            {"path": "0.2.0", "role": "button", "name": "Done", "text": "",
             "ext": [808, 619, 304, 44], "states": ["focusable", "sensitive", "showing"]},
        ]
        self.assertEqual(raw_e2e.named(nodes, "Done")["role"], "panel")  # the old pick
        picked = raw_e2e.named(nodes, "Done", sensitive=True, role="button")
        self.assertEqual(picked["ext"], [808, 619, 304, 44])

    def test_setup_done_press_ignores_panels_and_insensitive_buttons(self):
        from unittest.mock import Mock
        harness = object.__new__(raw_e2e.Harness)
        harness.atspi = Mock(return_value={"how": "action:click"})
        nodes = [
            {"name": "Done", "role": "panel", "states": ["sensitive"]},
            {"name": "Done", "role": "button", "states": []},
            {"name": "Done", "role": "button", "states": ["sensitive"]},
        ]
        harness.setup_press(None, nodes, "Done")
        harness.atspi.assert_called_once_with(None, "act", raw_e2e.GS_APP, "Done", "button")

    def test_timeout_summary_lists_buttons_and_labels(self):
        nodes = [
            {"path": "0.1", "role": "button", "name": "Install",
             "text": "", "ext": [0, 0, 1, 1], "states": ["sensitive", "showing"]},
            {"path": "0.2", "role": "panel", "name": "",
             "text": "", "ext": [0, 0, 1, 1], "states": []},
        ]
        lines = raw_e2e.summarize_nodes(nodes)
        self.assertEqual(len(lines), 1)
        self.assertIn("button", lines[0])
        self.assertIn("'Install'", lines[0])
        self.assertIn("showing=True", lines[0])

    def test_disk_rows_match_despite_glib_nbsp_size(self):
        # glib's format_size separates value and unit with a non-breaking space
        # (CI run 44964323210: 'Unknown Disk 51.5\\xa0GB'); the harness matches
        # with a plain space.
        nodes = [{
            "path": "0.1", "role": "table row",
            "name": "Unknown Disk 51.5\u00a0GB", "text": "",
            "ext": [0, 0, 100, 20], "states": [],
        }]
        self.assertTrue(raw_e2e.has_text(nodes, "51.5 GB"))
        row = raw_e2e.row_containing(nodes, raw_e2e.TARGET_SIZE_TEXT)
        self.assertIsNotNone(row)
        self.assertEqual(row["role"], "table row")


class LiveSessionDiagnosticsTests(unittest.TestCase):
    """A live session that cannot draw the installer is explained, not guessed.

    Run 45927940366 (attempt 1) wedged after the live session drew: the
    session's desktop portal never started, gnome-setup blocked on it and
    never opened a window, and the AT-SPI desktop listed no application at
    all, so the harness only saw "no buttons, check boxes or labels".
    """

    FAILED_PORTAL = ("Id=xdg-desktop-portal.service\nActiveState=failed\nSubState=failed\n"
                     "Result=timeout\n"
                     "Id=xdg-desktop-portal-gnome.service\nActiveState=failed\nSubState=failed\n"
                     "Result=timeout\n")

    def test_a_failed_portal_is_read_from_the_unit_report(self):
        self.assertEqual(raw_e2e.failed_session_units(self.FAILED_PORTAL),
                         ["xdg-desktop-portal.service", "xdg-desktop-portal-gnome.service"])

    def test_a_healthy_or_starting_portal_is_not_a_failure(self):
        healthy = ("Id=xdg-desktop-portal.service\nActiveState=active\nSubState=running\n"
                   "Result=success\n")
        self.assertEqual(raw_e2e.failed_session_units(healthy), [])
        starting = "Id=xdg-desktop-portal.service\nActiveState=activating\nSubState=start\n"
        self.assertEqual(raw_e2e.failed_session_units(starting), [])
        self.assertEqual(raw_e2e.failed_session_units(""), [])

    def test_the_session_state_command_reports_the_portal_the_shell_and_the_coredumps(self):
        command = raw_e2e.session_state_command()
        self.assertIn("xdg-desktop-portal.service", command)
        self.assertIn("at-spi2-registryd.service", command)
        self.assertIn("journalctl --user -b", command)
        self.assertIn("/proc/$p/stack", command)
        self.assertIn("coredumpctl list", command)
        self.assertIn("coredumpctl info --no-pager gnome-shell", command)

    def test_the_session_commands_carry_the_live_session_environment(self):
        # `systemctl --user` without XDG_RUNTIME_DIR answers "Failed to connect
        # to bus" and the report comes back empty, which reads as no failure.
        for command in (raw_e2e.portal_state_command(), raw_e2e.session_state_command()):
            self.assertIn("XDG_RUNTIME_DIR", command)
            self.assertIn("DBUS_SESSION_BUS_ADDRESS", command)

    def test_a_failed_portal_ends_the_wait_with_the_reason(self):
        harness = object.__new__(raw_e2e.Harness)
        harness.portal_failed_at = None
        harness.ssh = lambda *args, **kwargs: self.FAILED_PORTAL
        # The first failure only starts the grace period: the portal can still
        # come back, and the installer can open its window without one.
        self.assertIsNone(harness.live_session_stall())
        harness.portal_failed_at = time.monotonic() - raw_e2e.PORTAL_GRACE - 1
        message = harness.live_session_stall()
        self.assertIn("xdg-desktop-portal.service", message)
        self.assertIn("portal", message)

    def test_a_stalled_wait_raises_the_retryable_stall(self):
        harness = object.__new__(raw_e2e.Harness)
        harness.snapshot = lambda *args: []
        harness.record_wait_failure = lambda *args: None
        with self.assertRaises(raw_e2e.LiveSessionStall) as ctx:
            harness.wait_for(None, "app", lambda nodes: False, "page", 60, stall=lambda: "wedged")
        self.assertIn("wedged", str(ctx.exception))
        self.assertIsInstance(ctx.exception, raw_e2e.Fail)

    def test_restarting_the_live_session_keeps_the_failed_attempts_evidence(self):
        import tempfile
        from pathlib import Path
        harness = object.__new__(raw_e2e.Harness)
        with tempfile.TemporaryDirectory() as tmp:
            harness.evidence = Path(tmp)
            (harness.evidence / "live-session-failure.txt").write_text("x")
            harness.vm = None
            harness.swtpm = None
            harness.results = raw_e2e.Results("gui")
            harness.results.current = "install"
            harness.portal_failed_at = 5.0
            harness.restart_live(1)
            self.assertTrue((harness.evidence / "attempt-1" / "live-session-failure.txt").is_file())
            self.assertFalse((harness.evidence / "live-session-failure.txt").exists())
            self.assertIsNone(harness.results.current)
            self.assertIsNone(harness.portal_failed_at)
            self.assertEqual(harness.results.live_retries[0]["attempt"], 1)

    def test_a_healthy_portal_never_stalls_the_wait(self):
        harness = object.__new__(raw_e2e.Harness)
        harness.portal_failed_at = None
        harness.ssh = lambda *args, **kwargs: (
            "Id=xdg-desktop-portal.service\nActiveState=active\nSubState=running\nResult=success\n")
        self.assertIsNone(harness.live_session_stall())

    def test_the_atspi_desktop_lists_the_applications_it_has(self):
        harness = object.__new__(raw_e2e.Harness)
        harness.atspi = lambda *args, **kwargs: {"error": "no application matching 'setup'",
                                                  "apps": ["Firefox", "org.gnome.Nautilus"]}
        self.assertEqual(harness.atspi_apps(None), ["Firefox", "org.gnome.Nautilus"])

    def test_the_stage_two_failure_path_collects_the_live_session_state(self):
        source = (RAW / "raw_e2e.py").read_text()
        self.assertIn("lambda: self.live_session_diagnose(runner, label)", source)
        self.assertIn("stall=self.live_session_stall", source)


class SwitchToCandidateTests(unittest.TestCase):
    """Only the registry's passing "blob unknown" is worth another `bootc switch`."""

    # evidence/bootc-switch.log of run 52988485456
    BLOB_UNKNOWN = "error: Switching: failed to invoke method GetBlob: fetching blob: blob unknown\n"

    def switch(self, outputs):
        """Run the step with one output per `bootc switch`; "" stages. Returns the saved log."""
        harness = object.__new__(raw_e2e.Harness)
        harness.args = mock.Mock(candidate="ghcr.io/o/i@sha256:new")
        saved = {}
        harness.save = saved.__setitem__
        self.switches = []

        def ssh(user, command, **kwargs):
            if command.startswith("bootc switch"):
                self.switches.append(outputs[len(self.switches)])
                return self.switches[-1]
            staged = None if self.switches[-1] else {"image": {"imageDigest": "sha256:new"}}
            return json.dumps({"status": {"staged": staged}})

        harness.ssh = ssh
        with mock.patch.object(raw_e2e.time, "sleep"):
            harness.switch_to_candidate()
        return saved["bootc-switch.log"]

    def test_a_blob_the_registry_lost_for_a_moment_is_tried_again(self):
        log = self.switch([self.BLOB_UNKNOWN, ""])
        self.assertEqual(len(self.switches), 2)
        self.assertIn("blob unknown", log)

    def test_a_blob_that_stays_unknown_fails(self):
        with self.assertRaises(raw_e2e.Fail):
            self.switch([self.BLOB_UNKNOWN] * 4)
        self.assertEqual(len(self.switches), 3)

    def test_any_other_failure_is_final(self):
        with self.assertRaises(raw_e2e.Fail):
            self.switch(["error: Switching: no space left on device\n", ""])
        self.assertEqual(len(self.switches), 1)


class FrozenShellTests(unittest.TestCase):
    """A frozen GNOME Shell is named, and its stacks are kept.

    In runs 50651560922 and 51726213689 the Shell froze at the first login and
    the harness reported GSConnect and fastfetch instead.
    """

    UNANSWERED = "ssh root: 'gdbus call' failed (1): Error: Timeout was reached"

    def setUp(self):
        self.now = 0.0
        clock = mock.Mock(monotonic=lambda: self.now, sleep=self.advance)
        patcher = mock.patch.object(raw_e2e, "time", clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.harness = object.__new__(raw_e2e.Harness)
        self.commands, self.saved = [], {}
        self.harness.ssh = self.ssh
        self.harness.save = self.saved.__setitem__
        self.harness.debug_shot = lambda label: self.commands.append(f"shot {label}")

    def advance(self, seconds):
        self.now += seconds

    def ssh(self, user, command, **kwargs):
        self.commands.append(command)
        return "stacks"

    def runner(self, *answers):
        """A session that gives these answers, the last one for ever; a call takes 25 s to time out."""
        answers = list(answers)

        def run(command):
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(answer, str):
                self.advance(25)
                raise raw_e2e.Fail(answer)
            return "(<false>,)"
        return run

    def test_a_shell_that_never_answers_fails_the_boot_with_its_stacks(self):
        self.harness.user_runner = lambda user: self.runner(self.UNANSWERED)
        with self.assertRaisesRegex(raw_e2e.Fail, "first boot: the desktop is frozen.*shell-stacks-first-boot.txt"):
            self.harness.require_shell("first boot")
        self.assertGreaterEqual(self.now, raw_e2e.SHELL_GRACE)
        self.assertEqual(self.saved, {"shell-stacks-first-boot.txt": "stacks"})
        # The frozen frame first: the stacks command ends the Shell.
        self.assertEqual(self.commands, ["shot shell-frozen-first-boot",
                                         raw_e2e.shell_stacks_command(raw_e2e.USER)])

    def test_a_shell_that_answers_late_or_fails_otherwise_is_left_alone(self):
        for answers in ((None,), (self.UNANSWERED, self.UNANSWERED, None),
                        ("ssh root: 'gdbus call' failed (1): Error: ServiceUnknown",)):
            with self.subTest(answers=answers):
                self.harness.user_runner = lambda user, answers=answers: self.runner(*answers)
                self.harness.require_shell("first boot")
                self.harness.live_shell_stacks(self.runner(*answers), "failure")
        self.assertEqual((self.commands, self.saved), ([], {}))

    def test_stacks_that_cannot_be_collected_do_not_hide_the_reason(self):
        self.harness.user_runner = lambda user: self.runner(self.UNANSWERED)
        self.harness.ssh = mock.Mock(side_effect=subprocess.TimeoutExpired("ssh", 600))
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(raw_e2e.Fail, "the desktop is frozen"):
                self.harness.require_shell("first boot")

    def test_a_frozen_live_session_keeps_its_stacks(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.harness.live_shell_stacks(self.runner(self.UNANSWERED), "failure")
        self.assertEqual(self.saved, {"live-shell-stacks-failure.txt": "stacks"})
        self.assertEqual(self.commands, [raw_e2e.shell_stacks_command("liveuser", live=True)])
        self.assertIn("GNOME Shell is frozen", out.getvalue())

    def test_the_stacks_command_aborts_the_shell_then_reads_its_dump(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            for name, body in (
                ("df", "echo 'df-output'"),
                ("free", "echo 'free-output'"),
                ("pgrep", "echo 42"),
                ("ps", "echo thread-list"),
                ("sleep", ":"),
                ("sudo",
                 'echo "$*" >>"$CALLS"\n'
                 'case "$*" in\n'
                 # The dump is there on the third look, as when it is still being written.
                 '  coredumpctl*) [ "$(grep -c coredumpctl "$CALLS")" -ge 3 ] '
                 '&& echo "Stack trace of thread 42";;\n'
                 '  journalctl*) echo "(coredump-worker)[99]: dumped core";;\n'
                 'esac'),
            ):
                stub = Path(tmp) / name
                stub.write_text(f"#!/bin/bash\n{body}\n")
                stub.chmod(0o755)
            out = subprocess.run(["bash", "-c", raw_e2e.shell_stacks_command("tester")], text=True,
                                 capture_output=True, timeout=30,
                                 env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "CALLS": str(calls)})
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("== space before", out.stdout)
            self.assertIn("df-output", out.stdout)
            self.assertIn("free-output", out.stdout)
            self.assertIn("thread-list", out.stdout)
            self.assertIn("Stack trace of thread 42", out.stdout)
            self.assertIn("== space after", out.stdout)
            self.assertIn("== coredump journal", out.stdout)
            self.assertIn("(coredump-worker)[99]: dumped core", out.stdout)
            self.assertEqual(
                calls.read_text().splitlines(),
                ["kill -ABRT 42"]
                + ["coredumpctl info --no-pager 42"] * 4
                + ["journalctl -b --no-pager -o short-monotonic -u systemd-coredump*"],
            )

    def test_the_live_stacks_command_mounts_tmpfs_and_restarts_coredumpd_before_abort(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            conf = Path(tmp) / "coredump.conf"
            for name, body in (
                ("df", "echo 'df-live'"),
                ("free", "echo 'free-live'"),
                ("mountpoint", "exit 1"),
                ("pgrep", "echo 77"),
                ("ps", "echo live-threads"),
                ("sleep", ":"),
                ("sudo",
                 'echo "$*" >>"$CALLS"\n'
                 'case "$*" in\n'
                 '  tee\\ *) cat >"$CONF";;\n'
                 '  "systemctl is-active --quiet systemd-coredumpd.service") exit 0;;\n'
                 # Register unit comes back on the second poll after restart.
                 '  "systemctl is-active --quiet systemd-coredump-register.service")\n'
                 '    [ "$(grep -c systemd-coredump-register "$CALLS")" -ge 2 ];;\n'
                 '  coredumpctl*) echo "Stack trace of thread 77";;\n'
                 '  journalctl*) echo "(coredump-worker)[100]: processed";;\n'
                 'esac'),
            ):
                stub = Path(tmp) / name
                stub.write_text(f"#!/bin/bash\n{body}\n")
                stub.chmod(0o755)
            out = subprocess.run(["bash", "-c", raw_e2e.shell_stacks_command("liveuser", live=True)],
                                 text=True, capture_output=True, timeout=30,
                                 env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}",
                                      "CALLS": str(calls), "CONF": str(conf)})
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("== prepare live coredump", out.stdout)
            self.assertIn("Stack trace of thread 77", out.stdout)
            self.assertIn("(coredump-worker)[100]: processed", out.stdout)
            self.assertEqual(conf.read_text(), "[Coredump]\nStorage=none\nCompress=no\n")
            recorded = calls.read_text().splitlines()
            self.assertEqual(
                recorded,
                [
                    "mkdir -p /var/lib/systemd/coredump /run/systemd/coredump.conf.d",
                    "tee /run/systemd/coredump.conf.d/99-utah-e2e.conf",
                    "mount -t tmpfs -o mode=0755,size=75% tmpfs /var/lib/systemd/coredump",
                    "restorecon /var/lib/systemd/coredump",
                    "systemctl is-active --quiet systemd-coredumpd.service",
                    "systemctl restart systemd-coredumpd.service",
                    "systemctl is-active --quiet systemd-coredump-register.service",
                    "systemctl is-active --quiet systemd-coredump-register.service",
                    "kill -ABRT 77",
                    "coredumpctl info --no-pager 77",
                    "coredumpctl info --no-pager 77",
                    "journalctl -b --no-pager -o short-monotonic -u systemd-coredump*",
                ],
            )

    def test_the_live_stacks_command_skips_remount_and_restart_when_not_needed(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            for name, body in (
                ("df", "echo 'df-live'"),
                ("free", "echo 'free-live'"),
                ("mountpoint", "exit 0"),
                ("pgrep", "echo 88"),
                ("ps", "echo live-threads"),
                ("sleep", ":"),
                ("sudo",
                 'echo "$*" >>"$CALLS"\n'
                 'case "$*" in\n'
                 '  "systemctl is-active --quiet systemd-coredumpd.service") exit 3;;\n'
                 '  coredumpctl*) echo "Stack trace of thread 88";;\n'
                 'esac'),
            ):
                stub = Path(tmp) / name
                stub.write_text(f"#!/bin/bash\n{body}\n")
                stub.chmod(0o755)
            out = subprocess.run(["bash", "-c", raw_e2e.shell_stacks_command("liveuser", live=True)],
                                 text=True, capture_output=True, timeout=30,
                                 env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "CALLS": str(calls)})
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("Stack trace of thread 88", out.stdout)
            recorded = calls.read_text().splitlines()
            self.assertNotIn("mount -t tmpfs -o mode=0755,size=75% tmpfs /var/lib/systemd/coredump", recorded)
            self.assertNotIn("systemctl restart systemd-coredumpd.service", recorded)
            self.assertIn("kill -ABRT 88", recorded)

    def test_the_desktop_is_checked_before_its_screenshot_and_before_the_checks(self):
        class Stop(Exception):
            pass

        harness = self.harness
        harness.require_shell = mock.Mock(side_effect=Stop)
        harness.welcome_dialog_gone = harness.close_overview = lambda *args: None
        harness.shot = harness.copy_guest_scripts = mock.Mock()
        with self.assertRaises(Stop):
            harness.desktop_and_status("first boot", "14-first-boot")
        with self.assertRaises(Stop):
            harness.check_installed("first boot", "14-first-boot")
        harness.shot.assert_not_called()

    def test_setup_diagnostics_take_the_live_stacks_last(self):
        order = []
        for name in ("setup_dump", "shot", "live_session_diagnose", "grab_install_log",
                     "grab_sysinstall_journal", "live_shell_stacks"):
            setattr(self.harness, name, lambda *args, name=name: order.append(name))
        self.harness.setup_diagnose(None, "failure")
        self.assertEqual(order[-1], "live_shell_stacks")
        self.assertIn("live_session_diagnose", order)


class OptionalEncryptionTests(unittest.TestCase):
    """gnome-setup's "Encrypt Disk" switch: encrypted by default, the user may turn it off."""

    workflow = yaml.safe_load(WORKFLOW.read_text())
    definitions = RAW / "src/usr/libexec/utah-live-definitions"
    post = RAW / "src/usr/libexec/utah-sysinstall-post"
    bios = "21686148-6449-6e6f-744e-656564454649"
    table = {"partitiontable": {"sectorsize": 512, "partitions": [
        {"node": "/dev/vda1", "type": "21686148-6449-6E6F-744E-656564454649",
         "uuid": "0A0A0A0A-0000-4000-8000-000000000001", "size": 2048, "name": "BIOS-BOOT"},
        {"node": "/dev/vda2", "type": "C12A7328-F81F-11D2-BA4B-00A0C93EC93B",
         "uuid": "0A0A0A0A-0000-4000-8000-000000000002", "size": 1024000, "name": "EFI-SYSTEM"},
        {"node": "/dev/vda3", "type": "0FC63DAF-8483-4772-8E79-3D69D8477DE4",
         "uuid": "0A0A0A0A-0000-4000-8000-000000000003", "size": 2048000, "name": "boot"},
        {"node": "/dev/vda4", "type": "4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709",
         "uuid": "0A0A0A0A-0000-4000-8000-000000000004", "size": 9000000, "name": "root"},
    ]}}

    def generate(self, tpm2):
        """Run utah-live-definitions' generator over a medium's sfdisk table."""
        text = self.definitions.read_text()
        script = text[text.index("<<'PY'\n") + len("<<'PY'\n"):text.index("\nPY\n")]
        with tempfile.TemporaryDirectory() as d:
            out, plain = Path(d) / "repart.d", Path(d) / "repart-unencrypted.d"
            out.mkdir()
            plain.mkdir()
            subprocess.run([sys.executable, "-", str(out), "/dev/vda4", "1" if tpm2 else "0", self.bios,
                            json.dumps(self.table), str(plain)], input=script, text=True, check=True)
            return ({f.name: f.read_text() for f in sorted(out.iterdir())},
                    {f.name: f.read_text() for f in sorted(plain.iterdir())})

    def test_both_definition_sets_copy_the_same_partitions_only_one_encrypts_the_root(self):
        for tpm2, encrypt in ((True, ["Encrypt=key-file+tpm2", "TPM2PCRs=7"]), (False, ["Encrypt=key-file"])):
            with self.subTest(tpm2=tpm2):
                encrypted, plain = self.generate(tpm2)
                self.assertEqual(sorted(encrypted), ["02-copy.conf", "03-copy.conf", "04-copy.conf"])
                self.assertEqual(sorted(plain), sorted(encrypted))
                for name in ("02-copy.conf", "03-copy.conf"):
                    self.assertEqual(plain[name], encrypted[name])
                root = encrypted["04-copy.conf"].splitlines()
                self.assertEqual(root[-len(encrypt):], encrypt)
                self.assertEqual(plain["04-copy.conf"].splitlines(), root[:-len(encrypt)])
                self.assertIn("CopyBlocks=/dev/disk/by-partuuid/0a0a0a0a-0000-4000-8000-000000000004",
                              plain["04-copy.conf"])
                for text in plain.values():
                    self.assertNotIn("Encrypt=", text)
                    self.assertNotIn("TPM2PCRs=", text)

    def test_gnome_setup_is_pointed_at_the_unencrypted_definitions(self):
        pages = configparser.ConfigParser(interpolation=None)
        pages.read_string((RAW / "src/usr/share/utah/gnome-setup/pages.conf").read_text())
        path = pages["page:installer"]["unencrypted-definitions"]
        self.assertEqual(path, "/run/utah-live/repart-unencrypted.d")
        self.assertEqual(path, raw_e2e.PLAIN_DEFINITIONS)
        self.assertIn(f"out_plain={path}\n", self.definitions.read_text())
        steps = pages["modes"]["live-initial-setup"].split(";")
        self.assertLess(steps.index("installer"), steps.index("disk-passphrase"))

    def test_boot_publication_requires_verified_enrollment(self):
        post = self.post.read_text()
        self.assertIn('mv "$efi/EFI" "$efi/utah-pending"', post)
        self.assertLess(post.index('    verify_enrollment\n'), post.index('mv "$efi/utah-pending" "$efi/EFI"'))
        self.assertLess(post.index('mv "$efi/utah-pending" "$efi/EFI"'), post.index('    publish_boot\n'))
        patch = (RAW / "gnome-setup-boot.patch").read_text()
        self.assertIn("publish_installed_boot().await?", patch)
        self.assertIn("Ok(()) => self.obj().go_next()", patch)

    def test_blank_password_check_only_accepts_a_wrong_password(self):
        post = self.post.read_text()
        probe = post.split('python3 - "$root_part" "$@" <<\'PY\'\n')[1].split("\nPY\n")[0]
        for result in (0, 1, -1, -5):
            with self.subTest(result=result), mock.patch("ctypes.CDLL") as library:
                lib = library.return_value
                lib.crypt_init.return_value = lib.crypt_load.return_value = 0
                lib.crypt_activate_by_passphrase.return_value = result
                with mock.patch.object(sys, "argv", ["probe", "disk"]):
                    if result == -1:
                        exec(probe)
                    else:
                        with self.assertRaises(SystemExit):
                            exec(probe)
                lib.crypt_activate_by_passphrase.assert_called_once_with(mock.ANY, None, -1, b"", 0, 0)
                lib.crypt_free.assert_called_once()

    def test_enrollment_gate_checks_slots_and_blank_password(self):
        post = self.post.read_text()
        gate = post[post.index("verify_enrollment()"):post.index("# Stage the whole EFI tree")]
        recovery = {"type": "systemd-recovery", "keyslots": ["2"]}
        tpm = {"type": "systemd-tpm2", "keyslots": ["1"]}
        for tokens, slots, tpm2, blank_rejected, accepted in (
            ([recovery, tpm], "12", 1, True, True),
            ([recovery], "12", 0, True, True),
            ([recovery], "12", 0, False, False),
            ([recovery, tpm], "012", 1, True, False),
            ([recovery], "012", 0, True, False),
            ([recovery], "12", 1, True, False),
            ([tpm], "12", 1, True, False),
            ([recovery], "2", 0, True, False),
            ([recovery, {"type": "unknown", "keyslots": ["1"]}], "12", 0, True, False),
        ):
            with self.subTest(tokens=tokens, slots=slots, tpm2=tpm2, blank_rejected=blank_rejected):
                metadata = {"tokens": dict(enumerate(tokens)), "keyslots": dict.fromkeys(slots)}
                script = f"""
                set -euo pipefail
                root_part=test
                target=test
                tpm2={tpm2}
                luks=1
                esp=test
                efi=$PWD
                receipt=prepared
                echo "root esp $tpm2" > "$receipt"
                mkdir utah-pending
                cryptsetup() {{ if [[ $1 == luksUUID ]]; then echo root; else cat; fi; }}
                blkid() {{ echo esp; }}
                mount() {{ :; }}
                umount() {{ :; }}
                log() {{ :; }}
                empty_passphrase() {{ {"true" if blank_rejected else "false"}; }}
                {gate}
                """
                with tempfile.TemporaryDirectory() as tmp:
                    result = subprocess.run(["bash", "-c", script], input=json.dumps(metadata),
                                            cwd=tmp, text=True, capture_output=True)
                    self.assertEqual(result.returncode == 0, accepted, result.stderr)
                    self.assertEqual((Path(tmp) / "EFI").exists(), accepted)
                    self.assertEqual((Path(tmp) / "utah-pending").exists(), not accepted)

    def test_a_leftover_receipt_does_not_block_a_reinstall(self):
        post = self.post.read_text()
        gate = post[post.index("verify_enrollment()"):post.index("# Stage the whole EFI tree")]
        for luks, root, esp in ((1, "new", "esp"), (1, "root", "new"), (0, "root", "esp")):
            with self.subTest(luks=luks, root=root, esp=esp):
                script = f"""
                set -euo pipefail
                root_part=test
                target=test
                luks={luks}
                esp=test
                efi=$PWD
                receipt=prepared
                echo "root esp 0" > "$receipt"
                mkdir utah-pending
                cryptsetup() {{ echo {root}; }}
                blkid() {{ echo {esp}; }}
                mount() {{ exit 9; }}
                log() {{ :; }}
                {gate}
                echo prepare
                """
                with tempfile.TemporaryDirectory() as tmp:
                    result = subprocess.run(["bash", "-c", script], cwd=tmp, text=True, capture_output=True)
                    self.assertEqual((result.returncode, result.stdout), (0, "prepare\n"), result.stderr)
                    self.assertFalse((Path(tmp) / "prepared").exists())
                    self.assertFalse((Path(tmp) / "EFI").exists())

    def test_post_install_takes_a_plain_btrfs_root_and_leaves_luks_settings_to_luks(self):
        lines = self.post.read_text().splitlines()
        self.assertIn('    elif [[ "${fstype}" == crypto_LUKS ]]; then root_part="${part}" luks=1', lines)
        self.assertIn('    elif [[ "${fstype}" == btrfs ]]; then root_part="${part}"', lines)
        self.assertIn('    root_dev="${root_part}"', lines)
        guarded = set()
        for start, line in enumerate(lines):
            if line == 'if [[ "${luks}" == 1 ]]; then':
                end = next(i for i in range(start, len(lines)) if lines[i] in ("fi", "else"))
                guarded.update(range(start, end))
        for needle in ("empty_passphrase \"$mapper\"", 'root_dev="/dev/mapper/',
                       "rd.luks.uuid=${luks_uuid}", '>"$d/etc/crypttab"'):
            with self.subTest(needle=needle):
                at = [i for i, line in enumerate(lines) if needle in line]
                self.assertTrue(at)
                self.assertTrue(all(i in guarded for i in at), f"{needle!r} runs for a plain root too")
        self.assertIn('[[ "${luks}" == 0 ]] || cryptsetup close "${mapper}"', lines)

    def test_the_harness_takes_the_encryption_mode(self):
        base = ["--raw", "m.raw", "--work", "w", "--candidate", "r@sha256:0", "--ssh-key", "k"]
        self.assertEqual(raw_e2e.arg_parser().parse_args(base).encryption, "on")
        self.assertEqual(raw_e2e.arg_parser().parse_args(base + ["--encryption", "off"]).encryption, "off")
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            raw_e2e.arg_parser().parse_args(base + ["--encryption", "maybe"])

    def test_unencrypted_boots_expect_no_prompt_at_all(self):
        phases = ("first boot", "after bootc switch", "after bootc rollback")
        plain = raw_e2e.unlock_plan(False, tpm=True)
        self.assertEqual([plain[p][0] for p in phases], ["none"] * 3)
        self.assertEqual([raw_e2e.unlock_plan(True, tpm=True)[p][0] for p in phases], ["tpm", "recovery", "tpm"])
        self.assertEqual([raw_e2e.unlock_plan(True, tpm=False)[p][0] for p in phases], ["pin", "recovery", "pin"])
        self.assertEqual(raw_e2e.unlock_plan(True, tpm=False)["first boot"][1], "12-first-boot-luks-prompt")
        self.assertEqual(len({label for _, label in plain.values()}), 3)

    def test_a_plain_root_has_no_dm_crypt_crypttab_or_luks_karg(self):
        clean = raw_e2e.parse_facts("root_source=/dev/vda4\nroot_types=part disk \ncrypttab=\nluks_kargs=\n")
        self.assertEqual(raw_e2e.plain_root_problems(clean), [])
        for facts, problem in (
            ({**clean, "root_source": "/dev/mapper/luks-1", "root_types": "crypt part disk"}, "dm-crypt"),
            ({**clean, "crypttab": "luks-1 UUID=1 none discard;"}, "/etc/crypttab"),
            ({**clean, "luks_kargs": "rd.luks.uuid=1"}, "rd.luks.uuid=1"),
            ({**clean, "root_types": ""}, "no block device"),
        ):
            with self.subTest(problem=problem):
                problems = raw_e2e.plain_root_problems(facts)
                self.assertEqual(len(problems), 1)
                self.assertIn(problem, problems[0])
        self.assertIn("lsblk -nso TYPE", raw_e2e.PLAIN_ROOT_FACTS)

    @staticmethod
    def switch_nodes(checked, role="switch"):
        states = ["sensitive", "showing"] + (["checked"] if checked else [])
        return [{"path": "0.1", "role": "label", "name": "Encrypt Disk", "text": "Encrypt Disk",
                 "ext": [0, 0, 10, 10], "states": ["sensitive", "showing"]},
                {"path": "0.0", "role": role, "name": "Encrypt Disk", "text": "",
                 "ext": [0, 0, 100, 40], "states": states}]

    def test_the_switch_is_found_by_role_not_by_its_title_label(self):
        for role in raw_e2e.SWITCH_ROLES:
            with self.subTest(role=role):
                self.assertEqual(raw_e2e.encrypt_switch(self.switch_nodes(True, role))["path"], "0.0")
        self.assertIsNone(raw_e2e.encrypt_switch(self.switch_nodes(True)[:1]))
        self.assertTrue(raw_e2e.switch_is(True)(self.switch_nodes(True)))
        self.assertFalse(raw_e2e.switch_is(False)(self.switch_nodes(True)))
        self.assertTrue(raw_e2e.switch_is(False)(self.switch_nodes(False)))

    @staticmethod
    def harness(encrypt):
        harness = object.__new__(raw_e2e.Harness)
        harness.encrypt = encrypt
        harness.results = raw_e2e.Results("gui")
        harness.press = mock.Mock()
        harness.shot = mock.Mock()
        return harness

    def test_the_switch_is_on_by_default_and_turned_off_only_when_asked(self):
        on = self.harness(True)
        self.assertTrue(on.choose_encryption(None, self.switch_nodes(True), 0))
        on.press.assert_not_called()
        self.assertEqual(on.results.encryption["switch_default"], "on")
        off = self.harness(False)
        self.assertFalse(off.choose_encryption(None, self.switch_nodes(True), 0))
        args, kwargs = off.press.call_args
        self.assertEqual(args[1:3], (raw_e2e.GS_APP, "Encrypt Disk"))
        self.assertEqual(kwargs["role"], "switch")
        self.assertTrue(off.choose_encryption(None, self.switch_nodes(False), 5))
        self.assertEqual(off.press.call_count, 1)
        with self.assertRaises(raw_e2e.Fail):
            self.harness(True).choose_encryption(None, self.switch_nodes(False), 0)

    def test_a_disk_page_without_the_switch_fails_after_a_grace(self):
        harness = self.harness(True)
        self.assertFalse(harness.choose_encryption(None, [], 5))
        with self.assertRaises(raw_e2e.Fail):
            harness.choose_encryption(None, [], 30)

    def test_the_confirmation_must_not_contradict_the_switch(self):
        def says(text):
            return raw_e2e.confirm_says([{"name": "", "text": text}])
        self.assertEqual(says("Erase all data? The disk will not be encrypted."), "unencrypted")
        self.assertEqual(says("The disk will be encrypted, and you will need to save a recovery key."), "encrypted")
        self.assertIsNone(says("Begin Installation?"))
        # Neither sentence may make the confirmation read as another page.
        for text in (raw_e2e.CONFIRM_ENCRYPTED_TEXT, raw_e2e.CONFIRM_PLAIN_TEXT):
            nodes = [{"path": "0", "role": "label", "name": "Begin Installation?", "text": "",
                      "states": ["showing"]},
                     {"path": "1", "role": "label", "name": text, "text": "", "states": ["showing"]}]
            self.assertIs(raw_e2e.classify_setup_page(nodes), raw_e2e.Page.CONFIRM)

    def test_ci_runs_an_unencrypted_leg_for_the_main_flavor_on_prs_and_nightly(self):
        on = self.workflow[True]
        dispatch = on["workflow_dispatch"]["inputs"]["encryption"]
        self.assertEqual((dispatch["type"], dispatch["options"], dispatch["default"]), ("choice", ["on", "off"], "on"))
        self.assertEqual(on["workflow_call"]["inputs"]["encryption"]["default"], "on")
        resolve = self.workflow["jobs"]["resolve"]["steps"][-1]
        self.assertEqual(resolve["env"]["ENCRYPTION"], "${{ inputs.encryption || 'on' }}")
        self.assertIn('( "$EVENT" == pull_request || "$EVENT" == schedule )', resolve["run"])
        self.assertIn('[[ "$iso" == true && "$ENCRYPTION" == on', resolve["run"])
        self.assertIn('.encryption = "off" | .iso = false', resolve["run"])
        e2e = self.workflow["jobs"]["e2e"]
        self.assertEqual(e2e["env"]["ENCRYPTION"], "${{ matrix.encryption }}")
        self.assertIn("unencrypted", e2e["name"])
        runs = [s["run"] for s in e2e["steps"] if "python3 iso/raw/raw_e2e.py" in s.get("run", "")]
        self.assertEqual(len(runs), 3)
        for run in runs:
            self.assertIn('--encryption "$ENCRYPTION"', run)
        upload = next(s for s in e2e["steps"] if "upload-artifact" in s.get("uses", ""))
        self.assertIn("-unencrypted", upload["with"]["name"])


if __name__ == "__main__":
    unittest.main()
