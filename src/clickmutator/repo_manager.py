"""Clone pallets/click at a pinned SHA and hand out clean, disposable worktrees."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path


class RepoError(RuntimeError):
    pass


def _git(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8"
    )
    if check and proc.returncode != 0:
        raise RepoError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc


@dataclass
class Worktree:
    path: Path
    name: str


class RepoManager:
    def __init__(self, url: str, commit: str, cache_dir: Path, worktree_dir: Path):
        self.url = url
        self.commit = commit
        self.cache_dir = Path(cache_dir)
        self.worktree_dir = Path(worktree_dir)

    # ------------------------------------------------------------------ clone
    def ensure_clone(self) -> Path:
        """Clone (or reuse) the repository and verify the pinned commit exists."""
        if not (self.cache_dir / ".git").exists():
            self.cache_dir.parent.mkdir(parents=True, exist_ok=True)
            _git("clone", "--quiet", "-c", "core.autocrlf=false", self.url, str(self.cache_dir))
        _git("config", "core.autocrlf", "false", cwd=self.cache_dir, check=False)
        probe = _git("cat-file", "-t", self.commit, cwd=self.cache_dir, check=False)
        if probe.returncode != 0 or probe.stdout.strip() != "commit":
            _git("fetch", "--quiet", "origin", self.commit, cwd=self.cache_dir, check=False)
            probe = _git("cat-file", "-t", self.commit, cwd=self.cache_dir, check=False)
            if probe.returncode != 0:
                raise RepoError(f"pinned commit {self.commit} not found in {self.url}")
        return self.cache_dir

    def baseline_sha(self) -> str:
        return _git("rev-parse", f"{self.commit}^{{commit}}", cwd=self.ensure_clone()).stdout.strip()

    def verify_pin(self) -> str:
        sha = self.baseline_sha()
        if sha != self.commit and not sha.startswith(self.commit):
            raise RepoError(f"commit pin mismatch: config={self.commit} resolved={sha}")
        return sha

    # -------------------------------------------------------------- worktrees
    def new_worktree(self, label: str) -> Worktree:
        repo = self.ensure_clone()
        self.worktree_dir.mkdir(parents=True, exist_ok=True)
        name = f"{label}-{uuid.uuid4().hex[:6]}"
        path = (self.worktree_dir / name).resolve()
        _git("worktree", "add", "--quiet", "--detach", str(path), self.commit, cwd=repo)
        return Worktree(path=path, name=name)

    def drop_worktree(self, wt: Worktree) -> None:
        repo = self.ensure_clone()
        _git("worktree", "remove", "--force", str(wt.path), cwd=repo, check=False)
        if wt.path.exists():
            shutil.rmtree(wt.path, ignore_errors=True)
        _git("worktree", "prune", cwd=repo, check=False)

    # ---------------------------------------------------------------- patches
    @staticmethod
    def forward_patch(wt: Worktree) -> str:
        """Unified diff baseline -> mutated (the injected bug)."""
        return _git("diff", "--no-color", "--no-ext-diff", cwd=wt.path).stdout

    @staticmethod
    def reverse_patch(wt: Worktree) -> str:
        """Unified diff mutated -> baseline: exactly what ``solve.sh`` applies."""
        # ``-R`` swaps the a/ b/ labels, so ask for them pre-swapped to keep conventional headers.
        return _git(
            "diff", "--no-color", "--no-ext-diff", "-R",
            "--src-prefix=b/", "--dst-prefix=a/", cwd=wt.path,
        ).stdout.replace("\r\n", "\n")

    @staticmethod
    def check_reverse_applies(wt: Worktree, reverse_patch: str, scratch: Path) -> bool:
        """Copy the mutated tree (without .git), run ``git apply --check`` there."""
        if scratch.exists():
            shutil.rmtree(scratch)
        export_tree(wt.path, scratch)
        proc = subprocess.run(
            ["git", "apply", "--check", "-"],
            cwd=scratch, input=reverse_patch.replace("\r\n", "\n").encode("utf-8"), capture_output=True,
        )
        shutil.rmtree(scratch, ignore_errors=True)
        return proc.returncode == 0


def export_tree(src: Path, dest: Path) -> None:
    """Copy a worktree without VCS metadata or caches (no git history -> no leakage)."""
    ignore = shutil.ignore_patterns(
        ".git", ".gitignore_orig", "__pycache__", "*.pyc", ".pytest_cache", ".mypy_cache",
        ".tox", ".venv", "*.egg-info", "build", "dist",
    )
    shutil.copytree(src, dest, ignore=ignore, symlinks=False)
