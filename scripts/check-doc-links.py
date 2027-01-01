#!/usr/bin/env python3
"""Fail on relative Markdown links that point at a file that does not exist.

Agents follow these links to find the reference they need, and nothing else
notices when a page moves: GitHub renders a dead relative link like a live one.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"\]\(<?([^)\s>]+)>?\)")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.S | re.M)


def broken_links(root: Path) -> list[str]:
    pages = [root / "AGENTS.md", root / "README.md", *sorted((root / "docs").rglob("*.md"))]
    problems = []
    for page in pages:
        if not page.is_file():
            continue
        for target in LINK.findall(FENCE.sub("", page.read_text())):
            path = target.split("#", 1)[0]
            if not path or path.startswith("/") or re.match(r"[a-z][a-z0-9+.-]*:", path):
                continue
            if not (page.parent / path).exists():
                problems.append(f"{page.relative_to(root)}: broken link {target}")
    return problems


def main() -> int:
    problems = broken_links(ROOT)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
