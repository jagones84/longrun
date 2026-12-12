#!/usr/bin/env python3
"""7e80eb830b06 — an ambiguous short diff path returns an error, never a +0 −0 diff.

MEASURED (operator, 2026-12-13): the transcript card passed the model's SHORT path
(`src/longrun/agent/agent.py`) while the journal keys entries by the RESOLVED
(absolute) path. When several journal paths share that suffix the resolution is
ambiguous — answering with ONE of them (or a context-only zero diff) is a second
truth. The contract `diff()` must honour: exact match first; else a tail match
ONLY when UNIQUE; else an explicit error, never a fabricated zero-change diff.

Deterministic, offline: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/7e80eb830b06_an_ambiguous_short_diff_path_returns_an_error_never_a_zero_change.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v-lot-diff-b-")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.makedirs(os.environ["LONGRUN_EDITS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import edits          # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


KEY = "lot-b"
edits.clear(KEY)
# Two journal paths that SHARE the suffix `src/longrun/agent/agent.py` (two worktrees).
edits.record(KEY, "/wrk/a/src/longrun/agent/agent.py", "x\n", "y\n", "modified")
edits.record(KEY, "/wrk/b/src/longrun/agent/agent.py", "x\n", "y\n", "modified")

amb = edits.diff(KEY, "src/longrun/agent/agent.py")
check("B1 a suffix matching TWO journal paths is an error",
      bool(amb.get("error")) and "ambiguous" in str(amb.get("error")).lower(), amb)
check("B2 and it is NOT a zero-change diff (no rows, no add/del numbers)",
      not amb.get("rows") and "add" not in amb and "del" not in amb, amb)

none = edits.diff(KEY, "src/longrun/other/thing.py")
check("B3 a path matching NOTHING is an explicit error",
      bool(none.get("error")) and "no edits recorded" in str(none.get("error")), none)
check("B4 never a fabricated zero-change diff for an unmatched path",
      not none.get("rows") and "add" not in none, none)

# A basename-only request must not silently pick one of the two either.
base = edits.diff(KEY, "agent.py")
check("B5 a basename-only request does not select an entry",
      bool(base.get("error")) and "ambiguous" not in str(base.get("error")).lower(), base)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
