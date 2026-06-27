"""Validate Claude Skill folders against the SKILL.md spec.

The spec (https://agentskills.io / https://github.com/anthropics/skills)
requires:

- A ``SKILL.md`` file at the root of the skill folder.
- YAML frontmatter with ``name`` (≤64 chars, lowercase, digits, hyphens) and
  ``description`` (≤1024 chars, must include "what" + "when to use").
- A ``scripts/`` folder for executable code (optional but conventional).
- A ``references/`` folder for docs (optional).
- An ``assets/`` folder for resources (optional).

This module is dependency-free (stdlib only) so it can be vendored into any
Skill consumer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .exceptions import SkillNotFoundError, SkillValidationError

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_NAME_RESERVED = {"anthropic", "claude"}
_MAX_DESCRIPTION = 1024
_MAX_NAME = 64
_MAX_STRING = 256


@dataclass(frozen=True)
class SkillMetadata:
    """Validated SKILL.md metadata."""

    name: str
    description: str
    path: Path
    scripts: list[Path] = field(default_factory=list)
    references: list[Path] = field(default_factory=list)
    assets: list[Path] = field(default_factory=list)


def _parse_frontmatter(md_text: str) -> tuple[dict[str, str], str]:
    """Extract YAML frontmatter + body. Minimal parser (no PyYAML dep).

    Supports the subset of YAML used by SKILL.md:
        ---
        key: value
        key2: value with spaces
        ---
    Multi-line values (using ``|`` or ``>``) are not supported — the
    official spec only uses single-line string values for name + description.
    """
    if not md_text.startswith("---"):
        raise SkillValidationError(
            "SKILL.md must start with YAML frontmatter delimited by '---' lines"
        )
    end = md_text.find("\n---", 3)
    if end == -1:
        raise SkillValidationError("SKILL.md frontmatter is not closed (missing second '---' line)")
    body_start = end + 4  # skip "\n---"
    raw = md_text[3:end].strip()
    body = md_text[body_start:].lstrip("\n")
    meta: dict[str, str] = {}
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, body


def _read_skill_md(skill_path: Path) -> str:
    md = skill_path / "SKILL.md"
    if not md.is_file():
        raise SkillNotFoundError(
            f"SKILL.md not found in {skill_path}. "
            "A Claude Skill must contain a SKILL.md file at its root."
        )
    try:
        return md.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise SkillValidationError(f"SKILL.md is not valid UTF-8: {exc}") from exc


def validate_skill(skill_path: str | Path) -> SkillMetadata:
    """Validate a Claude Skill folder. Returns the parsed metadata.

    Raises:
        SkillNotFoundError: if the path or SKILL.md doesn't exist.
        SkillValidationError: if SKILL.md is malformed or fails schema checks.
    """
    path = Path(skill_path).resolve()
    if not path.is_dir():
        raise SkillNotFoundError(f"Skill path is not a directory: {path}")

    md_text = _read_skill_md(path)
    meta, body = _parse_frontmatter(md_text)

    # name
    name = meta.get("name", "")
    if not name:
        raise SkillValidationError("SKILL.md frontmatter is missing 'name'")
    if not _NAME_RE.match(name):
        raise SkillValidationError(
            f"SKILL.md 'name' must match {_NAME_RE.pattern!r} "
            f"(lowercase letters, digits, hyphens; ≤{_MAX_NAME} chars); got {name!r}"
        )
    if name.lower() in _NAME_RESERVED:
        raise SkillValidationError(f"SKILL.md 'name' is reserved (cannot be {name.lower()!r})")

    # description
    description = meta.get("description", "")
    if not description:
        raise SkillValidationError("SKILL.md frontmatter is missing 'description'")
    if len(description) > _MAX_DESCRIPTION:
        raise SkillValidationError(
            f"SKILL.md 'description' is too long: {len(description)} > {_MAX_DESCRIPTION}"
        )
    # Per spec, description must explain both WHAT and WHEN to use
    if len(description) < 20:
        raise SkillValidationError(
            "SKILL.md 'description' should describe both what the Skill does "
            "and when to use it (minimum 20 characters)"
        )
    if not body.strip():
        raise SkillValidationError("SKILL.md body is empty — Skills need instructions in the body")

    # Optional conventional subfolders
    scripts = sorted((path / "scripts").glob("*")) if (path / "scripts").is_dir() else []
    references = sorted((path / "references").glob("*")) if (path / "references").is_dir() else []
    assets = sorted((path / "assets").glob("*")) if (path / "assets").is_dir() else []

    # Scripts in scripts/ should be executable (best-effort hint, not enforced)
    for s in scripts:
        if s.is_file() and s.suffix in (".py", ".sh", ".js", ".ts"):
            # Hint only — many Skills ship .py without execute bit on Windows
            pass

    return SkillMetadata(
        name=name,
        description=description,
        path=path,
        scripts=scripts,
        references=references,
        assets=assets,
    )


__all__ = ["SkillMetadata", "_parse_frontmatter", "_read_skill_md", "validate_skill"]
