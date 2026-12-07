#!/usr/bin/env python3
"""8a161ec98ac8 — the "Master" turn that ended on a false "Done.": wire names + a dropped close.

Live report 2026-12-02 (session 5033e643711a, "Master"). The operator asked to APPLY a
small WebUI tweak. The turn failed twice, and two HARNESS defects are pinned here:

  A) WIRE tool names. The native `tools=` request tells the model `fs.read` as `fs__read`
     (the API forbids a dot in `function.name`). The model echoed the wire spelling back
     in its TEXTUAL JSON — `{"action":"tool","tool":"evolve__create",…}` — and every
     such call bounced as "That was not a valid action", costing a whole model round-trip.
     The textual parser must accept the WIRE spelling the harness itself exposed.

  B) A DROPPED close. After the loop ended without a prose answer, the forced "answer in
     prose, do NOT emit JSON" round received the model's still-OWED `evolve.commit`
     call and DISCARDED it (rejected three times as "an announcement/JSON"). The commit
     never ran, and the turn closed on a bare "Done." (`operator: "where is the commit?
     where is the restart?"`). A VALID tool call in the closing rounds must EXECUTE.

Deterministic and offline: the LLM and the tool gate are mocked; a 1-iteration budget
forces the loop to reach its closing rounds immediately (e3684d931378/214c26d2a697/d43a7c6d88bd pattern).
Run: python3 tests/acceptance/8a161ec98ac8_master_close_action.py
"""
import os
import sys
import tempfile

# A one-iteration loop budget: the turn reaches its forced-closing rounds at once, so
# the closing-action path is exercised without a 96-iteration turn.
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "1"

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1511-")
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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# ---- A. a WIRE tool name decodes to the canonical dotted name -------------------
check("A1 a wire name decodes to the canonical tool (map + structural)",
      A._decode_wire_tool("evolve__create") == "evolve.create",
      A._decode_wire_tool("evolve__create"))
check("A2 the namespace wire form decodes too",
      A._decode_wire_tool("fs__read") == "fs.read",
      A._decode_wire_tool("fs__read"))
check("A3 an already-canonical name is left UNCHANGED",
      A._decode_wire_tool("fs.read") == "fs.read")
check("A4 a real MCP `server__tool` name is NOT rewritten to `server.tool`",
      A._decode_wire_tool("github__create_branch") == "github__create_branch",
      A._decode_wire_tool("github__create_branch"))
check("A5 an unknown wire-looking name stays itself (never invented into a tool)",
      A._decode_wire_tool("nope__x") == "nope__x")

_act = A.normalize_action({"action": "tool", "tool": "evolve__create",
                            "args": {"name": "cs"}})
check("A6 the parser returns the canonical tool name for a wire spelling",
      isinstance(_act, dict) and _act.get("tool") == "evolve.create"
      and _act.get("args") == {"name": "cs"}, _act)

_openai = A.normalize_action({"name": "evolve__create", "arguments": {}})
check("A7 the OpenAI function envelope decodes the name too",
      isinstance(_openai, dict) and _openai.get("tool") == "evolve.create", _openai)

# Locked behaviour (05310d847a73/d6c5f4fc8eac): a genuine dotted call is returned UNCHANGED.
_keep = {"action": "tool", "tool": "fs.read", "args": {"path": "p"}}
check("A8 a canonical dotted call is unchanged (no regression on the locked contract)",
      A.normalize_action(dict(_keep)) == _keep, A.normalize_action(dict(_keep)))


# ---- B. a VALID action at the close is EXECUTED, never silently dropped ---------
# The model's LAST, still-owed action is what the operator saw vanish. Drive a real
# turn: iteration 1 runs one tool, the loop then hits its budget and enters the
# closing rounds; there the model emits the owed commit-shaped call, which must run.
calls = []


def gated_ok(tool, args, **kw):
    calls.append((tool, dict(args or {})))
    return {"status": "executed",
            "observation": "[%s] exit=0 ok=True backend=stub sandboxed=False\n"
                           "stdout: ok" % tool,
            "result": {"ok": True, "exit_code": 0, "stdout": "ok", "backend": "stub"}}


FIRST = '{"action":"tool","tool":"fs.read","args":{"path":"opening.txt"}}'
CLOSED = '{"action":"tool","tool":"fs.read","args":{"path":"closing.txt"}}'
PROSE = "Committed the change and verified it."

script = {0: FIRST, 1: CLOSED}


def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
    n = fake_stream.n
    fake_stream.n += 1
    text = script.get(n, PROSE)
    on_delta("answer", text)
    return text, "", model


fake_stream.n = 0
server.stream_with_fallback = fake_stream
server.api_v02.gated_call = gated_ok

msg, _model = server.chat_once({"id": "v1511a", "messages": [], "workspace": ""},
                               "apply the tweak",
                               model="mock", on_delta=lambda c, t: None,
                               on_event=lambda kind, **d: None)

_ran = [t for (t, _a) in calls]
_closing_ran = any(t == "fs.read" and a.get("path") == "closing.txt" for (t, a) in calls)
check("B1 the loop ran its first action", "fs.read" in _ran, _ran)
check("B2 the OWED action emitted in the closing rounds was EXECUTED (not dropped)",
      _closing_ran, calls)
check("B3 the turn ends on the model's prose RESULT, not on a synthesised 'Done.'",
      PROSE in str((msg or {}).get("content") or ""), (msg or {}).get("content"))

print("\nv1511: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
