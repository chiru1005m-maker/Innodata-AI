"""Build ``pipeline_report.json`` and ``PIPELINE_REPORT.md`` from the run manifest."""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

DIFFICULTIES = ("easy", "medium", "hard")


def build_report(manifest: dict) -> dict:
    attempts: list[dict] = manifest.get("attempts", [])
    synthesized = [a for a in attempts if a.get("synthesized")]
    gated = [a for a in synthesized if a.get("gate")]
    passed = [a for a in gated if a["gate"]["passed"]]

    by_diff: dict[str, dict] = {}
    for d in DIFFICULTIES:
        s = [a for a in synthesized if a["difficulty"] == d]
        g = [a for a in s if a.get("gate")]
        p = [a for a in g if a["gate"]["passed"]]
        by_diff[d] = {
            "synthesized": len(s), "gated": len(g), "passed": len(p),
            "pass_rate": round(len(p) / len(g), 4) if g else None,
        }

    op_counter = Counter(op for a in passed for op in a.get("operators", []))
    tasks = []
    for a in synthesized:
        g = a.get("gate") or {}
        tasks.append({
            "task_id": a["task_id"], "title": a.get("title"), "difficulty": a["difficulty"],
            "status": a["status"], "operators": a.get("operators", []),
            "files_mutated": a.get("files", []), "synthesis_source": a.get("source"),
            "patch": a.get("patch_stats", {}),
            "nop_reward": g.get("nop_reward"), "oracle_reward": g.get("oracle_reward"),
            "gate_reason": g.get("reason"),
            "timings_sec": {
                "mutate_and_synthesize": round(a.get("gen_sec", 0.0), 3),
                "nop": round(g.get("nop_sec", 0.0), 3),
                "oracle": round(g.get("oracle_sec", 0.0), 3),
                "total": round(a.get("gen_sec", 0.0) + g.get("nop_sec", 0.0) + g.get("oracle_sec", 0.0), 3),
            },
            "component_necessity_checked": a.get("component_necessity"),
        })
    totals = [t["timings_sec"]["total"] for t in tasks]
    cand = manifest.get("candidates", {})
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline": {"repo": manifest.get("repo"), "commit": manifest.get("commit")},
        "config": {
            "seed": manifest.get("seed"), "llm_provider": manifest.get("llm_provider"),
            "verification_backend": manifest.get("backend"), "harbor": manifest.get("harbor_version"),
        },
        "summary": {
            "candidates_enumerated": cand.get("total", 0),
            "mutation_attempts": len(attempts),
            "tasks_synthesized": len(synthesized),
            "tasks_gated": len(gated),
            "dual_gate_passed": len(passed),
            "dual_gate_failed": len(gated) - len(passed),
            "dual_gate_pass_rate": round(len(passed) / len(gated), 4) if gated else None,
            "quarantined": sum(1 for a in synthesized if a["status"] == "quarantined"),
            "skipped_or_failed_before_packaging": len(attempts) - len(synthesized),
        },
        "candidates_by_operator": cand.get("by_operator", {}),
        "candidates_by_file": cand.get("by_file", {}),
        "verified_tasks_by_operator": dict(op_counter),
        "difficulty_breakdown": by_diff,
        "timing": {
            "mean_task_total_sec": round(statistics.mean(totals), 3) if totals else None,
            "max_task_total_sec": round(max(totals), 3) if totals else None,
            "pipeline_wall_sec": round(manifest.get("wall_sec", 0.0), 3),
        },
        "tasks": tasks,
        "skipped": [
            {"site_key": a["site_key"], "difficulty": a["difficulty"], "reason": a.get("error")}
            for a in attempts if not a.get("synthesized")
        ],
    }


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def render_markdown(rep: dict) -> str:
    s = rep["summary"]
    L: list[str] = []
    L += ["# ClickMutator Pipeline Report", ""]
    L += [f"_Generated {rep['generated_at']}_", ""]
    b, c = rep["baseline"], rep["config"]
    L += [
        f"- **Baseline:** `{b['repo']}` @ `{b['commit']}`",
        f"- **Seed:** {c['seed']} - **LLM provider:** {c['llm_provider']} - "
        f"**Verification backend:** {c['verification_backend']} (Harbor {c['harbor']})",
        "",
        "## Summary", "",
        "| Metric | Value |", "|---|---|",
        f"| Mutation candidates enumerated (parse/unparse-validated) | {s['candidates_enumerated']} |",
        f"| Mutation attempts (plans applied to a clean worktree) | {s['mutation_attempts']} |",
        f"| Tasks synthesized & packaged | {s['tasks_synthesized']} |",
        f"| Dual-gate passed (nop = 0.0, oracle = 1.0) | {s['dual_gate_passed']} |",
        f"| Dual-gate failed / quarantined | {s['dual_gate_failed']} / {s['quarantined']} |",
        f"| **Dual-gate pass rate** | **{_pct(s['dual_gate_pass_rate'])}** |",
        "",
        "## Difficulty breakdown", "",
        "| Difficulty | Synthesized | Passed | Pass rate |", "|---|---|---|---|",
    ]
    for d, v in rep["difficulty_breakdown"].items():
        L.append(f"| {d} | {v['synthesized']} | {v['passed']} | {_pct(v['pass_rate'])} |")
    L += ["", "## Candidate pool by operator", "", "| Operator | Candidates | In verified tasks |", "|---|---|---|"]
    ver = rep["verified_tasks_by_operator"]
    for op, n in sorted(rep["candidates_by_operator"].items()):
        L.append(f"| `{op}` | {n} | {ver.get(op, 0)} |")
    if "coupled" in ver:
        L.append(f"| `coupled` (2-file) | - | {ver['coupled']} |")
    L += ["", "## Per-task results", "",
          "| Task | Difficulty | Operators | nop | oracle | Status | Gen s | nop s | oracle s |",
          "|---|---|---|---|---|---|---|---|---|"]
    for t in rep["tasks"]:
        tm = t["timings_sec"]
        L.append(
            f"| `{t['task_id']}` | {t['difficulty']} | {', '.join(t['operators'])} | {t['nop_reward']} | "
            f"{t['oracle_reward']} | {t['status']} | {tm['mutate_and_synthesize']} | {tm['nop']} | {tm['oracle']} |"
        )
    tm = rep["timing"]
    L += ["", "## Timing", "",
          f"- Mean per-task total: {tm['mean_task_total_sec']} s - max: {tm['max_task_total_sec']} s - "
          f"pipeline wall clock: {tm['pipeline_wall_sec']} s"]
    if rep["skipped"]:
        L += ["", "## Skipped before packaging", ""]
        L += [f"- `{k['site_key']}` ({k['difficulty']}): {k['reason']}" for k in rep["skipped"]]
    bad = [t for t in rep["tasks"] if t["status"] != "verified"]
    if bad:
        L += ["", "## Quarantined / unverified", ""]
        L += [f"- `{t['task_id']}`: {t['gate_reason']}" for t in bad]
    L.append("")
    return "\n".join(L)


def write_reports(manifest: dict, out_dir: Path) -> dict:
    rep = build_report(manifest)
    out_dir = Path(out_dir)
    (out_dir / "pipeline_report.json").write_text(json.dumps(rep, indent=2))
    (out_dir / "PIPELINE_REPORT.md").write_text(render_markdown(rep))
    return rep
