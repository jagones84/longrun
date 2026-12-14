#!/usr/bin/env python3
"""e702dc706d75 — a batch item with an unknown tool name carries the SAME
suggestion the top-level lane gives (BUG-036).

WHY (measured, session `architect`, 2026-12-14): the top-level refusal for an
unknown tool appends either the args-shape naming (`_tool_by_args_and_name`:
"your args are `fs.read`'s inputs" — the 2026-12-08 lesson that args outrank
spelling) or `_tool_near_misses`' "Did you mean" list, so one retry fixes the
name. The batch validator's generic branch (`agent.py` `_apply_chat_batch`, the
"batch item is not a valid tool call" else) returned the bare message with no
suggestion — a model inside a batch cannot self-correct and repeats the item
verbatim (BUG-005's swallowed-diagnostic pattern, batch edition).

Pins: an unknown batch item (`fs`) gets the member's name + exact envelope; a
TOP-LEVEL harness action named in a batch item keeps its dedicated rule; a
valid item still resolves and executes (no regression — with a minimal av02
stub whose catalogue is the REAL registry, since av02=None resolves nothing).

Run: python3 tests/acceptance/e702dc706d75_batch_invalid_item_carries_the_top_level_did_you_mean_suggestion.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-bug036-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "MATRIX_SRC",
           "MATRIX_DOT"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as _srv  # noqa: E402,F401 — server imports agent's prompt constants
from longrun.agent import agent as A  # noqa: E402
from longrun.tools import registry as R  # noqa: E402


class _Av02:
    """Minimal api_v02 surface `_apply_chat_batch` reads: the REAL catalogue
    names (so a valid item resolves and an unknown one does not), an identity
    normaliser, and a canned executed result — P3 proves a valid item REACHES
    execution, not that some stub tool ran."""

    class registry:
        @staticmethod
        def tool_names():
            return set(R.tool_names())

    @staticmethod
    def normalize_tool_args(tool, args):
        return args

    @staticmethod
    def gated_call(tool, args, **kw):
        return {"status": "executed", "result": {"ok": True},
                "observation": "stub executed"}


_AV = _Av02()

results = []
SESS = {"id": "bug036-sess"}
EVENTS = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# --- P1: unknown name inside a batch item gets the top-level suggestion ------
# `fs` is not a tool; the model meant its member `fs.read`. Top level, the note
# names the args-shape tool or says `unknown tool "fs"` + `Did you mean: …`.
# The batch item must carry the same suggestion engine's answer.
ACT_P1 = {"action": "batch", "calls": [
    {"action": "tool", "tool": "fs", "args": {"path": "x"}},
]}
text_p1 = A._apply_chat_batch(SESS, ACT_P1, lambda kind, **kw: EVENTS.append((kind, kw)),
                              _AV)
check("P1 the batch observation names the unknown member `fs`",
      'unknown tool "fs"' in text_p1,
      text_p1[:400])
check("P1 the batch observation carries a suggestion (args-shape or Did-you-mean)",
      ("Did you mean" in text_p1) or ("your args are" in text_p1), text_p1[:400])
check("P1 the suggestion names a real fs member",
      any(("`fs.%s`" % m) in text_p1 for m in ("read", "write", "edit")),
      text_p1[:400])
check("P1 the suggestion carries the exact envelope shape",
      '{"action":"tool"' in text_p1, text_p1[:400])

# --- P2: a harness action in a batch item keeps its dedicated rule -----------
ACT_P2 = {"action": "batch", "calls": [
    {"action": "tool", "tool": "todo.update", "args": {}},
]}
text_p2 = A._apply_chat_batch(SESS, ACT_P2, lambda kind, **kw: EVENTS.append((kind, kw)),
                              _AV)
check("P2 a harness action in a batch item keeps the TOP-LEVEL rule",
      "TOP-LEVEL harness action" in text_p2, text_p2[:400])

# --- P3: a valid item still resolves and executes (no regression) ------------
ACT_P3 = {"action": "batch", "calls": [
    {"action": "tool", "tool": "fs.read", "args": {"path": "/etc/hostname"}},
]}
text_p3 = A._apply_chat_batch(SESS, ACT_P3, lambda kind, **kw: EVENTS.append((kind, kw)),
                              _AV)
check("P3 a valid batch item still executes",
      "### fs.read OK" in text_p3, text_p3[:300])

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
