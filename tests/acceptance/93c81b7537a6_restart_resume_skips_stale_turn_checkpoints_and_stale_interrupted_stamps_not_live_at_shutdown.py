#!/usr/bin/env python3
"""93c81b7537a6 — restart resume skips stale turn checkpoints and stale interrupted stamps not live at shutdown

WHY: measured live 2026-12-20 00:28 — after a `systemctl restart`, nine
sessions resumed at boot, including team sessions idle for days (ASKME and
GRAPHICS with an empty transcript, GENERAL / QA Boss carrying `interrupted`
stamps dated 2026-12-17/18). `inflight.recover()` selected them from
turnstate checkpoints and orphan stamps of ANY age: the only age guard was
the deliberate-stop window, which a fresh restart marker always passes.
Spec (operator): only a turn actually live at shutdown may resume; a stale
checkpoint/stamp is dropped, the transcript stays.

Deterministic: no server, no model (load/active/deliver injected, tmp dirs).

Run: python3 tests/acceptance/93c81b7537a6_restart_resume_skips_stale_turn_checkpoints_and_stale_interrupted_stamps_not_live_at_shutdown.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-93c8-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I  # noqa: E402
from longrun.core import turnstate as T  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


DAY = 86400.0
SESSIONS = {}
CALLS = []


def _load(sid):
    return SESSIONS.get(sid)


def _active(sid):
    return False


def _deliver(sid, text):
    CALLS.append(sid)
    return {"ok": True, "mode": "turn"}


def _reset():
    I.clear()
    for p in (I.STOP_MARK, I.RESUMED):
        try:
            os.remove(p)
        except OSError:
            pass
    for sid in ("stalecp", "freshcp", "livetool"):
        T.drop(sid)
    for sid in list(SESSIONS):
        T.drop(sid)
        try:
            os.remove(os.path.join(os.environ["LONGRUN_SESSIONS_DIR"],
                                   sid + ".json"))
        except OSError:
            pass
    SESSIONS.clear()
    CALLS.clear()
    I.note_stop()  # a FRESH stop marker: this boot follows a restart


def _mk_checkpoint(sid, age_secs, state="parked", pending_ts=None):
    T.begin(sid)
    path = os.path.join(os.environ["LONGRUN_DATA_DIR"], "turnstate",
                        sid + ".json")
    with open(path, encoding="utf-8") as fh:
        cur = json.load(fh)
    cur["ts"] = round(time.time() - age_secs, 3)
    cur["state"] = state
    if pending_ts is not None:
        cur["pending_tool"] = {"tool": "shell.exec", "args": {},
                               "dispatched_ts": pending_ts}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cur, fh)


def _mk_session(sid, sess):
    SESSIONS[sid] = sess
    with open(os.path.join(os.environ["LONGRUN_SESSIONS_DIR"], sid + ".json"),
              "w", encoding="utf-8") as fh:
        json.dump({"id": sid}, fh)


def _skipped_why(out, sid):
    for s in out.get("skipped") or []:
        if s.get("session") == sid:
            return str(s.get("why") or "")
    return ""


# A: a turn checkpoint last written 3 days ago was NOT live at this shutdown.
_reset()
_mk_checkpoint("stalecp", 3 * DAY)
out = I.recover(window_secs=60, load=_load, active=_active, deliver=_deliver)
check("A1 stale checkpoint is not resumed", "stalecp" not in out["resumed"],
      str(out))
check("A2 stale checkpoint is skipped as stale",
      "stale" in _skipped_why(out, "stalecp"), str(out.get("skipped")))
check("A3 stale checkpoint is dropped (cannot resurrect at the next boot)",
      T.load("stalecp") is None)

# B: a checkpoint written at shutdown (parked by the drain) still resumes.
_reset()
_mk_checkpoint("freshcp", 0)
out = I.recover(window_secs=60, load=_load, active=_active, deliver=_deliver)
check("B1 fresh checkpoint resumes", "freshcp" in out["resumed"], str(out))

# C: an orphan `interrupted` stamp from 3 days ago earns no continuation.
_reset()
_mk_session("staleorphan", {
    "id": "staleorphan",
    "messages": [{"role": "user", "content": "old task"}],
    "interrupted": {"effect": "unknown_effect", "executed": 0,
                    "checkpoint": None, "at": time.time() - 3 * DAY},
})
out = I.recover(window_secs=60, load=_load, active=_active, deliver=_deliver)
check("C1 stale stamp is not delivered a continuation",
      "staleorphan" not in CALLS and "staleorphan" not in out["resumed"],
      str(out) + " calls=" + str(CALLS))
check("C2 stale stamp is cleared (transcript itself stays)",
      "interrupted" not in (SESSIONS.get("staleorphan") or {}),
      str(SESSIONS.get("staleorphan")))

# D: a fresh orphan stamp (turn died at this shutdown) still gets its message.
_reset()
_mk_session("freshorphan", {
    "id": "freshorphan",
    "messages": [{"role": "user", "content": "current task"}],
    "interrupted": {"effect": "unknown_effect", "executed": 1,
                    "checkpoint": None, "at": time.time()},
})
out = I.recover(window_secs=60, load=_load, active=_active, deliver=_deliver)
check("D1 fresh stamp resumes", "freshorphan" in out["resumed"], str(out))

# F: a stale stamp is dropped even when an OLD resume marker already sits in
# the transcript (the idempotence skip must not leave the stamp on disk to
# re-enter the scan at every boot — measured live: GRAPHICS/GENERAL/QA Boss
# kept their 2026-12-17/18 stamps through the first fixed boot).
_reset()
_mk_session("stalemarked", {
    "id": "stalemarked",
    "messages": [
        {"role": "user", "content": "old task"},
        {"role": "user",
         "content": "[Harness restart] The service was restarted while a "
                    "turn was running in this session.",
         "meta": {"restart_continuation": True}},
        {"role": "assistant", "content": "resumed and finished"},
    ],
    "interrupted": {"effect": "unknown_effect", "executed": 0,
                    "checkpoint": None, "at": time.time() - 3 * DAY},
})
out = I.recover(window_secs=60, load=_load, active=_active, deliver=_deliver)
check("F1 stale stamp with an old marker is not delivered",
      "stalemarked" not in CALLS and "stalemarked" not in out["resumed"],
      str(out) + " calls=" + str(CALLS))
check("F2 stale stamp with an old marker is still cleared",
      "interrupted" not in (SESSIONS.get("stalemarked") or {}),
      str(SESSIONS.get("stalemarked")))

# E: an old checkpoint whose pending tool was dispatched at shutdown IS live.
_reset()
_mk_checkpoint("livetool", 3 * DAY, pending_ts=time.time())
out = I.recover(window_secs=60, load=_load, active=_active, deliver=_deliver)
check("E1 fresh pending_tool activity resumes", "livetool" in out["resumed"],
      str(out))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
