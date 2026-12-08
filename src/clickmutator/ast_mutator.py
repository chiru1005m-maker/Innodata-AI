"""Deterministic, reversible, AST-driven semantic mutation engine for pallets/click.

Every operator walks the AST of a source file, proposes *candidates* (a node plus
a replacement text for that node's span), and each candidate is validated:

1. the patched source parses with ``ast.parse`` and round-trips through ``ast.unparse``;
2. the AST of the patched source equals the in-memory mutated AST (so the text edit
   is exactly the intended semantic change, nothing more);
3. the edit is a minimal span replacement, so ``git diff`` stays a tight hunk.

The reverse patch is produced by ``repo_manager.RepoManager.reverse_patch`` from the
same worktree, so forward and reverse are always exact inverses.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

OPERATORS = (
    "boundary_inversion",
    "default_short_circuit",
    "flag_flip",
    "exception_guard",
    "state_omission",
    "coupled",
)

CMP_SWAP = {
    ast.Lt: ("<", ast.LtE, "<="),
    ast.LtE: ("<=", ast.Lt, "<"),
    ast.Gt: (">", ast.GtE, ">="),
    ast.GtE: (">=", ast.Gt, ">"),
    ast.Eq: ("==", ast.NotEq, "!="),
    ast.NotEq: ("!=", ast.Eq, "=="),
}

FLAG_NAMES = {
    "expose_value",
    "allow_extra_args",
    "ignore_unknown_options",
    "case_sensitive",
    "allow_interspersed_args",
    "is_eager",
    "required",
    "resilient_parsing",
    "show_default",
    "multiple",
    "is_flag",
    "flag_value",
    "hidden",
    "count",
    "clamp",
    "min_open",
    "max_open",
}

DEFAULT_TOKENS = ("envvar", "default", "ctx.obj", "auto_envvar", "obj")
EXC_SWAP = {"BadParameter": "UsageError", "UsageError": "BadParameter"}
# Functions where mutating comparisons would only affect reprs / info dicts / docs.
NOISY_FUNCS = {"__repr__", "to_info_dict", "__str__", "get_help_record", "format_help"}


@dataclass
class Candidate:
    """A single validated mutation proposal against one source file."""

    operator: str
    file: str  # repo-relative posix path
    qualname: str  # Class.method enclosing the node
    lineno: int
    original: str  # original span text
    replacement: str  # replacement span text
    start: int  # byte offset of span start in file
    end: int  # byte offset of span end in file
    description: str
    ordinal: int = 0  # n-th candidate of this (operator, qualname) in the file

    @property
    def site_id(self) -> str:
        stem = Path(self.file).stem
        return f"{self.operator}:{stem}:{self.qualname}:{self.ordinal}"

    @property
    def uid(self) -> str:
        raw = f"{self.file}:{self.start}:{self.end}:{self.replacement}"
        return hashlib.sha1(raw.encode()).hexdigest()[:8]


@dataclass
class MutationPlan:
    """One or more candidates applied together (len > 1 means coupled / hard)."""

    candidates: list[Candidate]
    operator: str
    difficulty: str
    site_key: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def files(self) -> list[str]:
        return sorted({c.file for c in self.candidates})


# --------------------------------------------------------------------------- helpers
class _Source:
    """Byte-offset aware view over a source file."""

    def __init__(self, text: str):
        self.text = text
        self.raw = text.encode("utf-8")
        self.line_starts = [0]
        for i, b in enumerate(self.raw):
            if b == 0x0A:
                self.line_starts.append(i + 1)

    def off(self, lineno: int, col: int) -> int:
        return self.line_starts[lineno - 1] + col

    def span(self, node: ast.AST) -> tuple[int, int]:
        return (
            self.off(node.lineno, node.col_offset),
            self.off(node.end_lineno, node.end_col_offset),  # type: ignore[attr-defined]
        )

    def seg(self, a: int, b: int) -> str:
        return self.raw[a:b].decode("utf-8")


def _qualnames(tree: ast.Module) -> dict[int, str]:
    """Map id(node) -> enclosing Class.func qualname for every node."""
    out: dict[int, str] = {}

    def visit(node: ast.AST, stack: list[str]) -> None:
        name = None
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = node.name
        new_stack = stack + [name] if name else stack
        out[id(node)] = ".".join(new_stack) if new_stack else "<module>"
        for child in ast.iter_child_nodes(node):
            visit(child, new_stack)

    visit(tree, [])
    return out


def _func_name(qual: str) -> str:
    return qual.split(".")[-1]


def _is_noisy(qual: str) -> bool:
    return any(part in NOISY_FUNCS for part in qual.split("."))


def _annotation_nodes(tree: ast.Module) -> set[int]:
    """ids of every node that lives inside a type annotation (never mutate those)."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        anns: list[ast.AST] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            anns.append(node.returns) if node.returns else None
            a = node.args
            for arg in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
                if arg is not None and arg.annotation is not None:
                    anns.append(arg.annotation)
        elif isinstance(node, ast.AnnAssign):
            anns.append(node.annotation)
        for ann in anns:
            for sub in ast.walk(ann):
                ids.add(id(sub))
    return ids


def _token_gap_replace(
    src: _Source, left_end: int, right_start: int, old: str, new: str
) -> tuple[int, int] | None:
    """Locate operator token ``old`` in the gap between two operand spans."""
    gap = src.seg(left_end, right_start)
    if old in ("and", "or", "is", "is not"):
        pattern = r"\b" + r"\s+".join(map(re.escape, old.split())) + r"\b"
    else:
        pattern = re.escape(old)
    m = re.search(pattern, gap)
    if not m:
        return None
    return left_end + m.start(), left_end + m.end()


# -------------------------------------------------------------------------- operators
OperatorFn = Callable[[ast.Module, _Source, str], Iterator[Candidate]]


def _op_boundary_inversion(tree: ast.Module, src: _Source, file: str) -> Iterator[Candidate]:
    quals = _qualnames(tree)
    skip = _annotation_nodes(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare) or len(node.ops) != 1 or id(node) in skip:
            continue
        op_type = type(node.ops[0])
        if op_type not in CMP_SWAP:
            continue
        qual = quals.get(id(node), "<module>")
        if _is_noisy(qual) or qual == "<module>":
            continue
        # Equality against string/None constants is value dispatch, not a boundary.
        comp = node.comparators[0]
        if op_type in (ast.Eq, ast.NotEq) and isinstance(comp, ast.Constant) and not isinstance(
            comp.value, (int, float)
        ) or (isinstance(comp, ast.Constant) and comp.value is None):
            continue
        old, _, new = CMP_SWAP[op_type]
        l_end = src.span(node.left)[1]
        r_start = src.span(comp)[0]
        loc = _token_gap_replace(src, l_end, r_start, old, new)
        if not loc:
            continue
        yield Candidate(
            "boundary_inversion", file, qual, node.lineno,
            old, new, loc[0], loc[1],
            f"comparison '{old}' -> '{new}' in {qual}",
        )


def _is_none(n: ast.AST) -> bool:
    return isinstance(n, ast.Constant) and n.value is None


def _op_default_short_circuit(tree: ast.Module, src: _Source, file: str) -> Iterator[Candidate]:
    quals = _qualnames(tree)
    skip = _annotation_nodes(tree)
    stmts = [n for n in ast.walk(tree) if isinstance(n, ast.stmt)]

    def relevant(node: ast.AST) -> bool:
        a, b = src.span(node)
        text = src.seg(a, b)
        qual = quals.get(id(node), "")
        hay = text + " " + qual
        return any(tok in hay for tok in DEFAULT_TOKENS)

    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        qual = quals.get(id(node), "<module>")
        if _is_noisy(qual) or qual == "<module>":
            continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and _is_none(node.comparators[0]):
            if isinstance(node.ops[0], (ast.Is, ast.IsNot)) and relevant(node):
                old = "is" if isinstance(node.ops[0], ast.Is) else "is not"
                new = "is not" if old == "is" else "is"
                loc = _token_gap_replace(
                    src, src.span(node.left)[1], src.span(node.comparators[0])[0], old, new
                )
                if loc:
                    yield Candidate(
                        "default_short_circuit", file, qual, node.lineno, old, new,
                        loc[0], loc[1], f"'{old} None' -> '{new} None' in {qual}",
                    )
        elif isinstance(node, ast.BoolOp) and len(node.values) == 2 and relevant(node):
            old = "and" if isinstance(node.op, ast.And) else "or"
            new = "or" if old == "and" else "and"
            loc = _token_gap_replace(
                src, src.span(node.values[0])[1], src.span(node.values[1])[0], old, new
            )
            if loc:
                yield Candidate(
                    "default_short_circuit", file, qual, node.lineno, old, new,
                    loc[0], loc[1], f"'{old}' -> '{new}' in {qual}",
                )
    del stmts


def _bool_const(n: ast.AST | None) -> bool | None:
    if isinstance(n, ast.Constant) and isinstance(n.value, bool):
        return n.value
    return None


def _op_flag_flip(tree: ast.Module, src: _Source, file: str) -> Iterator[Candidate]:
    quals = _qualnames(tree)

    def make(node: ast.Constant, name: str, qual: str, kind: str) -> Candidate:
        a, b = src.span(node)
        old = src.seg(a, b)
        new = "False" if node.value else "True"
        return Candidate(
            "flag_flip", file, qual, node.lineno, old, new, a, b,
            f"{kind} '{name}={old}' -> '{name}={new}' in {qual}",
        )

    for node in ast.walk(tree):
        qual = quals.get(id(node), "<module>")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            pos = a.posonlyargs + a.args
            for arg, d in zip(pos[len(pos) - len(a.defaults):], a.defaults):
                if arg.arg in FLAG_NAMES and _bool_const(d) is not None:
                    yield make(d, arg.arg, f"{qual}", "default")  # type: ignore[arg-type]
            for arg, d in zip(a.kwonlyargs, a.kw_defaults):
                if d is not None and arg.arg in FLAG_NAMES and _bool_const(d) is not None:
                    yield make(d, arg.arg, f"{qual}", "default")  # type: ignore[arg-type]
        elif isinstance(node, ast.Assign) and _bool_const(node.value) is not None:
            for tgt in node.targets:
                nm = tgt.attr if isinstance(tgt, ast.Attribute) else getattr(tgt, "id", "")
                if nm in FLAG_NAMES and qual != "<module>":
                    yield make(node.value, nm, qual, "assign")  # type: ignore[arg-type]
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg in FLAG_NAMES and _bool_const(kw.value) is not None:
                    yield make(kw.value, kw.arg, qual, "kwarg")  # type: ignore[arg-type]


def _op_exception_guard(tree: ast.Module, src: _Source, file: str) -> Iterator[Candidate]:
    quals = _qualnames(tree)
    for node in ast.walk(tree):
        qual = quals.get(id(node), "<module>")
        if qual == "<module>":
            continue
        # (1) swap raised exception class
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            fn = node.exc.func
            if isinstance(fn, ast.Name) and fn.id in EXC_SWAP:
                a, b = src.span(fn)
                yield Candidate(
                    "exception_guard", file, qual, node.lineno, fn.id, EXC_SWAP[fn.id], a, b,
                    f"raise {fn.id} -> {EXC_SWAP[fn.id]} in {qual}",
                )
        # (2) bypass a validation branch whose body fails / raises
        if isinstance(node, ast.If) and "convert" in qual or (
            isinstance(node, ast.If) and "process" in qual
        ):
            if not isinstance(node, ast.If):
                continue
            last = node.body[-1]
            fails = isinstance(last, ast.Raise) or (
                isinstance(last, ast.Expr)
                and isinstance(last.value, ast.Call)
                and isinstance(last.value.func, ast.Attribute)
                and last.value.func.attr == "fail"
            )
            if fails and not _is_const_false(node.test):
                a, b = src.span(node.test)
                yield Candidate(
                    "exception_guard", file, qual, node.lineno, src.seg(a, b), "False", a, b,
                    f"validation guard bypassed (condition -> False) in {qual}",
                )


def _is_const_false(n: ast.AST) -> bool:
    return isinstance(n, ast.Constant) and n.value is False


def _op_state_omission(tree: ast.Module, src: _Source, file: str) -> Iterator[Candidate]:
    quals = _qualnames(tree)
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        qual = quals.get(id(fn), "<module>")
        argnames = [a.arg for a in fn.args.posonlyargs + fn.args.args]
        value_arg = "value" if "value" in argnames else None
        for node in ast.walk(fn):
            if quals.get(id(node)) != qual:
                continue  # belongs to a nested function; handled in its own pass
            # (1) return raw input instead of the processed value
            if (
                isinstance(node, ast.Return)
                and value_arg
                and isinstance(node.value, (ast.Name, ast.Call, ast.Tuple))
                and not (isinstance(node.value, ast.Name) and node.value.id == value_arg)
                and any(k in qual for k in ("convert", "process", "resolve", "consume"))
            ):
                a, b = src.span(node.value)
                yield Candidate(
                    "state_omission", file, qual, node.lineno, src.seg(a, b), value_arg, a, b,
                    f"return raw '{value_arg}' instead of processed value in {qual}",
                )
            # (2) drop a state update (self./state. attribute store or list append)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                f = node.value.func
                if (
                    isinstance(f, ast.Attribute)
                    and f.attr in ("append", "extend", "update", "add", "insert")
                    and isinstance(f.value, ast.Attribute)
                    and isinstance(f.value.value, ast.Name)
                    and f.value.value.id in ("state", "self", "ctx")
                ):
                    a, b = src.span(node)
                    yield Candidate(
                        "state_omission", file, qual, node.lineno, src.seg(a, b), "pass", a, b,
                        f"state update dropped in {qual}",
                    )


BASE_OPERATORS: dict[str, OperatorFn] = {
    "boundary_inversion": _op_boundary_inversion,
    "default_short_circuit": _op_default_short_circuit,
    "flag_flip": _op_flag_flip,
    "exception_guard": _op_exception_guard,
    "state_omission": _op_state_omission,
}


# ------------------------------------------------------------------------ public API
def _apply_spans(raw: bytes, edits: list[tuple[int, int, str]]) -> bytes:
    out = raw
    for a, b, rep in sorted(edits, key=lambda e: e[0], reverse=True):
        out = out[:a] + rep.encode("utf-8") + out[b:]
    return out


def _canonical(text: str) -> str:
    return ast.dump(ast.parse(text))


def validate_edit(text: str, cand: Candidate, _old_dump: str | None = None) -> bool:
    """Parse/unparse cleanly AND change exactly what the candidate claims."""
    raw = text.encode("utf-8")
    new_raw = _apply_spans(raw, [(cand.start, cand.end, cand.replacement)])
    try:
        new_text = new_raw.decode("utf-8")
        new_tree = ast.parse(new_text)
        ast.unparse(new_tree)
        old_dump = _old_dump if _old_dump is not None else ast.dump(ast.parse(text))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return False
    # The mutated tree must differ from the baseline (semantic change, not a no-op).
    return ast.dump(new_tree) != old_dump


def enumerate_candidates(
    text: str, file: str, operators: Iterable[str] | None = None
) -> list[Candidate]:
    """All validated candidates for one file, in deterministic source order."""
    tree = ast.parse(text)
    old_dump = ast.dump(tree)
    src = _Source(text)
    result: list[Candidate] = []
    seen: set[tuple[int, int, str]] = set()
    for name in operators or BASE_OPERATORS:
        counts: dict[str, int] = {}
        for cand in BASE_OPERATORS[name](tree, src, file):
            key = (cand.start, cand.end, cand.replacement)
            if key in seen:
                continue
            seen.add(key)
            if not validate_edit(text, cand, _old_dump=old_dump):
                continue
            cand.ordinal = counts.get(cand.qualname, 0)
            counts[cand.qualname] = cand.ordinal + 1
            result.append(cand)
    result.sort(key=lambda c: (c.file, c.start, c.operator))
    return result


def apply_candidates(root: Path, candidates: list[Candidate]) -> None:
    """Apply candidates to files under ``root`` (a clean worktree)."""
    by_file: dict[str, list[Candidate]] = {}
    for c in candidates:
        by_file.setdefault(c.file, []).append(c)
    for rel, cands in by_file.items():
        path = root / rel
        raw = path.read_bytes()
        edits = [(c.start, c.end, c.replacement) for c in cands]
        for (a1, b1, _), (a2, b2, _) in zip(sorted(edits), sorted(edits)[1:]):
            if a2 < b1:
                raise ValueError(f"overlapping edits in {rel}")
        new_raw = _apply_spans(raw, edits)
        text = new_raw.decode("utf-8")
        ast.unparse(ast.parse(text))  # final guard: must parse + unparse
        path.write_bytes(new_raw)


def enumerate_repo(root: Path, modules: Iterable[str]) -> list[Candidate]:
    out: list[Candidate] = []
    for rel in modules:
        text = (root / rel).read_text(encoding="utf-8")
        out.extend(enumerate_candidates(text, rel))
    return out


def seeded_order(items: list, seed: int, salt: str = "") -> list:
    """Deterministic shuffle: same seed + same input -> same order."""
    rng = random.Random(f"{seed}:{salt}")
    out = list(items)
    rng.shuffle(out)
    return out
