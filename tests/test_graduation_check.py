"""Tests for scripts/graduation-check.py.

The graduation check measures advisory gates against a bar and reports the ones
that have passed long enough to become blocking. The only pure, network-free
logic is grade_runs: it counts the passes since the last failure and the failure
share over the lookback window. These tests cover a gate that is ready, one that
is too new, one that failed recently, one with a noisy failure rate, and the
per-criterion graduation overrides.
"""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

_spec = importlib.util.spec_from_file_location(
    "graduation_check", ROOT / "scripts" / "graduation-check.py")
graduation_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(graduation_check)
gc = graduation_check


def run(conclusion, status="completed"):
    return {"status": status, "conclusion": conclusion}


BAR = {
    "required_consecutive_passes": 3,
    "maximum_failure_rate": 0.10,
    "lookback_runs": 20,
}


class GradeRunsTests(unittest.TestCase):
    def test_ready_when_passing_streak_and_low_failures(self):
        # Ten newest runs pass, one older run failed: the streak is 10 and the
        # single failure is only ~9% of the window, under the 10% bar.
        runs = [run("success")] * 10 + [run("failure")]
        result = gc.grade_runs(runs, BAR)
        self.assertTrue(result["ready"])
        self.assertEqual(result["consecutive_passes"], 10)
        self.assertEqual(result["failure_rate"], round(1 / 11, 3))

    def test_not_ready_too_few_consecutive_passes(self):
        runs = [run("success"), run("success"), run("failure")]
        result = gc.grade_runs(runs, BAR)
        self.assertFalse(result["ready"])
        self.assertEqual(result["consecutive_passes"], 2)

    def test_recent_failure_breaks_streak(self):
        # Newest-first: the failure is the most recent run, so the streak is 0
        # and the failure share over the window is 1/4 = 0.25 > 0.10.
        runs = [run("failure"), run("success"), run("success"), run("success")]
        result = gc.grade_runs(runs, BAR)
        self.assertEqual(result["consecutive_passes"], 0)
        self.assertFalse(result["ready"])
        self.assertEqual(result["failure_rate"], 0.25)

    def test_noise_runs_are_neither_pass_nor_failure(self):
        # A skipped/neutral run does not count as a pass, so it breaks the
        # consecutive streak, but it is not a failure either.
        runs = [run("skipped", status="skipped"),
                run("success"), run("success"), run("success")]
        result = gc.grade_runs(runs, BAR)
        self.assertEqual(result["consecutive_passes"], 3)
        self.assertEqual(result["failure_rate"], 0.0)

    def test_failure_rate_boundary_is_inclusive(self):
        # 1 failure in 10 runs = exactly 0.10, which is allowed.
        runs = [run("success")] * 9 + [run("failure")]
        result = gc.grade_runs(runs, BAR)
        self.assertEqual(result["failure_rate"], 0.1)
        self.assertTrue(result["ready"])

    def test_lookback_limits_window(self):
        # 25 runs, 1 failure, but lookback is 20: the failure is outside the
        # window, so the window is all passes.
        runs = [run("success")] * 20 + [run("failure")] * 5
        result = gc.grade_runs(runs, BAR)
        self.assertEqual(result["runs_seen"], 20)
        self.assertEqual(result["failure_rate"], 0.0)

    def test_empty_runs(self):
        result = gc.grade_runs([], BAR)
        self.assertFalse(result["ready"])
        self.assertEqual(result["consecutive_passes"], 0)

    def test_runs_without_gate_evidence_do_not_break_streak(self):
        runs = [run(None), run("success"), run("success")]
        result = gc.grade_runs(runs, {**BAR, "required_consecutive_passes": 2})
        self.assertEqual(result["consecutive_passes"], 2)
        self.assertEqual(result["runs_seen"], 2)
        self.assertTrue(result["ready"])

    def test_cancelled_runs_are_noise(self):
        runs = [run("cancelled")] + [run("success")] * 9
        result = gc.grade_runs(runs, BAR)
        self.assertEqual(result["failure_rate"], 0.0)
        self.assertEqual(result["runs_seen"], 9)

    def test_completed_noise_run_does_not_break_streak(self):
        runs = [run("skipped"), run("success"), run("success"),
                run("success")]
        result = gc.grade_runs(runs, BAR)
        self.assertEqual(result["consecutive_passes"], 3)
        self.assertEqual(result["failure_rate"], 0.0)

    def test_timed_out_counts_as_failure(self):
        result = gc.grade_runs([run("timed_out"), run("success")], BAR)
        self.assertEqual(result["failure_rate"], 0.5)


class GraduationBarTests(unittest.TestCase):
    def test_overrides_applied(self):
        crit = {"graduation": {"required_consecutive_passes": 2}}
        bar = gc.graduation_bar(BAR, crit)
        self.assertEqual(bar["required_consecutive_passes"], 2)
        # Unoverridden fields fall back to the global bar.
        self.assertEqual(bar["maximum_failure_rate"], 0.10)


class GateJobConclusionTests(unittest.TestCase):
    def test_all_matrix_legs_pass_returns_success(self):
        # A matrix gate with two passing legs counts as a pass, so the
        # graduation check can mark it READY (this is what the function used to
        # never return before the fix).
        jobs = [
            {"name": "e2e (${{ matrix.image }})", "conclusion": "success"},
            {"name": "e2e (${{ matrix.image }})", "conclusion": "success"},
        ]
        run = {"jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs"}
        with patch.object(gc, "_http_get_json",
                          side_effect=lambda url, token: {"jobs": jobs}):
            self.assertEqual(gc._run_gate_conclusion("t", run, "e2e"), "success")

    def test_a_failed_leg_reports_the_failure(self):
        jobs = [
            {"name": "e2e (fedora)", "conclusion": "success"},
            {"name": "e2e (rhel)", "conclusion": "failure"},
        ]
        run = {"jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs"}
        with patch.object(gc, "_http_get_json",
                          side_effect=lambda url, token: {"jobs": jobs}):
            self.assertEqual(gc._run_gate_conclusion("t", run, "e2e"), "failure")

    def test_unrelated_prefix_job_is_not_matched(self):
        # e2e-cleanup must not be confused with the e2e gate.
        jobs = [{"name": "e2e-cleanup", "conclusion": "success"}]
        run = {"jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs"}
        with patch.object(gc, "_http_get_json",
                          side_effect=lambda url, token: {"jobs": jobs}):
            self.assertIsNone(gc._run_gate_conclusion("t", run, "e2e"))

    def test_failure_beats_skipped_sibling_leg(self):
        jobs = [
            {"name": "e2e (fedora)", "conclusion": "skipped"},
            {"name": "e2e (rhel)", "conclusion": "failure"},
        ]
        run = {"jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs"}
        with patch.object(gc, "_http_get_json",
                          side_effect=lambda url, token: {"jobs": jobs}):
            self.assertEqual(gc._run_gate_conclusion("t", run, "e2e"), "failure")

    def test_run_jobs_pagination_fetches_all_pages(self):
        pages = [
            {
                "total_count": 2,
                "jobs": [{"name": "e2e (utah)", "conclusion": "success"}],
            },
            {
                "total_count": 2,
                "jobs": [{"name": "e2e (utah-gaming)", "conclusion": "failure"}],
            },
        ]
        run = {"jobs_url": "https://api.github.com/repos/o/r/actions/runs/1/jobs"}
        with patch.object(gc, "_http_get_json", side_effect=pages) as mock_get:
            self.assertEqual(gc._run_gate_conclusion("t", run, "e2e"), "failure")
        self.assertEqual(mock_get.call_count, 2)
        self.assertIn("page=2", mock_get.call_args_list[1].args[0])


class FetchWorkflowRunsTests(unittest.TestCase):
    def test_run_started_at_populates_started_at(self):
        workflow = {
            "workflow_runs": [{
                "status": "completed",
                "run_started_at": "2026-11-29T04:08:17Z",
                "id": 42,
                "jobs_url": "https://api.github.com/jobs",
            }]
        }

        with patch.object(gc, "_http_get_json",
                          side_effect=[workflow, {"jobs": [
                              {"name": "e2e", "conclusion": "success"},
                          ]}]):
            runs = gc.fetch_workflow_runs(
                "t", "o", "r", ".github/workflows/test.yml", 20, "e2e")

        self.assertEqual(runs[0]["started_at"], "2026-11-29T04:08:17Z")


class MainTests(unittest.TestCase):
    def test_main_reports_ready_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".github").mkdir()
            (root / ".github" / "green-criteria.yml").write_text(
                "graduation:\n"
                "  required_consecutive_passes: 2\n"
                "  maximum_failure_rate: 0.1\n"
                "  lookback_runs: 20\n"
                "criteria:\n"
                "  - id: composefs_lifecycle\n"
                "    enforcement: advisory\n"
                "    gates:\n"
                "      - workflow: .github/workflows/test.yml\n"
                "        job: e2e\n")
            runs = [run("success"), run("success")]
            output = io.StringIO()
            with patch("os.chdir", side_effect=lambda path: None), \
                    patch.object(gc, "load_spec",
                                 return_value=gc.load_spec(root)), \
                    patch.object(gc, "fetch_workflow_runs",
                                 return_value=runs), \
                    patch("sys.stdout", output):
                with patch.object(Path, "resolve", return_value=root):
                    self.assertEqual(gc.main(["--repo", "o/r", "--token", "t"]),
                                     0)

        self.assertIn("READY to promote: composefs_lifecycle", output.getvalue())

    def test_main_does_not_graduate_gate_with_unmatched_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "image-installer.yml").write_text(yaml.safe_dump({
                "name": "Image-based installer",
                "on": {
                    "workflow_call": {
                        "inputs": {
                            "backend": {"type": "string", "default": "auto"},
                        },
                    },
                    "schedule": [{"cron": "41 7 * * *"}],
                },
                "jobs": {"e2e": {"runs-on": "ubuntu-26.04"}},
            }))
            (wf_dir / "post-testing-e2e.yml").write_text(yaml.safe_dump({
                "name": "Post-Testing E2E",
                "on": {"workflow_dispatch": {}},
                "jobs": {
                    "gnome-setup": {
                        "uses": "./.github/workflows/image-installer.yml",
                    },
                },
            }))
            (root / ".github" / "green-criteria.yml").write_text(yaml.safe_dump({
                "graduation": {
                    "required_consecutive_passes": 2,
                    "maximum_failure_rate": 0.1,
                    "lookback_runs": 20,
                },
                "criteria": [{
                    "id": "composefs_lifecycle",
                    "enforcement": "advisory",
                    "gates": [{
                        "workflow": ".github/workflows/image-installer.yml",
                        "job": "e2e",
                        "with": {"backend": "composefs"},
                    }],
                }],
            }))
            output = io.StringIO()
            with patch.object(gc, "_http_get_json",
                              side_effect=AssertionError("must not query API")), \
                    patch("sys.stdout", output), \
                    patch.object(Path, "resolve", return_value=root):
                self.assertEqual(
                    gc.main(["--repo", "o/r", "--token", "t"]), 0)

        self.assertIn("not ready: composefs_lifecycle", output.getvalue())
        self.assertIn("consecutive_passes: 0", output.getvalue())


class GateWithCallerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.wf_dir = self.root / ".github" / "workflows"
        self.wf_dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_workflow(self, name: str, data: dict):
        (self.wf_dir / name).write_text(yaml.safe_dump(data))

    def _write_installer(self, backend_default="auto", extra_inputs=None,
                         with_workflow_call=True):
        inputs = {"backend": {"type": "string", "default": backend_default}}
        if extra_inputs:
            inputs.update(extra_inputs)
        on = {"schedule": [{"cron": "41 7 * * *"}], "workflow_dispatch": {}}
        if with_workflow_call:
            on["workflow_call"] = {"inputs": inputs}
        self._write_workflow("image-installer.yml", {
            "name": "Image-based installer",
            "on": on,
            "jobs": {
                "resolve": {"runs-on": "ubuntu-26.04"},
                "e2e": {
                    "name": "e2e (${{ matrix.image }}${{ matrix.encryption == 'off' && ', unencrypted' || '' }})",
                    "runs-on": "ubuntu-26.04",
                },
            },
        })

    def test_queries_matching_caller_workflow_and_grades_called_legs(self):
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

        def fake_get(url, token):
            urls_seen.append(url)
            if "/workflows/post-testing-e2e.yml/runs" in url:
                return {
                    "workflow_runs": [
                        {
                            "id": 202,
                            "status": "completed",
                            "run_started_at": "2026-12-21T08:00:00Z",
                            "jobs_url": "https://api.github.com/runs/202/jobs",
                        },
                        {
                            "id": 201,
                            "status": "completed",
                            "run_started_at": "2026-12-21T06:00:00Z",
                            "jobs_url": "https://api.github.com/runs/201/jobs",
                        },
                    ],
                }
            if "/runs/202/jobs" in url:
                return {"jobs": [
                    {"name": "gnome-setup (utah) / resolve", "conclusion": "failure"},
                    {"name": "gnome-setup (utah) / e2e (utah)", "conclusion": "success"},
                    {"name": "gnome-setup (utah-gaming) / e2e (utah-gaming)", "conclusion": "success"},
                    {"name": "gnome-setup-ostree (utah) / e2e (utah)", "conclusion": "failure"},
                ]}
            if "/runs/201/jobs" in url:
                return {"jobs": [
                    {"name": "gnome-setup (utah) / e2e (utah)", "conclusion": "failure"},
                    {"name": "gnome-setup-ostree (utah) / e2e (utah)", "conclusion": "success"},
                ]}
            raise AssertionError(f"unexpected URL: {url}")

        with patch.object(gc, "_http_get_json", side_effect=fake_get):
            runs = gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root)

        self.assertFalse(any("image-installer.yml" in u for u in urls_seen))
        self.assertEqual([r["conclusion"] for r in runs], ["success", "failure"])
        self.assertEqual([r["run_id"] for r in runs], [202, 201])

    def test_ignores_caller_falling_back_to_auto_default(self):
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
        with patch.object(gc, "_http_get_json",
                          side_effect=AssertionError("must not query API")):
            runs = gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root)
        self.assertEqual(runs, [])

    def test_ignores_caller_with_wrong_input_value(self):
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
        gate = {
            "workflow": ".github/workflows/image-installer.yml",
            "job": "e2e",
            "with": {"backend": "composefs"},
        }
        with patch.object(gc, "_http_get_json",
                          side_effect=AssertionError("must not query API")):
            runs = gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root)
        self.assertEqual(runs, [])

    def test_accepts_caller_inheriting_matching_default(self):
        self._write_installer(backend_default="composefs")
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
        responses = [
            {
                "workflow_runs": [{
                    "id": 10,
                    "status": "completed",
                    "run_started_at": "2026-12-21T08:00:00Z",
                    "jobs_url": "https://api.github.com/runs/10/jobs",
                }],
            },
            {"jobs": [{"name": "gnome-setup / e2e (utah)", "conclusion": "success"}]},
        ]
        with patch.object(gc, "_http_get_json", side_effect=responses):
            runs = gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root)
        self.assertEqual([r["conclusion"] for r in runs], ["success"])

    def test_multiple_caller_workflows_merged_newest_first(self):
        self._write_installer()
        for wf_name in ("alpha-caller.yml", "beta-caller.yml"):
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

        def fake_get(url, token):
            if "alpha-caller.yml/runs" in url:
                return {"workflow_runs": [
                    {"id": 1, "status": "completed",
                     "run_started_at": "2026-12-21T10:00:00Z",
                     "jobs_url": "https://api.github.com/runs/1/jobs"},
                    {"id": 2, "status": "completed",
                     "run_started_at": "2026-12-21T06:00:00Z",
                     "jobs_url": "https://api.github.com/runs/2/jobs"},
                ]}
            if "beta-caller.yml/runs" in url:
                return {"workflow_runs": [
                    {"id": 3, "status": "completed",
                     "run_started_at": "2026-12-21T08:00:00Z",
                     "jobs_url": "https://api.github.com/runs/3/jobs"},
                ]}
            if "/runs/2/jobs" in url:
                return {"jobs": [{"name": "install / e2e (utah)", "conclusion": "failure"}]}
            return {"jobs": [{"name": "install / e2e (utah)", "conclusion": "success"}]}

        with patch.object(gc, "_http_get_json", side_effect=fake_get):
            runs = gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root)

        self.assertEqual([r["run_id"] for r in runs], [1, 3, 2])
        self.assertEqual([r["conclusion"] for r in runs],
                         ["success", "success", "failure"])

    def test_rejects_unknown_input_missing_workflow_call_and_non_mapping(self):
        self._write_installer()
        self._write_workflow("post-testing-e2e.yml", {
            "name": "Post-Testing E2E",
            "on": {"workflow_dispatch": {}},
            "jobs": {
                "gnome-setup": {
                    "uses": "./.github/workflows/image-installer.yml",
                    "with": {"backend": "composefs"},
                },
            },
        })
        for bad_with in ({"nonexistent": "composefs"}, ["backend=composefs"]):
            gate = {
                "workflow": ".github/workflows/image-installer.yml",
                "job": "e2e",
                "with": bad_with,
            }
            with patch.object(gc, "_http_get_json",
                              side_effect=AssertionError("must not query API")):
                self.assertEqual(
                    gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root), [])

        self._write_installer(with_workflow_call=False)
        gate = {
            "workflow": ".github/workflows/image-installer.yml",
            "job": "e2e",
            "with": {"backend": "composefs"},
        }
        with patch.object(gc, "_http_get_json",
                          side_effect=AssertionError("must not query API")):
            self.assertEqual(
                gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root), [])

    def test_does_not_conflate_bool_and_int(self):
        self._write_installer(extra_inputs={"flag": {"type": "boolean", "default": False}})
        self._write_workflow("post-testing-e2e.yml", {
            "name": "Post-Testing E2E",
            "on": {"workflow_dispatch": {}},
            "jobs": {
                "install": {
                    "uses": "./.github/workflows/image-installer.yml",
                    "with": {"flag": 1},
                },
            },
        })
        gate = {
            "workflow": ".github/workflows/image-installer.yml",
            "job": "e2e",
            "with": {"flag": True},
        }
        with patch.object(gc, "_http_get_json",
                          side_effect=AssertionError("must not query API")):
            self.assertEqual(
                gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root), [])

    def test_matches_custom_caller_display_name(self):
        self._write_installer()
        self._write_workflow("post-testing-e2e.yml", {
            "name": "Post-Testing E2E",
            "on": {"workflow_dispatch": {}},
            "jobs": {
                "install": {
                    "name": "Composefs E2E (${{ matrix.image }})",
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
        responses = [
            {"workflow_runs": [{
                "id": 7,
                "status": "completed",
                "run_started_at": "2026-12-21T08:00:00Z",
                "jobs_url": "https://api.github.com/runs/7/jobs",
            }]},
            {"jobs": [
                {"name": "Composefs E2E (utah) / e2e (utah)", "conclusion": "success"},
                {"name": "Other E2E (utah) / e2e (utah)", "conclusion": "failure"},
            ]},
        ]
        with patch.object(gc, "_http_get_json", side_effect=responses):
            runs = gc.fetch_gate_runs("t", "o", "r", gate, 20, self.root)
        self.assertEqual([r["conclusion"] for r in runs], ["success"])


if __name__ == "__main__":
    unittest.main()
