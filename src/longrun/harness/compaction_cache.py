#!/usr/bin/env python3
"""Compaction cache-invalidation + tool-result clearing. Pure.

Source: Dec-2026 context-engineering survey
(docs/RESEARCH-frontier-harnesses-2026-12-11.md §7), extended 2026-12-15
(docs/RESEARCH-frontier-harnesses-2026-12-15.md §6):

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
- CompactionBench (Microsoft Research, Nov 2026, 13.5M sessions): only 7.8%
  of coding sessions trigger compaction yet they burn 44.2% of tokens, because
  synchronous heavy-model summarisation runs on the critical path and breaks
  prefix-cache reuse. The cheap tier first: trim/dedup WITHOUT a model call.
- Dec-2026 prompt-cache-safe placement: keep System + standing instructions
  100% static at the FRONT of messages[] (prefix reuse), append dynamic
  memories at the TAIL (mutating the head invalidates ~100% of the KV prefix,
  measured 5.27x latency on Qwen3-class routers); canonicalise verbose outputs
  (JSON compact, stacktrace head+tail) without a model call.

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


def deduplicate_tool_results(messages):
    """Collapse repeated identical tool outputs (cheap tier, no model). Pure.

    Dec-2026 Pi-extension pattern: when the same file is read N times, only
    the MOST RECENT identical output is kept; older duplicates become
    `[deduped: see <tool_name> output #<n>]`. Identity = (tool_name, content).
    Non-tool messages pass through untouched. Returns {"messages", "deduped",
    "saved_bytes"}. Inputs never mutated. Never raises.
    """
    try:
        seq = list(messages or [])
    except Exception:
        return {"format": FORMAT, "messages": [], "deduped": 0, "saved_bytes": 0}
    last_index = {}
    for i, msg in enumerate(seq):
        try:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "")
            name = str(msg.get("tool_name") or msg.get("name") or "tool")
            if role != "tool":
                continue
            payload = str(msg.get("content") or msg.get("output") or "")
            last_index[(name, payload)] = i
        except Exception:
            continue
    out = []
    deduped = 0
    saved = 0
    for i, msg in enumerate(seq):
        try:
            if not isinstance(msg, dict):
                out.append(msg)
                continue
            role = str(msg.get("role") or "")
            name = str(msg.get("tool_name") or msg.get("name") or "tool")
            if role != "tool":
                out.append(dict(msg))
                continue
            payload = str(msg.get("content") or msg.get("output") or "")
            key = (name, payload)
            if last_index.get(key) != i:
                tomb = dict(msg)
                note = "[deduped: see %s output #%d]" % (name, last_index.get(key, 0))
                try:
                    saved += len(str(payload).encode("utf-8")) - len(note.encode("utf-8"))
                except UnicodeEncodeError:  # saved-bytes is a metric, never the dedupe itself
                    pass
                tomb["content"] = note
                tomb.pop("output", None)
                tomb["deduped"] = True
                out.append(tomb)
                deduped += 1
                continue
            out.append(dict(msg))
        except Exception:
            try:
                out.append(dict(msg) if isinstance(msg, dict) else msg)
            except Exception:
                out.append(msg)
    return {"format": FORMAT, "messages": out, "deduped": deduped,
            "saved_bytes": max(0, saved)}


def canonicalize_output(text, max_lines=60, head_lines=20, tail_lines=5):
    """Canonicalise a verbose tool output without a model call. Pure.

    - JSON-looking payloads are re-serialised compact (separators without
      spaces) when they parse; otherwise the text is normalised (CRLF -> LF,
      trailing blank lines stripped).
    - Long stacktraces/logs keep the first `head_lines` + last `tail_lines`
      with a `[… N lines …]` middle marker (Dec-2026 canonicalisation: head 20
      + tail 5 stops verbose API errors eating the window).
    Returns {"text", "truncated": bool}. Never raises.
    """
    try:
        body = str(text or "")
    except Exception:
        return {"format": FORMAT, "text": "", "truncated": False}
    body = body.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    stripped = body.strip()
    if stripped and len(stripped) < 200000 and stripped[0] in "{[":
        try:
            import json as _json
            obj = _json.loads(stripped)
            compact = _json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
            if len(compact) < len(body):
                return {"format": FORMAT, "text": compact, "truncated": True}
        except Exception:  # noqa: BLE001 — not compactable JSON; line truncation below is the fallback
            pass
    try:
        limit = int(max_lines)
    except (TypeError, ValueError):
        limit = 60
    try:
        lines = body.split("\n")
    except Exception:
        return {"format": FORMAT, "text": body, "truncated": False}
    if len(lines) <= max(1, limit):
        return {"format": FORMAT, "text": body, "truncated": False}
    try:
        hl = max(1, int(head_lines))
    except (TypeError, ValueError):
        hl = 20
    try:
        tl = max(0, int(tail_lines))
    except (TypeError, ValueError):
        tl = 5
    mid = len(lines) - hl - tl
    head = lines[:hl]
    tail = lines[-tl:] if tl else []
    note = "[… %d lines …]" % max(0, mid)
    return {"format": FORMAT, "text": "\n".join(head + [note] + tail),
            "truncated": True}


def static_prefix_guard(messages, standing_len=2):
    """Verify the cache-safe prefix discipline. Pure.

    Dec-2026 placement rule: messages[0:standing_len] (System + standing
    instructions e.g. AGENTS.md) must be byte-identical across turns for the
    KV prefix cache to hit; dynamic per-turn memories belong at the TAIL.
    This guard compares the head of `messages` against `expected_head`
    supplied by the caller via message ids — here it simply reports the head
    fingerprint and whether any system-role message appears AFTER the head
    (a head mutation that would invalidate ~100% of the prefix).

    Returns {"ok": bool, "head_fingerprint": str, "reason": str}.
    `ok` is False when a `role == "system"` message sits past the head band.
    """
    try:
        seq = list(messages or [])
    except Exception:
        return {"format": FORMAT, "ok": True, "head_fingerprint": "empty",
                "reason": "no messages"}
    try:
        k = max(0, int(standing_len))
    except (TypeError, ValueError):
        k = 2
    import hashlib as _hl
    try:
        head_text = "\n".join(str((m or {}).get("content") or "")[:500]
                              for m in seq[:k] if isinstance(m, dict))
        fp = _hl.sha256(head_text.encode("utf-8")).hexdigest()[:16]
    except Exception:
        fp = "unknown"
    stray = 0
    for m in seq[k:]:
        try:
            if isinstance(m, dict) and str(m.get("role") or "") == "system":
                stray += 1
        except Exception:
            continue
    if stray:
        return {"format": FORMAT, "ok": False, "head_fingerprint": fp,
                "reason": "%d system message(s) past the head band" % stray}
    return {"format": FORMAT, "ok": True, "head_fingerprint": fp,
            "reason": "static head, dynamic tail"}
