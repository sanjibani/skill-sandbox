"""Skill Sandbox — safe local runtime for Claude Skills.

Different from paid-skills (which monetizes) — this is the **security
layer** that wraps any untrusted SKILL.md and runs its scripts/ in a
sandboxed subprocess (no network by default, resource limits, audit log).

Use cases:
- Run a third-party Skill from GitHub without trusting the author.
- Audit which scripts a Skill actually executes + what they touch.
- Enforce resource limits (CPU, memory, wall time) per Skill invocation.
- Capture stdout / stderr / exit code / JSONL audit per call.

Quick start::

    pip install skill-sandbox
    skill-sandbox validate ./my-skill              # check SKILL.md format
    skill-sandbox run ./my-skill summarize-url    # run a script
    skill-sandbox audit ./my-skill summarize-url  # run + JSONL log to stderr
"""

__version__ = "0.1.0"

from .exceptions import (
    SkillExecutionError,
    SkillNotFoundError,
    SkillSandboxError,
    SkillTimeoutError,
    SkillValidationError,
)
from .sandbox import SkillRunResult, SkillSandbox
from .validator import SkillMetadata, validate_skill

__all__ = [
    "SkillExecutionError",
    "SkillMetadata",
    "SkillNotFoundError",
    "SkillRunResult",
    "SkillSandbox",
    "SkillSandboxError",
    "SkillTimeoutError",
    "SkillValidationError",
    "__version__",
    "validate_skill",
]
