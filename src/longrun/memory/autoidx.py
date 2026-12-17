#!/usr/bin/env python3
"""Automatic background codebase indexing (JAG-2.9).

How the reference IDE harness does it (TRAE, Settings > Index & Docs > "automatic
indexing"): when a workspace is open it builds the index in the BACKGROUND and keeps
it up to date as files change — the chat merely consumes a warm index, it never
waits for a walk.

Longrun already had the right *incremental* builder (`codeindex.build` skips files
whose mtime+size did not change) but only a LAZY trigger: `codeindex.ensure_fresh`
runs just before an agent's search, so the FIRST search of a session pays the walk
and a plain chat never indexes at all.

This module moves that work off the request path. One daemon thread per workspace
re-runs the same incremental build on a debounced interval, backing off while
nothing changes and speeding up again after an edit. No new dependency, no watcher
API to install: the build's own mtime/size comparison IS the change detector, so a
no-op pass costs one directory walk and no writes.
"""
import os
import threading
import time

from longrun.memory import codeindex as _codeindex
from longrun.memory import indexcfg as _cfg

# JAG-2.9: the loop starts a few seconds after boot (the server is still wiring
# providers/backfills) and then polls. Two bounds keep it friendly: MIN while the
# tree is changing, MAX once it has been quiet for a while.
# 2026-12-18 (operator: "no hardcode … synced in real time"): all three are config
# keys, read live — an edit applies to the NEXT pass, no restart.
def _startup_delay_s():
    return max(0.0, _cfg.tuning_float("autoidx_startup_delay_s", 4.0))


def _poll_min_s():
    return max(0.5, _cfg.tuning_float("autoidx_poll_min_s", 10.0))


def _poll_max_s():
    return max(_poll_min_s(), _cfg.tuning_float("autoidx_poll_max_s", 60.0))

_LOCK = threading.Lock()
_STATE = {}   # realpath(ws) -> {"thread": Thread, "stop": Event, "last": dict}


def _interval():
    try:
        v = float(_cfg.load_config().get("auto_index_interval_s") or _poll_min_s())
    except Exception:  # noqa: BLE001 — a bad config must not stop the indexer
        v = _poll_min_s()
    return max(_poll_min_s(), min(_poll_max_s(), v))


def _loop(ws, stop, slot):
    delay = _startup_delay_s()
    interval = _interval()
    while not stop.is_set():
        if stop.wait(delay):
            return
        delay = interval
        try:
            if not _cfg.auto_index():
                slot["last"] = {"at": time.time(), "skipped": "auto_index off"}
                continue
            if not os.path.isdir(ws):
                slot["last"] = {"at": time.time(), "skipped": "workspace gone"}
                continue
            t0 = time.monotonic()
            res = _codeindex.build(ws)
            took = time.monotonic() - t0
            counts = {"files": (res or {}).get("files"),
                      "chunks": (res or {}).get("chunks"),
                      "embedded": (res or {}).get("embedded"),
                      "embed_error": (res or {}).get("embed_error")}
            slot["last"] = {"at": time.time(), "duration_s": round(took, 2),
                            **counts}
            _announce(ws, counts, res or {}, slot)
            # 2026-12-09: a pass whose EMBEDDINGS failed is not "quiet". Retrying a
            # refused provider every 10 s hammers it and makes the panel flicker;
            # back off to the ceiling until a pass actually embeds something.
            if (res or {}).get("embed_error"):
                interval = _poll_max_s()
            else:
                # Back off when the tree is quiet; a real edit costs one extra pass.
                interval = _poll_max_s() if took < 0.25 else _poll_min_s()
        except Exception as e:  # noqa: BLE001 — indexing must never kill the thread
            slot["last"] = {"at": time.time(), "error": "%s: %s" % (type(e).__name__, e)}
            interval = _poll_max_s()


def _announce(ws, counts, res, slot):
    """Publish `index.done` ONLY when a pass changed the index.

    The background pass used to be invisible: the Codebase panel kept showing a
    stale "Embedding incomplete" line until the operator clicked status. A feed
    event re-renders the panel (the WebUI already handles `index.done`) without
    spamming clients on the many no-op passes.
    """
    previous = slot.get("counts")
    if counts == previous:
        return
    slot["counts"] = counts
    try:
        from longrun.core.events import publish
        publish("index.done", workspace=ws, auto=True,
                files=counts.get("files"), chunks=counts.get("chunks"),
                embedded=counts.get("embedded"),
                embed_error=(res or {}).get("embed_error"))
    except Exception:  # noqa: BLE001 — visibility must never break indexing
        pass



def start(ws):
    """Start (idempotently) the background indexer for `ws`. Returns True if new."""
    if not ws:
        return False
    try:
        real = os.path.realpath(ws)
    except OSError:
        return False
    if not os.path.isdir(real):
        return False
    with _LOCK:
        cur = _STATE.get(real)
        if cur and cur["thread"].is_alive():
            return False
        stop = threading.Event()
        slot = {"thread": None, "stop": stop, "last": None}
        t = threading.Thread(target=_loop, args=(real, stop, slot),
                             name="autoidx", daemon=True)
        slot["thread"] = t
        _STATE[real] = slot
        t.start()
        try:  # 9b44f31c1854: register the cooperative stopper with the shutdown owner.
            from longrun.core import shutdown as _shutdown
            _shutdown.register("autoidx", stop_all)
        except Exception:  # noqa: BLE001 — registration is best-effort
            pass
        return True


def start_for_sessions(sessions=None):
    """Arm the indexer for EVERY workspace the known sessions use. Returns how many
    workers were newly started.

    A workspace must be watched because it is IN USE, not only because it is the
    DEFAULT one. Only the default (at boot) and a workspace set through the API got
    a worker, so a session-scoped workspace never had one: live 2026-11-02, 48
    sessions on one folder showed "no watcher for this workspace" with 92 files
    newer than the index, and the panel could only offer a manual rebuild. The walk
    is the same incremental build and `start` is idempotent, so re-arming on every
    boot costs one directory scan per workspace and nothing else.
    """
    rows = sessions
    if rows is None:
        try:
            from longrun.memory import stores
            rows = stores.list_sessions()
        except Exception:  # noqa: BLE001 — boot must never fail on the indexer
            return 0
    started, seen = 0, set()
    for s in rows or []:
        ws = (s or {}).get("workspace") if isinstance(s, dict) else None
        if not ws or ws in seen:
            continue
        seen.add(ws)
        try:
            if start(ws):
                started += 1
        except Exception:  # noqa: BLE001 — one bad workspace must not stop the rest
            continue
    return started


def stop(ws):
    """Stop the indexer for one workspace (no-op when it was never started)."""
    try:
        real = os.path.realpath(ws or "")
    except OSError:
        return
    with _LOCK:
        slot = _STATE.pop(real, None)
    if slot:
        slot["stop"].set()


def stop_all(timeout=5.0):
    """Signal every indexer to stop and JOIN them within `timeout` (9b44f31c1854).

    Returns True when every worker thread is gone (or none was running). Called by
    the service shutdown owner (`core/shutdown.run_all`).
    """
    with _LOCK:
        slots = list(_STATE.values())
        _STATE.clear()
    for slot in slots:
        slot["stop"].set()
    deadline = time.monotonic() + max(0.1, float(timeout))
    alive = False
    for slot in slots:
        t = slot.get("thread")
        if t and t.is_alive():
            t.join(timeout=max(0.1, deadline - time.monotonic()))
            alive = alive or t.is_alive()
    return not alive


def status():
    """Diagnostics: which workspaces are watched and when they last ran."""
    with _LOCK:
        items = list(_STATE.items())
    return {"workspaces": [{"workspace": ws,
                            "alive": bool(s["thread"] and s["thread"].is_alive()),
                            "last": s["last"]} for ws, s in items]}


def watch_state(ws):
    """State of the background indexer for ONE workspace (never raises)."""
    try:
        real = os.path.realpath(ws or "")
    except OSError:
        return {"watched": False, "interval_s": _interval()}
    with _LOCK:
        slot = _STATE.get(real)
        interval = _interval()
    if not slot:
        return {"watched": False, "interval_s": interval}
    return {"watched": bool(slot["thread"] and slot["thread"].is_alive()),
            "interval_s": interval, "last": slot.get("last")}

