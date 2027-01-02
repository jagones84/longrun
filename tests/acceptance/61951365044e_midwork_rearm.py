#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a turn the verifier judged INCOMPLETE is not cut mid-work.) — pins wording/structure/call-shape in agent, model; drift reddens it with the behaviour intact
"""61951365044e — a turn the verifier judged INCOMPLETE is not cut mid-work.

Measured 2026-12-07 (session `Git_merger`, 331 msgs). The operator: *"sessions git
merger, a restart occurred and said: ⏸ Stopped while still working — the last
action (fs.write) ran. Ask me to continue and I will finish the job. but the code
has the capability to withstand restarts! what capability failed??? fix"*.

The turn's last real work was an executed `fs.write`; the chat then read the honest
mid-work note and asked the operator to continue. The restart is a red herring: the
turn was not interrupted by the restart (it ended ~7 s BEFORE the boot). What failed
is the ee27e87687c1/SH-3 capability — "the model told 'still incomplete' must get real
rounds, not be cut mid-fix". That re-arm was ONE-SHOT:

  * the loop spent its tool budget, the forced close asked for prose;
  * the verifier bounced (CONTINUE — the turn is INCOMPLETE) and re-armed the work
    allowance ONCE;
  * the model spent those rounds on the real fix (5 `shell.exec` + 1 `fs.write`) and
    ran out again — but it never produced a prose answer, so the verifier was never
    consulted a second time, and the harness cut the turn with `_mid_work_close_text`.

Contract:
  A while the verifier's last verdict is INCOMPLETE and the model is STILL working,
    each spent closing allowance is RE-ARMED (`chat_midwork_rearms` times) — the turn
    keeps working and ends on the model's prose RESULT, not the mid-work note;
  B the A/B: with the re-arm OFF (`0`) the same script reproduces the cut — the
    mid-work note comes back and the model's later actions never run;
  C a normal close is untouched (a prose answer the verifier accepts ends the turn);
  D the cap is config-driven (no Python literal), with a DEFAULT, an env override and
    0-is-meaningful.

Deterministic and offline: the model and the tool gate are mocked; a 1-iteration
budget forces the closing rounds at once (9bcaf9b91ab2/ee27e87687c1 pattern).
Run: python3 tests/acceptance/61951365044e_midwork_rearm.py
"""
import json
import os
import re
import sys
import tempfile

os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "1"

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="midwork-rearm-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}   # never spawn an MCP server from a parse path

from longrun.core import server  # noqa: E402
from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


def _act(tool, **args):
    return json.dumps({"action": "tool", "tool": tool, "args": args})


OPENING = _act("fs.read", path="opening.py")
# The verifier bounces the first prose answer, then the model keeps WORKING on the
# fix: ten executed actions — more than the closing allowance (3 + 3 tries) covers.
P_BAD = "Ho fatto una parte; manca ancora la verifica."
P_GOOD = "Fatto: la causa e' stata corretta e verificata."
WORK = [_act("fs.edit", path="work-%02d.py" % i) for i in range(1, 11)]
SCRIPT = [OPENING, P_BAD] + WORK
TOMBSTONE = "The turn ended before a final answer"
MID = "⏸ Stopped while still working"

calls = []


def gated_ok(tool, args, **kw):
    calls.append((tool, dict(args or {})))
    return {"status": "executed",
            "observation": "[%s] exit=0 ok=True backend=stub\nstdout: ok" % tool,
            "result": {"ok": True, "exit_code": 0, "stdout": "ok", "backend": "stub"}}


server.api_v02.gated_call = gated_ok


class FakeStream:
    def __init__(self, script, tail):
        self.script, self.tail, self.n = list(script), tail, 0

    def __call__(self, msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = self.script[self.n] if self.n < len(self.script) else self.tail
        self.n += 1
        on_delta("answer", text)
        return text, "", model


# The verifier: the FIRST prose answer is INCOMPLETE, the final one is accepted.
_calls = {"n": 0}


def _verdict_once(*a, **k):
    _calls["n"] += 1
    return ({"ok": False, "missing": ["run the test"]}
            if _calls["n"] == 1 else {"ok": True, "missing": []})


A._turn_verify_verdict = _verdict_once


def run_turn(sid, rearm):
    calls.clear()
    _calls["n"] = 0
    A.CHAT_CLOSE_ACTIONS = 3
    A.CHAT_MIDWORK_REARMS = rearm
    server.stream_with_fallback = FakeStream(SCRIPT, P_GOOD)
    return server.chat_once({"id": sid, "messages": [], "workspace": ""},
                            "sistemami il problema del retry",
                            model="mock", on_delta=lambda c, t: None,
                            on_event=lambda kind, **d: None)


# ---- A. the re-arm keeps a turn the verifier judged incomplete WORKING ----------
_msg_on, _ = run_turn("midwork-on", rearm=3)
_body_on = str((_msg_on or {}).get("content") or "")
_ran_on = list(calls)
check("A1 the turn ends on the model's prose RESULT, not the mid-work note",
      P_GOOD[:20] in _body_on and MID not in _body_on, _body_on[:300])
check("A2 the note never came back as the answer",
      TOMBSTONE not in _body_on, _body_on[:300])
check("A3 every action the model tried after the bounce actually RAN",
      all(any(a.get("path") == "work-%02d.py" % i for (_t, a) in _ran_on)
          for i in range(1, 11)),
      sorted(a.get("path") for (_t, a) in _ran_on))
check("A4 the stop is a normal close, never a budget/incomplete cut",
      (_msg_on or {}).get("stop_reason") in (None, "goal_reached", "open_todos"),
      (_msg_on or {}).get("stop_reason"))

# ---- B. the A/B: with the re-arm OFF the cut comes back --------------------------
_msg_off, _ = run_turn("midwork-off", rearm=0)
_body_off = str((_msg_off or {}).get("content") or "")
_ran_off = list(calls)
check("B1 A/B — with the re-arm OFF the turn is cut with the mid-work note",
      _body_off.startswith(MID) and P_GOOD[:20] not in _body_off, _body_off[:300])
check("B2 A/B — and the model's LATER actions never ran",
      not all(any(a.get("path") == "work-%02d.py" % i for (_t, a) in _ran_off)
              for i in range(1, 11)),
      sorted(a.get("path") for (_t, a) in _ran_off))
check("B3 A/B — the re-armed turn did MORE work than the cut one",
      len(_ran_on) > len(_ran_off), (len(_ran_on), len(_ran_off)))

# ---- C. a normal close is untouched ----------------------------------------------
A._turn_verify_verdict = lambda *a, **k: {"ok": True, "missing": []}
_calls["n"] = 0
A.CHAT_MIDWORK_REARMS = 3
server.stream_with_fallback = FakeStream([OPENING, P_GOOD], P_GOOD)
_msg_c, _ = server.chat_once({"id": "midwork-c", "messages": [], "workspace": ""},
                             "rispondi e basta", model="mock",
                             on_delta=lambda c, t: None, on_event=lambda k, **d: None)
_body_c = str((_msg_c or {}).get("content") or "")
check("C1 an accepted prose answer is still the answer (no note)",
      P_GOOD in _body_c and MID not in _body_c, _body_c[:200])

# ---- D. the cap is config-driven (no Python literal) -----------------------------
CFG = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
LIM = open(os.path.join(REPO, "src", "longrun", "model", "context_limits.py"),
           encoding="utf-8").read()
AG = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
          encoding="utf-8").read()
check("D1 config/tools.yaml carries chat_midwork_rearms",
      bool(re.search(r"^  chat_midwork_rearms:\s*\d+\s*$", CFG, re.M)))
_zi = LIM.index("_ZERO_OK = frozenset")
_zero_ok = LIM[_zi:LIM.index(")", _zi) + 1]
check("D2 the resolver has a DEFAULT, an env override and 0-is-meaningful",
      '"chat_midwork_rearms": 3,' in LIM
      and '"chat_midwork_rearms": "LONGRUN_CHAT_MIDWORK_REARMS",' in LIM
      and '"chat_midwork_rearms"' in _zero_ok)
check("D3 agent.py reads it through the ONE resolver (no literal)",
      'CHAT_MIDWORK_REARMS = ctx_limits.get("chat_midwork_rearms")' in AG)

print("\n---")
passed = sum(RESULTS)
print("61951365044e: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
