#!/usr/bin/env python3
"""Resolve reusable-workflow callers and job conclusions for green-criteria gates.

A gate in ``.github/green-criteria.yml`` can target a job in a reusable
workflow and declare ``with:`` inputs that must hold for a run to count as
evidence (for example ``composefs_lifecycle`` requires ``backend: composefs``
on ``image-installer.yml``). Standalone ``schedule``, ``pull_request`` and
``workflow_dispatch`` runs of that reusable workflow do not guarantee those
inputs, so ``scripts/graduation-check.py`` and ``scripts/detect-dead-gates.py``
measure matching caller workflows instead and grade only the called legs
(``<caller> / <gate-job>``) produced by callers whose effective ``with:``
inputs satisfy the gate.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_EXPR_RE = re.compile(r"\$\{\{.*?\}\}")


def _load_yaml(path: Path) -> dict:
    with path.open() as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def normalize_local_workflow(ref) -> str | None:
    """Normalize a local reusable-workflow reference to a repo-relative path."""
    if not isinstance(ref, str) or not ref:
        return None
    ref = ref.split("@", 1)[0]
    if ref.startswith("./"):
        ref = ref[2:]
    if not ref.startswith(".github/workflows/"):
        return None
    return ref


def workflow_on(workflow: dict):
    """The ``on:`` value. YAML parses the bare word ``on`` as boolean True."""
    for key in (True, "on"):
        if key in workflow:
            return workflow[key]
    return None


def workflow_call_inputs(wf: dict) -> dict | None:
    """The ``on.workflow_call.inputs`` mapping, or None if not callable."""
    on = workflow_on(wf)
    if isinstance(on, dict):
        if "workflow_call" not in on:
            return None
        wc = on.get("workflow_call")
        if isinstance(wc, dict):
            inputs = wc.get("inputs")
            return inputs if isinstance(inputs, dict) else {}
        return {}
    if isinstance(on, list) and "workflow_call" in on:
        return {}
    return None


def input_matches(actual, expected) -> bool:
    """Exact comparison for workflow_call inputs without bool/int conflation."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    return actual == expected


def caller_matches_with(caller_def: dict, required_with: dict,
                        call_inputs: dict) -> bool:
    """Return True iff the caller's effective inputs satisfy ``required_with``."""
    caller_with = (caller_def or {}).get("with")
    if not isinstance(caller_with, dict):
        caller_with = {}
    for key, expected in required_with.items():
        if key not in call_inputs:
            return False
        if key in caller_with:
            actual = caller_with[key]
        else:
            input_def = call_inputs.get(key)
            actual = (input_def.get("default")
                      if isinstance(input_def, dict) else None)
        if not input_matches(actual, expected):
            return False
    return True


def resolve_gate_targets(root: Path, gate: dict) -> list[dict]:
    """Resolve the workflow target(s) to query for one green-criteria gate.

    When a gate omits ``with:`` (or declares an empty mapping), it queries the
    gate's workflow directly. When a gate declares ``with:`` inputs, it scans
    ``.github/workflows/*.y*ml`` for reusable-workflow caller jobs whose
    effective inputs satisfy every required key, returning one target per
    matching caller workflow. If no caller satisfies ``with:`` (or ``with:`` is
    malformed or references an unknown input), returns ``[]`` so standalone
    runs with different inputs are never counted as evidence.
    """
    wf_rel = gate.get("workflow", "")
    gate_job = gate.get("job", "")
    gate_with = gate.get("with")

    if gate_with is None or gate_with == {}:
        return [{
            "workflow": wf_rel,
            "gate_job": gate_job,
            "gate_job_name": None,
            "callers": None,
        }]

    if not isinstance(gate_with, dict):
        return []

    gate_workflow = normalize_local_workflow(wf_rel) or wf_rel
    wf_path = root / gate_workflow
    if not wf_path.is_file():
        return []

    reusable_wf = _load_yaml(wf_path)
    call_inputs = workflow_call_inputs(reusable_wf)
    if call_inputs is None:
        return []
    if any(key not in call_inputs for key in gate_with):
        return []

    jobs = reusable_wf.get("jobs")
    gate_job_def = jobs.get(gate_job) if isinstance(jobs, dict) else None
    gate_job_name = (
        gate_job_def.get("name")
        if isinstance(gate_job_def, dict)
        and isinstance(gate_job_def.get("name"), str)
        else None
    )

    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return []

    workflow_files = sorted(
        p for p in wf_dir.iterdir()
        if p.is_file() and p.suffix in (".yml", ".yaml")
    )

    by_workflow: dict[str, list[tuple[str, str | None]]] = {}
    for candidate in workflow_files:
        rel = candidate.relative_to(root).as_posix()
        caller_wf = _load_yaml(candidate)
        caller_jobs = caller_wf.get("jobs")
        if not isinstance(caller_jobs, dict):
            continue
        for caller_job_id, caller_def in caller_jobs.items():
            if not isinstance(caller_def, dict):
                continue
            if normalize_local_workflow(caller_def.get("uses")) != gate_workflow:
                continue
            if not caller_matches_with(caller_def, gate_with, call_inputs):
                continue
            cname = caller_def.get("name")
            caller_name = cname if isinstance(cname, str) else None
            by_workflow.setdefault(rel, []).append((caller_job_id, caller_name))

    return [
        {
            "workflow": caller_wf_rel,
            "gate_job": gate_job,
            "gate_job_name": gate_job_name,
            "callers": callers,
        }
        for caller_wf_rel, callers in by_workflow.items()
    ]


def _job_part_matches(part: str, job_id: str,
                      configured_name: str | None = None) -> bool:
    if isinstance(configured_name, str) and configured_name:
        if "${{" not in configured_name:
            return (part == configured_name
                    or part.startswith(configured_name + " ("))
        static_parts = _EXPR_RE.split(configured_name)
        if any(p.strip() for p in static_parts):
            pattern = (
                "^"
                + ".*?".join(re.escape(p) for p in static_parts)
                + r"(?: \(.*\))?$"
            )
            return re.match(pattern, part) is not None
    return part == job_id or part.startswith(job_id + " (")


def _split_caller_and_called(name: str):
    idx = name.find(" / ")
    while idx != -1:
        yield name[:idx], name[idx + 3:]
        idx = name.find(" / ", idx + 3)


def job_matches_target(job_name: str, target: dict) -> bool:
    """Return True iff an API job display name belongs to ``target``."""
    gate_job = target.get("gate_job", "")
    callers = target.get("callers")
    if callers is None:
        return (
            job_name == gate_job
            or job_name.startswith(gate_job + " (")
            or job_name.startswith(gate_job + " / ")
        )
    gate_job_name = target.get("gate_job_name")
    for caller_part, called_part in _split_caller_and_called(job_name):
        if (
            any(_job_part_matches(caller_part, cid, cname)
                for cid, cname in callers)
            and _job_part_matches(called_part, gate_job, gate_job_name)
        ):
            return True
    return False


def aggregate_leg_conclusions(legs: list, failure_conclusions: set) -> str | None:
    """Combine matched matrix-leg conclusions into one run-level conclusion.

    Every leg must succeed for the gate to pass. If any leg recorded a failure
    conclusion, report that ahead of non-failure non-success conclusions such
    as ``skipped`` so a failed leg is never masked by a skipped sibling.
    """
    if not legs:
        return None
    failures = [c for c in legs if c in failure_conclusions]
    if failures:
        return failures[0]
    non_success = [c for c in legs if c != "success"]
    return non_success[0] if non_success else "success"


def match_gate_job_conclusion(jobs: list, target: dict,
                              failure_conclusions: set) -> str | None:
    """Extract and aggregate the gate conclusion from a workflow run's jobs."""
    legs = [
        j.get("conclusion")
        for j in jobs
        if job_matches_target(j.get("name", ""), target)
    ]
    return aggregate_leg_conclusions(legs, failure_conclusions)


def fetch_run_jobs(http_get_json, token: str, run: dict) -> list:
    """Fetch all jobs for a workflow run, following GitHub API pagination."""
    jobs_url = run.get("jobs_url", "").replace("{?page,per_page}", "")
    if not jobs_url:
        return []
    jobs: list = []
    page = 1
    while True:
        sep = "&" if "?" in jobs_url else "?"
        suffix = f"{sep}per_page=100" if page == 1 else f"{sep}per_page=100&page={page}"
        data = http_get_json(jobs_url + suffix, token)
        batch = data.get("jobs", [])
        jobs.extend(batch)
        total = data.get("total_count")
        if not batch or total is None or len(jobs) >= total:
            break
        page += 1
    return jobs
