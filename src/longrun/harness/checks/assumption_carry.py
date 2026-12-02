#!/usr/bin/env python3
"""Assumption carry — a persistent session carries an unchecked assumption forward.

Source: arXiv:2611.41417, "No Reset: Evaluating and Training Persistent Agents on
Task Sequences". Deployed agents work "through task after task in persistent sessions
where conversation history, memory, and files carry over". In a sequential run the
agents "reuse scripts and knowledge from earlier tasks, but they also carry unchecked
assumptions into later ones", and "managing accumulated experience is a distinct
capability from solving isolated tasks" — the paper measures DeepSeek v4 Pro losing
5.9 points on average when the evaluation stops resetting between tasks.

Longrun IS a persistent harness (a session keeps history, memory and files), so this
is the deterministic half of that finding:

  * `audit(doc)` — walks a session's task sequence and names every assumption a LATER
    task relied on that was FIRST established in an EARLIER task and never
    re-validated in between: the unchecked carry.
  * `sequence_effect(record)` — measures the paper's drift: each model's per-task
    score IN SEQUENCE against the same task IN ISOLATION.

Pure: a task sequence in, the unchecked carries out. Nothing is fetched or invented.
"""
from __future__ import annotations

import re

FORMAT = "longrun-assumption-carry/1"

_WORD = re.compile(r"[a-z0-9]+")


def _key(text):
    """A stable key for one assumption: its normalized words."""
    return " ".join(_WORD.findall(str(text or "").lower()))


def audit(doc):
    """Which assumptions a later task carried unchecked from an earlier one.

    `doc`: {"tasks": [{"id", "assumptions": [<text>, ...]}, ...],
    "revalidated"?: [{"task", "assumption"}, ...]}. An assumption FIRST seen in task
    i and relied on again in task j>i is a STALE CARRY unless a `revalidated` row
    names that (task, assumption) pair. Returns `{format, verdict, tasks,
    carried:[{assumption, first_seen, relied_at:[...]}]}`; verdict `stale-carry` when
    any assumption moved forward unchecked, else `clean`.
    """
    d = doc if isinstance(doc, dict) else {}
    tasks = [t for t in (d.get("tasks") or []) if isinstance(t, dict)]
    checked = set()
    for row in d.get("revalidated") or []:
        if isinstance(row, dict):
            checked.add((str(row.get("task") or ""), _key(row.get("assumption"))))
    first, relied = {}, {}
    for idx, task in enumerate(tasks):
        tid = str(task.get("id") if task.get("id") is not None else idx)
        for assumption in task.get("assumptions") or []:
            key = _key(assumption)
            if not key:
                continue
            if key not in first:
                first[key] = {"text": str(assumption), "task": tid}
            elif (tid, key) not in checked:
                relied.setdefault(key, []).append(tid)
    carried = [{"assumption": first[k]["text"], "first_seen": first[k]["task"],
                "relied_at": relied[k]} for k in sorted(relied)]
    return {"format": FORMAT,
            "verdict": "stale-carry" if carried else "clean",
            "tasks": len(tasks), "carried": carried}


def sequence_effect(record):
    """The paper's drift: in-sequence versus isolated success, per model.

    `record`: {"models": [{"name", "isolated", "in_sequence"}, ...]}. Returns the
    mean drift and names every model that loses ground when the session stops being
    reset — the "managing accumulated experience" failure the paper measures.
    """
    rows = [m for m in (record or {}).get("models") or [] if isinstance(m, dict)]
    per_model, drifts = [], []
    for model in rows:
        try:
            isolated = float(model.get("isolated"))
            sequential = float(model.get("in_sequence"))
        except (TypeError, ValueError):
            continue
        delta = round(sequential - isolated, 4)
        drifts.append(delta)
        per_model.append({"name": str(model.get("name") or "?"), "delta": delta})
    mean = round(sum(drifts) / len(drifts), 4) if drifts else None
    degrades = [r["name"] for r in per_model if r["delta"] < 0]
    if not per_model:
        verdict = "insufficient-input"
    elif degrades:
        verdict = "degrades"
    else:
        verdict = "holds"
    return {"format": FORMAT, "models": per_model, "mean_delta": mean,
            "degrades": degrades, "verdict": verdict}
