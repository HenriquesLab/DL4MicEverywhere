from pathlib import Path
import re
import subprocess
import sys
import unittest


REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
GENERATOR = REPO_ROOT / ".tools" / "python_tools" / "generate_hosted_workflows.py"
HOSTED = sorted(WORKFLOWS.glob("gh_hosted_*.yml"))
AUTOMATIC_TRIGGERS = ("push:", "pull_request:", "release:", "schedule:")


def top_level_on_block(text):
    match = re.search(r"^on:\n(.*?)(?=^[A-Za-z_]+:)", text, re.MULTILINE | re.DOTALL)
    return match.group(1) if match else ""


class HostedWorkflowTests(unittest.TestCase):
    def test_every_self_hosted_workflow_has_a_hosted_copy(self):
        for path in sorted(WORKFLOWS.glob("*.yml")):
            if path.name.startswith("gh_hosted_"):
                continue
            text = path.read_text(encoding="utf-8")
            if "self-hosted" in re.sub(r"#.*", "", text):
                with self.subTest(workflow=path.name):
                    self.assertTrue((WORKFLOWS / f"gh_hosted_{path.name}").is_file())

    def test_hosted_copies_are_up_to_date(self):
        result = subprocess.run(
            [sys.executable, str(GENERATOR), "--check"],
            cwd=REPO_ROOT, text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_hosted_copies_use_only_github_hosted_runners(self):
        self.assertTrue(HOSTED)
        for path in HOSTED:
            text = re.sub(r"#.*", "", path.read_text(encoding="utf-8"))
            with self.subTest(workflow=path.name):
                self.assertNotIn("self-hosted", text)

    def test_hosted_copies_call_hosted_workflows_that_exist(self):
        for path in HOSTED:
            for target in re.findall(r"uses: \./\.github/workflows/(\S+\.yml)", path.read_text(encoding="utf-8")):
                with self.subTest(workflow=path.name, target=target):
                    self.assertTrue((WORKFLOWS / target).is_file())
                    target_text = (WORKFLOWS / target).read_text(encoding="utf-8")
                    self.assertNotIn("self-hosted", re.sub(r"#.*", "", target_text))

    def test_hosted_copies_never_start_automatically(self):
        # The self-hosted originals keep their push/release/schedule triggers;
        # a hosted copy firing on the same event would build and push twice.
        for path in HOSTED:
            on_block = top_level_on_block(path.read_text(encoding="utf-8"))
            with self.subTest(workflow=path.name):
                for trigger in AUTOMATIC_TRIGGERS:
                    self.assertNotIn(trigger, re.sub(r"#.*", "", on_block))

    def test_hosted_docker_builds_free_disk_space_first(self):
        for name in ("gh_hosted_build_docker_images_aux.yml", "gh_hosted_build_docker_images_new_config.yml"):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                # One per image job: CPU (AMD64), GPU and ARM64 are built separately.
                self.assertEqual(text.count("Free disk space on the GitHub-hosted runner"), 3)
                self.assertIn("runs-on: ubuntu-24.04-arm", text)
                self.assertIn("runs-on: ubuntu-24.04\n", text)


def jobs_with_runner_and_python(text):
    """(job, runs-on value, literal python-version values) for each top-level job."""
    jobs_block = text[text.index("\njobs:\n"):] if "\njobs:\n" in text else ""
    found = []
    for match in re.finditer(r"^  ([A-Za-z0-9_-]+):\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", jobs_block, re.MULTILINE | re.DOTALL):
        body = re.sub(r"#.*", "", match.group(2))
        runner = re.search(r"^    runs-on:\s*(.+)$", body, re.MULTILINE)
        versions = re.findall(r"python-version:\s*['\"]?(\d+\.\d+)['\"]?\s*$", body, re.MULTILINE)
        found.append((match.group(1), runner.group(1).strip() if runner else "", versions))
    return found


class RunnerPythonTests(unittest.TestCase):
    # setup-python has no Python 3.9 or older for Ubuntu 26.04, which
    # ubuntu-latest became in late 2026; such a job fails before it starts.
    def test_ubuntu_latest_jobs_do_not_set_up_python_3_9_or_older(self):
        checked = 0
        for path in sorted(WORKFLOWS.glob("*.y*ml")):
            for job, runner, versions in jobs_with_runner_and_python(path.read_text(encoding="utf-8")):
                if "ubuntu-latest" not in runner:
                    continue
                for version in versions:
                    checked += 1
                    with self.subTest(workflow=path.name, job=job):
                        self.assertGreaterEqual(tuple(int(part) for part in version.split(".")), (3, 10), runner)
        self.assertGreater(checked, 0)

    def test_jobs_that_need_python_3_9_run_on_ubuntu_24_04(self):
        # update_config writes each published tag into configuration.yaml,
        # which the launcher reads; check_keys validates pushed configurations.
        for name, job in (
            ("build_docker_images_aux.yml", "update_config"),
            ("build_docker_images_new_config.yml", "update_config"),
            ("build_docker_images_pushed_config.yaml", "check_keys"),
            ("gh_hosted_build_docker_images_aux.yml", "update_config"),
            ("gh_hosted_build_docker_images_new_config.yml", "update_config"),
            ("gh_hosted_build_docker_images_new_config.yml", "get_arguments"),
            ("gh_hosted_build_docker_images_all.yml", "list_configs"),
        ):
            jobs = {found[0]: found for found in jobs_with_runner_and_python((WORKFLOWS / name).read_text(encoding="utf-8"))}
            with self.subTest(workflow=name, job=job):
                self.assertIn(job, jobs)
                self.assertIn("3.9", jobs[job][2])
                self.assertIn("ubuntu-24.04", jobs[job][1])


class UpdatedNotebookWorkflowTests(unittest.TestCase):
    def test_arm64_job_uses_the_arm64_lock(self):
        # Same fix as build_docker_images_aux.yml: ARM64 images need their own lock.
        text = (WORKFLOWS / "build_docker_images_new_config.yml").read_text(encoding="utf-8")
        arm64 = text[text.index("\n  build_arm64:\n"):text.index("\n  publish_release:\n")]
        self.assertIn("--platform arm64", arm64)
        self.assertIn("/requirements.arm64.lock.txt", arm64)


if __name__ == "__main__":
    unittest.main()
