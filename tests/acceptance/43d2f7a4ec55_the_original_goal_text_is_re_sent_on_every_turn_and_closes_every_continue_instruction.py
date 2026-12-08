#!/usr/bin/env python3
"""43d2f7a4ec55 — the ORIGINAL goal text is re-sent every turn and closes every continue.

WHY (operator, 2026-12-08): *"why doesn't it resend the goal message to the
context — it may have vanished from context after compactions (compactions shall
save the goal also, not compact it, the original goal message) and resent the goal
the final step when saying to continue"*.

The measured state before this change:

  * the `/goal` message is an ordinary `user` turn, so `context_engine.compact`
    folds it into the leading summary block with everything older than
    `keep_recent` — the objective survived only as the summariser's paraphrase;
  * `_goal_block` re-stated the objective but TRUNCATED it to 1500 chars, so a
    long `/goal` prompt reached the model as a fragment of itself (the record
    stores up to 8000);
  * a CONTINUE instruction spoke only about the task LIST ("N task(s) are still
    OPEN") and never said what the list was for, so after a compaction the model
    was told to keep working without being told toward what.

The fix is one owner per fact: the objective lives on the goal record, and the
text the model reads is rebuilt from it every turn inside `state_block` — the
block `user_turn_context` appends to the CURRENT user message, which compaction
never rewrites. `_goal_resend_tail` then closes every continue with the same
verbatim text, so the LAST thing the model reads before answering is the goal.

Contract:
  A the pin carries the objective WHOLE (8000 chars, not a 1500-char stub)
  B it rides `state_block`, i.e. the per-turn user block, not the transcript
  C compaction DROPS the goal message from the transcript and the pin survives
  D a continue instruction ENDS with the goal text
  E CONTROL: a session with no goal carries no pin (an ordinary turn pays nothing)

Deterministic and offline: no model call, no router, no network.
Run: python3 tests/acceptance/43d2f7a4ec55_the_original_goal_text_is_re_sent_on_every_turn_and_closes_every_continue_instruction.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v-43d2f7a4ec55-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_GOALS_DIR"] = os.path.join(TMP, "goals")
for d in ("cfg", "sessions", "graphs", "data", "goals"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}   # never spawn an MCP server from a parse path

from longrun.agent import agent as A          # noqa: E402
from longrun.model import context_engine     # noqa: E402
from longrun.plan import goal as goal_mod     # noqa: E402
from longrun.plan import taskgraph            # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


SID = "v-43d2f7a4ec55-goal"
PLAIN = "v-43d2f7a4ec55-plain"

# A realistic long objective: the tail is the part a 1500-char cut used to lose,
# and it is what the checks read (a goal marker that exists nowhere else).
_TAIL = "REQUISITO-FINALE-7f3a: il goal deve chiudere ogni messaggio di continue."
_UNIT = "Rifattorizza il motore di compaction e rendi verificabile il goal. "
_HEAD = _UNIT * ((7000 // len(_UNIT)) + 1)
OBJECTIVE = _HEAD[:7600 - len(_TAIL)] + _TAIL
assert len(OBJECTIVE) > 3000, len(OBJECTIVE)
assert _TAIL in OBJECTIVE

goal_mod.start(SID, OBJECTIVE)
_g = taskgraph.ensure(SID, session_id=SID, goal=OBJECTIVE)
taskgraph.add_node(_g, "leggi il codice", deps=[])
taskgraph.add_node(_g, "scrivi il fix", deps=[])
taskgraph.save(_g)

# ---- A. the pin is the objective, WHOLE -----------------------------------
pin = A._goal_pin_text(SID)
check("A1 the pin names the operator's own words as the original goal",
      "ORIGINAL GOAL" in pin and "NOT a summary" in pin, pin[:120])
check("A2 it carries the objective WHOLE (8000, not the old 1500-char stub)",
      _TAIL in pin and len(OBJECTIVE) > 1500, (len(pin), len(OBJECTIVE)))
check("A3 the record is the only source: the pin body IS the stored objective",
      str(goal_mod.load(SID).get("objective")) in pin, len(pin))

# ---- B. it rides the per-turn user block ----------------------------------
state = A.state_block(session_id=SID)
check("B1 state_block (the block appended to the CURRENT user turn) carries the pin",
      "ORIGINAL GOAL" in state and _TAIL in state, state[:200])
check("B2 the goal block itself no longer truncates the objective to 1500 chars",
      _TAIL in A._goal_block(SID), A._goal_block(SID)[:200])
check("B3 the task list still rides the SAME block (one owner, no second store)",
      "leggi il codice" in state, state[:400])

# ---- C. compaction removes the message, the pin survives ------------------
transcript = [
    {"role": "user", "content": "/goal " + OBJECTIVE},
    {"role": "assistant", "content": "ok, parto dal motore di compaction"},
] + [{"role": "assistant", "content": "passo %d: %s" % (i, "x" * 400)}
     for i in range(12)] + [{"role": "user", "content": "continua"}]
kept, stats = context_engine.compact(transcript, 500, keep_recent=2, force=True)
blob = "\n".join(str(m.get("content") or "") for m in kept)
check("C1 PRECONDITION: the compaction really does lose the goal message",
      _TAIL not in blob, (stats.get("compacted"), stats.get("dropped")))
check("C2 the pin survives that compaction (it is rebuilt, never summarized)",
      _TAIL in A._goal_pin_text(SID) and _TAIL in A.state_block(session_id=SID),
      A._goal_pin_text(SID)[:120])

# ---- D. a continue instruction ENDS with the goal -------------------------
nudge = A._goal_recovery_nudge({"id": SID})
check("D1 the goal_recovery nudge ends with the goal, verbatim",
      nudge.rstrip().endswith(_TAIL), nudge[-200:])
check("D2 it still says WHAT is open (the list is not replaced by the goal)",
      "task(s) remain open" in nudge, nudge[:200])
check("D3 the resend tail is the pin itself (one text, not a second copy)",
      A._goal_resend_tail(SID).strip() == A._goal_pin_text(SID).strip(),
      A._goal_resend_tail(SID)[:120])

# ---- E. CONTROL: no goal, no pin -----------------------------------------
_gp = taskgraph.ensure(PLAIN, session_id=PLAIN, goal="")
taskgraph.add_node(_gp, "un passo", deps=[])
taskgraph.save(_gp)
check("E1 (control) a session with no goal carries NO pin",
      A._goal_pin_text(PLAIN) == "" and "ORIGINAL GOAL" not in A.state_block(session_id=PLAIN),
      A.state_block(session_id=PLAIN)[:200])
check("E2 (control) its continue nudge carries no goal tail",
      A._goal_resend_tail(PLAIN) == ""
      and not A._goal_recovery_nudge({"id": PLAIN}).rstrip().endswith(_TAIL),
      A._goal_recovery_nudge({"id": PLAIN})[-160:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
