#!/usr/bin/env python3
"""v1634 — a BARE action-marker tag a turn ends on is machine text, never the reply.

Operator, 2026-12-05: *"guarda ultimo messaggio di architect ha buttato tool call in chat
fix please"*. Session `architect`, msg **854** (the stored final, `stop_reason="goal_reached"`)
is EXACTLY `<action_type>tool_use</action_type>` — the model's Anthropic-block marker
with the JSON call MISSING. The model leaks this marker before its JSON on 33 turns
(32 carried a real call), but the LAST turn emitted it ALONE: no rule matched, the
classifier called the message prose, and the bare marker was shipped as the turn's
ANSWER (the operator saw machine text in the chat — same failure as the earlier
`<action>batch</action>`, one alphabet further).

This pins both sides of the harness fix:

  A  the REAL final message IS an action; its persisted reply is the harness NOTE,
     never the raw marker
  B  the marker PREPENDED to a valid JSON call still parses to the real action
     (the 32 live turns must not regress)
  C  prose + marker + JSON -> the kept PROSE has the marker STRIPPED (no leak)
  D  the sibling bare tag `<action>NAME</action>` still classifies as an action
  E  a marker inside a QUOTATION stays prose (the mask runs first)
  F  the harness WIRES it: the marker pattern has ONE owner, shared by the classifier
     and the reply selection (source pins)

Deterministic: no model, no network, no server. The decisions are pure functions.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1634-")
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

SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# The EXACT shapes the live session emitted.
MARKER = "<action_type>tool_use</action_type>"
FINAL = MARKER                                              # msg 854, alone
PREAMBLE = ("\n\n" + MARKER + "\n"                          # msg 851: marker + call
            '{"action": "tool", "tool": "selfevolve.abandon", '
            '"args": {"name": "explain-the-why"}}')
PROSE = "Ora verifico lo stato finale e pusho."            # msg 651: prose + marker + call
PROSE_MARKER_JSON = (PROSE + "\n\n" + MARKER + "\n"
                     '{"action": "tool", "tool": "selfevolve.push", "args": {}}')

# ---- A: the real final message is an action, and never ships as prose ----------
check("A1 the bare marker ALONE is an action",
      A._looks_like_json_action(FINAL) is True)
check("A2 it has no prose, so the synthetic note is persisted (not the marker)",
      A._reply_prose_before_call(A._visible_reply(FINAL)) == ""
      and A._answer_from_reply(FINAL).startswith("The turn ended"),
      A._answer_from_reply(FINAL))
check("A3 the reply the operator sees is the harness note, not machine text",
      A._answer_from_reply(FINAL) != MARKER)

# ---- B: marker + a valid call still parses to the real call (no regression) -----
check("B1 a marker PREPENDED to a valid call is still an action",
      A._looks_like_json_action(PREAMBLE) is True)
check("B2 and the parser still returns the REAL call, not the marker",
      A._extract_action(PREAMBLE) == {"action": "tool", "tool": "selfevolve.abandon",
                                      "args": {"name": "explain-the-why"}},
      A._extract_action(PREAMBLE))

# ---- C: prose + marker + call -> the kept prose has the marker STRIPPED ---------
check("C1 the marker terminates the kept prose and is dropped",
      A._reply_prose_before_call(A._visible_reply(PROSE_MARKER_JSON)) == PROSE,
      A._reply_prose_before_call(A._visible_reply(PROSE_MARKER_JSON)))
check("C2 the kept reply never leaks the marker",
      MARKER not in A._answer_from_reply(PROSE_MARKER_JSON))

# ---- D: the sibling bare tag is unchanged ---------------------------------------
check("D1 `<action>batch</action>` alone is still an action",
      A._looks_like_json_action("<action>batch</action>") is True)
check("D2 and a message that is NOTHING but that tag keeps the note",
      A._reply_prose_before_call("<action>batch</action>") == "")

# ---- E: a QUOTED marker stays prose (mask_quotations runs first) ---------------
check("E1 a marker inside a backtick quotation stays prose",
      A._looks_like_json_action("a report writes `" + MARKER + "` here") is False)

# ---- F: the source pins ---------------------------------------------------------
check("F1 the action-marker pattern has ONE owner",
      SRC.count("_BARE_ACTION_TAG_RE = re.compile(") == 1)
check("F2 the classifier and the reply selection both walk it",
      SRC.count("_BARE_ACTION_TAG_RE.search(") == 3,
      SRC.count("_BARE_ACTION_TAG_RE.search("))

print("\n---")
print("v1634: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
