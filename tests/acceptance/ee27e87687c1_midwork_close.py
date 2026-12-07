#!/usr/bin/env python3
"""ee27e87687c1 — a turn cut WHILE it is working says so, and never quotes a stale action.

Measured 2026-12-06 (session `architect`, 393 messages). The operator: *"si ferma
abrupt … non capisce cosa voglio dire e fare"*. The turn's last real work was an
executed `fs.edit`; the harness ran out of closing rounds right after it and
persisted:

    The turn ended before a final answer: the last message was still an action
    ({"action": "tool", "tool": "shell.exec", "args": {"command": … sed -n
     '1,60p' src/longrun/plan/turn_verify.py"}}).

That quoted message was FIVE rounds old (an already-executed `sed`), because
`answer` kept the outer loop's reply and the closing rounds never updated it.
So the operator was told the model had failed to answer, quoting an action it
had already run, while the model was mid-fix.

Contract:
  A the close of a turn cut right after an executed action NAMES that action,
    counts the open steps and offers to continue — no tombstone, no stale quote
  B the verifier's CONTINUE re-arms the closing work allowance: the model that
    was told "still incomplete" gets real rounds to finish instead of being cut
  C a normal prose answer is untouched (no ⏸, the text is kept)
  D `_mid_work_close_text` is a pure function (tool name + open-step count)

Deterministic and offline: the model and the tool gate are mocked; a 1-iteration
budget forces the closing rounds at once (9bcaf9b91ab2 pattern).
Run: python3 tests/acceptance/ee27e87687c1_midwork_close.py
"""
import os
import sys
import tempfile

os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "1"

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1692-")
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
    import json
    return json.dumps({"action": "tool", "tool": tool, "args": args})


OPENING = _act("fs.read", path="opening.py")
A1 = _act("fs.edit", path="edit-1.py")
A2 = _act("fs.write", path="write-2.py")
A3 = _act("fs.write", path="write-3.py")
A4 = _act("fs.edit", path="edit-4.py")
A5 = _act("fs.read", path="read-5.py")
A6 = _act("fs.edit", path="edit-6.py")
P_BAD = "Ho fatto una parte; manca ancora la verifica."
P_GOOD = "Fatto: la causa e' stata corretta e verificata."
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


def run_turn(sid, script, tail, allowance):
    calls.clear()
    A.CHAT_CLOSE_ACTIONS = allowance
    server.stream_with_fallback = FakeStream(script, tail)
    return server.chat_once({"id": sid, "messages": [], "workspace": ""},
                            "sistemami il problema del retry",
                            model="mock", on_delta=lambda c, t: None,
                            on_event=lambda kind, **d: None)


# ---- A. cut right after an executed action -----------------------------------
A._turn_verify_verdict = lambda *a, **k: {"ok": True, "missing": []}
_msg_a, _ = run_turn("v1692-a", [OPENING, A1, A2, A3], P_GOOD, allowance=0)
_body_a = str((_msg_a or {}).get("content") or "")
check("A1 the close is the honest mid-work note, not the tombstone",
      _body_a.startswith(MID) and TOMBSTONE not in _body_a, _body_a[:300])
check("A2 it names the action that actually ran LAST (not a stale one)",
      "fs.write" in _body_a and "fs.read" not in _body_a, _body_a[:300])
check("A3 it offers the way back (continue)",
      "continue" in _body_a.lower(), _body_a[:300])
check("A4 the stop is recorded as a budget stop, never goal_reached",
      (_msg_a or {}).get("stop_reason") == "budget",
      (_msg_a or {}).get("stop_reason"))

# ---- B. the verifier's CONTINUE re-arms the work allowance -------------------
_calls = {"n": 0}


def _verdict_once(*a, **k):
    _calls["n"] += 1
    # the FIRST prose answer is judged incomplete; the final one is accepted
    return ({"ok": False, "missing": ["run the test"]}
            if _calls["n"] == 1 else {"ok": True, "missing": []})


A._turn_verify_verdict = _verdict_once
_msg_b, _ = run_turn("v1692-b", [OPENING, A1, A2, A3, P_BAD, A4, A5, A6],
                     P_GOOD, allowance=3)
_body_b = str((_msg_b or {}).get("content") or "")
check("B1 after the bounce the model gets its rounds and ANSWERS",
      P_GOOD[:20] in _body_b and MID not in _body_b, _body_b[:300])
check("B2 every action it tried after the bounce actually RAN",
      all(any(a.get("path") == p for (_t, a) in calls)
          for p in ("edit-4.py", "read-5.py", "edit-6.py")), calls)
A._turn_verify_verdict = lambda *a, **k: {"ok": True, "missing": []}

# ---- C. a normal prose answer is untouched -----------------------------------
_msg_c, _ = run_turn("v1692-c", [P_GOOD], P_GOOD, allowance=3)
_body_c = str((_msg_c or {}).get("content") or "")
check("C1 a plain answer stays the answer (no note, no tombstone)",
      _body_c == P_GOOD and MID not in _body_c, _body_c[:200])

# ---- E. the tombstone (when it still applies) quotes the CURRENT reply -------
# An announcement that names no real tool is not executable: it consumes the last
# round. `answer` must be THAT reply, not the outer loop's action from earlier.
BAD = _act("no.such.tool", x=1)
_msg_e, _ = run_turn("v1692-e", [OPENING, A1, A2, BAD], P_GOOD, allowance=0)
_body_e = str((_msg_e or {}).get("content") or "")
check("E1 when the close IS an announcement, the note quotes THAT message",
      TOMBSTONE in _body_e and "no.such.tool" in _body_e
      and "opening.py" not in _body_e, _body_e[:300])

# ---- D. the pure helper -----------------------------------------------------
check("D1 names the tool, counts the steps, offers to continue",
      A._mid_work_close_text("fs.edit", 2).startswith(MID)
      and "fs.edit" in A._mid_work_close_text("fs.edit", 2)
      and "2 step" in A._mid_work_close_text("fs.edit", 2), "")
check("D2 no open step still names the tool and offers the way back",
      "fs.edit" in A._mid_work_close_text("fs.edit", 0)
      and "continue" in A._mid_work_close_text("fs.edit", 0).lower(), "")
check("D3 a missing tool name still yields a readable sentence",
      A._mid_work_close_text("", 0).startswith(MID), "")

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
