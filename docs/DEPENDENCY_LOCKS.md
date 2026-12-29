# Deterministic Python dependency locks

DL4MicEverywhere separates the dependency file that a notebook author edits from the fully resolved file used to build the Docker image.

## Files and responsibilities

Every bundled notebook directory contains these files:

```text
configuration.yaml
requirements.txt
requirements.lock.txt         # generated, linux/amd64 (also used by the GPU image)
requirements.arm64.lock.txt   # generated, linux/arm64
```

`configuration.yaml` records the real immutable source/provenance URL for the dependency specification:

```yaml
config:
  dl4miceverywhere:
    requirements_url: https://raw.githubusercontent.com/OWNER/REPOSITORY/<40-char-commit>/path/to/requirements.txt
```

`requirements.txt` is the committed build input and the source of truth for notebook authors inside DL4MicEverywhere. Keep it small and readable: list direct dependencies and intentional constraints there. It may contain exact pins or deliberate version ranges when the notebook genuinely supports them. For bundled notebooks, normal builds use this local file rather than downloading `requirements_url`.

`requirements.lock.txt` and `requirements.arm64.lock.txt` are generated automatically beside `configuration.yaml`, one per architecture the notebook is built for. Each contains the complete dependency graph resolved for that architecture, with package hashes. They are separate because some packages pull different dependencies on aarch64 (TensorFlow adds `tensorflow-cpu-aws`, PyTorch drops the x86-only `nvidia-*` wheels). Authors should never edit them manually.

## Architectures

A notebook is built for linux/amd64 and linux/arm64 unless its `configuration.yaml` says otherwise with the optional `architectures` key:

```yaml
config:
  dl4miceverywhere:
    # No linux/arm64 image: its TensorFlow (< 2.10) has no aarch64 wheels.
    architectures: amd64
```

The value lists architectures separated by commas or spaces (`amd64`, `arm64`). Today four notebooks are amd64-only, because their packages were never published for ARM computers: CARE (3D), YOLOv2 and Label-free Prediction (fnet) 3D from ZeroCostDL4Mic (TensorFlow older than 2.10), and FRUNet-Exosomes (TensorFlow 1.12 on Python 3.6).

For a notebook without arm64:

- no ARM64 lock is generated or expected;
- the publishing workflows skip the ARM64 build and publish the release for AMD64 only;
- the image status report shows ARM64 as "➖ Not supported" instead of a failure;
- on an ARM computer (for example an Apple Silicon Mac) the launcher stops before downloading or building, with a message that the notebook is not available for ARM computers.

A notebook that cannot be resolved for an architecture it lists makes the lock-maintenance workflow fail with a message asking to add `architectures: amd64` or to fix its requirements, so unsupported architectures are always recorded explicitly.

There is deliberately no `lock_url`, `requirements_lock`, or lock commit field in `configuration.yaml`. The sibling lock location is a DL4MicEverywhere repository convention.

For migrated notebooks, `requirements.txt` also includes a comment with the immutable upstream dependency source from which it was imported. This mirrors `requirements_url` for convenient provenance; Docker does not install the upstream requirements file.

## Normal Docker builds

An image build uses the committed lock for the architecture it builds (the Docker daemon's architecture for local builds). If the lock is valid, no dependency resolution or package update is performed.

Docker installs only:

```bash
python -m pip install --require-hashes -r requirements.lock.txt
```

The human-edited `requirements.txt` is never installed directly into the image.

The lock's own NumPy entry (same version, same hashes) is installed just before the rest of the lock. Packages that pip compiles with an old-style `setup.py` are built against whatever NumPy is installed at that moment, and pip compiles every package before it installs any. Without this step, astropy 3.2.3 on ARM64 (fnet 2D, which has no ARM64 wheel for it) was compiled against a newer NumPy than the locked 1.19.5 and failed at import with `numpy.ndarray size changed`. For the same reason, wheels that pip compiled in an earlier build are deleted from the build's pip cache before installing: pip does not record which NumPy such a wheel was compiled against, so it is never reused in another image. Downloaded files stay cached.

### Packages compiled after the lock

A few packages cannot be resolved and built like the others, because their `setup.py` imports packages from the lock: detectron2 needs torch. A notebook declares such a package in `requirements.txt` with a comment line, which the resolver ignores:

```text
# dl4me-build-from-source: detectron2 @ https://github.com/facebookresearch/detectron2/archive/refs/tags/v0.6.tar.gz --hash=sha256:9757fed0…
```

The line must give the package name, an `https` archive and its SHA-256. The lock tool copies it to the end of both locks, and the Dockerfiles compile the package once the lock is installed, with `--no-build-isolation --no-deps --require-hashes`. Because of `--no-deps`, the package's own dependencies must be listed in `requirements.txt` as ordinary requirements, so the lock pins them like everything else. Detectron2's `requirements.txt` copies them from detectron2's `setup.py`.

The GPU images compile these packages without their CUDA kernels, because no GPU is visible during the build. detectron2 still runs its usual models (Faster R-CNN, RetinaNet, Mask R-CNN) on the GPU, through torchvision's GPU operators. Only its rotated-box and deformable-convolution layers need its own CUDA kernels.

Using an existing local image or pulling an existing image from Docker Hub does not generate, resolve, or update dependency locks.

### Local builds in the launcher

- **Bundled notebook, committed lock up to date:** the image is built from the committed lock, the same file the published image used.
- **Bundled notebook, committed lock missing:** the launcher stops with an error asking to update DL4MicEverywhere or report the problem. It does not resolve a different lock, because a missing lock means this copy is incomplete.
- **Bundled notebook, `requirements.txt` edited locally** (the lock no longer matches its input): a new lock is resolved locally, and the launcher says so.
- **Custom requirements or a custom configuration** (advanced options): the lock is resolved locally, as before.

For images built locally, the results folder's `docker_info.txt` gets a `Dependency lock:` entry saying whether the committed lock was used or a lock was resolved locally, with the lock's SHA-256.

## Runtime packages

DL4MicEverywhere needs a small Jupyter runtime in addition to notebook-specific dependencies. The default runtime inputs are versioned in:

```text
.tools/lock_profiles/
```

The lock generator combines the notebook's `requirements.txt` with the profile appropriate for the configured Python version. If the notebook input already names one of the runtime packages, the notebook value wins and the default is not added. The final Python environment is then resolved once as a single dependency graph.

The notebook-conversion stage has an independent input and lock:

```text
docker/converter-requirements.txt
docker/converter-requirements.lock.txt
```

so converter dependencies cannot drift independently either. The converter runs only in the image's build stage, and its single lock is used for both architectures: it is resolved for linux/amd64, lists the hashes of every published wheel, and must stay free of environment markers so the same pins apply on linux/arm64 (a test checks this).

## Automatic lock generation

Lock generation is performed by `.tools/python_tools/requirements_lock.py` with a pinned `uv` resolver version. If that exact `uv` version is not available, DL4MicEverywhere creates a private resolver environment under `.tools/.cache/uv/` and installs only that pinned resolver version there.

A generated lock header records:

- the local dependency input path;
- the SHA-256 of `requirements.txt`;
- the target Python version;
- the runtime profile and its SHA-256;
- the exact resolver version;
- the `uv --exclude-newer` resolution cutoff;
- the SHA-256 of the merged resolver input;
- the SHA-256 of the generated lock body.

Changing `requirements.txt`, the target Python version, the relevant runtime profile, or the lock format makes the previous lock stale automatically.

For clean Git checkouts with full history, the `--exclude-newer` cutoff is anchored to the newest Git commit timestamp of the local dependency input/runtime profile, so runs at different wall-clock times still resolve against the same package horizon. A shallow clone does not have that history (it reports the checked-out commit as the last change of every file), so `requirements_lock.py` refuses to resolve in a shallow clone on GitHub Actions unless `--cutoff` is given, and uses the current UTC day locally. Dirty working copies and release ZIPs also fall back to the current UTC day. This only matters when a lock is resolved: release ZIPs and Git checkouts contain the same committed locks, and checking a lock does not use Git, so both build from the same file.

Legacy Python 3.5/3.6 locks are resolved with pip-tools, which has no cutoff. For them the committed lock is the only record of the resolution.

## GitHub maintenance

Locks are resolved in one place only: `.github/workflows/update_dependency_locks.yml`. After relevant changes on `main` it generates missing or stale locks for both architectures (`ensure-all --platform amd64` and `--platform arm64`, from a full-history checkout), and commits `requirements.lock.txt`, `requirements.arm64.lock.txt` and the converter lock. Running it manually with **refresh** re-resolves every lock, including valid ones; this is the explicit way to move locks to newer packages.

Release builds never resolve dependencies. The publishing workflows run `requirements_lock.py check-release` for the configuration, which checks the lock of every architecture the notebook is built for plus the converter lock, and each build job checks its own lock again before Buildx. A missing or stale lock fails the build with a message naming the lock-maintenance workflow. Because `check-release` runs before any image is built, a problem with the lock of one architecture stops the run for all of them. An image that fails later, while it is built or tested, does not stop the others: see the [publication policy](AUTOMATED_NOTEBOOK_STATUS.md#publication-policy).

When a push to `main` changes a configuration and its requirements together (for example a version bump), the push-triggered build leaves that configuration out while its locks are stale. The lock-maintenance workflow commits the new locks and then starts the build for each configuration whose `configuration.yaml` changed in that push. A commit pushed by the workflow does not start other workflows by itself, so the build is started explicitly with `workflow_dispatch`. A requirements-only change keeps its published version and is not rebuilt.

On pull requests, `.github/workflows/check_dependency_locks.yml` lists missing or stale locks in the job summary. It is informational: the lock-maintenance workflow creates them after merge.

## Image provenance

Every image built by the publishing workflows records the exact lock it was installed from:

- the Docker build receives the SHA-256 of the committed lock that `check-release` validated, and stops if the copied lock is any other file;
- the lock itself is kept in the image at `/opt/dl4miceverywhere/requirements.lock.txt`;
- `/home/docker_info.txt` records the lock's path and SHA-256 and the DL4MicEverywhere commit (`DL4ME_SOURCE_REVISION`);
- the image labels `org.opencontainers.image.revision`, `org.dl4miceverywhere.requirements-lock.path` and `org.dl4miceverywhere.requirements-lock.sha256` carry the same values (`docker buildx imagetools inspect` shows them without pulling the image);
- the automated status file `.tools/notebook-build-status.json` records the lock SHA-256 per architecture for each build.

## ARM64 images published before ARM64 locks were committed

Before ARM64 locks were committed, the ARM64 build resolved its lock in CI and discarded it. For those images, `.github/workflows/verify_published_arm64_locks.yml` (started manually, on the ARM64 runner) pulls each current ARM64 release, lists its installed packages and compares them with the committed `requirements.arm64.lock.txt` using `.tools/python_tools/compare_image_lock.py`. It only reads from Docker Hub. The result is committed to `.tools/arm64_lock_verification.json`, one entry per release:

- `identical`: the image records the SHA-256 of exactly the committed lock;
- `equivalent`: every pinned package is installed at the same version (PyPI files never change, so the same versions for the same platform are the same distributions);
- `differs`: a package is missing, at another version, or not explained by the lock. The differences are listed; the next version of that notebook is built from the committed lock with full provenance;
- `unavailable`: the image could not be pulled or inspected.

## Maintainer commands

Automation should normally make manual lock maintenance unnecessary. The equivalent local commands are available for testing:

```bash
make locks
make check-locks
```

`make locks` regenerates only missing or stale locks, for both architectures. `make check-locks` never modifies files.

## Updating dependencies

The intended contributor workflow is:

1. Edit the notebook's local `requirements.txt`.
2. Commit the change normally.
3. Let the lock-maintenance workflow resolve and store `requirements.lock.txt` and, unless the notebook is amd64-only, `requirements.arm64.lock.txt`.
4. Let the notebook-image workflow rebuild and test the image against those locks (the lock workflow starts it when the configuration changed in the same push).

No lock URL or manual lock update is required.

## Scope of reproducibility

These locks freeze the Python dependency graph and package artifacts selected for the target Python/Linux environment. Docker base images are pinned separately through `.tools/base_images.lock.yaml`; full bit-for-bit Docker reproducibility still additionally requires deterministic/snapshot OS package sources for `apt`.
