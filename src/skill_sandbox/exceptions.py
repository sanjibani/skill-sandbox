"""Typed exception hierarchy for skill-sandbox.

Single source of truth for failure modes. Library users branch on the
specific subclass, never on the message text.
"""

from __future__ import annotations

from typing import Any


class SkillSandboxError(Exception):
    """Base exception for all skill-sandbox errors. Never raised directly."""

    def __init__(self, message: str, **context: Any) -> None:
        super().__init__(message)
        self.message = message
        self.context = context


class SkillValidationError(SkillSandboxError):
    """The SKILL.md is missing or fails schema validation."""


class SkillNotFoundError(SkillSandboxError):
    """The skill path or script file does not exist."""


class SkillExecutionError(SkillSandboxError):
    """The script exited non-zero or raised during execution."""


class SkillTimeoutError(SkillExecutionError):
    """The script exceeded the configured wall-time limit."""
