"""Anti-leakage instruction + test synthesis.

Backends, selected by ``llm.provider``:

* ``gemini``    - Google Generative Language REST API   (``GEMINI_API_KEY``)
* ``anthropic`` - Anthropic Messages API                (``ANTHROPIC_API_KEY``)
* ``ollama``    - local Ollama server (``qwen2.5-coder`` / ``qwen3:8b`` ...)
* ``rule``      - deterministic catalog in :mod:`clickmutator.rule_templates` (offline)
* ``auto``      - first available of gemini -> anthropic -> ollama -> rule

All LLM output is treated as untrusted: it must be valid JSON, the test module must
compile and import only allowed modules, and the instruction must pass a leakage scan
(no file paths, line numbers, diff syntax or internal symbol names).  Anything that fails
falls back to the rule-based text when the site has a catalog entry.
"""

from __future__ import annotations

import ast
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .ast_mutator import MutationPlan
from .rule_templates import RULES_BY_KEY, SiteRule

SYSTEM_PROMPT = """You write benchmark tasks for coding agents. You are given a unified diff that \
INJECTS a bug into the pallets/click library, plus excerpts of the existing pytest suite for style. \
Return ONLY a JSON object with keys:
  "title": short symptom-style title,
  "instruction": markdown bug report for the agent,
  "test_outputs": a complete pytest module.
Rules for "instruction": describe the OBSERVABLE SYMPTOM, the EXPECTED CLI behaviour and a short \
reproduction using only the public click API. NEVER mention file paths, line numbers, function or \
class names from the diff, patch syntax, or the fix itself.
Rules for "test_outputs": use pytest and click.testing.CliRunner only; test the exact broken behaviour \
AND neighbouring edge cases that must keep working; it must FAIL on the buggy code and PASS on the \
original code; no network, no filesystem writes outside tmp_path; no imports beyond click, pytest, \
os, sys, re, json, pathlib, typing, collections, itertools, functools, io, textwrap."""

ALLOWED_IMPORTS = {
    "click", "pytest", "os", "sys", "re", "json", "pathlib", "typing", "collections",
    "itertools", "functools", "io", "textwrap", "enum", "dataclasses",
}


@dataclass
class TaskSpec:
    title: str
    instruction: str
    test_code: str
    tags: list[str] = field(default_factory=list)
    regression: list[str] = field(default_factory=list)
    source: str = "rule"  # rule | gemini | anthropic | ollama
    notes: list[str] = field(default_factory=list)


class LeakageError(ValueError):
    pass


# ------------------------------------------------------------------------ LLM client
class LLMClient:
    """Tiny provider-agnostic client built on urllib (no SDK dependencies)."""

    def __init__(self, provider: str, cfg: dict):
        self.cfg = cfg
        self.provider = self._resolve(provider)
        self.timeout = float(cfg.get("timeout_sec", 120))

    def _resolve(self, provider: str) -> str:
        provider = (provider or "auto").lower()
        if provider != "auto":
            return provider
        if os.environ.get("GEMINI_API_KEY"):
            return "gemini"
        if os.environ.get("ANTHROPIC_API_KEY"):
            return "anthropic"
        if self._ollama_alive():
            return "ollama"
        return "rule"

    def _ollama_alive(self) -> bool:
        url = self.cfg.get("ollama_url", "http://localhost:11434") + "/api/tags"
        try:
            with urllib.request.urlopen(url, timeout=1.5) as r:  # noqa: S310
                return r.status == 200
        except Exception:
            return False

    @property
    def enabled(self) -> bool:
        return self.provider != "rule"

    @property
    def model(self) -> str:
        return self.cfg.get(f"{self.provider}_model", "")

    def _post(self, url: str, payload: dict, headers: dict) -> dict:
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", **headers}
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as r:  # noqa: S310
            return json.loads(r.read().decode())

    def complete(self, system: str, user: str) -> str:
        if self.provider == "gemini":
            key = os.environ["GEMINI_API_KEY"]
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{self.model}:generateContent?key={key}"
            )
            data = self._post(
                url,
                {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
                },
                {},
            )
            return data["candidates"][0]["content"]["parts"][0]["text"]
        if self.provider == "anthropic":
            data = self._post(
                "https://api.anthropic.com/v1/messages",
                {
                    "model": self.model, "max_tokens": 4096, "temperature": 0.2,
                    "system": system, "messages": [{"role": "user", "content": user}],
                },
                {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
            )
            return "".join(b.get("text", "") for b in data["content"])
        if self.provider == "ollama":
            data = self._post(
                self.cfg.get("ollama_url", "http://localhost:11434") + "/api/chat",
                {
                    "model": self.model, "stream": False, "format": "json",
                    "options": {"temperature": 0.2},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                },
                {},
            )
            return data["message"]["content"]
        raise RuntimeError(f"provider {self.provider!r} cannot complete")


# ----------------------------------------------------------------------- validation
def _banned_patterns(plan: MutationPlan) -> list[re.Pattern]:
    pats = [
        r"src/click", r"\bclick/[a-z_]+\.py", r"\b(core|types|parser|decorators)\.py\b",
        r"\bline\s*\d+\b", r"\blines?\s+\d+\s*[-–]\s*\d+", r"\.py:\d+", r"^@@", r"^diff --git",
        r"^\s*[+-]{3}\s", r"\bgit apply\b", r"\breverse patch\b", r"solve\.sh",
    ]
    out = [re.compile(p, re.M | re.I) for p in pats]
    for c in plan.candidates:
        for part in c.qualname.split("."):
            if part.startswith("_") or "_" in part or part[:1].isupper():
                out.append(re.compile(rf"\b{re.escape(part)}\b"))
    return out


def check_instruction(text: str, plan: MutationPlan) -> None:
    """Raise LeakageError if the instruction reveals where/what the fix is."""
    # Identifiers legitimately part of click's public API are allowed in prose.
    public_ok = {
        "IntRange", "FloatRange", "Choice", "Tuple", "Path", "File", "BOOL", "CliRunner",
        "Context", "Command", "Group", "Option", "Argument", "ParamType", "UsageError", "BadParameter",
        "MissingParameter", "make_pass_decorator", "pass_context", "pass_obj", "Parameter",
    }
    for pat in _banned_patterns(plan):
        m = pat.search(text)
        if m and m.group(0) not in public_ok:
            raise LeakageError(f"instruction leaks {m.group(0)!r}")
    for c in plan.candidates:
        # the literal mutated token pair must not be spelled out as a fix hint
        if c.replacement in ("pass", "False") and re.search(r"\breplace\b.*\bwith\b", text, re.I):
            raise LeakageError("instruction hints at a replacement")


def check_test_code(code: str) -> None:
    tree = ast.parse(code)  # SyntaxError propagates
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module.split(".")[0]]
        for n in names:
            if n not in ALLOWED_IMPORTS:
                raise ValueError(f"test imports disallowed module {n!r}")
    if not any(isinstance(n, ast.FunctionDef) and n.name.startswith("test_") for n in ast.walk(tree)):
        raise ValueError("no test_ functions")


# ---------------------------------------------------------------------- synthesizer
class TaskSynthesizer:
    def __init__(self, llm_cfg: dict, repo_root: Path):
        self.llm = LLMClient(llm_cfg.get("provider", "auto"), llm_cfg)
        self.repo_root = repo_root
        self.llm_extra_sites = bool(llm_cfg.get("llm_extra_sites", False))

    @property
    def provider(self) -> str:
        return self.llm.provider

    # --------------------------------------------------------------- rule path
    def from_rule(self, rule: SiteRule, plan: MutationPlan) -> TaskSpec:
        instruction = render_instruction(rule.title, rule.symptom, rule.expected, rule.repro)
        check_instruction(instruction, plan)
        check_test_code(rule.tests)
        return TaskSpec(
            title=rule.title, instruction=instruction, test_code=rule.tests,
            tags=list(rule.tags), regression=list(rule.regression), source="rule",
        )

    # ---------------------------------------------------------------- LLM path
    def _context_tests(self, plan: MutationPlan, limit: int = 2500) -> str:
        chunks = []
        for f in plan.files:
            stem = Path(f).stem
            cand = self.repo_root / "tests" / f"test_{stem}.py"
            if cand.exists():
                chunks.append(f"# --- tests/{cand.name} (excerpt)\n" + cand.read_text()[:limit])
        return "\n\n".join(chunks) or "(no matching upstream test file)"

    def from_llm(self, plan: MutationPlan, diff: str) -> TaskSpec:
        user = (
            "Bug-injecting unified diff (DO NOT reveal it):\n```diff\n" + diff + "\n```\n\n"
            "Mutation kind(s): " + ", ".join(sorted({c.operator for c in plan.candidates})) + "\n"
            "Difficulty: " + plan.difficulty + "\n\n"
            "Existing upstream tests for style:\n" + self._context_tests(plan)
        )
        raw = self.llm.complete(SYSTEM_PROMPT, user)
        raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
        data = json.loads(raw)
        instruction = str(data["instruction"]).strip()
        tests = str(data["test_outputs"])
        if not tests.lstrip().startswith(("import", "from", '"""', "#")):
            raise ValueError("unexpected test module shape")
        check_instruction(instruction, plan)
        check_test_code(tests)
        full = render_instruction(
            str(data.get("title", "Behaviour regression in click")), instruction, "", "", llm=True
        )
        check_instruction(full, plan)
        return TaskSpec(
            title=str(data.get("title", "Behaviour regression")), instruction=full, test_code=tests,
            tags=["llm-authored"], source=self.llm.provider,
        )

    # --------------------------------------------------------------- front door
    def synthesize(self, plan: MutationPlan, diff: str) -> TaskSpec:
        rule = RULES_BY_KEY.get(plan.site_key)
        notes: list[str] = []
        if self.llm.enabled and (rule is None or plan.extra.get("prefer_llm")):
            try:
                spec = self.from_llm(plan, diff)
                spec.notes = notes
                return spec
            except Exception as exc:  # noqa: BLE001 - untrusted model output / network
                notes.append(f"llm synthesis failed ({type(exc).__name__}: {exc}); falling back to rule")
        if rule is None:
            raise LookupError(f"no rule template for {plan.site_key} and no usable LLM")
        spec = self.from_rule(rule, plan)
        if self.llm.enabled and rule is not None and not plan.extra.get("prefer_llm"):
            # Cloud/local model polishes the *prose only*; the vetted tests stay deterministic.
            try:
                spec.instruction = self._polish(spec, plan)
                spec.source = f"rule+{self.llm.provider}"
            except Exception as exc:  # noqa: BLE001
                notes.append(f"instruction polish skipped ({type(exc).__name__}: {exc})")
        spec.notes = notes
        return spec

    def _polish(self, spec: TaskSpec, plan: MutationPlan) -> str:
        sys_p = (
            "Rewrite this bug report for a coding agent in clear, natural prose. Keep every behavioural "
            "requirement and the reproduction code. Never mention file paths, line numbers, internal "
            "function names or how to fix it. Return only the markdown."
        )
        out = self.llm.complete(sys_p, spec.instruction).strip()
        out = re.sub(r"^```(?:markdown)?|```$", "", out, flags=re.M).strip()
        check_instruction(out, plan)
        if "```" not in out:
            raise ValueError("polish dropped the reproduction")
        return out + "\n"


def render_instruction(title: str, symptom: str, expected: str, repro: str, llm: bool = False) -> str:
    parts = [f"# {title}", ""]
    parts += ["## Problem", "", symptom.strip(), ""]
    if repro:
        parts += ["## Reproduction", "", "```python", repro.rstrip(), "```", ""]
    if expected:
        parts += ["## Expected behaviour", "", expected.strip(), ""]
    parts += [
        "## Task",
        "",
        "The `click` library is checked out at `/app` and installed in editable mode. "
        "Find and fix the underlying defect in the library source so the behaviour above is restored "
        "without breaking any other click functionality. Do not modify existing tests. "
        "Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.",
        "",
    ]
    return "\n".join(parts)
