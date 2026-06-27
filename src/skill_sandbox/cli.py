"""CLI for skill-sandbox.

Usage:
    skill-sandbox validate <skill_path>
    skill-sandbox run <skill_path> <script> [-- args...]
    skill-sandbox audit <skill_path> <script> [-- args...]
    skill-sandbox list <skill_path>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .exceptions import (
    SkillNotFoundError,
    SkillSandboxError,
    SkillValidationError,
)
from .sandbox import SkillSandbox
from .validator import validate_skill


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="skill-sandbox",
        description=(
            "Safe local runtime for Claude Skills. "
            "Validates SKILL.md + runs scripts/ in a sandboxed subprocess "
            "with no network by default, wall-time + memory limits, and "
            "a JSONL audit log per invocation."
        ),
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    # validate
    pv = sub.add_parser("validate", help="Validate a SKILL.md against the spec")
    pv.add_argument("skill_path", type=Path)
    pv.add_argument("--json", action="store_true", help="Emit JSON instead of text")

    # run
    pr = sub.add_parser("run", help="Run a script from the Skill's scripts/ folder")
    pr.add_argument("skill_path", type=Path)
    pr.add_argument("script", help="script filename (e.g. summarize.py)")
    pr.add_argument("script_args", nargs=argparse.REMAINDER, help="args after --")
    pr.add_argument("--timeout", type=float, default=30.0, help="wall-time limit (s)")
    pr.add_argument("--memory-mb", type=int, default=512, help="virtual-memory cap (MB)")
    pr.add_argument(
        "--allow-network",
        action="store_true",
        help="permit outbound HTTP/HTTPS (default: blocked)",
    )

    # audit (alias for run + JSONL to stderr)
    pa = sub.add_parser("audit", help="Run a script + emit JSONL audit record to stderr")
    pa.add_argument("skill_path", type=Path)
    pa.add_argument("script")
    pa.add_argument("script_args", nargs=argparse.REMAINDER)
    pa.add_argument("--timeout", type=float, default=30.0)
    pa.add_argument("--memory-mb", type=int, default=512)
    pa.add_argument("--allow-network", action="store_true")

    # list
    pl = sub.add_parser("list", help="List the scripts/ in a Skill")
    pl.add_argument("skill_path", type=Path)

    return p


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        meta = validate_skill(args.skill_path)
    except (SkillNotFoundError, SkillValidationError) as exc:
        print(f"❌ Validation failed: {exc.message}", file=sys.stderr)
        if isinstance(exc, SkillValidationError):
            print(f"   context: {exc.context}", file=sys.stderr)
        return 1

    if args.json:
        print(
            json.dumps(
                {
                    "name": meta.name,
                    "description": meta.description,
                    "path": str(meta.path),
                    "scripts": [str(s) for s in meta.scripts],
                    "references": [str(r) for r in meta.references],
                    "assets": [str(a) for a in meta.assets],
                },
                indent=2,
            )
        )
    else:
        print(f"✅ Valid Skill: {meta.name}")
        truncated = meta.description[:120]
        suffix = "..." if len(meta.description) > 120 else ""
        print(f"   description: {truncated}{suffix}")
        print(f"   path: {meta.path}")
        print(f"   scripts:     {len(meta.scripts)} file(s)")
        print(f"   references:  {len(meta.references)} file(s)")
        print(f"   assets:      {len(meta.assets)} file(s)")
        if meta.scripts:
            print()
            print("   Script names:")
            for s in meta.scripts:
                print(f"     - {s.name}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    script_args = _extract_script_args(args.script_args)
    try:
        sandbox = SkillSandbox(
            skill_path=args.skill_path,
            timeout=args.timeout,
            memory_mb=args.memory_mb,
            allow_network=args.allow_network,
        )
        result = sandbox.run_script(args.script, args=script_args)
    except SkillNotFoundError as exc:
        print(f"❌ {exc.message}", file=sys.stderr)
        return 1
    except SkillSandboxError as exc:
        print(f"❌ {exc.message}", file=sys.stderr)
        return 1

    print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")

    return 0 if result.exit_code == 0 else result.exit_code


def _cmd_audit(args: argparse.Namespace) -> int:
    """Same as run, but additionally write the JSONL audit record to stderr."""
    script_args = _extract_script_args(args.script_args)
    try:
        sandbox = SkillSandbox(
            skill_path=args.skill_path,
            timeout=args.timeout,
            memory_mb=args.memory_mb,
            allow_network=args.allow_network,
        )
        result = sandbox.run_script(args.script, args=script_args)
    except SkillNotFoundError as exc:
        print(f"❌ {exc.message}", file=sys.stderr)
        return 1
    except SkillSandboxError as exc:
        print(f"❌ {exc.message}", file=sys.stderr)
        return 1

    # Emit JSONL audit record (one line) to stderr
    print(result.to_jsonl(), file=sys.stderr, flush=True)
    # Emit stdout to stdout
    print(result.stdout, end="")
    # Stderr from child process to stderr (separate from audit line)
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")

    return 0 if result.exit_code == 0 else result.exit_code


def _cmd_list(args: argparse.Namespace) -> int:
    try:
        meta = validate_skill(args.skill_path)
    except (SkillNotFoundError, SkillValidationError) as exc:
        print(f"❌ {exc.message}", file=sys.stderr)
        return 1
    for s in meta.scripts:
        print(s.name)
    return 0


def _extract_script_args(raw: list[str]) -> list[str]:
    """Strip the leading ``--`` separator if present."""
    if raw and raw[0] == "--":
        return raw[1:]
    return raw


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "validate":
        return _cmd_validate(args)
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "audit":
        return _cmd_audit(args)
    if args.command == "list":
        return _cmd_list(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
