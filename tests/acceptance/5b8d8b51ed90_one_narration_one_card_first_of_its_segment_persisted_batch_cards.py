#!/usr/bin/env python3
"""5b8d8b51ed90 — one narration, one card (the first of its segment) — PERSISTED cards

WHY: measured live 2026-12-31 (session 0996e7480d3f): one `batch` of 3 shell.exec
(msg 462) persisted three cards (248/249/250, all `after=462`) that EACH carried the
identical `say`. The WebUI paints one narration row per card, so the operator read
the same sentence three times while three tool batches ran underneath. The `tool.call`
EVENT stream was already correct (`_say_for(it)` — pinned by 05246ba7bb1a, which
stubs `persist_tool_card` to None and therefore never saw the bug), but the PERSISTED
card (`_one_tool`) and the batched-subagent HITL card stored the round's raw `say` on
EVERY item.

Fix: the persisted card carries the round narration exactly ONCE — on the first card
of the segment — for both the tool path (`_say_for(it)`) and the subagent path
(`_say_for_sub()` records the subjob id, `_say_sub_card(spec)` reads it back). The
stored card SHAPE is unchanged, so existing history files still load with no migration.

Deterministic — no model, no server, no network. Run via tests/battery.sh.

Run: python3 tests/acceptance/5b8d8b51ed90_one_narration_one_card_first_of_its_segment_persisted_batch_cards.py
"""
import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import server as _server  # noqa: E402,F401
from longrun.agent import agent as A  # noqa: E402


class _Reg:
    def tool_names(self):
        return ["fs.read", "shell.exec"]


class _Fake:
    registry = _Reg()

    def normalize_tool_args(self, tool, args):
        return dict(args or {})

    def gated_call(self, tool, args, **kw):
        return {"status": "executed", "result": {"ok": True},
                "observation": "obs:" + str((args or {}).get("path")
                                             or (args or {}).get("command"))}


CAP = []


def _cap(sess, tool, ok, **kw):
    CAP.append({"tool": tool, "ok": ok, "say": kw.get("say")})
    return {"tool": tool, "ok": ok}


_orig_persist = A.persist_tool_card
_orig_ws = A.chat_workspace
A.persist_tool_card = _cap
A.chat_workspace = lambda sess: None

sess = {"id": "5b8d8b51ed90"}


def on_event(kind, **kw):
    return None


NARR1 = "The red circle is the graph's one-line/wrap toggle. I'll read its code."
NARR2 = "Let me read the toggle implementation and the mobile topbar rules."
three = {"action": "batch", "calls": [
    {"tool": "fs.read", "args": {"path": "a"}},
    {"tool": "fs.read", "args": {"path": "b"}},
    {"tool": "fs.read", "args": {"path": "c"}}]}

# --- (a) one segment, narration + 3 tool batches -> ONE card, the first ------
CAP.clear()
A._apply_chat_batch(sess, three, on_event, _Fake(), say=NARR1)
cards = [c for c in CAP if c["tool"] == "fs.read"]
check("a1 three cards persisted for the segment", len(cards) == 3, str(len(cards)))
withsay = [i for i, c in enumerate(CAP) if c.get("say")]
check("a2 exactly ONE persisted card carries the narration", len(withsay) == 1,
      str([c.get("say") for c in CAP]))
check("a3 it is the FIRST card of the segment", withsay == [0], str(withsay))
check("a4 it carries the exact sentence",
      bool(withsay) and CAP[withsay[0]]["say"] == NARR1, str(CAP))

# --- (b) a later segment with a NEW narration -> its first card carries it ---
CAP.clear()
A._apply_chat_batch(sess, three, on_event, _Fake(), say=NARR2)
withsay = [i for i, c in enumerate(CAP) if c.get("say")]
check("b1 the new segment persists exactly ONE narrated card", len(withsay) == 1,
      str([c.get("say") for c in CAP]))
check("b2 it is the first card of that segment", withsay == [0], str(withsay))
check("b3 it carries the NEW sentence, not the old one",
      bool(withsay) and CAP[withsay[0]]["say"] == NARR2, str(CAP))

# --- (c) a segment with no narration -> no card gains one --------------------
CAP.clear()
A._apply_chat_batch(sess, three, on_event, _Fake())
check("c1 no card gains a narration", all(not c.get("say") for c in CAP),
      str([c.get("say") for c in CAP]))

A.persist_tool_card = _orig_persist
A.chat_workspace = _orig_ws

# --- (d) stored card SHAPE unchanged -> existing history loads, no migration --
STORES = os.path.join(SRC, "longrun", "memory", "stores.py")
tree = ast.parse(open(STORES, encoding="utf-8").read())
card_keys = None
for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
    if fn.name != "persist_tool_card":
        continue
    for n in ast.walk(fn):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "card"
                and isinstance(n.value, ast.Dict)):
            card_keys = [k.value for k in n.value.keys if isinstance(k, ast.Constant)]
EXPECTED = {"id", "tool", "ok", "args", "result", "error", "exit_code", "backend",
            "node", "think", "say", "after", "ts"}
check("d1 the persisted card keeps the SAME field set (no shape change)",
      card_keys is not None and set(card_keys) == EXPECTED,
      "keys=%s" % sorted(card_keys or []))

WEB = os.path.join(REPO, "webui", "assets", "app", "10-session-actions.js")
check("d2 the reload paint site still reads `v.say` (old cards render)",
      "if (v.say)" in open(WEB, encoding="utf-8").read())

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
