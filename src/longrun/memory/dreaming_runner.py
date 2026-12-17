"""Dreaming runner — the LIVE pass over real session transcripts.

`harness/checks/dreaming.py` is the pure Observer/Reflector/consolidator
(Dec-2026 frontier: Anthropic Dreaming, Mastra Observational Memory). Until
2026-12-17 nothing ever ran it on real data: its only caller was its own
acceptance pin, so a wrong or duplicated operator memory stayed wrong
forever and cross-session failure patterns were never surfaced.

This runner is the deterministic half of the live wiring:

- `collect_session_logs(data_dir)` reads the session transcripts stored
  under `<data>/sessions/*.json` and runs the Observer over each one.
- `run_pass(...)` Reflects the pooled observations, Consolidates repeated
  failures into shared learnings, and derives PROPOSED operator-memory
  corrections (exact-duplicate active facts). It writes ONE report JSON
  under `<data>/dreaming/` and returns it.

PROPOSAL-ONLY, by design: `memory/operator_memory.py` carries a deliberate
anti-injection guard — no automatic write path into the operator store,
and a supersede cannot be undone (there is no un-supersede). So this
runner NEVER calls add_fact/correct: corrections are proposals in the
report, and applying one needs the operator's explicit go-ahead for that
round (the same contract the skill-value review carries). Never raises:
a corrupt session file is skipped, never fatal.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from longrun.harness.checks import dreaming
from longrun.util import paths

FORMAT = "longrun-dreaming-run/1"

# Session-store files that are NOT transcripts (heads, compactions, reports).
_SKIP_SUFFIXES = (".head.json", ".compactions.jsonl.head.json",
                  ".reports.jsonl.head.json")


def _norm(text):
    return " ".join(str(text or "").lower().split())


def collect_session_logs(data_dir=None, max_sessions=200):
    """Observer over every stored session transcript. [{session, observations}]."""
    base = data_dir or paths.DATA_DIR
    sdir = os.path.join(base, "sessions")
    try:
        names = sorted(os.listdir(sdir))
    except OSError:
        return []
    logs = []
    for name in names:
        if len(logs) >= max_sessions:
            break
        if not name.endswith(".json") or name.endswith(_SKIP_SUFFIXES):
            continue
        try:
            with open(os.path.join(sdir, name), encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        messages = doc.get("messages")
        if not isinstance(messages, list) or not messages:
            continue
        sid = str(doc.get("id") or name[:-5])
        obs = dreaming.extract_observations(messages).get("observations") or []
        if obs:
            logs.append({"session": sid, "observations": obs})
    return logs


def propose_memory_corrections(facts):
    """Proposed corrections for ACTIVE operator facts. Proposals only.

    One deterministic case today: the same fact text stored active more
    than once (the store is append-only, so a re-told fact accumulates).
    The proposal keeps the NEWEST record and names the older duplicates
    as supersede candidates — applying it is the operator's call, via
    `operator_memory.correct(..., source=...)`, never this runner's.
    """
    by_text = {}
    for rec in facts or []:
        if not isinstance(rec, dict) or not rec.get("active", True):
            continue
        key = _norm(rec.get("fact"))
        if key:
            by_text.setdefault(key, []).append(rec)
    proposals = []
    for key, recs in by_text.items():
        if len(recs) < 2:
            continue
        keep = recs[-1]
        proposals.append({
            "kind": "duplicate-active-fact",
            "fact": keep.get("fact"),
            "keep": keep.get("id"),
            "supersede_candidates": [r.get("id") for r in recs[:-1]],
            "action": "operator-only: operator_memory.correct(keep_id, "
                      "fact, source='dreaming <date>') or leave as is",
        })
    proposals.sort(key=lambda p: str(p.get("fact") or ""))
    return proposals


def run_pass(data_dir=None, out_dir=None, facts=None, now=None):
    """One full dreaming pass. Writes the report, returns it. Never raises."""
    base = data_dir or paths.DATA_DIR
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    try:
        logs = collect_session_logs(base)
    except Exception:  # noqa: BLE001 — a pass must never take the caller down
        logs = []
    pooled = [o for log in logs for o in log.get("observations") or []]
    reflected = dreaming.reflect(pooled)
    learnings = (dreaming.consolidate(logs) or {}).get("learnings") or []
    if facts is None:
        try:
            from longrun.memory import operator_memory
            facts = operator_memory.list_facts(active_only=True)
        except Exception:  # noqa: BLE001 — memory unreadable = no proposals
            facts = []
    report = {
        "format": FORMAT,
        "generated_at": stamp,
        "sessions": len(logs),
        "observations": len(pooled),
        "reflected": {"kept": reflected.get("kept"),
                      "merged": reflected.get("merged")},
        "learnings": learnings,
        "proposals": propose_memory_corrections(facts),
        "applied": [],
        "note": "proposal-only: no operator-memory record was written; "
                "applying a proposal needs the operator's go-ahead",
    }
    target_dir = out_dir or os.path.join(base, "dreaming")
    try:
        os.makedirs(target_dir, exist_ok=True)
        path = os.path.join(target_dir, "report-%s.json" % stamp)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        report["report_path"] = path
    except OSError:
        report["report_path"] = None
    return report
