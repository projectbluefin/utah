"""Rollback preflight never writes and binds signatures and evidence to digests."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rollback", ROOT / "scripts/rollback-stable.py")
rollback = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rollback)
ratchet = rollback.ratchet
DIGEST = "sha256:" + "a" * 64
OLD = "sha256:" + "b" * 64
SHA = "c" * 40
TARGET = "testing-20261122-ccccccc"


class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.registry = Mock()
        self.registry.digest.side_effect = lambda ref: OLD if ref.endswith(":stable") else DIGEST
        self.registry.labels.return_value = {ratchet.VERSION_LABEL: TARGET}
        self.github = Mock()
        self.github.full_sha.return_value = SHA
        self.github.statuses.return_value = [
            {"context": f"{context}/{image}", "state": "success", "description": DIGEST,
             "creator": ratchet.ACTIONS_BOT}
            for context in (ratchet.EVIDENCE_CONTEXT, ratchet.TESTSUITE_CONTEXT)
            for image in ("first", "second")
        ]
        self.runner = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))

    def prepare(self, target=TARGET):
        return rollback.prepare(target, [{"image": "first"}, {"image": "second"}],
                                self.registry, self.github, self.runner)

    def test_preview_every_flavor_and_verify_only_digest(self):
        for target in (TARGET, DIGEST):
            with self.subTest(target=target):
                plan = self.prepare(target)
                self.assertEqual([p["image"] for p in plan], ["first", "second"])
                self.assertTrue(all(p["from"] == OLD and p["to"] == DIGEST for p in plan))
                for call in self.runner.call_args_list:
                    self.assertEqual(call.args[0][:2], ["cosign", "verify"])
                    self.assertTrue(call.args[0][-1].endswith("@" + DIGEST))
                for call in self.registry.labels.call_args_list:
                    self.assertTrue(call.args[0].endswith("@" + DIGEST))

    def test_main_reads_real_flavors_config(self):
        expected = json.loads(subprocess.run(
            ["python3", str(ROOT / "scripts/flavors.py"), "images"],
            capture_output=True, text=True, check=True).stdout)
        self.assertEqual(rollback.active_images(), expected)
        self.assertTrue(all(isinstance(f, dict) and f["image"].startswith("utah") for f in expected))
        self.assertIn({"image": "utah"}, expected)

    def test_signature_failure_refuses(self):
        self.runner.return_value.returncode = 1
        with self.assertRaisesRegex(ratchet.PromotionError, "signature"):
            self.prepare()
        self.github.statuses.assert_not_called()

    def test_signature_failure_reports_both_tries(self):
        def verify(args, **_):
            legacy = "--new-bundle-format=false" in args
            error = "no matching identity" if legacy else "no matching signatures exist"
            return subprocess.CompletedProcess(args, 1, "", error)

        self.runner.side_effect = verify
        with self.assertRaises(ratchet.PromotionError) as caught:
            self.prepare()
        message = str(caught.exception)
        self.assertIn("signature verification failed", message)
        self.assertIn("@" + DIGEST, message)
        self.assertIn("legacy signature: no matching identity", message)
        self.assertIn("default format: no matching signatures exist", message)
        self.github.statuses.assert_not_called()

    def test_a_signature_in_either_format_is_accepted(self):
        def verify(args, **_):
            legacy = "--new-bundle-format=false" in args
            return subprocess.CompletedProcess(args, int(legacy == new_format), "", "no signatures found")

        for new_format in (False, True):
            with self.subTest(new_format=new_format):
                self.runner.reset_mock()
                self.runner.side_effect = verify
                self.assertEqual(len(self.prepare()), 2)
                self.assertEqual(self.runner.call_count, 4 if new_format else 2)
                for call in self.runner.call_args_list:
                    self.assertIn(rollback.IDENTITY, call.args[0])
                    self.assertIn(rollback.ISSUER, call.args[0])
                    self.assertTrue(call.args[0][-1].endswith("@" + DIGEST))

    def test_evidence_fails_closed(self):
        for field, value in (("state", "failure"), ("description", OLD), ("creator", "someone")):
            with self.subTest(field=field):
                statuses = self.github.statuses.return_value
                saved = statuses[0][field]
                statuses[0][field] = value
                with self.assertRaisesRegex(ratchet.PromotionError, "no green E2E"):
                    self.prepare()
                statuses[0][field] = saved
        self.github.statuses.return_value = self.github.statuses.return_value[:2]
        with self.assertRaises(ratchet.PromotionError):
            self.prepare()

    def test_missing_target_and_bad_input(self):
        for target in ("stable", "testing; echo unsafe", "sha256:bad", ""):
            with self.assertRaises(ratchet.PromotionError):
                self.prepare(target)
        self.registry.digest.return_value = None
        self.registry.digest.side_effect = None
        with self.assertRaisesRegex(ratchet.PromotionError, "does not exist"):
            self.prepare()

    def test_live_copy_uses_pinned_digests_and_checks_destinations(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/rollback-stable.yml").read_text())
        steps = workflow["jobs"]["rollback"]["steps"]
        check = next(step["run"] for step in steps if step.get("name") == "Check stable has not changed")
        body = next(step["run"] for step in steps if step.get("name") == "Copy verified digests and check stable")
        plan = self.prepare()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skopeo = root / "skopeo"
            skopeo.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
root = pathlib.Path(os.environ['FAKE_REGISTRY'])
state = json.loads((root / 'state').read_text())
with (root / 'calls').open('a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
if sys.argv[1] == 'inspect':
    print(state[sys.argv[-1]])
else:
    assert sys.argv[1:4] == ['copy', '--preserve-digests', '--all']
    state[sys.argv[-1]] = sys.argv[-2].split('@')[1]
    (root / 'state').write_text(json.dumps(state))
''')
            skopeo.chmod(0o755)
            state = {f"docker://ghcr.io/projectbluefin/{p['image']}:stable": OLD for p in plan}
            env = {**os.environ, "PATH": f"{root}:{os.environ['PATH']}",
                   "FAKE_REGISTRY": directory, "PLAN": json.dumps(plan)}
            (root / "state").write_text(json.dumps(state))
            result = subprocess.run(["bash", "-c", check + "\n" + body], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = [json.loads(line) for line in (root / "calls").read_text().splitlines()]
            self.assertEqual([call[0] for call in calls], ["inspect"] * 2 + ["copy"] * 2 + ["inspect"] * 2)
            self.assertTrue(all(value == DIGEST for value in json.loads((root / 'state').read_text()).values()))
            # A stable tag changed after preflight: no copy is allowed.
            (root / "calls").write_text("")
            result = subprocess.run(["bash", "-c", check + "\n" + body], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('"copy"', (root / "calls").read_text())

    def test_audit_failure_prevents_copy_and_success_records_intent(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/rollback-stable.yml").read_text())
        steps = workflow["jobs"]["rollback"]["steps"]
        names = ["Check stable has not changed", "Record rollback intent and hold",
                 "Copy verified digests and check stable"]
        selected = [next(step for step in steps if step.get("name") == name) for name in names]
        self.assertEqual([steps.index(step) for step in selected], sorted(steps.index(step) for step in selected))
        plan = self.prepare()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "skopeo").write_text(
                '#!/bin/bash\nif [ "$1" = inspect ]; then echo "$OLD"; else echo copy >> "$CALLS"; exit 1; fi\n')
            (root / "gh").write_text(
                '#!/bin/bash\ncp rollback-notes.md "$NOTES"\nexit "$GH_EXIT"\n')
            for name in ("skopeo", "gh"):
                (root / name).chmod(0o755)
            env = {**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "PLAN": json.dumps(plan),
                   "OLD": OLD, "CALLS": str(root / "calls"), "NOTES": str(root / "notes"),
                   "GITHUB_STEP_SUMMARY": str(root / "summary"), "GITHUB_ACTOR": "operator",
                   "GITHUB_REPOSITORY": "projectbluefin/utah", "GITHUB_RUN_ID": "123",
                   "GITHUB_RUN_ATTEMPT": "1", "AUDIT_SHA": SHA, "TARGET": TARGET, "REASON": "bad update"}
            body = "\n".join(step["run"] for step in selected)
            result = subprocess.run(["bash", "-e", "-c", body], cwd=root,
                                    env={**env, "GH_EXIT": "1"}, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / "calls").exists())
            notes = (root / "notes").read_text()
            self.assertIn("Copies may be incomplete", notes)
            self.assertIn(f"| first | `{OLD}` | `{DIGEST}` | `{SHA}` |", notes)
            result = subprocess.run(["bash", "-e", "-c", body], cwd=root,
                                    env={**env, "GH_EXIT": "0"}, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((root / "calls").read_text(), "copy\n")
            spec = importlib.util.spec_from_file_location("trigger", ROOT / "scripts/release-trigger.py")
            trigger = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(trigger)
            release = {"tag_name": "rollback-123-1", "draft": False, "prerelease": True,
                       "published_at": "2026-12-01T00:00:00Z", "html_url": "https://example.com/audit",
                       "body": (root / "notes").read_text()}
            runner = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(release), ""))
            match = trigger.latest_rollback("projectbluefin/utah", runner=runner)
            self.assertEqual(match[1:], ("https://example.com/audit",))

    def test_pause_issue_is_reused_and_closed(self):
        spec = importlib.util.spec_from_file_location("pause", ROOT / "scripts/release-pause-issue.py")
        pause = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pause)
        runner = Mock()
        runner.return_value.stdout = ""
        args = ("projectbluefin/utah", "123", "1", "bad update")
        pause.update_issue("open", *args, runner=runner)
        create = runner.call_args.args[0]
        self.assertIn("POST", create)
        self.assertIn("bad update", create[-1])
        self.assertIn("rollback-123-1", create[-1])
        self.assertIn("execute-release.yml", create[-1])
        runner.return_value.stdout = "42\n"
        pause.update_issue("open", *args, runner=runner)
        self.assertIn("PATCH", runner.call_args.args[0])
        self.assertIn("repos/projectbluefin/utah/issues/42", runner.call_args.args[0])
        pause.update_issue("close", *args, runner=runner)
        self.assertIn("state=closed", runner.call_args.args[0])

    def test_workflow_safety_contract(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/rollback-stable.yml").read_text())
        release = yaml.safe_load((ROOT / ".github/workflows/execute-release.yml").read_text())
        trigger = workflow.get("on", workflow.get(True))
        self.assertEqual(list(trigger), ["workflow_dispatch"])
        self.assertIs(trigger["workflow_dispatch"]["inputs"]["dry_run"]["default"], True)
        self.assertNotIn("concurrency", workflow)
        self.assertNotIn("concurrency", workflow["jobs"]["verify"])
        self.assertEqual(workflow["jobs"]["rollback"]["concurrency"], release["concurrency"])
        self.assertFalse(any(value == "write" for value in workflow["jobs"]["verify"]["permissions"].values()))
        apply = workflow["jobs"]["rollback"]
        self.assertIn("!inputs.dry_run", apply["if"])
        self.assertIn("refs/heads/main", apply["if"])
        body = "\n".join(step.get("run", "") for step in apply["steps"])
        self.assertLess(body.index("gh release create"), body.index("skopeo copy"))
        self.assertLess(body.index('"$now" = "$digest"'), body.index("release-pause-issue.py open"))
        self.assertIn("always() && steps.audit.outcome == 'success'", apply["steps"][-1]["if"])
        close = release["jobs"]["close-pause"]
        self.assertEqual(close["needs"], "execute")
        self.assertIn("workflow_dispatch", close["if"])
        self.assertIn("jobs?per_page=100", close["steps"][-1]["run"])
        self.assertIn("Promote digests to target tags", close["steps"][-1]["run"])
        self.assertIn("--preserve-digests --all", body)
        self.assertIn('${image}@${digest}', body)
        self.assertIn('--prerelease --latest=false', body)
        self.assertLess(body.index('"$now" = "$before"'), body.index('skopeo copy'))
        self.assertLess(body.index('skopeo copy'), body.index('"$now" = "$digest"'))


if __name__ == "__main__":
    unittest.main()
