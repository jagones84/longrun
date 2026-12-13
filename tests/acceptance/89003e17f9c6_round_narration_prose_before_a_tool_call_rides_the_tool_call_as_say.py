#!/usr/bin/env python3
"""89003e17f9c6 — round narration prose before a tool call rides the tool call as say

WHY (measured 2026-12-13, operator: *"the last doesn't produce intermediate output,
only at the end … Trae gives it mid-through"*): on a tool-calling turn the model's
PROSE before each call ("Let me read the file", "Git state: …") was buffered into the
per-round `collected` list and DISCARDED when the round continued — it was never
streamed and never persisted, so a multi-step turn showed reasoning + tool cards but
no words between them. A modern harness (Trae, Claude Code) shows that narration as
interleaved prose. The fix extracts it once per round and hangs it on that round's
first `tool.call` as `say` (live frame) and on the card (reload), while a message that
is NOTHING but a call yields no narration (never the raw tool-call JSON).

  A  extract  — prose-before-call is recovered; a call-only message yields ""
  B  persist  — `persist_tool_card(say=…)` stores it on the CARD, never in `messages`
  C  wire     — agent + `stores` + the two WebUI paths carry `say`
"""
import json
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-89003e17f9c6-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores as S            # noqa: E402
from longrun.agent import agent as AG             # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _narration(answer):
    """The EXACT extraction the chat loop runs (agent.py, after `act = extract_action`)."""
    cand = AG._reply_prose_before_call(AG._visible_reply(answer))
    return cand if (cand and not AG.looks_like_json_action(cand)) else ""


# ---- A · the extraction contract ------------------------------------------------
SAY = "Git state: main checkout clean on Experimental-Refactor. Must isolate."
CALL = '{"action":"tool","tool":"shell.exec","args":{"command":"git status"}}'
check("A1 prose before a call is recovered as narration",
      _narration(SAY + "\n\n" + CALL).startswith("Git state:"),
      repr(_narration(SAY + "\n\n" + CALL)))
check("A2 the trailing call is CUT (raw JSON never becomes narration)",
      "action" not in _narration(SAY + "\n\n" + CALL)
      and "shell.exec" not in _narration(SAY + "\n\n" + CALL))
check("A3 a message that is NOTHING but a call yields no narration",
      _narration(CALL) == "", repr(_narration(CALL)))
check("A4 a plain answer (no call) is not misread as a call's narration",
      AG.looks_like_json_action(SAY) is False)

# ---- B · the persistence contract -----------------------------------------------
SID = "89003e17f9c6"
sess = S.get_or_create_session(SID, title="89003e17f9c6")
card = S.persist_tool_card(sess, "shell.exec", True, args={"command": "git status"},
                           result="clean", say=SAY)
check("B1 the narration is stored on the card", card is not None and card.get("say") == SAY,
      (card or {}).get("say"))
on_disk = (S.load_session(SID) or {}).get("tool_cards") or []
check("B2 it survives a reload",
      bool(on_disk) and on_disk[-1].get("say") == SAY)
check("B3 it never reaches `messages` (no prompt cost)",
      sess.get("messages") == [] and SAY not in json.dumps(sess.get("messages") or []))

card2 = S.persist_tool_card(sess, "fs.read", True, args={"path": "x"}, result="x")
check("B4 no narration (None/empty) stores None, not an empty string",
      card2 is not None and card2.get("say") is None, (card2 or {}).get("say"))
card3 = S.persist_tool_card(sess, "fs.read", True, args={"path": "x"}, say="   ")
check("B5 a whitespace-only narration is normalised to None",
      card3 is not None and card3.get("say") is None, (card3 or {}).get("say"))

# ---- C · the wiring (static: the four call sites ride one field) ----------------
agent_src = open(os.path.join(REPO, "src/longrun/agent/agent.py"), encoding="utf-8").read()
stores_src = open(os.path.join(REPO, "src/longrun/memory/stores.py"), encoding="utf-8").read()
live_js = open(os.path.join(REPO, "webui/assets/app/08-slash-send.js"), encoding="utf-8").read()
reload_js = open(os.path.join(REPO, "webui/assets/app/10-session-actions.js"), encoding="utf-8").read()

check("C1 the loop derives the narration from the round's answer",
      "_round_say = " in agent_src
      and "_reply_prose_before_call(_visible_reply(answer))" in agent_src)
check("C2 the live `tool.call` frame carries `say=`",
      re.search(r'on_event\("tool\.call"[^;]*say=\(_round_say or None\)', agent_src, re.S)
      is not None)
check("C3 the persisted card carries `say=`",
      re.search(r'persist_tool_card\(sess, tool, ok.*?say=\(_round_say or None\)',
                agent_src, re.S) is not None)
check("C4 `persist_tool_card` accepts and stores the `say` field",
      re.search(r'def persist_tool_card\([^)]*say=None\)', stores_src, re.S) is not None
      and re.search(r'"say":', stores_src) is not None)
# 2026-12-13: the narration is NOW marked as WORK before it is painted (`_markSayWork()`),
# so the turn FOLD keeps it WITH the tool cards and thoughts instead of clumping below the
# fold — the property pinned here is unchanged: the row is painted before the card.
check("C5 the LIVE WebUI paints `d.say` (marked as work) before the card",
      re.search(r'if \(d\.say\) \{ _markSayWork\(\); who\("ai", d\.say', live_js) is not None)
check("C6 the RELOAD WebUI rebuilds it from `v.say` (marked as work)",
      re.search(r'if \(v\.say\) \{ _markSayWork\(\); who\("ai", v\.say', reload_js) is not None)

print("\n---")
ok = sum(results)
print("89003e17f9c6: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
