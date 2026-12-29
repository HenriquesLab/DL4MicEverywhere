# Automated notebook Docker-image status

`.tools/test-notebooks.md` is an automatically generated report of the Docker images produced by DL4MicEverywhere.
It must not be edited by hand.

## Source of truth

The machine-readable history is stored in:

```text
.tools/notebook-build-status.json
```

Each notebook configuration can contain multiple recorded release tags. For each release the status file keeps the
AMD64, GPU-image and ARM64 build outcomes, the lightweight smoke-test outcomes, the successful image-generation
timestamps, the final manifest publication status, the GitHub Actions run URL and the source commit SHA when those
values are known.

`.tools/python_tools/notebook_status.py` renders that JSON together with the current `configuration.yaml` files into:

```text
.tools/test-notebooks.md
```

The old manually maintained compatibility table is preserved as `.tools/test-notebooks-legacy.md`.

## What is recorded automatically after a build

Both reusable Docker publishing workflows build each image (CPU on AMD64, GPU, and ARM64) in its own job and push it
only under a **candidate** tag (`<tag>-amd64-candidate`, `<tag>-gpu-candidate`, `<tag>-arm64-candidate`). The
candidate is then pulled back by the exact digest that was built and checked with
`.tools/bash_tools/post_build_test.sh`.

The automated smoke test verifies:

- Python starts;
- `python -m pip check` reports a consistent Python environment;
- Jupyter starts;
- the deep-learning frameworks and the notebook's imports work, on CPU
  (`.tools/python_tools/image_import_check.py`, run inside the image):
  - TensorFlow and PyTorch are imported when they are installed. Whether a framework is installed is decided
    separately from importing it, so an `ImportError` or a library loading error raised *inside* an installed
    framework fails the check with its traceback; it is never reported as "not installed". A framework that is
    not installed is skipped, unless the notebook imports it or the image's dependency lock lists it, which fails
    the check;
  - every package of the dependency lock stored in the image (`/opt/dl4miceverywhere/requirements.lock.txt`) is
    installed. The imports alone cannot tell: fnet, for example, uses PyTorch only through a script. Images
    published before locks were stored in them skip this comparison;
  - every import statement of the notebook in the image runs (for StarDist, for example,
    `from stardist.models import Config2D, StarDist2D` and `import tensorflow`), each one separately so all
    failures are reported. Imports inside a `try:` block only warn. A module that is not in the image only warns
    when the notebook still has its own install or download commands (`!pip install`, `!git clone`, `!wget`),
    which are expected to provide it at run time; this is not verified. Any other failure fails the check;
  - an import that crashes the Python interpreter itself (a segmentation fault in a broken library, or an
    "illegal instruction" when a framework needs CPU features the computer lacks) also fails the check. The
    report then names the statement that was running and the kind of crash, and shows the Python stack of the
    crash (printed by Python's `faulthandler`);
- matplotlib draws a plot in a real Jupyter kernel (same script). A kernel makes matplotlib use Jupyter's inline
  backend, which the import check does not load, so versions of matplotlib and matplotlib-inline that do not work
  together would otherwise pass. Images without matplotlib skip this check.

The import check runs for every image, including GPU images on runners without a GPU, because importing does not
need one. The GPU-image smoke test does **not** claim that CUDA, TensorFlow or PyTorch GPU execution worked,
because the image-building runner is not guaranteed to expose an NVIDIA GPU to Docker. GPU device discovery and
execution are checked when a user launches with GPU enabled, and only for frameworks whose import worked. Full
scientific notebook execution is also outside the scope of this report.

## Smoke tests gate publication

A candidate is published only if its smoke test passed:

- a failed smoke test fails its build job, so that job never reports a validated digest;
- `publish_release` creates `<tag>` and `<tag>-latest` from the validated AMD64/ARM64 digests only. Architectures
  that failed are left out, and nothing is published when none passed;
- `publish_gpu` creates `<tag>-gpu` from the validated GPU digest only, and only when the release tag exists;
- `update_config` runs only after `publish_release` succeeded.

Publication always uses the digest that was built and tested in the same run, never a tag, so an older or failed
candidate can never be promoted. The status job still runs when something fails, so failed builds and smoke tests are
recorded with their CI run.

The pre-build tag guard checks `<tag>` and `<tag>-gpu` separately. A rerun builds only the targets whose final tag is
still missing (for example only the GPU image) and never changes a published tag; it fails only when both exist.

Every build job first runs `.tools/bash_tools/ensure_docker_daemon.sh`. When Docker does not answer, it starts Colima
(the macOS ARM64 runner runs Docker inside Colima, which does not restart by itself after the Mac restarts), or stops
the job with a message that says what to do. In the 2.3.1 release, every ARM64 build failed at its first `docker`
command because Colima was not running, and those notebooks were published for AMD64 only.

## Published version tags are never replaced

Every user-facing version tag (`<tag>` and `<tag>-gpu`) is published once and never changed. Only `<name>-latest` is
meant to move, and the `*-candidate` tags are working copies that nothing reads. This holds for every build workflow
(self-hosted and GitHub-hosted, aux and new-config):

- **One publisher at a time.** `publish_release` holds the lock `dl4me-publish-<name>-latest` (one per notebook,
  because all its versions share `-latest`) and `publish_gpu` holds `dl4me-publish-<tag>-gpu`. GitHub concurrency
  groups are shared by all workflows of the repository, so a hosted and a self-hosted run wait for each other. If a
  third run queues for the same lock, GitHub cancels the one that was waiting; a cancelled publish job pushes nothing.
- **One "Build and push all Docker Images" run at a time.** The self-hosted workflow and its GitHub-hosted copy share
  the concurrency group `dl4me-build-all-docker-images`, so a second run waits for the first to finish instead of
  building every image again and racing it to publish. In the 2.3.1 release both ran at once, and the GitHub-hosted
  run was refused for the notebooks the self-hosted run had just published. To switch runners, cancel the running one
  first.
- **Final check inside the lock.** Just before `imagetools create`, `dockerhub_tag_guard.py --promote` compares the
  tag on Docker Hub with the validated digests of this run:
  - tag missing: it is created (and `-latest` moves with the release tag);
  - tag already holds exactly the same images: nothing is pushed and the job succeeds. This is the only allowed
    retry, for example "Re-run failed jobs" after the push succeeded but the job failed later;
  - tag holds different images: the job fails and nothing is pushed.
  Runnable images are compared by digest; provenance attestations are ignored.
- **A correction needs a new version.** `.tools/notebook-build-status.json` records every tag that was published,
  and keeps the record when a later run of the same tag is skipped, fails or is refused.
  A recorded tag that is missing from Docker Hub was deleted on purpose (for example with **Delete Docker Hub tags**)
  and is *retired*: both the pre-build guard and the final check refuse it. To replace a broken image, bump the
  notebook or DL4MicEverywhere version so `configuration.yaml` generates a new tag.
- **Registry immutability** (optional, recommended). Docker Hub's *Immutable tags* repository setting (Beta,
  repository admins only) can reject updates to tags that match regex rules, which also covers pushes made outside
  CI. Protect only versioned tags, for example `.*-d[0-9]+\.[0-9]+\.[0-9]+$`,
  `.*-d[0-9]+\.[0-9]+\.[0-9]+-gpu$` and the legacy `.*-d[0-9]+\.[0-9]+\.[0-9]+-(amd64|arm64)$`. Never protect
  `-latest` or `-candidate`. Check the rules with Docker Hub's verify option before saving them.

## Timestamps

The architecture-specific generation timestamp is captured immediately after `docker/build-push-action` completes
successfully. The generated Markdown therefore shows when each image was produced rather than merely when the report
was rendered.

## Existing images and Docker Hub synchronization

The repository already contains many published immutable version tags that predate the automated report. Because the
pre-build duplicate-tag guard correctly prevents those releases from being rebuilt, the workflow
`.github/workflows/sync_notebook_image_status.yml` imports their current Docker Hub tag metadata.

For each configured release it checks the final tag and the `-amd64`, `-gpu`, and `-arm64` tags (`-amd64` and
`-arm64` exist only for releases published before candidate tags were introduced; candidate tags are never counted as
published). Existing tags are
recorded as published/generated using Docker Hub's `last_updated` timestamp. For legacy images this is the registry
tag publication/update time rather than a reconstructed build-start time. New DL4MicEverywhere builds use the CI
timestamp captured immediately after the successful push. A Docker Hub synchronization never pretends that a smoke
test ran: the smoke result stays `Not run` unless DL4MicEverywhere CI actually executed it.

The synchronization can be started manually and also runs weekly as a reconciliation check. After this feature is
first pushed, run **Sync notebook image status from Docker Hub** once to bootstrap the already published current tags.
Normal new image builds update the report immediately, so the weekly job is mainly useful for reconciliation and for
detecting images published outside the normal workflow.

## Concurrent builds

`Build and push all Docker Images` can finish many notebook builds at almost the same time, and each one records its
result in the shared JSON and Markdown files. The report-writing jobs do not use a concurrency group: GitHub keeps only
one pending job per group and cancels the others, which lost results. Instead,
`.tools/bash_tools/commit_status_report.sh` records on top of the latest report, commits and pushes. When another
job pushed first, it starts again from the new report, so every result is kept and nothing has to be merged. The
weekly Docker Hub sync commits the same way.

## Manual commands

Render the report from the current JSON:

```bash
python .tools/python_tools/notebook_status.py --repo-root . render
```

Import current Docker Hub publication timestamps (credentials may be supplied through `DOCKERHUB_USERNAME` and
`DOCKERHUB_TOKEN`):

```bash
python .tools/python_tools/notebook_status.py --repo-root . sync-dockerhub
python .tools/python_tools/notebook_status.py --repo-root . render
```

`test_files.py` remains as a backwards-compatible wrapper and renders the new report when run without arguments.
