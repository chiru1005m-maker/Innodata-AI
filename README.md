---
title: ClickMutator Task Factory
emoji: 🚀
colorFrom: blue
colorTo: indigo
sdk: gradio
app_file: app.py
python_version: 3.12
pinned: false
---

# ClickMutator

Automated coding-task factory for the **Innodata AI Hackathon (Track 1: Coding Task Factory)**. ClickMutator clones `pallets/click` at a pinned commit (`08b803cf32ceb2ae6a772c62d5da42757a897d44`), enumerates AST-validated semantic mutations across core modules, synthesizes strict **Harbor v0.25.x** task packages with anti-leakage guards, and gates every task through real Docker-backed Harbor dual-gate verification (`nop` = `0.0`, `oracle` = `1.0`).

## Prerequisites

- **Python** `>=3.12`
- **Git** (`core.autocrlf=false` enforced automatically on the cloned baseline)
- **Docker** (Docker Desktop / Docker Engine running for real `harbor` verification)
- **Harbor CLI** `0.25.0` (`pip install -e ".[harbor]"`)

## Setup

### Linux / macOS

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[harbor]"
harbor --version        # expect 0.25.0
docker info             # confirm Docker daemon is running
```

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[harbor]"
harbor --version        # expect 0.25.0
docker info             # confirm Docker Desktop is running
```

> [!NOTE]
> All packaged shell scripts (`solution/solve.sh`, `tests/test.sh`), patches, Dockerfiles, and `environment/repo/` exports are written with Unix `LF` (`\n`) line endings so Linux containers execute them cleanly even when generated on Windows.

## Quick start

Run the full factory pipeline (`clone -> generate -> verify -> report`):

```bash
clickmutator run
```

Or run individual stages:

```bash
clickmutator clone                                  # clone & verify pinned SHA
clickmutator generate --count 10 --provider rule    # synthesize 10 balanced tasks (4 easy, 4 medium, 2 hard)
clickmutator verify --all --backend harbor          # run Harbor nop + oracle Docker trials on all tasks
clickmutator report                                 # write PIPELINE_REPORT.md + pipeline_report.json
```

Useful options:
- `generate --count N --seed S --provider auto|rule|gemini|anthropic|ollama --backend auto|harbor|local --no-verify`
- `verify [TASK_DIRS...] --all --backend auto|harbor|local`

Run a single Harbor trial manually:

```bash
harbor run -p generated_tasks/<task-id> --agent nop      # must write 0 in /logs/verifier/reward.txt
harbor run -p generated_tasks/<task-id> --agent oracle   # must write 1 in /logs/verifier/reward.txt
```

## Architecture

```
config.yaml                 Pinned repo SHA, target modules, difficulty mix, LLM & Harbor config
src/clickmutator/
  repo_manager.py           Clones pallets/click, verifies commit SHA, enforces LF worktrees & clean diffs
  ast_mutator.py            5 AST operators + 2-file coupled plans; validates ast.parse/ast.unparse
  rule_templates.py         Offline catalog of symptom-only prompts, repros, and pytest suites
  task_synthesizer.py       Rule + optional Gemini/Anthropic/Ollama prose/test synthesis + leakage guard
  harbor_packager.py        Writes LF-normalized Harbor v0.25.x task trees & validates via TaskConfig
  verifier.py               Dual-gate runner (`harbor run` Docker backend + Git-Bash/Linux local sandbox)
  pipeline.py               Orchestration, component-necessity checks for coupled tasks, manifest & quarantine
  reporter.py               Emits PIPELINE_REPORT.md and pipeline_report.json
  cli.py                    Typer CLI (`clone | generate | verify | report | run`)
templates/                  Dockerfile.j2, task.toml.j2, test.sh.j2
generated_tasks/            10 verified Harbor tasks + manifest.json
PIPELINE_REPORT.md          Latest verification metrics and per-task Docker timings
SUBMISSION_SUMMARY.md       Hackathon prototype brief and slide-ready metrics
```

### Pipeline flow

1. **Pin & Isolate (`repo_manager.py`):** Clones `pallets/click` at `08b803cf32ceb2ae6a772c62d5da42757a897d44` and spawns clean detached worktrees per mutation.
2. **AST Enumeration (`ast_mutator.py`):** Scans `src/click/core.py`, `types.py`, `parser.py`, and `decorators.py` for 193 validated mutation candidates (minimal byte-span edits verified via `ast.parse`/`ast.unparse` and AST inequality).
3. **Anti-Leakage Synthesis (`task_synthesizer.py`, `rule_templates.py`):** Produces symptom-only `instruction.md` prompts using the public Click API only. A regex/symbol scanner rejects file paths, line numbers, diff headers, `solve.sh` references, and internal symbol names. `environment/repo/` strips `.git` metadata.
4. **Coupled Necessity Check (`pipeline.py`):** For `hard` 2-file tasks, repairs each mutated file individually and asserts the test suite still fails (`reward == 0.0`), ensuring both defects are required.
5. **Harbor Packaging (`harbor_packager.py`):** Emits Harbor `task.toml` (`schema_version = "1.4"`), `instruction.md`, `environment/Dockerfile`, `environment/repo/`, `solution/solve.sh`, `tests/test.sh`, and `tests/test_outputs.py`, validated against Harbor's `TaskConfig`.
6. **Dual-Gate Verification (`verifier.py`):** Runs real Docker trials via `harbor run`:
   - **Gate 1 (`--agent nop`):** Must produce reward `0.0` (the injected bug genuinely breaks the tests).
   - **Gate 2 (`--agent oracle`):** Applies `solution/solve.sh` (`git apply`) and must produce reward `1.0`.
   - Any failing task is automatically moved to `generated_tasks/_quarantine/` with `QUARANTINE.json`.

## Mutation operators

| Operator | Candidates (Click) | What it mutates |
|---|---|---|
| `boundary_inversion` | 58 | `<` <-> `<=`, `>` <-> `>=`, `==` <-> `!=` |
| `default_short_circuit` | 46 | `is None` <-> `is not None`, `and` <-> `or` around envvar/default/obj logic |
| `state_omission` | 45 | Returns raw `value` instead of converted result or drops `state.*.append(...)` updates |
| `flag_flip` | 27 | Flips boolean defaults/kwargs (`min_open`, `max_open`, `case_sensitive`, `allow_extra_args`, ...) |
| `exception_guard` | 17 | Swaps `BadParameter` <-> `UsageError` or bypasses validation guards |
| `coupled` (2-file) | 2 rules | Coordinated two-module bugs (`parser+types`, `core+decorators`) with component-necessity checks |

## Verified benchmark results (`Harbor 0.25.0` + Docker `29.1.3`)

From [PIPELINE_REPORT.md](file:///c:/Users/Chiranjeevi%20Chiranth/Downloads/clickmutator/clickmutator/PIPELINE_REPORT.md):
- **10 / 10 tasks verified (100% dual-gate pass rate)** — `4 easy`, `4 medium`, `2 hard` (multi-file coupled)
- **0 failed / 0 quarantined**
- **Mean per-task total:** `226.088 s` (`nop` + `oracle` Docker trials + synthesis)
- **Pipeline wall clock:** `2733.123 s`
