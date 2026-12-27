"""Service shutdown owner — one idempotent stop-and-join for the background LOOPS.

C-002 (`.agent/docs/research/notes/2026-12/2026-12-01_longrun-quality-ledger.md`,
2026-12-01): the server's background LOOPS — the routine scheduler, the event pruner
and the per-workspace indexers — are daemon threads with no stop/join owner, so a
`systemctl restart` (SIGTERM) relied on the interpreter tearing them down mid-cycle
instead of asking them to finish. A worker REGISTERS its cooperative stopper at start
(`register`); on shutdown the server calls `run_all` ONCE, which invokes every stopper
with a bounded budget and reports which ones did not answer in time — and never
raises.

Scope, on purpose: only the service's own background LOOPS. In-flight agent TURNS
(a `jobs` worker, a `subagent`) are NOT stopped here — the durable reconcile on the
next boot owns them (`jobs.reconcile` / `inflight.recover`) and killing a turn is
forbidden (`Never kill an agent turn`, `AGENTS.md`). This module adds the missing
cooperative stop for the loops only.
"""
import os
import threading
import time

_LOCK = threading.Lock()
_HOOKS: "list[tuple[str, object]]" = []   # (name, stop_fn) in registration order
_DONE = False
# One summary line per real shutdown; a test may set this False to keep output clean.
_HOOKS_VERBOSE = os.environ.get("LONGRUN_SHUTDOWN_QUIET") != "1"


# ---------------------------------------------------------------------------
# 2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE"):
# a restart must never kill a turn. On shutdown the server asks every live
# turn to PARK at its next step boundary (see `requested()` in the turn loop)
# and stops accepting new ones; `run_all` then waits — bounded — for the
# in-flight set to empty before the process is allowed to die. A turn that
# parks is continued on boot from its durable checkpoint (`core/turnstate.py`)
# with the same counters: nothing is lost, and no fake "[Harness restart]"
# user message is ever needed again.
_REQUESTED = False
_REQUESTED_LOCK = threading.Lock()


def request():
    """Ask every live turn to park at its next step boundary (idempotent)."""
    global _REQUESTED
    with _REQUESTED_LOCK:
        _REQUESTED = True


def requested():
    """True while a drain is in progress (new turns must be refused)."""
    with _REQUESTED_LOCK:
        return _REQUESTED


def reset_requested():
    """Test seam: a fresh process state (mirrors `reset()` below)."""
    global _REQUESTED
    with _REQUESTED_LOCK:
        _REQUESTED = False


def wait_idle(timeout=60.0, poll=0.25):
    """Wait (bounded) for every in-flight turn to park and leave.

    Returns True when the in-flight set went empty (every turn parked — the
    process may exit, nothing is lost); False when the bound elapsed with
    turns still live (the caller exits anyway: their durable checkpoints
    survive, and boot continues them — a slow drain is never a deadlock).
    Never raises.
    """
    try:
        from longrun.core import inflight as _inflight
    except Exception:  # noqa: BLE001 — no reader is "nothing to wait for"
        return True
    deadline = time.monotonic() + max(0.0, float(timeout or 0))
    while True:
        try:
            if not (_inflight.snapshot() or {}):
                return True
        except Exception:  # noqa: BLE001 — a failed read is not a live turn
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)


def register(name, fn):
    """Register a cooperative stopper `fn(timeout)` for the worker `name`.

    Idempotent per name: re-registering the SAME name REPLACES its stopper, so a
    worker restarted inside one process is never stopped twice (and the newest stop
    function wins).
    """
    name = str(name or "")
    if not name or not callable(fn):
        return
    with _LOCK:
        for i, (n, _f) in enumerate(_HOOKS):
            if n == name:
                _HOOKS[i] = (name, fn)
                return
        _HOOKS.append((name, fn))


def registered():
    """The names currently registered, in boot order (diagnostics + tests)."""
    with _LOCK:
        return [n for n, _f in _HOOKS]


def run_all(timeout=5.0):
    """Stop every registered worker ONCE. Idempotent; never raises.

    Returns ``{"already": bool, "ran": [names], "failed": ["name: err"], "elapsed": s}``.
    A worker whose stopper raises is reported in ``failed`` and the sweep continues —
    shutdown must not stop on one bad hook.
    """
    global _DONE
    with _LOCK:
        if _DONE:
            return {"already": True, "ran": [], "failed": [], "elapsed": 0.0}
        _DONE = True
        hooks = list(_HOOKS)
    ran, failed = [], []
    t0 = time.monotonic()
    # 2026-12-28 (measured: a `systemctl restart` idled 5.00 s while every other
    # stop was <1 s — ONE registered loop stopper was handed the WHOLE `timeout`
    # for its join and consumed it). The budget is for the SWEEP, not per
    # stopper: each hook gets a bounded slice of the ONE deadline, so no single
    # loop can hold the shutdown for the full budget. Boot order is preserved
    # (the owner pin `9b44f31c1854` requires it) and a fast sweep still exits as
    # soon as every hook has answered.
    budget = max(0.1, float(timeout or 0))
    deadline = t0 + budget
    slice_s = max(0.5, budget / max(1, len(hooks)))
    for name, fn in hooks:
        left = min(slice_s, deadline - time.monotonic())
        try:
            fn(left if left > 0 else 0.1)
            ran.append(name)
        except Exception as exc:  # noqa: BLE001 — shutdown must never fail
            failed.append("%s: %s" % (name, exc))
    elapsed = round(time.monotonic() - t0, 3)
    if _HOOKS_VERBOSE and (ran or failed):
        # One line the operator (and the journal) can read at every stop.
        print("Longrun shutdown: stopped %s%s (%.2fs)" % (
            ", ".join(ran) or "-",
            ("; FAILED: " + "; ".join(failed)) if failed else "", elapsed), flush=True)
    return {"already": False, "ran": ran, "failed": failed, "elapsed": elapsed}


def reset():
    """Test seam: forget the registry and the ran flag, so a fresh process state
    can be simulated inside one interpreter."""
    global _DONE
    with _LOCK:
        _HOOKS.clear()
        _DONE = False
