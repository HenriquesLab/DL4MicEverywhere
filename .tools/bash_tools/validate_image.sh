#!/bin/bash

# Launch-time validation of the Docker image that is about to be started.
#
# Source this file and call:
#   dl4me_validate_image <docker_tag> <gpu_flag> <flag_build> <historical> <gui>
#
#   flag_build  1 = existing local image reused, 2 = built in this run,
#               3 = downloaded from Docker Hub (only used for the messages).
#   historical  1 = the user explicitly selected an older version.
#   gui         1 = ask through a Tk dialog, 0 = ask in the terminal.
#
# The post-build checks always run in diagnose mode, so every problem is shown.
# Then:
#   all checks pass                              -> launch (returns 0)
#   NOT VALIDATED (`pip check` and/or framework   -> current image: blocked
#   or notebook imports failed; status 3)            (returns 99)
#                                                 -> older version: the user must
#                                                    explicitly choose "Launch anyway
#                                                    (not validated)"; otherwise
#                                                    cancelled (returns 94)
#   any other failure                            -> blocked (returns 99)
#
# On return, DL4ME_VALIDATION_STATUS holds the line to record with the session
# ("passed", or "NOT VALIDATED ..." after an explicit override).

DL4ME_VALIDATE_IMAGE_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)"
source "$DL4ME_VALIDATE_IMAGE_DIR/launcher_status.sh" || exit 1
source "$DL4ME_VALIDATE_IMAGE_DIR/gui_utils.sh" || exit 1

DL4ME_VALIDATION_STATUS=""

dl4me_validation_failed_message() {
    local flag_build="$1"
    local check_status="$2"
    local reasons="$3"
    echo ""
    echo "------------------------------------"
    if [ "$check_status" -eq 3 ]; then
        echo "The Docker image did not pass validation (${reasons:-see the checks above}), so it is not launched."
    else
        echo "The Docker image failed its post-build checks, so it is not launched."
    fi
    case "$flag_build" in
        2)
            echo "The image was built on this computer. Review the output above; if the problem"
            echo "persists, please report it with that output."
            ;;
        3)
            echo "The image was downloaded from Docker Hub, so the published image itself did not"
            echo "pass. Please report it with the output above."
            ;;
        *)
            echo "The image already existed on this computer. Download it again from Docker Hub or"
            echo "rebuild it; if the problem persists, please report it with the output above."
            ;;
    esac
    echo "  https://github.com/HenriquesLab/DL4MicEverywhere/issues"
    echo "------------------------------------"
}

# Prints 1 when the user explicitly accepts launching an unvalidated image.
dl4me_ask_launch_unvalidated() {
    local docker_tag="$1"
    local gui="$2"
    local reasons="$3"
    local answer=""
    if [ "$gui" -eq 1 ]; then
        answer=$(dl4me_wish "$DL4ME_VALIDATE_IMAGE_DIR/../tcl_tools/unvalidated_image_gui.tcl" "$docker_tag" "$reasons")
    else
        echo "" >&2
        echo "The selected older image did not pass validation ($reasons): $docker_tag" >&2
        echo "It may still work, but DL4MicEverywhere cannot vouch for it." >&2
        read -r -p "Launch it anyway as NOT VALIDATED? [y/N]: " reply
        case "$reply" in
            y|Y|yes|YES|Yes) answer=1 ;;
            *) answer=0 ;;
        esac
    fi
    if [ "$answer" = "1" ]; then
        echo 1
    else
        echo 0
    fi
}

dl4me_validate_image() {
    local docker_tag="$1"
    local gpu_flag="$2"
    local flag_build="$3"
    local historical="$4"
    local gui="$5"
    local post_build_test="${DL4ME_POST_BUILD_TEST:-$DL4ME_VALIDATE_IMAGE_DIR/post_build_test.sh}"
    local check_status
    local reasons_file
    local reasons=""

    DL4ME_VALIDATION_STATUS=""

    # post_build_test.sh writes the NOT VALIDATED reasons to this file.
    reasons_file=$(mktemp 2>/dev/null || echo "/tmp/dl4me_validation_reasons_$$")
    : > "$reasons_file" 2>/dev/null
    DL4ME_VALIDATION_REASONS_FILE="$reasons_file" /bin/bash "$post_build_test" "$docker_tag" "$gpu_flag" 0
    check_status=$?
    reasons=$(head -n 1 "$reasons_file" 2>/dev/null)
    rm -f "$reasons_file"
    if [ "$check_status" -eq 3 ] && [ -z "$reasons" ]; then
        reasons="validation checks failed"
    fi

    if [ "$check_status" -eq 0 ]; then
        DL4ME_VALIDATION_STATUS="passed"
        echo "Image validation: passed."
        return 0
    fi

    if [ "$check_status" -eq 3 ] && [ "$historical" -eq 1 ]; then
        if [ "$(dl4me_ask_launch_unvalidated "$docker_tag" "$gui" "$reasons")" = "1" ]; then
            DL4ME_VALIDATION_STATUS="NOT VALIDATED ($reasons; older version launched by explicit user choice)"
            echo ""
            echo "WARNING: Image validation: $DL4ME_VALIDATION_STATUS"
            echo ""
            return 0
        fi
        echo "Launch of the unvalidated older image cancelled."
        return "$DL4ME_STATUS_USER_CANCELLED"
    fi

    dl4me_validation_failed_message "$flag_build" "$check_status" "$reasons"
    return "$DL4ME_STATUS_POST_BUILD_FAILED"
}
