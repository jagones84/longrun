"""Diagnostics self-remediation for the ONE mechanically fixable issue: `service.stale`.

WHY (2026-12-26, operator, furious and right): whenever anyone changed the
codebase without restarting the harness, Diagnostics sat at "1 issue"
(`service.stale`) until a human happened to restart it — it happened
continuously, and a diagnostics panel that stays red as decoration trains
everyone to ignore it. The stale class has an exact mechanical remedy (a
graceful restart onto the current build), so the harness applies it itself
and then RE-VERIFIES that diagnostics reads clean.

POLICY (the whole contract, no other issue is ever acted on):
  * ONLY `service.stale` auto-remediates. Every other diagnostics issue is
    reported, never acted on.
  * The restart goes through the ONE existing owner
    (`core/restart.schedule_restart`, force=True): it drains live turns to
    their step boundaries and resumes them from durable checkpoints — the
    remediation never kills a turn and never touches session data.
  * Guards against a restart loop: a cooldown between attempts and a max
    attempt count inside a rolling window, persisted in the data home so
    they survive the very restart they trigger.
  * If the new build fails to boot, the self-evolution WATCHDOG (the
    existing rollback owner) restores `last_good` and restarts; this module
    then verifies the restored service reads clean and stops.
  * Verification is part of the act: after the restart, the watcher in the
    NEW process confirms `service.stale` is gone and records the verdict;
    an attempt that does not clear the issue counts as failed and the
    guards above bound any retry.

State: `<data>/stale_remediation.json` (runtime state, never source).
Config: `runtime.stale_remediation_*` in config/tools.yaml.
"""
import json
import os
import threading
import time

from longrun.util import fswrite
from longrun.util.paths import DATA_DIR

STATE_NAME = "stale_remediation.json"

_DEFAULTS = {
    "enabled": 1,
    "interval_secs": 30,
    "cooldown_secs": 600,
    "max_attempts": 3,
    "window_secs": 3600,
}


def _cfg():
    out = dict(_DEFAULTS)
    try:
        from longrun.tools import registry
        rt = (registry.load_config() or {}).get("runtime") or {}
        for key in _DEFAULTS:
            raw = rt.get("stale_remediation_" + key)
            if raw is not None:
                out[key] = raw
    except Exception:  # noqa: BLE001 — a config read must never break the watch
        pass
    try:
        out["enabled"] = 1 if int(out["enabled"]) else 0
    except (TypeError, ValueError):
        out["enabled"] = 1
    for key in ("interval_secs", "cooldown_secs", "window_secs"):
        try:
            out[key] = max(1.0, float(out[key]))
        except (TypeError, ValueError):
            out[key] = float(_DEFAULTS[key])
    try:
        out["max_attempts"] = max(1, int(out["max_attempts"]))
    except (TypeError, ValueError):
        out["max_attempts"] = _DEFAULTS["max_attempts"]
    return out


def _state_path(data_dir=None):
    base = str(data_dir) if data_dir else DATA_DIR
    return os.path.join(base, STATE_NAME)


def _read_state(data_dir=None):
    try:
        with open(_state_path(data_dir), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 — a missing/corrupt state is a fresh state
        return {}


def _write_state(state, data_dir=None):
    try:
        path = _state_path(data_dir)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fswrite.write_json(path, state)
    except Exception:  # noqa: BLE001 — bookkeeping must never break remediation
        pass


def _ledger(kind, **fields):
    try:
        from longrun.util import improve
        improve.ledger_add(kind, origin="diagnostics", **fields)
    except Exception:  # noqa: BLE001
        pass


def _publish(kind, **fields):
    try:
        from longrun.core.events import publish
        publish(kind, **fields)
    except Exception:  # noqa: BLE001
        pass


def _stale_issue(issues):
    for issue in issues or []:
        if isinstance(issue, dict) and issue.get("code") == "service.stale":
            return issue
    return None


def _attempts_in_window(state, now, window_secs):
    return [float(t) for t in (state.get("attempts") or [])
            if isinstance(t, (int, float)) and now - float(t) < window_secs]


def check_once(now=None, data_dir=None, collect_fn=None, restart_fn=None,
               cfg=None):
    """One remediation pass. Returns a small verdict dict; never raises.

    `collect_fn`/`restart_fn` are the test seams; the defaults are the real
    diagnostics collector and the ONE restart owner.
    """
    now = float(now if now is not None else time.time())
    cfg = cfg or _cfg()
    state = _read_state(data_dir)
    try:
        if collect_fn is None:
            from longrun.core import diagnostics as _diag
            collect_fn = _diag.collect
        issues = (collect_fn() or {}).get("issues") or []
    except Exception as exc:  # noqa: BLE001 — a broken collector is reported, not acted on
        return {"ok": False, "action": "collect_failed", "error": str(exc)[:200]}
    stale = _stale_issue(issues)
    if stale is None:
        if state.get("pending"):
            state = {"attempts": [], "pending": None, "verified_at": now}
            _write_state(state, data_dir)
            _ledger("diagnostics.stale_remediated", verified=True)
            _publish("diagnostics.stale_remediated", verified=True)
            return {"ok": True, "action": "verified_clean"}
        return {"ok": True, "action": "clean"}
    if not cfg["enabled"]:
        return {"ok": True, "action": "disabled", "issue": stale.get("code")}
    attempts = _attempts_in_window(state, now, cfg["window_secs"])
    if len(attempts) >= cfg["max_attempts"]:
        return {"ok": False, "action": "attempts_exhausted",
                "attempts": len(attempts)}
    if attempts and now - attempts[-1] < cfg["cooldown_secs"]:
        return {"ok": True, "action": "cooldown",
                "retry_in_secs": round(cfg["cooldown_secs"] - (now - attempts[-1]), 1)}
    # Record the attempt BEFORE restarting: the guards must survive the
    # restart they authorise, or a build that stays stale would loop forever.
    attempts.append(now)
    state = {"attempts": attempts, "pending": {"at": now, "file": stale.get("file")}}
    _write_state(state, data_dir)
    if restart_fn is None:
        from longrun.core import restart as _restart
        restart_fn = _restart.schedule_restart
    try:
        res = restart_fn(session_id=None,
                         reason="diagnostics auto-remediation: service.stale",
                         force=True)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "action": "restart_failed", "error": str(exc)[:200]}
    if isinstance(res, dict) and res.get("ok") is False:
        return {"ok": False, "action": "restart_refused", "result": res}
    _ledger("diagnostics.stale_restart_scheduled", attempt=len(attempts),
            file=stale.get("file"))
    _publish("diagnostics.stale_restart", attempt=len(attempts))
    return {"ok": True, "action": "restart_scheduled", "attempt": len(attempts)}


# ---------------------------------------------------------------- watcher ----

_WATCH = {"thread": None, "stop": None}


def _watch_loop(stop, interval):
    while not stop.is_set():
        try:
            check_once()
        except Exception:  # noqa: BLE001 — a watch must never kill the server
            pass
        stop.wait(interval)


def start_async(cfg=None):
    """Start the remediation watch on a daemon thread (what httpapi calls).

    Idempotent. The first pass runs one interval after boot, so a process
    that just restarted onto a new build verifies (or clears) the pending
    attempt its predecessor recorded.
    """
    if os.environ.get("LONGRUN_STALE_REMEDIATION", "") == "0":
        return None
    if _WATCH["thread"] is not None and _WATCH["thread"].is_alive():
        return _WATCH["thread"]
    cfg = cfg or _cfg()
    if not cfg["enabled"]:
        return None
    stop = threading.Event()
    _WATCH["stop"] = stop
    t = threading.Thread(target=_watch_loop, args=(stop, cfg["interval_secs"]),
                         name="stale-remediation", daemon=True)
    _WATCH["thread"] = t
    t.start()
    try:
        from longrun.core import shutdown as _shutdown
        _shutdown.register("stale.remediation", stop_stale_remediation)
    except Exception:  # noqa: BLE001 — registration is best-effort
        pass
    return t


def stop_stale_remediation(timeout=5.0):
    """Cooperative stopper (registered with the shutdown owner)."""
    stop = _WATCH.get("stop")
    if stop is None:
        return True
    stop.set()
    t = _WATCH.get("thread")
    if t is not None and t.is_alive():
        t.join(timeout=max(0.1, float(timeout)))
        return not t.is_alive()
    return True
