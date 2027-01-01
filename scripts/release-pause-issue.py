"""Maintain one reminder under the shared stable release lock."""

import argparse
import os
import subprocess

MARKER = "<!-- utah-stable-release-pause -->"
TITLE = "Automatic stable releases are paused after a rollback"


def update_issue(action, repository, run_id, attempt, reason, *, runner=subprocess.run):
    issues = f"repos/{repository}/issues"
    result = runner([
        "gh", "api", "--paginate", f"{issues}?state=open&creator=github-actions%5Bbot%5D&per_page=100",
        "--jq", f'.[] | select(.pull_request == null and (.body // "" | startswith("{MARKER}"))) | .number',
    ], check=True, capture_output=True, text=True)
    numbers = result.stdout.split()
    if action == "close":
        for number in numbers:
            runner(["gh", "api", "--method", "PATCH", f"{issues}/{number}",
                    "-f", "state=closed"], check=True)
        return

    audit = f"https://github.com/{repository}/releases/tag/rollback-{run_id}-{attempt}"
    body = f"""{MARKER}
The [latest rollback]({audit}) paused scheduled releases and promotion pushes.

**Reason** — {reason}

To resume, a maintainer must run [Execute stable release](https://github.com/{repository}/actions/workflows/execute-release.yml)
manually on main. The usual checks still apply. This issue closes when the release succeeds.
"""
    endpoint = f"{issues}/{numbers[0]}" if numbers else issues
    method = "PATCH" if numbers else "POST"
    runner(["gh", "api", "--method", method, endpoint, "-f", f"title={TITLE}",
            "-f", f"body={body}"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["open", "close"])
    update_issue(parser.parse_args().action, os.environ["GITHUB_REPOSITORY"],
                 os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"],
                 os.environ.get("REASON", ""))
