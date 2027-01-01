"""Tests for Renovate tracking of the pinned JUST_VERSION across workflows."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

EXPECTED_JUST_WORKFLOWS = (
    ".github/workflows/build.yml",
    ".github/workflows/candidate-common.yml",
    ".github/workflows/image-baselines.yml",
    ".github/workflows/merge-queue.yml",
)


def _js_to_python_regex(pattern: str) -> str:
    return re.sub(r"\(\?<(\w+)>", r"(?P<\1>", pattern)


def _rule_matches(
    rule: dict,
    *,
    manager: str,
    dep_name: str,
    file_name: str,
    datasource: str,
) -> bool:
    if "matchManagers" in rule and manager not in rule["matchManagers"]:
        return False
    if "matchDepNames" in rule and dep_name not in rule["matchDepNames"]:
        return False
    if "matchPackageNames" in rule and dep_name not in rule["matchPackageNames"]:
        return False
    if "matchDatasources" in rule and datasource not in rule["matchDatasources"]:
        return False
    if "matchFileNames" in rule and file_name not in rule["matchFileNames"]:
        return False
    return True


def _resolve_package_rules(
    rules: list[dict],
    *,
    manager: str,
    dep_name: str,
    file_name: str,
    datasource: str,
) -> dict:
    resolved: dict = {"additionalBranchPrefix": "", "automerge": None}
    for rule in rules:
        if not _rule_matches(
            rule,
            manager=manager,
            dep_name=dep_name,
            file_name=file_name,
            datasource=datasource,
        ):
            continue
        if "additionalBranchPrefix" in rule:
            resolved["additionalBranchPrefix"] = rule["additionalBranchPrefix"]
        if "automerge" in rule:
            resolved["automerge"] = rule["automerge"]
    return resolved


class RenovateJustVersionTests(unittest.TestCase):
    def setUp(self):
        self.renovate = json.loads((ROOT / "renovate.json").read_text())

    def _workflow_env_manager(self) -> dict:
        managers = [
            m
            for m in self.renovate.get("customManagers", [])
            if m.get("customType") == "regex"
            and any("(?<datasource>" in s and "(?<depName>" in s for s in m.get("matchStrings", []))
        ]
        self.assertEqual(
            len(managers),
            1,
            "expected one custom.regex manager reading '# renovate:' workflow env comments",
        )
        return managers[0]

    def test_custom_manager_extracts_just_version_from_all_four_workflows(self):
        manager = self._workflow_env_manager()
        patterns = [_js_to_python_regex(s) for s in manager["matchStrings"]]

        setup_just_workflows = []
        matched_versions: dict[str, str] = {}

        for wf in sorted(WORKFLOWS.glob("*.yml")):
            rel = wf.relative_to(ROOT).as_posix()
            text = wf.read_text()
            if "extractions/setup-just@" in text:
                setup_just_workflows.append(rel)

            file_matches_manager = any(
                re.search(p.strip("/"), rel) for p in manager.get("managerFilePatterns", [])
            )
            matches = (
                [m for p in patterns for m in re.finditer(p, text)]
                if file_matches_manager
                else []
            )
            if rel in EXPECTED_JUST_WORKFLOWS:
                self.assertTrue(file_matches_manager, f"managerFilePatterns skipped {rel}")
                self.assertEqual(len(matches), 1, f"expected 1 match in {rel}, got {len(matches)}")
                match = matches[0]
                self.assertEqual(match["datasource"], "github-releases", rel)
                self.assertEqual(match["depName"], "casey/just", rel)
                wf_data = yaml.safe_load(text)
                self.assertEqual(match["currentValue"], wf_data["env"]["JUST_VERSION"], rel)
                matched_versions[rel] = match["currentValue"]
            else:
                self.assertEqual(
                    matches,
                    [],
                    f"unexpected '# renovate:' workflow env match in {rel}",
                )

        self.assertEqual(tuple(setup_just_workflows), EXPECTED_JUST_WORKFLOWS)
        self.assertEqual(
            len(set(matched_versions.values())),
            1,
            f"JUST_VERSION drifted across workflows: {matched_versions}",
        )

    def test_all_four_just_version_updates_share_one_branch_and_respect_human_merge_paths(self):
        rules = self.renovate.get("packageRules", [])
        resolved = {
            rel: _resolve_package_rules(
                rules,
                manager="custom.regex",
                dep_name="casey/just",
                file_name=rel,
                datasource="github-releases",
            )
            for rel in EXPECTED_JUST_WORKFLOWS
        }

        prefixes = {cfg["additionalBranchPrefix"] for cfg in resolved.values()}
        self.assertEqual(
            prefixes,
            {"human-merge-paths-"},
            f"casey/just updates would split across branches: {resolved}",
        )
        for rel, cfg in resolved.items():
            self.assertIs(
                cfg["automerge"],
                False,
                f"Renovate must not automerge casey/just while touching human-merge paths ({rel})",
            )

    def test_existing_human_merge_path_rules_stay_unchanged_for_other_dependencies(self):
        rules = self.renovate.get("packageRules", [])

        # merge-queue.yml is intentionally outside the 10 human-merge-path workflows
        # for regular GitHub Actions updates.
        merge_queue_action = _resolve_package_rules(
            rules,
            manager="github-actions",
            dep_name="actions/checkout",
            file_name=".github/workflows/merge-queue.yml",
            datasource="github-tags",
        )
        self.assertEqual(merge_queue_action["additionalBranchPrefix"], "")
        self.assertIsNone(merge_queue_action["automerge"])

        # Human-merge-path workflows keep their dedicated branch prefix and automerge=false.
        for rel in (
            ".github/workflows/build.yml",
            ".github/workflows/candidate-common.yml",
            ".github/workflows/image-baselines.yml",
        ):
            action_cfg = _resolve_package_rules(
                rules,
                manager="github-actions",
                dep_name="actions/checkout",
                file_name=rel,
                datasource="github-tags",
            )
            self.assertEqual(action_cfg["additionalBranchPrefix"], "human-merge-paths-", rel)
            self.assertIs(action_cfg["automerge"], False, rel)


if __name__ == "__main__":
    unittest.main()
