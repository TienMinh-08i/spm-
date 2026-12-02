"""Command-line entry point for program slicing."""

import argparse
import json
from pathlib import Path

from program_slicing.config import DEFAULT_JOERN_IMAGE, DEFAULT_TIMEOUT_SECONDS
from program_slicing.pipeline import run_step_01, validate_step_01


def _path(value: str) -> Path:
    return Path(value).expanduser().resolve()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build program-slicing artifacts with Joern")
    commands = parser.add_subparsers(dest="command", required=True)
    step = commands.add_parser("step-1", help="Create CPG, PDG DOT and full-graph GraphML artifacts")
    step.add_argument("--repo", required=True, type=_path)
    step.add_argument("--project", required=True, type=_path)
    step.add_argument("--output", type=_path)
    step.add_argument("--image", default=DEFAULT_JOERN_IMAGE)
    step.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    validate = commands.add_parser("validate-step-1", help="Verify hashes of existing Step 1 artifacts")
    validate.add_argument("--output", required=True, type=_path)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "step-1":
        result = run_step_01(
            args.repo, args.project, args.output, image=args.image, timeout=args.timeout
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "validate-step-1":
        manifest = validate_step_01(args.output)
        print(json.dumps({
            "status": "valid",
            "project": manifest["project"],
            "output": str(args.output),
            "counts": manifest["counts"],
        }, ensure_ascii=False, indent=2))
        return 0
    raise AssertionError("unreachable")


if __name__ == "__main__":
    raise SystemExit(main())
