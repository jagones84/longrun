#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (an announcement to finish verifier-owed work gets a real work round.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""351d081a5bc0 — an announcement to finish verifier-owed work gets a real work round.

Measured 2026-12-13 (session `architect`, turn 9bba0c58fa88438a909f3fbb1dcc230e).
The operator: *"the chat stops with a thought after the response and does not
continue … freeze, even if the verifier said it had to continue"*.

The live trail (events.db):

  * the turn ran 75 rounds / 63 steps / 5.33M tokens;
  * the INDEPENDENT verifier bounced it TWICE with `CONTINUE … INCOMPLETE`
    (events 10643, 10652-era verifier injects);
  * the model then answered with an ANNOUNCEMENT — its reasoning ends *"Let me
    go: first, check if evaluate_script is enabled"* and its prose ends
    *"Prima verifico se ho un verbo che legge il DOM"*;
  * the harness injected the generic *"That was still an announcement/JSON, not a
    result. Give the final RESULT in plain prose now."* (kind `final`, event
    10723 — a REPEAT, so it never reached the model) and closed `incomplete`
    (event 10724) with that announcement kept as the final reply.

The dead-end: an announcement asks to finish work the verifier STILL OWES, but
the close loop answered it with "give me the RESULT" — a result the model cannot
have (the work is not done) — so it could only re-announce until `_tries` ran out.
An announcement to finish verifier-owed work IS the model "still working": it must
get a real WORK round (the SAME bounded re-arm the executed-call path uses) and be
told to EMIT THE TOOL CALL, not to hand over prose.

Contract:
  A with the re-arm ON, the announcement is not the end: the model's next action
    RUNS and the turn ends on the model's prose RESULT (never the frozen stop);
  B the A/B: with the re-arm OFF (`0`), the same script dead-ends — the action
    after the announcement never runs;
  C a normal prose close is untouched (an accepted answer is still the answer);
  D the re-arm is the existing config cap (`chat_midwork_rearms`), no new literal.

Deterministic and offline: the model and the tool gate are mocked; a 1-step budget
forces the closing rounds at once (ee27e87687c1 / 61951365044e pattern).
Run: python3 tests/acceptance/351d081a5bc0_an_announcement_to_finish_verifier_owed_work_gets_a_real_work_round_instead_of_a_frozen_incomplete_stop.py
"""
import json
import os
import sys
import tempfile

os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "1"

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="verifier-announce-")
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
A1 = _act("fs.write", path="early.py")
A2 = _act("fs.write", path="after-promise.py")
# The prose the verifier rejects (no promise verb) and the model's later RESULT.
P_BAD = "Ho fatto una parte; manca ancora la verifica."
P_GOOD = "Fatto: la causa e' stata corretta e il catalogo e' tornato a 410."
# The announcement the live turn ended on: a first-person promise, no tool call.
ANNOUNCE = "Adesso verifico se ho un verbo che legge il DOM."
# 2026-12-14 (fix/promise-it): the EXACT live wording (turn 9bba0c58fa88438a909f3fbb1dcc230e,
# quoted in agent.py above the re-arm). It opens with "Prima", which _PROMISE_RE
# did not list — so the guard missed it while the "Adesso" paraphrase fired.
ANNOUNCE_PRIMA = "Prima verifico se ho un verbo che legge il DOM."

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


# The verifier: the first TWO prose answers are INCOMPLETE (sets `_final_incomplete`),
# the later ones are accepted.
_calls = {"n": 0}


def _verdict(*a, **k):
    _calls["n"] += 1
    return ({"ok": False, "missing": ["verify the catalogue is back to 410"]}
            if _calls["n"] <= 2 else {"ok": True, "missing": []})


A._turn_verify_verdict = _verdict

SCRIPT = [OPENING, P_BAD, A1, P_BAD, ANNOUNCE, ANNOUNCE, ANNOUNCE, A2, P_GOOD]
TAIL = A2


def run_turn(sid, rearm, script=None):
    calls.clear()
    _calls["n"] = 0
    A.CHAT_CLOSE_ACTIONS = 3
    A.CHAT_MIDWORK_REARMS = rearm
    server.stream_with_fallback = FakeStream(script or SCRIPT, TAIL)
    return server.chat_once({"id": sid, "messages": [], "workspace": ""},
                            "riprendi il piano e chiudi le verifiche mancanti",
                            model="mock", on_delta=lambda c, t: None,
                            on_event=lambda kind, **d: None)


# ---- guard: the announcement really is an announcement -------------------------
check("G1 the fix targets a real promise (ANNOUNCE is an announcement)",
      A._looks_like_promise(ANNOUNCE), ANNOUNCE)
check("G2 the rejected prose is NOT an announcement (it is a result-shaped claim)",
      not A._looks_like_promise(P_BAD), P_BAD)
check("G3 the EXACT live wording (Prima ...) IS an announcement too",
      A._looks_like_promise(ANNOUNCE_PRIMA), ANNOUNCE_PRIMA)

# ---- A. the re-arm keeps a verifier-owed announcement WORKING ------------------
_msg_on, _ = run_turn("announce-on", rearm=3)
_body_on = str((_msg_on or {}).get("content") or "")
_ran_on = list(calls)
check("A1 the action announced by the promise ACTUALLY RAN",
      any(a.get("path") == "after-promise.py" for (_t, a) in _ran_on),
      sorted(a.get("path") for (_t, a) in _ran_on))
check("A2 the turn ends on the model's prose RESULT, not the frozen stop",
      P_GOOD[:20] in _body_on and _body_on.strip() != ANNOUNCE, _body_on[:300])

# ---- B. the A/B: with the re-arm OFF the promise dead-ends ---------------------
_msg_off, _ = run_turn("announce-off", rearm=0)
_body_off = str((_msg_off or {}).get("content") or "")
_ran_off = list(calls)
check("B1 A/B — with the re-arm OFF the announced action never runs",
      not any(a.get("path") == "after-promise.py" for (_t, a) in _ran_off),
      sorted(a.get("path") for (_t, a) in _ran_off))
check("B2 A/B — the re-armed turn did MORE work than the dead-ended one",
      len(_ran_on) > len(_ran_off), (len(_ran_on), len(_ran_off)))

# ---- E. the EXACT live wording re-arms the same way ---------------------------
SCRIPT_PRIMA = [ANNOUNCE_PRIMA if s == ANNOUNCE else s for s in SCRIPT]
_msg_e, _ = run_turn("announce-prima", rearm=3, script=SCRIPT_PRIMA)
_body_e = str((_msg_e or {}).get("content") or "")
_ran_e = list(calls)
check("E1 the Prima-worded promise re-arms: the announced action ACTUALLY RAN",
      any(a.get("path") == "after-promise.py" for (_t, a) in _ran_e),
      sorted(a.get("path") for (_t, a) in _ran_e))
check("E2 the Prima-worded turn ends on the prose RESULT, not the announcement",
      P_GOOD[:20] in _body_e and _body_e.strip() != ANNOUNCE_PRIMA, _body_e[:300])

# ---- C. a normal prose close is untouched --------------------------------------
A._turn_verify_verdict = lambda *a, **k: {"ok": True, "missing": []}
_calls["n"] = 0
A.CHAT_MIDWORK_REARMS = 3
server.stream_with_fallback = FakeStream([OPENING, P_GOOD], P_GOOD)
_msg_c, _ = server.chat_once({"id": "announce-c", "messages": [], "workspace": ""},
                             "rispondi e basta", model="mock",
                             on_delta=lambda c, t: None, on_event=lambda k, **d: None)
_body_c = str((_msg_c or {}).get("content") or "")
check("C1 an accepted prose answer is still the answer",
      P_GOOD in _body_c, _body_c[:200])

# ---- D. the re-arm is the existing config cap (no new literal) ------------------
AG = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
          encoding="utf-8").read()
check("D1 the announcement re-arm reads the SAME config cap (chat_midwork_rearms)",
      AG.count("_midwork_left -= 1") == 2
      and "CHAT_MIDWORK_REARMS = ctx_limits.get(\"chat_midwork_rearms\")" in AG,
      AG.count("_midwork_left -= 1"))

print("\n---")
passed = sum(RESULTS)
print("351d081a5bc0: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
