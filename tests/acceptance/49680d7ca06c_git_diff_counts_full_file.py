#!/usr/bin/env python3
"""49680d7ca06c — a commit diff COUNTS the whole file, then renders a window of it.

Operator (2026-12-05): *"nei Commit il deep Panel sbaglia non corrisponde ai diff
che mi seleziona … mi indicano sulla destra i compiti"* — the graph's commit card
said `+22 -8` for `agent.py` while the deep panel opened the same file and printed
`+0 -0` with "5995 unchanged lines".

Cause: `tools.edits.rows()` truncates at `MAX_ROWS = 6000` and BREAKS out of the
difflib loop there, so a change that sits past line 6000 of a large file never
reaches `repogit._counts()`. `repogit.diff(sha=…)` reads whole blobs (a 550 KB
module), so every commit diff of a big file reported 0/0 and its rows were all
context.

Pins:
  * `edits.rows(a, b, cap=None)` returns EVERY aligned row (the counting view),
    while the default keeps the `MAX_ROWS` cap for the renderers;
  * `repogit._diff_payload` counts on the FULL alignment, so `add`/`del` describe
    the commit even when the change is past the render cap;
  * the payload still stays bounded: the rows it returns are folded and capped,
    never the whole 25k-line file.

Deterministic, no server, no network, no git.
Run: python3 tests/acceptance/49680d7ca06c_git_diff_counts_full_file.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.core import repogit          # noqa: E402
from longrun.tools import edits           # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s  %s" % (name, detail))
        FAILS.append(name)


def _long_file(lines=7000, change_at=6500):
    """Two texts of `lines` rows whose ONLY change sits past the render cap."""
    before = ["line %d: unchanged filler content" % i for i in range(lines)]
    after = list(before)
    after[change_at] = "line %d: THE changed row" % change_at
    after.insert(change_at + 1, "an inserted row")
    return "\n".join(before) + "\n", "\n".join(after) + "\n"


before, after = _long_file()

# 1. the counting view is complete
full = edits.rows(before, after, cap=None)
check("rows(cap=None) keeps every line", len(full) == 7001,
      "got %d rows (expected 7001)" % len(full))
check("rows(cap=None) sees the change",
      any(r["t"] in ("chg", "add", "del") for r in full),
      "no changed row in the full alignment")

# 2. the default stays bounded (the renderers depend on it)
capped = edits.rows(before, after)
check("rows() default stays capped", len(capped) <= edits.MAX_ROWS + 1,
      "got %d rows, cap %d" % (len(capped), edits.MAX_ROWS))

# 3. the payload COUNTS the commit, not the window
pay = repogit._diff_payload("big.py", before, after)
check("payload counts the added row", pay.get("add", 0) == 2,
      "add=%r (expected 2: one inserted + one changed)" % (pay.get("add"),))
check("payload counts the deleted row", pay.get("del", 0) == 1,
      "del=%r (expected 1)" % (pay.get("del"),))
check("payload carries a changed row",
      any(r.get("t") in ("chg", "add", "del") for r in (pay.get("rows") or [])),
      "rows are all context — the change past the cap was dropped")
check("payload rows stay bounded", len(pay.get("rows") or []) <= edits.MAX_ROWS + 2,
      "got %d rows" % len(pay.get("rows") or []))

# 4. a small diff keeps its exact reading (no regression on the normal case)
small_a = "a\nb\nc\n"
small_b = "a\nB\nc\n"
small = repogit._diff_payload("s.py", small_a, small_b)
check("small diff: 1 add / 1 del", (small.get("add"), small.get("del")) == (1, 1),
      "got add=%r del=%r" % (small.get("add"), small.get("del")))

if FAILS:
    print("\n%d FAILED: %s" % (len(FAILS), ", ".join(FAILS)))
    sys.exit(1)
print("\nv1689 OK")
