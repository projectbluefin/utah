"""e2e-infra-rerun.py may re-run a failed E2E run only when every failure is infra.

A false "infra" re-runs a product defect and hides it for another hour; a
false "product" just leaves a run red. So the tests pin both directions with
real job logs (tests/fixtures/e2e-infra, trimmed from the runs they name), and
drive the log download against a local HTTP server.
"""
import http.server
import importlib.util
import threading
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/e2e-infra"
spec = importlib.util.spec_from_file_location("e2e_infra_rerun", ROOT / "scripts/e2e-infra-rerun.py")
rerun = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rerun)


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def failing(*lines: str) -> str:
    """A job log whose one step fails after printing `lines`."""
    return "\n".join([
        "2026-11-19T14:00:00Z ##[group]Run set -euo pipefail",
        *(f"2026-11-19T14:00:01Z {line}" for line in lines),
        "2026-11-19T14:00:02Z ##[error]Process completed with exit code 1.",
    ])


class ClassifyTests(unittest.TestCase):
    def test_the_ghcr_blob_500s_that_cost_run_44538634534_are_infra(self):
        name, evidence = rerun.classify(fixture("ghcr-blob-500.log"))
        self.assertEqual(name, "registry-5xx")
        self.assertIn("fetching blob: received unexpected HTTP status: 500", evidence)

    def test_the_gnome_gitlab_503s_that_cost_run_45673646964_are_infra(self):
        name, evidence = rerun.classify(fixture("gnome-gitlab-503.log"))
        self.assertEqual(name, "gnome-gitlab-5xx")
        self.assertIn("gnome-ponytail-daemon.git", evidence)

    def test_the_gnome_gitlab_tls_error_that_cost_run_51494775301_is_infra(self):
        name, evidence = rerun.classify(fixture("gnome-gitlab-tls.log"))
        self.assertEqual(name, "gnome-gitlab-tls")
        self.assertIn("blueprint-compiler.git", evidence)

    def test_the_stale_fedora_mirrors_that_cost_run_51759566500_are_infra(self):
        name, evidence = rerun.classify(fixture("fedora-stale-mirrors.log"))
        self.assertEqual(name, "rpm-mirrors")
        self.assertIn("Usable URL not found", evidence)
        self.assertIn("updates-released-f44", evidence)

    def test_the_ghcr_timeout_that_cost_run_51977497371_is_infra(self):
        name, evidence = rerun.classify(fixture("ghcr-timeout.log"))
        self.assertEqual(name, "registry-timeout")
        self.assertIn("pinging container registry ghcr.io", evidence)

    def test_the_stalled_ubuntu_mirror_that_cost_run_52860943139_is_infra(self):
        name, evidence = rerun.classify(fixture("prepare-host-timeout.log"))
        self.assertEqual(name, "prepare-host-timeout")
        self.assertIn("has timed out after 40 minutes", evidence)

    def test_another_step_timing_out_is_not_infra(self):
        self.assertIsNone(rerun.classify(failing(
            "##[error]The action 'Run the testsuite' has timed out after 40 minutes."))[0])

    def test_product_failures_are_not_infra(self):
        # Real failing steps from E2E runs 44351106183 (testsuite SELinux
        # denial) and 44467894369 (lifecycle EFI mount check).
        for name in ("selinux-denial.log", "lifecycle-efi.log"):
            with self.subTest(name):
                self.assertEqual(rerun.classify(fixture(name)), (None, ""))

    def test_a_job_with_no_log_is_infra(self):
        self.assertEqual(rerun.classify(None)[0], rerun.NO_LOGS)

    def test_each_signature_matches_its_recorded_wording(self):
        samples = {
            "runner-shutdown": "##[error]The runner has received a shutdown signal. This can happen when "
                               "the runner service is stopped, or a manually started runner is canceled.",
            "registry-5xx": 'Error: logging into "ghcr.io": invalid status code from registry '
                            "503 (Service Unavailable)",
            "registry-timeout": 'error: Switching: pinging container registry ghcr.io: '
                                'Get "https://ghcr.io/v2/": dial tcp 192.0.2.1:443: i/o timeout',
            "sigstore-5xx": "Error: signing: POST https://rekor.sigstore.dev/api/v1/log/entries: "
                            "502 Bad Gateway",
            "rpm-mirrors": "Error: Failed to download metadata for repo 'hummingbird': "
                           "Cannot download repomd.xml: All mirrors were tried",
            "codeberg-dns": "fatal: unable to access 'https://codeberg.org/mkhl/"
                            "gnome-shell-extension-fuzzy-application-search.git/': "
                            "Could not resolve host: codeberg.org",
            "gnome-gitlab-5xx": "fatal: unable to access 'https://gitlab.gnome.org/ofourdan/"
                                "gnome-ponytail-daemon.git/': The requested URL returned error: 503",
            "gnome-gitlab-tls": "fatal: unable to access 'https://gitlab.gnome.org/GNOME/"
                                "blueprint-compiler.git/': TLS connect error: "
                                "error:0A000126:SSL routines::unexpected eof while reading",
            "prepare-host-timeout": "##[error]The action 'Prepare host (podman storage and work dir on "
                                    "/mnt, QEMU, KVM)' has timed out after 40 minutes.",
            "libpod-lock": "Error: failed to open 2048 locks in /libpod_lock: file exists",
        }
        self.assertEqual(set(samples), {s.name for s in rerun.SIGNATURES})
        for name, line in samples.items():
            with self.subTest(name):
                self.assertEqual(rerun.classify(failing(line)), (name, f"2026-11-19T14:00:01Z {line}"))

    def test_near_misses_stay_unexplained(self):
        for line in (
            # a missing GNOME GitLab repository is not an outage
            "fatal: unable to access 'https://gitlab.gnome.org/GNOME/gone.git/': "
            "The requested URL returned error: 404",
            # a TLS error on an arbitrary host is not a recorded GNOME GitLab fault
            "fatal: unable to access 'https://example.invalid/repo.git/': "
            "TLS connect error: unexpected eof while reading",
            # only GHCR is a recorded registry timeout
            'Get "https://example.invalid/v2/": dial tcp 192.0.2.1:443: i/o timeout',
            # a guest with broken DNS may be the image's own defect
            'Get "https://ghcr.io/v2/": dial tcp: lookup ghcr.io: no such host',
            "Could not resolve host: github.com",                 # not the codeberg fault
            "Librepo error: Status code: 404 for repomd.xml",     # a missing repo, not a mirror outage
            # only Fedora's own metalink is a recorded stale-mirror fault
            'Failed to download metadata (metalink: "https://example.invalid/metalink?repo=x") '
            'for repository "x": Usable URL not found',
            "ghcr.io/projectbluefin/utah@sha256:5003abc pulled",  # digits in a digest
            "received unexpected HTTP status: 404 Not Found",     # a missing image is not transient
        ):
            with self.subTest(line):
                self.assertIsNone(rerun.classify(failing(line))[0])

    def test_only_the_first_failing_step_is_judged(self):
        # A step that recovered from a 500 must not excuse a later product failure.
        log = "\n".join([
            "##[group]Run podman pull",
            "Error: fetching blob: received unexpected HTTP status: 500 Internal Server Error",
            "Trying again... done",
            "##[group]Run bash iso/scripts/luks-e2e.sh",
            "FAIL: EFI mountpoint is missing",
            "##[error]Process completed with exit code 1.",
            "##[group]Run upload diagnostics",
            "received unexpected HTTP status: 503",
            "##[error]upload failed",
        ])
        self.assertIsNone(rerun.classify(log)[0])

    def test_a_log_without_an_error_line_is_judged_whole(self):
        log = "##[group]Run x\nThe runner has received a shutdown signal\n"
        self.assertEqual(rerun.classify(log)[0], "runner-shutdown")


class DecideTests(unittest.TestCase):
    def logs(self, mapping):
        return lambda job_id: mapping[job_id]

    def test_run_44538634534_would_have_been_re_run(self):
        jobs = [{"id": 1, "name": "smoke-a"}, {"id": 2, "name": "smoke-firefox"}]
        go, verdicts = rerun.decide(jobs, self.logs({1: fixture("ghcr-blob-500.log"), 2: None}))
        self.assertTrue(go)
        self.assertEqual([v.signature for v in verdicts], ["registry-5xx", "no-logs"])

    def test_one_unexplained_failure_leaves_the_run_red(self):
        jobs = [{"id": 1, "name": "smoke-a"}, {"id": 2, "name": "lifecycle"}]
        go, verdicts = rerun.decide(jobs, self.logs({1: fixture("ghcr-blob-500.log"),
                                                     2: fixture("lifecycle-efi.log")}))
        self.assertFalse(go)
        self.assertIsNone(verdicts[1].signature)
        self.assertIn("unexplained", rerun.summary("u", go, verdicts))

    def test_no_failed_jobs_means_no_re_run(self):
        self.assertEqual(rerun.decide([], self.logs({})), (False, []))


class _Handler(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        type(self).seen.append((self.path, self.headers.get("Authorization")))
        if self.path.endswith("/jobs/1/logs"):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/blob/1")
            self.end_headers()
        elif self.path == "/blob/1":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"log body\n")
        elif self.path.endswith("/jobs/2/logs"):
            self.send_error(404)
        elif self.path.endswith("/jobs/3/logs"):
            self.send_error(500)
        elif "/actions/runs/7/jobs" in self.path:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"jobs": [{"id": 1, "name": "a", "conclusion": "failure"},'
                             b' {"id": 2, "name": "b", "conclusion": "success"},'
                             b' {"id": 3, "name": "c", "conclusion": "skipped"},'
                             b' {"id": 4, "name": "d", "conclusion": "cancelled"},'
                             b' {"id": 5, "name": "gnome-setup (utah) / e2e (utah)", "conclusion": "failure"},'
                             b' {"id": 6, "name": "gnome-setup (utah) / resolve", "conclusion": "cancelled"}]}')
        elif "/actions/runs/8/jobs" in self.path:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"jobs": ['
                             b' {"id": 5, "name": "gnome-setup (utah) / e2e (utah)", "conclusion": "failure"}]}')

    def log_message(self, *args):
        pass


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.original_api = rerun.API
        rerun.API = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(setattr, rerun, "API", self.original_api)
        _Handler.seen = []

    def test_the_log_redirect_is_followed_without_the_token(self):
        self.assertEqual(rerun.job_log("o/r", 1, "secret"), "log body\n")
        self.assertEqual(_Handler.seen, [("/repos/o/r/actions/jobs/1/logs", "Bearer secret"),
                                         ("/blob/1", None)])

    def test_a_missing_log_is_none_and_any_other_error_raises(self):
        self.assertIsNone(rerun.job_log("o/r", 2, "t"))
        with self.assertRaises(Exception):
            rerun.job_log("o/r", 3, "t")

    def test_only_unsuccessful_jobs_are_classified(self):
        self.assertEqual([j["id"] for j in rerun.failed_jobs("o/r", "7", "t")], [1, 4, 5, 6])

    def test_a_gnome_setup_infra_failure_alone_allows_a_re_run(self):
        jobs = rerun.failed_jobs("o/r", "8", "t")
        go, verdicts = rerun.decide(jobs, {5: fixture("ghcr-blob-500.log")}.__getitem__)
        self.assertTrue(go)
        self.assertEqual([(v.job_id, v.signature) for v in verdicts], [(5, "registry-5xx")])

    def test_a_gnome_setup_product_failure_vetoes_otherwise_infra_re_run(self):
        jobs = rerun.failed_jobs("o/r", "7", "t")
        logs = {1: fixture("ghcr-blob-500.log"), 4: None, 5: fixture("lifecycle-efi.log"), 6: None}
        go, verdicts = rerun.decide(jobs, logs.__getitem__)
        self.assertFalse(go)
        self.assertEqual([v.job_id for v in verdicts if v.signature is None], [5])
        self.assertEqual(verdicts[0].signature, "registry-5xx")


class WorkflowTests(unittest.TestCase):
    workflow = yaml.safe_load((ROOT / ".github/workflows/rerun-e2e-infra-failures.yml").read_text())

    def test_it_follows_post_testing_e2e_and_only_its_first_attempt(self):
        self.assertEqual(self.workflow[True]["workflow_run"]["workflows"], ["Post-Testing E2E"])
        e2e = yaml.safe_load((ROOT / ".github/workflows/post-testing-e2e.yml").read_text())
        self.assertEqual(e2e["name"], "Post-Testing E2E")
        condition = self.workflow["jobs"]["classify"]["if"]
        self.assertIn("github.event.workflow_run.run_attempt == 1", condition)
        self.assertIn("github.event.workflow_run.conclusion == 'failure'", condition)

    def test_the_re_run_waits_on_an_environment_and_never_sleeps(self):
        job = self.workflow["jobs"]["rerun"]
        self.assertEqual(job["environment"], "e2e-infra-retry-wait")
        self.assertIn("needs.classify.outputs.infra == 'true'", job["if"])
        self.assertIn("github.event_name != 'workflow_dispatch'", job["if"])
        script = job["steps"][0]["run"]
        self.assertNotIn("sleep", script)
        self.assertIn('gh run rerun "$RUN_ID" --failed', script)
        self.assertIn('"completed 1"', script)

    def test_a_schedule_finds_runs_that_build_yml_started(self):
        # GITHUB_TOKEN-started runs send no workflow_run event, so poll.
        self.assertEqual(self.workflow[True]["schedule"], [{"cron": "11,26,41,56 * * * *"}])
        steps = self.workflow["jobs"]["classify"]["steps"]
        pick = next(step for step in steps if step.get("id") == "pick")["run"]
        for needle in ("post-testing-e2e.yml/runs?per_page=1", '.status == "completed"',
                       '.conclusion == "failure"', ".run_attempt == 1", ".head_repository.full_name"):
            self.assertIn(needle, pick)
        classify = next(step for step in steps if step.get("id") == "classify")
        self.assertEqual(classify["if"],
                         "steps.pick.outputs.run_id != '' && steps.previous.outputs.cache-hit != 'true'")
        rerun_job = self.workflow["jobs"]["rerun"]
        self.assertEqual(rerun_job["steps"][0]["env"]["RUN_ID"], "${{ needs.classify.outputs.run_id }}")

    def test_only_automatic_negative_decisions_skip_repeat_downloads(self):
        steps = self.workflow["jobs"]["classify"]["steps"]
        previous = next(step for step in steps if step.get("id") == "previous")
        self.assertIn("actions/cache/restore@", previous["uses"])
        self.assertEqual(previous["if"],
                         "steps.pick.outputs.run_id != '' && github.event_name != 'workflow_dispatch'")
        self.assertTrue(previous["with"]["lookup-only"])
        self.assertEqual(previous["with"]["key"],
                         "e2e-no-retry-${{ steps.pick.outputs.run_id }}-${{ hashFiles('scripts/e2e-infra-rerun.py') }}")
        save = next(step for step in steps if "actions/cache/save@" in step.get("uses", ""))
        self.assertEqual(save["if"],
                         "steps.classify.outputs.infra == 'false' && github.event_name != 'workflow_dispatch'")
        self.assertEqual(save["with"]["key"], "${{ steps.previous.outputs.cache-primary-key }}")
        self.assertEqual(save["with"]["path"], previous["with"]["path"])

    def test_only_the_re_run_job_can_write(self):
        self.assertEqual(self.workflow["permissions"], {})
        self.assertEqual(self.workflow["jobs"]["classify"]["permissions"],
                         {"contents": "read", "actions": "read"})
        self.assertEqual(self.workflow["jobs"]["rerun"]["permissions"], {"actions": "write"})


if __name__ == "__main__":
    unittest.main()
