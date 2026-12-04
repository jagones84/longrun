#!/usr/bin/env python3
"""Gated semantic answer cache — OFF by default, fail-safe.

Source: the `@aish_reganti` optimization layer (S-2026-12-04-005), arXiv:2601.06007
(*Don't Break the Cache*) and arXiv:2601.16286 (*SemanticALLI*: an 83.10% hit rate
bypassing 4,023 LLM calls). A model call whose prompt repeats may reuse a stored
answer instead of paying the provider again.

It is safe only when the answer cannot depend on a live tool result or an
approval-gated action and the context is not tainted — an answer influenced by
untrusted content must never be replayed into a later turn. Those cases are
REFUSED here (fail-closed), and the whole cache is inert unless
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


def eligible(messages, tools=None):
    """Whether a model call may read or write the cache at all."""
    if not enabled():
        return False
    if tools:
        return False  # a tool-calling turn must really run — never replay it
    if not messages:
        return False
    return not _tainted(messages)


def key(messages, model):
    """A stable key over the request + the model. None when not serialisable."""
    try:
        payload = json.dumps({"m": messages, "model": model},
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


def get(messages, model):
    """The stored {answer, think, model}, or None (absent, expired, ineligible)."""
    if not eligible(messages, None):
        return None
    k = key(messages, model)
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


def put(messages, model, answer, think=""):
    """Store one answer; True when written. Ineligible or serialisation failure -> False."""
    if not eligible(messages, None):
        return False
    if not str(answer or "").strip():
        return False  # never cache an empty answer
    k = key(messages, model)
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
