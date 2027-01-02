#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Routines (scheduled heartbeats) + per-agent daily budget (JAG-287 D).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""57718b44c2f7 — Routines (scheduled heartbeats) + per-agent daily budget (JAG-287 D).

A Routine binds an AGENT (AX) to a goal and a cadence; the scheduler wakes the agent
by running the goal as a normal turn. Each fired routine respects the agent's daily
budget. This is Longrun's "agents keep working while nobody watches".

Locked here:
  * Routine.create validates (agent exists, goal, every_seconds >= 30);
  * due()/tick() fire only enabled, due routines, advance next_run, and honour budget;
  * the agent daily budget charges once per run and refuses when exhausted;
  * the /api/routines routes answer and never shadow a non-routines path;
  * the Orbit UI has the routines view wired to /api/routines.
  * v1452: a routine whose agent session is BUSY is SKIPPED + rescheduled, never
    queued behind the running turn (Paperclip-parity concurrency policy).
  * v1453: an optional 5-field CRON cadence (`cron`) is an alternative to
    `every_seconds`; a malformed or never-matching expression is refused, and the
    two cadences are cleared one-at-a-time when the other is set.
  * v1454: `run_now(rid)` fires ONE routine immediately (the API trigger), through
    the same budget + turn-lock guards; refused when unknown / paused / busy.

Deterministic (the agent runner is stubbed), no live model.
Run: python3 tests/57718b44c2f7_routines_budget.py
"""
import datetime
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
sys.path.insert(0, os.path.join(REPO, "src"))
TMP = tempfile.mkdtemp(prefix="sf-v287-")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_ROUTINES_FILE"] = os.path.join(TMP, "routines.json")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


from longrun.agent import agents  # noqa: E402
from longrun.orchestrate import routines  # noqa: E402
from longrun.orchestrate import orchestration  # noqa: E402

calls = []
routines.run_agent = lambda sid, goal, model=None: calls.append((sid, goal)) or "ok"

reg = agents.REGISTRY
# 2026-11-08: A1 is RESERVED for the harness supervisor; read the minted ids.
worker = reg.designate("sess-x", name="Worker")["agent"]["id"]
bee = reg.designate("sess-b", name="Bee", daily_budget=1)["agent"]["id"]

R = routines.REGISTRY

# --- create validation ------------------------------------------------------
check("create refuses no agent", R.create("", "g", 60)["ok"] is False)
check("create refuses no goal", R.create(worker, "", 60)["ok"] is False)
check("create refuses a cadence below the floor", R.create(worker, "g", 5)["ok"] is False)
check("create refuses an unknown agent", R.create("A9", "g", 60)["ok"] is False)
made = R.create(worker, "keep the lights on", 60)
check("create allocates an RN id and schedules next_run",
      made["ok"] and made["routine"]["id"] == "R1" and made["routine"]["next_run"] > made["routine"]["created"])
check("the routine starts enabled", made["routine"]["enabled"] is True)

# --- due / tick / mark ------------------------------------------------------
check("not due before its time", R.due(now=made["routine"]["created"]) == [])
future = time.time() + 100000
fired = R.tick(now=future)
check("tick fires a due routine", any(x.get("state") == "dispatched" for x in fired))
_deadline = time.time() + 3.0
while time.time() < _deadline and not calls:
    time.sleep(0.02)
check("W4 the routine ran its aim in a DETACHED session, not the agent's",
      bool(calls) and calls[0] == ("routine-R1", "keep the lights on"), str(calls[:1]))
check("the routine advanced last_run + runs count",
      (R.get("R1")["runs"] >= 1) and R.get("R1")["last_run"] is not None)

R.set_enabled("R1", False)
check("a paused routine is not due", R.due(now=time.time() + 200000) == [])
R.set_enabled("R1", True)
check("re-enabling reschedules it", R.get("R1")["enabled"] is True)

# --- per-agent daily budget -------------------------------------------------
check("charge consumes the daily budget then refuses",
      reg.charge(bee) is True and reg.charge(bee) is False)
R.create(bee, "ping", 30)
fired2 = R.tick(now=time.time() + 200000)
check("a routine over budget is skipped (not fired)",
      any(x.get("state") == "budget-skip" for x in fired2)
      and not any(x.get("routine") == "R2" and x.get("state") == "dispatched" for x in fired2))

# --- API routing ------------------------------------------------------------
class FakeHandler:
    def __init__(self):
        self.sent = None

    def _send(self, code, obj, ctype=None):
        self.sent = {"code": code, "obj": obj}
        return True


fh = FakeHandler()
ok = orchestration.handle(fh, "GET", "/api/routines", {}, None)
check("GET /api/routines answers", ok and fh.sent["code"] == 200 and fh.sent["obj"]["count"] == 2)
fh = FakeHandler()
ok = orchestration.handle(fh, "POST", "/api/routines", {}, {"agent": "", "goal": "g", "every_seconds": 60})
check("POST /api/routines validates", ok and fh.sent["obj"]["ok"] is False)
fh = FakeHandler()
ok = orchestration.handle(fh, "POST", "/api/routines/tick", {}, {})
check("POST /api/routines/tick answers with fired[]", ok and "fired" in fh.sent["obj"])
fh = FakeHandler()
ok = orchestration.handle(fh, "DELETE", "/api/routines/R1", {}, None)
check("DELETE /api/routines/<id> releases it", ok and fh.sent["obj"]["deleted"] == "R1")
fh = FakeHandler()
check("a non routines path is not shadowed",
      orchestration.handle(fh, "GET", "/api/status", {}, None) is False and fh.sent is None)
# v1454: the /fire ROUTE must answer through this module's own helper. The first
# cut called `_ok(...)` — a name that lives in orbit/api.py, not here — so the
# request thread raised NameError and the socket closed with no response.
fh = FakeHandler()
ok = orchestration.handle(fh, "POST", "/api/routines/Rzz/fire", {}, {})
check("v1454 the /fire ROUTE answers (no undefined helper) and maps ok->status",
      ok is True and fh.sent["code"] == 400 and fh.sent["obj"].get("ok") is False
      and "not found" in fh.sent["obj"].get("error", ""))

# --- v1452: paperclip-parity concurrency — a busy session is SKIPPED, not queued
# The session turn lock is a BLOCKING acquire: a fire started while a turn is in
# flight waits BEHIND it, so at a cadence shorter than the turn identical turns
# STACK (runaway spend; a session that never looks idle). The fix SKIPS the cycle
# and reschedules it (no catch-up storm).
from longrun.core import events as _events  # noqa: E402

made3 = R.create(worker, "busy-probe", 60)
# 2026-12-27 (operator): create mints the LOWEST free RN id, not `seq + 1`.
# R1 was deleted just above, so the freed number is handed back.
check("v1452 create reuses the lowest free RN id (R1 was freed by the DELETE above)",
      made3["ok"] and made3["routine"]["id"] == "R1",
      (made3.get("routine") or {}).get("id"))
_r3 = (made3.get("routine") or {}).get("id") or "R3"
_hold_ready, _let_go = threading.Event(), threading.Event()


def _hold_turn():
    # Hold sess-x's turn lock from ANOTHER thread: `turn_active` uses a
    # non-blocking acquire, and the RLock is re-entrant, so the SAME thread
    # would look idle.
    lk = _events._turn_lock("sess-x")
    lk.acquire()
    _hold_ready.set()
    _let_go.wait(5.0)
    lk.release()


_th = threading.Thread(target=_hold_turn, daemon=True)
# W4 (orchestrator protocol, point 4): a busy AGENT session no longer skips a due
# routine — the fire runs in its OWN detached session and hands the result back as
# a typed `handoff`. Stub the detached run + the delivery so the tick is
# deterministic and offline (left in place for the rest of this pin: the fire runs
# on a daemon thread and must never reach the real, model-calling path here).
from longrun.util import inbox as _inbox  # noqa: E402
routines.run_agent = lambda *_a, **_k: "routine stub reply"
_inbox.deliver = lambda *_a, **_k: {"ok": True, "mode": "handoff"}
_th.start()
_hold_ready.wait(2.0)
try:
    busy_fired = R.tick(now=time.time() + 400000)
finally:
    _let_go.set()
    _th.join(2.0)
check("W4 a due routine is STILL DISPATCHED while its agent's session is busy (point 4)",
      any(x.get("routine") == _r3 and x.get("state") == "dispatched" for x in busy_fired)
      and not any(x.get("routine") == _r3 and x.get("state") == "busy-skip" for x in busy_fired))
check("W4 the fired cycle counts as a RUN, never a session-busy skip",
      (R.get(_r3) or {}).get("runs", 0) == 1 and (R.get(_r3) or {}).get("skips", 0) == 0)
R.delete(_r3)

# --- v1453: a CRON cadence is an alternative to every_seconds ----------------
_ep = time.mktime((2026, 3, 10, 7, 30, 0, 0, 0, -1))          # 2026-03-10 07:30 local
check("v1453 a valid cron parses",
      routines.parse_cron("*/15 8-9 * * 1-5")["raw"] == "*/15 8-9 * * 1-5")
try:
    routines.parse_cron("0 8 * *")                            # 4 fields, not 5
    _bad = False
except ValueError:
    _bad = True
check("v1453 a malformed cron raises", _bad)
check("v1453 a never-matching cron returns None", routines.cron_next("0 0 30 2 *", _ep) is None)
check("v1453 cron_next picks the same-day slot",
      datetime.datetime.fromtimestamp(routines.cron_next("0 8 * * *", _ep))
      == datetime.datetime(2026, 3, 10, 8, 0, 0))
check("v1453 cron_next rolls to the next day past the slot",
      datetime.datetime.fromtimestamp(
          routines.cron_next("0 8 * * *", time.mktime((2026, 3, 10, 9, 0, 0, 0, 0, -1))))
      == datetime.datetime(2026, 3, 11, 8, 0, 0))
check("v1453 cron_next steps minutes (*/20)",
      datetime.datetime.fromtimestamp(
          routines.cron_next("*/20 * * * *", time.mktime((2026, 3, 10, 7, 31, 0, 0, 0, -1))))
      == datetime.datetime(2026, 3, 10, 7, 40, 0))
check("v1453 cron_next honours day-of-week (Fri -> next Mon 00:00)",
      datetime.datetime.fromtimestamp(
          routines.cron_next("0 0 * * 1", time.mktime((2026, 3, 13, 12, 0, 0, 0, 0, -1))))
      == datetime.datetime(2026, 3, 16, 0, 0, 0))

made_c = R.create(worker, "cron-probe", cron="0 8 * * *")
check("v1453 create accepts cron with no every_seconds",
      made_c["ok"] and made_c["routine"].get("cron") == "0 8 * * *"
      and made_c["routine"].get("every_seconds") is None)
check("v1453 the cron routine's next_run is an 08:00",
      datetime.datetime.fromtimestamp(made_c["routine"]["next_run"]).minute == 0
      and datetime.datetime.fromtimestamp(made_c["routine"]["next_run"]).hour == 8)
check("v1453 create refuses a malformed cron", R.create(worker, "x", cron="0 8 * *")["ok"] is False)
check("v1453 create refuses a never-matching cron",
      R.create(worker, "x", cron="0 0 30 2 *")["ok"] is False)
check("v1453 create still refuses a too-short interval", R.create(worker, "x", every_seconds=5)["ok"] is False)

_rc = made_c["routine"]["id"]
_up = R.update(_rc, every_seconds=600)
check("v1453 setting every_seconds clears cron",
      _up["ok"] and _up["routine"].get("cron") is None and _up["routine"].get("every_seconds") == 600)
_up = R.update(_rc, cron="30 7 * * *")
check("v1453 setting cron clears every_seconds",
      _up["ok"] and _up["routine"].get("cron") == "30 7 * * *"
      and _up["routine"].get("every_seconds") is None)
check("v1453 clearing cron without an interval is refused", R.update(_rc, cron="")["ok"] is False)
R.delete(_rc)

# --- v1454: fire ONE routine on demand (the API trigger) --------------------
_rn = R.create(worker, "run-now-probe", 300)["routine"]["id"]
calls.clear()
# W4: the busy-probe section above installed a plain stub (its fire runs on a
# daemon thread); re-install the CALL-CAPTURING stub so run_now's detached run is
# observable again.
routines.run_agent = lambda sid, goal, model=None: calls.append((sid, goal)) or "ok"
_hit = R.run_now(_rn)
_dl = time.time() + 3.0
while time.time() < _dl and not calls:
    time.sleep(0.02)
check("v1454 run_now dispatches the routine",
      _hit.get("ok") and _hit.get("state") == "dispatched", str(_hit))
check("W4 the on-demand run started the routine's aim in a DETACHED session",
      bool(calls) and calls[-1] == ("routine-%s" % _rn, "run-now-probe"), str(calls[-1:] or None))
check("v1454 the manual run counts and advances the slot",
      (R.get(_rn) or {}).get("runs", 0) >= 1 and (R.get(_rn) or {}).get("next_run", 0) > time.time())
check("v1454 run_now refuses an unknown routine", R.run_now("R404").get("ok") is False)
R.set_enabled(_rn, False)
check("v1454 run_now refuses a paused routine", R.run_now(_rn).get("ok") is False)
R.set_enabled(_rn, True)
R.delete(_rn)

# --- UI wiring --------------------------------------------------------------
ui = _read_deck(REPO)
check("the Orbit UI has a routines view wired to /api/routines",
      "class RoutinesView" in ui and "/api/routines" in ui and 'id="rtCreate"' in ui)
check("v1454 the Orbit UI carries the run-now control, named",
      'data-rtfire="' in ui and '"/fire"' in ui and "run this routine now" in ui)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

