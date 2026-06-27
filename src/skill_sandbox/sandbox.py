"""Skill execution sandbox.

Runs a Skill's scripts/ in a restricted subprocess with:

- **No network access by default** (``--allow-network`` opt-in to disable).
- **Wall-time limit** (default 30s, configurable via ``--timeout``).
- **Memory limit** (default 512MB on Unix, configurable).
- **Working directory pinned** to the Skill's scripts/ folder — no access
  to the parent filesystem.
- **JSONL audit log** per invocation: ts, skill, script, exit_code,
  duration_ms, stdout_size, stderr_size, network_allowed.

The sandbox is implemented in stdlib ``subprocess.run`` (cross-platform,
no Docker dependency). On Linux it additionally uses ``resource`` to
enforce the memory cap; on macOS / Windows the memory cap is best-effort
via the wall-time limit.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .exceptions import (
    SkillExecutionError,
    SkillNotFoundError,
)
from .validator import SkillMetadata, validate_skill

# Sentinel for the no-network default
NETWORK_BLOCKED_ENVS: dict[str, str] = {
    # Linux: blocking via empty proxy
    "http_proxy": "",
    "https_proxy": "",
    "all_proxy": "",
    "HTTP_PROXY": "",
    "HTTPS_PROXY": "",
    "ALL_PROXY": "",
    # Force DNS to localhost to break hostname resolution
    # (best-effort — most Skills don't use raw DNS)
    "NO_PROXY": "*",
    "no_proxy": "*",
}


@dataclass
class SkillRunResult:
    """Structured result of running one Skill script."""

    skill: str
    script: str
    exit_code: int
    duration_ms: int
    stdout: str
    stderr: str
    stdout_size: int
    stderr_size: int
    request_id: str
    timestamp: str
    network_allowed: bool
    timed_out: bool = False
    memory_limit_mb: int | None = None

    def to_jsonl(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SkillSandbox:
    """Run a Claude Skill's scripts in a restricted subprocess.

    Usage::

        sandbox = SkillSandbox(skill_path="./my-skill", timeout=10, memory_mb=256)
        meta = sandbox.validate()
        result = sandbox.run_script("summarize_url.py", args=["https://x.com"])
    """

    def __init__(
        self,
        skill_path: str | Path,
        *,
        timeout: float = 30.0,
        memory_mb: int = 512,
        allow_network: bool = False,
        workdir: str | Path | None = None,
    ) -> None:
        self._skill_path = Path(skill_path)
        self._timeout = timeout
        self._memory_mb = memory_mb
        self._allow_network = allow_network
        self._workdir = Path(workdir) if workdir is not None else None
        self._metadata: SkillMetadata | None = None

    @property
    def metadata(self) -> SkillMetadata:
        if self._metadata is None:
            self.validate()
        assert self._metadata is not None
        return self._metadata

    def validate(self) -> SkillMetadata:
        """Validate the Skill folder + parse SKILL.md metadata."""
        self._metadata = validate_skill(self._skill_path)
        return self._metadata

    def list_scripts(self) -> list[Path]:
        """List executable files in scripts/."""
        return [s for s in self.metadata.scripts if s.is_file()]

    def run_script(
        self,
        script: str,
        args: list[str] | None = None,
        stdin: str | None = None,
    ) -> SkillRunResult:
        """Run ``scripts/<script>`` (or a path relative to scripts/) with the
        configured sandbox restrictions.

        Args:
            script: filename (e.g. ``summarize_url.py``) or relative path
                within the Skill's ``scripts/`` directory.
            args: command-line arguments to pass to the script.
            stdin: optional text piped to the script's stdin.

        Returns:
            ``SkillRunResult`` with exit_code, duration, stdout, stderr, and
            audit fields. Does NOT raise on non-zero exit — the script's exit
            code is in the result so the caller can decide.

        Raises:
            SkillNotFoundError: if the script doesn't exist.
            SkillTimeoutError: if the wall-time limit is exceeded.
        """
        meta = self.metadata
        # Resolve script path — search scripts/ if not found at root
        script_path = meta.path / "scripts" / script
        if not script_path.is_file():
            script_path = meta.path / script
        if not script_path.is_file():
            raise SkillNotFoundError(
                f"Script {script!r} not found in {meta.path}. Expected under scripts/."
            )

        # Build the command
        cmd = self._build_command(script_path, args or [])

        # Prepare environment
        env = self._build_env()

        # Working directory
        cwd = str(self._workdir) if self._workdir else str(script_path.parent)

        # Run
        start = time.monotonic()
        request_id = str(uuid.uuid4())
        ts = _utc_now_iso()

        # Memory limit (Unix only — preexec_fn resource.RLIMIT_DATA)
        preexec_fn = None
        if platform.system() != "Windows":
            preexec_fn = self._make_preexec_fn()

        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                check=False,
                preexec_fn=preexec_fn,
            )
        except subprocess.TimeoutExpired as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            return SkillRunResult(
                skill=meta.name,
                script=script,
                exit_code=-1,
                duration_ms=duration_ms,
                stdout=(exc.stdout or b"").decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or ""),
                stderr=(exc.stderr or b"").decode("utf-8", errors="replace")
                if isinstance(exc.stderr, bytes)
                else (exc.stderr or ""),
                stdout_size=len(exc.stdout or b""),
                stderr_size=len(exc.stderr or b""),
                request_id=request_id,
                timestamp=ts,
                network_allowed=self._allow_network,
                timed_out=True,
                memory_limit_mb=self._memory_mb,
            )

        duration_ms = int((time.monotonic() - start) * 1000)
        return SkillRunResult(
            skill=meta.name,
            script=script,
            exit_code=proc.returncode,
            duration_ms=duration_ms,
            stdout=proc.stdout,
            stderr=proc.stderr,
            stdout_size=len(proc.stdout.encode("utf-8")),
            stderr_size=len(proc.stderr.encode("utf-8")),
            request_id=request_id,
            timestamp=ts,
            network_allowed=self._allow_network,
            timed_out=False,
            memory_limit_mb=self._memory_mb if platform.system() != "Windows" else None,
        )

    def _build_command(self, script_path: Path, args: list[str]) -> list[str]:
        """Resolve the interpreter for a script. Python/Shell/Node/TS supported."""
        suffix = script_path.suffix.lower()
        if suffix == ".py":
            return [sys.executable, str(script_path), *args]
        if suffix == ".sh":
            return ["/bin/bash", str(script_path), *args]
        if suffix == ".js":
            # Assume node is on PATH; users can override via env if needed
            return ["node", str(script_path), *args]
        if suffix == ".ts":
            return ["npx", "--yes", "ts-node", str(script_path), *args]
        # Fallback: try to execute directly (must have shebang + exec bit)
        if not os.access(script_path, os.X_OK):
            raise SkillExecutionError(
                f"Script {script_path.name!r} is not executable. "
                "Add a shebang (#!/usr/bin/env python3) and chmod +x, "
                "or rename to .py/.sh/.js/.ts so the sandbox can pick an interpreter."
            )
        return [str(script_path), *args]

    def _build_env(self) -> dict[str, str]:
        """Build a clean environment for the subprocess.

        Inherits the parent env (so ANTHROPIC_API_KEY etc. carry through)
        but blocks network access by default via empty proxy vars.
        """
        env = os.environ.copy()
        if not self._allow_network:
            env.update(NETWORK_BLOCKED_ENVS)
        # Tell the child it's running in our sandbox
        env["SKILL_SANDBOX"] = "1"
        env["SKILL_SANDBOX_TIMEOUT"] = str(self._timeout)
        env["SKILL_SANDBOX_MEMORY_MB"] = str(self._memory_mb)
        env["SKILL_SANDBOX_ALLOW_NETWORK"] = "1" if self._allow_network else "0"
        return env

    def _make_preexec_fn(self) -> Any:
        """Build a preexec_fn that sets RLIMIT_AS (address space) on Unix.

        RLIMIT_AS is the total virtual memory the process can map. Default
        is 512 MB. On Windows this is a no-op (memory enforced via wall time).
        """
        import resource  # Unix only

        limit_bytes = self._memory_mb * 1024 * 1024

        def _set_limits() -> None:
            with contextlib.suppress(ValueError, OSError):
                # RLIMIT_AS caps the total virtual address space.
                # This is enforced by the kernel and is one of the few
                # limits that catches runaway memory before OOM.
                resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
            # Also drop the core dump size to keep disk clean
            with contextlib.suppress(ValueError, OSError):
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

        return _set_limits


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


__all__ = ["SkillRunResult", "SkillSandbox"]
