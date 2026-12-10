#!/usr/bin/env python3
"""Harness audit — flag cost-without-gain scaffolding (read-only).

Inspired by Anthropic's "Unhobbling agent harnesses" playbook, 2026-12-08
(UNVERIFIED figures): 9 habits that add cost without improving results.

  audit(texts, cfg) -> the verdict payload (pure, no I/O)
  live_texts()      -> the default texts (prompts.py + tools.yaml, best effort)
  live_audit()      -> audit(live_texts())
  card(payload)     -> a bounded, plain-text audit card

Read-only: stdlib only (re, json, os). No I/O except live_texts(),
no network, no model calls.
"""
from __future__ import annotations

import os
import re

FORMAT = "longrun-harness-audit/1"
MAX_TEXT = 900

PATTERNS = [
    {"id": "HA1",
     "name": "double-check rituals",
     "regex": r"double[-\s]?check (your|the) work",
     "cost": "extra verification pass on every turn with no measured gain",
     "keep_when": "keep only when a pin shows the second pass catches real defects"},
    {"id": "HA2",
     "name": "reviewer-on-every-tool-call",
     "regex": r"(review|verify|approve|inspect).{0,40}every tool call",
     "cost": "a review round-trip per tool call, serialising the loop",
     "keep_when": "keep only for mutating tools, never for read-only calls"},
    {"id": "HA3",
     "name": "forced sub-agent handoffs",
     "regex": r"hand off to a sub-?agent",
     "cost": "handoff overhead (context copy + boot) on work one agent could do",
     "keep_when": "keep only when the subtask needs isolation or a fresh context"},
    {"id": "HA4",
     "name": "IMPORTANT/MUST boosters",
     "regex": r"\b(IMPORTANT|MUST|CRITICAL)\b.{0,40}(verify|check|ensure|never|always)",
     "cost": "shouting that burns attention budget without changing compliance",
     "keep_when": "keep only for safety-critical constraints, one per prompt at most"},
    {"id": "HA5",
     "name": "oversized token budgets",
     "regex": r"(token budget|max_tokens).{0,20}\d{4,}",
     "cost": "a large budget invites long outputs the task never needed",
     "keep_when": "keep only when the task provably needs long outputs"},
    {"id": "HA6",
     "name": "verbose thinking scaffolds",
     "regex": r"(think step by step|chain[-\s]?of[-\s]?thought|show your (work|reasoning|thinking))",
     "cost": "long reasoning traces billed on every turn, even trivial ones",
     "keep_when": "keep only for tasks where the trace is graded or audited"},
    {"id": "HA7",
     "name": "redundant planner+executor confirmations",
     "regex": r"(planner|plan).{0,40}(executor|execute).{0,40}confirm|confirm.{0,40}(plan|execution)",
     "cost": "a confirm round-trip between planner and executor per step",
     "keep_when": "keep only when the plan changes what the executor may touch"},
    {"id": "HA8",
     "name": "always-on reflection loops",
     "regex": r"(reflect|self[-\s]?critique|retrospective).{0,30}(after every|each|always)",
     "cost": "a reflection pass on every step whether or not anything failed",
     "keep_when": "keep only on failure or at checkpoints, never unconditionally"},
    {"id": "HA9",
     "name": "stale role re-declarations",
     "regex": r"(you are (a|an|the)|as an? (ai|assistant|agent)).{0,40}(remember|always|never)",
     "cost": "repeated role restatements that restate what the system prompt sets",
     "keep_when": "keep only when the role actually changes mid-session"},
]

_COMPILED = [(p, re.compile(p["regex"], re.IGNORECASE)) for p in PATTERNS]


def audit(texts, cfg=None):
    """Flag hobbling scaffolding across {name: text}. Pure: no I/O."""
    texts = texts if isinstance(texts, dict) else {}
    findings = []
    for where, text in texts.items():
        body = text if isinstance(text, str) else str(text)
        for pat, rx in _COMPILED:
            if rx.search(body):
                findings.append({"id": pat["id"], "pattern": pat["name"],
                                 "where": where, "cost": pat["cost"],
                                 "keep_when": pat["keep_when"]})
    return {"format": FORMAT,
            "verdict": "warn" if findings else "clean",
            "findings": findings,
            "scanned": len(texts),
            "flagged": len(findings)}


def _repo_root():
    """The repo root: walk up from this file until config/tools.yaml is found."""
    here = os.path.dirname(os.path.abspath(__file__))
    node = here
    while True:
        if os.path.isfile(os.path.join(node, "config", "tools.yaml")):
            return node
        parent = os.path.dirname(node)
        if parent == node:
            return None
        node = parent


def live_texts():
    """The default texts: prompts.py + tools.yaml, best effort, never a crash."""
    try:
        root = _repo_root()
        if not root:
            return {}
        out = {}
        for name, rel in (("prompts.py", os.path.join("src", "longrun", "agent", "prompts.py")),
                          ("tools.yaml", os.path.join("config", "tools.yaml"))):
            try:
                with open(os.path.join(root, rel), "r", encoding="utf-8") as fh:
                    out[name] = fh.read()
            except OSError:
                continue
        return out
    except Exception:  # noqa: BLE001 — the default payload is best effort, not a crash
        return {}


def live_audit():
    """audit(live_texts()) — the default forge payload."""
    return audit(live_texts())


def card(payload):
    """A bounded, plain-text audit card — "" when there is nothing to say."""
    findings = (payload or {}).get("findings") or ()
    lines = ["## Harness audit (cost-without-gain scaffolding)"]
    lines.append("verdict: %s (%d/%d flagged)"
                 % ((payload or {}).get("verdict", "?"),
                    (payload or {}).get("flagged", 0),
                    (payload or {}).get("scanned", 0)))
    for f in findings:
        lines.append("%s %s @%s: %s" % (f.get("id"), f.get("pattern"),
                                        f.get("where"), f.get("cost")))
    return "\n".join(lines)[:MAX_TEXT]
