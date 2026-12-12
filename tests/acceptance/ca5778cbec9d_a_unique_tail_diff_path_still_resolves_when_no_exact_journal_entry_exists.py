#!/usr/bin/env python3
"""ca5778cbec9d — a UNIQUE tail diff path still resolves when no exact entry exists.

The resolution `diff()` must honour: EXACT journal-path match first; else a
tail/`endswith` match ONLY when it is unique; else an error. This pins the
middle rule — a caller that intentionally passes a display/relative path still
works when exactly ONE journal entry ends with that suffix (and the Win/`\\`
separators normalize). The whole-file and the per-edit (`ts`) readings both.

Deterministic, offline: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/ca5778cbec9d_a_unique_tail_diff_path_still_resolves_when_no_exact_journal_entry_exists.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v-lot-diff-d-")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.makedirs(os.environ["LONGRUN_EDITS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import edits          # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


KEY = "lot-d"
edits.clear(KEY)
ABS = "/only/wt/src/longrun/agent/agent.py"
r = edits.record(KEY, ABS, "a\n", "a\nb\n", "modified")   # +1 −0

# no exact entry for the short path, and exactly ONE candidate.
uniq = edits.diff(KEY, "src/longrun/agent/agent.py")
check("D1 a UNIQUE tail match resolves the recorded file",
      not uniq.get("error") and (uniq.get("add") or 0) == 1, uniq)
check("D2 it is the whole-file reading (not scope=edit)",
      uniq.get("edits") == 1, uniq.get("edits"))

per = edits.diff(KEY, "src/longrun/agent/agent.py", at=r["ts"])
check("D3 the per-edit (ts) reading resolves the unique tail too",
      not per.get("error") and per.get("scope") == "edit", per)

# Windows separators normalize to the same suffix (one entry -> still unique).
edits.clear(KEY)
edits.record(KEY, r"C:\wrk\src\longrun\agent\agent.py", "a\n", "a\nb\n", "modified")
win = edits.diff(KEY, "src/longrun/agent/agent.py")
check("D4 a Windows path normalizes and the unique tail still resolves",
      not win.get("error") and (win.get("add") or 0) == 1, win)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
