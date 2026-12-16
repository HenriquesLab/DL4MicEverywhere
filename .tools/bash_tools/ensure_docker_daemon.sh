#!/bin/bash
# Makes sure the Docker daemon answers before a CI job uses it.
#
# The self-hosted macOS ARM64 runner runs Docker inside Colima, which does not
# start again by itself after the Mac restarts. Without it, every ARM64 build of
# a release failed at its first docker command ("failed to connect to the docker
# API at unix:///Users/.../.colima/default/docker.sock"). When Docker does not
# answer and Colima is installed, Colima is started; otherwise, or when Docker
# still does not answer, the job stops with an explanation.
#
# Exit status: 0 = Docker answers, 1 = it does not.
# DL4ME_DOCKER_WAIT_SECONDS: how long to wait for the daemon after starting it (default 120).

set -u

docker_answers() {
    docker info >/dev/null 2>&1
}

if docker_answers; then
    echo "Docker is running."
    exit 0
fi

echo "Docker does not answer on this runner ($(uname -sm))."

if command -v colima >/dev/null 2>&1; then
    echo "Starting Colima..."
    colima status 2>&1 || true
    # At the end of a job the Actions runner stops every process that carries
    # its RUNNER_TRACKING_ID. Without clearing it, Colima's VM would be stopped
    # again after this job, and every later job would have to restart it.
    if ! RUNNER_TRACKING_ID="" colima start; then
        echo "colima start failed."
    fi
    wait_seconds="${DL4ME_DOCKER_WAIT_SECONDS:-120}"
    waited=0
    while [ "$waited" -lt "$wait_seconds" ]; do
        if docker_answers; then
            echo "Docker is running (Colima started)."
            exit 0
        fi
        sleep 5
        waited=$((waited + 5))
    done
fi

echo "::error::Docker is not running on this runner and could not be started. Start Docker (on the macOS ARM64 runner: colima start) and run the workflow again."
docker info 2>&1 | tail -n 5 || true
exit 1
