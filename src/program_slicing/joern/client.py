"""Run Joern CLI commands in short-lived Docker containers."""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from program_slicing.config import validate_image


@dataclass(frozen=True)
class Mount:
    source: Path
    target: str
    readonly: bool = True


class JoernError(RuntimeError):
    def __init__(self, message: str, log: Path | None = None):
        super().__init__(message + (f" (log: {log})" if log else ""))
        self.log = log


class JoernDockerClient:
    def __init__(self, image: str, timeout: int, docker: str = "docker"):
        self.image = validate_image(image)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        self.timeout = timeout
        self.docker = docker

    def check(self) -> str:
        try:
            result = subprocess.run(
                [self.docker, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                timeout=min(self.timeout, 30),
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise JoernError(f"Docker is unavailable: {exc}") from exc
        if result.returncode:
            detail = (result.stderr or result.stdout).strip()[-500:]
            raise JoernError("Docker is unavailable" + (f": {detail}" if detail else ""))
        return result.stdout.strip()

    def command(self, container_name: str, mounts: list[Mount], joern_args: list[str]) -> list[str]:
        command = [self.docker, "run", "--rm", "--name", container_name]
        for mount in mounts:
            source = Path(mount.source).resolve()
            if "," in str(source):
                raise ValueError(f"Docker mount path cannot contain a comma: {source}")
            option = f"type=bind,source={source},target={mount.target}"
            if mount.readonly:
                option += ",readonly"
            command.extend(["--mount", option])
        command.extend([self.image, *joern_args])
        return command

    def run(self, stage: str, joern_args: list[str], mounts: list[Mount], log: Path) -> list[str]:
        container_name = f"program-slicing-{stage}-{uuid.uuid4().hex[:10]}"
        command = self.command(container_name, mounts, joern_args)
        log = Path(log)
        log.parent.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        with log.open("w", encoding="utf-8", errors="replace") as stream:
            stream.write("$ " + json.dumps(command) + "\n\n")
            stream.flush()
            kwargs = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                      else {"start_new_session": True})
            try:
                process = subprocess.Popen(
                    command,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    **kwargs,
                )
            except OSError as exc:
                raise JoernError(f"{stage}: could not start Docker: {exc}", log) from exc
            try:
                code = process.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired as exc:
                process.kill()
                process.wait()
                subprocess.run(
                    [self.docker, "rm", "-f", container_name],
                    capture_output=True,
                    timeout=30,
                    stdin=subprocess.DEVNULL,
                )
                stream.write(f"\n# timeout after {self.timeout}s\n")
                raise JoernError(f"{stage}: timed out after {self.timeout}s", log) from exc
            stream.write(f"\n# exit code {code} after {time.monotonic() - started:.1f}s\n")
        if code:
            raise JoernError(f"{stage}: Docker exited with code {code}", log)
        return command

