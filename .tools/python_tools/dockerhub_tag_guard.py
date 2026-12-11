#!/usr/bin/env python3
"""Fail early when a versioned DL4MicEverywhere Docker Hub tag already exists.

Published version tags are treated as immutable release identifiers. This
pre-build guard uses Docker Hub's Registry API before any architecture build
starts. If the exact final tag already has a manifest, the workflow stops and
asks the contributor to update the version/tag instead of overwriting the
existing release.

The intentionally mutable ``*-latest`` aliases and the ``*-candidate`` tags
that builds push before their smoke tests are not checked here; the guard
protects the final versioned release tag supplied by configuration.yaml.

With ``--with-gpu`` the release tag and its ``-gpu`` tag are checked separately,
because CI promotes them separately (each only after its own smoke test passed).
The guard then fails only when both already exist; otherwise it reports which
targets still need to be built (``release_exists`` / ``gpu_exists``, also
written to ``--github-output``). Existing tags are never rebuilt or changed.

``--status-file`` adds the record of published releases
(``.tools/notebook-build-status.json``). A versioned tag recorded there as
published but missing from Docker Hub was deleted on purpose (for example with
the "Delete Docker Hub tags" workflow). Such a tag is *retired*: it is never
published again, so a corrected image always gets a new version.

``--promote`` is the final check that the publish jobs run inside their
publication lock, just before they create the tag. It compares the tag with the
validated candidate digests given by ``--digest``:

* tag missing (and not retired): ``action=create``;
* tag already holds exactly the same images: ``action=unchanged``, an explicit
  same-digest retry that changes nothing;
* tag holds different images, or is retired: exit status 1, nothing may be
  pushed and a new version is needed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Iterable, Optional
from urllib import error, parse, request

DEFAULT_AUTH_URL = "https://auth.docker.io/token"
DEFAULT_REGISTRY = "https://registry-1.docker.io"
DEFAULT_NAMESPACE = "henriqueslab"
DEFAULT_REPOSITORY = "dl4miceverywhere"
ACCEPT_MANIFESTS = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
INDEX_MEDIA_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
USER_AGENT = "DL4MicEverywhere-DockerHub-Tag-Guard/1"


class DockerHubCheckError(RuntimeError):
    """Raised when Docker Hub cannot be queried reliably."""


class TagConflictError(RuntimeError):
    """Raised when a versioned tag may not be (re)published."""


def auth_token_url(namespace: str, repository: str, auth_url: str = DEFAULT_AUTH_URL) -> str:
    scope = f"repository:{namespace}/{repository}:pull"
    query = parse.urlencode({"service": "registry.docker.io", "scope": scope})
    return f"{auth_url}?{query}"


def manifest_url(
    namespace: str,
    repository: str,
    tag: str,
    registry: str = DEFAULT_REGISTRY,
) -> str:
    namespace_q = parse.quote(namespace, safe="")
    repository_q = parse.quote(repository, safe="")
    tag_q = parse.quote(tag, safe="")
    return f"{registry.rstrip('/')}/v2/{namespace_q}/{repository_q}/manifests/{tag_q}"


def anonymous_pull_token(
    namespace: str,
    repository: str,
    *,
    auth_url: str = DEFAULT_AUTH_URL,
    timeout: float = 20.0,
) -> str:
    """Obtain a read-only bearer token for a public Docker Hub repository."""
    req = request.Request(
        auth_token_url(namespace, repository, auth_url),
        headers={"User-Agent": "DL4MicEverywhere-DockerHub-Tag-Guard/1"},
        method="GET",
    )
    try:
        with request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        raise DockerHubCheckError(
            f"Docker Hub token request returned HTTP {exc.code}"
        ) from exc
    except error.URLError as exc:
        raise DockerHubCheckError(f"Could not reach Docker Hub authentication: {exc.reason}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DockerHubCheckError("Docker Hub returned an invalid authentication response") from exc
    except TimeoutError as exc:
        raise DockerHubCheckError("Docker Hub authentication timed out") from exc

    token = payload.get("token") or payload.get("access_token")
    if not token:
        raise DockerHubCheckError("Docker Hub authentication response did not contain a bearer token")
    return str(token)


def tag_exists(
    namespace: str,
    repository: str,
    tag: str,
    *,
    auth_url: str = DEFAULT_AUTH_URL,
    registry: str = DEFAULT_REGISTRY,
    timeout: float = 20.0,
) -> bool:
    """Return True if *tag* exists, False on a definite registry 404.

    Any other HTTP/network failure is considered indeterminate and raises an
    error. A publishing workflow must not continue if it could not verify that
    the release tag is unused.
    """
    token = anonymous_pull_token(
        namespace,
        repository,
        auth_url=auth_url,
        timeout=timeout,
    )
    req = request.Request(
        manifest_url(namespace, repository, tag, registry),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": ACCEPT_MANIFESTS,
            "User-Agent": "DL4MicEverywhere-DockerHub-Tag-Guard/1",
        },
        method="HEAD",
    )
    try:
        with request.urlopen(req, timeout=timeout):
            return True
    except error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise DockerHubCheckError(
            f"Docker Hub manifest check returned HTTP {exc.code}"
        ) from exc
    except error.URLError as exc:
        raise DockerHubCheckError(f"Could not reach Docker Hub registry: {exc.reason}") from exc
    except TimeoutError as exc:
        raise DockerHubCheckError("Docker Hub manifest check timed out") from exc


def fetch_manifest(
    namespace: str,
    repository: str,
    reference: str,
    token: str,
    *,
    registry: str = DEFAULT_REGISTRY,
    timeout: float = 20.0,
) -> Optional[tuple[str, dict]]:
    """Return ``(digest, manifest)`` for a tag or digest, or None on a registry 404."""
    req = request.Request(
        manifest_url(namespace, repository, reference, registry),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": ACCEPT_MANIFESTS,
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    try:
        with request.urlopen(req, timeout=timeout) as response:
            body = response.read()
            headers = getattr(response, "headers", None)
            digest = headers.get("Docker-Content-Digest", "") if headers is not None else ""
    except error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise DockerHubCheckError(f"Docker Hub manifest request returned HTTP {exc.code}") from exc
    except error.URLError as exc:
        raise DockerHubCheckError(f"Could not reach Docker Hub registry: {exc.reason}") from exc
    except TimeoutError as exc:
        raise DockerHubCheckError("Docker Hub manifest request timed out") from exc
    try:
        manifest = json.loads(body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DockerHubCheckError(f"Docker Hub returned an invalid manifest for {reference}") from exc
    if not isinstance(manifest, dict):
        raise DockerHubCheckError(f"Docker Hub returned an invalid manifest for {reference}")
    return (digest or "sha256:" + hashlib.sha256(body).hexdigest()), manifest


def is_attestation(descriptor: dict) -> bool:
    """True for BuildKit provenance/SBOM entries, which are not runnable images."""
    annotations = descriptor.get("annotations") or {}
    if annotations.get("vnd.docker.reference.type") == "attestation-manifest":
        return True
    platform = descriptor.get("platform") or {}
    return platform.get("os") == "unknown" and platform.get("architecture") == "unknown"


def image_manifests(digest: str, manifest: dict) -> frozenset:
    """Digests of the runnable images behind a tag or digest.

    An index (multi-architecture list) yields its image entries; attestation
    entries are ignored because ``imagetools create`` may copy or regenerate
    them. A single image manifest yields its own digest.
    """
    media_type = manifest.get("mediaType", "")
    if media_type in INDEX_MEDIA_TYPES or "manifests" in manifest:
        return frozenset(
            str(entry.get("digest", ""))
            for entry in manifest.get("manifests") or []
            if isinstance(entry, dict) and not is_attestation(entry)
        )
    return frozenset({digest})


def published_tags_from_status(path: Path) -> set:
    """Versioned tags that the status record says were published at some point.

    The record only ever adds successes (a later failure never replaces one), so
    it remembers a release even after its tag was deleted from Docker Hub.
    Releases published before candidate tags existed pushed the GPU image
    straight to ``<tag>-gpu``, recorded as the ``gpu`` architecture's image_tag.
    """
    if not path.exists():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    published = set()
    for notebook in (data.get("notebooks") or {}).values():
        for tag, release in (notebook.get("releases") or {}).items():
            if not isinstance(release, dict):
                continue
            tag = str(release.get("docker_tag") or tag)
            if release.get("manifest_status") == "success":
                published.add(tag)
            gpu = (release.get("architectures") or {}).get("gpu") or {}
            if release.get("gpu_manifest_status") == "success" or (
                gpu.get("build_status") == "success" and gpu.get("image_tag") == f"{tag}-gpu"
            ):
                published.add(f"{tag}-gpu")
    return published


def retired_message(image: str) -> str:
    return (
        f"Docker image tag {image} was published before and has since been deleted from "
        "Docker Hub. A deleted version tag is retired and is never published again, so the "
        "replacement image must get a new version: update the notebook/DL4MicEverywhere "
        "version so configuration.yaml generates a new docker_hub_image tag."
    )


def promote_check(
    namespace: str,
    repository: str,
    tag: str,
    digests: Iterable[str],
    *,
    published_before: Iterable[str] = (),
    auth_url: str = DEFAULT_AUTH_URL,
    registry: str = DEFAULT_REGISTRY,
    timeout: float = 20.0,
) -> str:
    """Decide whether *tag* may be set to the validated *digests*.

    Returns ``"create"`` when the tag is free and ``"unchanged"`` when it already
    holds exactly these images. Raises TagConflictError when it holds other
    images or is retired, and DockerHubCheckError when Docker Hub cannot answer.
    """
    digests = list(digests)
    if not digests or any(not DIGEST_PATTERN.match(digest) for digest in digests):
        raise TagConflictError(f"Invalid validated digests for {tag}: {digests!r}")
    image = f"{namespace}/{repository}:{tag}"
    token = anonymous_pull_token(namespace, repository, auth_url=auth_url, timeout=timeout)
    current = fetch_manifest(namespace, repository, tag, token, registry=registry, timeout=timeout)
    if current is None:
        if tag in set(published_before):
            raise TagConflictError(retired_message(image))
        return "create"

    expected = set()
    for digest in digests:
        candidate = fetch_manifest(namespace, repository, digest, token, registry=registry, timeout=timeout)
        if candidate is None:
            raise DockerHubCheckError(f"Validated image {namespace}/{repository}@{digest} was not found")
        expected |= image_manifests(*candidate)
    published = image_manifests(*current)
    if published == expected:
        return "unchanged"
    raise TagConflictError(
        f"Docker image tag {image} is already published with different images "
        f"(published: {', '.join(sorted(published)) or 'none'}; "
        f"validated now: {', '.join(sorted(expected))}). Published version tags are "
        "immutable, so it is not changed. Update the notebook/DL4MicEverywhere version so "
        "configuration.yaml generates a new docker_hub_image tag."
    )


def github_error(message: str) -> None:
    """Emit a GitHub Actions error annotation and regular stderr output."""
    escaped = (
        message.replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
    )
    print(f"::error title=Docker Hub tag already published::{escaped}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Refuse to build if an exact DL4MicEverywhere Docker Hub tag already exists."
    )
    parser.add_argument("--tag", required=True, help="Exact final Docker tag to protect")
    parser.add_argument(
        "--with-gpu",
        action="store_true",
        help="Also check <tag>-gpu and fail only when both tags already exist",
    )
    parser.add_argument(
        "--github-output",
        default="",
        help="File to append release_exists=/gpu_exists= lines to (GitHub Actions step outputs)",
    )
    parser.add_argument(
        "--status-file",
        default="",
        help="Status record of published releases; tags recorded there but deleted are retired",
    )
    parser.add_argument(
        "--promote",
        action="store_true",
        help="Final check before promotion: compare --tag with the validated --digest images",
    )
    parser.add_argument(
        "--digest",
        action="append",
        default=[],
        help="Validated candidate digest (sha256:...) to promote to --tag; repeat per architecture",
    )
    parser.add_argument("--namespace", default=DEFAULT_NAMESPACE)
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    parser.add_argument("--auth-url", default=DEFAULT_AUTH_URL, help=argparse.SUPPRESS)
    parser.add_argument("--registry", default=DEFAULT_REGISTRY, help=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=float, default=20.0, help=argparse.SUPPRESS)
    return parser


def write_outputs(path: str, values: dict) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            if isinstance(value, bool):
                value = "true" if value else "false"
            handle.write(f"{key}={value}\n")


def promote_main(args: argparse.Namespace, tag: str, published_before: set) -> int:
    image = f"{args.namespace}/{args.repository}:{tag}"
    try:
        action = promote_check(
            args.namespace,
            args.repository,
            tag,
            args.digest,
            published_before=published_before,
            auth_url=args.auth_url,
            registry=args.registry,
            timeout=args.timeout,
        )
    except TagConflictError as exc:
        github_error(str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except DockerHubCheckError as exc:
        message = (
            f"Could not verify {image} before publishing it. {exc}. Nothing is published, "
            "to avoid overwriting an existing release tag."
        )
        github_error(message)
        print(f"ERROR: {message}", file=sys.stderr)
        return 2
    write_outputs(args.github_output, {"action": action})
    if action == "unchanged":
        print(f"{image} already holds exactly the validated images; it is left unchanged.")
    else:
        print(f"{image} is free; it may be created from the validated images.")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    tag = args.tag.strip()
    if not tag or tag.lower() in {"null", "none"}:
        github_error("The calculated Docker tag is empty; refusing to start a publishing build.")
        return 2

    published_before = set()
    if args.status_file:
        try:
            published_before = published_tags_from_status(Path(args.status_file))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            message = f"Could not read the release record {args.status_file}: {exc}"
            github_error(message)
            print(f"ERROR: {message}", file=sys.stderr)
            return 2

    if args.promote:
        return promote_main(args, tag, published_before)

    image = f"{args.namespace}/{args.repository}:{tag}"
    checked = [tag] + ([f"{tag}-gpu"] if args.with_gpu else [])
    exists: dict[str, bool] = {}
    for name in checked:
        try:
            exists[name] = tag_exists(
                args.namespace,
                args.repository,
                name,
                auth_url=args.auth_url,
                registry=args.registry,
                timeout=args.timeout,
            )
        except DockerHubCheckError as exc:
            message = (
                f"Could not verify whether {args.namespace}/{args.repository}:{name} is already "
                f"published. {exc}. The build is stopped to avoid accidentally overwriting an "
                "existing release tag."
            )
            github_error(message)
            print(f"ERROR: {message}", file=sys.stderr)
            return 2

    release_exists = exists[tag]
    gpu_exists = exists.get(f"{tag}-gpu", False)
    if args.with_gpu:
        write_outputs(args.github_output, {"release_exists": release_exists, "gpu_exists": gpu_exists})

    retired = [name for name in checked if not exists[name] and name in published_before]
    if retired:
        # Building the other targets would publish a release with a deleted part.
        message = " ".join(retired_message(f"{args.namespace}/{args.repository}:{name}") for name in retired)
        github_error(message)
        print(f"ERROR: {message}", file=sys.stderr)
        return 1

    if all(exists.values()):
        published = " and ".join(f"{args.namespace}/{args.repository}:{name}" for name in checked)
        message = (
            f"Docker image tag {published} already exists on Docker Hub. "
            "Published version tags are treated as immutable, so DL4MicEverywhere will not rebuild "
            "or overwrite this tag. Update the notebook/DL4MicEverywhere version so "
            "configuration.yaml generates a new docker_hub_image tag, then run the workflow again."
        )
        github_error(message)
        print(f"ERROR: {message}", file=sys.stderr)
        return 1

    for name in checked:
        state = "already published, it will not be rebuilt" if exists[name] else "available"
        print(f"Docker Hub tag {args.namespace}/{args.repository}:{name}: {state}")
    if not any(exists.values()):
        print(f"Docker Hub tag is available: {image}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
