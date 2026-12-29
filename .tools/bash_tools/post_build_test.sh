#!/bin/bash

# Lightweight smoke tests performed after an image has been built/pulled.
# Usage: post_build_test.sh <docker_tag> [gpu_flag] [strict_deps]
#
# The basic checks run for every image, on CPU (no NVIDIA GPU needed):
#   - Python starts, `pip check`, Jupyter starts;
#   - framework and notebook imports (../python_tools/image_import_check.py):
#     TensorFlow/PyTorch are imported when installed (a framework that is not
#     installed is [SKIP], unless the notebook imports it or the image's
#     dependency lock lists it), then every import statement of the notebook in
#     the image runs. An installed package that fails to import is an error,
#     shown with its traceback. So is a package of the lock that is missing.
#     The same script then draws a plot in a real Jupyter kernel.
# GPU checks (device discovery and execution) run only when gpu_flag=1.
#
# strict_deps=1 (default) stops at the first failed check.
# strict_deps=0 is the "diagnose" mode: a failed `pip check` or a failed import
# check does not stop the script, so the remaining checks still run and the log
# shows every problem. The image is still NOT validated: the script ends with
# "NOT VALIDATED (<reasons>)" and exit status 3. It never prints
# "Post-build checks: OK" unless every check passed. Callers decide what to do
# with status 3 (CI fails the candidate; the launcher blocks current images and
# offers an explicit opt-in only for older versions, see validate_image.sh).
# When DL4ME_VALIDATION_REASONS_FILE is set, the reasons are also written there.
#
# Exit status: 0 = every check passed, 3 = only the package dependency and/or
# import checks failed (diagnose mode), 1 = any other failure.
#
# GPU failures name the layer that failed:
#   1. Docker -> GPU passthrough (host driver, NVIDIA Container Toolkit, Docker Desktop)
#   2. CUDA/cuDNN libraries inside the image (configuration.yaml versions)
#   3. The deep-learning framework itself (TensorFlow / PyTorch)

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || exit 1

docker_tag="${1:-}"
gpu_flag="${2:-0}"
strict_deps="${3:-1}"

print_error() {
    echo ""
    echo "------------------------------------"
    echo "Post-build check failed"
    echo "$1"
    if [ -n "${2:-}" ]; then
        echo ""
        echo "Details:"
        printf '%s\n' "$2"
    fi
    echo "------------------------------------"
}

run_container_check() {
    label="$1"
    message="$2"
    shift 2

    output=$(docker run --rm "$docker_tag" "$@" 2>&1)
    status=$?

    if [ "$status" -ne 0 ]; then
        print_error "$message" "$output"
        return 1
    fi

    echo "  [OK] $label"
    return 0
}

explain_gpu_passthrough_failure() {
    source "$SCRIPT_DIR/pre_build_launch/gpu_docker_support.sh" || return 0
    if dl4me_is_wsl; then
        echo "On Windows, GPU access is provided by Docker Desktop through WSL 2:"
        echo "  - Update Docker Desktop (Docker Desktop > Check for updates)."
        echo "  - Update the Windows NVIDIA driver (WSL uses the Windows driver; do not install one inside Ubuntu)."
        echo "  - Make sure Docker Desktop uses the WSL 2 based engine."
        return 0
    fi
    local problem
    problem=$(dl4me_docker_gpu_problem)
    if [ -n "$problem" ]; then
        dl4me_explain_docker_gpu_problem "$problem" "$(dirname "$(dirname "$SCRIPT_DIR")")"
    else
        echo "Check that 'nvidia-smi' works on this computer (NVIDIA driver installed and loaded)."
    fi
}

# Layer 2 diagnostics: compare the CUDA/cuDNN libraries in the image with what
# TensorFlow was built for and with what the host driver supports. Compatible
# with old Python versions used by legacy images. Exit 20 = mismatch found.
gpu_library_diagnostics_code=$(cat <<'PY'
import os
import re
import subprocess
import sys


def run(command):
    try:
        output = subprocess.check_output(command, shell=True, stderr=subprocess.STDOUT)
    except Exception as exc:
        output = getattr(exc, "output", None) or b""
    return output.decode("utf-8", "replace")


def major(version):
    return version.split(".")[0] if version else ""


def major_minor(version):
    parts = [int(p) for p in re.findall(r"\d+", version)[:2]]
    while len(parts) < 2:
        parts.append(0)
    return tuple(parts)


image_cuda = os.environ.get("CUDA_VERSION", "")
driver_cuda = os.environ.get("DL4ME_DRIVER_CUDA", "")

image_cudnn = ""
for line in run("dpkg-query -W -f='${Package} ${Version}\\n' 'libcudnn*' 2>/dev/null").splitlines():
    parts = line.split()
    if len(parts) == 2 and re.match(r"^libcudnn\d+(-cuda-\d+)?$", parts[0]):
        image_cudnn = parts[1].split("-")[0]

has_cudart = "libcudart.so" in run("ldconfig -p 2>/dev/null")

build_cuda = ""
build_cudnn = ""
try:
    import tensorflow as tf
    info = tf.sysconfig.get_build_info()
    build_cuda = str(info.get("cuda_version", "") or "")
    build_cudnn = str(info.get("cudnn_version", "") or "")
except Exception:
    pass

print("Image CUDA: %s" % (image_cuda or "unknown"))
print("Image cuDNN: %s" % (image_cudnn or "not installed"))
print("CUDA runtime library (libcudart) found: %s" % ("yes" if has_cudart else "no"))
print("Host driver supports CUDA up to: %s" % (driver_cuda or "unknown"))
if build_cuda or build_cudnn:
    print("TensorFlow was built for CUDA %s / cuDNN %s" % (build_cuda or "?", build_cudnn or "?"))

problems = []
if not image_cudnn:
    problems.append("No cuDNN library is installed in the image.")
if not has_cudart:
    problems.append("The CUDA runtime library (libcudart) is missing from the image.")
if build_cudnn and image_cudnn and major(build_cudnn) != major(image_cudnn):
    problems.append(
        "TensorFlow needs cuDNN %s but the image has cuDNN %s. Update cudnn_version "
        "(and cuda_version) in configuration.yaml." % (build_cudnn, image_cudnn))
if build_cuda and image_cuda and major(build_cuda) != major(image_cuda):
    problems.append(
        "TensorFlow needs CUDA %s but the image has CUDA %s. Update cuda_version "
        "(and cudnn_version) in configuration.yaml." % (build_cuda, image_cuda))
if driver_cuda and image_cuda and major_minor(image_cuda) > major_minor(driver_cuda):
    problems.append(
        "The image uses CUDA %s but the host NVIDIA driver supports CUDA up to %s. "
        "Update the NVIDIA driver on this computer." % (image_cuda, driver_cuda))

for problem in problems:
    print("PROBLEM: %s" % problem)
sys.exit(20 if problems else 0)
PY
)

if [ -z "$docker_tag" ]; then
    print_error "The Docker image tag is empty, so the image cannot be verified."
    exit 1
fi

if ! [[ "$gpu_flag" =~ ^[01]$ ]]; then
    print_error "The GPU flag is invalid. Expected 0 or 1, received: $gpu_flag"
    exit 1
fi

if ! [[ "$strict_deps" =~ ^[01]$ ]]; then
    print_error "The strict dependency flag is invalid. Expected 0 or 1, received: $strict_deps"
    exit 1
fi

import_check_file="$SCRIPT_DIR/../python_tools/image_import_check.py"
if ! import_check_code=$(cat "$import_check_file" 2>/dev/null) || [ -z "$import_check_code" ]; then
    print_error "The import check script is missing: $import_check_file"
    exit 1
fi

dependency_check_failed=0
import_check_failed=0
framework_states=""

echo "Post-build checks:"

run_container_check \
    "Python starts correctly." \
    "Python could not be started inside the Docker image." \
    python --version || exit 1

if [ "$strict_deps" -eq 1 ]; then
    run_container_check \
        "Python packages are consistent." \
        "Python reported missing or incompatible package dependencies." \
        python -m pip check || exit 1
else
    pip_check_output=$(docker run --rm "$docker_tag" python -m pip check 2>&1)
    if [ $? -eq 0 ]; then
        echo "  [OK] Python packages are consistent."
    else
        dependency_check_failed=1
        echo "  [FAIL] Python reported missing or incompatible package dependencies."
        echo "         The image is NOT validated. The remaining checks still run for diagnostics."
        printf '%s\n' "$pip_check_output" | sed 's/^/         /'
    fi
fi

run_container_check \
    "Jupyter starts correctly." \
    "Jupyter could not be started inside the Docker image." \
    jupyter --version || exit 1

# Describes an exit status of 128 + N (a process killed by signal N).
describe_signal_exit() {
    local signal_number=$(( $1 - 128 ))
    case "$signal_number" in
        4) echo "illegal instruction (signal 4; for example a framework built for CPU features, such as AVX, that this computer lacks)" ;;
        6) echo "aborted (signal 6; a native library stopped the process)" ;;
        7) echo "bus error (signal 7)" ;;
        9) echo "killed (signal 9; often the system ran out of memory)" ;;
        11) echo "segmentation fault (signal 11; usually a broken or incompatible native library)" ;;
        *) echo "killed by signal $signal_number (exit status $1)" ;;
    esac
}

# Framework and notebook imports, on CPU, for every image (including GPU images
# tested on runners without a GPU). stdout carries the report; stderr (framework
# log noise, or the message of a crashed interpreter) is shown only on failure.
echo ""
import_stderr_file=$(mktemp 2>/dev/null || echo "/tmp/dl4me_import_check_$$.err")
import_output=$(docker run --rm -e TF_CPP_MIN_LOG_LEVEL=2 "$docker_tag" \
    python -c "$import_check_code" 2>"$import_stderr_file")
import_status=$?
# The checker names each import on stderr before running it, so a crash of the
# interpreter itself can be traced to the statement that caused it.
import_crashed_on=$(sed -n 's/^DL4ME_CHECKING: *//p' "$import_stderr_file" 2>/dev/null | tail -n 1)
import_stderr=$(grep -v '^DL4ME_CHECKING:' "$import_stderr_file" 2>/dev/null)
if printf '%s\n' "$import_stderr" | grep -q '^Fatal Python error'; then
    # faulthandler prints the innermost frame first: keep the start of its dump.
    import_stderr=$(printf '%s\n' "$import_stderr" | sed -n '/^Fatal Python error/,$p' | head -n 60)
else
    import_stderr=$(printf '%s\n' "$import_stderr" | tail -n 60)
fi
rm -f "$import_stderr_file"
framework_states=$(printf '%s\n' "$import_output" | sed -n 's/^DL4ME_FRAMEWORKS: *//p' | tail -n 1)
# Machine-readable lines are for callers that parse the report, not for people.
printf '%s\n' "$import_output" \
    | sed -e '/^DL4ME_FRAMEWORKS:/d' -e '/^DL4ME_IMPORT_REPORT:/d' -e 's/DL4ME_IMPORT_REPORT:.*$//' \
    | sed 's/^/  /'
if [ "$import_status" -ge 128 ]; then
    # 128 + N: the Python interpreter was killed by signal N, so no Python
    # exception (and no report) could be produced.
    echo "  [FAIL] The Python interpreter crashed: $(describe_signal_exit "$import_status")."
    if [ -n "$import_crashed_on" ]; then
        echo "         It crashed while running: $import_crashed_on"
    fi
    echo "         The Python stack of the crash (faulthandler) is in the error output below."
    # No report was printed: a framework whose own import crashed counts as
    # failed, so the GPU stage does not run it again.
    case "$import_crashed_on" in
        "import tensorflow") framework_states="tensorflow=failed" ;;
        "import torch") framework_states="torch=failed" ;;
    esac
fi
if [ "$import_status" -ne 0 ]; then
    if [ -n "$import_stderr" ]; then
        echo "  Error output:"
        printf '%s\n' "$import_stderr" | sed 's/^/         /'
    fi
    if [ "$strict_deps" -eq 1 ]; then
        print_error "A deep-learning framework or a notebook import failed, a package is missing, or plots do not work in Jupyter (exit status $import_status). See the report above."
        exit 1
    fi
    import_check_failed=1
    echo "  [FAIL] Framework or notebook imports failed, a package is missing, or plots do not work in Jupyter (exit status $import_status)."
    echo "         The image is NOT validated. The remaining checks still run for diagnostics."
else
    echo "  [OK] Framework and notebook imports work."
fi

# Prints the state the CPU import check reported for a framework module:
# ok, absent, missing, failed (empty when unknown).
framework_state() {
    printf '%s\n' "$framework_states" | tr ' ' '\n' | sed -n "s/^$1=//p" | head -n 1
}

# GPU framework checks are only relevant when the user requested GPU support.
if [ "$gpu_flag" -eq 1 ]; then
    echo ""
    echo "GPU checks:"

    # Layer 1: Docker -> GPU passthrough.
    gpu_output=$(docker run --rm --gpus all "$docker_tag" nvidia-smi 2>&1)
    gpu_status=$?
    if [ "$gpu_status" -ne 0 ]; then
        print_error \
            "GPU check failed (layer 1 of 3: Docker -> GPU passthrough). The Docker image is ready, but Docker could not give it access to the NVIDIA GPU." \
            "$gpu_output"
        explain_gpu_passthrough_failure
        exit 1
    fi
    echo "  [OK] Docker can access the NVIDIA GPU."

    # Highest CUDA version supported by the host driver, as reported by nvidia-smi.
    driver_cuda_version=$(printf '%s\n' "$gpu_output" | sed -n 's/.*CUDA Version: *\([0-9][0-9.]*\).*/\1/p' | head -n 1)

    # TensorFlow compatibility check.
    # Exit 10 means TensorFlow is not installed (decided with find_spec, without
    # importing it) and should be skipped. Exit 13 means it is installed but
    # cannot be imported: an error, never "not installed".
    # The script detects modern vs legacy TensorFlow APIs at runtime rather
    # than depending on a hard-coded TensorFlow version table.
    tensorflow_code=$(cat <<'PY'
import sys
import traceback

try:
    # If the import kills the interpreter (segmentation fault, illegal
    # instruction), still print the Python stack of the crash.
    import faulthandler
    faulthandler.enable(file=sys.stderr, all_threads=True)
except Exception:
    pass

try:
    import importlib.util
    if importlib.util.find_spec("tensorflow") is None:
        sys.exit(10)
except Exception:
    pass

try:
    import tensorflow as tf
except BaseException:
    print("TensorFlow is installed but could not be imported:")
    traceback.print_exc(file=sys.stdout)
    sys.exit(13)

print("TensorFlow version: %s" % getattr(tf, "__version__", "unknown"))

gpu_name = ""

# Modern TensorFlow GPU discovery.
try:
    config = getattr(tf, "config", None)
    list_devices = getattr(config, "list_physical_devices", None) if config is not None else None
    if list_devices is not None:
        gpus = list_devices("GPU")
        if gpus:
            gpu_name = "/GPU:0"
except Exception:
    pass

# Legacy-compatible fallback, also retained by newer TensorFlow releases.
if not gpu_name:
    try:
        test_api = getattr(tf, "test", None)
        get_gpu_name = getattr(test_api, "gpu_device_name", None) if test_api is not None else None
        if get_gpu_name is not None:
            gpu_name = get_gpu_name() or ""
    except Exception:
        pass

if not gpu_name:
    print("TensorFlow cannot detect a GPU.")
    sys.exit(11)

try:
    # Prevent modern TensorFlow from silently moving an explicitly requested
    # GPU operation to the CPU when GPU placement fails.
    config = getattr(tf, "config", None)
    set_soft = getattr(config, "set_soft_device_placement", None) if config is not None else None
    if set_soft is not None:
        try:
            set_soft(False)
        except Exception:
            pass

    with tf.device("/GPU:0"):
        a = tf.constant([[1.0, 2.0], [3.0, 4.0]])
        result = tf.matmul(a, a)

    executing_eagerly = getattr(tf, "executing_eagerly", None)
    is_eager = bool(executing_eagerly()) if executing_eagerly is not None else False

    if is_eager:
        # Materialize the result so the GPU operation is actually executed.
        to_numpy = getattr(result, "numpy", None)
        if to_numpy is not None:
            to_numpy()

        result_device = getattr(result, "device", "") or ""
        if result_device and "GPU" not in result_device.upper():
            raise RuntimeError("TensorFlow placed the test operation on %s instead of the GPU." % result_device)
    else:
        # TensorFlow 1.x / graph-mode execution.
        session_cls = getattr(tf, "Session", None)
        config_cls = getattr(tf, "ConfigProto", None)

        if session_cls is None or config_cls is None:
            compat = getattr(tf, "compat", None)
            v1 = getattr(compat, "v1", None) if compat is not None else None
            if session_cls is None and v1 is not None:
                session_cls = getattr(v1, "Session", None)
            if config_cls is None and v1 is not None:
                config_cls = getattr(v1, "ConfigProto", None)

        if session_cls is None or config_cls is None:
            raise RuntimeError("No compatible TensorFlow session API was found for graph-mode execution.")

        session_config = config_cls(allow_soft_placement=False)
        with session_cls(config=session_config) as sess:
            sess.run(result)

except Exception as exc:
    print("TensorFlow GPU computation failed:")
    print(exc)
    sys.exit(12)

print("TensorFlow GPU detected: %s" % gpu_name)
print("TensorFlow GPU computation succeeded.")
sys.exit(0)
PY
)

    case "$(framework_state tensorflow)" in
        failed|missing)
            # Already reported (and counted) by the import check above.
            tensorflow_output="TensorFlow GPU check not run: TensorFlow failed the import check above."
            tensorflow_status=14
            ;;
        *)
            tensorflow_output=$(docker run --rm --gpus all "$docker_tag" python -c "$tensorflow_code" 2>&1)
            tensorflow_status=$?
            ;;
    esac

    if [ "$tensorflow_status" -eq 10 ]; then
        echo "  [SKIP] TensorFlow is not installed."
    elif [ "$tensorflow_status" -eq 14 ]; then
        echo "  [FAIL] $tensorflow_output"
    elif [ "$tensorflow_status" -eq 13 ]; then
        print_error \
            "GPU check failed (layer 3 of 3: TensorFlow). TensorFlow is installed in the image but could not be imported." \
            "$tensorflow_output"
        exit 1
    elif [ "$tensorflow_status" -ne 0 ]; then
        # Distinguish missing/mismatched CUDA libraries (layer 2) from a
        # TensorFlow problem (layer 3).
        library_report=$(docker run --rm --gpus all -e DL4ME_DRIVER_CUDA="$driver_cuda_version" \
            "$docker_tag" python -c "$gpu_library_diagnostics_code" 2>&1)
        library_status=$?
        library_errors=$(printf '%s\n' "$tensorflow_output" | grep -E "Could not load dynamic library|Cannot dlopen" || true)
        if [ "$library_status" -eq 20 ]; then
            print_error \
                "GPU check failed (layer 2 of 3: CUDA/cuDNN libraries in the image). TensorFlow cannot use the GPU because of the CUDA/cuDNN versions in this image." \
                "$library_report${library_errors:+

TensorFlow reported:
$library_errors}"
        else
            print_error \
                "GPU check failed (layer 3 of 3: TensorFlow). Docker can reach the GPU and the CUDA/cuDNN libraries look consistent, but TensorFlow could not use the GPU." \
                "$tensorflow_output

Library report:
$library_report"
        fi
        exit 1
    else
        tensorflow_version=$(printf '%s\n' "$tensorflow_output" | grep -m1 '^TensorFlow version:' || true)
        if [ -n "$tensorflow_version" ]; then
            echo "  [OK] $tensorflow_version"
        fi
        echo "  [OK] TensorFlow can execute a GPU operation."
    fi

    # PyTorch compatibility check.
    # Uses long-standing CUDA APIs (.cuda(), torch.mm, cuda.is_available)
    # to remain compatible with a broad range of PyTorch versions.
    # Exit 10 = not installed (skip), 13 = installed but cannot be imported.
    pytorch_code=$(cat <<'PY'
import sys
import traceback

try:
    # If the import kills the interpreter (segmentation fault, illegal
    # instruction), still print the Python stack of the crash.
    import faulthandler
    faulthandler.enable(file=sys.stderr, all_threads=True)
except Exception:
    pass

try:
    import importlib.util
    if importlib.util.find_spec("torch") is None:
        sys.exit(10)
except Exception:
    pass

try:
    import torch
except BaseException:
    print("PyTorch is installed but could not be imported:")
    traceback.print_exc(file=sys.stdout)
    sys.exit(13)

print("PyTorch version: %s" % getattr(torch, "__version__", "unknown"))

try:
    if not torch.cuda.is_available():
        print("PyTorch reports that CUDA is unavailable.")
        sys.exit(11)

    a = torch.FloatTensor([[1.0, 2.0], [3.0, 4.0]]).cuda()
    result = torch.mm(a, a)

    synchronize = getattr(torch.cuda, "synchronize", None)
    if synchronize is not None:
        synchronize()

    get_device_name = getattr(torch.cuda, "get_device_name", None)
    if get_device_name is not None:
        try:
            print("PyTorch GPU: %s" % get_device_name(0))
        except Exception:
            pass

except Exception as exc:
    print("PyTorch GPU computation failed:")
    print(exc)
    sys.exit(12)

print("PyTorch GPU computation succeeded.")
sys.exit(0)
PY
)

    case "$(framework_state torch)" in
        failed|missing)
            # Already reported (and counted) by the import check above.
            pytorch_output="PyTorch GPU check not run: PyTorch failed the import check above."
            pytorch_status=14
            ;;
        *)
            pytorch_output=$(docker run --rm --gpus all "$docker_tag" python -c "$pytorch_code" 2>&1)
            pytorch_status=$?
            ;;
    esac

    if [ "$pytorch_status" -eq 10 ]; then
        echo "  [SKIP] PyTorch is not installed."
    elif [ "$pytorch_status" -eq 14 ]; then
        echo "  [FAIL] $pytorch_output"
    elif [ "$pytorch_status" -eq 13 ]; then
        print_error \
            "GPU check failed (layer 3 of 3: PyTorch). PyTorch is installed in the image but could not be imported." \
            "$pytorch_output"
        exit 1
    elif [ "$pytorch_status" -ne 0 ]; then
        # PyTorch wheels ship their own CUDA libraries, so a failure here is a
        # framework/driver compatibility problem (layer 3).
        print_error \
            "GPU check failed (layer 3 of 3: PyTorch). Docker can reach the GPU, but PyTorch could not use it. Host driver supports CUDA up to: ${driver_cuda_version:-unknown}." \
            "$pytorch_output"
        exit 1
    else
        pytorch_version=$(printf '%s\n' "$pytorch_output" | grep -m1 '^PyTorch version:' || true)
        pytorch_gpu=$(printf '%s\n' "$pytorch_output" | grep -m1 '^PyTorch GPU:' || true)
        if [ -n "$pytorch_version" ]; then
            echo "  [OK] $pytorch_version"
        fi
        if [ -n "$pytorch_gpu" ]; then
            echo "  [OK] $pytorch_gpu"
        fi
        echo "  [OK] PyTorch can execute a GPU operation."
    fi
fi

echo ""
not_validated_reasons=""
if [ "$dependency_check_failed" -eq 1 ]; then
    not_validated_reasons="package dependency check failed"
fi
if [ "$import_check_failed" -eq 1 ]; then
    not_validated_reasons="${not_validated_reasons:+$not_validated_reasons; }framework or notebook import check failed"
fi
if [ -n "$not_validated_reasons" ]; then
    if [ -n "${DL4ME_VALIDATION_REASONS_FILE:-}" ]; then
        printf '%s\n' "$not_validated_reasons" > "$DL4ME_VALIDATION_REASONS_FILE" 2>/dev/null || true
    fi
    echo "Post-build checks: NOT VALIDATED ($not_validated_reasons)"
    echo ""
    exit 3
fi
echo "Post-build checks: OK"
echo ""

exit 0
