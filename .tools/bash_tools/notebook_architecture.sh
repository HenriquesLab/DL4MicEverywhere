#!/bin/bash
# Architecture helpers for the launcher.
#
# A notebook configuration may list the architectures it is built for with the
# optional `architectures` key under config.dl4miceverywhere (for example
# `architectures: amd64`). Without the key it is built for amd64 and arm64.
# .tools/python_tools/requirements_lock.py owns the same rules for CI.

# Docker builds and runs images for the daemon's architecture (arm64 on Apple
# Silicon, also through Docker Desktop's VM).
dl4me_host_platform() {
    case "$(docker info --format '{{.Architecture}}' 2>/dev/null)" in
        aarch64|arm64) echo "arm64" ;;
        *) echo "amd64" ;;
    esac
}

# dl4me_architectures_include <architectures value> <platform>
# Succeeds when the configuration value includes the platform (an empty value
# means every architecture).
dl4me_architectures_include() {
    local value platform item
    value="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]' | tr ',[]' '   ')"
    platform="$2"
    if [ -z "${value//[[:space:]]/}" ]; then
        return 0
    fi
    for item in $value; do
        if [ "$item" = "$platform" ]; then
            return 0
        fi
    done
    return 1
}

dl4me_platform_unavailable_message() {
    local notebook="$1" platform="$2" architectures="$3"
    echo ""
    echo "------------------------------------"
    if [ "$platform" = "arm64" ]; then
        echo "$notebook is not available for ARM computers (such as Apple Silicon Macs)."
        echo "Its software is only published for Intel/AMD (amd64) computers."
        echo "Please use an Intel/AMD computer to run this notebook."
    else
        echo "$notebook is not available for $platform computers."
    fi
    echo "(configuration.yaml: architectures: $architectures)"
    echo "------------------------------------"
}
