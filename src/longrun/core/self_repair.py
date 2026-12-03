#!/usr/bin/env python3
"""Autonomous self-repair after a rolled-back self-evolution (RSI.md §5).

The operator's requirement (2026-12-03): **the harness repairs itself**. After the
watchdog rolls a broken evolution back, the RESTORED harness must start the repair
by itself — no operator prompt, no IDE agent — open the preserved
`evo/watchdog-failed-<ts>` tag in a fresh worktree, fix the root cause, run the
battery there, merge only when green, restart to prove the boot, and acknowledge
the record. The operator is INFORMED, never asked.

This module is the POLICY + the trigger:
  * `policy()` is pure and deterministic (bounded attempts, a cooldown that stops a
    loop, escalation at the cap) — that is what `v1516` pins;
  * `start()` is the boot hook (`core/httpapi.main` starts it on a daemon thread
    after the inflight resume sweep): it reads the watchdog's ONE record through
    `core.evolution.boot_failure` (the same reader as the report block), creates a
    visible `Self-Repair <tag>` session and runs ONE agent turn with a strict brief.

Safety: attempts live in `<state>/repair_state.json` (the watchdog stays the only
writer of `failed.json`); `master` and `watchdog.py` are forbidden by the brief; a
repair that breaks the boot again produces a NEW record, and the cap stops the loop
and leaves the record for the operator ("operator needed").
"""
import json
import os
import threading
import time

#: Consecutive automatic repairs allowed; then the harness ESCALATES (never loops).
MAX_ATTEMPTS = int(os.environ.get("LONGRUN_REPAIR_MAX", "2") or 2)
#: After this quiet window the counter resets: a fresh failure an hour later is a
#: new problem, not a repetition of the same broken loop.
COOLDOWN_S = int(os.environ.get("LONGRUN_REPAIR_COOLDOWN", "3600") or 3600)
#: Delay before the boot attempt: the HTTP listener, providers and the resume
#: sweep must be ready before a turn can run.
START_DELAY_S = float(os.environ.get("LONGRUN_REPAIR_DELAY", "12") or 12)

STATE_NAME = "repair_state.json"


def _state_path():
    """Beside the watchdog's record — ONE state directory (`LONGRUN_WD_STATE`)."""
    from longrun.core import evolution
    return os.path.join(evolution._state_dir(), STATE_NAME)


def load_state():
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def save_state(state):
    p = _state_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=1, sort_keys=True)
        os.replace(tmp, p)
    except OSError:
        pass
    return state


def policy(record, state=None, now=None):
    """What the harness MUST do about the failure — pure, deterministic.

    Returns `{"action": "none"|"repair"|"escalate", ...}`. The cooldown resets the
    counter so a one-off failure is repaired, while a repair that keeps breaking the
    boot reaches the cap and escalates instead of looping.
    """
    if not record or not record.get("tag"):
        return {"action": "none", "why": "no failure record"}
    now = time.time() if now is None else float(now)
    st = dict(state or {})
    try:
        last_f = float(st.get("last_ts"))
        have_ts = True
    except (TypeError, ValueError):
        last_f, have_ts = 0.0, False
    # No usable timestamp (or an older-than-cooldown one) ⇒ the counter cannot prove
    # it belongs to THIS failure: reset it. `last_ts: 0` is a real timestamp here, not
    # "missing" — a truthiness test used to keep the counter forever.
    stale = (not have_ts) or (now - last_f) > COOLDOWN_S
    if stale:
        st = {}
    n = 0
    try:
        n = int(st.get("attempts") or 0)
    except (TypeError, ValueError):
        n = 0
    if n >= MAX_ATTEMPTS:
        return {"action": "escalate", "attempts": n,
                "why": ("automatic self-repair already tried %d time(s) — the "
                        "OPERATOR must decide" % n)}
    return {"action": "repair", "attempts": n + 1, "tag": str(record.get("tag"))}


def operator_note(now=None):
    """One line for the report when automatic repair is exhausted ('' otherwise).

    `evolution.boot_failure_block` appends it, so the operator sees WHY nobody is
    fixing the failure automatically any more.
    """
    from longrun.core import evolution
    rec = evolution.boot_failure()
    if not rec:
        return ""
    pol = policy(rec, load_state(), now)
    if pol.get("action") != "escalate":
        return ""
    return ("Automatic self-repair: %s. The harness will NOT retry; fix or ack it "
            "manually (`selfevolve` action `ack-failure`)." % pol.get("why"))


def brief(record):
    """The repair turn's instructions — strict, bounded, evidence-first."""
    tag = str(record.get("tag"))
    head = str(record.get("head") or "")[:12]
    good = str(record.get("last_good") or "")[:12]
    err = str(record.get("error") or "").strip()
    if len(err) > 1400:
        err = "…" + err[-1400:]
    return (
        "[Self-repair — autonomous, started by the harness itself]\n"
        "Your previous evolution commit `%s` did not boot. The watchdog restored\n"
        "`%s` and preserved the failed commit as tag `%s`. The unit's own error:\n"
        "```\n%s\n```\n"
        "You must repair this WITHOUT waiting for the operator:\n"
        "1. `selfevolve` action `create` with `base` = `%s` (that worktree CONTAINS\n"
        "   the failure), then work only inside it.\n"
        "2. Reproduce the error, fix the ROOT CAUSE above with the smallest change.\n"
        "   Never edit `watchdog.py`; never touch `master`.\n"
        "3. Run the targeted battery INSIDE the worktree; it must be green.\n"
        "4. `selfevolve` action `merge`, then `harness` action `restart` ONLY when no\n"
        "   other turn is running; verify `GET /` answers 200.\n"
        "5. `selfevolve` action `ack-failure` to close the record.\n"
        "If you cannot repair it safely, STOP, leave the record in place and state in\n"
        "one line what blocks you. Never merge a guess."
        % (head, good, tag, err or "(the unit produced no output)", tag)
    )


def _launch(record):
    """Create the visible repair session and run ONE turn (blocking, in-thread)."""
    from longrun.agent import agent as _agent
    from longrun.core import evolution
    from longrun.memory.stores import get_or_create_session
    sess = get_or_create_session(None, "Self-Repair %s" % str(record.get("tag"))[-17:],
                                 evolution._repo_root())
    from longrun.core.events import publish
    publish("evo.self_repair.turn", session=sess["id"], tag=record.get("tag"))
    _agent.chat_once(sess, brief(record), model=_agent.default_model(),
                     on_delta=lambda *a, **k: None, on_event=lambda *a, **k: None)
    return sess["id"]


def start(delay=None, launch=None):
    """The boot hook: decide, record the attempt, and repair (bounded).

    Returns the decision dict — `{"action":"none"|"repair"|"escalate"|"error", ...}`
    — so tests and the event log never guess. Never raises.
    """
    from longrun.core import evolution
    from longrun.core.events import publish
    out = {"action": "none", "why": "no failure record"}
    try:
        if delay is None:
            delay = START_DELAY_S
        if delay:
            time.sleep(float(delay))
        rec = evolution.boot_failure()
        if not rec:
            return out
        if not evolution.enabled():
            out = {"action": "none", "why": "self-evolution switch is OFF"}
            publish("evo.self_repair", action="none", why=out["why"],
                    tag=rec.get("tag"))
            return out
        pol = policy(rec, load_state())
        if pol.get("action") != "repair":
            out = pol
            publish("evo.self_repair", action=pol.get("action"),
                    why=pol.get("why"), tag=rec.get("tag"),
                    attempts=pol.get("attempts"))
            return out
        save_state({"attempts": pol["attempts"], "last_ts": time.time(),
                    "tag": rec.get("tag")})
        out = {"action": "repair", "attempts": pol["attempts"],
               "tag": rec.get("tag")}
        publish("evo.self_repair", action="repair", tag=rec.get("tag"),
                attempts=pol["attempts"])
        sid = (launch or _launch)(rec)
        out["session"] = sid
        publish("evo.self_repair.done", session=sid, tag=rec.get("tag"))
        return out
    except Exception as e:  # noqa: BLE001 — a repair must never break the boot
        out = {"action": "error", "error": str(e)[:300]}
        try:
            publish("evo.self_repair", action="error", error=out["error"])
        except Exception:  # noqa: BLE001
            pass
        return out


def start_async(delay=None, launch=None):
    """Start the boot hook on a daemon thread (what `httpapi.main` calls)."""
    t = threading.Thread(target=start, kwargs={"delay": delay, "launch": launch},
                         name="self-repair", daemon=True)
    t.start()
    return t
