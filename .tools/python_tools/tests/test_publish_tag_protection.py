"""A published versioned tag (<tag>, <tag>-gpu) is never replaced by different images.

Covers:
* dockerhub_tag_guard.py: the pre-build check per target, the final check that
  the publish jobs run just before promoting (create / same-digest retry /
  refuse), and retired tags (recorded as published, later deleted);
* the 4 build workflows: every publish job holds a publication lock shared by
  all of them and runs the final check before `imagetools create`;
* notebook_status.py sync: a -gpu tag without its base tag is recorded
  correctly (the status record is also the list of published tags).
"""

from argparse import Namespace
from io import BytesIO
from pathlib import Path
import importlib.util
import json
import sys
import tempfile
import textwrap
import unittest
from unittest import mock
from urllib import error

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS = REPO_ROOT / ".tools" / "python_tools"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
BUILD_WORKFLOWS = [
    "build_docker_images_aux.yml",
    "build_docker_images_new_config.yml",
    "gh_hosted_build_docker_images_aux.yml",
    "gh_hosted_build_docker_images_new_config.yml",
]

spec = importlib.util.spec_from_file_location("dockerhub_tag_guard", TOOLS / "dockerhub_tag_guard.py")
guard = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(guard)

sys.path.insert(0, str(TOOLS))
import notebook_status  # noqa: E402

TAG = "demo-z1.2.3-d2.3.0"
INDEX = "application/vnd.oci.image.index.v1+json"
IMAGE = "application/vnd.oci.image.manifest.v1+json"


def sha(char):
    return "sha256:" + char * 64


AMD64, ARM64, GPU, OTHER_AMD64, OTHER_GPU = sha("a"), sha("b"), sha("c"), sha("d"), sha("e")


def image_index(*images, attestations=()):
    """An index as `imagetools create` or BuildKit writes it."""
    manifests = [
        {"mediaType": IMAGE, "digest": digest, "platform": {"os": "linux", "architecture": "amd64"}}
        for digest in images
    ]
    manifests += [
        {
            "mediaType": IMAGE,
            "digest": digest,
            "platform": {"os": "unknown", "architecture": "unknown"},
            "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
        }
        for digest in attestations
    ]
    return {"mediaType": INDEX, "manifests": manifests}


class FakeRegistry:
    """Docker Hub as a dict: reference (tag or digest) -> (digest, manifest)."""

    def __init__(self):
        self.refs = {}
        # Candidates: BuildKit pushes an index with the image and its provenance.
        for digest, attestation in ((AMD64, sha("1")), (ARM64, sha("2")), (OTHER_AMD64, sha("3"))):
            self.refs[digest] = (digest, image_index(digest, attestations=[attestation]))
        for digest in (GPU, OTHER_GPU):
            self.refs[digest] = (digest, {"mediaType": IMAGE, "config": {}})

    def publish(self, tag, *digests):
        """What `imagetools create -t tag repo@d1 [repo@d2]` leaves behind."""
        if len(digests) == 1 and self.refs[digests[0]][1].get("mediaType") == IMAGE:
            self.refs[tag] = self.refs[digests[0]]
            return
        children = [d for digest in digests for d in guard.image_manifests(*self.refs[digest])]
        self.refs[tag] = (sha("f"), image_index(*children, attestations=[sha("9")]))

    def fetch(self, namespace, repository, reference, token, **_kwargs):
        return self.refs.get(reference)

    def exists(self, namespace, repository, tag, **_kwargs):
        return tag in self.refs


class RegistryTestCase(unittest.TestCase):
    def setUp(self):
        self.registry = FakeRegistry()
        patches = [
            mock.patch.object(guard, "anonymous_pull_token", return_value="token"),
            mock.patch.object(guard, "fetch_manifest", side_effect=self.registry.fetch),
            mock.patch.object(guard, "tag_exists", side_effect=self.registry.exists),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name) / "github_output"
        self.output.write_text("", encoding="utf-8")
        self.status = Path(self.tmp.name) / "status.json"

    def outputs(self):
        lines = self.output.read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def record_published(self, *tags, legacy_gpu=False):
        releases = {}
        for tag in tags:
            base = tag[:-4] if tag.endswith("-gpu") else tag
            release = releases.setdefault(base, {"docker_tag": base, "architectures": {}})
            if tag.endswith("-gpu"):
                if legacy_gpu:
                    release["architectures"]["gpu"] = {"build_status": "success", "image_tag": tag}
                else:
                    release["gpu_manifest_status"] = "success"
            else:
                release["manifest_status"] = "success"
        data = {"schema_version": 1, "notebooks": {"notebooks/x/Demo/configuration.yaml": {"releases": releases}}}
        self.status.write_text(json.dumps(data), encoding="utf-8")

    def promote(self, tag, *digests, status=True):
        argv = ["--promote", "--tag", tag, "--github-output", str(self.output)]
        if status:
            argv += ["--status-file", str(self.status)]
        for digest in digests:
            argv += ["--digest", digest]
        self.output.write_text("", encoding="utf-8")
        return guard.main(argv)

    def prebuild(self):
        argv = ["--tag", TAG, "--with-gpu", "--github-output", str(self.output), "--status-file", str(self.status)]
        self.output.write_text("", encoding="utf-8")
        return guard.main(argv)


class FinalCheckTests(RegistryTestCase):
    def test_free_tag_may_be_created(self):
        self.assertEqual(self.promote(TAG, AMD64, ARM64), 0)
        self.assertEqual(self.outputs(), {"action": "create"})

    def test_same_images_are_an_explicit_no_op_retry(self):
        self.registry.publish(TAG, AMD64, ARM64)
        self.registry.publish(f"{TAG}-gpu", GPU)
        self.assertEqual(self.promote(TAG, AMD64, ARM64), 0)
        self.assertEqual(self.outputs(), {"action": "unchanged"})
        self.assertEqual(self.promote(f"{TAG}-gpu", GPU), 0)
        self.assertEqual(self.outputs(), {"action": "unchanged"})

    def test_different_images_are_refused(self):
        self.registry.publish(TAG, AMD64, ARM64)
        self.registry.publish(f"{TAG}-gpu", GPU)
        for tag, digests in ((TAG, [OTHER_AMD64, ARM64]), (TAG, [AMD64]), (f"{TAG}-gpu", [OTHER_GPU])):
            with self.subTest(tag=tag, digests=digests):
                self.assertEqual(self.promote(tag, *digests), 1)
                self.assertEqual(self.outputs(), {})

    def test_existing_gpu_tag_is_protected_even_without_the_base_tag(self):
        # The scenario from the report: -gpu published, base manifest missing.
        self.registry.publish(f"{TAG}-gpu", GPU)
        self.assertEqual(self.prebuild(), 0)
        self.assertEqual(self.outputs(), {"release_exists": "false", "gpu_exists": "true"})
        self.assertEqual(self.promote(f"{TAG}-gpu", OTHER_GPU), 1)

    def test_concurrent_runs_cannot_replace_each_others_images(self):
        # Both runs passed the pre-build check before either published.
        self.assertEqual(self.prebuild(), 0)
        self.assertEqual(self.prebuild(), 0)
        # The publication lock runs their final checks one after the other.
        self.assertEqual(self.promote(TAG, AMD64, ARM64), 0)
        self.assertEqual(self.outputs()["action"], "create")
        self.registry.publish(TAG, AMD64, ARM64)
        self.assertEqual(self.promote(TAG, OTHER_AMD64, ARM64), 1)
        self.assertEqual(self.registry.refs[TAG][1], image_index(AMD64, ARM64, attestations=[sha("9")]))

    def test_invalid_digests_are_refused(self):
        self.assertEqual(self.promote(TAG, "sha256:short"), 1)
        self.assertEqual(self.promote(TAG), 1)

    def test_missing_candidate_is_indeterminate(self):
        self.registry.publish(TAG, AMD64)
        self.assertEqual(self.promote(TAG, sha("7")), 2)


class RetiredTagTests(RegistryTestCase):
    def test_deleted_release_tag_is_never_published_again(self):
        self.record_published(TAG)
        self.assertEqual(self.prebuild(), 1)
        self.assertEqual(self.promote(TAG, AMD64, ARM64), 1)
        self.assertEqual(self.outputs(), {})

    def test_deleted_gpu_tag_is_never_published_again(self):
        self.record_published(TAG, f"{TAG}-gpu")
        self.registry.publish(TAG, AMD64, ARM64)
        self.assertEqual(self.prebuild(), 1)
        self.assertEqual(self.promote(f"{TAG}-gpu", GPU), 1)

    def test_legacy_gpu_records_count_as_published(self):
        self.record_published(TAG, f"{TAG}-gpu", legacy_gpu=True)
        self.registry.publish(TAG, AMD64, ARM64)
        self.assertEqual(self.promote(f"{TAG}-gpu", GPU), 1)

    def test_published_tags_still_on_docker_hub_are_not_retired(self):
        self.record_published(TAG, f"{TAG}-gpu")
        self.registry.publish(TAG, AMD64, ARM64)
        self.registry.publish(f"{TAG}-gpu", GPU)
        self.assertEqual(self.promote(TAG, AMD64, ARM64), 0)
        self.assertEqual(self.outputs(), {"action": "unchanged"})

    def test_failed_releases_are_not_counted_as_published(self):
        data = {"schema_version": 1, "notebooks": {"n": {"releases": {TAG: {
            "docker_tag": TAG, "manifest_status": "failure", "gpu_manifest_status": "skipped",
            "architectures": {"gpu": {"build_status": "success", "image_tag": f"{TAG}-gpu-candidate"}},
        }}}}}
        self.status.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(guard.published_tags_from_status(self.status), set())
        self.assertEqual(self.prebuild(), 0)

    def test_repository_status_file_is_readable(self):
        published = guard.published_tags_from_status(REPO_ROOT / ".tools" / "notebook-build-status.json")
        self.assertTrue(published)
        self.assertTrue(all(not tag.endswith(("-candidate", "-latest")) for tag in published))


class ImageManifestTests(unittest.TestCase):
    def test_attestations_are_ignored(self):
        index = image_index(AMD64, ARM64, attestations=[sha("1"), sha("2")])
        self.assertEqual(guard.image_manifests(sha("f"), index), {AMD64, ARM64})

    def test_single_image_is_its_own_digest(self):
        self.assertEqual(guard.image_manifests(GPU, {"mediaType": IMAGE}), {GPU})

    @mock.patch.object(guard.request, "urlopen")
    def test_fetch_manifest_reads_digest_and_body(self, urlopen):
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(image_index(AMD64)).encode()
        response.headers = {"Docker-Content-Digest": sha("f")}
        urlopen.return_value = response
        digest, manifest = guard.fetch_manifest("henriqueslab", "dl4miceverywhere", TAG, "abc")
        self.assertEqual(digest, sha("f"))
        self.assertEqual(manifest["manifests"][0]["digest"], AMD64)
        req = urlopen.call_args.args[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(req.get_header("Authorization"), "Bearer abc")

    @mock.patch.object(guard.request, "urlopen")
    def test_fetch_manifest_missing_and_errors(self, urlopen):
        urlopen.side_effect = error.HTTPError("https://x", 404, "Not Found", {}, BytesIO(b""))
        self.assertIsNone(guard.fetch_manifest("h", "d", TAG, "abc"))
        urlopen.side_effect = error.HTTPError("https://x", 503, "Unavailable", {}, BytesIO(b""))
        with self.assertRaises(guard.DockerHubCheckError):
            guard.fetch_manifest("h", "d", TAG, "abc")


class PublicationLockTests(unittest.TestCase):
    """Static checks on the publish jobs of every build workflow."""

    RELEASE_GROUP = "dl4me-publish-${{ needs.get_arguments.outputs.latest_tag }}"
    GPU_GROUP = "dl4me-publish-${{ needs.get_arguments.outputs.docker_tag }}-gpu"

    def workflows(self):
        for name in BUILD_WORKFLOWS:
            yield name, yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))

    def test_every_publish_job_holds_the_shared_lock(self):
        for name, data in self.workflows():
            for job_name, group in (("publish_release", self.RELEASE_GROUP), ("publish_gpu", self.GPU_GROUP)):
                job = data["jobs"][job_name]
                with self.subTest(workflow=name, job=job_name):
                    # Same group string in every workflow: concurrency groups are
                    # shared across all workflows of the repository.
                    self.assertEqual(job["concurrency"]["group"], group)
                    self.assertFalse(job["concurrency"]["cancel-in-progress"])
                    self.assertNotIn("config_file", job["concurrency"]["group"])

    def test_final_check_runs_before_any_tag_is_written(self):
        for name, data in self.workflows():
            for job_name in ("publish_release", "publish_gpu"):
                job = data["jobs"][job_name]
                with self.subTest(workflow=name, job=job_name):
                    self.assertTrue(any(str(s.get("uses", "")).startswith("actions/checkout") for s in job["steps"]))
                    run = "\n".join(str(s.get("run", "")) for s in job["steps"])
                    self.assertEqual(run.count("imagetools create"), 1)
                    check = run.index("dockerhub_tag_guard.py --promote")
                    self.assertIn("--status-file .tools/notebook-build-status.json", run)
                    self.assertLess(check, run.index('if [ "$action" = unchanged ]'))
                    self.assertLess(run.index('if [ "$action" != create ]'), run.index("imagetools create"))
                    self.assertIn("set -euo pipefail", run)

    def test_release_check_covers_every_promoted_digest(self):
        for name, data in self.workflows():
            run = next(s["run"] for s in data["jobs"]["publish_release"]["steps"] if s.get("id") == "promote")
            with self.subTest(workflow=name):
                self.assertIn('digest_args+=(--digest "$digest")', run)
                self.assertIn('--tag "$DOCKER_TAG"', run)
                self.assertIn('"${digest_args[@]}"', run)
                # -latest is only moved together with a newly created release tag.
                self.assertLess(run.index("exit 0"), run.index('-t "$REPOSITORY:$LATEST_TAG"'))
            gpu_run = "\n".join(str(s.get("run", "")) for s in data["jobs"]["publish_gpu"]["steps"])
            with self.subTest(workflow=name, job="publish_gpu"):
                self.assertIn('--tag "$DOCKER_TAG-gpu"', gpu_run)
                self.assertIn('--digest "$GPU_DIGEST"', gpu_run)

    def test_prebuild_check_knows_retired_tags(self):
        for name, data in self.workflows():
            step = next(s for s in data["jobs"]["get_arguments"]["steps"] if s.get("id") == "tag_guard")
            with self.subTest(workflow=name):
                self.assertIn("--status-file .tools/notebook-build-status.json", step["run"])
                self.assertIn("--with-gpu", step["run"])


class SyncRecordTests(unittest.TestCase):
    CONFIG = textwrap.dedent(f"""\
        name: Demo Notebook
        version: 1.2.3
        config:
          dl4miceverywhere:
            notebook_version: 1.2.3
            docker_hub_image: {TAG}
        """)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        config = self.root / "notebooks" / "ZeroCostDL4Mic_notebooks" / "Demo_DL4Mic" / "configuration.yaml"
        config.parent.mkdir(parents=True)
        config.write_text(self.CONFIG, encoding="utf-8")
        (self.root / ".tools").mkdir()

    def sync(self, tags):
        args = Namespace(
            repo_root=str(self.root), status_file=".tools/notebook-build-status.json",
            namespace="henriqueslab", repository="dl4miceverywhere", username="", token="",
        )
        fetch = lambda _ns, _repo, tag, _token: tags.get(tag)  # noqa: E731
        with mock.patch.object(notebook_status, "fetch_dockerhub_tag", side_effect=fetch):
            notebook_status.sync_dockerhub(args)
        data = json.loads((self.root / ".tools/notebook-build-status.json").read_text(encoding="utf-8"))
        return next(iter(data["notebooks"].values()))["releases"][TAG]

    def test_gpu_tag_without_base_tag_is_recorded(self):
        release = self.sync({f"{TAG}-gpu": {"last_updated": "2026-12-01T00:00:00Z"}})
        self.assertEqual(release["gpu_manifest_status"], "success")
        self.assertNotIn("manifest_status", release)
        self.assertNotIn("dockerhub_last_updated", release)

    def test_base_tag_timestamp_is_recorded_without_gpu(self):
        release = self.sync({TAG: {"last_updated": "2026-12-02T00:00:00Z"}})
        self.assertEqual(release["manifest_status"], "success")
        self.assertEqual(release["dockerhub_last_updated"], "2026-12-02T00:00:00Z")
        self.assertEqual(guard.published_tags_from_status(self.root / ".tools/notebook-build-status.json"), {TAG})


if __name__ == "__main__":
    unittest.main()
