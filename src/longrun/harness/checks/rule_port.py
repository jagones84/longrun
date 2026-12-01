#!/usr/bin/env python3
"""Rule port — rules that should carry from one project's ruleset to another's.

Source: arXiv:2611.38501, "From Software Factory to Solution Factory: Bounded,
Human-Gated Recursive Self-Improvement of an LLM Agent Pipeline Across Projects". Its
structural result: self-improvement that lasts is carried ACROSS projects — rules that
govern the factory rather than one agent's habits (104 rules accumulated, 123 copies
ported between repositories). This is the deterministic half: given two rulesets, name
the SOURCE rules whose normalized text is absent from the TARGET — the port candidates.
It is report-only; rule scope stays a human decision (Longrun's rules are local by
contract, and a global save is the operator's act).

Pure: two rulesets in, the un-ported rules out.
"""
from __future__ import annotations

import re

FORMAT = "longrun-rule-port/1"
_WS = re.compile(r"\s+")


def _norm(rule):
    """One rule's comparable form: whitespace collapsed, case folded."""
    return _WS.sub(" ", str(rule or "").strip().lower())


def _rules(rows):
    out = []
    for row in rows or []:
        text = row.get("text") if isinstance(row, dict) else row
        normed = _norm(text)
        if normed:
            out.append(normed)
    return out


def audit(doc):
    """Which `source` rules have no equal (normalized) counterpart in `target`.

    `doc`: {"source": [rule,...], "target": [rule,...]}. Each entry is a rule's TEXT
    (or {"text": ...}). Returns `{format, verdict, source, target, port:[...]}`;
    verdict is `in-sync` when nothing needs porting, else `to-port`.
    """
    d = doc if isinstance(doc, dict) else {}
    src = _rules(d.get("source"))
    tgt = set(_rules(d.get("target")))
    port = sorted({r for r in src if r not in tgt})
    return {"format": FORMAT, "verdict": "in-sync" if not port else "to-port",
            "source": len(src), "target": len(tgt), "port": port}
