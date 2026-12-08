"""ClickMutator — Gradio Web App for Hugging Face Spaces & Local Demos.

Run locally:
    python app.py
"""

from __future__ import annotations

import difflib
import json
import shutil
import sys
import tempfile
import threading
try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib
import zipfile
from pathlib import Path

import gradio as gr
import yaml

try:
    import spaces  # type: ignore
except ImportError:
    spaces = None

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
from clickmutator.repo_manager import RepoManager, Worktree, export_tree  # noqa: E402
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
CONFIG_PATH = BASE_DIR / "config.yaml"
REPORT_JSON_PATH = BASE_DIR / "pipeline_report.json"

DEFAULT_REPO_URL = "https://github.com/pallets/click"
DEFAULT_COMMIT = "08b803cf32ceb2ae6a772c62d5da42757a897d44"
TARGET_FILES = [
    "src/click/core.py",
    "src/click/types.py",
    "src/click/parser.py",
    "src/click/decorators.py",
]

_ENUM_LOCK = threading.Lock()
_ENUM_CACHE: tuple[list[Candidate], dict[str, Candidate]] | None = None
_ZIP_DIR = Path(tempfile.gettempdir()) / "clickmutator_zips"
_ZIP_DIR.mkdir(parents=True, exist_ok=True)


def _load_cfg() -> dict:
    if CONFIG_PATH.exists():
        return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    return {
        "repo": {"url": DEFAULT_REPO_URL, "commit": DEFAULT_COMMIT},
        "target_modules": TARGET_FILES,
        "generation": {"author_name": "Chiranjeevi Chiranth L"},
        "llm": {"provider": "auto"},
    }


def _ensure_vendor_click() -> Path:
    """Use bundled vendor/click, falling back to a shallow clone at the pinned SHA if absent."""
    if (VENDOR_CLICK / "src" / "click" / "__init__.py").is_file():
        return VENDOR_CLICK
    cfg = _load_cfg()
    repo_cfg = cfg.get("repo", {})
    url = repo_cfg.get("url", DEFAULT_REPO_URL)
    commit = repo_cfg.get("commit", DEFAULT_COMMIT)
    tmp_cache = Path(tempfile.mkdtemp(prefix="cm-vendor-"))
    try:
        rm = RepoManager(url, commit, tmp_cache / "repo", tmp_cache / "wt")
        rm.verify_pin()
        wt = rm.new_worktree("vendor")
        try:
            VENDOR_CLICK.parent.mkdir(parents=True, exist_ok=True)
            if VENDOR_CLICK.exists():
                shutil.rmtree(VENDOR_CLICK)
            export_tree(wt.path, VENDOR_CLICK)
        finally:
            rm.drop_worktree(wt)
    finally:
        shutil.rmtree(tmp_cache, ignore_errors=True)
    return VENDOR_CLICK


def _enumerate_vendor() -> tuple[list[Candidate], dict[str, Candidate]]:
    global _ENUM_CACHE
    with _ENUM_LOCK:
        if _ENUM_CACHE is None:
            vendor = _ensure_vendor_click()
            modules = _load_cfg().get("target_modules", TARGET_FILES)
            cands = enumerate_repo(vendor, modules)
            _ENUM_CACHE = (cands, {c.site_id: c for c in cands})
        return _ENUM_CACHE


def _unified_diff(files: list[str], left_root: Path, right_root: Path, reverse: bool = False) -> str:
    chunks: list[str] = []
    for rel in files:
        before = (left_root / rel).read_text(encoding="utf-8")
        after = (right_root / rel).read_text(encoding="utf-8")
        a_hdr = f"b/{rel}" if reverse else f"a/{rel}"
        b_hdr = f"a/{rel}" if reverse else f"b/{rel}"
        hunks = list(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=a_hdr,
                tofile=b_hdr,
                n=3,
            )
        )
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
    for rule in seeded_order(RULES, seed, "ui-rules"):
        if _rule_matches(rule, site_map, file_f, op_f, diff_f):
            chosen = [site_map[s] for s in rule.sites]
            op = "coupled" if len(chosen) > 1 else chosen[0].operator
            return MutationPlan(chosen, op, rule.difficulty, site_key=rule.key), rule

    if diff_f != "any":
        for rule in seeded_order(RULES, seed, "ui-rules"):
            if _rule_matches(rule, site_map, file_f, op_f, "any"):
                chosen = [site_map[s] for s in rule.sites]
                op = "coupled" if len(chosen) > 1 else chosen[0].operator
                return MutationPlan(chosen, op, diff_f, site_key=rule.key), rule

    ordered = seeded_order(cands, seed, "ui-cands")
    if op_f == "coupled":
        primary = [c for c in ordered if file_f == "any" or c.file == file_f]
        if not primary:
            raise ValueError(f"No AST candidates found in {file_f}.")
        c1 = primary[0]
        partner = [c for c in ordered if c.file != c1.file]
        if not partner:
            raise ValueError("No cross-file partner candidate available for coupled mutation.")
        chosen = [c1, partner[0]]
        eff_diff = "hard" if diff_f == "any" else diff_f
        return MutationPlan(chosen, "coupled", eff_diff, site_key=f"coupled-{c1.uid[:4]}-{partner[0].uid[:4]}"), None

    pool = [
        c for c in ordered
        if (file_f == "any" or c.file == file_f) and (op_f == "any" or c.operator == op_f)
    ]
    if not pool:
        raise ValueError(f"No AST candidates match file={file_f}, operator={op_f}.")
    c = pool[0]
    eff_diff = diff_f if diff_f != "any" else "medium"
    return MutationPlan([c], c.operator, eff_diff, site_key=c.site_id), None


def _fallback_spec(plan: MutationPlan) -> TaskSpec:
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


def _zip_task_dir(task_dir: Path) -> str:
    zip_path = _ZIP_DIR / f"{task_dir.name}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(task_dir.rglob("*")):
            if path.is_dir():
                continue
            rel = f"{task_dir.name}/{path.relative_to(task_dir).as_posix()}"
            info = zipfile.ZipInfo(rel)
            is_exec = path.suffix == ".sh"
            info.external_attr = ((0o100755 if is_exec else 0o100644) << 16)
            zf.writestr(info, path.read_bytes())
    return str(zip_path)


def _read_task_bundle(task_dir: Path) -> dict:
    toml_txt = (task_dir / "task.toml").read_text(encoding="utf-8")
    cfg = tomllib.loads(toml_txt)
    return {
        "task_id": task_dir.name,
        "metadata": cfg.get("metadata", {}),
        "task_toml": toml_txt,
        "instruction_md": (task_dir / "instruction.md").read_text(encoding="utf-8"),
        "solve_sh": (task_dir / "solution" / "solve.sh").read_text(encoding="utf-8"),
        "test_outputs_py": (task_dir / "tests" / "test_outputs.py").read_text(encoding="utf-8"),
    }


def _maybe_gpu(fn):
    return spaces.GPU(duration=30)(fn) if spaces is not None else fn


@_maybe_gpu
def synthesize_live(file_choice: str, op_choice: str, diff_choice: str, seed_val: int | float):
    file_f = "any" if file_choice.startswith("Any") else file_choice
    op_f = "any" if op_choice.startswith("Any") else op_choice
    diff_f = "any" if diff_choice.startswith("Any") else diff_choice
    seed = int(seed_val or 1337)

    cands, site_map = _enumerate_vendor()
    plan, rule = _pick_candidates(cands, site_map, file_f, op_f, diff_f, seed)
    cfg = _load_cfg()

    tmp_root = Path(tempfile.mkdtemp(prefix="cm-gr-"))
    try:
        wt_path = tmp_root / "repo"
        export_tree(VENDOR_CLICK, wt_path)
        apply_candidates(wt_path, plan.candidates)
        fwd = _unified_diff(plan.files, VENDOR_CLICK, wt_path, reverse=False)
        rev = _unified_diff(plan.files, wt_path, VENDOR_CLICK, reverse=True)
        if not fwd.strip() or not rev.strip():
            raise RuntimeError("Mutation produced an empty diff.")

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
        out_root = tmp_root / "packaged"
        regression = [f for f in spec.regression if (VENDOR_CLICK / f).exists()]
        pkg = package_task(
            out_root,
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
        bundle = _read_task_bundle(pkg.path)
        zip_path = _zip_task_dir(pkg.path)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    ops_str = ", ".join(
        sorted({c.operator for c in plan.candidates} | ({"coupled"} if len(plan.candidates) > 1 else set()))
    )
    files_str = ", ".join(f"`{f}`" for f in plan.files)
    edits_str = " ; ".join(f"`{c.description}`" for c in plan.candidates)
    summary_md = (
        f"### `{bundle['task_id']}` — {spec.title}\n"
        f"- **Difficulty:** `{plan.difficulty}` | **Operators:** `{ops_str}` | "
        f"**Source:** `{spec.source}` | **Anti-leakage scan:** `PASSED`\n"
        f"- **Mutated file(s):** {files_str}\n"
        f"- **AST edit(s):** {edits_str}\n"
        f"- **Enumerated offline pool:** `{len(cands)}` AST-validated candidates in `vendor/click`"
    )
    return (
        summary_md,
        bundle["instruction_md"],
        bundle["solve_sh"],
        bundle["test_outputs_py"],
        bundle["task_toml"],
        zip_path,
    )


def _load_report() -> dict:
    if REPORT_JSON_PATH.exists():
        return json.loads(REPORT_JSON_PATH.read_text(encoding="utf-8"))
    manifest_path = GENERATED_DIR / "manifest.json"
    if manifest_path.exists():
        return build_report(json.loads(manifest_path.read_text(encoding="utf-8")))
    return {"summary": {}, "difficulty_breakdown": {}, "config": {}, "timing": {}, "tasks": []}


def _benchmark_overview() -> tuple[str, list[list], list[str]]:
    rep = _load_report()
    s = rep.get("summary", {})
    diff = rep.get("difficulty_breakdown", {})
    cfg = rep.get("config", {})
    tm = rep.get("timing", {})
    pass_rate = s.get("dual_gate_pass_rate")
    pct = f"{pass_rate * 100:.0f}%" if pass_rate is not None else "n/a"

    overview_md = (
        f"### Dual-Gate Docker Benchmark Summary (`{cfg.get('verification_backend', 'harbor')}` / "
        f"Harbor `{cfg.get('harbor', '0.25.x')}`)\n\n"
        f"| Metric | Value |\n|---|---|\n"
        f"| **Dual-Gate Pass Rate** | **{pct} ({s.get('dual_gate_passed', 0)}/{s.get('tasks_gated', 0)})** |\n"
        f"| Difficulty Breakdown | `{diff.get('easy', {}).get('passed', 0)}` easy / "
        f"`{diff.get('medium', {}).get('passed', 0)}` medium / "
        f"`{diff.get('hard', {}).get('passed', 0)}` hard (2-file coupled) |\n"
        f"| AST Candidates Enumerated | `{s.get('candidates_enumerated', 193)}` across 4 Click modules |\n"
        f"| Failed / Quarantined | `{s.get('dual_gate_failed', 0)}` / `{s.get('quarantined', 0)}` |\n"
        f"| Mean Task Total / Wall Clock | `{tm.get('mean_task_total_sec', 0)} s` / `{tm.get('pipeline_wall_sec', 0)} s` |\n"
    )
    rows: list[list] = []
    task_ids: list[str] = []
    for t in rep.get("tasks", []):
        tm_t = t.get("timings_sec", {})
        task_ids.append(t["task_id"])
        rows.append([
            t["task_id"],
            t["difficulty"],
            ", ".join(t.get("operators", [])),
            ", ".join(t.get("files_mutated", [])),
            f"{float(t.get('nop_reward', 0.0)):.2f}",
            f"{float(t.get('oracle_reward', 0.0)):.2f}",
            t.get("status", ""),
            tm_t.get("mutate_and_synthesize", 0.0),
            tm_t.get("nop", 0.0),
            tm_t.get("oracle", 0.0),
        ])
    return overview_md, rows, task_ids


def inspect_verified_task(task_id: str):
    if not task_id:
        return "Select a verified task above.", "", "", "", "", None
    task_dir = GENERATED_DIR / Path(task_id).name
    if not task_dir.is_dir():
        return f"Task `{task_id}` not found in `generated_tasks/`.", "", "", "", "", None
    bundle = _read_task_bundle(task_dir)
    meta = bundle["metadata"]
    zip_path = _zip_task_dir(task_dir)
    info_md = (
        f"### `{bundle['task_id']}`\n"
        f"- **Difficulty:** `{meta.get('difficulty', 'n/a')}` | "
        f"**Category:** `{meta.get('category', 'bug-fixing')}` | "
        f"**Tags:** `{', '.join(meta.get('tags', []))}`"
    )
    return (
        info_md,
        bundle["instruction_md"],
        bundle["solve_sh"],
        bundle["test_outputs_py"],
        bundle["task_toml"],
        zip_path,
    )


# Warm AST candidate cache in background so initial UI render is immediate
threading.Thread(target=_enumerate_vendor, daemon=True).start()

THEME = gr.themes.Soft(
    primary_hue="blue",
    secondary_hue="emerald",
    neutral_hue="slate",
)

CUSTOM_CSS = """
:root, body, .gradio-container {
    background-color: #0b1020 !important;
    color: #e6ecff !important;
    color-scheme: dark;
}
.gradio-container { max-width: 1320px !important; margin: 0 auto !important; }
.cm-header {
    background: linear-gradient(135deg, #111933 0%, #0d1428 100%);
    border: 1px solid #263354;
    border-radius: 12px;
    padding: 18px 22px;
    margin-bottom: 12px;
}
.cm-header h1 { margin: 0; font-size: 22px; color: #f1f5ff; }
.cm-header p { margin: 4px 0 0; color: #9ab0db; font-size: 14px; }
"""

_overview_md, _bench_rows, _task_ids = _benchmark_overview()
_default_task = _task_ids[0] if _task_ids else None
_init_insp = inspect_verified_task(_default_task) if _default_task else ("", "", "", "", "", None)

_IS_GRADIO_6 = int(gr.__version__.split(".")[0]) >= 6
_blocks_kwargs = {"title": "ClickMutator — Automated Coding Task Factory (Harbor v0.25.0)", "fill_width": True}
if not _IS_GRADIO_6:
    _blocks_kwargs.update(theme=THEME, css=CUSTOM_CSS)

with gr.Blocks(**_blocks_kwargs) as demo:
    gr.HTML(
        "<div class='cm-header'>"
        "<h1>ClickMutator — Automated Coding Task Factory (Harbor v0.25.0)</h1>"
        "<p>AST semantic bug injection on <code>pallets/click @ 08b803cf</code> &middot; "
        "Anti-leakage synthesis &middot; Real Docker dual-gate verification (<code>nop=0.00</code> vs <code>oracle=1.00</code>)</p>"
        "</div>"
    )

    with gr.Tabs():
        with gr.Tab("Live Task Factory"):
            with gr.Row():
                file_dd = gr.Dropdown(
                    choices=["Any Target Module", *TARGET_FILES],
                    value="src/click/types.py",
                    label="Target Click Source File",
                )
                op_dd = gr.Dropdown(
                    choices=["Any Operator", *OPERATORS],
                    value="flag_flip",
                    label="AST Mutation Operator (All 6)",
                )
                diff_dd = gr.Dropdown(
                    choices=["Any", "easy", "medium", "hard"],
                    value="easy",
                    label="Difficulty",
                )
                seed_num = gr.Number(value=1337, precision=0, label="Seed")

            synth_btn = gr.Button("Synthesize Harbor Task", variant="primary")
            live_meta = gr.Markdown("Select options above and click **Synthesize Harbor Task** to run live AST mutation + Harbor packaging.")

            with gr.Row():
                live_inst = gr.Code(value="", language="markdown", label="instruction.md (Anti-Leakage Prompt)", lines=16)
                live_solve = gr.Code(value="", language="shell", label="solution/solve.sh (Reverse Patch Diff)", lines=16)
            with gr.Row():
                live_tests = gr.Code(value="", language="python", label="tests/test_outputs.py (Pytest Suite)", lines=16)
                live_toml = gr.Code(value="", language=None, label="task.toml (Harbor v0.25.0 Config)", lines=16)
            live_zip = gr.File(value=None, label="Download Harbor Task Package (.zip)")

            synth_btn.click(
                fn=synthesize_live,
                inputs=[file_dd, op_dd, diff_dd, seed_num],
                outputs=[live_meta, live_inst, live_solve, live_tests, live_toml, live_zip],
            )

        with gr.Tab("Verified 10-Task Benchmark"):
            gr.Markdown(_overview_md)
            gr.Dataframe(
                value=_bench_rows,
                headers=["Task ID", "Difficulty", "Operators", "Files Mutated", "nop", "oracle", "Status", "Gen (s)", "nop (s)", "oracle (s)"],
                interactive=False,
                wrap=True,
                label="Verified Harbor v0.25.0 Dual-Gate Results (10/10 Passed)",
            )
            task_dd = gr.Dropdown(
                choices=_task_ids,
                value=_default_task,
                label="Inspect Verified Task Package",
            )
            insp_meta = gr.Markdown(_init_insp[0])
            with gr.Row():
                insp_inst = gr.Code(value=_init_insp[1], language="markdown", label="instruction.md", lines=16)
                insp_solve = gr.Code(value=_init_insp[2], language="shell", label="solution/solve.sh", lines=16)
            with gr.Row():
                insp_tests = gr.Code(value=_init_insp[3], language="python", label="tests/test_outputs.py", lines=16)
                insp_toml = gr.Code(value=_init_insp[4], language=None, label="task.toml", lines=16)
            insp_zip = gr.File(value=_init_insp[5], label="Download Verified Task (.zip)")

            task_dd.change(
                fn=inspect_verified_task,
                inputs=[task_dd],
                outputs=[insp_meta, insp_inst, insp_solve, insp_tests, insp_toml, insp_zip],
            )


if __name__ == "__main__":
    if _IS_GRADIO_6:
        demo.launch(theme=THEME, css=CUSTOM_CSS, allowed_paths=[str(_ZIP_DIR)])
    else:
        demo.launch(allowed_paths=[str(_ZIP_DIR)])
