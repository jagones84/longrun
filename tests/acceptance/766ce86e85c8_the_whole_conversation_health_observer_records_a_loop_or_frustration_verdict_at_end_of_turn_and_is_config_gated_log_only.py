#!/usr/bin/env python3
"""766ce86e85c8 — the whole-conversation health observer records a loop or
frustration verdict at end of turn and is config gated (log-only).

WHY (measured at source 2026-12-25): `harness/conversation_health.judge()` — a
whole-conversation loop/frustration verdict — was reachable only from
`interop/acp.py` and the CLI (`forge.py`), never from the live chat loop, and no
`conversation.health` event was ever published. So the live harness produced NO
conversation-level health signal: a turn that looped or a conversation the
operator kept refusing (denied/aborted calls) went unrecorded. The loop already
knows each call's gate outcome (`status` at agent.py:9867) but only kept an
ok/error tool trace (`_turn_trace`).

Contract:
  A  `agent.conversation_health_mode` resolves cfg -> env
     `LONGRUN_CONVERSATION_HEALTH` -> config -> default `log-only`; an unknown
     value never disables recording silently
  B  `agent.conversation_health_report(events)` is None when the observer is off,
     when there are no events, and on a quiet turn (no loop / no frustration)
  C  a refusal burst (>=3 denied) yields a verdict with `frustration` True
  D  a repeated-failure burst yields a verdict with `loop` True
  E  the live loop records `_turn_health_events` and publishes
     `conversation.health` through the report helper (source shape)

Deterministic: pure functions + a source read, temp data dirs, no network.
Run: python3 tests/acceptance/766ce86e85c8_the_whole_conversation_health_observer_records_a_loop_or_frustration_verdict_at_end_of_turn_and_is_config_gated_log_only.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-766c-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ.pop("LONGRUN_CONVERSATION_HEALTH", None)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
registry._external_tools = lambda: {}

from longrun.core import server          # noqa: E402 — breaks the import cycle
from longrun.agent import agent as A     # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# --- A: the mode chain ------------------------------------------------
os.environ.pop("LONGRUN_CONVERSATION_HEALTH", None)
check("A1 no cfg/env -> default log-only",
      A.conversation_health_mode() == "log-only",
      A.conversation_health_mode())
check("A2 explicit cfg 'off' wins",
      A.conversation_health_mode({"conversation_health_mode": "off"}) == "off")
check("A3 explicit cfg 'log-only' honoured",
      A.conversation_health_mode({"conversation_health_mode": "log-only"}) == "log-only")
check("A4 unknown cfg value -> default (never silently off)",
      A.conversation_health_mode({"conversation_health_mode": "nonsense"}) == "log-only")
os.environ["LONGRUN_CONVERSATION_HEALTH"] = "off"
check("A5 env override beats default",
      A.conversation_health_mode() == "off",
      A.conversation_health_mode())
os.environ.pop("LONGRUN_CONVERSATION_HEALTH", None)

# --- B: report is quiet/None when off, empty or healthy ---------------
DEN = [{"tool": "fs.write", "status": "denied"}] * 3
check("B1 mode off -> None", A.conversation_health_report(DEN, mode="off") is None)
check("B2 no events -> None", A.conversation_health_report([], mode="log-only") is None)
QUIET = [{"tool": "fs.read", "status": "ok"}, {"tool": "shell", "status": "ok"}]
check("B3 quiet turn -> None", A.conversation_health_report(QUIET, mode="log-only") is None)

# --- C: a refusal burst is frustration --------------------------------
rep = A.conversation_health_report(DEN, mode="log-only")
check("C1 denied burst -> verdict", rep is not None)
check("C2 verdict flags frustration", bool(rep) and rep.get("frustration") is True,
      rep)
check("C3 verdict carries the event count", bool(rep) and rep.get("n") == 3, rep)

# --- D: a repeated-failure burst is a loop ----------------------------
LOOP = [{"tool": "shell", "status": "error"}] * 3
rep2 = A.conversation_health_report(LOOP, mode="log-only")
check("D1 error loop -> verdict", rep2 is not None)
check("D2 verdict flags loop", bool(rep2) and rep2.get("loop") is True, rep2)

# --- E: the live loop wires it ----------------------------------------
with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
          encoding="utf-8") as _f:
    src = _f.read()
check("E1 loop records _turn_health_events", "_turn_health_events.append" in src)
check("E2 call site uses the report helper",
      "conversation_health_report(_turn_health_events)" in src)
check("E3 publishes the conversation.health event",
      'publish("conversation.health"' in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
