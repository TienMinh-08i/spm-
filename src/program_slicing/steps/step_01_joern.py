"""Step 1: build a CPG and export Joern PDG/full-graph artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from program_slicing.config import (
    DEFAULT_JOERN_IMAGE,
    DEFAULT_TIMEOUT_SECONDS,
    OUTPUT_ROOT,
    Project,
    load_project,
    validate_image,
)
from program_slicing.joern.client import JoernDockerClient, Mount

SCHEMA = "program-slicing-joern-v1"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_directory(repo: Path, value: str, label: str) -> Path:
    path = (repo / value).resolve()
    if not path.is_relative_to(repo) or not path.is_dir():
        raise ValueError(f"{label} directory is missing or outside checkout: {value}")
    return path


def _source_mounts(repo: Path, project: Project) -> tuple[list[Mount], list[str]]:
    mounts: list[Mount] = []
    scopes: list[str] = []
    source_root = _relative_directory(repo, project.source_root, "source_root")
    for package in project.packages:
        relative = Path(project.source_root, *package.split("."))
        directory = _relative_directory(repo, relative.as_posix(), f"package {package}")
        target = "/input/" + relative.as_posix()
        mounts.append(Mount(directory, target))
        scopes.append(relative.as_posix())
    for entry in project.tests:
        directory = _relative_directory(repo, entry, "test")
        relative = directory.relative_to(repo).as_posix()
        mounts.append(Mount(directory, "/input/" + relative))
        scopes.append(relative)
    if not source_root:
        raise AssertionError("unreachable")
    return mounts, scopes


def _head(repo: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True, timeout=30
        ).strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Could not read checkout commit: {repo}") from exc


def _source_files(repo: Path, scopes: list[str]) -> dict[str, str]:
    files: dict[str, str] = {}
    for scope in scopes:
        for path in sorted((repo / scope).rglob("*.py")):
            files[path.relative_to(repo).as_posix()] = _hash(path)
    if not files:
        raise ValueError("Selected source and test scopes contain no Python files")
    return files


def _artifact_files(output: Path) -> dict[str, str]:
    return {
        path.relative_to(output).as_posix(): _hash(path)
        for path in sorted(output.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }


def _files_digest(files: dict[str, str]) -> str:
    value = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _nonempty_files(root: Path, suffix: str) -> list[Path]:
    return [path for path in sorted(root.rglob(f"*{suffix}")) if path.is_file() and path.stat().st_size]


def default_output(project: Project) -> Path:
    return OUTPUT_ROOT / project.name / "step_01"


def validate_output(output: Path) -> dict:
    """Verify the sealed Step 1 manifest and every recorded artifact hash."""
    output = Path(output).expanduser().resolve()
    manifest_path = output / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Step 1 manifest is missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != SCHEMA or not manifest.get("complete"):
        raise ValueError("Step 1 output is incomplete or has an unsupported manifest schema")
    recorded = manifest.get("files")
    if not isinstance(recorded, dict):
        raise ValueError("Step 1 manifest does not contain artifact hashes")
    actual = _artifact_files(output)
    problems = [f"changed: {name}" for name in sorted(set(recorded) & set(actual))
                if recorded[name] != actual[name]]
    problems += [f"missing: {name}" for name in sorted(set(recorded) - set(actual))]
    problems += [f"unexpected: {name}" for name in sorted(set(actual) - set(recorded))]
    if problems or manifest.get("output_digest") != _files_digest(actual):
        raise ValueError("Step 1 artifact mismatch: " + "; ".join(problems[:20] or ["output_digest"]))
    if "cpg.bin" not in actual or not any(name.startswith("pdg/") and name.endswith(".dot") for name in actual):
        raise ValueError("Step 1 manifest is missing CPG or PDG artifacts")
    if not any(name.startswith("full_graph/") and name.endswith(".graphml") for name in actual):
        raise ValueError("Step 1 manifest is missing full-graph GraphML artifacts")
    return manifest


def run(
    repo: Path,
    project_config: Path,
    output: Path | None = None,
    *,
    image: str | None = None,
    timeout: int | None = None,
) -> dict:
    """Create immutable Step 1 artifacts and return a compact run summary."""
    repo = Path(repo).expanduser().resolve()
    if not repo.is_dir():
        raise ValueError(f"Checkout does not exist: {repo}")
    project = load_project(Path(project_config))
    actual_commit = _head(repo)
    if actual_commit != project.commit:
        raise ValueError(f"Checkout commit mismatch: expected {project.commit}, got {actual_commit}")
    output = Path(output).expanduser().resolve() if output else default_output(project).resolve()
    if output == repo or output.is_relative_to(repo):
        raise ValueError("Output must be outside the analyzed checkout")
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    selected_image = validate_image(image or DEFAULT_JOERN_IMAGE)
    selected_timeout = timeout if timeout is not None else DEFAULT_TIMEOUT_SECONDS
    mounts, scopes = _source_mounts(repo, project)
    source_files = _source_files(repo, scopes)

    output.mkdir(parents=True)
    logs = output / "logs"
    cpg = output / "cpg.bin"
    pdg = output / "pdg"
    full_graph = output / "full_graph"
    output_mount = Mount(output, "/output", readonly=False)
    all_mounts = [*mounts, output_mount]
    manifest = {
        "schema": SCHEMA,
        "status": "running",
        "complete": False,
        "project": project.name,
        "commit": project.commit,
        "started_at": _now(),
        "image": selected_image,
        "timeout_seconds": selected_timeout,
        "source_scopes": scopes,
        "source_files": source_files,
    }
    _write(output / "manifest.json", manifest)
    client = JoernDockerClient(selected_image, selected_timeout)
    try:
        manifest["docker_server"] = client.check()
        commands = {}
        commands["parse"] = client.run(
            "parse",
            ["joern-parse", "/input", "--language", "PYTHONSRC", "--output", "/output/cpg.bin"],
            all_mounts,
            logs / "parse.log",
        )
        commands["export_pdg"] = client.run(
            "export-pdg",
            ["joern-export", "--repr", "pdg", "--out", "/output/pdg", "/output/cpg.bin"],
            all_mounts,
            logs / "export-pdg.log",
        )
        commands["export_all"] = client.run(
            "export-all",
            [
                "joern-export", "--repr", "all", "--format", "graphml",
                "--out", "/output/full_graph", "/output/cpg.bin",
            ],
            all_mounts,
            logs / "export-all.log",
        )
        if not cpg.is_file() or not cpg.stat().st_size:
            raise RuntimeError("Joern parse completed without a nonempty cpg.bin")
        pdg_files = _nonempty_files(pdg, ".dot")
        graphml_files = _nonempty_files(full_graph, ".graphml")
        if not pdg_files:
            raise RuntimeError("Joern export completed without nonempty PDG .dot files")
        if not graphml_files:
            raise RuntimeError("Joern export completed without nonempty full-graph .graphml files")
        files = _artifact_files(output)
        manifest.update(
            status="complete",
            complete=True,
            finished_at=_now(),
            commands=commands,
            counts={"pdg_dot": len(pdg_files), "full_graph_graphml": len(graphml_files)},
            files=files,
            output_digest=_files_digest(files),
        )
        _write(output / "manifest.json", manifest)
        validate_output(output)
        return {
            "status": "complete",
            "project": project.name,
            "output": str(output),
            "cpg": str(cpg),
            "pdg_files": len(pdg_files),
            "full_graph_files": len(graphml_files),
        }
    except Exception as exc:
        manifest.update(
            status="failed", complete=False, finished_at=_now(), error=f"{type(exc).__name__}: {exc}"
        )
        _write(output / "manifest.json", manifest)
        raise
