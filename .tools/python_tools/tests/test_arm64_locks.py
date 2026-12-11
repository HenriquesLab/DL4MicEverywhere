"""Committed per-architecture dependency locks and their use by release builds.

Covers the `architectures` configuration key, the release-only lock check, the
shallow-clone guard, the lock-maintenance and build workflows, image provenance,
the launcher's lock rules, the status report, and the comparison of published
images with committed locks.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

import yaml

TOOLS = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
LINUX = REPO_ROOT / "Linux_launch.sh"
ARCH_HELPER = REPO_ROOT / ".tools" / "bash_tools" / "notebook_architecture.sh"
CUTOFF = "2026-01-01T00:00:00Z"


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(TOOLS))
requirements_lock = load("requirements_lock")
notebook_status = load("notebook_status")
compare_image_lock = load("compare_image_lock")
create_docker_info = load("create_docker_info")

BUILD_WORKFLOWS = [
    "build_docker_images_aux.yml",
    "build_docker_images_new_config.yml",
    "gh_hosted_build_docker_images_aux.yml",
    "gh_hosted_build_docker_images_new_config.yml",
]
DOCKERFILES = sorted((REPO_ROOT / "docker").glob("Dockerfile.*"))
KNOWN_AMD64_ONLY = {"CARE_3D_DL4Mic", "YOLOv2_DL4Mic", "fnet_3D_DL4Mic", "FRUNet-Exosomes"}


def workflow_text(name):
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def job_text(text, name):
    start = text.index(f"\n  {name}:\n")
    match = re.search(r"\n  [A-Za-z_0-9]+:\n", text[start + 1:])
    end = start + 1 + match.start() if match else len(text)
    return text[start:end]


def write_config(path, architectures=None, python_version="3.10"):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "config:",
        "  dl4miceverywhere:",
        "    requirements_url: https://example.org/requirements.txt",
        f"    python_version: '{python_version}'",
        "    docker_hub_image: demo-z1.0.0-d2.3.0",
        "    notebook_version: 1.0.0",
    ]
    if architectures is not None:
        lines.append(f"    architectures: {architectures}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class TempRepo:
    """A minimal repository layout that requirements_lock.py recognises."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "Linux_launch.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        (self.root / "docker").mkdir()
        (self.root / "docker" / "converter-requirements.txt").write_text("nbformat==5.9.2\n", encoding="utf-8")
        profiles = self.root / ".tools" / "lock_profiles"
        profiles.mkdir(parents=True)
        (profiles / "python3.8plus.in").write_text("jupyterlab==4.0.0\n", encoding="utf-8")

    def config(self, name, architectures=None):
        path = self.root / "notebooks" / "Demo" / name / "configuration.yaml"
        write_config(path, architectures)
        (path.parent / "requirements.txt").write_text("numpy==1.26.0\n", encoding="utf-8")
        return path

    def cleanup(self):
        self.tmp.cleanup()


def fake_resolver(cmd, check=True):
    output = Path(cmd[cmd.index("--output-file") + 1])
    output.write_text("numpy==1.26.0 \\\n    --hash=sha256:" + "a" * 64 + "\n", encoding="utf-8")
    return subprocess.CompletedProcess(cmd, 0)


def generate(repo, config, platform):
    source, python_version = requirements_lock.config_args(config)
    with mock.patch.object(requirements_lock, "locate_uv", return_value=["uv"]), \
            mock.patch.object(requirements_lock.subprocess, "run", side_effect=fake_resolver):
        requirements_lock.generate_lock(
            requirements_lock.default_lock_path(config, platform), source, repo.root,
            config.parent, python_version, "auto", CUTOFF, platform,
        )


def generate_converter(repo):
    with mock.patch.object(requirements_lock, "locate_uv", return_value=["uv"]), \
            mock.patch.object(requirements_lock.subprocess, "run", side_effect=fake_resolver):
        requirements_lock.generate_lock(
            repo.root / requirements_lock.CONVERTER_LOCK, str(repo.root / requirements_lock.CONVERTER_SOURCE),
            repo.root, None, requirements_lock.CONVERTER_PYTHON, "none", CUTOFF,
        )


class ArchitecturesKeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Path(self.tmp.name) / "configuration.yaml"

    def tearDown(self):
        self.tmp.cleanup()

    def platforms(self, value):
        write_config(self.config, value)
        return requirements_lock.config_platforms(self.config)

    def test_default_is_every_architecture(self):
        self.assertEqual(self.platforms(None), ["amd64", "arm64"])

    def test_explicit_values(self):
        self.assertEqual(self.platforms("amd64"), ["amd64"])
        self.assertEqual(self.platforms("'arm64, amd64'"), ["amd64", "arm64"])
        self.assertEqual(self.platforms("AMD64 ARM64"), ["amd64", "arm64"])

    def test_unknown_or_empty_value_is_an_error(self):
        for value in ("x86", "amd64, riscv", "''"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "architectures"):
                    self.platforms(value)

    def test_unsupported_platform_is_a_clear_error(self):
        write_config(self.config, "amd64")
        with self.assertRaisesRegex(requirements_lock.UnsupportedPlatformError, "not built for linux/arm64"):
            requirements_lock.require_platform(self.config, "arm64")
        requirements_lock.require_platform(self.config, "amd64")


class LockCommandTests(unittest.TestCase):
    def setUp(self):
        self.repo = TempRepo()
        self.both = self.repo.config("Both_DL4Mic")
        self.amd64_only = self.repo.config("Old_DL4Mic", "amd64")

    def tearDown(self):
        self.repo.cleanup()

    def cli(self, *args):
        env = dict(os.environ)
        env.pop("GITHUB_ACTIONS", None)
        return subprocess.run(
            [sys.executable, str(TOOLS / "requirements_lock.py"), *args],
            text=True, capture_output=True, env=env, check=False,
        )

    def check_release(self, config):
        output = self.repo.root / "outputs.txt"
        output.write_text("", encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
            rc = requirements_lock.check_release(Namespace(
                config=str(config), repo_root=str(self.repo.root), github_output=str(output)))
        values = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        return rc, values, stderr.getvalue()

    def test_lock_commands_refuse_an_unsupported_platform(self):
        result = self.cli("check", "--config", str(self.amd64_only), "--platform", "arm64",
                          "--repo-root", str(self.repo.root))
        self.assertEqual(result.returncode, requirements_lock.UNSUPPORTED_PLATFORM_STATUS)
        self.assertIn("not built for linux/arm64", result.stderr)

    def test_all_commands_skip_configurations_without_the_platform(self):
        generate(self.repo, self.both, "arm64")
        result = self.cli("check-all", "--platform", "arm64", "--repo-root", str(self.repo.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Skipping Old_DL4Mic", result.stdout)

    def test_platforms_command(self):
        result = self.cli("platforms", "--config", str(self.amd64_only))
        self.assertEqual(result.stdout.split(), ["amd64"])

    def test_check_release_passes_with_every_committed_lock(self):
        generate(self.repo, self.both, "amd64")
        generate(self.repo, self.both, "arm64")
        generate_converter(self.repo)
        rc, values, _ = self.check_release(self.both)
        self.assertEqual(rc, 0)
        self.assertEqual(values["arm64_supported"], "true")
        for platform in ("amd64", "arm64"):
            lock = requirements_lock.default_lock_path(self.both, platform)
            self.assertEqual(values[f"{platform}_lock_sha256"], requirements_lock.sha256_bytes(lock.read_bytes()))

    def test_check_release_fails_clearly_on_a_missing_arm64_lock(self):
        generate(self.repo, self.both, "amd64")
        generate_converter(self.repo)
        rc, values, stderr = self.check_release(self.both)
        self.assertEqual(rc, 1)
        self.assertIn("requirements.arm64.lock.txt is missing", stderr)
        self.assertIn("Update deterministic dependency locks", stderr)
        self.assertEqual(values["arm64_lock_sha256"], "")

    def test_check_release_fails_clearly_on_a_stale_lock(self):
        generate(self.repo, self.both, "amd64")
        generate(self.repo, self.both, "arm64")
        generate_converter(self.repo)
        (self.both.parent / "requirements.txt").write_text("numpy==2.0.0\n", encoding="utf-8")
        rc, _, stderr = self.check_release(self.both)
        self.assertEqual(rc, 1)
        self.assertIn("stale (source-sha256 changed)", stderr)

    def test_check_release_fails_on_a_missing_converter_lock(self):
        generate(self.repo, self.both, "amd64")
        generate(self.repo, self.both, "arm64")
        rc, _, stderr = self.check_release(self.both)
        self.assertEqual(rc, 1)
        self.assertIn("converter-requirements.lock.txt is missing", stderr)

    def test_check_release_does_not_expect_an_arm64_lock_for_amd64_only(self):
        generate(self.repo, self.amd64_only, "amd64")
        generate_converter(self.repo)
        rc, values, _ = self.check_release(self.amd64_only)
        self.assertEqual(rc, 0)
        self.assertEqual(values["arm64_supported"], "false")
        self.assertEqual(values["arm64_lock_sha256"], "")


@unittest.skipIf(shutil.which("git") is None, "git is required")
class ShallowCloneGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.origin = base / "origin"
        self.origin.mkdir()
        self.git(self.origin, "init", "-q")
        (self.origin / "requirements.txt").write_text("numpy==1.26.0\n", encoding="utf-8")
        self.git(self.origin, "add", "requirements.txt")
        self.git(self.origin, "commit", "-q", "-m", "input", env_date="2026-01-02T03:04:05Z")
        (self.origin / "other.txt").write_text("x\n", encoding="utf-8")
        self.git(self.origin, "add", "other.txt")
        self.git(self.origin, "commit", "-q", "-m", "later", env_date="2026-06-01T00:00:00Z")
        self.shallow = base / "shallow"
        subprocess.run(["git", "clone", "-q", "--depth", "1", self.origin.as_uri(), str(self.shallow)],
                       check=True, capture_output=True)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def git(cwd, *args, env_date=None):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org")
        if env_date:
            env.update(GIT_AUTHOR_DATE=env_date, GIT_COMMITTER_DATE=env_date)
        subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=cwd, env=env, check=True,
                       capture_output=True)

    def cutoff(self, root, github_actions):
        env = {"GITHUB_ACTIONS": "true"} if github_actions else {}
        with mock.patch.dict(os.environ, env, clear=False):
            if not github_actions:
                os.environ.pop("GITHUB_ACTIONS", None)
            with contextlib.redirect_stderr(io.StringIO()):
                return requirements_lock.deterministic_cutoff(root, "requirements.txt", root, None)

    def test_full_history_uses_the_inputs_commit_date(self):
        self.assertEqual(self.cutoff(self.origin, False), "2026-01-02T03:04:05Z")

    def test_shallow_clone_is_refused_in_ci(self):
        with self.assertRaisesRegex(RuntimeError, "shallow"):
            self.cutoff(self.shallow, True)

    def test_shallow_clone_locally_falls_back_to_today(self):
        self.assertEqual(self.cutoff(self.shallow, False), requirements_lock.utc_cutoff_for_today())


class RepositoryLockTests(unittest.TestCase):
    """Acceptance: every bundled configuration has a valid committed lock for
    each architecture it lists, and none for the others."""

    def test_every_listed_architecture_has_a_valid_committed_lock(self):
        configs = list(requirements_lock.iter_configs(REPO_ROOT))
        self.assertTrue(configs)
        for config in configs:
            source, python_version = requirements_lock.config_args(config)
            platforms = requirements_lock.config_platforms(config)
            for platform in requirements_lock.PLATFORM_TARGETS:
                lock = requirements_lock.default_lock_path(config, platform)
                with self.subTest(config=config.parent.name, platform=platform):
                    if platform in platforms:
                        valid, reason = requirements_lock.validate_lock(
                            lock, source, REPO_ROOT, config.parent, python_version, "auto", platform)
                        self.assertTrue(valid, reason)
                    else:
                        self.assertFalse(lock.exists(), "lock for an architecture the notebook is not built for")

    def test_known_amd64_only_notebooks_are_marked(self):
        marked = {c.parent.name for c in requirements_lock.iter_configs(REPO_ROOT)
                  if "arm64" not in requirements_lock.config_platforms(c)}
        self.assertTrue(KNOWN_AMD64_ONLY <= marked, KNOWN_AMD64_ONLY - marked)

    def test_converter_lock_is_architecture_independent(self):
        body = requirements_lock.parse_header(REPO_ROOT / requirements_lock.CONVERTER_LOCK)[1]
        pins = [line for line in body.splitlines() if line and not line.startswith((" ", "#"))]
        self.assertTrue(pins)
        for line in pins:
            with self.subTest(line=line):
                self.assertNotIn(";", line, "environment markers need a per-architecture converter lock")


class LockWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = workflow_text("update_dependency_locks.yml")
        self.data = yaml.safe_load(self.text)

    def test_resolves_and_commits_both_architectures(self):
        self.assertIn("for platform in amd64 arm64; do", self.text)
        self.assertIn('ensure-all --platform "$platform"', self.text)
        self.assertIn("-name requirements.lock.txt -o -name requirements.arm64.lock.txt", self.text)
        self.assertIn("fetch-depth: 0", self.text)

    def test_explicit_refresh_is_the_only_forced_resolution(self):
        self.assertIn("refresh", self.data[True]["workflow_dispatch"]["inputs"])
        self.assertIn("force=(--force)", self.text)

    def test_starts_only_the_builds_that_waited_for_the_locks(self):
        self.assertEqual(self.data["permissions"]["actions"], "write")
        step = next(s for s in self.data["jobs"]["update-locks"]["steps"]
                    if s["name"].startswith("Start the image builds"))
        self.assertIn("github.event_name == 'push'", step["if"])
        self.assertIn("gh workflow run build_docker_images_aux.yml", step["run"])
        self.assertIn("-- 'notebooks/**/configuration.yaml'", step["run"])
        self.assertIn('"$BEFORE" "$AFTER"', step["run"])

    def test_unresolvable_configuration_fails_after_committing_the_rest(self):
        steps = [s["name"] for s in self.data["jobs"]["update-locks"]["steps"]]
        self.assertLess(steps.index("Commit generated locks"), steps.index("Fail when a lock could not be resolved"))
        self.assertIn("architectures: amd64", self.text)


class BuildWorkflowTests(unittest.TestCase):
    def test_release_builds_never_resolve_dependencies(self):
        for name in BUILD_WORKFLOWS + ["check_configuration_manual.yaml"]:
            with self.subTest(workflow=name):
                self.assertNotIn("requirements_lock.py ensure", workflow_text(name))

    def test_get_arguments_checks_every_committed_lock(self):
        for name in BUILD_WORKFLOWS:
            text = workflow_text(name)
            job = job_text(text, "get_arguments")
            with self.subTest(workflow=name):
                self.assertIn("requirements_lock.py check-release", job)
                self.assertIn('--github-output "$GITHUB_OUTPUT"', job)
                for output in ("arm64_supported", "amd64_lock_sha256", "arm64_lock_sha256"):
                    self.assertIn(f"{output}: ${{{{ steps.locks.outputs.{output} }}}}", job)

    def test_each_build_job_checks_its_own_lock_and_passes_its_sha(self):
        expected = {"build_amd64": ("amd64", "requirements.lock.txt"),
                    "build_gpu": ("amd64", "requirements.lock.txt"),
                    "build_arm64": ("arm64", "requirements.arm64.lock.txt")}
        for name in BUILD_WORKFLOWS:
            text = workflow_text(name)
            for job_name, (platform, lock) in expected.items():
                job = job_text(text, job_name)
                with self.subTest(workflow=name, job=job_name):
                    self.assertIn(f"requirements_lock.py check --config '${{{{ inputs.config_file }}}}' --platform {platform}", job)
                    self.assertIn(f"/{lock}\" >> \"$GITHUB_OUTPUT\"", job)
                    self.assertIn(f"REQUIREMENTS_LOCK_SHA256=${{{{ needs.get_arguments.outputs.{platform}_lock_sha256 }}}}", job)
                    self.assertIn("DL4ME_SOURCE_REVISION=${{ github.sha }}", job)

    def test_arm64_is_built_only_for_configurations_that_list_it(self):
        for name in BUILD_WORKFLOWS:
            job = yaml.safe_load(workflow_text(name))["jobs"]["build_arm64"]
            with self.subTest(workflow=name):
                self.assertIn("needs.get_arguments.outputs.arm64_supported == 'true'", job["if"])
                self.assertIn("release_exists != 'true'", job["if"])

    def test_status_receives_lock_provenance(self):
        for name in BUILD_WORKFLOWS:
            inputs = yaml.safe_load(workflow_text(name))["jobs"]["update_test_notebook_status"]["with"]
            with self.subTest(workflow=name):
                for key in ("arm64_supported", "amd64_lock_sha256", "arm64_lock_sha256"):
                    self.assertEqual(inputs[key], f"${{{{ needs.get_arguments.outputs.{key} }}}}")
        status = workflow_text("update_test_notebooks.yml")
        for flag in ("--arm64-supported", "--amd64-lock-sha256", "--arm64-lock-sha256"):
            self.assertIn(flag, status)

    def test_pushed_config_build_waits_for_stale_locks(self):
        text = workflow_text("build_docker_images_pushed_config.yaml")
        self.assertIn("requirements_lock.py check-release --config \"$file\"", text)
        self.assertIn("Waiting for dependency locks", text)
        # Nothing to build must leave the matrix empty, not an empty entry.
        self.assertIn('if [ "$first" = true ]; then\n            echo "No configuration to build in this run."', text)

    def test_pull_request_lock_check_only_reports(self):
        data = yaml.safe_load(workflow_text("check_dependency_locks.yml"))
        self.assertIn("pull_request", data[True])
        run = data["jobs"]["check-locks"]["steps"][-1]["run"]
        self.assertIn("check-all --platform", run)
        self.assertNotIn("exit 1", run)

    def test_published_image_verification_only_reads(self):
        for name in ("verify_published_arm64_locks.yml", "gh_hosted_verify_published_arm64_locks.yml"):
            text = re.sub(r"#.*", "", workflow_text(name))
            data = yaml.safe_load(workflow_text(name))
            with self.subTest(workflow=name):
                self.assertEqual(list(data[True]), ["workflow_dispatch"])
                self.assertIn("compare_image_lock.py verify-published", text)
                for forbidden in ("push: true", "imagetools", "docker push", "docker tag"):
                    self.assertNotIn(forbidden, text)


class DockerfileProvenanceTests(unittest.TestCase):
    def test_every_dockerfile_verifies_embeds_and_labels_the_lock(self):
        self.assertEqual(len(DOCKERFILES), 4)
        for path in DOCKERFILES:
            text = path.read_text(encoding="utf-8")
            with self.subTest(dockerfile=path.name):
                self.assertIn('echo "${REQUIREMENTS_LOCK_SHA256}  /tmp/notebook-requirements.lock.txt" | sha256sum -c -', text)
                self.assertIn("COPY --from=notebook_autoconversion /tmp/notebook-requirements.lock.txt "
                              "/opt/dl4miceverywhere/requirements.lock.txt", text)
                self.assertIn('org.opencontainers.image.revision="${DL4ME_SOURCE_REVISION}"', text)
                self.assertIn('org.dl4miceverywhere.requirements-lock.sha256="${REQUIREMENTS_LOCK_SHA256}"', text)
                self.assertIn('"${DL4ME_SOURCE_REVISION}"', text)

    def test_provenance_arguments_do_not_invalidate_the_package_layers(self):
        for path in DOCKERFILES:
            text = path.read_text(encoding="utf-8")
            final = text[text.index(" AS final"):]
            with self.subTest(dockerfile=path.name):
                self.assertGreater(final.index("ARG DL4ME_SOURCE_REVISION"),
                                   final.index("--require-hashes -r /tmp/requirements.lock.txt"))

    def test_docker_info_records_the_source_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = Path(tmp) / "docker_info.txt"
            args = [str(info)] + ["x"] * 13
            create_docker_info.create_docker_arguments(*args, "0123abc")
            self.assertIn('DL4ME_SOURCE_REVISION="0123abc"', info.read_text(encoding="utf-8"))
            create_docker_info.create_docker_arguments(*args)
            self.assertIn('DL4ME_SOURCE_REVISION=""', info.read_text(encoding="utf-8"))


class LauncherLockRuleTests(unittest.TestCase):
    def setUp(self):
        self.text = LINUX.read_text(encoding="utf-8")

    def test_architecture_is_checked_before_any_download_or_build(self):
        check = self.text.index('dl4me_architectures_include "$architectures" "$host_platform"')
        self.assertLess(check, self.text.index('docker pull "$docker_tag"'))
        self.assertLess(check, self.text.index("docker_build_command=(docker build)"))
        self.assertIn("rename_parsed_argument architectures", self.text)

    def test_missing_committed_lock_of_a_bundled_notebook_is_an_error(self):
        missing = self.text.index("The committed dependency lock is missing")
        resolve = self.text.index('requirements_lock.py" ensure "${notebook_lock_args[@]}"')
        self.assertLess(missing, resolve)
        block = self.text[self.text.index("bundled_notebook=0"):missing]
        self.assertIn('"$basedir_realpath/notebooks/"*) bundled_notebook=1', block)
        self.assertIn('exit "$DL4ME_STATUS_DEPENDENCY_FAILED"', self.text[missing:resolve])

    def test_local_resolution_is_recorded(self):
        self.assertIn('dependency_lock_origin="resolved locally from edited requirements (not the published lock)"', self.text)
        self.assertIn('echo -e "Dependency lock:\\n\\t$dependency_lock_record" >> "$result_path/docker_info.txt"', self.text)


@unittest.skipIf(os.name == "nt" or shutil.which("bash") is None, "bash runtime tests run on Linux/macOS")
class ArchitectureHelperRuntimeTests(unittest.TestCase):
    def bash(self, script, path_prefix=None):
        env = dict(os.environ)
        if path_prefix:
            env["PATH"] = f"{path_prefix}{os.pathsep}{env['PATH']}"
        return subprocess.run(["bash", "-c", f'source "{ARCH_HELPER}"; {script}'],
                              text=True, capture_output=True, env=env, check=False)

    def test_architectures_value_matching(self):
        cases = [("", "arm64", 0), ("amd64", "arm64", 1), ("amd64", "amd64", 0),
                 ("AMD64, ARM64", "arm64", 0), ("[amd64]", "amd64", 0), ("amd64 arm64", "arm64", 0)]
        for value, platform, expected in cases:
            with self.subTest(value=value, platform=platform):
                result = self.bash(f'dl4me_architectures_include "{value}" {platform}')
                self.assertEqual(result.returncode, expected)

    def test_host_platform_follows_the_docker_daemon(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "docker"
            for arch, expected in (("aarch64", "arm64"), ("x86_64", "amd64")):
                fake.write_text(f"#!/bin/bash\necho {arch}\n", encoding="utf-8")
                fake.chmod(0o755)
                with self.subTest(arch=arch):
                    self.assertEqual(self.bash("dl4me_host_platform", tmp).stdout.strip(), expected)

    def test_unavailable_message_names_arm_computers(self):
        result = self.bash('dl4me_platform_unavailable_message CARE_3D_DL4Mic arm64 amd64')
        self.assertIn("not available for ARM computers", result.stdout)


class StatusTests(unittest.TestCase):
    CONFIG = textwrap.dedent("""\
        name: Demo Notebook
        version: 1.0.0
        config:
          dl4miceverywhere:
            notebook_version: 1.0.0
            docker_hub_image: demo-z1.0.0-d2.3.0
            architectures: amd64
        """)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        config = self.root / "notebooks" / "ZeroCostDL4Mic_notebooks" / "Demo_DL4Mic" / "configuration.yaml"
        config.parent.mkdir(parents=True)
        config.write_text(self.CONFIG, encoding="utf-8")
        (self.root / ".tools").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, **overrides):
        values = dict(
            repo_root=str(self.root), status_file=".tools/notebook-build-status.json",
            config="notebooks/ZeroCostDL4Mic_notebooks/Demo_DL4Mic/configuration.yaml",
            docker_tag="demo-z1.0.0-d2.3.0",
            amd64_build="success", amd64_smoke="success", amd64_generated_at="2026-12-10T10:00:00Z",
            gpu_build="success", gpu_smoke="success", gpu_generated_at="2026-12-10T10:10:00Z",
            arm64_build="", arm64_smoke="", arm64_generated_at="",
            multi_manifest="not_run", amd64_manifest="not_run", arm64_manifest="not_run",
            release_manifest="success", release_scope="amd64", gpu_manifest="success",
            arm64_supported="false", amd64_lock_sha256="a" * 64, arm64_lock_sha256="",
            attempted_at="2026-12-10T10:20:00Z", run_url="https://example/run/1", commit_sha="abc",
        )
        values.update(overrides)
        notebook_status.record_release(Namespace(**values))
        data = json.loads((self.root / ".tools/notebook-build-status.json").read_text(encoding="utf-8"))
        return data["notebooks"]["notebooks/ZeroCostDL4Mic_notebooks/Demo_DL4Mic/configuration.yaml"]["releases"]["demo-z1.0.0-d2.3.0"]

    def test_unsupported_arm64_is_recorded_as_not_supported(self):
        release = self.record()
        self.assertEqual(release["architectures"]["arm64"]["build_status"], "not_supported")
        self.assertEqual(release["architectures"]["arm64"]["smoke_status"], "not_supported")
        self.assertEqual(release["published_architectures"], ["amd64"])

    def test_lock_sha_is_recorded_for_built_images_only(self):
        release = self.record(arm64_supported="true", arm64_build="success", arm64_smoke="success",
                              arm64_lock_sha256="b" * 64, release_scope="multi")
        self.assertEqual(release["architectures"]["amd64"]["lock_sha256"], "a" * 64)
        self.assertEqual(release["architectures"]["gpu"]["lock_sha256"], "a" * 64)
        self.assertEqual(release["architectures"]["arm64"]["lock_sha256"], "b" * 64)
        rerun = self.record(amd64_build="skipped", amd64_smoke="skipped", gpu_build="skipped",
                            gpu_smoke="skipped", arm64_supported="true", arm64_build="skipped",
                            arm64_smoke="skipped", amd64_lock_sha256="c" * 64, arm64_lock_sha256="d" * 64,
                            release_manifest="skipped", gpu_manifest="skipped")
        self.assertEqual(rerun["architectures"]["amd64"]["lock_sha256"], "a" * 64)

    def test_report_shows_not_supported_from_the_configuration(self):
        notebook_status.render_report(Namespace(
            repo_root=str(self.root), status_file=".tools/notebook-build-status.json",
            report_file=".tools/test-notebooks.md"))
        report = (self.root / ".tools/test-notebooks.md").read_text(encoding="utf-8")
        self.assertEqual(report.count("➖ Not supported"), 2)
        self.assertIn("not built for this architecture", report)


class CompareImageLockTests(unittest.TestCase):
    LOCK = textwrap.dedent("""\
        # AUTO-GENERATED BY DL4MicEverywhere - DO NOT EDIT
        # dl4me-lock-format: 1

        numpy==1.26.0 \\
            --hash=sha256:aaaa
        scikit_image==0.22.0 ; platform_machine == "aarch64" \\
            --hash=sha256:bbbb
        tensorflow-cpu-aws==2.15.0 \\
            --hash=sha256:cccc
        """)
    FREEZE = "numpy==1.26.0\nscikit-image==0.22\ntensorflow-cpu-aws==2.15.0\npip==24.0\nsetuptools==69.0.0\nwheel==0.42.0\n"

    def test_same_versions_are_equivalent(self):
        result = compare_image_lock.compare(self.LOCK, self.FREEZE)
        self.assertEqual(result["status"], "equivalent", result)
        self.assertEqual(result["locked_packages"], 3)

    def test_same_lock_file_is_identical(self):
        info = 'REQUIREMENTS_LOCK_SHA256="' + "e" * 64 + '"'
        result = compare_image_lock.compare(self.LOCK, self.FREEZE, info, "e" * 64)
        self.assertEqual(result["status"], "identical")

    def test_differences_are_listed(self):
        freeze = self.FREEZE.replace("numpy==1.26.0", "numpy==1.26.4").replace("tensorflow-cpu-aws==2.15.0\n", "")
        freeze += "extra-package==1.0\n"
        result = compare_image_lock.compare(self.LOCK, freeze)
        self.assertEqual(result["status"], "differs")
        self.assertEqual(result["mismatched"], ["numpy: lock 1.26.0, image 1.26.4"])
        self.assertEqual(result["missing"], ["tensorflow-cpu-aws"])
        self.assertEqual(result["extra"], ["extra-package"])


if __name__ == "__main__":
    unittest.main()
