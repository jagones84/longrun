#!/usr/bin/env python3
"""41a13dd1ed2b — answer reasoning renders above its answer on history rebuild

Operator screenshot: a FINISHED turn ended with an orphan "Thought" block rendered
AFTER the final answer and AFTER its "turn took 8m17s" footer — nonsense chronology.
The store and the wire order are correct; the defect is WEBUI RENDER ORDER:

  * the reload (`10-session-actions.js`) painted the answer first, then appended the
    CoT to the turn fold's OWN `.tg-kids` — the SAME container the answer lives in —
    so the Thought landed BELOW the answer (and below the `turnfoot` the answer owns);
  * the live path (`ensureThink`) appended the CoT to `_turnKids()` even when an
    answer element already existed, so a late flush landed after the answer too.

This pin holds the contract: the CoT placement anchors BEFORE the answer element, and
that anchor runs before (never behind) any turn-fold append.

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
    """Slice a C-style function body: from `header` to its own unindented `}`."""
    lines = src[src.index(header):].splitlines()
    out = []
    for i, ln in enumerate(lines):
        out.append(ln)
        if i > 0 and ln.strip() == "}":
            break
    return "\n".join(out)


REBUILD = _read("webui", "assets", "app", "10-session-actions.js")
CARDS = _read("webui", "assets", "app", "04-toolcards.js")

# --- 1: history rebuild anchors the CoT before its answer --------------------
blk = REBUILD[REBUILD.index("const cot = m.reasoning || tail;"):]
blk = blk[:blk.index("\n      }")]
check("1a rebuild anchors the CoT before the answer element",
      "d.parentNode.insertBefore(t, d)" in blk)
_anchor = blk.find("insertBefore(t, d)")
_append = blk.find("appendChild(t)")
check("1b the anchor runs before any turn-fold append (the fold can no longer "
      "place the Thought after the answer)",
      _anchor != -1 and (_append == -1 or _anchor < _append),
      "anchor=%s append=%s" % (_anchor, _append))

# --- 2: the live path anchors before an already-placed answer ----------------
ethink = _fn(CARDS, "function ensureThink() {")
check("2a ensureThink anchors the CoT before an existing answer element",
      "curAns.parentNode.insertBefore(d, curAns)" in ethink)
_la = ethink.find("insertBefore(d, curAns)")
_ft = ethink.find("appendChild(d)")
check("2b the anchor runs before the fold append (a late Thought never lands "
      "after the answer)",
      _la != -1 and (_ft == -1 or _la < _ft),
      "anchor=%s append=%s" % (_la, _ft))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
