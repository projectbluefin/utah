#!/usr/bin/env python3
"""Validate green-criteria.yml against the running Utah repository.

This is the `just check` gate for the "definition of green" contract. It reads
.github/green-criteria.yml and the workflow files that gates point at, and it
fails when a declared gate does not really enforce anything:

  * the workflow file, job or script named by a gate does not exist;
  * the workflow is not reachable from any active trigger
    (never_tested_is_not_green);
  * a *blocking* gate's job is not in the promotion job's `needs` -- for a
    gate in a reusable workflow, the job that calls that workflow from
    post-testing-e2e.yml must be in `needs` and satisfy any `with:` inputs
    declared on the gate;
  * a *blocking* gate's job can fail silently with `continue-on-error`
    (skipped_is_not_green);
  * a scheduled gate's cadence is slower than its freshness_sla_days
    (stale_is_not_green).

It does not touch the network and does not build anything, so it is safe to run
in `just check` on every commit.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import yaml

PROMOTE_JOB_DEFAULT = "promote-to-testing"
PROMOTE_WORKFLOW = ".github/workflows/post-testing-e2e.yml"
ACTIVE_TRIGGERS = (
    "schedule",
    "push",
    "pull_request",
    "pull_request_target",
    "workflow_dispatch",
    "repository_dispatch",
    "merge_group",
)


def load_yaml(path: Path):
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def load_spec(root: Path) -> dict:
    spec = load_yaml(root / ".github" / "green-criteria.yml")
    if spec.get("version") != 1:
        raise ValueError("green-criteria.yml version must be 1")
    return spec


def workflow_on(workflow: dict):
    """The `on:` value. YAML parses the bare word ``on`` as the boolean True."""
    for key in (True, "on"):
        if key in workflow:
            return workflow[key]
    return None


def trigger_names(on):
    if isinstance(on, dict):
        return list(on.keys())
    if isinstance(on, list):
        return [t for t in on if isinstance(t, str)]
    return []


def active_triggers(on) -> list:
    return [t for t in trigger_names(on) if t in ACTIVE_TRIGGERS]


def get_schedule(wf: dict):
    on = workflow_on(wf)
    if isinstance(on, dict):
        sched = on.get("schedule")
        if isinstance(sched, list):
            return sched
    return None


def parse_cron_field(field: str, lo: int, hi: int) -> set:
    values: set = set()
    for part in field.split(","):
        if part == "*":
            values.update(range(lo, hi + 1))
        elif part.startswith("*/"):
            values.update(range(lo, hi + 1, int(part[2:])))
        elif "-" in part:
            a, b = part.split("-", 1)
            values.update(range(int(a), int(b) + 1))
        else:
            values.add(int(part))
    return values


def cron_matches_day(cron: tuple, date: dt.date) -> bool:
    minute, hour, dom, month, dow = cron
    if date.month not in parse_cron_field(month, 1, 12):
        return False
    dom_restricted = dom != "*"
    dow_restricted = dow != "*"
    dom_ok = date.day in parse_cron_field(dom, 1, 31)
    cron_dow = (date.weekday() + 1) % 7  # Python Mon=0..Sun=6 -> cron Sun=0..Sat=6
    dow_ok = cron_dow in parse_cron_field(dow, 0, 6)
    if dom_restricted and dow_restricted:
        if not (dom_ok or dow_ok):
            return False
    elif dom_restricted and not dom_ok:
        return False
    elif dow_restricted and not dow_ok:
        return False
    return True


def max_schedule_gap_days(schedule) -> int | None:
    """Largest gap in days between consecutive scheduled run days.

    The cron entries are matched against every day of a 400-day window that
    starts on a Monday and spans a leap year, so it captures the true worst
    case for monthly and weekly crons. Returns None when no cron parses or the
    schedule fires too rarely to measure.
    """
    crons = []
    for entry in schedule or []:
        parts = (entry or {}).get("cron", "").split()
        if len(parts) == 5:
            crons.append(tuple(parts))
    if not crons:
        return None
    start = dt.date(2024, 1, 1)  # a Monday; 2024 is a leap year
    matching = [
        d
        for d in (start + dt.timedelta(days=i) for i in range(400))
        if any(cron_matches_day(c, d) for c in crons)
    ]
    if len(matching) < 2:
        return None
    return max((matching[i] - matching[i - 1]).days for i in range(1, len(matching)))


def normalize_local_workflow(ref) -> str | None:
    """Normalize a local reusable-workflow reference to a repo-relative path.

    ``uses: ./.github/workflows/image-installer.yml`` and a gate's
    ``workflow: .github/workflows/image-installer.yml`` name the same file.
    External actions and non-workflow uses return None.
    """
    if not isinstance(ref, str) or not ref:
        return None
    ref = ref.split("@", 1)[0]
    if ref.startswith("./"):
        ref = ref[2:]
    if not ref.startswith(".github/workflows/"):
        return None
    return ref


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


def _input_matches(actual, expected) -> bool:
    """Exact comparison for workflow_call inputs without bool/int conflation."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    return actual == expected


def _caller_input_mismatches(caller_def: dict, required_with: dict,
                             call_inputs: dict) -> list:
    """Return (key, expected, actual) for each required input the caller misses."""
    caller_with = (caller_def or {}).get("with")
    if not isinstance(caller_with, dict):
        caller_with = {}
    mismatches = []
    for key, expected in required_with.items():
        if key not in call_inputs:
            continue
        if key in caller_with:
            actual = caller_with[key]
        else:
            input_def = call_inputs.get(key)
            actual = (input_def.get("default")
                      if isinstance(input_def, dict) else None)
        if not _input_matches(actual, expected):
            mismatches.append((key, expected, actual))
    return mismatches


def promote_needs(root: Path, promote_job: str) -> set:
    wf = load_yaml(root / PROMOTE_WORKFLOW)
    needs = wf.get("jobs", {}).get(promote_job, {}).get("needs", [])
    return set(needs) if isinstance(needs, list) else set()


def promote_if(root: Path, promote_job: str) -> str | None:
    """The promote job's ``if:`` condition, or None if the job/condition is
    absent. A promote job that runs unconditionally (no ``if:`` or
    ``if: always()``) lets promotion proceed even after a gated job fails."""
    wf = load_yaml(root / PROMOTE_WORKFLOW)
    job = wf.get("jobs", {}).get(promote_job)
    if not job:
        return None
    return job.get("if")


def check_spec(spec: dict, root: Path, promote_job: str = PROMOTE_JOB_DEFAULT) -> list:
    """Return a list of human-readable contract violations (empty = green)."""
    errors: list = []
    needs = promote_needs(root, promote_job)
    promote_condition = promote_if(root, promote_job)
    promote_jobs = load_yaml(root / PROMOTE_WORKFLOW).get("jobs", {})
    promote_workflow = normalize_local_workflow(PROMOTE_WORKFLOW)

    for crit in spec.get("criteria", []):
        cid = crit.get("id", "<unnamed>")
        enforcement = crit.get("enforcement")
        sla = crit.get("freshness_sla_days")
        for gate in crit.get("gates", []):
            wf_rel = gate.get("workflow")
            job = gate.get("job")
            script = gate.get("script")
            if not wf_rel or not job:
                errors.append(f"{cid}: gate is missing workflow or job")
                continue

            wf_path = root / wf_rel
            if not wf_path.is_file():
                errors.append(f"{cid}: workflow not found: {wf_rel}")
                continue
            wf = load_yaml(wf_path)
            jobs = wf.get("jobs", {})
            if job not in jobs:
                errors.append(f"{cid}: job {job!r} not in {wf_rel}")
                continue
            job_def = jobs[job]

            if script and not (root / script).is_file():
                errors.append(f"{cid}: script not found: {script}")

            if not active_triggers(workflow_on(wf)):
                errors.append(f"{cid}: {wf_rel} is not reachable from any trigger")

            gate_workflow = normalize_local_workflow(wf_rel) or wf_rel
            gate_with = gate.get("with")
            call_inputs = workflow_call_inputs(wf)
            if gate_with is not None:
                if not isinstance(gate_with, dict):
                    errors.append(f"{cid}: gate {job!r} with: must be a mapping")
                    gate_with = {}
                elif gate_with:
                    if gate_workflow == promote_workflow:
                        errors.append(
                            f"{cid}: gate {job!r} in {wf_rel} cannot specify "
                            f"with: inputs on a direct promotion job"
                        )
                    elif call_inputs is None:
                        errors.append(
                            f"{cid}: gate {job!r} in {wf_rel} specifies with: "
                            f"inputs, but {wf_rel} has no workflow_call trigger"
                        )
                    else:
                        for key in gate_with:
                            if key not in call_inputs:
                                errors.append(
                                    f"{cid}: gate {job!r} in {wf_rel} requires "
                                    f"unknown workflow_call input {key!r}"
                                )

            if enforcement != "blocking":
                continue

            if job_def.get("continue-on-error"):
                errors.append(
                    f"{cid}: blocking gate {job!r} sets continue-on-error and "
                    f"can fail silently"
                )

            # A gate in post-testing-e2e.yml blocks through its own job in the
            # promotion `needs`. A gate in a reusable workflow (for example
            # image-installer.yml's e2e job) blocks through the job in
            # post-testing-e2e.yml that calls that workflow: the caller's
            # failure includes a failure of any job it calls, and its effective
            # `with:` inputs must satisfy any inputs required by the gate.
            if gate_workflow == promote_workflow:
                callers = [job]
            else:
                all_callers = [
                    name for name, caller_def in promote_jobs.items()
                    if normalize_local_workflow((caller_def or {}).get("uses"))
                    == gate_workflow
                ]
                if not all_callers:
                    errors.append(
                        f"{cid}: blocking gate {job!r} in {wf_rel} is not "
                        f"called from {PROMOTE_WORKFLOW}"
                    )
                    callers = []
                elif gate_with and call_inputs is not None:
                    matching_callers = []
                    mismatched = []
                    for name in all_callers:
                        mismatches = _caller_input_mismatches(
                            promote_jobs.get(name) or {}, gate_with, call_inputs
                        )
                        if mismatches:
                            mismatched.append((name, mismatches))
                        else:
                            matching_callers.append(name)
                    if matching_callers:
                        callers = matching_callers
                    else:
                        for name, mismatches in mismatched:
                            for key, expected, actual in mismatches:
                                errors.append(
                                    f"{cid}: blocking gate {job!r} in {wf_rel} "
                                    f"requires input {key!r}={expected!r}, but "
                                    f"caller {name!r} resolves to {actual!r}"
                                )
                        callers = all_callers
                else:
                    callers = all_callers

            enforcing = [name for name in callers if name in needs]
            if callers and not enforcing:
                if gate_workflow == promote_workflow:
                    errors.append(
                        f"{cid}: blocking gate {job!r} is not in "
                        f"{promote_job}'s needs {sorted(needs)}"
                    )
                else:
                    errors.append(
                        f"{cid}: blocking gate {job!r} in {wf_rel} is called "
                        f"by {sorted(callers)}, none in {promote_job}'s needs "
                        f"{sorted(needs)}"
                    )

            for name in enforcing:
                if name == job:
                    continue
                caller_def = promote_jobs.get(name) or {}
                if caller_def.get("continue-on-error"):
                    errors.append(
                        f"{cid}: blocking gate {job!r} is called by {name!r} "
                        f"which sets continue-on-error and can fail silently"
                    )

            condition_jobs = enforcing or callers
            # A promote job that runs unconditionally (no `if:`) or that runs on
            # always()/failure() lets promotion proceed after this gate fails,
            # so a dead or failing gate would still graduate. A bare
            # `!cancelled()` is handled by the requires-success check below (a
            # `!cancelled()` that does not also require the gate to succeed is
            # caught there); the shipped promote job uses `!cancelled()`
            # alongside the gate-success requirement, so flagging `!cancelled()`
            # here would be a false positive. See
            # .github/green-criteria.yml rule.skipped_is_not_green.
            if not promote_condition:
                errors.append(
                    f"{cid}: blocking gate {job!r} is not required to succeed "
                    f"in {promote_job}'s if: (promote runs unconditionally)"
                )
            elif any(tok in promote_condition for tok in ("always()", "failure()")):
                errors.append(
                    f"{cid}: {promote_job} if: {promote_condition!r} lets "
                    f"promotion proceed when {job!r} fails"
                )
            if not any(
                f"needs.{name}.result == 'success'" in (promote_condition or "")
                for name in condition_jobs
            ):
                errors.append(
                    f"{cid}: blocking gate {job!r} is not required to succeed "
                    f"in {promote_job}'s if:"
                )

            schedule = get_schedule(wf)
            if sla is not None and schedule is not None:
                gap = max_schedule_gap_days(schedule)
                if gap is not None and gap > sla:
                    errors.append(
                        f"{cid}: {wf_rel} fires every {gap}d but "
                        f"freshness_sla_days={sla}"
                    )
    return errors


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="repository root (default: .)")
    parser.add_argument(
        "--promote-job",
        default=PROMOTE_JOB_DEFAULT,
        help="promotion job name to read `needs` from (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    root = Path(args.repo).resolve()
    try:
        spec = load_spec(root)
    except FileNotFoundError:
        print(f"ERROR: {root / '.github' / 'green-criteria.yml'} not found",
              file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    errors = check_spec(spec, root, args.promote_job)
    if errors:
        print(f"green contract violated ({len(errors)} issue(s)):")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("green contract satisfied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
