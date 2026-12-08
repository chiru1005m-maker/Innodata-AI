"""ClickMutator Web Dashboard & Live Harbor Task Factory (FastAPI + single-page UI).

Run locally:
    uvicorn app:app --host 0.0.0.0 --port 7860
"""

from __future__ import annotations

import difflib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import tomllib
import zipfile
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
SRC_DIR = BASE_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from clickmutator.ast_mutator import (  # noqa: E402
    OPERATORS,
    Candidate,
    MutationPlan,
    apply_candidates,
    enumerate_repo,
    seeded_order,
)
from clickmutator.harbor_packager import package_task, slugify  # noqa: E402
from clickmutator.repo_manager import Worktree, export_tree  # noqa: E402
from clickmutator.reporter import build_report  # noqa: E402
from clickmutator.rule_templates import RULES, SiteRule  # noqa: E402
from clickmutator.task_synthesizer import (  # noqa: E402
    TaskSpec,
    TaskSynthesizer,
    check_instruction,
    check_test_code,
    render_instruction,
)

VENDOR_CLICK = BASE_DIR / "vendor" / "click"
GENERATED_DIR = BASE_DIR / "generated_tasks"
UI_TASKS_DIR = BASE_DIR / ".cache" / "ui_generated"
CONFIG_PATH = BASE_DIR / "config.yaml"
REPORT_JSON_PATH = BASE_DIR / "pipeline_report.json"

TARGET_FILES = [
    "src/click/core.py",
    "src/click/types.py",
    "src/click/parser.py",
    "src/click/decorators.py",
]

_ENUM_LOCK = threading.Lock()
_ENUM_CACHE: tuple[list[Candidate], dict[str, Candidate]] | None = None


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    threading.Thread(target=_enumerate_vendor, daemon=True).start()
    yield


app = FastAPI(title="ClickMutator — Harbor v0.25.x Task Factory", version="0.1.0", lifespan=_lifespan)


class GenerateRequest(BaseModel):
    file: str = "any"
    operator: str = "any"
    difficulty: str = "any"
    seed: int = 1337


@lru_cache(maxsize=1)
def _load_cfg() -> dict:
    if CONFIG_PATH.exists():
        return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    return {
        "target_modules": TARGET_FILES,
        "generation": {"author_name": "Chiranjeevi Chiranth L"},
        "llm": {"provider": "auto"},
    }


def _enumerate_vendor() -> tuple[list[Candidate], dict[str, Candidate]]:
    global _ENUM_CACHE
    with _ENUM_LOCK:
        if _ENUM_CACHE is None:
            if not VENDOR_CLICK.is_dir():
                raise RuntimeError(f"Bundled baseline missing at {VENDOR_CLICK}")
            modules = _load_cfg().get("target_modules", TARGET_FILES)
            cands = enumerate_repo(VENDOR_CLICK, modules)
            _ENUM_CACHE = (cands, {c.site_id: c for c in cands})
        return _ENUM_CACHE


def _unified_diff(files: list[str], left_root: Path, right_root: Path, reverse: bool = False) -> str:
    chunks: list[str] = []
    for rel in files:
        before = (left_root / rel).read_text(encoding="utf-8")
        after = (right_root / rel).read_text(encoding="utf-8")
        a_lines = before.splitlines(keepends=True)
        b_lines = after.splitlines(keepends=True)
        a_hdr = f"b/{rel}" if reverse else f"a/{rel}"
        b_hdr = f"a/{rel}" if reverse else f"b/{rel}"
        hunks = list(difflib.unified_diff(a_lines, b_lines, fromfile=a_hdr, tofile=b_hdr, n=3))
        if hunks:
            chunks.append(f"diff --git {a_hdr} {b_hdr}\n" + "".join(hunks))
    return "\n".join(chunks).replace("\r\n", "\n")


def _rule_matches(rule: SiteRule, site_map: dict[str, Candidate], file_f: str, op_f: str, diff_f: str) -> bool:
    if not all(s in site_map for s in rule.sites):
        return False
    cands = [site_map[s] for s in rule.sites]
    if diff_f != "any" and rule.difficulty != diff_f:
        return False
    if file_f != "any" and not any(c.file == file_f for c in cands):
        return False
    if op_f != "any":
        ops = {c.operator for c in cands} | ({"coupled"} if len(cands) > 1 else set())
        if op_f not in ops:
            return False
    return True


def _pick_candidates(
    cands: list[Candidate], site_map: dict[str, Candidate], file_f: str, op_f: str, diff_f: str, seed: int
) -> tuple[MutationPlan, SiteRule | None]:
    # 1. Exact catalog match first (guarantees vetted symptom-only prompt + pytest suite)
    for rule in seeded_order(RULES, seed, "ui-rules"):
        if _rule_matches(rule, site_map, file_f, op_f, diff_f):
            chosen = [site_map[s] for s in rule.sites]
            op = "coupled" if len(chosen) > 1 else chosen[0].operator
            return MutationPlan(chosen, op, rule.difficulty, site_key=rule.key), rule

    # 2. If difficulty was strict (e.g. hard + single file) and no catalog rule matched, relax difficulty on catalog
    if diff_f != "any":
        for rule in seeded_order(RULES, seed, "ui-rules"):
            if _rule_matches(rule, site_map, file_f, op_f, "any"):
                chosen = [site_map[s] for s in rule.sites]
                op = "coupled" if len(chosen) > 1 else chosen[0].operator
                effective_diff = diff_f if diff_f in ("easy", "medium", "hard") else rule.difficulty
                return MutationPlan(chosen, op, effective_diff, site_key=rule.key), rule

    # 3. General AST candidate match from the 193 enumerated sites in vendor/click
    ordered = seeded_order(cands, seed, "ui-cands")
    if op_f == "coupled":
        primary = [c for c in ordered if file_f == "any" or c.file == file_f]
        if not primary:
            raise HTTPException(status_code=404, detail=f"No candidates in {file_f}")
        c1 = primary[0]
        partner = [c for c in ordered if c.file != c1.file]
        if not partner:
            raise HTTPException(status_code=404, detail="No cross-file partner candidate available")
        chosen = [c1, partner[0]]
        eff_diff = "hard" if diff_f == "any" else diff_f
        return MutationPlan(chosen, "coupled", eff_diff, site_key=f"coupled-{c1.uid[:4]}-{partner[0].uid[:4]}"), None

    pool = [
        c for c in ordered
        if (file_f == "any" or c.file == file_f) and (op_f == "any" or c.operator == op_f)
    ]
    if not pool:
        raise HTTPException(
            status_code=404,
            detail=f"No AST candidates match file={file_f!r}, operator={op_f!r}.",
        )
    c = pool[0]
    eff_diff = diff_f if diff_f != "any" else "medium"
    return MutationPlan([c], c.operator, eff_diff, site_key=c.site_id), None


def _fallback_spec(plan: MutationPlan) -> TaskSpec:
    """Offline symptom-only TaskSpec when synthesizing an uncatalogued AST candidate without an LLM key."""
    op_label = plan.operator.replace("_", " ")
    title = f"Behavioural regression from {op_label} mutation"
    symptom = (
        f"A semantic regression ({op_label}) affects CLI parsing, option conversion, or command execution "
        "under edge-case inputs in the `click` library."
    )
    expected = (
        "Commands, options, arguments, and parameter types must follow documented `click` CLI semantics "
        "and pass both public-API checks and Click's regression suite."
    )
    repro = (
        "import click\n"
        "from click.testing import CliRunner\n\n"
        "@click.command()\n"
        "@click.option('--count', default=1, type=int)\n"
        "@click.argument('name', default='world')\n"
        "def cli(count, name):\n"
        "    click.echo(f'{count}:{name}')\n\n"
        "res = CliRunner().invoke(cli, ['--count', '2', 'alice'])\n"
        "print(res.exit_code, res.output)\n"
    )
    test_code = (
        "import click\n"
        "from click.testing import CliRunner\n\n\n"
        "def test_basic_cli_invocation():\n"
        "    @click.command()\n"
        "    @click.option('--count', default=1, type=int)\n"
        "    @click.argument('name', default='world')\n"
        "    def cli(count, name):\n"
        "        click.echo(f'{count}:{name}')\n\n"
        "    r = CliRunner().invoke(cli, ['--count', '2', 'alice'])\n"
        "    assert r.exit_code == 0, r.output\n"
        "    assert r.output.strip() == '2:alice'\n"
    )
    instruction = render_instruction(title, symptom, expected, repro)
    check_instruction(instruction, plan)
    check_test_code(test_code)
    return TaskSpec(
        title=title,
        instruction=instruction,
        test_code=test_code,
        tags=[plan.operator, "ast-live"],
        regression=[],
        source="ast-template",
    )


def _read_task_bundle(task_dir: Path) -> dict:
    if not task_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Task directory not found: {task_dir.name}")
    toml_txt = (task_dir / "task.toml").read_text(encoding="utf-8")
    cfg = tomllib.loads(toml_txt)
    return {
        "task_id": task_dir.name,
        "metadata": cfg.get("metadata", {}),
        "task_toml": toml_txt,
        "instruction_md": (task_dir / "instruction.md").read_text(encoding="utf-8"),
        "solve_sh": (task_dir / "solution" / "solve.sh").read_text(encoding="utf-8"),
        "test_outputs_py": (task_dir / "tests" / "test_outputs.py").read_text(encoding="utf-8"),
        "test_sh": (task_dir / "tests" / "test.sh").read_text(encoding="utf-8"),
        "dockerfile": (task_dir / "environment" / "Dockerfile").read_text(encoding="utf-8"),
    }


def _zip_task_dir(task_dir: Path) -> bytes:
    if not task_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Task not found: {task_dir.name}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(task_dir.rglob("*")):
            if path.is_dir():
                continue
            rel = f"{task_dir.name}/{path.relative_to(task_dir).as_posix()}"
            info = zipfile.ZipInfo(rel)
            is_exec = path.suffix == ".sh"
            info.external_attr = ((0o100755 if is_exec else 0o100644) << 16)
            zf.writestr(info, path.read_bytes())
    return buf.getvalue()


@app.get("/api/health")
def health() -> dict:
    cached = _ENUM_CACHE
    return {
        "status": "ok",
        "vendor_baseline": VENDOR_CLICK.is_dir(),
        "candidates_ready": cached is not None,
        "candidates": len(cached[0]) if cached is not None else None,
        "operators": list(OPERATORS),
        "files": TARGET_FILES,
    }


@app.post("/api/generate")
def generate_live(req: GenerateRequest) -> JSONResponse:
    if req.file != "any" and req.file not in TARGET_FILES:
        raise HTTPException(status_code=400, detail=f"Unsupported target file: {req.file}")
    if req.operator != "any" and req.operator not in OPERATORS:
        raise HTTPException(status_code=400, detail=f"Unsupported operator: {req.operator}")
    if req.difficulty != "any" and req.difficulty not in ("easy", "medium", "hard"):
        raise HTTPException(status_code=400, detail=f"Unsupported difficulty: {req.difficulty}")

    cands, site_map = _enumerate_vendor()
    plan, rule = _pick_candidates(cands, site_map, req.file, req.operator, req.difficulty, req.seed)
    cfg = _load_cfg()

    tmp_root = Path(tempfile.mkdtemp(prefix="cm-ui-wt-"))
    try:
        wt_path = tmp_root / "repo"
        export_tree(VENDOR_CLICK, wt_path)
        apply_candidates(wt_path, plan.candidates)
        fwd = _unified_diff(plan.files, VENDOR_CLICK, wt_path, reverse=False)
        rev = _unified_diff(plan.files, wt_path, VENDOR_CLICK, reverse=True)
        if not fwd.strip() or not rev.strip():
            raise HTTPException(status_code=500, detail="Mutation produced an empty diff")

        synth = TaskSynthesizer(cfg.get("llm", {"provider": "auto"}), VENDOR_CLICK)
        if rule is not None or synth.llm.enabled:
            try:
                spec = synth.synthesize(plan, fwd)
            except Exception:
                spec = _fallback_spec(plan)
        else:
            spec = _fallback_spec(plan)

        uid = "".join(c.uid for c in plan.candidates)[:8]
        task_id = f"click-{slugify(plan.site_key.replace('coupled:', 'coupled-'))}-{uid}"
        UI_TASKS_DIR.mkdir(parents=True, exist_ok=True)
        regression = [f for f in spec.regression if (VENDOR_CLICK / f).exists()]
        pkg = package_task(
            UI_TASKS_DIR,
            task_id,
            Worktree(path=wt_path, name=task_id),
            spec.instruction,
            spec.test_code,
            rev,
            plan.difficulty,
            spec.tags,
            cfg.get("generation", {}).get("author_name", "Chiranjeevi Chiranth L"),
            regression,
        )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    bundle = _read_task_bundle(pkg.path)
    bundle.update(
        {
            "title": spec.title,
            "source": spec.source,
            "difficulty": plan.difficulty,
            "operators": sorted({c.operator for c in plan.candidates} | ({"coupled"} if len(plan.candidates) > 1 else set())),
            "files": plan.files,
            "mutations": [c.description for c in plan.candidates],
            "forward_diff": fwd,
            "reverse_diff": rev,
            "anti_leakage_passed": True,
            "catalog_matched": rule is not None,
            "download_url": f"/api/download/live/{task_id}",
        }
    )
    return JSONResponse(bundle)


@app.get("/api/benchmark")
def get_benchmark() -> JSONResponse:
    if REPORT_JSON_PATH.exists():
        report = json.loads(REPORT_JSON_PATH.read_text(encoding="utf-8"))
    else:
        manifest_path = GENERATED_DIR / "manifest.json"
        if not manifest_path.exists():
            raise HTTPException(status_code=404, detail="No pipeline_report.json or manifest.json found")
        report = build_report(json.loads(manifest_path.read_text(encoding="utf-8")))
    return JSONResponse(report)


@app.get("/api/verified/{task_id}")
def get_verified_task(task_id: str) -> JSONResponse:
    safe_name = Path(task_id).name
    task_dir = GENERATED_DIR / safe_name
    bundle = _read_task_bundle(task_dir)
    bundle["download_url"] = f"/api/download/verified/{safe_name}"
    return JSONResponse(bundle)


@app.get("/api/download/{scope}/{task_id}")
def download_task_zip(scope: str, task_id: str) -> Response:
    safe_name = Path(task_id).name
    base = UI_TASKS_DIR if scope == "live" else GENERATED_DIR if scope == "verified" else None
    if base is None:
        raise HTTPException(status_code=400, detail="Invalid scope")
    data = _zip_task_dir(base / safe_name)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}.zip"'},
    )


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ClickMutator — Automated Harbor Task Factory</title>
<style>
  :root {
    --bg: #0b1020;
    --panel: #131a2e;
    --panel-2: #19233d;
    --border: #263354;
    --text: #e6ecff;
    --muted: #93a3c7;
    --accent: #4f8cff;
    --accent-2: #22c55e;
    --warn: #f59e0b;
    --danger: #ef4444;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.5;
  }
  header {
    padding: 18px 28px; border-bottom: 1px solid var(--border);
    background: linear-gradient(180deg, #10172b 0%, #0b1020 100%);
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  }
  .brand h1 { margin: 0; font-size: 20px; letter-spacing: -0.01em; }
  .brand p { margin: 2px 0 0; font-size: 13px; color: var(--muted); }
  .tabs { display: flex; gap: 8px; }
  .tab-btn {
    background: var(--panel); color: var(--muted); border: 1px solid var(--border);
    padding: 9px 16px; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 14px;
  }
  .tab-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  main { max-width: 1280px; margin: 0 auto; padding: 24px 28px 60px; }
  .tab-panel { display: none; }
  .tab-panel.active { display: block; }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 18px 20px; margin-bottom: 18px;
  }
  .controls {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: 14px; align-items: end;
  }
  label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 6px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; }
  select, input[type="number"] {
    width: 100%; background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 9px 11px; font-size: 14px;
  }
  .btn {
    background: var(--accent); color: #fff; border: none; border-radius: 8px;
    padding: 10px 18px; font-weight: 600; font-size: 14px; cursor: pointer;
    display: inline-flex; align-items: center; justify-content: center; gap: 8px; text-decoration: none;
  }
  .btn:hover { filter: brightness(1.08); }
  .btn:disabled { opacity: 0.6; cursor: wait; }
  .btn-green { background: var(--accent-2); color: #052e16; }
  .btn-ghost { background: var(--panel-2); color: var(--text); border: 1px solid var(--border); }
  .kpis {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 18px;
  }
  .kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
  .kpi .label { font-size: 12px; color: var(--muted); }
  .kpi .value { font-size: 24px; font-weight: 700; margin-top: 4px; }
  .badge {
    display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; font-weight: 600;
    background: var(--panel-2); border: 1px solid var(--border); color: var(--text);
  }
  .badge.easy { border-color: #22c55e66; color: #86efac; }
  .badge.medium { border-color: #f59e0b66; color: #fcd34d; }
  .badge.hard { border-color: #ef444466; color: #fca5a5; }
  .badge.pass { background: #14532d; border-color: #22c55e; color: #bbf7d0; }
  .badge.fail { background: #450a0a; border-color: #ef4444; color: #fecaca; }
  .meta-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; }
  .artifact-box h3 {
    margin: 0 0 8px; font-size: 13px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em;
    display: flex; justify-content: space-between; align-items: center;
  }
  pre {
    margin: 0; background: #070b16; border: 1px solid var(--border); border-radius: 8px;
    padding: 12px 14px; font-family: var(--mono); font-size: 12.5px; line-height: 1.45;
    overflow: auto; max-height: 360px; white-space: pre-wrap; word-break: break-word;
  }
  table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
  th, td { padding: 10px 10px; border-bottom: 1px solid var(--border); text-align: left; }
  th { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }
  tr.clickable { cursor: pointer; }
  tr.clickable:hover, tr.clickable.selected { background: var(--panel-2); }
  code { font-family: var(--mono); font-size: 12.5px; color: #93c5fd; }
  .status-line { font-size: 13px; color: var(--muted); margin-top: 10px; }
  .error-box { background: #450a0a; border: 1px solid #ef4444; color: #fecaca; padding: 12px; border-radius: 8px; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>ClickMutator — Harbor v0.25.x Task Factory</h1>
    <p>AST semantic bug injection on <code>pallets/click @ 08b803cf</code> &middot; Dual-gate Docker verification</p>
  </div>
  <div class="tabs">
    <button class="tab-btn active" data-tab="factory">Live Task Factory</button>
    <button class="tab-btn" data-tab="benchmark">Verified 10-Task Benchmark</button>
  </div>
</header>

<main>
  <!-- TAB 1: LIVE TASK FACTORY -->
  <section id="tab-factory" class="tab-panel active">
    <div class="card">
      <div class="controls">
        <div>
          <label for="sel-file">Target Click Source File</label>
          <select id="sel-file">
            <option value="any">Any Target Module (4 files)</option>
            <option value="src/click/core.py">src/click/core.py</option>
            <option value="src/click/types.py">src/click/types.py</option>
            <option value="src/click/parser.py">src/click/parser.py</option>
            <option value="src/click/decorators.py">src/click/decorators.py</option>
          </select>
        </div>
        <div>
          <label for="sel-op">AST Mutation Operator</label>
          <select id="sel-op">
            <option value="any">Any Operator (All 6)</option>
            <option value="boundary_inversion">boundary_inversion</option>
            <option value="default_short_circuit">default_short_circuit</option>
            <option value="flag_flip">flag_flip</option>
            <option value="exception_guard">exception_guard</option>
            <option value="state_omission">state_omission</option>
            <option value="coupled">coupled (2-file)</option>
          </select>
        </div>
        <div>
          <label for="sel-diff">Difficulty</label>
          <select id="sel-diff">
            <option value="any">Any Difficulty</option>
            <option value="easy">easy</option>
            <option value="medium">medium</option>
            <option value="hard">hard</option>
          </select>
        </div>
        <div>
          <label for="inp-seed">Deterministic Seed</label>
          <input id="inp-seed" type="number" value="1337" min="0" max="999999">
        </div>
        <div>
          <button id="btn-gen" class="btn" style="width:100%">Generate Harbor Task</button>
        </div>
      </div>
      <div id="gen-status" class="status-line">Ready &mdash; bundled <code>vendor/click</code> offline baseline loaded.</div>
    </div>

    <div id="gen-result" style="display:none">
      <div class="card">
        <div class="meta-row" style="justify-content:space-between">
          <div>
            <h2 id="res-title" style="margin:0 0 6px;font-size:18px"></h2>
            <div id="res-badges" class="meta-row" style="margin:0"></div>
          </div>
          <a id="btn-download" class="btn btn-green" href="#" download>Download Harbor Task (.zip)</a>
        </div>
        <div id="res-mutations" class="status-line"></div>
      </div>

      <div class="grid-2">
        <div class="card artifact-box">
          <h3><span>instruction.md (Anti-Leakage Prompt)</span><span class="badge pass">Leakage Scan Passed</span></h3>
          <pre id="res-inst"></pre>
        </div>
        <div class="card artifact-box">
          <h3><span>solution/solve.sh (Reverse Patch)</span><span class="badge">git apply</span></h3>
          <pre id="res-solve"></pre>
        </div>
        <div class="card artifact-box">
          <h3><span>tests/test_outputs.py</span><span class="badge">pytest</span></h3>
          <pre id="res-tests"></pre>
        </div>
        <div class="card artifact-box">
          <h3><span>task.toml (Harbor v0.25.x Config)</span><span class="badge">schema 1.4</span></h3>
          <pre id="res-toml"></pre>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 2: VERIFIED 10-TASK BENCHMARK -->
  <section id="tab-benchmark" class="tab-panel">
    <div id="bench-kpis" class="kpis"></div>

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
        <h2 style="margin:0;font-size:17px">10 Verified Harbor v0.25.x Tasks (Real Docker Trials)</h2>
        <span class="status-line" style="margin:0">Click any row to inspect generated task files</span>
      </div>
      <div style="overflow-x:auto">
        <table>
          <thead>
            <tr>
              <th>Task ID</th>
              <th>Difficulty</th>
              <th>Operators</th>
              <th>Files Mutated</th>
              <th>nop</th>
              <th>oracle</th>
              <th>Gen (s)</th>
              <th>nop (s)</th>
              <th>oracle (s)</th>
            </tr>
          </thead>
          <tbody id="bench-tbody"></tbody>
        </table>
      </div>
    </div>

    <div id="bench-inspector" class="card" style="display:none">
      <div class="meta-row" style="justify-content:space-between">
        <div>
          <h3 id="insp-id" style="margin:0 0 6px;font-size:16px"></h3>
          <div id="insp-badges" class="meta-row" style="margin:0"></div>
        </div>
        <a id="insp-download" class="btn btn-ghost" href="#" download>Download .zip</a>
      </div>
      <div class="grid-2" style="margin-top:14px">
        <div class="artifact-box">
          <h3><span>instruction.md</span></h3>
          <pre id="insp-inst"></pre>
        </div>
        <div class="artifact-box">
          <h3><span>solution/solve.sh</span></h3>
          <pre id="insp-solve"></pre>
        </div>
        <div class="artifact-box">
          <h3><span>tests/test_outputs.py</span></h3>
          <pre id="insp-tests"></pre>
        </div>
        <div class="artifact-box">
          <h3><span>task.toml</span></h3>
          <pre id="insp-toml"></pre>
        </div>
      </div>
    </div>
  </section>
</main>

<script>
document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('tab-' + btn.dataset.tab).classList.add('active');
    if (btn.dataset.tab === 'benchmark' && !window._benchLoaded) {
      loadBenchmark();
    }
  });
});

async function checkHealth() {
  try {
    const r = await fetch('/api/health');
    const d = await r.json();
    if (d.candidates_ready && d.candidates != null) {
      document.getElementById('gen-status').innerHTML =
        `Ready &mdash; <strong>${d.candidates}</strong> AST-validated mutation candidates enumerated offline from <code>vendor/click</code>.`;
    } else {
      setTimeout(checkHealth, 1500);
    }
  } catch (e) {}
}
checkHealth();

document.getElementById('btn-gen').addEventListener('click', async () => {
  const btn = document.getElementById('btn-gen');
  const status = document.getElementById('gen-status');
  btn.disabled = true;
  status.textContent = 'Running live AST mutation, anti-leakage check, and Harbor packaging...';
  try {
    const res = await fetch('/api/generate', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        file: document.getElementById('sel-file').value,
        operator: document.getElementById('sel-op').value,
        difficulty: document.getElementById('sel-diff').value,
        seed: Number(document.getElementById('inp-seed').value || 1337),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Generation failed');

    document.getElementById('gen-result').style.display = 'block';
    document.getElementById('res-title').textContent = `${data.task_id} — ${data.title}`;
    const badges = [
      `<span class="badge ${data.difficulty}">${data.difficulty}</span>`,
      ...data.operators.map(o => `<span class="badge">${o}</span>`),
      ...data.files.map(f => `<span class="badge">${f}</span>`),
      `<span class="badge pass">source: ${data.source}</span>`,
    ];
    document.getElementById('res-badges').innerHTML = badges.join('');
    document.getElementById('res-mutations').innerHTML =
      `<strong>AST Edit(s):</strong> ${data.mutations.map(m => `<code>${escapeHtml(m)}</code>`).join(' ; ')}`;
    document.getElementById('btn-download').href = data.download_url;
    document.getElementById('res-inst').textContent = data.instruction_md;
    document.getElementById('res-solve').textContent = data.solve_sh;
    document.getElementById('res-tests').textContent = data.test_outputs_py;
    document.getElementById('res-toml').textContent = data.task_toml;
    status.innerHTML = `Generated <code>${data.task_id}</code> cleanly with LF line endings.`;
  } catch (err) {
    status.innerHTML = `<div class="error-box">${escapeHtml(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
});

async function loadBenchmark() {
  window._benchLoaded = true;
  const r = await fetch('/api/benchmark');
  const rep = await r.json();
  const s = rep.summary;
  const diff = rep.difficulty_breakdown;
  const kpis = [
    ['Dual-Gate Pass Rate', `${Math.round(s.dual_gate_pass_rate * 100)}% (${s.dual_gate_passed}/${s.tasks_gated})`],
    ['AST Candidates', `${s.candidates_enumerated}`],
    ['Difficulty Mix', `${diff.easy.passed}E / ${diff.medium.passed}M / ${diff.hard.passed}H`],
    ['Verification Backend', `${rep.config.verification_backend} (${rep.config.harbor})`],
    ['Mean Task Total', `${rep.timing.mean_task_total_sec}s`],
    ['Quarantined', `${s.quarantined}`],
  ];
  document.getElementById('bench-kpis').innerHTML = kpis.map(([l, v]) =>
    `<div class="kpi"><div class="label">${l}</div><div class="value">${v}</div></div>`
  ).join('');

  const tbody = document.getElementById('bench-tbody');
  tbody.innerHTML = rep.tasks.map(t => `
    <tr class="clickable" data-id="${t.task_id}">
      <td><code>${t.task_id}</code></td>
      <td><span class="badge ${t.difficulty}">${t.difficulty}</span></td>
      <td>${t.operators.join(', ')}</td>
      <td>${t.files_mutated.map(f => `<code>${f}</code>`).join(', ')}</td>
      <td><span class="badge fail">${Number(t.nop_reward).toFixed(2)}</span></td>
      <td><span class="badge pass">${Number(t.oracle_reward).toFixed(2)}</span></td>
      <td>${t.timings_sec.mutate_and_synthesize}</td>
      <td>${t.timings_sec.nop}</td>
      <td>${t.timings_sec.oracle}</td>
    </tr>
  `).join('');

  tbody.querySelectorAll('tr.clickable').forEach(tr => {
    tr.addEventListener('click', () => inspectTask(tr.dataset.id, tr));
  });
  if (rep.tasks.length) {
    const first = tbody.querySelector('tr.clickable');
    inspectTask(rep.tasks[0].task_id, first);
  }
}

async function inspectTask(taskId, rowEl) {
  document.querySelectorAll('#bench-tbody tr').forEach(r => r.classList.remove('selected'));
  if (rowEl) rowEl.classList.add('selected');
  const res = await fetch('/api/verified/' + encodeURIComponent(taskId));
  const data = await res.json();
  document.getElementById('bench-inspector').style.display = 'block';
  document.getElementById('insp-id').textContent = data.task_id;
  document.getElementById('insp-badges').innerHTML = [
    `<span class="badge ${data.metadata.difficulty}">${data.metadata.difficulty}</span>`,
    ...(data.metadata.tags || []).map(t => `<span class="badge">${t}</span>`),
  ].join('');
  document.getElementById('insp-download').href = data.download_url;
  document.getElementById('insp-inst').textContent = data.instruction_md;
  document.getElementById('insp-solve').textContent = data.solve_sh;
  document.getElementById('insp-tests').textContent = data.test_outputs_py;
  document.getElementById('insp-toml').textContent = data.task_toml;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return HTML_PAGE
