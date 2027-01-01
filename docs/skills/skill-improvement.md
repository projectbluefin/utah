---
name: skill-improvement
version: "1.0"
last_updated: "2026-10-07"
id: skill-improvement
one_line_purpose: Capture durable agent learnings in maintained docs.
entry_point: docs/skills/skill-improvement.md
category: meta
mcp_compliance_level: partial
optimization_status: draft
status: active
dependencies: []
tags: [skills, improvement, documentation]
description: >-
  When a Utah change should also change a skill page, and where a learning
  goes. Use when deciding whether to write, update, split or delete a page
  under docs/skills.
metadata:
  type: policy
---

# When to write or change a skill

Every page here is read by agents that already have the code. A page that
repeats the code costs reading time and goes stale; most of what the 2026-12
audit had to correct was of that kind.

- **Your change makes a page wrong:** correct the page in the same PR.
- **You learned something the code, tests and CI do not show** (why an obvious
  approach fails, an upstream constraint, a trap that cost you an hour): add it
  to the page that covers the area, with the reason and the issue number.
- **A check can hold the rule:** add the check instead of a sentence.
- **Neither applies:** change nothing. Most work needs no page.

Leave out line numbers, copied code, version numbers and counts that a command
can print, and the story of how a fix was found. Delete a passage once the thing
it warns about is gone.

## Where it goes

Reasons for one line of code belong in a comment beside it. Anything wider goes
in the matching `docs/skills/*.md`. For a new area, create a page, add it to the
table in [`../SKILL.md`](../SKILL.md) and run
`python3 scripts/generate_skill_index.py --write`. The `description` in the
front matter decides whether an agent opens the page, so say when to use it.

The generated catalog (`docs/skills/index.json` and `docs/skills/index.md`) is
a pure function of skill front matter and carries no timestamps, so two PRs
modifying different skills produce disjoint diffs and can merge concurrently
without colliding on a generated date.

The skill checker enforces a 500-line hard limit per skill. Move detailed
inventories into linked files under `docs/skills/<name>/references/`, preserving
the content and its policy entry point.

Factory-wide learnings go to `projectbluefin/common` as an issue with the
learning, affected component, and evidence.

## Review and merge integration

Independently green manifest PRs can produce stale generated totals when both
replace the same old count with the same new count: Git merges that line
without a conflict. Validate the combined source, regenerate
`site/data/packages.json` with `scripts/generate-site-data.py` and the prose
counts with `scripts/check-doc-counts.py --write`, then run `just check` and
pre-commit before committing the integration repair.
