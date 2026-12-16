"""Docker is checked before every build, and one all-images run happens at a time.

Covers what went wrong in the 2.3.1 image release (2026-12-14/15):
* the self-hosted ARM64 runner had no Docker (Colima was not running), so every
  ARM64 build failed at its first docker command;
* the self-hosted and GitHub-hosted "all images" workflows ran at once and
  raced to publish the same tags.

The publication rule itself is unchanged and checked here as well: a release
is promoted from whichever of AMD64/ARM64 passed its smoke test, and nothing
is published when none passed (the maintainer's decision for the validation
gating, PR #67).

The promote step and the Docker check are run here for real, with fake
`docker`, `python3` (the tag guard) and `colima` commands.
"""

from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
ENSURE_DOCKER = REPO_ROOT / ".tools" / "bash_tools" / "ensure_docker_daemon.sh"
BUILD_WORKFLOWS = [
    "build_docker_images_aux.yml",
    "build_docker_images_new_config.yml",
    "gh_hosted_build_docker_images_aux.yml",
    "gh_hosted_build_docker_images_new_config.yml",
]
ALL_IMAGES_WORKFLOWS = ["build_docker_images_all.yml", "gh_hosted_build_docker_images_all.yml"]
BUILD_JOBS = ("build_amd64", "build_gpu", "build_arm64")
DOCKER_CHECK = "Make sure Docker is running"
AMD64 = "sha256:" + "a" * 64
ARM64 = "sha256:" + "b" * 64
BASH = shutil.which("bash")


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def write_command(folder, name, body):
    path = Path(folder) / name
    path.write_text("#!/bin/bash\n" + textwrap.dedent(body), encoding="utf-8", newline="\n")
    path.chmod(0o755)


def bash_path(path):
    """A path bash understands (Git Bash on Windows needs /c/... paths)."""
    text = str(path)
    if os.name == "nt" and len(text) > 1 and text[1] == ":":
        text = "/" + text[0].lower() + text[2:].replace("\\", "/")
    return text


def run_bash(script, env, fake_bin):
    """Runs *script* with the fake commands in *fake_bin* first on the PATH."""
    full_env = dict(os.environ, **env)
    full_env["FAKE_BIN"] = bash_path(fake_bin)
    command = [BASH, "-c", 'export PATH="$FAKE_BIN:$PATH"; ' + script]
    return subprocess.run(command, text=True, capture_output=True, env=full_env, cwd=str(REPO_ROOT), check=False)


class ReleaseWorkflowTests(unittest.TestCase):
    def test_release_is_promoted_from_whichever_architecture_passed(self):
        for name in BUILD_WORKFLOWS:
            release = load(name)["jobs"]["publish_release"]
            with self.subTest(workflow=name):
                self.assertIn("(needs.build_amd64.outputs.amd64_digest != '' || "
                              "needs.build_arm64.outputs.arm64_digest != '')", release["if"])

    def test_configuration_and_gpu_follow_only_a_published_release(self):
        for name in BUILD_WORKFLOWS:
            jobs = load(name)["jobs"]
            with self.subTest(workflow=name):
                self.assertIn("needs.publish_release.result == 'success'", jobs["update_config"]["if"])
                self.assertIn("needs.publish_release.result == 'success'", jobs["publish_gpu"]["if"])

    def test_docker_is_checked_before_every_build(self):
        for name in BUILD_WORKFLOWS:
            jobs = load(name)["jobs"]
            for job_name in BUILD_JOBS:
                names = [s.get("name") for s in jobs[job_name]["steps"]]
                with self.subTest(workflow=name, job=job_name):
                    self.assertIn(DOCKER_CHECK, names)
                    check = names.index(DOCKER_CHECK)
                    self.assertLess(check, names.index("Set up QEMU"))
                    step = jobs[job_name]["steps"][check]
                    self.assertEqual(step["run"], "bash .tools/bash_tools/ensure_docker_daemon.sh")
        for name in ("verify_published_arm64_locks.yml", "gh_hosted_verify_published_arm64_locks.yml"):
            names = [s.get("name") for s in load(name)["jobs"]["verify"]["steps"]]
            with self.subTest(workflow=name):
                self.assertLess(names.index(DOCKER_CHECK), len(names) - 1)

    def test_one_all_images_run_at_a_time_on_either_runner(self):
        groups = []
        for name in ALL_IMAGES_WORKFLOWS:
            concurrency = load(name)["concurrency"]
            with self.subTest(workflow=name):
                self.assertFalse(concurrency["cancel-in-progress"])
            groups.append(concurrency["group"])
        self.assertEqual(groups, ["dl4me-build-all-docker-images"] * 2)


@unittest.skipIf(BASH is None, "bash is not available")
class PromoteStepTests(unittest.TestCase):
    """Runs the publish_release promote script with fake docker and tag guard."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.docker_log = self.dir / "docker.log"
        # The tag guard writes its decision to the file after --github-output.
        write_command(self.bin, "python3", """\
            while [ $# -gt 0 ]; do
              if [ "$1" = --github-output ]; then echo "action=${FAKE_ACTION:-create}" >> "$2"; fi
              shift
            done
            """)
        write_command(self.bin, "docker", 'echo "docker $*" >> "$DOCKER_LOG"\n')
        self.script = next(s for s in load("build_docker_images_aux.yml")["jobs"]["publish_release"]["steps"]
                           if s.get("id") == "promote")["run"]

    def tearDown(self):
        self.tmp.cleanup()

    def promote(self, amd64="", arm64=""):
        output = self.dir / "github_output"
        output.write_text("", encoding="utf-8")
        env = {
            "REPOSITORY": "henriqueslab/dl4miceverywhere",
            "DOCKER_TAG": "demo-z1.0.0-d2.3.2",
            "LATEST_TAG": "demo-latest",
            "AMD64_DIGEST": amd64,
            "ARM64_DIGEST": arm64,
            "GITHUB_OUTPUT": bash_path(output),
            "RUNNER_TEMP": bash_path(self.dir),
            "DOCKER_LOG": bash_path(self.docker_log),
        }
        result = run_bash(self.script, env, self.bin)
        docker = self.docker_log.read_text(encoding="utf-8") if self.docker_log.exists() else ""
        return result, docker, output.read_text(encoding="utf-8")

    def test_both_architectures_are_published_with_latest(self):
        result, docker, output = self.promote(AMD64, ARM64)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("-t henriqueslab/dl4miceverywhere:demo-z1.0.0-d2.3.2", docker)
        self.assertIn("-t henriqueslab/dl4miceverywhere:demo-latest", docker)
        self.assertIn("henriqueslab/dl4miceverywhere@" + AMD64, docker)
        self.assertIn("henriqueslab/dl4miceverywhere@" + ARM64, docker)
        self.assertIn("scope=multi", output)

    def test_only_amd64_passed_publishes_amd64(self):
        result, docker, output = self.promote(amd64=AMD64)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("henriqueslab/dl4miceverywhere@" + AMD64, docker)
        self.assertNotIn(ARM64, docker)
        self.assertIn("scope=amd64", output)

    def test_only_arm64_passed_publishes_arm64(self):
        result, docker, output = self.promote(arm64=ARM64)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("henriqueslab/dl4miceverywhere@" + ARM64, docker)
        self.assertNotIn(AMD64, docker)
        self.assertIn("scope=arm64", output)

    def test_nothing_passed_publishes_nothing(self):
        result, docker, _ = self.promote()
        self.assertEqual(result.returncode, 1)
        self.assertIn("No validated image to publish", result.stdout)
        self.assertEqual(docker, "")

    def test_same_images_already_published_push_nothing(self):
        os.environ["FAKE_ACTION"] = "unchanged"
        try:
            result, docker, _ = self.promote(AMD64, ARM64)
        finally:
            del os.environ["FAKE_ACTION"]
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(docker, "")


@unittest.skipIf(BASH is None, "bash is not available")
class EnsureDockerDaemonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.started = self.dir / "colima_started"
        # docker answers only once the fake Colima has started (or when told to).
        write_command(self.bin, "docker", """\
            if [ "${DOCKER_UP:-0}" = 1 ] || [ -e "$COLIMA_MARKER" ]; then exit 0; fi
            echo "failed to connect to the docker API" >&2
            exit 1
            """)

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, **env):
        values = {"COLIMA_MARKER": bash_path(self.started), "DL4ME_DOCKER_WAIT_SECONDS": "10"}
        values.update(env)
        return run_bash("bash " + bash_path(ENSURE_DOCKER), values, self.bin)

    def add_colima(self, starts=True):
        # A started Colima records the RUNNER_TRACKING_ID it was given.
        body = 'if [ "$1" = start ]; then printf "%s" "${RUNNER_TRACKING_ID-unset}" > "$COLIMA_MARKER"; fi\n' \
            if starts else 'if [ "$1" = start ]; then exit 1; fi\n'
        write_command(self.bin, "colima", body)

    def test_running_docker_passes(self):
        result = self.run_check(DOCKER_UP="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Docker is running.", result.stdout)

    def test_colima_is_started_when_docker_is_down(self):
        self.add_colima()
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Starting Colima", result.stdout)
        self.assertTrue(self.started.exists())

    def test_colima_outlives_the_job_that_started_it(self):
        # The runner stops processes carrying its tracking id when a job ends.
        self.add_colima()
        result = self.run_check(RUNNER_TRACKING_ID="github_1234")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.started.read_text(encoding="utf-8"), "")

    def test_docker_that_cannot_start_stops_the_job_with_an_explanation(self):
        self.add_colima(starts=False)
        result = self.run_check(DL4ME_DOCKER_WAIT_SECONDS="0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::Docker is not running on this runner", result.stdout)

    @unittest.skipIf(shutil.which("colima") is not None, "Colima is installed on the test host")
    def test_without_colima_the_job_stops(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("colima start", result.stdout)


if __name__ == "__main__":
    unittest.main()
