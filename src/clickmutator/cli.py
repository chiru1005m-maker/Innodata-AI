"""ClickMutator command line: clone | generate | verify | report | run."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import typer

from . import pipeline
from .verifier import resolve_backend

app = typer.Typer(add_completion=False, help="Generate verified Harbor bug-fixing tasks from pallets/click.")
ConfigOpt = typer.Option(Path("config.yaml"), "--config", "-c", help="Path to config.yaml")


@app.command()
def clone(config: Path = ConfigOpt) -> None:
    """Clone pallets/click and verify the pinned baseline commit."""
    ctx = pipeline.Ctx(config)
    rm = ctx.repo_manager()
    sha = rm.verify_pin()
    typer.echo(f"pallets/click @ {sha} (cache: {rm.cache_dir})")


@app.command()
def generate(
    config: Path = ConfigOpt,
    count: Optional[int] = typer.Option(None, help="Number of verified tasks to produce"),
    seed: Optional[int] = typer.Option(None, help="Deterministic selection seed"),
    provider: Optional[str] = typer.Option(None, help="auto|rule|gemini|anthropic|ollama"),
    backend: Optional[str] = typer.Option(None, help="auto|harbor|local"),
    verify: bool = typer.Option(True, "--verify/--no-verify", help="Run the dual gate right after packaging"),
) -> None:
    """Mutate click, synthesize Harbor task packages and (by default) dual-gate them."""
    ctx = pipeline.Ctx(config)
    m = pipeline.generate(ctx, count=count, seed=seed, provider=provider, backend=backend, verify=verify)
    ok = sum(1 for a in m["attempts"] if a["status"] == "verified")
    typer.echo(f"done: {ok} verified of {sum(1 for a in m['attempts'] if a.get('synthesized'))} synthesized "
               f"-> {ctx.out_dir}")


@app.command()
def verify(
    tasks: Optional[List[Path]] = typer.Argument(None, help="Task directories (default: every task in output_dir)"),
    all_tasks: bool = typer.Option(False, "--all", help="Verify every task in output_dir"),
    config: Path = ConfigOpt,
    backend: Optional[str] = typer.Option(None, help="auto|harbor|local"),
) -> None:
    """Dual-gate verification: `harbor run --agent nop` must give 0.0 and `--agent oracle` 1.0."""
    ctx = pipeline.Ctx(config)
    typer.echo(f"backend: {resolve_backend(backend or ctx.cfg['harbor'].get('backend', 'auto'))}")
    pipeline.verify_existing(ctx, None if all_tasks else tasks, backend)


@app.command()
def report(config: Path = ConfigOpt) -> None:
    """Write pipeline_report.json and PIPELINE_REPORT.md."""
    ctx = pipeline.Ctx(config)
    rep = pipeline.report(ctx)
    s = rep["summary"]
    typer.echo(f"{s['dual_gate_passed']}/{s['tasks_gated']} tasks passed the dual gate "
               f"(rate {s['dual_gate_pass_rate']}); wrote PIPELINE_REPORT.md + pipeline_report.json")


@app.command()
def run(config: Path = ConfigOpt, count: Optional[int] = None, seed: Optional[int] = None,
        provider: Optional[str] = None, backend: Optional[str] = None) -> None:
    """clone -> generate -> verify -> report in one go."""
    ctx = pipeline.Ctx(config)
    pipeline.generate(ctx, count=count, seed=seed, provider=provider, backend=backend, verify=True)
    rep = pipeline.report(ctx)
    typer.echo(f"pass rate: {rep['summary']['dual_gate_pass_rate']}")


if __name__ == "__main__":
    app()
