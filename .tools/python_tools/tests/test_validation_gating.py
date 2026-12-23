"""A failed validation must never lead to a published image or a launched notebook.

Covers:
* post_build_test.sh: a failed `pip check` is never reported as success;
* validate_image.sh: what the launcher does with each validation result;
* Linux_launch.sh: every launched image goes through that validation first;
* the 4 build workflows (self-hosted/GitHub-hosted, aux/new-config): images are
  pushed only as candidates and promoted only from digests whose smoke test passed;
* notebook_status.py: promotion results are recorded, and a rerun that builds
  only the missing target keeps the earlier successes.
"""

from argparse import Namespace
from pathlib import Path
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
BASH_TOOLS = REPO_ROOT / ".tools" / "bash_tools"
POST_BUILD = BASH_TOOLS / "post_build_test.sh"
VALIDATE = BASH_TOOLS / "validate_image.sh"
LINUX = REPO_ROOT / "Linux_launch.sh"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
BUILD_WORKFLOWS = [
    "build_docker_images_aux.yml",
    "build_docker_images_new_config.yml",
    "gh_hosted_build_docker_images_aux.yml",
    "gh_hosted_build_docker_images_new_config.yml",
]
BUILD_JOBS = {"build_amd64": "amd64", "build_gpu": "gpu", "build_arm64": "arm64"}
REPOSITORY = "henriqueslab/dl4miceverywhere"

sys.path.insert(0, str(REPO_ROOT / ".tools" / "python_tools"))
import notebook_status  # noqa: E402

ON_LINUX = sys.platform.startswith("linux")

# Fake `docker`: every call is logged; `pip check` exits with $FAKE_PIP_CHECK.
FAKE_DOCKER = """\
echo "$*" >> "$FAKE_LOG"
case "$*" in
    *"pip check"*)
        if [ "${FAKE_PIP_CHECK:-0}" -ne 0 ]; then
            echo "demo 1.0 has requirement numpy<2, but you have numpy 2.1."
            exit "$FAKE_PIP_CHECK"
        fi
        echo "No broken requirements found."
        ;;
    *) echo "fake output" ;;
esac
exit 0
"""


class FakeCommands:
    """Temporary directory of fake executables placed first on PATH."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.log = self.path / "calls.log"
        self.log.write_text("", encoding="utf-8")

    def add(self, name, body):
        script = self.path / name
        script.write_text("#!/bin/sh\n" + textwrap.dedent(body), encoding="utf-8", newline="\n")
        script.chmod(0o755)

    def env(self, **extra):
        env = os.environ.copy()
        env["PATH"] = f"{self.path}:{env['PATH']}"
        env["FAKE_LOG"] = str(self.log)
        env.update({key: str(value) for key, value in extra.items()})
        return env

    def calls(self):
        return self.log.read_text(encoding="utf-8")

    def cleanup(self):
        self.tmp.cleanup()


@unittest.skipUnless(ON_LINUX, "Runtime checks use Linux bash semantics")
class PostBuildDependencyCheckTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeCommands()
        self.fake.add("docker", FAKE_DOCKER)

    def tearDown(self):
        self.fake.cleanup()

    def run_check(self, strict, pip_status):
        return subprocess.run(
            ["bash", str(POST_BUILD), "demo:tag", "0", str(strict)],
            text=True, capture_output=True, env=self.fake.env(FAKE_PIP_CHECK=pip_status), check=False,
        )

    def test_injected_dependency_failure_fails_in_strict_mode(self):
        result = self.run_check(strict=1, pip_status=1)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("Post-build checks: OK", result.stdout)

    def test_injected_dependency_failure_is_not_validated_in_diagnose_mode(self):
        result = self.run_check(strict=0, pip_status=1)
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertNotIn("Post-build checks: OK", result.stdout)
        self.assertIn("Post-build checks: NOT VALIDATED", result.stdout)
        self.assertIn("numpy", result.stdout)  # pip's report is kept
        # Diagnose mode keeps going, so later problems are reported too.
        self.assertIn("jupyter --version", self.fake.calls())

    def test_passing_image_reports_ok(self):
        for strict in (0, 1):
            with self.subTest(strict=strict):
                result = self.run_check(strict=strict, pip_status=0)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn("Post-build checks: OK", result.stdout)


@unittest.skipUnless(ON_LINUX, "Runtime checks use Linux bash semantics")
class LaunchValidationTests(unittest.TestCase):
    """dl4me_validate_image runs the real post_build_test.sh against a fake docker."""

    def setUp(self):
        self.fake = FakeCommands()
        self.fake.add("docker", FAKE_DOCKER)
        # Fake Tk dialog: prints the answer given in $FAKE_WISH_ANSWER.
        self.fake.add("wish", 'echo "$*" >> "$FAKE_LOG.wish"\necho "${FAKE_WISH_ANSWER:-0}"\n')

    def tearDown(self):
        self.fake.cleanup()

    def validate(self, *, flag_build, historical, gui=0, pip_status=0, stdin="", wish_answer=0):
        script = (
            f'source "{VALIDATE}"\n'
            f'dl4me_validate_image demo:tag 0 {flag_build} {historical} {gui}\n'
            'rc=$?\n'
            'echo "rc=$rc"\n'
            'echo "validation=$DL4ME_VALIDATION_STATUS"\n'
        )
        result = subprocess.run(
            ["bash", "-c", script], input=stdin, text=True, capture_output=True,
            env=self.fake.env(FAKE_PIP_CHECK=pip_status, FAKE_WISH_ANSWER=wish_answer), check=False,
        )
        rc = int(re.search(r"^rc=(\d+)$", result.stdout, re.MULTILINE).group(1))
        validation = re.search(r"^validation=(.*)$", result.stdout, re.MULTILINE).group(1)
        return rc, validation, result.stdout + result.stderr

    def test_passing_images_launch_for_build_pull_and_reuse(self):
        for flag_build in (1, 2, 3):
            for historical in (0, 1):
                with self.subTest(flag_build=flag_build, historical=historical):
                    rc, validation, _ = self.validate(flag_build=flag_build, historical=historical)
                    self.assertEqual(rc, 0)
                    self.assertEqual(validation, "passed")

    def test_injected_dependency_failure_blocks_current_images(self):
        for flag_build in (1, 2, 3):
            with self.subTest(flag_build=flag_build):
                rc, validation, output = self.validate(flag_build=flag_build, historical=0, pip_status=1)
                self.assertEqual(rc, 99)
                self.assertEqual(validation, "")
                self.assertIn("so it is not launched", output)
                self.assertNotIn("Post-build checks: OK", output)

    def test_current_images_are_never_offered_an_override(self):
        rc, _, _ = self.validate(flag_build=3, historical=0, gui=1, pip_status=1, wish_answer=1)
        self.assertEqual(rc, 99)
        self.assertFalse(Path(str(self.fake.log) + ".wish").exists())

    def test_older_version_requires_an_explicit_choice(self):
        rc, validation, output = self.validate(flag_build=3, historical=1, pip_status=1, stdin="\n")
        self.assertEqual(rc, 94)
        self.assertEqual(validation, "")
        self.assertIn("cancelled", output)

        rc, validation, _ = self.validate(flag_build=3, historical=1, pip_status=1, stdin="n\n")
        self.assertEqual(rc, 94)

        rc, validation, output = self.validate(flag_build=1, historical=1, pip_status=1, stdin="y\n")
        self.assertEqual(rc, 0)
        self.assertTrue(validation.startswith("NOT VALIDATED"), validation)
        self.assertIn("WARNING: Image validation: NOT VALIDATED", output)

    def test_older_version_gui_dialog(self):
        rc, _, _ = self.validate(flag_build=3, historical=1, gui=1, pip_status=1, wish_answer=0)
        self.assertEqual(rc, 94)
        rc, validation, _ = self.validate(flag_build=3, historical=1, gui=1, pip_status=1, wish_answer=1)
        self.assertEqual(rc, 0)
        self.assertTrue(validation.startswith("NOT VALIDATED"))
        self.assertIn("unvalidated_image_gui.tcl", Path(str(self.fake.log) + ".wish").read_text())

    def test_other_failures_block_even_older_versions(self):
        # A Python that does not start (exit 1) is never overridable.
        self.fake.add("docker", 'case "$*" in *"python --version"*) exit 1 ;; esac\nexit 0\n')
        rc, validation, _ = self.validate(flag_build=3, historical=1, pip_status=0, stdin="y\n")
        self.assertEqual(rc, 99)
        self.assertEqual(validation, "")


class LauncherWiringTests(unittest.TestCase):
    def test_validation_runs_before_the_container_and_stops_on_failure(self):
        text = LINUX.read_text(encoding="utf-8")
        call = text.index('dl4me_validate_image "$docker_tag" "$flag_gpu" "$flag_build" "$flag_version_selected" "$flag_gui"')
        self.assertLess(call, text.index("docker run -it"))
        block = text[call:call + 400]
        self.assertIn('controlled_exit "$DL4ME_STATUS_USER_CANCELLED"', block)
        self.assertIn('exit "$DL4ME_STATUS_POST_BUILD_FAILED"', block)
        self.assertIn('"Image validation:\\n\\t$DL4ME_VALIDATION_STATUS"', text)

    def test_post_build_never_prints_ok_after_a_failed_dependency_check(self):
        text = POST_BUILD.read_text(encoding="utf-8")
        self.assertNotIn("DL4MicEverywhere continues", text)
        ending = text[text.rindex('if [ "$dependency_check_failed" -eq 1 ]; then'):]
        self.assertLess(ending.index("exit 3"), ending.index("Post-build checks: OK"))

    def test_override_dialog_defaults_to_cancel(self):
        text = (REPO_ROOT / ".tools" / "tcl_tools" / "unvalidated_image_gui.tcl").read_text(encoding="utf-8")
        self.assertIn("wm protocol . WM_DELETE_WINDOW {finish 0}", text)
        self.assertIn('-text "Cancel" -command {finish 0} -default active', text)
        self.assertIn('-text "Launch anyway (not validated)" -command {finish 1}', text)


class WorkflowGatingTests(unittest.TestCase):
    """Static checks on every build workflow (self-hosted and GitHub-hosted)."""

    def workflows(self):
        for name in BUILD_WORKFLOWS:
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            yield name, text, yaml.safe_load(text)

    @staticmethod
    def step(job, step_id):
        matches = [s for s in job["steps"] if s.get("id") == step_id]
        assert len(matches) == 1, step_id
        return matches[0]

    def test_no_step_may_turn_a_failure_into_success(self):
        for name, _, data in self.workflows():
            for job_name, job in data["jobs"].items():
                for step in job.get("steps", []):
                    with self.subTest(workflow=name, job=job_name, step=step.get("name")):
                        self.assertNotIn("continue-on-error", step)
                self.assertNotIn("continue-on-error", job)

    def test_builds_push_only_candidate_tags(self):
        for name, _, data in self.workflows():
            pushes = [
                (job_name, step)
                for job_name, job in data["jobs"].items()
                for step in job.get("steps", [])
                if str(step.get("uses", "")).startswith("docker/build-push-action")
            ]
            self.assertEqual(sorted(j for j, _ in pushes), sorted(BUILD_JOBS))
            for job_name, step in pushes:
                key = BUILD_JOBS[job_name]
                with self.subTest(workflow=name, job=job_name):
                    self.assertEqual(
                        step["with"]["tags"],
                        f"{REPOSITORY}:${{{{ needs.get_arguments.outputs.docker_tag }}}}-{key}-candidate",
                    )

    def test_smoke_test_checks_the_built_digest_and_gates_the_output(self):
        for name, _, data in self.workflows():
            for job_name, key in BUILD_JOBS.items():
                job = data["jobs"][job_name]
                with self.subTest(workflow=name, job=job_name):
                    ids = [s.get("id") for s in job["steps"]]
                    build, smoke, validated = ids.index(f"build_{key}"), ids.index(f"smoke_{key}"), ids.index(f"validated_{key}")
                    self.assertLess(build, smoke)
                    self.assertLess(smoke, validated)
                    smoke_step = self.step(job, f"smoke_{key}")
                    self.assertEqual(smoke_step["env"]["IMAGE"], f"{REPOSITORY}@${{{{ steps.build_{key}.outputs.digest }}}}")
                    self.assertIn('docker pull "$IMAGE"', smoke_step["run"])
                    self.assertIn('post_build_test.sh "$IMAGE" 0 0 || status=$?', smoke_step["run"])
                    self.assertIn('exit "$status"', smoke_step["run"])
                    validated_step = self.step(job, f"validated_{key}")
                    # No `if`: it runs only when the build and the smoke test succeeded.
                    self.assertNotIn("if", validated_step)
                    self.assertIn('echo "digest=$DIGEST" >> "$GITHUB_OUTPUT"', validated_step["run"])
                    self.assertEqual(job["outputs"][f"{key}_digest"], f"${{{{ steps.validated_{key}.outputs.digest }}}}")
                    # Keyed by the release, not the config path (callers spell it differently).
                    self.assertEqual(
                        job["concurrency"]["group"],
                        f"dl4me-build-${{{{ needs.get_arguments.outputs.docker_tag }}}}-{key}",
                    )
                    self.assertFalse(job["concurrency"]["cancel-in-progress"])

    def test_promotion_uses_only_validated_digests(self):
        for name, text, data in self.workflows():
            jobs = data["jobs"]
            with self.subTest(workflow=name):
                self.assertNotIn("build_multi_architecture", jobs)
                self.assertNotIn("build_only_amd64", jobs)
                self.assertNotIn("build_only_arm64", jobs)
                # A final tag is never read or written from a candidate or arch tag.
                for suffix in ("-amd64 ", "-arm64 ", "-gpu-candidate", "-amd64-candidate", "-arm64-candidate"):
                    for line in text.splitlines():
                        if "imagetools" in line or line.strip().startswith(("-t ", '"$REPOSITORY')):
                            self.assertNotIn(suffix.strip(), line)
                imagetools_jobs = sorted(
                    job_name for job_name, job in jobs.items()
                    if any("imagetools create" in str(s.get("run", "")) for s in job.get("steps", []))
                )
                self.assertEqual(imagetools_jobs, ["publish_gpu", "publish_release"])

                release = jobs["publish_release"]
                self.assertIn("needs.build_amd64.outputs.amd64_digest != ''", release["if"])
                self.assertIn("needs.build_arm64.outputs.arm64_digest != ''", release["if"])
                self.assertNotRegex(release["if"], r"needs\.build_\w+\.result")
                promote = self.step(release, "promote")
                self.assertEqual(promote["env"]["AMD64_DIGEST"], "${{ needs.build_amd64.outputs.amd64_digest }}")
                self.assertEqual(promote["env"]["ARM64_DIGEST"], "${{ needs.build_arm64.outputs.arm64_digest }}")
                self.assertIn('sources+=("$REPOSITORY@$digest")', promote["run"])
                self.assertIn('-t "$REPOSITORY:$DOCKER_TAG"', promote["run"])
                self.assertIn('-t "$REPOSITORY:$LATEST_TAG"', promote["run"])

                gpu = jobs["publish_gpu"]
                self.assertIn("needs.build_gpu.outputs.gpu_digest != ''", gpu["if"])
                self.assertNotRegex(gpu["if"], r"needs\.build_\w+\.result")
                gpu_run = "\n".join(str(s.get("run", "")) for s in gpu["steps"])
                self.assertIn('imagetools create -t "$REPOSITORY:$DOCKER_TAG-gpu" "$REPOSITORY@$GPU_DIGEST"', gpu_run)
                # Only publish_gpu creates the -gpu tag.
                self.assertEqual(text.count("-t \"$REPOSITORY:$DOCKER_TAG-gpu\""), 1)

    def test_configuration_update_waits_for_the_release(self):
        for name, _, data in self.workflows():
            job = data["jobs"]["update_config"]
            with self.subTest(workflow=name):
                self.assertEqual(job["needs"], ["publish_release"])
                self.assertEqual(job["if"], "${{ always() && needs.publish_release.result == 'success' }}")

    def test_failures_are_still_recorded(self):
        for name, _, data in self.workflows():
            job = data["jobs"]["update_test_notebook_status"]
            with self.subTest(workflow=name):
                self.assertIn("always()", job["if"])
                for needed in ("build_amd64", "build_gpu", "build_arm64", "publish_release", "publish_gpu"):
                    self.assertIn(needed, job["needs"])
                self.assertEqual(job["with"]["release_manifest"], "${{ needs.publish_release.result }}")
                self.assertEqual(job["with"]["gpu_manifest"], "${{ needs.publish_gpu.result }}")
                self.assertEqual(job["with"]["gpu_smoke"], "${{ needs.build_gpu.outputs.gpu_smoke }}")

    def test_tag_guard_checks_release_and_gpu_separately(self):
        for name, _, data in self.workflows():
            jobs = data["jobs"]
            with self.subTest(workflow=name):
                guard = self.step(jobs["get_arguments"], "tag_guard")
                self.assertIn("--with-gpu", guard["run"])
                self.assertIn('--github-output "$GITHUB_OUTPUT"', guard["run"])
                self.assertIn("release_exists != 'true'", jobs["build_amd64"]["if"])
                self.assertIn("release_exists != 'true'", jobs["build_arm64"]["if"])
                self.assertIn("gpu_exists != 'true'", jobs["build_gpu"]["if"])

    def test_failure_injection_happens_after_the_real_smoke_test(self):
        for name, _, data in self.workflows():
            with self.subTest(workflow=name):
                self.assertEqual(data[True]["workflow_call"]["inputs"]["inject_smoke_failure"]["default"], "none")
                for job_name, key in BUILD_JOBS.items():
                    run = self.step(data["jobs"][job_name], f"smoke_{key}")["run"]
                    self.assertLess(run.index("post_build_test.sh"), run.index("INJECT_SMOKE_FAILURE"))
                    self.assertIn(f"all|{key})", run)


class StatusRecordingTests(unittest.TestCase):
    CONFIG = textwrap.dedent("""\
        name: Demo Notebook
        version: 1.2.3
        config:
          dl4miceverywhere:
            notebook_version: 1.2.3
            docker_hub_image: demo-z1.2.3-d2.3.0
        """)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = self.root / "notebooks" / "ZeroCostDL4Mic_notebooks" / "Demo_DL4Mic" / "configuration.yaml"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(self.CONFIG, encoding="utf-8")
        (self.root / ".tools").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, **overrides):
        values = dict(
            repo_root=str(self.root), status_file=".tools/notebook-build-status.json",
            config="notebooks/ZeroCostDL4Mic_notebooks/Demo_DL4Mic/configuration.yaml",
            docker_tag="demo-z1.2.3-d2.3.0",
            amd64_build="success", amd64_smoke="success", amd64_generated_at="2026-12-10T10:00:00Z",
            gpu_build="success", gpu_smoke="failure", gpu_generated_at="2026-12-10T10:10:00Z",
            arm64_build="success", arm64_smoke="success", arm64_generated_at="2026-12-10T10:05:00Z",
            multi_manifest="not_run", amd64_manifest="not_run", arm64_manifest="not_run",
            release_manifest="success", release_scope="multi", gpu_manifest="skipped",
            attempted_at="2026-12-10T10:20:00Z", run_url="https://example/run/1", commit_sha="abc",
        )
        values.update(overrides)
        notebook_status.record_release(Namespace(**values))
        data = json.loads((self.root / ".tools/notebook-build-status.json").read_text(encoding="utf-8"))
        return data["notebooks"]["notebooks/ZeroCostDL4Mic_notebooks/Demo_DL4Mic/configuration.yaml"]["releases"]["demo-z1.2.3-d2.3.0"]

    def test_failed_gpu_candidate_is_recorded_as_not_published(self):
        release = self.record()
        self.assertEqual(release["manifest_status"], "success")
        self.assertEqual(release["published_architectures"], ["amd64", "arm64"])
        self.assertEqual(release["architectures"]["gpu"]["smoke_status"], "failure")
        self.assertEqual(release["gpu_manifest_status"], "skipped")
        self.assertEqual(release["architectures"]["gpu"]["image_tag"], "demo-z1.2.3-d2.3.0-gpu-candidate")

    def test_gpu_only_rerun_keeps_the_published_release(self):
        self.record()
        release = self.record(
            amd64_build="skipped", amd64_smoke="skipped", arm64_build="skipped", arm64_smoke="skipped",
            gpu_build="success", gpu_smoke="success", release_manifest="skipped", release_scope="",
            gpu_manifest="success", attempted_at="2026-12-11T09:00:00Z",
        )
        self.assertEqual(release["manifest_status"], "success")
        self.assertEqual(release["architectures"]["amd64"]["build_status"], "success")
        self.assertEqual(release["architectures"]["amd64"]["smoke_status"], "success")
        self.assertEqual(release["architectures"]["gpu"]["smoke_status"], "success")
        self.assertEqual(release["gpu_manifest_status"], "success")

    def test_a_refused_rerun_does_not_forget_the_published_release(self):
        # The tag guard refuses a second publication with other content, so the
        # publish jobs of a re-run report "failure". Without the earlier
        # success, the guard would let the tag be reused after its deletion.
        self.record(gpu_smoke="success", gpu_manifest="success")
        for outcome in ("failure", "cancelled", "skipped"):
            release = self.record(release_manifest=outcome, release_scope="", gpu_manifest=outcome,
                                  attempted_at="2026-12-11T09:00:00Z")
            self.assertEqual(release["manifest_status"], "success", outcome)
            self.assertEqual(release["gpu_manifest_status"], "success", outcome)
            self.assertEqual(release["published_architectures"], ["amd64", "arm64"], outcome)
        spec = importlib.util.spec_from_file_location("dockerhub_tag_guard", REPO_ROOT / ".tools/python_tools/dockerhub_tag_guard.py")
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        self.assertEqual(guard.published_tags_from_status(self.root / ".tools/notebook-build-status.json"),
                         {"demo-z1.2.3-d2.3.0", "demo-z1.2.3-d2.3.0-gpu"})

    def test_nothing_published_when_every_smoke_test_failed(self):
        release = self.record(
            amd64_smoke="failure", arm64_smoke="failure", release_manifest="skipped", release_scope="",
        )
        self.assertEqual(release["manifest_status"], "skipped")
        self.assertNotIn("published_architectures", release)


if __name__ == "__main__":
    unittest.main()
