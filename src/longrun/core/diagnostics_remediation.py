"""Diagnostics self-remediation for the mechanically fixable diagnostics issues.

WHY (2026-12-26, operator, furious and right): whenever anyone changed the
codebase without restarting the harness, Diagnostics sat at "1 issue"
(`service.stale`) until a human happened to restart it — it happened
continuously, and a diagnostics panel that stays red as decoration trains
everyone to ignore it. The stale class has an exact mechanical remedy (a
graceful restart onto the current build), so the harness applies it itself and
then RE-VERIFIES that diagnostics reads clean.

WHY IT GREW A SECOND CLASS (2026-12-31, operator): the worktree "close-on-merge"
rule was only WRITTEN — five worktrees sat open on branches already merged
because NOTHING observed the rule. That defect has an exact mechanical remedy
too (`repogit.sweep_worktrees`: `worktree remove` + `branch -d` on a clean,
merged, non-main tree, keeping the restore tags), so it joins the same machinery.
This module therefore owns a small REGISTRY of mechanically fixable classes, not
one hardcoded case; the module name says so (`stale_remediation` was a misnomer).

POLICY (the whole contract, no other issue is ever acted on):
  * `service.stale` -> RESTART the service onto the current build, through the
    ONE existing owner (`core/restart.schedule_restart`, force=True): it drains
    live turns to their step boundaries and resumes them from durable
    checkpoints — the remediation never kills a turn and never touches session
    data.
  * `evo.merged_worktree_open` -> SWEEP the dangling merged worktrees
    (`core.repogit.sweep_worktrees`, which never touches a dirty, live, locked,
    unmerged or main tree and keeps the `evo/base-*`/`evo/restore-*` tags), then
    re-collect diagnostics and confirm the issue is GONE.
  * Every other diagnostics issue is reported, never acted on.
  * Guards against a loop: a cooldown between attempts and a max attempt count
    inside a rolling window, PER CODE, persisted in the data home so they survive
    the very restart they trigger.
  * If a new build fails to boot, the self-evolution WATCHDOG (the existing
    rollback owner) restores `last_good` and restarts; the watcher then verifies
    the restored service reads clean and stops.
  * Verification is part of the act: the stale restart is re-verified by the
    watcher in the NEW process (the old one is gone); the sweep is re-verified
    IN-PROCESS right after it runs. An attempt that does not clear the issue
    counts as failed and the guards above bound any retry.

State: `<data>/diagnostics_remediation.json` (runtime state, never source).
Config: `runtime.stale_remediation_*` in config/tools.yaml (the guard knobs are
shared across codes; the `stale_` prefix is kept to avoid a config migration).
"""
import json
import os
import threading
import time

from longrun.util import fswrite
from longrun.util.paths import DATA_DIR, REPO_ROOT

STATE_NAME = "diagnostics_remediation.json"

_DEFAULTS = {
    "enabled": 1,
    "interval_secs": 30,
    "cooldown_secs": 600,
    "max_attempts": 3,
    "window_secs": 3600,
}

#: Highest wins when more than one class reports at once (the waterfall the
#: single-issue case collapses to one entry).
_PRIORITY = ("restart_scheduled", "sweep_done", "restore_done", "remediated",
             "sweep_unverified", "restore_refused", "restore_failed",
             "attempts_exhausted", "cooldown", "disabled", "verified_clean", "clean")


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


def _collect(collect_fn):
    """Return the current diagnostics issue list, or None on a broken collector."""
    if collect_fn is None:
        from longrun.core import diagnostics as _diag
        collect_fn = _diag.collect
    try:
        return (collect_fn() or {}).get("issues") or []
    except Exception:  # noqa: BLE001 — a broken collector is reported, not acted on
        return None


def _entry(state, code):
    e = state.get(code)
    return e if isinstance(e, dict) else {"attempts": [], "pending": None}


def _attempts_in_window(entry, now, window_secs):
    return [float(t) for t in (entry.get("attempts") or [])
            if isinstance(t, (int, float)) and now - float(t) < window_secs]


#: ONE wording per remediation status, shipped WITH the status so the badge, the
#: panel and a log line can never describe the same state in three ways.
_REM_REASON = {
    "in_progress": "self-remediation is applying a remedy now",
    "exhausted": "self-remediation used its attempt budget — the operator must act",
    "cooldown": "a remedy just ran; the next attempt is inside the cooldown",
    "scheduled": "a registered remedy will act automatically",
    "disabled": "self-remediation is switched off in the runtime config",
    "manual": "no automatic remedy is registered for this class — the operator owns it",
}


def annotate(issues, data_dir=None, now=None):
    """Attach a `remediation` verdict to every issue, so the badge can EXPLAIN it.

    2027-01-01 (operator, three screenshots): the badge showed a mute COUNT with
    no way to know WHICH issue, since WHEN and what the self-heal is doing — the
    count alone was the bug. Read-only and best-effort: an unreadable state file
    degrades to `manual`, never raises, and never blocks the report.
    """
    now = float(now if now is not None else time.time())
    cfg = _cfg()
    state = _read_state(data_dir)
    out = []
    for issue in issues or []:
        if not isinstance(issue, dict):
            out.append(issue)
            continue
        code = str(issue.get("code") or "")
        spec = _REGISTRY.get(code)
        entry = _entry(state, code)
        used = _attempts_in_window(entry, now, cfg["window_secs"]) if spec else []
        if spec is None:
            status = "manual"
        elif not cfg["enabled"]:
            status = "disabled"
        elif entry.get("pending"):
            status = "in_progress"
        elif len(used) >= cfg["max_attempts"]:
            status = "exhausted"
        elif used and now - used[-1] < cfg["cooldown_secs"]:
            status = "cooldown"
        else:
            status = "scheduled"
        rem = {"status": status, "auto": spec is not None,
               "auto_reason": _REM_REASON.get(status, ""),
               "attempts": len(used), "max_attempts": cfg["max_attempts"]}
        if spec is not None and used and status in ("cooldown", "scheduled"):
            rem["next_at"] = used[-1] + cfg["cooldown_secs"]
        if entry.get("verified_at"):
            rem["verified_at"] = entry["verified_at"]
        out.append(dict(issue, remediation=rem))
    return out


def _act_restart(issue, entry, now, data_dir, seams):
    """`service.stale` remedy: one graceful restart via the ONE restart owner."""
    restart_fn = seams.get("restart_fn")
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
    _ledger("diagnostics.stale_restart_scheduled", attempt=len(entry["attempts"]),
            file=issue.get("file"))
    _publish("diagnostics.stale_restart", attempt=len(entry["attempts"]))
    return {"ok": True, "action": "restart_scheduled", "attempt": len(entry["attempts"])}


def _act_sweep(issue, entry, now, data_dir, seams):
    """`evo.merged_worktree_open` remedy: sweep the dangling merged worktrees."""
    sweep_fn = seams.get("sweep_fn")
    if sweep_fn is None:
        from longrun.core import repogit as _repogit
        sweep_fn = lambda: _repogit.sweep_worktrees(REPO_ROOT, dry_run=False)  # noqa: E731
    try:
        res = sweep_fn()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "action": "sweep_failed", "error": str(exc)[:200]}
    removed = [r.get("branch") for r in (res or {}).get("removed") or []]
    _ledger("diagnostics.merged_worktree_swept", removed=removed)
    _publish("diagnostics.merged_worktree_swept", removed=len(removed))
    return {"ok": True, "action": "sweep_done", "removed": removed}


def _act_restore_trunk(issue, entry, now, data_dir, seams):
    """`evo.trunk_dirty` remedy: drop only PROVEN derived leftovers.

    2027-01-02 (autodebug 20270102-0620): a raw `git merge` bypassed
    evolve.merge, so the derived-doc sync it normally commits stayed as three
    modified tracked files in the shared checkout (`self.info` read `.dirty`,
    diagnostics read total 0). The remedy is the sanctioned recovery door —
    `evolution.restore_trunk()` restores ONLY a path byte-identical to the
    integration branch (or a generated doc whose only delta is the arch-stamp)
    and REFUSES anything carrying unique edits. A refusal is reported, never
    forced: uncommitted work is never dropped by a diagnostic.
    """
    restore_fn = seams.get("restore_fn")
    if restore_fn is None:
        from longrun.core import evolution as _evo
        restore_fn = _evo.restore_trunk
    try:
        res = restore_fn()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "action": "restore_failed", "error": str(exc)[:200]}
    res = res if isinstance(res, dict) else {}
    restored = list(res.get("restored") or [])
    refused = list(res.get("refused") or [])
    if res.get("ok") is False and not refused:
        # restore_trunk returned a plain failure (git error, unknown branch):
        # never report that as a successful remedy (evolve.review 2027-01-02).
        return {"ok": False, "action": "restore_failed", "restored": restored,
                "error": str(res.get("error") or "trunk restore failed")[:200]}
    _ledger("diagnostics.trunk_restored", restored=restored, refused=refused)
    _publish("diagnostics.trunk_restored", restored=len(restored),
             refused=len(refused))
    if refused:
        # unique edits: the remedy must NOT force them away, and the operator
        # has to act — report it as a refusal, never as a success.
        return {"ok": False, "action": "restore_refused", "restored": restored,
                "refused": refused, "error": str(res.get("error") or "")[:200]}
    return {"ok": True, "action": "restore_done", "restored": restored}


#: The REGISTRY: an issue code -> its remedy. `verify` names how the outcome is
#: confirmed: `deferred` (the restart replaces this process, so the NEW one
#: verifies) or `immediate` (re-collect in-process right after the act).
_REGISTRY = {
    "service.stale": {"act": _act_restart, "verify": "deferred"},
    "evo.merged_worktree_open": {"act": _act_sweep, "verify": "immediate"},
    "evo.trunk_dirty": {"act": _act_restore_trunk, "verify": "immediate"},
}


def _verify_immediate(code, collect_fn, state, data_dir, now):
    """Re-collect and record the verdict of an in-process remedy. Returns bool."""
    issues = _collect(collect_fn)
    if issues is None:
        return False
    if any(isinstance(i, dict) and i.get("code") == code for i in issues):
        return False
    entry = _entry(state, code)
    entry["pending"] = None
    entry["verified_at"] = now
    state[code] = entry
    _write_state(state, data_dir)
    _ledger("diagnostics.remediated_verified", code=code)
    _publish("diagnostics.remediated_verified", code=code)
    return True


def _pick(results):
    """Fold every class's verdict into ONE (highest-priority) result."""
    if not results:
        return {"ok": True, "action": "clean"}
    for action in _PRIORITY:
        for r in results:
            if r.get("action") == action:
                return r
    return results[0]


def check_once(now=None, data_dir=None, collect_fn=None, restart_fn=None,
               sweep_fn=None, restore_fn=None, cfg=None):
    """One remediation pass over the registry. Returns a verdict dict; never raises.

    `collect_fn`/`restart_fn`/`sweep_fn` are the test seams; the defaults are the
    real diagnostics collector, the ONE restart owner and the sweep owner.
    """
    now = float(now if now is not None else time.time())
    cfg = cfg or _cfg()
    state = _read_state(data_dir)
    issues = _collect(collect_fn)
    if issues is None:
        return {"ok": False, "action": "collect_failed"}
    codes_present = {i.get("code") for i in issues if isinstance(i, dict)}
    seams = {"restart_fn": restart_fn, "sweep_fn": sweep_fn,
             "restore_fn": restore_fn}
    results = []
    for code, spec in _REGISTRY.items():
        entry = _entry(state, code)
        if code not in codes_present:
            # A code that WAS pending (or had escalated) and is now gone: the
            # remedy worked / the operator acted. Clear the record, escalation
            # included, so a LATER relapse escalates afresh instead of silently
            # inheriting a stale "already told them" flag.
            if entry.get("pending") or entry.get("escalated"):
                state[code] = {"attempts": [], "pending": None, "verified_at": now}
                _write_state(state, data_dir)
                _ledger("diagnostics.remediated_verified", code=code)
                _publish("diagnostics.remediated_verified", code=code)
                results.append({"ok": True, "action": "verified_clean", "code": code})
            continue
        if not cfg["enabled"]:
            results.append({"ok": True, "action": "disabled", "code": code})
            continue
        attempts = _attempts_in_window(entry, now, cfg["window_secs"])
        if len(attempts) >= cfg["max_attempts"]:
            # 2027-01-01: a self-heal that CANNOT act must SAY so, once, instead of
            # staying silent — the operator only learned of it by noticing the
            # badge. `escalated` makes the notice fire on the transition, not on
            # every watch pass.
            if not entry.get("escalated"):
                entry = dict(entry, escalated=True)
                state[code] = entry
                _write_state(state, data_dir)
                _ledger("diagnostics.escalation", code=code, attempts=len(attempts))
                _publish("diagnostics.escalation", code=code,
                         attempts=len(attempts), reason=_REM_REASON["exhausted"])
            results.append({"ok": False, "action": "attempts_exhausted",
                            "attempts": len(attempts), "code": code})
            continue
        if attempts and now - attempts[-1] < cfg["cooldown_secs"]:
            results.append({"ok": True, "action": "cooldown", "code": code,
                            "retry_in_secs": round(
                                cfg["cooldown_secs"] - (now - attempts[-1]), 1)})
            continue
        # Record the attempt BEFORE acting: the guards must survive the restart a
        # remedy may authorise, or a build that stays broken would loop forever.
        attempts.append(now)
        entry = {"attempts": attempts, "pending": {"at": now, "code": code}}
        state[code] = entry
        _write_state(state, data_dir)
        issue = next((i for i in issues
                      if isinstance(i, dict) and i.get("code") == code), {})
        res = spec["act"](issue, entry, now, data_dir, seams)
        if res.get("ok") and spec["verify"] == "immediate":
            if _verify_immediate(code, collect_fn, state, data_dir, now):
                res["action"] = "remediated"
            else:
                res["action"] = "sweep_unverified"
        res.setdefault("code", code)
        results.append(res)
    return _pick(results)


# ---------------------------------------------------------------- watcher ----

_WATCH = {"thread": None, "stop": None}


def _env_disabled():
    """The runtime kill-switch: `LONGRUN_DIAGNOSTICS_REMEDIATION=0` (or the legacy
    `LONGRUN_STALE_REMEDIATION=0`) turns the whole watcher off."""
    for name in ("LONGRUN_DIAGNOSTICS_REMEDIATION", "LONGRUN_STALE_REMEDIATION"):
        if os.environ.get(name, "") == "0":
            return True
    return False


def _watch_loop(stop, interval):
    while not stop.is_set():
        try:
            check_once()
        except Exception:  # noqa: BLE001 — a watch must never kill the server
            pass
        stop.wait(interval)


def start_async(cfg=None):
    """Start the remediation watch on a daemon thread (what httpapi calls).

    Idempotent. The first pass runs one interval after boot, so a process that
    just restarted onto a new build verifies (or clears) the pending attempt its
    predecessor recorded.
    """
    if _env_disabled():
        return None
    if _WATCH["thread"] is not None and _WATCH["thread"].is_alive():
        return _WATCH["thread"]
    cfg = cfg or _cfg()
    if not cfg["enabled"]:
        return None
    stop = threading.Event()
    _WATCH["stop"] = stop
    t = threading.Thread(target=_watch_loop, args=(stop, cfg["interval_secs"]),
                         name="diagnostics-remediation", daemon=True)
    _WATCH["thread"] = t
    t.start()
    try:
        from longrun.core import shutdown as _shutdown
        _shutdown.register("diagnostics.remediation", stop_diagnostics_remediation)
    except Exception:  # noqa: BLE001 — registration is best-effort
        pass
    return t


def stop_diagnostics_remediation(timeout=5.0):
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
