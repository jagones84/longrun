"""Telegram channel — the long-poll listener that makes a DM a Longrun turn.

This is the runtime half of the channel: `__init__.py` is the facade, `client.py`
owns the Bot API, `binding.py` owns the persisted state and `slash.py` owns the
`/` interpretation. Here live the moving parts:

  * `start()` / `stop()` — one daemon thread that long-polls `getUpdates`. Changed
    to polling from TELEGRAM's side, never ours: no public URL, no TLS, no port
    (the DGX sits behind Tailscale), and `deleteWebhook` at boot so a webhook can
    never answer a poll with HTTP 409.
  * the trigger — an authorised message calls `httpapi.start_session_turn`, the
    SAME starter the WebUI route uses, so the bound session `telegram` gets the
    identical transcript, tool cards, events and approvals. Nothing about a turn is
    re-implemented here.
  * the relay — a `core.events` listener forwards this session's `chat.delta`
    ("answer" channel) into a Telegram message it throttles-edits, finalises on
    `chat.done`, and turns each `approval.request` into an inline ✅/❌ keyboard.
    The listener is enqueue-only: one relay worker drains the bounded queue, so
    Telegram latency never blocks the publish thread.
  * the pairing gate (OpenClaw-style) — an unknown chat gets a short code, which
    the operator approves; only approved chats drive the agent.

The turn queue is a strict per-channel FIFO (`_pending` + `_pump`): turns are
serialised on the bound session anyway, so one live reply exists at a time and a
delta can never land in the wrong message.
"""
from __future__ import annotations

import collections
import html
import logging
import mimetypes
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.request

from longrun.core.telegram import binding, client, slash
# The pure render layer lives in `render.py`; imported under the names this file has
# always used, so the surface's call sites read unchanged and the shared rules keep
# ONE home (a cap is passed in — the shell owns the config, the core stays pure).
from longrun.core.telegram.render import (  # noqa: F401 — every name is used below
    esc as _esc, safe as _safe, demote_links as _demote_links, md_html as _md_html,
    cap_body as _cap_body, clean_output as _clean_output, tool_hint as _tool_hint,
    tool_body as _tool_body, strip_tags as _strip_tags, chunks as _chunks,
    html_chunks as _html_chunks, split_body as _split_body,
    tool_row as _tool_row, harness_row as _harness_row, thought_row as _thought_row,
    run_label as _run_label, run_html as _run_html, turn_header as _turn_header,
    tally_text as _tally_text, dur_label as _dur_label, tool_class as _tool_class,
    note_row as _note_row, turn_foot as _turn_foot,
    goal_verdict_html as _goal_verdict_html, sources_html as _sources_html,
)

log = logging.getLogger(__name__)

_LOCK = threading.RLock()
_thread: "threading.Thread | None" = None
_client: "client.BotClient | None" = None
_stop = threading.Event()
_state = {"running": False, "last_error": "", "bot": {}, "last_update": 0.0,
          "started": 0.0, "updates": 0, "turns": 0}

#: The single in-flight reply (deltas belong to it) and the FIFO feeding it.
_live: dict = {"obj": None}
_pending: "collections.deque" = collections.deque()
_pump_lock = threading.Lock()

#: The relay queue: `_on_event` (called on the publish thread) ONLY enqueues
#: here; ONE relay worker drains it and owns every Bot API call. The queue is
#: BOUNDED (`_RELAY_MAX`): a wedged worker must back-pressure the relay, never
#: grow memory without limit behind a slow network. `chat.delta` events
#: coalesce into the tail entry (same session + channel), so a delta burst
#: while a send is in flight is one render, not hundreds of queued edits —
#: the accumulated text and the 800ms throttle are unchanged, only the
#: redundant renders are skipped.
_RELAY_MAX = 512
_relay_items: "collections.deque" = collections.deque()
_relay_cond = threading.Condition()
_relay_thread: "threading.Thread | None" = None
_relay_stop = threading.Event()
_relay_inflight = 0
_relay_dropped = 0

_MAX_DESC = 240


# ------------------------------------------------------------------- config --
def _ctx():
    from longrun.model import context_limits
    return context_limits


def _poll_timeout():
    return int(_ctx().telegram("poll_timeout_secs"))


def _edit_throttle():
    return max(0.05, _ctx().telegram("edit_throttle_ms") / 1000.0)


def _max_chars():
    return max(200, _ctx().telegram("max_message_chars"))


def _typing_secs():
    return max(1, _ctx().telegram("typing_heartbeat_secs"))


def _think_preview():
    return max(120, _ctx().telegram("think_preview_chars"))


def _verbose_preview():
    return max(80, _ctx().telegram("verbose_preview_chars"))


def _token():
    return (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()


# ------------------------------------------------------------------- status ---
def status():
    """The channel's live state for the WebUI / diagnostics / CLI (never raises)."""
    doc = binding.load()
    with _LOCK:
        st = dict(_state)
        bot = dict(st.get("bot") or {})
        running = bool(st.get("running"))
    return {
        "ok": True,
        "session": binding.SESSION_ID,
        "enabled": bool(doc.get("enabled")),
        "mode": doc.get("mode") or "pairing",
        "token_set": bool(_token()),
        "running": running,
        "bot": bot or (doc.get("bot") or {}),
        "paired": len(doc.get("paired") or []),
        "pending": len(doc.get("pending") or {}),
        "last_update": st.get("last_update") or 0.0,
        "started": st.get("started") or 0.0,
        "updates": st.get("updates") or 0,
        "turns": st.get("turns") or 0,
        "last_error": st.get("last_error") or "",
    }


def commands():
    """The native `/` menu for `setMyCommands` / the Settings panel (from slash.py)."""
    out = []
    seen = set()
    for entry in slash.catalogue():
        cid = str(entry.get("id") or "").lower()
        # Telegram command names: 1-32 chars, [a-z0-9_], start with a letter.
        if not cid or not cid[0].isalpha() or cid in seen:
            continue
        if not all(ch.isalnum() or ch == "_" for ch in cid) or len(cid) > 32:
            continue
        seen.add(cid)
        desc = (entry.get("hint") or entry.get("title") or cid).strip()
        out.append({"command": cid, "description": desc[:_MAX_DESC] or cid})
    # Telegram-ONLY verbs are not in the shared catalogue (the WebUI has no such
    # panes), so the native `/` menu would otherwise hide them. Add them here —
    # one list, still no second catalogue.
    for cid, desc in _tg_only_docs():
        if cid not in seen:
            seen.add(cid)
            out.append({"command": cid, "description": desc[:_MAX_DESC]})
    return out


#: The Telegram-only verbs and the one-line description the native menu shows.
_TG_ONLY_DOCS = (
    ("think", "toggle: show the model's live thinking"),
    ("reason", "toggle: append the chain-of-thought to the answer"),
    ("verbose", "toggle: relay tool calls, results and harness messages"),
    ("voice", "toggle: send each answer as a spoken voice note"),
    ("stop", "abort the running turn"),
    ("help", "list the commands and the current toggles"),
    ("todo", "list this chat's todos — status and justifications"),
    ("git", "source control: status · log · repos · diff <path>"),
)


def _tg_only_docs():
    return _TG_ONLY_DOCS


# ------------------------------------------------------------- lifecycle ------
def start():
    """Arm the channel when a token is configured (idempotent).

    A FRESH install needs ONE gesture — set `TELEGRAM_BOT_TOKEN` (Settings ▸ Keys or
    `.env`) — and the channel arms itself on the next boot: a token present with NO
    binding file yet IS the operator's intent, so it is onboarded automatically
    (session created; the poller fills the bot identity). A binding file that EXISTS
    with `enabled:false` is respected instead — that is a deliberate logout, or a
    deleted session that must be re-onboarded — so the token alone never re-arms it.
    """
    with _LOCK:
        if _thread is not None and _thread.is_alive():
            return {"ok": True, "running": True, "already": True}
    if not _token():
        return {"ok": True, "running": False, "disabled": True,
                "reason": "TELEGRAM_BOT_TOKEN is not set"}
    doc = binding.load()
    if not binding.exists():
        doc["enabled"] = True
        binding.save(doc)
        _ensure_session()
    elif not doc.get("enabled"):
        return {"ok": True, "running": False, "disabled": True,
                "reason": "channel is off — reconnect it (Settings ▸ Channels)"}
    return _spawn(_token())


def notify_operator(text):
    """Send one plain-text line to the operator's active Telegram chat.

    The public proactive-send surface (gap P3): until now every send lived
    inside a turn relay, so background work (the scheduler) had nowhere
    legitimate to deliver. Stateless: uses the live poll client when the
    channel is running, else a short-lived client built from the token.
    Returns False — never raises — when telegram is not configured, nobody
    is paired, or the send fails; the caller records a logged delivery.
    """
    try:
        token = _token()
        if not token:
            return False
        chat_id = binding.active_chat(binding.load())
        if not chat_id:
            return False
        cli = _client or client.BotClient(token, timeout=30)
        res = cli.send_message(chat_id, str(text))
        return bool(res) and not (isinstance(res, dict) and res.get("error"))
    except Exception:  # noqa: BLE001 - a notify must never cost the caller
        return False


def _ensure_session():
    """Make sure the bound Longrun session exists (best effort)."""
    try:
        from longrun.agent import architect as _arch
        _arch.ensure_telegram_session()
    except Exception:  # noqa: BLE001 — created lazily on the first turn too
        pass


def _spawn(token):
    global _thread, _client
    with _LOCK:
        if _thread is not None and _thread.is_alive():
            return {"ok": True, "running": True, "already": True}
        _stop.clear()
        _client = client.BotClient(token, timeout=_poll_timeout() + client.LONGPOLL_SLACK + 5)
        _state["last_error"] = ""
        _thread = threading.Thread(target=_loop, name="tg-poll", daemon=True)
        _thread.start()
        threading.Thread(target=_typing_loop, name="tg-typing", daemon=True).start()
    _attach_listener()
    return {"ok": True, "running": True}


def _typing_loop():
    """Keep the "typing…" action alive for as long as a turn is in flight.

    Telegram's typing action lasts ~5 s, so a single `sendChatAction` at turn
    start vanishes on a long turn and the chat looks dead. This pulses it while
    `_live["obj"]` exists — the SAME object that owns the reply — so the typing
    indicator and the running symbol are driven by one fact, never two.
    """
    while not _stop.is_set():
        live = _live.get("obj")
        if live is not None and _client is not None:
            try:
                _client.send_chat_action(live.chat_id, "typing")
            except Exception:  # noqa: BLE001 — a heartbeat is best-effort
                pass
        if _stop.wait(_typing_secs()):
            break


def stop():
    """Stop the long-poll thread and detach the relay (idempotent, never raises).

    The joins share ONE 5s budget — `shutdown.run_all`'s. The poll thread may
    be parked in a `getUpdates` long-poll (up to `poll_timeout_secs`) and the
    relay worker in a slow send; neither may hold shutdown hostage for tens of
    seconds (the old poll_timeout+5 join did exactly that).
    """
    _stop.set()
    _relay_stop.set()
    deadline = time.monotonic() + 5.0
    with _LOCK:
        t = _thread
        rt = _relay_thread
    if t is not None and t.is_alive():
        try:
            t.join(timeout=max(0.0, deadline - time.monotonic()))
        except Exception:  # noqa: BLE001
            pass
    if rt is not None and rt.is_alive():
        try:
            rt.join(timeout=max(0.0, deadline - time.monotonic()))
        except Exception:  # noqa: BLE001
            pass
    _detach_listener()
    with _LOCK:
        _state["running"] = False
    _pending.clear()
    with _relay_cond:
        _relay_items.clear()
    _live["obj"] = None
    return {"ok": True, "running": False}


def reconnect():
    """Re-read the environment and (re)arm the channel — token change, re-arm.

    Same contract as `start()`: a first run (no binding file) onboards from the
    token; an existing `enabled:false` binding is respected.
    """
    stop()
    return start()


def logout():
    """Forget the bot + pairing and stop: the channel needs re-onboarding."""
    stop()
    binding.reset()
    with _LOCK:
        _state["bot"] = {}
    return {"ok": True, "running": False, "logged_out": True}


# ------------------------------------------------------------- onboarding -----
def setup(token, owner_chat_id=None):
    """Onboarding: validate the token with `getMe`, persist it, create the session.

    The token is written to the repo `.env` through `model.keys.set_key` — the SAME
    path as every other key, so it is settable from Settings ▸ Keys and visible to
    diagnostics — and also exported in-process so a running channel picks it up.
    """
    token = str(token or "").strip()
    if not token:
        return {"ok": False, "error": "token required"}
    probe = client.BotClient(token, timeout=30.0)
    try:
        me = probe.get_me()
    except Exception as exc:  # noqa: BLE001 — the operator sees WHY it was refused
        return {"ok": False, "error": "getMe failed: %s" % exc}
    if not isinstance(me, dict) or not me.get("id"):
        return {"ok": False, "error": "getMe returned no bot identity"}
    try:
        from longrun.model import keys as _keys
        res = _keys.set_key("TELEGRAM_BOT_TOKEN", token)
        if isinstance(res, dict) and res.get("error"):
            return {"ok": False, "error": "could not save token: %s" % res["error"]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "could not save token: %s" % exc}
    os.environ["TELEGRAM_BOT_TOKEN"] = token
    _ensure_session()
    doc = binding.load()
    doc["enabled"] = True
    doc["bot"] = {"id": me.get("id"), "username": me.get("username") or "",
                  "first_name": me.get("first_name") or ""}
    if owner_chat_id is not None:
        binding.upsert_paired(doc, owner_chat_id, title="owner")
    binding.save(doc)
    out = reconnect()
    return {"ok": True, "bot": doc["bot"], "session": binding.SESSION_ID,
            "running": bool(out.get("running"))}


def pair(code):
    """Approve a pending pairing code: authorise that chat to drive the agent."""
    doc = binding.load()
    rec = binding.take_pending(doc, code)
    binding.save(doc)   # persist the purge even when the code is unknown/expired
    if not rec:
        return {"ok": False, "error": "unknown or expired pairing code"}
    binding.upsert_paired(doc, rec.get("chat_id"), user_id=rec.get("user_id"),
                          username=rec.get("username") or "")
    binding.save(doc)
    try:
        _notify(rec.get("chat_id"),
                "✅ Paired with Longrun. Send a message to talk to the agent; "
                "type / to see the commands.")
    except Exception:  # noqa: BLE001 — telling the user is best-effort
        pass
    return {"ok": True, "chat_id": rec.get("chat_id")}


def unpair(chat_id=None):
    """Revoke one chat (or every chat) — the bot stops answering it."""
    doc = binding.load()
    binding.remove_paired(doc, chat_id)
    binding.save(doc)
    return {"ok": True, "paired": len(doc.get("paired") or [])}


def on_session_deleted(sid):
    """Hook from the session delete: clear the binding ⇒ the channel must re-onboard."""
    if str(sid or "").strip() != binding.SESSION_ID:
        return False
    try:
        stop()
    except Exception:  # noqa: BLE001
        pass
    binding.reset()
    with _LOCK:
        _state["bot"] = {}
    return True


# ---------------------------------------------------------------- poll loop ---
def _loop():
    cli = _client
    with _LOCK:
        _state["running"] = True
        _state["started"] = time.time()
    try:
        me = cli.get_me()
        if isinstance(me, dict):
            with _LOCK:
                _state["bot"] = {"id": me.get("id"),
                                 "username": me.get("username") or "",
                                 "first_name": me.get("first_name") or ""}
    except Exception as exc:  # noqa: BLE001 — reported, the loop still tries updates
        with _LOCK:
            _state["last_error"] = "getMe: %s" % str(exc)[:200]
    try:
        cli.delete_webhook()   # polling and webhook are mutually exclusive (Telegram 409)
    except Exception:  # noqa: BLE001 — best effort; getUpdates reports the rest
        pass
    _publish_commands(cli)

    doc = binding.load()
    last = doc.get("last_update_id") or 0
    offset = int(last) + 1 if last else None
    while not _stop.is_set():
        try:
            updates = cli.get_updates(offset=offset, timeout=_poll_timeout(),
                                      allowed_updates=_ctx().telegram_list("allowed_updates"))
        except Exception as exc:  # noqa: BLE001 — a dead poll backs off, never dies
            with _LOCK:
                _state["last_error"] = str(exc)[:200]
            if _stop.wait(3.0):
                break
            continue
        # 2026-11-28: the first batch is handled NORMALLY. It used to be dropped to
        # skip a pre-onboarding backlog, but that also threw away a real message sent
        # right after start (the operator DMs, nothing happens, "it's broken"). A DM
        # from an unknown chat simply gets the pairing prompt, so nothing is lost.
        for update in updates or []:
            uid = update.get("update_id")
            try:
                _handle_update(update)
            except Exception as exc:  # noqa: BLE001 — one bad update must not stop the loop
                with _LOCK:
                    _state["last_error"] = "handle: %s" % str(exc)[:200]
            if isinstance(uid, int):
                offset = uid + 1
                _persist_offset(uid)
            with _LOCK:
                _state["last_update"] = time.time()
                _state["updates"] += 1
    with _LOCK:
        _state["running"] = False


def _persist_offset(uid):
    try:
        doc = binding.load()
        doc["last_update_id"] = int(uid)
        binding.save(doc)
    except Exception:  # noqa: BLE001 — losing a cursor only replays one update
        pass


def _publish_commands(cli):
    cmds = commands()
    if not cmds:
        return
    try:
        cli.set_my_commands(cmds)
    except Exception:  # noqa: BLE001 — the menu is a nicety, not a gate
        pass


# ---------------------------------------------------------------- updates -----
def _handle_update(update):
    cq = update.get("callback_query")
    if cq:
        return _handle_callback(cq)
    msg = update.get("message") or update.get("edited_message")
    if not isinstance(msg, dict):
        return
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return
    doc = binding.load()
    if not binding.is_paired(doc, chat_id):
        return _pairing_prompt(doc, msg, chat_id)
    # Remember the last chat that talked: it is where a turn the channel did NOT
    # start (restart continuation, job, dispatch) will be shown, so Telegram stays
    # in sync with the bound session.
    binding.set_active_chat(doc, chat_id)
    binding.save(doc)
    text = msg.get("text") or msg.get("caption") or ""
    # 2026-11-28: a reply to OUR ForceReply prompt answers THAT question — a search
    # keyword, or the request for a skill/plugin to activate — never a fresh turn.
    reply = msg.get("reply_to_message") or {}
    rid = reply.get("message_id") if isinstance(reply, dict) else None
    with _prompts_lock:
        pend = _prompts.get(chat_id)
    if pend and rid is not None and str(rid) == str(pend.get("mid")) and text.strip():
        with _prompts_lock:
            _prompts.pop(chat_id, None)
        return _answer_prompt(chat_id, pend, text.strip(), msg.get("message_id"))
    # 2026-12-08 (operator: "if I send an audio, image, or video from Telegram to
    # you, you do nothing"): `text`/`caption` is ALL this used to read, so a photo
    # or a voice note WITHOUT a caption fell through the `return` below and the
    # operator's media vanished silently. Media is now ingested first and the turn
    # is started from what it produced (the transcript, the caption, or both).
    if _media_of(msg):
        _spawn_worker(lambda: _ingest_media(chat_id, msg, text))
        return
    if not text.strip():
        return
    _dispatch(chat_id, text, msg.get("message_id"))


def _pairing_prompt(doc, msg, chat_id):
    if doc.get("mode") != "pairing":
        _notify(chat_id, "This bot is not accepting new users.")
        return
    frm = msg.get("from") or {}
    ttl = _ctx().telegram("pair_code_ttl_secs")
    # Reuse a LIVE code for THIS chat: several messages before the operator approves
    # must yield ONE code, not one per message (which would print a new code each time).
    now = time.time()
    code = None
    for cand, rec in (doc.get("pending") or {}).items():
        if (str((rec or {}).get("chat_id")) == str(chat_id)
                and now - float((rec or {}).get("ts") or 0) <= float(ttl)):
            code = cand
            break
    if code is None:
        code = binding.new_code(doc, chat_id, user_id=frm.get("id"),
                                username=frm.get("username") or "", ttl=ttl)
    binding.save(doc)
    _notify(chat_id,
            "Pairing required.\nYour code: %s\n\nApprove it in Longrun — Settings ▸ "
            "Channels ▸ Approve, or `python3 forge.py telegram pair %s`. It expires "
            "in %d minutes." % (code, code, max(1, int(ttl) // 60)))
    try:
        from longrun.core import events as _events
        _events.publish("telegram.pair", session=binding.SESSION_ID, code=code,
                        chat_id=chat_id, username=frm.get("username") or "")
    except Exception:  # noqa: BLE001 — surfacing the code is best-effort
        pass


def _handle_callback(cq):
    cq_id = cq.get("id")
    data = str(cq.get("data") or "")
    chat = (cq.get("message") or {}).get("chat") or {}
    chat_id = chat.get("id")
    doc = binding.load()
    if not binding.is_paired(doc, chat_id):
        _answer_callback(cq_id, "Not authorised.")
        return
    binding.set_active_chat(doc, chat_id)
    binding.save(doc)
    if data.startswith("mdl:"):
        mid = (cq.get("message") or {}).get("message_id")
        _answer_callback(cq_id, "")
        _handle_model_callback(chat_id, mid, data)
        return
    if data.startswith("skl:"):
        mid = (cq.get("message") or {}).get("message_id")
        _answer_callback(cq_id, "")
        _handle_skill_callback(chat_id, mid, data)
        return
    if data.startswith("plg:"):
        mid = (cq.get("message") or {}).get("message_id")
        _answer_callback(cq_id, "")
        _handle_plugin_callback(chat_id, mid, data)
        return
    if not (data.startswith("ap:") or data.startswith("dn:")):
        _answer_callback(cq_id, "")
        return
    aid = data[3:]
    approve = data.startswith("ap:")
    rec = None
    try:
        from longrun.tools import approvals as _ap
        rec = _ap.decide(aid, "approve" if approve else "deny", by="telegram")
    except Exception:  # noqa: BLE001
        rec = None
    if not rec:
        _answer_callback(cq_id, "Unknown or already decided.")
        return
    _answer_callback(cq_id, "Approved" if approve else "Denied")
    # replace the keyboard with the outcome so a second tap cannot re-decide
    mid = (cq.get("message") or {}).get("message_id")
    if mid:
        try:
            _client.edit_message_text(
                chat_id, mid,
                "%s %s" % ("✅ approved" if approve else "❌ denied", aid),
                keyboard=[])
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- dispatch ----
#: Commands that exist ONLY in Telegram (they change what the CHANNEL shows, never
#: the Longrun session), so they are handled here and never reach the shared
#: catalogue or a model turn. `/models`, `/plan`, `/status`, … stay in the ONE
#: catalogue (`core.slash.BUILTINS`) exactly like the WebUI.
TG_ONLY = ("think", "reason", "verbose", "help", "stop", "todo", "git")


def _rest(text):
    """The argument text after a leading `/token` (trimmed edges)."""
    head = str(text or "").lstrip()
    _, _, rest = head[1:].partition(" ")
    return rest.strip()


def _dispatch(chat_id, text, msg_id):
    token = slash.token_of(text)
    if token in TG_ONLY:
        _spawn_worker(lambda: _handle_tg_only(chat_id, token, _rest(text)))
        return
    plan = slash.interpret(text)
    kind = plan.get("kind")
    if kind == "ui":
        action = str(plan.get("action") or "")
        if action == "models":
            # `/models` opens the provider ▸ model keyboard, not a prose reply.
            _spawn_worker(lambda: _show_providers(chat_id))
            return
        if action == "skills":
            # 2026-11-28: `/skills [keyword]` opens the SEARCHABLE skill keyboard
            # (the WebUI's Skills picker twin), not a prose list.
            _kw = plan.get("message") or ""
            _spawn_worker(lambda: _show_skills(chat_id, _kw))
            return
        if action == "plugins":
            _spawn_worker(lambda: _show_plugins(chat_id))
            return
        _spawn_worker(lambda: _reply(chat_id, _run_ui(action, plan.get("message"))))
        return
    if kind == "doc":
        _spawn_worker(lambda: _reply(chat_id, _run_doc(plan.get("doc"), plan.get("message"))))
        return
    _enqueue(chat_id, plan.get("message") or text, plan.get("mode") or "", msg_id)


def _spawn_worker(fn):
    threading.Thread(target=fn, name="tg-work", daemon=True).start()


# ------------------------------------------------------ incoming media ------
#: Telegram keys that carry a FILE, and the last-resort extension for each. A
#: photo is not one file but an ARRAY of resized copies (ascending size), so it is
#: handled separately below; every other key is a single file object.
_MEDIA_KEYS = ("photo", "voice", "audio", "video", "video_note", "document",
               "animation", "sticker")
#: The Bot API refuses a `getFile` download above 20 MB; checking the DECLARED
#: size first means the refusal happens before a socket is opened.
_MEDIA_MAX_BYTES = 20 * 1024 * 1024


def _media_of(msg):
    """The media descriptors in `msg` as `{file_id, kind, name, mime, duration}`.

    Telegram sends at most ONE of these keys per message, but extracting them in
    one place is what lets `_handle_update` ask 'is there media?' with a single
    call instead of growing an `if` per kind. A photo contributes its LARGEST
    copy (`val[-1]`), never the 90px thumbnail.
    """
    out = []
    for key in _MEDIA_KEYS:
        val = msg.get(key)
        if not val:
            continue
        if key == "photo":
            if isinstance(val, list) and val:
                best = val[-1] if isinstance(val[-1], dict) else {}
                if best.get("file_id"):
                    out.append({"file_id": best["file_id"], "kind": "photo",
                                "name": "photo-%s.jpg" % (
                                    best.get("file_unique_id") or "tg"),
                                "mime": "image/jpeg"})
            continue
        if not isinstance(val, dict) or not val.get("file_id"):
            continue
        mime = str(val.get("mime_type") or "")
        name = str(val.get("file_name") or "")
        if not name:
            ext = (mimetypes.guess_extension(mime) if mime else "") or ""
            if not ext:
                ext = {"voice": ".oga", "video_note": ".mp4",
                       "photo": ".jpg"}.get(key, ".bin")
            name = "%s-%s%s" % (key, val.get("file_unique_id") or "tg", ext)
        out.append({"file_id": val["file_id"], "kind": key, "name": name,
                    "mime": mime, "duration": val.get("duration")})
    return out


def _store_media(desc):
    """Download ONE Telegram file and persist it EXACTLY like the composer does.

    The persistence is NOT re-implemented: `api_v02.attach_save` is the single
    owner of `DATA_DIR/attachments/<session>/` (filename sanitising, timestamp
    dedupe, the indexable/visual verdict), so a Telegram upload and a WebUI upload
    land in the same folder under the same rules — one truth, no second copy.
    """
    from longrun.core import api_v02
    try:
        info = _client.get_file(desc["file_id"])
    except Exception as e:  # noqa: BLE001 — one bad file must not kill the turn
        return {"error": "getFile: %s" % str(e)[:160]}
    declared = int(info.get("file_size") or 0)
    if declared > _MEDIA_MAX_BYTES:
        return {"error": "file too large (%d > %d bytes)"
                         % (declared, _MEDIA_MAX_BYTES)}
    try:
        blob = _client.download_file(info["file_path"])
    except Exception as e:  # noqa: BLE001
        return {"error": "download: %s" % str(e)[:160]}
    res = api_v02.attach_save(blob, name=desc["name"], session=binding.SESSION_ID)
    if not res.get("ok"):
        return {"error": res.get("error") or "could not persist the attachment"}
    return res


def _transcribe(path):
    """Speech -> text through the SAME `voice_stt` the /api/voice/stt route uses.

    whisper reads WAV and a Telegram voice note is OGG/Opus, so the conversion
    happens here with the `ffmpeg` the voice feature already requires. A missing
    ffmpeg or a dead model degrades to 'no transcript' — never to 'no message'.
    """
    from longrun.util import voice
    try:
        with tempfile.TemporaryDirectory() as td:
            wav = os.path.join(td, "in.wav")
            proc = subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", path,
                 "-ar", "16000", "-ac", "1", wav],
                capture_output=True, text=True, timeout=120)
            if proc.returncode != 0 or not os.path.isfile(wav):
                return {"error": (proc.stderr or "ffmpeg failed").strip()[:200]}
            return voice.voice_stt(wav)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


def _attachment_preamble(paths):
    """The SAME block the composer builds — a second shape would be a second truth.

    `httpapi` reads it for the Context panel (`^The user attached the following`,
    then `^- file: <abs path>`) and `agent._extract_image_paths` (JAG-417) reads
    the SAME lines to attach real pixels to a vision model. Reproducing the format
    verbatim is what makes an image actually reach the model; inventing a nicer
    one here would silently disable both.
    """
    if not paths:
        return ""
    return ("The user attached the following \u2014 read/consider them FIRST:\n"
            + "\n".join("- file: " + p for p in paths))


def _is_audio(desc):
    """Does this attachment carry SPEECH worth transcribing? (a video does not)."""
    if desc["kind"] in ("voice", "video_note", "audio"):
        return True
    return str(desc.get("mime") or "").startswith("audio/")


def _ingest_media(chat_id, msg, caption):
    """Store every attachment on `msg`, transcribe the speech, start ONE turn.

    Runs on a worker thread (`_spawn_worker`): a download plus a whisper pass costs
    seconds and the long-poll loop must keep polling. Whatever happens, the turn
    is started — an attachment nobody could read still becomes a harness note, so
    the operator is told instead of being met with silence.
    """
    descs = _media_of(msg)
    paths, transcripts, errors = [], [], []
    for d in descs:
        stored = _store_media(d)
        if stored.get("error"):
            errors.append("%s: %s" % (d["kind"], stored["error"]))
            continue
        paths.append(stored["path"])
        if _is_audio(d):
            tr = _transcribe(stored["path"])
            text = str(tr.get("text") or "").strip()
            if text:
                transcripts.append(text)
            else:
                errors.append("%s: no transcript (%s)"
                              % (d["kind"], tr.get("error") or "silent"))
    parts = []
    if transcripts:
        parts.append("\n".join(transcripts))
    if caption.strip():
        parts.append(caption.strip())
    if errors:
        parts.append("[harness] %d attachment(s) could not be read: %s"
                     % (len(errors), "; ".join(errors)))
    body = "\n\n".join(parts).strip()
    pre = _attachment_preamble(paths)
    message = (body + "\n\n" + pre).strip() if pre else body
    if not message:
        message = ("[harness] %d attachment(s) arrived but none could be read: %s"
                   % (len(descs), "; ".join(errors) or "unknown"))
    _dispatch(chat_id, message, msg.get("message_id"))


# ---------------------------------------------------- Telegram-only commands --
def _onoff(value):
    return "ON" if value else "OFF"


def _parse_bool(arg, default):
    """True/False from `on|off|1|0|…`; anything else keeps `default` (a toggle)."""
    a = str(arg or "").strip().lower()
    if a in ("on", "1", "true", "yes", "enable", "enabled"):
        return True
    if a in ("off", "0", "false", "no", "disable", "disabled"):
        return False
    return bool(default)


def _handle_tg_only(chat_id, token, arg):
    """`/think` `/reason` `/verbose` `/help` `/stop` — Telegram-ONLY, no turn.

    The three toggles change what the CHANNEL relays; they never touch the
    Longrun session (the operator asked for that explicitly). `/stop` aborts the
    in-flight turn through the SAME steering flag the WebUI Stop uses.
    """
    if token == "stop":
        try:
            from longrun.util import steering
            steering.push_abort(binding.SESSION_ID, "telegram_stop")
            _notify(chat_id, "⏹ stop requested — the turn will end at the next step.")
        except Exception as exc:  # noqa: BLE001
            _notify(chat_id, "⚠️ /stop failed: %s" % exc)
        return
    if token == "help":
        _reply(chat_id, _help_text(), parse_mode="HTML")
        return
    if token == "todo":
        # 2026-11-28: EVERY current todo (open + closed) with its status and
        # justification, rendered as a readable Telegram card (icons, bold ids and
        # collapsible evidence) instead of the prompt's dense block.
        _reply(chat_id, _fmt_todos(binding.SESSION_ID), parse_mode="HTML")
        return
    if token == "git":
        # 2026-11-29 (operator: *"su telegram la parte git source control come la
        # visualizzo?"*): the Source Control panel as text. Answers from the panel's
        # OWN backend (`api_v02.git_*` → `repogit`), so there is no second git reader
        # and no token round trip — the reply is the same data the inspector shows.
        _tg_git(chat_id, arg)
        return
    doc = binding.load()
    current = binding.prefs(doc)
    value = _parse_bool(arg, not current.get(token))
    binding.set_pref(doc, token, value)
    binding.save(doc)
    label = {"think": "💭 thinking", "reason": "🧠 reasoning",
             "verbose": "🔎 verbose", "voice": "🔊 voice replies"}.get(token, token)
    text = "%s is now %s." % (label, _onoff(value))
    # 2026-11-28 (operator: "il reason slash non mostra in telegram il thought!!!
    # con menu di chiusura espansione"): switching `/reason` ON shows the LAST
    # chain-of-thought at once, in a collapsible block — the operator sees the
    # feature work instead of a bare "on" and having to wait a turn.
    if token == "reason" and value:
        last = _last_reasoning()
        if last:
            text += "\n\n" + _quote_html("🧠 last reasoning", last,
                                         cap=_reasoning_cap())
        else:
            text += "\n<i>no reasoning stored yet — it will appear with the next answer</i>"
    _reply(chat_id, text, parse_mode="HTML")


def _tg_ago(iso):
    """A short relative age for a commit card ("3h ago"); the raw date on failure."""
    try:
        from datetime import datetime, timezone
        t = datetime.fromisoformat(str(iso or "").replace("Z", "+00:00"))
        s = max(0, int((datetime.now(timezone.utc) - t.astimezone(timezone.utc)).total_seconds()))
    except Exception:  # noqa: BLE001 — a date must never break the reply
        return str(iso or "")[:16].replace("T", " ")
    if s >= 86400:
        return "%dd ago" % (s // 86400)
    if s >= 3600:
        return "%dh ago" % (s // 3600)
    if s >= 60:
        return "%dm ago" % (s // 60)
    return "just now"


def _tg_git(chat_id, arg):
    """`/git [status|log [n]|repos|diff <path>]` — the Source Control panel as text.

    Reads the SAME backend the inspector does (`api_v02.git_repos/status/log/diff` →
    `repogit`), scoped to the bound Telegram session's workspace, so the phone sees the
    checkout the agent is actually working in. Read-only on purpose: stage/commit/push
    stay in the panel (one place takes write decisions).
    """
    from longrun.core import api_v02 as A
    sid = binding.SESSION_ID
    words = str(arg or "").split(None, 1)
    verb = (words[0].strip().lower() if words else "")
    rest = words[1].strip() if len(words) > 1 else ""
    try:
        repos = A.git_repos({"session": sid}) or {}
        rows = repos.get("repos") or []
        ws = str(repos.get("workspace") or "")
        if not rows:
            _reply(chat_id, "📂 no git repository in this workspace:\n<code>%s</code>"
                   % html.escape(ws or "?"), parse_mode="HTML")
            return
        primary = rows[0]
        repo = str(primary.get("path") or "")
        name = html.escape(str(primary.get("name") or os.path.basename(repo) or repo))

        if verb in ("repos", "repo"):
            out = ["📚 <b>Repositories</b> <i>%d</i>" % len(rows)]
            for r in rows[:12]:
                c = r.get("counts") or {}
                n = sum(int(c.get(k) or 0) for k in
                        ("staged", "unstaged", "untracked", "conflicted"))
                tail = (" · %d change(s)" % n) if n else " · clean"
                out.append("• <b>%s</b>%s — <code>%s</code>%s%s%s" % (
                    html.escape(str(r.get("name") or "")),
                    "" if r.get("nested") else " <i>(workspace)</i>",
                    html.escape(str(r.get("branch") or "?")),
                    (" · ↑%d" % r["ahead"]) if r.get("ahead") else "",
                    (" · ↓%d" % r["behind"]) if r.get("behind") else "", tail))
            _reply(chat_id, "\n".join(out), parse_mode="HTML")
            return

        if verb == "log":
            n = int(rest) if rest.isdigit() else 10
            d = A.git_log({"session": sid, "repo": repo,
                           "limit": str(max(1, min(30, n)))}) or {}
            cs = d.get("commits") or []
            if not cs:
                _reply(chat_id, "no commits in <code>%s</code>" % name, parse_mode="HTML")
                return
            out = ["🧾 <b>Last %d commit(s)</b> · <code>%s</code>" % (len(cs), name)]
            for c in cs:
                out.append("<code>%s</code> %s\n<i>%s · %s</i>" % (
                    html.escape(str(c.get("short") or "")),
                    html.escape(str(c.get("subject") or "")),
                    html.escape(str(c.get("author") or "")),
                    html.escape(_tg_ago(c.get("date")))))
            _reply(chat_id, "\n".join(out), parse_mode="HTML")
            return

        if verb == "diff":
            if not rest:
                st = A.git_status({"session": sid, "repo": repo}) or {}
                names = []
                for grp in ("staged", "unstaged", "untracked", "conflicted"):
                    for f in (st.get(grp) or []):
                        names.append("• <code>%s</code> +%s −%s" % (
                            html.escape(str(f.get("path") or "")),
                            f.get("add", 0), f.get("del", 0)))
                if not names:
                    _reply(chat_id, "✅ working tree clean in <code>%s</code>" % name,
                           parse_mode="HTML")
                    return
                body = "\n".join(names[:30]) + ("\n⋯ %d more" % (len(names) - 30)
                                                if len(names) > 30 else "")
                _reply(chat_id, "🪵 <b>Changed files</b> · <code>%s</code>\n%s\n\n"
                       "<i>/git diff &lt;path&gt; reads one</i>" % (name, body),
                       parse_mode="HTML")
                return
            d = A.git_diff({"session": sid, "repo": repo, "path": rest}) or {}
            if not d.get("ok"):
                _reply(chat_id, "⚠️ %s" % html.escape(str(d.get("error") or "diff failed")))
                return
            out = ["🪵 <b>%s</b> · +%s −%s" % (html.escape(rest), d.get("add", 0),
                                               d.get("del", 0))]
            shown = 0
            for r in (d.get("rows") or []):
                if shown >= 24:
                    out.append("<i>⋯ rows cut — open the diff in the WebUI</i>")
                    break
                t = r.get("t")
                if t == "skip":
                    out.append("<i>⋯ %d unchanged</i>" % int(r.get("n") or 0))
                    shown += 1
                    continue
                left = str(r.get("l") or "").strip()
                right = str(r.get("r") or "").strip()
                if t == "add":
                    line = "+ " + right
                elif t == "del":
                    line = "− " + left
                elif t == "chg":
                    line = "~ " + left[:60] + ((" → " + right[:60]) if right else "")
                else:
                    continue
                out.append("<pre>%s</pre>" % html.escape(line[:160]))
                shown += 1
            _reply(chat_id, "\n".join(out), parse_mode="HTML")
            return

        # default: status of the primary checkout (the inspector's own card)
        st = A.git_status({"session": sid, "repo": repo}) or {}
        c = st.get("counts") or {}
        head = "🌿 <b>%s</b> · <code>%s</code>" % (name, html.escape(str(st.get("branch") or "?")))
        meta = []
        if st.get("upstream"):
            meta.append("upstream <code>%s</code>" % html.escape(str(st["upstream"])))
        if st.get("ahead"):
            meta.append("↑%d to push" % st["ahead"])
        if st.get("behind"):
            meta.append("↓%d to pull" % st["behind"])
        counts = " · ".join("%d %s" % (int(c.get(k) or 0), lbl) for k, lbl in
                            (("staged", "staged"), ("unstaged", "unstaged"),
                             ("untracked", "untracked"), ("conflicted", "conflicted"))
                            if int(c.get(k) or 0))
        out = [head]
        if meta:
            out.append("<i>%s</i>" % " · ".join(meta))
        out.append(("<b>%s</b>" % counts) if counts else "✅ clean")
        files = []
        for grp in ("staged", "unstaged", "untracked", "conflicted"):
            for f in (st.get(grp) or []):
                files.append("• <code>%s</code> +%s −%s" % (
                    html.escape(str(f.get("path") or "")), f.get("add", 0), f.get("del", 0)))
        if files:
            out.extend(files[:12])
            if len(files) > 12:
                out.append("⋯ %d more" % (len(files) - 12))
        if len(rows) > 1:
            out.append("<i>%d repositories in this workspace · /git repos</i>" % len(rows))
        out.append("<i>/git log · /git diff &lt;path&gt;</i>")
        _reply(chat_id, "\n".join(out), parse_mode="HTML")
    except Exception as exc:  # noqa: BLE001 — a git hiccup is one chat message
        _reply(chat_id, "⚠️ /git failed: %s" % html.escape(str(exc)))


def _help_text():
    """`/help` — the command list as a readable card (grouped, one block per kind)."""
    ids = [str(e.get("id")) for e in slash.catalogue()]
    shared = " · ".join("/" + i for i in ids)
    p = binding.prefs(binding.load())
    return ("📖 <b>Commands</b> <i>(same as the Longrun chat)</i>\n"
            "%s\n\n"
            "<b>Telegram-only</b>\n"
            "/think %s — show the model's live thinking\n"
            "/reason %s — append the chain-of-thought\n"
            "/verbose %s — relay tool calls and harness messages\n"
            "/stop — abort the running turn\n"
            "/todo — this chat's todos (status + justification)\n"
            "/git [status|log [n]|repos|diff &lt;path&gt;] — Source Control as text\n"
            "/help — this card\n\n"
            "<b>Menus</b>\n"
            "/skills [keyword] — browse/search the skills, then ▶️ use one\n"
            "/plugins — browse the installed plugins\n"
            "/models — choose a provider ▸ model"
            % (shared, _onoff(p["think"]), _onoff(p["reason"]), _onoff(p["verbose"])))


# ------------------------------------------------------ /models (provider ▸) --
def _page_size():
    return max(1, _ctx().telegram("models_page_size"))


def _catalog():
    """The SAME provider/model catalogue the WebUI picker reads (one backend)."""
    from longrun.core import httpapi
    try:
        return httpapi.providers_catalog() or {}
    except Exception:  # noqa: BLE001 — a catalogue hiccup is a chat message
        return {"providers": [], "error": "catalogue unavailable"}


def _providers():
    return [p for p in (_catalog().get("providers") or []) if p.get("id")]


def _current_model():
    try:
        from longrun.memory import stores
        return str((stores.load_session(binding.SESSION_ID) or {}).get("model") or "")
    except Exception:  # noqa: BLE001
        return ""


def _kb(rows):
    return rows or None


def _show_providers(chat_id, page=0, message_id=None):
    """Send (or re-render) the provider keyboard of `/models`."""
    provs = _providers()
    size = _page_size()
    page = max(0, int(page or 0))
    total_pages = max(1, (len(provs) + size - 1) // size)
    page = min(page, total_pages - 1)
    start = page * size
    rows = []
    for i in range(start, min(start + size, len(provs))):
        p = provs[i]
        n = len(p.get("models") or [])
        mark = " · local" if p.get("local") else ""
        if not p.get("configured"):
            mark += " · no key"
        elif p.get("reachable") is False:
            mark += " · unreachable"
        rows.append([{"text": "%s%s (%d)" % (p.get("name") or p["id"], mark, n),
                      "callback_data": "mdl:models:%d:0" % i}])
    nav = []
    if page > 0:
        nav.append({"text": "‹ prev", "callback_data": "mdl:prov:%d" % (page - 1)})
    if total_pages > 1:
        nav.append({"text": "%d/%d" % (page + 1, total_pages), "callback_data": "mdl:prov:%d" % page})
    if page < total_pages - 1:
        nav.append({"text": "next ›", "callback_data": "mdl:prov:%d" % (page + 1)})
    if nav:
        rows.append(nav)
    cur = _current_model() or "(default)"
    text = ("🧩 <b>Choose a provider</b>\ncurrent model: <code>%s</code>"
            % html.escape(cur))
    _send_or_edit(chat_id, message_id, text, _kb(rows))


def _show_models(chat_id, message_id, prov_index, page=0):
    """Re-render one provider's model list on the SAME message (Back + pages)."""
    provs = _providers()
    prov_index = int(prov_index)
    if prov_index < 0 or prov_index >= len(provs):
        return _show_providers(chat_id, 0, message_id)
    p = provs[prov_index]
    models = p.get("models") or []
    size = _page_size()
    page = max(0, int(page or 0))
    total_pages = max(1, (len(models) + size - 1) // size)
    page = min(page, total_pages - 1)
    start = page * size
    cur = _current_model()
    rows = []
    for j in range(start, min(start + size, len(models))):
        m = models[j]
        label = str(m.get("id") or "")
        if m.get("loaded"):
            label = "● " + label
        if m.get("ref") == cur:
            label = "✓ " + label
        rows.append([{"text": label[:60],
                      "callback_data": "mdl:pick:%d:%d" % (prov_index, j)}])
    nav = []
    if page > 0:
        nav.append({"text": "‹", "callback_data": "mdl:models:%d:%d" % (prov_index, page - 1)})
    if total_pages > 1:
        nav.append({"text": "%d/%d" % (page + 1, total_pages),
                    "callback_data": "mdl:models:%d:%d" % (prov_index, page)})
    if page < total_pages - 1:
        nav.append({"text": "›", "callback_data": "mdl:models:%d:%d" % (prov_index, page + 1)})
    if nav:
        rows.append(nav)
    rows.append([{"text": "« providers", "callback_data": "mdl:prov:0"}])
    text = ("🧩 <b>%s</b> — choose a model\ncurrent model: <code>%s</code>"
            % (html.escape(p.get("name") or p["id"]), html.escape(cur or "(default)")))
    _send_or_edit(chat_id, message_id, text, _kb(rows))


def _pick_model(chat_id, message_id, prov_index, model_index):
    """Set the per-session model through the ONE writer (`set_session_model`)."""
    provs = _providers()
    prov_index = int(prov_index)
    if prov_index < 0 or prov_index >= len(provs):
        return _show_providers(chat_id, 0, message_id)
    models = provs[prov_index].get("models") or []
    model_index = int(model_index)
    if model_index < 0 or model_index >= len(models):
        return _show_models(chat_id, message_id, prov_index, 0)
    ref = str(models[model_index].get("ref") or "")
    try:
        from longrun.memory import stores
        stores.set_session_model(binding.SESSION_ID, ref)
    except Exception as exc:  # noqa: BLE001
        return _send_or_edit(chat_id, message_id,
                             "⚠️ could not set the model: %s" % html.escape(str(exc)), None)
    _send_or_edit(chat_id, message_id,
                  "✅ model set to <code>%s</code> for this chat." % html.escape(ref),
                  None)


def _handle_model_callback(chat_id, message_id, data):
    """Route one `mdl:` callback — parse only, delegate to the renderers."""
    parts = str(data or "").split(":")
    try:
        if len(parts) >= 3 and parts[1] == "prov":
            _show_providers(chat_id, int(parts[2]), message_id)
        elif len(parts) >= 4 and parts[1] == "models":
            _show_models(chat_id, message_id, int(parts[2]), int(parts[3]))
        elif len(parts) >= 4 and parts[1] == "pick":
            _pick_model(chat_id, message_id, int(parts[2]), int(parts[3]))
    except (ValueError, IndexError):
        pass


def _send_or_edit(chat_id, message_id, text, keyboard):
    """Send a formatted message, or edit `message_id` in place when there is one."""
    try:
        if message_id is None:
            _client.send_message(chat_id, text, keyboard=keyboard, parse_mode="HTML")
        else:
            _client.edit_message_text(chat_id, message_id, text, keyboard=keyboard,
                                      parse_mode="HTML")
    except Exception:  # noqa: BLE001 — a menu that fails must not kill the channel
        pass


# ---------------------------------------------------- /skills + /plugins -----
# 2026-11-28 (operator: "su telegram slash skills non fa nulla … dovrebbe aprire
# un menu con skills con ricerca by keyword che le filtra dal menu, proprio come
# per la sessione Longrun WebUI"). These are the SERVER-SIDE twins of the WebUI's
# `openSkillMenu`/`openPluginMenu`: the same data (`memory.skills.list_skills`,
# `slash.plugins`) rendered as an inline keyboard. Telegram keyboards carry no text
# box, so the keyword search is a ForceReply: tap 🔎 Search (or send `/skills <kw>`),
# type the keyword, and the SAME list is re-rendered filtered. A tap on a skill (or a
# plugin member) sends a second ForceReply asking for the request, and the reply runs
# `/<skill> <request>` (or `/plugin:<name> <request>`) as a REAL turn — the skill is
# ACTIVATED in the chat context by `agent.apply_skill_slash`, never just described.
_prompts: dict = {}                       # chat_id -> {"mid", "kind", "skill", "plugin"}
_prompts_lock = threading.RLock()


def _ask(chat_id, text, placeholder, kind, skill="", plugin=""):
    """Send a ForceReply prompt and REMEMBER it, so the very next reply from this chat
    answers THIS question instead of starting an agent turn (a reply carries
    `reply_to_message`, which is how the poller tells an answer from a fresh message)."""
    if _client is None:
        return None
    mid = None
    try:
        sent = _client.send_message(
            chat_id, text, parse_mode="HTML",
            reply_markup={"force_reply": True, "selective": True,
                          "input_field_placeholder": str(placeholder)[:64]})
        mid = (sent or {}).get("message_id")
    except Exception:  # noqa: BLE001 — a prompt must never kill the channel
        return None
    if mid is not None:
        with _prompts_lock:
            _prompts[chat_id] = {"mid": mid, "kind": kind, "skill": skill,
                                 "plugin": plugin}
    return mid


def _answer_prompt(chat_id, pend, text, msg_id):
    """Execute the answer to a ForceReply prompt (search, or skill/plugin activation)."""
    kind = str(pend.get("kind") or "")
    if kind == "skills-search":
        return _spawn_worker(lambda: _show_skills(chat_id, text))
    if kind == "plugins-search":
        return _spawn_worker(lambda: _show_plugins(chat_id, kw=text))
    if kind == "skill-use":
        return _enqueue(chat_id, "/%s %s" % (pend.get("skill") or "", text), "", msg_id)
    if kind == "plugin-use":
        return _enqueue(chat_id, "/plugin:%s %s" % (pend.get("plugin") or "", text),
                        "", msg_id)
    return None


def _skills_page_size():
    return max(1, _ctx().telegram("skills_page_size"))


def _all_skills():
    """The SAME skill list the WebUI's Skills panel reads (the `/api/skills` source)."""
    from longrun.memory import skills as _sk
    try:
        return _sk.list_skills() or []
    except Exception:  # noqa: BLE001 — a menu must render
        return []


def _filter_skills(items, kw):
    """Case-insensitive keyword match over name/title/category/description.

    Several words are an AND (`pdf monster` matches a skill whose haystack holds both),
    so a multi-word search narrows instead of failing.
    """
    words = [w for w in str(kw or "").lower().split() if w]
    if not words:
        return list(items)
    out = []
    for s in items:
        hay = " ".join(str(s.get(k) or "") for k in
                       ("name", "title", "category", "description")).lower()
        if all(w in hay for w in words):
            out.append(s)
    return out


def _nav_row(page, total_pages, prefix, kw=""):
    """A ‹ / p/total / › row for a paginated keyboard (`prefix` = `skl:p`/`plg:p`)."""
    nav = []
    if page > 0:
        nav.append({"text": "‹", "callback_data": "%s:%d:%s" % (prefix, page - 1, kw)})
    if total_pages > 1:
        nav.append({"text": "%d/%d" % (page + 1, total_pages),
                    "callback_data": "%s:%d:%s" % (prefix, page, kw)})
    if page < total_pages - 1:
        nav.append({"text": "›", "callback_data": "%s:%d:%s" % (prefix, page + 1, kw)})
    return [nav] if nav else []


def _show_skills(chat_id, kw="", page=0, message_id=None):
    """`/skills [keyword]` — the searchable skill menu (see the section comment)."""
    every = _all_skills()
    if not every:
        return _send_or_edit(chat_id, message_id,
                             "🧩 <b>Skills</b> — none installed.", None)
    items = _filter_skills(every, kw)
    kw_s = str(kw or "")[:40]
    size = _skills_page_size()
    total = max(1, (len(items) + size - 1) // size)
    page = max(0, min(int(page or 0), total - 1))
    rows = []
    start = page * size
    for i in range(start, min(start + size, len(items))):
        name = str(items[i].get("name") or "?")
        rows.append([{"text": (name if len(name) <= 48 else name[:47] + "…"),
                      "callback_data": "skl:s:%d:%s" % (i, kw_s)}])
    rows += _nav_row(page, total, "skl:p", kw_s)
    # The 🔎 button is the SEARCH door: it replies ForceReply, so the operator types a
    # keyword and the SAME menu re-renders filtered (Telegram keyboards have no box).
    rows.append([{"text": "🔎 Search", "callback_data": "skl:q:"}])
    head = "🧩 <b>Skills</b> — %d shown of %d" % (len(items), len(every))
    if kw_s.strip():
        head += " · filter <code>%s</code>" % html.escape(kw_s.strip())
    else:
        head += (" — tap 🔎 Search or send <code>/skills &lt;keyword&gt;</code>")
    head += "\nTap a skill to see it and USE it."
    if not items:
        head += "\n\nNo skill matches — try another keyword."
    _send_or_edit(chat_id, message_id, head, _kb(rows))


def _show_one_skill(chat_id, message_id, idx, kw):
    """One skill's card + the ▶️ Use button that ACTIVATES it in a real turn."""
    items = _filter_skills(_all_skills(), kw)
    if idx < 0 or idx >= len(items):
        return _show_skills(chat_id, kw, 0, message_id)
    s = items[idx]
    name = str(s.get("name") or "")
    text = ("🧩 <b>%s</b>\n<code>%s</code>\n%s\n\ncategory: <code>%s</code>\n\n"
            "▶️ Use it: I will ask for your request, then run it in this chat with "
            "the skill activated."
            % (html.escape(str(s.get("title") or name)), html.escape(name),
               html.escape(str(s.get("description") or "(no description)")),
               html.escape(str(s.get("category") or "-"))))
    kw_s = str(kw or "")[:40]
    keyboard = [[{"text": "▶️ Use in this chat",
                  "callback_data": "skl:u:%d:%s" % (idx, kw_s)}],
                [{"text": "‹ back to list", "callback_data": "skl:p:0:%s" % kw_s}]]
    _send_or_edit(chat_id, message_id, text, keyboard)


def _handle_skill_callback(chat_id, message_id, data):
    """Route one `skl:` callback — parse only, delegate to the renderers."""
    parts = str(data or "").split(":", 3)
    sub = parts[1] if len(parts) > 1 else ""
    arg, kw = (parts[2] if len(parts) > 2 else "0"), (parts[3] if len(parts) > 3 else "")
    if sub == "q":
        return _ask(chat_id, "🔎 Send a keyword to filter the skills — e.g. "
                             "<code>pdf</code>, <code>diagram</code>, <code>android</code>.",
                    "keyword", "skills-search")
    try:
        n = int(arg)
    except ValueError:
        n = -1
    if sub == "s":
        return _show_one_skill(chat_id, message_id, n, kw)
    if sub == "u":
        items = _filter_skills(_all_skills(), kw)
        if 0 <= n < len(items):
            name = str(items[n].get("name") or "")
            return _ask(chat_id, "▶️ Send your request for <b>%s</b> — I will run it in "
                                 "this chat with that skill activated." % html.escape(name),
                        "your request", "skill-use", skill=name)
        return _show_skills(chat_id, kw, 0, message_id)
    return _show_skills(chat_id, kw, max(0, n), message_id)


def _plugins_safe():
    """The installed plugin bundles, or [] — the SAME reader the WebUI's menu uses."""
    from longrun.core import slash as _slash
    try:
        return _slash.plugins() or []
    except Exception:  # noqa: BLE001 — a menu must render
        return []


def _filter_plugins(plugins, kw):
    """AND of keywords over name/title/description (the skill filter's twin)."""
    words = [w for w in str(kw or "").lower().split() if w]
    if not words:
        return list(plugins)
    out = []
    for p in plugins:
        hay = " ".join(str(p.get(k) or "") for k in
                       ("name", "title", "description")).lower()
        if all(w in hay for w in words):
            out.append(p)
    return out


def _cb(data):
    """`(ns, sub, a, b, kw, _)` from a callback token, padded so `:` never breaks it."""
    p = str(data or "").split(":", 5)
    return (p + [""] * 6)[:6]


def _show_plugins(chat_id, page=0, message_id=None, kw=""):
    """`/plugins` — the installed plugin bundles as a searchable keyboard."""
    every = _plugins_safe()
    if not every:
        return _send_or_edit(chat_id, message_id,
                             "🧩 <b>Plugins</b> — none installed. Install one from "
                             "Longrun ▸ Marketplace ▸ Plugins.", None)
    items = _filter_plugins(every, kw)
    kw_s = str(kw or "")[:40]
    size = _page_size()
    total = max(1, (len(items) + size - 1) // size)
    page = max(0, min(int(page or 0), total - 1))
    rows = []
    start = page * size
    for i in range(start, min(start + size, len(items))):
        p = items[i]
        label = str(p.get("name") or "?")
        rows.append([{"text": "%s (%d)" % (label[:44], len(p.get("members") or [])),
                      "callback_data": "plg:s:%d:%s" % (i, kw_s)}])
    rows += _nav_row(page, total, "plg:p", kw_s)
    rows.append([{"text": "🔎 Search", "callback_data": "plg:q:"}])
    head = "🧩 <b>Plugins</b> — %d shown of %d" % (len(items), len(every))
    if kw_s.strip():
        head += " · filter <code>%s</code>" % html.escape(kw_s.strip())
    head += "\nTap one to see its members and USE it."
    if not items:
        head += "\n\nNo plugin matches — try another keyword."
    _send_or_edit(chat_id, message_id, head, _kb(rows))


def _show_one_plugin(chat_id, message_id, idx, kw):
    """One plugin's manifest + ▶️ Use + a ▶️ button per member skill."""
    items = _filter_plugins(_plugins_safe(), kw)
    if idx < 0 or idx >= len(items):
        return _show_plugins(chat_id, 0, message_id, kw)
    p = items[idx]
    from longrun.core import slash as _slash
    try:
        block = _slash.plugin_block(str(p.get("name") or "")) or ""
    except Exception:  # noqa: BLE001
        block = ""
    if not block:
        block = str(p.get("state_line") or p.get("description") or "")
    text = ("🧩 <b>%s</b>\n%s"
            % (html.escape(str(p.get("title") or p.get("name") or "")),
               html.escape(block[:3000])))
    kw_s = str(kw or "")[:40]
    keyboard = [[{"text": "▶️ Use this plugin",
                  "callback_data": "plg:u:%d:%s" % (idx, kw_s)}]]
    for j, m in enumerate(p.get("members") or []):
        if str(m.get("kind") or "") == "skill":
            keyboard.append([{"text": "▶️ skill: %s" % str(m.get("name") or "")[:36],
                              "callback_data": "plg:m:%d:%d:%s" % (idx, j, kw_s)}])
    keyboard.append([{"text": "‹ back", "callback_data": "plg:p:0:%s" % kw_s}])
    _send_or_edit(chat_id, message_id, text, keyboard)


def _handle_plugin_callback(chat_id, message_id, data):
    """Route one `plg:` callback — parse only, delegate to the renderers."""
    _ns, sub, a, b, kw, _ = _cb(data)
    items = _filter_plugins(_plugins_safe(), kw)
    try:
        n = int(a)
    except ValueError:
        n = -1
    if sub == "q":
        return _ask(chat_id, "🔎 Send a keyword to filter the plugins.",
                    "keyword", "plugins-search")
    if sub == "m":                       # a member SKILL of this plugin -> activate it
        try:
            mi = int(b)
        except ValueError:
            mi = -1
        members = items[n].get("members") if 0 <= n < len(items) else None
        if members and 0 <= mi < len(members) \
                and str(members[mi].get("kind") or "") == "skill":
            name = str(members[mi].get("name") or "")
            return _ask(chat_id, "▶️ Send your request for <b>%s</b> — I will run it "
                                 "with that skill activated." % html.escape(name),
                        "your request", "skill-use", skill=name)
        return _show_plugins(chat_id, 0, message_id, kw)
    if sub == "u":                       # activate the WHOLE plugin
        if 0 <= n < len(items):
            name = str(items[n].get("name") or "")
            return _ask(chat_id, "▶️ Send your request for plugin <b>%s</b> — I will "
                                 "run it with the whole plugin activated."
                        % html.escape(name), "your request", "plugin-use", plugin=name)
        return _show_plugins(chat_id, 0, message_id, kw)
    if sub == "s":
        return _show_one_plugin(chat_id, message_id, n, kw)
    return _show_plugins(chat_id, max(0, n), message_id, kw)


# ------------------------------------------------------- UI / doc commands ----
def _run_ui(action, message=""):
    """/compact /status /reset /new /unlock /context /restart — the SAME backends
    the WebUI composer calls, executed on the bound session."""
    action = str(action or "").lower()
    sid = binding.SESSION_ID
    try:
        if action == "compact":
            from longrun.core import httpapi
            res = httpapi.compact_session(sid, origin="manual") or {}
            if res.get("error"):
                return "⚠️ compact: %s" % res["error"]
            if res.get("aborted"):
                return "⏹ compaction aborted — context unchanged."
            # 2026-11-28: the numbered marker is published on `context.compact` and
            # relayed by `_on_event`, so returning "" here gives ONE message, not two.
            # No marker (nothing was compacted) still gets an honest one-liner.
            return "" if res.get("marker") else "🗜 nothing to compact in this chat."
        if action == "reset":
            from longrun.memory import stores
            stores.clear_session(sid)
            return "♻️ this chat has been reset (the same session and workspace stay)."
        if action == "new":
            return ("This bot is bound to the single Longrun session "
                    "<code>%s</code>, so there is no second chat to open here. "
                    "Use /reset to clear THIS one." % _esc(sid))
        if action == "context":
            from longrun.core import httpapi
            return _fmt_context(httpapi.context_status(sid, None) or {})
        if action == "status":
            return _fmt_status(sid)
        if action == "restart":
            from longrun.core import restart
            # A human pressed it: the same-build guard is about AGENT restarts that
            # could load nothing, not about an operator asking for a clean process.
            res = restart.schedule_restart(session_id=sid, reason="telegram /restart",
                                           force=True) or {}
            return "🔄 restart %s." % ("accepted" if res.get("ok", True) else "refused")
        if action == "unlock":
            from longrun.plan import docs
            res = docs.unlock(sid) or {}
            return "🔓 %s" % (res.get("error") or "unlocked — the write gate is open.")
        return "Unknown command: /%s" % action
    except Exception as exc:  # noqa: BLE001 — a command failure is a chat message
        return "⚠️ /%s failed: %s" % (action, exc)


def _run_doc(kind, message):
    """/plan and /spec — the SAME document backend as the composer and the CLI."""
    kind = str(kind or "plan").lower()
    if not str(message or "").strip():
        return "usage: /%s <what to write>" % kind
    try:
        from longrun.plan import docs
        if kind == "spec":
            res = docs.create_spec(binding.SESSION_ID, message) or {}
        else:
            res = docs.create_plan(binding.SESSION_ID, message) or {}
    except Exception as exc:  # noqa: BLE001
        return "⚠️ /%s failed: %s" % (kind, exc)
    if res.get("error"):
        return "⚠️ /%s: %s" % (kind, res["error"])
    return ("📄 <b>%s</b> written for <code>%s</code>\n"
            "<i>review it in Longrun — the composer bar shows the document</i>"
            % (_esc(kind), _esc(binding.SESSION_ID)))


#: The status vocabulary as ONE set of icons (the same marks the plan UI draws).
_TODO_ICON = {"todo": "⚪", "doing": "🔵", "blocked": "⛔", "done": "✅",
              "cancelled": "✖️", "superseded": "↪️"}


def _fmt_todos(sid):
    """`/todo` as a READABLE Telegram card — not the prompt's wall of text.

    2026-11-28 (operator: "perché in generale telegram ha questo formato orrendo del
    testo? … soprattutto quando si usano comandi o tools"): the prompt formatter
    (`taskgraph.render_todos`) is optimised for the MODEL (dense, one line per step).
    Here every current node gets its own line — icon + `<b>id</b>` + label — and its
    justification goes in a `<blockquote expandable>` (Telegram shows the first lines
    and a "show more"), so a long evidence dump no longer floods the chat. The DATA
    and the justification RULE are the same owners: `taskgraph.plan_nodes` +
    `threads.why_text` (via `render_todos`'s own `_why` rule).
    """
    from longrun.plan import taskgraph as _tg
    from longrun.memory import threads as _th
    try:
        graph = _tg.load(sid) or {}
    except Exception:  # noqa: BLE001 — an absent graph is "no todos"
        graph = {}
    nodes = _tg.plan_nodes(graph)
    if not nodes:
        return "🗒 <b>Todos</b>\n<i>no todos in this chat yet</i>"
    open_n = sum(1 for n in nodes if n.get("status") in _tg.OPEN_STATUSES)
    parts = ["🗒 <b>Todos</b> · %d open / %d total" % (open_n, len(nodes))]
    for n in nodes:
        icon = _TODO_ICON.get(str(n.get("status") or ""), "⚪")
        label = _safe(str(n.get("label") or "").strip())
        nid = _safe(str(n.get("id") or ""))
        indent = "└ " if n.get("parent") else ""
        item = "%s%s <b>%s</b>  %s" % (indent, icon, nid, label)
        why = _th.why_text(n)
        if why:
            if len(why) > 100:
                item += "\n<blockquote expandable>%s</blockquote>" % _safe(why)
            else:
                item += "\n<i>↳ %s</i>" % _safe(why)
        parts.append(item)
    # `_reply` splits on the blank line between items and never inside a tag.
    return "\n\n".join(parts)


def _fmt_context(st):
    """`/context` — the SAME ready-made strings the WebUI meter renders (JAG-107).

    `httpapi.context_usage` already returns a `display` block built by
    `context_display`, the ONE owner of the token wording. We print THAT, so the
    Telegram line can never drift from the WebUI meter.
    """
    disp = st.get("display") or {}
    if not disp.get("available"):
        return "🧠 <b>context</b>\n<i>no reading available for this session</i>"
    detail = str(disp.get("detail") or "")
    return ("🧠 <b>context</b>\n<code>%s</code>%s"
            % (_esc(disp.get("meter") or "ctx n/d"),
               ("\n<i>%s</i>" % _safe(detail)) if detail else ""))


def _fmt_status(sid):
    """`/status` — the SAME `harness.status` the WebUI's `/status` reads (one door).

    2026-11-28 (operator: "telegram e sessione devono essere sync … anche status
    command magari qualche info in più"): the read is the shared `harness` tool
    (`gated_call`, the same function behind `POST /api/tools/call`), never a second
    session read; this function only FORMATS the tool's rich object for chat.
    """
    try:
        from longrun.core import api_v02
        res = api_v02.gated_call("harness", {"action": "status", "session": sid},
                                 run_id=sid) or {}
    except Exception as exc:  # noqa: BLE001 — a status failure is a chat message
        return "⚠️ status failed: %s" % exc
    out = res.get("result") or {}
    if not out:
        return "⚠️ status: %s" % (res.get("error") or res.get("reason")
                                  or ("refused (%s)" % res.get("status")))
    if out.get("error"):
        return "⚠️ status: %s" % out["error"]
    idn = out.get("identity") or {}
    ctx = out.get("context") or {}
    plan = out.get("plan") or {}
    ap = out.get("approvals") or {}
    ag = out.get("agent") or {}
    svc = out.get("service") or {}

    def _n(v):
        return "—" if v is None else v

    pct = ctx.get("pct")
    ctx_line = "%s / %s" % (_n(ctx.get("tokens_used")), _n(ctx.get("max_tokens")))
    if pct is not None:
        ctx_line += "  (%.1f%%)" % float(pct)
    agent = str(ag.get("id") or "—")
    if ag.get("name"):
        agent += " · " + str(ag["name"])
    # 2026-12-09 (operator: "il system prompt non ti è mai arrivato?"): the
    # channel hides the system inject on purpose (it is re-sent every turn, not a
    # chat message), so `/status` must PROVE it exists: the persisted prompt's
    # size and digest, read from the session the turn builder uses.
    try:
        from longrun.memory import stores as _stores
        _sess = _stores.load_session(sid) or {}
    except Exception:  # noqa: BLE001 — a status read must never fail
        _sess = {}
    _sysinj = [i for i in (_sess.get("injects") or [])
               if isinstance(i, dict) and i.get("kind") == "system"]
    _syslen = len(str(_sysinj[-1].get("text") or "")) if _sysinj else 0
    _syshash = str(_sess.get("sys_prompt_hash") or "")
    lines = [
        "%s <b>%s</b>  %s" % ("🟢" if out.get("running") else "⚪", _esc(sid),
                              "<i>running</i>" if out.get("running") else "<i>idle</i>"),
        "<b>title</b>  %s" % _esc(idn.get("title") or "(untitled)"),
        "<b>agent</b>  <code>%s</code>" % _esc(agent),
        "<b>model</b>  <code>%s</code>" % _esc(idn.get("model")
                                               or svc.get("default_model") or "(default)"),
        "<b>system prompt</b>  <code>%s</code>"
        % (("%s chars · %s" % (_syslen, _syshash[:8])) if _syslen
           else "not recorded on this session yet"),
        "<b>messages</b>  <code>%s</code>" % _n(idn.get("messages")),
        "<b>context</b>  <code>%s</code>" % _esc(ctx_line),
        "<b>headroom</b>  <code>%s tokens</code>" % _n(ctx.get("remaining_tokens")),
        "<b>auto-compact</b>  <code>%s%%</code>" % _n(ctx.get("auto_compact_pct")),
        "<b>plan</b>  <code>%d open / %d steps</code>"
        % (plan.get("open") or 0, plan.get("nodes") or 0),
        "<b>approvals</b>  <code>%s</code>" % _n(ap.get("pending_here")),
        "<b>workspace</b>  %s" % _esc(idn.get("workspace") or "(none)"),
    ]
    return "\n".join(lines)


# ---------------------------------------------------------- turns (FIFO) ------
def _enqueue(chat_id, message, mode, msg_id):
    # 2026-12-09 (operator: "i send from telegram and nothing happens, no error"):
    # a message typed behind a live reply used to disappear into the deque with
    # NO feedback. Say it is queued, so a wedged reply is visible instead of
    # silent. The channel still serialises turns (one live reply at a time).
    if _live.get("obj") is not None:
        try:
            _notify(chat_id, "\u23f3 queued behind the running turn")
        except Exception:  # noqa: BLE001 — a notice must never break dispatch
            pass
    _pending.append((chat_id, message, mode, msg_id))
    _pump()


def _pump():
    """Start the next queued turn if none is in flight (single live reply)."""
    if not _pump_lock.acquire(blocking=False):
        return
    try:
        live = _live.get("obj")
        # Defensive: a reply already finalised must never hold the queue. `finish`
        # clears it, but a failure path that marked `done` without clearing (a
        # listener exception) would otherwise wedge every later message forever.
        if live is not None and getattr(live, "done", False):
            _live["obj"] = None
            live = None
        if live is not None or not _pending:
            return
        chat_id, message, mode, msg_id = _pending.popleft()
        _start_turn(chat_id, message, mode, msg_id)
    finally:
        _pump_lock.release()


def _start_turn(chat_id, message, mode, msg_id):
    from longrun.core import httpapi
    try:
        from longrun.agent import architect as _arch
        _arch.ensure_telegram_session()
    except Exception:  # noqa: BLE001
        pass
    live = _Live(chat_id)
    _live["obj"] = live
    # 2026-12-09 (operator: "the desktop webui is not blocked, only telegram"):
    # a turn that dies BEFORE `chat.done` (a provider refusal, a stream error, a
    # harness bug) used to leave this reply object alive forever: the typing
    # heartbeat kept pulsing and `_pump` refused every later message. `on_finish`
    # is called on EVERY worker exit, so it is the one guarantee that the live
    # reply is released even when the error event is lost.
    def _finished(status):
        if status == "finished" or getattr(live, "done", False):
            return
        try:
            live.finish("\u26a0\ufe0f error: the turn failed before it could answer. "
                        "The session kept the error \u2014 send a new message to retry.")
        except Exception:  # noqa: BLE001 — a finish must never mask the worker exit
            log.exception("telegram: could not finish the failed live reply")
        finally:
            if _live.get("obj") is live:
                _live["obj"] = None
            _pump()
    try:
        res = httpapi.start_session_turn(binding.SESSION_ID, message, mode=mode,
                                         on_finish=_finished)
    except Exception as exc:  # noqa: BLE001
        live.finish("⚠️ could not start the turn: %s" % exc)
        return
    if not res.get("ok"):
        live.finish("⚠️ %s" % (res.get("error") or "could not start the turn"))
        return
    live.turn_id = res.get("turn_id")
    with _LOCK:
        _state["turns"] += 1
    try:
        _client.send_chat_action(chat_id, "typing")
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------- event relay ----
def _attach_listener():
    _ensure_relay_worker()
    try:
        from longrun.core import events as _events
        _events.add_listener(_on_event)
    except Exception:  # noqa: BLE001
        pass


def _detach_listener():
    try:
        from longrun.core import events as _events
        _events.remove_listener(_on_event)
    except Exception:  # noqa: BLE001
        pass


def _ensure_relay_worker():
    """Start the single relay worker (idempotent).

    Owner of every Bot API call the relay makes: `_on_event` only enqueues, so
    the publish thread never waits on the network. The worker is a daemon and
    is stopped by `stop()` (bounded join); a restart clears `_relay_stop` so
    a re-armed channel drains again.
    """
    global _relay_thread
    with _LOCK:
        if _relay_thread is not None and _relay_thread.is_alive():
            return
        _relay_stop.clear()
        _relay_thread = threading.Thread(target=_relay_worker,
                                         name="tg-relay", daemon=True)
        _relay_thread.start()


def _relay_worker():
    """Drain `_relay_items` FIFO, one event at a time, in order.

    Single drainer = the card/text order Telegram users see is the order the
    events were published, exactly as the old inline listener produced. A slow
    send only delays the relay; it cannot block a turn.
    """
    global _relay_inflight
    while not _relay_stop.is_set():
        with _relay_cond:
            if not _relay_items:
                _relay_cond.wait(timeout=0.2)
                continue
            event = _relay_items.popleft()
            _relay_inflight += 1
        try:
            _relay_handle(event)
        except Exception:  # noqa: BLE001 — one bad event must not kill the relay
            log.exception("telegram: relay failed for kind %s",
                          event.get("kind") if isinstance(event, dict) else "?")
        finally:
            with _relay_cond:
                _relay_inflight -= 1
                _relay_cond.notify_all()


def _relay_flush(timeout=5.0):
    """Block until every queued relay event is handled (test seam)."""
    deadline = time.monotonic() + timeout
    while True:
        with _relay_cond:
            if not _relay_items and _relay_inflight == 0:
                return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.005)
        with _relay_cond:
            _relay_cond.wait(timeout=0.05)


def _on_event(event):
    """Enqueue-only listener: never does Bot API I/O on the publish thread.

    `core.events` calls listeners inline on the publisher; the old listener
    sent/edited Telegram messages synchronously, so every publish paid the
    Telegram latency (a fresh TLS handshake per call). Now this only puts the
    event on the bounded relay queue (coalescing `chat.delta` into the tail),
    and the relay worker delivers it. Same messages, same order, same throttle
    — published turns no longer wait on Telegram.
    """
    if not isinstance(event, dict):
        return
    global _relay_dropped
    with _relay_cond:
        # Coalesce: a delta burst while a send is in flight merges into ONE
        # queued delta (texts concatenated in order); the worker renders it
        # once, inside the unchanged 800ms throttle. No text is lost.
        if event.get("kind") == "chat.delta" and _relay_items:
            tail = _relay_items[-1]
            if (isinstance(tail, dict)
                    and tail.get("kind") == "chat.delta"
                    and tail.get("session") == event.get("session")
                    and tail.get("channel") == event.get("channel")):
                tail["text"] = (tail.get("text") or "") + (event.get("text") or "")
                return
        if len(_relay_items) >= _RELAY_MAX:
            _relay_dropped += 1
            if _relay_dropped % 64 == 1:
                log.warning("telegram: relay queue full, dropped %d events",
                            _relay_dropped)
            return
        _relay_items.append(event)
        _relay_cond.notify_all()


def _relay_handle(event):
    """One queued relay event, on the worker thread (the old `_on_event`)."""
    if not isinstance(event, dict):
        return
    _relay_dispatch(event)


def _ensure_live():
    """The in-flight reply, creating one for a turn the channel did NOT start.

    A restart continuation, a job or a teammate dispatch runs on the bound session
    with no originating chat and NO reply object of its own; without this its deltas
    are dropped and Telegram silently desyncs from the Longrun session (the reported
    bug: after `/restart` the turn continues in the session but not on Telegram). The
    reply is shown to the last authorised chat (`binding.active_chat`).
    """
    live = _live.get("obj")
    if live is not None:
        return live
    chat_id = binding.active_chat(binding.load())
    if chat_id is None:
        return None
    live = _Live(chat_id)
    _live["obj"] = live
    with _LOCK:
        _state["turns"] += 1
    return live


def _relay_dispatch(event):
    """Forward the bound session's turn events to Telegram (worker thread)."""
    if not isinstance(event, dict):
        return
    kind = event.get("kind")
    sid = event.get("session")
    if kind in ("tool.call", "tool.result"):
        # 2026-11-28 (operator: "continuo a non vedere … i comandi tools lanciati solo
        # observations"): these events carry `session` (= the bound session) and NO
        # `run`; matching on `run` dropped every tool card, so the chat showed only
        # the injected observations. Measured: `chat.run.turn_id` (the API turn) and
        # `tool.call.turn_id` (the agent loop) are DIFFERENT strings, so a turn match
        # is not usable either — the bound session has ONE live reply at a time.
        live = _live.get("obj")
        if live is not None and sid == binding.SESSION_ID:
            live.relay_tool(event)
        return
    if sid == binding.SESSION_ID:
        if kind == "chat.run":
            live = _ensure_live()
            if live is not None and event.get("run_id"):
                live.run_id = str(event.get("run_id"))
            if live is not None and event.get("turn_id"):
                live.turn_id = str(event.get("turn_id"))
            return
        if kind == "chat.delta":
            live = _ensure_live()
            if live is None:
                return
            channel = event.get("channel")
            if channel == "answer":
                live.append(event.get("text") or "")
            elif channel == "think":
                live.append_think(event.get("text") or "")
            return
        if kind == "chat.final":
            # The CANONICAL reply + the turn's summary (duration/rounds/steps/tokens/
            # stop reason) the WebUI's answer block prints. It precedes `chat.done`, so
            # `finish()` already holds both when it renders the answer + its footer.
            live = _live.get("obj") or _ensure_live()
            if live is not None:
                live.take_final(event)
            return
        if kind in ("goal.verified", "goal.unverified"):
            _forward_goal_verdict(event)
            return
        if kind == "chat.done":
            live = _live.get("obj")
            if live is not None:
                try:
                    live.finish()
                except Exception:  # noqa: BLE001 — a listener is swallowed upstream
                    log.exception("telegram: finish() failed for %s", sid)
                finally:
                    # A rendering failure must still release the FIFO + the
                    # typing heartbeat; otherwise one bad Markdown edit wedges
                    # every later message (the very failure this fix closes).
                    if _live.get("obj") is live:
                        _live["obj"] = None
                    _pump()
            return
        if kind == "chat.error":
            # 2026-12-09 (operator: "send from telegram does nothing, no error"):
            # a FAILED turn publishes `chat.error`, never `chat.done` (the detached
            # worker runs `turn_end(publish_done=False)`), so this event is the
            # only terminal frame Telegram gets. Without finishing here the live
            # reply — and the typing heartbeat and the FIFO — stayed alive forever.
            live = _live.get("obj")
            if live is not None:
                try:
                    live.finish("\u26a0\ufe0f error: %s"
                                % (event.get("error") or "the turn failed"))
                except Exception:  # noqa: BLE001 — a listener must never raise
                    log.exception("telegram: finish() failed on chat.error for %s", sid)
                finally:
                    if _live.get("obj") is live:
                        _live["obj"] = None
                    _pump()
            return
        if kind == "chat.parked":
            # 2026-12-14 (operator: "telegram agent chat stop abruptly with no
            # message and no reason"): a turn that PARKS (checkpoint at a step
            # boundary — a drain, a restart, a guard stop) publishes
            # `chat.parked` + `chat.stream.end`, never `chat.done`/`chat.error`.
            # The listener handled neither, so the live reply ("…") hung forever
            # and Telegram saw NOTHING — the abrupt stop. A parked turn is a
            # terminal frame for Telegram: deliver what the turn produced so far
            # plus the park reason, then release the FIFO/heartbeat exactly like
            # the `chat.done` path (the resume opens a fresh `_Live`).
            live = _live.get("obj")
            if live is not None:
                iters = event.get("iters")
                steps = event.get("steps")
                where = (" at step %s/%s" % (iters, steps)
                         if iters is not None and steps is not None else "")
                parked = ("⏸ turn parked%s — the work so far is above; "
                          "send a new message to continue." % where)
                try:
                    live.buf = ((live.buf.rstrip() + "\n\n") if live.buf.strip()
                                else "") + parked
                    live.finish()
                except Exception:  # noqa: BLE001 — a listener must never raise
                    log.exception("telegram: finish() failed on chat.parked for %s", sid)
                finally:
                    if _live.get("obj") is live:
                        _live["obj"] = None
                    _pump()
            return
        if kind == "harness.inject":
            live = _live.get("obj")
            if live is not None:
                live.relay_harness(event)
            return
        if kind in ("context.compact", "context.auto_compact"):
            _notify_compaction(event)
            return
        if kind == "approval.request":
            _forward_approval(event)
        return
    # approval events carry `run` (the bound session id), not `session`.
    if kind == "approval.request" and str(event.get("run") or "") == binding.SESSION_ID:
        _forward_approval(event)


def _notify_compaction(event):
    """Relay a compaction to the active chat — ONE text, straight from the event.

    2026-11-28 (operator: "anche in telegram messaggio compattazione deve esserci
    … telegram e sessione devono essere sync"): the numbered marker is produced
    ONCE by `compact_session` and carried on BOTH `context.compact` and
    `context.auto_compact`, so a manual `/compact` from any surface (WebUI, CLI,
    Telegram) and an AUTO compaction mid-turn all show the SAME line here. Nothing
    is re-formatted, so there is no second producer and no drift.
    """
    text = str(event.get("marker") or "").strip()
    if not text:
        return
    chat_id = binding.active_chat(binding.load())
    if chat_id is None:
        return
    try:
        _notify(chat_id, text)
    except Exception:  # noqa: BLE001 — a relay must never break the feed
        pass


def _forward_approval(event):
    aid = event.get("id")
    tool = event.get("tool")
    summary = event.get("summary") or tool or "a tool call"
    doc = binding.load()
    text = ("⚠️ Approval needed\n%s\nTool: %s\n(id %s)\n"
            "Tap a button, or decide in the Longrun WebUI. The turn waits ~30 s."
            % (summary, tool, aid))
    keyboard = [[{"text": "✅ Approve", "callback_data": "ap:%s" % aid},
                 {"text": "❌ Deny", "callback_data": "dn:%s" % aid}]]
    for p in doc.get("paired") or []:
        try:
            _client.send_message(p.get("chat_id"), text, keyboard=keyboard)
        except Exception:  # noqa: BLE001
            pass


def _forward_goal_verdict(event):
    """Relay the independent GOAL VERDICT — the WebUI `_goalVerdictRow` twin.

    2026-12-15 (operator: Telegram must show the WebUI's chat thread): the WebUI paints
    this row right after the answer (a visible state line + the detail behind it) and it
    was NOT relayed at all here, so the phone never heard whether the goal's own check
    passed. When the turn is still open the row is STASHED on the live reply and printed
    at `finish()` — the WebUI's position; otherwise (a verdict that arrives with no turn
    in flight) it goes out at once, visibly.
    """
    ok = str(event.get("kind") or "") == "goal.verified"
    live = _live.get("obj")
    if live is not None and not live.done:
        live.goal_verdict_row(ok, event)
        return
    chat_id = binding.active_chat(binding.load())
    if chat_id is None:
        return
    try:
        _notify(chat_id, _goal_verdict_html(ok, event), parse_mode="HTML")
    except Exception:  # noqa: BLE001 — a verdict must never break the feed
        log.warning("telegram: goal verdict send failed", exc_info=True)


#: The turn ordinal — the WebUI `Turn.N` twin. The WebUI numbers the turn GROUPS IT
#: RENDERS (a reload restarts at Turn.1); the channel numbers the turns it relays, in
#: the same shape, so the two agree on the reading without sharing state: a number is
#: a reading position, not durable state (nothing is persisted).
_TURN_SEQ = 0
_TURN_LOCK = threading.Lock()


def _next_turn_no():
    global _TURN_SEQ
    with _TURN_LOCK:
        _TURN_SEQ += 1
        return _TURN_SEQ


class _Live:
    """One in-flight Telegram reply — the bound session's TURN, as the WebUI thread.

    Mirrors the WebUI transcript: a per-turn HEADER ("TURN.N · WORKED FOR … ·
    <tally>"), the model's narration as its own prose message, the WORK (tool calls,
    harness notes, the chain-of-thought) grouped into collapsible RUNS whose label is
    the run's own counts ("1 command, 2 harness messages"), and the answer LAST — the
    same nesting and collapsibility the WebUI paints, rendered as text because the Bot
    API has no DOM (see the row/run twins above). It carries the Telegram-ONLY display
    choices (`think`/`reason`/`verbose`) as snapshots taken at turn start, so a
    `/think` sent mid-turn applies to the next one.
    """

    def __init__(self, chat_id):
        self.chat_id = chat_id
        self.message_id = None
        self.buf = ""
        self.think_buf = ""
        #: tool name -> FIFO of (message_id, hint, args) for cards awaiting a result.
        self._open_cards: dict = {}
        #: True once ANY tool card / harness note was sent AFTER this reply's
        #: placeholder — Telegram orders messages by creation, so the answer must be
        #: re-sent last (see `finish`) instead of edited into the placeholder.
        self._relayed = False
        self.last = 0.0
        self.turn_id = None
        self.run_id = None
        self.done = False
        p = binding.prefs(binding.load())
        self.think_on = bool(p.get("think"))
        self.reason_on = bool(p.get("reason"))
        self.verbose = bool(p.get("verbose"))
        self.voice_on = bool(p.get("voice"))
        # --- the turn thread (WebUI parity) ---
        self.t0 = time.time()
        self.turn_no = _next_turn_no()
        self.counts: dict = {}          # tally bucket -> count (the header's tally)
        self._runs: list = []           # every run this turn opened (late repaints)
        self._run_by_mid: dict = {}     # run message id -> its run record
        self.run = None                 # the OPEN run: {"mid": int|None, "rows": [...]}
        self._think_open = False        # a Thought row is accumulating
        # The turn's CLOSING elements (the WebUI's answer block): the canonical reply
        # `chat.final` carries (the WebUI `_applyFinalReply` replaces the streamed draft
        # with it), its summary numbers (the `turnfoot` line under the answer) and the
        # independent goal verdict (`_goalVerdictRow`, printed right after the answer).
        self.final_text = ""
        self.summary: dict = {}
        self.goal_verdict = None        # (ok, detail) once the goal's check answered
        self._web: list = []            # every web hit this turn (the Sources fold)
        # The turn's OWN header first (the WebUI `details.tgroup` summary), then the
        # placeholder the answer streams into. The header is NOT a relayed card: it
        # must not flip `_relayed` (see `_send_note`), or a plain Q&A turn would pay a
        # delete + re-send for nothing.
        self.header_mid = self._send_note(_turn_header(self.turn_no))
        try:
            sent = _client.send_message(chat_id, "…")
            self.message_id = (sent or {}).get("message_id")
        except Exception:  # noqa: BLE001 — no placeholder ⇒ the final send still works
            self.message_id = None

    # -- the turn's thread (the WebUI group/row twins) -----------------------
    def _send_note(self, text):
        """Send a standalone line (the turn header) WITHOUT flipping `_relayed`.

        `_relayed` means "a card came AFTER the live placeholder" and drives the
        placeholder delete + answer re-send in `finish`; the header is sent BEFORE
        the placeholder, so it must never set that flag (a plain Q&A turn would
        otherwise delete and re-send its answer for nothing).
        """
        try:
            res = _client.send_message(self.chat_id, text[: _max_chars()], parse_mode="HTML")
            return (res or {}).get("message_id")
        except Exception as exc:  # noqa: BLE001 — a header must never cost the turn
            log.warning("telegram: header send failed (%s)", exc)
            return None

    def _bump(self, tool):
        """Count one work item for the header tally (the WebUI `_turnBump` twin)."""
        t = str(tool or "")
        if t.startswith("todo.") or t == "model.attempt":
            return          # plan bookkeeping / a record, not work
        k = _tool_class(t)
        self.counts[k] = self.counts.get(k, 0) + 1

    def _run_add(self, row):
        """Append one work row to the OPEN run, opening a fresh one when needed."""
        if self.run is None:
            self.run = {"mid": None, "rows": []}
            self._runs.append(self.run)
        self.run["rows"].append(row)
        self._run_paint(self.run)

    def _run_paint(self, run):
        """Send (first paint) or EDIT (every later paint) a run's own message."""
        text = _run_html(run["rows"], _max_chars())
        mid = run.get("mid")
        if mid is None:
            mid = self._send_card(text)
            run["mid"] = mid
            if mid is not None:
                self._run_by_mid[mid] = run
        else:
            self._edit_card(mid, text)

    def _run_close(self):
        """End the open run — the next work row opens a NEW one (prose breaks a run)."""
        self.run = None

    def _flush_think(self):
        """Turn the accumulated chain-of-thought into a Thought ROW of the run.

        The WebUI shows the CoT as `details.think` INSIDE the turn's work (a work row
        of the batch), so it is flushed the moment the reasoning ends — before the
        next work row, before a narration and before the answer.
        """
        if not self._think_open:
            return
        self._think_open = False
        text = self.think_buf.strip()
        if text:
            self._run_add(_thought_row(text))

    # -- the turn's closing elements ----------------------------------------
    def take_final(self, event):
        """Take the CANONICAL reply + the turn's summary (`chat.final`).

        The WebUI `_applyFinalReply` twin: the streamed `chat.delta`s carry the MODEL's
        words, while this frame carries the reply the server STORED — they differ
        whenever the harness synthesised the ending (a goal that stopped, a JSON action
        replaced by a summary, an empty turn). Telegram used to keep the draft, so the
        phone and the session disagreed until nothing repaired it (a Telegram chat is
        never reloaded). The same frame carries the summary the `turnfoot` line prints.
        """
        text = str(event.get("text") or "")
        if text.strip():
            self.final_text = text
            if not self.buf.strip():
                self.buf = text     # no streamed draft: the stored reply IS the answer
        for key in ("duration_s", "iterations", "steps", "tokens", "stop_reason"):
            value = event.get(key)
            if value is not None:
                self.summary[key] = value

    def goal_verdict_row(self, ok, detail):
        """Remember the independent goal verdict — printed right AFTER the answer."""
        self.goal_verdict = (bool(ok), dict(detail or {}))

    # -- live deltas ---------------------------------------------------------
    def append(self, text):
        if self.done or not text:
            return
        # The answer is PROSE: it closes the run (the WebUI `_logAppend` rule), so a
        # tool card after the answer can never join the answer's own run.
        self._flush_think()
        self._run_close()
        self.buf += text
        self._maybe_render()

    def append_think(self, text):
        if self.done or not text:
            return
        # The reasoning accumulates for the Thought ROW (always — the WebUI shows
        # every CoT) and for `/reason`; only `/think` streams it live into the reply.
        if not self.think_buf:
            self._think_open = True
        self.think_buf += text
        if self.think_on:
            self._maybe_render()

    def _maybe_render(self):
        now = time.time()
        if now - self.last < _edit_throttle():
            return
        self.last = now
        self._render(cursor=True)

    def _render(self, cursor=False):
        body = self.buf.strip()
        think = self.think_buf.strip() if self.think_on else ""
        if not body and not think:
            return
        head = _header_html()
        # The live block keeps the LATEST lines (it streams); the final block in
        # `finish()` keeps the beginning — both are collapsible blockquotes.
        block = _quote_html("💭 thinking", think[-_think_preview():]) if think else ""
        # 2026-11-28: the live view shows the TAIL of a long answer and is cut on the
        # RAW text before the Markdown pass, so a message can never be truncated in
        # the middle of an HTML tag (the old `text[:max]` slice could, and Telegram
        # then rejected the edit). An odd fence count is closed for the same reason.
        room = max(200, _max_chars() - len(head) - len(block) - 200)

        def compose(view):
            body_html = _md_html(view) if view else ""
            parts = [head] + ([block] if block else []) + ([body_html] if body_html else [])
            return "\n\n".join(parts) + (" ▍" if cursor else "")

        view = body[-room:] if len(body) > room else body
        if view.count("```") % 2:
            view += "\n```"
        text = compose(view)
        # Markdown tags inflate the text: shrink the RAW view by the overflow (twice
        # at most) instead of cutting the HTML, which would break an entity.
        for _ in range(2):
            over = len(text) - _max_chars()
            if over <= 0 or len(view) <= 200:
                break
            view = view[:max(200, len(view) - over - 32)]
            if view.count("```") % 2:
                view += "\n```"
            text = compose(view)
        if self.message_id is None:
            sent = _client.send_message(self.chat_id, text, parse_mode="HTML")
            self.message_id = (sent or {}).get("message_id")
            return
        try:
            _client.edit_message_text(self.chat_id, self.message_id, text,
                                      parse_mode="HTML")
        except Exception:  # noqa: BLE001 — a throttled edit is retried on the final
            pass

    # -- verbose relays (work rows of the turn's run) ------------------------
    def relay_tool(self, event):
        """The tool rows of the run: a call opens a row, its result EDITS that row.

        2026-12-15 (operator: "Telegram … shall display most similar possible chat
        thread and nesting (narrations, visible, identical chat threads and
        collapsability) as the longrun webui chat thread also for tools subwindow"):
        a run of consecutive work rows is ONE message — a visible label ("2 commands,
        1 harness message") folding the rows, exactly the WebUI's `details.seqgroup`.
        A result edits the run message its call belongs to (never a second message),
        and the narration `say` still goes out as its own prose message BEFORE the run.
        """
        if not self.verbose:
            return
        kind = event.get("kind")
        tool = str(event.get("tool") or "tool")
        args = event.get("args") if isinstance(event.get("args"), dict) else {}
        if kind == "tool.call":
            self._bump(tool)
            self._flush_think()
            say = str(event.get("say") or "").strip()
            if say:
                # Narration is PROSE: it breaks the run (the WebUI `_logAppend` rule —
                # `_isSeqWork` is false for a narration row), then the card opens a NEW
                # run. Same order as the WebUI: the sentence, then the card.
                self._run_close()
                self._send_card("<i>%s</i>" % _esc(say[:280]))
            row = _tool_row(tool, args, "call", "running…", cap=_verbose_preview())
            self._run_add(row)
            mid = (self.run or {}).get("mid")
            if mid is not None:
                self._open_cards.setdefault(tool, []).append(
                    (mid, row, _tool_hint(args), args))
            return
        ok = event.get("ok") is not False
        extra = []
        if event.get("exit_code") not in (None, ""):
            extra.append("exit %s" % event.get("exit_code"))
        if event.get("duration_ms") not in (None, ""):
            extra.append("%sms" % event.get("duration_ms"))
        output = str(event.get("stdout") or event.get("output")
                     or event.get("error") or "")
        pending = self._open_cards.get(tool) or []
        if pending:
            mid, row, hint, call_args = pending.pop(0)
            merged = call_args if isinstance(call_args, dict) and call_args else args
            run = self._run_by_mid.get(mid)
            if run is not None:
                new = _tool_row(tool, merged, "ok" if ok else "fail",
                                " · ".join(extra), output, hint=hint,
                                cap=_verbose_preview(), data=event.get("data"))
                self._collect_web(new)
                for i, r in enumerate(run["rows"]):
                    if r is row:
                        run["rows"][i] = new
                        break
                self._run_paint(run)
                return
        # orphan result (no open call — a gated or child frame): it lands as its own row
        self._flush_think()
        row = _tool_row(tool, args, "ok" if ok else "fail",
                        " · ".join(extra), output, cap=_verbose_preview(),
                        data=event.get("data"))
        self._collect_web(row)
        self._run_add(row)

    def _collect_web(self, row):
        """Keep a web row's hits for the answer's `Sources · N` fold (the WebUI `_turnAddPayload` twin)."""
        hits = (row or {}).get("web")
        if hits:
            self._web.extend(hits)

    def _send_card(self, text):
        try:
            res = _client.send_message(self.chat_id, text[: _max_chars()],
                                       parse_mode="HTML")
            self._relayed = True
            return (res or {}).get("message_id")
        except Exception as exc:  # noqa: BLE001 — a relayed card is best-effort
            log.warning("telegram: card send failed (%s)", exc)
            return None

    def _edit_card(self, mid, text):
        try:
            _client.edit_message_text(self.chat_id, mid, text[: _max_chars()],
                                      parse_mode="HTML")
            return True
        except Exception as exc:  # noqa: BLE001 — an unedited card is re-sent
            log.warning("telegram: card edit failed (%s)", exc)
            return False

    def relay_harness(self, event):
        """A harness note is a WORK row of the run — the WebUI `details.hinj` twin.

        `system` is re-injected every turn (not a chat message) and `observation` is
        the tool batch the model reads — the tool rows already carry the same calls,
        stdout and exit code, so relaying it too was the "solo observations"
        duplication the operator reported. Every other note (nudge, closure-check, …)
        rides the run as its own row — EXCEPT the three the WebUI keeps visible
        (`render.note_row`), which get their own message.
        """
        if not self.verbose:
            return
        kind = str(event.get("inject_kind") or "harness")
        if kind in ("system", "observation"):
            return
        body = str(event.get("text") or "").strip()
        if body.startswith("[harness] "):
            body = body[len("[harness] "):]
        # The three kinds the WebUI draws as a VISIBLE `div.hnote` sentence (the
        # independent verifier's verdict, the work-report audit, a model fallback) get
        # their OWN message: a Telegram run is a collapsed fold, and the operator's
        # standing order is that these must be findable WITHOUT opening anything.
        note = _note_row(kind, event.get("text") or "")
        if note is not None:
            self._flush_think()
            self._run_close()
            self._send_card(note)
            return
        self._flush_think()
        self._run_add(_harness_row(kind, body, role=event.get("role"),
                                   cap=_verbose_preview()))

    # -- final ---------------------------------------------------------------
    def finish(self, override=None):
        if self.done:
            return
        self.done = True
        is_error = override is not None
        # Close the turn thread first: the pending Thought becomes a row, the open run
        # is finished, and the header is frozen with what the turn really did — the
        # WebUI `_turnEnd` twin ("WORKED FOR … · <tally>").
        self._flush_think()
        self._run_close()
        if self.header_mid is not None:
            try:
                self._edit_card(self.header_mid,
                                _turn_header(self.turn_no, time.time() - self.t0,
                                             _tally_text(self.counts)))
            except Exception:  # noqa: BLE001 — the header is a nicety, never a gate
                log.warning("telegram: header finalise failed", exc_info=True)
        body = override if override is not None else self.buf
        # The STORED reply wins over the streamed draft — the WebUI `_applyFinalReply`
        # rule (they differ whenever the harness synthesised the ending). Telegram keeps
        # it even for a HITL stop: the WebUI lets its HITL CARD own that text, and
        # Telegram has no such card, so skipping it here would show nothing at all.
        if override is None and self.final_text.strip():
            body = self.final_text
        body = str(body).strip()
        if not body:
            body = "⚠️ the turn ended with no reply."
        thinking = ""
        if self.think_on:
            thinking = self.think_buf.strip()
        reasoning = ""
        if self.reason_on and not is_error:
            reasoning = self._reasoning()
        # 2026-12-04 (operator: "immagini … voglio vederle in preview in chat"): the
        # marker decides it for the WHOLE answer, and it is STRIPPED before the body is
        # formatted — the operator asked for a picture, not for a tag in the prose.
        # Absent the marker nothing changes: an image path stays a hyperlink.
        self.preview = bool(_PREVIEW_MARK.search(body))
        if self.preview:
            body = _PREVIEW_MARK.sub("", body).strip()
            try:
                _send_local_images(self.chat_id, body)
            except Exception:  # noqa: BLE001 — a photo must never cost the answer
                log.warning("telegram: local image upload failed", exc_info=True)
        head = _header_html()
        block = ""
        # 2026-11-28 (operator: "il reason slash non mostra in telegram il thought!!!
        # con menu di chiusura espansione"): the chain-of-thought goes in a COLLAPSIBLE
        # blockquote — the first lines stay visible, the rest sits behind "show more" —
        # instead of an italic wall that filled the chat.
        if reasoning:
            block = _quote_html("🧠 reasoning", reasoning, cap=_reasoning_cap())
        elif thinking:
            block = _quote_html("💭 thinking", thinking, cap=_reasoning_cap())
        # Audit + a LOUD anomaly: the channel's failures used to be invisible
        # (`events.publish` swallows a listener exception), which is why a missing
        # reasoning block could not be diagnosed from the journal.
        log.info("telegram finish: reason_on=%s think_on=%s reasoning=%d block=%d",
                 self.reason_on, self.think_on, len(reasoning), len(block))
        if (self.reason_on or self.think_on) and not block and not is_error:
            log.warning("telegram: reasoning toggle ON but NO block "
                        "(reasoning=%d thinking=%d)", len(reasoning), len(thinking))
        foot = _footer_html()
        # The answer's OWN footer line — the WebUI `turnfoot` twin (`✓ work complete ·
        # turn took 12.4s · 2 rounds · 3 steps · 1.2k tok`), carried by `chat.final`.
        # It rides the same last message as the bot footer; an old/parked frame with no
        # summary adds nothing (never an invented number).
        tfoot = _turn_foot(self.summary)
        tail = "\n\n".join(x for x in ((("<i>%s</i>" % _safe(tfoot)) if tfoot else ""), foot) if x)
        # Order guarantee (2026-11-29, operator: "the messages tool call … appear not
        # in chronological order, the final response is retained mid-through"). This
        # reply's placeholder is sent BEFORE the first tool card, and Telegram orders
        # messages by creation, so editing it in place left the answer ABOVE the cards
        # of its own turn. When anything was relayed after it, drop the placeholder and
        # let the answer go out as FRESH messages, so it lands LAST (the true order).
        if self.message_id is not None and self._relayed:
            try:
                _client.delete_message(self.chat_id, self.message_id)
                self.message_id = None
            except Exception as exc:  # noqa: BLE001 — worst case, edit in place as before
                log.warning("telegram: placeholder delete failed (%s)", exc)
        # Reserve room for the header/block so the FIRST message is never cut mid
        # tag; the answer body is split on the remaining room and every following
        # message carries plain escaped text only.
        first_room = max(200, _max_chars() - len(head) - len(block) - 200)
        parts = _split_body(body, first_room, max(200, _max_chars() - 200))
        last = len(parts) - 1
        for i, part in enumerate(parts):
            pieces = [head] if i == 0 else []
            if i == 0 and block:
                pieces.append(block)
            pieces.append(_md_html(part))
            text = "\n\n".join(p for p in pieces if p)
            if i == last and len(text) + len(tail) + 2 <= _max_chars():
                text = text + "\n\n" + tail
            elif i == last:
                self._send_html(tail)
            self._send_or_edit_html(i, text, part)
        # The turn's SOURCES — the WebUI `_attachSources` twin: an answer that used the
        # web carries `Sources · N` (the cited hits first, the fold holding the rest).
        if self._web:
            self._send_html(_sources_html(self._web, body))
        # The independent goal verdict lands right AFTER the answer — the WebUI
        # `_goalVerdictRow` position — visibly (the detail folded behind it).
        if self.goal_verdict is not None:
            self._send_html(_goal_verdict_html(*self.goal_verdict))
        _live["obj"] = None if _live.get("obj") is self else _live.get("obj")
        # 2026-12-19 (operator: "rispondimi con voce voglio sentire"): when `/voice` is
        # ON the SAME answer also goes out as a spoken voice note, synthesised by the
        # server's own local TTS (sherpa-onnx + the installed voice pack) and uploaded
        # with `sendVoice`. Best effort: a missing voice pack or ffmpeg costs the note,
        # never the answer that was already delivered above.
        if self.voice_on and not is_error:
            # Background: TTS + ffmpeg + the upload take seconds, and the text
            # answer is ALREADY delivered above — never block the turn on it.
            text_for_voice = body
            _spawn_worker(lambda: self._send_voice_note(text_for_voice))
        self._open_cards = {}
        _pump()

    def _send_voice_note(self, text):
        """Speak `text` with the server TTS and upload it as a Telegram voice note.

        The clip is converted to OGG/Opus with the same ffmpeg the inbound voice-note
        transcription already requires (`_transcribe`). Everything is best effort and
        logged: a failure must never touch the text answer the operator already got.
        """
        import subprocess
        import tempfile
        try:
            from longrun.util import tts_voices
            from longrun.util import paths as _paths
            said = tts_voices.synthesise(str(text or "").strip(), "",
                                         os.path.join(_paths.DATA_DIR, "voice_notes"))
        except Exception as exc:  # noqa: BLE001 — TTS must never cost the answer
            log.warning("telegram: voice note synthesis failed (%s)", exc)
            return
        if not said.get("ok") or not said.get("path"):
            log.warning("telegram: no voice note: %s", said.get("error"))
            return
        ogg = None
        try:
            fd, ogg = tempfile.mkstemp(prefix="tgvoice-", suffix=".ogg")
            os.close(fd)
            proc = subprocess.run(
                ["ffmpeg", "-y", "-i", said["path"], "-c:a", "libopus", "-b:a", "32k",
                 "-ar", "48000", "-ac", "1", ogg],
                capture_output=True, text=True, timeout=120)
            if proc.returncode != 0 or not os.path.isfile(ogg):
                log.warning("telegram: voice note ffmpeg failed (%s)",
                            (proc.stderr or "")[-200:])
                return
            cli = _client or client.BotClient(_token(), timeout=60)
            cli.send_voice(self.chat_id, ogg)
        except Exception as exc:  # noqa: BLE001 — the answer is already delivered
            log.warning("telegram: voice note upload failed (%s)", exc)
        finally:
            for path in (ogg, said.get("path")):
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass

    def _send_or_edit_html(self, index, html_text, plain):
        """Deliver one formatted piece; fall back to PLAIN text, never lose it.

        2026-12-05 (operator: "in telegram no la vedo piu vedo il link li"): the
        preview opt-in was DECIDED in `finish` (`self.preview`) and then lost here —
        this method called `_client.send_message` directly, so `_notify`'s
        `disable_preview=not preview` was never reached and every answer kept
        Telegram's link-only rendering. `edit_message_text` has no preview switch at
        all (Telegram refuses to re-render a link preview on edit), so a placeholder
        that must carry one is DROPPED and the answer goes out fresh instead: the
        operator asked for a picture, not an invisible edit.
        """
        want = bool(getattr(self, "preview", False))
        try:
            if index == 0 and self.message_id is not None:
                if want:
                    # An edit can never turn on a link preview: send it fresh.
                    try:
                        _client.delete_message(self.chat_id, self.message_id)
                    except Exception:  # noqa: BLE001 — then edit, better than silence
                        _client.edit_message_text(self.chat_id, self.message_id,
                                                  html_text, parse_mode="HTML")
                        self.message_id = None
                        return
                    self.message_id = None
                    _client.send_message(self.chat_id, html_text, parse_mode="HTML",
                                         disable_preview=False)
                else:
                    _client.edit_message_text(self.chat_id, self.message_id, html_text,
                                              parse_mode="HTML")
            else:
                _client.send_message(self.chat_id, html_text, parse_mode="HTML",
                                     disable_preview=not want)
        except Exception as exc:  # noqa: BLE001 — a formatting failure must not drop the text
            # A silent fallback is how a missing reasoning block stayed invisible.
            log.warning("telegram: HTML send failed (%s), plain fallback", exc)
            try:
                _client.send_message(self.chat_id, plain[: _max_chars()],
                                     disable_preview=not want)
            except Exception:  # noqa: BLE001
                log.warning("telegram: plain fallback ALSO failed", exc_info=True)

    def _send_html(self, html_text):
        try:
            _client.send_message(self.chat_id, html_text[: _max_chars()], parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            log.warning("telegram: footer send failed (%s)", exc)

    def _reasoning(self):
        """THIS turn's chain-of-thought.

        The live buffer first (it belongs to this turn), else the `reasoning` the
        agent persisted on the turn's last assistant message — the same field the
        WebUI reads, so both surfaces show the same text.
        """
        live = self.think_buf.strip()
        if live:
            return live
        return _last_reasoning()


# ------------------------------------------------------------- send helpers ---
def _bot_name():
    with _LOCK:
        bot = dict(_state.get("bot") or {})
    if not bot:
        bot = binding.load().get("bot") or {}
    return str(bot.get("first_name") or bot.get("username") or "Longrun")


def _header_html():
    return "🤖 <b>%s</b>" % _esc(_bot_name())


def _reasoning_cap():
    """Largest reasoning block we put in ONE message (half the message budget)."""
    return max(400, _max_chars() // 2)


def _quote_html(label, text, cap=None):
    """A labelled COLLAPSIBLE block — Telegram's "show more", not a text wall.

    2026-11-28 (operator: "il reason slash non mostra in telegram il thought!!!
    con menu di chiusura espansione"): `<blockquote expandable>` keeps the first
    lines visible and folds the rest behind the expand control. The body is plain
    escaped text (no nested tags, so a size cut can never leave an open entity).
    """
    body = str(text or "").strip()
    if not body:
        return ""
    limit = int(cap or _reasoning_cap())
    if len(body) > limit:
        body = body[:limit].rstrip() + "…"
    return "<b>%s</b>\n<blockquote expandable>%s</blockquote>" % (_esc(label), _md_html(body))


def _last_reasoning():
    """The `reasoning` the agent persisted on the session's last assistant message.

    ONE reader for every surface: the WebUI shows this field, `/reason` shows it
    the moment it is switched on, and `_Live._reasoning` falls back to it.
    """
    try:
        from longrun.memory import stores
        sess = stores.load_session(binding.SESSION_ID) or {}
        for m in reversed(sess.get("messages") or []):
            if m.get("role") == "assistant":
                return str(m.get("reasoning") or "")
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _footer_html():
    try:
        from longrun.memory import stores
        model = str((stores.load_session(binding.SESSION_ID) or {}).get("model") or "")
    except Exception:  # noqa: BLE001
        model = ""
    tail = "Longrun" + (" · " + model if model else "")
    return "<i>%s</i>" % _esc(tail)


def _notify(chat_id, text, parse_mode=None, preview=False):
    if _client is None:
        raise RuntimeError("channel not running")
    # 2026-12-04: `disable_preview` is passed THROUGH. It used to be omitted, so the
    # client's default (True) always won and NO link could ever show a preview —
    # the operator asked for images in chat and there was no way to say yes.
    return _client.send_message(chat_id, str(text)[:4096], parse_mode=parse_mode,
                                disable_preview=not preview)


#: Tags our OWN formatters emit (Telegram HTML, 2026-11-28). When one is present the
#: message is sent with `parse_mode="HTML"`; model/user text never takes this path
#: (it goes through `_Live`, which escapes it).
_HTML_HINT = ("<b>", "<i>", "<code>", "<pre>", "<blockquote")


def _reply(chat_id, text, parse_mode=None, preview=False):
    """Send `text` to `chat_id`; an EMPTY text sends nothing (the relay covers it).

    2026-11-28 (operator: "perché in generale telegram ha questo formato orrendo del
    testo? … soprattutto quando si usano comandi o tools"): a body carrying OUR markup
    is sent as Telegram HTML — bold headers, `<code>` for ids/values and a
    `<blockquote expandable>` for a long justification. A malformed entity can never
    lose the message: the send is retried as plain text.
    """
    text = str(text or "")
    if not text.strip():
        return
    mode = parse_mode or ("HTML" if any(t in text for t in _HTML_HINT) else None)
    # 2026-12-04: an image the operator ASKED for travels as a real photo; every
    # other link stays a plain hyperlink (the default the operator wants).
    if preview:
        try:
            _send_local_images(chat_id, text)
        except Exception:  # noqa: BLE001 — a photo must never cost the message
            pass
    try:
        if mode == "HTML":
            for chunk in _html_chunks(text, _max_chars()):
                _notify(chat_id, chunk, parse_mode=mode, preview=preview)
        else:
            for chunk in _chunks(text, _max_chars()):
                _notify(chat_id, chunk, preview=preview)
    except Exception:  # noqa: BLE001 — a bad entity must never drop the message
        try:
            for chunk in _chunks(_strip_tags(text) if mode else text, _max_chars()):
                _notify(chat_id, chunk)
        except Exception:  # noqa: BLE001
            pass


#: `[[img]]` / `[[preview]]` in an answer, and the image paths it points at.
_PREVIEW_MARK = re.compile(r"\[\[\s*(?:img|image|preview|anteprima)\s*\]\]", re.I)
_IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")


def _image_urls(text):
    """Every http(s) URL in `text` whose PATH ends in an image extension.

    2026-12-05 (operator: "ora la vedo nella webui ma in telegram no vedo il link"):
    a URL is not a local path, so `_send_local_images` used to skip it and Telegram
    was left to its own link-preview scraper — which needs `disable_preview=False`
    AND a page whose Open-Graph metadata it likes, so a bare CDN image (a resize
    query, no HTML) often produced nothing at all. Downloading it ourselves and
    sending the BYTES makes the two surfaces agree, because the same picture is then
    what WebUI draws.

    The extension test runs on the URL's PATH (query and fragment stripped), matching
    `_isImage` in the SPA: `photo.jpeg?w=1200` is an image, `page?file=a.jpg` is not.
    """
    out = []
    # Take the URL WHOLE, then judge it. Putting the extension INSIDE the regex was
    # measured wrong: `…jpeg?auto=compress&w=1200` matched only up to `&w`, because
    # the pattern needed an extension at the END of the match and the engine
    # backtracked into the query string. One rule, applied to the path afterwards.
    for raw in re.findall(r"https?://[^\s<>\"']+", text, re.I):
        url = raw.strip().rstrip(".,;:)")
        path = url.split("#")[0].split("?")[0].lower()
        if path.endswith(_IMG_EXT):
            out.append(url)
    return out


def _fetch_image(url, max_bytes=50 * 1024 * 1024):
    """Download ONE image URL to a temp file; None when it is not a usable image.

    Deliberately literal: no proxy, no size header trusted, and the CONTENT is
    checked (the first bytes must look like an image) because the extension in the
    URL is a claim. Anything else returns None and the link stays a link — a failed
    preview must never cost the message.
    """
    try:
        req = urllib.request.Request(str(url), headers={"User-Agent": "longrun/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if ctype and not ctype.startswith("image/"):
                return None
            data = resp.read(max_bytes + 1)
    except Exception:  # noqa: BLE001 — an unreachable preview is not an error
        return None
    if not data or len(data) > max_bytes:
        return None
    # Sniff the magic bytes: a 200 with an HTML error page must not become a photo.
    head = data[:16]
    if not (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8")
            or head.startswith(b"GIF8") or head.startswith(b"RIFF")
            or head.startswith(b"BM") or head.startswith(b"II*\x00")
            or head.startswith(b"MM\x00*")):
        return None
    suffix = ".png" if head.startswith(b"\x89PNG") else (
        ".jpg" if head.startswith(b"\xff\xd8") else ".img")
    try:
        fd, tmp = tempfile.mkstemp(prefix="tgimg-", suffix=suffix)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return tmp
    except Exception:  # noqa: BLE001
        return None


def _send_local_images(chat_id, text):
    """Upload every image the answer points at as a REAL photo.

    Two doors, one result: a LOCAL path is uploaded from disk, an http(s) URL is
    DOWNLOADED first and then uploaded. Only the types `/api/fs/raw` would show inline
    travel, so the bot cannot be turned into a door for `text/html` or an SVG script
    container. A path that does not exist, is too big, is not an image, or a URL that
    does not answer with image bytes is skipped in silence: the link in the message is
    still there and remains the honest answer.
    """
    if _client is None:
        return
    for raw in re.findall(r"[^\s<>\"']+%s" % "|".join(_IMG_EXT), text, re.I):
        path = raw.strip().rstrip(".,;:)")
        if path.startswith(("http://", "https://")):
            continue                      # URLs take the _image_urls door below
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > 50 * 1024 * 1024:
                continue
        except OSError:
            continue
        try:
            _client.send_photo(chat_id, path, caption=os.path.basename(path))
        except Exception:  # noqa: BLE001 — one photo must not stop the rest
            continue
    for url in _image_urls(text):
        tmp = _fetch_image(url)
        if not tmp:
            continue
        try:
            _client.send_photo(chat_id, tmp, caption=os.path.basename(url.split("?")[0]))
        except Exception:  # noqa: BLE001 — one photo must not stop the rest
            continue
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _answer_callback(cq_id, text):
    if _client is None or not cq_id:
        return
    try:
        _client.answer_callback_query(cq_id, text=text or None)
    except Exception:  # noqa: BLE001
        pass
