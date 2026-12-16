#!/usr/bin/env python3
"""Surgical tool-output clearing (sub-transcript drop). Pure.

Source: Dec-2026 context-engineering surveys (2026-12-16 round, Claude
Cookbook current):
- Trichotomy: Compaction `compact_20260112` (whole-transcript summary) vs
  Clearing `clear_tool_uses_20250919` (sub-transcript SURGICAL drop: keep the
  `tool_use` record, drop outputs/inputs/thinking) vs Memory `memory_20250818`.
  Clearing trigger default 100K, `keep` default 3, `clear_at_least`,
  `exclude_tools`, `clear_tool_inputs` + `clear_thinking_20251015`.
- Anthropic Dec 2026: Programmatic Tool Calling (large results never enter
  context) + Tool Search for many-tool bloat; Gemini: Remote MCP
  `defer_loading` on-demand tool retrieval.
- Counter-trend ("Bitter Lesson"): favor durable files + strong search +
  compaction + evals over brittle hand-built graphs.

Longrun mapping: `model/context_engine.py` compacts whole transcripts
(extractive merge + anchors + manifest) but has NO surgical clearing pass:
a tool that dumps 200KB keeps all of it until the next full compaction.
This module is the pure clearing half: given tool cards, decide which outputs
to drop while keeping the auditable `tool_use` record. The compactor owns
persistence; this module owns the decision. Pure: lists/dicts in, verdicts
out; never raises.

Status (2026-12-16): pending-integration — no live caller yet; model/context_engine.py (the compactor)
owns the live path. Wiring is a separate evolve; this module is the
tested pure half, landed deliberately ahead of it.
"""

from __future__ import annotations

FORMAT = "longrun-tool-clearing/1"


def _tokens(text):
    try:
        return max(1, len(str(text or "")) // 4) if text else 0
    except Exception:
        return 0


def plan_clear(cards=None, trigger_tokens=100000, keep=3, clear_at_least=0,
               exclude_tools=None, clear_inputs=True, clear_thinking=True):
    """Decide which tool cards get their outputs cleared. Pure.

    `cards`: [{id, tool, output, input, thinking, ts}...] oldest first.
    Keeps the newest `keep` cards verbatim; older non-excluded cards are
    clearing candidates when total output tokens >= trigger OR
    `clear_at_least` forces a minimum. Returns {"clear": [ids],
    "kept": [ids], "saved_tokens": n, "triggered": bool}.
    """
    try:
        items = list(cards or [])
    except Exception:
        items = []
    try:
        keep_n = max(0, int(keep))
    except Exception:
        keep_n = 3
    try:
        excluded = {str(t).strip().lower() for t in (exclude_tools or []) if str(t).strip()}
    except Exception:
        excluded = set()
    total = sum(_tokens((c or {}).get("output")) for c in items if isinstance(c, dict))
    try:
        trig = int(trigger_tokens)
    except Exception:
        trig = 100000
    try:
        minimum = max(0, int(clear_at_least or 0))
    except Exception:
        minimum = 0
    triggered = total >= trig or (minimum > 0 and len(items) > keep_n + minimum)
    if not triggered or not items:
        ids = [str(c.get("id") or "card-%d" % i)
               for i, c in enumerate(items) if isinstance(c, dict)]
        return {"format": FORMAT, "clear": [], "kept": ids,
                "saved_tokens": 0, "triggered": False, "total_tokens": total}
    # Newest `keep_n` are never cleared; excluded tools never cleared.
    boundary = max(0, len(items) - keep_n)

    def _card_tokens(c):
        n = _tokens(c.get("output"))
        if clear_inputs:
            n += _tokens(c.get("input"))
        if clear_thinking:
            n += _tokens(c.get("thinking"))
        return n

    clear, kept, saved = [], [], 0
    kept_meta = []  # (cid, index, tool, tokens) parallel to `kept`
    for i, c in enumerate(items):
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or "card-%d" % i)
        tool = str(c.get("tool") or "").strip().lower()
        if i >= boundary or tool in excluded:
            kept.append(cid)
            kept_meta.append((cid, i, tool, _card_tokens(c)))
            continue
        clear.append(cid)
        saved += _card_tokens(c)
    # `clear_at_least`: if fewer than minimum clearable, extend into kept
    # (oldest kept first) — but protections are absolute: a kept card may
    # move only if it is neither an excluded tool nor inside the newest
    # `keep_n` boundary. If nothing is eligible the minimum yields; the
    # plan reports fewer clears instead of destroying protected outputs.
    if minimum > 0 and len(clear) < minimum:
        for cid, i, tool, n in list(kept_meta):
            if len(clear) >= minimum:
                break
            if i >= boundary or tool in excluded:
                continue
            kept.remove(cid)
            kept_meta.remove((cid, i, tool, n))
            clear.append(cid)
            saved += n
    return {"format": FORMAT, "clear": clear, "kept": kept,
            "saved_tokens": saved, "triggered": True, "total_tokens": total}


def apply_clear(cards=None, clear_ids=None, marker="[cleared: output dropped to save context]"):
    """Return cards with cleared outputs replaced by `marker`. Keeps id/tool/ts
    (the auditable `tool_use` record); drops output/input/thinking. Pure."""
    try:
        ids = {str(x) for x in (clear_ids or [])}
    except Exception:
        ids = set()
    out = []
    cleared = 0
    for i, c in enumerate(cards or []):
        if not isinstance(c, dict):
            continue
        # Same id fallback as plan_clear, or id-less cards never match.
        cid = str(c.get("id") or "card-%d" % i)
        if cid in ids:
            row = dict(c)
            row["output"] = marker
            row.pop("input", None)
            row.pop("thinking", None)
            row["cleared"] = True
            cleared += 1
            out.append(row)
        else:
            out.append(dict(c))
    # `cleared` counts rows actually marked, not ids requested.
    return {"format": FORMAT, "cards": out, "cleared": cleared}
