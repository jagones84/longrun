#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (sessions.stop is MEASURED and DURABLE (a stop really stops)) — pins wording/structure/call-shape in tools; drift reddens it with the behaviour intact
"""1fdaadff7f70 — sessions.stop is MEASURED and DURABLE (a stop really stops)

WHY: measured live 2026-12-31 ~12:47. `sessions.stop{session:"A25"}` resolved
A25 to its CURRENT live session (0f3d55228d16, Evolve Lead) and returned
exit=0 ok=True with stdout "session abort flag set" — yet the session read
running=True minutes later. The tool claimed an effect nobody measured. Three
defects in one class:
  (1) the abort flag was PROCESS memory, so a `systemctl restart` between the
      stop and the next loop boundary erased it while boot's resume
      (`core/inflight.recover`) continued the interrupted turn — a stopped
      session silently re-fired;
  (2) the result was a bare ack with NO read-back, so the calling agent
      narrated "A25's turn is stopped" when it had not stopped;
  (3) the in-flight work (terminal child, detached jobs) was not interrupted.
Fix: a DURABLE stop marker rides `is_aborted` and blocks the boot resume;
`sessions.stop` reads back the measured post-state; the session's processes and
detached jobs are killed. A stop clears ONLY on an explicit, attributable
reactivation. Spec: "a stopped session STAYS stopped".

Deterministic: no server, no model (load/active/deliver injected, tmp dirs).

Run: python3 tests/acceptance/1fdaadff7f70_a_peer_sessions_stop_is_measured_and_durable_it_resolves_the_current_live_session_aborts_the_turn_reads_back_the_post_state_and_a_stopped_session_stays_stopped_across_a_restart.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-1fda-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I  # noqa: E402
from longrun.util import steering as S  # noqa: E402
from longrun.util import delivery as D  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- 1. the durable marker: mark -> stopped, is_aborted true, reactivate clears
S._STOPPED_MEM = None
check("a fresh session is not stopped", S.stopped("s1") is False)
check("mark_stopped records a durable stop", S.mark_stopped("s1", by="A1", reason="test") is True)
check("stopped() reads it back", S.stopped("s1") is True)
check("is_aborted honours the durable stop (survives a process restart)",
      S.is_aborted("s1") is True)
S.clear_abort("s1")  # a restart wipes the in-process flag only...
check("...the durable stop still aborts after the in-process flag is gone",
      S.is_aborted("s1") is True)
check("the stop carries its attribution", (S.stop_meta("s1") or {}).get("by") == "A1")
check("reactivate clears the stop", S.reactivate("s1", by="operator") is True)
check("...and the session is no longer aborted",
      S.stopped("s1") is False and S.is_aborted("s1") is False)

# --- 2. delivery.abort records the durable stop (the ONE door sessions.stop calls)
D.abort("s2", by="A25", reason="sessions.stop")
check("delivery.abort records a durable stop", S.stopped("s2") is True)
S.unmark_stopped("s2")

# --- 3. a durable stop BLOCKS the boot resume; reactivation lets it resume again
import json  # noqa: E402
import time  # noqa: E402

SESS_DIR = os.environ["LONGRUN_SESSIONS_DIR"]
CALLS = []


def _active(sid):
    return False


def _deliver(sid, text):
    CALLS.append(sid)
    return {"ok": True, "mode": "turn"}


def _seed(sid):
    """A half-done turn that WOULD be resumed (orphan stamp + a user message)."""
    with open(os.path.join(SESS_DIR, sid + ".json"), "w", encoding="utf-8") as fh:
        json.dump({"id": sid,
                   "messages": [{"role": "user", "content": "do the long thing"}],
                   "interrupted": {"at": time.time(),
                                   "reason": "interrupted-by-restart"}}, fh)


I.clear()
SeedA, SeedB = "stopme", "resumeable"
_seed(SeedA)
_seed(SeedB)
S.mark_stopped(SeedA, by="A1", reason="operator stop")

out = I.recover(window_secs=99999, max_sessions=10, active=_active,
                deliver=_deliver, clear_after=False)
check("a durably stopped session is NOT resumed at boot", SeedA not in out["resumed"],
      out)
check("...and the skip names the durable stop",
      any(s.get("session") == SeedA and "stop" in str(s.get("why") or "").lower()
          for s in out["skipped"]), out["skipped"])
check("...while an unstopped peer IS resumed (control)", SeedB in out["resumed"], out)
check("...deliver was called for the peer, never for the stopped session",
      CALLS == [SeedB], CALLS)

# --- 4. reactivation re-arms the resume (a stop is not a permanent brick)
S.reactivate(SeedA, by="operator")
CALLS2 = []


def _deliver2(sid, text):
    CALLS2.append(sid)
    return {"ok": True, "mode": "turn"}


I.clear()
out2 = I.recover(window_secs=99999, max_sessions=10, active=_active,
                 deliver=_deliver2, clear_after=False)
check("after reactivation the session resumes again", SeedA in out2["resumed"], out2)
check("...deliver reached it this time", SeedA in CALLS2, CALLS2)

# --- 5. sessions.stop now returns a MEASURED envelope (source contract)
src = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"),
           encoding="utf-8").read()
for frag in ('"stopped": _stopped', '"was_running": _was', '"running": _running',
             "_bg.stop_for_session(_stop_target)", "abort_session_processes(_stop_target)",
             "_delivery.abort(_stop_target, by=run_id"):
    check("sessions.stop contract: %s" % frag, frag in src)
check("bgjobs exposes stop_for_session",
      "def stop_for_session(" in open(
          os.path.join(REPO, "src", "longrun", "tools", "bgjobs.py"),
          encoding="utf-8").read())

print("=== %d/%d PASS ===" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
