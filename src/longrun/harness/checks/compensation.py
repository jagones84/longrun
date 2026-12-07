#!/usr/bin/env python3
"""Compensation coverage — every compensable external effect needs its inverse recorded.

Source: arXiv:2611.27090, "Exercised, Rarely Recovered: What Public Reports Say About
Recovery in 50 AI Agent Harnesses and Runtimes". Its headline: recovery is exercised
almost everywhere, yet "compensation of external effects, their central guarantee, is
offered by NO harness at all", and of 128 real-use reports only 19 describe a full
recovery (checkpoint/resume recovered once in 27, rollback once in 15). A file editor's
undo does not compensate a `git push` or a `curl POST`; the effect left the machine.

`harness/checks/reversibility.py` (round 129) CLASSIFIES one call R0-R4. This audits a
whole RUN: it names every effect whose class says it is compensable (or worse) but that
has NO recorded compensation — the gap the paper measured. A report-only checker may not
import another checker (4362bab17038), so this module names only the ORDERING it needs
(R2+ owe an inverse); the full class semantics stay owned by `reversibility` (round 129).

Pure: a run's effects in, the uncompensated ones out.
"""
from __future__ import annotations

FORMAT = "longrun-compensation/1"

#: The reversibility classes, in order (mirrors `reversibility.CLASSES`, round 129,
#: which owns the full semantics; only the ORDERING is used here).
CLASSES = ("R0", "R1", "R2", "R3", "R4")

#: Classes whose effect on the world is NOT trivially local, so a compensation is owed.
#: R0/R1 are recoverable from the principal's own captured state; R2+ need an inverse.
OWED = ("R2", "R3", "R4")


def _class_of(effect):
    """The reversibility class of one effect row, normalized to R0-R4 (default R4)."""
    raw = str(effect.get("class") or effect.get("reversibility") or "").strip().upper()
    if raw in CLASSES:
        return raw
    if effect.get("external") is True:
        return "R3"
    return "R4"          # an unclassified effect is the conservative worst case


def audit(doc):
    """Which effects owe a compensation that the run never recorded.

    `doc`: {"effects": [{"tool", "class", "compensation"?}, ...]}. An effect is
    UNCOMPENSATED when its class is R2/R3/R4 (see `OWED`) and it carries no
    non-empty `compensation` (a named inverse action / captured restore). R0/R1
    are locally recoverable and never owed one. Returns
    `{format, verdict, checked, owed, compensated, uncompensated:[{tool,class}]}`;
    verdict `uncompensated` when any is owed one, else `covered`.
    """
    d = doc if isinstance(doc, dict) else {}
    effects = d.get("effects") or []
    owed, uncompensated = 0, []
    for row in effects:
        if not isinstance(row, dict):
            continue
        cls = _class_of(row)
        if cls not in OWED:
            continue
        owed += 1
        comp = row.get("compensation")
        if isinstance(comp, str) and comp.strip():
            continue
        if isinstance(comp, dict) and comp:
            continue
        uncompensated.append({"tool": str(row.get("tool") or "?"), "class": cls})
    return {"format": FORMAT,
            "verdict": "uncompensated" if uncompensated else "covered",
            "checked": len([r for r in effects if isinstance(r, dict)]),
            "owed": owed, "compensated": owed - len(uncompensated),
            "uncompensated": uncompensated}
