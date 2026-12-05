"""Orchestration: clone -> enumerate -> mutate -> synthesize -> package -> dual-gate -> report."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import yaml

from . import __version__
from .ast_mutator import (
    Candidate, MutationPlan, apply_candidates, enumerate_repo, seeded_order,
)
from .harbor_packager import package_task, slugify
from .repo_manager import RepoManager
from .reporter import write_reports
from .rule_templates import RULES, SiteRule
from .task_synthesizer import TaskSynthesizer
from .verifier import (
    GateResult, local_reward, quarantine, resolve_backend, verify_task,
)

DIFFICULTIES = ("easy", "medium", "hard")


# --------------------------------------------------------------------------- config
class Ctx:
    def __init__(self, config_path: Path):
        self.config_path = Path(config_path).resolve()
        self.root = self.config_path.parent
        self.cfg = yaml.safe_load(self.config_path.read_text())

    def path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    @property
    def out_dir(self) -> Path:
        d = self.path(self.cfg["generation"]["output_dir"])
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def manifest_path(self) -> Path:
        return self.out_dir / "manifest.json"

    def repo_manager(self) -> RepoManager:
        r = self.cfg["repo"]
        return RepoManager(r["url"], r["commit"], self.path(r["cache_dir"]), self.path(r["worktree_dir"]))

    def load_manifest(self) -> dict:
        if self.manifest_path.exists():
            return json.loads(self.manifest_path.read_text())
        return {"attempts": []}

    def save_manifest(self, m: dict) -> None:
        self.manifest_path.write_text(json.dumps(m, indent=2))


def log(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------------------- planning
def difficulty_of(cands: list[Candidate]) -> str:
    return "hard" if len({c.file for c in cands}) > 1 else "easy"


def build_plans(rules: list[SiteRule], site_map: dict[str, Candidate], seed: int) -> dict[str, list[MutationPlan]]:
    """Group catalog rules whose sites all exist in this baseline into ordered plans per difficulty."""
    queues: dict[str, list[MutationPlan]] = {d: [] for d in DIFFICULTIES}
    for rule in seeded_order(rules, seed, "rules"):
        if not all(s in site_map for s in rule.sites):
            continue
        cands = [site_map[s] for s in rule.sites]
        operator = "coupled" if len(cands) > 1 else cands[0].operator
        queues[rule.difficulty].append(
            MutationPlan(candidates=cands, operator=operator, difficulty=rule.difficulty, site_key=rule.key)
        )
    return queues


def llm_extra_plans(site_map: dict[str, Candidate], used: set[str], seed: int, n: int) -> list[MutationPlan]:
    """Operator-diverse single-site plans for sites that have no catalog entry (LLM-authored tests)."""
    covered = {s for r in RULES for s in r.sites}
    pool = [c for sid, c in site_map.items() if sid not in covered and sid not in used]
    by_op: dict[str, list[Candidate]] = {}
    for c in seeded_order(pool, seed, "extra"):
        by_op.setdefault(c.operator, []).append(c)
    plans: list[MutationPlan] = []
    while len(plans) < n and any(by_op.values()):
        for op in sorted(by_op):
            if by_op[op] and len(plans) < n:
                c = by_op[op].pop()
                plans.append(MutationPlan([c], c.operator, "medium", site_key=c.site_id, extra={"prefer_llm": True}))
    return plans


# ---------------------------------------------------------------------- generation
def _patch_stats(patch: str) -> dict:
    add = sum(1 for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++"))
    rem = sum(1 for l in patch.splitlines() if l.startswith("-") and not l.startswith("---"))
    return {"files": len(re.findall(r"^diff --git", patch, re.M)), "added": add, "removed": rem}


_regression_cache: dict[str, bool] = {}


def regression_ok(baseline: Path, rel: str) -> bool:
    """An upstream test file is usable in test.sh only if it passes on the pristine baseline."""
    if rel in _regression_cache:
        return _regression_cache[rel]
    if not (baseline / rel).exists():
        _regression_cache[rel] = False
        return False
    env = dict(os.environ, PYTHONPATH=str(baseline / "src"), PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", rel],
        cwd=baseline, env=env, capture_output=True, text=True, timeout=600,
    )
    _regression_cache[rel] = p.returncode == 0
    return _regression_cache[rel]


def check_component_necessity(rm: RepoManager, plan: MutationPlan, tests_dir: Path) -> bool:
    """Coupled tasks: with any single component repaired the tests must STILL fail."""
    for i in range(len(plan.candidates)):
        keep = [c for j, c in enumerate(plan.candidates) if j != i]
        wt = rm.new_worktree("necessity")
        try:
            apply_candidates(wt.path, keep)
            reward, err = local_reward(wt.path, tests_dir)
        finally:
            rm.drop_worktree(wt)
        if reward is None:
            raise RuntimeError(f"component necessity check failed to run: {err}")
        if reward != 0.0:
            return False
    return True


def _rmtree_retry(path: Path, retries: int = 5) -> None:
    for i in range(retries):
        try:
            shutil.rmtree(path)
            return
        except PermissionError:
            if i == retries - 1:
                raise
            time.sleep(0.5)


def generate(ctx: Ctx, count: int | None = None, seed: int | None = None, provider: str | None = None,
             backend: str | None = None, verify: bool = True, clean: bool = True) -> dict:
    t_start = time.perf_counter()
    cfg = ctx.cfg
    gen = cfg["generation"]
    count = count or gen["count"]
    seed = gen["seed"] if seed is None else seed
    if provider:
        cfg["llm"]["provider"] = provider
    backend_name = resolve_backend(backend or cfg["harbor"].get("backend", "auto"))
    out_dir = ctx.out_dir
    if clean:
        for p in out_dir.iterdir():
            if p.is_dir():
                _rmtree_retry(p)
            elif p.name == "manifest.json":
                p.unlink()

    rm = ctx.repo_manager()
    sha = rm.verify_pin()
    log(f"[clone] pallets/click pinned at {sha[:12]}")
    base = rm.new_worktree("baseline")
    manifest: dict = {
        "repo": cfg["repo"]["url"], "commit": sha, "seed": seed, "attempts": [],
        "backend": backend_name, "harbor_version": cfg["harbor"]["version"],
        "tool_version": __version__,
    }
    try:
        cands = enumerate_repo(base.path, cfg["target_modules"])
        site_map = {c.site_id: c for c in cands}
        manifest["candidates"] = {
            "total": len(cands),
            "by_operator": dict(Counter(c.operator for c in cands)),
            "by_file": dict(Counter(c.file for c in cands)),
        }
        log(f"[ast] {len(cands)} validated mutation candidates: {manifest['candidates']['by_operator']}")

        synth = TaskSynthesizer(cfg["llm"], base.path)
        manifest["llm_provider"] = synth.provider
        log(f"[llm] synthesizer provider = {synth.provider}; verification backend = {backend_name}")

        queues = build_plans(RULES, site_map, seed)
        mix = dict(gen["difficulty_mix"])
        total_mix = sum(mix.values())
        if count != total_mix:  # rescale: distribute `count` over difficulties round-robin by weight
            order = [d for d in DIFFICULTIES if mix.get(d, 0) > 0] or list(DIFFICULTIES)
            mix = {d: 0 for d in DIFFICULTIES}
            for i in range(count):
                mix[order[i % len(order)]] += 1
        if synth.llm.enabled and synth.llm_extra_sites:
            used = {s for q in queues.values() for p in q for s in [c.site_id for c in p.candidates]}
            queues["medium"] += llm_extra_plans(site_map, used, seed, 6)

        for diff in DIFFICULTIES:
            need = mix.get(diff, 0)
            got = 0
            for plan in queues[diff]:
                if got >= need:
                    break
                rec = _attempt(ctx, rm, base, synth, plan, backend_name, verify, manifest)
                if rec["status"] == "verified" or (not verify and rec.get("synthesized")):
                    got += 1
            if got < need:
                log(f"[warn] only {got}/{need} {diff} tasks available/verified")
    finally:
        rm.drop_worktree(base)
    gen_wall = time.perf_counter() - t_start
    manifest["gen_wall_sec"] = gen_wall
    manifest["wall_sec"] = gen_wall
    ctx.save_manifest(manifest)
    return manifest


def _attempt(ctx: Ctx, rm: RepoManager, base, synth: TaskSynthesizer, plan: MutationPlan,
             backend_name: str, verify: bool, manifest: dict) -> dict:
    gen = ctx.cfg["generation"]
    t0 = time.perf_counter()
    rec: dict = {
        "site_key": plan.site_key, "difficulty": plan.difficulty,
        "operators": sorted({c.operator for c in plan.candidates} | ({"coupled"} if len(plan.candidates) > 1 else set())),
        "files": plan.files, "mutations": [c.description for c in plan.candidates],
        "synthesized": False, "status": "skipped",
    }
    manifest["attempts"].append(rec)
    wt = None
    try:
        wt = rm.new_worktree("mut")
        apply_candidates(wt.path, plan.candidates)  # raises unless ast.parse + ast.unparse succeed
        fwd, rev = rm.forward_patch(wt), rm.reverse_patch(wt)
        if not fwd.strip():
            raise ValueError("mutation produced an empty diff")
        scratch = Path(tempfile.mkdtemp(prefix="cm-chk-")) / "t"
        if not rm.check_reverse_applies(wt, rev, scratch):
            raise ValueError("reverse patch does not apply cleanly to the mutated tree")
        shutil.rmtree(scratch.parent, ignore_errors=True)
        rec["patch_stats"] = _patch_stats(fwd)

        spec = synth.synthesize(plan, fwd)
        regression = []
        if gen.get("include_regression_tests", True):
            regression = [f for f in spec.regression if regression_ok(base.path, f)]
        uid = "".join(c.uid for c in plan.candidates)[:8]
        task_id = f"click-{slugify(plan.site_key.replace('coupled:', 'coupled-'))}-{uid}"
        pkg = package_task(
            ctx.out_dir, task_id, wt, spec.instruction, spec.test_code, rev,
            plan.difficulty, spec.tags, gen["author_name"], regression,
        )
        rec.update(task_id=task_id, title=spec.title, source=spec.source, notes=spec.notes,
                   regression_tests=regression, synthesized=True, status="unverified")
        if len(plan.candidates) > 1:
            ok = check_component_necessity(rm, plan, pkg.path / "tests")
            rec["component_necessity"] = ok
            if not ok:
                raise ValueError("coupled task: a single repaired component already satisfies the tests")
        rec["gen_sec"] = time.perf_counter() - t0
        log(f"[gen ] {task_id} ({plan.difficulty}; {', '.join(rec['operators'])}; {spec.source})")

        if verify:
            result = verify_task(pkg.path, backend=backend_name, jobs_dir=ctx.path(ctx.cfg["harbor"]["jobs_dir"]),
                                 timeout=int(ctx.cfg["harbor"]["timeout_sec"]))
            _apply_gate(ctx, rec, pkg.path, result)
    except Exception as exc:  # noqa: BLE001 - one bad mutation must not stop the factory
        rec["error"] = f"{type(exc).__name__}: {exc}"
        rec.setdefault("gen_sec", time.perf_counter() - t0)
        if rec.get("synthesized") and rec.get("task_id"):
            tdir = ctx.out_dir / rec["task_id"]
            if tdir.exists():
                r = GateResult(rec["task_id"], backend_name, reason=rec["error"])
                dest = quarantine(tdir, ctx.out_dir, r)
                rec.update(status="quarantined", gate=r.to_dict(), quarantine_path=str(dest))
        log(f"[skip] {plan.site_key}: {rec['error']}")
    finally:
        if wt:
            rm.drop_worktree(wt)
    return rec


def _apply_gate(ctx: Ctx, rec: dict, task_dir: Path, result: GateResult) -> None:
    rec["gate"] = result.to_dict()
    if result.passed:
        rec["status"] = "verified"
        log(f"[gate] PASS {task_dir.name}: nop={result.nop_reward} oracle={result.oracle_reward} "
            f"({result.nop_sec + result.oracle_sec:.1f}s, {result.backend})")
    else:
        dest = quarantine(task_dir, ctx.out_dir, result)
        rec["status"] = "quarantined"
        rec["quarantine_path"] = str(dest)
        log(f"[gate] FAIL {task_dir.name}: {result.reason} -> quarantined")


# -------------------------------------------------------------------------- verify
def verify_existing(ctx: Ctx, task_dirs: list[Path] | None, backend: str | None) -> dict:
    t_start = time.perf_counter()
    manifest = ctx.load_manifest()
    backend_name = resolve_backend(backend or ctx.cfg["harbor"].get("backend", "auto"))
    manifest["backend"] = backend_name
    dirs = task_dirs or sorted(p for p in ctx.out_dir.iterdir() if p.is_dir() and not p.name.startswith("_"))
    by_id = {a.get("task_id"): a for a in manifest["attempts"] if a.get("task_id")}
    for d in dirs:
        d = Path(d)
        result = verify_task(d, backend=backend_name, jobs_dir=ctx.path(ctx.cfg["harbor"]["jobs_dir"]),
                             timeout=int(ctx.cfg["harbor"]["timeout_sec"]))
        rec = by_id.get(d.name)
        if rec is None:
            rec = {"site_key": d.name, "difficulty": _difficulty_from_toml(d), "operators": [], "files": [],
                   "task_id": d.name, "synthesized": True, "status": "unverified", "gen_sec": 0.0}
            manifest["attempts"].append(rec)
        _apply_gate(ctx, rec, d, result)
    verify_sec = time.perf_counter() - t_start
    if task_dirs is None:
        manifest["wall_sec"] = manifest.get("gen_wall_sec", 0.0) + verify_sec
    ctx.save_manifest(manifest)
    return manifest


def _difficulty_from_toml(task_dir: Path) -> str:
    import tomllib
    return tomllib.loads((task_dir / "task.toml").read_text()).get("metadata", {}).get("difficulty", "medium")


def report(ctx: Ctx) -> dict:
    manifest = ctx.load_manifest()
    rep = write_reports(manifest, ctx.root)
    return rep
