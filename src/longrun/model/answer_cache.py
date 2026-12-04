#!/usr/bin/env python3
"""Gated semantic answer cache — OFF by default, fail-safe.

Source: the `@aish_reganti` optimization layer (S-2026-12-04-005), arXiv:2601.06007
(*Don't Break the Cache*) and arXiv:2601.16286 (*SemanticALLI*: an 83.10% hit rate
bypassing 4,023 LLM calls). A model call whose prompt repeats may reuse a stored
answer instead of paying the provider again.

What makes a replay safe is the KIND of the answer, not the absence of tools: a
plain FINAL answer may be reused, a tool CALL must never be (the tool lane would
run it a second time), and an answer influenced by untrusted content must never be
— so a tainted context is REFUSED (fail-closed). The whole cache is inert unless
`answer_cache.enabled` is set in `config/tools.yaml` (default `false`).

It reuses the taint probe the harness already owns
(`registry.context_has_untrusted`) and the run ledger's own directory, so it
introduces no third vocabulary and no new state when disabled.

Formats: `longrun-answer-cache/1`.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time

from longrun.util import paths
from longrun.util.fswrite import write_json

FORMAT = "longrun-answer-cache/1"
_CACHE_FILE = (os.environ.get("LONGRUN_ANSWER_CACHE_FILE")
               or os.path.join(paths.DATA_DIR, "answer_cache.json"))
_LOCK = threading.Lock()
DEFAULTS = {"enabled": False, "ttl_secs": 3600, "max_entries": 256}


def _cfg():
    try:
        from longrun.tools import registry
        return registry.section_config("answer_cache", DEFAULTS)
    except Exception:  # noqa: BLE001 — an absent config means the safe default
        return dict(DEFAULTS)


def enabled():
    """True only when the operator turned the cache on. Default False."""
    try:
        return bool(_cfg().get("enabled"))
    except Exception:  # noqa: BLE001
        return False


def _tainted(messages):
    """Fail-CLOSED: an unknown taint state refuses the cache."""
    try:
        from longrun.tools import registry
        return bool(registry.context_has_untrusted(messages or []))
    except Exception:  # noqa: BLE001
        return True


def _is_action(answer):
    """True when the text is a harness ACTION envelope (a tool call, a batch, a
    finish) — such an answer must NEVER be replayed, or the tool lane would run the
    call a second time. A plain final answer is not an action.

    The native-tool path appends the synthesised action as the LAST line
    (`rllm._flush_native_calls`); the text path makes the whole message the action.
    """
    text = str(answer or "").strip()
    if not text:
        return False
    cands = [text]
    lines = text.splitlines()
    if lines and lines[-1].strip() != text:
        cands.append(lines[-1].strip())
    for cand in cands:
        if cand.startswith("{"):
            try:
                obj = json.loads(cand)
            except (ValueError, TypeError):
                continue
            if isinstance(obj, dict) and obj.get("action"):
                return True
    return False


def eligible(messages, tools=None):
    """Whether a model call may READ or WRITE the cache at all.

    A tool-carrying turn is ELIGIBLE: what makes a replay safe is not the absence of
    tools but the KIND of the answer — a final answer is cacheable, a tool CALL is
    not (`_is_action`, enforced in `put`). A tainted context is always refused
    (fail-closed).
    """
    if not enabled():
        return False
    if not messages:
        return False
    return not _tainted(messages)


def _tools_digest(tools):
    """A short digest of the offered tool set, so one tool set's answer is never
    served for another."""
    if not tools:
        return ""
    try:
        payload = json.dumps(tools, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return "tools"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def key(messages, model, tools=None):
    """A stable key over the request + the model + the offered tools."""
    try:
        payload = json.dumps({"m": messages, "model": model, "t": _tools_digest(tools)},
                             ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load():
    try:
        with open(_CACHE_FILE, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(store):
    try:
        write_json(_CACHE_FILE, store)
    except Exception:  # noqa: BLE001 — a cache write is never worth a broken turn
        pass


def get(messages, model, tools=None):
    """The stored {answer, think, model}, or None (absent, expired, ineligible)."""
    if not eligible(messages, tools):
        return None
    k = key(messages, model, tools)
    if not k:
        return None
    with _LOCK:
        store = _load()
        row = store.get(k)
    if not isinstance(row, dict):
        return None
    ttl = float(_cfg().get("ttl_secs") or 0)
    if ttl and (time.time() - float(row.get("ts") or 0)) > ttl:
        return None
    return {"answer": row.get("answer", ""), "think": row.get("think", ""),
            "model": row.get("model") or model}


def put(messages, model, answer, think="", tools=None):
    """Store one FINAL answer; True when written.

    Refused when the cache is off, the context is tainted, the answer is empty, or
    the answer is a harness ACTION envelope (a tool call must never be replayed).
    """
    if not eligible(messages, tools):
        return False
    if not str(answer or "").strip():
        return False  # never cache an empty answer
    if _is_action(answer):
        return False  # never replay a tool call / action envelope
    k = key(messages, model, tools)
    if not k:
        return False
    try:
        cap = int(_cfg().get("max_entries") or 0)
    except (TypeError, ValueError):
        cap = 0
    with _LOCK:
        store = _load()
        store[k] = {"ts": time.time(), "model": model,
                    "answer": answer, "think": think}
        if cap and len(store) > cap:
            for old in sorted(store, key=lambda x: store[x].get("ts", 0))[:len(store) - cap]:
                store.pop(old, None)
        _save(store)
    return True
