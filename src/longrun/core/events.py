"""Durable event log + live SSE feed + per-session turn locks.

The SQLite `events` table is the durable REPLAY buffer (not an archive): the live
in-memory deque feeds SSE subscribers, and the log answers post-mortem queries.
`publish()` is the single write path; `_ACTIVE_CHAT` is the SERVER TRUTH for
whether a session is "running" (the session list reads it). Turn locks serialise
one chat turn per session.

Extracted from ``server.py`` (JAG-372). Stdlib only.
"""
import json
import os
import sqlite3
import threading
import time
from collections import deque
from typing import Any

from longrun.util.paths import REPO_ROOT as REPO, DATA_DIR as _PATH_DATA_DIR
from longrun.model import context_limits as ctx_limits  # 2026-11-05: config limits

# JAG-533: the durable event log is user state -> the data home, never the checkout.
DATA_DIR = _PATH_DATA_DIR
# 2026-11-05: retention + replay sizes are `config/tools.yaml` -> `limits:`.
MAX_FEED_EVENTS = ctx_limits.limit("feed_events_max")

# --------------------------------------------------------------- sqlite ----

DB_PATH = os.environ.get("LONGRUN_DB", os.path.join(DATA_DIR, "events.db"))
db_lock = threading.Lock()
_db = None
# JAG-300: the durable event log is a REPLAY buffer, not an archive — it must not
# grow without bound (it had reached 1.12M rows / 159 MB, ~95% streaming deltas).
# Keep only the newest EVENTS_KEEP rows; prune in bounded batches (see prune_events).
EVENTS_KEEP = ctx_limits.limit("events_keep")
PRUNE_INTERVAL_S = ctx_limits.limitf("events_prune_secs")
PRUNE_BATCH = ctx_limits.limit("prune_batch")


_EVENTS_DDL = """CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL)"""
_EVENTS_IDX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_events_kind_id ON events(kind, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts)",
)
# IR-3 (1e9a932cbfec): `error` is the run's durable failure note. A `graph.error` whose
# payload names a run is written here by `publish` (the ONE choke point), so a
# failed plan survives the events log's PRUNING and `runs trace` can show it.
_RUNS_DDL = """CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, goal TEXT,
            model TEXT, ts REAL NOT NULL, tokens_in INTEGER DEFAULT 0,
            tokens_out INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0.0,
            status TEXT DEFAULT 'running', spans TEXT DEFAULT '[]',
            error TEXT)"""


def _connect_events():
    """Open the events DB with WAL/NORMAL pragmas + schema.

    Raises ``sqlite3.DatabaseError`` when the file is not a valid database, so
    :func:`db` can quarantine it and start fresh instead of crashing the server.

    JAG-300: the events log writes ONE ROW PER STREAMING DELTA (hundreds of
    thousands per session) under a global lock. With the default rollback
    journal + synchronous=FULL every publish did an fsync — measured at
    6.0 ms/call, throttling every token of every turn. WAL turns commits into
    appends and NORMAL drops the per-commit fsync. Still crash-safe (WAL +
    NORMAL); only a power loss can drop the last few transactions of this
    REPLAY log — the session transcripts are the source of truth for messages.
    """
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=5.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
    except sqlite3.Error:
        # Exotic filesystems may reject WAL — fall back to the default journal.
        pass
    try:
        conn.execute(_EVENTS_DDL)
        for idx_sql in _EVENTS_IDX_DDL:
            conn.execute(idx_sql)
        conn.execute(_RUNS_DDL)
        # IR-3 (1e9a932cbfec): a `runs` table created before this revision lacks `error`.
        # `CREATE TABLE IF NOT EXISTS` never alters it, so add the column here.
        try:
            _cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "error" not in _cols:
                conn.execute("ALTER TABLE runs ADD COLUMN error TEXT")
        except sqlite3.DatabaseError:
            pass
        conn.execute("CREATE TABLE IF NOT EXISTS event_replay_metadata "
                     "(key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
        conn.commit()
    except sqlite3.DatabaseError:
        conn.close()
        raise
    return conn


def db():
    global _db
    if _db is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        try:
            _db = _connect_events()
        except sqlite3.DatabaseError:
            # JAG-413: a corrupted events.db (bad header after a power loss or
            # kill -9) otherwise crashes the server on the very first event. This
            # log is a REPLAY buffer, not the source of truth (session transcripts
            # are), so quarantine the bad file and its WAL sidecars and start fresh
            # rather than fail to boot.
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.replace(DB_PATH + suffix,
                               DB_PATH + ".corrupt-" + stamp + suffix)
                except OSError:
                    pass
            _db = _connect_events()
    return _db


def prune_events(keep=None):
    """JAG-300: keep the durable replay log bounded — newest `keep` rows only.

    Deletes the OLDEST rows beyond the cap in PRUNE_BATCH-sized statements (each
    holds db_lock only briefly) so pruning a 1M-row log never stalls the server.
    Returns the number of rows removed.
    """
    keep = EVENTS_KEEP if keep is None else int(keep)
    if keep <= 0:
        return 0
    removed = 0
    while True:
        with db_lock:
            mx = db().execute("SELECT MAX(id) FROM events").fetchone()[0]
            if not mx:
                return removed
            cut = mx - keep
            if cut <= 0:
                return removed
            last = db().execute(
                "SELECT MAX(id) FROM (SELECT id FROM events WHERE id <= ? "
                "ORDER BY id LIMIT ?)", (cut, PRUNE_BATCH)).fetchone()[0]
            if last is None:
                return removed
            cur = db().execute(
                "DELETE FROM events WHERE id IN (SELECT id FROM events "
                "WHERE id <= ? ORDER BY id LIMIT ?)", (cut, PRUNE_BATCH))
            db().execute(
                "INSERT INTO event_replay_metadata(key, value) VALUES('retention_floor', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=MAX(value, excluded.value)", (last,))
            db().commit()
            n = cur.rowcount
        removed += n
        if n < PRUNE_BATCH:
            return removed


def retention_floor():
    """Highest event ID removed by retention, not by session rewind."""
    with db_lock:
        row = db().execute(
            "SELECT value FROM event_replay_metadata WHERE key='retention_floor'").fetchone()
    return int(row[0]) if row else 0


def truncate(session=None, upto_id=None):
    """JAG-426: drop the events a rewind invalidated (session-scoped, id > upto_id).

    Session filtering mirrors `query_events` — the session id lives inside the JSON
    `data` blob, there is no dedicated column. Returns the number of rows removed.
    """
    if not session or upto_id is None:
        return 0
    try:
        cut = int(upto_id)
    except (TypeError, ValueError):
        return 0
    with db_lock:
        cur = db().execute("DELETE FROM events WHERE id > ? AND data LIKE ?",
                           (cut, '%"session": "' + str(session) + '"%'))
        db().commit()
        return cur.rowcount


_PRUNE = {"thread": None, "stop": None}


def start_event_pruning():
    """JAG-300: prune once at start, then every PRUNE_INTERVAL_S (daemon thread)."""
    if _PRUNE["thread"] and _PRUNE["thread"].is_alive():
        return _PRUNE["thread"]
    stop = threading.Event()
    _PRUNE["stop"] = stop

    def loop():
        # 9b44f31c1854: wait on the stop event so shutdown wakes the pruner immediately.
        while not stop.is_set():
            try:
                prune_events()
            except Exception:  # noqa: BLE001
                pass
            stop.wait(PRUNE_INTERVAL_S)

    t = threading.Thread(target=loop, daemon=True, name="events-prune")
    _PRUNE["thread"] = t
    t.start()
    try:  # 9b44f31c1854: register the cooperative stopper with the shutdown owner.
        from longrun.core import shutdown as _shutdown
        _shutdown.register("events.prune", stop_event_pruning)
    except Exception:  # noqa: BLE001 — registration is best-effort
        pass
    return t


def stop_event_pruning(timeout=5.0):
    """Cooperatively stop the event-pruning thread and join it within `timeout`.

    Returns True when the thread is gone (or was never started). Called by the
    service shutdown owner (`core/shutdown.run_all`).
    """
    stop = _PRUNE.get("stop")
    if stop is None:
        return True
    stop.set()
    t = _PRUNE.get("thread")
    if t and t.is_alive():
        t.join(timeout=max(0.1, float(timeout)))
        return not t.is_alive()
    return True


# ------------------------------------------------------ config file watch ----
# 2026-12-05 (operator: "the config files and the webui shall be real time synced,
# on change of one shall cause the change of the other"). A write THROUGH the API
# already publishes `settings.changed` / `config.saved`; this covers the OTHER
# direction — a file changed by hand, by a checkout, or by another agent that never
# touches this API. A cheap mtime poll (a handful of `stat` calls every few seconds)
# over the two stores a Settings panel reads:
#   * the checkout's `config/*.yaml`   (the documented, hand-edited base), and
#   * the data home's `*.overlay.yaml` (the sparse overlays the panels write).
# It publishes the SAME `settings.changed` the API emits, so the WebUI has ONE
# reloader to follow and no second contract to learn.
_CFG_WATCH: dict[str, Any] = {"thread": None, "stop": None, "seen": {}}
CFG_WATCH_INTERVAL_S = 2.0


def _cfg_watch_files():
    """The two stores a Settings panel can be reading: config/ + the overlays."""
    out = []
    try:
        cfg_dir = os.path.join(REPO, "config")
        for name in os.listdir(cfg_dir):
            if name.endswith((".yaml", ".yml")):
                out.append(os.path.join(cfg_dir, name))
    except OSError:
        pass
    try:
        for name in os.listdir(DATA_DIR):
            if name.endswith(".overlay.yaml"):
                out.append(os.path.join(DATA_DIR, name))
    except OSError:
        pass
    return out


def start_config_watch():
    """Emit `settings.changed` when a config file changes OUTSIDE this API.

    The FIRST scan only primes the stamps — it never emits for the whole store —
    so starting the service is not a storm of reloads.
    """
    if _CFG_WATCH["thread"] and _CFG_WATCH["thread"].is_alive():
        return _CFG_WATCH["thread"]
    stop = threading.Event()
    _CFG_WATCH["stop"] = stop

    def loop():
        seen = _CFG_WATCH["seen"]
        for p in _cfg_watch_files():
            try:
                seen[p] = int(os.stat(p).st_mtime)
            except OSError:
                pass
        while not stop.is_set():
            stop.wait(CFG_WATCH_INTERVAL_S)
            if stop.is_set():
                break
            for p in _cfg_watch_files():
                try:
                    mt = int(os.stat(p).st_mtime)
                except OSError:
                    seen.pop(p, None)
                    continue
                prev = seen.get(p)
                seen[p] = mt
                if prev is not None and mt != prev:
                    # 2026-12-08: a change made OUTSIDE the API (a hand edit, a
                    # checkout, another agent) must also be LIVE, not only announced.
                    # `configfiles.refresh` is the ONE post-write hook (the same one a
                    # Settings save calls), so the owning module re-reads the file —
                    # a provider added by hand resolves on the next turn, no restart.
                    try:
                        from longrun.core import configfiles
                        configfiles.refresh(os.path.basename(p))
                    except Exception:  # noqa: BLE001 — a watcher never breaks the app
                        pass
                    try:
                        publish("settings.changed", file=os.path.basename(p), by="fs")
                    except Exception:  # noqa: BLE001 — a watcher never breaks the app
                        pass

    t = threading.Thread(target=loop, daemon=True, name="config-watch")
    _CFG_WATCH["thread"] = t
    t.start()
    try:  # 9b44f31c1854: register the cooperative stopper with the shutdown owner.
        from longrun.core import shutdown as _shutdown
        _shutdown.register("config.watch", stop_config_watch)
    except Exception:  # noqa: BLE001 — registration is best-effort
        pass
    return t


def stop_config_watch(timeout=5.0):
    """Cooperatively stop the config-watch thread (called by the shutdown owner)."""
    stop = _CFG_WATCH.get("stop")
    if stop is None:
        return True
    stop.set()
    t = _CFG_WATCH.get("thread")
    if t and t.is_alive():
        t.join(timeout=max(0.1, float(timeout)))
        return not t.is_alive()
    return True


# ---------------------------------------------------------------- events ----

_feed_lock = threading.Lock()
_feed = deque(maxlen=MAX_FEED_EVENTS)
_feed_seq = 0
_sse_queues = set()  # each: queue.Queue of str chunks
_sse_lock = threading.Lock()  # guards _sse_queues add/discard/snapshot (SSE fan-out)
# 2026-11-28: non-SSE subscribers (the Telegram channel). A listener is a callable
# `fn(event)` invoked AFTER the event is durable and fanned out to SSE, OUTSIDE every
# lock — a listener may do I/O (editing a Telegram message) and must never stall the
# feed or hold `_feed_lock`. Registered through `add_listener` / `remove_listener`.
_listeners: "list" = []  # list of callables `fn(event: dict)`
# JAG-181: per-session registry of chat turns that are STILL running. The worker
# thread is independent of the HTTP request, so a page refresh/session switch does
# NOT stop the turn — it only drops the browser's SSE channel. This lets the WebUI
# re-attach (see /api/chat/attach) and resume following the live turn.
_ACTIVE_CHAT = {}    # sid -> {"ev0": feed id at turn start, "ts": time}
_ACTIVE_CHAT_LOCK = threading.Lock()

#: 2026-12-12: a registered turn is a LIVENESS signal, not a one-shot claim. `ts` is
#: refreshed on every event published for the session (see `publish`), and an entry
#: older than this bound is SWEPT as stalled. Without a bound a worker that stopped
#: without reaching `turn_end` (killed thread, dead client, hang) left the session
#: reported "running" by the sessions list AND `/api/chat/live` — the SAME source the
#: WebUI reconciles against — so the row could never clear, and `turn_active` stayed
#: True so the goal supervisor deferred FOREVER: goal active, no turn, no flow,
#: nobody knows. Config: `limits.turn_stale_secs`.
_STALE_TURN_DEFAULT = 900.0
_stale_turn_cache = {"v": None}


def _stale_turn_secs():
    """The stale bound in seconds (config-first, floor 60; never raises)."""
    if _stale_turn_cache["v"] is None:
        try:
            from longrun.model import context_limits as _cl
            _stale_turn_cache["v"] = max(60.0, float(_cl.limitf("turn_stale_secs")))
        except Exception:  # noqa: BLE001 — a config hiccup must not disable the bound
            _stale_turn_cache["v"] = _STALE_TURN_DEFAULT
    return _stale_turn_cache["v"]


#: 2026-12-13: the event kinds that BELONG to a registered turn — a foreign event
#: (a restart notice, another agent's message, `goal.*`, `session.*`) must never keep
#: a dead turn alive. Used only when the registration carries no `turn_id` to match on.
_TURN_EVENT_KINDS = frozenset((
    "chat.delta", "chat.phase", "chat.final", "tool.call", "tool.result",
    "tool.output", "tool.progress", "agent.think", "agent.thought", "harness.inject"))


def _belongs_to_turn(rec, event_turn_id, kind):
    """True when an event is the REGISTERED turn's own, so it may refresh the heartbeat.

    `turn_id` is the identity when both sides carry one; a registration with NO
    `turn_id` (the streaming path, a test) can only be recognised by the event KIND,
    and then only the turn's own kinds count.
    """
    rec_turn = (rec or {}).get("turn_id")
    if rec_turn is not None:
        return event_turn_id == rec_turn
    return kind in _TURN_EVENT_KINDS


def _sweep_stale_locked(now):
    """Drop registrations older than the bound; return `[{session, age_s, why}]`.

    The caller holds `_ACTIVE_CHAT_LOCK`. Bookkeeping ONLY — the notice is published
    by `_sweep_stale` OUTSIDE the lock (a publish must never run under it). The
    per-session turn lock is dropped too: with `router_idle_timeout_secs` (120 s) a
    LIVE turn can never be silent for the bound, so a stale registration IS a dead
    worker, and a lock a dead thread still holds would otherwise block every later
    turn on that session.

    2026-12-13: TWO bounds, not one. `ts` is the heartbeat (refreshed only by the
    turn's OWN events), so `now - ts >= bound` is the IDLE bound. `t0` is the
    registration time, so `now - t0 >= hard` is a HARD ceiling that catches a
    registration a FOREIGN event for the same session kept refreshing — the measured
    phantom (`architect` reported running with `turn_id: null` while nothing was
    running). `why` names which bound fired.
    """
    bound = _stale_turn_secs()
    hard = max(bound * 8.0, 8 * 60.0)
    out = []
    for sid in list(_ACTIVE_CHAT):
        info = _ACTIVE_CHAT.get(sid) or {}
        try:
            ts = float(info.get("ts") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        try:
            t0 = float(info.get("t0") or 0.0)
        except (TypeError, ValueError):
            t0 = 0.0
        idle = bool(ts) and (now - ts) >= bound
        over_hard = bool(t0) and (now - t0) >= hard
        if idle or over_hard:
            _ACTIVE_CHAT.pop(sid, None)
            out.append({"session": sid,
                        "age_s": round(now - (ts if idle else t0), 1),
                        "why": "idle" if idle else "hard"})
            try:
                with _TURN_LOCKS_GUARD:
                    _TURN_LOCKS.pop(sid, None)
            except Exception:  # noqa: BLE001 — the registry is best-effort
                pass
    return out


def _emit_stalled(swept):
    """Announce each swept turn ONCE, so the UI clears the row and says why."""
    for item in swept:
        sid = item.get("session")
        try:
            publish("turn.stalled", session=sid, age_s=item.get("age_s"),
                    why=item.get("why"), stale_secs=_stale_turn_secs())
            # The UI's running marker is driven by `chat.done`; the stalled turn never
            # produced one, so emit it here (`stalled` keeps it out of a real
            # chat.done's dedupe signature).
            publish("chat.done", session=sid, stalled=True,
                    duration_s=item.get("age_s"))
        except Exception:  # noqa: BLE001 — a notice must never break a reader
            pass
        try:
            _release_doing_todos(sid)
        except Exception:  # noqa: BLE001 — the `doing` correction is best-effort
            pass


def _sweep_stale():
    """Sweep stale registrations; announce them outside the lock. Returns them."""
    with _ACTIVE_CHAT_LOCK:
        swept = _sweep_stale_locked(time.time())
    if swept:
        _emit_stalled(swept)
    return swept

# JAG-201: one chat TURN at a time per session. Two overlapping turns on the same
# session used to race the transcript: read-modify-write on two independent copies
# (lost update) plus the shared ".tmp" collision (unhandled crash → dropped turn).
_TURN_LOCKS = {}
_TURN_LOCKS_GUARD = threading.Lock()


def feed_seq():
    """Current monotonic feed id — the DURABLE high-water mark.

    JAG-426-fix: `_feed_seq` is a process-local counter that resets to 0 on every
    restart, so an anchor stamped from it right after a boot could carry a cut
    BELOW the session's history and a rewind would then drop far too many events.
    Read the durable MAX(id) instead; fall back to the in-memory counter only if
    the store is momentarily unavailable.
    """
    try:
        with db_lock:
            mx = db().execute("SELECT MAX(id) FROM events").fetchone()[0]
        if mx is not None:
            return int(mx)
    except Exception:  # noqa: BLE001 — never break a caller over the log
        pass
    return _feed_seq


def _turn_lock(sid):
    """Return a re-entrant lock serialising turns for `sid` (created on demand)."""
    with _TURN_LOCKS_GUARD:
        lk = _TURN_LOCKS.get(sid)
        if lk is None:
            lk = threading.RLock()
            _TURN_LOCKS[sid] = lk
        return lk


def turn_active(sid):
    """True when `sid` has a turn in flight right now (Fix2: busy dispatch).

    Checks the _ACTIVE_CHAT registration first (covers the window before the worker
    acquires the turn lock), then probes the per-session turn lock without blocking.
    Never raises; unknown sessions are idle.

    2026-12-12: a registration that stopped publishing past the stale bound is swept
    FIRST, so a dead worker can no longer report "busy" forever — that is exactly
    what made the goal supervisor defer with no turn running.
    """
    try:
        sid = str(sid or "")
        if not sid:
            return False
        swept = _sweep_stale()
        if any(item.get("session") == sid for item in swept):
            return False        # it WAS registered and went stale: not a live turn
        with _ACTIVE_CHAT_LOCK:
            if sid in _ACTIVE_CHAT:
                return True
        lk = _turn_lock(sid)
        got = lk.acquire(blocking=False)
        if got:
            lk.release()
            return False
        return True
    except Exception:  # noqa: BLE001 — a liveness probe must never break a turn
        return False


def session_active(sid):
    """True when `sid` has a turn registered in flight (the running flag).

    The public reader for the sessions list and the stale-sweep: it reads the
    `_ACTIVE_CHAT` registry under the owner's lock, so no other module reaches in.
    Never raises; an unknown session is idle.
    A registration past the stale bound is swept, so a dead worker never keeps a session "running" forever.
    """
    try:
        sid = str(sid or "")
        if not sid:
            return False
        _sweep_stale()
        with _ACTIVE_CHAT_LOCK:
            return sid in _ACTIVE_CHAT
    except Exception:  # noqa: BLE001 — a liveness probe must never break a caller
        return False


def _pid_alive(pid):
    """True when `pid` names a process that exists (EPERM counts as alive).

    A liveness probe must never raise: an unparsable/absent pid is "not alive",
    and a permission error means the process EXISTS but is not ours to signal.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True     # EPERM and friends: the process exists, we may not signal it
    return True


def active_sessions():
    """A fresh set of the session ids with a turn in flight — in ANY process.

    2026-12-08 (operator: *"se un WIP è in run da un agente va messo l'agente e lo
    status run/idle … così si sa che magari due agenti stanno lavorando insieme"*):
    `_ACTIVE_CHAT` is process memory, invisible outside the server. A CLI
    (`forge.py worktrees`), a probe or a test therefore read an EMPTY set and
    concluded "nobody works" while the server had turns in flight. The durable
    mirror `inflight` is written at every turn start/end and names the WRITER's pid,
    so it IS the cross-process answer: a record counts only while a process other
    than this one is alive. A record left by a dead pid (crash before `recover()`)
    is not a running turn, and this process's OWN records are stale by definition
    when its in-memory registry is empty.
    """
    try:
        _sweep_stale()
        with _ACTIVE_CHAT_LOCK:
            mem = set(_ACTIVE_CHAT)
        if mem:
            return mem
        try:
            from longrun.core import inflight as _inflight
            rec = _inflight.snapshot()
        except Exception:  # noqa: BLE001 — no mirror means no cross-process answer
            return mem
        me = os.getpid()
        out = set()
        for sid, info in (rec or {}).items():
            pid = (info or {}).get("pid")
            try:
                if pid is None or int(pid) == me:
                    continue        # this process's own record: the memory above is the truth
            except (TypeError, ValueError):
                continue
            if _pid_alive(pid):
                out.add(str(sid))
        return out
    except Exception:  # noqa: BLE001 — a liveness probe must never break a caller
        return set()


def owns_turn(sid):
    """True when the CALLING thread is `sid`'s turn worker (holds the turn lock).

    The turn holds `turn_lock(sid)` for its whole life; every other writer (a job
    handoff, an escalation, a REST call) does not. The answer lives here, beside the
    lock, so no caller reaches into it.
    """
    try:
        is_owned = getattr(_turn_lock(sid), "_is_owned", None)
        return bool(is_owned and is_owned())
    except Exception:  # noqa: BLE001 — no lock knowledge means "side writer"
        return False


def turn_lock(sid):
    """The re-entrant lock serialising `sid`'s turns (created on demand)."""
    return _turn_lock(sid)


def forget_session_runtime(sid):
    """Drop `sid`'s per-session runtime registries; return whether it was active.

    The delete/clear path calls this so the mutation runs under the OWNER's locks
    (`_ACTIVE_CHAT_LOCK`, `_TURN_LOCKS_GUARD`) instead of a second module reaching
    into the registries. The caller keeps the abort flag while a turn is live: this
    only releases the registration and the turn lock.
    """
    with _ACTIVE_CHAT_LOCK:
        active = sid in _ACTIVE_CHAT
        _ACTIVE_CHAT.pop(sid, None)
    # 2026-12-06 (code review): drop the turn lock ONLY when no turn is live. An
    # ACTIVE turn still HOLDS that very lock object; popping it here let the next
    # `turn_lock(sid)` mint a fresh lock, so the aborted-but-still-running turn and
    # a new turn ran CONCURRENTLY on one transcript — the JAG-201 lost-update class
    # this lock exists to prevent. The abort flag only ASKS the old worker to stop,
    # it does not serialise. While active the entry stays registered and the old
    # worker releases it; an idle session is pruned as before, so the registry still
    # cannot grow across create/chat/delete cycles.
    if not active:
        with _TURN_LOCKS_GUARD:
            _TURN_LOCKS.pop(sid, None)
    return active


def register_active(sid, info=None, turn_id=None):
    """Register `sid` as having a turn in flight — the sessions list "running" flag.

    The public WRITE path for the active-turn registry: the caller passes the
    attachment info (`ev0` / `ts` / `tok`) and an optional `turn_id`; `events`
    stores it under its own lock, so no other module reaches into `_ACTIVE_CHAT`.
    """
    if not sid:
        return
    entry = dict(info) if info else {}
    # 2026-12-13: the registration TIME is recorded beside `ts` (the heartbeat). `ts`
    # is refreshed by `publish`, so it can never bound a leaked registration that a
    # FOREIGN event for the same session keeps alive; `t0` is fixed at registration and
    # is what `_sweep_stale_locked` reads for the hard ceiling. Keep every other key.
    entry["t0"] = entry.get("t0") or time.time()
    if turn_id is not None:
        entry["turn_id"] = turn_id
    with _ACTIVE_CHAT_LOCK:
        # 2026-12-27 (turn timer): while a turn is active its ORIGIN is the
        # earliest started_ts — a re-registration must never move it forward
        # (that reset the client "Worked for" clock mid-turn).
        _cur = _ACTIVE_CHAT.get(sid) or {}
        try:
            _prev = float(_cur.get("started_ts") or 0)
            _new = float(entry.get("started_ts") or 0)
        except (TypeError, ValueError):
            _prev = _new = 0.0
        if _prev > 0 and (not _new or _new > _prev):
            entry["started_ts"] = _prev
        _ACTIVE_CHAT[sid] = entry


def active_info(sid):
    """A copy of the in-flight turn's registration for `sid`, or None (not running)."""
    with _ACTIVE_CHAT_LOCK:
        info = _ACTIVE_CHAT.get(sid)
        return dict(info) if info else None


def active_snapshot():
    """A copy of the active-turn registry: ``{sid: info}`` (stale turns swept)."""
    _sweep_stale()
    with _ACTIVE_CHAT_LOCK:
        return {sid: dict(info) for sid, info in _ACTIVE_CHAT.items()}


def add_sse_queue(q):
    """Register a subscriber queue for the live feed fan-out (under the owner lock)."""
    with _sse_lock:
        _sse_queues.add(q)


def discard_sse_queue(q):
    """Deregister a subscriber queue from the live feed fan-out."""
    with _sse_lock:
        _sse_queues.discard(q)


# JAG-462: event kinds that a helper publishes durably AND whose caller re-emits
# through `on_event` (which also publishes) — so every graph/tool/approval row
# landed in `events.db` (and on `/api/feed`) TWICE. Collapse an IMMEDIATELY
# repeated identical (kind, payload); a legitimate second event always differs or
# is separated by another event. Streaming deltas are never deduped.
_DEDUPE_KINDS = frozenset((
    "graph.node.added", "graph.node.updated", "tool.call", "tool.result",
    "tool.blocked", "approval.request", "approval.auto", "approval.resolved",
    "chat.run", "chat.done", "cost.usage", "model.failover", "model.fallback"))
_last_pub = {"sig": None, "event": None}
_turn_event_context = threading.local()

# 2026-12-28: run -> session memo. Tool/approval/harness events name their `run`
# but not the session, and the run journal (`util/runjournal.py`) is PER-SESSION —
# so `publish` needs the pairing to route them into the right file. The pairing is
# LEARNED from each `run.start` (which carries both) and fills every later event
# that names only the run: one home, no emitter edits. Bounded to the durable log's
# own window (`EVENTS_KEEP`) so a long-lived service never grows it without end.
_RUN_SESSIONS: dict = {}
_RUN_SESSIONS_LOCK = threading.Lock()
_RUN_SESSIONS_MAX = max(256, int(EVENTS_KEEP))


def bind_run(run_id, session):
    """Remember which session a run belongs to (learned from `run.start`)."""
    rid, sid = str(run_id or ""), str(session or "")
    if not rid or not sid:
        return
    with _RUN_SESSIONS_LOCK:
        _RUN_SESSIONS[rid] = sid
        while len(_RUN_SESSIONS) > _RUN_SESSIONS_MAX:
            _RUN_SESSIONS.pop(next(iter(_RUN_SESSIONS)), None)


def run_session(run_id):
    """The session a run belongs to, or None when not yet learned."""
    with _RUN_SESSIONS_LOCK:
        return _RUN_SESSIONS.get(str(run_id or ""))


def set_turn_event_context(session, turn_id):
    _turn_event_context.value = (session, turn_id) if turn_id else None


def turn_event_session():
    """The session of the turn RUNNING on this thread, or "" (never raises).

    The ONE reader of the turn context (autodebug 20270101-0534: a tool handler that
    carries no `run_id` still runs inside a turn, and the session it belongs to is
    already known here — no other module reads the thread-local directly).
    """
    ctx = getattr(_turn_event_context, "value", None)
    if not isinstance(ctx, (tuple, list)) or not ctx:
        return ""
    return str(ctx[0] or "").strip()


def add_listener(fn):
    """Register `fn(event)` for every published event (idempotent). Returns True.

    One owner for non-SSE subscribers; the Telegram channel is the first user.
    Listeners run OUTSIDE every lock and a broken one is swallowed, so a slow or
    failing subscriber can never stall the durable log or the SSE fan-out.
    """
    if not callable(fn):
        return False
    with _sse_lock:
        if fn not in _listeners:
            _listeners.append(fn)
    return True


def remove_listener(fn):
    """Unregister a listener added with `add_listener` (True when it was present)."""
    with _sse_lock:
        try:
            _listeners.remove(fn)
        except ValueError:
            return False
    return True


def publish(kind, **data):
    """Record an event in the SQLite store + memory cache, fan out to SSE.

    Payload keys never override the envelope: the event's own `id`/`ts` are
    the monotonic feed coordinates, so payloads that carry a domain `id`
    (checkpoints, approvals, ...) are stored under `<kind>_id` instead.
    """
    global _feed_seq
    # 2026-12-28: route a run-named event to its session. Tool/approval/harness
    # events carry `run` but not `session`; the run journal is per-session, so fill
    # it from the memo learned at `run.start`. Do this BEFORE the turn-context
    # check so a run-named tool event still gets its `turn_id`.
    _run = data.get("run")
    if _run and not data.get("session"):
        _sid = run_session(_run)
        if _sid:
            data["session"] = _sid
    if kind == "run.start" and _run:
        bind_run(_run, data.get("session"))
    context = getattr(_turn_event_context, "value", None)
    if context and data.get("session") == context[0]:
        data.setdefault("turn_id", context[1])
    with _feed_lock:
        # JAG-295-fix: rename the payload's own domain `id`/`ts` BEFORE persisting.
        # Otherwise the SQLite row stored a payload `id`, and on replay
        # (events_since: {**json.loads(r[3])}) it overwrote the integer envelope id
        # — the durable store diverged from the in-memory feed.
        for k in ("id", "ts"):
            if k in data:
                data[k + "_id"] = data.pop(k)
        # HD-4: `caused_by` is the one TYPED provenance edge — a child event names
        # the parent event it derives from. Validate to a positive int so a garbage
        # value never becomes an un-walkable edge (an invalid one is dropped).
        if "caused_by" in data:
            try:
                _pid = int(data["caused_by"])
            except (TypeError, ValueError):
                data.pop("caused_by", None)
            else:
                if _pid > 0:
                    data["caused_by"] = _pid
                else:
                    data.pop("caused_by", None)
        if kind in _DEDUPE_KINDS:
            try:
                _sig = (kind, json.dumps(data, ensure_ascii=False, sort_keys=True))
            except Exception:  # noqa: BLE001 — an unserialisable payload is never deduped
                _sig = None
            if _sig is not None and _last_pub.get("sig") == _sig:
                return _last_pub.get("event")
            _last_pub["sig"] = _sig
        ts = round(time.time(), 3)
        with db_lock:
            cur = db().execute("INSERT INTO events(ts, kind, data) VALUES(?,?,?)",
                               (ts, kind, json.dumps(data, ensure_ascii=False)))
            # IR-3 (1e9a932cbfec): a `graph.error` that names a run also lands on the run
            # record — the events log is a pruned replay buffer, the run row is the
            # durable home. One write path, so no emit site and no consumer changes.
            if kind == "graph.error" and data.get("run"):
                try:
                    db().execute("UPDATE runs SET error=? WHERE id=?",
                                 (str(data.get("error") or "")[:2000], str(data["run"])))
                except sqlite3.Error:
                    pass
            db().commit()
        _feed_seq = cur.lastrowid
        event = {"id": _feed_seq, "ts": ts, "kind": kind, **data}
        _feed.append(event)
        _last_pub["event"] = event
        # 2026-12-12: the registered turn's HEARTBEAT. A live turn publishes
        # constantly (deltas, tool results, phases); a dead one publishes nothing, so
        # this one write is what lets `_sweep_stale` tell the two apart. Lock order is
        # `_feed_lock` -> `_ACTIVE_CHAT_LOCK`, and the sweep never publishes while
        # holding `_ACTIVE_CHAT_LOCK`, so they can never deadlock.
        # 2026-12-13: refresh ONLY for an event that BELONGS to the registered turn
        # (`_belongs_to_turn`). A FOREIGN event for the same session (`chat.user`,
        # `chat.run`, `goal.*`, `session.*`, a restart notice, another agent's message)
        # must NOT refresh it — otherwise a leaked registration is kept alive forever
        # and the hard ceiling in `_sweep_stale_locked` is the only thing that can clear
        # it. Measured: `architect` reported running with `turn_id: null`.
        try:
            _hb = data.get("session")
            if _hb:
                _ev_turn = data.get("turn_id")
                with _ACTIVE_CHAT_LOCK:
                    _rec = _ACTIVE_CHAT.get(_hb)
                    if _rec is not None and _belongs_to_turn(_rec, _ev_turn, kind):
                        _rec["ts"] = ts
        except Exception:  # noqa: BLE001 — a heartbeat must never break the feed
            pass
        payload = "id: {id}\nevent: {kind}\ndata: {data}\n\n".format(
            id=event["id"], kind=kind, data=json.dumps(event, ensure_ascii=False)
        )
        # Keep fan-out in the same order as durable IDs across publishers.
        with _sse_lock:
            for q in list(_sse_queues):
                try:
                    q.put_nowait(payload)
                except Exception:  # noqa: BLE001 — a slow subscriber drops the live frame; the durable log is already written
                    pass
    try:
        from longrun.core import matrix as _mtx
        _mtx.call_hook("core", "on_event", event, default=None)
    except Exception:  # noqa: BLE001
        pass
    # Non-SSE subscribers (the Telegram channel): snapshot under the lock, call
    # OUTSIDE it, swallow a broken one — the durable log and SSE are already done.
    if _listeners:
        with _sse_lock:
            _subs = list(_listeners)
        for _fn in _subs:
            try:
                _fn(event)
            except Exception:  # noqa: BLE001 — a subscriber must never break the feed
                pass
    # 2026-12-28: the durable RUN JOURNAL — ONE append-only file per session
    # (`data/sessions/<sid>.journal.jsonl`, `util/runjournal.py`) that reconstructs
    # the run instant-by-instant: turns, tool calls, delegations, and every
    # warning/error/tool failure. Written HERE, at the single event choke point,
    # OUTSIDE every lock and fail-open, so a broken journal can never stall the
    # live feed; streaming frames are filtered inside the store. This is the
    # operator's reconstruction + auto-bugfind spine.
    try:
        from longrun.util import runjournal as _rj
        _rj.append_event(event)
    except Exception:  # noqa: BLE001 — the journal must never break the feed
        pass
    # 2027-01-01 (mandate): a TERMINAL run event closes the session's inflight
    # record — not only `chat.done`. `turn_end` already closes it with the turn
    # TOKEN on every end-of-turn path (and publishes `chat.done`/`turn.ended`), so
    # this sweep covers the terminal kinds `turn_end` does NOT emit — `run.end`
    # and `chat.stream.end` — for a path that ends a run without calling it. It
    # drops the record ONLY when no turn is active for the session, so a newer
    # turn's fresh record is never dropped. Best effort, never breaks the feed.
    if (data.get("session") and (kind in _TURN_TERMINAL_KINDS
                                or kind.endswith(".abort"))):
        try:
            from longrun.core import inflight as _inflight_t
            _inflight_t.sweep_terminal(data.get("session"))
        except Exception:  # noqa: BLE001 — bookkeeping must never break the feed
            pass
    return event


#: The run-terminal kinds `turn_end` does NOT publish itself. `chat.done`,
#: `chat.error` and `turn.ended` are emitted by `turn_end`, which closes the
#: record there with the turn TOKEN (an older turn's late end must never drop a
#: newer turn's record — e5c1a7b39d24 E2); the sweep here must NOT redo that with
#: a weaker guard. Kept beside `publish` — the one place that acts on them.
_TURN_TERMINAL_KINDS = ("run.end", "chat.stream.end")


def turn_begin(sid, started_ts=None):
    """JAG-325: bracket ANY turn — stream, sync or in-process MCP — as running.

    `_ACTIVE_CHAT` is the SERVER TRUTH the session list reports as `running`
    (JAG-323). Only the STREAMING path used to register, so a turn driven by the
    synchronous `POST /api/chat` or by the in-process MCP `chat` ran with NO
    graphical signal: the left panel showed the session idle while the model burned
    GPU/tokens — the same "phantom run" (SEVERE). Every entry point MUST call this
    before the model call and `turn_end` after it, whatever the outcome.

    `started_ts` (2026-12-26, operator: *"the turn time … resets at restart … shall
    be continuous"*): the turn's ORIGINAL start time. A fresh turn passes None
    (stamped now); a RESUMED turn passes the origin it already had, so the whole-turn
    elapsed time survives the restart — `chat.run` carries it to the client and
    `turn_end` measures `duration_s` from it, never from this re-registration instant.

    Returns a per-turn token so a newer turn that replaced this registration is
    never un-marked by an older one finishing late.
    """
    tok = object()
    ev0 = feed_seq()
    _now = time.time()
    try:
        _origin = float(started_ts) if started_ts else _now
    except (TypeError, ValueError):
        _origin = _now
    with _ACTIVE_CHAT_LOCK:
        # 2026-12-27 (turn timer): a bare re-begin while this session's turn is
        # already active must PRESERVE the first origin — api_v02/sync callers
        # bracket mid-turn work with turn_begin(None), and stamping now reset
        # the client clock (240s turn repainted as 20.0s). An explicit
        # started_ts (a resumed turn) still wins.
        if not started_ts:
            _cur = _ACTIVE_CHAT.get(sid) or {}
            if _cur.get("started_ts"):
                _origin = float(_cur["started_ts"])
        # 2026-12-13: `t0` (registration time) beside `ts` (heartbeat), so the hard
        # ceiling in `_sweep_stale_locked` can bound a turn whose `ts` is kept fresh by
        # a foreign event for the same session.
        _ACTIVE_CHAT[sid] = {"ev0": ev0, "ts": _now, "t0": _now, "tok": tok,
                             "started_ts": _origin}
    # 2026-11-10: mirror the in-memory registry to disk at REAL TIME, so a restart
    # knows which sessions were mid-turn when the process died (core/inflight.py).
    try:
        from longrun.core import inflight as _inflight
        _inflight.begin(sid, tok, started_ts=_origin)
    except Exception:  # noqa: BLE001 — a bookkeeping write must not break a turn
        pass
    publish("chat.run", session=sid, started_ts=_origin)
    return tok


def turn_end(sid, tok=None, publish_done=True):
    """Release a `turn_begin` bracket, clear the running signal, and close the claim.

    ccc7b4cd2475: a `doing` todo is a claim that the step is being worked RIGHT NOW, so it
    cannot outlive the turn that was working it. This is the ONE place every turn
    ends (stream, sync and in-process MCP), which is why the correction lives here
    instead of in each loop: when the released turn really was the last one, every
    `doing` node of the session's plan goes back to `todo`. A newer turn that
    replaced this registration is untouched — it owns the steps it is working.

    `publish_done=False` exists for the streaming path, which ships its OWN terminal
    frame: emitting a second `chat.done` on the feed would close a re-attach stream
    of a later turn early.
    """
    released = False
    with _ACTIVE_CHAT_LOCK:
        cur = _ACTIVE_CHAT.get(sid)
        if tok is None or (cur or {}).get("tok") is tok:
            _ACTIVE_CHAT.pop(sid, None)
            released = True
        still_running = sid in _ACTIVE_CHAT
    if released and not still_running:
        _release_doing_todos(sid)
    # 2027-01-01 (mandate E): the durable inflight record is closed on EVERY
    # end-of-turn path, not only while this call still owned the in-memory
    # registration. A record left behind by a turn that ENDED is exactly what a
    # later boot reads as "the process died mid-turn" and resumes as a phantom run
    # (live 2027-01-01: a turn closed at 19:48, a restart at 19:50 resumed it). The
    # token guard lives in `inflight.end`, so a NEWER turn's record is never
    # dropped by the older turn's end.
    try:
        from longrun.core import inflight as _inflight
        _inflight.end(sid, tok)
    except Exception:  # noqa: BLE001 — a bookkeeping write must not break a turn
        pass
    if publish_done:
        # IR-4: the feed's `chat.done` carries the turn duration the client reads
        # (`_turnEnd(d.duration_s)`); it was only on the persisted meta. The bracket
        # recorded `ts` at `turn_begin`, so compute it here (fail-open).
        # 2026-12-26: measure from the turn's ORIGIN (`started_ts`), not this last
        # bracket's `ts` — a resumed turn that survived a restart must report its
        # WHOLE elapsed time, not only the post-restart segment (operator: "shall be
        # continuous").
        _dur = None
        try:
            _base = (cur or {}).get("started_ts")
            if _base is None and isinstance(cur, dict):
                _base = cur.get("ts")
            if _base:
                _dur = round(time.time() - float(_base), 1)
        except Exception:  # noqa: BLE001 — timing must never break a turn
            _dur = None
        if _dur is not None:
            publish("chat.done", session=sid, duration_s=_dur)
        else:
            publish("chat.done", session=sid)


def _release_doing_todos(sid):
    """ccc7b4cd2475: nothing is `doing` when nothing is running (never breaks a turn)."""
    try:
        from longrun.plan import taskgraph
        g = taskgraph.load(sid)
        if g and g.get("nodes"):
            taskgraph.release_doing(g)
    except Exception:  # noqa: BLE001 — the feed/log must never fail a turn end
        pass


def set_turn_sink(sid, fn):
    """Attach the ACTIVE turn's render sink (its `on_event`) to the session.

    A tool that prints WHILE it runs — today only `shell` — must reach the
    browser's OWN-turn stream (`/api/chat/stream`), not just the durable feed and
    the re-attach stream: otherwise the card stays blank until `tool.result`
    arrives at the end (exactly the operator's "write the field live, not only at
    the end"). The streaming path registers its `_emit` here; `turn_end` (or the
    stream's own teardown) drops the whole record and the sink with it.
    """
    if not sid:
        return
    with _ACTIVE_CHAT_LOCK:
        cur = _ACTIVE_CHAT.get(sid)
        if cur is not None:
            cur["sink"] = fn


def turn_sink(sid):
    """The active turn's render sink for `sid`, or None (no streaming turn)."""
    if not sid:
        return None
    with _ACTIVE_CHAT_LOCK:
        return (_ACTIVE_CHAT.get(sid) or {}).get("sink")


def events_since(last_id, limit=None):
    """Replay events after last_id: memory cache first, SQLite as source of truth.
    An empty in-memory buffer must NOT short-circuit replay — the store is durable.

    JAG-295-fix: `limit` caps the replay to the NEWEST `limit` rows. The durable log
    can hold millions of events; an unbounded replay both materialises the whole log
    server-side and hands the client an enormous backlog frame.
    """
    with _feed_lock:
        if _feed and _feed[0]["id"] <= last_id + 1:
            out = [e for e in _feed if e["id"] > last_id]
            return out[-limit:] if limit else out
    with db_lock:
        if limit:
            rows = db().execute(
                "SELECT id, ts, kind, data FROM (SELECT id, ts, kind, data FROM events "
                "WHERE id > ? ORDER BY id DESC LIMIT ?) ORDER BY id",
                (last_id, int(limit))).fetchall()
        else:
            rows = db().execute(
                "SELECT id, ts, kind, data FROM events WHERE id > ? ORDER BY id", (last_id,)
            ).fetchall()
    return [{"id": r[0], "ts": r[1], "kind": r[2], **json.loads(r[3])} for r in rows]


def events_page(last_id, limit, until):
    """Return the next bounded page through a fixed durable high-water mark."""
    limit = int(limit)
    if limit <= 0:
        raise ValueError("limit must be positive")
    with db_lock:
        rows = db().execute(
            "SELECT id, ts, kind, data FROM events "
            "WHERE id > ? AND id <= ? ORDER BY id ASC LIMIT ?",
            (int(last_id), int(until), limit)).fetchall()
    return [{"id": r[0], "ts": r[1], "kind": r[2], **json.loads(r[3])} for r in rows]


def replay_page(last_id, limit, until):
    """Read a replay page and its retention boundary under the same lock."""
    limit = int(limit)
    if limit <= 0:
        raise ValueError("limit must be positive")
    with db_lock:
        conn = db()
        floor = conn.execute(
            "SELECT value FROM event_replay_metadata WHERE key='retention_floor'"
        ).fetchone()
        rows = conn.execute(
            "SELECT id, ts, kind, data FROM events "
            "WHERE id > ? AND id <= ? ORDER BY id ASC LIMIT ?",
            (int(last_id), int(until), limit)).fetchall()
    return (int(floor[0]) if floor else 0,
            [{"id": r[0], "ts": r[1], "kind": r[2], **json.loads(r[3])} for r in rows])


def query_events(session=None, kind=None, since=None, until=None, limit=200):
    """JAG-262: filtered history from the durable event log (post-mortem).

    The live feed only replays by id. This answers "what happened to session X"
    (or a kind / time window) after the fact — the evidence needed to diagnose a
    stuck or killed turn. Newest first.
    """
    where, args = [], []
    if kind:
        where.append("kind = ?")
        args.append(kind)
    # 2026-11-14 (bug hunt): convert the value BEFORE appending the clause. The
    # old order left `ts >= ?` in the WHERE with no bound argument when the value
    # was not a number, and sqlite raised `ProgrammingError: Incorrect number of
    # bindings` — so `GET /api/events?since=xyz` closed the connection with no
    # response instead of ignoring the filter.
    for _col, _val in (("ts >= ?", since), ("ts <= ?", until)):
        if _val is None or str(_val) == "":
            continue
        try:
            _num = float(_val)
        except (TypeError, ValueError):
            continue
        where.append(_col)
        args.append(_num)
    if session:
        where.append("data LIKE ?")
        args.append('%"session": "' + str(session) + '"%')
    sql = "SELECT id, ts, kind, data FROM events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    try:
        lim = max(1, min(int(limit or 200), 5000))
    except (TypeError, ValueError):
        lim = 200
    args.append(lim)
    with db_lock:
        rows = db().execute(sql, args).fetchall()
    return [{"id": r[0], "ts": r[1], "kind": r[2], "data": json.loads(r[3])} for r in rows]


def _as_pos_int(value):
    """Coerce to a positive int, else None (a malformed edge is not walkable)."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def event_by_id(event_id):
    """One event by its durable id, or None (invalid id / no such row). Read-only."""
    eid = _as_pos_int(event_id)
    if eid is None:
        return None
    with db_lock:
        row = db().execute("SELECT id, ts, kind, data FROM events WHERE id=?",
                           (eid,)).fetchone()
    if not row:
        return None
    return {"id": row[0], "ts": row[1], "kind": row[2], **json.loads(row[3])}


def lineage(event_id, depth=8):
    """Typed provenance: walk an event's `caused_by` parents up to `depth` hops.

    HD-4. Answers "which recorded events does this one derive from" — the evidence
    behind a step, not only "what happened". An event NAMES its parent with the
    `caused_by` field (a positive event id), written through the one `publish`
    choke point; the walk is POINT lookups (one row per hop), never a scan, and it
    is read-only. `truncated_by` says why the walk stopped: `None` (root reached),
    `depth` (still a parent past the cap), `cycle`, `missing` (parent pruned/absent),
    `invalid` / `no-event` (bad input). Returns `{root, chain, depth, truncated_by}`,
    newest-first in `chain` (the event, then its cause, then its cause's cause …).
    """
    eid = _as_pos_int(event_id)
    if eid is None:
        return {"root": None, "chain": [], "depth": 0,
                "truncated_by": "invalid", "error": "a positive event id is required"}
    try:
        cap = max(0, min(int(depth if depth is not None else 8), 64))
    except (TypeError, ValueError):
        cap = 8
    root = event_by_id(eid)
    if root is None:
        return {"root": eid, "chain": [], "depth": 0,
                "truncated_by": "no-event", "error": "no event with that id"}
    chain, seen, truncated_by = [root], {eid}, None
    while len(chain) - 1 < cap:
        pid = _as_pos_int(chain[-1].get("caused_by"))
        if pid is None:
            break
        if pid in seen:
            truncated_by = "cycle"
            break
        node = event_by_id(pid)
        if node is None:
            truncated_by = "missing"
            break
        chain.append(node)
        seen.add(pid)
    else:
        # consumed exactly `cap` ancestors; a further parent means we truncated.
        if _as_pos_int(chain[-1].get("caused_by")) is not None:
            truncated_by = "depth"
    return {"root": eid, "chain": chain, "depth": len(chain) - 1,
            "truncated_by": truncated_by}
