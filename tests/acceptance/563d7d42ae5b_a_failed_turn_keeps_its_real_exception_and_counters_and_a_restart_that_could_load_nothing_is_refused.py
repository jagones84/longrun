#!/usr/bin/env python3
"""563d7d42ae5b — a failed turn keeps its real exception and counters, and a restart that could load nothing is refused

WHY (measured 2026-12-08, session `architect`): the resumed turn ran ~8 minutes on
its fallback model and died with "The model request failed. Review its provider and
model settings before retrying." — `provider.request_failed`, no traceback ANYWHERE
(the chat failure path discards the exception), and the run ledger closed with
`iterations: 0, steps: 0` although the turn had executed ~100 steps. The same
afternoon the session scheduled ELEVEN `harness.restart`s to "load its merges";
each deferred one forced the exit after 30 min, killing every live turn, and the
resumed turn asked again for the SAME merges — a 30-minute restart loop.

This pins the three repairs:
  A) `diagnostics.record_failure` keeps the REAL exception (type, scrubbed message,
     traceback) on its own `turn.failure` event, while the safe classified sentence
     is untouched (`75d513532094` still owns that contract);
  B) `runmetrics.touch` + `finish()` keep the counters a dying turn really reached;
  C) `restart.schedule_restart` REFUSES a restart that could load nothing (the
     running process already serves the checkout) and `force:true` bypasses it —
     while `dry_run` keeps its rehearsal contract and the idle-safe wait is never
     bypassed.

Deterministic: no model, no network, no server. `os._exit` is replaced in-process.

Run: python3 tests/acceptance/563d7d42ae5b_a_failed_turn_keeps_its_real_exception_and_counters_and_a_restart_that_could_load_nothing_is_refused.py
"""
import json
import os
import sys
import tempfile
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-563d7d4-")
DATA = os.path.join(TMP, "data")
os.makedirs(DATA, exist_ok=True)
os.environ["LONGRUN_DATA_DIR"] = DATA
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ.pop("LONGRUN_RESTART_SAME_BUILD", None)
sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:500]) if detail and not ok else ""))


# ---------------------------------------------------------------------------
# A. the REAL exception is recorded on its own event (never in the safe message)
# ---------------------------------------------------------------------------
from longrun.core import diagnostics, events  # noqa: E402

seen = []
_real_publish = events.publish
events.publish = lambda kind, **data: seen.append((kind, data))
try:
    try:
        raise urllib.error.HTTPError(
            "https://user:SEKRET@provider.invalid/v1?token=SEKRET", 403,
            "Forbidden", {}, None)
    except urllib.error.HTTPError as boom:
        diagnostics.record_failure(boom, "architect", where="chat.model", run="r1")
        _classified = diagnostics.classify_model_error(boom, "openai:x", "architect")
finally:
    events.publish = _real_publish

kinds = [k for k, _d in seen]
ev = dict((seen or [("", {})])[0][1])
check("A1 one `turn.failure` event carries the exception TYPE and WHERE",
      kinds == ["turn.failure"] and ev.get("error_type") == "HTTPError"
      and ev.get("what") == "chat.model" and ev.get("session") == "architect"
      and ev.get("run") == "r1", seen)
check("A2 it carries a real traceback (the failure becomes diagnosable)",
      "Traceback (most recent call last)" in str(ev.get("traceback") or "")
      and "563d7d42ae5b" in str(ev.get("traceback") or "")
      and "HTTPError" in str(ev.get("traceback") or ""), ev.get("traceback"))
check("A3 a secret VALUE and URL userinfo never reach the event",
      "SEKRET" not in json.dumps(ev)
      and "SEKRET" not in diagnostics._scrub(
          "https://user:SEKRET@host/v1?token=SEKRET"), json.dumps(ev)[:400])
check("A4 the operator-facing classification is UNCHANGED (safe sentence, no body)",
      _classified.get("code") == "provider.request_forbidden"
      and "SEKRET" not in json.dumps(_classified), _classified)

# ---------------------------------------------------------------------------
# B. a dying turn keeps the counters it really reached
# ---------------------------------------------------------------------------
from longrun.model import runmetrics  # noqa: E402

runmetrics.start("turn-b", model="m")
runmetrics.touch("turn-b", iterations=7, steps=19)
rec_b = runmetrics.finish("turn-b", outcome="error", stop_reason="error",
                          model="m", code="provider.request_failed")
check("B1 finish() without counters keeps what the turn reached (no fake 0/0)",
      rec_b.get("iterations") == 7 and rec_b.get("steps") == 19, rec_b)
runmetrics.start("turn-c")
runmetrics.touch("turn-c", iterations=3, steps=4)
rec_c = runmetrics.finish("turn-c", iterations=11, steps=12)
check("B2 an explicit counter from the caller still WINS",
      rec_c.get("iterations") == 11 and rec_c.get("steps") == 12, rec_c)
rec_d = runmetrics.finish("turn-d")   # nothing started/touched: zeros, never a crash
check("B3 a turn with no record still closes cleanly",
      rec_d.get("iterations") == 0 and rec_d.get("steps") == 0, rec_d)

# ---------------------------------------------------------------------------
# C. a restart that could load NOTHING is refused; force bypasses; dry_run rehearses
# ---------------------------------------------------------------------------
from longrun.core import restart  # noqa: E402

armed = []
_drained = []
_real_arm = restart._arm_exit
_real_def = restart._drain_and_exit
restart._arm_exit = lambda *a, **k: armed.append(True)
# 2026-12-13 (operator): schedule_restart now spawns the drain thread
# (`_drain_and_exit`) instead of `_deferred_restart` + `_arm_exit` inline — a
# synchronous recorder replaces the thread so the pin stays deterministic.
restart._drain_and_exit = lambda path, sid, wait: _drained.append(sid)
_real_versions = restart._versions
TICKET = restart._ticket_path()
try:
    restart._versions = lambda: ("1.2.0+gabc", "1.2.0+gabc")
    res = restart.schedule_restart(session_id="me", reason="load my merges")
    check("C1 served == checkout -> REFUSED, no ticket, no drain, no exit",
          res.get("ok") is False and res.get("refused") == "same_build"
          and not os.path.isfile(TICKET) and armed == [] and _drained == [], res)

    res_f = restart.schedule_restart(session_id="me", reason="wedge", force=True)
    check("C2 force:true bypasses the guard (a restart not about loading code)",
          res_f.get("ok") is True and res_f.get("draining") is True
          and _drained == ["me"] and os.path.isfile(TICKET), (res_f, _drained))

    try:
        os.remove(TICKET)
    except OSError:
        pass
    armed.clear()
    _drained.clear()
    restart._versions = lambda: ("1.2.0+gabc", "1.2.0+gdef")
    res_m = restart.schedule_restart(session_id="me", reason="merged new code")
    check("C3 a changed checkout is ALLOWED (the merge must be served)",
          res_m.get("ok") is True and res_m.get("draining") is True
          and _drained == ["me"] and os.path.isfile(TICKET), (res_m, _drained))

    try:
        os.remove(TICKET)
    except OSError:
        pass
    armed.clear()
    _drained.clear()
    restart._versions = lambda: ("1.2.0+gabc.dirty", "1.2.0+gabc.dirty")
    res_dirty = restart.schedule_restart(session_id="me", reason="edited a tracked file")
    check("C4 a DIRTY tree is never refused (the string cannot tell which file changed)",
          res_dirty.get("ok") is True and res_dirty.get("draining") is True
          and _drained == ["me"], (res_dirty, _drained))

    try:
        os.remove(TICKET)
    except OSError:
        pass
    armed.clear()
    restart._versions = lambda: ("1.2.0+gabc", "1.2.0+gabc")
    res_dry = restart.schedule_restart("me", "rehearsal", dry_run=True)
    check("C5 dry_run keeps its rehearsal contract (ticket reported, no exit)",
          res_dry.get("ok") is True and res_dry.get("dry_run") is True
          and armed == [], res_dry)

    os.environ["LONGRUN_RESTART_SAME_BUILD"] = "0"
    _off = restart._refuse_same_build()
    os.environ["LONGRUN_RESTART_SAME_BUILD"] = "1"
    _on = restart._refuse_same_build()
    check("C6 the guard is switchable off for a host that wants the old behaviour",
          _off is False and _on is True, (_off, _on))
finally:
    restart._arm_exit = _real_arm
    restart._deferred_restart = _real_def
    restart._versions = _real_versions
    os.environ.pop("LONGRUN_RESTART_SAME_BUILD", None)

print("\n---")
print("563d7d42ae5b: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
