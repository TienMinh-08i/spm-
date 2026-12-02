"""Orchestration for the program-slicing pipeline."""

from pathlib import Path


def run_step_01(
    repo: Path,
    project_config: Path,
    output: Path | None = None,
    *,
    image: str | None = None,
    timeout: int | None = None,
):
    from program_slicing.steps.step_01_joern import run

    return run(repo, project_config, output, image=image, timeout=timeout)


def validate_step_01(output: Path):
    from program_slicing.steps.step_01_joern import validate_output

    return validate_output(output)

