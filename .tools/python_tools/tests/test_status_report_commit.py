"""No notebook image status record is lost when many jobs record at once.

In the 2.3.1 release run, the status jobs shared a concurrency group; GitHub
keeps only one pending job per group and cancelled the others, so results
(Noise2Void_2D's, for one) were never recorded. Now there is no group, and
commit_status_report.sh records again on top of whatever another job pushed
first. These tests run it against real git repositories.
"""

from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / ".tools" / "bash_tools" / "commit_status_report.sh"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
STATUS = ".tools/notebook-build-status.json"
REPORT = ".tools/test-notebooks.md"
BASH = shutil.which("bash")
GIT = shutil.which("git")


def git(cwd, *args):
    return subprocess.run([GIT, *args], cwd=str(cwd), text=True, capture_output=True, check=True).stdout


@unittest.skipIf(BASH is None or GIT is None, "bash and git are needed")
class CommitStatusReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.origin = root / "origin.git"
        git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.job = self.clone("job")
        (self.job / ".tools").mkdir()
        (self.job / STATUS).write_text("records:\n", encoding="utf-8")
        (self.job / REPORT).write_text("# Report\n", encoding="utf-8")
        git(self.job, "add", ".")
        git(self.job, "commit", "-q", "-m", "start")
        git(self.job, "push", "-q", "origin", "HEAD:main")
        self.other = self.clone("other")
        self.marker = root / "raced"

    def tearDown(self):
        self.tmp.cleanup()

    def clone(self, name):
        path = Path(self.tmp.name) / name
        git(Path(self.tmp.name), "clone", "-q", str(self.origin), str(path))
        git(path, "config", "user.name", "test")
        git(path, "config", "user.email", "test@example.invalid")
        return path

    def record(self, line, races=0, attempts=5):
        """Runs the script in the job's clone; its command appends `line`.

        For the first `races` attempts, another job pushes its own record just
        before this one pushes.
        """
        command = (
            'record() {\n'
            '  count=$(cat "$MARKER" 2>/dev/null || echo 0)\n'
            '  if [ "$count" -lt "$RACES" ]; then\n'
            '    echo $((count + 1)) > "$MARKER"\n'
            '    (cd "$OTHER" && git pull -q origin main && echo "other $count" >> "$STATUS_FILE" &&\n'
            '     git commit -qam "other $count" && git push -q origin HEAD:main)\n'
            '  fi\n'
            '  echo "$LINE" >> "$STATUS_FILE"\n'
            '  echo "rendered" >> "$REPORT_FILE"\n'
            '}\n'
            'export -f record\n'
            'bash "$SCRIPT" main "Update notebook image status" record\n'
        )
        env = dict(os.environ, MARKER=self.marker.as_posix(), RACES=str(races), OTHER=self.other.as_posix(),
                   LINE=line, STATUS_FILE=STATUS, REPORT_FILE=REPORT, SCRIPT=SCRIPT.as_posix(),
                   DL4ME_STATUS_ATTEMPTS=str(attempts), DL4ME_STATUS_RETRY_SECONDS="0")
        return subprocess.run([BASH, "-c", command], cwd=str(self.job), text=True, capture_output=True,
                              env=env, check=False)

    def published_status(self):
        return git(self.origin, "show", "main:" + STATUS)

    def test_record_is_pushed(self):
        result = self.record("noise2void ok")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("noise2void ok", self.published_status())

    def test_record_survives_other_jobs_pushing_first(self):
        result = self.record("noise2void ok", races=2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        status = self.published_status()
        # Both other records and this one are kept, this one exactly once.
        self.assertIn("other 0", status)
        self.assertIn("other 1", status)
        self.assertEqual(status.count("noise2void ok"), 1)
        self.assertIn("attempt 3", result.stdout)
        self.assertIn("recording again on top of it", result.stdout)

    def test_nothing_to_change_pushes_nothing(self):
        before = git(self.origin, "rev-parse", "main")
        env = dict(os.environ, SCRIPT=SCRIPT.as_posix())
        result = subprocess.run([BASH, "-c", 'bash "$SCRIPT" main "Update" true'], cwd=str(self.job),
                                text=True, capture_output=True, env=env, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("already up to date", result.stdout)
        self.assertEqual(git(self.origin, "rev-parse", "main"), before)

    def test_gives_up_with_an_error_after_the_last_attempt(self):
        result = self.record("noise2void ok", races=5, attempts=3)
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::The notebook image status could not be pushed", result.stdout)
        self.assertNotIn("noise2void ok", self.published_status())

    def test_failing_recorder_fails_the_job(self):
        env = dict(os.environ, SCRIPT=SCRIPT.as_posix())
        result = subprocess.run([BASH, "-c", 'bash "$SCRIPT" main "Update" false'], cwd=str(self.job),
                                text=True, capture_output=True, env=env, check=False)
        self.assertNotEqual(result.returncode, 0)


class StatusWorkflowTests(unittest.TestCase):
    def load(self, name):
        return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))

    def test_status_jobs_are_never_cancelled_by_a_concurrency_group(self):
        workflow = self.load("update_test_notebooks.yml")
        self.assertNotIn("concurrency", workflow)
        for job in workflow["jobs"].values():
            self.assertNotIn("concurrency", job)

    def test_both_status_writers_commit_through_the_script(self):
        for name, command in (("update_test_notebooks.yml", "record_status"),
                              ("sync_notebook_image_status.yml", "sync_status")):
            steps = next(iter(self.load(name)["jobs"].values()))["steps"]
            runs = "\n".join(step.get("run", "") for step in steps)
            with self.subTest(workflow=name):
                self.assertIn("bash .tools/bash_tools/commit_status_report.sh \"$TARGET_BRANCH\"", runs)
                self.assertIn("export -f " + command, runs)
                self.assertNotIn("git push", runs)
                self.assertNotIn("pull --rebase", runs)

    def test_the_record_keeps_its_time_on_every_attempt(self):
        steps = self.load("update_test_notebooks.yml")["jobs"]["update_status"]["steps"]
        run = next(step["run"] for step in steps if "record_status()" in step.get("run", ""))
        self.assertLess(run.index('export ATTEMPTED_AT="$(date'), run.index("record_status() {"))
        self.assertIn('--attempted-at "$ATTEMPTED_AT"', run)


if __name__ == "__main__":
    unittest.main()
