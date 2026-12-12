#!/usr/bin/env python3
"""1ff931f13f79 — a restart continuation is delivered AT MOST ONCE per interruption.

WHY: `[Harness restart] …` was delivered into `architect` 3× in 15 min; each delivery
started a turn and the session never went idle. `recover()`'s guard looked only at the
LAST 3 messages for a resume marker, so once the marker scrolled out the SAME
interruption resumed again. Fix: look at the last N (=50) messages and at the delivered
TEXT, AND keep a durable guard `data/inflight_resumed.json` (sid -> record ts).

Deterministic: no server, no model (load/active/deliver injected).

Run: python3 tests/acceptance/1ff931f13f79_recover_does_not_re_deliver_a_restart_continuation_already_present_in_recent_messages.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-b-resume-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _reset():
    I.clear()
    for p in (I.STOP_MARK, I.RESUMED):
        try:
            os.remove(p)
        except OSError:
            pass


def _run(sessions, window=60, maxn=10):
    calls = []

    def deliver(sid, text):
        calls.append((sid, text))
        return {"ok": True, "mode": "turn"}

    rep = I.recover(window, maxn, load=lambda sid: sessions.get(sid),
                    active=lambda sid: False, deliver=deliver)
    return rep, calls


def _interrupted(msgs):
    return {"messages": msgs, "interrupted": {"effect": "unknown_effect", "executed": 1}}


# 1) The marker is NOT in the last 3 messages but IS within the last 50 — and it is the
#    delivered TEXT (no meta), so only the new broadened check catches it.
_reset()
I.begin("s-msg", object())
msgs = [{"role": "user", "content": I.RESUME_MARK + " continue the interrupted task"}]
msgs += [{"role": "assistant", "content": "step %d" % i} for i in range(6)]
rep, calls = _run({"s-msg": _interrupted(msgs)})
check("B1 a resume marker beyond the tail is detected (delivered text, not meta)",
      {"session": "s-msg", "why": "already resumed for this interruption"} in rep["skipped"], rep)
check("B2 NO second delivery for that session", calls == [] and rep["resumed"] == [], rep)

# 2) The durable guard: an interruption whose record `ts` was ALREADY resumed is skipped
#    even if the transcript lost every marker.
_reset()
T = 1700000000.0
I._write(I.INFLIGHT, {"s-guard": {"ts": T, "pid": os.getpid(), "turn": None}})
I._write(I.RESUMED, {"s-guard": T})
rep, calls = _run({"s-guard": _interrupted([{"role": "user", "content": "work"}])})
check("B3 a record already resumed (same ts) is skipped by the durable guard",
      {"session": "s-guard", "why": "already resumed for this interruption"} in rep["skipped"], rep)
check("B4 NO delivery when the guard matches", calls == [], rep)

# 3) A DIFFERENT interruption (new ts, no marker) is resumed, and the guard is written.
_reset()
T2 = 1700009999.0
I._write(I.INFLIGHT, {"s-new": {"ts": T2, "pid": os.getpid(), "turn": None}})
rep, calls = _run({"s-new": _interrupted([{"role": "user", "content": "work"}])})
check("B5 a fresh interruption IS resumed", rep["resumed"] == ["s-new"], rep)
guard = I._resumed_map()
check("B6 the delivered interruption is recorded in the durable guard",
      guard.get("s-new") == T2, guard)

_reset()
print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
