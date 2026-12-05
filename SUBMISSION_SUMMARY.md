# Innodata AI Hackathon — Track 1 (Coding Task Factory) Submission

## a) Prototype Brief (123 words — ready for Hack2Skill)

ClickMutator is an automated coding-task factory built for the Innodata AI Hackathon (Track 1) that transforms a pinned open-source repository (`pallets/click` @ `08b803cf`) into verified Harbor v0.25.x benchmark tasks. Instead of relying on brittle hand-authored bugs, its AST mutation engine enumerates 193 parse/unparse-validated semantic edits across five operators (`boundary_inversion`, `default_short_circuit`, `flag_flip`, `exception_guard`, `state_omission`) plus multi-file `coupled` bugs whose individual halves are proven necessary. An anti-leakage synthesizer generates symptom-only `instruction.md` prompts and pytest suites while stripping `.git` history and forbidding file paths, line numbers, and internal symbols. Every packaged task must pass a strict Docker-backed Harbor dual gate (`--agent nop` = `0.0`, `--agent oracle` = `1.0`). Across 10 balanced tasks (4 easy, 4 medium, 2 hard coupled), ClickMutator achieves a 100% dual-gate pass rate.

---

## b) Slide-by-Slide Deck Content (from `PIPELINE_REPORT.md`)

### Slide 1: Problem & Opportunity
- Coding-agent benchmarks suffer from two major bottlenecks: **manual task curation doesn't scale**, and **synthetic LLM tasks often leak solutions, fail to compile, or pass without fixing the bug**.
- **ClickMutator** automates end-to-end Harbor v0.25.x task generation from a real, pinned open-source codebase (`https://github.com/pallets/click` @ `08b803cf32ceb2ae6a772c62d5da42757a897d44`).
- Produces reproducible, container-isolated bug-fixing benchmarks across `easy`, `medium`, and `hard` difficulty tiers.

### Slide 2: System Architecture (6-Stage Task Factory)
- **1. Pinned Git Isolation (`repo_manager.py`):** Verifies baseline SHA, enforces `core.autocrlf=false`, and creates clean detached worktrees per mutation.
- **2. AST Semantic Mutation Engine (`ast_mutator.py`):** Applies minimal byte-span edits validated via `ast.parse`/`ast.unparse` and AST inequality (`193` validated candidates across `core.py`, `types.py`, `parser.py`, `decorators.py`).
- **3. Anti-Leakage Synthesis (`task_synthesizer.py`, `rule_templates.py`):** Generates symptom-only `instruction.md` + pytest suites (deterministic catalog or optional Gemini/Anthropic/Ollama polish).
- **4. Coupled Necessity Verification (`pipeline.py`):** Ensures `hard` 2-file tasks cannot be solved by fixing only one module.
- **5. Harbor v0.25.x Packaging (`harbor_packager.py`):** Emits LF-normalized `task.toml` (`schema_version = "1.4"`), `Dockerfile`, `solve.sh`, `test.sh`, and `test_outputs.py`, validated with Harbor's `TaskConfig`.
- **6. Dual-Gate Docker Verifier & Quarantine (`verifier.py`):** Executes real `harbor run` Docker trials and quarantines any failing task.

### Slide 3: AST Mutation Engine & Operator Coverage
- **193 AST-validated candidates** enumerated across 4 core modules (`core.py`: 113, `types.py`: 46, `parser.py`: 31, `decorators.py`: 3):
  - `boundary_inversion` (**58 candidates**, 3 in verified tasks): `<` <-> `<=`, `>` <-> `>=`, `==` <-> `!=`
  - `default_short_circuit` (**46 candidates**, 2 in verified tasks): `is None` <-> `is not None`, `and` <-> `or`
  - `state_omission` (**45 candidates**, 2 in verified tasks): returns raw input or drops `state.*.append(...)` updates
  - `flag_flip` (**27 candidates**, 4 in verified tasks): flips boolean config/kwarg defaults (`min_open`, `max_open`, `case_sensitive`, `allow_extra_args`)
  - `exception_guard` (**17 candidates**, 0 in current seed): swaps `BadParameter`/`UsageError` or bypasses validation guards
  - `coupled` (2-file, **2 in verified tasks**): coordinated multi-file defects (`core.py` + `decorators.py`, `parser.py` + `types.py`)

### Slide 4: Anti-Leakage & Quality Guardrails
- **Zero VCS leakage:** `export_tree()` strips `.git`, caches, and build artifacts from `environment/repo/` so agents cannot inspect `git log` or `git diff`.
- **Automated Instruction Leakage Scanner (`check_instruction`):** Rejects file paths (`src/click`, `*.py`), line numbers, unified diff headers (`@@`, `diff --git`), patch commands (`git apply`, `solve.sh`), and internal private/class identifiers not in Click's public API.
- **Test Sandbox Guard (`check_test_code`):** Parses generated pytest modules via AST and enforces an explicit standard-library + `click`/`pytest` import allow-list.
- **Exact Inverse Reference Patch:** `solution/solve.sh` is generated via `git diff -R` on the exact mutated worktree and pre-checked with `git apply --check`.
- **Cross-Platform Container Hygiene:** Enforces Unix `LF` (`\n`) line endings across all scripts, patches, and exported source files.

### Slide 5: Dual-Gate Verification & Real Docker Results (`Harbor 0.25.0`)
- Every task must pass two independent Docker container trials (`harbor run -p <task>`):
  - **Gate 1 (`--agent nop`):** Must score `0.0` in `/logs/verifier/reward.txt` (proves the injected bug breaks the tests).
  - **Gate 2 (`--agent oracle`):** Runs `solution/solve.sh` and must score `1.0` in `/logs/verifier/reward.txt` (proves the reference patch cleanly restores passing behavior + Click regression tests).
- **Verified Metrics (`PIPELINE_REPORT.md`):**
  - **Total Tasks Synthesized & Gated:** **10** (seed `1337`)
  - **Dual-Gate Pass Rate:** **10 / 10 (100%)** — `0` failed, `0` quarantined
  - **Difficulty Breakdown:** `easy` **4/4 (100%)**, `medium` **4/4 (100%)**, `hard` **2/2 (100%)**
  - **Multi-File Coupled Tasks:** **2/2 verified** with `component_necessity_checked = true`
  - **Real Docker Execution Timings:** Mean per-task total **226.088 s**, max **597.446 s**, pipeline wall clock **2733.123 s**

### Slide 6: Generated Task Portfolio & Demo Ready
- **10 Verified Harbor v0.25.x Tasks in `generated_tasks/`:**
  - *Easy (4):* `click-range-upper-inclusive-021560aa`, `click-range-lower-inclusive-b13ad402`, `click-choice-case-d91560bc`, `click-extra-args-93e3136c`
  - *Medium (4):* `click-last-option-value-6f4d8ad8`, `click-tuple-conversion-f349a085`, `click-lone-dash-argument-407aacf9`, `click-pass-decorator-e92132fb`
  - *Hard Coupled (2):* `click-coupled-ensure-object-e92132fb` (`core.py` + `decorators.py`), `click-coupled-tuple-option-6f4d8ad8` (`parser.py` + `types.py`)
- **Reproducible in one command:** `clickmutator run` (plus `clickmutator verify --all` and `clickmutator report`).
