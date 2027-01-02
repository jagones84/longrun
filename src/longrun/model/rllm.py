"""Router / LLM backend I/O.

Talks to the local llama.cpp router (127.0.0.1:8180) and, via `providers`, to
remote OpenAI-compatible endpoints: the model roster (`router_models`,
`model_context_window`, `default_model`), the warm-up / load path
(`_router_load`, `ensure_model`), the streaming completion with retry + idle
bounds (`router_stream`, `_open_with_retry`, `_set_read_idle`, `chat_endpoint`,
`completion_body`), the repetition guard, the token-budget helpers
(`context_budget`) and the `selfcheck_payload` diagnostic. Extracted from
``server.py`` (JAG-377); the router config constants live here and are re-exported
by the server. Stdlib + sibling modules only (the app-level ``VERSION`` /
``AUTH_TOKEN`` live in ``server`` and are read lazily, to avoid a cycle).
"""
import json
import os
import random
import select
import socket
import time
import urllib.error
import urllib.request

from longrun.model import routing
from longrun.model import context_limits as ctx_limits
from longrun.core.events import publish
from longrun.util.textkit import redact_dsml, strip_think

# Router endpoint + resilience config (v0.5.1). Moved here from server.py and
# re-exported so `server.ROUTER_BASE` / `server.ROUTER_RETRIES` still resolve.
# 2026-11-05: the numbers are `config/tools.yaml` -> `limits:` (operator: "no
# hardcoding"); only the ENDPOINT stays an env var (a location, not a limit).
ROUTER_ENV = "LONGRUN_ROUTER"
# 2026-12-14 (5607e41a58ad): the shipped router is llama-swap on :8180 — :8080
# is connection-refused on this host (measured). Override with LONGRUN_ROUTER.
ROUTER_BASE = os.environ.get(ROUTER_ENV, "http://127.0.0.1:8180")
ROUTER_RETRIES = ctx_limits.limit("router_retries")
ROUTER_BACKOFF = ctx_limits.limitf("router_backoff")
ROUTER_BACKOFF_MAX = ctx_limits.limitf("router_backoff_max")
# 2b44a3ebd23d: without jitter, N requests that fail together (a batch, parallel
# subagents) all sleep the SAME delay and re-hit the provider in LOCKSTEP — a
# self-inflicted retry storm that keeps it down. `router_backoff_jitter` spreads
# each wait by ±this fraction; 0 restores the old deterministic backoff.
ROUTER_BACKOFF_JITTER = ctx_limits.limitf("router_backoff_jitter")
MODEL_LOAD_TIMEOUT = ctx_limits.limit("model_load_timeout_secs")
# ROUTER_IDLE_TIMEOUT: max silence tolerated from the router mid-stream (JAG-48).
ROUTER_IDLE_TIMEOUT = ctx_limits.limitf("router_idle_timeout_secs")


# ---------------------------------------------------------------- router ----


def _env_offline():
    """`LONGRUN_OFFLINE=1` (exported by `tests/battery.sh`): no model, network or server."""
    return str(os.environ.get("LONGRUN_OFFLINE") or "").strip().lower() \
        in ("1", "true", "yes", "on")


#: Depth of `stubbed_network()` blocks. A pin that REPLACES the opener with a
#: test double declares it here; nothing else changes the offline decision.
_STUB_DEPTH = 0


class stubbed_network:
    """`with stubbed_network():` — the caller has replaced the opener with a DOUBLE.

    LONGRUN_OFFLINE forbids a SOCKET, not a question asked of a stub. A
    deterministic pin that answers the probe itself (d5a89d5d80d2,
    6280a54b4d02: `rllm.urllib.request.urlopen = fake`) opens no socket, so it
    opts in HERE — an EXPLICIT declaration, never inferred: inferring it from the
    identity of the installed opener would let a logging wrapper or a reloaded
    module open a real socket under LONGRUN_OFFLINE=1 (review finding).
    """

    def __enter__(self):
        global _STUB_DEPTH
        _STUB_DEPTH += 1
        return self

    def __exit__(self, *a):
        global _STUB_DEPTH
        _STUB_DEPTH = max(0, _STUB_DEPTH - 1)
        return False


def _offline():
    """`LONGRUN_OFFLINE=1` and nobody declared a test double: NO socket at all.

    ONE predicate the live PROBES share. A deterministic test promises no model,
    network or server, and a probe that ignores it reaches the machine's real
    router (Round 90; re-hit 2027-01-01, when the prompt render path called
    `model_supports_vision`, so EVERY turn probed).
    """
    return _env_offline() and _STUB_DEPTH == 0


class OfflineModelCall(RuntimeError):
    """`LONGRUN_OFFLINE=1` refused a COMPLETION: no model call, no socket.

    A probe has a conservative answer (an empty roster, a text-only model), so
    the offline guard there returns one. A completion has NO conservative
    answer, so `router_stream` raises this instead.

    20270101-1508: the guards covered only the probes, so a deterministic pin
    that stubbed a HIGHER level (`chat_once`) still reached the machine's real
    router whenever the checkout carried the operator's gitignored routing
    overlay — the same pin read 32/34 in 30.6s on the main checkout and 34/34
    in 1.0s in a worktree. The refusal is tagged so the failure names the
    contract instead of looking like a handler bug.
    """


def _parse_roster(data):
    """Normalise a router ``/v1/models`` payload into roster entries.

    JAG-447r: a model the router reports as FAILED (``status.failed`` truthy or a
    non-zero ``status.exit_code``) is flagged ``failed``. Before this the broken
    signal was discarded, so routing happily selected a model that can never load
    and the caller hung until the load timeout (root cause of "subagent timeout").
    5607e41a58ad: the live llama-swap ``/v1/models`` serves the OpenAI shape
    (``id``/``name``/``object``/``owned_by``, ``meta.llamaswap``, an OPTIONAL
    ``status``) — no ``args``, no ``meta.n_ctx``. Such entries parse with the
    fields present (``loaded`` falls back to an explicit ``loaded`` flag when
    the old ``status.value`` is absent) instead of vanishing from the roster.
    """
    out = []
    for m in (data or {}).get("data", []):
        if not isinstance(m, dict):
            continue
        status = m.get("status") or {}
        if not isinstance(status, dict):
            status = {"value": status}
        st = status.get("value", "unknown")
        failed = bool(status.get("failed")) or bool(status.get("exit_code"))
        meta = m.get("meta") or {}
        n_ctx = meta.get("n_ctx") or meta.get("n_ctx_train") or 0
        args = status.get("args") or []
        if not isinstance(args, list):
            args = []
        if not n_ctx:
            for i, a in enumerate(args):
                if a == "--ctx-size" and i + 1 < len(args):
                    try:
                        n_ctx = int(args[i + 1])
                    except (TypeError, ValueError):
                        n_ctx = 0
                    break
        # JAG-465: the router publishes the server's REAL launch args. A `--mmproj`
        # entry is the projector that makes image inputs usable — the honest signal
        # that a configured model CAN see. It is reported separately from the
        # catalogue flag so `model_supports_vision` can trust the live server state.
        mmproj = any(isinstance(a, str) and (a == "--mmproj" or a.startswith("--mmproj="))
                     for a in args)
        out.append({"alias": m.get("id"), "status": st,
                    "loaded": st == "loaded" or bool(m.get("loaded")),
                    "failed": failed, "n_ctx": int(n_ctx or 0), "mmproj": mmproj})
    return out


def router_models():
    """[{alias, status, loaded, failed, n_ctx}] from the llama.cpp router; [] on error.

    JAG-66: `n_ctx` is the model's REAL context window (from `meta.n_ctx`, or the
    `--ctx-size` in its launch args) — the source of truth for the token budget.
    JAG-447r: `failed` marks a model the router could not load.

    Round 90: `LONGRUN_OFFLINE=1` (exported by `tests/battery.sh`) returns `[]`
    without opening a socket. A deterministic test that saves a session queues the
    context backfill (`stores.py:715`), whose `context_usage` lands here — the
    battery then made a real `connect` to the local router from a process that
    promises "no live model, network, or server" (b935d6ac529a's guard caught it).
    """
    if _offline():
        return []
    try:
        with urllib.request.urlopen(ROUTER_BASE + "/v1/models", timeout=6) as r:
            data = json.loads(r.read().decode("utf-8") or "{}")
        return _parse_roster(data)
    except Exception:
        return []


CONTEXT_RESERVE = ctx_limits.limit("context_reserve")
# JAG-431r: the auto-compaction policy now lives in `config/compaction.yaml`,
# not in scattered env vars / module constants. The loader re-reads the file
# on mtime change, so tuning the policy does NOT require a service restart
# (and never has to touch this file).
#
# Existing call sites (httpapi.py, server.py, tests, ...) still reference
# `AUTOCOMPACT_PCT` and `AUTOCOMPACT_TARGET_PCT` as if they were module-level
# constants. We use PEP 562 module-level `__getattr__` to make those names
# always resolve to the FRESH value from the policy file — no call-site edits
# required, no restart required, no stale value shipped.
try:
    from longrun.model import compaction_config as _ccfg
except Exception:  # pragma: no cover — never let config load break imports
    _ccfg = None

# JAG-431r: tests need a way to FORCE a policy value (e.g. set the trigger to
# -1 so every session reads as "over threshold"). `_POLICY_OVERRIDE` is
# checked BEFORE the file, so a test can pin a value without editing the
# file. Production code never touches this; it's only meaningful for tests
# that want deterministic thresholds.
_POLICY_OVERRIDE = {}


def set_policy_override(**kwargs):
    """Pin one or more policy values for the lifetime of the process (tests)."""
    _POLICY_OVERRIDE.update({k: v for k, v in kwargs.items() if v is not None})


def clear_policy_override():
    """Drop all pinned overrides; reload from `config/compaction.yaml`."""
    _POLICY_OVERRIDE.clear()


def _policy():
    base = ({}
            if _ccfg is None
            else _ccfg.load())
    if _POLICY_OVERRIDE:
        merged = dict(base)
        for k, v in _POLICY_OVERRIDE.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                inner = dict(merged[k])
                inner.update(v)
                merged[k] = inner
            else:
                merged[k] = v
        return merged
    if not base:
        # Last-resort fallback: previous defaults kept here only as a safety net.
        return {"trigger_pct": 70.0, "target_pct": 30.0, "keep_recent": 4,
                "keep_recent_min_tokens": 15000,
                "summarizer": {"input_max_chars": 40000,
                               "output_max_chars": 6000,
                               "max_parts": 24,
                               "instruction": "Compress aggressively."}}
    return base


def __getattr__(name):
    # PEP 562: called when `name` is not found as a module-level attribute.
    # Used to expose the LIVE policy values under their legacy constant names.
    if name == "AUTOCOMPACT_PCT":
        return float(_policy()["trigger_pct"])
    if name == "AUTOCOMPACT_TARGET_PCT":
        return float(_policy()["target_pct"])
    if name == "KEEP_RECENT":
        return int(_policy()["keep_recent"])
    if name == "KEEP_RECENT_MIN_TOKENS":
        # Hybrid tail floor in TOKENS (keep_recent itself counts MESSAGES).
        return int(_policy().get("keep_recent_min_tokens", 15000))
    if name == "SUMMARIZER_INSTRUCTION":
        return str(_policy().get("summarizer", {}).get("instruction", ""))
    if name == "SUMMARIZER_MAX_CHARS":
        # Legacy alias: the cap on the summary OUTPUT (output_max_chars).
        # Kept for backward compat; new code should use SUMMARIZER_OUTPUT_CHARS.
        return int(_policy().get("summarizer", {}).get("output_max_chars", 6000))
    if name == "SUMMARIZER_INPUT_CHARS":
        return int(_policy().get("summarizer", {}).get("input_max_chars", 40000))
    if name == "SUMMARIZER_OUTPUT_CHARS":
        return int(_policy().get("summarizer", {}).get("output_max_chars", 6000))
    if name == "SUMMARIZER_MAX_PARTS":
        # JAG-533: cap on the map-reduce part-calls one compaction may make.
        return int(_policy().get("summarizer", {}).get("max_parts", 24))
    if name == "COMPACT_OVERFLOW_NOTE":
        # P1 (N9): when compaction/trimming cannot bring the prompt inside the
        # model window, the harness leaves a durable `context_overflow_after_
        # compaction` note in the transcript. Default generous (True): pure
        # observability, the note never blocks a turn.
        return bool(_policy().get("overflow_note", True))
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def refresh_compaction_policy():
    """Force the loader to re-read `config/compaction.yaml` on the next access.

    Mostly used by tests; production code relies on the mtime-based auto-refresh
    in `compaction_config.load()`.
    """
    if _ccfg is not None:
        _ccfg.reset_cache()
# JAG-102: the MANUAL "compact now" action must always reduce. It targets this
# fraction of the transcript's CURRENT size — using the full model budget made
# the button a no-op for any session under 100% (so it "did nothing").
COMPACT_FORCE_RATIO = ctx_limits.limitf("compact_force_ratio")
# JAG-110/JAG-526: the manual "compact now" action always FORCES a shrink, but
# it keeps the SAME `keep_recent` window the Context panel exposes (KEEP_RECENT).
# It used to keep a hidden 2 messages, which collapsed a 326-message session to 3
# while the panel said keep=8.
# JAG-214: cap the transcript handed to the LLM summarizer. A session can be
# dominated by ONE huge paste; sending it whole to the summarizer would overflow
# the summarizer's own window and fail. Keep the head + tail (the summarizer only
# needs the gist), so the call always fits and the summary is still faithful.
SUMMARIZER_MAX_CHARS = ctx_limits.limit("summarizer_max_chars")


def _roster_key(ref):
    """Bare roster alias for `ref` (5607e41a58ad).

    The router roster carries BARE aliases (``strata-qwen4-35b-a3b``) while the
    harness passes PROVIDER-QUALIFIED refs (``dgx:strata-qwen4-35b-a3b``) —
    comparing the two verbatim missed every qualified ref (``unknown_model``).
    A ref that resolves through the providers catalogue strips to its model id;
    anything else passes through unchanged (old behaviour, incl. OpenRouter ids
    that carry their own ``:variant`` suffix).
    """
    if not ref:
        return ref
    try:
        from longrun.model import providers as _pv
        hit = _pv.resolve(ref)
        if hit is not None:
            return hit[1]
    except Exception:  # noqa: BLE001 — the catalogue must never break a lookup
        pass
    return ref


def model_context_window(alias=None):
    """Real context window (tokens) of `alias`, else the loaded model, else 0."""
    ms = router_models()
    key = _roster_key(alias)
    if alias:
        for m in ms:
            if m.get("alias") == key and m.get("n_ctx"):
                return m["n_ctx"]
    for m in ms:
        if m.get("loaded") and m.get("n_ctx"):
            return m["n_ctx"]
    return 0


def context_budget(alias=None):
    """Token budget for compaction.

    JAG-66: NOT a hardcoded 6000. An explicit `limits: context_budget` (or its
    env override, resolved by `context_limits`) still wins — for tests and for a
    host that wants a flat budget — otherwise we use the model's real context
    window minus a reserve for the reply, so the harness actually exploits
    131k/256k instead of compacting every trivial conversation.
    """
    if ctx_limits.limit_set("context_budget"):
        return ctx_limits.limit("context_budget")
    from longrun.model import context_engine
    # JAG-71: a provider model may declare its window (remote models have no
    # router meta); the live router roster is the fallback for local aliases.
    try:
        from longrun.model import providers
        declared = providers.context_length(alias) if alias else 0
        if declared:
            return max(2048, declared - CONTEXT_RESERVE)
    except Exception:  # noqa: BLE001
        pass
    n = model_context_window(alias)
    if n:
        return max(2048, n - CONTEXT_RESERVE)
    return context_engine.DEFAULT_BUDGET



def local_ref(model):
    """True when `model` must be warmed on the local router (JAG-71).

    Remote providers (OpenRouter, DeepSeek API) have no `/models/load`, so the
    warm-up path is skipped for them; an unknown alias is assumed local, keeping
    the pre-JAG-71 behaviour.
    """
    try:
        from longrun.model import providers
        hit = providers.resolve(model)
        if hit is None:
            return True
        return bool(hit[0].get("local"))
    except Exception:  # noqa: BLE001
        return True


def default_model():
    # JAG-422: the GENERAL default is the configured one (persisted user choice, or
    # the shipped cloud auto-router) — NOT "whatever local model happens to be
    # loaded". Only fall back to the local router roster when no default resolves.
    try:
        from longrun.model import providers
        ref = providers.default_ref()
        if ref:
            # cf924a25168d: the default is itself subject to the operator's cost allow-list.
            try:
                from longrun.model import routing as _routing
                if not _routing.model_allowed(ref):
                    _al = _routing.allowed_models()
                    return _al[0] if _al else ref
            except Exception:  # noqa: BLE001 — routing must never break the default
                pass
            return ref
    except Exception:  # noqa: BLE001 — the catalogue must never break the default
        pass
    models = router_models()
    for m in models:  # JAG-447r: never default to a model the router marked FAILED
        if m["loaded"] and not m.get("failed"):
            return m["alias"]
    for m in models:
        if not m.get("failed"):
            return m["alias"]
    return None


def model_loaded(alias):
    """(loaded_bool, model_dict_or_None) for one alias from the live roster."""
    key = _roster_key(alias)
    for m in router_models():
        if m.get("alias") == key:
            return bool(m.get("loaded")), m
    return False, None


def model_supports_vision(alias):
    """True when `alias` can accept multimodal image content blocks.

    Signal order (JAG-465):
      1. an explicit `vision: true` in the provider catalogue — the user's own
         declaration, always honoured;
      2. the LIVE roster of the model's provider: llama.cpp reports the server's
         real launch args, so a `--mmproj` entry proves a projector is loaded and
         image inputs are usable. `architecture.input_modalities` is read as a
         secondary hint: the current router exposes `architecture` at the TOP
         LEVEL of the roster entry (older shapes nest it under `meta`), so both
         are checked.
    Conservative: any doubt returns False, so a text-only model never receives
    image blocks it cannot use.
    """
    if not alias:
        return False
    provider = None
    mid = alias
    try:
        from longrun.model import providers
        hit = providers.resolve(alias)
        if hit is not None:
            provider, mid = hit
            for m in (provider.get("models") or []):
                if m.get("id") == mid and m.get("vision"):
                    return True
    except Exception:  # noqa: BLE001 — capability must never break a turn
        provider = None
    # Remote providers carry no router roster. OpenRouter publishes the real
    # input modalities per model, so a cloud vision model is detected from live
    # vendor metadata; any other remote provider can only be granted vision by
    # its catalogue `vision: true` flag (checked above).
    if provider is not None and not provider.get("local"):
        if provider.get("kind") == "openrouter":
            return providers.openrouter_vision(mid)
        return False
    # Round 90 / 2027-01-01: `LONGRUN_OFFLINE=1` (exported by `tests/battery.sh`)
    # forbids EVERY socket. This probe is reached from the PROMPT render path
    # (`model/prompt._vision_capability`), so an unguarded urlopen below made a
    # deterministic test connect to the local router on every turn — the guard
    # `b935d6ac529a` caught it. A catalogue `vision: true` already returned True
    # above; offline, the live roster is simply unavailable, so stay text-only.
    if _offline():
        return False
    try:
        if provider is not None and provider.get("base_url"):
            models_url = provider["base_url"].rstrip("/") + "/models"
            request = urllib.request.Request(
                models_url, headers=providers.headers(provider))
        else:
            request = ROUTER_BASE + "/v1/models"
        with urllib.request.urlopen(request, timeout=6) as r:
            data = json.loads(r.read().decode("utf-8") or "{}")
        for m in data.get("data", []):
            # JAG-465: the router reports the id in ITS own casing (e.g.
            # `gemma-4-26B-A4B`) while the catalogue may spell it differently — an
            # exact match silently missed the projector for those models.
            if str(m.get("id") or "").lower() != str(mid or "").lower():
                continue
            status = m.get("status") or {}
            if not isinstance(status, dict):
                status = {"value": status}
            args = status.get("args") or []
            if isinstance(args, list) and any(
                    isinstance(a, str) and (a == "--mmproj" or a.startswith("--mmproj="))
                    for a in args):
                return True          # a projector is loaded on the live server
            # Secondary hint: llama.cpp exposes `architecture` at the TOP LEVEL of
            # the roster entry (not under `meta`), so read both shapes.
            arch = m.get("architecture") or (m.get("meta") or {}).get("architecture") or {}
            return "image" in (arch.get("input_modalities") or [])
    except Exception:  # noqa: BLE001 — fall back to text-only
        pass
    return False


def router_ping(timeout=3):
    """GET the router /health; returns {reachable, latency_ms, status}."""
    t0 = time.time()
    try:
        with urllib.request.urlopen(ROUTER_BASE + "/health", timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8") or "{}")
        return {"reachable": True,
                "latency_ms": round((time.time() - t0) * 1000, 1),
                "status": body.get("status", "ok")}
    except Exception as e:  # noqa: BLE001
        return {"reachable": False,
                "latency_ms": round((time.time() - t0) * 1000, 1),
                "error": str(e)}


def _router_load(alias, timeout=MODEL_LOAD_TIMEOUT):
    """POST /models/load {"model": alias} on the llama.cpp router."""
    body = json.dumps({"model": alias}).encode("utf-8")
    req = urllib.request.Request(ROUTER_BASE + "/models/load", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def _fire(on_event, kind, **data):
    """Forward a model-lifecycle event to the caller hook, else to the feed."""
    if on_event:
        on_event(kind, **data)
    else:
        publish(kind, **data)


def ensure_model(alias, timeout=None, on_event=None):
    """Load `alias` on the router if it is cold; return an evidence dict.

    Emits a `model.loading` event (SSE + feed) the moment a cold model is
    detected, so a client can render progress before the first token. The
    router has `models_autoload` on, but we drive the explicit load so the
    wait is observable and bounded instead of a silent stall.
    """
    timeout = timeout or MODEL_LOAD_TIMEOUT
    t0 = time.time()
    loaded, m = model_loaded(alias)
    if loaded:
        return {"model": alias, "loaded": True, "action": "already_loaded",
                "seconds": 0.0}
    if m is None:
        return {"model": alias, "loaded": False, "action": "unknown_model",
                "seconds": round(time.time() - t0, 2),
                "error": "alias not present in router roster"}
    # JAG-447r: the router already reported this model as FAILED — polling for a
    # load that cannot happen burned the full MODEL_LOAD_TIMEOUT (900s) and made
    # the caller (e.g. a subagent) time out. Fail fast with the real reason.
    if m.get("failed"):
        _fire(on_event, "model.load_failed", model=alias, seconds=0.0,
              error="model reported FAILED by the router")
        return {"model": alias, "loaded": False, "action": "failed",
                "seconds": round(time.time() - t0, 2),
                "error": "model reported FAILED by the router — refusing to poll"}
    # Peer models whose router reports NO load state (status "unknown"):
    # llama-swap lists upstream peers (e.g. Basalt models) in /v1/models
    # without a status, so the poll below could never observe "loaded" and
    # POST /models/load is not implemented there (404). Warming such a model
    # up burned the full MODEL_LOAD_TIMEOUT (900s) before the first token
    # (live: an Architect turn on basalt/glimmer-basalt stalled, 2026-12-21).
    # The router autoloads a peer on the chat request itself, so the warm-up
    # is a pass-through for state-unknown aliases.
    if m.get("status") == "unknown":
        return {"model": alias, "loaded": False,
                "action": "state_unknown_passthrough",
                "seconds": round(time.time() - t0, 2)}
    _fire(on_event, "model.loading", model=alias,
          detail="loading cold model before first token")
    err = None
    try:
        _router_load(_roster_key(alias), timeout=timeout)
    except Exception as e:  # noqa: BLE001
        err = str(e)
        # A router without the load endpoint (HTTP 404) can never satisfy the
        # poll either; the chat request autoloads the model. Fail fast
        # instead of polling until MODEL_LOAD_TIMEOUT.
        import urllib.error as _ue
        if isinstance(e, _ue.HTTPError) and e.code == 404:
            _fire(on_event, "model.load_failed", model=alias, seconds=0.0,
                  error="router has no /models/load endpoint (404); "
                        "relying on request autoload")
            return {"model": alias, "loaded": False,
                    "action": "load_unsupported",
                    "seconds": round(time.time() - t0, 2), "error": err}
    # Poll until loaded (the load call may return before the weights are up).
    while time.time() - t0 < timeout:
        if model_loaded(alias)[0]:
            secs = round(time.time() - t0, 2)
            _fire(on_event, "model.ready", model=alias, seconds=secs)
            return {"model": alias, "loaded": True, "action": "loaded",
                    "seconds": secs}
        time.sleep(1.0)
    secs = round(time.time() - t0, 2)
    _fire(on_event, "model.load_failed", model=alias, seconds=secs, error=err)
    return {"model": alias, "loaded": False, "action": "timeout",
            "seconds": secs, "error": err or "timed out waiting for load"}


def measure_llm_latency(alias, timeout=60):
    """Round-trip latency (ms) of a 1-token completion on `alias`; None on error.

    Provider-aware (JAG-71): the probe hits the endpoint the model REALLY runs on.
    It used to always POST to the local router, so an install routed to a cloud
    provider could never have its model path measured and read `degraded` forever.
    """
    if not alias:
        return None
    url, headers, mid = chat_endpoint(alias)
    body = json.dumps({"model": mid, "max_tokens": 1, "stream": False,
                       "messages": [{"role": "user", "content": "ping"}]}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return round((time.time() - t0) * 1000, 1)
    except Exception:  # noqa: BLE001
        return None


def router_in_model_path(role="chat"):
    """True when `role`'s configured model is served by the llama.cpp router.

    The router is ONE provider, not the harness. An install routed to a cloud
    provider is healthy with :8080 down, so health/selfcheck must not call that an
    outright error. An unresolved alias counts as local: the router loads aliases
    from its own roster.
    """
    try:
        from longrun.model import providers, routing
        ref = routing.role_model(role) or providers.default_ref()
        hit = providers.resolve(ref)
        if not hit:
            return True
        provider, _mid = hit
        base = str(provider.get("base_url") or "").rstrip("/")
        return bool(base) and base.startswith(ROUTER_BASE.rstrip("/"))
    except Exception:  # noqa: BLE001 — unreadable config keeps the old severity
        return True


def selfcheck_payload(host="127.0.0.1", port=8790, llm_probe=True, llm_timeout=None):
    """GET /api/selfcheck — one JSON object proving the chat path is healthy.

    ``llm_timeout`` caps the live completion probe in seconds. ``None`` keeps the
    historical 60 s, so the public ``/api/selfcheck`` contract is unchanged. A
    caller that must answer inside a page's own request window — ``health.collect``
    — passes a smaller value so a slow provider cannot hang the whole report.
    """
    from longrun.core import server  # lazy: app-level VERSION / AUTH_TOKEN live in server
    t0 = time.time()
    roster = router_models()
    ping = router_ping()
    requested = routing.pick("chat") or default_model()
    loaded_alias = next((m["alias"] for m in roster if m.get("loaded")), None)
    req_loaded = bool(requested and any(
        m["alias"] == requested and m["loaded"] for m in roster))
    llm_ms = measure_llm_latency(loaded_alias or requested,
                                 timeout=llm_timeout or 60) if llm_probe else None
    # Probe: the MODEL PATH decides (a cloud completion is the proof). Cheap read
    # (`llm=0`): the router is only required when it actually serves the chat model.
    healthy = (llm_ms is not None) if llm_probe else (
        ping["reachable"] or not router_in_model_path())
    return {
        "service": "longrun", "version": server.VERSION,
        "ts": round(time.time(), 3),
        "status": "ok" if healthy else "degraded",
        "model_requested": requested,
        "model_loaded": req_loaded,
        "model_loaded_alias": loaded_alias,
        "models": [{"alias": m["alias"], "loaded": m["loaded"]} for m in roster],
        "router": ROUTER_BASE,
        "router_reachable": ping["reachable"],
        "router_latency_ms": ping["latency_ms"],
        "router_status": ping.get("status"),
        "llm_latency_ms": llm_ms,
        "token_configured": bool(server.AUTH_TOKEN),
        "auth_required": bool(server.AUTH_TOKEN),
        "host": host, "port": port,
        "check_seconds": round(time.time() - t0, 2),
    }


def classify_retry(err):
    """Typed retry budget for a model-endpoint failure (M10, Paperclip parity).

    Returns {"disposition", "retries", "backoff"} where disposition is one of
    "transient" (retry with backoff), "quota" (do NOT tight-retry; the caller
    should surface it and back off for `backoff` seconds), "budget" (the request
    is larger than the account can afford: never retry as-is), "fatal" (config /
    auth / contract \u2014 never retry) or "unknown" (fail fast, as before).

    Paperclip (`recovery/service.ts:716-750`): transient_infra -> 3 attempts,
    default -> 1, non_retryable -> 0, quota -> no tight retry + 1h signal.
    """
    text = str(err or "").lower()
    code = getattr(err, "code", None)
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        code = None
    if code is None:
        import re
        m = re.search(r"\b(4\d{2}|5\d{2})\b", text)
        code = int(m.group(1)) if m else None
    # 2026-12-06 (measured in data/events.db: 60 of 60 `model.retry` rows were
    # `HTTP Error 402: Payment Required`): a 402 fell through to the `URLError`
    # branch below (`HTTPError` IS a `URLError`), so the harness slept and re-sent
    # the SAME too-large envelope three times, each doomed to fail identically.
    # The provider's own body says it exactly: "This request requires more credits,
    # or fewer max_tokens. You requested up to 32768 tokens, but can only afford
    # 26472." Retrying unchanged can never succeed -> `budget`: no retry and no
    # cooldown (the model itself is fine, the envelope is not; a 1h quarantine
    # would sideline a model that answers at a smaller `max_tokens`). The affine
    # number the provider offers is published as `affordable_max_tokens`, so the
    # caller can shrink the envelope to it instead of guessing (evo/402 delta).
    if code == 402:
        import re as _re
        m = _re.search(r"(?:can only afford|afford)[^0-9]{0,18}(\d+)", text)
        afford = int(m.group(1)) if m else None
        return {"disposition": "budget", "retries": 0, "backoff": 0.0,
                "affordable_max_tokens": afford}
    if code == 429 or "rate limit" in text or "rate_limit" in text \
            or "quota" in text or "too many requests" in text:
        return {"disposition": "quota", "retries": 0, "backoff": 3600.0}
    if code in (400, 401, 403, 404, 405, 409, 422) or "auth" in text \
            or "unauthorized" in text or "forbidden" in text \
            or "not found" in text or "invalid" in text \
            or ("must be unique" in text and ("tool" in text or "name" in text)) \
            or ("duplicate" in text and "tool" in text):
        return {"disposition": "fatal", "retries": 0, "backoff": 0.0}
    if code in (408, 425) or (code is not None and 500 <= code <= 599) \
            or "timeout" in text or "timed out" in text \
            or "connection reset" in text or "connection refused" in text \
            or "connection" in text:
        return {"disposition": "transient", "retries": 3,
                "backoff": ROUTER_BACKOFF}
    if isinstance(err, (TimeoutError, ConnectionError, urllib.error.URLError)):
        return {"disposition": "transient", "retries": 3,
                "backoff": ROUTER_BACKOFF}
    return {"disposition": "unknown", "retries": 0, "backoff": 0.0}


def _jittered(delay):
    """A retry wait spread by ±`ROUTER_BACKOFF_JITTER`, clamped to the ceiling.

    Full-jitter exponential backoff (AWS): a fleet of requests that failed at the
    same instant must NOT retry at the same instant, or the burst keeps the shared
    provider down. `jitter` is a fraction of `delay`; 0 returns `delay` unchanged.
    """
    j = ROUTER_BACKOFF_JITTER
    if not j or j <= 0:
        return delay
    lo, hi = delay * (1.0 - j), delay * (1.0 + j)
    if hi <= 0:
        return 0.0
    return max(0.0, min(random.uniform(lo, hi), ROUTER_BACKOFF_MAX))


def _refit_max_tokens(req, affordable):
    """The SAME request with `max_tokens` shrunk to what the provider says it can afford.

    2026-12-12: a 402 names the affordable envelope in its own body ("you requested
    32768 tokens, but can only afford 26472"). Re-sending the identical body can never
    succeed; re-sending a SMALLER one can. Returns None when the body is not JSON, has
    no `max_tokens`, or already asks for `<= affordable` (then no shrink is possible and
    the caller must propagate the 402 unchanged).

    A `Request` carries its body as bytes and its headers as a dict; everything else
    (url, method) is preserved, so auth and the endpoint are untouched.
    """
    try:
        body = json.loads((req.data or b"{}").decode("utf-8"))
    except Exception:  # noqa: BLE001 — not our shape, let the 402 propagate
        return None
    if not isinstance(body, dict):
        return None
    cur = body.get("max_tokens")
    if not isinstance(cur, int) or cur <= int(affordable):
        return None
    body["max_tokens"] = int(affordable)
    try:
        data = json.dumps(body).encode("utf-8")
        new = urllib.request.Request(req.full_url, data=data,
                                     headers=dict(req.headers), method=req.get_method())
    except Exception:  # noqa: BLE001 — never mask the original 402 with a refit crash
        return None
    return new


class _StopRequested(Exception):
    """Stop (`cancel`) fired while opening/retrying — abort with no fallback.

    e64027804e92: Stop pressed while the model is LOADING used to be ignored by
    `_open_with_retry` (it had no cancel at all), so the turn stayed hostage
    until the provider answered or the full timeout elapsed. Raising this typed
    error lets `router_stream` return the partial (answer, think) pair WITHOUT
    entering the non-streaming fallback (which re-issues the WHOLE generation).
    """


def _sleep_cancellable(seconds, cancel):
    """Sleep `seconds` in short slices, aborting early when `cancel` fires.

    e64027804e92: a plain `time.sleep(wait)` in the retry backoff ignores Stop
    for the whole wait. Returns True when the full wait elapsed, False when
    cancelled — the caller re-checks anyway.
    """
    deadline = time.time() + max(0.0, seconds)
    while True:
        if cancel is not None and cancel():
            return False
        remaining = deadline - time.time()
        if remaining <= 0:
            return True
        time.sleep(min(0.05, remaining))


def _open_with_retry(req, timeout, model=None, cancel=None):
    """urlopen with a typed retry budget (M10: `classify_retry`).

    Transient endpoint failures (5xx, timeout, reset) retry up to 3 times
    with exponential backoff (each wait spread by `_jittered` so a concurrent
    burst does not retry in lockstep); quota (429) publishes `model.quota` and
    raises immediately instead of burning tight retries; fatal/unknown errors
    fail fast, exactly as before.

    I-2: a quota answer is also RECORDED for `model`, so the next turn stops
    putting a model with a closed window at the head of its chain.
    """
    delay = ROUTER_BACKOFF
    # e64027804e92: Stop BEFORE the first blocking open must abort at once —
    # the socket is never touched when the turn is already cancelled.
    if cancel is not None and cancel():
        raise _StopRequested("cancel before first open")
    try:
        # NOTE: `timeout` MUST be passed by keyword. `urlopen(url, data=None,
        # timeout=...)` binds a second positional argument to `data`, so
        # `urlopen(req, timeout)` overwrites the request body with an int and
        # http.client raises "message_body should be a bytes-like object ...
        # got <class 'int'>".
        return urllib.request.urlopen(req, timeout=timeout)
    except Exception as first:  # noqa: BLE001 — classified below
        budget = classify_retry(first)
        if budget["disposition"] == "budget" and budget.get("affordable_max_tokens"):
            # 2026-12-12 (operator: *"not true i have credits on deepseek"*): the
            # provider's 402 does NOT always mean "the account is empty" — its own
            # body names the affordable ENVELOPE ("you requested 32768 tokens, but
            # can only afford 26472"). The classification already extracted that
            # number; nothing consumed it, so the turn died on a request that fits by
            # simply asking for less. ONE refit retry: shrink `max_tokens` to what the
            # provider says it can afford and send again. A second 402 is a real
            # budget wall and propagates unchanged.
            afford = int(budget["affordable_max_tokens"])
            refit = _refit_max_tokens(req, afford)
            if refit is not None:
                try:
                    publish("model.refit", model=model, affordable_max_tokens=afford)
                except Exception:  # noqa: BLE001 — diagnostics never break I/O
                    pass
                try:
                    return urllib.request.urlopen(refit, timeout=timeout)
                except Exception as second:  # noqa: BLE001 — a 402 again is final
                    publish("model.retry", attempt=0, delay=0.0,
                            status=getattr(second, "code", None),
                            reason=str(second)[:200], disposition="budget")
                    raise second
        if budget["disposition"] != "transient":
            if budget["disposition"] == "quota":
                try:
                    publish("model.quota", error=str(first)[:200],
                            retry_not_before_s=budget["backoff"])
                except Exception:  # noqa: BLE001 — diagnostics never break I/O
                    pass
                try:
                    from longrun.model import routing as _routing
                    _routing.note_exhausted(model, budget.get("backoff"))
                except Exception:  # noqa: BLE001 — a cooldown note must not mask the error
                    pass
            raise
        last = first
        for attempt in range(1, budget["retries"] + 1):
            # e64027804e92: Stop DURING the backoff wait aborts the retry loop at
            # once (no further open); the typed error propagates to `router_stream`.
            if cancel is not None and cancel():
                raise _StopRequested("cancel during retry backoff")
            wait = _jittered(delay)
            publish("model.retry", attempt=attempt, delay=wait,
                    status=getattr(last, "code", None),
                    reason=str(last)[:200], disposition="transient")
            if not _sleep_cancellable(wait, cancel):
                raise _StopRequested("cancel during retry sleep")
            delay = min(delay * 2, ROUTER_BACKOFF_MAX)
            try:
                return urllib.request.urlopen(req, timeout=timeout)
            except Exception as e:  # noqa: BLE001
                last = e
                if classify_retry(e)["disposition"] != "transient":
                    raise
        raise last


def _set_read_idle(resp, seconds):
    """Bound the silence of an in-flight router stream (JAG-48).

    A stalled upstream stream used to hold the chat SSE open forever (events
    already emitted, no `done`, socket ESTAB) — the phone app waits for EOF and
    stayed on `busy`. With an idle read timeout the partial answer is kept and
    the normal `done` path is taken instead.
    """
    for getter in (lambda r: r.fp.raw._sock, lambda r: r.fp.raw, lambda r: r.fp):
        try:
            getter(resp).settimeout(seconds)
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


def chat_endpoint(model):
    """(url, headers, model_id) for a completion, provider-aware (JAG-71).

    A `<provider>:<model>` reference (or a known bare model id) routes to that
    provider's endpoint with its key; anything unknown falls back to the local
    DGX router, so existing configs keep working unchanged.
    """
    try:
        from longrun.model import providers
        resolved = providers.endpoint(model)
        if resolved:
            return resolved
    except Exception:  # noqa: BLE001 — the catalogue must never break chat
        pass
    return (ROUTER_BASE + "/v1/chat/completions",
            {"Content-Type": "application/json"}, model or "default")


# JAG-111: bound a single completion and cut a degenerate repetition loop, so a
# model stuck repeating itself cannot hang a run (ROUTER_IDLE_TIMEOUT only covers
# *silence*, not a continuous token stream).
# JAG-305: the llama.cpp router defaults to a 4096-token completion when the
# request omits `max_tokens`. A reasoning model spends most of that budget on its
# (hidden) thinking, so a long deliverable — a coordinator's synthesis, a big
# schema — was silently TRUNCATED mid-answer (observed on J2: completion_tokens
# pinned at 4096, think_chars 12k, answer cut mid-table). Send a generous, still
# bounded, cap by default so the model can finish; override with the env var
# (0 = omit and let the router decide, the old behaviour).
# 2026-11-05: config, not literals (`config/tools.yaml` -> `limits:`); `0` in
# `max_tokens` still means "omit it and let the router decide".
MAX_TOKENS = ctx_limits.limit("max_tokens")
REPEAT_GUARD = ctx_limits.limitb("repeat_guard_enabled")
_REPEAT_MIN_PERIOD = ctx_limits.limit("repeat_min_period")
_REPEAT_MAX_PERIOD = ctx_limits.limit("repeat_max_period")
_REPEAT_LIMIT = ctx_limits.limit("repeat_limit")


class _RepetitionGuard:
    """Detect a degenerate repetition loop in a streamed reply.

    Streaming chunks are tiny, so we watch the accumulated text: if the last
    `p*limit` characters are exactly `limit` copies of `text[-p:]` for some period
    `p` in [min_period, max_period], the model is looping and the stream must be
    cut. Blocks with too small an alphabet, or (under 48 chars) without a space,
    are ignored so code/tables/numbers never trip the guard.
    """

    def __init__(self, min_period=_REPEAT_MIN_PERIOD, max_period=_REPEAT_MAX_PERIOD,
                 limit=_REPEAT_LIMIT, max_scan=8000):
        self.min_period = max(4, int(min_period))
        self.max_period = max(self.min_period, int(max_period))
        self.limit = max(2, int(limit))
        self.max_scan = max_scan
        self.text = ""

    def feed(self, piece):
        """Append a streamed chunk; return True when a repetition loop is detected."""
        if not piece:
            return False
        self.text = (self.text + piece)[-self.max_scan:]
        t = self.text
        if len(t) < self.min_period * self.limit:
            return False
        maxp = min(self.max_period, len(t) // self.limit)
        for p in range(self.min_period, maxp + 1):
            blk = t[-p:]
            if len(set(blk.strip())) < 4:
                continue
            if " " not in blk and p < 48:
                continue
            if t[-(p * self.limit):] == blk * self.limit:
                return True
        return False


def reasoning_effort():
    """JAG-281: the OpenAI-compatible `reasoning_effort` to attach, or None.

    OPT-IN via the Thinking-effort setting (data/tools.overlay.yaml): when it is
    disabled or unset this returns None, so the request body stays byte-identical
    to before and plain/local models that reject the field are never affected.

    RH-16: "off" means the PROVIDER's default, and that default is not the deepest
    shape — measured 2026-11-03, `z-ai/glm-5.3-flash` thought 422-618 tokens with no
    field against 2510-4855 with `effort: max`. Use `max`/`xhigh` for depth.
    """
    try:
        from longrun.tools import registry as _reg
        r = _reg.load_config().get("reasoning") or {}
        if r.get("enabled"):
            eff = str(r.get("effort") or "").strip().lower()
            if eff in _LEVELS:
                return eff
    except Exception:  # noqa: BLE001
        pass
    return None


#: The reasoning LEVELS, lowest first. An EMPTY effort means "leave the provider alone"
#: (the shipped default); `none` is an EXPLICIT request to stop thinking.
#: RH-16: `max` is a level of its own — OpenRouter and z.ai both accept it, and it is
#: the DEEPEST shape measured (see `_LEVEL_BUDGET`). Without it the top of the scale was
#: unreachable, which is how "send nothing" came to look deeper than any level.
_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

#: What a level asks for, in thinking TOKENS, for the providers that take a NUMBER
#: instead of a level name. The numbers are far apart on purpose: Anthropic's floor is
#: 1024 and OpenRouter's ceiling 32000, so `high` asks for most of what the provider can
#: give — a level must be a FLOOR, never a cap (measured 2026-11-01: a flat
#: `reasoning_effort: high` gave a z.ai model 107 reasoning tokens against 1419 for the
#: provider default, i.e. the "level" was silently CAPPING the thinking).
_LEVEL_BUDGET = {"minimal": 1024, "low": 4096, "medium": 12000,
                 "high": 24000, "xhigh": 32000, "max": 32000}

#: RH-15: the dict above is only the CODE DEFAULT. Every thinking LIMIT is
#: overridable from `config/tools.yaml` → `reasoning:`, through the same
#: DEFAULTS <- file <- overlay chain as every other block in that file, so raising
#: a ceiling never means editing Python:
#:   budgets: {minimal: …, low: …, medium: …, high: …, xhigh: …}
#:   budget_floor / budget_ceiling / budget_reserve
#:   max_tokens: the answer+thinking envelope of ONE completion
#: (A level with no entry in either table degrades to the effort NAME, which is
#: what a provider that takes no number accepts anyway.)
_BUDGET_DEFAULTS = {"floor": 1024, "ceiling": 32000, "reserve": 1024}


def _reasoning_cfg():
    """The live `reasoning` block from the merged config (never raises)."""
    try:
        from longrun.tools import registry as _reg
        return _reg.load_config().get("reasoning") or {}
    except Exception:  # noqa: BLE001 — a missing config is just the defaults
        return {}


def _level_budget(cfg, eff):
    """Thinking TOKENS for a level: the config's table first, the code default second."""
    table = (cfg or {}).get("budgets")
    if not isinstance(table, dict):
        table = {}
    try:
        v = table.get(eff)
        if v is None:
            v = _LEVEL_BUDGET.get(eff)
        return int(v or 0)
    except Exception:  # noqa: BLE001
        return 0


def _budget_limits(cfg):
    """(floor, ceiling, reserve) for the thinking budget, from the config."""
    c = cfg or {}

    def _num(key, default):
        try:
            return int(c.get(key) or default)
        except Exception:  # noqa: BLE001
            return default

    return (_num("budget_floor", _BUDGET_DEFAULTS["floor"]),
            _num("budget_ceiling", _BUDGET_DEFAULTS["ceiling"]),
            _num("budget_reserve", _BUDGET_DEFAULTS["reserve"]))


def completion_max_tokens():
    """The completion envelope: `reasoning.max_tokens`, else the env/default cap.

    A thinking budget is clamped strictly BELOW this, so a small envelope silently
    caps the thinking; that is why it is a config value and not a constant.
    """
    try:
        v = _reasoning_cfg().get("max_tokens")
        if v:
            return int(v)
    except Exception:  # noqa: BLE001
        pass
    return MAX_TOKENS

#: The provider DIALECTS for the reasoning parameter, named exactly as openclaw names
#: them (`MODEL_DATA_THINKING_FORMATS`), so the two harnesses speak one language. Each
#: line cites the vendor documentation it comes from (read 2026-11-01):
#:
#:   openai             `reasoning_effort: "<level>"`                  (OpenAI chat API)
#:   openrouter         `reasoning: {effort|max_tokens}`               (openrouter.ai/docs/use-cases/reasoning-tokens)
#:   zai                `thinking: {type}` + `reasoning_effort`        (docs.z.ai/guides/capabilities/thinking)
#:   deepseek           `thinking: {type}` + `reasoning_effort`        (api-docs.deepseek.com)
#:   qwen               `enable_thinking` + `thinking_budget`          (alibabacloud.com/help/en/model-studio/deep-thinking)
#:   qwen-chat-template `chat_template_kwargs`                         (vLLM)
#:   together           `reasoning: {enabled}` + `reasoning_effort`    (Together)
#:   llamacpp           `chat_template_kwargs` (+ budget)              (llama.cpp server b10999)
#:
#: Two rules that took a measurement each to learn:
#:   * z.ai's documented effort scale is `max` > `high` > `low` and `max` is the
#:     DEFAULT, so `high` never raises the depth — it lowers it. `high`/`xhigh` are
#:     therefore mapped to `max`; the switch can only stop suppressing, not add.
#:   * the flat `reasoning_effort` is NOT a llama.cpp sampling parameter: it is dropped
#:     silently, so a local model ignored it completely. The template reads
#:     `chat_template_kwargs`, and there `reasoning_effort: "none"` is the one value that
#:     measurably changes anything (reasoning 0 chars vs ~800 default).
REASONING_FORMATS = ("auto", "openai", "openrouter", "deepseek", "together",
                     "zai", "qwen", "qwen-chat-template", "llamacpp", "anthropic")

#: The level names a provider understands, unchanged. RH-16: `xhigh` used to be sent
#: as `high`, but OpenRouter documents xhigh as its own level ("same allocation as max,
#: ~95% of max_tokens"), so translating it down was a silent downgrade on every
#: provider that DOES accept it. A name is only replaced when the provider's scale has
#: no such level — that is `_ZAI_EFFORT`, below.
_EFFORT_WORD = {"minimal": "minimal", "low": "low", "medium": "medium",
                "high": "high", "xhigh": "xhigh", "max": "max"}
#: z.ai's own scale: max (default, deepest) / high / low. Anything at or above `high`
#: must become `max`, or the setting would think LESS than the default it replaces.
_ZAI_EFFORT = {"minimal": "low", "low": "low", "medium": "high",
               "high": "max", "xhigh": "max", "max": "max"}


def _is_zai_family(model_id):
    """True for the GLM / z.ai family, whatever API it is reached through."""
    m = str(model_id or "").lower()
    return "z-ai/" in m or "/glm" in m or m.startswith("glm") or "zhipu" in m


def _provider_of(model_id):
    """The provider entry a model ref belongs to, or None (never raises).

    Dialect detection needs the provider, not just the model id: the SAME
    `z-ai/glm-5.3-flash` must speak OpenRouter's dialect when it is called through
    OpenRouter and z.ai's own dialect only on a direct z.ai endpoint.
    """
    try:
        if not model_id:
            return None
        from longrun.model import providers
        hit = providers.resolve(str(model_id))
        return hit[0] if hit else None
    except Exception:  # noqa: BLE001
        return None


def _reasoning_format(cfg, model_id):
    """The dialect to use: configured, else the PROVIDER's kind, else the model family."""
    fmt = str((cfg or {}).get("format") or "auto").strip().lower()
    if fmt in REASONING_FORMATS and fmt != "auto":
        return fmt
    p = _provider_of(model_id)
    if p is not None:
        kind = str(p.get("kind") or "").strip().lower()
        if kind == "openrouter":
            return "openrouter"
        if kind in ("llamacpp", "llama.cpp"):
            return "llamacpp"
        if kind == "deepseek":
            return "deepseek"
        if kind == "anthropic":
            # Its OpenAI-compat layer lists `reasoning_effort` as IGNORED and takes only its
            # own `thinking` block (platform.claude.com/docs/en/api/openai-sdk, read
            # 2026-11-01) — the flat field is a silent no-op here.
            return "anthropic"
        if kind in ("openai", "gemini", "google"):
            # A LOCAL OpenAI-compatible server (vLLM) ignores the flat field for the same
            # reason llama.cpp does: the chat TEMPLATE decides, not the sampler.
            return "qwen-chat-template" if p.get("local") else "openai"
    m = str(model_id or "").lower()
    if _is_zai_family(m):
        return "zai"
    if "deepseek" in m:
        return "deepseek"
    if "qwen" in m:
        return "qwen"
    return "openai"


def _fit_budget(tokens, max_tokens=None, floor=1024, ceiling=32000, reserve=1024):
    """The thinking budget that fits inside the answer budget; 0 when nothing fits.

    OpenRouter/Anthropic reject a reasoning budget that is not strictly BELOW
    `max_tokens`, cap the value at 32000 and floor it at 1024 — a caller that returns 0
    must fall back to an effort name instead of sending an impossible number.

    RH-15: floor / ceiling / reserve are the DEFAULTS; the request path passes the
    values from `config/tools.yaml` (`reasoning.budget_*`), so the clamp is tunable.
    """
    t = int(tokens or 0)
    if t <= 0:
        return 0
    floor = max(1, int(floor or 1024))
    t = min(t, int(ceiling or 32000))
    if max_tokens:
        room = int(max_tokens) - int(reserve or 1024)
        if room < floor:
            return 0
        t = min(t, room)
    return max(floor, t)


def _anthropic_adaptive(model_id):
    """True when the Claude model takes adaptive thinking (4.6+ / 5+ families).

    Parses `claude-<family>-<major>-<minor>` (also `claude-<major>-<minor>`);
    unknown ids default to adaptive — every current catalogue model
    (Fable 5.x, Opus 4.8, Sonnet 5) is 4.6+, and budget_tokens 400s there.
    """
    import re as _re
    m = str(model_id or "").lower()
    mm = _re.search(r"claude-(?:opus|sonnet|haiku|fable)?-?(\d+)(?:[-.](\d+))?", m)
    if not mm:
        return True
    major = int(mm.group(1))
    minor = int(mm.group(2) or 0)
    return major > 4 or (major == 4 and minor >= 6)


def reasoning_fields(model_id, cfg=None, max_tokens=None):
    """The reasoning fields to merge into the body for `model_id` (never raises).

    `cfg` is the `reasoning` block; when None it is read from the live config, which is
    what the request path does. Passing it explicitly is what makes the mapping testable.
    `max_tokens` is the answer budget of the SAME body, needed because a thinking budget
    must stay strictly below it (OpenRouter/Anthropic rule).
    """
    try:
        if cfg is None:
            # The request path: `reasoning_effort()` stays the ONE authority on "is it on
            # and at what level", so a single toggle keeps deciding for every dialect.
            eff = reasoning_effort() or ""
            if not eff:
                return {}
            from longrun.tools import registry as _reg
            r = _reg.load_config().get("reasoning") or {}
        else:
            r = cfg or {}
            if not r.get("enabled"):
                return {}
            eff = str(r.get("effort") or "").strip().lower()
            if eff not in _LEVELS:
                return {}   # no level chosen: leave the provider's own default alone
        fmt = _reasoning_format(r, model_id)
        on = eff != "none"
        # RH-15: the level→tokens table and the clamp are CONFIG values
        # (`reasoning.budgets` / `reasoning.budget_*`), with the code dict as the
        # default when a caller passes a bare {enabled, effort, format}.
        _floor, _ceiling, _reserve = _budget_limits(r)
        budget = _fit_budget(_level_budget(r, eff), max_tokens,
                             _floor, _ceiling, _reserve)
        word = _EFFORT_WORD.get(eff, "")
        if fmt == "openrouter":
            # RH-16 (measured with curl on 2026-11-03, question `7^2026 mod 1000`,
            # max_tokens 32000, reasoning tokens from `usage`):
            #   z-ai/glm-5.3-flash   no field 422-618 | effort:high 392-533
            #                        effort:max 2510-4855 | reasoning.max_tokens=24000 149-315
            #   google/gemini-2.5-flash  no field **0** | effort:max 6122 | max_tokens 3119
            #   deepseek/deepseek-v4.1-flash  effort:max 3043 | max_tokens 3644
            # Two facts follow. (1) Sending a level does NOT cap the thinking — the old
            # reading compared `high` (a level BELOW z.ai's `max` default) with "send
            # nothing"; `effort: max` is 5-10x the no-field reply. (2) `reasoning.
            # max_tokens` is the WEAKER shape on a model that does not declare
            # `supports_max_tokens` (GLM: 315 against 4855), because OpenRouter then
            # converts the number into an EFFORT through its percentages
            # (openrouter.ai/docs/guides/best-practices/reasoning-tokens). So this
            # dialect always sends `effort`, and never a token number, whatever the
            # model: a model that only takes a budget gets it derived from the level.
            if not on:
                # A thinking-ONLY model answers 400 ("Reasoning is mandatory for this
                # endpoint and cannot be disabled") — sending nothing is the only request
                # it accepts, and a 400 + retry would cost a round every turn.
                return {} if _is_zai_family(model_id) else {"reasoning": {"enabled": False}}
            if _is_zai_family(model_id):
                # The GLM scale is max/high/low (the models endpoint: `supported_efforts:
                # ["max","high","low"], default_effort: "max"`), so the short names above
                # it collapse onto max.
                return {"reasoning": {"effort": _ZAI_EFFORT.get(eff, "max")}}
            return {"reasoning": {"effort": word or eff or "max"}}
        if fmt == "zai":
            if not on:
                return {"thinking": {"type": "disabled"}}
            return {"thinking": {"type": "enabled"},
                    "reasoning_effort": _ZAI_EFFORT.get(eff, "max")}
        if fmt == "qwen":
            if not on:
                return {"enable_thinking": False}
            out = {"enable_thinking": True}
            if budget:
                out["thinking_budget"] = budget
            return out
        if fmt in ("qwen-chat-template", "llamacpp"):
            # The template — not llama.cpp's sampler — reads these, which is why the flat
            # field never worked locally. `reasoning_effort: "none"` is the ONE value that
            # measurably stops a local model from thinking.
            kw = {"enable_thinking": on, "reasoning_effort": (word or "high") if on else "none"}
            return {"chat_template_kwargs": kw}
        if fmt == "anthropic":
            # Claude 4.6+ (claude-api skill, model-migration): manual extended
            # thinking (`budget_tokens`) is deprecated on 4.6 and 400s on
            # Opus 4.7+/Fable 5/Sonnet 5/Haiku 5.5 — use adaptive thinking and
            # steer depth with output_config.effort. Pre-4.6 models (e.g.
            # Haiku 4.5) still take the fitted budget_tokens block.
            # OFF: omit `thinking` entirely — {"type": "disabled"} 400s on
            # always-on models (Opus 5.5+, Sonnet 5.5+, Fable 5) and omitting
            # is accepted everywhere (no thinking on 4.7/4.8, adaptive on 5+).
            if not on:
                return {}
            if _anthropic_adaptive(model_id):
                _eff = word or eff or "high"
                if _eff == "minimal":
                    _eff = "low"
                return {"thinking": {"type": "adaptive"},
                        "output_config": {"effort": _eff}}
            return {"thinking": {"type": "enabled", "budget_tokens": budget or 1024}}
        if fmt == "deepseek":
            if not on:
                return {"thinking": {"type": "disabled"}}
            return {"thinking": {"type": "enabled"}, "reasoning_effort": word or "high"}
        if fmt == "together":
            out = {"reasoning": {"enabled": on}}
            if on:
                out["reasoning_effort"] = word or "high"
            return out
        return {"reasoning_effort": "none" if not on else (word or eff or "high")}
    except Exception:  # noqa: BLE001
        return {}


def is_reasoning_rejection(err):
    """True when a provider rejected the request BECAUSE OF a reasoning field.

    JAG-422: a non-thinking model may answer 400/404/422 naming the unsupported
    field. Detect that so `router_stream` can retry once WITHOUT the field.
    """
    code = getattr(err, "code", None)
    if code not in (400, 404, 422):
        return False
    try:
        body = err.read().decode("utf-8", "replace").lower()
    except Exception:  # noqa: BLE001
        body = ""
    if not body:
        body = str(err).lower()
    return "reasoning" in body or "effort" in body


def _replays_reasoning_content(model_id):
    """True when the provider DEMANDS `reasoning_content` on replayed assistant turns.

    DeepSeek's thinking mode (direct api.deepseek.com) answers 400
    "The `reasoning_content` in the thinking mode must be passed back to the API"
    as soon as a request carries native `tools` and ANY assistant message in the
    history lacks that field. Measured 2026-12-04 on `deepseek:deepseek-flash`:
    the same two-turn history is 200 with no `tools` and 400 with them, and 200
    again once every assistant turn carries the field (stored chain of thought,
    or "" when the harness never kept it). Only the DIRECT provider enforces it;
    an OpenRouter-hosted deepseek model keeps its own transport.
    """
    p = _provider_of(model_id)
    if p is not None:
        return str(p.get("kind") or "").strip().lower() == "deepseek"
    return str(model_id or "").strip().lower().startswith("deepseek:")


def completion_body(model_id, messages, stream, max_tokens=None, no_reasoning=False,
                     temperature=None, seed=None, tools=None):
    """Single place that builds the OpenAI-compatible request body (JAG-111).
    JAG-403: `no_reasoning=True` omits the reasoning fields (retry path for a
    model that rejects them).
    B-5: `temperature`/`seed` override the fixed 0.7 for THIS call only, so a
    best-of-N fan-out can ask for candidates that actually differ.
    2026-12-02: `tools` (OpenAI function schemas) is added ONLY when supplied, so
    the text-only callers' body is byte-identical to before."""
    # JAG-167: strip harness-only metadata (e.g. the per-message `node` used to
    # rebuild the in-chat tree) so ONLY wire-valid fields reach the provider.
    clean = []
    _replay_rc = _replays_reasoning_content(model_id)
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        _c = m.get("content", "")
        # 2026-11-29: NEVER re-send the model its OWN native tool-call markup. The
        # assistant's markup turns are stored in the transcript and, with compaction
        # dropping nothing under budget, every turn re-fed them — re-priming the model
        # to emit the same unparseable markup (measured on session `telegram`:
        # 135/253 model-facing messages carried the marker and the retry storm never
        # converged). Redact ONLY assistant content: a `user` message can be a tool
        # OBSERVATION — a file dump that legitimately CONTAINS markup (e.g. reading a
        # file that documents it) — and must reach the model verbatim.
        if m.get("role") == "assistant" and isinstance(_c, str):
            _c = redact_dsml(_c)
        cm = {"role": m.get("role", "user"), "content": _c}
        if m.get("name"):
            cm["name"] = m["name"]
        # DeepSeek thinking mode: with native `tools` in the body it REFUSES a
        # history whose assistant turns lack `reasoning_content` (400, measured
        # 2026-12-04). Replay the stored chain of thought verbatim — "" when the
        # turn never kept one — so the model call can continue instead of falling
        # back to another provider.
        if _replay_rc and cm["role"] == "assistant":
            _rc = m.get("reasoning_content")
            if _rc is None:
                _rc = m.get("reasoning")
            cm["reasoning_content"] = _rc if isinstance(_rc, str) else ""
        clean.append(cm)
    body = {"model": model_id, "messages": clean, "stream": bool(stream),
            "temperature": 0.7 if temperature is None else float(temperature)}
    if seed is not None:
        body["seed"] = int(seed)
    # 2026-12-02: NATIVE tool calling. When the caller supplies OpenAI-style
    # `tools`, the provider returns a STRUCTURED `tool_calls` reply instead of the
    # model writing the call as prose — the root fix for "a tool call leaks into
    # the chat" (the model drifted the JSON/markup and the harness could not parse
    # it). `tool_choice: auto` still lets the model answer in plain text when no
    # tool is needed. Absent `tools`, this block adds nothing.
    if tools:
        # 2027-01-01: the wire list must NEVER carry two functions with the
        # same name — providers reject the whole request ("Tool names must
        # be unique", DeepSeek 400, session `architect`). The registry list
        # dedupes by wire name, but the per-turn schema offer appended
        # without checking the names already in the list. Dedupe HERE, at
        # the one body builder every provider call passes through, keep-first.
        _seen_names = set()
        _uniq_tools = []
        for _t in tools:
            _n = (_t.get("function") or {}).get("name") if isinstance(_t, dict) else None
            if _n is not None:
                if _n in _seen_names:
                    continue
                _seen_names.add(_n)
            _uniq_tools.append(_t)
        body["tools"] = _uniq_tools
        body["tool_choice"] = "auto"
    if stream:
        body["stream_options"] = {"include_usage": True}
    if max_tokens:
        body["max_tokens"] = int(max_tokens)
    if not no_reasoning:
        body.update(reasoning_fields(model_id, max_tokens=max_tokens))
    return body


# JAG-217: a provider whose host is UNREACHABLE must fail fast. A blackholed
# host (e.g. an offline Tailscale peer such as the `win:` provider) made
# urlopen block for the whole OS connect timeout before the fallback chain moved
# on — measured 140s for one chat turn, which looked exactly like a hang. A short
# TCP connect probe turns that into an immediate, clean failure so failover is
# near-instant (the chain's next model answers right away).
CONNECT_TIMEOUT = ctx_limits.limitf("connect_timeout_secs")


def _reachable(url, timeout=None):
    """True if the endpoint's host:port accepts a TCP connection quickly."""
    try:
        from urllib.parse import urlsplit
        u = urlsplit(url)
        host = u.hostname
        if not host:
            return True
        port = u.port or (443 if u.scheme == "https" else 80)
        sock = socket.create_connection((host, port),
                                        timeout=timeout or CONNECT_TIMEOUT)
        sock.close()
        return True
    except OSError:
        return False


def _reasoning_delta_text(delta):
    """The reasoning text in one streamed delta, across every provider dialect.

    2026-12-14 (operator: "thought disappeared"): llama.cpp / vLLM use
    `reasoning_content`, OpenRouter uses `reasoning` — but a structured
    `reasoning_details` array (OpenRouter's documented shape for reasoning
    models such as meta/muse-ember) carried the whole chain of thought while
    the two flat fields stayed empty, so the live Thought row never appeared.
    Each detail entry may carry `text`, `summary` or `content`.
    """
    if not isinstance(delta, dict):
        return ""
    rc = delta.get("reasoning_content") or delta.get("reasoning") or ""
    if isinstance(rc, str) and rc:
        return rc
    details = delta.get("reasoning_details") or []
    if isinstance(details, list):
        parts = []
        for d in details:
            if not isinstance(d, dict):
                continue
            for k in ("text", "summary", "content"):
                v = d.get(k)
                if isinstance(v, str) and v:
                    parts.append(v)
                    break
        if parts:
            return "".join(parts)
    return ""


def _acc_tool_calls(acc, frags):
    """Accumulate streamed `delta.tool_calls` fragments into `acc` (index -> call).

    2026-12-02: the OpenAI streaming contract delivers a tool call in PIECES — the
    `index` identifies the call, `function.name` arrives once and
    `function.arguments` is a JSON string split across many chunks. Reassembling by
    index is what turns the fragments back into one whole call.

    2026-12-08 (measured: `python.run args {}` cards, 41 of them native-shaped): the
    accumulator used to LOSE a call's arguments in two ways, and both surfaced as
    "the model sent no arguments" — a schema rejection the model could not explain:

      * a fragment with NO `index` started a NEW slot (`len(acc)`), so the name and
        its arguments landed in different slots and the argument-only slot was
        dropped as nameless -> the tool ran with `{}`;
      * `arguments` sent as an OBJECT was `str()`-ed into a Python repr (single
        quotes), which `json.loads` rejects -> `{}`.

    A missing `index` means ONE call is in flight (the OpenAI spec indexes parallel
    calls), so the fragment belongs to the slot already open; and a non-string
    `arguments` is serialised as real JSON.
    """
    for fr in frags or []:
        if not isinstance(fr, dict):
            continue
        idx = fr.get("index")
        if idx is None:
            idx = next(reversed(acc)) if acc else 0
        slot = acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
        if fr.get("id"):
            slot["id"] = fr["id"]
        fn = fr.get("function") or {}
        if isinstance(fn, dict):
            if fn.get("name"):
                slot["name"] = fn["name"]
            if fn.get("arguments"):
                a = fn["arguments"]
                if not isinstance(a, str):
                    try:
                        a = json.dumps(a, ensure_ascii=False)
                    except Exception:  # noqa: BLE001 — keep the repr, never drop it
                        a = str(a)
                slot["arguments"] += a


def _native_calls_action(calls):
    """A native `tool_calls` reply as the harness action TEXT the loop already runs.

    ONE call -> `{"action":"tool","tool":<name>,"args":{…}}`; two or more ->
    `{"action":"batch","calls":[…]}`. Either shape round-trips through the agent
    loop's own `extract_action` / `normalize_action`, so NO loop change is needed:
    the tool lane executes it exactly as if the model had written the JSON itself.
    An empty/malformed call yields "" (nothing is synthesised).

    2026-12-08: a NON-empty `arguments` blob that does not parse is NOT the same as
    "no arguments" — it is a malformed/truncated call, and it used to become `{}`
    silently, so the schema rejection blamed the model for sending nothing. The
    blob is carried as `args_error` (kept by `normalize_action`) so the loop's
    empty-call gate can tell the model exactly that.
    """
    acts = []
    for k in sorted(calls):
        c = calls[k] or {}
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        # 2026-12-02: the wire name replaces `.` with `__` (providers require
        # `^[a-zA-Z0-9_-]+$`); decode it back to the canonical dotted tool name so
        # the tool lane dispatches the REAL tool. An unknown name is left unchanged.
        try:
            from longrun.tools import registry as _reg
            name = _reg.canonical_tool_name(name)
        except Exception:  # noqa: BLE001 — a registry hiccup must not drop the call
            pass
        raw = c.get("arguments")
        args_error = ""
        if isinstance(raw, str):
            try:
                args = json.loads(raw) if raw.strip() else {}
            except Exception:  # noqa: BLE001 — keep the evidence, do not say "empty"
                args = {}
                args_error = raw.strip()[:400]
        else:
            args = raw or {}
        if not isinstance(args, dict):
            args = {"value": args}
        # 2026-12-11 (session `architect`): keep the ORIGIN of the call. A provider
        # delivers a NATIVE call with NO schema-bearing payload when the function was
        # never in the request's `tools=` list (measured: muse-spark called
        # `git.note_add` — outside the 23-schema native cap — eight times with `{}`,
        # while the advertised `self.tools` carried its arguments in the same turn).
        # The chat loop reads `_native` to re-offer that schema instead of only
        # repeating "supply the payload", which the model cannot do natively.
        act = {"action": "tool", "tool": name, "args": args, "_native": True}
        # 2026-12-28 (frontier sweep): keep the provider's call id. OpenAI
        # Agents SDK 0.27 carries call IDs into tracing/realtime events so
        # concurrent calls join start-to-result; the accumulator already
        # captured `id` — dropping it here left only the local event id.
        if c.get("id"):
            act["_call_id"] = str(c["id"])[:128]
        if args_error:
            act["args_error"] = args_error
        acts.append(act)
    if not acts:
        return ""
    if len(acts) == 1:
        return json.dumps(acts[0], ensure_ascii=False)
    return json.dumps({"action": "batch", "calls": acts}, ensure_ascii=False)


def _flush_native_calls(answer, calls):
    """Append the synthesised action for a native reply, exactly once (drain `calls`)."""
    if not calls:
        return
    text = _native_calls_action(calls)
    calls.clear()
    if text:
        answer.append("\n" + text)


def router_stream(messages, model, on_delta, timeout=300, usage=None, guard=None,
                   cancel=None, no_reasoning=False, max_tokens=None,
                   temperature=None, seed=None, tools=None):
    """POST /chat/completions with stream=true; feed deltas to on_delta.

    on_delta(channel, text) with channel in {think, answer}. Returns the
    full (answer, think) pair. Falls back to a non-streaming call.

    JAG-86: when `usage` (a dict) is passed we ask the OpenAI-compatible server
    for its real token accounting (`stream_options.include_usage`) and copy the
    final `usage` object into it — so the ctx meter can show the model's own
    prompt_tokens instead of the ~4-chars/token proxy.

    JAG-403: `no_reasoning=True` omits `reasoning_effort` from the body (retry
    path when a non-thinking model rejects the field).

    JAG-431r: `max_tokens` overrides the global `MAX_TOKENS` for THIS call only,
    so the summarizer can ask the router for a tight token budget (~200) and the
    chat path can keep the wide 16k budget. None falls back to MAX_TOKENS.
    """
    # OFFLINE (20270101-1508): under `LONGRUN_OFFLINE=1` with no declared double
    # this REFUSES (no socket, no model). The check sits ABOVE both the
    # streaming request and the non-streaming fallback below, so neither path
    # can be reached offline; the tagged error is a fatal one (classify_retry
    # returns 0 retries), never a provider failure to walk the chain for.
    if _offline():
        raise OfflineModelCall(
            "offline: no model call — `router_stream` refuses while "
            "LONGRUN_OFFLINE=1 and no stubbed_network() double is declared")
    url, headers, model_id = chat_endpoint(model)
    # JAG-217: fail fast on an UNREACHABLE provider, BEFORE the blocking open, so
    # neither the streaming attempt nor the non-streaming fallback (inside the
    # `except` below) can hang on a blackholed host; the caller moves on at once.
    if not _reachable(url):
        # 2026-12-20: tag the PROBE failure. This error is a pre-flight
        # guess (no request was sent), and `stream_with_fallback` must not
        # let it outrank a REAL provider answer from another candidate —
        # measured live that night: DeepSeek's probe URLError, raised last,
        # masked OpenRouter's HTTP 403 "Key limit exceeded" and every
        # resumed turn died mislabelled `provider.unreachable`.
        _probe_err = urllib.error.URLError("provider unreachable: %s" % url)
        _probe_err.probe_unreachable = True
        raise _probe_err
    body = json.dumps(completion_body(model_id, messages, True,
                                       max_tokens or completion_max_tokens() or None,
                                       no_reasoning=no_reasoning,
                                       temperature=temperature,
                                       seed=seed, tools=tools)).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers)
    answer, think = [], []
    # 2026-12-02: native `tool_calls` accumulated by `index` (see `_acc_tool_calls`)
    # and synthesised into the action text on the way out — never streamed to the UI.
    tool_calls = {}
    rg = _RepetitionGuard() if (guard if guard is not None else REPEAT_GUARD) else None
    try:
        with _open_with_retry(req, timeout, model=model, cancel=cancel) as resp:
            if ROUTER_IDLE_TIMEOUT > 0:
                # v0.6.1 (JAG-48): mid-stream silence must not hang the run.
                _set_read_idle(resp, ROUTER_IDLE_TIMEOUT)
            # JAG-197: poll in short slices so `cancel` (the Stop button) is
            # honoured even while the router is SILENT. Before this, cancel was
            # only checked when a new line arrived, so during a long silent gap
            # (model "thinking", or a busy single-slot router) Stop did nothing
            # until ROUTER_IDLE_TIMEOUT elapsed — the turn hung and starved every
            # later request on a shared router.
            _poll = 0.5 if ROUTER_IDLE_TIMEOUT > 0 else None
            try:
                _sock = resp.fp.raw._sock
            except Exception:  # noqa: BLE001
                _sock = None
            _last = time.time()
            while True:
                if cancel is not None and cancel():
                    # JAG-129D: Stop kills the in-flight generation (closing the
                    # socket at the end of the `with` block interrupts the router-side inference).
                    break
                if _sock is not None:
                    try:
                        _r, _, _ = select.select([_sock], [], [], _poll)
                    except Exception:  # noqa: BLE001
                        _r = [True]
                    if not _r:
                        if ROUTER_IDLE_TIMEOUT > 0 and \
                                (time.time() - _last) >= ROUTER_IDLE_TIMEOUT:
                            raise socket.timeout("router idle")
                        continue
                raw = resp.readline()
                if not raw:
                    break
                _last = time.time()
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if usage is not None and isinstance(chunk.get("usage"), dict):
                    usage.update(chunk["usage"])
                    # 2026-11-16: the finish reason is what tells "the model was cut
                    # by the token envelope" apart from "the model wrote reasoning and
                    # stopped". Both look like an empty answer to the caller, and the
                    # operator asked for a DIFFERENT harness message per failure mode.
                    _details = chunk["usage"].get("completion_tokens_details") or {}
                    if _details.get("reasoning_tokens") is not None:
                        usage["reasoning_tokens"] = _details["reasoning_tokens"]
                _choices = chunk.get("choices") or []
                if usage is not None and _choices and _choices[0].get("finish_reason"):
                    usage["finish_reason"] = _choices[0]["finish_reason"]
                delta = ((chunk.get("choices") or [{}])[0].get("delta")) or {}
                # 2026-12-02: a NATIVE tool call rides the delta (never the content);
                # reassemble the fragments so the action can be synthesised on exit.
                if delta.get("tool_calls"):
                    _acc_tool_calls(tool_calls, delta["tool_calls"])
                # JAG-383: the reasoning delta has NO single name across providers —
                # llama.cpp / vLLM (OpenAI-compat) use `reasoning_content`, OpenRouter
                # uses `reasoning` (+ a structured `reasoning_details`). Reading only
                # `reasoning_content` silently DROPPED every OpenRouter model's chain of
                # thought (e.g. deepseek-v4.1-flash), so the live CoT drawer and the
                # persisted `reasoning` stayed empty ("I can't see thoughts").
                # Both flat names stay the primary read (pinned by 28c30f3a8428);
                # the helper adds the structured `reasoning_details` array.
                rc = delta.get("reasoning_content") or delta.get("reasoning") or _reasoning_delta_text(delta)
                c = delta.get("content")
                piece = (rc or "") + (c or "")
                if rg is not None and piece and rg.feed(piece):
                    # Round 101: the caller must be able to TELL that this reply was
                    # cut — a truncated answer returned as a normal one is a lie
                    # about completeness (13 events in 24 h, 2026-11-18).
                    if usage is not None:
                        usage["finish_reason"] = "repetition"
                    publish("model.runaway", model=model_id, chars=len(rg.text))
                    break
                if rc:
                    think.append(rc)
                    on_delta("think", rc)
                if c:
                    txt = c
                    clean, embedded = strip_think(txt)
                    if embedded:
                        think.append(embedded)
                        on_delta("think", embedded)
                    if clean:
                        answer.append(clean)
                        on_delta("answer", clean)
    except _StopRequested as stop:
        # e64027804e92: Stop fired while OPENING/RETRYING the request — the same
        # contract as the cancel check inside the stream loop: keep the partial
        # answer, NEVER enter the non-streaming fallback (it re-issues the WHOLE
        # generation and ignores Stop).
        _flush_native_calls(answer, tool_calls)
        return "".join(answer), "".join(think)
    except Exception as e:  # noqa: BLE001
        # JAG-422: a model that does not support `reasoning_effort` may answer 400.
        # Retry ONCE with the field OMITTED so thinking-effort can never break a turn.
        # This covers the DIRECT router_stream callers (compaction, planning, lessons)
        # that do NOT pass through stream_with_fallback's own retry loop.
        if not no_reasoning and reasoning_effort() and is_reasoning_rejection(e):
            return router_stream(messages, model, on_delta, timeout, usage, guard,
                                  cancel, no_reasoning=True, temperature=temperature,
                                  seed=seed, tools=tools)
        # JAG-197: an abort must never enter the blocking non-streaming fallback.
        # That fallback re-issues the WHOLE generation, ignores Stop, and can hold
        # the run — and a single-slot router — hostage for the full timeout.
        if cancel is not None and cancel():
            _flush_native_calls(answer, tool_calls)
            return "".join(answer), "".join(think)
        if answer or think:
            _flush_native_calls(answer, tool_calls)
            return "".join(answer), "".join(think)
        # non-streaming fallback
        body = json.dumps(completion_body(model_id, messages, False,
                                           completion_max_tokens() or None,
                                           no_reasoning=no_reasoning,
                                           temperature=temperature,
                                           seed=seed, tools=tools)).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers)
        with _open_with_retry(req, timeout, model=model, cancel=cancel) as resp:
            # The non-streaming fallback: a 429 here is the SAME closed window, so
            # it must be recorded too (I-2 — `_open_with_retry` owns the note).
            data = json.loads(resp.read().decode("utf-8") or "{}")
        if usage is not None and isinstance(data.get("usage"), dict):
            usage.update(data["usage"])
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        # 2026-12-02: the non-streaming reply carries the whole `tool_calls` array.
        if msg.get("tool_calls"):
            _acc_tool_calls(tool_calls, msg["tool_calls"])
        # Both flat names stay the primary read (pinned by 28c30f3a8428);
        # the helper adds the structured `reasoning_details` array.
        rc = msg.get("reasoning_content") or msg.get("reasoning") or _reasoning_delta_text(msg)
        c = msg.get("content") or ""
        if rc:
            # JAG-383: append BEFORE emitting, exactly like the streaming branch — the
            # caller persists the RETURNED think, so emitting without appending streamed
            # the reasoning live but saved `reasoning: null` (thoughts lost on reload).
            think.append(rc)
            on_delta("think", rc)
        clean, embedded = strip_think(c)
        if embedded:
            think.append(embedded)
            on_delta("think", embedded)
        if clean:
            answer.append(clean)
            on_delta("answer", clean)
    _flush_native_calls(answer, tool_calls)
    return "".join(answer), "".join(think)
