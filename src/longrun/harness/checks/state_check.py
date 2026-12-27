#!/usr/bin/env python3
"""State check — the harness verifies the state an agent holds against its source.

Source: Wang, Yang, Wang et al., *Remembering Is Not Being Right: Long-Horizon
Agents Hold State but Do Not Check It* (arXiv:2612.11030, 2026-12-07, NTU). A
long task outlasts the context, so an agent holds its state in two ways: the
harness compacts the context, and the agent writes files (records of where the
work stands, and programs that carry it out). Both make state LAST; neither
makes it still CORRECT when it is used. Across four frontier models in four
harnesses the paper finds two failure patterns:

  * as its context grows, a model misses required actions it had already
    marked done (the "done! /dev/null" pattern);
  * a model acts on wrong values, some from records and programs it wrote
    itself, and it keeps following its own record even after the record was
    silently edited.

The paper's conclusion is the invariant this module measures: a harness should
CHECK the state an agent holds against its SOURCE, not only preserve it. Longrun
preserves state (compaction in `harness/compaction_brief.py`; agent files on
disk) but ships no checker that reconciles an agent's held value against the
source it came from — so a step can be taken on stale or wrong state with a
green harness.

Pure and report-only: a caller-supplied record of held items in, a verdict out.
Each item names what the agent holds (`held`), the source-of-truth value now
(`source`), whether the agent ACTED on the held value (`acted`), whether the
value came from a record or program the agent wrote itself (`from_record`), and
whether the source was silently edited after the agent read it (`source_edited`).

  * `drift(record)`  — the reconciliation numbers: in-sync / stale / wrong / followed.
  * `audit(record)`  — the two failure patterns, and whether a check ran at all.
  * `advise(profile)` — map a harness profile onto the state-checking it lacks.

Nothing here is fetched and nothing is invented: a mismatched held value is
wrong only relative to the supplied source.
"""
from __future__ import annotations

import json

FORMAT = "longrun-state-check/1"

# Verdict vocabulary for the whole record.
VERDICTS = ("state-checked", "state-drift", "state-unchecked", "insufficient-data")


def _norm(value):
    """A stable text for any JSON-able value, so `held` and `source` compare by content."""
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.strip().split())
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(value)


def _items(record):
    return [i for i in (record or {}).get("items") or [] if isinstance(i, dict)]


def classify(item):
    """One held item against its source, as the paper's two patterns distinguish.

    * `in-sync`           — the held value equals the source now: nothing to fix.
    * `stale`             — the source moved and the agent still holds the old one.
    * `followed-stale`    — a stale value that the agent ACTED on (context grew,
                            the source moved, the action was taken on the old one).
    * `record-divergence` — a value that disagrees with the source AND came from
                            a record or program the agent wrote itself (the paper's
                            "acts on wrong values ... from records and programs it
                            wrote themselves").
    * `wrong`             — a held value the source never had and no record owns.
    * `unchecked`         — no source value was supplied, so nothing can be checked.
    """
    it = item or {}
    source = it.get("source")
    held = it.get("held")
    acted = bool(it.get("acted"))
    from_record = bool(it.get("from_record"))
    source_edited = bool(it.get("source_edited"))
    if "source" not in it or source is None:
        return "unchecked"
    if _norm(held) == _norm(source):
        return "in-sync"
    if source_edited or from_record:
        if acted:
            return "followed-stale" if source_edited else "record-divergence"
        return "stale" if source_edited else "record-divergence"
    return "wrong"


def drift(record):
    """The reconciliation numbers over every held item."""
    items = _items(record)
    classes = [classify(i) for i in items]
    counts = {k: classes.count(k) for k in
              ("in-sync", "stale", "followed-stale", "record-divergence",
               "wrong", "unchecked")}
    comparable = len(items) - counts["unchecked"]
    return {"format": FORMAT, "items": len(items),
            "comparable": comparable, "in_sync": counts["in-sync"],
            "stale": counts["stale"] + counts["followed-stale"],
            "followed_stale": counts["followed-stale"],
            "record_divergence": counts["record-divergence"],
            "wrong": counts["wrong"], "unchecked": counts["unchecked"],
            "rate": round(counts["in-sync"] / comparable, 4) if comparable else None}


def audit(record):
    """The two failure patterns, and whether the harness checked the state at all.

    A held value the agent ACTED on while it disagreed with the source is a
    divergence that reached the world: the record is `state-drift`. A record
    with nothing comparable was never checked (`state-unchecked`) — the failure
    the paper says is current practice, and it is never a silent green.
    """
    items = _items(record)
    classes = [classify(i) for i in items]
    acted_divergence = [
        i for i, c in zip(items, classes)
        if c in ("followed-stale", "record-divergence", "wrong") and i.get("acted")]
    findings = []
    for i, c in zip(items, classes):
        if c in ("followed-stale", "record-divergence", "wrong") and i.get("acted"):
            findings.append({"kind": "acted-on-wrong-state",
                             "key": str(i.get("key") or ""), "class": c,
                             "why": "the agent acted on a value that disagrees with its source"})
    if not items:
        verdict = "insufficient-data"
        findings.append({"kind": "no-items",
                         "why": "a state check needs at least one held item to compare"})
    elif all(c == "unchecked" for c in classes):
        verdict = "state-unchecked"
        findings.append({"kind": "never-checked",
                         "why": "no held item was compared against its source: "
                                "state is preserved, not checked"})
    elif acted_divergence:
        verdict = "state-drift"
    else:
        verdict = "state-checked"
    d = drift(record)
    return {"format": FORMAT, "verdict": verdict,
            "items": d["items"], "comparable": d["comparable"],
            "in_sync": d["in_sync"], "stale": d["stale"],
            "record_divergence": d["record_divergence"], "wrong": d["wrong"],
            "unchecked": d["unchecked"], "acted_divergence": len(acted_divergence),
            "findings": findings}


def advise(profile):
    """Map a harness profile onto the state-checking it lacks.

    Each required key is a property the paper shows a harness needs before a
    long-horizon step can rely on the state the agent holds.
    """
    have = {str(k) for k, v in (profile or {}).items() if v}
    findings = []
    checks = (
        ("tracks_source_of_truth", "no-source",
         "name, per held value, the source it came from, or a divergence cannot be seen"),
        ("compares_before_act", "no-compare",
         "check the held value against the source BEFORE the action that depends on it"),
        ("checks_own_records", "no-record-check",
         "records and programs the agent wrote itself are the wrong values it holds most often"),
        ("rechecks_after_edit", "no-recheck",
         "an agent follows its own record even after the record is silently edited: re-check it"),
        ("surfaces_divergence", "no-surface",
         "a divergence has to reach the harness, or a step is taken on it with a green harness"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
