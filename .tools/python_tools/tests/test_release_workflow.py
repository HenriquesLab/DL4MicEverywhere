"""The release workflow attaches the standalone launchers to the GitHub release.

The conda installers once built for each release were dropped. They held no
DL4MicEverywhere files, JupyterLab or notebooks, and their build failed on every
release from 2.2.0 to 2.3.1; the failure skipped the release job, so those
releases got no standalone launchers either.
"""

from pathlib import Path
import unittest

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


class ReleaseWorkflowTests(unittest.TestCase):
    def test_release_builds_only_the_standalone_launchers(self):
        self.assertEqual(load("release.yml")["jobs"]["build"]["uses"], "./.github/workflows/build_workflow.yml")
        build_jobs = load("build_workflow.yml")["jobs"]
        self.assertEqual(set(build_jobs), {"build-pyinstaller"})
        self.assertEqual(build_jobs["build-pyinstaller"]["uses"], "./.github/workflows/build_pyinstaller_aux.yml")

    def test_every_local_reusable_workflow_exists(self):
        for path in sorted(WORKFLOWS.glob("*.y*ml")):
            for job_name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
                uses = job.get("uses", "")
                if uses.startswith("./"):
                    with self.subTest(workflow=path.name, job=job_name):
                        self.assertTrue((REPO_ROOT / uses).is_file(), uses)

    def test_release_step_keeps_a_release_written_on_github(self):
        # Publishing a release on GitHub also pushes its tag, which starts this
        # workflow, so the release usually exists already: attach the launchers
        # to it without replacing its title or notes.
        steps = load("release.yml")["jobs"]["release"]["steps"]
        step = next(s for s in steps if str(s.get("uses", "")).startswith("ncipollo/release-action@"))
        options = step["with"]
        self.assertIs(options.get("allowUpdates"), True)
        self.assertIs(options.get("omitNameDuringUpdate"), True)
        self.assertIs(options.get("omitBodyDuringUpdate"), True)
        # The tagged commit is usually a PR merge ("Merge pull request #..."),
        # so the title comes from the tag.
        self.assertNotIn("head_commit", options["name"])
        self.assertIn("github.ref_name", options["name"])


if __name__ == "__main__":
    unittest.main()
