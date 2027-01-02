#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a turn that ends on PROSE + its call keeps the prose, never the note.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""30a930e096c6 — a turn that ends on PROSE + its call keeps the prose, never the note.

Operator, 2026-12-05 (session `architect`): the turn's LAST message was a real
result with its call appended —

    Falso allarme, e lo dico perché è importante: `b73e24d88657` ha **12 check quando
    whisper non è strumentabile** e 13 quando lo è. … **Nessuna regressione**:
    i check sono condizionali per costruzione.

    {"action": "tool", "tool": "evolve.review", "args": {"name": …}}

The whole message is machine text to `looks_like_json_action` (it carries a call),
so the reply selection replaced it with the synthetic "The turn ended before a final
answer: the last message was still an action (…)" — and the operator LOST the result
the model had actually written. The model did its job; the HARNESS threw the answer
away. This pins the harness side of the fix:

  A  prose + a trailing call -> the PROSE is the reply (the call already ran)
  B  a message that is NOTHING but a call -> the synthetic note (no prose to keep)
  C  pure prose -> unchanged (the guard must not touch a real answer)
  D  prose + an UNCLOSED call (the model was cut off) -> the prose survives too
  E  empty / nothing visible -> "The turn ended without producing an answer."
  F  the composer: `<think>…</think>` + prose + call -> the visible prose survives
  G  the harness WIRES it: `chat_once` persists `_answer_from_reply(answer)`, and
     the synthetic string has ONE owner (see also the envelope NEVER leaks)

Deterministic: no model, no network, no server. `_answer_from_reply` is a pure
function, so the decision is pinned directly (like `8a5e67af5940` pins the other guard).
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1616-")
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


# The EXACT shape the operator's session ended on: real prose, then the call.
PROSE = ("Falso allarme, e lo dico perché è importante: `b73e24d88657` ha **12 check quando "
         "whisper non è strumentabile** e 13 quando lo è. Il run precedente (13/13) "
         "girava nel checkout principale dove il binario è raggiungibile; qui il "
         "worktree non lo vede e il check D1-D2 si auto-salta dichiarandolo. "
         "**Nessuna regressione**: i check sono condizionali per costruzione.")
CALL = ('{"action": "tool", "tool": "evolve.review", '
        '"args": {"name": "stt-worker-pythonpath", "limit": 40}}')
ARCH = PROSE + "\n\n" + CALL
CALL_ONLY = '{"action":"tool","tool":"python.run","args":{"code":"print(1)"}}'

# ---- A: prose + a trailing call keeps the prose ------------------------------
check("A1 the whole message IS an action (the trap the fix must survive)",
      A.looks_like_json_action(ARCH) is True)
check("A2 `_reply_prose_before_call` returns exactly the prose",
      A._reply_prose_before_call(ARCH) == PROSE, A._reply_prose_before_call(ARCH))
check("A3 `_answer_from_reply` keeps that prose as the turn's reply",
      A._answer_from_reply(ARCH) == PROSE, A._answer_from_reply(ARCH))
check("A4 the kept reply never leaks the call envelope",
      '{"action"' not in A._answer_from_reply(ARCH)
      and '"evolve.review"' not in A._answer_from_reply(ARCH))

# ---- B: a message that is NOTHING but a call -> the synthetic note -----------
_B = A._answer_from_reply(CALL_ONLY)
check("B1 a call-only message produces the synthetic note",
      _B.startswith("The turn ended before a final answer")
      and "still an action" in _B, _B)
check("B2 and the note is PROSE (never the bare envelope as the reply)",
      not _B.strip().startswith("{"), _B)
check("B3 `_reply_prose_before_call` is empty for a call-only message",
      A._reply_prose_before_call(CALL_ONLY) == "", A._reply_prose_before_call(CALL_ONLY))

# ---- C: pure prose is untouched (the guard must not eat a real answer) -------
_PLAIN = "Ho finito: il file è stato scritto e il test passa."
check("C1 pure prose passes through unchanged",
      A._answer_from_reply(_PLAIN) == _PLAIN, A._answer_from_reply(_PLAIN))
check("C2 a prose report that merely QUOTES a call stays a reply",
      A.looks_like_json_action(
          "Il report cita `POST /api/tools/call {\"tool\":\"fs.read\"}` e resta "
          "una risposta.") is False)

# ---- D: prose + an UNCLOSED call (the model was cut off) ---------------------
_UNCLOSED = "Here is what I did.\n\n" + \
    '{"action": "tool", "tool": "fs.read", "args": {"path": "x.txt"'
check("D1 an unclosed trailing call is still machine text",
      A.looks_like_json_action(_UNCLOSED) is True)
check("D2 the prose before an unclosed call survives",
      A._answer_from_reply(_UNCLOSED) == "Here is what I did.",
      A._answer_from_reply(_UNCLOSED))

# ---- E: nothing to keep ------------------------------------------------------
check("E1 an empty message says so in prose",
      A._answer_from_reply("") == "The turn ended without producing an answer.",
      A._answer_from_reply(""))
check("E2 a reasoning-only message becomes the harness note, not the reasoning",
      A._answer_from_reply("<think>only reasoning, no answer</think>")
      .startswith("The turn ended"),
      A._answer_from_reply("<think>only reasoning, no answer</think>"))

# ---- F: a composer turn: <think> + prose + call ------------------------------
_COMPOSED = "<think>peso le opzioni…</think>\n\n" + ARCH
check("F1 the visible prose survives the reasoning wrapper",
      A._answer_from_reply(_COMPOSED) == PROSE, A._answer_from_reply(_COMPOSED))
check("F2 no reasoning is ever part of the reply",
      "peso le opzioni" not in A._answer_from_reply(_COMPOSED))

# ---- G: the harness WIRES it (source pins) ----------------------------------
check("G1 `chat_once` persists `_answer_from_reply(answer)`",
      "content = _answer_from_reply(answer)" in SRC)
check("G2 `_answer_from_reply` and `_reply_prose_before_call` are defined once",
      SRC.count("def _answer_from_reply(") == 1
      and SRC.count("def _reply_prose_before_call(") == 1)
# ONE owner for the synthetic string: a second copy would drift from this pin.
# Count CODE only — a COMMENT may QUOTE the note (2026-12-05: the `CHAT_CLOSE_ACTIONS`
# docstring quotes it verbatim) without being a second SOURCE of it.
_CODE = "\n".join(ln for ln in SRC.splitlines() if not ln.lstrip().startswith("#"))
check("G3 the synthetic note has a single source",
      _CODE.count("the last message was still") == 1)
# The classifier and the reply selection must agree on what a call looks like.
check("G4 the call-opening pattern lives in ONE place",
      SRC.count("_TAIL_CALL_RE = re.compile(") == 1
      and SRC.count("_TAIL_CALL_RE.search(") == 4)

print("\n---")
print("30a930e096c6: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
