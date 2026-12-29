"""Framework and notebook imports are validated on CPU, and a broken install is
never mistaken for an absent one.

Covers:
* image_import_check.py (runs inside images; tested here with fake packages):
  absent optional frameworks are skipped, a framework the notebook needs but is
  missing fails, an installed framework or notebook package that fails to
  import (ImportError or a loader error) fails with its traceback;
* the StarDist images: their converted notebook imports StarDist and TensorFlow,
  so the CPU smoke test exercises that import path;
* post_build_test.sh: the import check runs for every image (gpu_flag=0 too),
  its failures are NOT VALIDATED (diagnose) or fatal (strict), and frameworks
  that import still reach the GPU device/execution checks;
* matplotlib must draw a plot in a Jupyter kernel (tested here with a fake
  jupyter_client): 11 images of 2.3.2 passed every other check, but could not
  plot because their matplotlib-inline did not work with their matplotlib;
* the GPU snippets: an installed framework that fails to import is an error;
* an import that crashes the interpreter (segmentation fault, illegal
  instruction) still fails with the Python stack of the crash (faulthandler)
  and the statement that caused it;
* validate_image.sh: import failures follow the PR #67 launch rules.
"""

from pathlib import Path
import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
import unittest.mock

REPO_ROOT = Path(__file__).resolve().parents[3]
PYTHON_TOOLS = REPO_ROOT / ".tools" / "python_tools"
CHECKER = PYTHON_TOOLS / "image_import_check.py"
POST_BUILD = REPO_ROOT / ".tools" / "bash_tools" / "post_build_test.sh"
VALIDATE = REPO_ROOT / ".tools" / "bash_tools" / "validate_image.sh"
MARKER = "DL4ME_IMPORT_REPORT:"
ON_LINUX = sys.platform.startswith("linux")

spec = importlib.util.spec_from_file_location("image_import_check", CHECKER)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

spec = importlib.util.spec_from_file_location("build_and_test_images", PYTHON_TOOLS / "build_and_test_images.py")
images = importlib.util.module_from_spec(spec)
spec.loader.exec_module(images)

HOST_HAS_FRAMEWORK = {name: importlib.util.find_spec(name) is not None for name in ("tensorflow", "torch")}

BROKEN_TF = "raise ImportError('libtensorflow_framework.so.2: undefined symbol: dl4me_fake_symbol')\n"
LOADER_ERROR_TORCH = "raise OSError('libcudart.so.12: cannot open shared object file: No such file or directory')\n"
# A real segmentation fault in native code, as a broken framework library causes.
CRASHING_TF = "import ctypes\nctypes.string_at(0)\n"
# As on x86_64 with TensorFlow 2.12 and PyTorch 2.0 in one process: PyTorch
# works when imported first and fails after TensorFlow (there, a segfault).
TORCH_FAILS_AFTER_TF = ("import sys\n"
                        "if 'tensorflow' in sys.modules:\n"
                        "    raise ImportError('dl4me: torch imported after tensorflow')\n"
                        "__version__ = '2.0.1'\n")
TF_AND_TORCH_THAT_CONFLICT = {"tensorflow": "__version__ = '2.12.0'\n", "torch": TORCH_FAILS_AFTER_TF}


# Stands in for jupyter_client: "runs" each cell by calling the test's cell(),
# with the code and the environment the kernel would get.
FAKE_JUPYTER_CLIENT = """\
import json, os, sys

CELLS = []

def show(*mime_types):
    return {"content": {"data": dict.fromkeys(mime_types, "")}}

%s

class Client:
    def __init__(self, env):
        self.env = env

    def execute_interactive(self, code, allow_stdin, output_hook, timeout):
        CELLS.append(code)
        output_hook({"content": {"name": "stdout", "text": "stream output has no data"}})
        return {"content": cell(code, self.env, output_hook)}

    def stop_channels(self):
        sys.stderr.write("CELLS RUN: " + json.dumps(CELLS) + "\\n")

class Manager:
    def shutdown_kernel(self, now):
        sys.stderr.write("KERNEL STOPPED\\n")

def start_new_kernel(startup_timeout, env):
    return Manager(), Client(env)
"""
PLOT_WORKS = """\
def cell(code, env, output_hook):
    if "show()" in code:
        output_hook(show("image/png", "text/plain"))
    return {"status": "ok"}
"""


def kernel(cell):
    return {"matplotlib": "", "matplotlib.pyplot": "", "jupyter_client": "",
            "jupyter_client.manager": FAKE_JUPYTER_CLIENT % cell}


def notebook(*cells):
    return {"cells": [{"cell_type": "code", "source": source} for source in cells], "nbformat": 4}


def run_code(code, args=(), packages=None, lock=None, installed=()):
    """Runs in-image code with fake packages {dotted.name: source}; returns (result, report).

    `lock` is the text of the image's dependency lock (None: an image without
    one) and `installed` lists the names of the installed distributions.
    """
    with tempfile.TemporaryDirectory() as tmp:
        lock_file = Path(tmp) / "requirements.lock.txt"
        if lock is not None:
            lock_file.write_text(lock, encoding="utf-8")
        for name in installed:
            folder = Path(tmp) / (name.replace("-", "_") + "-1.0.dist-info")
            folder.mkdir()
            (folder / "METADATA").write_text("Metadata-Version: 2.1\nName: %s\nVersion: 1.0\n" % name, encoding="utf-8")
        for name, source in (packages or {}).items():
            folder = Path(tmp).joinpath(*name.split("."))
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "__init__.py").write_text(source, encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=tmp, DL4ME_LOCK_FILE=str(lock_file))
        result = subprocess.run([sys.executable, "-c", code, *args], text=True,
                                capture_output=True, check=False, env=env)
    report = None
    for line in reversed(result.stdout.splitlines()):
        if MARKER in line:
            report = json.loads(line.split(MARKER, 1)[1])
            break
    return result, report


class ImageImportCheckTests(unittest.TestCase):
    def check(self, nb, packages=None, **lock):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notebook.ipynb"
            path.write_text(json.dumps(nb), encoding="utf-8")
            result, report = run_code(CHECKER.read_text(encoding="utf-8"), [str(path)], packages, **lock)
        self.assertIsNotNone(report, result.stdout + result.stderr)
        return result, report

    def statement(self, report, text):
        return next(x for x in report["imports"] if x["statement"] == text)

    @unittest.skipIf(any(HOST_HAS_FRAMEWORK.values()), "TensorFlow/PyTorch installed on the test host")
    def test_absent_optional_frameworks_are_skipped(self):
        result, report = self.check(notebook("import json\n"))
        self.assertEqual(result.returncode, 0, result.stdout)
        for module in ("tensorflow", "torch"):
            self.assertEqual(report["frameworks"][module]["status"], "SKIP")
        self.assertIn("[SKIP] TensorFlow is not installed", result.stdout)
        self.assertIn("DL4ME_FRAMEWORKS: tensorflow=absent torch=absent", result.stdout)

    @unittest.skipIf(HOST_HAS_FRAMEWORK["tensorflow"], "TensorFlow installed on the test host")
    def test_missing_required_framework_fails(self):
        # Even with install commands in the notebook: a framework is never a
        # "provided at run time" module.
        result, report = self.check(notebook("!pip install something\n", "import tensorflow as tf\n"))
        self.assertEqual(result.returncode, 1, result.stdout)
        tensorflow = report["frameworks"]["tensorflow"]
        self.assertEqual(tensorflow["status"], "FAIL")
        self.assertTrue(tensorflow["required"])
        self.assertIn("not installed, but the notebook imports it", tensorflow["detail"])
        self.assertEqual(self.statement(report, "import tensorflow")["classification"],
                         "required_missing_or_broken")
        self.assertIn("tensorflow=missing", result.stdout)

    def test_installed_framework_raising_import_error_fails_with_traceback(self):
        # The notebook does not even import it: an installed framework must import.
        result, report = self.check(notebook("import json\n"), {"tensorflow": BROKEN_TF})
        self.assertEqual(result.returncode, 1, result.stdout)
        tensorflow = report["frameworks"]["tensorflow"]
        self.assertEqual(tensorflow["status"], "FAIL")
        self.assertIn("installed but cannot be imported", tensorflow["detail"])
        self.assertIn("Traceback (most recent call last)", tensorflow["traceback"])
        self.assertIn("dl4me_fake_symbol", tensorflow["traceback"])
        self.assertIn("tensorflow", tensorflow["traceback"])  # points at the package's file
        self.assertIn("dl4me_fake_symbol", result.stdout)   # traceback is shown to people too
        self.assertIn("tensorflow=failed", result.stdout)
        self.assertNotIn("[SKIP] TensorFlow", result.stdout)

    def test_installed_framework_with_loader_error_fails(self):
        result, report = self.check(notebook("import torch\n"), {"torch": LOADER_ERROR_TORCH})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(report["frameworks"]["torch"]["status"], "FAIL")
        self.assertIn("OSError", report["frameworks"]["torch"]["detail"])
        self.assertIn("libcudart.so.12", report["frameworks"]["torch"]["traceback"])
        self.assertEqual(self.statement(report, "import torch")["classification"],
                         "required_missing_or_broken")

    def test_working_frameworks_pass_and_report_versions(self):
        result, report = self.check(
            notebook("import tensorflow as tf\nimport torch\n"),
            {"tensorflow": "__version__ = '2.19.0'\n", "torch": "__version__ = '2.5.1'\n"})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(report["frameworks"]["tensorflow"]["version"], "2.19.0")
        self.assertIn("[OK] PyTorch 2.5.1 imports correctly.", result.stdout)
        self.assertIn("DL4ME_FRAMEWORKS: tensorflow=ok torch=ok", result.stdout)

    def test_frameworks_load_in_the_notebook_order(self):
        # CycleGAN, WGAN and DecoNoising import PyTorch before TensorFlow; a
        # check that imported TensorFlow first failed their working images.
        result, report = self.check(
            notebook("import torch\n", "import json\nimport tensorflow as tf\n"),
            TF_AND_TORCH_THAT_CONFLICT)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(report["frameworks"]["torch"]["status"], "OK")
        self.assertEqual(report["frameworks"]["tensorflow"]["status"], "OK")
        self.assertIn("DL4ME_FRAMEWORKS: tensorflow=ok torch=ok", result.stdout)

    def test_frameworks_loaded_through_another_package_keep_the_notebook_order(self):
        # pix2pix loads PyTorch through lpips, Detectron2 through detectron2,
        # both before their first `import tensorflow`.
        packages = dict(TF_AND_TORCH_THAT_CONFLICT, lpips="import torch\n")
        result, report = self.check(notebook("import lpips\n", "import tensorflow as tf\n"), packages)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(report["frameworks"]["torch"]["status"], "OK")
        self.assertTrue(self.statement(report, "import lpips")["ok"])

    def test_an_order_that_breaks_in_the_notebook_still_fails(self):
        result, report = self.check(notebook("import tensorflow as tf\nimport torch\n"),
                                    TF_AND_TORCH_THAT_CONFLICT)
        self.assertEqual(result.returncode, 1, result.stdout)
        torch = self.statement(report, "import torch")
        self.assertEqual(torch["classification"], "required_missing_or_broken")
        self.assertIn("torch imported after tensorflow", torch["error"])
        self.assertEqual(report["frameworks"]["torch"]["status"], "FAIL")

    def test_broken_stardist_import_fails_on_cpu_with_traceback(self):
        packages = {
            "tensorflow": "__version__ = '2.19.0'\n",
            "stardist": "",
            "stardist.models": "from dl4me_missing_numba_binary import jit\n",
        }
        result, report = self.check(
            notebook("import tensorflow\nfrom stardist.models import Config2D, StarDist2D\n"), packages)
        self.assertEqual(result.returncode, 1, result.stdout)
        failed = self.statement(report, "from stardist.models import Config2D, StarDist2D")
        self.assertEqual(failed["classification"], "required_missing_or_broken")
        self.assertIn("dl4me_missing_numba_binary", failed["traceback"])
        self.assertIn("[FAIL] `from stardist.models import Config2D, StarDist2D`", result.stdout)

    def test_module_provided_by_kept_install_commands_only_warns(self):
        result, report = self.check(notebook(
            "!git clone https://github.com/juglab/DecoNoising\n",
            "from deconoising_like_missing import training\n"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.statement(report, "from deconoising_like_missing import training")["classification"],
                         "runtime_candidate_unverified")
        self.assertIn("[WARN]", result.stdout)

    def test_missing_module_without_install_commands_fails(self):
        result, _ = self.check(notebook("import dl4me_package_left_out_of_requirements\n"))
        self.assertEqual(result.returncode, 1, result.stdout)

    @unittest.skipIf(HOST_HAS_FRAMEWORK["torch"], "PyTorch installed on the test host")
    def test_missing_framework_that_only_the_lock_mentions_fails(self):
        # fnet runs PyTorch through "!python train_model.py", so its notebook
        # never imports it.
        result, report = self.check(notebook("!python train_model.py\n", "import json\n"),
                                    lock="dl4me-fake-numpy==1.0 \\\n    --hash=sha256:00\ntorch==1.0 \\\n    --hash=sha256:11\n",
                                    installed=["dl4me-fake-numpy"])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(report["missing_packages"], ["torch==1.0"])
        self.assertEqual(report["frameworks"]["torch"]["status"], "FAIL")
        self.assertIn("the dependency lock of this image lists it (torch==1.0)", result.stdout)
        self.assertIn("torch=missing", result.stdout)

    def test_missing_locked_package_fails_even_with_install_commands(self):
        # DFCAN keeps a "!git clone", so a missing scikit-image only warned.
        result, report = self.check(
            notebook("!git clone https://example.org/x\n", "import dl4me_fake_skimage\n"),
            lock="Dl4me_Fake.Scikit-Image==0.22.0 \\\n    --hash=sha256:00\ndl4me-other[array]==2.0\n",
            installed=["dl4me-other"])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(report["missing_packages"], ["Dl4me_Fake.Scikit-Image==0.22.0"])
        self.assertIn("[FAIL] 1 of 2 locked packages are not installed: Dl4me_Fake.Scikit-Image==0.22.0", result.stdout)

    def test_complete_images_and_images_without_a_lock_pass(self):
        lock = "# comment==1\nDl4me_Fake.One==1.0 \\\n    --hash=sha256:00\n"
        result, _ = self.check(notebook("import json\n"), lock=lock, installed=["dl4me-fake-one"])
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("[OK] All 1 locked packages are installed.", result.stdout)
        result, report = self.check(notebook("import json\n"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("[SKIP] This image has no stored dependency lock", result.stdout)
        self.assertEqual(report["missing_packages"], [])

    def test_the_checker_reads_the_lock_where_the_images_store_it(self):
        for dockerfile in sorted((REPO_ROOT / "docker").glob("Dockerfile*")):
            self.assertRegex(dockerfile.read_text(encoding="utf-8"),
                             r"COPY --from=\S+ \S+ /opt/dl4miceverywhere/requirements\.lock\.txt", dockerfile.name)
        self.assertIn('"/opt/dl4miceverywhere/requirements.lock.txt"', CHECKER.read_text(encoding="utf-8"))

    def test_every_lock_line_is_understood(self):
        for path in sorted(REPO_ROOT.glob("notebooks/*/*/requirements*.lock.txt")):
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if re.match(r"[^\s#]", line)]
            self.assertTrue(lines, path)
            self.assertEqual(len(checker.locked_packages(str(path))), len(lines), path)

    def test_all_failures_are_reported_not_only_the_first(self):
        result, report = self.check(notebook("import dl4me_missing_one\nimport dl4me_missing_two\nimport json\n"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual([x["ok"] for x in report["imports"]], [False, False, True])

    def test_no_notebook_in_the_image_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, report = run_code(CHECKER.read_text(encoding="utf-8"), [str(Path(tmp) / "absent.ipynb")])
        self.assertEqual(result.returncode, 1)
        self.assertTrue(report["errors"])

    @unittest.skipUnless(ON_LINUX, "faulthandler's signal dump is tested with Linux signals")
    def test_interpreter_crash_still_shows_the_python_stack_and_the_statement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notebook.ipynb"
            path.write_text(json.dumps(notebook("import json\n")), encoding="utf-8")
            result, report = run_code(CHECKER.read_text(encoding="utf-8"), [str(path)],
                                      {"tensorflow": CRASHING_TF})
        self.assertIsNone(report)                       # the interpreter died
        self.assertEqual(result.returncode, -11)        # killed by SIGSEGV (139 in Docker)
        self.assertIn("Fatal Python error: Segmentation fault", result.stderr)
        self.assertRegex(result.stderr, r'File ".*tensorflow[/\\]__init__\.py", line 2')
        self.assertIn("DL4ME_CHECKING: import tensorflow", result.stderr)

    def test_checker_parses_on_legacy_python(self):
        # Images go back to Python 3.5/3.6.
        ast.parse(CHECKER.read_text(encoding="utf-8"), feature_version=(3, 5))
        self.assertNotRegex(CHECKER.read_text(encoding="utf-8"), r"\bf\"|\bf'")

    def test_local_test_tool_uses_the_same_checker(self):
        self.assertEqual(images.IMPORT_CODE, CHECKER.read_text(encoding="utf-8"))
        self.assertEqual(images.IMPORT_MARKER, checker.MARKER)


class StarDistImportPathTests(unittest.TestCase):
    """The StarDist smoke tests must exercise StarDist's own import path."""

    def converted_imports(self, folder, notebook_name):
        import yaml
        folder = REPO_ROOT / "notebooks" / "ZeroCostDL4Mic_notebooks" / folder
        config = yaml.safe_load((folder / "configuration.yaml").read_text(encoding="utf-8"))
        sections = str(config["config"]["dl4miceverywhere"].get("sections_to_remove") or "").split()
        source = folder / notebook_name
        try:
            import nbformat  # noqa: F401  (needed by the converter)
        except ImportError:
            # Without the converter, check the notebook before conversion.
            return [s for s, optional in checker.notebook_imports(str(source))[0] if not optional]
        sys.path.insert(0, str(REPO_ROOT / ".tools" / "notebook_autoconversion"))
        try:
            from transform import transform_nb
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            converted = Path(tmp) / notebook_name
            transform_nb(str(source), str(converted), remove_sections=sections)
            return [s for s, optional in checker.notebook_imports(str(converted))[0] if not optional]

    def test_stardist_notebooks_import_stardist_and_tensorflow(self):
        for folder, notebook_name, model in (
                ("StarDist_2D_DL4Mic", "StarDist_2D_ZeroCostDL4Mic.ipynb", "StarDist2D"),
                ("StarDist_3D_DL4Mic", "StarDist_3D_ZeroCostDL4Mic.ipynb", "StarDist3D")):
            with self.subTest(notebook=folder):
                statements = self.converted_imports(folder, notebook_name)
                self.assertIn("import tensorflow", statements)
                self.assertTrue(any(s.startswith("from stardist.models import") and model in s
                                    for s in statements), statements)


class JupyterPlotTests(unittest.TestCase):
    """image_import_check.py draws a plot in a Jupyter kernel."""

    def check(self, packages, **env):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notebook.ipynb"
            path.write_text(json.dumps(notebook("import json\n")), encoding="utf-8")
            with unittest.mock.patch.dict(os.environ, env):
                result, report = run_code(CHECKER.read_text(encoding="utf-8"), [str(path)], packages)
        self.assertIsNotNone(report, result.stdout + result.stderr)
        return result, report["plots"]

    def test_plot_drawn_in_a_kernel_passes(self):
        result, plots = self.check(kernel(PLOT_WORKS))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(plots["status"], "OK")
        self.assertIn("KERNEL STOPPED", result.stderr)

    def test_pyplot_is_imported_in_a_cell_before_the_plot(self):
        # With matplotlib 2 and ipykernel 5 (FRUNet-Exosomes) the inline backend is
        # ready only after the cell that imports pyplot, so one cell shows no image.
        result, _ = self.check(kernel(PLOT_WORKS))
        cells = json.loads(re.search(r"^CELLS RUN: (.*)$", result.stderr, re.M).group(1))
        self.assertEqual(cells[0], "from matplotlib import pyplot as plt")
        self.assertIn("plt.show()", cells[1])

    def test_backend_that_does_not_work_with_matplotlib_fails(self):
        result, plots = self.check(kernel("""\
def cell(code, env, output_hook):
    return {"status": "error", "ename": "AttributeError",
            "evalue": "'RcParams' object has no attribute '_get'",
            "traceback": ["\\x1b[0;31mAttributeError\\x1b[0m: raised in backend_inline.py"]}
"""))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(plots["status"], "FAIL")
        self.assertIn("[FAIL] matplotlib does not work in a Jupyter kernel: AttributeError: "
                      "'RcParams' object has no attribute '_get'", result.stdout)
        self.assertIn("AttributeError: raised in backend_inline.py", result.stdout)  # without colour codes
        self.assertIn("KERNEL STOPPED", result.stderr)

    def test_plot_that_shows_no_image_fails(self):
        result, plots = self.check(kernel("""\
def cell(code, env, output_hook):
    output_hook(show("text/plain"))
    return {"status": "ok"}
"""))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("displayed no image", plots["detail"])

    def test_kernel_that_does_not_answer_fails(self):
        result, plots = self.check(kernel("""\
def cell(code, env, output_hook):
    raise TimeoutError("Timeout waiting for output")
"""))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("did not start or did not answer: TimeoutError", plots["detail"])
        self.assertIn("KERNEL STOPPED", result.stderr)

    def test_kernel_chooses_its_own_backend(self):
        # The checker uses the Agg backend for its own imports. A kernel that got
        # it too would never load the inline backend.
        report_backend = """\
def cell(code, env, output_hook):
    return {"status": "error", "ename": "Backend", "evalue": env.get("MPLBACKEND", "not set")}
"""
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("MPLBACKEND", None)
            _, plots = self.check(kernel(report_backend))
        self.assertIn("Backend: not set", plots["detail"])
        # A backend set by the image itself is what its notebooks get.
        _, plots = self.check(kernel(report_backend), MPLBACKEND="module://image_backend")
        self.assertIn("Backend: module://image_backend", plots["detail"])

    @unittest.skipIf(importlib.util.find_spec("matplotlib"), "matplotlib installed on the test host")
    def test_images_without_matplotlib_are_skipped(self):
        result, plots = self.check({})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(plots["status"], "SKIP")
        self.assertIn("[SKIP] matplotlib is not installed.", result.stdout)


def gpu_snippet(variable):
    text = POST_BUILD.read_text(encoding="utf-8")
    match = re.search(variable + r"=\$\(cat <<'PY'\n(.*?)\nPY\n\)", text, re.S)
    return match.group(1)


class GpuSnippetTests(unittest.TestCase):
    """post_build_test.sh GPU snippets: absent = skip (10), broken = error (13)."""

    def test_absent_frameworks_are_skipped(self):
        for variable, module in (("tensorflow_code", "tensorflow"), ("pytorch_code", "torch")):
            if HOST_HAS_FRAMEWORK[module]:
                continue
            with self.subTest(module=module):
                result, _ = run_code(gpu_snippet(variable))
                self.assertEqual(result.returncode, 10, result.stdout + result.stderr)

    def test_installed_frameworks_that_fail_to_import_are_errors(self):
        for variable, module, source in (("tensorflow_code", "tensorflow", BROKEN_TF),
                                         ("pytorch_code", "torch", LOADER_ERROR_TORCH)):
            with self.subTest(module=module):
                result, _ = run_code(gpu_snippet(variable), packages={module: source})
                self.assertEqual(result.returncode, 13, result.stdout + result.stderr)
                self.assertIn("installed but could not be imported", result.stdout)
                self.assertIn("Traceback (most recent call last)", result.stdout)

    @unittest.skipUnless(ON_LINUX, "faulthandler's signal dump is tested with Linux signals")
    def test_crashing_framework_import_shows_the_python_stack(self):
        for variable, module in (("tensorflow_code", "tensorflow"), ("pytorch_code", "torch")):
            with self.subTest(module=module):
                result, _ = run_code(gpu_snippet(variable), packages={module: CRASHING_TF})
                self.assertEqual(result.returncode, -11)
                self.assertIn("Fatal Python error: Segmentation fault", result.stderr)
                self.assertIn(module, result.stderr)
        result, _ = run_code(images.GPU_CODE, packages={"tensorflow": CRASHING_TF})
        self.assertIn("Fatal Python error: Segmentation fault", result.stderr)

    def test_local_tool_gpu_check_no_longer_skips_broken_frameworks(self):
        result, _ = run_code(images.GPU_CODE, packages={"tensorflow": BROKEN_TF, "torch": LOADER_ERROR_TORCH})
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout.split(images.GPU_MARKER, 1)[1])
        self.assertEqual(report["frameworks"]["tensorflow"]["status"], "FAIL")
        self.assertEqual(report["frameworks"]["pytorch"]["status"], "FAIL")


# Fake docker for post_build_test.sh. The import check answers with
# $FAKE_IMPORT_STATUS and reports $FAKE_FRAMEWORKS; GPU snippets answer with
# $FAKE_TF_GPU / $FAKE_TORCH_GPU.
FAKE_DOCKER = """\
echo "$*" >> "$FAKE_LOG"
case "$*" in
    *DL4ME_IMPORT_REPORT*)
        if [ -n "${FAKE_IMPORT_CRASH:-}" ]; then
            # The interpreter dies while importing $FAKE_CRASH_ON: no report,
            # only the announcements and faulthandler's dump on stderr.
            echo "Deep-learning frameworks (import on CPU):"
            echo "DL4ME_CHECKING: import json" >&2
            echo "DL4ME_CHECKING: ${FAKE_CRASH_ON:-import tensorflow}" >&2
            echo "Fatal Python error: Segmentation fault" >&2
            echo "" >&2
            echo "Current thread 0x00007f00 (most recent call first):" >&2
            echo '  File "/usr/local/lib/python3.11/site-packages/tensorflow/innermost_frame.py", line 7 in load' >&2
            i=0
            while [ "$i" -lt 100 ]; do echo '  File "<frozen importlib._bootstrap>", line 241 in _call' >&2; i=$((i + 1)); done
            exit "$FAKE_IMPORT_CRASH"
        fi
        echo "Deep-learning frameworks (import on CPU):"
        if [ "${FAKE_IMPORT_STATUS:-0}" -ne 0 ]; then
            echo "  [FAIL] TensorFlow is installed but cannot be imported: ImportError: undefined symbol"
            echo "         Traceback (most recent call last):"
            echo "fatal loader message" >&2
        fi
        echo "DL4ME_FRAMEWORKS: ${FAKE_FRAMEWORKS:-tensorflow=ok torch=absent}"
        echo 'DL4ME_IMPORT_REPORT:{"imports": []}'
        exit "${FAKE_IMPORT_STATUS:-0}"
        ;;
    *nvidia-smi*) echo "| NVIDIA-SMI 550.0   Driver Version: 550.0   CUDA Version: 12.4 |" ;;
    *'find_spec("tensorflow")'*)
        echo "TensorFlow version: 2.19.0"
        exit "${FAKE_TF_GPU:-0}"
        ;;
    *'find_spec("torch")'*) exit "${FAKE_TORCH_GPU:-10}" ;;
    *) echo "fake output" ;;
esac
exit 0
"""


class FakeDocker:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.log = self.path / "calls.log"
        self.log.write_text("", encoding="utf-8")
        script = self.path / "docker"
        script.write_text("#!/bin/sh\n" + FAKE_DOCKER, encoding="utf-8", newline="\n")
        script.chmod(0o755)

    def env(self, **extra):
        env = os.environ.copy()
        env["PATH"] = "%s:%s" % (self.path, env["PATH"])
        env["FAKE_LOG"] = str(self.log)
        env.update({key: str(value) for key, value in extra.items()})
        return env

    def calls(self):
        return self.log.read_text(encoding="utf-8")


@unittest.skipUnless(ON_LINUX, "Runtime checks use Linux bash semantics")
class PostBuildImportCheckTests(unittest.TestCase):
    def setUp(self):
        self.docker = FakeDocker()

    def tearDown(self):
        self.docker.tmp.cleanup()

    def run_check(self, gpu=0, strict=0, **fake):
        reasons = self.docker.path / "reasons.txt"
        result = subprocess.run(
            ["bash", str(POST_BUILD), "demo:tag", str(gpu), str(strict)], text=True, capture_output=True,
            env=self.docker.env(DL4ME_VALIDATION_REASONS_FILE=reasons, **fake), check=False)
        self.reasons = reasons.read_text(encoding="utf-8").strip() if reasons.exists() else ""
        return result

    def test_cpu_smoke_test_runs_the_import_check(self):
        result = self.run_check(gpu=0)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("DL4ME_IMPORT_REPORT", self.docker.calls())
        self.assertNotIn("--gpus", self.docker.calls())
        self.assertIn("[OK] Framework and notebook imports work.", result.stdout)
        # Machine-readable lines are not shown to people.
        self.assertNotIn("DL4ME_IMPORT_REPORT", result.stdout)
        self.assertNotIn("DL4ME_FRAMEWORKS", result.stdout)

    def test_import_failure_is_not_validated_in_diagnose_mode(self):
        result = self.run_check(FAKE_IMPORT_STATUS=1)
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertIn("Post-build checks: NOT VALIDATED (framework or notebook import check failed)", result.stdout)
        self.assertNotIn("Post-build checks: OK", result.stdout)
        self.assertIn("undefined symbol", result.stdout)        # the report is kept
        self.assertIn("fatal loader message", result.stdout)    # and stderr, on failure
        self.assertEqual(self.reasons, "framework or notebook import check failed")

    def test_import_failure_is_fatal_in_strict_mode(self):
        result = self.run_check(strict=1, FAKE_IMPORT_STATUS=1)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("Post-build checks: OK", result.stdout)

    def test_both_reasons_are_reported_together(self):
        fake = FakeDocker()
        self.addCleanup(fake.tmp.cleanup)
        (fake.path / "docker").write_text(
            "#!/bin/sh\ncase \"$*\" in *\"pip check\"*) exit 1 ;; *DL4ME_IMPORT_REPORT*) exit 1 ;; esac\nexit 0\n",
            encoding="utf-8", newline="\n")
        self.docker = fake
        result = self.run_check()
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertEqual(self.reasons,
                         "package dependency check failed; framework or notebook import check failed")

    def test_working_frameworks_reach_gpu_device_and_execution_checks(self):
        result = self.run_check(gpu=1, FAKE_FRAMEWORKS="tensorflow=ok torch=absent")
        self.assertEqual(result.returncode, 0, result.stdout)
        calls = self.docker.calls()
        self.assertIn("run --rm --gpus all demo:tag nvidia-smi", calls)
        self.assertIn('find_spec("tensorflow")', calls)  # the TensorFlow GPU snippet ran
        self.assertIn("[OK] TensorFlow can execute a GPU operation.", result.stdout)
        self.assertIn("[SKIP] PyTorch is not installed.", result.stdout)

    def test_gpu_checks_are_not_rerun_for_a_framework_that_failed_to_import(self):
        result = self.run_check(gpu=1, FAKE_IMPORT_STATUS=1, FAKE_FRAMEWORKS="tensorflow=failed torch=absent")
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertNotIn('find_spec("tensorflow")', self.docker.calls())
        self.assertIn("TensorFlow GPU check not run", result.stdout)

    def test_interpreter_crash_is_explained_with_its_stack_and_statement(self):
        result = self.run_check(gpu=1, FAKE_IMPORT_CRASH=139)
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertIn("[FAIL] The Python interpreter crashed: segmentation fault", result.stdout)
        self.assertIn("It crashed while running: import tensorflow", result.stdout)
        self.assertIn("Fatal Python error: Segmentation fault", result.stdout)
        # A long dump keeps its start, where the innermost frame is.
        self.assertIn("tensorflow/innermost_frame.py", result.stdout)
        self.assertNotIn("DL4ME_CHECKING", result.stdout)
        self.assertEqual(self.reasons, "framework or notebook import check failed")
        # The framework that crashed is not imported again for the GPU checks.
        self.assertNotIn('find_spec("tensorflow")', self.docker.calls())
        self.assertIn("TensorFlow GPU check not run", result.stdout)

    def test_illegal_instruction_is_named(self):
        result = self.run_check(strict=1, FAKE_IMPORT_CRASH=132, FAKE_CRASH_ON="from stardist.models import StarDist2D")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("illegal instruction", result.stdout)
        self.assertIn("It crashed while running: from stardist.models import StarDist2D", result.stdout)

    def test_gpu_import_failure_is_an_error_not_a_skip(self):
        result = self.run_check(gpu=1, FAKE_TF_GPU=13)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("could not be imported", result.stdout)
        self.assertNotIn("[SKIP] TensorFlow", result.stdout)


@unittest.skipUnless(ON_LINUX, "Runtime checks use Linux bash semantics")
class LaunchImportFailureTests(unittest.TestCase):
    """Import failures follow the PR #67 launch rules (validate_image.sh)."""

    def setUp(self):
        self.docker = FakeDocker()
        wish = self.docker.path / "wish"
        wish.write_text('#!/bin/sh\necho "$*" >> "$FAKE_LOG.wish"\necho "${FAKE_WISH_ANSWER:-0}"\n',
                        encoding="utf-8", newline="\n")
        wish.chmod(0o755)

    def tearDown(self):
        self.docker.tmp.cleanup()

    def validate(self, historical, stdin="", gui=0, wish_answer=0):
        script = textwrap.dedent("""\
            source "%s"
            dl4me_validate_image demo:tag 0 3 %d %d
            echo "rc=$?"
            echo "validation=$DL4ME_VALIDATION_STATUS"
            """) % (VALIDATE, historical, gui)
        result = subprocess.run(["bash", "-c", script], input=stdin, text=True, capture_output=True, check=False,
                                env=self.docker.env(FAKE_IMPORT_STATUS=1, FAKE_WISH_ANSWER=wish_answer))
        rc = int(re.search(r"^rc=(\d+)$", result.stdout, re.M).group(1))
        validation = re.search(r"^validation=(.*)$", result.stdout, re.M).group(1)
        return rc, validation, result.stdout + result.stderr

    def test_current_image_with_broken_imports_is_blocked(self):
        rc, validation, output = self.validate(historical=0)
        self.assertEqual(rc, 99)
        self.assertEqual(validation, "")
        self.assertIn("did not pass validation (framework or notebook import check failed)", output)

    def test_older_image_needs_explicit_opt_in_and_is_recorded(self):
        rc, _, _ = self.validate(historical=1, stdin="\n")
        self.assertEqual(rc, 94)
        rc, validation, _ = self.validate(historical=1, stdin="y\n")
        self.assertEqual(rc, 0)
        self.assertEqual(validation, "NOT VALIDATED (framework or notebook import check failed; "
                                     "older version launched by explicit user choice)")

    def test_dialog_receives_the_reason(self):
        rc, _, _ = self.validate(historical=1, gui=1, wish_answer=1)
        self.assertEqual(rc, 0)
        wish_args = Path(str(self.docker.log) + ".wish").read_text(encoding="utf-8")
        self.assertIn("framework or notebook import check failed", wish_args)


if __name__ == "__main__":
    unittest.main()
