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

for ((attempt = 1; attempt <= max_attempts; attempt++)); do
    # An interrupted clone leaves a submodule with no index or files, and a
    # plain update skips it when HEAD is already the pin. Fill only those in,
    # so local edits survive. Sync URLs only in forced (disposable) checkouts.
    if { ((${#force[@]} == 0)) || git submodule sync --recursive; } &&
        git submodule foreach --recursive --quiet \
            'test -e "$(git rev-parse --git-dir)/index" || git checkout --quiet --force HEAD' &&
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
