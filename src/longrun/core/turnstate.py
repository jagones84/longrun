#!/usr/bin/env python3
"""Durable per-session TURN checkpoint: what the session was in the middle of.

Operator (2026-12-13): *"IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE DI
NINETE NESSUN GOAL NESSUN RESUME NESSUN NULLA DI NULLA … tutto ciò che stava
facendo la sessione va salvato da qualche parte (data? dove sono le sessioni
storate — sono databases immagino)."*

Where sessions live: `data/sessions/<sid>.json` — one JSON file per session,
rewritten atomically on EVERY message and EVERY tool card (never a database;
`data/events.db` is the event log only). So the transcript already survives a
restart byte for byte.

What did NOT survive: the TURN that owns the transcript. Its state — loop
round, work-step budget, nudges spent, and the tool call in flight — lived
only in the process. A restart threw it away, and recovery rebuilt the turn
from a fake `[Harness restart]` user message: fresh counters, re-done steps,
"0.0s" folds, error banners.

This module is the other half of the durability. At every step boundary the
turn loop writes `data/turnstate/<sid>.json` (atomic, best-effort). After ANY
death — a graceful drain, SIGTERM, a crash, kill -9 — boot reads it and
re-enters the SAME turn with the SAME counters: no fake user message, no
error banner, no new fold. A tool call that was dispatched when the process
died stays recorded as `pending_tool`: boot tells the model its result is
unknown and the tool is re-run instead of the model guessing.

`state` is `"running"` while the loop is live and `"parked"` after a clean
drain (shutdown requested — the loop stopped at the NEXT step boundary, never
mid-step). Both are continuable; `drop()` removes the file when the turn ends
normally, so a file on disk always means "a turn was here".

Nothing here may break a turn: every write is best-effort.
"""
import os
import time

from longrun.util import fswrite
from longrun.util.paths import DATA_DIR

_DIR = os.path.join(DATA_DIR, "turnstate")

#: The states boot knows how to continue. Anything else is "no turn".
LIVE_STATES = ("running", "parked")

#: 2026-12-31: how long a checkpoint's origin stays adoptable by a `begin()` that
#: passes no origin. The worker opens the checkpoint at the turn's first instant and
#: `agent.chat_once` re-begins it a moment later — a same-turn re-begin is
#: milliseconds. A checkpoint NOT touched within this window belongs to a DIFFERENT,
#: already-ended turn, so its `started_ts` must never be reused (the observed
#: "a later run reuses the previous turn's started_ts"). A RESUMED turn passes its
#: origin EXPLICITLY, so the window never affects the continuous-clock resume path.
PRESERVE_WINDOW_SECS = 30.0


def _path(sid):
    sid = str(sid or "").strip()
    if not sid or not sid.replace("-", "").replace("_", "").isalnum():
        return None
    return os.path.join(_DIR, sid + ".json")


def _write(sid, data):
    p = _path(sid)
    if not p:
        return
    data["sid"] = str(sid)
    # 2027-01-02 (pin b858bc06742c B1, flaked 4/5 on a fast re-stamp): the
    # re-stamp at resume delivery writes a FRESH interruption identity, so a
    # write inside the same millisecond must still advance `ts`.
    _ts = round(time.time(), 3)
    try:
        _prev = float(data.get("ts") or 0)
    except (TypeError, ValueError):
        _prev = 0.0
    if _ts <= _prev:
        _ts = round(_prev + 0.001, 3)
    data["ts"] = _ts
    try:
        fswrite.write_json(p, data)
    except Exception:  # noqa: BLE001 — bookkeeping must never break a turn
        pass


def begin(sid, iters=0, work_steps=0, total_work_steps=0, nudges=0, started_ts=None,
          tools_completed=None):
    """Open the turn's checkpoint (counters start at zero for a fresh turn).

    `started_ts` (2026-12-26, operator: *"the turn time … resets at restart …
    shall be continuous"*): the turn's ORIGINAL start time. A fresh turn passes
    None (stamped now); a RESUMED turn passes the origin it already had, so its
    whole-turn elapsed time survives the restart and keeps counting. Returns the
    origin actually used, so the caller's own clock adopts the SAME instant.

    2026-12-31 (operator): when no origin is passed, PRESERVE an origin already on
    the checkpoint. The worker opens the checkpoint at the turn's first instant and
    `agent.chat_once` re-begins it a moment later; without this the origin moved
    forward and the "Worked for" clock (and `chat.done.duration_s`) started late.
    A genuinely new turn has no file (`drop()` removed it at the last turn's end),
    so it still stamps now.
    """
    _o = None
    if started_ts:
        try:
            _o = float(started_ts)
        except (TypeError, ValueError):
            _o = None
    if _o is None:
        _prev_rec = load(sid) or {}
        _prev = _prev_rec.get("started_ts")
        try:
            _written = float(_prev_rec.get("ts") or 0)
        except (TypeError, ValueError):
            _written = 0.0
        # Adopt the existing origin ONLY for a same-turn re-begin (see
        # PRESERVE_WINDOW_SECS). A checkpoint that has not been touched within the
        # window is a DIFFERENT, already-ended turn: never inherit its origin.
        if _prev and (time.time() - _written) <= PRESERVE_WINDOW_SECS:
            try:
                _o = float(_prev)
            except (TypeError, ValueError):
                _o = None
    if _o is None:
        _o = time.time()
    # `tools_completed` (2027-01-02, telegram run 987be2022ff4): tools that
    # COMPLETED mid-round, counted at the completion door
    # (`clear_pending_tool`). A resumed turn passes its durable value back
    # in; a same-turn re-begin (worker -> chat_once, no value passed)
    # preserves the on-disk count instead of resetting it. Only a fresh
    # turn (no checkpoint on disk) starts at 0.
    _tc = tools_completed
    if _tc is None:
        _tc = (load(sid) or {}).get("tools_completed")
    try:
        _tc = int(_tc or 0)
    except (TypeError, ValueError):
        _tc = 0
    _write(sid, {"state": "running", "iters": int(iters or 0),
                 "work_steps": int(work_steps or 0),
                 "total_work_steps": int(total_work_steps or 0),
                 "nudges": int(nudges or 0), "pending_tool": None,
                 "tools_completed": _tc,
                 "started_ts": round(_o, 3)})
    return _o


def checkpoint(sid, *, iters=None, work_steps=None, total_work_steps=None,
               nudges=None, pending_tool=..., state=None, tools_completed=None):
    """Persist the loop's counters (call at every step boundary).

    Only the fields passed are written — pass `pending_tool=None` explicitly
    to clear it (the default `...` means "leave as it is").
    """
    cur = load(sid) or {}
    if iters is not None:
        cur["iters"] = int(iters)
    if work_steps is not None:
        cur["work_steps"] = int(work_steps)
    if total_work_steps is not None:
        cur["total_work_steps"] = int(total_work_steps)
    if nudges is not None:
        cur["nudges"] = int(nudges)
    if pending_tool is not ...:
        cur["pending_tool"] = pending_tool
    if state is not None:
        cur["state"] = state
    if tools_completed is not None:
        cur["tools_completed"] = int(tools_completed)
    cur.setdefault("state", "running")
    _write(sid, cur)


def park(sid):
    """Mark a clean drain stop: the turn is parked, never killed."""
    checkpoint(sid, state="parked")


def pending_tool(sid, tool, args):
    """Record a tool dispatch BEFORE it runs (result unknown if we die now)."""
    try:
        checkpoint(sid, pending_tool={"tool": str(tool),
                                      "args": args if isinstance(args, dict) else {},
                                      "dispatched_ts": round(time.time(), 3)})
    except Exception:  # noqa: BLE001
        pass


def clear_pending_tool(sid):
    """The tool returned and its card is durable — no longer unknown.

    Also counts the completion (2027-01-02, telegram): this is the ONE
    door every executed tool passes through after its card persists, so
    the count reaches disk mid-round — a turn killed while blocked in
    the NEXT tool still proves it made progress since the last boot.
    """
    cur = load(sid) or {}
    # Only a REAL dispatch counts: a clear with nothing pending is a
    # spurious/idempotent call and must not fabricate progress.
    if cur.get("pending_tool"):
        try:
            _tc = int(cur.get("tools_completed") or 0) + 1
        except (TypeError, ValueError):
            _tc = 1
    else:
        _tc = cur.get("tools_completed")
    checkpoint(sid, pending_tool=None, tools_completed=_tc)


def load(sid):
    """The session's turn checkpoint, or None (never a stale raise)."""
    p = _path(sid)
    if not p:
        return None
    try:
        import json
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 — a missing/corrupt file means "no turn"
        return None


def live(sid):
    """True when a turn checkpoint exists in a continuable state."""
    cur = load(sid)
    return bool(cur) and cur.get("state") in LIVE_STATES


def resumable():
    """`sid -> checkpoint` for every session with a live turn ({} when none)."""
    out = {}
    try:
        names = os.listdir(_DIR)
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json"):
            continue
        sid = fn[:-5]
        cur = load(sid)
        if cur and cur.get("state") in LIVE_STATES:
            out[sid] = cur
    return out


def drop(sid):
    """The turn ended normally — forget its checkpoint."""
    p = _path(sid)
    if not p:
        return
    try:
        os.remove(p)
    except OSError:
        pass
