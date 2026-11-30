#!/usr/bin/env bash
set -euo pipefail

force=()
if [[ "${1:-}" == "--force" ]]; then
    force=(--force)
elif (($# > 0)); then
    echo "usage: $0 [--force]" >&2
    exit 2
fi

max_attempts=5

remove_empty_submodule_worktrees() {
    git submodule foreach --recursive '
        if [ -f .git ] &&
            [ -z "$(find . -mindepth 1 ! -name .git -print -quit)" ]; then
            rm -rf -- "$toplevel/$path"
        fi
    ' >/dev/null
}

for ((attempt = 1; attempt <= max_attempts; attempt++)); do
    if { ((${#force[@]} > 0)) || remove_empty_submodule_worktrees; } &&
        { ((${#force[@]} == 0)) || git submodule sync --recursive; } &&
        git -c submodule.fetchJobs=1 submodule update --init --recursive "${force[@]}"; then
        exit 0
    fi
    if (( attempt == max_attempts )); then
        echo "submodule checkout failed after ${max_attempts} attempts" >&2
        exit 1
    fi
    delay=$((attempt * 10))
    echo "submodule checkout failed; retrying in ${delay}s (${attempt}/${max_attempts})" >&2
    sleep "$delay"
done
