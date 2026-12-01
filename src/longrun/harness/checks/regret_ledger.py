#!/usr/bin/env python3
"""Directional regret — a scalar score cannot tell a NEW regression from an OLD gap.

Source: arXiv:2611.23476, "GUARD: Stabilizing Recursive Self-Improvement with Regret
Guidance". Its core diagnosis: self-editing without external graders "often backfires:
reflection and scalar scores CONFLATE what an edit NEWLY BROKE with what REMAINS
UNSOLVED, causing local regressions, skill forgetting, and memory bloat". The fix
decomposes each task into pre-execution self-checks and ranks the criteria by PAIRED
DIRECTIONAL REGRET — not one number.

This module is that deterministic half: give it a checklist result BEFORE and AFTER a
candidate harness edit (criterion -> pass/fail) and it separates the four cases a
scalar hides: a criterion that PASSED before and FAILS after is a REGRESSION (newly
broken); a criterion that FAILED before and still fails is a GAP (still unsolved); one
that FAILED before and passes now is a FIX; one that passed before and still passes
HELD.

Pure: two checklist snapshots in, the four classes out. Nothing is fetched or invented.
"""
from __future__ import annotations

FORMAT = "longrun-regret-ledger/1"

#: Spellings a caller may use for a criterion's status; normalized to True/False.
_PASS = {"pass", "passed", "ok", "true", "1", "yes", "green", "held"}
_FAIL = {"fail", "failed", "false", "0", "no", "red", "broken"}


def _status(value):
    """Normalize a criterion's status to True (pass) / False (fail), or None (unknown)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    token = str(value if value is not None else "").strip().lower()
    if token in _PASS:
        return True
    if token in _FAIL:
        return False
    return None


def _checklist(doc):
    """A criterion -> True/False map from a dict of criterion -> status."""
    rows = doc if isinstance(doc, dict) else {}
    out = {}
    for key, val in rows.items():
        st = _status(val if not isinstance(val, dict) else val.get("status"))
        if st is not None:
            out[str(key)] = st
    return out


def _from_list(rows):
    """A criterion -> True/False map from a list of {id, status} rows."""
    out = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        st = _status(row.get("status"))
        cid = str(row.get("id") or row.get("criterion") or "").strip()
        if cid and st is not None:
            out[cid] = st
    return out


def audit(doc):
    """Classify each criterion between the BEFORE and AFTER checklists.

    `doc`: {"baseline": {...}|[{id,status}] , "candidate": {...}|[{id,status}]}.
    Returns `{format, verdict, regression:[...], fixed:[...], gap:[...], held,
    verdict_reason}`. `verdict` is `regressed` when ANY criterion newly broke,
    else `improved` when any was fixed, else `stable`. `regression` and `gap` are
    the two lists a scalar score cannot separate.
    """
    d = doc if isinstance(doc, dict) else {}
    base = d.get("baseline")
    cand = d.get("candidate")
    before = _from_list(base) if isinstance(base, list) else _checklist(base)
    after = _from_list(cand) if isinstance(cand, list) else _checklist(cand)

    regression, fixed, gap, held = [], [], [], 0
    for cid in sorted(set(before) | set(after)):
        was = before.get(cid)
        now = after.get(cid)
        if was is True and now is False:
            regression.append(cid)          # newly broken
        elif was is False and now is True:
            fixed.append(cid)               # newly solved
        elif was is False and now is False:
            gap.append(cid)                 # still unsolved (NOT a regression)
        elif was is True and now is True:
            held += 1
    if regression:
        verdict, why = "regressed", ("the edit newly broke %d criterion(a): %s"
                                     % (len(regression), ", ".join(regression[:6])))
    elif fixed:
        verdict, why = "improved", "fixed %d criterion(a), broke none" % len(fixed)
    else:
        verdict, why = "stable", "nothing newly broke and nothing was fixed"
    return {"format": FORMAT, "verdict": verdict, "regression": regression,
            "fixed": fixed, "gap": gap, "held": held, "verdict_reason": why}
