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
import fnmatch
import sys

PATTERNS = [
    "**",
    "!README.md",
    "!docs/**",
    "docs/agent/**",
    "!site/**",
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


def main():
    print("build=true" if needs_build(line.strip() for line in sys.stdin) else "build=false")


if __name__ == "__main__":
    main()
