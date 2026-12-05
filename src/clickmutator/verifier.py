"""Dual-gate quality assurance.

    gate 1 (nop):    do nothing         -> reward must be 0.0  (the bug really breaks the tests)
    gate 2 (oracle): run solution/solve.sh -> reward must be 1.0 (the reference patch really fixes them)

Backends
--------
``harbor``  real ``harbor run -p <task> --agent nop|oracle`` (needs Docker + the harbor CLI).
``local``   a faithful sandbox for machines without Docker: the task's *own* test.sh / solve.sh are
            executed against a scratch copy of ``environment/repo`` with ``/app`` and ``/logs``
            remapped to temp dirs, and the reward is read from the same ``reward.txt``.
``auto``    harbor when usable, otherwise local.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class GateResult:
    task_id: str
    backend: str
    nop_reward: float | None = None
    oracle_reward: float | None = None
    nop_sec: float = 0.0
    oracle_sec: float = 0.0
    passed: bool = False
    reason: str = ""
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- backend detection
def docker_usable() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


def harbor_cmd() -> list[str] | None:
    exe = shutil.which("harbor")
    if exe:
        return [exe]
    for name in ("harbor", "harbor.exe"):
        venv_exe = Path(sys.executable).parent / name
        if venv_exe.exists():
            return [str(venv_exe)]
    return None


def resolve_backend(requested: str = "auto") -> str:
    requested = (requested or "auto").lower()
    if requested in ("harbor", "local"):
        return requested
    return "harbor" if (harbor_cmd() and docker_usable()) else "local"


# -------------------------------------------------------------------- harbor backend
def _parse_harbor_reward(job_dir: Path) -> float | None:
    """Extract the trial reward from a Harbor job directory."""
    for res in sorted(job_dir.glob("*/result.json")):
        try:
            data = json.loads(res.read_text())
        except Exception:
            continue
        vr = data.get("verifier_result") or {}
        rewards = vr.get("rewards") or {}
        if "reward" in rewards:
            return float(rewards["reward"])
        if rewards:
            return float(next(iter(rewards.values())))
    for txt in job_dir.glob("*/verifier/reward.txt"):
        try:
            return float(txt.read_text().strip())
        except ValueError:
            continue
    return None


def _harbor_trial(task_dir: Path, agent: str, jobs_dir: Path, timeout: int) -> tuple[float | None, float, str]:
    cmd = harbor_cmd()
    if not cmd:
        return None, 0.0, "harbor CLI not found"
    t0 = time.perf_counter()
    last_err = ""
    docker_usable()  # warm Docker CLI plugins / pipe before Harbor's 10s preflight check
    for attempt in range(3):
        job_name = f"{task_dir.name}-{agent}-{int(time.time())}-{attempt}"
        full = [*cmd, "run", "-p", str(task_dir), "--agent", agent, "-o", str(jobs_dir), "--job-name", job_name, "-y", "-q"]
        try:
            proc = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return None, time.perf_counter() - t0, f"harbor timeout after {timeout}s"
        reward = _parse_harbor_reward(jobs_dir / job_name)
        if reward is not None:
            return reward, time.perf_counter() - t0, ""
        last_err = (proc.stderr or proc.stdout)[-600:]
        # Harbor's preflight runs `docker info` with a 10s timeout, which can trip on Windows Docker Desktop.
        if "Docker daemon is not running" in last_err and attempt < 2 and docker_usable():
            time.sleep(2)
            continue
        break
    return None, time.perf_counter() - t0, last_err


# --------------------------------------------------------------------- local backend
def _find_bash() -> str:
    if os.name == "nt":
        git_exe = shutil.which("git")
        if git_exe:
            candidate = Path(git_exe).resolve().parents[1] / "bin" / "bash.exe"
            if candidate.exists():
                return str(candidate)
        default = Path(r"C:\Program Files\Git\bin\bash.exe")
        if default.exists():
            return str(default)
    return shutil.which("bash") or "bash"


def _remap(script: str, app: Path, logs: Path) -> str:
    script = re.sub(r"(?<![\w/.\-])/app(?![\w])", lambda _: app.as_posix(), script)
    script = re.sub(r"(?<![\w/.\-])/logs(?![\w])", lambda _: logs.as_posix(), script)
    return script


def local_reward(
    repo_dir: Path, tests_dir: Path, solve_sh: Path | None = None, timeout: int = 300,
) -> tuple[float | None, str]:
    """Run (optional solve.sh) then test.sh in a scratch copy of ``repo_dir``."""
    root = Path(tempfile.mkdtemp(prefix="cm-local-"))
    try:
        app, logs, tests = root / "app", root / "logs", root / "tests"
        shutil.copytree(repo_dir, app, symlinks=False)
        shutil.copytree(tests_dir, tests)
        (logs / "verifier").mkdir(parents=True)
        env = dict(
            os.environ,
            PYTHONPATH=str(app / "src"),
            PYTHONDONTWRITEBYTECODE="1",
            PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
        )
        env.pop("PYTEST_ADDOPTS", None)
        bash = _find_bash()
        log = ""
        if solve_sh is not None:
            sol = root / "solve.sh"
            sol.write_text(_remap(solve_sh.read_text(), app, logs).replace("\r\n", "\n"), encoding="utf-8", newline="\n")
            r = subprocess.run([bash, sol.as_posix()], cwd=app, env=env, capture_output=True, text=True, timeout=timeout)
            log += r.stdout[-400:] + r.stderr[-400:]
            if r.returncode != 0:
                return None, f"solve.sh failed (exit {r.returncode}): {log}"
        ts = tests / "test.sh"
        ts.write_text(_remap(ts.read_text(), app, logs).replace("\r\n", "\n"), encoding="utf-8", newline="\n")
        r = subprocess.run([bash, ts.as_posix()], cwd=app, env=env, capture_output=True, text=True, timeout=timeout)
        reward_file = logs / "verifier" / "reward.txt"
        log += r.stdout[-1500:] + r.stderr[-600:]
        if not reward_file.exists():
            return None, "test.sh did not write reward.txt\n" + log
        return float(reward_file.read_text().strip()), log
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _local_trial(task_dir: Path, agent: str, timeout: int) -> tuple[float | None, float, str]:
    t0 = time.perf_counter()
    solve = task_dir / "solution" / "solve.sh" if agent == "oracle" else None
    try:
        reward, log = local_reward(task_dir / "environment" / "repo", task_dir / "tests", solve, timeout)
    except subprocess.TimeoutExpired:
        return None, time.perf_counter() - t0, f"timeout after {timeout}s"
    return reward, time.perf_counter() - t0, "" if reward is not None else log


# ------------------------------------------------------------------------ public API
def verify_task(task_dir: Path, backend: str = "auto", jobs_dir: Path | None = None, timeout: int = 1800) -> GateResult:
    """Run both gates for one task directory."""
    task_dir = Path(task_dir).resolve()
    backend = resolve_backend(backend)
    jobs_dir = Path(jobs_dir or ".cache/harbor_jobs").resolve()
    jobs_dir.mkdir(parents=True, exist_ok=True)
    res = GateResult(task_id=task_dir.name, backend=backend)

    def trial(agent: str) -> tuple[float | None, float, str]:
        if backend == "harbor":
            return _harbor_trial(task_dir, agent, jobs_dir, timeout)
        return _local_trial(task_dir, agent, min(timeout, 600))

    res.nop_reward, res.nop_sec, nop_err = trial("nop")
    res.oracle_reward, res.oracle_sec, oracle_err = trial("oracle")
    if nop_err:
        res.details["nop_log"] = nop_err
    if oracle_err:
        res.details["oracle_log"] = oracle_err

    problems = []
    if res.nop_reward is None:
        problems.append("nop produced no reward")
    elif res.nop_reward != 0.0:
        problems.append(f"nop reward {res.nop_reward} != 0.0 (bug does not break the tests)")
    if res.oracle_reward is None:
        problems.append("oracle produced no reward")
    elif res.oracle_reward != 1.0:
        problems.append(f"oracle reward {res.oracle_reward} != 1.0 (reference patch does not fix the tests)")
    res.passed = not problems
    res.reason = "; ".join(problems) or "dual gate passed"
    return res


def quarantine(task_dir: Path, out_dir: Path, result: GateResult) -> Path:
    """Move a failed task aside together with the reason it failed."""
    qdir = Path(out_dir) / "_quarantine"
    qdir.mkdir(parents=True, exist_ok=True)
    dest = qdir / Path(task_dir).name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.move(str(task_dir), str(dest))
    (dest / "QUARANTINE.json").write_text(json.dumps(result.to_dict(), indent=2))
    return dest
