#!/usr/bin/env python3
"""cef6eac277ec — git live tombstones: a stale save cannot resurrect deleted review runs

WHY: the panel's 401 passes kept coming back after Clear-failed / per-pass
delete. The server verbs (`live_clear_failed_runs` / `live_delete_run`) edited
the stored blob correctly, but `live_save` overwrites the WHOLE blob with no
guard: a tab still holding the old in-memory/localStorage stack re-saves it
and the deleted passes resurrect. Fix pinned here: deletions are recorded as
tombstones (`blob["deletedRuns"]`, bounded) and `live_save` filters incoming
runs against the union of stored+incoming tombstones; an explicit clear
(incoming review=None and reviewRuns=[]) tombstones every stored `when`.

Run: python3 tests/acceptance/cef6eac277ec_git_live_tombstones_stale_save_cannot_resurrect_deleted_review_runs.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="sf-tombstones-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import git_analysis as GA  # noqa: E402

TARGET = tempfile.mkdtemp(prefix="sf-tombstones-repo-")

A = {"model": "", "overview": "", "ai_error": "HTTPError: HTTP Error 401: Unauthorized", "when": 1001}
B = {"model": "m", "overview": "ok pass", "ai_error": "", "when": 2002}
C = {"model": "m", "overview": "newer pass", "ai_error": "", "when": 3003}


def blob(runs, review="ok"):
    return {"review": ({"ok": True, "repo": TARGET} if review == "ok" else None),
            "compare": None, "reviewRuns": [dict(r) for r in runs],
            "plan": None, "readPath": "", "reviewView": True,
            "viewed": {}, "excluded": {}, "instr": "keepme", "cmpInstr": "",
            "saved_at": 1}


def whens():
    loaded = GA.live_load(TARGET)
    b = loaded.get("blob") or {}
    return [r.get("when") for r in (b.get("reviewRuns") or [])], b


# Seed: A (failed) + B (ok)
r = GA.live_save(TARGET, blob([A, B]))
check("seed save ok", r.get("ok") is True, r)
w, _ = whens()
check("seed has A,B", w == [1001, 2002], w)

# Clear-failed removes A and tombstones it
r = GA.live_clear_failed_runs(TARGET)
check("clear-failed ok removed 1", r.get("ok") is True and r.get("removed") == 1, r)
w, b = whens()
check("A gone after clear-failed", w == [2002], w)
check("tombstone records A", 1001 in (b.get("deletedRuns") or []), b.get("deletedRuns"))

# Stale save (old tab) with A,B,C: A stays gone, B and C present
r = GA.live_save(TARGET, blob([A, B, C]))
check("stale save ok", r.get("ok") is True, r)
w, b = whens()
check("stale save does not resurrect A", 1001 not in w, w)
check("stale save keeps B and C", w == [2002, 3003], w)
check("other fields unchanged by filtering", b.get("instr") == "keepme", b.get("instr"))

# Delete B, then a stale save carrying B must not resurrect it
r = GA.live_delete_run(TARGET, 2002)
check("delete B ok removed 1", r.get("ok") is True and r.get("removed") == 1, r)
GA.live_save(TARGET, blob([A, B, C]))
w, b = whens()
check("stale save does not resurrect B", w == [3003], w)
check("tombstones bounded list", isinstance(b.get("deletedRuns"), list) and len(b.get("deletedRuns")) <= 128, b.get("deletedRuns"))

# Explicit clear (review=None, runs=[]) tombstones every stored when
r = GA.live_save(TARGET, blob([], review=None))
check("explicit clear save ok", r.get("ok") is True, r)
w, b = whens()
check("explicit clear empties runs", w == [], w)
check("explicit clear tombstones C", 3003 in (b.get("deletedRuns") or []), b.get("deletedRuns"))

# Stale save with the old runs after explicit clear: all stay gone
GA.live_save(TARGET, blob([A, B, C]))
w, _ = whens()
check("stale save after explicit clear resurrects nothing", w == [], w)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
