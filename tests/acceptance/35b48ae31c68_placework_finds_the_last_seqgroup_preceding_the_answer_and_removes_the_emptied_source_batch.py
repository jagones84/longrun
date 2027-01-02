#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (_placeWork finds the last seqgroup preceding the answer and removes the emptied source batch) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""35b48ae31c68 — _placeWork finds the last seqgroup preceding the answer and removes the emptied source batch

Operator screenshot: after a WebUI reload a FINISHED turn carried an EMPTY fold
labelled "1 thought" hanging BELOW the answer and BELOW its "turn took …" footer.

Chain: `renderThink` -> `_logAppend` -> `_seqAppend` opens a NEW `details.seqgroup`
at the END of the turn (below the answer, which is already there). The reload caller
then calls `_placeWork(t, d)`, which MOVES the row above the answer but leaves the
just-created batch BEHIND, empty, with its stale label. Second defect: `_placeWork`
looked only at `kids.lastElementChild`, so when the answer sits last it never saw the
VALID batch above it (its own comment promises the last batch PRECEDING the answer).

Deterministic source guards (no model, no network, no DOM).

Run: python3 tests/acceptance/35b48ae31c68_placework_finds_the_last_seqgroup_preceding_the_answer_and_removes_the_emptied_source_batch.py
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

    A brace-based slice stops at the FIRST nested `}` (inside an `if`) and would
    truncate `_placeWork` before its fallback, making the guard lie.
    """
    i = src.index(header)
    j = src.find("\nfunction ", i + 1)
    return src[i:j if j > 0 else len(src)]


TODOS = _read("webui", "assets", "app", "02-chat-todos.js")
REBUILD = _read("webui", "assets", "app", "10-session-actions.js")

owner = _fn(TODOS, "function _placeWork(el, answer) {")

# --- (a) the target batch is the LAST seqgroup PRECEDING the answer ----------
check("a1 _placeWork no longer trusts kids.lastElementChild alone",
      "kids.lastElementChild" not in owner, owner[:200])
check("a2 it scans the turn's batches for the one preceding the answer",
      "querySelectorAll" in owner and "seqgroup" in owner, owner[:200])
check("a3 it still proves the batch sits above the reply by document position",
      "compareDocumentPosition(answer)" in owner
      and "DOCUMENT_POSITION_FOLLOWING" in owner, owner[:200])
check("a4 with no such batch it still anchors immediately before the reply",
      "insertBefore(el, answer)" in owner, owner[:200])

# --- (b) the emptied SOURCE batch is pruned, a survivor repainted ------------
check("b1 it captures the row's CURRENT batch before moving it",
      "closest(" in owner and "seqgroup" in owner, owner[:200])
check("b2 an emptied source batch is removed from the DOM",
      ".remove()" in owner, owner[:200])
check("b3 a surviving source batch is repainted",
      "_seqPaint(src)" in owner, owner[:200])
check("b4 emptiness is judged on the batch's own .seq-kids children",
      ".seq-kids" in owner, owner[:200])
check("b5 the signature and the export are unchanged",
      "function _placeWork(el, answer) {" in TODOS and "_placeWork," in TODOS)

# --- (c) the reload call site is intact (48e059e150ed / 601920b0e2ef) -------
blk = REBUILD[REBUILD.index("const cot = m.reasoning || tail;"):]
blk = blk[:blk.index("\n      }")]
check("c1 the reload still builds the row with renderThink(cot)",
      "const t = renderThink(cot);" in blk, blk[:200])
check("c2 the reload still falls back through _placeWork to _logAppend",
      "if (t && !_placeWork(t, d)) _logAppend(t);" in blk, blk[:200])

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
