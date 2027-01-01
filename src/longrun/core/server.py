#!/usr/bin/env python3
"""Longrun — frontier-style agent harness server for the DGX Spark.

Wraps the local llama-swap router (127.0.0.1:8180) with:
  - streaming chat with Chain-of-Thought timeline
  - model-generated PLAN (strategy steps)
  - TASKS board with remaining bullets
  - a safe agent loop (thought -> action -> observation; no shell)
  - an SSE loopback feed (/api/feed) for WebUI + mobile live views
  - a mobile command API (bind 0.0.0.0 to reach the phone over Tailscale)

Stdlib only. User data lives in the DATA HOME (see ``longrun.util.paths``), never
in the checkout. Optional bearer token auth.
"""

import argparse
import json
import os
import queue
import re
import select
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from longrun import __version__ as _pkg_version  # ONE version: package root
from longrun.core import api_v02  # v0.2 surface: tool registry, approvals, HITL control, MCP
from longrun.tools import approvals
from longrun.util import osutil
from longrun.model import otel_tracing  # v0.4: OpenTelemetry spans + fallback local spans
from longrun.tools import registry
from longrun.model import routing  # v0.3: role-based model selection + fallback chain
from longrun.model import context_limits as ctx_limits  # 2026-11-05: config limits
from longrun.tools import sandbox
from longrun.plan import taskgraph  # v0.6: per-run LLM task graph (write_todos, live, interactive)

# JAG-370: mechanical split of this module. The optional beta hooks, the SSE
# plumbing / think coalescer, and the prose-tolerant text helpers now live in
# bridge / sse / textkit and are re-exported here, so every existing reference
# (`server.sse_pump`, `server.extract_json`, `server.ThinkCoalescer`, ...) keeps
# working unchanged.
from longrun.agent.bridge import orbit_handle, orbit_page
from longrun.core.events import (DB_PATH, EVENTS_KEEP, MAX_FEED_EVENTS, PRUNE_BATCH,
                                 PRUNE_INTERVAL_S, db_lock, db, event_by_id,
                                 events_since, feed_seq, lineage, prune_events, publish,
                                 query_events, start_event_pruning, stop_event_pruning,
                                 set_turn_sink, turn_begin, turn_end, turn_sink)
from longrun.model.keys import ENV_FILE, KNOWN_ENV_KEYS, keys_status, reveal_key, set_key
from longrun.core.sse import (CHAT_THINK_FLUSH_S, CHAT_THINK_LIVE_CAP, ThinkCoalescer,
                  heartbeat_frame, sse_response, sse_pump, sse_tail)
from longrun.util.textkit import extract_json, strip_think
from longrun.util.tracing import (MODEL_PRICES, RunTrace,
                      count_tokens, get_run_trace, runs_summary)
from longrun.util.voice import (SHERPA_TTS_MODEL, WHISPER_BIN, WHISPER_MODEL, voice_status,
                    voice_stt, voice_tts)

from longrun.model.rllm import (ROUTER_BASE, ROUTER_RETRIES, ROUTER_BACKOFF, ROUTER_BACKOFF_MAX,
                                MODEL_LOAD_TIMEOUT, ROUTER_IDLE_TIMEOUT, router_models,
                                CONTEXT_RESERVE, AUTOCOMPACT_PCT, AUTOCOMPACT_TARGET_PCT,
                                COMPACT_FORCE_RATIO, SUMMARIZER_MAX_CHARS, model_context_window,
                                context_budget, default_model, model_loaded,
                                router_ping, ensure_model, measure_llm_latency,
                                selfcheck_payload, MAX_TOKENS, REPEAT_GUARD,
                                reasoning_effort, completion_body, CONNECT_TIMEOUT,
                                router_stream, classify_retry)
from longrun.util.evals import (EVAL_DIR, GOLD_PATH, EVAL_RESULTS_DIR, eval_list_tasks,
                                eval_score, eval_run)
from longrun.util.paths import (DATA_DIR, SESSIONS_DIR, WEBUI_DIR,
                    REPO_ROOT as REPO)
from longrun.memory.stores import (ensure_dirs, store_path, load_plan, save_plan, load_tasks,
                                   save_tasks, valid_sid, load_session, DELETED_SESSIONS,
                                   deleted_lock, persist_tombstones, save_session,
                                   purge_session_artifacts, forget_session_state,
                                   clear_session, list_sessions, ensure_agent,
                                   ensure_session_workspace, backfill_session_workspaces,
                                   backfill_agents, set_session_model, reconcile_agent_models,
                                   chat_workspace, get_or_create_session, fork_session,
                                   card_by_handle, card_index_by_handle, append_message,
                                   persist_tool_card, persist_inject, TOOL_EVENT_MAX,
                                   tool_event, ERROR_PREFIX, session_mark, has_reply_since,
                                   ensure_reply_persisted, reconcile_orphan_turns)

# The optional "Bridge" (former "Orbit") beta hooks moved to `bridge.py` (JAG-370).

# Static assets for the WebUI (vendored editor libs, css, images). Served
# read-only from webui/assets with an extension whitelist so a crafted path can
# never reach outside the assets root.
ASSET_EXTS = {".js", ".mjs", ".css", ".map", ".json", ".svg", ".png", ".jpg",
              ".jpeg", ".webp", ".gif", ".ico", ".woff2"}
ASSET_CTYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".map": "application/json",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

# JAG-377: the router config (ROUTER_BASE / ROUTER_RETRIES / ROUTER_BACKOFF /
# ROUTER_BACKOFF_MAX / MODEL_LOAD_TIMEOUT / ROUTER_IDLE_TIMEOUT) moved to `rllm.py`
# (imported above, so `server.ROUTER_BASE` and friends still resolve).
# JAG-372: MAX_FEED_EVENTS moved to events.py (imported above).
# JAG-208 (v208): cap the request body we buffer (memory-DoS guard). Larger
# bodies are drained, not allocated; the endpoint then sees an empty body.
# 2026-11-05: `config/tools.yaml` -> `limits:` (operator: "no hardcoding").
MAX_BODY_BYTES = ctx_limits.limit("http_max_body_bytes")
# JAG-295-fix: /api/feed must never replay the whole durable log (it can hold
# millions of rows). A live tail only needs the newest window.
FEED_REPLAY_MAX = ctx_limits.limit("feed_replay_max")
STORE_LOCK = threading.RLock()

# One truth: the package root owns the version, the API/self reports read this.
VERSION = _pkg_version
# JAG-377: ROUTER_RETRIES / ROUTER_BACKOFF / ROUTER_BACKOFF_MAX / MODEL_LOAD_TIMEOUT
# moved to `rllm.py` (imported above).

# SSE termination (v0.6.1, JAG-48). A chat stream must end — and the socket must
# close — shortly after its terminal `done`; it must never outlive it.
#   ROUTER_IDLE_TIMEOUT: max silence tolerated from the router mid-stream (now in
#                        `rllm.py`, imported above).
#   CHAT_STREAM_IDLE:    max silence on a chat SSE stream before the server
#                        finishes the stream itself (error + done) and closes.
CHAT_STREAM_IDLE = ctx_limits.limitf("chat_stream_idle_secs")
# JAG-370: the think-coalescing constants + ThinkCoalescer moved to `sse.py`
# (imported above, so `server.CHAT_THINK_FLUSH_S` and friends still resolve).

# JAG-372: the durable event log (sqlite) moved to `events.py` (imported above).


# JAG-372: the live SSE feed, publish(), turn locks and event queries moved to
# `events.py` (imported above).


# JAG-376: moved to `stores.py` (imported above).


# JAG-376: moved to `rllm.py` (imported above).


# ----------------------------------------------------- tracing / cost ----


def _short_err_text(err, limit=120):
    """A truncated, credential-scrubbed snippet of the provider's own message.

    The class + status alone hid the actionable text (live 2026-12-03: every
    OpenRouter call returned 403 and the fix — "Key limit exceeded (total limit)"
    — was in the JSON body, not in `str(err)`). The snippet is scrubbed of the
    operator's known secret VALUES and of URL userinfo before it leaves (a
    provider body can echo a key); an empty body yields nothing.
    """
    try:
        text = ""
        _read = getattr(err, "read", None)
        if callable(_read):
            try:
                raw = _read()
                # 2026-12-09 (measured: a 403 "Key limit exceeded (total limit)"
                # was reported as "not a key problem"): reading the body CONSUMES
                # it, so the classifier downstream saw only "HTTP Error 403:
                # Forbidden" and missed every quota marker. Keep the bytes on the
                # exception — `diagnostics._error_body_text` reads `.body` first.
                try:
                    setattr(err, "body", raw)
                except Exception:  # noqa: BLE001 — best effort, never break the label
                    pass
                text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            except Exception:  # noqa: BLE001 — a consumed/absent body is fine
                text = ""
        if not text:
            text = str(err or "")
        text = " ".join(text.split())
        try:
            m = re.search(r'"message"\s*:\s*"([^"]{0,400})"', text)
            if m:
                text = m.group(1)
        except Exception:  # noqa: BLE001
            pass
        try:
            from longrun.tools.tools import secret_values
            for _v in secret_values():
                if _v and _v in text:
                    text = text.replace(_v, "[redacted-secret]")
        except Exception:  # noqa: BLE001 — the scrubber must survive a broken store
            pass
        text = re.sub(r"(?i)\b(https?|ftps?)://[^/\s@]+@", r"\1://[redacted]@", text)
        # A provider body can name a URL; the label is an audit line, not a link.
        text = re.sub(r"(?i)\bhttps?://\S+", "[url]", text)
        return text[:limit].strip()
    except Exception:  # noqa: BLE001
        return ""


def _fail_reason(err):
    """A short, credential-free label for WHY a model call failed (2026-12-03).

    Measured live: the operator's OpenRouter key had reached its spending cap
    (`limit_usd: 133`, `spend_usd: 133.06`, no reset), so EVERY OpenRouter model
    answered 403 and the roles that named one silently fell back — and
    `model.failover` recorded NO reason, so neither the log nor the in-chat
    "did not answer" notice could say why. The label carries the error CLASS, the
    HTTP status, the retry disposition AND a scrubbed snippet of the provider's
    own message (which is where "Key limit exceeded (total limit)" lives).
    """
    try:
        name = type(err).__name__ or "error"
        parts = [name]
        try:
            code = getattr(err, "code", None)
            if code is not None:
                parts.append(str(int(code)))
        except (TypeError, ValueError):
            pass
        try:
            disp = classify_retry(err).get("disposition") or ""
        except Exception:  # noqa: BLE001 — a label must never break a turn
            disp = ""
        if disp:
            parts.append(disp)
        _msg = _short_err_text(err)
        if _msg:
            parts.append("\u2014 " + _msg)
        return " ".join(parts)[:240]
    except Exception:  # noqa: BLE001
        return "error"


# The ONE failover-reason label. `stream_with_fallback` (the chat path) uses it
# for `model.failover`/`model.fallback`; the agent-run loop (api_v02) reuses THIS
# same label so a run/job/subagent failover is as diagnosable as a chat one. A
# public alias, so the run path never reaches a private name (the ratchet counts
# `mod._name` reaches, not this).
fail_reason = _fail_reason


def stream_with_fallback(messages, model, role, on_delta, timeout=300, usage=None,
                         guard=None, cancel=None, max_tokens=None,
                         temperature=None, seed=None,
                         reasoning_only_is_blank=False, advance_from=None,
                         on_failover=None, tools=None, explicit=False):
    """v0.3 multi-model routing with fallback.

    Tries `model` (or the role-selected one) first; on a router failure walks
    the role's fallback chain (which always terminates on the DeepSeek alias
    when it exists in the roster) before giving up. Returns (answer, think,
    model_used).

    JAG-431r: `max_tokens` is plumbed through to `router_stream` so the
    summarizer can cap its own output. Defaults to the global `MAX_TOKENS`
    (16k) for the chat path; the summarizer passes `max(60, max_chars // 4)`
    so a 10x-compressed summary cannot blow past the user's configured ceiling.

    2026-11-16: `reasoning_only_is_blank` makes an empty answer with a non-empty
    `think` count as a failed candidate (walk the chain), and `advance_from`
    drops the model that just failed from the front of the chain. The agent loop
    uses both to fail over a reasoning-only model instead of nudging it again.
    """
    primary = model or routing.pick(role)
    # Per-role sampling temperature: resolved ONLY when the caller passed none, so
    # a caller that sets its own (best-of-N fan-out) is never overridden. An
    # unconfigured role stays None and `completion_body` keeps its fixed 0.7.
    if temperature is None:
        temperature = routing.role_temperature(role)
    if not primary:
        primary = default_model()
    # 46619e60cfbc: gated semantic answer cache (OFF by default via `answer_cache.enabled`).
    # A hit replays a stored FINAL answer + reasoning instead of paying the provider
    # again; a tool CALL is never cached, and a tainted context is refused
    # (`answer_cache.eligible` / `put`).
    try:
        from longrun.model import answer_cache
        if answer_cache.eligible(messages, tools):
            _hit = answer_cache.get(messages, primary, tools)
            if _hit:
                if on_delta:
                    try:
                        on_delta(_hit["answer"])
                    except Exception:  # noqa: BLE001 — a render hook never breaks the turn
                        pass
                return _hit["answer"], _hit.get("think", ""), _hit.get("model") or primary
    except Exception:  # noqa: BLE001 — the cache is always optional
        pass
    # JAG-461: the failover chain is built from EXPLICIT configured refs only
    # (`roles.<role>.model` + its literal `fallbacks`, via `model_chain`). It used
    # to walk `routing.fallback_chain(role)`, which resolved the role PATTERN
    # against the LOCAL router roster — so when a configured CLOUD model failed,
    # the next candidate could be a LOCAL alias (live incident: the summarizer
    # failed `openrouter:deepseek-v4-flash-0731` and fell over to the local
    # `glm-5.3-flash-iq2`, and the router autoloaded 100+GB of weights). A model
    # the user chose must never silently become a different one.
    # 2027-01-01 (operator, session `architect`): an EXPLICIT model — the
    # operator's composer pick or the session pin — is a selection, not a
    # suggestion. The chain used to append the ROLE's configured model behind
    # it, so a turn the operator set to `deepseek:deepseek-flash` silently
    # re-ran on OpenRouter when DeepSeek refused one request, and died on
    # that key's quota. With `explicit=True` the chain is the selected model
    # alone: it answers, or the turn fails AS that model. Role-default turns
    # (no operator pick) keep the configured chain unchanged.
    if explicit:
        chain = [primary]
    else:
        chain = [primary] + [a for a in routing.model_chain(role) if a and a != primary]
    # cf924a25168d: the operator's cost allow-list is enforced at dispatch, not only at
    # selection — an explicit model= or a session pin outside `allowed_models` must
    # not reach a paid provider. Local aliases and synthetic refs pass untouched.
    chain = [a for a in chain if routing.model_allowed(a)]
    if not chain:
        fallback_default = default_model()
        if fallback_default and routing.model_allowed(fallback_default):
            chain = [fallback_default]
        elif routing.allowed_models():
            chain = [routing.allowed_models()[0]]
        else:
            raise RuntimeError("no authorized model to call: %r is outside allowed_models"
                               % (primary,))
    # 2026-11-16: the agent loop asks for a FAILOVER after a REASONING-ONLY reply
    # (the model reasoned and emitted no content/tool call). `advance_from` drops
    # the model that just proved it stops at the reasoning, so the next attempt is
    # a DIFFERENT model instead of the same one again.
    if advance_from:
        chain = [a for a in chain if a != advance_from] or chain
    # I-2: a model inside a recorded quota window goes LAST (never dropped, so a
    # one-model setup still has a candidate).
    chain = routing.order_candidates(chain)
    # JAG-403: a non-thinking model may reject `reasoning_effort`. When thinking
    # effort is ON, retry the SAME model once with the field OMITTED before
    # failing over — a model without reasoning must never crash the turn.
    reasoning_on = bool(reasoning_effort())
    attempts = (False, True) if reasoning_on else (False,)
    last_err = None
    # 2026-12-20: the last error that is NOT a pre-flight probe failure
    # (rllm tags those `probe_unreachable`). A probe error means "no
    # request was sent"; a real error is a provider's actual answer. When
    # the chain exhausts, the REAL error is the cause worth surfacing —
    # the probe of a later candidate must not mask it (see the raise at
    # the bottom).
    last_real_err = None
    last_real_alias = None
    # 2026-12-03: WHY the PREVIOUS candidate did not answer. Carried into the
    # success event (`model.fallback`) and, for the chat path, into the in-chat
    # notice — an operator saw repeated silent failovers and no reason anywhere.
    last_reason = ""
    for i, alias in enumerate(chain):
        fail_reason = ""
        for no_reasoning in attempts:
            try:
                if usage is not None:
                    usage.clear()  # a failed attempt must not leave stale numbers
                answer, think = router_stream(messages, alias, on_delta, timeout,
                                               usage, guard, cancel,
                                               no_reasoning=no_reasoning,
                                               max_tokens=max_tokens,
                                               temperature=temperature, seed=seed,
                                               tools=tools)
                # A COMPLETELY blank reply (no answer AND no reasoning) is a
                # provider defect, not an answer: the agent loop nudged the same
                # model twice and then killed the turn ("the model returned an
                # empty message three times", 6× on 2026-11-02 — three lost
                # turns). Walk the chain instead. A reasoning-only reply is NOT
                # blank (`think` is non-empty) and keeps its own recovery path —
                # unless the CALLER asked to treat it as blank (`reasoning_only_is_blank`),
                # which is how the agent loop escalates a model that reasons and stops.
                _blank = not str(answer or "").strip() and (
                    reasoning_only_is_blank or not str(think or "").strip())
                if _blank and i + 1 < len(chain):
                    fail_reason = "empty reply"
                    break  # next candidate
                if i > 0:
                    publish("model.fallback", role=role,
                            from_model=advance_from or chain[0], to_model=alias,
                            reason=last_reason or None)
                # 46619e60cfbc: fill the cache on a real success (a no-op when disabled or refused).
                try:
                    from longrun.model import answer_cache
                    if answer_cache.eligible(messages, tools):
                        answer_cache.put(messages, alias, answer, think, tools)
                except Exception:  # noqa: BLE001
                    pass
                return answer, think, alias
            except Exception as e:  # noqa: BLE001
                last_err = e
                if not getattr(e, "probe_unreachable", False):
                    last_real_err = e
                    last_real_alias = alias
                fail_reason = _fail_reason(e)
                if no_reasoning:
                    break  # already retried without the field
        if fail_reason:
            last_reason = fail_reason
        if on_failover:
            try:
                on_failover(role, alias, fail_reason)
            except Exception:  # noqa: BLE001 — a hook must never break the turn
                pass
        publish("model.failover", role=role, failed=alias,
                error=fail_reason or None,
                next_model=chain[i + 1] if i + 1 < len(chain) else None)
    # 2026-12-09: the turn's final error was attributed to the SESSION's model
    # even when the last failing call was a different fallback (live: DeepSeek
    # was named while the 403 came from OpenRouter). Carry the real alias on the
    # exception, so the operator-facing issue names the provider that refused.
    # 2026-12-20: that attribution inverted in the resumed-sessions incident —
    # the chain ENDED on DeepSeek, whose pre-flight probe URLError (no request
    # sent) became `last_err` and buried OpenRouter's real HTTP 403 "Key limit
    # exceeded": every turn died as `provider.unreachable` and the agent loop
    # burned its transient retries on a fatal quota wall. A REAL provider
    # error outranks a probe guess: raise the last real one when there is one.
    _raise_err = last_real_err if last_real_err is not None else last_err
    _raise_alias = last_real_alias if last_real_err is not None else alias
    if _raise_err is not None:
        try:
            _raise_err.failed_model = _raise_alias
        except Exception:  # noqa: BLE001 — an annotation must never mask the error
            pass
    raise _raise_err if _raise_err else RuntimeError("no router model available")


# JAG-374: RunTrace + token/cost accounting moved to `tracing.py` (imported above).


# JAG-380: the agent core (prompts, chat loop, multi-step agent run) moved to
# `agent.py`. Imported at the BOTTOM: the agent core reads `VERSION` /
# `stream_with_fallback` / the prompt+context helpers through the `server` module
# object, so the module must be fully populated first. Re-exported here so
# `server.agent_run`, `server.chat_once`, `server.system_prompt`, ... still resolve
# for `httpapi` (imported just below) and every other caller.
from longrun.agent.agent import (SYSTEM_PROMPT, PMCP_PROMPT, system_prompt, RULES_POLICY,
                                 rules_context, matrix_context, PLANNER_PROMPT, MEMORY_POLICY,
                                 CHAT_APPROVAL_WAIT, SKILLS_POLICY, self_summary,
                                 self_knowledge, context_summary, state_block,
                                 user_turn_context, start_run_graph, finish_run_graph,
                                 graph_post, CHAT_TOOL_MAX_STEPS, CHAT_TOOL_MAX_ITERS,
                                 PLAN_ONLY_MAX_STEPS, PLAN_ONLY_TOOLS, CHAT_TOOL_OBS_LIMIT,
                                 SUBAGENT_WAIT, CHAT_OBS_FULL, CHAT_TOOL_PROMPT, TASK_POLICY,
                                 SECURITY_POLICY, VERIFY_POLICY, HONESTY_POLICY,
                                 ENGINEERING_POLICY, HARNESS_MARK,
                                 harness_wrap, maybe_reflect,
                                 assemble_turn, chat_once,
                                 generate_plan, AGENT_ACTIONS, AGENT_PROMPT, apply_agent_action,
                                 agent_run)


# JAG-376: moved to `evals.py` (imported above).


# JAG-373: voice (whisper STT / sherpa-onnx TTS) moved to `voice.py` (imported above).


# JAG-379: the HTTP/JSON API, the SSE routes and `main()` live in `httpapi.py`.
# The names are re-exported through a LAZY facade below (`__getattr__`), so
# `server.Handler`, `server.main`, `server.chat_tool_context`, ... still resolve — but
# the module no longer imports `httpapi` at import time. That eager back-edge was
# the `httpapi <-> server` import cycle: `import longrun.core.httpapi` used to
# raise ImportError unless `server` was imported first. With the edge deferred,
# either module imports standalone in a clean interpreter (design decoupling S2).
_HTTPAPI_EXPORTS = frozenset((
    "AUTH_TOKEN", "check_auth", "_as_int", "_int_arg", "chat_stream_gen",
    "_ATTACH_KINDS", "_attach_frame", "chat_attach_gen", "feed_gen",
    "telemetry_summary", "context_status", "resolve_ctx_model",
    "providers_catalog", "chat_tool_context", "chat_system_prompt", "context_display",
    "_RX_URL", "_RX_TOOL", "_RX_PATH", "context_items", "context_usage",
    "prepare_session_for_turn", "_summarize_with_llm", "compact_session",
    "status_payload", "Handler", "main",
))


def __getattr__(name):
    """Lazy re-export of the `httpapi` names (PEP 562) — breaks the import cycle."""
    if name in _HTTPAPI_EXPORTS:
        from longrun.core import httpapi
        return getattr(httpapi, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    # Resolve `main` through the lazy facade, so this file has NO module-level
    # import of `httpapi` — the eager edge that closed the cycle is gone.
    __getattr__("main")()







