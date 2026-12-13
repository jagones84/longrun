#!/usr/bin/env python3
"""Dreaming / observational memory — background Observer + Reflector. Pure.

Source: Dec-2026 frontier (researched 2026-12-11/13):

- Anthropic Claude Managed Agents "Dreaming" (May 2026 beta, research
  preview): reviews past sessions to find patterns and help agents
  self-improve; memory (per-session capture) + dreaming (between-session
  refinement pulling shared learnings across agents) form one robust memory
  system for self-improving agents
  (claude.com/blog/new-in-claude-managed-agents).
- Mastra Observational Memory (2026): an Observer agent turns older messages
  into short, dated observations in the background; a Reflector condenses the
  log once it passes `reflection.observationTokens` (default 40k) — merging
  related items, condensing older ones more, keeping completion markers and
  dates (mastra.ai/docs/memory/observational-memory).

Longrun gap: `memory/memory.py` persists session memory, `fact_ledger.py`
keeps facts, anchors keep compaction anchors — but no background
observer/reflector pass and no cross-session pattern consolidation. This
module is the deterministic half a harness can run without a model call:

- `extract_observations(transcript, max_items)` — Observer: one short, dated
  observation per message (decisions, facts, state changes, failures,
  preferences). Rule-based so it runs offline; a model summarizer may replace
  the text shaping later without changing the record shape.
- `reflect(observations)` — Reflector: dedupe near-identical items, merge
  related older ones, keep completion markers + dates, cap the log.
- `consolidate(session_logs)` — Dreaming: mine REPEATED failure/fix pairs
  across sessions into shared learnings (the cross-agent pattern transfer).

Pure: dicts/lists in, new dicts/lists out; inputs never mutated. Never raises.
"""
from __future__ import annotations

FORMAT = "longrun-dreaming/1"

COMPLETION_MARKERS = ("done", "complete", "completed", "verified", "shipped",
                      "merged", "result", "blocked")

_KIND_HINTS = (
    (("decided", "decision", "chose", "will do"), "decision"),
    (("failed", "error", "blocked", "broke"), "failure"),
    (("prefer", "always", "never", "rule"), "preference"),
    (("shipped", "merged", "done", "completed", "verified"), "state-change"),
)


def _text(value):
    try:
        return str(value or "").strip()
    except Exception:
        return ""


def _kind_of(text):
    low = text.lower()
    for hints, kind in _KIND_HINTS:
        for hint in hints:
            if hint in low:
                return kind
    return "fact"


def extract_observations(transcript, max_items=50):
    """Observer pass over one session transcript. Pure."""
    try:
        budget = int(max_items)
    except (TypeError, ValueError):
        budget = 50
    if budget <= 0:
        budget = 50
    out = []
    try:
        rows = list(transcript or [])
    except Exception:
        return {"format": FORMAT, "observations": out}
    for msg in rows:
        if len(out) >= budget:
            break
        if not isinstance(msg, dict):
            continue
        body = (_text(msg.get("content")) or _text(msg.get("text"))
                or _text(msg.get("observation")) or _text(msg.get("summary")))
        if not body:
            continue
        role = _text(msg.get("role")) or "unknown"
        ts = msg.get("ts") or msg.get("date") or ""
        short = body if len(body) <= 280 else body[:277] + "..."
        out.append({"date": str(ts), "role": role,
                    "kind": _kind_of(body), "text": short})
    return {"format": FORMAT, "observations": out}


def reflect(observations):
    """Reflector pass: dedupe + merge, keep markers and dates. Pure."""
    try:
        rows = [dict(o) for o in (observations or []) if isinstance(o, dict)]
    except Exception:
        return {"format": FORMAT, "observations": [],
                "merged": 0, "kept": 0}
    seen = set()
    uniq = []
    for obs in rows:
        key = (_text(obs.get("kind")).lower(),
               " ".join(_text(obs.get("text")).lower().split()))
        if key in seen or not key[1]:
            continue
        seen.add(key)
        uniq.append(obs)
    merged = len(rows) - len(uniq)
    # Merge older related items of the same kind, keeping dates + markers.
    by_kind = {}
    for obs in uniq:
        by_kind.setdefault(_text(obs.get("kind")) or "fact", []).append(obs)
    condensed = []
    for kind, items in by_kind.items():
        if len(items) <= 3:
            condensed.extend(items)
            continue
        keep_first, rest = items[0], items[1:]
        dates = sorted({o.get("date", "") for o in items if o.get("date")})
        marker_hit = [o for o in rest
                      if any(m in _text(o.get("text")).lower()
                             for m in COMPLETION_MARKERS)]
        note = " + %d older %s items%s" % (
            len(rest), kind,
            ("; latest marker kept" if marker_hit else ""))
        head = dict(keep_first)
        head["text"] = _text(head.get("text")) + note
        if dates:
            head["date_range"] = "%s..%s" % (dates[0], dates[-1])
        condensed.append(head)
        condensed.extend(marker_hit[:1])
        merged += len(rest) - (1 if marker_hit else 0)
    return {"format": FORMAT, "observations": condensed,
            "merged": merged, "kept": len(condensed)}


def consolidate(session_logs):
    """Cross-session Dreaming: repeated failure texts become shared learnings.

    `session_logs` is a list of {"session": id, "observations": [...]}.
    A failure text seen in >= 2 sessions is a shared learning. Pure.
    """
    try:
        logs = list(session_logs or [])
    except Exception:
        return {"format": FORMAT, "learnings": []}
    counts = {}
    first_seen = {}
    for log in logs:
        if not isinstance(log, dict):
            continue
        sid = _text(log.get("session")) or "unknown"
        seen_here = set()
        for obs in (log.get("observations") or []):
            if not isinstance(obs, dict):
                continue
            if _text(obs.get("kind")) != "failure":
                continue
            norm = " ".join(_text(obs.get("text")).lower().split())
            if not norm or norm in seen_here:
                continue
            seen_here.add(norm)
            counts[norm] = counts.get(norm, 0) + 1
            first_seen.setdefault(norm, sid)
    learnings = [{"pattern": text, "sessions": n,
                  "first_seen": first_seen.get(text, ""),
                  "suggestion": "add a harness guardrail for: %s" % text[:120]}
                 for text, n in counts.items() if n >= 2]
    learnings.sort(key=lambda r: (-r["sessions"], r["pattern"]))
    return {"format": FORMAT, "learnings": learnings}
