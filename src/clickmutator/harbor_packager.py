"""Emit a strict Harbor v0.25.x task directory.

    <task-id>/
      task.toml
      instruction.md
      environment/Dockerfile
      environment/repo/          (mutated click, no .git)
      solution/solve.sh          (exact reverse patch via `git apply`)
      tests/test.sh
      tests/test_outputs.py
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .repo_manager import Worktree, export_tree

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
REQUIRED_FILES = (
    "task.toml", "instruction.md", "environment/Dockerfile", "solution/solve.sh",
    "tests/test.sh", "tests/test_outputs.py",
)


@dataclass
class PackagedTask:
    task_id: str
    path: Path


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATES)), undefined=StrictUndefined,
        keep_trailing_newline=True, trim_blocks=False, lstrip_blocks=False,
    )


def _write_lf(path: Path, text: str) -> None:
    """Write UTF-8 text with strict Unix LF line endings (safe for Linux containers)."""
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")


def render_solve_sh(reverse_patch: str) -> str:
    reverse_patch = reverse_patch.replace("\r\n", "\n")
    if "\nEOF\n" in reverse_patch or reverse_patch.startswith("EOF\n"):
        raise ValueError("patch contains the heredoc terminator")
    if not reverse_patch.endswith("\n"):
        reverse_patch += "\n"
    return (
        "#!/bin/bash\n"
        "# Reference solution: restores the original (pre-bug) behaviour.\n"
        "set -euo pipefail\n"
        "cd /app\n"
        "git apply --whitespace=nowarn << 'EOF'\n"
        f"{reverse_patch}"
        "EOF\n"
        "exit 0\n"
    )


def _chmod_x(p: Path) -> None:
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def package_task(
    out_dir: Path, task_id: str, wt: Worktree, instruction: str, test_code: str,
    reverse_patch: str, difficulty: str, tags: list[str], author_name: str,
    regression_files: list[str],
) -> PackagedTask:
    env = _env()
    task_dir = Path(out_dir) / task_id
    if task_dir.exists():
        shutil.rmtree(task_dir)
    (task_dir / "environment").mkdir(parents=True)
    (task_dir / "solution").mkdir()
    (task_dir / "tests").mkdir()

    all_tags = ["python", "cli", "click"] + [t for t in tags if t not in ("python", "cli", "click")]
    _write_lf(
        task_dir / "task.toml",
        env.get_template("task.toml.j2").render(
            author_name=author_name, difficulty=difficulty, tags=all_tags
        ),
    )
    _write_lf(task_dir / "instruction.md", instruction)
    _write_lf(task_dir / "environment" / "Dockerfile", env.get_template("Dockerfile.j2").render())
    export_tree(wt.path, task_dir / "environment" / "repo")

    solve = task_dir / "solution" / "solve.sh"
    _write_lf(solve, render_solve_sh(reverse_patch))
    _chmod_x(solve)

    test_sh = task_dir / "tests" / "test.sh"
    _write_lf(test_sh, env.get_template("test.sh.j2").render(regression_files=regression_files))
    _chmod_x(test_sh)
    _write_lf(task_dir / "tests" / "test_outputs.py", test_code)

    validate_layout(task_dir)
    return PackagedTask(task_id=task_id, path=task_dir)


def validate_layout(task_dir: Path) -> None:
    """Structural + schema validation (uses Harbor's own TaskConfig when installed)."""
    missing = [f for f in REQUIRED_FILES if not (task_dir / f).is_file()]
    if missing:
        raise ValueError(f"{task_dir.name}: missing {missing}")
    if not (task_dir / "environment" / "repo").is_dir():
        raise ValueError(f"{task_dir.name}: environment/repo missing")
    if (task_dir / "environment" / "repo" / ".git").exists():
        raise ValueError(f"{task_dir.name}: .git leaked into environment/repo")
    for script in ("solution/solve.sh", "tests/test.sh"):
        if not os.access(task_dir / script, os.X_OK):
            raise ValueError(f"{script} is not executable")
    cfg = tomllib.loads((task_dir / "task.toml").read_text())
    for section in ("metadata", "verifier", "agent"):
        if section not in cfg:
            raise ValueError(f"task.toml missing [{section}]")
    try:
        from harbor.models.task.config import TaskConfig  # type: ignore
    except Exception:  # harbor not installed: structural checks above are all we can do
        return
    TaskConfig.model_validate_toml((task_dir / "task.toml").read_text())
