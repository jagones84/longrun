#!/usr/bin/env python3
"""Compaction cache-invalidation + tool-result clearing. Pure.

Source: Dec-2026 context-engineering survey
(docs/RESEARCH-frontier-harnesses-2026-12-11.md §7):

- Zylos Apr 2026: Claude Code v2.1.62 raised KV-cache hits WITHOUT a
  compaction-event invalidation trigger — stale pre-compaction prefixes were
  served into post-compaction turns. The compaction→caching interaction needs
  explicit engineering.
- Anthropic cookbook 2026: server-side compaction + CONTEXT EDITING
  (tool-result clearing) + memory tool are first-party primitives; subagents
  isolate context.
- CompAct-Bench (arXiv:2611.25673): omissions cause rework, distortions cause
  premature termination — so clearing must keep tool identity/status and drop
  only bulky payloads.

This module is the deterministic half a harness can run without a model:

- `invalidation_record(boundary_id, ...)`: the compaction event the KV layer
  must consume — "drop every cached prefix at or before this boundary".
- `clear_tool_results(messages, max_bytes)`: context editing — replace bulky
  tool outputs with a short `[cleared N bytes]` tombstone keeping tool name +
  status, so the continuation keeps attribution without the tokens.

Pure: message dicts in, new lists out; inputs never mutated. Never raises.
"""

from __future__ import annotations

import time

FORMAT = "longrun-compaction-cache/1"


def invalidation_record(boundary_id, run_id=None, reason="compaction"):
    """Build a cache-invalidation event for a compaction boundary.

    Consumers (provider KV cache, local prompt cache) must drop cached
    prefixes with `ts <= ts` of this record for the run. Pure.
    """
    bid = str(boundary_id or "").strip() or "boundary"
    out = {"format": FORMAT, "type": "cache-invalidate",
           "boundary_id": bid, "ts": time.time(), "reason": str(reason or "compaction"),
           "drop_prefixes_through": bid}
    if run_id is not None:
        out["run_id"] = str(run_id)
    return out


def _payload_bytes(text):
    try:
        return len(str(text or "").encode("utf-8"))
    except Exception:
        return 0


def clear_tool_results(messages, max_bytes=2000):
    """Clear bulky tool outputs, keeping identity + status. Pure.

    A message dict with `role == "tool"` (or carrying `tool_name`) whose
    payload exceeds `max_bytes` is replaced by a tombstone:

      [cleared <N> bytes from <tool_name>: <status>]

    Everything else passes through by reference-safe shallow copy. Returns
    {"messages": [...], "cleared": <count>, "saved_bytes": <n>}.
    """
    try:
        budget = int(max_bytes)
    except (TypeError, ValueError):
        budget = 2000
    if budget < 0:
        budget = 0
    out = []
    cleared = 0
    saved = 0
    for msg in messages or []:
        if not isinstance(msg, dict):
            out.append(msg)
            continue
        role = str(msg.get("role") or "")
        tool_name = msg.get("tool_name") or msg.get("name") or ""
        is_tool = role == "tool"
        if not is_tool:
            out.append(dict(msg))
            continue
        payload = msg.get("content") or msg.get("output") or ""
        size = _payload_bytes(payload)
        if size <= budget:
            out.append(dict(msg))
            continue
        status = str(msg.get("status") or "ok")
        name = str(tool_name or "tool")
        tomb = dict(msg)
        tomb["content"] = "[cleared %d bytes from %s: %s]" % (size, name, status)
        tomb.pop("output", None)
        tomb["cleared_bytes"] = size
        out.append(tomb)
        cleared += 1
        saved += max(0, size - len(tomb["content"].encode("utf-8")))
    return {"format": FORMAT, "messages": out, "cleared": cleared,
            "saved_bytes": saved}
