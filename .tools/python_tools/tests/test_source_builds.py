"""Packages compiled after the lock (detectron2) and the locked NumPy installed first.

detectron2's setup.py imports torch, so pip can only build it once the lock is
installed, without build isolation. It is declared in requirements.txt as
"# dl4me-build-from-source: <name> @ <https URL> --hash=sha256:<hash>", copied to
the end of the lock by requirements_lock.py and installed by the Dockerfiles.

astropy 3.2.3 has no ARM64 wheel; its old-style setup.py build used the newest
NumPy instead of the locked 1.19.5 (pip builds every package before installing
any), and fnet 2D crashed with "numpy.ndarray size changed". The Dockerfiles now
install the lock's NumPy entry first, and no longer reuse wheels compiled in
earlier builds.
"""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "requirements_lock.py"
spec = importlib.util.spec_from_file_location("requirements_lock", MODULE_PATH)
requirements_lock = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(requirements_lock)

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKERFILES = [
    REPO_ROOT / "docker" / "Dockerfile.modern",
    REPO_ROOT / "docker" / "Dockerfile.gpu.modern",
    REPO_ROOT / "docker" / "Dockerfile.legacy",
    REPO_ROOT / "docker" / "Dockerfile.gpu.legacy",
]
DETECTRON2 = REPO_ROOT / "notebooks" / "ZeroCostDL4Mic_notebooks" / "Detectron2_2D_DL4Mic"
CUTOFF = "2026-01-01T00:00:00Z"
HASH = "b" * 64
ENTRY = "demo-pkg @ https://example.org/demo-pkg-1.0.tar.gz --hash=sha256:" + HASH

# The exact commands the Dockerfiles run on the lock.
NUMPY_AWK = r"/^numpy==/ { found = 1 } found { print; if ($0 !~ /\\$/) exit }"
SOURCE_SED = "s/^# dl4me-build-from-source: //p"

SAMPLE_LOCK = (
    "# dl4me-lock-format: 1\n"
    "\n"
    "astropy==3.2.3 \\\n"
    "    --hash=sha256:" + "1" * 64 + "\n"
    "numpy==1.19.5 \\\n"
    "    --hash=sha256:" + "2" * 64 + " \\\n"
    "    --hash=sha256:" + "3" * 64 + "\n"
    "numpy-quaternion==2022.4.3 \\\n"
    "    --hash=sha256:" + "4" * 64 + "\n"
    "\n"
    + requirements_lock.SOURCE_BUILD_HEADING + "\n"
    + requirements_lock.SOURCE_BUILD_PREFIX + " " + ENTRY + "\n"
)


class SourceBuildLinesTests(unittest.TestCase):
    def test_entries_are_read_from_comment_lines(self):
        text = "torch==2.0.0\n# a normal comment\n  " + requirements_lock.SOURCE_BUILD_PREFIX + " " + ENTRY + "  \n"
        self.assertEqual(requirements_lock.source_builds(text), [ENTRY])
        self.assertEqual(requirements_lock.source_builds("torch==2.0.0\n"), [])

    def test_entries_without_https_archive_and_hash_are_refused(self):
        bad = [
            "demo-pkg @ https://example.org/demo.tar.gz",
            "demo-pkg @ http://example.org/demo.tar.gz --hash=sha256:" + HASH,
            "demo-pkg @ git+https://github.com/x/demo.git@v1 --hash=sha256:" + HASH,
            "demo-pkg==1.0 --hash=sha256:" + HASH,
            "demo-pkg @ https://example.org/demo.tar.gz --hash=sha256:" + HASH[:-1],
        ]
        for entry in bad:
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError):
                    requirements_lock.source_builds(requirements_lock.SOURCE_BUILD_PREFIX + " " + entry + "\n")

    def test_entries_are_appended_after_the_resolved_packages(self):
        body = "torch==2.0.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
        self.assertEqual(requirements_lock.append_source_builds(body, []), body)
        appended = requirements_lock.append_source_builds(body, [ENTRY])
        self.assertTrue(appended.startswith(body))
        self.assertTrue(appended.endswith(
            "\n\n" + requirements_lock.SOURCE_BUILD_HEADING + "\n"
            + requirements_lock.SOURCE_BUILD_PREFIX + " " + ENTRY + "\n"))


class GeneratedLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "requirements.txt"
        self.resolver_inputs = []

    def tearDown(self):
        self.tmp.cleanup()

    def fake_run(self, cmd, check=True):
        self.resolver_inputs.append(Path(cmd[cmd.index("compile") + 1]).read_text(encoding="utf-8"))
        Path(cmd[cmd.index("--output-file") + 1]).write_text(
            "torch==2.0.0 \\\n    --hash=sha256:" + "a" * 64 + "\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0)

    def generate(self):
        lock = self.root / "requirements.lock.txt"
        with mock.patch.object(requirements_lock, "locate_uv", return_value=["uv"]), \
                mock.patch.object(requirements_lock.subprocess, "run", side_effect=self.fake_run):
            requirements_lock.generate_lock(lock, str(self.source), self.root, self.root, "3.9", "none", CUTOFF)
        return lock

    def test_lock_ends_with_the_source_builds_and_stays_valid(self):
        self.source.write_text("torch==2.0.0\n" + requirements_lock.SOURCE_BUILD_PREFIX + " " + ENTRY + "\n",
                               encoding="utf-8")
        lock = self.generate()
        text = lock.read_text(encoding="utf-8")
        self.assertTrue(text.endswith(requirements_lock.SOURCE_BUILD_PREFIX + " " + ENTRY + "\n"))
        self.assertEqual(text.count(ENTRY), 1)
        valid, reason = requirements_lock.validate_lock(lock, str(self.source), self.root, self.root, "3.9", "none")
        self.assertTrue(valid, reason)

    def test_a_malformed_line_fails_before_resolving(self):
        self.source.write_text(requirements_lock.SOURCE_BUILD_PREFIX + " demo-pkg @ https://example.org/x.tar.gz\n",
                               encoding="utf-8")
        with self.assertRaises(ValueError):
            self.generate()
        self.assertEqual(self.resolver_inputs, [])

    def test_inputs_without_source_builds_produce_the_same_lock_as_before(self):
        self.source.write_text("torch==2.0.0\n", encoding="utf-8")
        text = self.generate().read_text(encoding="utf-8")
        self.assertNotIn(requirements_lock.SOURCE_BUILD_PREFIX, text)
        self.assertTrue(text.endswith("torch==2.0.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"))


class DockerfileTests(unittest.TestCase):
    def test_every_dockerfile_installs_the_locked_numpy_first(self):
        for dockerfile in DOCKERFILES:
            with self.subTest(dockerfile=dockerfile.name):
                text = dockerfile.read_text(encoding="utf-8")
                self.assertIn("    awk '" + NUMPY_AWK + "' \\\n"
                              "        /tmp/requirements.lock.txt > /tmp/requirements.numpy.txt && \\\n", text)
                numpy_install = text.index("--require-hashes -r /tmp/requirements.numpy.txt")
                lock_install = text.index("--require-hashes -r /tmp/requirements.lock.txt && break")
                self.assertLess(numpy_install, lock_install)
                # Skipped when the lock has no NumPy; retried with the lock install.
                self.assertIn("{ [ ! -s /tmp/requirements.numpy.txt ] || \\\n", text)
                self.assertIn("python -m pip install --cache-dir /root/.cache/pip --no-deps \\\n"
                              "                --require-hashes -r /tmp/requirements.numpy.txt; } && \\\n", text)

    def test_every_dockerfile_compiles_source_builds_after_the_lock(self):
        for dockerfile in DOCKERFILES:
            with self.subTest(dockerfile=dockerfile.name):
                text = dockerfile.read_text(encoding="utf-8")
                self.assertIn("    sed -n '" + SOURCE_SED + "' /tmp/requirements.lock.txt"
                              " > /tmp/requirements.source.txt && \\\n", text)
                self.assertIn("    if [ -s /tmp/requirements.source.txt ]; then \\\n"
                              "        env -u PIP_NO_CACHE_DIR python -m pip install --cache-dir /root/.cache/pip \\\n"
                              "            --no-build-isolation --no-deps \\\n"
                              "            --require-hashes -r /tmp/requirements.source.txt; \\\n"
                              "    fi && \\\n", text)
                self.assertLess(text.index("done && \\\n    if [ -s /tmp/requirements.source.txt ]"),
                                text.index("rm /tmp/requirements.lock.txt /tmp/requirements.numpy.txt "
                                           "/tmp/requirements.source.txt"))

    def test_wheels_compiled_in_earlier_builds_are_not_reused(self):
        # pip's wheel cache does not record the NumPy a setup.py build used: an
        # astropy wheel compiled before this fix kept crashing a rebuilt image.
        for dockerfile in DOCKERFILES:
            with self.subTest(dockerfile=dockerfile.name):
                self.assertIn("RUN --mount=type=cache,id=dl4me-pip,target=/root/.cache/pip,sharing=private \\\n"
                              "    rm -rf /root/.cache/pip/wheels && \\\n"
                              "    pip_install_help=$(python -m pip install --help) && \\\n",
                              dockerfile.read_text(encoding="utf-8"))

    def test_sed_prefix_matches_the_lock_tool(self):
        self.assertEqual(SOURCE_SED, "s/^" + requirements_lock.SOURCE_BUILD_PREFIX + " //p")

    @unittest.skipUnless(shutil.which("awk") and shutil.which("sed"), "needs awk and sed")
    def test_extraction_commands_on_a_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The program goes in a file: on Windows, Git Bash's awk would turn
            # the "\\" of a command-line argument into "\" (Docker's sh does not).
            program = Path(tmp) / "numpy.awk"
            program.write_text(NUMPY_AWK + "\n", encoding="utf-8", newline="\n")
            lock = Path(tmp) / "requirements.lock.txt"
            lock.write_text(SAMPLE_LOCK, encoding="utf-8", newline="\n")
            numpy = subprocess.run(["awk", "-f", str(program), str(lock)], check=True, text=True,
                                   stdout=subprocess.PIPE).stdout
            source = subprocess.run(["sed", "-n", SOURCE_SED, str(lock)], check=True, text=True,
                                    stdout=subprocess.PIPE).stdout
            lock.write_text("torch==2.0.0 \\\n    --hash=sha256:" + "a" * 64 + "\n", encoding="utf-8", newline="\n")
            no_numpy = subprocess.run(["awk", "-f", str(program), str(lock)], check=True, text=True,
                                      stdout=subprocess.PIPE).stdout
        self.assertEqual(numpy, "numpy==1.19.5 \\\n"
                                "    --hash=sha256:" + "2" * 64 + " \\\n"
                                "    --hash=sha256:" + "3" * 64 + "\n")
        self.assertEqual(source, ENTRY + "\n")
        self.assertEqual(no_numpy, "")


class Detectron2Tests(unittest.TestCase):
    def test_detectron2_is_compiled_into_the_image(self):
        requirements = (DETECTRON2 / "requirements.txt").read_text(encoding="utf-8")
        entries = requirements_lock.source_builds(requirements)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0].startswith(
            "detectron2 @ https://github.com/facebookresearch/detectron2/archive/refs/tags/v0.6.tar.gz "
            "--hash=sha256:"))
        for lock in ("requirements.lock.txt", "requirements.arm64.lock.txt"):
            with self.subTest(lock=lock):
                text = (DETECTRON2 / lock).read_text(encoding="utf-8")
                self.assertTrue(text.endswith(requirements_lock.SOURCE_BUILD_PREFIX + " " + entries[0] + "\n"))

    def test_detectron2_dependencies_are_locked(self):
        # From detectron2 v0.6's setup.py (install_requires). --no-deps means
        # the image only has them if the lock does.
        for lock in ("requirements.lock.txt", "requirements.arm64.lock.txt"):
            text = (DETECTRON2 / lock).read_text(encoding="utf-8")
            for name in ("pillow", "matplotlib", "pycocotools", "termcolor", "yacs", "tabulate", "cloudpickle",
                         "tqdm", "tensorboard", "fvcore", "iopath", "future", "pydot", "omegaconf",
                         "hydra-core", "black", "torch"):
                with self.subTest(lock=lock, package=name):
                    self.assertRegex(text.lower(), r"(?m)^" + name + r"==")


if __name__ == "__main__":
    unittest.main()
