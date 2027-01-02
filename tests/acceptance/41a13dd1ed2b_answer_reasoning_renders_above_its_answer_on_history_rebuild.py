#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (answer reasoning renders above its answer on history rebuild) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""41a13dd1ed2b — answer reasoning renders above its answer on history rebuild

Operator screenshot: a FINISHED turn ended with an orphan "Thought" block rendered
AFTER the final answer and AFTER its "turn took 8m17s" footer — nonsense chronology.
The store and the wire order are correct; the defect is WEBUI RENDER ORDER:

  * the reload (`10-session-actions.js`) painted the answer first, then appended the
    CoT to the turn fold's OWN `.tg-kids` — the SAME container the answer lives in —
    so the Thought landed BELOW the answer (and below the `turnfoot` the answer owns);
  * the live path (`ensureThink`) appended the CoT to `_turnKids()` even when an
    answer element already existed, so a late flush landed after the answer too.

2026-12-14 (second pass): the first fix anchored the CoT before the answer but moved
it OUT of the turn's work batch, which broke the pinned 'one thread style'. Both call
sites now go through ONE placement owner, `_placeWork(el, answer)` (in
`02-chat-todos.js`, beside `_seqAppend`/`_logAppend`): it folds the row into the last
sequential batch WHILE that batch still precedes the reply, and otherwise anchors it
immediately before the reply. Never a plain append — that is what put the Thought
under the answer and its footer.

Deterministic source guards (no model, no network, no DOM).

Run: python3 tests/acceptance/41a13dd1ed2b_answer_reasoning_renders_above_its_answer_on_history_rebuild.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


def _fn(src, header):
    """Slice a function body: from `header` to the next top-level `function `.

    A brace-based slice stopped at the FIRST nested `}` (inside an `if`), which
    truncated `_placeWork` before its fallback and made the guard lie.
    """
    i = src.index(header)
    j = src.find("\nfunction ", i + 1)
    return src[i:j if j > 0 else len(src)]


REBUILD = _read("webui", "assets", "app", "10-session-actions.js")
CARDS = _read("webui", "assets", "app", "04-toolcards.js")
TODOS = _read("webui", "assets", "app", "02-chat-todos.js")

# --- 0: the ONE placement owner exists and guarantees "above the reply" ------
owner = _fn(TODOS, "function _placeWork(el, answer) {")
check("0a the placement owner is exported to both call sites",
      "_placeWork," in TODOS and "export {" in TODOS)
check("0b it only folds into a batch that still PRECEDES the reply",
      "compareDocumentPosition(answer)" in owner
      and "DOCUMENT_POSITION_FOLLOWING" in owner)
check("0c without such a batch it anchors immediately before the reply",
      "answer.parentNode.insertBefore(el, answer)" in owner)

# --- 1: history rebuild uses the owner ---------------------------------------
blk = REBUILD[REBUILD.index("const cot = m.reasoning || tail;"):]
blk = blk[:blk.index("\n      }")]
check("1a rebuild places the CoT through the ONE owner",
      "_placeWork(t, d)" in blk, blk[:160])
check("1b the rebuild never raw-appends the CoT (no fold append after the answer)",
      "appendChild(t)" not in blk, blk[:160])

# --- 2: the live path uses the SAME owner ------------------------------------
ethink = _fn(CARDS, "function ensureThink() {")
check("2a ensureThink places the CoT through the ONE owner",
      "_placeWork(d, curAns)" in ethink, ethink[:160])
check("2b ensureThink never raw-appends the CoT (a late Thought cannot land after "
      "the answer)",
      "appendChild(d)" not in ethink, ethink[:160])

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
