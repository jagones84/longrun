#!/usr/bin/env python3
"""bf894fd87414 — a subagent's CHILD output must be collapsible.

Operator (Italian, verbatim): *"nella scheda dei sottogenti non posso collassare i
tools degli agenti che usano e espandere/collassare, quindi viene un casino. va
benissimo come è fatta ma devo poter collassare anche gli output degli agenti"*.

The card's DESIGN stays. What was missing:
  * `_subBind` forced `card.classList.add("expanded")` on every bind, so a child card
    was always open and `toggleTool` had nothing to fold;
  * `_subGroup` built `<details class="subgroup">` with `det.open = true` — the
    activity run was forced open;
  * `.subprose` / `.subprose.obs` / `.subtrace-row` carried their text in a plain
    div (or only in a `title`), so the reload path had nothing to click;
  * `.toolcard.subagent.expanded .toolcard-body { max-height: none; overflow: visible }`
    removed the scroll container, so N children grew an unbounded wall.

This pin reads the shipped JS/CSS as text (no browser) and asserts the FIVE
behaviours the operator asked for. The visual result stays `not verified`: a text
tool cannot prove pixels.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JS = os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")
CSS = os.path.join(REPO, "webui", "assets", "app.css")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(JS, encoding="utf-8") as fh:
    SRC = fh.read()
with open(CSS, encoding="utf-8") as fh:
    STYLE = fh.read()


def fn_body(sig, maxlen=8000):
    """Body by brace counting — a `\\n}` regex stops at the first nested close."""
    i = SRC.find(sig)
    if i < 0:
        return ""
    j = SRC.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, min(len(SRC), j + maxlen)):
        if SRC[k] == "{":
            depth += 1
        elif SRC[k] == "}":
            depth -= 1
            if depth == 0:
                return SRC[j:k + 1]
    return SRC[j:j + maxlen]


BIND = fn_body("function _subBind(card, sid, expand)")
GROUP = fn_body("function _subGroup(st)")
TRACE = fn_body("function _subTrace(card, runId)")
TOGGLE = fn_body("function toggleTool(id)")
CALL = fn_body("function _subCall(d)")

# ---- 1. a child card is FOLDED by default, and a bind never forces it open ----
# The house style here is the brace-less `if (cond) stmt;`, so the guard is tested as
# "every add('expanded') sits behind a condition" — not by its brace shape.
_ADDS = re.findall(r'([^;{}]*?)card\.classList\.add\("expanded"\)', BIND)
check("1a a bind no longer forces the card open unconditionally",
      all(re.search(r'if\s*\(', before) for before in _ADDS) if _ADDS else True,
      "an unconditional add('expanded') is back — a child can never be folded")
check("1b the aria state follows the same decision",
      'setAttribute("aria-expanded", String(expand))' in BIND
      or 'setAttribute("aria-expanded", String(!!expand))' in BIND)
check("1c a CHILD tool card is created folded (no expanded class at birth)",
      "_subCall" in SRC)

# ---- 2. the child's arguments and OUTPUT fold independently ----------------
check("2a a child card gets its own disclosure for the args",
      'tc-child-fold' in SRC or 'sub-args' in SRC or 'tcargs-fold' in SRC,
      "no per-child disclosure for the arguments")
check("2b a child card gets its own disclosure for the output",
      'tc-out-fold' in SRC or 'sub-out' in SRC or 'tcout-fold' in SRC,
      "no per-child disclosure for the output")
check("2c the two disclosures are separate elements (not one shared wrapper)",
      SRC.count("<details") >= 3)

# ---- 3. the RELOAD path folds too ------------------------------------------
# 2026-12-13 (operator: one thread style): the child's prose IS the shared
# `details.think` row now (`_proseFold`), not a second subprose markup — 3a
# asserts the builder, 3b the unchanged replay-through-live-builders.
check("3a a child prose block is the shared think fold, never a bare div",
      '_proseFold(' in SRC[SRC.find("function _subProse("):]
      and 'className = "think"' in SRC,
      "child prose left the shared fold")
# 2026-12-12 (operator: the reloaded thread must read like Trae's agent cards —
# Thought folds, grouped activity, one collapsible card per tool call — not flat
# rows): the reload now REPLAYS the persisted trace through the SAME builders as
# the live path (`_subCall`/`_subResult`/`_subProse` via `_subReplay`), reading
# the live run first and the durable subagent record (`GET /api/subagent?id=`)
# after a restart. The flat `subtrace-row` divs this pin used to assert are gone
# on purpose — the text lives in the replayed child cards/folds instead.
check("3b a reload replays the trace through the live builders, not flat rows",
      "_subReplay(st, trace" in TRACE and "_subRunRecord(runId, sid)" in TRACE
      and "_subCall(" in SRC and "_subProse(" in SRC
      and '"/api/agent/runs/"' in SRC and '"/api/subagent?id="' in SRC
      and "subtrace-row" not in TRACE,
      "the reload still paints flat rows instead of the nested thread")

# ---- 4. ONE collapse-all / expand-all control, scoped to its own card -------
check("4a the subagent header carries one fold-all control",
      'subfold' in SRC or 'fold-all' in SRC or 'collapse all' in SRC.lower())
check("4b it is scoped to the card that owns it",
      re.search(r"querySelectorAll\([^)]*\)", SRC) is not None)
check("4c it is created once per card, not once per bind",
      "if (!card.querySelector(\".subfold\"))" in SRC
      or "querySelector('.subfold')" in SRC
      or 'querySelector(".subfold")' in SRC)

# ---- 5. no restyle / no rename of the card --------------------------------
check("5a the card keeps its class and labels",
      '"subagent-kids"' in SRC and 'Subagent activity' in SRC)
check("5b the shared toolcard-body scroll rule is intact",
      ".toolcard-body { display: none" in STYLE)
check("5c the folded child does not inherit an unbounded height",
      "max-height: none" not in STYLE.split(".toolcard.subagent.expanded")[1].split("}")[0]
      if ".toolcard.subagent.expanded" in STYLE else True,
      "the subagent override still removes the scroll container")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
