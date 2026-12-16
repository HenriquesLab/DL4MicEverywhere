#!/bin/bash
# Commits the notebook image status report to a branch without losing a record.
#
# Usage: commit_status_report.sh BRANCH MESSAGE COMMAND [ARGS...]
#
# COMMAND writes .tools/notebook-build-status.json and .tools/test-notebooks.md
# (for example a shell function exported with `export -f`). It runs on top of
# the latest BRANCH, and the result is committed and pushed. When another job
# pushed first, everything starts again from the new BRANCH: COMMAND runs on
# the newer files, so both records are kept and nothing has to be merged.
#
# During a release every notebook records its result at about the same time.
# These jobs used to share a concurrency group instead, but GitHub keeps only
# one pending job per group and cancels the others, which lost records.
#
# DL4ME_STATUS_ATTEMPTS: how many times to try (default 15).
# DL4ME_STATUS_RETRY_SECONDS: longest random wait between attempts (default 20;
#   0 = no wait, for tests).
# Exit status: 0 = pushed, or nothing to change; 1 = not pushed.

set -euo pipefail

# Everything runs inside main, which bash reads completely before running it:
# `git reset --hard` below may change this very file.
main() {
    local branch="$1" message="$2"
    shift 2
    local attempts="${DL4ME_STATUS_ATTEMPTS:-15}"
    local max_wait="${DL4ME_STATUS_RETRY_SECONDS:-20}"
    local files=(.tools/notebook-build-status.json .tools/test-notebooks.md)
    local attempt wait

    for attempt in $(seq 1 "$attempts"); do
        git fetch -q origin "$branch"
        git reset -q --hard "origin/$branch"
        "$@"
        git add -- "${files[@]}"
        if git diff --cached --quiet; then
            echo "Notebook image status is already up to date."
            return 0
        fi
        git commit -q -m "$message"
        if git push -q origin "HEAD:$branch"; then
            echo "Pushed the notebook image status to $branch (attempt $attempt)."
            return 0
        fi
        wait=0
        if [ "$max_wait" -gt 0 ]; then
            wait=$(( RANDOM % (max_wait + 1) ))
        fi
        echo "Another job updated $branch first; recording again on top of it in ${wait}s (attempt $attempt of $attempts)."
        sleep "$wait"
    done
    echo "::error::The notebook image status could not be pushed to $branch after $attempts attempts."
    return 1
}

main "$@"
exit $?
