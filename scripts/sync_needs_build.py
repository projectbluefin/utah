#!/usr/bin/env python3
"""Decide whether a push merged into testing needs an image rebuild.

`sync-main-to-testing.yml` syncs testing on every push to main. The build job
feeds the changed paths from the compare API through this module, so the image
is rebuilt only when something that can change it moved. The pattern list is
the same push filter the workflow used before it synced every push: `**`
watches everything, and the `!` entries exclude the paths the pipeline itself
writes back (the Renovate :testing repin, the E2E README refresh, baselines).
`docs/agent/` ships in the image, so it is re-included after `!docs/**`.
"""
import argparse
import fnmatch
import json
from pathlib import Path
import sys

PATTERNS = [
    "**",
    "!README.md",
    "!docs/**",
    "docs/agent/**",
    "!site/**",
    # agent settings and generated skill pointers; never copied into the image
    "!.claude/**",
    "!baselines/**",
    "!tests/**",
    "!iso/raw/**",
    # the raw-medium track's two workflows (iso/raw)
    "!.github/workflows/*-installer.yml",
]


def triggers(path):
    """GitHub's rule: the last pattern that matches decides; ! excludes."""
    hit = False
    for pattern in PATTERNS:
        negated = pattern.startswith("!")
        glob = pattern[1:] if negated else pattern
        if fnmatch.fnmatchcase(path, glob) or (glob.endswith("/**") and path.startswith(glob[:-2])):
            hit = not negated
    return hit


def needs_build(paths):
    return any(triggers(path) for path in paths if path.strip())


def from_compare(path):
    """Decide from a `gh api .../compare` response, failing open.

    The compare API truncates at 300 files, so a longer list could hide an
    image input; an unreadable response is equally unknowable. Both rebuild.
    """
    try:
        files = [entry["filename"]
                 for entry in json.loads(Path(path).read_text())["files"]]
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return len(files) >= 300 or needs_build(files)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", metavar="JSON",
                        help="read a gh compare response instead of stdin paths")
    args = parser.parse_args(argv)
    if args.compare:
        build = from_compare(args.compare)
    else:
        build = needs_build(line.strip() for line in sys.stdin)
    print(f"build={'true' if build else 'false'}")


if __name__ == "__main__":
    main()
