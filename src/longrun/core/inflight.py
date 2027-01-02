#!/usr/bin/env python3
"""Durable record of the turns that are RUNNING right now (2026-11-10).

Operator: *"dopo un hard restart da systemd l'harness dovrebbe capire che è stato
fatto il restart e inviare messaggi alle sessioni bloccate dal restart che stavano
in RUN … un file di log deve aver real time salvato i running process e al riavvio
deve esser letto e mandato comando alle sessioni specifiche interrotte dal restart
(solo per restart, no per chiusura)."*

`_ACTIVE_CHAT` is process memory, so a restart erases it. This module mirrors it
to `data/inflight_turns.json` at every `turn_begin` / `turn_end` (the ONE bracket
every turn already uses: stream, sync, agent run, MCP), and on boot
`recover()` reads it and hands a continuation message to each session whose turn
never ended.

Restart vs closure: SIGTERM writes `data/last_stop.json`. At boot a marker that is
OLDER than `restart_resume_window_secs` means the operator stopped the service on
purpose (no resume); a fresh marker means `systemctl restart` (resume); no marker
at all means crash / kill -9 (resume).

Idempotence (2026-12-13): a resume is delivered AT MOST ONCE per interruption.
`recover()` skips a session whose last `RESUMED_SEARCH_N` messages already carry a
resume marker, the `RESUME_MARK` text included — the old tail-only check forgot the
marker once it scrolled out of the last 3 messages, so the SAME interruption resumed
again and the session never went idle. A durable guard `data/inflight_resumed.json`
(sid -> the resumed record's `ts`) backs this: a record whose `ts` was already
delivered is skipped, so even a lost transcript cannot re-loop the continuation.

Staleness bound (2026-12-20): a checkpoint or orphan stamp whose last
activity predates the shutdown by more than `STALE_FLOOR_SECS` is not a turn
the dying process was running — it is a leftover that was never dropped, and
resuming it resurrects an idle session (measured live: team sessions idle
for days, `interrupted` stamps dated 2026-12-17/18, all resumed at the
2026-12-20 00:28 boot and shown as "9 run"). Stale candidates are skipped
AND dropped/cleared, so they cannot re-enter at the next boot either; the
transcripts stay intact, so nothing is lost.

Re-interruption (2027-01-01): a resume DELIVERY does not consume the
interruption. The mark in `inflight_resumed.json` names the interruption
that was resumed, and a turnstate delivery RE-STAMPS the checkpoint, so a
continuation killed before its first persisted step reads at the next boot
as a NEW interruption (fresh `ts`, counters unmoved) and is resumed again —
never skipped as "already resumed" while its journal turn is still open.
Deliveries are generation-tracked against the turn's counters: a delivery
that finds the counters exactly where the previous one left them is a
zero-progress retry, and past `zero_progress_max` of those the turn is
closed LOUDLY (`_resume_exhausted`: banner + journal event + autodebug
entry) instead of being retried — or skipped — in silence. Before this, a
resumed turn killed pre-step (architect, 2027-01-01 05:54) kept
`ts` == mark forever and NINE consecutive boots skipped it silently while
its checkpoint still said `running`.

Nothing here may break a turn: every write is best-effort.
"""

import json
import os
import threading
import time

from longrun.util import fswrite
from longrun.util.paths import DATA_DIR

INFLIGHT = os.path.join(DATA_DIR, "inflight_turns.json")
STOP_MARK = os.path.join(DATA_DIR, "last_stop.json")
# 2026-12-13: the IDEMPOTENCE guard. `recover()` used to re-deliver the continuation
# for the SAME interruption whenever the tail marker scrolled out of the last 3
# messages, so a session looped (measured: `[Harness restart]` delivered 3× in 15 min,
# each delivery starting a turn). This durable map records `sid -> <record ts>` at the
# moment a resume is delivered; a later `recover()` skips a record whose `ts` is
# already recorded (same interruption).
RESUMED = os.path.join(DATA_DIR, "inflight_resumed.json")
#: How far back `recover()` searches a session's messages for an earlier resume marker.
RESUMED_SEARCH_N = 50
#: Bound on the durable guard map, so it cannot grow without limit.
RESUMED_KEEP = 500

#: 2026-12-20: floor of the staleness bound in `recover()`. A turn live at
#: shutdown shows activity — a checkpoint write at a step boundary, the
#: drain's park, or a pending tool dispatch — within this many seconds of
#: the stop; the effective bound is max(restart_resume_window_secs, this).
STALE_FLOOR_SECS = 900.0

_LOCK = threading.Lock()

RESUME_MARK = "[Harness restart]"

#: 2026-01-01: the resume turn is authored by the HARNESS (a restart), never by
#: the operator. It rode a bare `role:"user"` row, so the WebUI painted a YOU
#: bubble over words he never typed. `RESUME_SENDER` names it in the CONTENT
#: (one template: `util.provenance.HARNESS_ENVELOPE`) and in the row meta.
RESUME_SENDER = "harness-restart"

RESUME_TEXT = (
    "[harness] from " + RESUME_SENDER + ": "
    + RESUME_MARK + " The service was restarted while a turn was running in this "
    "session (interrupted at %s). Continue the task from where it stopped: read the "
    "conversation and the tool results above, do not repeat steps that already "
    "succeeded, and finish the work. If it was already finished, answer with the "
    "final result."
)


def is_resume_text(text):
    """True when `text` is the continuation THIS module delivers (2026-11-15).

    The chat loop treats an operator message that opens with a stale plan as a
    PIVOT (JAG-189): the new request outranks the plan, so the old steps are not
    forced. That exception was also swallowing our own restart continuation, and
    an interrupted task then resumed as "leaving steps OPEN is fine". The module
    that WRITES the marker owns reading it, so the two can never disagree.
    """
    _body = str(text or "").lstrip()
    # 2026-01-01: the delivered text now carries a sender envelope before the
    # marker (`[harness] from harness-restart: [Harness restart] ...`); the
    # reader strips it so an old transcript AND a stamped one both read as the
    # restart continuation.
    try:
        from longrun.util import provenance as _prov
        _body = _prov.strip_sender(_body).lstrip()
    except Exception:  # noqa: BLE001 — an unreadable codec keeps the raw text
        pass
    return _body.startswith(RESUME_MARK)


def _resumed_map():
    """The durable `sid -> ts` guard of interruptions already resumed ({} when none)."""
    data = _read(RESUMED)
    return data if isinstance(data, dict) else {}


def _resumed_entry(raw):
    """Normalise one `inflight_resumed.json` value to (ts, count, progress).

    Legacy values are a bare number: the `ts` of the interruption that was
    resumed, written before deliveries carried a generation count — read as
    count=1 with unknown progress. Generation-tracked values are a dict
    written by `_mark_resumed` on the turnstate path. (None, 0, None) when
    there is no usable record. Never raises.
    """
    if isinstance(raw, dict):
        try:
            ts = float(raw.get("ts") or 0) or None
        except (TypeError, ValueError):
            ts = None
        try:
            count = int(raw.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        prog = raw.get("progress")
        if isinstance(prog, (list, tuple)) and len(prog) in (2, 3):
            try:
                # Legacy 2-element marks (iters, total) pad tools_completed=0:
                # they predate the counter, so 0 is their exact meaning.
                prog = (int(prog[0]), int(prog[1]),
                        int(prog[2]) if len(prog) == 3 else 0)
            except (TypeError, ValueError):
                prog = None
        else:
            prog = None
        return ts, count, prog
    try:
        ts = float(raw or 0) or None
    except (TypeError, ValueError):
        ts = None
    return ts, (1 if ts is not None else 0), None


def _mark_resumed(sid, ts, count=None, progress=None, stamped=None):
    """Record that `sid`'s interruption (record `ts`) was resumed (never raises).

    With `count`/`progress` (the turnstate delivery path) the record also
    carries the delivery generation and the turn counters seen at delivery,
    so a later boot can tell a resume that RAN (its counters advanced) from
    one that died before its first persisted step (2027-01-01). With
    `stamped` it records the re-stamped checkpoint ts this delivery wrote, so
    a second recover() whose checkpoint still carries that stamp is recognised
    as the SAME attempt: only an open journal verdict lets it retry (pins
    cc40c404a6c7 F1 / eb46bf19847d A4, 2027-01-02). Without them the legacy
    bare-`ts` shape is kept.
    """
    sid = str(sid or "").strip()
    if not sid or ts is None:
        return
    try:
        with _LOCK:
            data = _resumed_map()
            if count is None:
                data[sid] = ts
            else:
                data[sid] = {"ts": ts, "count": int(count),
                             "stamped": (float(stamped)
                                         if stamped is not None else None),
                             "progress": ([int(progress[0]), int(progress[1]),
                                           int(progress[2]) if len(progress) > 2 else 0]
                                          if progress is not None else None)}
            if len(data) > RESUMED_KEEP:
                for k in sorted(data, key=lambda k: _resumed_entry(data.get(k))[0] or 0)[:-RESUMED_KEEP]:
                    data.pop(k, None)
            _write(RESUMED, data)
    except Exception:  # noqa: BLE001 — bookkeeping must never break recovery
        pass


def _resume_marker_in(messages, n=RESUMED_SEARCH_N):
    """True when the last `n` messages already carry a resume marker OR its text.

    The old tail-only check forgot the marker once it scrolled out of the last 3
    messages, so `recover()` re-delivered the SAME interruption and looped. Reading
    the message TEXT (`is_resume_text`) catches a transcript where only the delivered
    words survive and no meta key does.
    """
    for m in (messages or [])[-n:]:
        if not isinstance(m, dict):
            continue
        meta = m.get("meta") or {}
        if (meta.get("restart_resumed") or meta.get("restart_continuation")
                or meta.get("matrix_resumed") or meta.get("matrix_continuation")):
            return True
        text = m.get("content")
        if text is None:
            text = m.get("text")
        if is_resume_text(text):
            return True
    return False


#: Durable turn-lifecycle events (the journal in `events.db`). A turn OPENS with
#: `chat.run` and its tracing run with `run.start`; ANY terminal kind CLOSES it —
#: `run.end`, `chat.stream.end`, `chat.done`, `chat.error`, `turn.ended`, an
#: `*.abort`. The journal is the ONE durable record of both, so a boot asks it what
#: the dying process actually left OPEN instead of trusting a record that may be
#: stale.
#:
#: 2027-01-01 (operator, live session 0996e748, run f1791d97deb4): the first fix
#: keyed the closure on the event TYPE (`chat.done`/`turn.ended`) and missed a turn
#: that closed with `run.end` + `chat.stream.end` and NEITHER of those — the service
#: restarted at 20:43 and resumed, as a phantom run, a turn that had ENDED at 20:39
#: (its `chat.run` even reused the finished turn's `started_ts`). The gate decides
#: from the RUN LIFECYCLE now: a run is open only while its newest lifecycle event
#: is an opening one. Every closure form — present and future — is covered.
_TURN_OPEN_KINDS = ("chat.run", "run.start")
_TURN_CLOSED_KINDS = ("run.end", "chat.stream.end", "chat.done", "chat.error",
                      "turn.ended", "abort")
#: 2027-01-01 (park mandate): a PARK is a SUSPENSION, not a closure. `chat.parked`
#: records that the turn gave the floor back (a `sessions.wait` on a peer, a drain)
#: and the bracket that closes the STREAM around it (`run.end` / `chat.stream.end`,
#: SAME `turn_id`) is NOT the end of the TURN. Only a genuine closure AFTER the park
#: — `chat.done` / `turn.ended` / `chat.error` / an `*.abort` — ends it. Measured
#: (2026-12-31 23:26): `architect` parked on `sessions.wait` at 23:25:57 and was
#: stale-dropped at boot because the gate read the park's own `chat.stream.end` as a
#: closure; its peer finished at 23:27:55 and nobody ever woke it — hung forever.
_PARK_KIND = "chat.parked"
#: The kinds that bracket a PARKED turn's stream: never a closure while it sits parked.
# 2027-01-01: `chat.done` joined the bracket — the SYNC worker's `turn_end`
# publishes it for a parked turn (its `publish_done` default), where the
# stream path ships `chat.stream.end` instead. A `chat.done` that arrives
# while the turn state is parked, with no re-opening `chat.run` after the
# park, is the suspension's own closing frame, never a completion: measured
# live 2027-01-01, a 20-step turn parked at step 5, published
# chat.parked → chat.done → run.end(done), and the boot discarded it as
# already closed. A genuine completion after a resume always passes through
# the continuation's `chat.run` first (state flips back to open), so it is
# never swallowed by this rule.
_PARK_BRACKET_KINDS = ("run.end", "chat.stream.end", "chat.done")


def _kind_verdict(kind):
    """'closed' | 'open' | 'parked' | None — the lifecycle verdict of ONE event kind."""
    k = str(kind or "")
    if k == _PARK_KIND:
        return "parked"
    if k in _TURN_CLOSED_KINDS or k.endswith(".abort"):
        return "closed"
    if k in _TURN_OPEN_KINDS:
        return "open"
    return None


def _row_turn(row):
    """The `turn_id` of one journal row (`query_events` nests it, a test flattens it)."""
    try:
        if (row or {}).get("turn_id"):
            return str(row["turn_id"])
        return str(((row or {}).get("data") or {}).get("turn_id") or "") or None
    except Exception:  # noqa: BLE001 — a malformed row has no turn
        return None


def _journal_verdict(sid, query=None):
    """('closed' | 'parked' | 'open' | None, kind, ts) — the journal's last TURN verdict.

    2027-01-01 (operator, live session 65a627): a turn had ENDED normally
    (`chat.done` + `turn.ended` at 19:48:11) and the restart at 19:50:33 still
    injected "[Harness restart] The service was restarted while a turn was
    running…" and started a resume run that burned context — started 19:51:08,
    aborted by hand at 19:54. WHATEVER left the stale liveness record behind, the
    journal knew the turn was closed. So the resume path asks the journal first:
    the newest lifecycle event decides, and a terminal one means "closed".

    The verdict is the RUN LIFECYCLE (`_kind_verdict`), never one closure TYPE: a
    turn that ends with `run.end`/`chat.stream.end` and no `chat.done` is as
    CLOSED as one that ends with `turn.ended`. `None` means the journal holds no
    lifecycle event for this session (an old transcript, a fresh events.db): the
    caller keeps its previous behaviour instead of inventing a verdict. Never
    raises.

    2027-01-01 (park mandate): the verdict is computed PER TURN and is PARK-AWARE.
    The newest lifecycle row names the CURRENT turn; only that turn's own rows are
    walked (oldest first), so a NEWER turn can never re-open or re-close it. Inside
    the turn a `chat.parked` makes the state a SUSPENSION, and the park's own stream
    bracket (`run.end` / `chat.stream.end`) does not close it — only a genuine
    closure AFTER the park does. `'parked'` therefore means "continue this turn"
    (the boot resumes it through the existing `_continue_turnstate` path), never
    "stale".
    """
    try:
        if query is None:
            from longrun.core import events as _events
            query = _events.query_events
        rows = query(session=sid, limit=200) or []
    except Exception:  # noqa: BLE001 — an unreadable journal is "no verdict"
        return None, "", 0.0
    turn, selected = None, []
    for row in rows:                       # newest first
        kind = str((row or {}).get("kind") or "")
        if _kind_verdict(kind) is None:
            continue
        if turn is None:
            turn = _row_turn(row)
        if _row_turn(row) == turn:
            selected.append(row)
    if not selected:
        return None, "", 0.0
    selected.reverse()                     # the turn's own lifecycle, oldest first
    state, kind, ts = None, "", 0.0
    for row in selected:
        k = str(row.get("kind") or "")
        try:
            _t = float(row.get("ts") or 0)
        except (TypeError, ValueError):
            _t = 0.0
        v = _kind_verdict(k)
        if state == "parked" and k in _PARK_BRACKET_KINDS:
            continue                       # the park's stream bracket is not a closure
        state, kind, ts = v, k, _t
    return state, kind, ts


def _forget_closed(sid):
    """Drop every liveness trace of a session the journal says is CLOSED.

    A record, a checkpoint or an `interrupted` stamp left behind by a turn that
    ended is exactly what makes a later boot resume a phantom, and it re-enters the
    scan at EVERY boot until it is dropped. The transcript is never touched. Best
    effort: cleanup must never block recovery.
    """
    sid = str(sid or "")
    if not sid:
        return
    try:
        with _LOCK:
            data = _read(INFLIGHT)
            if sid in data:
                data.pop(sid, None)
                if data:
                    _write(INFLIGHT, data)
                else:
                    try:
                        os.remove(INFLIGHT)
                    except OSError:
                        pass
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.core import turnstate as _turnstate
        _turnstate.drop(sid)
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.memory import stores as _stores
        _sess = _stores.load_session(sid)
        if _sess and _sess.get("interrupted"):
            _sess.pop("interrupted", None)
            _stores.save_session(_sess)
    except Exception:  # noqa: BLE001
        pass


def _discard_stale(sid, kind, ts):
    """Discard a liveness record whose run the journal says is already TERMINAL.

    2027-01-01 (mandate): a record left behind by a run that already emitted a
    terminal event is stale evidence, not a live turn — it must be dropped on READ
    (never used for a resume) AND the drop recorded in the session's journal, so the
    operator can see why a boot resumed nothing. `_forget_closed` does the cleanup
    (inflight record + turnstate checkpoint + `interrupted` stamp; transcript
    untouched); the journal entry is the audit line. Best effort, never raises.
    """
    _forget_closed(sid)
    try:
        from longrun.core import events as _events
        _events.publish("inflight.stale_dropped", session=str(sid),
                        verdict_kind=str(kind or ""),
                        verdict_ts=float(ts or 0.0))
    except Exception:  # noqa: BLE001 — the audit line must never block recovery
        pass


def sweep_terminal(sid):
    """Close `sid`'s inflight record when a run reached a terminal event (2027-01-01).

    `turn_end` is the ONE choke point that already closes the record with the turn
    TOKEN on every end-of-turn path. This is the belt-and-braces for any terminal
    run event (`run.end`, `chat.stream.end`, …) that fires on a path which did NOT
    call it. It drops the record ONLY when NO turn is active for the session, so a
    NEWER turn's fresh record is never dropped (the e1a74c0b9f28 G rule). Best
    effort: a bookkeeping write must never break the feed.

    2027-01-01 (park mandate): a PARKED turn is a SUSPENSION, not a closure — the
    `run.end`/`chat.stream.end` bracket that closes a parked turn's STREAM must not
    take its liveness record away, or the boot has nothing to continue. The journal
    is asked first and a parked turn is kept.
    """
    sid = str(sid or "").strip()
    if not sid:
        return
    try:
        from longrun.core import events as _events
        if _events.turn_active(sid):
            return
    except Exception:  # noqa: BLE001 — an unreadable registry means "assume live"
        return
    try:
        _verdict, _k, _t = _journal_verdict(sid)
        if _verdict == "parked":
            return                     # a suspension keeps its record for the boot
    except Exception:  # noqa: BLE001 — an unreadable journal is "not parked"
        pass
    end(sid)


def _notify_resume(sid):
    """Say, in the UI, that what follows is a POST-RESTART RESUME.

    The legacy continuation is a user message ("[Harness restart] …") and the
    turnstate continuation is deliberately silent, so both look like an ordinary
    turn: the operator cannot tell "the harness put my turn back on its feet" from
    "something is running again by itself". ONE notice, same surface the vision /
    fallback / reasoning-retry notices use. Best effort, never breaks recovery.
    """
    msg = (RESUME_MARK + " this session's turn was interrupted by a service "
           "restart and is resuming now — nothing below is a new request.")
    try:
        from longrun.core import events as _events
        _events.publish("harness.inject", session=str(sid),
                        inject_kind="restart-resume", text=msg, role="user")
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.memory import stores as _stores
        _sess = _stores.load_session(sid)
        if _sess:
            _stores.persist_inject(_sess, "restart-resume", msg)
    except Exception:  # noqa: BLE001
        pass


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 — a missing/corrupt file is "nothing running"
        return {}


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fswrite.write_json(path, data)


def begin(sid, tok=None, started_ts=None):
    """Record that `sid` has a turn in flight now (never raises).

    `started_ts` (2026-12-26): the turn's ORIGINAL start time, carried so a
    resumed turn's elapsed time is continuous across the restart, never
    restarted at 0 from this (re-)registration instant.
    """
    sid = str(sid or "").strip()
    if not sid:
        return
    try:
        _o = float(started_ts) if started_ts else time.time()
    except (TypeError, ValueError):
        _o = time.time()
    try:
        with _LOCK:
            data = _read(INFLIGHT)
            data[sid] = {"ts": round(time.time(), 3), "pid": os.getpid(),
                         "started_ts": round(_o, 3),
                         "turn": None if tok is None else id(tok)}
            _write(INFLIGHT, data)
    except Exception:  # noqa: BLE001 — bookkeeping must never break a turn
        pass


def end(sid, tok=None):
    """Drop the record for `sid`; a newer turn's record is left alone (never raises)."""
    sid = str(sid or "").strip()
    if not sid:
        return
    try:
        with _LOCK:
            data = _read(INFLIGHT)
            rec = data.get(sid)
            if rec is None:
                return
            if tok is not None and rec.get("turn") not in (None, id(tok)):
                return
            data.pop(sid, None)
            if data:
                _write(INFLIGHT, data)
            else:
                try:
                    os.remove(INFLIGHT)
                except OSError:
                    pass
    except Exception:  # noqa: BLE001
        pass


def snapshot():
    """The sessions recorded as running ({} when none)."""
    return _read(INFLIGHT)


def note_stop(reason="exit"):
    """Mark a CLEAN stop of this process (SIGTERM / Ctrl-C), never a crash."""
    try:
        _write(STOP_MARK, {"ts": round(time.time(), 3), "pid": os.getpid(),
                           "reason": str(reason or "exit")})
    except Exception:  # noqa: BLE001
        pass


def _consume_stop():
    """Read and delete the stop marker; None when the last exit was not clean."""
    rec = _read(STOP_MARK)
    try:
        os.remove(STOP_MARK)
    except OSError:
        pass
    return rec or None


def deliberate_stop(window_secs):
    """True when the previous process was STOPPED on purpose (not restarted).

    A marker older than `window_secs` means the operator stopped the service and
    started it again later — a closure, not a restart. A fresh marker is
    `systemctl restart` (the new process came up immediately).
    """
    rec = _consume_stop()
    if not rec:
        return False
    try:
        age = time.time() - float(rec.get("ts") or 0)
    except (TypeError, ValueError):
        return False
    return age > max(0.0, float(window_secs or 0))


def _rollback_since(stop_ts):
    """True when the watchdog rolled back AFTER the recorded stop (a restart).

    2026-12-15 (drill2, measured live): a rolled-back restart always takes
    >60 s (drain + broken-boot retries + the watchdog's 60 s tick + boot), so
    the `restart_resume_window_secs` heuristic reads EVERY rollback restart
    as a "deliberate stop" and drops every parked turn (`service.resume`
    `stopped: true`, checkpoint dropped, no message). A fresh failure record
    at/after the stop marker is the watchdog's own proof this was a restart.
    """
    try:
        from longrun.core import evolution as _evo
        d = _evo.boot_failure()
        if not d:
            return False
        ts = str(d.get("ts") or "")
        try:
            epoch = int(time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")))
        except ValueError:
            return False
        return epoch >= float(stop_ts or 0)
    except Exception:  # noqa: BLE001 — an unreadable record is plain old behaviour
        return False


def clear():
    """Forget the running set (after recovery, or after a deliberate stop)."""
    try:
        os.remove(INFLIGHT)
    except OSError:
        pass


def _continue_turnstate(sid, state):
    """Re-enter a parked/running turn with its durable counters (2026-12-13).

    The continuation is SILENT: no fake user message, no error banner, no new
    fold — the turn's own user message still owns it, the counters (round,
    work budget, nudges) carry over, and the model context is rebuilt from the
    durable transcript the turn flushed at every step boundary. A tool that
    was in flight when the process died is announced once by chat_once's
    resume path and re-run — never guessed.

    Mirrors the chat worker's bracket (turn lock + turn_begin/turn_end), so a
    user message sent into the session while the continuation runs waits its
    turn instead of racing it. Never raises; the bracket always closes.

    A resumed turn that RAISES is not silent (2026-12-14, item 7): the operator
    saw a pinned session stop with no reason — the old code dropped the
    checkpoint but persisted no reply and published no terminal error, then
    `turn_end` published `chat.done`, so the UI closed the turn as if it had
    finished. The failure now leaves the SAME trace the chat worker does: an
    explicit `⚠️ error: <reason>` reply in the transcript, a `chat.error`
    terminal event, and NO misleading `chat.done` (`publish_done=False`).
    """
    try:
        from longrun.core import events as _events
        from longrun.memory import stores as _stores
        from longrun.agent import agent as _ag
        from longrun.core import turnstate as _turnstate
    except Exception:  # noqa: BLE001 — a continuation that cannot start is skipped
        return
    lock = None
    tok = None
    failed = False
    _resumed_sess = None
    _resumed_result = None
    _resumed_goal = False
    try:
        lock = _events.turn_lock(sid)
        lock.acquire()
        # 2026-12-26: re-open the bracket at the turn's ORIGINAL start, taken from
        # the durable checkpoint, so the resumed turn's elapsed time is continuous
        # across the restart instead of restarting at 0 (operator: "shall be
        # continuous"). A checkpoint without the key falls back to now.
        tok = _events.turn_begin(sid, started_ts=(state or {}).get("started_ts"))
        sess = _stores.load_session(sid)
        if sess is None:
            return
        # 2026-12-12 (operator): a goal that is ACTIVE stays in goal mode across
        # a restart — a restart is TRANSPORT, never a decision. A paused goal
        # is not resurrected.
        goal_mode = False
        try:
            from longrun.plan import goal as _goal_mod
            rec = _goal_mod.load(sid)
            goal_mode = bool(rec and rec.get("status") == "active")
        except Exception:  # noqa: BLE001 — no readable record means no goal mode
            pass
        # The SAME user text the transcript already holds: `assemble_turn` drops
        # the stored copy and appends it once, so no duplicate row is created.
        last_user = ""
        for m in reversed(sess.get("messages") or []):
            if isinstance(m, dict) and m.get("role") == "user" \
                    and isinstance(m.get("content"), str):
                last_user = m["content"]
                break
        # JAG-51: the pre-turn boundary. If the resumed turn dies before an
        # assistant reply lands, `ensure_reply_persisted` below detects it on
        # the SAME mark the chat worker uses (`session_mark`).
        since = _stores.session_mark(sess)
        try:
            _raw = _ag.chat_once(sess, last_user, model=sess.get("model"),
                                 autonomous=goal_mode, goal_mode=goal_mode,
                                 resume=state)
            _resumed_result = (_raw[0] if isinstance(_raw, tuple)
                               and _raw else _raw)
            _resumed_sess = sess
            _resumed_goal = goal_mode
        except Exception as e:  # noqa: BLE001 — the turn ended in error
            failed = True
            reason = str(e) or e.__class__.__name__
            # Forget the checkpoint: an errored turn must not be resurrected by
            # a later boot (same rule as the httpapi error paths). Do it BEFORE
            # ensure_reply_persisted: a leftover `parked` state makes the helper
            # skip the error turn ("the reply lands after boot") and the reason
            # would vanish again.
            try:
                _turnstate.drop(sid)
            except Exception:  # noqa: BLE001
                pass
            # JAG-51 parity with the chat worker (httpapi.py:1106): the operator
            # ALWAYS sees why the resumed turn stopped — an explicit error reply
            # in the transcript, never a silent idle.
            try:
                _fresh = _stores.load_session(sid) or sess
                _stores.ensure_reply_persisted(_fresh, since, error=reason,
                                               model=sess.get("model"))
            except Exception:  # noqa: BLE001 — a persistence failure must not crash recovery
                pass
            # ...and a terminal `chat.error` (the frame the stream/Telegram paths
            # treat as the failed turn's end). `turn_end` must NOT then publish a
            # misleading `chat.done` for this turn (see the finally below).
            try:
                _events.publish("chat.error", session=sid, error=reason,
                                stored=True)
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001 — one session must not stop the others
        pass
    finally:
        try:
            if tok is not None:
                # `publish_done=False` on a FAILED turn: `chat.error` is already
                # the terminal frame, and a second `chat.done` would close the
                # turn as if it had finished (the silent death this fixes).
                # 2027-01-01: the same suppression for a PARKED turn — the
                # continuation parked again on a drain (a restart inside a
                # resumed turn), and a `chat.done` here would close the
                # suspension in the journal exactly like the sync path's did.
                _parked = (isinstance(_resumed_result, dict)
                           and bool(((_resumed_result.get("meta") or {})
                                     .get("parked_by_shutdown"))))
                _events.turn_end(sid, tok,
                                 publish_done=not failed and not _parked)
        except Exception:  # noqa: BLE001
            pass
        try:
            if lock is not None:
                lock.release()
        except Exception:  # noqa: BLE001
            pass
        # d28ea72b2601: a restart-resumed turn reaches the SAME remains gate
        # as the chat worker (httpapi finally) — except goal turns, which the
        # goal supervisor owns. Fail-open: never wedge recovery.
        if not failed and not _resumed_goal and _resumed_sess is not None:
            try:
                from longrun.core import httpapi as _httpapi
                # The resumed close is THIS turn's close: pass the turn's real
                # start (the durable checkpoint origin) so REMAINS reconciliation
                # reads THIS turn's journal rows. Without it the resumed path
                # re-scanned the last 600 journal rows as if they were today's
                # failures — the recurring-voice generator (one-entity-one-state).
                _call_kw = {}
                try:
                    _since = float((state or {}).get("started_ts")
                                   or (state or {}).get("ts") or 0)
                    if _since > 0:
                        _call_kw["since"] = _since
                except (TypeError, ValueError):
                    pass
                _httpapi.continue_remains_after_turn(
                    _resumed_sess, result=_resumed_result, **_call_kw)
            except Exception:  # noqa: BLE001
                pass


def _unkept_promise(sess):
    """True when the transcript tail is the sweep's OWN unkept promise.

    2026-12-31: the sweep no longer WRITES that notice (an interrupted turn
    resumes in place, no banner) — but the transcripts of earlier boots still
    end on it, so this guard stays for them: a session whose tail is the LEGACY
    notice "the harness resumes it automatically when it can" was never
    continued, so its stamp is not a leftover to expire — whatever the stamp's
    age. The resurrected sessions of 2026-12-20 did NOT end on the notice (their
    tails were continuation markers or finished answers), so the staleness bound
    below still drops those (pin 93c81b7537a6 C/F).
    """
    msgs = (sess or {}).get("messages") or []
    if not msgs:
        return False
    last = msgs[-1] or {}
    if last.get("role") != "assistant":
        return False
    meta = last.get("meta") or {}
    notice = bool(meta.get("interrupted")
                  or meta.get("error_detail") == "interrupted-by-restart"
                  or "resumes it automatically" in str(last.get("content") or ""))
    if not notice:
        return False
    # The promise only exists where a user turn was left half-done.
    return any((m or {}).get("role") == "user" for m in msgs[:-1])


def _write_cannot_resume(sess, reason):
    """The ONE honest banner: an interrupted turn could NOT be resumed (2026-12-31).

    Written ONLY when a resume is genuinely impossible (a deliberate stop, an
    exhausted resume window) and it NAMES the exact reason — never for a
    successful auto-resume, which needs no banner at all.
    """
    try:
        from longrun.memory import stores as _stores
        text = ("previous turn was interrupted by a service restart and could not "
                "be resumed automatically (%s). Send a new message to continue."
                % reason)
        _stores.append_message(sess, "assistant", _stores.ERROR_PREFIX + text,
                               meta={"error": True,
                                     "error_detail": "interrupted-unresumable",
                                     "interrupted": True})
    except Exception:  # noqa: BLE001 — a notice must never break recovery
        pass


def _resume_exhausted(sid, generations, *, load=None):
    """Close a turn that restarts could not move — LOUDLY (2027-01-01).

    The zero-progress bound in `recover()` was reached: the turn was resumed
    `generations` times and every continuation died before persisting a
    single step. Retrying forever would burn a model call at every boot in
    silence, and skipping it silently was the original defect — so the turn
    is closed with the full trace a failure owes the operator: the honest
    in-session banner (`_write_cannot_resume`), a journal event, an
    autodebug register entry (the self-repair queue — the remains vehicle
    for harness defects), and the checkpoint dropped so no later boot
    re-enters it. Never raises.
    """
    reason = ("resumed %d times across restarts without completing a single "
              "step — the harness stopped retrying" % int(generations or 0))
    try:
        if load is None:
            from longrun.memory import stores as _stores0
            load = _stores0.load_session
        _sess = load(sid)
    except Exception:  # noqa: BLE001 — an unreadable session still gets the rest
        _sess = None
    if _sess:
        _write_cannot_resume(_sess, reason)
    try:
        from longrun.core import events as _events
        _events.publish("inflight.resume_exhausted", session=str(sid),
                        generations=int(generations or 0))
    except Exception:  # noqa: BLE001 — the audit line must never block recovery
        pass
    try:
        from longrun.agent.agent import register_autodebug_crossing
        register_autodebug_crossing(
            str(sid), "restart-resume-zero-progress", int(generations or 0),
            "Turn resumed %d times across restarts without a persisted step"
            % int(generations or 0),
            "Boot recovery kept re-delivering the turn's continuation and "
            "every continuation died before its first persisted step; the "
            "harness closed the turn loudly instead of retrying in silence.",
            "inflight.recover zero-progress bound reached (session %s)" % sid,
            "An interrupted turn that can never make progress across "
            "restarts would otherwise burn a model call at every boot, "
            "invisibly.",
            "The continuations die before the first step boundary — the "
            "cause is environmental (restart cadence, boot contention, "
            "context size) or a crash in the resumed turn's first step.",
            "Read the session journal around the restarts; if the turn "
            "must continue, send it a message — a fresh turn starts from "
            "the transcript.",
            "inflight.recover zero-progress guard",
            failure_mode="unaware_of_termination")
    except Exception:  # noqa: BLE001 — registering must never break recovery
        pass
    try:
        from longrun.core import turnstate as _turnstate
        _turnstate.drop(sid)
    except Exception:  # noqa: BLE001
        pass


def _resume_turnstate(sid, info, _ts, *, active, load, mark, stale_before,
                      zero_progress_max, out):
    """Continue a CHECKPOINTED turn — the turnstate branch of `recover()`.

    Records the outcome in `out` ("resumed" or "skipped"); the candidate is
    always fully handled here. Split out of `recover()` so the boot sweep
    keeps one readable decision per candidate (cohesion ratchet).
    """
    from longrun.core import turnstate as _turnstate
    _mark_ts, _mark_count, _mark_prog = mark
    # 2026-12-20: staleness bound (see the module docstring). The
    # checkpoint's activity is its own last write or the dispatch of
    # the tool still in flight, whichever is newer; older than the
    # bound means a leftover turn, not a live one. Skip AND drop it —
    # left on disk it resurrects the session at every restart.
    _act = 0.0
    try:
        _act = float(_ts.get("ts") or 0)
    except (TypeError, ValueError):
        _act = 0.0
    try:
        _act = max(_act, float(
            (_ts.get("pending_tool") or {}).get("dispatched_ts") or 0))
    except (TypeError, ValueError):
        pass
    if _act and _act < stale_before:
        try:
            _turnstate.drop(sid)
        except Exception:  # noqa: BLE001 — cleanup never blocks recovery
            pass
        out["skipped"].append({
            "session": sid,
            "why": "stale checkpoint — turn not live at shutdown"})
        return
    try:
        if active(sid):
            out["skipped"].append({"session": sid, "why": "already running"})
            return
    except Exception:  # noqa: BLE001
        pass
    # 2027-01-01 (architect): generation bookkeeping for THIS delivery.
    # Progress is judged on the turn's own counters — the only values
    # that advance exclusively at a persisted step boundary. A delivery
    # that finds the counters exactly where the previous delivery left
    # them is a ZERO-PROGRESS retry: the resumed turn died before its
    # first persisted step. Zero-progress retries are bounded
    # (`zero_progress_max`): past the bound the turn is not silently
    # skipped — it is closed LOUDLY by `_resume_exhausted` (banner +
    # journal event + autodebug entry, checkpoint dropped). A delivery
    # that finds ADVANCED counters resets the count: a turn that keeps
    # making progress across restarts is resumed at every boot, which
    # is the design goal — runs survive restarts.
    # tools_completed (2027-01-02, telegram): completions counted mid-round
    # at clear_pending_tool — a turn killed while blocked in its next tool
    # (job.wait) never reaches the next loop-head checkpoint, so without
    # this element every productive continuation read as zero-progress.
    def _safe_int(v):
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0
    _prog = (_safe_int(_ts.get("iters")),
             _safe_int(_ts.get("total_work_steps") or _ts.get("work_steps")),
             _safe_int(_ts.get("tools_completed")))
    if _mark_prog is not None and tuple(_mark_prog) == _prog:
        _gen = int(_mark_count or 1) + 1
    else:
        _gen = 1
    if _gen > max(1, int(zero_progress_max or 3)):
        _resume_exhausted(sid, _gen, load=load)
        out["skipped"].append({
            "session": sid,
            "why": "resume exhausted: %d deliveries without a persisted step"
                   % _gen})
        return
    threading.Thread(target=_continue_turnstate, args=(sid, _ts),
                     daemon=True).start()
    out["resumed"].append(sid)
    # 2027-01-01 (mandate E): a legitimate resume is never SILENT — the
    # operator sees that the harness put an interrupted turn back on its
    # feet instead of a turn that restarted by itself.
    _notify_resume(sid)
    # 2027-01-01: ADVANCE the interruption identity at delivery. The
    # checkpoint is re-stamped (counters untouched), so if THIS
    # continuation is killed before its first persisted step, the next
    # boot reads a `ts` that differs from the mark below and resumes it
    # as the NEW interruption it is — a delivery alone no longer
    # consumes the turn's only identity. The mark keeps the `ts` AS
    # FOUND (the interruption just resumed) plus the generation and
    # the counters seen, for the zero-progress accounting above.
    _stamped = None
    try:
        _turnstate.checkpoint(sid)
        _stamped = (_turnstate.load(sid) or {}).get("ts")
    except Exception:  # noqa: BLE001 — bookkeeping must never break recovery
        pass
    _mark_resumed(sid, info.get("ts"), count=_gen, progress=_prog,
                  stamped=_stamped)


def recover(window_secs=60, max_sessions=10, *, load=None, active=None,
            deliver=None, clear_after=True, journal=None, zero_progress_max=3):
    """Resume the turns a restart interrupted.

    `load` / `active` / `deliver` are injectable so a test needs no server, no
    model and no session store. Returns a report; never raises.

    This is the ONE owner of the honest "could not resume" banner (2026-12-31):
    `stores.reconcile_orphan_turns` records the interruption but never banners,
    because only THIS function knows whether a resume is genuinely impossible
    (a deliberate stop / an exhausted resume window). When it is, the interrupted
    turn gets exactly that message — never the ambiguous "if nothing follows".

    2027-01-01 (mandate): the JOURNAL has the last word, and it answers by the RUN
    LIFECYCLE. Before any candidate is resumed, `_journal_verdict` reads the durable
    turn-lifecycle events of that session: a run is OPEN only while its newest
    lifecycle event is an opening one (`chat.run` / `run.start`); ANY terminal kind
    (`run.end`, `chat.stream.end`, `chat.done`, `chat.error`, `turn.ended`, an
    `*.abort`) means CLOSED — no resume run, no "[Harness restart]" message, and the
    stale record/stamp/checkpoint is dropped (with a journal entry) so it cannot
    re-enter at the next boot either. A genuinely open turn resumes exactly as
    before. `journal` (a `query_events`-shaped callable) is injectable for tests.
    """
    rec = snapshot()
    stop = _consume_stop()

    def _default_load(sid):
        from longrun.memory import stores as _stores0
        return _stores0.load_session(sid)

    # 2026-12-15 (operator: restart interrupted every session): the volatile
    # `inflight_turns.json` cursor is CLEARED by a clean drain — every turn
    # parks (`turnstate.park`) then `turn_end` drops its inflight entry — so
    # the requester's parked turn had NO cursor left and never resumed
    # (642391: `turnstate` stayed `parked` forever). Union in the DURABLE
    # checkpoints: a checkpoint-only turn resumes through the same turnstate
    # branch below, whose idempotence keys on the checkpoint `ts`.
    try:
        from longrun.core import turnstate as _turnstate0
        for _sid2, _cur in (_turnstate0.resumable() or {}).items():
            if str(_sid2) not in rec:
                rec[str(_sid2)] = {"ts": (_cur or {}).get("ts"),
                                   "checkpoint_only": True}
    except Exception:  # noqa: BLE001 — no checkpoint means the legacy path
        pass
    # 2026-12-18 (operator: "it shouldnt do it you should have continued after
    # restart fix"): `reconcile_orphan_turns` writes the "the harness resumes it
    # automatically" notice AND stamps `sess["interrupted"]`, but this function
    # built its work list from `inflight_turns.json` ∪ turnstate checkpoints only.
    # The clean drain REMOVES the inflight record and a kill that lands before the
    # loop's first checkpoint leaves no turnstate file, so a stamped orphan was
    # never visited again and the promise printed in the transcript went unkept
    # (measured: the operator had to send "Proceed" by hand).
    try:
        from longrun.util import paths as _paths
        for _fn in sorted(os.listdir(_paths.SESSIONS_DIR)):
            if not _fn.endswith(".json"):
                continue
            _osid = _fn[:-5]
            if _osid in rec:
                continue
            try:
                _osess = (load or _default_load)(_osid)
            except Exception:  # noqa: BLE001 — an unreadable session is not work
                _osess = None
            if (_osess or {}).get("interrupted"):
                rec[_osid] = {"ts": None, "orphan_only": True}
    except Exception:  # noqa: BLE001 — the scan is an addition, never a blocker
        pass
    out = {"file": INFLIGHT, "running": sorted(rec), "resumed": [],
           "skipped": [], "stopped": False}
    if not rec:
        return out
    try:
        age = time.time() - float((stop or {}).get("ts") or 0)
    except (TypeError, ValueError):
        age = None
    if (stop is not None and age is not None
            and age > max(0.0, float(window_secs or 0))
            and not _rollback_since((stop or {}).get("ts"))):
        # A deliberate stop followed by a later start: close the record, no
        # resume. The turn checkpoints go too (a parked turn from days ago must
        # not fire on a much-later manual start) — the TRANSCRIPT stays intact,
        # so nothing is lost; the next user message starts a fresh turn.
        out["stopped"] = True
        # 2026-12-31 (operator): an exhausted resume window is a resume that is
        # GENUINELY impossible — the ONE case that earns the honest banner, and
        # it names the real reason. A resumable interruption gets NO banner.
        for _sid in sorted(rec):
            try:
                _sess = (load or _default_load)(_sid)
            except Exception:  # noqa: BLE001 — an unreadable session is not work
                _sess = None
            _msgs = (_sess or {}).get("messages") or []
            if _sess and _msgs and (_msgs[-1] or {}).get("role") == "user":
                _write_cannot_resume(_sess,
                                     "the service was stopped, not restarted")
        if clear_after:
            clear()
            try:
                from longrun.core import turnstate as _turnstate
                for sid in rec:
                    _turnstate.drop(str(sid))
            except Exception:  # noqa: BLE001
                pass
        return out
    # 2026-12-20: the staleness bound. The reference is the death itself (the
    # stop marker's ts; boot time on a crash, when no marker exists): any
    # checkpoint/stamp activity older than the bound predates the dying
    # process's last moments, so the turn was NOT live at shutdown.
    try:
        _death_ref = float((stop or {}).get("ts") or 0)
    except (TypeError, ValueError):
        _death_ref = 0.0
    if not _death_ref:
        _death_ref = time.time()
    _stale_before = _death_ref - max(float(window_secs or 0), STALE_FLOOR_SECS)
    if load is None:
        from longrun.memory import stores as _stores
        load = _stores.load_session
    if active is None:
        from longrun.core import events as _events
        active = _events.turn_active
    if deliver is None:
        from longrun.util import inbox as _inbox
        deliver = _inbox.deliver
    limit = max(0, int(max_sessions or 0))
    # 2026-12-13: the durable idempotence guard, read ONCE for this run. A session is
    # delivered at most ONCE per `recover()` run (the loop visits each sid once).
    resumed = _resumed_map()
    for sid in sorted(rec):
        info = rec.get(sid) or {}
        if limit and len(out["resumed"]) >= limit:
            out["skipped"].append({"session": sid, "why": "cap reached"})
            continue
        # 2027-01-01 (mandate): THE JOURNAL'S VERDICT COMES FIRST, and it is the
        # RUN LIFECYCLE (`_kind_verdict`), not one closure type. A session whose
        # newest lifecycle event is terminal (`run.end`, `chat.stream.end`,
        # `chat.done`, `chat.error`, `turn.ended`, an `*.abort`) had already ENDED
        # when the process died — the record/stamp/checkpoint that put it in the
        # work list is stale evidence, not a live turn. Resume nothing, inject
        # nothing, and drop the stale evidence (with a journal entry) so the next
        # boot cannot re-enter it either. Live 2027-01-01 (0996e748, run
        # f1791d97deb4): a turn that closed with `run.end` + `chat.stream.end` and
        # no `chat.done` was resumed as a phantom run by the 20:43 restart.
        try:
            _verdict, _vkind, _vts = _journal_verdict(sid, query=journal)
        except Exception:  # noqa: BLE001 — the journal can never block recovery
            _verdict, _vkind, _vts = None, "", 0.0
        if _verdict == "closed":
            _discard_stale(sid, _vkind, _vts)
            out["skipped"].append({
                "session": sid,
                "why": "turn already closed in the journal (%s)" % (_vkind or "terminal")})
            continue
        # A genuinely OPEN run on the journal's record cannot be resumed from a
        # CLOSED turn's clock: the resume keeps the OPEN turn's own origin (timer
        # continuity, 2026-12-26), and it can never inherit a finished turn's
        # `started_ts` because a finished turn is not resumed at all (above).
        # 2026-12-31 (operator): a session the operator STOPPED must not be
        # resurrected by the boot resume — a stopped session STAYS stopped. The
        # durable stop (`util.steering.stopped`) outlives the process; only an
        # explicit, attributable reactivation clears it. Without this, a stop
        # followed by a restart re-fired the turn (the measured "it never
        # stopped").
        try:
            from longrun.util import steering as _steering
            if _steering.stopped(sid):
                out["skipped"].append({
                    "session": sid,
                    "why": "stopped by the operator (durable stop)"})
                continue
        except Exception:  # noqa: BLE001 — an unreadable flag is "not stopped"
            pass
        _raw_mark = resumed.get(str(sid))
        _mark_ts, _mark_count, _mark_prog = _resumed_entry(_raw_mark)
        _mark_stamped = (_raw_mark.get("stamped")
                         if isinstance(_raw_mark, dict) else None)
        # 2026-12-13: this exact interruption (its record `ts`) was already resumed by
        # a PREVIOUS `recover()` — do not deliver the SAME continuation again.
        # 2027-01-01 (architect, measured live): that skip had a hole. The mark is
        # written at DELIVERY time, but the checkpoint's `ts` only advances when
        # the resumed turn persists a step — so a resumed turn killed BEFORE its
        # first persisted step (resume 05:54:23, kill 05:54:48, zero steps) left
        # `ts` == mark forever, and NINE consecutive boots skipped the session as
        # "already resumed" while its checkpoint still said `running` and its
        # journal turn was still open: a silent, permanent limbo. An unchanged
        # `ts` under a LIVE checkpoint whose journal turn is still OPEN is not
        # the same interruption — it is the resumed turn's OWN interruption.
        # Fall through to the turnstate branch, which re-stamps the checkpoint
        # at delivery (a fresh identity for the next kill) and bounds
        # zero-progress retries (`_resume_exhausted`). Every other shape keeps
        # the historical skip, and a journal with no verdict keeps it too (no
        # proof of an open turn — never resurrect on a guess).
        _reinterrupted = False
        # 2027-01-02: the SAME attempt covers both the ts as found AND the
        # re-stamped ts this module wrote at delivery (the mark's `stamped`):
        # a checkpoint still carrying that stamp means no new interruption
        # happened (no persisted step, no begin()) — only a journal verdict of
        # open/parked lets it retry (the 2027-01-01 zero-progress path); with
        # no verdict it is a duplicate recover() and must skip.
        _same_attempt = (
            info.get("ts") is not None and _mark_ts is not None
            and (info.get("ts") == _mark_ts
                 or (_mark_stamped is not None
                     and info.get("ts") == _mark_stamped)))
        if _same_attempt:
            try:
                from longrun.core import turnstate as _ts_probe
                _probe = _ts_probe.load(sid)
            except Exception:  # noqa: BLE001 — no checkpoint, no re-interruption
                _probe = None
            if _probe and _probe.get("state") in ("running", "parked") \
                    and _verdict in ("open", "parked"):
                _reinterrupted = True
            if not _reinterrupted:
                out["skipped"].append({"session": sid,
                                       "why": "already resumed for this interruption"})
                continue
        # A genuinely NEW interruption: `begin()` refreshed the record's `ts` when
        # the resumed turn actually ran, so its `ts` differs from the last resume
        # recorded for this session. The resume marker in the transcript belongs
        # to the OLD interruption and must NOT skip the new one — that was the
        # 2026-12-13 17:09 loop (resume → interrupt → resume → interrupt → the
        # second resume was skipped by the marker, the session died with a
        # terminal error and never resumed again). Same interruption = same ts,
        # skipped above; new ts = a fresh kill, resume it (once, via _mark_resumed).
        _new_interruption = (
            _reinterrupted
            or (info.get("ts") is not None
                and _mark_ts is not None
                and info.get("ts") != _mark_ts))
        # 2026-12-13: the turnstate path — this session's turn was CHECKPOINTED
        # (parked by a drain, or running at a crash). Continue THAT turn
        # silently with its counters: no fake user message, no error banner, no
        # `[Harness restart]` marker. The idempotence guard above still applies
        # (same interruption = skip). `_continue_turnstate` owns the bracket.
        try:
            from longrun.core import turnstate as _turnstate
            _ts = _turnstate.load(sid)
        except Exception:  # noqa: BLE001 — no checkpoint means the legacy path
            _ts = None
        if _ts and _ts.get("state") in ("running", "parked"):
            _resume_turnstate(sid, info, _ts, active=active, load=load,
                              mark=(_mark_ts, _mark_count, _mark_prog),
                              stale_before=_stale_before,
                              zero_progress_max=zero_progress_max, out=out)
            continue
        try:
            sess = load(sid)
        except Exception:  # noqa: BLE001
            sess = None
        if not sess:
            out["skipped"].append({"session": sid, "why": "session no longer exists"})
            continue
        # 2026-12-20: the staleness bound for the orphan stamp, checked FIRST
        # (before the idempotence marker checks below, which would otherwise
        # skip the session and leave the stale stamp on disk to re-enter the
        # scan at every boot). A stamp left by a turn that died long before
        # this shutdown earns no continuation: clear it (the transcript
        # stays) instead of delivering into an idle session. Only for
        # ORPHAN-sourced entries (no inflight record): a session with a
        # record in the dying process's inflight file was live by
        # definition, whatever the stamp's age (pin 0bfed55e4e64: a new
        # interruption of a resumed turn must deliver again). A stamp with
        # no `at` keeps the legacy behaviour: its age is unproven, not
        # proven stale.
        try:
            _stamp_at = float((sess.get("interrupted") or {}).get("at") or 0)
        except (TypeError, ValueError):
            _stamp_at = 0.0
        if (info.get("ts") is None and _stamp_at
                and _stamp_at < _stale_before
                and not _unkept_promise(sess)):
            try:
                sess.pop("interrupted", None)
                from longrun.memory import stores as _st2
                _st2.save_session(sess)
            except Exception:  # noqa: BLE001 — cleanup never blocks recovery
                pass
            out["skipped"].append({
                "session": sid,
                "why": "stale interrupted stamp — turn not live at shutdown"})
            continue
        tail = (sess.get("messages") or [])[-3:]
        # 2026-11-15: the restart ticket path renamed its meta keys when it moved
        # from Matrix to the harness; both spellings mean "already continued".
        if not _new_interruption and any(((m.get("meta") or {}).get("restart_resumed")
                or (m.get("meta") or {}).get("restart_continuation")
                or (m.get("meta") or {}).get("matrix_resumed")
                or (m.get("meta") or {}).get("matrix_continuation")) for m in tail):
            out["skipped"].append({"session": sid, "why": "already resumed by the harness restart"})
            continue
        # 2026-12-13: the tail check above only sees the last 3 messages; once the
        # marker scrolled out, the SAME interruption resumed again and the session
        # looped. Look further back, and at the delivered TEXT too (`is_resume_text`).
        if not _new_interruption and _resume_marker_in(sess.get("messages")):
            out["skipped"].append({"session": sid,
                                   "why": "already resumed for this interruption"})
            continue
        if not (sess.get("interrupted") or {}):
            # reconcile_orphan_turns did not classify it as half-done: either the
            # turn really ended before the process died, or it left no user turn.
            out["skipped"].append({"session": sid, "why": "no interrupted turn"})
            continue
        try:
            if active(sid):
                out["skipped"].append({"session": sid, "why": "already running"})
                continue
        except Exception:  # noqa: BLE001
            pass
        when = time.strftime("%Y-%m-%d %H:%M:%S",
                             time.localtime(float(info.get("ts") or time.time())))
        try:
            res = deliver(sid, RESUME_TEXT % when) or {}
        except Exception as e:  # noqa: BLE001 — one session must not stop the rest
            out["skipped"].append({"session": sid, "why": "delivery raised: %s" % e})
            continue
        if res.get("ok"):
            out["resumed"].append(sid)
            # 2027-01-01 (mandate E): the delivered continuation is a user message,
            # so on its own it reads as a fresh request. The notice says what it
            # really is: the interrupted turn of THIS session, resumed.
            _notify_resume(sid)
            # 2026-12-13: record the interruption as resumed, so a later `recover()`
            # for the SAME record `ts` is skipped even if the transcript lost the marker.
            _mark_resumed(sid, info.get("ts"))
            # 2026-12-18: drop the orphan stamp once the continuation is really
            # delivered — the transcript marker already prevents a re-delivery,
            # and a stamp left behind would re-enter this scan on every boot.
            try:
                if (sess or {}).get("interrupted"):
                    sess.pop("interrupted", None)
                    from longrun.memory import stores as _st
                    _st.save_session(sess)
            except Exception:  # noqa: BLE001 — cleanup must never undo a resume
                pass
        else:
            out["skipped"].append({"session": sid,
                                   "why": res.get("error") or "delivery refused"})
    if clear_after:
        clear()
    return out
