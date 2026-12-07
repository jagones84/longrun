#!/usr/bin/env python3
"""e335cb9db3b5 — a MALFORMED tool call a turn ends on is an ACTION, never the reply.

Operator, 2026-12-05 (session `5033e643711a`, "Master"): the turn's LAST message was
real prose with its call appended, but the model DOUBLED the `:` after the first value —

    Il fixture di ieri copre solo il grafo: … Scrivo il fixture nuovo.

    {"action": "tool": "tool", "tool": "fs.write", "args": {"path": "…", …}}

`json_value_end` DOES find the object's balanced end, so the old classifier's ONLY test
(`json_value_end(...) is None`) never fired; `tail_json_spans` cannot parse the doubled
colon, so it found no span either. The classifier therefore called the whole message
PROSE — the raw envelope was shipped as the turn's ANSWER (machine text in the chat), the
intended `fs.write` never ran, and the turn closed `stop_reason="goal_reached"`,
`error:false`. This pins BOTH sides of the harness fix:

  A  the REAL message is an ACTION, and its PROSE is what gets persisted (not the note)
  C  a message that is NOTHING but the malformed call keeps the synthetic note
  D  the VALID cases are unchanged (call-only -> note; prose+valid call -> prose)
  E  an UNCLOSED call is still an action (the model was cut off), as before
  F  a valid JSON artifact WITHOUT an action/tool key stays prose (JAG-304)
  G  a call-shaped object EMBEDDED mid-sentence stays prose (the "ghost dispatch" guard)
  H  the classifier and the reply selection share ONE call-opening pattern (source pin)

Deterministic: no model, no network, no server. The two decisions are pure functions.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1632-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _d in ("cfg", "sessions", "graphs", "data"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}

from longrun.agent import agent as A  # noqa: E402
from longrun.util.textkit import json_value_end  # noqa: E402

SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# The EXACT shape the operator's session ended on: the prose, then a call whose first
# value is followed by a DOUBLED `:` (`"action": "tool": "tool"`).
PROSE = ("Il fixture di ieri copre solo il grafo: mi serve anche la riga repository "
         "(per il `*`) e il blocco del commit (per la data). Scrivo il fixture nuovo.")
MALFORMED = ('{"action": "tool": "tool", "tool": "fs.write", '
             '"args": {"path": "build_fixture2.py", "content": "#!/usr/bin/env python3"}}')
REAL = PROSE + "\n\n" + MALFORMED
VALID_CALL = '{"action": "tool", "tool": "fs.write", "args": {"path": "x.py"}}'

# ---- A: the real malformed message is an ACTION and keeps its PROSE -------------
_i = REAL.index('{"action"')
check("A0 the malformed object STILL has a balanced end (the trap)",
      json_value_end(REAL, _i) is not None, json_value_end(REAL, _i))
check("A1 the real malformed-tail message IS an action",
      A.looks_like_json_action(REAL) is True)
check("A2 `_reply_prose_before_call` returns exactly the prose",
      A._reply_prose_before_call(A._visible_reply(REAL)) == PROSE,
      A._reply_prose_before_call(A._visible_reply(REAL)))
check("A3 the turn's reply is that PROSE, not the synthetic note",
      A._answer_from_reply(REAL) == PROSE, A._answer_from_reply(REAL))
check("A4 the kept reply never leaks the call envelope",
      "fs.write" not in A._answer_from_reply(REAL))

# ---- C: nothing but the malformed call -> no prose, keep the note ---------------
check("C1 a message that is NOTHING but the malformed call is still an action",
      A.looks_like_json_action(MALFORMED) is True)
check("C2 and it has no prose, so the synthetic note is kept",
      A._reply_prose_before_call(A._visible_reply(MALFORMED)) == ""
      and A._answer_from_reply(MALFORMED).startswith("The turn ended"),
      A._answer_from_reply(MALFORMED))

# ---- D: the VALID cases are unchanged (no regression) ---------------------------
check("D1 a VALID call-only message still becomes the note",
      A.looks_like_json_action(VALID_CALL) is True
      and A._answer_from_reply(VALID_CALL).startswith("The turn ended"))
check("D2 a VALID prose+call still keeps its prose",
      A.looks_like_json_action(PROSE + "\n\n" + VALID_CALL) is True
      and A._answer_from_reply(PROSE + "\n\n" + VALID_CALL) == PROSE)

# ---- E: an UNCLOSED call is still an action (the model was cut off) -------------
UNCLOSED = '{"action":"tool","tool":"fs.read","args":{"path":"x'
check("E1 an UNCLOSED call is still an action",
      A.looks_like_json_action(UNCLOSED) is True)
check("E2 the prose before an unclosed call survives too",
      A._answer_from_reply(PROSE + "\n\n" + UNCLOSED) == PROSE)

# ---- F: a valid JSON artifact with NO action key stays prose (JAG-304) ----------
ARTIFACT = 'totals: {"count": 3, "ok": true}'
check("F1 a valid JSON artifact with NO action/tool key stays prose",
      A.looks_like_json_action(ARTIFACT) is False)

# ---- G: a call-shaped object mid-sentence stays prose (ghost-dispatch guard) -----
GHOST_VALID = ('the protocol is dispatch {"action": "tool", "tool": "fs.write", '
               '"args": {}} mid-sentence')
GHOST_BAD = ('the protocol is dispatch {"action": "tool": "tool", "tool": "fs.write", '
             '"args": {}} mid-sentence')
check("G1 a VALID call EMBEDDED mid-sentence stays prose",
      A.looks_like_json_action(GHOST_VALID) is False)
check("G2 a MALFORMED call EMBEDDED mid-sentence stays prose",
      A.looks_like_json_action(GHOST_BAD) is False)
check("G3 a malformed call mid-sentence is not cut from the prose",
      A._reply_prose_before_call(GHOST_BAD) == "")

# ---- H: the source pins (the two sides must agree on what a call looks like) ----
check("H1 the call-opening pattern has ONE owner",
      SRC.count("_TAIL_CALL_RE = re.compile(") == 1)
check("H2 the classifier and the reply selection both walk it",
      SRC.count("_TAIL_CALL_RE.search(") == 4)

print("\n---")
print("e335cb9db3b5: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
