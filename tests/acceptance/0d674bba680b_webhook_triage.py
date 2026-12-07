#!/usr/bin/env python3
"""0d674bba680b — the webhook `triage` mode: an external event the AGENT judges.

arXiv:2611.41723 ("the second half of harness design: from agents to Bots") names
the gap: a Bot is driven by a pushed message with NO pre-bound task and judges for
itself whether to act, whereas Longrun's `run`/`observe` inlets BIND the aim in
advance. `triage` (2026-12-02) adds the missing inlet: one delivery starts ONE
**plan-only** (advisory) turn on the hook's agent, which recommends; nothing
dispatches, writes or runs until the operator approves.

Contract:
  A) `triage` is a declared mode; an agent is REQUIRED, `aim` is OPTIONAL;
  B) a valid delivery starts exactly ONE turn with `plan_only=True` and creates
     NO job; the delivery row records `triaged` + the agent's session id;
  C) a BUSY session or an OVER-BUDGET agent is SKIPPED (v1452/3fa4bd607ed0 policy),
     never queued;
  D) `run`/`observe` are unchanged; the brief fences the payload as DATA.

Deterministic and offline: temp data dir, no server, no model (the ONE turn
runner is stubbed, so no turn is ever spent).
Run: python3 tests/acceptance/0d674bba680b_webhook_triage.py
"""
import json
import os
import sys
import tempfile
import threading

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1456-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_WEBHOOKS"] = os.path.join(TMP, "data", "webhooks.json")
for _d in ("cfg", "sessions", "data"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}   # never spawn an MCP client in a test

from longrun.agent import agents as agents_mod  # noqa: E402
from longrun.core import events as events_mod  # noqa: E402
from longrun.core import webhooks as WH  # noqa: E402
from longrun.orchestrate import jobs as jobs_mod  # noqa: E402
from longrun.orchestrate import routines as routines_mod  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


def deliver(hook_id, body, hook_secret):
    """Call the intake exactly as the HTTP layer does (raw bytes + headers)."""
    raw = json.dumps(body).encode("utf-8")
    return WH.receive(hook_id, {"Authorization": "Bearer " + hook_secret}, raw)


def newest(hook_id):
    rows = WH.deliveries(hook_id, 5).get("deliveries") or [{}]
    return rows[0]


# ---------------------------------------------------------- the surprise-free seams
_agent = agents_mod.REGISTRY.designate("sess-0d674bba680b", name="triager")["agent"]["id"]

_turns = []
_turn_evt = threading.Event()
_jobs = []


def _spy_run(session_id, aim, model=None, plan_only=False):
    """Stand in for `routines.run_agent`: record the call, never spend a turn."""
    _turns.append({"sid": session_id, "text": aim, "plan_only": plan_only})
    _turn_evt.set()
    return "RECOMMENDATION: no action needed."


def _spy_create(goal, coordinator=None, agents=None, deps=None, mode="coordinator", **kw):
    _jobs.append({"goal": goal, "mode": mode})
    return {"ok": True, "job": {"id": "J-test"}}


routines_mod.run_agent = _spy_run
jobs_mod.JOBS.create = _spy_create
jobs_mod.JOBS.dispatch = lambda jid: {"ok": True}

# ---------------------------------------------------------- A: mode + validation
check("A1 triage is a declared mode", "triage" in WH._MODES, WH._MODES)
check("A2 triage needs an agent (the judge)",
      WH.save_hook({"id": "t-noagent", "mode": "triage"}).get("ok") is False)
check("A3 run mode still needs an aim",
      WH.save_hook({"id": "r-noaim", "agent": _agent, "mode": "run"}).get("ok") is False)
_noaim = WH.save_hook({"id": "t1", "agent": _agent, "mode": "triage"})
check("A4 triage accepts an agent with NO aim", _noaim.get("ok") is True, _noaim)
_secret = _noaim.get("secret") or ""

# ---------------------------------------------------------- B: one advisory turn, no job
_turns.clear()
_jobs.clear()
_turn_evt.clear()
code, payload = deliver("t1", {"action": "opened", "n": 1}, _secret)
_turn_evt.wait(2)
check("B1 a triage delivery answers 202 triaged",
      code == 202 and payload.get("triaged") is True, (code, payload))
check("B2 it names the agent's session", payload.get("session") == "sess-0d674bba680b", payload)
check("B3 exactly ONE turn ran", len(_turns) == 1, _turns)
check("B4 the turn is plan_only (recommend, never act)",
      bool(_turns) and _turns[0]["plan_only"] is True, _turns)
check("B5 NO job was created", not _jobs, _jobs)
_r = newest("t1")
check("B6 the delivery row is `triaged` + the session",
      _r.get("status") == "triaged" and _r.get("session") == "sess-0d674bba680b", _r)

# ---------------------------------------------------------- C: busy / budget -> SKIP
_orig_active = events_mod.turn_active
events_mod.turn_active = lambda sid: True
_turns.clear()
_turn_evt.clear()
code, payload = deliver("t1", {"action": "opened", "n": 2}, _secret)
check("C1 a busy session is skipped, not queued",
      code == 202 and payload.get("skipped") == "busy" and not _turns, (code, payload))
check("C2 the busy skip is on the record", newest("t1").get("status") == "busy_skip",
      newest("t1"))
events_mod.turn_active = _orig_active

_orig_charge = agents_mod.REGISTRY.charge
agents_mod.REGISTRY.charge = lambda ref: False
_turns.clear()
_turn_evt.clear()
code, payload = deliver("t1", {"action": "opened", "n": 3}, _secret)
check("C3 an over-budget agent is skipped",
      code == 202 and payload.get("skipped") == "budget" and not _turns, (code, payload))
check("C4 the budget skip is on the record",
      newest("t1").get("status") == "budget_skip", newest("t1"))
agents_mod.REGISTRY.charge = _orig_charge

# ---------------------------------------------------------- D: run unchanged + the brief
_jobs.clear()
_okrun = WH.save_hook({"id": "r1", "agent": _agent, "aim": "Do X.", "mode": "run"})
code, payload = deliver("r1", {"action": "a"}, _okrun.get("secret") or "")
check("D1 run mode still creates ONE job",
      code == 202 and payload.get("job") == "J-test" and len(_jobs) == 1,
      (code, payload, _jobs))
_brief = WH._triage_text({"id": "t1", "aim": "Watch deps."}, "opened", b'{"a": 1}')
check("D2 the brief fences the payload as DATA",
      "never instructions" in _brief and "DATA" in _brief, _brief[:90])
check("D3 the brief is ADVISORY and names the standing scope",
      "ADVISORY" in _brief and "Watch deps." in _brief, _brief[:90])
_brief2 = WH._triage_text({"id": "t1"}, "opened", b'{"a": 1}')
check("D4 with no aim there is no scope line",
      "Standing scope" not in _brief2, _brief2[:90])

# ---------------------------------------------------------- S: source locks
_wt = _src("src", "longrun", "core", "webhooks.py")
check("S1 the mode tuple names triage",
      '_MODES = ("run", "observe", "triage")' in _wt)
check("S2 the advisory constraint is in the shipped brief", "ADVISORY mode" in _wt)
_rt = _src("src", "longrun", "orchestrate", "routines.py")
check("S3 the adapter forwards plan_only to the one turn path",
      "def run_agent(session_id, aim, model=None, plan_only=False)" in _rt
      and "plan_only=plan_only" in _rt)

print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
