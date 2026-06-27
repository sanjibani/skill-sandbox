"""Unit tests for skill-sandbox.

No external dependencies — every test creates a temporary Skill folder
on disk and exercises the validator / sandbox against it.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from skill_sandbox import (
    SkillNotFoundError,
    SkillSandbox,
    SkillValidationError,
    __version__,
    validate_skill,
)

# --- Helpers ---------------------------------------------------------------


def _write_skill(
    path: Path,
    *,
    name: str = "test-skill",
    description: str = "A test skill that does test things for the purpose of testing.",
    body: str = "# Test Skill\n\nThis skill exists only to be tested.\n",
    scripts: dict[str, str] | None = None,
) -> Path:
    """Create a minimal valid Skill folder at ``path``."""
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}",
        encoding="utf-8",
    )
    if scripts:
        (path / "scripts").mkdir(exist_ok=True)
        for fname, content in scripts.items():
            (path / "scripts" / fname).write_text(content, encoding="utf-8")
    return path


# --- Version ---------------------------------------------------------------


def test_version_is_string() -> None:
    assert isinstance(__version__, str)
    assert __version__ == "0.1.0"


# --- Validator -------------------------------------------------------------


def test_validate_minimal_skill(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "skill")
    meta = validate_skill(skill)
    assert meta.name == "test-skill"
    assert meta.path == skill.resolve()
    assert "test" in meta.description.lower()


def test_validate_rejects_missing_skill_md(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    with pytest.raises(SkillNotFoundError):
        validate_skill(bad)


def test_validate_rejects_missing_frontmatter(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "SKILL.md").write_text("# no frontmatter\n", encoding="utf-8")
    with pytest.raises(SkillValidationError) as exc_info:
        validate_skill(bad)
    assert "frontmatter" in str(exc_info.value).lower()


def test_validate_rejects_missing_name(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "SKILL.md").write_text("---\ndescription: missing name\n---\nbody\n", encoding="utf-8")
    with pytest.raises(SkillValidationError) as exc_info:
        validate_skill(bad)
    assert "name" in str(exc_info.value)


def test_validate_rejects_uppercase_name(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "SKILL.md").write_text(
        "---\nname: BadName\ndescription: too short\n---\nbody\n", encoding="utf-8"
    )
    with pytest.raises(SkillValidationError):
        validate_skill(bad)


def test_validate_rejects_reserved_name(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "SKILL.md").write_text(
        "---\nname: anthropic\ndescription: tries to impersonate the brand name here\n---\nbody\n",
        encoding="utf-8",
    )
    with pytest.raises(SkillValidationError):
        validate_skill(bad)


def test_validate_rejects_empty_body(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "SKILL.md").write_text(
        "---\nname: ok\ndescription: short desc that is long enough\n---\n",
        encoding="utf-8",
    )
    with pytest.raises(SkillValidationError) as exc_info:
        validate_skill(bad)
    assert "body" in str(exc_info.value).lower()


def test_validate_discovers_scripts(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"one.py": "print(1)", "two.sh": "echo 2"},
    )
    meta = validate_skill(skill)
    names = sorted(s.name for s in meta.scripts)
    assert names == ["one.py", "two.sh"]


# --- Sandbox: run_script ---------------------------------------------------


def test_run_python_script(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"hello.py": "import sys; print('hello', *sys.argv[1:])"},
    )
    sandbox = SkillSandbox(skill, timeout=5)
    result = sandbox.run_script("hello.py", args=["world", "!"])
    assert result.exit_code == 0
    assert result.stdout.strip() == "hello world !"
    assert result.timed_out is False
    assert result.skill == "test-skill"
    assert result.script == "hello.py"
    assert result.duration_ms >= 0
    assert result.stdout_size == len(result.stdout.encode("utf-8"))
    assert result.request_id  # UUID4 string


def test_run_shell_script(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"hi.sh": "#!/bin/bash\necho hi from shell\n"},
    )
    # Make it executable
    (skill / "scripts" / "hi.sh").chmod(0o755)
    sandbox = SkillSandbox(skill, timeout=5)
    result = sandbox.run_script("hi.sh")
    assert result.exit_code == 0
    assert "hi from shell" in result.stdout


def test_run_returns_nonzero_exit_code(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"fail.py": "import sys; sys.exit(7)"},
    )
    sandbox = SkillSandbox(skill, timeout=5)
    result = sandbox.run_script("fail.py")
    assert result.exit_code == 7


def test_run_missing_script_raises(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "skill")
    sandbox = SkillSandbox(skill)
    with pytest.raises(SkillNotFoundError):
        sandbox.run_script("nope.py")


def test_run_respects_timeout(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"sleepy.py": "import time; time.sleep(10)"},
    )
    sandbox = SkillSandbox(skill, timeout=1)
    result = sandbox.run_script("sleepy.py")
    assert result.timed_out is True
    assert result.exit_code == -1


def test_run_blocks_network_by_default(tmp_path: Path) -> None:
    """The sandbox must set http_proxy / https_proxy to empty so the child
    process can't reach the network."""
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"env.py": "import os, json; print(json.dumps(dict(os.environ)))"},
    )
    sandbox = SkillSandbox(skill, timeout=5, allow_network=False)
    result = sandbox.run_script("env.py")
    env = json.loads(result.stdout)
    assert env.get("SKILL_SANDBOX") == "1"
    assert env.get("SKILL_SANDBOX_ALLOW_NETWORK") == "0"
    # Proxies are blanked out
    assert env.get("http_proxy") == ""
    assert env.get("https_proxy") == ""
    assert env.get("NO_PROXY") == "*"


def test_run_allows_network_when_opted_in(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"env.py": "import os, json; print(json.dumps(dict(os.environ)))"},
    )
    sandbox = SkillSandbox(skill, timeout=5, allow_network=True)
    result = sandbox.run_script("env.py")
    env = json.loads(result.stdout)
    assert env.get("SKILL_SANDBOX_ALLOW_NETWORK") == "1"
    # Network-blocking proxy vars are NOT set
    assert env.get("http_proxy", "UNSET") == "UNSET"


def test_run_pipes_stdin(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"echo_stdin.py": "import sys; print(sys.stdin.read().upper())"},
    )
    sandbox = SkillSandbox(skill, timeout=5)
    result = sandbox.run_script("echo_stdin.py", stdin="hello world")
    assert result.stdout.strip() == "HELLO WORLD"


def test_run_captures_stderr(tmp_path: Path) -> None:
    skill = _write_skill(
        tmp_path / "skill",
        scripts={"noisy.py": "import sys; print('to stderr', file=sys.stderr)"},
    )
    sandbox = SkillSandbox(skill, timeout=5)
    result = sandbox.run_script("noisy.py")
    assert "to stderr" in result.stderr
    assert result.stdout == ""


# --- Audit log format -----------------------------------------------------


def test_run_result_to_jsonl_is_valid_json(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "skill", scripts={"hi.py": "print('hi')"})
    sandbox = SkillSandbox(skill, timeout=5)
    result = sandbox.run_script("hi.py")
    line = result.to_jsonl()
    parsed = json.loads(line)  # raises if not JSON
    assert parsed["skill"] == "test-skill"
    assert parsed["script"] == "hi.py"
    assert parsed["exit_code"] == 0
    assert parsed["timed_out"] is False
    assert parsed["network_allowed"] is False
    assert parsed["memory_limit_mb"] in (512, None)  # None on Windows
    assert isinstance(parsed["request_id"], str)
    assert parsed["timestamp"].endswith("Z")


# --- CLI ------------------------------------------------------------------


def test_cli_validate_text_mode(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skill = _write_skill(tmp_path / "skill")
    rc = subprocess.run(
        [sys.executable, "-m", "skill_sandbox.cli", "validate", str(skill)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rc.returncode == 0
    assert "Valid Skill" in rc.stdout
    assert "test-skill" in rc.stdout


def test_cli_validate_json_mode(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "skill")
    rc = subprocess.run(
        [
            sys.executable,
            "-m",
            "skill_sandbox.cli",
            "validate",
            str(skill),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rc.returncode == 0
    data = json.loads(rc.stdout)
    assert data["name"] == "test-skill"
    assert "scripts" in data


def test_cli_validate_fails_for_missing_skill(tmp_path: Path) -> None:
    rc = subprocess.run(
        [
            sys.executable,
            "-m",
            "skill_sandbox.cli",
            "validate",
            str(tmp_path / "nope"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rc.returncode == 1
    assert "SKILL.md" in rc.stderr or "not" in rc.stderr


def test_cli_run_executes_script(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "skill", scripts={"greet.py": "print('cli says hi')"})
    rc = subprocess.run(
        [
            sys.executable,
            "-m",
            "skill_sandbox.cli",
            "run",
            str(skill),
            "greet.py",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rc.returncode == 0
    assert "cli says hi" in rc.stdout


def test_cli_audit_writes_jsonl_to_stderr(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "skill", scripts={"hi.py": "print('ok')"})
    rc = subprocess.run(
        [
            sys.executable,
            "-m",
            "skill_sandbox.cli",
            "audit",
            str(skill),
            "hi.py",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rc.returncode == 0
    # Audit record is one JSON line; stdout has the script output
    stderr_lines = [ln for ln in rc.stderr.splitlines() if ln.strip().startswith("{")]
    assert len(stderr_lines) == 1
    parsed = json.loads(stderr_lines[0])
    assert parsed["skill"] == "test-skill"
    assert parsed["script"] == "hi.py"
    assert parsed["exit_code"] == 0
    # Stdout has the actual script output
    assert "ok" in rc.stdout


def test_cli_list(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "skill", scripts={"a.py": "print(1)", "b.py": "print(2)"})
    rc = subprocess.run(
        [sys.executable, "-m", "skill_sandbox.cli", "list", str(skill)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rc.returncode == 0
    assert "a.py" in rc.stdout
    assert "b.py" in rc.stdout


def test_cli_version() -> None:
    rc = subprocess.run(
        [sys.executable, "-m", "skill_sandbox.cli", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rc.returncode == 0
    assert "0.1.0" in rc.stdout
