"""The list of published versions that the GUI offers for each notebook.

cache_docker_tags.sh runs here against a stand-in for Docker Hub that, like the
real one, only answers a limited number of requests.
"""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[3]
BASH_TOOLS = REPO_ROOT / ".tools" / "bash_tools"
SCRIPTS = (
    "cache_docker_tags.sh",
    "get_docker_versions.sh",
    "get_docker_tag.sh",
    "get_yaml_args.sh",
    "path_utils.sh",
)
OLD_LISTS = "\nOld_Notebook:\n\tversion_list: '1.0.0(latest)'\n"

# Answers like Docker Hub: page N of the tags is in page_N.json. Requests after
# the limit, and pages that do not exist, get an error status, which curl only
# reports as a failure with -f.
FAKE_CURL = """#!/bin/bash
stub="$(dirname "$0")"
fail=0; output=""; url=""; previous=""
for argument in "$@"; do
    [ "$previous" = "-o" ] && output="$argument"
    case "$argument" in
        http*) url="$argument" ;;
        --*) ;;
        -*f*) fail=1 ;;
    esac
    previous="$argument"
done
echo "$url" >> "$stub/requests"
number=$(wc -l < "$stub/requests" | tr -d '[:space:]')
page="$stub/page_${url##*page=}.json"
if [ "$number" -gt "$(cat "$stub/limit")" ] || [ -e "$stub/refuse_$number" ] || [ ! -e "$page" ]; then
    [ "$fail" -eq 1 ] && exit 22
    page="$stub/error.json"
fi
if [ -n "$output" ]; then cat "$page" > "$output"; else cat "$page"; fi
"""


class DockerVersionListTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="dl4me-version-lists-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tools = self.root / ".tools" / "bash_tools"
        self.hub = self.root / "hub"
        self.cache = self.root / ".tools" / ".cache" / ".cache_versioning"
        for folder in (self.tools, self.hub, self.cache.parent):
            folder.mkdir(parents=True)
        for script in SCRIPTS:
            shutil.copy(BASH_TOOLS / script, self.tools / script)
        self.cache.write_text(OLD_LISTS, encoding="utf-8", newline="\n")

        curl = self.hub / "curl"
        curl.write_text(FAKE_CURL, encoding="utf-8", newline="\n")
        curl.chmod(0o755)
        (self.hub / "error.json").write_text('{"message":"Rate limit exceeded"}', encoding="utf-8")
        self.set_limit(180)

    def set_limit(self, requests):
        (self.hub / "limit").write_text(str(requests), encoding="utf-8")

    def add_notebook(self, folder, notebook):
        path = self.root / "notebooks" / "Some_notebooks" / folder
        path.mkdir(parents=True)
        (path / "configuration.yaml").write_text(
            "config:\n  dl4miceverywhere:\n"
            f"    notebook_url: https://example.org/{notebook}.ipynb\n",
            encoding="utf-8",
            newline="\n",
        )

    def publish(self, *pages, count=None):
        """Put these pages of tags on the stand-in for Docker Hub."""
        if count is None:
            count = len({tag for page in pages for tag in page})
        for number, tags in enumerate(pages, start=1):
            content = {
                "count": count,
                "next": f"https://example.org/?page={number + 1}" if number < len(pages) else None,
                "previous": None,
                "results": [{"id": 1, "images": [], "name": tag} for tag in tags],
            }
            (self.hub / f"page_{number}.json").write_text(
                json.dumps(content, separators=(",", ":")), encoding="utf-8"
            )

    def run_script(self, name, *arguments):
        environment = os.environ.copy()
        environment["PATH"] = f"{self.hub}{os.pathsep}{environment['PATH']}"
        environment["DL4ME_TAGS_RETRY_DELAY"] = "0"
        return subprocess.run(
            ["bash", str(self.tools / name), *arguments],
            env=environment,
            text=True,
            capture_output=True,
            check=False,
            timeout=60,
        )

    def update(self):
        result = self.run_script("cache_docker_tags.sh")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def requests(self):
        return len((self.hub / "requests").read_text(encoding="utf-8").splitlines())

    def versions(self, folder):
        return self.run_script("get_docker_versions.sh", folder).stdout.split()

    def tag(self, folder, version):
        return self.run_script("get_docker_tag.sh", folder, version).stdout.strip()

    def assert_lists_not_changed(self):
        result = self.run_script("cache_docker_tags.sh")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.cache.read_text(encoding="utf-8"), OLD_LISTS)

    def test_every_notebook_has_its_versions_within_the_request_limit(self):
        # With 6 pages, downloading them for each notebook takes 40 x 7 requests.
        names = [f"notebook_{number:02d}" for number in range(40)]
        for name in names:
            self.add_notebook(name.capitalize(), name.capitalize())
        tags = [f"{name}-z1.{minor}.0-d2.3.{minor}" for minor in (2, 1, 0) for name in names]
        self.publish(*[tags[start:start + 20] for start in range(0, 120, 20)])

        self.update()

        self.assertEqual(self.requests(), 6)
        lists = self.cache.read_text(encoding="utf-8")
        self.assertEqual(lists.count("version_list: '1.2.0(latest) 1.1.0 1.0.0'"), 40)
        self.assertEqual(self.tag("Notebook_39", "1.0.0"), "notebook_39-z1.0.0-d2.3.0")

    def test_versions_with_two_numbers_are_listed(self):
        self.add_notebook("Diffusion-SMLM", "Diffusion")
        self.publish(["diffusion-z1.12-d2.3.2", "diffusion-z1.12-d2.3.1", "diffusion-z1.1-d2.3.0"])

        self.update()

        # 1.1 is a version of its own, although its text is part of 1.12.
        self.assertEqual(self.versions("Diffusion-SMLM"), ["1.12(latest)", "1.1"])
        self.assertEqual(self.tag("Diffusion-SMLM", "1.12(latest)"), "diffusion-z1.12-d2.3.2")
        self.assertEqual(self.tag("Diffusion-SMLM", "1.1"), "diffusion-z1.1-d2.3.0")

    def test_only_released_images_of_the_notebook_are_listed(self):
        self.add_notebook("U-Net_2D", "U-Net_2D")
        self.add_notebook("Not_published", "Not_published")
        self.publish([
            "u-net_2d-z2.5.0-d2.3.2-gpu",
            "u-net_2d-z2.4.0-d2.3.2-amd64-candidate",
            "u-net_2d_multilabel-z2.3.0-d2.3.2",
            "u-net_2d-latest",
            "u-net_2d-z2.2.2-d2.3.2",
        ])

        self.update()

        self.assertEqual(self.versions("U-Net_2D"), ["2.2.2(latest)"])
        self.assertEqual(self.versions("Not_published"), [])

    def test_lists_are_kept_when_docker_hub_refuses_a_request(self):
        self.add_notebook("Notebook", "Notebook")
        self.publish(["notebook-z1.1.0-d2.3.2"], ["notebook-z1.0.0-d2.3.1"])
        self.set_limit(1)

        self.assert_lists_not_changed()

    def test_download_starts_again_after_a_refused_request(self):
        self.add_notebook("Notebook", "Notebook")
        self.publish(["notebook-z1.1.0-d2.3.2"], ["notebook-z1.0.0-d2.3.1"])
        (self.hub / "refuse_2").touch()

        self.update()

        self.assertEqual(self.requests(), 4)
        self.assertEqual(self.versions("Notebook"), ["1.1.0(latest)", "1.0.0"])

    def test_lists_are_kept_when_tags_are_missing(self):
        self.add_notebook("Notebook", "Notebook")
        self.publish(["notebook-z1.1.0-d2.3.2"], count=2)

        self.assert_lists_not_changed()

    def test_a_tag_that_is_not_counted_yet_is_accepted(self):
        # Docker Hub lists a new tag some minutes before its count includes it.
        self.add_notebook("Notebook", "Notebook")
        self.publish(["notebook-z1.1.0-d2.3.2", "notebook-z1.0.0-d2.3.1"], count=1)

        self.update()

        self.assertEqual(self.versions("Notebook"), ["1.1.0(latest)", "1.0.0"])

    def test_a_tag_repeated_on_the_next_page_is_accepted(self):
        # A tag published during the download moves the last one of a page.
        self.add_notebook("Notebook", "Notebook")
        self.publish(
            ["notebook-z1.1.0-d2.3.2", "notebook-latest"],
            ["notebook-latest", "notebook-z1.0.0-d2.3.1"],
        )

        self.update()

        self.assertEqual(self.versions("Notebook"), ["1.1.0(latest)", "1.0.0"])


if __name__ == "__main__":
    unittest.main()
