"""Longrun HTTP / JSON API, SSE routes and the process entrypoint (`main`).

Owns the `ThreadingHTTPServer` request handler, the bearer-token check, every
`/api/*` route (chat + agent SSE streams, sessions, plan/tasks, context meter,
tools, voice, feed, telemetry, static assets, the optional beta Bridge pages) and
`main()` — the CLI/daemon bootstrap. Extracted from ``server.py`` (JAG-379); the
agent loop, stores, events, router and config it drives are re-exported by
``server`` (imported here). This module is imported at the BOTTOM of ``server.py``
so the ``from .server import (...)`` below resolves against a fully-populated
module and no import cycle forms.
"""
import argparse
import hashlib
import hmac
import json
import os
import queue
import re
import select
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import BinaryIO

from longrun.core import api_v02
from longrun.util.dataio import as_int
from longrun.util.provenance import (QUOTED_LABEL_NOTE, escape_role_labels,
                                     INTERNAL_SRC, OPERATOR_SRC, resolve_sender,
                                     sender_from_text, sender_meta,
                                     sender_name, stamp_sender)
from longrun.tools import approvals
from longrun.tools import registry
from longrun.model import routing
from longrun.model import context_limits as ctx_limits
from longrun.tools import sandbox
from longrun.plan import taskgraph
from longrun.core import server as _sf_server  # only for the AUTH_TOKEN mirror in main()
from longrun.model import rllm
from longrun.model.rllm import local_ref  # design decoupling: read the owner, not server
from longrun.core.server import (ASSET_CTYPES, ASSET_EXTS,
                     CHAT_STREAM_IDLE, CHAT_TOOL_PROMPT, COMPACT_FORCE_RATIO,
                     DATA_DIR, FEED_REPLAY_MAX,
                     HARNESS_MARK, MAX_BODY_BYTES, REPO, ROUTER_BASE, RunTrace,
                     SESSIONS_DIR, SUMMARIZER_MAX_CHARS, ThinkCoalescer, VERSION,
                     WEBUI_DIR,
                     orbit_handle, orbit_page,
                     agent_run,
                     append_message, backfill_agents, backfill_session_workspaces,
                     card_by_handle, card_index_by_handle,
                     chat_once, clear_session, context_budget, default_model,
                     ensure_agent, ensure_model, ensure_reply_persisted, eval_list_tasks,
                     eval_run, events_since, feed_seq, fork_session, generate_plan,
                     get_or_create_session, get_run_trace, graph_post, heartbeat_frame,
                     keys_status, lineage, list_sessions, load_plan, load_session, load_tasks, model_loaded,
                     publish, query_events,
                     reconcile_agent_models, reconcile_orphan_turns, router_models,
                     runs_summary, save_session, save_tasks, self_knowledge,
                     selfcheck_payload, session_mark, set_turn_sink, sse_pump,
                     sse_response, sse_tail,
                     start_run_graph, state_block, stream_with_fallback, system_prompt,
                     turn_begin, turn_end, user_turn_context, voice_status, voice_stt, voice_tts)
from longrun.util.tracing import forget_real_tokens, real_cached_tokens, real_prompt_tokens
from longrun.core import events  # design decoupling: the runtime registry's public API
# design decoupling: the persistence owner's public API (tombstones, ids, session
# state) — imported from `memory.stores` directly, never through the server facade.
from longrun.memory.stores import (DELETED_SESSIONS, deleted_lock, ensure_dirs,
                                   forget_session_state, persist_tombstones,
                                   purge_session_artifacts, remember_ctx, session_stamp,
                                   set_session_model, set_session_trust, valid_sid)
from longrun.orbit.api import WEB as ORBIT_WEB
from longrun.model.keys import set_key as _set_key
# JAG-796: the durable side of a mid-run steer (the real user message that must
# reach the transcript even while the running turn is blocked).
from longrun.util.steering import (clear_abort, clear_stale_abort, is_aborted,
                                   mark_stopped,
                                   new_steer_id as _new_steer_id,
                                   push_abort, push_steer)


# ------------------------------------------------------------------ HTTP ----

AUTH_TOKEN = None


def client_gone(conn) -> bool:
    """True when the peer of `conn` has closed the connection (EOF).

    A synchronous `/api/chat` has exactly ONE reader: the request that opened it.
    `select` + a one-byte `MSG_PEEK` answers "is it still there?" without
    consuming anything, so it is safe on a keep-alive socket that already holds
    the next request.
    """
    try:
        ready, _, _ = select.select([conn], [], [], 0)
        if not ready:
            return False
        return conn.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


def watch_client(conn, sess_id, stop, poll=2.0):
    """Abort `sess_id`'s turn as soon as the client that asked for it is gone.

    Measured 2026-11-06 (polyglot `python/forth`, session `b3a6b29e897c`): the
    benchmark's 600 s client timeout closed the socket while the turn kept
    calling the model for another 3+ minutes — paid work whose answer could never
    be delivered. `stop` is set by the turn's own `finally`, so the watcher never
    outlives it. Never raises: a watcher must not be able to kill a turn.

    Orchestrator `stop` protocol (Q1, W2): this is the ONE deliberate exception
    to "a disconnect is never a stop". A synchronous `POST /api/chat` has exactly
    one reader — the request that opened it — so when that reader is gone the
    turn has nowhere to deliver; the CLI's whole usage pattern is built on this
    lifeline. A steer (`/api/chat/steer`, any kind) never reaches here and never
    aborts. The detached doors (`/api/chat/start`, `/api/chat/stream`) have their
    own lifetime and are NOT watched.
    """
    try:
        while not stop.wait(poll):
            if client_gone(conn):
                push_abort(sess_id, "client_gone")
                abort_session_processes(sess_id)
                return
    except Exception:  # noqa: BLE001 — bookkeeping, never a gate
        return


def _read_bounded_body(stream: BinaryIO, length: int, limit: int) -> bytes | None:
    """Read a complete bounded request body, draining and rejecting oversize input."""
    if length < 0 or limit < 0:
        return None
    data = bytearray()
    remaining = length
    while remaining:
        room = limit - len(data)
        size = min(65536, remaining, room) if room > 0 else min(65536, remaining)
        chunk = stream.read(size)
        if not chunk:
            return None
        if room > 0:
            data.extend(chunk[:room])
        remaining -= len(chunk)
    if length > limit:
        return None
    return bytes(data)


def _planner_model(sess, model):
    """Model for THIS turn's planner call (JAG-455): the SAME model as the turn.

    There is NO separate planner model. The planner may never be a different (e.g.
    LOCAL, cheaper or stronger) model than the session's chat: a session pinned to a
    cloud model used to run its planner on the `planner` role pattern (`qwen`) = the
    LOCAL DGX weights, so the GPU lit up under a cloud-model session and a benchmark
    measured a mixed system. Delegates to `routing.turn_model`.
    Deterministic, never raises.
    """
    try:
        return routing.turn_model(sess, model)
    except Exception:  # noqa: BLE001 — routing must never break the turn
        return model or None


def _open_session(sid, title=None, workspace=None):
    """Resolve a session for a chat / attach — REFUSING a deleted id (JAG-455).

    `get_or_create_session` answered a tombstoned id with a BRAND-NEW session, so a
    stale tab — or a benchmark whose task was deleted WHILE it ran — made look-alike
    rows appear: the operator deletes 20 rows mid-run and 20 new ones show up. A
    deleted session stays deleted here (return None -> the caller answers 404);
    only a request that carries NO id gets a fresh session.
    """
    if sid:
        with deleted_lock:
            gone = sid in DELETED_SESSIONS
        if gone:
            return None
    return get_or_create_session(sid, title, workspace)


def _same_secret(got, want):
    """Constant-time comparison of two secrets (both encoded as UTF-8 bytes).

    `hmac.compare_digest` on `str` raises on non-ASCII input, so a header with a
    unicode byte would turn a failed auth into a 500; comparing bytes keeps the
    rejection total and the timing flat.
    """
    return hmac.compare_digest((got or "").encode("utf-8", "replace"),
                               (want or "").encode("utf-8", "replace"))


def check_auth(headers, qs=None):
    if not AUTH_TOKEN:
        return True
    if _same_secret(headers.get("Authorization") or "", "Bearer " + AUTH_TOKEN):
        return True
    # EventSource cannot set headers: allow ?token= as fallback
    return bool(qs) and _same_secret(qs.get("token"), AUTH_TOKEN)


def boot_url(ip, port, token="", scheme="http", path="/"):
    """The LAN URL printed at boot — the bearer never reaches the journal.

    `systemctl --user restart longrun` captures stdout into the systemd journal,
    so the tokenized URL this line used to print wrote the bearer on every
    restart (any local `journalctl` reader could take it). The URL is always
    printed plain; the `?token=` suffix appears only when stdout is an
    interactive terminal (a developer run), where the secret cannot be
    captured by the service manager.
    """
    base = "%s://%s:%d%s" % (scheme, ip, port, path)
    if token and sys.stdout.isatty():
        from urllib.parse import quote
        sep = "&" if "?" in base else "?"
        return base + sep + "token=" + quote(token)
    return base


def first_run_setup_available():
    """Whether this process still accepts the local first-run token setup."""
    return not bool(AUTH_TOKEN)


def shell_build(index_path=None):
    """Fingerprint of every file the WebUI shell is made of (mtime + size).

    ONE truth for TWO consumers: `/api/build` (the "UI updated — click to reload"
    chip of a long-lived tab) and `/sw.js` (the NAME of the service-worker cache).

    The cache name used to be a hand-bumped literal (`longrun-shell-v3` … `v16`),
    and every bump was made only AFTER a phone had already painted an old shell:
    `install` re-runs only when the worker BODY changes, so a forgotten bump keeps
    the "/" copy captured at the app's own install alive forever. Deriving the name
    from this fingerprint makes a shell change retire that copy by itself, with no
    human rule left to forget.
    """
    paths = [index_path or os.path.join(WEBUI_DIR, "index.html"),
             os.path.join(ORBIT_WEB, "orbit.html"),
             os.path.join(WEBUI_DIR, "console.html")]
    # EV-45c: the SPA's own JS/CSS live under webui/assets and are loaded ONCE by a
    # tab. Fingerprinting only index.html meant a fix that lived in editor.js (the
    # workbook viewer) was invisible: no reload chip, no change, the operator kept
    # the old script while the server served the new one (live 2026-10-30, "xlsx
    # doesn't open").
    assets = os.path.join(WEBUI_DIR, "assets")
    try:
        for root, dirs, names in os.walk(assets):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in sorted(names):
                if n.lower().endswith((".js", ".css", ".html")):
                    paths.append(os.path.join(root, n))
    except OSError:
        pass
    try:
        return "-".join("%d-%d" % (int(os.stat(p).st_mtime), os.stat(p).st_size)
                        for p in paths)
    except OSError:
        return ""


def shell_version(index_path=None):
    """Short, URL-safe form of `shell_build` — the ONE cache-buster of the shell.

    `/sw.js` names its cache with it AND the served `index.html` appends it to
    every stylesheet `<link>` as `?v=`. Both read this, so a merged CSS change
    moves the URL and the browser (and the pre-caching service worker) fetch the
    NEW sheet instead of the copy they cached under the old URL. Before this the
    two stylesheets carried no version, so an open tab kept rendering the OLD
    `.gb-verdict` box while the server already served the tightened rule
    (measured 2026-12-12: server rule correct, operator's tab bloated).
    """
    return hashlib.sha1(shell_build(index_path).encode("utf-8")).hexdigest()[:12]


def lan_bind_allowed(host, token, insecure_lan=False):
    """Whether serving on `host` without further checks is acceptable.

    Audit F1: `check_auth` returns True when no token is configured, so a
    `--host 0.0.0.0` server without `--token`/`$LONGRUN_TOKEN` is OPEN to the
    LAN. Loopback binds stay allowed (first-run setup is local-only and
    v493-pinned); any other bind needs a token or the explicit,
    operator-owned `--insecure-lan` opt-out.
    """
    if (token or "").strip():
        return True
    if insecure_lan:
        return True
    return str(host or "").strip().lower() in ("127.0.0.1", "::1", "localhost")


def configure_first_run_token(token, remote_addr="127.0.0.1"):
    """Persist and activate the first token from a local browser only.

    The normal `/api/keys` route remains authenticated. This deliberately
    narrow bootstrap path prevents an exposed, unconfigured server from being
    claimed by a remote client.
    """
    global AUTH_TOKEN
    if AUTH_TOKEN:
        return {"ok": False, "error": "token is already configured"}
    addr = str(remote_addr or "").strip().lower()
    if addr not in ("127.0.0.1", "::1", "localhost"):
        return {"ok": False, "error": "first-run setup is local-only"}
    value = str(token or "").strip()
    if not value:
        return {"ok": False, "error": "token required"}
    if len(value) > 512:
        return {"ok": False, "error": "token too long"}
    res = _set_key("LONGRUN_TOKEN", value)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "cannot save token"}
    AUTH_TOKEN = value
    _sf_server.AUTH_TOKEN = value
    return {"ok": True, "configured": True}


def sync_runtime_token(value):
    """Apply a persisted LONGRUN_TOKEN change without requiring a restart."""
    global AUTH_TOKEN
    AUTH_TOKEN = str(value or "").strip() or None
    _sf_server.AUTH_TOKEN = AUTH_TOKEN


def _as_int(x, default):
    """Coerce any wire value to int, falling back on garbage (JAG-229/231)."""
    return as_int(x, default)


def _bad_session_id(sid):
    """True when a client sent a session id that cannot NAME a session (JAG-230).

    A well-formed but unknown id is not an error on the read routes that describe a
    session (`/graph` answers an empty graph on purpose, `threads`/`context` answer
    defaults — JAG-189: a fresh or just-deleted session must not log 404s on every
    poll). A MALFORMED id is a different thing: a traversal or a type confusion, which
    the stores refuse to touch anyway (`stores.valid_sid`). Answering "empty" to it
    hides a client bug and pretends the request was understood — measured 2026-11-25:
    `/api/threads?session=..%2F..%2Fetc%2Fpasswd` and `/api/context?session=…` both
    returned 200 with the id echoed back.
    """
    if sid in (None, ""):
        return False
    return not valid_sid(sid)


def _boot_diagnostics_background(host=None):
    """2026-12-26: the diagnostics subsystem's boot work, on daemon threads.

    (a) self-remediation of the mechanically fixable diagnostics issues — a
        `service.stale` build restarted away (`service.stale`) and a dangling
        merged worktree swept, each re-verified by the harness itself under
        cooldown/attempt guards (core/diagnostics_remediation.py);
    (b) a warm compute of the bounded report cache — `/api/diagnostics` serves
        a last-good report behind a deadline, so the FIRST-ever report has no
        last-good to serve and the operator's first open after a restart read
        "Diagnostics is still computing" (measured ~5 s idle, more under load).
        The warm MUST use the SAME key the route reads, so `host` is the
        listener's own address (`server_address[0]`) — the route keys its cache
        on `host`, and a warm under a different spelling warms nothing.

    Never blocks boot: both run on their own daemon threads."""
    try:
        from longrun.core import diagnostics_remediation
        diagnostics_remediation.start_async()
    except Exception:  # noqa: BLE001
        pass
    try:
        import threading
        from longrun.core import diagnostics

        def _warm():
            try:
                # 2026-12-28: the SAME entry point every cadence trigger uses
                # (`diagnostics.run_cadence`) — it runs the collect and lands the
                # report in the one last-good cache the next turn reads, so a
                # boot-time WARNING reaches the next turn as a `[harness]` note.
                diagnostics.run_cadence(reason="boot", host=host or "127.0.0.1")
            except Exception:  # noqa: BLE001 — a warm-up must never break boot
                pass

        threading.Thread(target=_warm, daemon=True,
                         name="diagnostics-warm").start()
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-28: the read-path warm rides the SAME boot hook (one call site in
    # `main()`, so its body stays inside the cohesion budget).
    _boot_readcache_background()


def _boot_readcache_background():
    """2026-12-28: prime the read-path caches on a daemon thread after the port
    serves, so the operator's FIRST open after a restart is not a cold stall.

    Measured (2026-12-27): after a restart `/api/sessions` took 1.1 s on its
    first call (it walks every session and rebuilds the in-memory summary cache,
    reading the big transcripts the persisted index does not yet cover) and
    `/api/git/log` took 2.7 s (its first window runs the git subprocesses).
    Both are pure reads whose results the next real request reuses, so doing
    them once at boot moves the cost off the operator's click. Never blocks
    boot; a failure here changes nothing.
    """
    def _warm():
        try:
            list_sessions()
        except Exception:  # noqa: BLE001 — a warm-up must never break boot
            pass
        try:
            api_v02.git_log({})
        except Exception:  # noqa: BLE001 — a warm-up must never break boot
            pass
    try:
        import threading
        threading.Thread(target=_warm, daemon=True,
                         name="readcache-warm").start()
    except Exception:  # noqa: BLE001
        pass


def _sessions_page(rows, qs):
    """Additive cursor pagination for /api/sessions (SOTA for large
    collections): None when no `limit` is requested (the caller serves the
    full list, byte-identical to before); with `limit`/`after` (the last
    row id of the previous page) the caller walks the SAME order in
    bounded pages and learns the total + the next cursor."""
    if not qs.get("limit"):
        return None
    lim = _int_arg(qs, "limit", 0)
    if lim <= 0:
        return None
    start = 0
    after = qs.get("after")
    if after:
        for i, r in enumerate(rows):
            if r.get("id") == after:
                start = i + 1
                break
    page = rows[start:start + lim]
    return {"sessions": page, "total": len(rows),
            "next_cursor": (page[-1].get("id") if len(page) == lim else None)}


def _int_arg(qs, key, default):
    """Parse an integer query parameter with a safe fallback (JAG-229).

    Query strings are attacker-controlled: `?since=abc` used to raise an
    unhandled ValueError that reset the connection instead of returning a
    clean response. Any malformed value falls back to `default`.
    """
    return _as_int(qs.get(key, default), default)


def _history_window(sess, limit):
    """Tail window of the RENDERABLE transcript for `GET /api/history?limit=N`.

    2026-12-28 (operator: chat window). Two costs ride every `/api/history`
    payload and the first paint needs neither. The `internal` rows are the
    mid-turn durable flushes: the renderer skips them outright
    (`10-session-actions.js` `if (m.internal) return;`), `threads` and
    `orchestrate.scan` ignore them — measured on the longest local session they
    were 158 KB of 561 KB (28%), and the last 60 renderable messages already
    held ALL 26 of its visible rows. So `limit=N` keeps the last N non-internal
    messages, snapped back to a turn boundary, and drops the cards/injects that
    belong to the discarded turns.

    Full parity rests on three invariants: every returned message carries its
    ABSOLUTE `index`; `tool_cards[].after` / `injects[].after` stay absolute
    (never rebased); and `turn_base` counts the turn groups that precede the
    window, so the renderer keeps Turn.N labels and rewind absolute. A turn
    group opens on a non-internal `user` message (`03-pwa.js` `who()`), which
    is why the window snaps to one. The default route (no `limit`) returns the
    session untouched, so the CLI and Orbit — same endpoint — are unaffected.
    """
    msgs = sess.get("messages") or []
    # 2027-01-01 (operator: "Reset, delete thread, graphical, but not your context"):
    # `ui_from` is a DISPLAY cutoff, not a transcript edit — everything before it stays
    # in `messages` and keeps going to the model, while the chat renders from the
    # cutoff on. The one place the renderable window is computed, so the WebUI cannot
    # disagree with the rail about what the thread shows.
    try:
        ui_from = max(0, int(sess.get("ui_from") or 0))
    except (TypeError, ValueError):
        ui_from = 0
    if ui_from > len(msgs):
        # 2027-01-02 (the Architect thread that rendered only its live
        # tail): a cutoff PAST THE END of this transcript was set against
        # a previous one — the wipe that emptied that transcript left the
        # cutoff behind (wipe_transcript now pops it; this guards any
        # session already poisoned). A display cutoff fails VISIBLE:
        # hide nothing rather than hide everything, forever.
        ui_from = 0
    vis = [i for i, m in enumerate(msgs)
           if isinstance(m, dict) and not m.get("internal") and i >= ui_from]
    keep = vis[-limit:] if limit < len(vis) else vis
    # offset never exceeds the transcript (a cutoff past a truncated transcript would
    # otherwise hand the client an out-of-range index).
    offset = keep[0] if keep else min(len(msgs), ui_from)
    _opens = [i for i in vis
              if isinstance(msgs[i], dict) and msgs[i].get("role") == "user"]
    _snap = [u for u in _opens if u <= offset]
    if _snap:
        offset = _snap[-1]
        keep = [i for i in vis if i >= offset]
    out = dict(sess)
    out["messages"] = [dict(msgs[i], index=i) for i in keep]
    out["tool_cards"] = [c for c in (sess.get("tool_cards") or [])
                         if c.get("after") is None or c.get("after") >= offset]
    out["injects"] = [r for r in (sess.get("injects") or [])
                      if r.get("after") is None or r.get("after") >= offset]
    out["total"] = len(msgs)
    out["offset"] = offset
    # `ui_from` hides the earlier thread, so it is NOT "more to scroll up": has_more
    # keeps its meaning (is there an earlier VISIBLE turn inside this view).
    out["has_more"] = any(i < offset for i in vis)
    out["ui_from"] = ui_from
    out["turn_base"] = sum(1 for i in _opens if i < offset)
    return out


def _chat_failure_issue(error, session, model):
    """Publish only a safe classification of a failed model request."""
    from longrun.core import diagnostics
    # 2026-12-09: `stream_with_fallback` annotates the exception with the alias
    # that actually failed last. Prefer it over the routed/session model, so the
    # error names the provider that refused instead of a fallback that did not.
    model = getattr(error, "failed_model", None) or model
    return diagnostics.report_model_failure(error, session, model, publish)


GOAL_CMD = re.compile(r"^\s*/goal\b\s*", re.IGNORECASE)


def _goal_objective(message):
    """The objective text of a `/goal` turn (the command prefix is not content)."""
    text = str(message or "")
    stripped = GOAL_CMD.sub("", text).strip()
    return (stripped or text.strip())[:8000]


def _goal_mode_of(sess, requested):
    """Does THIS turn run under a goal? (one owner for the three chat doors)

    A durable goal is the AUTHORITY, not a per-request flag: while the session has an
    ACTIVE goal, every turn of that session runs in goal mode — the loop keeps working
    until the plan is evidence-backed complete and verified, instead of stopping with
    open steps the moment the operator sends an ordinary message. Measured
    2026-11-02 on session `777378644e9c`: one `/goal` turn ever ran (`turns: 1`) while
    the goal stayed `active`; every later message ran as a NORMAL turn, hit
    `user_pivot`, and stopped with 2-5 steps open — the bar said "active" and nothing
    was pursuing it.

    `requested` (`mode=goal`, i.e. `/goal`) still STARTS or CONTINUES a goal. A PAUSED
    or COMPLETED goal never hijacks an ordinary message: pausing is the operator's
    way to say "not now", and a completed goal needs a new objective to restart —
    EXCEPT when the plan reopened (a step moved back to open): that goal is work in
    progress again, and it would be the same defect in a quieter form to let the
    session drift into normal turns while the bar shows work left.

    The truth comes from `goal.status()` (the effective-status owner), never from a
    second copy of the rule here. An empty/absent plan is NOT a reopened goal: there
    is no step to pursue.
    """
    if requested:
        return True
    try:
        from longrun.plan import goal as goal_mod
        st = goal_mod.status(sess.get("id")) or {}
        eff = st.get("effective_status")
        if eff == "active":
            return True
        return eff == "reopened" and bool((st.get("progress") or {}).get("open"))
    except Exception:  # noqa: BLE001 — the store must never break a chat turn
        return False


def goal_verified(sid):
    """The durable goal's INDEPENDENT verdict (`goal.verify`'s stored result).

    A goal turn must never close as `goal_reached` on the agent's own plan: the
    record's verdict is the authority (2026-12-12). False/None = unreadable or not
    verified, which `keepgoing.decide` reads as "not verified".

    Public since 2026-12-15: the agent loop is a cross-module caller, and a
    private name there was the last private cross-module import in the tree
    (guardrail private_imports 1 -> 0). Same function, same verdict.
    """
    try:
        from longrun.plan import goal as goal_mod
        rec = goal_mod.load(sid) or {}
        if not bool((rec.get("verification") or {}).get("verified")):
            return False
        # 2026-12-28: re-judge stored verdict against CURRENT plan. A pursued
        # goal with steps=0 / complete=False is not verified (stale verdict
        # after reset_all/emptied plan). A completed goal keeps its verdict.
        if str(rec.get("status") or "") == "completed":
            return True
        _prog = goal_mod.progress(sid)
        return bool(_prog.get("complete")) and int(_prog.get("steps") or 0) > 0
    except Exception:  # noqa: BLE001 — a goal read must never break the loop
        return None


def _goal_begin(sess, goal_mode, message, requested=None):
    """Durable-goal gate for a goal turn (G-1).

    Longrun's `/goal` used to exist only for the duration of one HTTP request.
    Now a PAUSED goal refuses the turn before any spend, and an active one counts
    the turn; a non-goal turn is untouched. The store must never break a chat
    turn, so a failure here is a pass-through, not an exception.

    `requested` (defaults to `goal_mode`) is True only when the operator typed
    `/goal`. The objective is replaced ONLY then: an ordinary message inside an active
    goal must not overwrite the goal it is already serving.
    """
    if not goal_mode:
        return True, None
    if requested is None:
        requested = goal_mode
    try:
        from longrun.plan import goal as goal_mod
        ok, reason = goal_mod.can_start(sess.get("id"))
        if not ok:
            publish("goal.refused", session=sess.get("id"), reason=reason)
            return False, {"error": reason, "goal": goal_mod.status(sess.get("id"))}
        rec = goal_mod.start(sess.get("id"), _goal_objective(message) if requested else "")
        publish("goal.updated", session=sess.get("id"), goal=rec)
        return True, {"goal": goal_mod.status(sess.get("id"))}
    except Exception:  # noqa: BLE001 — the goal object is auxiliary to the turn
        return True, None


def _goal_end(sess, goal_mode):
    """Record a FRESH goal-specific verdict; complete only if it passes.

    The plan being complete is the agent's CLAIM. `goal.verify` recomputes the
    truth from evidence, cited artefacts, the configured acceptance command and
    the separate goal judge. A negative verdict leaves the goal ACTIVE for the
    outer supervisor to re-run with the missing items; user Stop, errors, blockers
    and retry caps remain explicit non-success states.

    v2 (2026-11-02): the verdict is recomputed on EVERY goal turn end, not only when
    the plan is complete. Before this an unfinished goal kept whatever verdict the
    operator had last clicked (or none at all), so the bar showed a stale state and
    `agent._goal_block` fed the next turn nothing to act on. The distinct goal
    verifier runs here; `verifier` and `turn_verify` remain separate mechanisms.
    """
    if not goal_mode:
        return None
    try:
        from longrun.plan import goal as goal_mod
        rec = goal_mod.load(sess.get("id"))
        if not rec or rec.get("status") != "active":
            return rec
        verdict = goal_mod.verify(sess.get("id"))
        # `verify()` persists the verdict on the record itself: RE-READ it before
        # touching `note`, or this write clobbers the verdict with a stale copy (the
        # lost-update the acceptance test caught on 2026-11-02).
        rec = goal_mod.load(sess.get("id")) or rec
        if verdict.get("verified"):
            rec = goal_mod.complete(sess.get("id"),
                                    "verified: plan complete + independent check passed")
            # F (2026-12-13): a VERIFIED goal used to vanish silently — `goalVisible()`
            # hides a `completed` goal and the chat said NOTHING. Say it on the session,
            # so the operator sees WHY the goal disappeared (in ADDITION to the bar
            # update). `turn_id` is stamped by `publish` from the live turn context.
            publish("goal.verified", session=sess.get("id"),
                    objective=str((rec or {}).get("objective") or "")[:120],
                    how="independent check passed")
        else:
            rec["note"] = ("unverified: " + "; ".join(
                str(m) for m in (verdict.get("missing") or [])[:3]))[:400]
            goal_mod.save(rec)
            # F (2026-12-13): the NOT-verified end — the plan is complete but the
            # independent check did not pass. Say it in the chat (the goal bar carries
            # the detail); a silent pause is what the operator could not explain.
            # 2026-12-13: carry the concrete gaps in the event itself, so the chat
            # can say WHAT must be fixed — not just that a check failed.
            try:
                if goal_mod.progress(sess.get("id")).get("complete"):
                    publish("goal.unverified", session=sess.get("id"),
                            objective=str((rec or {}).get("objective") or "")[:120],
                            how="the plan is complete, the check failed",
                            missing=[str(m)[:200]
                                     for m in (verdict.get("missing") or [])[:6]])
            except Exception:  # noqa: BLE001 — a notice must never break the turn end
                pass
        publish("goal.updated", session=sess.get("id"), goal=rec,
                verification=verdict)
        # 2026-12-13 (operator: "goal verified disappears changing session and
        # returning … shall remain, also colored green"): the verdict must SURVIVE a
        # session switch / reload. The footer is rebuilt from the PERSISTED message
        # meta, so it is recorded ON this turn's answer — otherwise it lived only in
        # the live event and vanished the moment the transcript was re-read.
        #
        # 2026-12-13 (operator: the bar vanished while a STALE "not verified"
        # footer stayed under the finished answer): a turn that ended WITHOUT
        # touching the goal must not carry its verdict either. Stamping only for a
        # turn that re-verified this goal means the footer can never contradict
        # the recorded state with an old check.
        if bool((verdict or {}).get("verified")) or goal_mod.progress(
                sess.get("id")).get("complete"):
            _stamp_goal_verdict(sess, verdict)
        elif not (rec or {}).get("goal_verdict"):
            _stamp_goal_verdict(sess, verdict)
        return rec
    except Exception:  # noqa: BLE001 — never turn a finished chat into an error
        return None


def _stamp_goal_verdict(sess, verdict):
    """Record THIS turn's answer with the goal's independent verdict (durable footer).

    The WebUI's turn footer is rebuilt from the assistant message's `meta` on every
    reload/session switch, so the verdict has to live THERE. `verified` when the
    independent check passed, `unverified` otherwise; the WebUI paints it green or
    amber. Best-effort: a footer stamp must never break a turn end.
    """
    try:
        msgs = (sess or {}).get("messages") or []
        if not msgs:
            return
        last = msgs[-1]
        if not isinstance(last, dict) or last.get("role") != "assistant":
            return
        meta = last.get("meta")
        if not isinstance(meta, dict):
            meta = {}
            last["meta"] = meta
        _verified = bool((verdict or {}).get("verified"))
        meta["goal_verdict"] = "verified" if _verified else "unverified"
        # 2026-12-16 (operator screenshot: the expandable `harness Verifier`
        # row showed a void body after a reload): the boolean alone left the
        # reload renderer nothing to paint. The detail rides a sidecar key so
        # the boolean contract above is unchanged.
        _objective = ""
        try:
            from longrun.plan import goal as _goal_mod
            _objective = str((_goal_mod.load(sess.get("id")) or {}).get(
                "objective") or "")[:120]
        except Exception:  # noqa: BLE001 — the detail is best-effort
            pass
        _missing = (verdict or {}).get("missing") or []
        if isinstance(_missing, str):
            _missing = [_missing]
        meta["goal_verdict_detail"] = {
            "objective": _objective,
            "how": ("independent check passed" if _verified
                    else "the independent check did not pass"),
            "missing": [str(m)[:200] for m in _missing[:6]],
        }
        save_session(sess)
    except Exception:  # noqa: BLE001 — a footer stamp must never break a turn
        pass


def _redeliver_stranded_steers(sess):
    """Never strand a steer: if the turn ended with UNCONSUMED steers, run them.

    2026-12-09 (session `architect`, live): a steer is drained ONLY at a loop
    boundary (`agent.drain_steer`). A turn that was BLOCKED inside a long tool (a
    `sleep`-poll `shell.exec` running 11 min) and then interrupted by Stop ends
    BEFORE that boundary, so the operator's steer — and any job-completion notice
    queued behind it — stayed in the in-memory inbox FOREVER: nothing restarts a
    turn to drain it, so the message was persisted and shown but never acted on
    (measured: three "stop …" steers + two job notices, zero reply). Here, once the
    turn has RELEASED its lock, we deliver the stranded texts as ONE fresh turn and
    drop the duplicate folded copy, so exactly one message survives and it runs.

    Loss-safe and bounded: it does nothing while another turn is active, and a
    delivery that fails RE-QUEUES the words instead of dropping them. It does NOT
    rewrite the transcript (that would race the dispatch's own save): the folded
    copy already shown stays, the freshly started turn carries the same words as
    its LATEST message, and `drop_log_texts` stops any FUTURE re-fold.
    """
    sid = str((sess or {}).get("id") or "")
    if not sid:
        return
    try:
        if events.turn_active(sid):
            return
        from longrun.util import steering as _st, inbox as _inbox
        # 2026-01-01 (operator: a message he did not type must never read as his
        # own): the re-delivered turn joins the stranded steers, so each one's
        # SENDER must survive the join exactly as `inbox.wake_pending` does. The
        # operator's own steers stay bare (unchanged behaviour).
        _evs = list(_st.take_stranded_events(sid) or [])
        texts = [str(e.get("text") or "") for e in _evs
                 if str(e.get("text") or "").strip()]
        _parts = [stamp_sender(str(e.get("text") or ""), e.get("sender"))
                  for e in _evs if str(e.get("text") or "").strip()]
        if not texts:
            # No stranded steers — a pending user_msg may still strand here
            # (queued after the last loop boundary). wake_pending is the
            # ONE owner: idle+pending -> one turn, busy -> no-op.
            _inbox.wake_pending(sid, kinds=("user_msg",))
            return
        # the re-delivered turn carries the SAME identity the queue carried: the
        # first foreign sender, else the operator's own door (never a blank).
        res = _inbox.deliver(sid, "\n\n".join(_parts),
                             sender=_inbox.wake_sender(
                                 [e.get("sender") for e in (_evs or [])]))
        if not res.get("ok"):
            # loss-safe: never swallow the operator's words, and never lose WHO
            # wrote a foreign one (the re-queued steer must stay attributable).
            for _e in (_evs or [{"text": t} for t in texts]):
                _st.push_steer(sid, str(_e.get("text") or ""),
                               sender=_e.get("sender"))
            return
        _st.drop_log_texts(sid, texts)
    except Exception:  # noqa: BLE001 — a re-delivery must never break turn teardown
        pass


def _continue_goal_after_turn(sess, goal_mode, result=None, failed=False):
    """Continue the OUTER goal loop after this worker has released its turn lock.

    Normal turn verification does not own this decision. The durable goal verifier
    does: a missing/unknown verdict re-enters the goal with its concrete gaps, while
    Stop, a failed worker, a blocker, or the configured retry cap stays non-success.
    """
    if not goal_mode:
        return {"continue": False, "reason": "not_goal"}
    sid = str((sess or {}).get("id") or "")
    if not sid:
        return {"continue": False, "reason": "no_session"}
    meta = (result or {}).get("meta") if isinstance(result, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    # 2026-12-16 (operator screenshot: a goal went `paused` at the instant a
    # restart was requested): a PARKED turn is a restart drain, NOT a failure.
    # Feeding it to `goal.continue_after_verification(failed=True)` parked the
    # goal — and a paused goal is never resurrected on boot, so the turn's own
    # checkpoint (`inflight.recover`) could no longer continue it. ONE home for
    # the rule: a parked turn asks the supervisor for nothing.
    if meta.get("parked_by_shutdown"):
        return {"continue": False, "reason": "parked"}
    reason = str(meta.get("reason") or meta.get("stop_reason") or "")
    stopped = bool(is_aborted(sid) or reason == "user_stop")
    blocked = bool(meta.get("hitl") or reason in ("blocked", "approval"))
    try:
        graph = taskgraph.load(sid) or {}
        blocked = blocked or any(n.get("status") == "blocked"
                                 for n in taskgraph.plan_nodes(graph))
    except Exception:  # noqa: BLE001 — a graph read cannot turn success into a loop
        pass
    # A message already queued behind this goal will itself get a fresh audit.
    # Do not reserve a retry unless this supervisor is the one that will start it.
    if events.turn_active(sid):
        return {"continue": False, "reason": "deferred"}
    try:
        from longrun.plan import goal as goal_mod
        cfg = goal_mod.verify_config()
        decision = goal_mod.continue_after_verification(
            sid, max_rounds=cfg.get("max_auto_rounds", 10), reason=reason,
            failed=bool(failed), stopped=stopped, blocked=blocked)
        if not decision.get("continue"):
            rec = decision.get("goal")
            if rec:
                publish("goal.updated", session=sid, goal=rec,
                        verification=rec.get("verification"))
            if decision.get("reason") in (
                    "max_auto_rounds", "blocked", "user_stop", "error",
                    "no_verifier", "goal_unverified"):
                rec_verification = (rec or {}).get("verification") or {}
                publish("goal.loop", session=sid, status="paused",
                        reason=decision.get("reason"), missing=decision.get("missing")
                        or rec_verification.get("missing") or [])
            if decision.get("ask"):
                # The operator is ASKED, never left with a silent pause: the plan is
                # complete, the independent goal check did not pass, and the harness
                # will not spend another round on its own (2026-12-12).
                publish("hitl.request", session=sid, reason="goal_unverified",
                        question=("The plan is complete but the independent goal check "
                                  "did NOT pass. Keep pursuing it, close it as unverified, "
                                  "or re-aim the objective?"),
                        options=["continue", "close the goal", "re-aim the objective"],
                        open=[])
            return decision
        missing = decision.get("missing") or []
        publish("goal.loop", session=sid, status="continuing",
                round=decision.get("round"), max_rounds=decision.get("max_rounds"),
                reason=reason or "goal_verification_incomplete", missing=missing)
        turn = start_goal_turn(sid, automatic=True)
        if turn:
            return dict(decision, turn=turn)
        rec = goal_mod.pause(sid, "goal retry could not start; resume to retry")
        if rec:
            publish("goal.updated", session=sid, goal=rec)
            publish("goal.loop", session=sid, status="paused",
                    reason="retry_start_failed",
                    missing=(rec.get("verification") or {}).get("missing") or [])
        return {"continue": False, "reason": "retry_start_failed"}
    except Exception as exc:  # noqa: BLE001 — supervisor failure is never goal success
        try:
            from longrun.plan import goal as goal_mod
            rec = goal_mod.pause(
                sid, "goal supervisor failed: %s; resume after resolving it" % str(exc))
            if rec:
                publish("goal.updated", session=sid, goal=rec)
                publish("goal.loop", session=sid, status="paused",
                        reason="supervisor_error",
                        missing=(rec.get("verification") or {}).get("missing") or [])
        except Exception:  # noqa: BLE001
            pass
        return {"continue": False, "reason": "supervisor_error"}


def continue_goal_after_turn(sess, goal_mode, result=None, failed=False):
    """Public entry point for API routes that trigger the goal supervisor."""
    return _continue_goal_after_turn(sess, goal_mode, result=result, failed=failed)


GOAL_RESUME_SENDER = "goal"
GOAL_RESUME_MESSAGE = (
    "Resume the goal: continue from where you stopped, work the next open step of the "
    "plan and record its evidence. Do not ask for confirmation."
)


def _resume_message(objective, verification=None, automatic=False):
    """The text of a resumed-goal turn: the OBJECT of the goal, not a vague nudge.

    An autonomous turn wraps its message as `GOAL: <message>`, so passing a generic
    instruction made the wrapper name the instruction as the goal while the real
    objective sat further down in harness state. The objective is what the model
    must pursue, so it IS the message (bounded; the full text is in the goal block).
    """
    text = " ".join(str(objective or "").split())
    message = ("Continue pursuing this goal: " + text[:600]) if text else GOAL_RESUME_MESSAGE
    missing = [str(x) for x in (verification or {}).get("missing") or [] if str(x).strip()]
    if missing:
        heading = ("The goal verifier still needs evidence:" if automatic else
                   "The last independent GOAL verification did not pass:")
        message += ("\n%s "
                    "Continue working on these missing items, then let the goal "
                    "verifier check again:\n- " % heading
                    + "\n- ".join(missing[:6])[:1600])
    return message


def start_goal_turn(session_id, model=None, automatic=False):
    """Start ONE detached turn that PURSUES the session's ACTIVE goal.

    `POST /api/goal {action:"resume"}` used to flip the record back to `active`
    and stop there: the bar said the goal was live while no turn was running
    (operator, 2026-11-22: *"resume goal shall start the LLM to pursuit the
    goal"*). This launches the SAME turn `/goal` launches — one goal gate, one
    worker — with no HTTP client attached: `chat.user`/`chat.run` reach the feed,
    so an open page renders and follows it without a reload.

    Returns the turn id, or None when nothing can start (a deleted session, a
    goal the gate refuses, a thread that will not start). A failed start leaves
    the goal `active`, which is what makes a second `resume` meaningful.
    """
    sess = _open_session(session_id)
    if sess is None:
        return None
    objective = ""
    verification = None
    try:
        from longrun.plan import goal as _goal_mod
        rec = _goal_mod.load(session_id) or {}
        objective = rec.get("objective") or ""
        verification = rec.get("verification") or {}
    except Exception:  # noqa: BLE001 — no objective falls back to the instruction
        objective = ""
    message = _resume_message(objective, verification, automatic=automatic)
    ok, _payload = _goal_begin(sess, True, message, requested=False)
    if not ok:
        return None
    turn_id = uuid.uuid4().hex
    try:
        _start_chat_worker(
            sess, message, model, autonomous=True, goal_mode=True,
            goal_started=time.time(), sender=GOAL_RESUME_SENDER,
            detached=True, turn_id=turn_id)
    except Exception:  # noqa: BLE001 — the record stays active; retry is allowed
        return None
    return turn_id


REMAINS_SENDER = "remains"


def continue_remains_after_turn(sess, result=None, failed=False, since=None):
    """Continue the OPTIONAL REMAINS loop after this worker released its lock.

    2026-12-29 (operator: "iterative error minimization", OPTIONAL modality). A
    normal chat turn whose closing answer carries a NON-EMPTY ``**REMAINS**``
    block (the reply format the *Operating discipline* prompt pins) starts ONE
    new detached turn on the SAME session carrying those open items, repeating
    until REMAINS reads ``nothing`` or ``turn_verify.remains_max_rounds`` is hit.
    Off by default, so a normal turn never spawns an extra turn.

    Non-goal turns only: the durable goal supervisor owns goal turns
    (``_continue_goal_after_turn``), and the two loops must not both fire. The
    decision is pure — ``plan.remains_loop.decide`` reads the answer and the
    per-session round counter but never writes; a round is charged (``bump``)
    only once a turn really started, and the chain is cleared (``reset``) the
    moment REMAINS reads empty.

    2026-12-30 (operator: the loop must CONVERGE and never run silently): (a) a
    REAL request begins a fresh task, so the chain is cleared BEFORE the decision
    — ``remains_max_rounds`` bounds CONSECUTIVE auto-continuation turns of ONE
    task, never a lifetime total; (b) ``decide`` first verifies each item against
    reality and, when nothing genuinely open is left, STOPS (``remains_resolved``);
    (c) when the loop stops — resolved or cap reached — the operator is TOLD
    (event + a line in the feed), so a stop is never silent.
    """
    if failed:
        return {"continue": False, "reason": "failed"}
    sid = str((sess or {}).get("id") or "")
    if not sid:
        return {"continue": False, "reason": "no_session"}
    meta = result.get("meta") if isinstance(result, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    if meta.get("parked_by_shutdown"):
        return {"continue": False, "reason": "parked"}
    # A message already queued behind this turn gets its own audit — do not
    # stack a REMAINS turn on top of it (same rule the goal supervisor uses).
    if events.turn_active(sid):
        return {"continue": False, "reason": "deferred"}
    text = str((result or {}).get("content") or "") if isinstance(result, dict) else ""
    try:
        from longrun.plan import remains_loop
    except Exception:  # noqa: BLE001 — a missing module is simply a disabled loop
        return {"continue": False, "reason": "no_module"}
    # PER TASK (2026-12-30): a real request opens a fresh chain. A harness
    # continuation turn (this session's own REMAINS re-open) extends the current
    # one, so the cap counts CONSECUTIVE auto-continuations of ONE task.
    if not _is_remains_continuation(sess):
        remains_loop.reset(sid)
    # 2026-12-31 (mandate G1): a PROBE / live-TEST session is NEVER reopened — its
    # rests are OBSOLETE, not work. The mark lives on the session NAME or its FIRST
    # user message (OBSPROBE / livetest) and `remains_loop` owns the ONE spelling.
    decision = remains_loop.decide(sid, text, probe=_session_is_probe(sess))
    # 2026-12-31 (mandate): reconcile the turn's harness-OBSERVED failures with
    # the agent's own closing block — a forgetful close must lose nothing. Any
    # failure the block omits is appended to the items the loop consumes and
    # filed in the autodebug register (see `_reconcile_remains_failures`).
    decision = _reconcile_remains_failures(sid, text, decision, since=since)
    if not decision.get("continue"):
        reason = decision.get("reason")
        if reason == "remains_empty":
            remains_loop.reset(sid)
        elif reason in ("remains_resolved", "remains_max_rounds", "probe_session"):
            # Report EVERY stop: the operator asked that the loop never run
            # silently to its bound (2026-12-30). 2026-12-31 (mandate G): the stop
            # also carries the DISCARDED items with their recorded reason —
            # `obsolete` for a probe session, `moot_capability_present:…` for an
            # item that asks for a capability the catalogue already provides.
            publish("remains.loop", session=sid, status="stopped", reason=reason,
                    closed=decision.get("closed"),
                    items=decision.get("items") or [],
                    resolved=decision.get("resolved") or [],
                    discarded=decision.get("resolved") or [],
                    rounds=decision.get("rounds"),
                    max_rounds=decision.get("max_rounds"))
        return decision
    started = start_session_turn(sid, decision.get("message") or "",
                                 sender=REMAINS_SENDER)
    if not isinstance(started, dict) or not started.get("ok"):
        return {"continue": False, "reason": "start_failed"}
    remains_loop.bump(sid)
    publish("remains.loop", session=sid, status="continuing",
            round=decision.get("rounds"),
            max_rounds=decision.get("max_rounds"),
            items=decision.get("items") or [])
    return dict(decision, turn=started.get("turn_id"))


def _reconcile_remains_failures(sid, text, decision, since=None):
    """Reconcile the turn's harness-OBSERVED failures with the agent's close.

    2026-12-31 (mandate): the harness journals every tool result, so it KNOWS
    the turn's failed calls — regardless of whether the model wrote a REMAINS
    line about them. Any failure the closing block does NOT name is (a) appended
    to the items the loop consumes, so a forgetful close still continues on it,
    and (b) filed in the autodebug register (dedup by slug), so no observed
    failure is lost even when the loop is OFF. A MISSING closing block while
    failures occurred is filed as the loop's own blind spot. The convergence
    rules (2026-12-30) and the register FORMAT are untouched. Never raises.
    """
    if not sid:
        return decision
    try:
        from longrun.plan import remains_loop, remains_reconcile as _rr
    except Exception:  # noqa: BLE001 — a missing module is simply no reconcile
        return decision
    try:
        fails = _rr.turn_failures(sid, since=since)
        # 2027-01-01 (evolve.review): the diagnostics scan is read ONCE here and
        # passed in, so the close hot path never pays a second git scan per loop
        # iteration; a broken scan is logged by the module, never silently []
        # (that used to make `REMAINS: nothing` legal exactly when the check broke).
        try:
            from longrun.core import diagnostics as _diag
            _issues = _diag.worktree_issues()
        except Exception as _exc:  # noqa: BLE001 — a scan failure is surfaced, not fatal
            try:
                from longrun.plan import remains_reconcile as _rr2
                _rr2.note_scan_failure(_exc)
            except Exception:  # noqa: BLE001
                pass
            _issues = None
        rec = _rr.reconcile(text, fails, unmerged=_issues)
    except Exception:  # noqa: BLE001 — a reconcile hiccup must never break a turn
        return decision
    # 2026-12-31 (autodebug 20261231-2140): an UNMERGED branch with no
    # disposition is a REMAINS item too, so the early return must look at BOTH
    # kinds of missing thing — a turn with no failed calls can still have left
    # branches outside the trunk, and that close may not read `nothing`.
    if not rec.get("missing") and not rec.get("unmerged_branches"):
        return decision
    if rec.get("missing"):
        try:
            from longrun.agent import agent as _agent
            _agent.register_unreported_failures(sid, rec)
        except Exception:  # noqa: BLE001 — a register write must never break a turn
            pass
    try:
        publish("remains.unreported_failures", session=sid,
                failures=len(rec.get("missing") or []),
                unmerged_branches=len(rec.get("unmerged_branches") or []),
                blind_spot=rec.get("blind_spot"),
                closing_block=rec.get("closing_block"),
                items=rec.get("items") or [])
    except Exception:  # noqa: BLE001 — the event must never break a turn
        pass
    if decision.get("continue") and rec.get("items"):
        items = list(decision.get("items") or []) + rec["items"]
        decision = dict(decision, items=items, message=remains_loop.message(items))
    return decision


def _is_remains_continuation(sess):
    """True when the turn just closed was a REMAINS re-open, not a real request.

    The mark is the ONE in ``remains_loop.CONTINUATION_PREFIX`` — never
    re-spelled here. Read from the session's LAST user message (the turn's own
    request); a session with no user message is not a continuation.
    """
    try:
        from longrun.plan import remains_loop
        for m in reversed(list((sess or {}).get("messages") or [])):
            if isinstance(m, dict) and m.get("role") == "user":
                return remains_loop.is_continuation_message(str(m.get("content") or ""))
    except Exception:  # noqa: BLE001 — a bad read is simply "not a continuation"
        pass
    return False


def _session_is_probe(sess):
    """True when the session NAME or its FIRST user message marks a probe/test (G1).

    2026-12-31 (mandate G): a probe / live-test session exists to EXERCISE the
    harness, never to carry open work — its REMAINS rests close as OBSOLETE. The
    mark (`OBSPROBE` / `livetest`) is spelled ONCE in `remains_loop.is_probe_session`.
    """
    try:
        from longrun.plan import remains_loop
    except Exception:  # noqa: BLE001 — a missing module is simply "not a probe"
        return False
    name = str((sess or {}).get("title") or (sess or {}).get("name") or "")
    first = ""
    for m in ((sess or {}).get("messages") or []):
        if isinstance(m, dict) and m.get("role") == "user":
            first = str(m.get("content") or "")
            break
    return remains_loop.is_probe_session(name, first)


_continue_remains_after_turn = continue_remains_after_turn


class _DiscardTurnFrames:
    """A detached worker publishes to the durable feed, not a private queue."""

    def put(self, item):
        pass


#: The ONLY frame kinds a delegated turn may republish into its launching chat.
#: Everything else belongs to the WORKER's own turn state machine: `chat.run` flips
#: the session running marker, `chat.done`/`chat.final`/`chat.stream.end` CLOSE a
#: turn, and `cost.*` bills it. Copying one of those into the parent would close or
#: re-open the LAUNCHING turn — the opposite of the fix.
_BRIDGED_KINDS = frozenset((
    "tool.call", "tool.result", "tool.output", "tool.blocked",
    "agent.thought", "agent.think", "agent.finish",
    "subagent.start", "subagent.done",
    # The worker's TODO frames. Without these the launching chat painted the todo
    # CARDS (tool.call/result) but never the plan itself, so its Plan panel and task
    # strip stayed empty while the transcript showed the groups. Same session rewrite
    # as every other bridged kind — the frames are read, never turned into turn state.
    "graph.node.added", "graph.node.updated",
))


def parent_bridge(parent_session, agent=None, subjob=None, job=None):
    """The emitter that republishes a DELEGATED turn's frames into the LAUNCHING chat.

    WHY (measured 2026-12-12): a job worker's turn runs on the WORKER's session, so
    every frame it emits (`tool.call`, `tool.result`, `agent.thought`) is published
    with `session=<worker>`. A browser watching the chat that LAUNCHED the job
    therefore saw a silent fan-out: whole minutes of tool work with no card, no
    command, no observation — the only evidence was the job record afterwards.
    The subagent path already solves the same problem (`subagent.spawn._tagged`
    forwards the child's frames to the PARENT's emitter with `subagent_id`), and the
    WebUI paints a frame carrying `subagent_id` NESTED under its dispatch card
    instead of as a top-level row. This applies the same contract to job workers:
    same kind, parent session, worker identity, so NO new UI path is needed.

    `parent_session` is the chat to paint into; empty/None disables the bridge (a
    manual operator turn has no parent). Returns None in that case, so a caller can
    pass the result straight to `parent_event=` and get the old behaviour.
    """
    pid = str(parent_session or "").strip()
    if not pid:
        return None
    tag = "job-%s" % (subjob or job or agent or "worker")

    def _emit(kind, data=None):
        d = dict(data or {})
        wsid = str(d.get("session") or "").strip()
        if wsid and wsid == pid:
            return          # already in the parent chat: never draw it twice
        d["session"] = pid
        d["worker_session"] = wsid
        d["worker_agent"] = str(agent or "")
        if subjob:
            d["subjob"] = subjob
        if job:
            d["job"] = job
        d["delegated"] = True
        d["subagent_id"] = d.get("subagent_id") or tag
        # The worker's `turn_id` is NOT the parent turn's: leaving it on the frame
        # makes the parent's live channel drop it as "another turn's event".
        d.pop("turn_id", None)
        try:
            publish(kind, **d)
        except Exception:  # noqa: BLE001 — a bridge must never fail the worker turn
            pass

    return _emit


def _draining():
    """True while a restart drain is in progress (new turns must be refused).

    2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE"):
    a turn started during a drain could never finish — the process is leaving.
    Refusing with 503 (before the user message is appended) is honest; the
    message is never persisted, never orphaned.
    """
    try:
        from longrun.core import shutdown as _shutdown
        return _shutdown.requested()
    except Exception:  # noqa: BLE001 — a probe must never block a turn
        return False


def _start_chat_worker(sess, message, model, mark=None, autonomous=False, jid=None,
                       sender=None, subjob=None, plan_only=False, sender_session=None,
                       goal_mode=False, goal_started=None, max_steps=None,
                       headless=False, detached=False, turn_id=None, on_finish=None,
                       parent_event=None):
    """SSE producer for one chat request on `sess`.

    Contract (JAG-51): the caller has already appended the `user` message and
    passes `mark = session_mark(sess)` (the index captured just before it). Every
    exit path of this generator — reply, router error, warm-up error — leaves the
    session with a matching `assistant` message: a failed stream persists an
    explicit assistant error turn *and* emits the `error` SSE event, so a
    streamed request can never leave an orphan `user` message behind.

    `jid` (JAG-301): the job (JN) this turn belongs to, or None for a manual
    turn. It is written onto the session's task graph for THIS turn only, so a
    previous job's tag can never linger on a later, unrelated todo.

    `sender` / `subjob` (JAG-322): a turn TRIGGERED BY ANOTHER AGENT, not the
    human. When a job's coordinator delegates a subjob, the worker's turn must be
    attributed ("Delegation from A8 (Master) · J6.1") instead of showing up as the
    operator's own message. Both fields ride on the persisted user message and are
    rendered by the WebUI; a manual turn leaves them None ("YOU").

    `plan_only` (JAG-344): a turn that DECOMPOSES rather than works — the job
    coordinator's planning turn. It keeps a tight real-tool budget and NEVER
    enters the keepgoing continuation loop, so the master cannot complete the
    whole job itself instead of delegating it to the team.
    """
    # 2026-01-01 (operator: a message he did not type must never read as his own).
    # ONE derivation for the row this turn writes: the CONTENT names the sender so
    # the MODEL reads who wrote it, and the META records it so the WebUI labels the
    # bubble instead of painting YOU (it now fails CLOSED on an absent source).
    # A harness-authored text that already carries its envelope (the REMAINS
    # re-open, the restart continuation) is read back, never re-stamped.
    # the RAW value feeds the meta (a dict keeps the bare-id convention the
    # transcript already stores); the LABEL feeds the content envelope.
    # 2026-01-01 (operator order follow-up): an undeclared IN-PROCESS caller must
    # NOT inherit the operator token — it fails CLOSED to `internal` (its own
    # label, harness-marked in the content). The operator default is reachable
    # only from the doors that ARE the operator's own HTTP call, and those now
    # declare `sender=OPERATOR_SRC` at the call site.
    _snd_raw = resolve_sender(sender, sender_session, message)
    _snd = sender_name(_snd_raw) or INTERNAL_SRC
    message = stamp_sender(
        message, _snd,
        harness=(message.lstrip().startswith(HARNESS_MARK)
                 or _snd == INTERNAL_SRC))
    q = _DiscardTurnFrames() if detached else queue.Queue()
    done = {"flag": False}
    since = mark if mark is not None else max(0, session_mark(sess) - 1)
    # JAG-181: register this turn as ACTIVE for its session, capturing the feed id
    # at turn start, so a re-attaching client can replay the whole turn.
    # JAG-299: a unique token per turn — the worker must only clear the
    # registration IT created. Two overlapping requests on one session (the second
    # blocks on the turn lock) used to have the first worker's exit pop the
    # SECOND turn's registration, so /api/chat/live reported idle and /api/chat/
    # attach could not resume a turn that was in fact still running.
    _turn_tok = object()
    # 2026-12-26: the streaming turn's ORIGIN → `chat.run.started_ts`, so the client clock is continuous.
    _turn_origin = time.time()
    events.register_active(sess["id"],
                           {"ev0": feed_seq(), "ts": _turn_origin, "started_ts": _turn_origin, "tok": _turn_tok},
                           turn_id=turn_id)
    # 2026-11-10: the streaming path registers here directly (not via turn_begin),
    # so the durable inflight mirror is written here too (core/inflight.py).
    try:
        from longrun.core import inflight as _inflight
        _inflight.begin(sess["id"], _turn_tok, started_ts=_turn_origin)
    except Exception:  # noqa: BLE001 — bookkeeping must not break a turn
        pass
    # 2026-12-31 (operator): a running turn owns a durable CHECKPOINT from its
    # FIRST instant, not only from the loop's own `turnstate.begin` inside
    # `agent.chat_once`. A restart landing before that first checkpoint left the
    # turn with no continuable state, so boot fell back to the orphan path: an
    # error banner plus a resume that restarted the clock at 0s ("Worked for
    # 0.0s · N steps"). With the checkpoint written at turn start, boot resumes
    # THIS turn in place, silently, with continuous counters and account.
    try:
        from longrun.core import turnstate as _turnstate_start
        _turnstate_start.begin(sess["id"], started_ts=_turn_origin)
    except Exception:  # noqa: BLE001 — a checkpoint must never break a turn
        pass
    # JAG-431q / W1: drop any abort LEFT OVER from a previous turn AT TURN START —
    # before the planner/graph/answer emit their own model calls — but KEEP a Stop
    # the operator pressed DURING this turn (a Stop in the planner window used to be
    # wiped here and the whole turn ran anyway: "Stop does nothing"). Only an abort
    # stamped BEFORE `_turn_started` is stale.
    clear_stale_abort(sess["id"], time.time())
    # 2026-12-31: an explicit operator turn WAKES a stopped session — the durable
    # stop is cleared and the wake-up is an attributable event, never a silent
    # resurrection (a stop is not a permanent brick).
    try:
        from longrun.util import steering as _steering_react
        _steering_react.reactivate(sess["id"], by="operator")
    except Exception:  # noqa: BLE001 — never block a turn on the wake-up notice
        pass

    def _delta(channel, text):
        # 2026-11-01: publish FIRST (it returns the durable event) and announce it
        # on the turn stream with `id:` — the client remembers the last delta id so
        # a recovery re-attach can resume from there instead of replaying (and
        # duplicating) the whole turn.
        if turn_id:
            ev = publish("chat.delta", session=sess["id"], channel=channel, text=text,
                         turn_id=turn_id)
        else:
            ev = publish("chat.delta", session=sess["id"], channel=channel, text=text)
        eid = (ev or {}).get("id")
        q.put(("id: %d\n" % eid if eid else "") + "event: chat.delta\ndata: %s\n\n" % json.dumps(
            {"session": sess["id"], "channel": channel, "text": text}, ensure_ascii=False))

    _coalesce = ThinkCoalescer(_delta)

    def on_delta(channel, text):
        _coalesce.feed(channel, text)

    def worker():
        nonlocal sess, since
        _worker_failed = False
        # JAG-201: serialise turns on this session (see _turn_lock).
        # 95f4c5eabcd6: BIND the lock object here. `delete_session` pops the per-session lock
        # out of the registry, so releasing through a fresh `_turn_lock(sid)` lookup
        # built a NEW, un-acquired lock and `release()` raised inside this worker's
        # `finally` — a traceback from a turn that was already over, and a release
        # that never ran on the object actually held.
        _lock = events.turn_lock(sess["id"])
        _lock.acquire()
        from longrun.core import events as event_log
        event_log.set_turn_event_context(sess["id"], turn_id)
        target = model
        goal_reply = None

        def _emit(kind, **d):
            # graph/model events go to BOTH this chat stream and the feed, so
            # the WebUI can render the task graph live either way.
            # 2026-11-01: publish first and carry its durable id on the frame, so a
            # client that lost the socket can re-attach from that exact point.
            if turn_id:
                d.setdefault("session", sess["id"])
                d.setdefault("turn_id", turn_id)
            ev = publish(kind, **d)
            eid = (ev or {}).get("id")
            q.put(("id: %d\n" % eid if eid else "") + "event: %s\ndata: %s\n\n" % (
                kind, json.dumps(d, ensure_ascii=False)))
            # 2026-12-12: a DELEGATED turn republishes the same frame into the chat
            # that launched it (see `parent_bridge`), so the operator SEES the work
            # instead of a silent fan-out. Forwarded AFTER the local publish, so a
            # failure in the bridge can never cost the worker its own frame.
            #
            # WHITELIST, not everything: `chat.run`/`chat.done`/`chat.final`/
            # `chat.stream.end`/`cost.*` belong to THIS turn's state machine. Copying
            # one into the parent would close or re-open the LAUNCHING turn.
            if parent_event is not None and kind in _BRIDGED_KINDS:
                parent_event(kind, d)

        # JAG-1: a tool that prints WHILE it runs (shell) reaches the browser
        # through THIS stream — the one the page renders its own turn from — not
        # only the durable feed. Registering the sink here is what makes the card
        # fill live instead of staying blank until `tool.result`.
        set_turn_sink(sess["id"], _emit)

        try:
            # JAG-201: the transcript read-modify-write happens INSIDE the lock —
            # reload the session, then append this turn's user message. Doing it in
            # the request thread (as before) let two concurrent streaming turns
            # overwrite each other (lost update).
            _fresh = load_session(sess["id"])
            if _fresh:
                sess = _fresh
            sess = prepare_session_for_turn(sess, model or sess.get("model"))
            since = session_mark(sess)
            # JAG-426: anchor this turn so it can be rewound. It MUST run INSIDE the
            # turn lock and AFTER the authoritative `since` is known (JAG-201): a
            # mark created in the request thread raced a concurrent turn on the same
            # session and reused an idempotency key, so the anchor pointed at the
            # wrong message (or the wrong snapshot). Same rule as the sync path.
            try:
                from longrun.memory import rewind as _rewind
                _rewind.mark(sess["id"], since, label="turn %s" % since)
            except Exception:  # noqa: BLE001 — an anchor must never break the turn
                pass
            # 2026-12-16 (operator: "in all cases the runs shall survive
            # restarts"): a re-dispatched job re-sends the SAME delegation into a
            # session whose tail is still that turn's unanswered `user` row (the
            # restart killed the turn before any reply). Appending a second copy
            # would duplicate the aim in the transcript, so the existing row owns
            # the turn and `since` is anchored on it.
            _msgs = sess.get("messages") or []
            _tail = _msgs[-1] if _msgs else None
            _dup_user = (
                isinstance(_tail, dict) and _tail.get("role") == "user"
                and str(_tail.get("content") or "") == str(message or "")
                and str(_tail.get("subjob") or "") == str(subjob or "")
                and str(_tail.get("sender") or "") == str(sender or "")
                and str(_tail.get("sender_session") or "")
                == str(sender_session or ""))
            _meta = sender_meta(_snd_raw, subjob=subjob,
                                sender_session=sender_session)
            if _dup_user:
                since = len(_msgs) - 1
            else:
                # The operator's own turn records the token that PROVES it
                # (`sender:"operator"`): the WebUI fails closed on a blank.
                append_message(sess, "user", message, meta=_meta)
            # JAG-465: `sender_session` is the ORIGINATING chat (the dispatcher's
            # session), so both chats can hyperlink to the exact point of the other
            # one — the teammate back to the dispatch card, the dispatcher forward
            # to this assignment.
            _user_fields = {"session": sess["id"], "text": message, "sender": sender, "subjob": subjob, "sender_session": sender_session}
            # the DERIVED identity (the operator's own door proves itself with the
            # shared token) — never a blank source, which the WebUI fails closed on.
            _user_fields["sender"] = _meta.get("sender")
            if turn_id:
                _user_fields["turn_id"] = turn_id
            publish("chat.user", **_user_fields)
            # v0.5.1 warm-up: resolve the target alias and, if it is cold, emit
            # `model.loading` and load it *before* the first token instead of
            # letting the client stall silently on the router's autoload.
            # 2026-11-15: the session's pinned model is the model of its turn —
            # `prepare_session_for_turn` above already budgets for it. The chat
            # route used to ignore the pin unless the CLIENT sent the model, so a
            # headless/API caller (forge, a curl) silently answered with the chat
            # role's default while the UI, the prompt and the run ledger all said
            # something else (`routing.turn_model` is the documented one source).
            _pin = (sess or {}).get("model")
            target = (model or
                      (_pin if _pin and not routing.is_dynamic_ref(_pin) else None) or
                      routing.pick("chat") or default_model())
            trace = RunTrace("chat", goal=message[:120], model=target, session=sess["id"])
            trace.span("chat.stream", session=sess["id"])
            q.put("event: chat.run\ndata: %s\n\n" % json.dumps(
                {"run_id": trace.id, "session": sess["id"],
                 "started_ts": _turn_origin}))
            # JAG-323: mirror the turn START onto the GLOBAL feed (chat.done already
            # is). Without it, a turn this browser did not begin — a headless job or
            # routine turn — never flipped the session's "running" marker, so the
            # session looked idle while the model burned GPU ("phantom run").
            _run_fields = {"run_id": trace.id, "session": sess["id"],
                           "started_ts": _turn_origin}
            if turn_id:
                _run_fields["turn_id"] = turn_id
            publish("chat.run", **_run_fields)
            try:
                # JAG-71: only a LOCAL model has a warm-up (/models/load); remote
                # providers are called directly with no loading step.
                if target and local_ref(target):
                    loaded, _m = model_loaded(target)
                    if not loaded:
                        ensure_model(target, on_event=_emit)
                # JAG-63: the graph is keyed by SESSION = the persistent task
                # list for this task. It survives every message, compaction and
                # restart; a NEW task (previous list fully done) starts fresh.
                # JAG-65: the todo list is authored INLINE by the model on its own
                # first response (harness action `write_todos`) — exactly like
                # Claude Code / Deep Agents. There is NO separate planner call:
                # that extra round-trip was dead air before any reply and fed the
                # model only the raw user message, so it parroted it back as steps.
                gkey = sess["id"]
                _existing = taskgraph.load(gkey)
                if _existing and taskgraph.all_done(_existing):
                    # JAG-194: a finished task starts a NEW plan. We bump `plan`
                    # instead of hard-resetting the graph: keeping the old nodes
                    # (with their unique ids) is what lets the transcript's old
                    # cards resolve to the right node on reload instead of a
                    # relabelled/reused id.
                    taskgraph.begin_plan(_existing)
                # JAG-301: the job tag belongs to THIS turn. A job turn passes its
                # `jid`; a manual turn passes None — so a finished job's tag never
                # lingers on the session and mislabels a later, unrelated todo.
                # JAG-324: the SUBJOB tag rides alongside, so each todo an agent
                # creates is embraced by the (jid, subjob) it was produced for.
                if _existing is not None:
                    _existing["jid"] = jid
                    _existing["subjob"] = subjob
                    taskgraph.save(_existing)
                _turn_since = time.time()   # window for the failure reconcile (mandate 2026-12-31)
                goal_result = chat_once(sess, message, target, on_delta, trace=trace,
                                        on_event=_emit, autonomous=autonomous,
                                        plan_only=plan_only, goal_mode=goal_mode,
                                        goal_started=goal_started, max_steps=max_steps,
                                        headless=headless)
                goal_reply = (goal_result[0] if isinstance(goal_result, tuple)
                              and goal_result else goal_result)
                # JAG-431n: the JAG-76 "guarantee a plan" fallback is GONE.
                #
                # It ran a planner model call AFTER the turn had already answered,
                # so its steps described work that was already DONE (or never
                # attempted) — and nobody ever executed or closed them (JAG-173
                # forbids auto-closing). They dangled as OPEN todos forever and the
                # next turn's JAG-189 "stale plan" rule (user_pivot) exempted them
                # from the JAG-402 close-todo enforcement, so they were never
                # cleaned up. Proven on kb-agent/55a29fae70cb: the reply landed at
                # t=1791835170.33 and `graph.node.added` fired at t=1791835195..200
                # — 3 orphan todos created ~25 s AFTER the answering turn.
                #
                # The harness contract is "the MODEL authors the list, then executes
                # and closes each step with evidence" (JAG-65/173/402). A
                # retrospective plan is a fake surface, not a task list — and the UI
                # must show what is real (a graph is empty until the model writes
                # todos, or the operator adds one). No separate planner call.

                # JAG-63: do NOT finalize the task list at the end of every
                # message — that forced every open node to 'done' and is exactly
                # why the list could never persist. Nodes close only with real
                # evidence (or explicitly by the user).
                trace.finish("done")
            except Exception as e:
                trace.finish("error")
                raise
        except Exception as e:
            _worker_failed = True
            # JAG-51: a failed stream must still leave a trace in the session —
            # persist the explicit assistant error turn, then tell the client.
            # 2026-12-08: a failure OUTSIDE the model call (a harness bug) used to be
            # reduced to the same "review your provider settings" sentence with NO
            # traceback anywhere. Record the real exception first, on its own event.
            try:
                from longrun.core import diagnostics as _diag
                _diag.record_failure(e, sess["id"], where="chat.stream",
                                     run=getattr(trace, "id", None))
            except Exception:  # noqa: BLE001 — a record must never mask the failure
                pass
            issue = _chat_failure_issue(e, sess["id"], target)
            try:
                # 2026-12-13: the turn ENDED in error — forget its checkpoint,
                # or boot would resurrect a turn that already answered with an
                # error. (A parked turn never reaches this path.)
                from longrun.core import turnstate as _turnstate_x
                _turnstate_x.drop(sess["id"])
            except Exception:  # noqa: BLE001
                pass
            ensure_reply_persisted(sess, since, error=issue["message"], model=target)
            try:
                from longrun.model import runmetrics
                runmetrics.finish(sess["id"], outcome="error", stop_reason="error",
                                  model=target, error=issue.get("message"),
                                  code=issue.get("code"))
                publish("run.metrics", session=sess["id"],
                        metrics=runmetrics.get(sess["id"]))
            except Exception:  # noqa: BLE001
                pass
            q.put("event: error\ndata: %s\n\n" % json.dumps(
                {"error": issue["message"], "diagnostic": issue,
                 "session": sess["id"], "stored": True},
                ensure_ascii=False))
        finally:
            # RH-12 (audit 2026-11-03): the release below must NOT depend on the
            # cleanup above succeeding. `_coalesce.flush()` re-emits the last CoT
            # chunk through `publish`, which writes to the event store; a full or
            # locked store raises, and with the old order that exception skipped
            # `_turn_lock(...).release()` — the session's lock then stayed held by a
            # DEAD worker, so every later turn for that session blocked forever on
            # `acquire()`, AND `q.put(None)` never ran (the client's stream hung on a
            # turn that was already over). `ThinkCoalescer.flush` does not guard its
            # `_emit` (core/sse.py), so the failure is reachable.
            try:
                _coalesce.flush()  # JAG-265: emit any coalesced CoT tail before closing
                _missing_reply = None
                if detached:
                    _missing_reply = ensure_reply_persisted(
                        sess, since, error="stream ended without a reply", model=target)
                    if _missing_reply:
                        _worker_failed = True
                        publish("chat.error", session=sess["id"], turn_id=turn_id,
                                error="stream ended without a reply", stored=True)
                # 2026-12-28: an empty-reply fallback must not run the goal
                # verifier/completion — it can only turn a failure into success.
                if not _missing_reply:
                    _goal_end(sess, goal_mode)   # G-1: complete only on real plan evidence
            except Exception:
                _worker_failed = True
                raise
            finally:
                done["flag"] = True
                q.put(None)
                # JAG-181: the turn is over — no longer "attachable".
                # JAG-299: only clear OUR registration; a newer turn may have replaced it.
                # ccc7b4cd2475: ONE choke point — `turn_end` owns the release AND the `doing`
                # correction (no step may claim to run when no turn does). It is the
                # same release semantics this block had, so the manual pop is gone.
                # `publish_done=False`: this path already ships its own terminal
                # frame, and a second `chat.done` on the feed would close the
                # re-attach stream of a LATER turn early.
                # 95f4c5eabcd6: `turn_end` publishes too, so it is wrapped like the cleanup
                # above — a raising turn_end must not skip the release and leave the
                # session wedged on a dead worker (the RH-12 failure, one line down).
                try:
                    turn_end(sess["id"], _turn_tok, publish_done=False)
                finally:
                    _lock.release()  # JAG-201: allow the next turn
                    try:
                        # 2026-12-12 (operator: "you never exit from an end goal
                        # session ... i had to reload window to fix"): the terminal
                        # frame was published ONLY when `turn_id` was set. With none,
                        # NOTHING closed the live stream — `turn_end` runs with
                        # `publish_done=False`, and `chat_attach_gen` is the only
                        # other producer of `event: done`. The page therefore stayed
                        # in run mode until a reload. The terminal frame is
                        # UNCONDITIONAL; `turn_id` is simply omitted when unknown.
                        publish("chat.stream.end", session=sess["id"],
                                **(({"turn_id": turn_id}) if turn_id else {}))
                        if turn_id and on_finish:
                            on_finish("failed" if _worker_failed else "finished")
                    finally:
                        event_log.set_turn_event_context(None, None)
                        # 2026-12-13: a PARKED turn (restart drain) is not a
                        # failure and must not spawn a goal continuation — the
                        # goal continues on boot with its state intact.
                        if goal_mode:
                            # 2026-12-16 (operator screenshot: a goal went `paused`
                            # at the instant a restart was requested): a PARKED turn
                            # is not a failure — `_continue_goal_after_turn` owns
                            # that rule in ONE place and returns "parked" without
                            # touching the goal; `inflight.recover` continues the
                            # turn from its checkpoint on boot.
                            _continue_goal_after_turn(
                                sess, True, result=goal_reply,
                                failed=_worker_failed)
                        elif (not _worker_failed and not plan_only
                              and not headless and jid is None and subjob is None):
                            # 2026-12-29: the OPTIONAL REMAINS loop (off by
                            # default, `turn_verify.remains_loop`). A normal chat
                            # turn that closed with a non-empty **REMAINS** block
                            # starts ONE new detached turn on the SAME session
                            # carrying those open items. Internal turns (a job
                            # tag, a delegation, the plan-only coordinator, a
                            # headless caller) are excluded, and a goal turn is
                            # owned by the goal supervisor above.
                            try:
                                continue_remains_after_turn(sess, result=goal_reply,
                                                            since=_turn_since)
                            except Exception:  # noqa: BLE001 — never wedge a turn
                                pass
                        # 2026-12-09: a steer/notice stranded by this turn must run.
                        try:
                            _redeliver_stranded_steers(sess)
                        except Exception:  # noqa: BLE001
                            pass

    t = threading.Thread(target=worker, daemon=True)
    try:
        t.start()
    except Exception:
        turn_end(sess["id"], _turn_tok, publish_done=False)
        raise
    def finish_stream():
        if not t.is_alive():
            try:
                # 2026-12-13: a dead worker with a NON-parked checkpoint means
                # the turn died without reaching an end — the explicit error
                # turn below ends it, so its checkpoint must go too. A PARKED
                # turn is untouched: it continues on boot.
                from longrun.core import turnstate as _turnstate_f
                _ts = _turnstate_f.load(sess["id"]) or {}
                if _ts and _ts.get("state") != "parked":
                    _turnstate_f.drop(sess["id"])
            except Exception:  # noqa: BLE001
                pass
            ensure_reply_persisted(sess, since, error="stream ended without a reply")
    return t, q, finish_stream


def start_session_turn(sid, message, mode="", model=None, max_steps=None,
                       headless=False, sender=None, subjob=None, sender_session=None,
                       turn_id=None, on_finish=None):
    """Start ONE detached chat turn on `sid` — the ONE starter shared by callers.

    This is the general entry point the Telegram channel uses to make a DM behave
    exactly like a WebUI message: it opens the session, settles goal mode, then
    hands the work to the SAME `_start_chat_worker(detached=True)` the HTTP route
    uses — so the transcript, tool cards, events and approvals are identical, not
    a parallel implementation. It carries NO idempotency of its own: the caller
    owns its dedupe (`/api/chat/start` keys on `idempotency_key`; the Telegram
    channel on Telegram's `update_id`).

    Returns `{ok, session, turn_id, goal_mode}` or
    `{ok: False, status, error}` (the status the HTTP route would have sent).
    """
    if _draining():
        return {"ok": False, "status": 503,
                "error": "service is restarting — turn not started, nothing was "
                         "entered and nothing was lost"}
    sess = _open_session(sid)
    if sess is None:
        return {"ok": False, "status": 404, "error": "session was deleted"}
    requested = mode == "goal"
    goal_mode = _goal_mode_of(sess, requested)
    ok, payload = _goal_begin(sess, goal_mode, message, requested=requested)
    if not ok:
        out = {"ok": False, "status": 409, "error": "goal refused"}
        if isinstance(payload, dict):
            out.update(payload)
            out.setdefault("error", payload.get("error") or "goal refused")
        return out
    turn_id = turn_id or uuid.uuid4().hex
    _start_chat_worker(
        sess, message, model, autonomous=requested, goal_mode=goal_mode,
        goal_started=time.time() if goal_mode else None, max_steps=max_steps,
        headless=bool(headless),
        # 2026-01-01 (operator order follow-up): THIS starter is the operator's own
        # streaming door (the WebUI composer, the CLI). The worker now fails CLOSED
        # on an undeclared caller, so the operator default is opted in HERE and
        # only here; a caller with a real identity (Telegram, agent-model) declares
        # it instead.
        sender=(sender or OPERATOR_SRC), subjob=subjob,
        sender_session=sender_session, detached=True, turn_id=turn_id,
        on_finish=on_finish)
    return {"ok": True, "session": sess["id"], "turn_id": turn_id,
            "goal_mode": goal_mode}


def chat_stream_gen(sess, message, model, mark=None, autonomous=False, jid=None,
                    sender=None, subjob=None, plan_only=False, sender_session=None,
                    goal_mode=False, goal_started=None, max_steps=None,
                    headless=False, parent_event=None):
    t, q, finish_stream = _start_chat_worker(
        sess, message, model, mark, autonomous, jid, sender, subjob, plan_only,
        sender_session, goal_mode, goal_started, max_steps, headless,
        parent_event=parent_event)
    # v0.6.1 (JAG-48): no keep-alive here — one `done`, then the generator is
    # exhausted and sse_response closes the connection.
    try:
        yield from sse_pump(q, t, idle_timeout=CHAT_STREAM_IDLE or None, heartbeat=True)
    finally:
        # JAG-51 safety net: if the producer is already gone without a reply
        # (e.g. the pump gave up on silence), still leave an assistant trace.
        # While the worker is alive it owns the persistence — never double-write.
        finish_stream()


# JAG-431r8: the re-attach stream must replay the SAME render events the live
# own-turn stream carries — otherwise a turn the browser did not begin (a job, a
# routine, another tab) showed only the answer text and NO tool cards / harness
# injects / todo-node updates until it finished (a reload). The client renders
# them live and rebuilds from the durable transcript on `done` (clear first), so
# nothing is duplicated.
_ATTACH_KINDS = (
    "chat.run", "chat.delta", "chat.done", "chat.user", "chat.final",
    "harness.inject", "harness.drop", "tool.call", "tool.result", "tool.output", "tool.progress", "approval.request",
    # 2026-12-06: a subagent's own activity is rendered NESTED under the card that
    # spawned it (prose + tool calls + done); a reconnect must replay it like any
    # other render frame instead of showing an empty "working…" card.
    "agent.thought", "agent.think", "agent.finish",
    "subagent.start", "subagent.done",
    "graph.node.added", "graph.node.updated",
    "plan.incomplete", "plan.continuing", "plan.stopped", "hitl.request",
    "verify.run", "run.metrics", "bestofn.chosen", "improve.proposal", "cost.usage",
    "improve.nudge", "improve.verify", "improve.evolve", "improve.archived",  # JAG-447
)


def _attach_frame(ev, terminal=False):
    kind = "done" if (terminal or ev.get("kind") == "chat.done") else ev.get("kind")
    return "id: %d\nevent: %s\ndata: %s\n\n" % (
        ev["id"], kind, json.dumps(ev, ensure_ascii=False))


def chat_attach_gen(sid, since=0):
    """JAG-181: re-attach a refreshed / reopened WebUI to a chat turn that is still
    RUNNING for `sid`.

    A page refresh or a session switch loses the browser's SSE channel but never
    stops the server-side worker. This generator replays the turn's events
    (streaming text AND the render events: tool cards, todo tree, harness injects)
    from the durable event log and then tails new ones until the turn ends, so a
    re-attached turn shows exactly what a turn begun in this tab would show. On
    `done` the client rebuilds the tree from the durable transcript (clear first),
    so the live-rendered cards are replaced, never duplicated (JAG-431r8).
    """
    info = events.active_info(sid)
    if not info:
        yield "event: done\ndata: {}\n\n"   # turn already finished: nothing to follow
        return
    last = since or info.get("ev0", 0)
    for ev in events_since(last):
        if ev.get("session") != sid or ev.get("kind") not in _ATTACH_KINDS:
            continue
        last = ev["id"]
        if ev.get("kind") == "chat.done":
            yield _attach_frame(ev, terminal=True)
            return
        yield _attach_frame(ev)
    idle = 0
    # JAG-431r4: bound the tail. The loop previously ended ONLY when the turn left
    # _ACTIVE_CHAT; a worker that hung mid-turn would ping forever and pin this
    # ThreadingHTTPServer thread. Mirror the live-stream silence policy
    # (CHAT_STREAM_IDLE) so a genuinely silent-but-alive turn is not cut early.
    last_activity = time.time()
    while True:
        if not events.session_active(sid):
            break
        if time.time() - last_activity > (CHAT_STREAM_IDLE or 900.0):
            break
        time.sleep(0.4)
        emitted = False
        for ev in events_since(last):
            if ev.get("session") != sid or ev.get("kind") not in _ATTACH_KINDS:
                continue
            last = ev["id"]; emitted = True
            if ev.get("kind") == "chat.done":
                yield _attach_frame(ev, terminal=True)
                return
            yield _attach_frame(ev)
        if emitted:
            last_activity = time.time()
        else:
            idle += 1
            if idle % 15 == 0:
                yield ": ping\n\n"
                # 2026-11-01: a named frame, so the page can prove this socket is
                # still delivering bytes (a comment is invisible to EventSource).
                yield heartbeat_frame()
    yield "event: done\ndata: {}\n\n"


def feed_gen(since=0):
    q = queue.Queue()
    events.add_sse_queue(q)
    try:
        yield from sse_tail(q, events_since(since, limit=FEED_REPLAY_MAX), ": feed open\n\n",
                            heartbeat=True)
    finally:
        events.discard_sse_queue(q)


class _BoundedFeedQueue(queue.Queue):
    """Remember overflow without ever blocking event publishers."""

    def __init__(self, maxsize=4096):
        super().__init__(maxsize=maxsize)
        self.overflow = threading.Event()

    def put_nowait(self, item):
        try:
            super().put_nowait(item)
        except queue.Full:
            self.overflow.set()


def feed_gen_v2(since=0, queue_size=4096):
    from longrun.core import events as event_log
    q = _BoundedFeedQueue(queue_size)
    events.add_sse_queue(q)
    try:
        high = max(since, feed_seq())
        last = since
        yield ": feed open\n\n"
        while last < high:
            floor, page = event_log.replay_page(last, 200, high)
            if last < floor:
                yield "event: feed.gap\ndata: %s\n\n" % json.dumps({"after": last, "floor": floor})
                last = floor
            if q.overflow.is_set():
                yield 'event: feed.overflow\ndata: {}\n\n'
                return
            if not page:
                break
            for ev in page:
                if q.overflow.is_set():
                    yield 'event: feed.overflow\ndata: {}\n\n'
                    return
                last = ev["id"]
                yield "id: %d\nevent: %s\ndata: %s\n\n" % (
                    last, ev["kind"], json.dumps(ev, ensure_ascii=False))
        if q.overflow.is_set():
            yield 'event: feed.overflow\ndata: {}\n\n'
            return
        yield "event: feed.ready\ndata: %s\n\n" % json.dumps({"until": high})
        idle = 0
        while True:
            if q.overflow.is_set():
                yield 'event: feed.overflow\ndata: {}\n\n'
                return
            try:
                frame = q.get(timeout=1)
            except queue.Empty:
                idle += 1
                if idle % 5 == 0:
                    yield heartbeat_frame()
                else:
                    yield ": ping\n\n"
                continue
            idle = 0
            try:
                eid = int(frame.split("\n", 1)[0][4:].strip())
            except (ValueError, IndexError):
                continue
            if eid > last:
                last = eid
                yield frame
    finally:
        events.discard_sse_queue(q)


_TELEM_CACHE = {"ts": 0.0, "data": None}
_TELEM_LOCK = threading.Lock()
_TELEM_TTL = 4.0


def telemetry_summary():
    now = time.time()
    with _TELEM_LOCK:
        if _TELEM_CACHE["data"] is not None and (now - _TELEM_CACHE["ts"]) < _TELEM_TTL:
            return dict(_TELEM_CACHE["data"])
    out = {"gpu": None, "memory": None}
    try:
        import psutil  # optional
        vm = psutil.virtual_memory()
        out["memory"] = {"used_gb": round(vm.used / 1024**3, 1),
                         "total_gb": round(vm.total / 1024**3, 1)}
        try:
            import subprocess
            csv = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,power.draw",
                 "--format=csv,noheader,nounits"], text=True, timeout=4).strip()
            util, temp, power = [p.strip() for p in csv.split(",")]
            out["gpu"] = {"util": util, "temp": temp, "power_w": power}
        except Exception:  # noqa: BLE001 — GPU telemetry is optional; the memory-only payload is still returned
            pass
    except ImportError:
        pass
    with _TELEM_LOCK:
        _TELEM_CACHE["ts"] = now
        _TELEM_CACHE["data"] = dict(out)
    return out


# 2026-12-08: the meter's single-flight cache (see `context_status`). Bounded by the number of
# (session, model) pairs a page asks about; a stale entry is overwritten, never grown.
_CTX_CACHE = {}
_CTX_LOCKS = {}
_CTX_CACHE_LOCK = threading.Lock()
_CTX_TTL = 2.0


def context_status(session=None, model=None):
    """Token usage vs budget for a session (UI indicator + compaction evidence).

    v1.6.3 (JAG-55): `available` tells the UI whether these numbers describe a
    real session. Without one the payload used to look like a valid measurement
    and the indicator was misleading — clients render "n/d" when it is false.

    JAG-70: `tokens_used` is now the EFFECTIVE prompt size (system prompt +
    compacted transcript + pending message) — what is really sent to the model —
    not just the stored transcript, which under-reported by ~18x because the
    system prompt (tool registry, skills, task list) dominates.

    2026-12-08 (stress test, operator: "the app is overwhelmed"): this is a METER and the
    WebUI asks for it for EVERY rail row plus the ring; measured on the operator's 1.8 MB
    session, 8 IDENTICAL requests took p50 6.2 s because each one re-assembled the whole
    transcript and the single GIL serialised them. A 2 s TTL alone is not enough — eight
    simultaneous clients all miss it — so this is SINGLE-FLIGHT: the first caller computes,
    the others WAIT for that result and read it. The compaction TRIGGER calls
    `context_usage` directly, never through here, so a cache can never delay a real compaction.
    """
    key = (session or "", model or "")
    now = time.time()
    with _CTX_CACHE_LOCK:
        hit = _CTX_CACHE.get(key)
        if hit and hit[0] > now:
            return dict(hit[1])
        lock = _CTX_LOCKS.get(key)
        if lock is None:
            lock = _CTX_LOCKS[key] = threading.Lock()
    with lock:
        now = time.time()
        with _CTX_CACHE_LOCK:
            hit = _CTX_CACHE.get(key)
            if hit and hit[0] > now:
                return dict(hit[1])
        # 2026-12-08 (operator: *"leaving the session changes the value"*): a live read is
        # also stored as the rail row's snapshot for THIS file version — one number for
        # the composer ring and the left panel. The stamp is read BEFORE the compute, so a
        # transcript written while we measure invalidates it (never mislabels a new file).
        _stamp = session_stamp(session)
        out = context_usage(session, model=model)
        try:
            remember_ctx(session, out, _stamp)
        except Exception:  # noqa: BLE001 — a meter must never fail on its own bookkeeping
            pass
        with _CTX_CACHE_LOCK:
            _CTX_CACHE[key] = (time.time() + _CTX_TTL, dict(out))
        return out


def resolve_ctx_model(sess, model=None):
    """JAG-258: the model a turn's context is measured against.

    Explicit `model` wins; else the session's own model; else the default. NEVER
    the arbitrary model the router happens to have loaded: using that for the
    meter made a healthy 131k-window session read as 99% full while the
    auto-compaction trigger (which uses the session model) correctly saw 22% and
    never fired — the "no autocompaction" illusion.
    """
    if model:
        return model
    # 2026-12-08: the fallback must be the model the TURN will use, not the catalogue
    # default — the trigger (`prepare_session_for_turn`) and this meter otherwise disagreed
    # whenever nothing pinned the session (operator: "why compacted at 121K?"): the turn ran
    # on the routed chat model while the meter measured a different window. ONE source:
    # `routing.turn_model`, the same call the chat worker makes.
    try:
        return routing.turn_model(sess, None) or default_model()
    except Exception:  # noqa: BLE001 — the meter must never break a turn
        return (sess.get("model") if sess else None) or default_model()


def providers_catalog():
    """Every provider + model the harness can use, with live usability (JAG-71)."""
    try:
        from longrun.model import providers
    except Exception as e:  # noqa: BLE001
        return {"providers": [], "error": str(e)}
    loaded = {m["alias"] for m in router_models() if m.get("loaded")}
    cat = providers.catalog(loaded_aliases=loaded)
    # 2026-11-05: the re-ranker picker (Settings ▸ Models) is the ONE surface that
    # offers a cross-encoder. `catalog()` excludes them BY DESIGN — this key does
    # not put them back into any chat picker, it only lets the settings form fill
    # its dropdown from the same providers.yaml.
    cat["rerank_models"] = providers.rerank_models()
    cat["router_models"] = router_models()  # backward compat for the old client
    return cat


def chat_tool_context():
    """The tool-registry block for the chat system prompt ("" if unavailable)."""
    try:
        return CHAT_TOOL_PROMPT + "\n" + api_v02.tool_context()
    except Exception:  # noqa: BLE001 — the registry must never break chat
        return ""


def chat_system_prompt(sess, tool_ctx=None, sections=None, model=None):
    """Single source of truth for the chat system prompt (JAG-70).

    JAG-128A: now delegates to the section registry (prompt.render_sections). It remains
    the ONLY source for the sent prompt and for the context indicator.

    `sections` (2026-11-07): a caller that has ALREADY rendered the per-section texts
    hands them in, and the prompt is their join — the same string, without a second
    render of every section (a render is 42 ms; the Context panel needed it twice).
    """
    try:
        from longrun.model import prompt as prompt_mod
        if sections is not None:
            return prompt_mod.join_sections(sections)
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return system_prompt()
    try:
        from longrun.memory import rules as rules_mod
        ws = rules_mod.resolve_workspace(sess)
    except Exception:  # noqa: BLE001
        ws = None
    try:
        return prompt_mod.render_sections(sess, ws=ws, tool_ctx=tool_ctx, model=model)
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return system_prompt()


def _short_tokens(n):
    """A token count as the meter writes it (`>= 10k` -> `Nk`). ONE rule (JAG-107).

    Extracted so the context indicator AND the compaction marker format tokens the
    same way — the operator asked the compaction message to read `140k -> 20k`.
    """
    n = int(n or 0)
    return ("%.0fk" % (n / 1000.0)) if n >= 10000 else str(n)


def context_display(tokens_used=0, budget_tokens=0, messages=0,
                    available=True, reason="no session"):
    """JAG-107: single source of truth for the context indicator presentation.

    Both the WebUI (JS) and the Android app (Kotlin) render these ready-made
    strings and flags verbatim, so the token formatting, the percentage and the
    over/near state are computed ONLY here — never replicated client-side.

    JAG-242: these strings are USER-FACING and must be English (project rule).
    """
    def _short(n):
        return _short_tokens(n)

    if not available or not budget_tokens:
        return {"available": False, "reason": reason or "no session",
                "state": "na", "short": "ctx n/d", "meter": "ctx: n/d",
                "tokens": "n/d", "budget": "n/d", "messages": "n/d",
                "detail": "context n/d", "pct": 0, "bar_pct": 0,
                "bar_hot": False}
    used = int(tokens_used or 0)
    budget = int(budget_tokens)
    pct_f = (used / budget * 100.0) if budget else 0.0
    pct_int = int(round(pct_f))
    over = used > budget
    near = pct_f >= rllm.AUTOCOMPACT_PCT
    state = "over" if over else ("near" if near else "normal")
    threshold = int(round(rllm.AUTOCOMPACT_PCT))
    detail = "used %s / %s tokens" % (_short(used), _short(budget))
    if pct_int > 0:
        detail += " · %d%%" % pct_int
    if over:
        detail += " · over threshold"
    elif near:
        detail += " · auto-compact at %d%%" % threshold
    short = "ctx %s/%s" % (_short(used), _short(budget))
    if pct_int > 0:
        short += " · %d%%" % pct_int
    return {"available": True, "reason": "", "state": state, "short": short,
            "meter": "ctx: %d/%d" % (used, budget),
            "tokens": "%d tok" % used,
            "budget": "%d tok%s" % (budget, " · OVER" if over else ""),
            "messages": "%d messages" % int(messages or 0),
            "detail": detail, "pct": pct_int,
            "bar_pct": max(0, min(100, pct_int)), "bar_hot": pct_int > 90}


_RX_URL = re.compile(r'https?://[^\s"\'<>)\]},]+')
_RX_TOOL = re.compile(r'"tool"\s*:\s*"([A-Za-z0-9_.]+)"')
# The path-segment class excludes `/` AND the repetition is bounded. With `/`
# inside the class, `(?:[^...]+/)*` could split a run of slashes in exponentially
# many ways; even after excluding `/`, an unbounded `*` still backtracked once per
# segment, so a long `/`-heavy transcript hung the derivation (codeql py/redos,
# JAG-1313). The panel runs on the request thread, so that was a request-triggered
# stall. Depth/length caps are far above any real path a transcript carries.
_RX_PATH = re.compile(
    r'/(?:[^\s"\'<>|:*?/]{1,128}/){0,32}[^\s"\'<>|:*?/]{1,128}\.'
    r'(?:py|md|json|ya?ml|sh|txt|html?|jsx?|tsx?|css|toml|cfg|ini|csv|log|lock|env)')


def _ctx_dedupe(items):
    """Drop items that repeat the same url/path/label, keeping the first."""
    out, seen = [], set()
    for it in items:
        k = it.get("url") or it.get("path") or it.get("label")
        if k and k not in seen:
            seen.add(k)
            out.append(it)
    return out


def _ctx_prompt_slices(tok, sess, ws, session_id, rules_items, rules_tokens):
    """Attribute the SYSTEM PROMPT to its slices + build the system lower level.

    JAG-269, extended 2026-12-25 (operator: "I can't see the sum … is the total
    exactly the missing categories?"). The system bucket used to count only 9 of
    the 23 prompt sections; the other 14 sections of REAL system text
    (self-evolve 6.7k, agent-role 3.1k, engineering-policy 2.1k, architect,
    matrix, …) were dumped into `overhead`, so "Measured overhead" read as a
    router gap when it was mostly unattributed prompt text (measured live:
    14,409 of the 14,883 shown). Attribute EVERY section to its owner:
    `tools` / `rules` / `skills` keep their named slices, EVERY other section is
    the `system` slice — and each section is ONE item, that category's lower
    level.

    Mutates `tok` (the twelve-key slice dict) for system/tools/rules/skills/
    memory/plan. Returns `(system_items, rule_tokens, sections)` — the per-
    section system items, the per-rule-file token map, and the rendered section
    texts (handed to the meter below so it does not re-render).
    """
    from longrun.model import context_engine
    _sys_ids = []
    try:
        from longrun.model import prompt as _prompt
        # every prompt section EXCEPT the three that own a named slice.
        _sys_ids = [s["id"] for s in _prompt.SECTIONS
                    if s.get("id") not in ("tools", "rules", "skills")]
        _secs = _prompt.section_texts(sess, ws=ws, tool_ctx=None)
    except Exception:  # noqa: BLE001
        _secs = {}

    def _stok(*ids):
        return sum(context_engine.count_tokens(_secs.get(i, "")) for i in ids)

    tok["system"] = _stok(*_sys_ids)
    tok["tools"] = _stok("tools")
    tok["rules"] = _stok("rules") or rules_tokens
    tok["skills"] = _stok("skills")
    system_items = []
    for _sid in _sys_ids:
        _n = context_engine.count_tokens(_secs.get(_sid, ""))
        if _n:
            system_items.append({"label": _sid, "tokens": _n})
    # 2026-11-10: the memory index is no longer a system-prompt section — it rides
    # the current user turn (agent.user_turn_context), so the panel must attribute
    # it from the SAME renderer instead of from `_secs` (which would now report 0).
    try:
        from longrun.model import prompt as _pmem
        # CO-1: the meter renders the SAME block the turn sends — the session's
        # OWN workspace (the value the write and `user_turn_context` use), never
        # the resolved default, or the number would describe another prompt.
        tok["memory"] = context_engine.count_tokens(
            _pmem.memory_block(sess, ws=(sess or {}).get("workspace")))
    except Exception:  # noqa: BLE001 — the panel must never break
        tok["memory"] = 0
    tok["plan"] = context_engine.count_tokens(state_block(session_id=session_id))

    # Rule items: what the prompt carries FOR each file, measured on the
    # SAME rendered text the slice counts — the prompt section when it
    # rendered, else the block the slice falls back to. Two parts:
    #   * BODY: a project rule file's text is INLINED verbatim in the
    #     block, so the span carrying it is credited to that file;
    #   * INDEX: lines naming rule paths OUTSIDE any credited body (the
    #     header index, the "- loaded:" line) are credited to the files
    #     they name — split evenly when one line names two (the live
    #     "- loaded:" line names Project_rules.md AND Subagent_rules.md;
    #     first-match crediting dropped the second file entirely).
    # A global file (AGENTS.md) has no body here — its text rides the
    # static prompt sections — so it earns only its index lines. The
    # header prose stays unattributed and lands in the remainder item.
    _rules_src = _secs.get("rules") or ""
    if not _stok("rules"):
        try:
            from longrun.memory import rules as _rmod
            _rules_src = _rmod.rules_prompt_block()
        except Exception:  # noqa: BLE001 — the panel must never break
            _rules_src = ""
    rule_tokens = {}
    _spans = []
    for _it in rules_items:
        _p = _it["path"]
        try:
            with open(_p, encoding="utf-8", errors="replace") as _f:
                _text = _f.read().strip()
        except OSError:
            _text = ""
        if _text:
            _at = _rules_src.find(_text)
            if _at >= 0:
                rule_tokens[_p] = (rule_tokens.get(_p, 0)
                                   + context_engine.count_tokens(_text))
                _spans.append((_at, _at + len(_text)))
    _rpaths = sorted((it["path"] for it in rules_items), key=len, reverse=True)
    _off = 0
    for _line in _rules_src.splitlines(keepends=True):
        _start, _off = _off, _off + len(_line)
        if any(_start < _e and _off > _s for _s, _e in _spans):
            continue
        _named = [_p for _p in _rpaths if _p in _line]
        if not _named:
            continue
        _n = context_engine.count_tokens(_line)
        _share = _n // len(_named)
        for _p in _named:
            rule_tokens[_p] = rule_tokens.get(_p, 0) + _share
        rule_tokens[_named[0]] += _n - _share * len(_named)
    return system_items, rule_tokens, _secs


def _ctx_transcript_walk(msgs, tok):
    """Fold the retained transcript into its slices (JAG-269, 2026-11-10).

    Counts what was SENT (`wire`), not the raw chat text — the transcript the
    provider holds is the augmented one. Every message lands in exactly one
    slice: a tool observation → skills/web/files/other by tool; a harness
    message → web/files (the bare-URL and attachment lines it carried, ONE
    partition with the item attribution via the shared `line_carve_tokens`) plus
    the `harness` slice; anything else → web/files plus `conversation`.
    Returns `(transcript_tokens, harness_by_kind, conversation_by_role)` so the
    last two can be itemized exactly (each item sums to its slice).
    """
    from longrun.model import context_engine
    from longrun.core import context_breakdown as _ctxbd
    _obs = re.compile(r"^(?:\[harness\]\s+)?Observation for tool\s+([A-Za-z0-9_.\-]+)\s*:")
    _tx_tokens = 0                      # the transcript total, accumulated here
    _harness_by = {}
    _conv_by = {}
    for m in msgs:
        c = context_engine.wire_content(m)
        c = c if isinstance(c, str) else ("" if c is None else str(c))
        n = context_engine.count_tokens(c)
        _tx_tokens += n                 # SAME function the meter would run over
                                        # the same messages — handed to it below
        if not n:
            continue
        mo = _obs.match(c)
        if mo:
            tool = mo.group(1)
            if tool == "skills" or tool.startswith("skills."):
                tok["skills"] += n
            elif tool == "web" or tool.startswith("web."):
                tok["web"] += n
            elif tool in ("fs.read", "fs.write", "fs.edit"):
                tok["files"] += n
            else:
                tok["other"] += n
        elif c.startswith(HARNESS_MARK):
            _u, _a = _ctxbd.line_carve_tokens(c)
            tok["web"] += _u
            tok["files"] += _a
            _hn = n - _u - _a
            tok["harness"] += _hn
            _hk = c[len(HARNESS_MARK):].strip().split(None, 1)
            _hk = (_hk[0].rstrip(":").lower() if _hk else "") or "message"
            _harness_by[_hk] = _harness_by.get(_hk, 0) + _hn
        else:
            _u, _a = _ctxbd.line_carve_tokens(c)
            tok["web"] += _u
            tok["files"] += _a
            _cn = n - _u - _a
            tok["conversation"] += _cn
            _role = str(m.get("role") or "user")
            _conv_by[_role] = _conv_by.get(_role, 0) + _cn
    return _tx_tokens, _harness_by, _conv_by


def _ctx_categories(tok, system_items, rules_items, skills, web, files, other,
                    harness_by, conv_by, msgs, ws, base_tok, rule_tokens):
    """Itemize EVERY category, then reconcile each list to its slice.

    2026-12-25 (operator: "the breakdown's lower level shall be available"):
    every category is itemized, not just the five that had a tab. The system
    category is one item per prompt section; tools/memory/plan/overhead are
    single rows carrying their own slice; harness/conversation are grouped by
    kind/role from the walk; the five original kinds come from the transcript
    attribution. `enrich_categories` stamps/pcts/sorts them all, then
    `reconcile_categories` folds any un-explained share into ONE explicit
    `unitemized` remainder — so sum(items) == slice for the twelve.
    """
    from longrun.core import context_breakdown as _ctxbd
    cats = {
        "system": system_items,
        "tools": ([{"label": "Tool schemas", "tokens": tok["tools"]}]
                  if tok["tools"] else []),
        "rules": _ctx_dedupe(rules_items),
        "skills": _ctx_dedupe(skills),
        "memory": ([{"label": "Memory block", "tokens": tok["memory"]}]
                   if tok["memory"] else []),
        "plan": ([{"label": "Plan / task list", "tokens": tok["plan"]}]
                 if tok["plan"] else []),
        "web": _ctx_dedupe(web), "files": _ctx_dedupe(files), "other": other,
        "harness": [{"label": k, "tokens": v}
                    for k, v in sorted(harness_by.items())],
        "conversation": [{"label": k, "tokens": v}
                         for k, v in sorted(conv_by.items())],
        "overhead": ([{"label": "Router count vs estimator",
                       "tokens": tok["overhead"]}] if tok["overhead"] else []),
    }
    try:
        cats = _ctxbd.enrich_categories(
            cats, _ctxbd.attribute_items(msgs, ws=ws, repo=REPO), base_tok,
            rule_tokens=rule_tokens)
    except Exception:  # noqa: BLE001 — the panel must never break
        pass
    # Per-category caps: the structured data always carries every item; only
    # the rendered lists are bounded (the emitters — sections, roles, kinds —
    # are naturally small and need no cap).
    cats = {k: (v[:40] if k in ("skills", "rules", "web", "other")
                else v[:60] if k == "files" else v)
            for k, v in cats.items()}
    # EXACT ITEM SUMS (2026-12-20, extended to EVERY category 2026-12-25):
    # after the caps, fold whatever each category carries beyond its listed
    # items into ONE explicit remainder item, so the lists the tabs render sum
    # EXACTLY to their slice (a capped-away tail folds into the remainder too).
    try:
        cats = _ctxbd.reconcile_categories(cats, dict(tok), base_tok)
    except Exception:  # noqa: BLE001 — the panel must never break
        pass
    return cats


def context_items(session_id=None):
    """JAG-267/269: the Context-panel breakdown for ONE session (never mixes sessions).

    Derived from the session's RETAINED transcript (`sess['messages']`) — the exact
    text transported to the model — plus the workspace rule files (always in the
    system prompt). Because it is recomputed from what is STILL in context, a
    compaction drops aged-out items automatically: the panel resets by itself.
    Categories: skills / rules / web / files / other, matching the operator's UI.

    JAG-269: also returns a TOKEN attribution — how much of the window each category
    occupies (rules from the system prompt; files/web/skills/other from the tool
    observations in the transcript; harness/conversation for the rest) plus the real
    `budget_tokens` / `used_tokens` / `pct`, so the panel ties to the ctx meter.
    File, rule and skill items carry a real `path` the UI can open in the editor.

    Every item also carries {kind, count, tokens, pct} — tokens counted with
    the SAME `context_engine.count_tokens` over the content that item
    actually carries (see `core/context_breakdown.py`) — and the breakdown
    AND every category list are sorted strictly by tokens descending, so
    the panel, the agent`s `context` tool and the CLI all show one order:
    impact first.

    EXACTNESS (2026-12-16): discovery below is mention-based (path/URL/
    tool-call scans over the transcript), attribution is observation-
    based; `enrich_categories` drops every item that attributes 0 tokens,
    so the lists — and the tab badges, which are their lengths — contain
    ONLY items carrying context right now. An offloaded output file the
    transcript merely references (`NNN_grep.search.txt`), a URL only
    mentioned in prose, a tool whose observation was compacted away: none
    of them is listed. Recomputed from the retained transcript on every
    call, so a compaction removes dropped content from the lists too.

    EXACT ITEM SUMS (2026-12-20): slices and itemizations are ONE
    partition (see `core/context_breakdown.py`): for every category with
    a tab, sum(items) == slice, with any share no named item explains
    carried by one explicit `unitemized` remainder item per category.
    """
    from longrun.model import context_engine
    sess = load_session(session_id) if session_id else None
    empty = {"skills": [], "rules": [], "web": [], "files": [], "other": []}
    zero = {"system": 0, "tools": 0, "rules": 0, "skills": 0, "memory": 0,
            "plan": 0, "web": 0, "files": 0, "other": 0, "harness": 0,
            "conversation": 0, "overhead": 0}
    if not sess:
        return {"session": session_id, "available": False, "categories": empty,
                "counts": {}, "total": 0, "tokens": zero, "tokens_total": 0,
                "breakdown": [], "memory_use": None,
                "budget_tokens": 0, "used_tokens": 0, "pct": 0.0}
    msgs = sess.get("messages", [])
    blob = "\n".join(str(m.get("content")) for m in msgs
                     if isinstance(m.get("content"), str))

    # rules live in the SYSTEM prompt (not the transcript): real paths + their tokens
    rules_items = []
    rules_tokens = 0
    rule_tokens = {}
    try:
        from longrun.memory import rules as _rules
        col = _rules.collect(_rules.resolve_workspace(sess))
        for scope in ("global", "project"):
            for p in (col.get(scope) or {}).get("files") or []:
                if p:
                    rules_items.append({"label": os.path.basename(p), "path": p})
        rules_tokens = context_engine.count_tokens(_rules.rules_prompt_block())
        # per-item attribution is computed AFTER the token walk, from the
        # rendered rules text itself (see below): what the block carries
        # FOR a file — its inlined body when the block embeds it (project
        # rules), plus the index lines that name its path. Counting every
        # file's own text credited the global files with tokens that are
        # NOT in this slice (measured live 2026-12-20: items 3,497 vs
        # slice 2,321 — AGENTS.md's text rides the static sections).
    except Exception:  # noqa: BLE001 — the panel must never break
        pass

    # skills: resolve each used skill to its real SKILL.md path so it can be opened
    try:
        from longrun.memory import skills as _skills
        _skill_path = {}
        for _s in _skills.list_skills():
            _r = _s.get("path") or ""
            _skill_path[_s.get("name")] = (_r if os.path.isabs(_r)
                                           else os.path.join(REPO, _r))
    except Exception:  # noqa: BLE001
        _skill_path = {}

    def _skill(nm):
        it = {"label": nm}
        if _skill_path.get(nm):
            it["path"] = _skill_path[nm]
        return it

    skills = [_skill(nm) for nm in
              re.findall(r'"tool"\s*:\s*"skills".{0,200}?"name"\s*:\s*"([A-Za-z0-9_.\-]{2,})"',
                         blob, re.S)]
    skills += [_skill(nm) for nm in
               re.findall(r'(?:^|\n)\s{2,}([A-Za-z0-9][A-Za-z0-9_.\-]{2,})\s+::\s+', blob)]

    web = []
    for mm in re.finditer(r'(?:^|\s)\d+\.\s+([^\n]+)\n\s*(https?://\S+)', blob):
        web.append({"label": mm.group(1).strip()[:90], "url": mm.group(2).strip().rstrip('.,)')})
    for u in _RX_URL.findall(blob):
        web.append({"label": u.rstrip('.,)')[:100], "url": u.rstrip('.,)')})

    # strip URLs first so their paths are not mistaken for local files.
    # JAG-272: keep ONLY a path that really exists (relatives resolved against the
    # session workspace / repo). A text mention like "/battery.sh" is not a file and
    # must not become a dead click in the editor (it also wasted panel space).
    try:
        from longrun.memory import rules as _rules_ws
        _ws = _rules_ws.resolve_workspace(sess)
    except Exception:  # noqa: BLE001
        _ws = None
    files, _seen_files = [], set()

    def _record_file(path: str) -> None:
        """Add an existing local path to the context file list once."""
        cands = [path] if os.path.isabs(path) else [os.path.join(_ws or "", path),
                                                    os.path.join(REPO, path)]
        real = next((c for c in cands if c and os.path.isfile(c)), None)
        if real and real not in _seen_files:
            _seen_files.add(real)
            files.append({"label": os.path.basename(real), "path": real})

    # JAG-459: the generic path scanner intentionally recognizes only source-like
    # extensions. Parse the structured attachment preamble separately so PDFs,
    # images, archives, and other uploaded files appear in the Context panel too.
    for block in re.findall(
            r"(?m)^The user attached the following[^\n]*\n((?:-[^\n]*(?:\n|$))+)",
            blob):
        for line in block.splitlines():
            attached = re.match(r"^-\s+file:\s*(.+?)\s*$", line)
            if attached:
                _record_file(attached.group(1))
    for p in _RX_PATH.findall(_RX_URL.sub(" ", blob)):
        _record_file(p)

    tool_counts = {}
    for nm in _RX_TOOL.findall(blob):
        if nm in ("fs.read", "fs.write", "fs.edit", "web", "web.search", "web.fetch",
                  "skills", "skills.list", "skills.read", "skills.search"):
            continue
        tool_counts[nm] = tool_counts.get(nm, 0) + 1
    other = [{"label": k, "count": v} for k, v in
             sorted(tool_counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    # JAG-269/272: token attribution that ADDS UP to the measured total — the system
    # prompt (per section) + the transcript (per tool) + an explicit 'overhead'
    # bucket for the gap vs the router's real count. sum(tokens.values()) == used.
    # 2026-12-25: the prompt attribution + its per-section lower level live in
    # `_ctx_prompt_slices` (cohesion), which mutates `tok` and returns the system
    # items, the per-rule-file map and the rendered sections for the meter.
    tok = dict(zero)
    system_items, rule_tokens, _secs = _ctx_prompt_slices(
        tok, sess, _ws, session_id, rules_items, rules_tokens)

    # 2026-12-25: the transcript walk (one slice per message, plus the harness/
    # conversation lower levels) lives in `_ctx_transcript_walk` (cohesion).
    _tx_tokens, _harness_by, _conv_by = _ctx_transcript_walk(msgs, tok)

    budget = used = 0
    pct = 0.0
    cached = 0
    cache_hit_pct = 0.0
    try:
        # 2026-11-07: hand the meter what this function has ALREADY computed — the
        # rendered sections (used for the breakdown above) and the transcript token
        # total (accumulated in the same walk). It used to re-render all 42 ms of
        # sections and re-walk every message for numbers that are identical. An empty
        # `_secs` means the render FAILED: pass nothing, so the meter still renders
        # (and falls back) instead of counting an empty prompt.
        _u = context_usage(session_id, sections=(_secs or None),
                           transcript_tokens=_tx_tokens)
        budget = context_budget(resolve_ctx_model(sess))
        used = int(_u.get("tokens_used") or 0)
        cached = int(_u.get("cached_tokens") or 0)
        cache_hit_pct = float(_u.get("cache_hit_pct") or 0.0)
        pct = round(used / budget * 100, 1) if budget else 0.0
    except Exception:  # noqa: BLE001
        pass
    _sum = sum(tok.values())
    if used > _sum:
        tok["overhead"] = used - _sum        # our estimate vs the router's real count

    # JAG-272: the ordered breakdown the UI renders (sums to the context total).
    _order = [("system", "System instructions"), ("tools", "Tool schemas"),
              ("rules", "Rules"), ("skills", "Skills"), ("memory", "Memory"),
              ("plan", "Plan / task list"), ("web", "Web / search"),
              ("files", "Files (reads)"), ("other", "Other tool output"),
              ("harness", "Harness messages"), ("conversation", "Conversation"),
              ("overhead", "Measured overhead")]
    # ONE sorted breakdown for every surface (panel bars/donut, the agent's
    # `context` tool, the CLI): strictly by tokens descending, pct stamped,
    # from `core/context_breakdown.py` — the single source of truth.
    from longrun.core import context_breakdown as _ctxbd
    _total_tok = sum(tok.values())
    # 2026-12-20 (operator: "the breakdown does not add up to the total"):
    # the panel headline pct is the BREAKDOWN total over the window — the
    # same numerator the slices sum to — not the meter's last-call count.
    # The two disagree whenever the transcript moved after the last model
    # call (the estimator walks the CURRENT transcript; `used` is the last
    # call's prompt size), and the panel showed both numbers side by side
    # (10.7% in the breakdown, a different total in the meter row). One
    # total per surface: slices sum to `tokens_total`, pct is its share.
    if budget:
        pct = round(_total_tok / budget * 100, 1)
    # 2026-12-18 (operator): every pct is a share of the TOTAL ACHIEVABLE — the
    # model's context WINDOW (`budget`), the SAME base the meter's own `pct`
    # uses — so the parts sum to the headline "context X%" and no part can read
    # larger than the total. Falls back to the used total when the window could
    # not be read.
    _base_tok = budget or _total_tok
    breakdown = _ctxbd.sort_breakdown(
        [{"key": k, "label": lab, "tokens": tok.get(k, 0)}
         for k, lab in _order if tok.get(k, 0)], _base_tok)

    # 2026-12-25 (operator: "the breakdown's lower level shall be available"):
    # EVERY category is itemized and reconciled to its slice — the assembly
    # lives in `_ctx_categories` (cohesion), which enrich/stamp/pct/sort every
    # category then folds any un-explained share into ONE `unitemized` item.
    cats = _ctx_categories(
        tok, system_items, rules_items, skills, web, files, other,
        _harness_by, _conv_by, msgs, _ws, _base_tok, rule_tokens)
    # B-6 (8aa7b92ea3b5): the last turn's memory injected/used counts, read from the durable
    # event log, so the Context panel can say "injected but not used" — recall is not
    # use, and a hit count cannot tell the two apart.
    mem_use = None
    try:
        from longrun.core import events as _events
        _rows = _events.query_events(session=session_id, kind="memory.use", limit=1)
        _payload = (_rows[0].get("data") if _rows else None) or {}
        if isinstance(_payload, dict) and _payload.get("injected"):
            mem_use = {k: _payload.get(k) for k in
                       ("injected", "used", "unused", "used_ids")}
    except Exception:  # noqa: BLE001 — the panel must never break
        pass
    return {"session": session_id, "available": True, "categories": cats,
            "counts": {k: len(v) for k, v in cats.items()},
            "total": sum(len(v) for v in cats.values()),
            "tokens": tok, "tokens_total": sum(tok.values()),
            "breakdown": breakdown, "memory_use": mem_use,
            "budget_tokens": budget, "used_tokens": used, "pct": pct,
            "cached_tokens": cached, "cache_hit_pct": cache_hit_pct}


def compaction_policy():
    """The LIVE auto-compaction policy + which file supplies it (JAG-487).

    Returns the FULL effective policy — not just the three thresholds — so
    every reader (Context panel, agents, CLI) sees the same numbers the
    Settings form shows. A 3-key subset was the sync bug: one surface edited
    what the other could not even read.
    """
    from longrun.model import compaction_config as _ccfg
    cur = _ccfg.load(force=True)
    summ = cur.get("summarizer") or {}
    return {"trigger_pct": float(cur["trigger_pct"]),
            "target_pct": float(cur["target_pct"]),
            "keep_recent": int(cur["keep_recent"]),
            "keep_recent_min_tokens": int(cur["keep_recent_min_tokens"]),
            "overflow_note": bool(cur.get("overflow_note", True)),
            "summarizer": {"mode": str(summ.get("mode", "llm")),
                           "input_max_chars": int(summ.get("input_max_chars", 40000)),
                           "output_max_chars": int(summ.get("output_max_chars", 6000)),
                           "max_parts": int(summ.get("max_parts", 24)),
                           "instruction": str(summ.get("instruction", ""))},
            "source": _ccfg.path(),
            "local": _ccfg.local_path(),
            "local_exists": os.path.isfile(_ccfg.local_path())}


# Every key the structured Settings form (`settings.py` compaction section)
# accepts, as a dotted path. The legacy Context-panel endpoint funnels through
# the SAME writer so there is one validator and one overlay, never two.
_COMPACTION_FIELDS = ("trigger_pct", "target_pct", "keep_recent",
                      "keep_recent_min_tokens",
                      "overflow_note", "summarizer.mode",
                      "summarizer.input_max_chars",
                      "summarizer.output_max_chars", "summarizer.max_parts",
                      "summarizer.instruction")


def set_compaction_policy(body):
    """Validate + persist a policy change. Returns the new FULL policy.

    Accepts the legacy 3-key body AND the full field set (nested
    ``summarizer`` dict or dotted ``summarizer.*`` keys). Writes go through
    ``settings.update`` — the same writer the Settings form uses — so a save
    here is validated identically and the live panels re-sync off the same
    ``settings.changed`` event. Unknown keys are ignored, never stored.
    """
    from longrun.tools import matrix_guard
    body = body or {}
    values = {}
    for key in _COMPACTION_FIELDS:
        if key in body:
            values[key] = body[key]
    nested = body.get("summarizer")
    if isinstance(nested, dict):
        for k, v in nested.items():
            dotted = "summarizer." + str(k)
            if dotted in _COMPACTION_FIELDS and dotted not in values:
                values[dotted] = v
    if not values:
        return compaction_policy()
    from longrun.core import settings as _settings
    try:
        with matrix_guard.NUCLEOUS_EXEC_LOCK:
            res = _settings.update({"file": "compaction.yaml",
                                    "values": values})
    except ValueError as e:
        return {"error": str(e)}
    if not res.get("ok"):
        return {"error": res.get("error") or "not saved"}
    try:
        publish("settings.changed", file="compaction.yaml",
                by="compaction-policy")
        publish("policy.changed", file="compaction.yaml",
                actor="compaction-policy")
    except Exception:  # noqa: BLE001 — the write already landed; never fail it
        pass
    return compaction_policy()


def context_usage(session_id=None, message=None, model=None,
                  sections=None, transcript_tokens=None):
    """Effective prompt tokens vs budget for the next turn (JAG-70).

    Counts what is REALLY sent: the system prompt (tool registry + skills +
    persistent task list), the compacted transcript and the pending user
    message. Returns the raw parts too, so the UI can explain the number.

    `sections` / `transcript_tokens` (2026-11-07) are OPTIONAL precomputed parts for
    a caller that just computed them anyway (the Context panel: it renders the
    sections for its breakdown and walks the transcript for the per-category tokens).
    Passing them changes no number — the same two functions produce the same values —
    it removes the second render and the second walk.
    """
    from longrun.model import context_engine
    from longrun.model import compaction_config as _ccfg
    sess = load_session(session_id) if session_id else None
    # JAG-258 (2026-11-24): measure against the SAME model a turn would use —
    # explicit > the session's own model > the default. The rail rows are filled
    # by the backfill worker (`stores._ctx_backfill_loop`), which calls this with
    # NO model: the budget then fell back to whatever the local router happened to
    # have LOADED, so a session on glm-5.3-flash (1M window) read 6.7% in the rail
    # while the live meter read 1.7% — and the number jumped the moment focus
    # moved (the active row is painted from this function, the others from the
    # stored/backfilled value). ONE rule, one owner: `resolve_ctx_model`.
    model = resolve_ctx_model(sess, model)
    budget = context_budget(model)
    base = {"budget_tokens": budget, "session": session_id, "model": model,
            "auto_compact_pct": rllm.AUTOCOMPACT_PCT,
            "auto_compact_target_pct": rllm.AUTOCOMPACT_TARGET_PCT,
            "keep_recent": rllm.KEEP_RECENT,
            "keep_recent_min_tokens": int(rllm.KEEP_RECENT_MIN_TOKENS),
            "policy_local": _ccfg.local_path(),
            "policy_local_exists": os.path.isfile(_ccfg.local_path()),
            "summarizer_input_chars": rllm.SUMMARIZER_INPUT_CHARS,
            "summarizer_output_chars": rllm.SUMMARIZER_OUTPUT_CHARS}
    if not sess:
        return {**base, "available": False, "messages": 0, "tokens_used": 0,
                "pct": 0.0, "over_threshold": False, "over_budget": False,
                "display": context_display(available=False,
                                           reason="session not found")}
    sysp = chat_system_prompt(sess, sections=sections)
    # JAG-276 / 2026-11-10: the live task list AND the memory index are injected
    # into the user turn (see agent.assemble_turn / user_turn_context). Mirror that
    # here — ONE owner — so the meter counts what is REALLY sent, including the
    # rule that a block already in the history is not repeated.
    _extra = user_turn_context(session_id=session_id, sess=sess,
                               history=sess.get("messages") or [])
    aug_message = (message or "") + (("\n\n" + _extra) if _extra else "")
    # Deliberate meter path (Context Assembly one-home): `assemble_turn` owns
    # turn assembly and `context_engine.build` is its pipeline; this call is
    # the sanctioned exception, kept instead of `context_engine.preview()`
    # because the two are NOT equivalent — preview reloads the session,
    # rebuilds the prompt without the caller's `sections`, applies the skill
    # slash, sends wire_content history at DEFAULT budget/keep_recent with
    # the manifest, and pays a real retrieve(); the meter must measure THIS
    # caller's prompt, message, budget and raw transcript, and reads only
    # `final_tokens`/`final_messages` from the build. Proof: pin
    # 84f2ba377969 (docstring, section E).
    # 2026-11-07: NO memory retrieval here. `retrieve_memory=True` made the meter
    # pay the cross-encoder re-rank — a PAID network call, measured 390 ms — whose
    # only product was `compacted_tokens`, and NOTHING reads that field (grep: it is
    # assigned here and nowhere else; `final_messages` is read only from
    # /api/context/preview). It was paid TWICE per session switch, because
    # `context_items` calls this function to fill `used_tokens`/`cached_tokens`.
    # The meter shows what the session CARRIES (`raw`, below), which never came
    # from this build; the real turn still retrieves (agent.py, chat_once).
    msgs, stats = context_engine.build(
        sysp, sess.get("messages", []), aug_message,
        budget_tokens=budget, retrieve_memory=False)
    compacted = int(stats.get("final_tokens") or 0)
    sysp_tokens = context_engine.count_tokens(sysp)
    transcript = (int(transcript_tokens) if transcript_tokens is not None
                  else sum(context_engine.count_tokens(context_engine.wire_content(m))
                           for m in sess.get("messages", [])))
    # JAG-214: the meter must show what you are CARRYING (system prompt + the full
    # stored transcript + the pending message), NOT the post-compaction build size.
    # That size can never exceed the threshold, so the auto-compact trigger could
    # never fire; and two different sessions both collapsed to the system prompt,
    # so the ctx bar looked identical when switching sessions. Prefer the router's
    # REAL prompt_tokens (JAG-86) when it is larger, so we never under-report.
    raw = sysp_tokens + transcript + context_engine.count_tokens(aug_message)
    real = real_prompt_tokens(session_id)
    if not real:
        # 2027-01-01 (operator: the two circular context icons disagreed —
        # 44% in one, 54% in the other — and swapped on entering/leaving the
        # chat): the in-memory real register is empty after a restart, so the
        # live meter collapsed to the chars/4 estimate while the rail row
        # served the turn-end snapshot persisted in `sess["ctx"]` (the
        # provider's REAL prompt tokens). ONE numerator: when no real value
        # is in memory, fall back to that same persisted snapshot — unless a
        # compaction postdates it (the rail's own freshness rule), because a
        # pre-compaction snapshot describes a transcript that no longer exists.
        _sessd = sess if isinstance(sess, dict) else {}
        _snap = _sessd.get("ctx") if isinstance(_sessd.get("ctx"), dict) else {}
        _cmpd = _sessd.get("compaction") if isinstance(_sessd.get("compaction"), dict) else {}
        try:
            _snap_tok = int(_snap.get("tokens_used") or 0)
            _cmp_ts = float(_cmpd.get("ts") or 0)
            _snap_at = float(_snap.get("at") or 0)
        except (TypeError, ValueError, OverflowError):
            _snap_tok, _cmp_ts, _snap_at = 0, 0.0, 0.0
        if _snap_tok and not (_cmp_ts and (not _snap_at or _cmp_ts > _snap_at)):
            real = _snap_tok
    used = max(raw, int(real)) if real else raw
    pct = round(used / budget * 100, 1) if budget else 0.0
    # JAG-273: how much of the last prompt the provider served from its prefix
    # (KV) cache — the evidence that the static-first ordering actually pays off.
    cached = real_cached_tokens(session_id)
    cache_hit_pct = (round(cached / int(real) * 100, 1)
                     if (real and int(real) > 0) else 0.0)
    out = {**base, "available": True,
           "messages": len(sess.get("messages", [])),
           "tokens_used": used, "pct": pct,
           "estimate_tokens_used": raw,
           "compacted_tokens": compacted,
           "system_tokens": sysp_tokens,
           "transcript_tokens": transcript,
           "final_messages": stats.get("final_messages"),
           "over_threshold": pct >= rllm.AUTOCOMPACT_PCT,
           "over_budget": used > budget,
           "cached_tokens": cached,
           "cache_hit_pct": cache_hit_pct,
           "source": "model" if real else "estimate"}
    out["display"] = context_display(used, budget, len(sess.get("messages", [])))
    if real:
        out["real_tokens_used"] = int(real)
    return out


def prepare_session_for_turn(sess, model=None):
    """Auto-compact the stored transcript BEFORE a turn when it is over threshold.

    JAG-70: runs at the start of the request (before the JAG-51 `since` boundary
    is captured), so message indices stay valid. Extractive + local: no model
    call, so it can never stall a turn. Returns the (possibly reloaded) session.

    JAG-72: the threshold is evaluated against the SAME model-aware budget the
    turn will use, so a small-window remote model is compacted correctly.
    """
    try:
        usage = context_usage(sess["id"], model=model)
        if not usage.get("available") or not usage.get("over_threshold"):
            return sess
        # NOTE (2026-11-07): a turn group used to be "titled" here, deterministically,
        # from its own request before compaction — i.e. the prompt was copied onto the
        # rail. That is not a title (the operator's words: it is just a copy); naming is a model
        # job (the 🏷 subroutine or `chapters action=title`) and a group that is still
        # unnamed simply stays unnamed. The ledger keeps req+digest, so nothing is lost.
        # JAG-99: shrink to TARGET% so the prompt lands back under the trigger with
        # headroom; the system prompt is accounted for.
        # 2026-12-13 (operator: "20% means it shall reach 1/5 of the original"):
        # `target_pct` is a share of the prompt BEFORE this compaction, NOT of the
        # model window. The old basis made the target ~208K on a 1M-window model
        # while the session sat at 30K, so the setting never did anything.
        # The basis is `min(prompt, window)`: a share of the PROMPT the operator
        # asked to shrink, CAPPED at the model window so an over-limit prompt
        # (prompt > window) still targets a size the model can hold.
        _before = usage.get("tokens_used") or 0
        _window = usage.get("budget_tokens") or 0
        _basis = min(_before, _window) if (_before and _window) else (_before or _window)
        target = int(_basis * rllm.AUTOCOMPACT_TARGET_PCT / 100.0)
        stats = compact_session(sess["id"], target, origin="auto", window_tokens=_window)
        # 2026-12-08: only a compaction that ACTUALLY compacted may be announced as
        # one. `compact_session` returns `compacted: 0` when a live Stop cancelled it
        # (JAG-461) or when there was nothing to fold; this publish used to fire
        # regardless, so `context.auto_compact` reported a success with
        # `before: 0, after: 0` — measured on session `architect` at 10:56:19, id
        # 5109444. A reader (the Telegram relay, the feed, an operator auditing why a
        # session sits at 91%) then saw a compaction that never happened. The
        # skipped case now says so, in its own kind.
        if int(stats.get("compacted") or 0):
            publish("context.auto_compact", session=sess["id"],
                    pct=usage.get("pct"), threshold=rllm.AUTOCOMPACT_PCT,
                    target_pct=rllm.AUTOCOMPACT_TARGET_PCT,
                    before=stats.get("input_tokens"), after=stats.get("tokens_after"),
                    compacted=stats.get("compacted"), dropped=stats.get("dropped"),
                    # 2026-11-28: the SAME human marker the manual path carries, so the
                    # Telegram relay shows an auto compaction too (sync, no re-format).
                    marker=stats.get("marker"))
        else:
            publish("context.auto_compact_skipped", session=sess["id"],
                    pct=usage.get("pct"), threshold=rllm.AUTOCOMPACT_PCT,
                    target_pct=rllm.AUTOCOMPACT_TARGET_PCT,
                    compacted=0, aborted=bool(stats.get("aborted")),
                    reason=("a live Stop cancelled the compaction"
                            if stats.get("aborted") else
                            "nothing left to fold inside keep_recent"))
        sess = load_session(sess["id"]) or sess
        # P1 (N9): the compaction may FAIL to reach the target (a keep_recent
        # window full of huge turns cannot shrink further). Say so in the
        # transcript as a durable reason — a resumed run can cite it — instead
        # of silently answering from a clipped context. Pure observability.
        _post = context_usage(sess["id"], model=model)
        if getattr(rllm, "COMPACT_OVERFLOW_NOTE") and _post.get("available") \
                and _post.get("over_threshold"):
            try:
                from longrun.memory.stores import persist_inject
                persist_inject(sess, "observation",
                               "[harness] context_overflow_after_compaction: "
                               "the auto-compaction ran but the prompt is still "
                               "%s%% of the model budget (trigger %s%%). The "
                               "oldest turns may be missing from THIS context; "
                               "the full transcript is on disk and the task "
                               "list is unaffected."
                               % (_post.get("pct"), int(round(rllm.AUTOCOMPACT_PCT))))
                publish("context.overflow_after_compact", session=sess["id"],
                        pct=_post.get("pct"), threshold=rllm.AUTOCOMPACT_PCT)
            except Exception:  # noqa: BLE001 — the note must never break a turn
                pass
        return sess
    except Exception:  # noqa: BLE001 — compaction must never break a turn
        return sess


_SUMMARIZER_PART_CHARS = 1500


def _summarizer_parts(lines, limit, max_parts):
    """Split role-prefixed transcript lines into chunks that fit ONE call.

    JAG-533: the old code cut the whole transcript to `head 70% + tail 30%` and
    DROPPED the middle, so a 100k-token session was summarized from ~10k tokens:
    the call was cheap and the summary could not contain what the model never
    read. Now every part is summarized and the parts are merged.
    """
    parts, cur, size = [], [], 0
    for line in lines:
        if len(line) > limit:
            if cur:
                parts.append("\n".join(cur))
                cur, size = [], 0
            parts.append(line[:limit] + "\n…[one oversized message truncated]…")
            continue
        if cur and size + len(line) + 1 > limit:
            parts.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    if cur:
        parts.append("\n".join(cur))
    if len(parts) > max_parts:
        head = max(1, max_parts // 2)
        tail = max(0, max_parts - head)
        omitted = len(parts) - head - tail
        kept = parts[:head] + (parts[len(parts) - tail:] if tail else [])
        # State the omission IN the input: a silent gap reads as "nothing happened".
        kept[head - 1] = kept[head - 1] + (
            "\n…[%d part(s) omitted from the middle: transcript longer than %d "
            "parts]…" % (omitted, max_parts))
        parts = kept
    return parts


def _summarizer_prompt(body, index, total):
    """Prompt for one part (or the whole transcript when `total == 1`)."""
    head = rllm.SUMMARIZER_INSTRUCTION.rstrip()
    if total > 1:
        head += ("\n\nThis is PART %d of %d of one long conversation. Compress ONLY "
                 "this part; the parts are merged into one summary afterwards."
                 % (index + 1, total))
    # I-6: the escape marker is only useful if the reader is told what it means,
    # and this note must NOT be a config leaf: the instruction above is user-
    # editable (compaction.local.yaml wins over the shipped file), so a security
    # invariant placed there can be overwritten by an operator edit.
    return head + "\n\n" + QUOTED_LABEL_NOTE + "\n\nTRANSCRIPT:\n" + body


def _merge_prompt(answers):
    """Prompt that folds the part summaries into ONE block."""
    return ("Merge the %d partial summaries of ONE long conversation into a single "
            "compact summary. Keep every decision and its rationale, every concrete "
            "fact (numbers, paths, names, ids, error messages), user preferences and "
            "every still-open task. Drop repetition, narration and partial reasoning. "
            "Write in the language of the summaries.\n\nPARTIAL SUMMARIES:\n%s"
            % (len(answers), "\n\n".join(answers)))


def _record_llm_cost(session, model, usage, tag=None):
    """JAG-531: price a NON-chat LLM call into the session ledger.

    Compaction, auto-title and the other background helpers used to call the
    model without `usage=`, so their tokens (and money) never reached the Cost
    panel. Never raises — accounting must not break a turn.
    """
    if not session or not usage:
        return None
    try:
        from longrun.model import costs as _costs
        rec = _costs.record(session, model, usage)
        if rec:
            if tag:
                rec["tag"] = tag
            publish("cost.usage", session=session, call=rec)
        return rec
    except Exception:  # noqa: BLE001
        return None


def summarize_with_llm(messages, model=None, session=None, meta=None, cancel=None):
    """Public accessor for the ONE model summariser (`_summarize_with_llm`).

    The peek fallback in `tools.py` calls this seam instead of reaching the
    private function, so the compaction contract has one home.
    """
    return _summarize_with_llm(messages, model=model, session=session,
                               meta=meta, cancel=cancel)


def _summarize_with_llm(messages, model=None, session=None, meta=None, cancel=None):
    """JAG-103: let the MODEL do the compaction.

    Summarize the OLDER turns into one faithful, compact block (decisions, facts,
    file paths/commands, user preferences, open tasks) in the transcript's own
    language. Reuses `stream_with_fallback` (role "summarizer") — no bespoke router
    code. Returns the summary text, or None on ANY failure so the caller falls back
    to the local extractive merge (compaction must never stall a turn).

    JAG-110: when `meta` (a dict) is passed, records `meta["model"] = <alias that
    actually answered>`, so the UI can show WHICH model did the compaction.

    JAG-431r: the summarizer instruction + max_chars live in
    `config/compaction.yaml` (see `rllm.SUMMARIZER_INSTRUCTION` /
    `rllm.SUMMARIZER_MAX_CHARS`). The instruction is the AGGRESSIVE one that
    asks the model to TARGET ~10x compression and drop narration / repetition /
    partial reasoning — what the user sees as "the harness ordered the LLM to
    compact the chat's context".

    JAG-533: map-reduce. `SUMMARIZER_INPUT_CHARS` is the window of ONE call, not
    the amount of context summarized. Every part of the old transcript is
    summarized and the part summaries are merged, with `SUMMARIZER_MAX_PARTS`
    bounding the cost. `meta["parts"]` reports how many calls it took.
    """
    lines = []
    for m in messages:
        content = m.get("content") or ""
        # JAG-238: a stored message may carry a non-string content.
        if not isinstance(content, str):
            content = str(content)
        content = content.strip()
        if content:
            # I-6: content keeps its newlines here, so a line inside a tool result
            # or a file could impersonate a turn. Escape role-looking line starts
            # BEFORE the label we add, so the only unescaped label is the real one.
            lines.append("%s: %s" % (m.get("role", "?"),
                                     escape_role_labels(content)))
    transcript = "\n".join(lines)
    if not transcript.strip():
        return None
    input_chars = rllm.SUMMARIZER_INPUT_CHARS
    output_chars = rllm.SUMMARIZER_OUTPUT_CHARS
    try:
        max_parts = int(rllm.SUMMARIZER_MAX_PARTS)
    except Exception:  # noqa: BLE001
        max_parts = 24
    # JAG-160: honour an explicitly pinned summarizer model (Settings -> Models)
    # before falling back to pattern-based routing for the "summarizer" role.
    # JAG-509: `model: "@chat"` is the DYNAMIC choice — compaction then runs on
    # whatever model the chat turn is using right now (the session pin, else the
    # harness default), so the summary is produced by the same LLM as the chat.
    if not model:
        try:
            from longrun.model import routing as _routing
            pinned = _routing.role_model("summarizer")
            if pinned and _routing.is_dynamic_ref(pinned):
                model = _routing.turn_model(session) if session else None
            else:
                model = pinned
        except Exception:  # noqa: BLE001
            model = None
    # JAG-431r2: the answer cap is separate from the input cap.
    base_mt = max(120, output_chars // 4)
    # A part only needs to carry the gist forward; the merge pass writes the final
    # block, so parts are shorter than the whole summary.
    part_mt = max(120, min(output_chars, _SUMMARIZER_PART_CHARS) // 4)

    def _call(prompt, mt):
        """One summarizer call; retries once when a reasoning model only thought."""
        _u = {}
        answer, think, used = stream_with_fallback(
            [{"role": "user", "content": prompt}], model, "summarizer",
            lambda ch, t: None, timeout=180,
            max_tokens=mt,
            usage=_u,
            # JAG-461: Stop must abort a running compaction too — plumb the session's
            # abort flag into the stream so pressing ■ kills the summarizer call
            # (it used to ignore Stop and keep decoding until it finished).
            cancel=cancel)
        _record_llm_cost(session, used or model, _u, "summarizer")
        # JAG-487: a REASONING summarizer can spend the ENTIRE budget thinking and
        # emit no answer at all — the call "succeeds", the summary is empty, and the
        # compaction silently degrades to the extractive merge. Measured on a
        # 317-message session with meta/muse-spark: 1500 and 3000 tokens → 0 chars of
        # answer; 4500 → the real summary. Retry ONCE with a bigger budget.
        if not (answer or "").strip() and (think or "").strip():
            _u2 = {}
            answer, think, used = stream_with_fallback(
                [{"role": "user", "content": prompt}], model, "summarizer",
                lambda ch, t: None, timeout=180,
                max_tokens=max(mt, int(output_chars * 3 // 4)),
                usage=_u2,
                cancel=cancel)
            _record_llm_cost(session, used or model, _u2, "summarizer")
        # The instruction promises the <analysis> scratchpad is stripped
        # before the summary is inserted; do it HERE, the one seam every
        # part answer and the merge answer pass through.
        from longrun.model import context_engine as _ce
        return _ce.strip_analysis_scratchpad((answer or "").strip()), used

    try:
        if len(transcript) <= input_chars:
            bodies = [transcript]
        else:
            bodies = _summarizer_parts(lines, input_chars, max_parts)
        answers, used_model = [], None
        total = len(bodies)
        for i, body in enumerate(bodies):
            ans, used = _call(_summarizer_prompt(body, i, total),
                              base_mt if total == 1 else part_mt)
            if not ans:
                return None
            used_model = used_model or used
            answers.append(ans)
        answer = answers[0] if total == 1 else "\n\n".join(answers)
        if total > 1 and len(answer) > output_chars:
            merged, used = _call(_merge_prompt(answers), base_mt)
            if not merged:
                return None
            answer = merged
            used_model = used_model or used
        if meta is not None:
            meta["model"] = used_model
            meta["parts"] = total
        if len(answer) > output_chars:
            answer = answer[:output_chars].rstrip() + "…"
        return answer or None
    except Exception:  # noqa: BLE001 — never let summarization break compaction
        return None


# The 🏷 autoname subroutine: one direct model call names EVERY untitled Turn.*
# group (see `autoname_untitled`). Kept next to the summarizer because both are
# "harness calls the model outside the tool loop" jobs.
def _output_language():
    """The configured language for generated labels — `auto` (follow the request).

    One reader for the value: `registry.output_language()` (Settings ▸ Harness ▸
    Output language, `config/tools.yaml` `language.output`).
    """
    try:
        from longrun.tools import registry
        return registry.output_language()
    except Exception:  # noqa: BLE001 — a config read must never break the button
        return "auto"


def _name_instruction(language):
    """The naming prompt, in the configured OUTPUT LANGUAGE.

    2026-12-05 (operator): the title/justification follows ONE configured value
    (`registry.output_language`, Settings ▸ Harness). It is FLEXIBLE, not hardcoded:
    `auto` (the default) keeps the ORIGINAL rule — each label in the language of ITS
    OWN request, so an Italian chat gets Italian labels and an English one English,
    switching per item. A pinned name ("English", "Italian", …) forces EVERY label to
    that language instead. No language is baked in.
    """
    try:
        from longrun.tools import registry
        auto = registry.is_auto_language(language)
    except Exception:  # noqa: BLE001
        auto = True
    if auto:
        lang_clause = ("BOTH written in the SAME language as that item's OWN request — "
                       "switch language per item, because the operator may write in more "
                       "than one; never translate a request into another language")
    else:
        lang_clause = ("BOTH written in %s — the SAME language for every item, whatever "
                       "language the request itself is in" % str(language))
    return (
        "You are labelling the CHAPTERS of a coding-assistant chat. Each item below is a "
        "TURN group: a user request and the answer that followed. For EVERY item, produce a "
        "short TITLE and a one-line SUMMARY, " + lang_clause + ".\n"
        "TITLE: a PARAPHRASE, 3-7 words, of what the user wanted DONE. Never reuse the "
        "request's own wording or a slice "
        "of it: a reprinted prompt tells the operator nothing they cannot read above. No "
        "lead-in (\"request to\", \"the user asks\", \"please\") and no trailing "
        "confirmation (\"ok?\", \"or is that fine?\").\n"
        "  e.g. request \"so should we change something or is it fine as it is?\" -> "
        "title \"Decide: change it or keep it\"\n"
        "SUMMARY: one line — what was asked and what the answer delivered. Never a copy of "
        "the request.\n"
        "An item with no captured request: title what that harness output was about.\n"
        "Use ONLY the item's own request/context; never invent facts you were not given.\n"
        "Reply with ONLY a JSON array (no prose, no code fence), one object per id:\n"
        '[{"id":"g51","title":"Decide: change it or keep it","summary":"…"}]\n\n'
        "ITEMS:\n")

# Appended to a RETRY when the model only reprinted the requests: `set_title` refuses
# a copy, so the round applied nothing and one stricter attempt is worth spending.
_NAME_STRICT = (
    "\nRETRY: the previous answer copied the request text. Write a SUMMARY in your own "
    "words — what the operator wanted — never a slice of the request.\n")

#: Items per naming call. ONE call for every group spent the whole completion budget on
#: the model's thinking and returned "" (measured 2026-11-07 on the 144-group `Master`
#: chat: completion 8000/8000 = reasoning, answer 0 chars; at 24 items the JSON still
#: came back cut mid-array). Batching keeps the answer inside the cap, and the parser
#: salvages the complete objects when a reply is cut anyway.
_NAME_BATCH = 24
_NAME_BATCH_MIN = 4


def _salvage_objects(text):
    """Every COMPLETE top-level `{…}` object in `text`, tolerating a truncated array.

    A reasoning model can spend the whole completion budget thinking and then hit the
    cap in the middle of its JSON (measured 2026-11-07 on the 144-group `Master` chat:
    24 items -> 25571 chars of thinking, the array cut at 4812 chars with no closing
    `]`). The objects written BEFORE the cut are complete and perfectly usable, and
    the all-or-nothing `json.loads` threw them all away.
    """
    out, depth, start, in_str, esc = [], 0, -1, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth:
                depth -= 1
                if depth == 0 and start >= 0:
                    out.append(text[start:i + 1])
                    start = -1
    return out


def _parse_name_json(text):
    """Parse the autoname reply into [{"id","title","summary"}].

    Tolerant of a ```code fence``` or surrounding prose AND of a reply cut mid-array
    (the complete objects survive). Returns [] when nothing usable is found.
    """
    if not text:
        return []
    s = str(text).strip()
    if "```" in s:  # keep the fenced block's body, if any
        for part in s.split("```"):
            if "[" in part and "]" in part:
                s = part
                break
    i = s.find("[")
    if i < 0:
        return []
    j = s.rfind("]")
    body = s[i:j + 1] if j > i else s[i:]
    data = None
    try:
        parsed = json.loads(body)
        if isinstance(parsed, list):
            data = parsed
    except Exception:  # noqa: BLE001
        data = None
    if data is None:
        data = []
        for frag in _salvage_objects(body):
            try:
                it = json.loads(frag)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(it, dict) and str(it.get("id") or "").strip():
                data.append(it)
        if not data:
            return []
    out = []
    for it in data:
        if isinstance(it, dict) and str(it.get("id") or "").strip():
            out.append({"id": str(it["id"]).strip(),
                        "title": str(it.get("title") or "").strip(),
                        "summary": str(it.get("summary") or "").strip()})
    return out


def autoname_untitled(session, model=None, cancel=None, rounds_max=40):
    """Name EVERY untitled TURN group with the chat model — no tool-call budget.

    The 🏷 button used to just PROMPT the agent ("use `chapters` action=untitled…"),
    and that turn always died after one page: `chapters action=untitled` shows at
    most 8 ids and a chat turn may spend only CHAT_TOOL_MAX_STEPS (8) real tool
    calls before the keepgoing loop stops — renaming creates no todo, so
    `keepgoing.decide` sees zero open nodes and returns `goal_reached`. Naming is
    bookkeeping, not work, so it must not ride the work budget.

    This is a SUBROUTINE, like the compaction summarizer: direct calls to the
    SESSION's OWN chat model that return a title+summary for the untitled groups
    (`_NAME_BATCH` per call), applied server-side, repeated until none remain — no
    per-call tool budget and no page cap.

    A title is a SUMMARY of the request; `threads.set_title` refuses one that only
    reprints the prompt, so a lazy answer applies nothing. In that case the model
    is asked ONCE more with an explicit warning; if it still only copies, the
    groups stay UNTITLED — the old deterministic fallback filled the rail with
    truncated prompts (operator, 2026-11-07). Returns {"ok", "session", "titled",
    "remaining", "model", "rounds"}.
    """
    from longrun.memory import threads as th
    if isinstance(session, dict):
        sid = str(session.get("id") or "").strip()
        sess = session
    else:
        sid = str(session or "").strip()
        sess = None
    if not sid:
        return {"ok": False, "error": "session required"}
    if sess is None:
        sess = load_session(sid)
    ref = resolve_ctx_model(sess, model)
    titled = 0
    used = None
    rounds = 0
    retried = False
    batch = _NAME_BATCH
    while rounds < int(rounds_max):
        if cancel is not None and cancel():
            # b540d4fe2d38: Stop must not leave the naming loop running. Without this the
            # cancelled call returned "", the copy-retry fired, and the loop paid
            # another (cancelled) generation — the "rename loop" the operator hit.
            break
        groups = th.untitled_turn(sid)
        if not groups:
            break
        chunk = groups[:max(1, min(batch, len(groups)))]
        rounds += 1
        items = []
        for g in chunk:
            req = str(g.get("req") or "").replace("\n", " ")[:160] or "(not captured)"
            ctx = str(g.get("digest") or "").replace("\n", " ")[:160] or "(not captured)"
            items.append('id=%s request="%s" context="%s"' % (g.get("id"), req, ctx))
        prompt = (_name_instruction(_output_language())
                  + (_NAME_STRICT if retried else "") + "\n".join(items))
        # Room for the JSON answer AND for a reasoning model's thinking: measured on
        # dgx:nex-n25 (~9k chars of think + 2k of JSON for 12 groups), 80+60/g was
        # 800 tokens — the whole budget went to the think block and the answer was "".
        budget = max(1600, min(8000, 700 + 320 * len(chunk)))

        def _call(ask, mt):
            _u = {}
            ans, think, used_one = stream_with_fallback(
                [{"role": "user", "content": ask}], ref, "chat",
                lambda ch, t: None, timeout=180, max_tokens=mt,
                usage=_u, cancel=cancel)
            _record_llm_cost(sid, used_one or ref, _u, "title")
            return ans, think, used_one

        try:
            answer, think, used_one = _call(prompt, budget)
        except Exception:  # noqa: BLE001 — naming must never break the button
            answer, think, used_one = None, None, None
        if cancel is not None and cancel():
            break
        used = used_one or used
        applied = 0
        for item in _parse_name_json(answer):
            ok, _g = th.set_title(sid, item["id"], item["title"],
                                  summary=(item["summary"] or None))
            if ok:
                applied += 1
        titled += applied
        if applied:
            retried = False
            batch = _NAME_BATCH      # a usable answer: back to full batches
            continue
        if (not (answer or "").strip() and (think or "").strip()
                and len(chunk) > _NAME_BATCH_MIN):
            # The think block ate the whole completion budget (measured 2026-11-07 on
            # the 144-group `Master` chat: 8000/8000 was reasoning, answer ""). Ask for
            # FEWER items with the same room — the old "retry with more room" asked for
            # LESS than the first attempt (min(6000, budget*3)) and failed identically.
            batch = max(_NAME_BATCH_MIN, len(chunk) // 2)
            retried = False
            continue
        if retried:
            break          # two copies in a row: leave the groups untitled
        retried = True     # the model only reprinted the prompt — ask once, stricter
    remaining = len(th.untitled_turn(sid))
    return {"ok": True, "session": sid, "titled": titled,
            "remaining": remaining, "model": used, "rounds": rounds}


#: Sessions with a naming run IN FLIGHT — a second 🏷 click must not start a second
#: model call for the same session.
_NAMING_IN_FLIGHT = set()
_NAMING_LOCK = threading.Lock()


def annotate_naming(rows):
    """4a1c5cc7f47e: say WHICH of these sessions is naming right now (backend truth).

    The rail painted the 🏷 marker from a start/close event pair only, so a run
    whose `threads.named` never reached the browser (a hidden tab, an SSE gap, a
    service restart that killed the daemon thread — measured live: `threads.naming`
    at 09:15:30 with no close, restart at 09:17:00) left the row busy forever, and
    every other render dropped the marker while the run was still going.
    `_NAMING_IN_FLIGHT` already IS that truth; this puts it on `/api/sessions` so
    the WebUI can reconcile instead of waiting for an event that never comes.
    """
    try:
        with _NAMING_LOCK:
            naming = set(_NAMING_IN_FLIGHT)
    except Exception:  # noqa: BLE001 — a status flag must never break the list
        return rows
    for r in rows:
        try:
            r["naming"] = r.get("id") in naming
        except Exception:  # noqa: BLE001
            continue
    return rows


def autoname_async(session, model=None):
    """Start `autoname_untitled` in the BACKGROUND and answer AT ONCE.

    Naming is ONE model call that takes minutes on a local reasoning model (measured
    on dgx:nex-n25: >45 s before the first JSON token, ~9k characters of thinking for
    12 groups). The route used to hold the HTTP request open for the whole call, so
    the operator clicked 🏷 and saw the button spin with nothing happening. The
    labels arrive through the `threads.updated` feed as each title is written, and
    `threads.named` reports the totals when the run ends (including "the model
    summarised nothing", which the UI must say instead of storing a copy of the
    prompt). Returns {"ok", "started", "session", ...}.

    2026-12-08: the run is PARALLEL to a chat turn — it no longer queues behind the
    session's turn lock (see `_run`), so the 🏷 starts naming as soon as it is asked.
    """
    if isinstance(session, dict):
        sid = str(session.get("id") or "").strip()
        sess = session
    else:
        sid = str(session or "").strip()
        sess = None
    if not sid:
        return {"ok": False, "error": "session required"}
    # 4a1c5cc7f47e: resolve the session BEFORE the in-flight guard is taken. A raise here
    # used to leave `sid` in `_NAMING_IN_FLIGHT` forever, so every later 🏷 answered
    # "already naming this session" and nothing ever ran again (measured).
    if sess is None:
        sess = load_session(sid)
    with _NAMING_LOCK:
        if sid in _NAMING_IN_FLIGHT:
            return {"ok": True, "started": False, "session": sid,
                    "reason": "already naming this session"}
        _NAMING_IN_FLIGHT.add(sid)

    def _run():
        try:
            # 2026-12-08 (operator: *"voglio giri in parallelo"*): naming runs IN
            # PARALLEL to a chat turn. It used to take `events.turn_lock(sid)`
            # (b540d4fe2d38, to keep ONE generation at a time), so a 🏷 clicked
            # mid-turn sat in the queue for the WHOLE turn — measured live on
            # `architect`: `threads.naming` at 16:23:06, the turn ended 16:32:35,
            # the first title was written at 16:33:07 — while the rail already
            # painted the control as busy. Two generations on one session are
            # accepted now (the chat turn, and this bookkeeping subroutine); the
            # thread ledger serialises its own read-modify-write (`threads.LOCK`),
            # and `_NAMING_IN_FLIGHT` still keeps ONE naming per session.
            res = autoname_untitled(sess, model=model,
                                    cancel=lambda: is_aborted(sid))
            publish("threads.named", session=sid, titled=res.get("titled", 0),
                    remaining=res.get("remaining", 0), model=res.get("model"))
        except Exception as e:  # noqa: BLE001 — naming must never break the feed
            publish("threads.named", session=sid, titled=0, remaining=-1,
                    error=str(e)[:200])
        finally:
            # 4a1c5cc7f47e: a Stop this run consumed must not survive — a leftover flag
            # made the NEXT 🏷 break at round 0 ("naming…" and nothing labelled).
            # JAG-461 (the SAME rule as the compactor): consume it ONLY when this run
            # owns it — with a chat turn in flight the Stop belongs to the chat, and
            # clearing it here would make the operator's Stop do nothing.
            try:
                if is_aborted(sid) and not events.session_active(sid):
                    clear_abort(sid)
            except Exception:  # noqa: BLE001
                pass
            with _NAMING_LOCK:
                _NAMING_IN_FLIGHT.discard(sid)

    # 5955a8841bda: a START event with the session, so the rail can show WHICH chat is
    # naming (the run used to be invisible until it closed, and the operator could
    # not tell a busy session from an idle one). `threads.named` still closes it.
    publish("threads.naming", session=sid, started=True)
    try:
        threading.Thread(target=_run, name="autoname:%s" % sid, daemon=True).start()
    except Exception as e:  # noqa: BLE001 — a thread that never starts has no guard
        with _NAMING_LOCK:
            _NAMING_IN_FLIGHT.discard(sid)
        publish("threads.named", session=sid, titled=0, remaining=-1,
                error=str(e)[:200])
        return {"ok": False, "started": False, "session": sid, "error": str(e)[:200]}
    return {"ok": True, "started": True, "session": sid}


# 2026-12-13: the smallest summary the verbatim-window floor must leave room for.
# A compaction that keeps `keep_recent` turns but no summary at all loses the WHY
# of everything before them, so the floor reserves a token budget for the summary.
_MIN_SUMMARY_TOKENS = 512


def _hybrid_tail(messages, keep_recent, min_tokens, cap_tokens=None):
    """Hybrid tail: (effective_keep_messages, tail_tokens) for a compaction.

    `keep_recent` counts MESSAGES; a tail of N short messages can hold only a
    few hundred tokens, so the count alone is not a floor. Expand the tail
    backwards until it holds at least `min_tokens` TOKENS, bounded by
    `cap_tokens` (the window cap the caller derived) and by the transcript
    itself — at least one message must remain to fold. `min_tokens` 0 (or a
    cap below the count's own size) leaves the pure message count untouched:
    the initial `keep_recent` messages are a floor of their own and are never
    cut by this helper (the engine shrinks an over-budget window itself).
    """
    from longrun.model import context_engine
    msgs = list(messages or [])
    keep = max(0, min(int(keep_recent or 0), len(msgs)))
    tail = (sum(context_engine.count_tokens(m.get("content", ""))
                for m in msgs[len(msgs) - keep:]) if keep else 0)
    floor = int(min_tokens or 0)
    if cap_tokens:
        floor = min(floor, int(cap_tokens))
    while floor > 0 and tail < floor and keep < max(0, len(msgs) - 1):
        keep += 1
        tail += context_engine.count_tokens(msgs[len(msgs) - keep].get("content", ""))
    return keep, tail


def _fold_cause(shrank, floor_expanded, floor_tokens, kept_n, folded_n,
                kind=None):
    """The compaction card's closing sentence: name the TRUE cause.

    A fold stopped by the keep_recent tail floor must say so: the old text
    blamed every no-shrink on an "extractive merge of a short session", which
    is false on a long transcript the floor held almost entirely verbatim.
    """
    trigger = int(round(rllm.AUTOCOMPACT_PCT))
    if shrank:
        return ("The oldest turns were merged into the leading summary "
                "block so the next reply has room to land under the "
                "%d%% trigger." % trigger)
    if floor_expanded:
        return ("The fold did not shrink the prompt: the keep_recent "
                "tail floor (%s tokens) held %d message(s) verbatim, "
                "so only %d message(s) folded and the summary block "
                "is longer than the turns it replaced, so this "
                "compaction alone does not move the context bar "
                "under the %d%% trigger."
                % (_short_tokens(floor_tokens), kept_n, folded_n, trigger))
    # Name the merge that ACTUALLY ran: this sentence used to say
    # "extractive" unconditionally, which was false on every llm fold
    # (measured live 2026-12-15: summary="llm", card said extractive).
    label = {"llm": "llm merge", "extractive": "extractive merge",
             "carried": "carried-forward summary"}.get(kind,
                                                       "extractive merge")
    return ("The fold did not shrink the prompt: the summary block is "
            "longer than the turns it replaced (%s of a "
            "short session), so this compaction alone does not move "
            "the context bar under the %d%% trigger." % (label, trigger))


def _resolve_tail(sess, messages, keep_recent, window_tokens, tail_min_tokens,
                  sysp_tokens):
    """Resolve (window, effective_keep, tail_tokens, floor) for compact_session.

    The AUTO caller passes its window explicitly; every other caller (manual
    /api/context/compact, the context tool, Telegram) passed NONE, so the room
    floor could defeat the fold on a small window. Derive the same window here
    when a caller passes none — one cap, every path. Fail-open throughout: a
    cap or a floor must never fail a compaction.
    """
    if window_tokens is None:
        try:
            window_tokens = rllm.context_budget(resolve_ctx_model(sess))
        except Exception:  # noqa: BLE001
            window_tokens = None
    if tail_min_tokens is None:
        try:
            tail_min_tokens = int(rllm.KEEP_RECENT_MIN_TOKENS)
        except Exception:  # noqa: BLE001 — fall back to count-only
            tail_min_tokens = 0
    cap = (max(0, int(window_tokens) - int(sysp_tokens) - _MIN_SUMMARY_TOKENS)
           if window_tokens else None)
    keep, tail = _hybrid_tail(messages, int(keep_recent),
                              int(tail_min_tokens or 0), cap_tokens=cap)
    return window_tokens, keep, tail, tail_min_tokens


def _recovery_pointer(session, messages, kept):
    """Where the folded history survives: the session's append-only log.

    A pointer by MESSAGE INDEX would rot on contact — compaction itself
    re-anchors the kept tail (see the re-anchor block in compact_session).
    The history log (`<sid>.log`, stores round 163) is append-only, so its
    LINE range and its entry TIMESTAMP range are stable addresses: everything
    logged up to this compaction sits at lines 1..N, entries ts_first..ts_last.
    Returns None when there is no log to point at — a pointer to nothing is a
    lie, so the summary then carries none.
    """
    try:
        from longrun.memory import stores as _stores_rp
        path = _stores_rp.history_log_path(session)
        if not path or not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        lines = text.splitlines()
        if not lines:
            return None
        from longrun.harness import recall_log
        entries = recall_log.entries(text)
        return {"session": session, "log": path, "lines": [1, len(lines)],
                "entries": len(entries),
                "ts_first": entries[0]["ts"] if entries else None,
                "ts_last": entries[-1]["ts"] if entries else None,
                "folded_messages": max(0, len(messages or []) - int(kept or 0))}
    except Exception:  # noqa: BLE001 — a pointer must never fail a compaction
        return None


def _append_recovery_pointer(msgs, pointer):
    """Append the TWO pointer lines to the summary block; returns lines added.

    The recovery path named is the EXISTING `context` tool (action=grep /
    action=count over `<sid>.log`, tools._context_recall) — no new tool is
    registered for this. `chapters` is named only to say it gives a digest.
    """
    if not pointer:
        return 0
    _span = (" (entries %s to %s)" % (pointer.get("ts_first"), pointer.get("ts_last"))
             if pointer.get("ts_first") and pointer.get("ts_last") else "")
    lines = [
        "[recovery] %d folded message(s) are not lost: they survive verbatim in "
        "this session's history log, lines %d-%d%s."
        % (int(pointer.get("folded_messages") or 0),
           int(pointer["lines"][0]), int(pointer["lines"][1]), _span),
        "[recovery] Recover any detail with the `context` tool, action=grep "
        "(pattern=<regex>, session=%s), or count matches with action=count; "
        "`chapters` returns only a digest." % pointer.get("session"),
    ]
    for msg in msgs or []:
        if isinstance(msg, dict) and msg.get("role") == "system" \
                and str(msg.get("content") or ""):
            msg["content"] = str(msg["content"]).rstrip() + "\n" + "\n".join(lines)
            return 2
    return 0


def _attach_recovery_pointer(session, messages, msgs, stats):
    """Compute the recovery pointer, store it on stats, append its lines.

    The summary the continuation reads must say WHERE the folded detail
    survives and HOW to get it back, addressed by log lines + entry ts —
    never by message index, which this very compaction has just shifted.
    Fail-open: a pointer must never block a compaction.
    """
    try:
        _ptr = _recovery_pointer(session, messages, int(stats.get("kept") or 0))
        if _ptr and stats.get("compacted"):
            stats["recovery_pointer"] = _ptr
            _append_recovery_pointer(msgs, _ptr)
    except Exception:  # noqa: BLE001
        pass


def compact_session(session, budget_tokens=None, keep_recent=None, origin=None,
                    window_tokens=None, tail_min_tokens=None):
    """Compact a session transcript in place under the token budget (v0.5).

    Uses the v0.3 extractive compaction; the newest messages stay verbatim,
    older ones are merged into a synthetic summary message. Returns stats.

    JAG-102/JAG-110: called WITHOUT `budget_tokens` this is the MANUAL "compact
    now" action; it FORCES a fold so a short session still shrinks and the
    summarizer runs.

    2026-12-13 (operator: "compaction settings not respected"): the manual action
    now uses the SAME `target_pct` policy as the automatic one — a share of the
    prompt it is about to fold — instead of the hidden `COMPACT_FORCE_RATIO`. A
    hidden ratio is a setting the operator cannot see or tune. JAG-526 still holds:
    both paths keep `KEEP_RECENT` from the Context panel, and `keep_recent` is now
    a hard FLOOR (the room never shrinks below the verbatim window + a minimum
    summary; see the floor below).
    """
    from longrun.model import context_engine
    sess = load_session(session) if session else None
    if not sess:
        return {"error": "session not found: %s" % session}
    messages = sess.get("messages", [])
    current = sum(context_engine.count_tokens(m.get("content", "")) for m in messages)
    # 3af56ac272cf: render the system prompt ONCE. It is both the room the
    # transcript must fit into AND the offset between the transcript's own token
    # count and the prompt the provider really receives — the ctx meter's basis.
    _sysp_tokens = context_engine.count_tokens(chat_system_prompt(sess))
    if budget_tokens:
        budget = int(budget_tokens)
        # JAG-99: the system prompt is sent uncompacted and consumes the budget,
        # so the transcript is compacted against what is really LEFT for it.
        room = max(1024, budget - _sysp_tokens)
    else:
        # 2026-12-13 (operator: "compaction settings not respected"): the MANUAL
        # action now uses the SAME policy as the automatic one — `target_pct` of
        # the prompt it is about to fold — instead of the hidden
        # COMPACT_FORCE_RATIO. The operator tunes `auto target (%)` and expects the
        # button to obey it ("20% means it shall reach 1/5 of the original"). The
        # keep_recent floor below still guarantees the verbatim window survives.
        budget = max(1024, int((_sysp_tokens + current)
                               * rllm.AUTOCOMPACT_TARGET_PCT / 100.0))
        room = max(256, budget - _sysp_tokens)
    manual = not budget_tokens
    if manual and keep_recent is None:
        # JAG-526: the button used a HIDDEN 2-message window, so a 326-message
        # session collapsed to 3 messages while the Context panel said keep=8.
        # The panel's policy is the contract for BOTH paths; `force` below still
        # guarantees the button actually shrinks the transcript.
        keep_recent = rllm.KEEP_RECENT
    # JAG-431r: the AUTO path used the engine's DEFAULT_KEEP_RECENT (8) which
    # let the OLD half of the transcript survive a compact — so a 22-msg
    # session only shrunk to 11 and the meter barely moved. The policy file
    # now drives `keep_recent` (default 4), and we honour it when the caller
    # did not pin one explicitly.
    if keep_recent is None:
        keep_recent = rllm.KEEP_RECENT
    # Hybrid tail + window cap on BOTH paths (see _resolve_tail).
    _requested_keep = int(keep_recent)
    window_tokens, keep_recent, _tail_tokens, tail_min_tokens = _resolve_tail(
        sess, messages, keep_recent, window_tokens, tail_min_tokens, _sysp_tokens)
    # The floor EXPANDED the verbatim window past the requested count: when
    # that is what kept the fold from shrinking the prompt, the card's
    # no-shrink note must name this cause, not blame a short session.
    _floor_expanded = bool(int(tail_min_tokens or 0) > 0
                           and int(keep_recent) > _requested_keep)
    # 2026-12-13 (operator: "the remaining messages not respected"): `keep_recent`
    # is a FLOOR, not a hint. Never shrink the room so far that the newest
    # `keep_recent` messages cannot survive verbatim (plus a minimum summary).
    # Measured on `architect`: a hard target smaller than the fixed system prompt
    # drove the room to 1024 and the window collapsed to a single message. The
    # prompt may then land ABOVE `target_pct`; the honest overflow note reports it
    # — better than silently deleting the operator's working set.
    try:
        _keep_msgs = messages[-int(keep_recent):] if int(keep_recent) > 0 else []
        room = max(room, context_engine._msgs_tokens(_keep_msgs) + _MIN_SUMMARY_TOKENS)
        # Never raise (or leave) the room ABOVE what the model window can hold:
        # when even the SYSTEM PROMPT exceeds the window (a tiny pinned window in
        # tests, a mis-set host) padding the room only DEFEATS the fold — the
        # prompt cannot get under the target anyway. `window_tokens` is the model
        # window when the caller knows it.
        if window_tokens:
            room = min(room, max(1024, int(window_tokens) - _sysp_tokens))
    except Exception:  # noqa: BLE001 — a floor must never fail a compaction
        pass
    # JAG-461: a compaction is ABORTABLE. Stop in this session must kill the
    # summarizer call and leave the transcript untouched (before this, a compaction
    # ignored Stop and kept decoding until it finished — "premuto stop e andata
    # avanti"). Checked before we start and again before we apply, so a Stop during
    # the slow summarizer wins either way.
    def _cancelled():
        try:
            return is_aborted(session)
        except Exception:  # noqa: BLE001
            return False

    if _cancelled():
        # JAG-461: consume the Stop only when no OTHER turn owns it (a concurrent
        # chat turn's abort must not be silently swallowed by a compaction).
        try:
            if not events.session_active(session):
                clear_abort(session)
        except Exception:  # noqa: BLE001
            pass
        return {"session": session, "aborted": True, "origin": origin or "manual",
                "compacted": 0, "messages_after": len(messages), "summary": None}
    meta = {}
    # JAG-431r2: mark the session as "running" for the duration of the summarizer
    # call so the session list shows a spinner while the (possibly different)
    # compaction model is working. The turn_begin/turn_end bracket is the same
    # mechanism the chat turn uses; we guard with try/finally so a crashed
    # summarizer never leaves the session stuck as "running".
    # If a turn is ALREADY running (user clicked compact mid-turn), do NOT
    # overwrite its token — the session already shows as busy.
    from longrun.core import events as _ev
    already_active = events.session_active(session)
    tok = None if already_active else _ev.turn_begin(session)
    try:
        # CliffCompaction (arXiv:2609.26779) C-1: the policy offers BOTH modes.
        # `summarizer.mode=extractive` is the paper's faithful path — truncate,
        # never rephrase: we simply DO NOT pass a summarizer, so the engine's
        # mechanical merge runs with no model call (strictly cheaper). The
        # default `llm` keeps the faithful-prose path unchanged.
        from longrun.model import compaction_config as _ccfg
        _mode = str((_ccfg.load().get("summarizer") or {}).get("mode") or "llm").lower()
        meta["mode"] = _mode
        if _mode == "extractive":
            kwargs = {"force": manual,
                      "manifest": (sess or {}).get("tool_cards")}
        else:
            kwargs = {"summarizer": lambda old: _summarize_with_llm(old, meta=meta,
                                                                    session=session,
                                                                    cancel=_cancelled),
                      "force": manual,
                      "manifest": (sess or {}).get("tool_cards")}
        if keep_recent is not None:
            kwargs["keep_recent"] = keep_recent
        msgs, stats = context_engine.compact(messages, room, **kwargs)
        stats["keep_recent_messages"] = int(keep_recent)
        stats["keep_recent_min_tokens"] = int(tail_min_tokens or 0)
        stats["tail_tokens"] = int(_tail_tokens)
    finally:
        if tok is not None:
            _ev.turn_end(session, tok)
    # JAG-461: a Stop pressed DURING the summarizer call must leave the transcript
    # intact — never apply a half-finished compaction. We own the turn here (tok),
    # so consume the Stop; a concurrent chat turn's flag (tok is None) is left alone.
    if _cancelled():
        if tok is not None:
            try:
                clear_abort(session)
            except Exception:  # noqa: BLE001
                pass
        return {"session": session, "aborted": True, "origin": origin or "manual",
                "compacted": 0, "messages_after": len(messages), "summary": None}
    # Round 165 (arXiv:2611.25673, CompAct-Bench): a compaction is judged by what
    # the continuation can still do. Keep the task statement, its hard constraints,
    # the last failure and the named paths; when a critical anchor is gone, append
    # a short carry-forward block to the summary the continuation reads. Retention,
    # not causal salience (arXiv:2611.25583), and never fatal to the compaction.
    try:
        from longrun.harness import compaction_brief
        from longrun.memory.stores import append_compaction_audit
        # a8b144099f66 (arXiv:2611.32194): the taint of the PRE-compaction context is a
        # security parameter — a summary must not launder it, or a standing
        # auto-approval wrongly re-fires. Carry it across the boundary.
        _tainted = bool(registry.context_has_untrusted(messages))
        _brief = compaction_brief.audit(messages, msgs,
                                        (sess or {}).get("tool_cards"),
                                        tainted=_tainted)
        if _brief.get("anchors"):
            append_compaction_audit(session, _brief)
            stats["compaction_brief"] = {
                "verdict": _brief["verdict"], "anchors": _brief["anchors"],
                "retained": _brief["retained"],
                "missing": len(_brief["missing"])}
            if _brief.get("missing_critical"):
                stats["carry_forward"] = compaction_brief.fit(msgs, _brief)
    except Exception:  # noqa: BLE001 — a brief must never block a compaction
        pass
    _attach_recovery_pointer(session, messages, msgs, stats)
    sess["messages"] = msgs
    # 2026-12-10 (operator: a compacted session kept showing its pre-compaction
    # saturation — 66% for a transcript compacted to ~2% — until clicked): the
    # turn-end `sess["ctx"]` snapshot describes the transcript that was just
    # folded away (JAG-104: the cached real prompt size belongs to the turn BEFORE
    # the compaction, so keeping it made the meter report the OLD number and the
    # button looked like a no-op). ONE owner for the meter half of a transcript
    # change (2027-01-01): the persisted snapshot, the rail backfill AND the
    # router's real-token register go together — hand-listing them per call site
    # is exactly how a stale numerator survives a transcript change.
    try:
        from longrun.memory import stores as _stores_ctx
        _stores_ctx.forget_meter_state(session, sess)
    except Exception:  # noqa: BLE001 — bookkeeping must never fail a compaction
        pass
    save_session(sess)
    stats.update({"session": session, "budget_tokens": budget,
                  "transcript_room": room,
                  "summarizer": meta.get("model"),
                  "summary_parts": meta.get("parts", 1),
                  "messages_after": len(msgs),
                  "tokens_after": sum(context_engine.count_tokens(m.get("content", ""))
                                      for m in msgs)})
    # 3af56ac272cf: the numbers the operator reads must be the ctx METER's basis.
    # `input_tokens`/`tokens_after` are the TRANSCRIPT alone; the meter (and the
    # rail, and the auto-compact trigger) counts the EFFECTIVE prompt: the system
    # prompt (tool registry + rules + task list, ~60k here) plus the transcript.
    # Reporting the transcript pair under the bar made one event show two numbers
    # (`ctx 66% / 173854` above `114029 → 8659`) that could not be reconciled.
    # The meter ALSO counts the per-turn injection the user message carries (the
    # persistent task list + the memory index, `user_turn_context`), so the
    # compaction must count it too or the two numbers drift by exactly that
    # block -- measured 1040 tokens apart in the contract that produced this fix.
    try:
        _turn_extra = user_turn_context(session_id=session, sess=sess,
                                        history=messages)
    except Exception:  # noqa: BLE001 -- a report must never fail a compaction
        _turn_extra = ""
    _extra_tokens = (context_engine.count_tokens(_turn_extra) if _turn_extra else 0)
    stats["turn_context_tokens"] = _extra_tokens
    stats["system_tokens"] = _sysp_tokens
    stats["prompt_tokens_before"] = (_sysp_tokens + _extra_tokens
                                     + int(stats.get("input_tokens") or 0))
    stats["prompt_tokens_after"] = (_sysp_tokens + _extra_tokens
                                    + int(stats.get("tokens_after") or 0))
    # A fold whose summary is LONGER than the turns it replaced (a tiny session,
    # an extractive merge of a few short turns) does not shrink anything: say so
    # instead of printing a reduction that never happened.
    _shrank = stats["prompt_tokens_after"] < stats["prompt_tokens_before"]
    stats["shrank"] = _shrank
    stats["tail_floor_expanded"] = _floor_expanded
    stats["tail_floor_tokens"] = int(tail_min_tokens or 0)
    origin = origin or ("manual" if not budget_tokens else "auto")
    stats["origin"] = origin
    # 2026-11-29 (operator: the "compacted history" card shall show the ENTITY of the
    # compaction, "10k → 2k tokens"): one durable record of the last compaction on the
    # session, so every surface (the WebUI header, a reader, Telegram) reads the SAME
    # before→after numbers instead of recomputing them. `input_tokens` is the pre-state.
    stats["tokens_before"] = int(stats["prompt_tokens_before"])
    if stats.get("compacted"):
        sess["compaction"] = {
            "origin": origin,
            "tokens_before": stats["tokens_before"],
            "tokens_after": int(stats["prompt_tokens_after"]),
            # 3af56ac272cf: whether this fold actually reduced the prompt. A
            # surface that ignores it would announce a shrink that never happened.
            "shrank": _shrank,
            "system_tokens": _sysp_tokens,
            "messages_before": len(messages),
            "messages_after": len(msgs),
            "ts": round(time.time(), 3),
        }
        save_session(sess)
    # JAG-431r/JAG-461: EVERY compaction leaves a visible mark. The head `system`
    # marker is for the LLM (it must precede the summary); the TAIL card is for the
    # operator, where the reader is looking. Before JAG-461 ONLY `origin == "auto"`
    # did this, so a MANUAL compaction silently folded the visible chat (Turn.*
    # groups included) into a hidden summary and the operator thought it was deleted.
    if msgs:
        from longrun.memory import stores as _stores
        from longrun.memory import threads as _th
        from longrun.plan import taskgraph as _tg
        before_n = len(messages)
        after_n = len(msgs)
        # JAG-431r: list the compacted-away turn groups and open todos so the
        # "long memory" stays visible in the chat after compaction. The ledger
        # and plan files still hold the full data; this marker is the user-facing
        # signpost that says "these groups still exist, use `chapters list` to
        # recall them". Without this the Turn.X labels vanished from the chat
        # view and the user thought compaction DELETED them.
        try:
            turn_groups = [g for g in (_th.outline(session) or []) if g.get("kind") == "turn"]
        except Exception:  # noqa: BLE001 — a marker must never break a compaction
            turn_groups = []
        try:
            plan = _tg.load(session) or {}
        except Exception:  # noqa: BLE001 — a marker must never break a compaction
            plan = {}
        # JAG-431r4: an OPEN task is one of the OPEN_STATUSES. The old `!= "done"`
        # test counted `cancelled`/`superseded` (both CLOSED) as still pending, so the
        # marker told the user/model that finished steps were still open.
        open_tasks = [n for n in plan.get("nodes", [])
                      if n.get("status") in _tg.OPEN_STATUSES]
        _verb = ("Auto-compacted the chat context: " if origin == "auto"
                 else "Compacted the chat context (manual): ")
        # 2026-12-13: BOTH paths now target `target_pct` of the prompt they fold
        # (see the budget/room block above), so both name it on the same basis.
        # The note reports the ACTUAL verbatim window kept — a marker that claims
        # "kept the newest 5 verbatim" while keeping 0 is a lie (measured on
        # `architect`, whose 12-message transcript collapsed to 1).
        _kept_n = int(stats.get("kept") or 0)
        _policy_note = ("target %d%% of the prompt before compaction, %d message(s) "
                        "kept verbatim"
                        % (int(round(rllm.AUTOCOMPACT_TARGET_PCT)), _kept_n))
        _cause = _fold_cause(_shrank, _floor_expanded, tail_min_tokens,
                             _kept_n, int(stats.get("compacted") or 0),
                             stats.get("summary"))
        lines = ["[harness] \U0001f5dc " + _verb
                 + "%s \u2192 %s tokens (%d \u2192 %d messages, %s). "
                 % (_short_tokens(stats.get("prompt_tokens_before")),
                    _short_tokens(stats.get("prompt_tokens_after")),
                    before_n, after_n, _policy_note)
                 + _cause]
        if turn_groups:
            titled = [(g.get("id"), g.get("title") or "(untitled)") for g in turn_groups]
            lines.append("Turns preserved in the ledger (%d): %s"
                         % (len(titled),
                            ", ".join("%s=%s" % (gid, (t or "")[:30]) for gid, t in titled[:12])
                            + (" …" if len(titled) > 12 else "")))
        if open_tasks:
            lines.append("Open tasks still pending (%d): %s"
                         % (len(open_tasks),
                            ", ".join(str(n.get("id")) for n in open_tasks[:12])
                            + (" …" if len(open_tasks) > 12 else "")))
        lines.append("Use the `chapters` tool to recall any compacted thread.")
        sys_marker = "\n".join(lines)
        # 2026-11-28 (operator: "anche in telegram messaggio compattazione deve
        # esserci … telegram e sessione devono essere sync"): expose the human text
        # ONCE. It rides the tail inject (WebUI) AND the `context.compact` event, so
        # the Telegram channel relays the SAME numbered line instead of re-formatting
        # it — one producer, no per-surface duplicate.
        stats["marker"] = sys_marker
        # JAG-431r4: for an AUTO compaction the marker goes at the very head of the
        # kept window (it must precede the summary for the LLM). A MANUAL compaction
        # keeps the transcript clean — the tail card below is the visible sign.
        if origin == "auto":
            msgs.insert(0, {"role": "system", "content": sys_marker})
            sess["messages"] = msgs
            _stores.save_session(sess)
        # JAG-485: rewriting `messages` is not enough — the WebUI transcript is the
        # merge of messages + tool_cards + injects, and the cards/injects of the
        # COMPACTED-AWAY turns survived the rewrite. `loadHistory` replayed them all,
        # so after a compaction the operator saw the whole pre-compaction chat again
        # (the "wall" above the summary) and every card carrying a todo `node`
        # re-opened that todo section — the same 4 todos painted four times. Drop the
        # artifacts anchored in the summarized region and re-anchor the survivors onto
        # their message in the NEW list (`_lead` = summary + optional auto marker).
        # A store compacted by an OLDER build can still carry anchors that point PAST
        # the current message list (after=31 with 3 messages); those can never be
        # placed again, so drop them too (never during an in-flight turn, whose cards
        # legitimately run ahead of the flushed transcript).
        if not already_active:
            _limit = len(messages)

            def _inside(_it):
                _a = _it.get("after")
                if _a is None:
                    return True
                try:
                    return int(_a) <= _limit
                except (TypeError, ValueError):
                    return False

            sess["tool_cards"] = [c for c in (sess.get("tool_cards") or []) if _inside(c)]
            sess["injects"] = [r for r in (sess.get("injects") or []) if _inside(r)]
        _kept = int(stats.get("kept") or 0)
        _cut = max(0, before_n - _kept)
        if _cut:
            _lead = len(msgs) - _kept

            def _reanchor(_it):
                _a = _it.get("after")
                if _a is None:
                    _it["after"] = len(msgs)
                    return True
                try:
                    _a = int(_a)
                except (TypeError, ValueError):
                    return False
                if _a <= _cut:          # sits inside the summarized region
                    return False
                _it["after"] = min(len(msgs), _a - _cut + _lead)
                return True

            sess["tool_cards"] = [c for c in (sess.get("tool_cards") or []) if _reanchor(c)]
            sess["injects"] = [r for r in (sess.get("injects") or []) if _reanchor(r)]
            _stores.save_session(sess)
        # JAG-451: a user-visible harness card at the TAIL (where the reader is
        # looking), appended directly (not via persist_inject) so it does not pollute
        # the thread ledger's digest with a harness line.
        try:
            sess.setdefault("injects", []).append(
                {"kind": "compact", "text": sys_marker, "node": None,
                 "after": len(msgs), "ts": round(time.time(), 3)})
            _stores.save_session(sess)
        except Exception:  # noqa: BLE001 — a UI marker must never break a compaction
            pass
    publish("context.compact", **stats)
    return stats


def _runs_status():
    """JAG-431r4: active/total run counts, snapshotted under RUNS_LOCK."""
    try:
        with api_v02.RUNS_LOCK:
            vals = list(api_v02.RUNS.values())
    except Exception:  # noqa: BLE001
        vals = []
    return {"active": len([r for r in vals
                           if r.status in ("running", "paused", "aborting")]),
            "total": len(vals)}


def _observability_status():
    """Aggregate latency + run quality for /api/status (gap audit 2026-12-21,
    row #9). Derived by the ledger owner (`model/runmetrics.observability`)
    from the run ledgers themselves — nothing stored here, and a failure to
    derive degrades to the empty aggregate, never a broken status."""
    try:
        from longrun.model import runmetrics
        return runmetrics.observability()
    except Exception:  # noqa: BLE001 — status must never break on a derive
        return {"runs": 0, "successes": 0, "success_rate": None,
                "duration_mean_s": None, "duration_median_s": None,
                "failure_causes": {}}


def status_payload():
    plan, tasks = load_plan(), load_tasks()
    probe = sandbox.probe()
    cat = registry.catalog()
    # 2026-12-06 (fresh-clone audit): `router`/`models` describe the llama.cpp
    # router, which is ONE provider — on a cloud-routed or fresh install the
    # router is absent and `models` read `[]` even though the user HAS configured
    # chat models in config/providers.yaml (+ the local overlay). Add the honest
    # router state and the USER's chat models, so `forge.py status` and the
    # console show what the config actually offers. Additive: existing keys and
    # shapes are unchanged.
    try:
        from longrun.model import providers as _prov
        chat_models = [{"ref": _prov.ref_of(p, m.get("id")),
                        "provider": p.get("id"),
                        "name": p.get("name") or p.get("id"),
                        "local": bool(p.get("local")),
                        "available": _prov.available(p)}
                       for p in _prov.providers()
                       for m in _prov.chat_models(p)]
    except Exception:  # noqa: BLE001 — status must never break on a config read
        chat_models = []
    try:
        router_in_use = bool(rllm.router_in_model_path())
        router_base = rllm.ROUTER_BASE
    except Exception:  # noqa: BLE001
        router_in_use, router_base = False, ROUTER_BASE
    return {
        "service": "longrun", "version": VERSION, "ts": round(time.time()),
        "router": router_base, "router_in_use": router_in_use,
        "models": router_models(), "chat_models": chat_models,
        "default_model": default_model(),
        "telemetry": telemetry_summary(),
        "plan": {"goal": plan.get("goal", ""), "steps": len(plan.get("steps", []))},
        "tasks": {"total": len(tasks.get("tasks", [])),
                  # JAG-431r4: .get() — a task without `status` used to raise KeyError.
                  "open": len([t for t in tasks.get("tasks", []) if t.get("status") != "done"])},
        "sandbox": {"backend": probe["backend"], "isolated": probe["isolated"],
                    "requested": probe["requested"]},
        "tools": {"registered": len(cat),
                  "enabled": len([t for t in cat if t["enabled"]])},
        "approvals": approvals.stats(),
        # JAG-431r4: snapshot RUNS under its lock (new_run mutates/pops it) so this
        # unguarded iteration cannot raise "dictionary changed size during iteration".
        "runs": _runs_status(),
        "observability": _observability_status(),
    }


#: How much of CHANGELOG.md the changelog button renders. Bounded on purpose:
#: the file is thousands of lines and the modal is a reader, not an archive.
_CHANGELOG_SECTIONS = 6
_CHANGELOG_ITEMS = 25
_CHANGELOG_ITEM_CHARS = 240
_CHANGELOG_COMMITS = 20


def _parse_changelog(text):
    """`CHANGELOG.md` → a list of `{title, date, items}` for the top sections.

    Keep-a-Changelog shape: `## [x.y] - date` headings, `- ` bullets (a wrapped
    line is a continuation of the bullet above). Pure text in, list out — the
    reader decides how it looks.
    """
    releases = []
    cur = None
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            title = line[3:].strip()
            m = re.search(r"(\d{4}-\d{2}-\d{2})", title)
            cur = {"title": title, "date": (m.group(1) if m else ""), "items": []}
            releases.append(cur)
            continue
        if cur is None:
            continue
        stripped = line.strip()
        if not stripped:
            continue
        if stripped[:2] in ("- ", "* "):
            if len(cur["items"]) >= _CHANGELOG_ITEMS:
                continue
            cur["items"].append({"text": stripped[2:].strip()[:_CHANGELOG_ITEM_CHARS]})
        elif cur["items"] and raw[:1] in (" ", "\t"):
            # a wrapped continuation of the bullet above
            last = cur["items"][-1]
            if len(last["text"]) < _CHANGELOG_ITEM_CHARS:
                joiner = "" if last["text"].endswith(("-", "(", "/", " ")) else " "
                last["text"] = (last["text"] + joiner + stripped)[:_CHANGELOG_ITEM_CHARS]
    return releases[:_CHANGELOG_SECTIONS]


def _git_log(repo):
    """The last commits as `{sha, subject, date}`, plus the HEAD one.

    One git reader in the codebase — `core/repogit.log` owns the subprocess (the
    Source Control panel's reader); this adapter keeps the changelog's own
    `{sha, date, subject}` contract: a SHORT sha and a `YYYY-MM-DD` date.
    Best-effort: a checkout without git, or a package install, simply has no
    history — the reader shows the changelog path and stops. Never raises.
    """
    from longrun.core import repogit
    try:
        rows = repogit.log(repo, limit=_CHANGELOG_COMMITS).get("commits") or []
    except Exception:  # noqa: BLE001 — no git / no repo is data, not a crash
        return []
    return [{"sha": row.get("short") or row.get("sha", "")[:7],
             "date": str(row.get("date") or "")[:10],
             "subject": row.get("subject") or ""} for row in rows]


def changelog_payload():
    """`GET /api/changelog` — the release notes AND the latest commit.

    The WebUI's changelog button (desktop and mobile) reads this. `releases`
    come from the repository's own `CHANGELOG.md`; `head`/`commits` are the git
    history when one exists. Nothing here writes.
    """
    path = os.path.join(REPO, "CHANGELOG.md")
    text = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        text = ""
    commits = _git_log(REPO)
    return {
        "ok": True,
        "version": VERSION,
        "path": path,
        "exists": os.path.isfile(path),
        "head": (commits[0] if commits else None),
        "commits": commits,
        "releases": _parse_changelog(text),
    }


def improvement_failures(limit=8):
    """The failure register the AGENT reads, on the operator's surface (round 42).

    Rounds 21–41 built the register (`self.failures`): the classes, the remedy,
    the check, the retry and recovery rates, the refusals, the WHO, the two
    corpora and the unresolved-first order. None of it was visible in Settings ▸
    Improvements, which listed drafts only. This returns the top `limit` issues —
    `skills_miner.failure_candidates`' own rows, never re-derived — with the store's
    session count so the reader knows what was scanned. Measured cost: 125 ms over
    138 session files (2026-11-18).
    """
    from longrun.util import skills_miner
    try:
        rep = skills_miner.failure_candidates(limit=limit, include_sessions=True)
    except Exception:  # noqa: BLE001 — an unreadable store is data, not a crash
        return {"issues": [], "sessions": 0, "runs": 0, "since": None,
                "checks": {}}
    keys = ("id", "tool", "family", "owner", "severity", "count", "unresolved",
            "sessions", "recovered", "recovery_rate", "refusal", "from_sessions",
            "from_runs", "agents", "action", "check")
    issues = [{k: i.get(k) for k in keys} for i in (rep.get("issues") or [])[:limit]]
    return {"issues": issues, "sessions": int(rep.get("sessions") or 0),
            "runs": int(rep.get("runs") or 0), "since": rep.get("since"),
            # Round 44: how much of the register is PROVABLE (a check exists).
            "checks": rep.get("checks") or {}}


def improvement_repairs():
    """The failure register's repair drafts, each with its measured outcome.

    Round 36: the register turns failures into `kind: "repair"` drafts and, since
    rounds 34–35, records the commit that answered one and counts its class in the
    sessions written after it. None of that reached the operator's surface — the
    Settings ▸ Improvements panel listed skill drafts only. One read, one shape:
    the rows are `skills_miner.repair_states`' own dicts, never re-derived here.
    """
    from longrun.util import skills_miner
    from longrun.util import improve as improve_mod
    out = os.path.join(str(improve_mod.PROPOSAL_DIR), "repairs")
    try:
        rep = skills_miner.repair_states(out)
    except Exception:  # noqa: BLE001 — an unreadable folder is data, not a crash
        return {"states": [], "total": 0, "open": 0, "sessions": 0, "runs": 0}
    states = [s for s in (rep.get("states") or []) if isinstance(s, dict)]
    # 2026-12-10: a POLICY family has no repair to close, so it is not open work.
    # The owner travels on every row (one mapping: skills_miner.failure_owner).
    for s in states:
        s["owner"] = skills_miner.failure_owner(s.get("family"))
    return {"states": states, "total": len(states),
            # `open` is a draft nobody has closed yet; a fix with no session after
            # it is `unobserved`, which is not open work — it is waiting for data.
            "open": sum(1 for s in states if s.get("status") == "proposed"
                        and s.get("owner") != "policy"),
            # A refusal is a policy answer, not a fault: counted apart so `open`
            # never asks a reader to repair a wall.
            "policy": sum(1 for s in states if s.get("status") == "proposed"
                          and s.get("owner") == "policy"),
            # Round 62: a draft whose class left the register is kept as a record
            # but is not work — counted apart so `open` never includes it.
            "stale": sum(1 for s in states if s.get("status") == "stale"),
            "sessions": int(rep.get("sessions") or 0),
            # Round 39: the second denominator — a class that lives in harness
            # run records is judged there too.
            "runs": int(rep.get("runs") or 0)}


class Handler(BaseHTTPRequestHandler):
    """HTTP surface of the harness.

    Chat session contract (v0.6.2, JAG-51) — `POST /api/chat` and
    `GET|POST /api/chat/stream`:

      `session` (optional, str): id of the transcript to talk to.
        * omitted/empty  -> a NEW session is created (`uuid4().hex[:12]`) and its
                            id is returned in the JSON body (`{"session": id}`)
                            or in the SSE payloads (`chat.user`/`chat.delta`/`done`);
        * unknown id     -> a new session is created with THAT exact id (an id
                            supplied by the client is never silently replaced);
        * existing id    -> the request is appended to that session's `messages`.

      Every request persists exactly two messages on that session: one `user`
      turn and one `assistant` turn — the reply, or an explicit error turn
      (`error:true` + `error_detail`) when the router call failed or returned
      nothing. After N requests the session holds exactly 2N messages and never
      ends on an orphan `user` turn. See `ensure_reply_persisted` and README
      § "session parameter contract".
    """

    server_version = "Longrun/" + VERSION
    # HTTP/1.1 enables connection keep-alive: the SPA fires ~30 requests at boot and ~30 on
    # a session switch, so reusing a handful of connections instead of opening a new TCP
    # connection per request is a large win for LAN / phone / Tailscale clients. Every
    # response is framed (`_send` sets Content-Length; SSE sends Connection: close; the CSV
    # export sets Content-Length), so keep-alive cannot desync.
    protocol_version = "HTTP/1.1"

    @staticmethod
    def _is_compressible(ctype):
        """Text-ish payloads worth gzipping (never images / already-compressed blobs)."""
        ct = (ctype or "").split(";")[0].strip().lower()
        if ct.startswith("text/"):
            return True
        return ct in (
            "application/json", "application/javascript", "application/x-javascript",
            "application/manifest+json", "application/xml", "image/svg+xml",
        )

    def _send(self, code, obj, ctype="application/json", cache_control="no-store",
              last_modified=None, no_body=False):
        if no_body:
            body = b""
        elif isinstance(obj, bytes):
            body = obj
        elif isinstance(obj, str):
            body = obj.encode("utf-8")
        else:
            # JAG-233: every JSON-serializable payload (dict / list / None / int /
            # bool / float) must serialize. `None` used to fall through to the old
            # `else` branch and call `None.encode()`, an unhandled AttributeError
            # that closed the socket with NO response (live repro:
            # GET /api/subagent?id=<unknown> when the store returns None).
            body = json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
        # Transparent gzip for text payloads when the client advertises it. The webui
        # ships ~3.6 MB of unminified HTML/CSS/JS; compression cuts that on the wire
        # for remote/LAN clients and every JSON poll. A client that does not send
        # `Accept-Encoding: gzip` still gets the exact identity bytes (parity).
        gz = False
        if (not no_body and len(body) >= 1024
                and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
                and self._is_compressible(ctype)):
            try:
                import gzip as _gzip
                packed = _gzip.compress(body, 6)
                if len(packed) < len(body):
                    body, gz = packed, True
            except Exception:
                gz = False
        # JAG-208 (v208): a client that disconnects mid-response must never raise
        # an unhandled BrokenPipeError/ConnectionResetError (it floods the log and
        # is indistinguishable from a real crash under abuse). Swallow it.
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            if last_modified:
                self.send_header("Last-Modified", last_modified)
            if gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            # JAG-232: never let a browser re-sniff a declared type into HTML/JS.
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_asset(self, rel, versioned=False):
        """Serve a read-only static asset under webui/assets (vendored editor
        libs, css, images). The path is resolved inside the assets root and the
        extension is whitelisted, so it can never escape the folder."""
        import posixpath
        rel = posixpath.normpath("/" + (rel or "")).lstrip("/")
        if not rel or rel.startswith(".."):
            return self._send(404, {"error": "not found"})
        root = os.path.normpath(os.path.join(WEBUI_DIR, "assets"))
        full = os.path.normpath(os.path.join(root, rel))
        if full != root and not full.startswith(root + os.sep):
            return self._send(404, {"error": "not found"})
        ext = os.path.splitext(full)[1].lower()
        if ext not in ASSET_EXTS:
            return self._send(404, {"error": "not found"})
        try:
            with open(full, "rb") as f:
                data = f.read()
            mtime = os.path.getmtime(full)
        except (FileNotFoundError, IsADirectoryError, PermissionError):
            return self._send(404, {"error": "not found"})
        # Conditional GET (2026-12-08): assets are immutable per build but the SPA is
        # re-loaded often; `no-store` forced a full re-download every time. `Last-Modified`
        # + a 304 lets an UNCHANGED asset cost ~0 bytes while a CHANGED one still returns
        # 200 — nothing is ever served stale (revalidate every time, `no-cache`).
        import email.utils as _eu
        ctype = ASSET_CTYPES.get(ext, "application/octet-stream")
        lm = _eu.formatdate(mtime, usegmt=True)
        ims = self.headers.get("If-Modified-Since")
        if ims:
            try:
                if int(mtime) <= int(_eu.parsedate_to_datetime(ims).timestamp()):
                    return self._send(304, b"", ctype=ctype, cache_control="no-cache",
                                      last_modified=lm, no_body=True)
            except Exception:  # noqa: BLE001 — a bad If-Modified-Since serves the full asset below, never a stale 304
                pass
        if versioned:
            # A `?v=<shell build>` URL is build-addressed: its bytes cannot change
            # under that URL (any shell change mints a new version), so the client
            # may keep it for a year without revalidating — no 304 round trip per
            # asset per load (2026-12-26: a reload over WAN revalidated EVERY asset,
            # dozens of round trips before first paint).
            return self._send(200, data, ctype=ctype,
                              cache_control="private, max-age=31536000, immutable",
                              last_modified=lm)
        return self._send(200, data, ctype=ctype, cache_control="no-cache", last_modified=lm)

    def _content_length(self):
        """Content-Length as int, 0 on a malformed/missing header (JAG-229)."""
        try:
            return int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return 0

    def _body(self):
        n = self._content_length()
        if not n:
            return {}
        # JAG-208 (v208): an unbounded Content-Length is a memory-DoS. Buffer at
        # most MAX_BODY_BYTES and DRAIN the rest in chunks (so the socket stays
        # framed) instead of allocating the whole payload.
        keep = min(n, MAX_BODY_BYTES)
        raw = self.rfile.read(keep)
        remaining = n - keep
        while remaining > 0:
            got = self.rfile.read(min(65536, remaining))
            if not got:
                break
            remaining -= len(got)
        if n > MAX_BODY_BYTES:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        # JAG-231: a JSON body is only useful as an OBJECT. A top-level array,
        # string, number, bool or null is valid JSON but not a dict, and every
        # caller does `body.get(...)` — that raised AttributeError, which dropped
        # the connection with no response (live repro: POST /api/chat "[1,2]").
        return parsed if isinstance(parsed, dict) else {}

    def _query(self):
        from urllib.parse import parse_qs, urlparse
        q = urlparse(self.path)
        return q.path, {k: v[0] for k, v in parse_qs(q.query).items()}

    # ---- GET ----
    def do_GET(self):
        path, qs = self._query()
        if path.startswith("/assets/"):
            return self._send_asset(path[len("/assets/"):], versioned=("v" in qs))
        if orbit_page(self, path):   # JAG-285: optional beta shell (public)
            return
        if path in ("/graph3d", "/graph3d.html"):
            # 2026-12-10: the 3D codebase map's own deck page — the SAME pattern as
            # /console and /orbit: a self-contained shell served at its own route so
            # the map can open in its OWN TAB without loading the whole SPA. The page
            # holds no secrets; the data it fetches underneath stays auth-gated.
            try:
                with open(os.path.join(WEBUI_DIR, "graph3d.html"), "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), ctype="text/html; charset=utf-8")
            except FileNotFoundError:
                return self._send(404, {"error": "graph3d deck missing"})
        if path in ("/console", "/console.html", "/deck"):
            # JAG-209: the Command Deck SHELL is public (it holds no secrets); the
            # data it fetches underneath stays auth-gated. This avoids putting the
            # token in the URL just to load the page.
            try:
                with open(os.path.join(WEBUI_DIR, "console.html"), "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), ctype="text/html; charset=utf-8")
            except FileNotFoundError:
                return self._send(404, {"error": "console missing"})
        # JAG-390: PWA plumbing. Both routes are PUBLIC (non-secret): the browser
        # fetches them during install WITHOUT the API token, and the SW must live
        # at the root so its scope covers the whole app. The manifest injects the
        # caller's token into `start_url` (when given) so an installed icon opens
        # with the browser credential already available.
        if path == "/manifest.webmanifest":
            import json as _json
            from urllib.parse import quote
            try:
                with open(os.path.join(WEBUI_DIR, "manifest.webmanifest"), "r", encoding="utf-8") as f:
                    man = _json.load(f)
            except (FileNotFoundError, ValueError):
                return self._send(404, {"error": "manifest missing"})
            tok = qs.get("token")
            if tok:
                man["start_url"] = "/?token=" + quote(tok)
            return self._send(200, _json.dumps(man), ctype="application/manifest+json")
        if path == "/sw.js":
            try:
                with open(os.path.join(WEBUI_DIR, "sw.js"), "r", encoding="utf-8") as f:
                    _sw_src = f.read()
            except FileNotFoundError:
                return self._send(404, {"error": "sw missing"})
            # The cache NAME is the SERVED build, not a literal to bump by hand.
            # `install` only re-runs when the worker BODY changes, so a constant name
            # is precisely what kept an installed phone PWA on the "/" copy it captured
            # at its own install (measured: a week, twice). The build hash changes with
            # the shell, which makes the browser install a new worker and the old
            # cache get deleted on activate — no human rule in the loop.
            try:
                from longrun.core import matrix as _mtx_sw
                _sw_idx = _mtx_sw.webui_index_path()
            except Exception:  # noqa: BLE001
                _sw_idx = os.path.join(WEBUI_DIR, "index.html")
            _sw_ver = shell_version(_sw_idx)
            return self._send(200, _sw_src.replace("__SHELL_VERSION__", _sw_ver),
                              ctype="text/javascript; charset=utf-8")
        if path == "/api/matrix/plugins.js":
            try:
                from longrun.core import matrix as _mtx_pjs
                return self._send(200, _mtx_pjs.webui_plugins_js(),
                                  ctype="text/javascript; charset=utf-8")
            except Exception:  # noqa: BLE001
                return self._send(200, "/* Matrix plugins unavailable */\n",
                                  ctype="text/javascript; charset=utf-8")
        # Keep the static shell public so a fresh browser can reach the token
        # setup panel. All API/data routes remain protected below.
        if path in ("/", "/index.html"):
            try:
                from longrun.core import matrix as _mtx_ui
                _ui_path = _mtx_ui.webui_index_path(
                    prefer_nucleous=(qs.get("webui") == "nucleous")
                )
            except Exception:  # noqa: BLE001
                _ui_path = os.path.join(WEBUI_DIR, "index.html")
            try:
                with open(_ui_path, "r", encoding="utf-8") as f:
                    _ui_html = f.read()
            except FileNotFoundError:
                return self._send(404, {"error": "webui missing"})
            # Cache-bust the stylesheets (2026-12-13): a `<link href="/assets/app.css">`
            # with NO version kept an open tab (and the PWA service worker) on the copy
            # cached under that URL, so a merged CSS fix never reached the page while the
            # server served the new sheet. Append the SAME build id `/sw.js` names its
            # cache with (`shell_version`, derived from `shell_build`) to every stylesheet
            # link — one value, so any shell change retires the cached CSS too.
            _ui_ver = shell_version(_ui_path)
            _ui_html = re.sub(r'(<link rel="stylesheet" href="(/assets/[^"?]+\.css))"',
                              lambda m: m.group(1) + "?v=" + _ui_ver + '"', _ui_html)
            # `<script type="module">` is DELIBERATELY skipped (2026-12-27). A versioned
            # module URL diverges from the SAME module imported by a sibling with a bare
            # relative specifier (`import … from "./09-sessions.js"`), so the browser
            # instantiated EVERY app module TWICE — once at `/assets/app/09-sessions.js?v=…`
            # (this rewrite) and once at `/assets/app/09-sessions.js` (the import). The
            # duplicate ran each module body twice on the shared registry `R`, and the
            # second `Object.defineProperty` threw `Cannot redefine property: _agents /
            # _showJobDetail / esc / _attr` on every load. Module freshness is covered by
            # the import graph (bare URLs, `no-cache` → 304) and `/sw.js` already precaches
            # them at the bare path, so dropping the query costs nothing and de-duplicates.
            _ui_html = re.sub(r'(<script(?![^>]*\btype="module")[^>]* src="(/assets/[^"?]+\.js))"',
                              lambda m: m.group(1) + "?v=" + _ui_ver + '"', _ui_html)
            return self._send(200, _ui_html, ctype="text/html; charset=utf-8")
        if path == "/api/setup/status":
            return self._send(200, {"ok": True, "first_run": first_run_setup_available()})
        # 2026-12-10 (operator: http.fetch 401 on /api/selfcheck): PUBLIC
        # diagnostic — the payload carries no secrets (version, model aliases,
        # router reachability, latencies, token_configured bool), so a tool
        # without the bearer can still prove the chat path is healthy.
        # Precedent: /api/setup/status above is public for the same reason.
        if path == "/api/selfcheck":
            llm = qs.get("llm", "1").lower() not in ("0", "false", "no")
            return self._send(200, selfcheck_payload(
                host=getattr(self.server, "host", "127.0.0.1"),
                port=getattr(self.server, "port", 8790), llm_probe=llm))
        if not check_auth(self.headers, qs):
            return self._send(401, {"error": "unauthorized"})
        from longrun.core import sidebar_order as _sidebar_order
        _order_response = _sidebar_order.handle("GET", path)
        if _order_response is not None:
            return self._send(*_order_response)
        from longrun.core import deck_views as _deck_views
        _views_response = _deck_views.handle("GET", path)
        if _views_response is not None:
            return self._send(*_views_response)
        if api_v02.handle(self, "GET", path, qs, None):
            return
        if orbit_handle(self, "GET", path, qs, None):   # JAG-285: optional beta API
            return
        try:
            from longrun.core import matrix as _mtx_get
            if _mtx_get.handle_ext_http(self, "GET", path, qs=qs, body=None):
                return
        except Exception:  # noqa: BLE001
            pass

        if path == "/api/build":
            # JAG-362: a cheap fingerprint of the served UIs so a long-lived tab
            # can notice that the app was updated and reload itself — the reason
            # a freshly-fixed UI could keep looking stale in an open tab. It MUST
            # cover EVERY self-contained shell: index.html (main SPA) AND the
            # Control deck's orbit.html. Fingerprinting only index.html left an
            # open tab blind to an orbit.html change (e.g. a new resize bar), so
            # the Control iframe stayed stale until a manual reload.
            # Same value `/sw.js` uses as its cache NAME — see `shell_build`.
            try:
                from longrun.core import matrix as _mtx_b
                _active_idx = _mtx_b.webui_index_path()
            except Exception:  # noqa: BLE001
                _active_idx = os.path.join(WEBUI_DIR, "index.html")
            # 2026-11-25: this is also the ONE cheap identity of the answering PROCESS
            # (`pid` + `started_at`, the same epoch `/api/health` counts `uptime_secs`
            # from). The composer's `/restart` needs it: a ~3 s downtime (0.6 s exit +
            # RestartSec) is invisible to a polled timer, so the page could not tell a
            # finished restart from one that never happened ("restart accepted" followed
            # by "it is still the OLD process" while systemd had already started the new
            # unit). A changed `started_at` IS the restart, and no timer can miss it.
            try:
                from longrun.core import health as _hl_b
                _started = round(float(_hl_b.BOARD.started), 3)
            except Exception:  # noqa: BLE001
                _started = None
            return self._send(200, {"build": shell_build(_active_idx),
                                    "pid": os.getpid(), "started_at": _started})
        if path == "/api/changelog":
            # 2026-11-21: the changelog button's ONE read — release notes from the
            # repo's CHANGELOG.md plus the recent git commits. Read-only.
            return self._send(200, changelog_payload())
        if path == "/api/matrix":
            from longrun.core import matrix as _mtx_api
            return self._send(200, _mtx_api.status())
        if path == "/api/self":
            return self._send(200, self_knowledge())
        if path == "/api/health":
            # 2026-11-06: ONE health report — live components, host, model path and
            # the settings checks. `?probe=0` skips the network probes (cheap read).
            from longrun.core import health as _health
            _probe = qs.get("probe", "1").lower() not in ("0", "false", "no")
            _llm = qs.get("llm", "1").lower() not in ("0", "false", "no")
            return self._send(200, _health.collect(
                probe=_probe, host=getattr(self.server, "host", "127.0.0.1"),
                port=getattr(self.server, "port", 8790), session=qs.get("session"),
                model=qs.get("model"), llm_probe=_llm))
        if path == "/api/context":
            # JAG-258: measure against the SAME model the turn uses (explicit >
            # session model > default), never the arbitrarily-loaded router model.
            _sid = qs.get("session")
            if _bad_session_id(_sid):
                return self._send(400, {"error": "bad session id"})
            _mdl = resolve_ctx_model(load_session(_sid) if _sid else None,
                                     qs.get("model"))
            return self._send(200, context_status(_sid, _mdl))
        if path == "/api/context/items":
            # JAG-267: Context-panel breakdown for ONE session (never mixes sessions).
            if _bad_session_id(qs.get("session")):
                return self._send(400, {"error": "bad session id"})
            return self._send(200, context_items(qs.get("session")))
        if path == "/api/context/editor":
            # 2026-12-12: the client editor's live view for a session — the slot the
            # next turn reads (agent/editorctx.py). Read-only here.
            if _bad_session_id(qs.get("session")):
                return self._send(400, {"error": "bad session id"})
            from longrun.agent import editorctx as _ed
            return self._send(200, _ed.describe(qs.get("session")))
        if path == "/api/compaction/policy":
            # JAG-487: the live policy + where it is written (WebUI Context panel).
            return self._send(200, compaction_policy())
        if path == "/api/status":
            return self._send(200, status_payload())
        if path == "/api/models" or path == "/api/providers":
            return self._send(200, providers_catalog())
        if path == "/api/keys":
            return self._send(200, keys_status())
        if path == "/api/telegram/status":
            # 2026-11-28: the channel's live state (Settings ▸ Channels, diagnostics,
            # CLI `forge.py telegram status`). Never raises.
            from longrun.core import telegram as _tg
            return self._send(200, _tg.status())
        # 2026-12-10: /api/selfcheck moved PUBLIC before the auth gate — see note there.
        if path == "/api/feed":
            since = _int_arg(qs, "since", 0)
            # keep-alive is a /api/feed-only privilege (v0.6.1, JAG-48)
            gen = feed_gen_v2(since) if qs.get("protocol") == "2" else feed_gen(since)
            return sse_response(self, gen, keepalive=True)
        if path == "/api/feed/replay":
            from longrun.core import events as event_log
            try:
                after = int(qs.get("after") or 0)
                limit = int(qs.get("limit") or 200)
                until = int(qs["until"]) if qs.get("until") else max(after, feed_seq())
            except (TypeError, ValueError):
                return self._send(400, {"error": "invalid replay cursor or limit"})
            if after < 0 or until < after or not 1 <= limit <= 500:
                return self._send(400, {"error": "invalid replay cursor or limit"})
            floor, page = event_log.replay_page(after, limit + 1, until)
            has_more = len(page) > limit
            page = page[:limit]
            return self._send(200, {"events": page, "until": until,
                                    "next": page[-1]["id"] if page else after,
                                    "has_more": has_more,
                                    "gap": after < floor})
        if path == "/api/plan":
            # JAG-129B/F3: read alias of the persistent task list, with
            # a backward-compatible shape {nodes,counts,goal,steps} (legacy consumers).
            sid = qs.get("session") or ""
            g = taskgraph.load(sid) if sid else None
            pub = taskgraph.public(g) or {"nodes": [], "counts": {}}
            pub["goal"] = (g or {}).get("goal") or ""
            # JAG-431r4: use CLOSED_STATUSES (done/cancelled/superseded) — a node
            # closed as `superseded` was reported as done=false (an open step).
            pub["steps"] = [{"id": n.get("id"), "title": n.get("label"),
                             "done": n.get("status") in taskgraph.CLOSED_STATUSES}
                            for n in (g or {}).get("nodes", [])]
            return self._send(200, pub)
        if path == "/api/tasks":
            tasks = load_tasks()
            # JAG-431r4: the FILTER tolerated a missing `status` (.get) but the body
            # then indexed t["status"]/t["title"] — a stored task without those keys
            # raised KeyError and dropped the connection with no reply.
            remaining = ["%s: %s" % (t.get("status", "?"), t.get("title", ""))
                         for t in tasks.get("tasks", []) if t.get("status") != "done"]
            return self._send(200, {**tasks, "remaining": remaining})
        if path == "/api/improve":
            # JAG-128B: list of self-improvement proposals for the WebUI card.
            from longrun.util import improve as improve_mod
            return self._send(200, {"proposals": improve_mod.list_proposals()})
        if path == "/api/improvement":
            # JAG-448/450: aggregated self-improvement view for the WebUI. Shows
            # what the loop ACTUALLY changed — proposals (with the diff approving
            # would append), the auto-written memory records (which lessons, in
            # which file), and a changelog filtered to MEANINGFUL events — plus
            # the methodology config so the operator can see HOW it works.
            from longrun.util import improve as improve_mod
            from longrun.util import paths as _paths
            raw = improve_mod.list_proposals()
            # Collapse DUPLICATE proposals; a still-pending duplicate wins over an
            # older decided copy (see improve.dedupe_proposals).
            dedup = improve_mod.dedupe_proposals(raw)
            for p in dedup:
                if p.get("status") == "pending":
                    p["preview"] = improve_mod.diff_preview(p)
            mem, records, auto_kinds = {}, [], []
            try:
                from longrun.memory import memory as memory_mod
                auto_kinds = sorted(getattr(memory_mod, "AUTO_KINDS", []) or [])
                mem = memory_mod.provenance()
            except Exception:  # noqa: BLE001 — the panel must still load
                pass
            # d76702ab754e: WHICH memory records count as improvement artifacts is ONE policy
            # (`improve.memory_artifacts`, shared with the LLM backlog review); the
            # panel only renames `text` to `content` for its own view. It used to
            # copy the same three rules, so the review could audit a backlog the
            # panel did not show.
            for _r in improve_mod.memory_artifacts(120):
                records.append({"mid": _r["mid"], "ts": _r["ts"], "kind": _r["kind"],
                                "origin": _r["origin"], "session": _r["session"],
                                "content": _r["text"], "path": _r["path"]})
            # The ledger is flooded by "turn ... wrote=[]" no-op rows; the panel
            # shows only entries that CHANGED something (or a decision).
            all_ledger = improve_mod.ledger_tail(500)
            meaningful = [e for e in all_ledger
                          if (e.get("kind") != "turn") or (e.get("wrote") or [])]
            # 11470fa4b9b7: ONE object, ONE form. Ledger rows written before the DATA HOME
            # move store absolute paths, so the same file reached the WebUI as
            # `/home/<u>/.longrun/data/x` AND `data/x` and the panel listed it twice.
            # The API now emits data-home-relative paths only; the WebUI resolves
            # them against `root` when it opens the editor.
            _home_root = str(_paths.HOME_DIR).rstrip("/")
            for _e in meaningful:
                for _w in (_e.get("wrote") or []):
                    if not isinstance(_w, dict):
                        continue
                    _p = str(_w.get("path") or "")
                    if _home_root and _p.startswith(_home_root + "/"):
                        _w["path"] = _p[len(_home_root) + 1:]
            try:
                from longrun.core import matrix as _mtx_imp
                _mtx_info = _mtx_imp.status()
            except Exception:  # noqa: BLE001
                _mtx_info = {}
            # Self-evolve produces DRAFTS (mined tool sequences) that are neither a
            # proposal nor an installed skill: without this they were invisible.
            try:
                _drafts = improve_mod.list_drafts()
            except Exception:  # noqa: BLE001 — an unreadable folder is data
                _drafts = {"drafts": [], "total": 0, "unreadable": 0}
            # EV-20: a forged tool that was never used after it landed is work the
            # harness paid for and did not earn — the panel must show that, not
            # only the tools that are live (arXiv 2610.34938).
            try:
                _forged = improve_mod.list_forged()
            except Exception:  # noqa: BLE001
                _forged = {"tools": [], "count": 0, "unused": 0}
            return self._send(200, {
                "proposals": dedup,
                "proposals_total": len(raw),
                "ledger": meaningful[:120],
                "ledger_total": len(meaningful),
                # Round 14: whether the changelog above can be BELIEVED. The panel
                # used to show a record whose file was rewritable in place and whose
                # rows carried no link; this field is the chain's own verdict, so the
                # surface and the store cannot disagree silently.
                "ledger_integrity": improve_mod.verify_ledger(),
                "records": records,
                "drafts": _drafts.get("drafts") or [],
                "drafts_total": int(_drafts.get("total") or 0),
                "drafts_unreadable": int(_drafts.get("unreadable") or 0),
                # Round 36: the register's repair drafts and their outcome
                # (`resolved` / `fixed-open` / `unobserved`), so the panel can say
                # what an applied fix did instead of only listing material.
                "repairs": improvement_repairs(),
                # Round 42: the register ITSELF — what the agent reads as
                # `self.failures`, on the operator's surface.
                "failures": improvement_failures(),
                "forged": _forged.get("tools") or [],
                "forged_total": int(_forged.get("count") or 0),
                "forged_unused": int(_forged.get("unused") or 0),
                "memory": mem,
                "matrix": _mtx_info,
                "origins": list(improve_mod.ORIGINS),
                # JAG-491: the last LLM backlog audit (None until the first run).
                "review": improve_mod.latest_review(),
                # JAG-534: the improvement files live under the DATA HOME now (not
                # the checkout), so the absolute base the panel resolves them
                # against is the home itself.
                "root": _paths.HOME_DIR,
                "files": [
                    {"path": "data/improvement/ledger.jsonl", "kind": "audit ledger"},
                    {"path": "data/improvement/ledger.head.json", "kind": "ledger chain anchor"},
                    {"path": "data/memory/agent_notes.md", "kind": "distilled lessons"},
                    {"path": "data/memory/user_memories.md", "kind": "user memory"},
                    {"path": "data/proposals", "kind": "rule/skill proposals"},
                ],
                "config": {
                    "importance_threshold": improve_mod.IMPORTANCE_THRESHOLD,
                    "ledger_max": improve_mod.LEDGER_MAX,
                    # 2026-12-10: mining stops above the cap (the panel says so).
                    "draft_cap": improve_mod.DRAFT_CAP,
                    "auto_kinds": auto_kinds,
                    "origins": list(improve_mod.ORIGINS),
                },
            })
        if path == "/api/sessions":
            # 2026-12-26 (scale mandate): this route used to run the FULL
            # resident ensure (identity migration + registry reads + a
            # possible 3 MB transcript load) on EVERY poll. Boot already
            # ensures every resident (`ensure_resident_sessions`); the route
            # now pays that cost only when the architect row is actually
            # missing from the list it just built.
            _rows = list_sessions()
            if not any(r.get("id") == "architect" for r in _rows):
                try:
                    from longrun.agent import architect as _lra
                    _lra.ensure_system_session()
                    _rows = list_sessions()
                except Exception:  # noqa: BLE001
                    pass
            _rows = annotate_naming(_rows)
            _page = _sessions_page(_rows, qs)
            if _page is not None:
                return self._send(200, _page)
            return self._send(200, {"sessions": _rows})
        if path == "/api/sessions/new":
            # JAG-127: an explicitly requested folder must be honored — never silently
            # fall back to the default (that made a Z:/wrong path look like the
            # session was created in a folder the user never picked).
            # JAG-429: if the named folder does not exist yet, CREATE it (mkdir -p)
            # instead of refusing — naming it clearly expresses the intent to use it.
            ws = qs.get("workspace")
            if ws:
                from longrun.memory import rules as _rm
                real = _rm.check_dir(ws) or _rm.ensure_dir(ws)
                if not real:
                    return self._send(400, {"error": "cannot create folder: %s" % ws})
                ws = real
            sess = get_or_create_session(None, qs.get("title"), ws)
            publish("session.created", session=sess["id"], title=sess["title"])
            return self._send(200, sess)
        if path == "/api/history":
            sid = qs.get("session")
            sess = load_session(sid) if sid else None
            if not sess:
                return self._send(404, {"error": "session not found"})
            ensure_agent(sess)   # EV-30: a stored session always has its A<n>
            # round 10: `?card=<handle>` dereferences ONE tool card by the handle
            # the compacted manifest prints (#id, or t<ms> for a legacy card).
            if qs.get("card"):
                card = card_by_handle(sess, qs.get("card"))
                if card is None:
                    return self._send(404, {"error": "no card with that handle"})
                return self._send(200, {"session": sid, "card": card})
            # 2026-12-28 (operator: chat window): `?limit=N` returns a tail window
            # of the renderable transcript; the default (no/invalid limit) returns
            # the session untouched, so the CLI and Orbit are unaffected.
            limit = _int_arg(qs, "limit", 0)
            if limit > 0:
                return self._send(200, _history_window(sess, limit))
            # 2027-01-01: a session with a display cutoff must render through the SAME
            # window, or a caller that omits `limit` would show the hidden thread again.
            try:
                _has_cut = int(sess.get("ui_from") or 0) > 0
            except (TypeError, ValueError):
                _has_cut = False
            if _has_cut:
                return self._send(200, _history_window(sess, 0))
            return self._send(200, sess)
        if path == "/api/events":
            # JAG-262: filtered event-log history for post-mortem. Answers "what
            # happened to session X" (or a kind / time window) after the fact.
            return self._send(200, {"events": query_events(
                session=qs.get("session"), kind=qs.get("kind"),
                since=qs.get("since"), until=qs.get("until"),
                limit=_int_arg(qs, "limit", 200))})
        if path.startswith("/api/events/") and path.endswith("/lineage"):
            # HD-4: typed provenance — the chain of events THIS one derives from
            # (each event names its parent with `caused_by`). "Which evidence
            # supported this step", not only "what happened". Read-only, point lookups.
            eid = path[len("/api/events/"):-len("/lineage")].strip("/")
            if not eid or not eid.isdigit():
                return self._send(400, {"error": "a positive event id is required"})
            out = lineage(eid, depth=_int_arg(qs, "depth", 8))
            return self._send(404 if out.get("truncated_by") == "no-event" else 200, out)
        if path == "/api/threads":
            # JAG-431j: THIS session's chat GROUPS in order (task + turn) with the
            # turn groups' agent-assigned titles + a content digest — the read view of
            # the durable thread ledger (written before compaction can rewrite the
            # transcript). Backfills once for a session that predates the ledger.
            sid = qs.get("session")
            if not sid:
                return self._send(400, {"error": "session required"})
            if _bad_session_id(sid):
                return self._send(400, {"error": "bad session id"})
            from longrun.memory import threads as threads_mod
            return self._send(200, {"session": sid, "groups": threads_mod.outline(sid)})
        # JAG-426-fix: there is intentionally NO GET /api/checkpoints HERE — the
        # v0.3 route in api_v02.handle (dispatched earlier at the top of do_GET)
        # owns it and now returns the session's turn anchors under `marks`.
        if path == "/api/chat/live":
            # JAG-181: which sessions currently have a chat turn running (for the
            # WebUI to re-attach after a refresh / session switch).
            # f961feac94bf: `turns` carries the feed id the turn STARTED at, so a client
            # can replay exactly that turn from the shared feed instead of opening
            # a private `/api/chat/attach` socket. `active` keeps its old shape.
            # 2026-12-26: `started_ts` (the turn's ORIGINAL origin) lets a client that
            # re-attaches MID-turn paint the continuous elapsed time, not from 0.
            snap = events.active_snapshot()
            turns = {sid: {"ev0": info.get("ev0"), "turn_id": info.get("turn_id"),
                           "started_ts": info.get("started_ts")}
                     for sid, info in snap.items()}
            # W2: the typed inbox depth per RUNNING session — a running turn with a
            # backlog reads differently from a busy-but-current one, and a steer a
            # client just sent must be visible as queued work, not only as a claim.
            # Bounded to the active set (a handful), so the poll stays cheap.
            inbox = {}
            try:
                from longrun.util import session_inbox as _sib
                for _sid in snap:
                    _d = _sib.depth(_sid)
                    if _d.get("pending") or _d.get("applied"):
                        inbox[_sid] = _d
            except Exception:  # noqa: BLE001 — liveness must never fail on the extra field
                inbox = {}
            # 2026-12-19: `awaiting` — sessions parked on a `human.ask`, derived
            # from the same summary rows /api/sessions serves. A parked session
            # has NO active turn, so without this map it was indistinguishable
            # from a switched-off one (live 2026-12-19: a session waited on an
            # operator grant nobody could see). Liveness must never fail on
            # the extra field, hence the guard.
            awaiting = {}
            try:
                for _row in list_sessions():
                    _ad = _row.get("awaiting_decision")
                    if _ad and _row.get("id") not in snap:
                        awaiting[_row["id"]] = _ad
            except Exception:  # noqa: BLE001
                awaiting = {}
            return self._send(200, {"active": list(snap.keys()),
                                    "turns": turns,
                                    "inbox": inbox,
                                    "awaiting": awaiting})
        if path == "/api/chat/attach":
            # JAG-181: resume following a still-running turn for `session`.
            sid = qs.get("session")
            if not sid:
                return self._send(400, {"error": "session required"})
            since = _int_arg(qs, "since", 0)
            return sse_response(self, chat_attach_gen(sid, since))
        if path == "/api/chat/stream":
            # SSE chat. Session contract: see the Handler docstring (JAG-51).
            sid = qs.get("session")
            message = qs.get("message", "")
            if not message:
                return self._send(400, {"error": "message required"})
            sess = _open_session(sid)          # JAG-455: a deleted id is refused
            if sess is None:
                return self._send(404, {"error": "session was deleted"})
            # JAG-201: prepare + append the user turn INSIDE the worker's turn lock
            # (chat_stream_gen), not here — two concurrent turns must not overwrite.
            _goal_requested = qs.get("mode") == "goal"
            _goal_mode = _goal_mode_of(sess, _goal_requested)
            _goal_ok, _goal_payload = _goal_begin(sess, _goal_mode, message,
                                                  requested=_goal_requested)
            if not _goal_ok:
                return self._send(409, _goal_payload)
            if _draining():
                return self._send(503, {"error": "service is restarting - turn not "
                                               "started, nothing was entered"})
            return sse_response(self, chat_stream_gen(
                sess, message, qs.get("model"), None, autonomous=_goal_requested,
                goal_mode=_goal_mode,
                goal_started=(time.time() if _goal_mode else None),
                max_steps=qs.get("max_steps"), headless=bool(qs.get("headless")),
                # the operator's own browser door: it DECLARES him, so the chat
                # door's fail-closed default never has to guess.
                sender=OPERATOR_SRC))   # JAG-526
        # JAG-431r4: the old GET /api/agent/run block was DEAD — api_v02.handle()
        # (dispatched at the top of do_GET) already owns this path and drives the v2
        # loop (agent_stream_gen_v2). The unreachable copy called the OLD agent_run
        # loop, so any edit here silently diverged from the live behaviour.
        if path.startswith("/api/runs/"):
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[3] == "trace":
                t = get_run_trace(parts[2])
                return self._send(200, t) if t else self._send(404, {"error": "run not found"})
            if len(parts) == 4 and parts[3] == "metrics":
                # 8ac70acea94c: the design-layer operational metrics, DERIVED from the
                # session record + the per-run ledger (`harness/run_metrics.py`).
                # Read-only; nothing stored, so no second truth.
                from longrun.harness import run_metrics
                m = run_metrics.for_id(parts[2])
                return self._send(200, m) if m else self._send(404, {"error": "run not found"})
            if len(parts) == 4 and parts[3] == "graph":
                # v0.6: the run's task graph (linked to run_id + session_id).
                # JAG-189: a run with no graph YET is not an error — return an
                # empty graph (200) so the UI poll stops logging spurious 404s.
                g = taskgraph.load(parts[2])
                return self._send(200, taskgraph.public(g) or {
                    "run_id": parts[2], "session_id": None, "nodes": [],
                    "counts": {}, "status": "empty", "node_count": 0})
            return self._send(404, {"error": "not found"})
        if path == "/api/runs":
            return self._send(200, {"runs": runs_summary(_int_arg(qs, "limit", 50))})
        if path.startswith("/api/sessions/") and path.endswith("/graph"):
            # JAG-91: the chat graph is keyed by SESSION id (one task = one
            # session), so the WebUI plan panel reads the session graph directly
            # instead of the orphaned global plan.json.
            sess_id = path[len("/api/sessions/"):-len("/graph")].strip("/")
            if _bad_session_id(sess_id):
                return self._send(400, {"error": "bad session id"})
            g = taskgraph.load(sess_id)
            # JAG-189: no graph yet (fresh session, or a deleted one) is not an
            # error — return an empty graph (200) so the UI poll doesn't log 404s.
            return self._send(200, taskgraph.public(g) or {
                "session_id": sess_id, "run_id": sess_id, "nodes": [],
                "counts": {}, "status": "empty", "node_count": 0})
        if path.startswith("/api/sessions/") and path.endswith("/sj"):
            # JAG-533/SJ: the SESSION-scoped job graph (the dependency-ordered
            # subagents of this chat). Read-only introspection for the model and
            # the WebUI; the ledger dies with the session.
            sid = path[len("/api/sessions/"):-len("/sj")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            # 2026-11-20: an unknown/deleted sid must not answer with an empty
            # ledger (200 "ok") — that made a deleted session look alive and
            # gave the panel a phantom SJ section.
            if not load_session(sid):
                return self._send(404, {"error": "session not found"})
            from longrun.agent import session_jobs as _sj
            return self._send(200, _sj.describe(sid, (qs or {}).get("job")))
        if path.startswith("/api/sessions/") and path.endswith("/stopping"):
            # Round 109 (arXiv:2611.22901): did the patch already pass, and what
            # did the work after that pass buy? Read-only over the stored cards.
            sid = path[len("/api/sessions/"):-len("/stopping")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            sess = load_session(sid)
            if not sess:
                return self._send(404, {"error": "session not found"})
            from longrun.plan import stopping as _stopping
            return self._send(200, _stopping.analyze(sess.get("tool_cards") or []))
        if path == "/api/skills/maintenance":
            # Round 109 (arXiv:2611.22525): which skills still name tools/paths the
            # harness has. Read-only; `repair` is a CLI action on an explicit map.
            from longrun.harness import skills_maintenance as _skills_maintenance
            import longrun.tools.registry as _reg
            return self._send(200, _skills_maintenance.maintain(
                os.path.join(_reg.REPO, "skills"), repo=_reg.REPO))
        if path == "/api/metrics":
            # Key-success-metrics rollup (2026-12-31): the agentic-AI map's metrics
            # quadrant — task success rate, cost & latency per task, human escalation
            # rate, tool-call accuracy — rolled up from the stores already on disk.
            # Read-only and additive; `?days=` sets the window. The rollup itself is
            # pure (`harness/metrics_rollup.py`); the store anchors come from the
            # ONE resolver (`core/forge.py` `metrics_sources`), so the CLI verb and
            # this endpoint can never drift onto two different sets of stores.
            from longrun.harness import metrics_rollup as _metrics
            from longrun.core import forge as _forge
            # `days` is a BOUNDED knob: 1..90. A negative/zero value is refused
            # (a 400), a too-large one is clamped — never a whole-store scan
            # (evolve.review 2026-12-31).
            raw_days = qs.get("days", "") if isinstance(qs, dict) else ""
            if raw_days not in ("", None):
                try:
                    days = _metrics.clamp_days(raw_days)
                except ValueError as exc:
                    return self._send(400, {"error": str(exc)})
            else:
                days = 0
            if not days:
                try:
                    from longrun.tools import registry as _reg_metrics
                    days = _metrics.window_days(
                        (_reg_metrics.section_config("runtime", {}) or {})
                        .get("metrics_window_days"))
                except Exception:  # noqa: BLE001 — a config read must never break the read
                    days = _metrics.DEFAULT_WINDOW_DAYS
            return self._send(200, _metrics.rollup(days=days, **_forge.metrics_sources()))
        if path.startswith("/api/sessions/") and path.endswith("/reuse"):
            # Round 110 (arXiv:2611.09254): repeated deterministic tool reads in
            # the stored cards — what safe reuse would have saved, and which keys
            # produced different outputs (unsafe, never reused). Read-only.
            sid = path[len("/api/sessions/"):-len("/reuse")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            sess = load_session(sid)
            if not sess:
                return self._send(404, {"error": "session not found"})
            from longrun.harness import reuse as _reuse
            allow = [t.strip() for t in (qs.get("allow") or "").split(",") if t.strip()] or None
            return self._send(200, _reuse.audit(sess.get("tool_cards") or [], allow=allow,
                                               version=qs.get("version") or ""))
        if path == "/api/residency":
            # Round 110 (arXiv:2611.13412): the park/admit band over the sessions
            # that exist right now. `capacity` (the cache pool, tokens) is
            # required; the caller's pool size is not something we can invent.
            cap = _int_arg(qs, "capacity", 0)
            if cap <= 0:
                return self._send(400, {"error": "capacity (tokens) required"})
            # NOTE: `list_sessions` is imported at module scope. A local import
            # here bound the name for the WHOLE `do_GET` frame and made every
            # `/api/sessions` request raise UnboundLocalError ("Failed to fetch").
            from longrun.util import residency as _residency
            rows = [{"id": r.get("id"), "ctx_tokens": r.get("ctx_tokens") or 0,
                     "admitted": bool(r.get("running"))}
                    for r in list_sessions()]
            return self._send(200, _residency.plan(rows, cap, current=qs.get("current")))
        if path.startswith("/api/sessions/") and path.endswith("/transport"):
            # Round 108 (arXiv:2611.18471): what compaction kept of the evidence a
            # verifier would cite, and the provenance block that restores it.
            sid = path[len("/api/sessions/"):-len("/transport")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            sess = load_session(sid)
            if not sess:
                return self._send(404, {"error": "session not found"})
            from longrun.harness import verification_transport as _verification_transport
            return self._send(200, _verification_transport.audit_messages(
                sess.get("messages") or [], _int_arg(qs, "budget", 4000)))
        if path.startswith("/api/sessions/") and path.endswith("/backtrace"):
            # Round 107 (arXiv:2611.19448): from the failing card to the earlier
            # action that explains it. Read-only over the stored tool cards.
            sid = path[len("/api/sessions/"):-len("/backtrace")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            sess = load_session(sid)
            if not sess:
                return self._send(404, {"error": "session not found"})
            from longrun.harness import backtrace as _backtrace
            # `explain` indexes the dict cards, so the anchor must be a position
            # in that same filtered list. Comparing `is` to the object the
            # resolver returns left `anchor = None` for a valid handle whenever
            # the resolver handed back anything but the stored object.
            cards = [c for c in (sess.get("tool_cards") or []) if isinstance(c, dict)]
            handle = qs.get("card")
            if handle:
                anchor = card_index_by_handle(sess, handle)
                if anchor is None:
                    return self._send(404, {"error": "no card with that handle"})
            else:
                # No handle: the LAST failing card is the anchor, which is what
                # "why did this turn break" means after the fact.
                anchor = None
                for i in range(len(cards) - 1, -1, -1):
                    c = cards[i] or {}
                    if c.get("ok") is False or (isinstance(c.get("exit_code"), int)
                                                and c.get("exit_code") != 0):
                        anchor = i
                        break
                if anchor is None:
                    return self._send(200, {"format": _backtrace.FORMAT,
                                            "anchor": None, "causes": [],
                                            "verdict": "no-failed-call"})
            return self._send(200, _backtrace.explain(cards, anchor))
        if path == "/api/invariants":
            # Round 107 (arXiv:2611.19960): the corner cases written down as
            # checks over the config and the catalog. Read-only.
            from longrun.harness import invariants as _invariants
            return self._send(200, _invariants.check())
        if path == "/api/harness/manifest":
            # Round 107 (arXiv:2611.22299): what this harness currently decides,
            # for self-inspection before a self-evolution delta. Read-only.
            from longrun.harness import manifest as _manifest
            return self._send(200, _manifest.build())
        if path == "/api/harness/coverage":
            # Round 171 (the survey *Agent Harness for LLM Agents*, ETCSLV): what
            # this harness exposes per component, derived live from the tree so a
            # hand-written coverage grid cannot drift. Read-only.
            from longrun.harness import harness_coverage as _cov
            return self._send(200, _cov.census())
        if path.startswith("/api/sessions/") and path.endswith("/export"):
            # Round 106 (arXiv:2611.20389): the evidence bundle someone else can
            # read. `profile=share` pseudonymises identifiers and buckets every
            # counter; `audit` is the operator's own copy. Read-only.
            sid = path[len("/api/sessions/"):-len("/export")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            from longrun.core import trace_export as _trace_export
            profile = str(qs.get("profile") or "share")
            doc = _trace_export.export(sid, profile)
            if doc.get("error"):
                return self._send(404, doc)
            return self._send(200, doc)
        if path.startswith("/api/sessions/") and path.endswith("/trace-tree"):
            # HD-2 (2026-11-14): the turn's stage→step tree and the FIRST step
            # that went wrong. A read model over the tool cards and the plan —
            # it writes nothing and calls no model, so it is safe to ask a
            # session that is running right now.
            sid = path[len("/api/sessions/"):-len("/trace-tree")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            from longrun.util import runtree as _runtree
            body = _runtree.describe(sid)
            if body.get("error"):
                return self._send(404, body)
            return self._send(200, body)
        if path == "/api/eval/tasks":
            return self._send(200, eval_list_tasks())
        if path == "/api/voice/status":
            return self._send(200, voice_status())
        # 2026-12-05: the reply-voice catalogue is a READ, so it belongs in the GET
        # block. It was declared only under POST and the browser got
        # {"error": "not found"} — found by BOOTING the server, not by reading a diff.
        if path == "/api/voice/replies/voices":
            from longrun.util import tts_voices as _tv
            # 2026-12-05: the browser asks for the voice list as soon as the composer
            # is built — the earliest honest moment to start loading the STT weights.
            # Without this the FIRST utterance paid ~3 s of model loading (measured:
            # 3.12 s first call vs 0.17 s warm), landing exactly when the operator had
            # just started talking. Best effort: no whisper venv, no prewarm.
            try:
                from longrun.util import stt_worker as _sw
                from longrun.util import voice as _voice
                _sw.prewarm(_voice.resolve_model())
            except Exception:  # noqa: BLE001 — prewarm is best-effort; the voice list is still returned
                pass
            # 2026-12-19 (operator: "use coqui"): the same earliest-honest-moment prewarm
            # for the XTTS engine, whose weights take ~45 s to load — opening the Voice
            # settings starts it so the FIRST reply does not pay the whole load. Best
            # effort: no Coqui interpreter, no prewarm.
            try:
                from longrun.util import tts_worker as _tw
                if _tw.available():
                    _tw.prewarm()
            except Exception:  # noqa: BLE001 — prewarm is best-effort; the voice list is still returned
                pass
            return self._send(200, _tv.list_voices())
        if path.startswith("/api/voice/audio/"):
            fname = path.split("/")[-1]
            if not fname.startswith("tts-") or not fname.endswith(".wav") \
                    or "/" in fname or ".." in fname:
                return self._send(404, {"error": "not found"})
            fpath = os.path.join(DATA_DIR, fname)
            if not os.path.isfile(fpath):
                return self._send(404, {"error": "not found"})
            with open(fpath, "rb") as f:
                return self._send(200, f.read(), ctype="audio/wav")
        return self._send(404, {"error": "not found"})

    # ---- POST ----
    def do_POST(self):
        path, qs = self._query()
        if path == "/api/setup/token":
            body = self._body()
            addr = self.client_address[0] if self.client_address else ""
            res = configure_first_run_token(body.get("token"), addr)
            return self._send(200 if res.get("ok") else 400, res)
        # 2026-11-06: webhook INTAKE. An external service cannot carry the Longrun
        # token, so this route authenticates with the HOOK's own secret (HMAC-SHA256
        # or bearer) inside `webhooks.receive`. The raw bytes are read before any
        # JSON parsing because the signature covers the exact body.
        if path.startswith("/api/webhook/"):
            from longrun.core import webhooks as _webhooks
            from longrun.model import context_limits as _cl
            hook_id = path[len("/api/webhook/"):].split("/")[0]
            cap = _cl.webhook("max_body_kb") * 1024
            n = self._content_length() or 0
            if n > cap:
                return self._send(413, {"ok": False, "error": "body too large"})
            raw = _read_bounded_body(self.rfile, n, cap) if n else b""
            if raw is None:
                return self._send(413, {"ok": False, "error": "body too large"})
            code, payload = _webhooks.receive(hook_id, self.headers, raw)
            return self._send(code, payload)
        if not check_auth(self.headers, qs):
            return self._send(401, {"error": "unauthorized"})
        path = path
        # The Control deck's views are durable server state (see core/deck_views.py):
        # localStorage is a per-origin mirror, not the truth.
        if path == "/api/orbit/views":
            from longrun.core import deck_views as _deck_views
            return self._send(*_deck_views.handle("POST", path, self._body()))
        # Raw audio upload (phone records a wav and POSTs it directly)
        ctype = (self.headers.get("Content-Type") or "")
        if path == "/api/voice/stt" and ctype.startswith("audio/"):
            n = self._content_length()
            if not n:
                return self._send(400, {"error": "audio body required"})
            raw = _read_bounded_body(self.rfile, n, MAX_BODY_BYTES)
            if raw is None:
                code = 413 if n > MAX_BODY_BYTES else 400
                return self._send(code, {"error": "audio body exceeds limit" if code == 413
                                         else "incomplete audio body"})
            import tempfile
            ext = ".wav"
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f:
                f.write(raw)
                tmp = f.name
            # 2026-12-05: the browser states the operator's language; whisper must be
            # TOLD it, because on a short phrase its own detection falls back to English.
            _lang = (self.headers.get("X-STT-Lang") or "").strip()[:8]
            try:
                return self._send(200, voice_stt(tmp, _lang))
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        # Raw skill zip upload (JAG-109) — before JSON parsing.
        if path == "/api/skills/install" and (
                ctype.startswith("application/zip") or ctype.startswith("application/x-zip")):
            n = self._content_length()
            if not n:
                return self._send(400, {"error": "zip body required"})
            data = _read_bounded_body(self.rfile, n, MAX_BODY_BYTES)
            if data is None:
                code = 413 if n > MAX_BODY_BYTES else 400
                return self._send(code, {"error": "zip body exceeds limit" if code == 413
                                         else "incomplete zip body"})
            res = api_v02.install_skill_raw(data, name=qs.get("name"),
                                            overwrite=qs.get("overwrite") == "1")
            return self._send(200 if res.get("ok") else 400, res)
        # JAG-279: raw attachment upload from the composer's native file picker.
        # A browser cannot expose a client path, so the picker sends the bytes and
        # we store them server-side; the model then gets a real absolute path.
        # JAG-523: this route has NO JSON body contract, so every content type is a
        # raw upload. Excluding `application/json` (a copy of the zip guard) made a
        # plain `.json` attachment fall through to the API dispatcher and 404.
        if path == "/api/attach":
            n = self._content_length()
            if not n:
                return self._send(400, {"error": "empty body"})
            # 3d28a73d975b: the ONE ceiling (`paths.attach_max_bytes`), so the body reader
            # and `api_v02.attach_save` can never disagree on the limit.
            from longrun.util import paths as _paths
            cap = _paths.attach_max_bytes()
            data = _read_bounded_body(self.rfile, n, cap)
            if data is None:
                code = 413 if n > cap else 400
                return self._send(code, {"error": "attachment exceeds size limit" if code == 413
                                         else "incomplete attachment body"})
            res = api_v02.attach_save(data, name=qs.get("name"),
                                      session=qs.get("session"))
            return self._send(200 if res.get("ok") else 400, res)
        body = self._body()
        # 2026-12-12: thin-client compatibility. An editor extension posts ONE message
        # to ONE session and reads the reply from the JSON body. Same handler as
        # `/api/chat` — a second chat path would be a second truth.
        if path.startswith("/api/sessions/") and path.endswith("/chat"):
            from urllib.parse import unquote
            _sid = unquote(path[len("/api/sessions/"):-len("/chat")]).strip("/")
            if _bad_session_id(_sid):
                return self._send(400, {"error": "bad session id"})
            body["session"] = _sid
            path = "/api/chat"
        if path == "/api/context/editor":
            # The client editor's live view for a session (agent/editorctx.py): the
            # slot the NEXT turn reads. One slot per session, TTL-bounded, memory only.
            _sid = body.get("session") or qs.get("session")
            if not _sid:
                return self._send(400, {"error": "session required"})
            if _bad_session_id(_sid):
                return self._send(400, {"error": "bad session id"})
            from longrun.agent import editorctx as _ed
            try:
                _state = _ed.put(_sid, body)
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            return self._send(200, {"ok": True, "session": _sid,
                                    "expires_in": _ed.cfg()["ttl_secs"],
                                    "bytes": len(_ed.block(_sid)),
                                    "file": _state["file"]})
        if api_v02.handle(self, "POST", path, qs, body):
            return
        if orbit_handle(self, "POST", path, qs, body):   # JAG-285: optional beta API
            return
        try:
            from longrun.core import matrix as _mtx_post
            if _mtx_post.handle_ext_http(self, "POST", path, qs=qs, body=body):
                return
        except Exception:  # noqa: BLE001
            pass

        if path == "/api/chat":
            # One-shot chat. Session contract: see the Handler docstring (JAG-51).
            message = body.get("message", "")
            # JAG-238: `message` becomes a persisted transcript turn. A non-string
            # (int/list/...) used to be stored verbatim and later crashed
            # /api/context (`len(int)`), so reject it at the boundary.
            if not isinstance(message, str):
                return self._send(400, {"error": "message must be a string"})
            if not message:
                return self._send(400, {"error": "message required"})
            sess = _open_session(body.get("session"))   # JAG-455: refuse a deleted id
            if sess is None:
                return self._send(404, {"error": "session was deleted"})
            _goal_requested = (body.get("mode") or qs.get("mode")) == "goal"
            _goal_mode = _goal_mode_of(sess, _goal_requested)
            _goal_ok, _goal_payload = _goal_begin(sess, _goal_mode, message,
                                                  requested=_goal_requested)
            if not _goal_ok:
                return self._send(409, _goal_payload)
            # JAG-526: a client with nobody watching (a script, a benchmark,
            # another agent) says so explicitly. It gets the loop's full
            # autonomy — no HUMAN IN THE LOOP card — but its message is sent
            # VERBATIM, so `mode=goal` is not the way to say it.
            _headless = bool(body.get("headless") or qs.get("headless"))
            # 2026-01-01 (operator: a message he did not type must never read as
            # his own): this door serves the operator's CLI AND machine callers
            # (a benchmark says `headless`, an MCP/thin client declares itself in
            # `sender`). The identity is recorded in the CONTENT (the MODEL reads
            # who wrote it) and in the META (the WebUI labels the bubble instead
            # of painting YOU). An undeclared interactive call is the operator's
            # — this IS his own HTTP door, so and only here `OPERATOR_SRC` is the
            # default; every other door fails closed (`resolve_sender`).
            _snd = (sender_name(body.get("sender"))
                    or ("headless" if _headless else "") or OPERATOR_SRC)
            message = stamp_sender(message, _snd,
                                   harness=message.lstrip().startswith(HARNESS_MARK))
            _goal_started = time.time() if _goal_mode else None
            _goal_wall_secs = None
            if _goal_mode:
                from longrun.plan import keepgoing as _keepgoing
                _goal_wall_secs = float(_keepgoing.cfg().get(
                    "max_wall_secs", _keepgoing.DEFAULTS["max_wall_secs"]))
            # JAG-201: one turn at a time per session; RELOAD + prepare INSIDE the
            # lock so a concurrent turn's save is never overwritten (lost update).
            with events.turn_lock(sess["id"]):
                _fresh = load_session(sess["id"])
                if _fresh:
                    sess = _fresh
                # JAG-431q / W1: clear a stale abort from a PREVIOUS turn here — at the
                # very start of this turn — but KEEP a Stop pressed during THIS turn
                # (the planner/compaction/answer window; see the stream path).
                clear_stale_abort(sess["id"], time.time())
                # 2026-12-31: an explicit operator turn WAKES a stopped session
                # (attributable wake-up; a stop is not a permanent brick).
                try:
                    from longrun.util import steering as _steering_react2
                    _steering_react2.reactivate(sess["id"], by="operator")
                except Exception:  # noqa: BLE001
                    pass
                # JAG-157: explicit model wins, else the session's own model.
                sess = prepare_session_for_turn(sess, body.get("model") or sess.get("model"))  # JAG-70: auto-compact at the policy trigger
                mark = session_mark(sess)  # JAG-51: boundary of this request
                # JAG-426: anchor this turn for rewind (same rule as the stream path).
                try:
                    from longrun.memory import rewind as _rewind
                    _rewind.mark(sess["id"], mark, label="turn %s" % mark)
                except Exception:  # noqa: BLE001
                    pass
                # The identity derived above rides BOTH halves: the stored meta
                # (the WebUI labels from it and fails closed when it is absent)
                # and the event, so the live bubble matches the reload.
                _sync_meta = sender_meta(_snd)
                append_message(sess, "user", message, meta=_sync_meta)
                publish("chat.user", session=sess["id"], text=message,
                        sender=_sync_meta.get("sender"))
                # JAG-325: bracket this turn in the active-turn registry too — the
                # sync path runs a REAL model turn but used to show NO running signal
                # (a phantom run). turn_end runs in the finally below, on any outcome.
                _turn_tok = turn_begin(sess["id"])
                # 85a43eb0a89b: the READER of this turn is this request. If it goes away
                # (client timeout, closed tab) abort instead of finishing an
                # answer nobody can receive.
                _stop_watch = threading.Event()
                trace = None
                _goal_reply = None
                try:
                    try:
                        threading.Thread(
                            target=watch_client,
                            args=(self.connection, sess["id"], _stop_watch),
                            daemon=True, name="chat-client-watch").start()
                    except Exception:  # noqa: BLE001 — a watcher is never a gate
                        pass
                    trace = RunTrace("chat", goal=message[:120], model=body.get("model"),
                                     session=sess["id"])
                    trace.span("chat.once", session=sess["id"])
                    # v0.6 first action: model-generated write_todos → per-run graph.
                    # JAG-76: key the graph by the SESSION (same key as
                    # `/api/chat/stream`), so every client that binds the panel to the
                    # session finds it. Keying it by the ephemeral trace id made the
                    # two chat paths disagree and the panel look empty.
                    # JAG-194: a finished task opens a NEW plan (keep the old nodes).
                    _ex = taskgraph.load(sess["id"])
                    if _ex and taskgraph.all_done(_ex):
                        taskgraph.begin_plan(_ex)
                    # JAG-301: this path is never a job turn — drop any job tag a
                    # previous job left on the graph so the fresh todos are not
                    # mislabelled as belonging to that job.
                    if _ex is not None:
                        _ex["jid"] = None
                        _ex["subjob"] = None
                        taskgraph.save(_ex)
                    # JAG-455: the planner and the ANSWER run on the SAME model — the
                    # turn's own model (`_planner_model`). There is no separate planner
                    # model any more, so a session pinned to a cloud model can never
                    # light up the LOCAL weights for its plan.
                    # JAG-431q: make the PLANNER call abortable too — a Stop pressed while
                    # the planner is decoding must kill it, not wait for it to finish.
                    _tm = _planner_model(sess, body.get("model"))
                    start_run_graph(sess["id"], message, sess["id"], _tm,
                                    cancel=(lambda: is_aborted(sess["id"]) or (
                                        _goal_mode and _goal_started is not None
                                        and time.time() - _goal_started >= _goal_wall_secs)))
                    reply, model = chat_once(sess, message, _tm, trace=trace,
                        autonomous=_goal_requested, goal_mode=_goal_mode,
                        goal_started=_goal_started,
                        max_steps=body.get("max_steps"), headless=_headless)
                    _goal_reply = reply
                except Exception as e:  # noqa: BLE001
                    # JAG-51: persist an explicit assistant error turn *before* the
                    # 502 — the user message must never stay orphaned.
                    failed_model = locals().get("_tm") or body.get("model")
                    try:
                        from longrun.core import diagnostics as _diag
                        _diag.record_failure(e, sess["id"], where="chat.sync",
                                             run=getattr(trace, "id", None))
                    except Exception:  # noqa: BLE001 — a record must never mask it
                        pass
                    issue = _chat_failure_issue(e, sess["id"], failed_model)
                    try:
                        # 2026-12-13: the turn ENDED in error — forget its
                        # checkpoint (see the streaming path for the same rule).
                        from longrun.core import turnstate as _turnstate_s
                        _turnstate_s.drop(sess["id"])
                    except Exception:  # noqa: BLE001
                        pass
                    ensure_reply_persisted(sess, mark, error=issue["message"],
                                           model=failed_model)
                    if trace:
                        trace.finish("error")
                    return self._send(502, {"error": issue["message"],
                                            "diagnostic": issue,
                                            "session": sess["id"],
                                            "run_id": getattr(trace, "id", None),
                                            "stored_error": True})
                finally:
                    _stop_watch.set()                  # 85a43eb0a89b: the watcher dies with the turn
                    # 2027-01-01: a PARKED turn (restart drain) is a SUSPENSION,
                    # not a completion — `chat.done` here would close the turn
                    # in the journal, and the boot verdict would discard the
                    # parked turn as already closed (measured live 2027-01-01:
                    # a 20-step turn parked at step 5, published chat.done +
                    # run.end done, and was never resumed).
                    _parked = isinstance(_goal_reply, dict) and bool(
                        ((_goal_reply.get("meta") or {}).get("parked_by_shutdown")))
                    turn_end(sess["id"], _turn_tok, publish_done=not _parked)   # JAG-325: clear the running signal
                    _goal_end(sess, _goal_mode)       # G-1: complete only on real evidence
                    # 2026-12-13: a PARKED turn is not a failure and must not
                    # spawn a goal continuation (the goal continues on boot).
                    # 2026-12-16: a restart-parked turn never reaches the goal
                    # supervisor's `failed` arm — that rule lives in ONE place
                    # (`_continue_goal_after_turn`, reason "parked").
                    _continue_goal_after_turn(
                        sess, _goal_mode, result=_goal_reply,
                        failed=(_goal_mode and _goal_reply is None))
                    # 2026-12-09: a steer/notice stranded by this turn must run.
                    try:
                        _redeliver_stranded_steers(sess)
                    except Exception:  # noqa: BLE001
                        pass
                # JAG-431r4b: the sync path still called finish_run_graph() here, which
                # force-closes EVERY open node with fabricated "run completed" evidence —
                # exactly the JAG-63 bug the streaming path forbids (see the comment at
                # the top of chat_stream_gen). Nodes close only with real evidence.
                trace.model = model
                trace.finish("parked" if _parked else "done")
                return self._send(200, {"session": sess["id"], "model": model, "run_id": trace.id,
                                        "reply": reply["content"], "reasoning": reply.get("reasoning"),
                                        "messages": len(sess["messages"]),
                                        "error": bool(reply.get("error"))})
        if path == "/api/chat/steer":
            # JAG-127b: drop a steering message into a RUNNING turn's loop (see
            # push_steer/drain_steer). No new turn, no new SSE.
            # W2: `kind` is the typed verb — `steer_add` (append, default) or
            # `steer_redirect` (the WebUI's ⇢ steer: REPLACE the current directive
            # at the next step). Both are boundary injections that never abort the
            # turn; only `POST /api/chat/abort` (the `stop` door) may stop it.
            sid = body.get("session") or qs.get("session")
            text = body.get("message") or qs.get("message", "")
            _kind = str(body.get("kind") or qs.get("kind") or "steer_add")
            if _kind not in ("steer_add", "steer_redirect"):
                _kind = "steer_add"
            if not sid or not text:
                return self._send(400, {"error": "session and message required"})
            # 2026-12-09 (operator, live: "i steered but get no response"). A steer
            # used to be QUEUED unconditionally. With NO turn running (an idle
            # session, or one whose turn had just been interrupted) the in-memory
            # queue is never drained by any loop, so the message was persisted and
            # shown in the transcript yet reached NOBODY. The delivery rule is the
            # SAME one `sessions.send` and the job notices use (`util.inbox.deliver`):
            # BUSY -> queue it for the running loop; IDLE -> start a real turn. So a
            # steer to an idle session is now an ordinary message that actually runs.
            if not events.turn_active(sid):
                from longrun.util import inbox as _inbox
                # the operator's own steer door DECLARES him: the turn it starts
                # must not fall to the chat door's fail-closed `internal` label.
                res = _inbox.deliver(sid, text, sender=OPERATOR_SRC)
                if res.get("ok"):
                    _tid = _new_steer_id()
                    publish("chat.user", session=sid, text=text, id=_tid,
                            steer=(str(res.get("mode") or "") == "steer"))
                    return self._send(200, {"ok": True,
                                            "mode": str(res.get("mode") or ""),
                                            "queued": int(res.get("queue_depth") or 0),
                                            "id": _tid})
                _err = str(res.get("error") or "steer could not be delivered")
                return self._send(404 if "no such session" in _err else 400, {"error": _err})
            # JAG-796: a steer is the operator's OWN MESSAGE, not a hidden nudge.
            # It used to reach the transcript only when (and if) the running turn
            # drained it — so a turn blocked inside a dispatch hid it for up to an
            # hour and a reload lost it entirely. Record it durably and save NOW
            # (a real user message, never `internal`), then announce it. The id is
            # minted here and handed to `push_steer` so it is recorded ONCE.
            steer_id = _new_steer_id()
            depth = push_steer(sid, text, steer_id=steer_id, kind=_kind)
            _sess = _open_session(sid)
            if _sess is None:
                return self._send(404, {"error": "session was deleted"})
            save_session(_sess)
            # NEVER `kind=`: `publish(kind, **data)` owns that name (the event's
            # own kind). Passing it here raised `TypeError: publish() got multiple
            # values for argument 'kind'`, so a BUSY steer 500'd and the WebUI
            # re-queued the chip it had just sent — the ⇢ message never left the
            # queue (live 2026-12-26; same lesson as api_v02 `doc_kind=`). The
            # typed verb rides the SAME `redirect` flag the drain-time `chat.steer`
            # carries (agent.py `_drain_steer`), so the one event speaks one
            # vocabulary.
            publish("chat.steer", session=sid, text=text, queued=depth, id=steer_id,
                    redirect=(_kind == "steer_redirect"))
            publish("chat.user", session=sid, text=text, steer=True, id=steer_id)
            return self._send(200, {"ok": True, "queued": depth, "id": steer_id,
                                    "kind": _kind})
        if path == "/api/chat/abort":
            # JAG-129A: stops the in-flight turn (the agent must not continue).
            # JAG-431q: `all` aborts EVERY registered running turn — the UI's Stop is a
            # panic button, and with agents running in parallel a single-session abort
            # left the others decoding (a single-slot router then kept the GPU busy, so
            # "stop" looked like a no-op).
            # JAG-932: the same Stop also aborts every live RUN (jobs, subagents): a
            # background run was not in `_ACTIVE_CHAT`, so the button stopped the turn
            # while that run kept decoding — the reported "Stop does nothing".
            if body.get("all") or qs.get("all"):
                sids = list(events.active_sessions())
                for _s in sids:
                    # 2026-12-31: the operator Stop is DURABLE — it survives a
                    # restart and blocks the boot resume, so a stop that a landing
                    # interrupted is not silently undone (same class as
                    # `sessions.stop`). Cleared by an explicit new turn.
                    mark_stopped(_s, by="operator", reason="stop_all")
                    abort_session_processes(_s)
                runs = api_v02.abort_all_runs()
                publish("chat.abort", session=None, all=len(sids), runs=runs)
                return self._send(200, {"ok": True, "aborted": sids, "runs": runs})
            sid = body.get("session") or qs.get("session")
            if not sid:
                return self._send(400, {"error": "session required"})
            # 2026-12-31: DURABLE operator Stop (survives a restart; blocks the
            # boot resume) — same class as `sessions.stop`.
            mark_stopped(sid, by="operator", reason="stop")
            stopped = abort_session_processes(sid)
            runs = api_v02.abort_all_runs(only_session=sid)
            publish("chat.abort", session=sid, stopped=stopped, runs=runs)
            return self._send(200, {"ok": True, "aborted": sid, "stopped": stopped,
                                    "runs": runs})
        if path == "/api/improve":
            # JAG-128B: approve/reject a self-improvement proposal.
            from longrun.util import improve as improve_mod
            pid = body.get("id") or qs.get("id", "")
            decision = body.get("decision") or qs.get("decision", "")
            res = improve_mod.decide(pid, decision)
            return self._send(200 if res.get("ok") else 400, res)
        if path == "/api/improvement/review":
            # JAG-491: run the LLM backlog audit now (the panel button and the
            # `improve` tool call the SAME function). Synchronous + bounded.
            from longrun.util import improve as improve_mod
            try:
                limit = int(body.get("limit") or 24)
            except (TypeError, ValueError):
                limit = 24
            rep = improve_mod.review(limit=max(1, min(limit, 60)),
                                     model=str(body.get("model") or "").strip() or None)
            publish("improve.review", reviewed=len(rep.get("items") or []),
                    counts=rep.get("counts"), model=rep.get("model"))
            return self._send(200 if rep.get("ok") else 500, rep)
        if path == "/api/improvement/review/apply":
            from longrun.util import improve as improve_mod
            try:
                min_conf = float(body.get("min_confidence") or 0.7)
            except (TypeError, ValueError):
                min_conf = 0.7
            rep = improve_mod.review_apply(min_confidence=min_conf)
            publish("improve.review_apply", applied=len(rep.get("applied") or []),
                    counts=rep.get("counts"))
            return self._send(200 if rep.get("ok") else 500, rep)
        if path == "/api/chat/start":
            from longrun.core import chat_starts
            message, key = body.get("message"), body.get("idempotency_key")
            if not isinstance(message, str) or not message.strip():
                return self._send(400, {"error": "message required"})
            if not isinstance(key, str) or not key.strip() or len(key) > 256:
                return self._send(400, {"error": "idempotency_key required"})
            if body.get("mode") not in (None, "", "goal"):
                return self._send(400, {"error": "invalid mode"})
            if any(body.get(name) is not None and not isinstance(body[name], str)
                   for name in ("session", "model")):
                return self._send(400, {"error": "session and model must be strings"})
            if body.get("headless") is not None and not isinstance(body["headless"], bool):
                return self._send(400, {"error": "headless must be a boolean"})
            steps = body.get("max_steps")
            if steps is not None and (type(steps) is not int or steps < 1):
                return self._send(400, {"error": "max_steps must be a positive integer"})
            payload = {name: body.get(name) for name in
                       ("session", "message", "model", "mode", "max_steps", "headless")}
            digest = chat_starts.fingerprint(payload)
            with chat_starts.lock:
                previous = chat_starts.lookup(key)
                if previous:
                    if previous["fingerprint"] != digest:
                        return self._send(409, {"error": "idempotency key reused with different payload"})
                    if previous["status"] in ("launching", "running"):
                        if not chat_starts.is_live(previous["turn_id"]):
                            return self._send(503, {"error": "turn start outcome is indeterminate",
                                                    "session": previous["session"],
                                                    "turn_id": previous["turn_id"],
                                                    "status": "indeterminate"})
                    return self._send(200, {k: previous[k] for k in ("session", "turn_id", "status")})
                sess = _open_session(body.get("session"))
                if sess is None:
                    return self._send(404, {"error": "session was deleted"})
                requested = body.get("mode") == "goal"
                goal_mode = _goal_mode_of(sess, requested)
                ok, goal_payload = _goal_begin(sess, goal_mode, message, requested=requested)
                if not ok:
                    return self._send(409, goal_payload)
                if _draining():
                    return self._send(503, {"error": "service is restarting - turn not "
                                                   "started, nothing was entered"})
                turn_id = uuid.uuid4().hex
                chat_starts.reserve(key, digest, sess["id"], turn_id)
                chat_starts.mark_live(turn_id)
                try:
                    _start_chat_worker(
                        sess, message, body.get("model"), autonomous=requested,
                        goal_mode=goal_mode, goal_started=time.time() if goal_mode else None,
                        max_steps=body.get("max_steps"), headless=bool(body.get("headless")),
                        # the WebUI's own start door: the operator DECLARES himself
                        sender=(OPERATOR_SRC if not body.get("headless") else "headless"),
                        detached=True, turn_id=turn_id,
                        on_finish=lambda status: chat_starts.finish(key, turn_id, status))
                except Exception:
                    chat_starts.finish(key, turn_id, "failed")
                    raise
                chat_starts.set_status(key, "running")
                return self._send(202, {"session": sess["id"], "turn_id": turn_id,
                                        "status": "running"})
        if path == "/api/chat/stream":
            # a JSON body over query params). Same SSE contract.
            message = body.get("message") or qs.get("message", "")
            if not message:
                return self._send(400, {"error": "message required"})
            sess = _open_session(body.get("session") or qs.get("session"))
            if sess is None:                    # JAG-455: refuse a deleted id
                return self._send(404, {"error": "session was deleted"})
            # JAG-201: prepare + append inside the worker's turn lock (see GET path).
            _goal_requested = (body.get("mode") or qs.get("mode")) == "goal"
            _goal_mode = _goal_mode_of(sess, _goal_requested)
            _goal_ok, _goal_payload = _goal_begin(sess, _goal_mode, message,
                                                  requested=_goal_requested)
            if not _goal_ok:
                return self._send(409, _goal_payload)
            _headless = bool(body.get("headless") or qs.get("headless"))   # JAG-526
            if _draining():
                return self._send(503, {"error": "service is restarting - turn not "
                                               "started, nothing was entered"})
            return sse_response(self, chat_stream_gen(
                sess, message, body.get("model") or qs.get("model"), None,
                autonomous=_goal_requested, goal_mode=_goal_mode,
                goal_started=(time.time() if _goal_mode else None),
                max_steps=body.get("max_steps") or qs.get("max_steps"),
                headless=_headless,
                sender="operator" if _headless is False else "headless"))
        if path == "/api/model/ensure":
            alias = body.get("model") or qs.get("model") or \
                routing.pick("chat") or default_model()
            if not alias:
                return self._send(503, {"error": "no router model available"})
            res = ensure_model(alias, on_event=lambda k, **d: publish(k, **d))
            return self._send(200 if res.get("loaded") else 502, res)
        if path == "/api/plan":
            # JAG-129B/F3: the legacy "plan" IS the persistent task list, with
            # a backward-compatible shape {nodes,counts,goal,steps} (legacy consumers).
            sid = body.get("session") or qs.get("session") or ""
            g = taskgraph.load(sid) if sid else None
            if sid and ("goal" in body or "steps" in body):
                g = taskgraph.ensure(sid, goal=body.get("goal") or "", session_id=sid)
                if body.get("goal") is not None:
                    g["goal"] = str(body.get("goal") or "")
                    taskgraph.save(g)
                if isinstance(body.get("steps"), list):
                    todos = [{"label": (s.get("title") or s.get("label") or str(s))
                              if isinstance(s, dict) else str(s)}
                             for s in body["steps"]]
                    taskgraph.apply_write_todos(g, todos, skip_existing=True)
                    g = taskgraph.load(sid)
            pub = taskgraph.public(g) or {"nodes": [], "counts": {}}
            pub["goal"] = (g or {}).get("goal") or ""
            pub["steps"] = [{"id": n.get("id"), "title": n.get("label"),
                             "done": n.get("status") in taskgraph.CLOSED_STATUSES}
                            for n in (g or {}).get("nodes", [])]
            return self._send(200, pub)
        if path == "/api/plan/generate":
            goal = body.get("goal", "")
            if not goal:
                return self._send(400, {"error": "goal required"})
            try:
                plan, answer, think, run_id = generate_plan(goal, body.get("model"))
            except Exception as e:
                return self._send(502, {"error": "planner failed: %s" % e})
            return self._send(200, {"plan": plan, "raw": answer[:800], "run_id": run_id})
        if path == "/api/plan/toggle":
            # JAG-129B: the legacy toggle acts on the persistent task list
            # (a single source of truth), no longer on plan.json.
            node_id = str(body.get("id") or qs.get("id") or "")
            _g = taskgraph.load(body.get("session") or qs.get("session") or "")
            node = taskgraph.find(_g, node_id=node_id) if _g else None
            if not node:
                return self._send(404, {"error": "step not found"})
            if node.get("status") == "done":
                taskgraph.update_node(_g, node_id, status="todo")
            else:
                taskgraph.complete_node(_g, node_id,
                                        evidence="manual toggle (legacy /api/plan/toggle)")
            return self._send(200, taskgraph.public(_g))
        if path == "/api/tasks":
            title = body.get("title", "")
            if not title:
                return self._send(400, {"error": "title required"})
            tasks = load_tasks()
            t = {"id": uuid.uuid4().hex[:6], "title": str(title)[:140],
                 "status": body.get("status", "todo"), "created": round(time.time(), 3)}
            tasks.setdefault("tasks", []).append(t)
            save_tasks(tasks)
            return self._send(200, t)
        # JAG-431r4: DEAD — api_v02.handle() (POST, dispatched at the top of do_POST)
        # already owns POST /api/agent/run and calls agent_run_v2. The unreachable
        # copy below dispatched the OLD agent_run loop.
        if path.startswith("/api/runs/") and path.endswith("/graph/nodes"):
            # v0.6: add/cancel node + incremental re-plan on a run's graph
            run_id = path[len("/api/runs/"):-len("/graph/nodes")].strip("/")
            payload, err, code = graph_post(run_id, body)
            return self._send(code, err if err else payload)
        if path.startswith("/api/sessions/") and path.endswith("/clear"):
            sid = path[len("/api/sessions/"):-len("/clear")].strip("/")
            if not valid_sid(sid) or load_session(sid) is None:
                return self._send(404, {"error": "session not found"})
            # 2026-12-20 (diagnosis, session architect): a clear issued while a
            # turn is in flight LOOKS like a resurrection — the wipe lands, then
            # the running turn writes its own in-memory copy of the transcript
            # back at its final save and the session "comes back". The rename
            # branch below protects its live field against this same race
            # (`live_fields_changed`); a clear cannot be field-merged — the
            # whole transcript is the field — so it refuses while the turn
            # runs. Stop the turn first, then clear.
            if events.turn_active(sid):
                return self._send(409, {"error": "session has a turn in flight "
                                                 "— stop it before clearing"})
            clear_session(sid)
            return self._send(200, {"ok": True, "cleared": sid})
        if path.startswith("/api/sessions/") and path.endswith("/rename"):
            sid = path[len("/api/sessions/"):-len("/rename")].strip("/")
            title = str((body or {}).get("title") or "").strip()[:80]
            if not title:
                return self._send(400, {"error": "title required"})
            with events.turn_lock(sid):
                sess = load_session(sid)
                if not sess:
                    return self._send(404, {"error": "session not found"})
                sess["title"] = title
                # 2026-12-07: `title` is a LIVE operator field now — record the value
                # the OWNER endpoint chose, so the stale copy a running turn holds
                # cannot write the old title back over it at its final save.
                from longrun.memory import stores as _stores_title
                _stores_title.live_fields_changed(sid, title=title)
                save_session(sess)
            # JAG-322: an agent IS a session — keep an org agent's NAME in lockstep
            # with its session TITLE so renaming here updates the Orbit table too.
            try:
                from longrun.agent import agents as _agents_mod
                if _agents_mod.REGISTRY.is_agent(sid):
                    _agents_mod.REGISTRY.set_name(sid, title)
            except Exception:  # noqa: BLE001 — the rename must never fail on this
                pass
            publish("session.renamed", session=sid, title=title)
            return self._send(200, {"ok": True, "id": sid, "title": title})
        if path.startswith("/api/sessions/") and path.endswith("/fork"):
            # Fork = a NEW session holding messages[:at] of the source; the source
            # is never touched. `model` lets the same prefix run as an A/B arm.
            sid = path[len("/api/sessions/"):-len("/fork")].strip("/")
            if not valid_sid(sid) or load_session(sid) is None:
                return self._send(404, {"error": "session not found"})
            b = body or {}
            res = fork_session(sid, at=b.get("at"), title=b.get("title"),
                               model=b.get("model"), workspace=b.get("workspace"))
            if not res.get("ok"):
                return self._send(400, res)
            publish("session.forked", session=res["session"]["id"],
                    source=sid, fork_at=res.get("fork_at"))
            return self._send(200, res)
        if path.startswith("/api/sessions/") and path.endswith("/graph/plan/drop"):
            # JAG-514: delete ONE older plan and every step in it (the nodes ARE the
            # plan — the tasks panel, the model prompt and the Control constellation
            # all read this graph). The current plan is refused by the module.
            sess_id = path[len("/api/sessions/"):-len("/graph/plan/drop")].strip("/")
            res = taskgraph.drop_plan(sess_id, (body or {}).get("plan"))
            return self._send(200 if res.get("ok") else 400, res)
        if path.startswith("/api/sessions/") and path.endswith("/graph/plan/drop-old"):
            # 28f2ba89bdb8: delete ALL older plans at once, keep the current one (the
            # nodes ARE the plan — panel, model prompt and constellation all
            # read this graph). "Everything" is reset (archives the file).
            sess_id = path[len("/api/sessions/"):-len("/graph/plan/drop-old")].strip("/")
            res = taskgraph.drop_old_plans(sess_id)
            return self._send(200 if res.get("ok") else 400, res)
        if path.startswith("/api/sessions/") and path.endswith("/graph/reset"):
            # JAG-63: only the user clears the persistent task list (new task).
            sess_id = path[len("/api/sessions/"):-len("/graph/reset")].strip("/")
            return self._send(200, taskgraph.reset(sess_id))
        if path.startswith("/api/runs/") and path.endswith("/graph/reset"):
            # JAG-125: clear the CURRENT run graph from the UI (Execution panel).
            run_id = path[len("/api/runs/"):-len("/graph/reset")].strip("/")
            return self._send(200, taskgraph.reset(run_id))
        if path == "/api/context/compact":
            sid = body.get("session")
            with events.turn_lock(sid or ""):
                # The manual path gets the SAME window cap the auto path
                # passes (see compact_session's derivation) — explicit here
                # so the route's contract does not depend on the fallback.
                _win = None
                try:
                    _win = context_usage(sid).get("budget_tokens")
                except Exception:  # noqa: BLE001 — cap is best-effort here
                    _win = None
                res = compact_session(sid, body.get("budget_tokens"),
                                      origin="manual", window_tokens=_win)
            # JAG-523: a semantic failure (unknown session, nothing to compact) is a
            # BAD REQUEST, not a missing route — 404 hid a logic error behind
            # "not found" and disagreed with /api/compaction/policy.
            return self._send(200 if "error" not in res else 400, res)
        if path == "/api/compaction/policy":
            # JAG-487: set trigger / target / keep_recent from the Context panel.
            res = set_compaction_policy(body)
            return self._send(200 if "error" not in res else 400, res)
        if path.startswith("/api/sessions/") and path.endswith("/chapters/autoname"):
            # 🏷 → name EVERY untitled Turn.* group with the chat model, in ONE
            # subroutine (no tool-call budget) — see autoname_untitled (JAG-473).
            # The call runs in the BACKGROUND: it takes minutes on a local reasoning
            # model and holding the request open made the button look dead.
            sid = path[len("/api/sessions/"):-len("/chapters/autoname")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            sess = load_session(sid)
            if not sess:
                return self._send(404, {"error": "session not found"})
            res = autoname_async(sess, model=body.get("model"))
            return self._send(200 if res.get("ok") else 400, res)
        if path == "/api/sessions":
            sess = get_or_create_session(None, body.get("title"))
            publish("session.created", session=sess["id"], title=sess["title"])
            return self._send(200, sess)
        if path.startswith("/api/sessions/") and path.endswith("/model"):
            # JAG-157: per-session model — the session remembers its own LLM.
            sid = path[len("/api/sessions/"):-len("/model")].strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            sess = load_session(sid)
            if not sess:
                return self._send(404, {"error": "session not found"})
            ref = set_session_model(sid, body.get("model"))
            return self._send(200, {"ok": True, "session": sid, "model": ref})
        if path.startswith("/api/sessions/") and path.endswith("/trust"):
            # 2026-12-31: the OPERATOR door for per-session FULL APPROVAL. This is
            # the ONLY route that sets a session trust to `full`, and it is
            # operator-only (the bearer proves the operator) — no TOOL sets it, so
            # the agent can never widen its own fs boundary. A `full` session's fs
            # tools reach the whole host without touching the global
            # `approvals.mode` (registry.approvals_full / resolve_path).
            # 2027-01-01 (live probe): `unquote` was used here while the ONLY
            # import of it sat inside the `/chat` branch above (line ~5337) — and
            # because that import makes the name LOCAL to this whole function, this
            # line raised `UnboundLocalError: cannot access local variable 'unquote'`
            # for every request: the operator door for per-session FULL APPROVAL
            # could never succeed. The import belongs in THIS branch too.
            from urllib.parse import unquote
            sid = unquote(path[len("/api/sessions/"):-len("/trust")]).strip("/")
            if not sid or "/" in sid or ".." in sid:
                return self._send(404, {"error": "session not found"})
            if not load_session(sid):
                return self._send(404, {"error": "session not found"})
            try:
                set_session_trust(sid, str(body.get("trust") or "").strip().lower())
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            return self._send(200, {"ok": True, "session": sid,
                                    "trust": str(body.get("trust") or "").strip().lower()})
        # JAG-431r4: DEAD — api_v02.handle() (POST) already owns POST /api/checkpoints
        # (and accepts idempotency_key); this unreachable copy silently dropped it.
        if path == "/api/checkpoints/restore":
            # JAG-426: generic restore of one checkpoint (the non-turn-aware primitive).
            from longrun.memory import checkpoints as _ck
            cid = body.get("id")
            if not cid:
                return self._send(400, {"error": "id required"})
            r = _ck.rollback(cid)
            return self._send(200 if r.get("ok") else 400, r)
        if path == "/api/thread_hide":
            # 2027-01-01 (operator: "Reset, delete thread, graphical, but not your
            # context"): the WebUI control behind `/thread hide`. A DISPLAY cutoff —
            # `ui_from` — hides the chat up to now while `messages` (the model's
            # context) is untouched. Same rule as the tool: a running turn's own save
            # re-applies the operator's choice (`LIVE_OPERATOR_FIELDS`).
            sid = (body or {}).get("session") or (qs.get("session") or "")
            if not isinstance(sid, str) or not sid.strip():
                return self._send(400, {"error": "session required"})
            try:
                sess = load_session(sid)
            except Exception as _exc:  # noqa: BLE001 — a bad id is a 400, never a traceback
                return self._send(400, {"error": "bad session: %s" % _exc})
            if not sess:
                return self._send(404, {"error": "session not found"})
            if (body or {}).get("undo"):
                sess.pop("ui_from", None)
                _ui = 0
            else:
                _ui = len(sess.get("messages") or [])
                sess["ui_from"] = _ui
            # PERSIST first: the document is the truth, then the live record is what
            # stops a running turn's own save from reverting it (`save_session` adopts
            # the disk tail for messages, so a concurrent append is not clobbered).
            try:
                save_session(sess)
            except Exception as _exc:  # noqa: BLE001 — say it, never fail silently
                return self._send(500, {"error": "could not save the cutoff: %s" % _exc})
            try:
                from longrun.memory import stores as _stores
                _stores.live_fields_changed(sid, ui_from=_ui)
            except Exception as _exc:  # noqa: BLE001 — never silent
                return self._send(500, {"error": "saved, but could not record the live "
                                                   "choice: %s" % _exc})
            publish("session.updated", session=sid, ui_from=_ui)
            return self._send(200, {"ok": True, "session": sid, "ui_from": _ui,
                                     "messages": len(sess.get("messages") or [])})
        if path == "/api/rewind":
            # JAG-426: restore a session to the state before user message `msg_index`.
            # JAG-431d: OR before a specific todo `node` (this node and everything after
            # it are undone — the "redo / drop from here" gesture).
            from longrun.memory import rewind as _rewind
            sid = body.get("session")
            if not sid:
                return self._send(400, {"error": "session required"})
            if body.get("node"):
                r = _rewind.rewind_to_node(sid, body.get("node"), by="api")
            elif body.get("msg_index") is not None:
                r = _rewind.rewind(sid, body.get("msg_index"), by="api")
            else:
                return self._send(400, {"error": "msg_index or node required"})
            return self._send(200 if r.get("ok") else 400, r)
        if path == "/api/eval/run":
            return self._send(200, eval_run(body.get("model"), _as_int(body.get("max_steps", 6), 6),
                                            body.get("task_id"), body.get("save", True)))
        if path == "/api/voice/stt":
            return self._send(200, voice_stt(body.get("text") or body.get("path")))
        if path == "/api/voice/tts":
            return self._send(200, voice_tts(body.get("text", "")))
        # 2026-12-05: the reply-voice layer. Every branch answers 200 with a dict, even
        # when nothing is installed: the chat must never fail because voice is missing.
        if path == "/api/voice/replies/voices":
            from longrun.util import tts_voices as _tv
            return self._send(200, _tv.list_voices())
        if path == "/api/voice/replies/say":
            from longrun.util import voice as _voice
            # The operator's chosen reply voice lives in config (Settings ▸ Models ▸
            # Voice), so the picker is the ONE place a voice is chosen and the chat needs
            # no per-voice knowledge: an empty body voice falls back to the configured
            # ENGINE (Coqui XTTS v2 when onboarded, else the piper pack), while an
            # explicit id in the body still wins. `voice_reply` owns that rule and keeps
            # the {ok, file, path, seconds, voice} shape the chat player expects.
            return self._send(200, _voice.voice_reply(
                body.get("text", ""), body.get("voice")))
        if path.startswith("/api/telegram/"):
            # 2026-11-28: operator-only channel control (the bearer proves the operator;
            # a session/run body is refused nowhere special because these are not tool
            # calls — an agent reaches the channel only through the `telegram` session).
            from longrun.core import telegram as _tg
            op = path[len("/api/telegram/"):].strip("/")
            b = body or {}
            if op == "setup":
                token = str(b.get("token") or "").strip()
                if not token:
                    return self._send(400, {"error": "token required"})
                res = _tg.setup(token)
                return self._send(200 if res.get("ok") else 400, res)
            if op == "pair":
                res = _tg.pair(b.get("code"))
                return self._send(200 if res.get("ok") else 400, res)
            if op == "unpair":
                return self._send(200, _tg.unpair(b.get("chat_id")))
            if op == "reconnect":
                return self._send(200, _tg.reconnect())
            if op == "logout":
                return self._send(200, _tg.logout())
            return self._send(404, {"error": "unknown telegram op: %s" % op})
        return self._send(404, {"error": "not found"})

    # ---- PATCH ----
    def do_PATCH(self):
        path, qs = self._query()
        if not check_auth(self.headers, qs):
            return self._send(401, {"error": "unauthorized"})
        body = self._body()
        from longrun.core import sidebar_order as _sidebar_order
        _order_response = _sidebar_order.handle("PATCH", path, body)
        if _order_response is not None:
            return self._send(*_order_response)
        if api_v02.handle(self, "PATCH", path, qs, body):
            return
        if orbit_handle(self, "PATCH", path, qs, body):   # JAG-285: optional beta API
            return
        if path == "/api/tasks":
            tid, status = body.get("id"), body.get("status")
            tasks = load_tasks()
            for t in tasks.get("tasks", []):
                if t["id"] == tid:
                    if status in ("todo", "doing", "done"):
                        t["status"] = status
                        if status == "done":
                            t["done_ts"] = round(time.time(), 3)
                    if "title" in body:
                        t["title"] = str(body["title"])[:140]
                    save_tasks(tasks)
                    return self._send(200, t)
            return self._send(404, {"error": "task not found"})
        return self._send(404, {"error": "not found"})

    # ---- DELETE ----
    def do_DELETE(self):
        path, qs = self._query()
        if not check_auth(self.headers, qs):
            return self._send(401, {"error": "unauthorized"})
        if api_v02.handle(self, "DELETE", path, qs, None):
            return
        if orbit_handle(self, "DELETE", path, qs, None):   # JAG-285: optional beta API
            return
        if path == "/api/context/editor":
            # 2026-12-12: drop the client editor's live view (a closed tab, a new file).
            _sid = qs.get("session")
            if not _sid:
                return self._send(400, {"error": "session required"})
            if _bad_session_id(_sid):
                return self._send(400, {"error": "bad session id"})
            from longrun.agent import editorctx as _ed
            return self._send(200, {"ok": True, "cleared": _ed.clear(_sid)})
        if path.startswith("/api/sessions/"):
            # JAG-537: the cascade lives in `delete_session` so the HTTP door and
            # `session.delete` share ONE implementation.
            res = delete_session(path[len("/api/sessions/"):])
            return self._send(res.pop("status", 200), res)
        return self._send(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        pass


def abort_session_processes(sid):
    """Hard-stop what a session is RUNNING: its shell child and its sandbox job.

    The abort flag alone is checked at the next loop iteration, so a `pytest` /
    `ssh` that never returns kept the turn alive for minutes after the operator
    pressed Stop (measured 2026-10-31, session A117: "stop requested" and still
    running at 9 min). Killing the processes makes the tool return, which lets the
    flag take effect. Never raises.
    """
    out = {}
    try:
        from longrun.tools import term as _term
        out["terminal"] = bool(_term.interrupt_session(sid))
    except Exception:  # noqa: BLE001
        out["terminal"] = False
    try:
        from longrun.tools import sandbox as _sb
        out["job"] = _sb.cancel_run(sid).get("cancelled", 0)
    except Exception:  # noqa: BLE001
        out["job"] = 0
    return out


def delete_session(sid):
    """Delete a session and EVERYTHING that only exists for it.

    JAG-537: this cascade used to live inline in `do_DELETE`; it is now a module
    function so the HTTP door (`DELETE /api/sessions/<sid>`) and the
    `session.delete` tool cannot drift apart. The caller maps
    the returned `status` onto its own transport.

    The cascade is the union of JAG-179 (graph / run metrics / edit journal),
    JAG-222 (abort the running turn, tombstone the id first), JAG-315 (persist
    tombstones), JAG-314 (an agent IS a session: release its designation, scrub its
    jobs and routines) and JAG-431r6 (drop the hidden per-session knowledge notebook).
    """
    sid = str(sid or "")
    if not valid_sid(sid):
        return {"ok": False, "status": 404, "error": "session not found"}
    from longrun.agent import architect as _arch_guard
    # One owner for the identity (`architect.ARCHITECT_SESSION_ID`), so a rename
    # cannot leave this guard pointing at a session that no longer exists.
    # 2026-11-28: the guard is `is_undeletable`, NOT `is_system_session` — the
    # Architect is undeletable by identity; any session may opt in with its own
    # `undeletable` flag.
    if _arch_guard.is_undeletable(sid):
        return {"ok": False, "status": 403,
                "error": "%s is a permanent system session and cannot be deleted" % sid}
    # 2026-12-13 (operator): a RESET of a chat must never delete another feature.
    # The Telegram channel is bound to this session while it is onboarded; a
    # delete would wipe the binding (bot identity + paired chats) and force a
    # full re-onboard. Drop the channel explicitly with `logout()` first.
    from longrun.core import telegram as _tg_bound
    if _tg_bound.is_bound(sid):
        return {"ok": False, "status": 409,
                "error": ("%s is bound to the live Telegram channel; logout the "
                          "channel first to delete it" % sid)}
    fpath = os.path.join(SESSIONS_DIR, sid + ".json")
    if not os.path.isfile(fpath):
        return {"ok": False, "status": 404, "error": "session not found"}
    push_abort(sid, "session_delete")
    abort_session_processes(sid)
    with deleted_lock:
        DELETED_SESSIONS.add(sid)
        persist_tombstones()
    removed = purge_session_artifacts(sid)
    forget_session_state(sid)
    try:
        # Only reachable once `is_bound` released the guard (the operator ran
        # `logout`): then deleting the Telegram session clears the binding, the
        # bot goes idle and onboarding is redone. While the channel is onboarded
        # the delete is refused above, so a reset cannot wipe the binding.
        from longrun.core import telegram as _tg
        if _tg.on_session_deleted(sid):
            removed.append("telegram:binding")
    except Exception:  # noqa: BLE001 — a channel cleanup must not break the delete
        pass
    try:
        from longrun.memory import knowledge as _kb
        _kb.purge_session(sid)
    except Exception:  # noqa: BLE001 — KB cleanup must not break the delete
        pass
    try:
        from longrun.agent import agents as agents_mod
        rel = agents_mod.REGISTRY.release(sid)
        if rel.get("released"):
            removed.append("agent:" + str(rel["released"]))
    except Exception:  # noqa: BLE001
        pass
    publish("session.deleted", session=sid, removed=removed)
    return {"ok": True, "status": 200, "deleted": sid, "removed": removed}


def _lan_ipv4s():
    """Best-effort non-loopback IPv4 addresses of this host (for phone access)."""
    ips = []
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))  # UDP connect picks the default-route IP, no packet sent
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
        finally:
            s.close()
    except Exception:  # noqa: BLE001 — LAN detection is best-effort
        pass
    return ips


def _tls_context():
    """A server TLS context with the version floor stated explicitly (JAG-1313).

    `ssl.PROTOCOL_TLS_SERVER` already defaults to TLS 1.2 on modern CPython, but the
    floor is set here so it cannot silently reopen on an older build (codeql
    py/insecure-protocol). Split out from `_start_tls` so the pin can assert it
    without a certificate on disk.
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _start_tls(args):
    """JAG-416: serve the SAME handler over HTTPS on a second port.

    Why: the browser only allows the microphone (Web Speech API / getUserMedia) on a
    SECURE CONTEXT (https or localhost). On a plain-HTTP LAN origin voice input can
    never work — so the server also listens over TLS, making voice "just work" for
    anyone who opens the https URL (they accept the self-signed cert once). Fully
    best-effort: any failure disables HTTPS and prints the reason.
    """
    cert = args.tls_cert or os.path.join(DATA_DIR, "tls", "cert.pem")
    key = args.tls_key or os.path.join(DATA_DIR, "tls", "key.pem")
    port = int(args.tls_port or (args.port + 1))
    try:
        if not (os.path.isfile(cert) and os.path.isfile(key)):
            os.makedirs(os.path.dirname(cert), exist_ok=True)
            sans = ",".join(["DNS:localhost", "IP:127.0.0.1"] +
                            ["IP:%s" % ip for ip in _lan_ipv4s()])
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                 "-keyout", key, "-out", cert, "-days", "3650", "-subj", "/CN=longrun",
                 "-addext", "subjectAltName=" + sans],
                check=True, capture_output=True)
        srv = ThreadingHTTPServer((args.host, port), Handler)
        ctx = _tls_context()
        ctx.load_cert_chain(cert, key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        srv.host, srv.port = args.host, port
    except Exception as e:  # noqa: BLE001 — voice stays disabled, nothing else breaks
        print("Longrun: HTTPS not started (%s: %s) — voice input stays blocked on plain HTTP."
              % (type(e).__name__, e), flush=True)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("Longrun: HTTPS (secure context — voice-ready) on https://%s:%d" % (args.host, port), flush=True)
    if args.host == "0.0.0.0":
        for ip in _lan_ipv4s():
            print("Voice-ready (accept the self-signed cert once): %s" %
                  boot_url(ip, port, args.token, scheme="https"), flush=True)
        if args.token and not sys.stdout.isatty():
            print("Longrun: append ?token=<LONGRUN_TOKEN from the service EnvironmentFile> to that URL",
                  flush=True)
    return srv


def main():
    global AUTH_TOKEN
    # JAG-492: a token set in `.env` (LONGRUN_TOKEN) is honoured without a flag,
    # so a fresh clone only has to edit the gitignored `.env`. The flag still wins.
    try:
        from longrun.model import providers as _providers
        _providers.load_env()
    except Exception:  # noqa: BLE001 — provider metadata is optional
        pass
    ap = argparse.ArgumentParser(description="Longrun harness server")
    ap.add_argument("--host", default="127.0.0.1",
                    help="bind host (0.0.0.0 to expose to Tailscale/mobile)")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--token", default=os.environ.get("LONGRUN_TOKEN") or None,
                    help="require Authorization: Bearer <token> (default: $LONGRUN_TOKEN)")
    ap.add_argument("--insecure-lan", action="store_true",
                    help="allow a non-loopback --host without a token "
                         "(operator accepts the open-LAN risk; default: refuse)")
    # JAG-416: an HTTPS listener makes the origin a SECURE CONTEXT so voice input
    # works; on by default (`config/tools.yaml` -> `limits: tls_enabled`).
    ap.add_argument("--tls", action="store_true", help="also serve HTTPS (secure context → voice)")
    ap.add_argument("--tls-cert", default=None, help="TLS cert path (self-signed generated if missing)")
    ap.add_argument("--tls-key", default=None, help="TLS key path")
    ap.add_argument("--tls-port", type=int, default=None, help="HTTPS port (default: --port + 1)")
    args = ap.parse_args()
    AUTH_TOKEN = args.token
    _sf_server.AUTH_TOKEN = args.token  # JAG-379: keep the re-exported copy in sync
    # Audit F1: a non-loopback bind without a token serves the API + tools
    # OPEN to the LAN (`check_auth` passes when no token is configured).
    # Refuse before binding; the operator either sets a token or passes
    # --insecure-lan to own the risk explicitly.
    if not lan_bind_allowed(args.host, AUTH_TOKEN,
                             args.insecure_lan
                             or os.environ.get("LONGRUN_INSECURE_LAN") == "1"):
        print("Longrun: REFUSING to bind %s without a token — the API and tools "
              "would be open to the LAN. Set --token / $LONGRUN_TOKEN, bind "
              "localhost, or pass --insecure-lan to accept the risk."
              % args.host, flush=True)
        raise SystemExit(2)
    ensure_dirs()
    try:
        from longrun.model import providers
        providers.load_env()
    except Exception:  # noqa: BLE001 — provider metadata is optional
        pass
    # JAG-123: CLAIM THE PORT FIRST, before any side effect. A second instance
    # (systemd auto-restart after a manual/orphan server already owns :8790) used
    # to run ensure_dirs + providers.warm + backfill_session_workspaces and
    # publish("service.start") — writing to events.db and rewriting every session
    # every RestartSec — and ONLY THEN failed to bind. That crash looped 15k+
    # times, flooding the event feed and contending on SQLite with the live
    # server (chat "si blocca"). Failing before any write makes a duplicate start
    # a silent, harmless no-op.
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as e:
        print("Longrun: cannot bind %s:%d (%s) — another instance is already "
              "serving. Exiting without side effects." % (args.host, args.port, e))
        raise SystemExit(3)
    server.host, server.port = args.host, args.port
    try:
        from longrun.model import providers
        providers.warm()  # JAG-72: fetch remote model windows off the request path
    except Exception:  # noqa: BLE001 — provider metadata is optional
        pass
    try:
        from longrun.agent import architect as _arch_boot
        # 2026-11-11: the retired session identity is renamed BEFORE any backfill
        # reads the data home (session file, agent registry key, graphs, events).
        _arch_boot.migrate_legacy_identity()
    except Exception:  # noqa: BLE001 — a migration bug must never stop the boot
        pass
    try:
        from longrun.agent import agents as _agents_boot
        # e7f1b410adab: an agent record for a session that no longer exists reserves a
        # number for a dead object (54 of them on 2026-11-07). The sweep goes
        # through `release()`, the same cascade a delete uses.
        _agents_boot.REGISTRY.reconcile()
    except Exception:  # noqa: BLE001 — the sweep is best-effort
        pass
    backfill_session_workspaces()  # JAG-117: every session gets a folder
    backfill_agents()              # EV-30: every session gets its A<n> identity record
    reconcile_agent_models()       # JAG-309: agent model == its session's model
    try:
        # 2026-11-15: every memory record needs a `mid` or no lifecycle action
        # (invalidate/supersede/restore/forget) can ever reach it. The pre-`mid`
        # v0.3 writer left 13 such records in the live `user_memories.md`.
        from longrun.memory import memory as _memory_boot
        _memory_boot.backfill_mids()
    except Exception:  # noqa: BLE001 — a repair bug must never stop the boot
        pass
    reconcile_orphan_turns()       # JAG-262: close turns killed by a hard restart
    try:
        # 2026-11-16: every owner closes its own orphans — sessions above, jobs
        # below, subjobs in their module — but `runs` had NO sweep: `Run.finish()`
        # was the only writer of the status, so a process killed mid-run left the
        # row `running` forever (measured: 182 rows, the oldest 2026-09-29, four of
        # them turns killed by that day's restarts). A run started by THIS boot is
        # newer than the cut and is never touched.
        from longrun.util import tracing as _tracing_boot
        _rr = _tracing_boot.reconcile_orphans(before=time.time())
        if _rr.get("closed"):
            publish("runs.reconciled", closed=_rr["closed"], ids=_rr["ids"][:20])
    except Exception:  # noqa: BLE001 — a boot sweep must never stop the boot
        pass
    try:
        # 2026-11-18 (round 92): the METRICS ledger has the same orphan. A turn
        # killed by a restart leaves `outcome: "running"` in data/runs/<key>.json
        # for ever — measured 19 rows, the oldest 45 days — and the harness record
        # and `self.info` read that outcome, so the operator saw phantom turns.
        from longrun.model import runmetrics as _rm_boot
        _mr = _rm_boot.reconcile_stale(before=time.time())
        if _mr.get("closed"):
            publish("runmetrics.reconciled", closed=_mr["closed"],
                    keys=_mr["keys"][:20])
    except Exception:  # noqa: BLE001 — a boot sweep must never stop the boot
        pass
    try:
        # 2026-12-14 (C): subagent records orphaned by a dead process. A child
        # still stepping when the process exits can never finish, so its
        # durable record would stay "running" forever and every later
        # collect() would serve a phantom in-flight answer (the JAG-533
        # shape). Boot owns the sweep: no live run exists yet, so any record
        # still "running" is by definition orphaned — flipped to
        # "interrupted" and answered honestly by collect() (D).
        from longrun.agent import subagent as _subagent_boot
        _sr = _subagent_boot.reconcile_orphans(before=time.time())
        if _sr.get("swept"):
            publish("subagents.reconciled", swept=_sr["swept"],
                    ids=_sr["interrupted"][:20])
    except Exception:  # noqa: BLE001 — a boot sweep must never stop the boot
        pass
    try:
        # 2026-12-17 (operator): every RESIDENT session is ensured at boot, from the
        # ONE `architect.RESIDENTS` table — the Architect, the Telegram twin and the
        # Janitor (autofix). Before this only the Architect was repaired at boot (and
        # telegram lazily on the first channel turn), so a resident's `system` /
        # `undeletable` / `allow_architect` flags could be missing until something
        # touched it. Idempotent; one bad resident never blocks the boot.
        from longrun.agent import architect as _residents_boot
        _residents_boot.ensure_resident_sessions()
    except Exception:  # noqa: BLE001 — a resident ensure must never block the boot
        pass
    try:
        # 2026-12-31 (operator): the Doc Keeper round — the owner of the
        # documentation revision. Its resident session is ensured with the other
        # residents just above; the ROUTINE is ensured here: idempotent, cadence
        # from `config/docs.yaml` (`doc_review.cron`), read back BY NAME so a
        # restart never duplicates it or re-targets an operator's edit.
        from longrun.orchestrate import doc_keeper as _doc_keeper_boot
        _doc_keeper_boot.ensure()
    except Exception:  # noqa: BLE001 — an optional resident round must never block the boot
        pass
    try:
        # 2026-11-28: arm the Telegram channel BEFORE the resume sweep. The channel
        # is the listener that forwards `telegram`'s events back to the chat; if a
        # resumed turn starts first, its output is emitted with nobody attached and
        # the Telegram side silently desyncs from the session (reported bug: after
        # `/restart` the turn continued in the session but not on Telegram). A no-op
        # when no token/onboarding is present; idempotent.
        from longrun.core import telegram as _telegram_boot
        _telegram_boot.start()
    except Exception:  # noqa: BLE001 — an optional channel must never block the boot
        pass
    try:
        # Gap P3: arm the proactive scheduler. Idempotent, config-gated
        # (scheduler.yaml enabled), and an optional subsystem: a failure
        # here must never block the boot.
        from longrun.core import scheduler as _scheduler_boot
        _scheduler_boot.start_scheduler()
    except Exception:  # noqa: BLE001 - an optional subsystem must never block the boot
        pass
    try:
        # 2026-11-15: the harness restart owns its ticket; Matrix no longer does.
        from longrun.core import restart as _restart_boot
        _restart_boot.resume_after_restart()
    except Exception:  # noqa: BLE001
        pass
    try:
        # 2026-12-16 (operator: "in all cases the runs shall survive restarts"):
        # the JOBS sweep runs BEFORE the session-level resume below. A job
        # interrupted by the restart is RE-ARMED and re-dispatched, and it owns
        # its workers' next turn — running this first lets it drop their stale
        # session checkpoint, so `inflight.recover()` cannot ALSO continue the
        # same work: one delivery per interruption, never two.
        from longrun.orchestrate import jobs as _jobs
        _jobs.JOBS.reconcile()
        # 2027-01-01: the retention sweep rides the same boot pass, like every
        # other store's (`prune_offload`, `prune_events`, `checkpoints.prune`) —
        # a job store that only ever grows is a leak, not a log. Bounded: it
        # reaps FINISHED jobs only (`orchestrate/job_retention`).
        from longrun.orchestrate import job_retention as _job_retention
        _job_retention.prune()
    except Exception:  # noqa: BLE001 — job reconcile is best-effort
        pass
    # 2026-11-10: a turn that was RUNNING when the process went away is resumed —
    # only when the stop looks like a restart (no marker = crash/kill, or a fresh
    # SIGTERM marker = systemctl restart). A deliberate stop is never resumed.
    try:
        from longrun.core import inflight as _inflight
        _rep = {}
        _rt = (registry.load_config() or {}).get("runtime") or {}
        _rep = _inflight.recover(
            window_secs=float(_rt.get("restart_resume_window_secs", 60) or 0),
            max_sessions=int(_rt.get("restart_resume_max", 10) or 0),
            zero_progress_max=int(_rt.get("restart_resume_zero_progress_max", 3) or 3))
        if _rep.get("running"):
            publish("service.resume", running=_rep.get("running"),
                    resumed=_rep.get("resumed"), skipped=_rep.get("skipped"),
                    stopped=bool(_rep.get("stopped")))
    except Exception:  # noqa: BLE001 — recovery must never block startup
        pass
    # 2027-01-01 (park mandate): the WAIT registry is process memory too — a turn
    # parked on `sessions.wait` is continued above, and its wait must resolve in
    # THIS process (and its completion watcher must be re-armed), or the continued
    # turn re-reads a message_id nobody knows and hangs forever.
    try:
        from longrun.util import delivery as _delivery
        _delivery.resume()
    except Exception:  # noqa: BLE001 — re-arming must never block startup
        pass
    # 2026-12-29: a subagent RUN that a restart PARKED is re-entered here — the
    # sweep above resumes the SESSION turn only, so a parked child was dropped
    # (three children of one session died that way). Bounded + fail-open.
    try:
        from longrun.agent import subagent as _sub
        _boot_ts = time.time()
        _cfg_max = (registry.load_config() or {}).get("runtime", {}).get("restart_resume_max", 3)
        def _on_parked_done(_r):
            if _r.get("resumed") or _r.get("skipped"):
                publish("subagent.resume_parked", resumed=_r.get("resumed"),
                        skipped=_r.get("skipped"))
        _ps = _sub.resume_parked(before=_boot_ts, background=True, on_done=_on_parked_done,
            max_n=(3 if _cfg_max is None else int(_cfg_max)))
        if _ps.get("resumed") or _ps.get("skipped"):
            publish("subagent.resume_parked", resumed=_ps.get("resumed"),
                    skipped=_ps.get("skipped"))
    except Exception:  # noqa: BLE001 — a sweep must never block startup
        pass
    try:
        # 2026-11-16 (operator: "i want runs survive restart — it's a tech spec
        # prerequisite"): the sweep above CLOSED the audit row of the instance that
        # died; where the harness actually continued the work, the run did not end —
        # it survived as the `[Harness restart]` turn. Record that, so the run list
        # can never read "stopped" for work that is running.
        from longrun.util import tracing as _tracing_resumed
        _res = _tracing_resumed.mark_resumed((_rep or {}).get("resumed") or [])
        if _res.get("marked"):
            publish("runs.resumed", marked=_res["marked"], ids=_res["ids"][:20])
    except Exception:  # noqa: BLE001 — a bookkeeping step must never block startup
        pass
    publish("service.start", host=args.host, port=args.port, router=ROUTER_BASE)
    try:
        events.start_event_pruning()  # JAG-300: keep the durable replay log bounded
    except Exception:  # noqa: BLE001 — pruning is best-effort
        pass
    try:
        # 2026-12-05: follow config files changed OUTSIDE this API (a hand edit, a
        # checkout, another agent) and announce them, so the WebUI can reload.
        events.start_config_watch()
    except Exception:  # noqa: BLE001 — the watcher is best-effort
        pass
    try:
        from longrun.plan import taskgraph as _tg_boot
        # 2026-11-15: a rename that left the graph's internal address behind split
        # ONE plan into two files — reads by session id served the frozen copy
        # while every write went to the alias, so the continuation loop saw "0
        # open steps" and a resumed turn stopped mid-work (measured 2026-11-14,
        # `architect`). Converge the pair BEFORE the orphan sweep, so the stale
        # duplicate is moved to the recoverable trash by its owner.
        _tg_boot.heal_split_graphs()
    except Exception:  # noqa: BLE001 — a heal must never stop the boot
        pass
    try:
        from longrun.plan import taskgraph as _tg_boot
        # 84e12b42c9ee: a graph is an artifact of an owner (session or run). Graphs whose
        # owner is gone are unreachable, so they must not pile up in data/ forever;
        # only files older than the grace window move, into the recoverable trash.
        _tg_boot.sweep_orphans()
    except Exception:  # noqa: BLE001 — the sweep is best-effort
        pass
    try:
        from longrun.memory import checkpoints as _ckpt_boot
        # 725f250ea9e0: the same rule for checkpoints. The index cap used to drop the entry
        # and KEEP the payload, so an older install carries unreachable `cp_*.json`
        # on disk (533 MB measured 2026-11-14). A payload with no manifest cannot be
        # restored by anything, so unlinking it loses nothing.
        _ckpt_boot.prune()
    except Exception:  # noqa: BLE001 — compaction is best-effort
        pass
    try:
        from longrun.memory import stores as _stores_boot
        # 725f250ea9e0: `data/offload/` holds one file per oversized tool observation and had
        # no bound at all (158 folders / 32 MB, 2026-11-14). Sweep once per boot; the
        # writer keeps the active session bounded between boots.
        _stores_boot.prune_offload()
    except Exception:  # noqa: BLE001 — the sweep is best-effort
        pass
    try:
        from longrun.memory import stores as _folders_boot
        # 725f250ea9e0: the per-session FOLDER stores whose owner is gone. Measured
        # 2026-11-14: 151 of 160 `sandbox` folders and 5 of 13 `attachments` folders
        # had no live session — the same unreachable-artifact rule as `sweep_orphans`
        # above, with the same grace window, moved to the recoverable trash.
        _folders_boot.sweep_session_folders()
    except Exception:  # noqa: BLE001 — the sweep is best-effort
        pass
    try:
        from longrun.memory import stores as _files_boot
        # 24c0503f2a78: the per-session FILE stores had no sweep — the FOLDERS (below) and
        # the graphs (above) did, but the thread ledger, the lossless log and the two
        # audit ledgers piled up. Measured 2026-12-01: 127 `threads/<sid>.json` had no
        # live session. Same unreachable-artifact rule + grace window; recoverable.
        _files_boot.sweep_session_files()
    except Exception:  # noqa: BLE001 — the sweep is best-effort
        pass
    try:
        from longrun.orchestrate import routines
        routines.start_scheduler()  # JAG-287 D: agents wake on a cadence
    except Exception:  # noqa: BLE001 — the heartbeat scheduler is optional
        pass
    # 2026-11-28: the Telegram channel is armed EARLIER, before the resume sweep
    # (see above) so it is attached before a resumed turn emits.
    # JAG-2.9: automatic background codebase indexing for the default workspace, so
    # the first `index` search of a session finds a WARM index instead of paying the
    # walk. Same incremental builder, just off the request path.
    try:
        from longrun.memory import autoidx as _autoidx
        from longrun.memory import rules as _rules
        _autoidx.start(_rules.get_workspace())
        # …and for every workspace the known sessions USE, not just the default:
        # a session-scoped workspace never got a worker, so its panel showed
        # "no watcher for this workspace" until a manual rebuild (2026-11-02).
        _autoidx.start_for_sessions()
    except Exception:  # noqa: BLE001 — indexing is best-effort
        pass
    try:
        # 2026-12-08 (boot-failure repair): the memory vector index used to be built at
        # IMPORT time (`memory.init()` at the end of the module), i.e. before the port
        # was even bound: a boot paid 12.9 s of sentence-transformers weight loading and
        # `GET /` answered at ~14 s, past the watchdog's 15 s grace — a HEALTHY commit
        # was rolled back. It is now warmed here, AFTER the port is serving, in a
        # daemon thread; nothing on the boot path waits for it.
        from longrun.memory import memory as _memory_warm
        _memory_warm.warm_async()
    except Exception:  # noqa: BLE001 — a warm-up must never stop the boot
        pass
    print("Longrun v%s on http://%s:%d  (router: %s)" % (
        VERSION, args.host, args.port, ROUTER_BASE), flush=True)
    if args.host == "0.0.0.0":
        for ip in _lan_ipv4s():
            print("Open on your phone: %s" % boot_url(ip, args.port, args.token),
                  flush=True)
        if args.token and not sys.stdout.isatty():
            print("Longrun: append ?token=<LONGRUN_TOKEN from the service EnvironmentFile> to that URL",
                  flush=True)
    # JAG-416: optionally bring up HTTPS (secure context → voice input works).
    # 2026-11-05: the default is `config/tools.yaml` -> `limits: tls_enabled`
    # (its env override is resolved inside context_limits.limitb).
    if args.tls or ctx_limits.limitb("tls_enabled"):
        _start_tls(args)

    # 2026-11-10: SIGTERM must run a CLEAN exit so the stop marker is written
    # (core/inflight.py). Without a handler the default action kills the process
    # immediately, the marker is missing, and the next boot would read a deliberate
    # `systemctl stop` as a crash and resume work the operator wanted stopped.
    #
    # 2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE"):
    # the clean exit now DRAINS. The handler asks every live turn to park at its
    # next step boundary, refuses new turns (503), and waits for the in-flight
    # set to empty before the process is allowed to die. A parked turn
    # continues on boot with its state intact.
    # 2026-12-14 (operator: "a restart killing the running agent shall not
    # occur … for any type of restart from anywhere"): the wait is IDLE-FIRST
    # (the old 60 s bound exited mid-step with the resume unable to continue
    # it) — parked turns leave the in-flight set at their next step boundary.
    # 2026-12-15 (reliability): the wait has a true overall deadline — the same
    # value restart owns (`restart.shutdown_budget_secs`, the STOP budget, not the
    # 1800 s idle wait) — past which the process exits anyway, ledger-naming the
    # still-live turns (boot resume continues them); a wedged turn never blocks it forever.
    def _on_stop(signum, _frame):
        try:
            from longrun.core import inflight as _inflight
            from longrun.core import restart as _restart
            from longrun.core import shutdown as _shutdown
            _inflight.note_stop("signal:%d" % signum)
            _shutdown.request()
            # 2026-12-15 (reliability): the overall deadline is the one
            # restart owns (never a literal here); past it the process exits
            # anyway — resume continues the (here named) live turns.
            _t0 = time.monotonic()
            _budget = _restart.shutdown_budget_secs()  # 2026-12-26: STOP bound
            while not _shutdown.wait_idle(timeout=5.0):
                if time.monotonic() - _t0 >= _budget:
                    _restart.ledger(
                        "harness.restart_deadline_exceeded", signal="SIGTERM",
                        live=_restart.live_turn_ids(),
                        waited_secs=round(time.monotonic() - _t0, 1))
                    break
        finally:
            raise SystemExit(0)

    for _sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(_sig, _on_stop)
        except (ValueError, OSError):  # not the main thread — keep the default
            pass
    try:
        # RSI.md §5 (operator, 2026-12-03: *"the HARNESS must fix itself"*): after a
        # rolled-back evolution the RESTORED harness starts the repair by itself — one
        # bounded, visible turn. A no-op when there is no failure record or the switch
        # is off; a failure here must never block the boot.
        from longrun.core import self_repair as _self_repair
        _self_repair.start_async()
    except Exception:  # noqa: BLE001
        pass
    try:
        # 2026-12-08 (operator: "this shall never happen again"): the watchdog
        # only sees `GET /` 200, so a WebUI-only breakage (dead ES imports, page
        # blank, server healthy) needs its own DETECT-ONLY watch. No reset, no
        # restart — it records `<state>/webui_failed.json` and the per-turn
        # notice tells the Architect exactly which import broke. A failure here
        # must never block the boot.
        from longrun.core import webui_guard as _webui_guard
        _webui_guard.start_async()
    except Exception:  # noqa: BLE001
        pass
    _boot_diagnostics_background(server.server_address[0])
    try:
        server.serve_forever()
    finally:
        try:
            from longrun.core import inflight as _inflight
            _inflight.note_stop("exit")
        except Exception:  # noqa: BLE001 — shutdown must never fail
            pass
        # 9b44f31c1854 (C-002): stop the background LOOPS cooperatively and join them,
        # bounded, BEFORE the interpreter tears daemons down. In-flight agent TURNS
        # are not stopped here — the durable reconcile on the next boot owns them.
        try:
            from longrun.core import shutdown as _shutdown
            _shutdown.run_all(timeout=5.0)
        except Exception:  # noqa: BLE001 — shutdown must never fail
            pass
