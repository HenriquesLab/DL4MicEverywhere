# Framework and notebook import check. It runs INSIDE a DL4MicEverywhere image
# ("docker run --rm <image> python -c <this file's text> [notebook.ipynb ...]"),
# on CPU, so it also works on GitHub-hosted runners and on computers without an
# NVIDIA GPU. Images use Python 3.5 to 3.12: keep this file Python 3.5 compatible
# (no f-strings) and free of third-party imports.
#
# Used by .tools/bash_tools/post_build_test.sh (CI smoke tests and the launcher)
# and by .tools/python_tools/build_and_test_images.py (local image testing).
#
# 1. Every import statement of the notebook(s) in the image (default:
#    /home/*.ipynb), in notebook order, each one on its own so one failure does
#    not hide the next. Imports inside a try: block only warn. A module that
#    is not in the image only warns when the notebook still has its own
#    install/download commands (!pip install, !git clone, !wget ...), which are
#    expected to provide it at run time (this is not verified). Anything else
#    that fails is an error, reported with its traceback.
#    They run first, in one process, in the notebook's order, because the order
#    in which libraries load can decide whether they work: on x86_64,
#    TensorFlow 2.12 followed by PyTorch 2.0 crashes the interpreter, while
#    PyTorch first works. The pix2pix, CycleGAN, WGAN, DecoNoising and
#    Detectron2 notebooks load PyTorch first (directly, or through lpips or
#    detectron2), and a check that imported TensorFlow first failed them.
# 2. Deep-learning frameworks (TensorFlow, PyTorch). Whether a framework is
#    installed is decided with importlib.util.find_spec(), separately from
#    importing it, so an ImportError raised INSIDE an installed framework (a
#    broken dependency, a missing shared library) is a failure, never "not
#    installed". An absent framework is skipped, unless the notebook imports it
#    or the image's dependency lock lists it.
#    A framework the notebook loaded is already imported by then; any other
#    installed one is imported now.
# 3. Every package of the dependency lock stored in the image must be installed.
#    The imports alone cannot tell: fnet and MaskRCNN use their framework only
#    through scripts or downloaded code, and a missing package only warns in a
#    notebook with install commands. Images without a stored lock (older
#    releases) skip this.
# 4. A plot is drawn in a real Jupyter kernel (when matplotlib is installed).
#    A kernel makes matplotlib use Jupyter's inline backend, which the imports
#    above never load. With matplotlib-inline 0.2.2 they passed, but notebooks
#    failed when importing pyplot (matplotlib 3.5.0) or at the first plot (3.5.3).
#
# Output: readable [OK]/[SKIP]/[WARN]/[FAIL] lines, a "DL4ME_FRAMEWORKS:" line
# (name=ok|absent|failed) and a "DL4ME_IMPORT_REPORT:" JSON line.
# Exit status: 0 = no errors (warnings allowed), 1 = at least one error.
#
# An import can also kill the interpreter itself (a segmentation fault in a
# broken library, "Illegal instruction" for a framework built for CPU features
# the computer lacks). No Python exception is raised then, so faulthandler
# prints the Python stack of the crash to stderr, and every import is announced
# on stderr first ("DL4ME_CHECKING: ...") so the caller can name the statement
# that crashed. The exit status is then 128 + the signal number.

import ast
import glob
import json
import os
import re
import signal
import sys
import traceback

try:
    import faulthandler
    faulthandler.enable(file=sys.stderr, all_threads=True)
except Exception:  # pragma: no cover - Python >= 3.3 always has it
    pass

try:
    import importlib.util as importlib_util
except ImportError:  # pragma: no cover - every supported image has it
    importlib_util = None

# The environment a notebook's kernel gets: without the settings below, which are
# only for the imports of this process.
IMAGE_ENVIRONMENT = dict(os.environ)
os.environ.setdefault("MPLBACKEND", "Agg")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

MARKER = "DL4ME_IMPORT_REPORT:"
CHECKING_MARKER = "DL4ME_CHECKING:"
LOCK_FILE = os.environ.get("DL4ME_LOCK_FILE") or "/opt/dl4miceverywhere/requirements.lock.txt"
FRAMEWORKS = (("tensorflow", "TensorFlow"), ("torch", "PyTorch"))
# Distributions that provide each framework module.
FRAMEWORK_PACKAGES = {
    "tensorflow": ("tensorflow", "tensorflow-cpu", "tensorflow-cpu-aws", "tensorflow-gpu", "tensorflow-aarch64"),
    "torch": ("torch",),
}
FRAMEWORK_MODULES = set(module for module, _ in FRAMEWORKS)
TIME_LIMIT_SECONDS = 1200
KERNEL_TIME_LIMIT_SECONDS = 300
# Two cells, as in the notebooks: with matplotlib 2, Jupyter finishes setting up
# plots only after the cell that imports pyplot.
PLOT_CELLS = ("from matplotlib import pyplot as plt", "plt.plot([1, 2])\nplt.show()")

install_re = re.compile(
    r"(?:pip3?|conda|mamba)\s+install|git\s+clone|setup\.py\s+(?:install|develop)|\b(?:wget|curl)\s",
    re.I)
line_re = re.compile(r"^\s*((?:import|from)\s+[A-Za-z_][\w.]*.*)$")
ansi_colour_re = re.compile(r"\x1b\[[0-9;]*m")
locked_re = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")


def say(text=""):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def announce(statement):
    """Names the import about to run on stderr, in case it crashes the interpreter."""
    sys.stderr.write("%s %s\n" % (CHECKING_MARKER, statement))
    sys.stderr.flush()


def indented(text, prefix="         "):
    return "\n".join(prefix + line for line in text.rstrip().splitlines())


def is_installed(module):
    """True/False without importing the module itself."""
    if importlib_util is None:
        return True
    try:
        return importlib_util.find_spec(module) is not None
    except Exception:
        # find_spec() itself failed (for example a broken parent package): the
        # module is there in some form, so let the import report the problem.
        return True


def top_module(statement):
    return statement.split()[1].split(".")[0]


# --- Collect the notebook's import statements --------------------------------

def collect(nodes, found, optional=False):
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(("import " + alias.name, optional))
            continue
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                found.append(("from %s import %s" % (node.module, ", ".join(a.name for a in node.names)),
                              optional))
            continue
        if node.__class__.__name__ in ("Try", "TryExcept", "TryFinally", "TryStar"):
            collect(getattr(node, "body", []), found, True)
            for handler in getattr(node, "handlers", []):
                collect(handler.body, found, True)
            collect(getattr(node, "orelse", []), found, optional)
            collect(getattr(node, "finalbody", []), found, optional)
            continue
        for field in ("body", "orelse", "finalbody"):
            collect(getattr(node, field, []) or [], found, optional)


def notebook_imports(path):
    """Returns ([(statement, optional)], [install commands]) for one notebook."""
    with open(path, encoding="utf-8") as handle:
        notebook = json.load(handle)
    found = []
    install_commands = []
    for cell in notebook.get("cells", []):
        if cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(source)
        lines = []
        for line in source.splitlines():
            if line.lstrip().startswith(("!", "%")):
                if install_re.search(line) and "uninstall" not in line:
                    install_commands.append(line.strip())
            else:
                lines.append(line)
        code = "\n".join(lines)
        try:
            collect(ast.parse(code).body, found)
        except SyntaxError:
            # IPython-only syntax (for example "files = !ls"): fall back to lines.
            for line in code.splitlines():
                match = line_re.match(line)
                if match:
                    found.append((match.group(1).split("#")[0].strip(), False))
    return found, install_commands


# --- Packages of the image's dependency lock ----------------------------------

def normalized(name):
    """Distribution name as in PEP 503: Scikit_Image and scikit-image are the same."""
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_packages(path):
    """Returns {normalized name: "name==version"}, or None when the image has no lock."""
    if not os.path.isfile(path):
        return None
    packages = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            match = locked_re.match(line)
            if match:
                packages[normalized(match.group(1))] = "%s==%s" % match.groups()
    return packages


def installed_packages():
    """Normalized names of the installed distributions (None if they cannot be listed)."""
    try:
        try:
            from importlib import metadata
        except ImportError:  # Python < 3.8
            import pkg_resources
            return set(normalized(item.project_name) for item in pkg_resources.working_set)
        return set(normalized(item.metadata["Name"]) for item in metadata.distributions()
                   if item.metadata["Name"])
    except Exception:
        return None


def check_locked_packages(path):
    """Prints the result and returns (locked packages, missing packages)."""
    say("Packages of the dependency lock:")
    locked = locked_packages(path)
    if locked is None:
        say("  [SKIP] This image has no stored dependency lock (%s)." % path)
        return {}, []
    installed = installed_packages()
    if installed is None:
        say("  [WARN] The installed packages could not be listed, so they were not compared with the lock.")
        return locked, []
    missing = [locked[name] for name in sorted(locked) if name not in installed]
    if missing:
        say("  [FAIL] %d of %d locked packages are not installed: %s" % (
            len(missing), len(locked), ", ".join(missing)))
    else:
        say("  [OK] All %d locked packages are installed." % len(locked))
    return locked, missing


# --- Checks -------------------------------------------------------------------

def check_frameworks(required, locked=()):
    """Returns {module: {status, label, version, detail, traceback, required}}."""
    results = {}
    say("Deep-learning frameworks (import on CPU):")
    for module, label in FRAMEWORKS:
        in_lock = [locked[name] for name in FRAMEWORK_PACKAGES[module] if name in locked]
        entry = {"label": label, "status": "SKIP", "version": "", "detail": "",
                 "traceback": "", "required": module in required or bool(in_lock)}
        results[module] = entry
        if not is_installed(module):
            if module in required:
                entry["status"] = "FAIL"
                entry["detail"] = "%s is not installed, but the notebook imports it (%s)." % (
                    label, "; ".join(required[module]))
                say("  [FAIL] " + entry["detail"])
            elif in_lock:
                entry["status"] = "FAIL"
                entry["detail"] = "%s is not installed, but the dependency lock of this image lists it (%s)." % (
                    label, ", ".join(in_lock))
                say("  [FAIL] " + entry["detail"])
            else:
                entry["detail"] = "%s is not installed and the notebook does not import it." % label
                say("  [SKIP] " + entry["detail"])
            continue
        announce("import " + module)
        try:
            imported = __import__(module)
        except BaseException as exc:
            entry["status"] = "FAIL"
            entry["detail"] = "%s is installed but cannot be imported: %s: %s" % (
                label, exc.__class__.__name__, exc)
            entry["traceback"] = traceback.format_exc()
            say("  [FAIL] " + entry["detail"])
            say(indented(entry["traceback"]))
            continue
        entry["status"] = "OK"
        entry["version"] = str(getattr(imported, "__version__", "unknown"))
        entry["detail"] = "%s %s imports correctly." % (label, entry["version"])
        say("  [OK] " + entry["detail"])
    return results


def check_statements(statements, install_commands):
    results = []
    seen = set()
    for statement, optional in statements:
        if statement in seen:
            continue
        seen.add(statement)
        entry = {"statement": statement, "optional": optional, "runtime": False,
                 "ok": True, "error": "", "traceback": "", "classification": "ok"}
        announce(statement)
        try:
            exec(statement, {})
        except BaseException as exc:
            entry["ok"] = False
            entry["error"] = "%s: %s" % (exc.__class__.__name__, exc)
            entry["traceback"] = traceback.format_exc()
            module = top_module(statement)
            missing = (getattr(exc, "name", None) or "").split(".")[0]
            # Only the module itself being absent can be explained by install
            # commands kept in the notebook; a broken installed package cannot.
            # Not verified: the commands are never run here.
            runtime_candidate = (bool(install_commands) and not optional and
                                 isinstance(exc, ImportError) and module == missing and
                                 module != "google" and module not in FRAMEWORK_MODULES)
            entry["runtime"] = runtime_candidate
            entry["classification"] = ("optional" if optional else
                                       "runtime_candidate_unverified" if runtime_candidate else
                                       "required_missing_or_broken")
        results.append(entry)
    return results


def run_in_kernel(cells):
    """Runs cells in a new Jupyter kernel, up to the first error.

    Returns (the last reply, the MIME types displayed).
    """
    from jupyter_client.manager import start_new_kernel
    displayed = []

    def on_output(message):
        displayed.extend(message["content"].get("data", {}))

    manager, client = start_new_kernel(startup_timeout=KERNEL_TIME_LIMIT_SECONDS, env=dict(IMAGE_ENVIRONMENT))
    try:
        for code in cells:
            reply = client.execute_interactive(code, allow_stdin=False, output_hook=on_output,
                                               timeout=KERNEL_TIME_LIMIT_SECONDS)["content"]
            if reply["status"] != "ok":
                break
    finally:
        client.stop_channels()
        manager.shutdown_kernel(now=True)
    return reply, displayed


def check_plots():
    """Draws a plot as a notebook does. Returns {status, detail, traceback}."""
    entry = {"status": "SKIP", "detail": "matplotlib is not installed.", "traceback": ""}
    say("Plots in a Jupyter kernel:")
    if is_installed("matplotlib"):
        announce("from matplotlib import pyplot as plt (in a Jupyter kernel)")
        try:
            reply, displayed = run_in_kernel(PLOT_CELLS)
        except BaseException as exc:
            entry["status"] = "FAIL"
            entry["detail"] = "The Jupyter kernel did not start or did not answer: %s: %s" % (
                exc.__class__.__name__, exc)
            entry["traceback"] = traceback.format_exc()
        else:
            if reply["status"] != "ok":
                entry["status"] = "FAIL"
                entry["detail"] = "matplotlib does not work in a Jupyter kernel: %s: %s" % (
                    reply.get("ename"), reply.get("evalue"))
                entry["traceback"] = ansi_colour_re.sub("", "\n".join(reply.get("traceback") or []))
            elif "image/png" not in displayed:
                entry["status"] = "FAIL"
                entry["detail"] = "matplotlib imports in a Jupyter kernel, but plt.show() displayed no image."
            else:
                entry["status"] = "OK"
                entry["detail"] = "matplotlib draws a plot."
    say("  [%s] %s" % (entry["status"], entry["detail"]))
    if entry["traceback"]:
        say(indented(entry["traceback"]))
    return entry


def report_statements(path, results, install_commands):
    failed = [x for x in results if x["classification"] == "required_missing_or_broken"]
    warned = [x for x in results if not x["ok"] and x not in failed]
    say("Notebook imports (%s):" % path)
    say("  [OK] %d of %d import statements work." % (len(results) - len(failed) - len(warned), len(results)))
    for item in warned:
        if item["optional"]:
            say("  [WARN] `%s` failed inside a try: block (optional): %s" % (item["statement"], item["error"]))
        else:
            say("  [WARN] `%s` is not in the image: %s" % (item["statement"], item["error"]))
            say("         The notebook's own install/download commands are expected to provide it at run")
            say("         time (not verified): %s" % "; ".join(install_commands[:3]))
    for item in failed:
        say("  [FAIL] `%s`: %s" % (item["statement"], item["error"]))
        say(indented(item["traceback"]))


class CheckTimeout(Exception):
    pass


def on_timeout(signum, frame):
    raise CheckTimeout("the import did not finish within %d seconds" % TIME_LIMIT_SECONDS)


def main(argv):
    # A hanging import must not block CI or the launcher forever: the import
    # running at that moment fails with CheckTimeout and the report continues.
    if hasattr(signal, "alarm"):
        signal.signal(signal.SIGALRM, on_timeout)
        signal.alarm(TIME_LIMIT_SECONDS)

    paths = argv or sorted(glob.glob("/home/*.ipynb"))
    report = {"frameworks": {}, "imports": [], "install_commands": [], "notebooks": [], "errors": [],
              "missing_packages": [], "plots": {}}

    statements = []
    for path in paths:
        try:
            found, commands = notebook_imports(path)
        except Exception as exc:
            report["errors"].append("Cannot read the notebook %s: %s: %s" % (path, exc.__class__.__name__, exc))
            continue
        report["notebooks"].append(path)
        statements.append((path, found, commands))
        report["install_commands"].extend(commands)

    required = {}
    for _, found, _ in statements:
        for statement, optional in found:
            module = top_module(statement)
            if module in FRAMEWORK_MODULES and not optional:
                required.setdefault(module, []).append(statement)

    # The notebook's imports first, in its order (see 1. at the top), then the
    # frameworks.
    for path, found, commands in statements:
        results = check_statements(found, commands)
        report["imports"].extend(results)
        report_statements(path, results, commands)
        say("")

    locked, report["missing_packages"] = check_locked_packages(LOCK_FILE)
    say("")
    report["frameworks"] = check_frameworks(required, locked)
    say("")
    report["plots"] = check_plots()

    if not paths:
        report["errors"].append("No notebook (*.ipynb) was found in /home, so its imports cannot be checked.")
    for error in report["errors"]:
        say("")
        say("  [FAIL] " + error)

    # ok = imports; absent = not installed (skipped); missing = not installed but
    # the notebook or the lock needs it; failed = installed but cannot be imported.
    states = []
    for module, _ in FRAMEWORKS:
        entry = report["frameworks"][module]
        if entry["status"] == "OK":
            state = "ok"
        elif entry["status"] == "SKIP":
            state = "absent"
        else:
            state = "failed" if entry["traceback"] else "missing"
        states.append("%s=%s" % (module, state))
    say("")
    say("DL4ME_FRAMEWORKS: " + " ".join(states))
    say("\n" + MARKER + json.dumps(report))

    failed = (report["errors"] or report["missing_packages"] or report["plots"]["status"] == "FAIL" or
              any(x["status"] == "FAIL" for x in report["frameworks"].values()) or
              any(x["classification"] == "required_missing_or_broken" for x in report["imports"]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
