"""Tests for scripts/detect-dead-gates.py.

The dead-gate detector asks the GitHub API what the latest run of each gate's
job did, and reports the gates that are dead. The pure logic is classify_gate:
it turns a latest-run summary into a state (healthy, failed, stale, never).
These tests cover each state and the freshness window.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import sys
import tempfile
import unittest
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

_spec = importlib.util.spec_from_file_location(
    "detect_dead_gates", ROOT / "scripts" / "detect-dead-gates.py")
detect_dead_gates = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(detect_dead_gates)
ddg = detect_dead_gates


def summary(has_run, conclusion, age_seconds=None):
    if age_seconds is None:
        last_date = None if not has_run else dt.datetime.now(timezone.utc)
    else:
        last_date = (dt.datetime.now(timezone.utc)
                     - dt.timedelta(seconds=age_seconds))
    return {
        "has_run": has_run,
        "last_conclusion": conclusion if has_run else None,
        "last_date": last_date,
    }


class ClassifyGateTests(unittest.TestCase):
    def test_healthy(self):
        cls = ddg.classify_gate(summary(True, "success"), sla_days=2)
        self.assertEqual(cls["state"], "healthy")

    def test_failed(self):
        cls = ddg.classify_gate(summary(True, "failure"), sla_days=2)
        self.assertEqual(cls["state"], "failed")

    def test_missing_conclusion_is_not_healthy(self):
        # A completed run with no recorded conclusion is not green: report it
        # as failed rather than healthy so a silent gate cannot pass.
        cls = ddg.classify_gate(summary(True, None), sla_days=2)
        self.assertEqual(cls["state"], "failed")

    def test_never_ran(self):
        cls = ddg.classify_gate(summary(False, None), sla_days=2)
        self.assertEqual(cls["state"], "never")

    def test_stale_when_older_than_sla(self):
        cls = ddg.classify_gate(summary(True, "success",
                                        age_seconds=3 * 86400),
                                sla_days=2)
        self.assertEqual(cls["state"], "stale")

    def test_not_stale_within_sla(self):
        cls = ddg.classify_gate(summary(True, "success",
                                        age_seconds=86400),
                                sla_days=2)
        self.assertEqual(cls["state"], "healthy")

    def test_failure_beats_age(self):
        # A recent failure is reported as failed even though it is within the
        # freshness window.
        cls = ddg.classify_gate(summary(True, "failure",
                                        age_seconds=3600),
                                sla_days=2)
        self.assertEqual(cls["state"], "failed")

    def test_skipped_is_not_healthy(self):
        cls = ddg.classify_gate(summary(True, "skipped"), sla_days=2)
        self.assertEqual(cls["state"], "failed")

    def test_timed_out_is_not_healthy(self):
        cls = ddg.classify_gate(summary(True, "timed_out"), sla_days=2)
        self.assertEqual(cls["state"], "failed")


class LatestRunSummaryTests(unittest.TestCase):
    def test_matrix_gate_reports_failed_leg(self):
        # A matrix gate whose first leg passed but a later leg failed is
        # reported as failed, not healthy. The old code stopped at the first
        # matching leg and missed the failure.
        def fake(url, token):
            if "/jobs" in url:
                return {"jobs": [
                    {"name": "e2e (fedora)", "conclusion": "success"},
                    {"name": "e2e (rhel)", "conclusion": "failure"},
                ]}
            return {"workflow_runs": [{
                "status": "completed",
                "jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs",
                "started_at": "2026-01-01T00:00:00Z",
            }]}
        gate = {"workflow": ".github/workflows/image-installer.yml", "job": "e2e"}
        with patch.object(ddg, "_http_get_json", side_effect=fake):
            summ = ddg.latest_run_summary("t", "o", "r", gate)
        self.assertEqual(summ["last_conclusion"], "failure")

    def test_all_matrix_legs_pass_is_healthy(self):
        def fake(url, token):
            if "/jobs" in url:
                return {"jobs": [
                    {"name": "e2e (fedora)", "conclusion": "success"},
                    {"name": "e2e (rhel)", "conclusion": "success"},
                ]}
            return {"workflow_runs": [{
                "status": "completed",
                "jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs",
                "started_at": "2026-01-01T00:00:00Z",
            }]}
        gate = {"workflow": ".github/workflows/image-installer.yml", "job": "e2e"}
        with patch.object(ddg, "_http_get_json", side_effect=fake):
            summ = ddg.latest_run_summary("t", "o", "r", gate)
        self.assertEqual(summ["last_conclusion"], "success")

    def test_run_started_at_populates_last_date(self):
        def fake(url, token):
            if "/jobs" in url:
                return {"jobs": [{"name": "e2e (utah)", "conclusion": "success"}]}
            return {"workflow_runs": [{
                "status": "completed",
                "jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs",
                "run_started_at": "2026-12-21T07:59:07Z",
            }]}
        gate = {"workflow": ".github/workflows/image-installer.yml", "job": "e2e"}
        with patch.object(ddg, "_http_get_json", side_effect=fake):
            summ = ddg.latest_run_summary("t", "o", "r", gate)
        self.assertEqual(
            summ["last_date"],
            dt.datetime(2026, 12, 21, 7, 59, 7, tzinfo=timezone.utc),
        )

    def test_paginated_jobs_finds_failure_on_second_page(self):
        def fake(url, token):
            if "/jobs" in url and "page=2" in url:
                return {
                    "total_count": 2,
                    "jobs": [{"name": "e2e (utah-gaming)", "conclusion": "failure"}],
                }
            if "/jobs" in url:
                return {
                    "total_count": 2,
                    "jobs": [{"name": "e2e (utah)", "conclusion": "success"}],
                }
            return {"workflow_runs": [{
                "status": "completed",
                "jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs",
                "run_started_at": "2026-12-21T07:59:07Z",
            }]}
        gate = {"workflow": ".github/workflows/image-installer.yml", "job": "e2e"}
        with patch.object(ddg, "_http_get_json", side_effect=fake):
            summ = ddg.latest_run_summary("t", "o", "r", gate)
        self.assertEqual(summ["last_conclusion"], "failure")


class GateWithCallerDeadGateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.wf_dir = self.root / ".github" / "workflows"
        self.wf_dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_workflow(self, name: str, data: dict):
        (self.wf_dir / name).write_text(yaml.safe_dump(data))

    def _write_installer(self, backend_default="auto"):
        self._write_workflow("image-installer.yml", {
            "name": "Image-based installer",
            "on": {
                "workflow_call": {
                    "inputs": {
                        "backend": {"type": "string", "default": backend_default},
                    },
                },
                "schedule": [{"cron": "41 7 * * *"}],
                "workflow_dispatch": {},
            },
            "jobs": {
                "resolve": {"runs-on": "ubuntu-26.04"},
                "e2e": {
                    "name": "e2e (${{ matrix.image }}${{ matrix.encryption == 'off' && ', unencrypted' || '' }})",
                    "runs-on": "ubuntu-26.04",
                },
            },
        })

    def test_gate_with_queries_matching_caller_and_ignores_other_callers(self):
        self._write_installer()
        self._write_workflow("post-testing-e2e.yml", {
            "name": "Post-Testing E2E",
            "on": {"workflow_dispatch": {}},
            "jobs": {
                "gnome-setup": {
                    "name": "gnome-setup (${{ matrix.image }})",
                    "uses": "./.github/workflows/image-installer.yml",
                    "with": {"backend": "composefs"},
                },
                "gnome-setup-ostree": {
                    "name": "gnome-setup-ostree (${{ matrix.image }})",
                    "uses": "./.github/workflows/image-installer.yml",
                    "with": {"backend": "ostree"},
                },
            },
        })
        gate = {
            "workflow": ".github/workflows/image-installer.yml",
            "job": "e2e",
            "with": {"backend": "composefs"},
        }
        urls_seen = []

        def fake(url, token):
            urls_seen.append(url)
            if "/workflows/post-testing-e2e.yml/runs" in url:
                return {"workflow_runs": [{
                    "id": 99,
                    "status": "completed",
                    "run_started_at": "2026-12-21T07:59:07Z",
                    "jobs_url": "https://api.github.com/runs/99/jobs",
                }]}
            if "/runs/99/jobs" in url:
                return {"jobs": [
                    {"name": "gnome-setup (utah) / resolve", "conclusion": "success"},
                    {"name": "gnome-setup (utah) / e2e (utah)", "conclusion": "failure"},
                    {"name": "gnome-setup-ostree (utah) / e2e (utah)", "conclusion": "success"},
                ]}
            raise AssertionError(f"unexpected URL: {url}")

        with patch.object(ddg, "_http_get_json", side_effect=fake):
            summ = ddg.latest_run_summary("t", "o", "r", gate, root=self.root)

        self.assertFalse(any("image-installer.yml" in u for u in urls_seen))
        self.assertTrue(summ["has_run"])
        self.assertEqual(summ["last_conclusion"], "failure")
        self.assertEqual(
            summ["last_date"],
            dt.datetime(2026, 12, 21, 7, 59, 7, tzinfo=timezone.utc),
        )

    def test_gate_with_no_matching_caller_reports_never(self):
        self._write_installer(backend_default="auto")
        self._write_workflow("post-testing-e2e.yml", {
            "name": "Post-Testing E2E",
            "on": {"workflow_dispatch": {}},
            "jobs": {
                "gnome-setup": {
                    "uses": "./.github/workflows/image-installer.yml",
                },
            },
        })
        gate = {
            "workflow": ".github/workflows/image-installer.yml",
            "job": "e2e",
            "with": {"backend": "composefs"},
        }
        with patch.object(ddg, "_http_get_json",
                          side_effect=AssertionError("must not query API")):
            summ = ddg.latest_run_summary("t", "o", "r", gate, root=self.root)

        self.assertEqual(
            summ, {"has_run": False, "last_conclusion": None, "last_date": None})
        self.assertEqual(ddg.classify_gate(summ, sla_days=14)["state"], "never")

    def test_gate_with_multiple_caller_workflows_picks_newest_run(self):
        self._write_installer()
        for wf_name in ("caller-a.yml", "caller-b.yml"):
            self._write_workflow(wf_name, {
                "name": wf_name,
                "on": {"workflow_dispatch": {}},
                "jobs": {
                    "install": {
                        "uses": "./.github/workflows/image-installer.yml",
                        "with": {"backend": "composefs"},
                    },
                },
            })
        gate = {
            "workflow": ".github/workflows/image-installer.yml",
            "job": "e2e",
            "with": {"backend": "composefs"},
        }

        def fake(url, token):
            if "caller-a.yml/runs" in url:
                return {"workflow_runs": [{
                    "id": 1,
                    "status": "completed",
                    "run_started_at": "2026-12-20T07:00:00Z",
                    "jobs_url": "https://api.github.com/runs/1/jobs",
                }]}
            if "caller-b.yml/runs" in url:
                return {"workflow_runs": [{
                    "id": 2,
                    "status": "completed",
                    "run_started_at": "2026-12-21T07:00:00Z",
                    "jobs_url": "https://api.github.com/runs/2/jobs",
                }]}
            if "/runs/2/jobs" in url:
                return {"jobs": [
                    {"name": "install / e2e (utah)", "conclusion": "success"},
                ]}
            raise AssertionError(f"unexpected URL: {url}")

        with patch.object(ddg, "_http_get_json", side_effect=fake):
            summ = ddg.latest_run_summary("t", "o", "r", gate, root=self.root)

        self.assertEqual(summ["last_conclusion"], "success")
        self.assertEqual(
            summ["last_date"],
            dt.datetime(2026, 12, 21, 7, 0, 0, tzinfo=timezone.utc),
        )

    def test_main_reports_not_ok_when_with_gate_has_no_matching_caller(self):
        self._write_installer(backend_default="auto")
        self._write_workflow("post-testing-e2e.yml", {
            "name": "Post-Testing E2E",
            "on": {"workflow_dispatch": {}},
            "jobs": {
                "gnome-setup": {
                    "uses": "./.github/workflows/image-installer.yml",
                    "with": {"backend": "ostree"},
                },
            },
        })
        (self.root / ".github" / "green-criteria.yml").write_text(yaml.safe_dump({
            "version": 1,
            "criteria": [{
                "id": "composefs_lifecycle",
                "enforcement": "blocking",
                "freshness_sla_days": 14,
                "gates": [{
                    "workflow": ".github/workflows/image-installer.yml",
                    "job": "e2e",
                    "with": {"backend": "composefs"},
                }],
            }],
        }))
        output = io.StringIO()
        with patch.object(ddg, "_http_get_json",
                          side_effect=AssertionError("must not query API")), \
                patch("sys.stdout", output), \
                patch.object(Path, "resolve", return_value=self.root):
            rc = ddg.main(["--repo", "o/r", "--token", "t"])
        self.assertEqual(rc, 1)
        self.assertIn("not ok 1 - composefs_lifecycle: no run found",
                      output.getvalue())


class TapTests(unittest.TestCase):
    def test_emit_tap(self):
        reports = [
            {"id": "a", "state": "healthy", "detail": "ok"},
            {"id": "b", "state": "failed", "detail": "red"},
        ]
        lines = ddg.emit_tap(reports).splitlines()
        self.assertEqual(lines[0], "TAP version 13")
        self.assertEqual(lines[1], "1..2")
        self.assertTrue(lines[2].startswith("ok 1 - a: ok"))
        self.assertTrue(lines[3].startswith("not ok 2 - b: red"))


if __name__ == "__main__":
    unittest.main()
