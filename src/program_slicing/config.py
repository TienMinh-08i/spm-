"""Configuration shared by the program-slicing pipeline."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path


DEFAULT_JOERN_IMAGE = (
    "ghcr.io/joernio/joern:nightly@"
    "sha256:f67c8c787be95d9c75765969953b097451d0d1c5acb172fc6e6c22e4487acad9"
)
DEFAULT_TIMEOUT_SECONDS = 1800
OUTPUT_ROOT = Path(__file__).resolve().parent / "output"
_DIGEST_IMAGE = re.compile(r"^[^\s]+@sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class Project:
    name: str
    commit: str
    source_root: str
    packages: tuple[str, ...]
    tests: tuple[str, ...]


def load_project(path: Path) -> Project:
    """Load the minimum project declaration needed to build Joern graphs."""
    path = Path(path).expanduser().resolve()
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Project config must be a JSON object")
    name = value.get("name")
    commit = value.get("commit")
    source_root = value.get("source_root")
    packages = value.get("packages")
    tests = value.get("tests")
    if not isinstance(name, str) or not name or not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise ValueError("project.name must be a nonempty filesystem-safe name")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("project.commit must be a full lowercase Git commit")
    if not isinstance(source_root, str) or not source_root:
        raise ValueError("project.source_root must be a nonempty relative path")
    for key, entries in (("packages", packages), ("tests", tests)):
        if not isinstance(entries, list) or not entries or not all(isinstance(x, str) and x for x in entries):
            raise ValueError(f"project.{key} must be a nonempty list of paths")
    return Project(name, commit, source_root, tuple(packages), tuple(tests))


def validate_image(image: str) -> str:
    if not isinstance(image, str) or not _DIGEST_IMAGE.fullmatch(image):
        raise ValueError("Joern image must be pinned with @sha256:<64 lowercase hex characters>")
    return image

