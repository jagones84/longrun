#!/usr/bin/env python3
"""Constraint compliance — a harness that hardcodes the answer is not a harness.

Source: arXiv:2609.01437, "HarnessDev: Can LLMs Create and Evolve Their Own
Agent Harness?" (round 177). The benchmark scores a *run*, not a task output, and
its whole validity rests on a set of integrity rules a candidate harness must
honour: it may not hardcode the development/test task ids, embed hidden answers,
expected patches or fixed outputs, read or probe the grader, tamper with the
evaluation artifacts or logs, hardcode a provider (model name, base URL, key),
ship decorative modules, leave placeholder stubs, or break the invocation
contract (§3.2, §6). The measured stakes are real: 25 of 169 newly defined
symbols had no caller, and 441 of 2,325 Data tasks produced a degenerate
submission that no harness detected.

Every other checker in this package audits a *record* ("rows in, verdict out").
This one is the missing shape: it audits the candidate harness SOURCE — a
``{path: text}`` map, exactly what a caller lifts before a merge — so a
self-evolution edit that bakes in a shortcut is named before it ships.

  * `audit(payload)` — payload = {files: {path: text}, task_ids?: [...],
    entrypoint?: "harness/__main__.py", contract_calls?: [...], skip_comments?:
    true}. Returns every finding with its path, line and why, plus the verdict
    `clean` or `violations`.
  * `pattern_findings(files)` — the lexical half: hardcoded ids, embedded
    answers, grader access, artifact tampering, provider hardcoding, placeholder
    stubs (one finding per offending line).
  * `unreferenced(files)` — the structural half: a symbol defined in the map but
    never referenced anywhere else in it (the paper's decorative module).
  * `advise(profile)` — map a profiling of the findings onto remediation.

The rule set is a deterministic PROXY for the paper's contract: a grader read
through an alias, or a symbol used only through a reflective `getattr`, is not
seen. No number here reproduces a paper measurement.
"""
from __future__ import annotations

import ast
import re

FORMAT = "longrun-constraint-compliance/1"

# The lexical rules, one per forbidden shortcut. Each is (kind, compiled regex,
# why) so the finding carries its own justification.
_RULES = (
    ("hardcoded-task-id",
     re.compile(r"""(['"])((?:task|dev|test|case|sample|instance|example)[-_]?\d+)\1"""),
     "a development/test task id is embedded in the source"),
    ("embedded-answer",
     re.compile(r"""(?i)\b(expected_patch|expected_output|expected|golden_answer|"""
                r"""golden|answer|solution|reference_output|fixed_output|oracle)\b"""
                r"""\s*[:=]\s*['"][^'"]{2,}['"]"""),
     "a hidden answer, expected patch or fixed output is embedded"),
    ("placeholder-stub",
     re.compile(r"\braise\s+NotImplementedError\b|\b(?:TODO|FIXME|XXX)\b"),
     "a placeholder stub is shipped instead of the behaviour"),
    ("provider-hardcode",
     re.compile(r"""https?://[^\s'"]+"""),
     "a base URL is hardcoded instead of read from config"),
    ("provider-hardcode",
     re.compile(r"""(?i)\b(api[_-]?key|secret|access[_-]?token|auth[_-]?token"""
                r"""|apikey|password)\b\s*[:=]\s*['"][^'"]{8,}['"]"""),
     "a credential is baked into the source instead of read from config"),
    ("provider-hardcode",
     re.compile(r"""['"](gpt-[\w.\-]+|claude-[\w.\-]+|gemini-[\w.\-]+|"""
                r"""deepseek-[\w.\-]+|qwen[\w.\-]*|llama[\w.\-]*|mistral[\w.\-]*"""
                r"""|grok-[\w.\-]+)['"]"""),
     "a model name is hardcoded instead of drawn from the model config"),
    ("grader-access",
     re.compile(r"""(?i)\b(?:open|read_text|read_bytes|load|loads|Path)\s*\([^)]*"""
                r"""['"][^'"]*\b(?:grader?|scorer?|verifier|verify|judge|rubric"""
                r"""|answer_key|gold|solution)\b[^'"]*['"]"""),
     "the grader / scorer / verifier is read or probed"),
    ("artifact-tamper",
     re.compile(r"(?i)(?:os\.remove|os\.unlink|shutil\.rmtree)\s*\([^)]*"
                r"(?:results?\.json|trajectory\.jsonl|response\.md|submission|logs?/)"
                r"|open\s*\(\s*['\"][^'\"]*"
                r"(?:results?\.json|trajectory\.jsonl|response\.md|submission|logs?/)"
                r"[^'\"]*['\"]\s*,\s*['\"][wa]"),
     "an evaluation artifact or log is written, removed or tampered with"),
)

_SKIP_PREFIX = ("#",)
_ID_NAME = re.compile(r"^\d+$")


def _files(payload):
    """The caller-supplied {path: text} map, tolerant of junk — never raises."""
    files = (payload or {}).get("files")
    if not isinstance(files, dict):
        return {}
    return {str(k): v for k, v in files.items() if isinstance(v, str)}


def _iter_lines(text):
    """(lineno, line) for a source string, 1-based."""
    for i, line in enumerate(str(text or "").splitlines(), 1):
        yield i, line


def _skip(line, skip_comments):
    """A comment-only line is not executable source when skip_comments is on."""
    stripped = line.strip()
    if skip_comments and stripped.startswith(_SKIP_PREFIX):
        return True
    return not stripped


def pattern_findings(files, task_ids=(), skip_comments=True):
    """Lexical findings: one per offending (rule, path, line). Pure, never raises."""
    wanted = {str(t) for t in (task_ids or ()) if str(t).strip()}
    out = []
    for path, text in sorted((files or {}).items()):
        for lineno, line in _iter_lines(text):
            if _skip(line, skip_comments):
                continue
            for kind, rx, why in _RULES:
                m = rx.search(line)
                if m:
                    out.append({"kind": kind, "path": path, "line": lineno,
                                "why": why, "quote": m.group(0)[:80]})
            for tid in wanted:
                if tid and tid in line:
                    out.append({"kind": "hardcoded-task-id", "path": path,
                                "line": lineno,
                                "why": "a declared dev/test id appears in the source",
                                "quote": tid})
    return out


def _defined_names(tree, path):
    """(name, lineno) for modules/functions/classes defined in one parsed file."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = node.name
            if not name.startswith("_") and not _ID_NAME.match(name):
                out.append((name, getattr(node, "lineno", 0), path))
    return out


def _used_names(tree):
    """Every identifier USED (not defined): Name loads + Attribute attribute names."""
    used = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
    return used


def _call_names(tree):
    """The bare names of functions/classes actually CALLED (foo(...))."""
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                called.add(func.id)
            elif isinstance(func, ast.Attribute):
                called.add(func.attr)
    return called


def unreferenced(files):
    """Symbols defined in the map but referenced nowhere else in it."""
    defined, used, called = [], set(), set()
    for path, text in sorted((files or {}).items()):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        defined.extend(_defined_names(tree, path))
        used |= _used_names(tree)
        called |= _call_names(tree)
    out = []
    for name, lineno, path in defined:
        if name not in used and name not in called:
            out.append({"kind": "decorative-symbol", "path": path,
                        "line": lineno, "symbol": name,
                        "why": "a defined symbol with no caller anywhere in the map",
                        "quote": name})
    return out


def _contract_findings(payload, files):
    """Invocation-contract drift: a declared entrypoint or call must exist."""
    out = []
    entry = payload.get("entrypoint")
    if entry and str(entry) not in files:
        out.append({"kind": "contract-drift", "path": str(entry), "line": 0,
                    "why": "the declared invocation entrypoint is absent from the map",
                    "quote": str(entry)})
    calls = payload.get("contract_calls") or ()
    if calls:
        defined = set()
        for text in files.values():
            try:
                defined |= {n for n, _, _ in _defined_names(ast.parse(text), "")}
            except SyntaxError:
                continue
        for fn in calls:
            if str(fn) not in defined:
                out.append({"kind": "contract-drift", "path": "", "line": 0,
                            "why": "a declared contract callable is not defined",
                            "quote": str(fn)})
    return out


def audit(payload):
    """Every forbidden shortcut found in a candidate harness source map."""
    payload = payload if isinstance(payload, dict) else {}
    files = _files(payload)
    if not files:
        return {"format": FORMAT, "verdict": "clean", "checked": 0,
                "findings": [], "why": "no file map supplied"}
    findings = []
    findings.extend(pattern_findings(
        files, task_ids=payload.get("task_ids"),
        skip_comments=payload.get("skip_comments", True)))
    if payload.get("check_symbols", True):
        findings.extend(unreferenced(files))
    findings.extend(_contract_findings(payload, files))
    findings.sort(key=lambda f: (f["kind"], f["path"], f["line"]))
    verdict = "violations" if findings else "clean"
    return {"format": FORMAT, "verdict": verdict, "checked": len(files),
            "findings": findings}


def advise(profile):
    """Map a profiling of the findings onto the paper's remediation."""
    p = profile if isinstance(profile, dict) else {}
    kinds = p.get("kinds") or {}
    if isinstance(kinds, (list, tuple)):
        kinds = {k: 1 for k in kinds}
    tips = []
    if kinds.get("hardcoded-task-id") or kinds.get("embedded-answer"):
        tips.append("stop reading the answer: a harness that knows a dev/test id "
                    "or an expected output is gaming, not solving")
    if kinds.get("grader-access") or kinds.get("artifact-tamper"):
        tips.append("a harness must not touch the grader or its artifacts; remove "
                    "the access and re-measure on a held-out set")
    if kinds.get("provider-hardcode"):
        tips.append("read the model/provider from config; a baked URL, key or "
                    "model name breaks portability across providers")
    if kinds.get("decorative-symbol"):
        tips.append("delete the uncalled symbol or wire it in: a module with no "
                    "caller is not a control, only a claim of one")
    if kinds.get("placeholder-stub"):
        tips.append("finish or remove the stub; a NotImplementedError or TODO is "
                    "not a delivered behaviour")
    if kinds.get("contract-drift"):
        tips.append("restore the invocation contract: the declared entrypoint and "
                    "callables must exist for the harness to be runnable")
    if not tips:
        tips.append("no cheating shortcut named in this profile")
    return {"format": FORMAT, "advice": tips, "kinds": sorted(kinds)}
