#!/usr/bin/env python3
"""TAP report of gates that never produce a passing run.

Green-criteria.yml declares gates. This tool asks the GitHub API what the most
recent run of each gate's job actually did, and reports the ones that are dead:

  * never ran;
  * last run failed;
  * last run is older than the criterion's freshness_sla_days (stale).

It writes TAP so it can drop into CI or be read by a human. The pure
classification (classify_gate) is importable and unit tested; the API call is
the only network boundary.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.request
from datetime import timezone
from pathlib import Path

import yaml

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import green_gate_callers as _callers

FAILURE_CONCLUSIONS = {"failure", "timedout", "timed_out", "action_required",
                       "startup_failure", "cancelled", "skipped"}


def load_spec(root: Path) -> dict:
    with (root / ".github" / "green-criteria.yml").open() as fh:
        return yaml.safe_load(fh)


def classify_gate(summary: dict, sla_days) -> dict:
    """Classify one gate from its latest-run summary.

    summary: {"has_run": bool, "last_conclusion": str|None,
              "last_date": datetime|None}.
    Returns {"state": "healthy"|"failed"|"stale"|"never", "detail": str}.
    """
    if not summary.get("has_run"):
        return {"state": "never", "detail": "no run found"}
    conclusion = summary.get("last_conclusion")
    if conclusion in FAILURE_CONCLUSIONS:
        return {"state": "failed", "detail": f"last run: {conclusion}"}
    # A completed run with no recorded conclusion is not green: report it as
    # failed rather than healthy so a silent gate cannot pass the detector.
    if conclusion is None:
        return {"state": "failed", "detail": "no conclusion recorded"}
    if conclusion != "success":
        return {"state": "failed", "detail": f"last run: {conclusion}"}
    last_date = summary.get("last_date")
    if sla_days is not None and last_date is not None:
        age = (dt.datetime.now(timezone.utc) - last_date).days
        if age > sla_days:
            return {"state": "stale",
                    "detail": f"last run {age}d ago, sla {sla_days}d"}
    return {"state": "healthy",
            "detail": f"last run: {conclusion}"}


def _http_get_json(url: str, token: str):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def _run_timestamp(run: dict):
    return _parse(
        run.get("run_started_at")
        or run.get("started_at")
        or run.get("created_at")
    )


def latest_run_summary(token, owner, repo, gate,
                       root: Path | None = None) -> dict:
    """The latest run of a gate's workflow and the conclusion of its job.

    When ``gate`` declares ``with:`` inputs on a reusable workflow, inspect
    only caller workflows whose effective ``with:`` inputs match the gate and
    grade only their matching ``<caller> / <gate-job>`` legs. If no caller
    matches, report no run rather than counting standalone runs of the
    reusable workflow with different inputs.
    """
    gate_with = gate.get("with")
    if gate_with is not None and gate_with != {}:
        targets = _callers.resolve_gate_targets(
            root or Path(".").resolve(), gate)
    else:
        targets = [{
            "workflow": gate["workflow"],
            "gate_job": gate.get("job", ""),
            "gate_job_name": None,
            "callers": None,
        }]

    if not targets:
        return {"has_run": False, "last_conclusion": None, "last_date": None}

    candidates = []
    for target in targets:
        # Only the workflow file name is valid in a workflow URL; the full path
        # is a 404.
        url = (f"https://api.github.com/repos/{owner}/{repo}"
               f"/actions/workflows/{Path(target['workflow']).name}"
               f"/runs?per_page=100")
        data = _http_get_json(url, token)
        runs = data.get("workflow_runs", [])
        if runs:
            candidates.append((runs[0], target))

    if not candidates:
        return {"has_run": False, "last_conclusion": None, "last_date": None}

    if len(candidates) == 1:
        run, target = candidates[0]
    else:
        epoch_min = dt.datetime.min.replace(tzinfo=timezone.utc)
        run, target = max(
            candidates,
            key=lambda item: (
                _run_timestamp(item[0]) or epoch_min,
                item[0].get("id") or 0,
            ),
        )

    job_conclusion = None
    job_date = None
    if run.get("status") == "completed":
        jobs = _callers.fetch_run_jobs(_http_get_json, token, run)
        job_conclusion = _callers.match_gate_job_conclusion(
            jobs, target, FAILURE_CONCLUSIONS)
        if job_conclusion is not None:
            job_date = run.get("run_started_at") or run.get("started_at")
    return {
        "has_run": True,
        "last_conclusion": job_conclusion,
        "last_date": _parse(job_date),
    }


def _parse(value):
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def emit_tap(reports):
    """Render the TAP 13 report for ``reports`` and return it as a string."""
    lines = ["TAP version 13", f"1..{len(reports)}"]
    for i, r in enumerate(reports, 1):
        ok = r["state"] == "healthy"
        lines.append(f"{'ok' if ok else 'not ok'} {i} - {r['id']}: {r['detail']}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="projectbluefin/utah")
    parser.add_argument("--token", default=None)
    parser.add_argument("--dry-run", action="store_true",
                        help="Print each gate's classification as never "
                             "(no network).")
    args = parser.parse_args(argv)

    root = Path(".").resolve()
    spec = load_spec(root)
    owner, repo = args.repo.split("/", 1)

    reports = []
    for crit in spec.get("criteria", []):
        for gate in crit.get("gates", []):
            if args.dry_run or not args.token:
                reports.append({"id": crit["id"], "state": "never",
                                "detail": "dry-run (no API)"})
                continue
            summary = latest_run_summary(
                args.token, owner, repo, gate, root=root)
            classified = classify_gate(summary, crit.get("freshness_sla_days"))
            classified["id"] = crit["id"]
            reports.append(classified)

    text = emit_tap(reports)
    print(text)
    return 0 if all(r["state"] == "healthy" for r in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
