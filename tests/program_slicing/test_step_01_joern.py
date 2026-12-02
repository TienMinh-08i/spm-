import json
from pathlib import Path

import pytest

from program_slicing.config import DEFAULT_JOERN_IMAGE, load_project, validate_image
from program_slicing.joern.client import JoernDockerClient, Mount
from program_slicing.steps import step_01_joern


COMMIT = "a" * 40


def fixture_project(tmp_path: Path):
    repo = tmp_path / "checkout"
    (repo / "src" / "marshmallow").mkdir(parents=True)
    (repo / "src" / "marshmallow" / "schema.py").write_text("def load():\n    return 1\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_schema.py").write_text("def test_load():\n    pass\n")
    project = tmp_path / "project.json"
    project.write_text(json.dumps({
        "name": "marshmallow",
        "commit": COMMIT,
        "source_root": "src",
        "packages": ["marshmallow"],
        "tests": ["tests"],
    }))
    return repo, project


class FakeClient:
    calls = []

    def __init__(self, image, timeout):
        self.image = image
        self.timeout = timeout

    def check(self):
        return "test-docker"

    def run(self, stage, args, mounts, log):
        self.calls.append((stage, args, mounts))
        output = next(m.source for m in mounts if m.target == "/output")
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        Path(log).write_text(stage)
        if stage == "parse":
            (output / "cpg.bin").write_bytes(b"cpg")
        elif stage == "export-pdg":
            (output / "pdg").mkdir()
            (output / "pdg" / "method.dot").write_text("digraph {}")
        else:
            (output / "full_graph").mkdir()
            (output / "full_graph" / "graph.graphml").write_text("<graphml />")
        return ["docker", stage]


def test_step_01_builds_all_artifacts(tmp_path, monkeypatch):
    repo, project = fixture_project(tmp_path)
    output = tmp_path / "output"
    FakeClient.calls = []
    monkeypatch.setattr(step_01_joern, "_head", lambda unused: COMMIT)
    monkeypatch.setattr(step_01_joern, "JoernDockerClient", FakeClient)

    result = step_01_joern.run(repo, project, output)

    assert result["pdg_files"] == 1
    assert result["full_graph_files"] == 1
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["complete"] is True
    assert manifest["source_scopes"] == ["src/marshmallow", "tests"]
    assert [call[0] for call in FakeClient.calls] == ["parse", "export-pdg", "export-all"]
    assert "--repr" in FakeClient.calls[2][1]
    assert "graphml" in FakeClient.calls[2][1]
    assert step_01_joern.validate_output(output)["project"] == "marshmallow"


def test_validation_detects_changed_artifact(tmp_path, monkeypatch):
    repo, project = fixture_project(tmp_path)
    output = tmp_path / "output"
    FakeClient.calls = []
    monkeypatch.setattr(step_01_joern, "_head", lambda unused: COMMIT)
    monkeypatch.setattr(step_01_joern, "JoernDockerClient", FakeClient)
    step_01_joern.run(repo, project, output)

    (output / "cpg.bin").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed: cpg.bin"):
        step_01_joern.validate_output(output)


def test_step_01_rejects_wrong_commit_before_creating_output(tmp_path, monkeypatch):
    repo, project = fixture_project(tmp_path)
    output = tmp_path / "output"
    monkeypatch.setattr(step_01_joern, "_head", lambda unused: "b" * 40)
    with pytest.raises(ValueError, match="commit mismatch"):
        step_01_joern.run(repo, project, output)
    assert not output.exists()


def test_image_must_be_digest_pinned():
    assert validate_image(DEFAULT_JOERN_IMAGE) == DEFAULT_JOERN_IMAGE
    with pytest.raises(ValueError, match="pinned"):
        validate_image("ghcr.io/joernio/joern:nightly")


def test_docker_command_has_readonly_input_and_writable_output(tmp_path):
    client = JoernDockerClient(DEFAULT_JOERN_IMAGE, 30)
    command = client.command(
        "test-container",
        [Mount(tmp_path / "source", "/input/src"), Mount(tmp_path / "out", "/output", False)],
        ["joern-parse", "/input"],
    )
    mount_options = [command[index + 1] for index, value in enumerate(command) if value == "--mount"]
    assert mount_options[0].endswith(",readonly")
    assert not mount_options[1].endswith(",readonly")
    assert command[-2:] == ["joern-parse", "/input"]


def test_project_requires_tests(tmp_path):
    project = tmp_path / "project.json"
    project.write_text(json.dumps({
        "name": "demo", "commit": COMMIT, "source_root": "src",
        "packages": ["demo"], "tests": [],
    }))
    with pytest.raises(ValueError, match="project.tests"):
        load_project(project)
