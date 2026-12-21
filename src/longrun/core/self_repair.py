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
    loop, escalation at the cap) — that is what `efdaeea399a6` pins;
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
#: A turn that ends WITHOUT closing the record gets the next bounded attempt after
#: this pause (a diagnosis is not a repair — RSI.md §5).
RETRY_DELAY_S = float(os.environ.get("LONGRUN_REPAIR_RETRY", "45") or 45)
#: Turns INSIDE one attempt: the model may end a turn with "Done." while steps 4-5
#: are undone (measured live 2026-12-03 21:24). The harness continues the SAME
#: session with an explicit "the record is STILL OPEN" until it closes it (bounded).
REPAIR_TURNS = int(os.environ.get("LONGRUN_REPAIR_TURNS", "3") or 3)

STATE_NAME = "repair_state.json"


def _state_path():
    """Beside the watchdog's record — ONE state directory (`LONGRUN_WD_STATE`)."""
    from longrun.core import evolution
    return os.path.join(evolution.state_dir(), STATE_NAME)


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

    This is a CONSUMER of the generalized failure autopilot
    (`core/incident_handler.py`): the bounded-attempt/cooldown/escalation
    decision is that handler's safe-to-retry gate, specialised here — the
    repair turn on the preserved tag is transient + idempotent by
    construction (re-running it duplicates no effect), and the gate's
    `retry` is spelled `repair` for the watchdog record.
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
    n = 0
    try:
        n = int(st.get("attempts") or 0)
    except (TypeError, ValueError):
        n = 0
    # No usable timestamp (or an older-than-cooldown one) ⇒ the counter cannot prove
    # it belongs to THIS failure: the gate resets it. `last_ts: 0` is a real timestamp
    # here, not "missing" — a truthiness test used to keep the counter forever.
    from longrun.core import incident_handler
    handler = incident_handler.IncidentHandler(max_attempts=MAX_ATTEMPTS,
                                               cooldown_s=COOLDOWN_S)
    inc = incident_handler.Incident(
        unit_id=str(record.get("tag")), classification="transient",
        idempotent=True, attempts=n, retry_budget=MAX_ATTEMPTS,
        last_ts=last_f if have_ts else None)
    decision = handler.gate(inc, now=now)
    if decision.get("action") == "escalate":
        return {"action": "escalate", "attempts": decision["attempts"],
                "why": ("automatic self-repair already tried %d time(s) — the "
                        "OPERATOR must decide" % decision["attempts"])}
    return {"action": "repair", "attempts": decision["attempts"],
            "tag": str(record.get("tag"))}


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
            "manually (`evolve` action `ack-failure`)." % pol.get("why"))


def brief(record, attempt=1, of=None, previous=False):
    """The repair turn's instructions — strict, bounded, evidence-first.

    It carries the EXACT tool calls (the model fumbled the namespace live on
    2026-12-03) and forbids the "diagnosis = repair" ending: the record must be
    CLOSED before the turn ends, or a hard blocker named.
    """
    tag = str(record.get("tag"))
    head = str(record.get("head") or "")[:12]
    good = str(record.get("last_good") or "")[:12]
    err = str(record.get("error") or "").strip()
    if len(err) > 1200:
        err = "…" + err[-1200:]
    of = int(of or MAX_ATTEMPTS)
    nm = "repair-%s-%d" % (tag[-6:], attempt)
    prev = ("\nThe PREVIOUS automatic attempt ended WITHOUT closing the record. A\n"
            "diagnosis is NOT a repair: execute every step below and close it.\n"
            if previous else "")
    return (
        "[Self-repair — autonomous, started by the harness itself; attempt %d of %d]\n"
        "Your previous evolution commit `%s` did not boot. The watchdog restored\n"
        "`%s` and preserved the failed commit as tag `%s`. The unit's own error:\n"
        "```\n%s\n```%s"
        "Execute these steps with REAL tool calls (exact shapes):\n"
        "1. `evolve` {\"action\":\"create\",\"name\":\"%s\",\"base\":\"%s\"} → work ONLY\n"
        "   inside the returned worktree.\n"
        "2. Fix the ROOT CAUSE above with the smallest change. Never edit\n"
        "   `watchdog.py`; never touch `master`.\n"
        "3. `evolve` {\"action\":\"commit\",\"name\":\"%s\",\"summary\":\"...\",\"changes\":[\"...\"],\n"
        "   \"why\":\"...\"} then run the targeted battery INSIDE the worktree.\n"
        "4. `evolve` {\"action\":\"merge\",\"name\":\"%s\"} — only after the battery\n"
        "   is green.\n"
        "5. `evolve` {\"action\":\"ack-failure\"} — the record MUST be gone BEFORE the\n"
        "   restart: a restart kills this process, nothing you do after it runs.\n"
        "6. `harness` {\"action\":\"restart\"} only when no other turn is running; after\n"
        "   boot `GET /` must be 200. If the restart fails, the watchdog records a NEW\n"
        "   failure and the harness repairs that one the same way.\n"
        "Do not end the turn while the record exists: if something is impossible, say\n"
        "in one line WHICH step is blocked and why. Never merge a guess."
        % (attempt, of, head, good, tag, err or "(the unit produced no output)", prev,
           nm, tag, nm, nm)
    )


def continue_text(record):
    """The continuation when a turn ends with the record still open (bounded)."""
    return (
        "[Self-repair — the record is STILL OPEN]\n"
        "You have not finished: the failure record still exists (tag `%s`). Steps 4-6\n"
        "are not done. Execute them NOW with real tool calls:\n"
        "  `evolve` {\"action\":\"merge\",\"name\":\"<your experiment name>\"}\n"
        "  `evolve` {\"action\":\"ack-failure\"} — BEFORE any restart: it kills this\n"
        "  process, so nothing after it runs\n"
        "  `harness` {\"action\":\"restart\"} — only when no other turn is running; after\n"
        "  boot `GET /` must be 200\n"
        "Do not answer 'Done' until the record is gone; if a step is impossible, name\n"
        "it in one line." % str(record.get("tag"))
    )


def _launch(record, text, attempt=1, chat=None):
    """Create the visible repair session and run the bounded turns (in-thread)."""
    from longrun.agent import agent as _agent
    from longrun.core import evolution
    from longrun.memory.stores import get_or_create_session
    sess = get_or_create_session(None, "Self-Repair %s a%d"
                                 % (str(record.get("tag"))[-17:], attempt),
                                 evolution.repo_root())
    from longrun.core.events import publish
    publish("evo.self_repair.turn", session=sess["id"], tag=record.get("tag"),
            attempt=attempt)
    run = chat or _agent.chat_once
    for i in range(max(1, REPAIR_TURNS)):
        run(sess, text if i == 0 else continue_text(record),
            model=_agent.default_model(),
            on_delta=lambda *a, **k: None, on_event=lambda *a, **k: None)
        if not evolution.boot_failure():
            break
    return sess["id"]


def _settle(record):
    """Close the record MECHANICALLY when the end state is already TRUE.

    The model produces the FIX; the last three steps (merge, ack, restart) are
    mechanical, and measured live (2026-12-03 21:24, 21:45) the model ends a turn
    with "Done." before doing them. The harness therefore finishes the repair
    itself, but only on facts it can verify — never on prose:

      * `pure-revert`  — the experiment's tree equals the last-good tree: the
        integration branch already holds it, so there is nothing to merge;
      * `already-merged` — the experiment's commits are in HEAD: only the ack
        (and the proving restart) is missing;
      * `merged-by-harness` — the experiment passes `evolution.merge`'s own
        guards (evolution commit + a test change), so the harness lands it, acks
        and restarts; a bad boot is caught by the watchdog, which records a NEW
        failure.

    Only an experiment whose BASE is the failed head can close this record, so an
    unrelated experiment never does. Nothing runs while another turn is in flight
    (a restart and a merge both change the world under it). Returns a small dict
    describing what was closed, or None when the record is not closable yet.
    """
    from longrun.core import evolution
    head = str(record.get("head") or "").strip()
    good = str(record.get("last_good") or "").strip()
    if not head or not good:
        return None
    try:
        exps = [ex for ex in (evolution.list_experiments() or [])
                if str(ex.get("branch") or "")
                and str(ex.get("base") or "")
                and head.startswith(str(ex.get("base")))]
    except Exception:  # noqa: BLE001 — a broken list is "nothing settled"
        return None
    if not exps:
        return None
    try:
        from longrun.core import inflight
        if inflight.snapshot() or {}:
            return None       # never merge/restart under a running turn
    except Exception:  # noqa: BLE001
        pass
    for ex in exps:
        br = str(ex.get("branch") or "")
        if evolution.same_tree(good, br):
            return _close(record, ex, "pure-revert")
        if evolution.is_ancestor(br):
            return _close(record, ex, "already-merged", restart=True)
        m = evolution.merge(str(ex.get("name") or ""))
        if m.get("ok"):
            return _close(record, ex, "merged-by-harness", restart=True,
                          merge=m.get("merge_commit"))
    return None


def _close(record, ex, reason, restart=False, merge=None):
    """Ack the record, publish the fact, and (when asked) schedule the restart."""
    from longrun.core import evolution
    from longrun.core.events import publish
    out = {"closed": True, "reason": reason, "experiment": ex.get("name"),
           "branch": ex.get("branch"), "ack": evolution.ack_boot_failure()}
    if merge:
        out["merge_commit"] = merge
    try:
        publish("evo.self_repair.closed", experiment=ex.get("name"), reason=reason,
                tag=record.get("tag"), merge_commit=merge)
    except Exception:  # noqa: BLE001
        pass
    if restart:
        try:
            from longrun.core import restart as _restart
            out["restart"] = _restart.schedule_restart(
                session_id="", reason="self-repair: %s (%s)"
                % (ex.get("name"), reason))
        except Exception as e:  # noqa: BLE001
            out["restart_error"] = str(e)[:200]
    return out


def start(delay=None, launch=None):
    """The boot hook: decide, then run the BOUNDED repair attempts.

    A turn that ends without closing the record is not a repair: the harness runs
    the next attempt (up to `MAX_ATTEMPTS`), then escalates and leaves the record
    for the operator. Returns the decision dict; never raises.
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
        # A previous attempt may already have produced a closable end state (the
        # model fixed the tree but ended with "Done."). The mechanics are the
        # harness's own: close it before spending another model turn — even when
        # the attempt counter is at the cap (this is a fact, not an attempt).
        settled = _settle(rec)
        if settled:
            out = {"action": "repair", "tag": rec.get("tag"), "settled": settled,
                   "why": "closed mechanically: %s" % settled.get("reason")}
            publish("evo.self_repair.done", tag=rec.get("tag"), settled=settled)
            return out
        pol = policy(rec, load_state())
        if pol.get("action") != "repair":
            out = pol
            publish("evo.self_repair", action=pol.get("action"),
                    why=pol.get("why"), tag=rec.get("tag"),
                    attempts=pol.get("attempts"))
            return out
        attempt = int(pol.get("attempts") or 1)
        sessions = []
        while True:
            save_state({"attempts": attempt, "last_ts": time.time(),
                        "tag": rec.get("tag")})
            publish("evo.self_repair", action="repair", tag=rec.get("tag"),
                    attempts=attempt)
            text = brief(rec, attempt=attempt, of=MAX_ATTEMPTS,
                         previous=attempt > 1)
            sid = (launch or _launch)(rec, text, attempt)
            sessions.append(sid)
            if not evolution.boot_failure():
                out = {"action": "repair", "attempts": attempt,
                       "tag": rec.get("tag"), "session": sid}
                publish("evo.self_repair.done", session=sid, tag=rec.get("tag"))
                return out
            # The turn may have produced the fix and stopped before the mechanical
            # steps (merge/ack/restart): the harness finishes them itself.
            settled = _settle(rec)
            if settled:
                out = {"action": "repair", "attempts": attempt,
                       "tag": rec.get("tag"), "session": sid, "settled": settled}
                publish("evo.self_repair.done", session=sid, tag=rec.get("tag"),
                        settled=settled)
                return out
            if attempt >= MAX_ATTEMPTS:
                out = {"action": "escalate", "attempts": attempt,
                       "tag": rec.get("tag"), "sessions": sessions,
                       "why": ("the record is still open after %d automatic "
                               "attempt(s) — the OPERATOR must decide" % attempt)}
                publish("evo.self_repair", action="escalate", why=out["why"],
                        tag=rec.get("tag"), attempts=attempt)
                return out
            publish("evo.self_repair", action="retry", tag=rec.get("tag"),
                    attempts=attempt)
            if RETRY_DELAY_S:
                time.sleep(RETRY_DELAY_S)
            attempt += 1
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
