#!/usr/bin/env python3
"""Compare a published Docker image with a committed dependency lock.

Images published before ARM64 locks were committed were built from a lock that
CI resolved and then discarded. For those images this tool answers, from the
image itself, whether the lock now committed describes it:

* ``identical``   the image records the SHA-256 of exactly this lock file;
* ``equivalent``  every pin of the lock is installed in the image at the same
                  version (PyPI files never change, so the same versions on the
                  same platform are the same distributions);
* ``differs``     a pinned package is missing or installed at another version,
                  or the image has extra packages the lock does not explain;
* ``unavailable`` the image could not be pulled or inspected.

Subcommands:
  compare           compare a lock with a ``pip list --format=freeze`` file
  verify-published  pull each current release for a platform and write a report
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

import requirements_lock

REPOSITORY = "henriqueslab/dl4miceverywhere"
# Installed by the base image or pip itself, not by the notebook lock.
INSTALLER_PACKAGES = {"pip", "setuptools", "wheel", "distribute"}
PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def normalize_version(version: str) -> str:
    version = version.strip()
    # "1.0" and "1.0.0" are the same release; local labels are compared as written.
    public, _, local = version.partition("+")
    parts = public.split(".")
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts) + (f"+{local}" if local else "")


def parse_pins(text: str) -> Dict[str, str]:
    pins: Dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "-")):
            continue
        match = PIN_RE.match(stripped)
        if match:
            pins[normalize_name(match.group(1))] = match.group(2)
    return pins


def lock_body(lock_text: str) -> str:
    return "\n".join(line for line in lock_text.splitlines() if not line.startswith("#"))


def docker_info_lock_sha(docker_info: str) -> str:
    match = re.search(r'REQUIREMENTS_LOCK_SHA256="([0-9a-f]{64})"', docker_info or "")
    return match.group(1) if match else ""


def compare(lock_text: str, freeze_text: str, docker_info: str = "",
            lock_sha256: str = "") -> Dict[str, object]:
    locked = parse_pins(lock_body(lock_text))
    installed = parse_pins(freeze_text)
    missing = sorted(name for name in locked if name not in installed)
    mismatched = sorted(
        f"{name}: lock {locked[name]}, image {installed[name]}"
        for name in locked
        if name in installed and normalize_version(locked[name]) != normalize_version(installed[name])
    )
    extra = sorted(name for name in installed if name not in locked and name not in INSTALLER_PACKAGES)
    image_sha = docker_info_lock_sha(docker_info)
    identical = bool(lock_sha256 and image_sha and lock_sha256 == image_sha)
    if identical:
        status = "identical"
    elif missing or mismatched or extra:
        status = "differs"
    else:
        status = "equivalent"
    return {
        "status": status,
        "lock_sha256": lock_sha256,
        "image_lock_sha256": image_sha,
        "locked_packages": len(locked),
        "missing": missing,
        "mismatched": mismatched,
        "extra": extra,
    }


def run(command: List[str]) -> subprocess.CompletedProcess:
    print("+ " + " ".join(command), flush=True)
    return subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)


def verify_one(config: Path, platform: str, repo_root: Path) -> Optional[Dict[str, object]]:
    if platform not in requirements_lock.config_platforms(config):
        return None
    tag = requirements_lock.parse_config_value(config, "docker_hub_image")
    image = f"{REPOSITORY}:{tag}"
    lock_path = requirements_lock.default_lock_path(config, platform)
    entry: Dict[str, object] = {"docker_tag": tag,
                                "lock": lock_path.relative_to(repo_root).as_posix()}
    if not lock_path.is_file():
        entry.update(status="unavailable", detail="no committed lock")
        return entry
    lock_bytes = lock_path.read_bytes()
    pulled = run(["docker", "pull", "--platform", f"linux/{platform}", image])
    if pulled.returncode != 0:
        entry.update(status="unavailable", detail=pulled.stdout.strip()[-500:])
        return entry
    try:
        freeze = run(["docker", "run", "--rm", "--platform", f"linux/{platform}", image,
                      "python", "-m", "pip", "list", "--format=freeze"])
        info = run(["docker", "run", "--rm", "--platform", f"linux/{platform}", image,
                    "cat", "/home/docker_info.txt"])
        if freeze.returncode != 0:
            entry.update(status="unavailable", detail=freeze.stdout.strip()[-500:])
            return entry
        entry.update(compare(lock_bytes.decode("utf-8"), freeze.stdout,
                             info.stdout if info.returncode == 0 else "",
                             hashlib.sha256(lock_bytes).hexdigest()))
        return entry
    finally:
        run(["docker", "image", "rm", image])


def verify_published(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    results: Dict[str, object] = {}
    for config in requirements_lock.iter_configs(repo_root):
        entry = verify_one(config, args.platform, repo_root)
        if entry is not None:
            results[config.relative_to(repo_root).as_posix()] = entry
            print(f"{config.parent.name}: {entry['status']}", flush=True)
    report = {
        "description": (
            "Published images compared with the committed dependency lock for "
            f"linux/{args.platform} (see docs/DEPENDENCY_LOCKS.md)."
        ),
        "platform": args.platform,
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "run_url": args.run_url,
        "results": results,
    }
    output = repo_root / args.output
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {output}")
    return 0


def compare_cli(args: argparse.Namespace) -> int:
    lock_bytes = Path(args.lock).read_bytes()
    info = Path(args.docker_info).read_text(encoding="utf-8") if args.docker_info else ""
    result = compare(lock_bytes.decode("utf-8"), Path(args.freeze).read_text(encoding="utf-8"),
                     info, hashlib.sha256(lock_bytes).hexdigest())
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] in ("identical", "equivalent") else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("compare", help="Compare a lock with pip freeze output")
    one.add_argument("--lock", required=True)
    one.add_argument("--freeze", required=True, help="file with `python -m pip list --format=freeze` output")
    one.add_argument("--docker-info", help="the image's /home/docker_info.txt")
    one.set_defaults(func=compare_cli)
    every = sub.add_parser("verify-published", help="Check every current release for one platform")
    every.add_argument("--repo-root", default=".")
    every.add_argument("--platform", choices=sorted(requirements_lock.PLATFORM_TARGETS), default="arm64")
    every.add_argument("--output", default=".tools/arm64_lock_verification.json")
    every.add_argument("--run-url", default="")
    every.set_defaults(func=verify_published)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
