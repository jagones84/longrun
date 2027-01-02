#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (post-merge restart+diagnose is a mechanical gate, not prose.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""c86993ebed71 — post-merge restart+diagnose is a mechanical gate, not prose.

WHY (operator 2026-12-27 20:50): "Why i see upper right issue in diagnostic?
Means clear that restart plus diagnose shall be done mandatory after changes?"
The gitevolve skill already says merge -> restart -> diagnostics 0, yet nothing
mechanically forced it: a SELF merge could land, the running build stay old,
and only the mtime-based `service.stale` (which a same-build restart or a
fresh checkout can miss) stood between the operator and a forgotten restart.

Gate pinned here (smallest mechanism, reusing the ONE restart owner):
  A  `evolution.merge` of a SELF source change records a durable pending
     obligation (`post_merge.record_pending`) before returning success.
  B  `diagnostics.service_freshness_issues` surfaces that obligation as
     `service.stale` (the code the existing watcher remediates) until the
     running process's start is at/after the merge.
  C  The obligation clears ONLY when the process start reaches the merge
     time (i.e. after a restart onto the merged build) — a diagnose read
     alone never clears it, and a cleared obligation stays cleared.
  D  No second restart path: the stale watcher remains the only scheduler.

Run: python3 tests/acceptance/c86993ebed71_*.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import diagnostics as D  # noqa: E402
from longrun.core import evolution as E  # noqa: E402

_TMP = tempfile.mkdtemp(prefix="postmerge-gate-")
_NOW = time.time()

# ---- A) merge records the obligation (source gate) ---------------------------
_SRC = open(os.path.join(REPO, "src", "longrun", "core", "evolution.py"),
            encoding="utf-8").read()
_merge = _SRC.split("def merge(", 1)[1].split("\ndef ", 1)[0]
check("A1 merge() records the pending post-merge obligation on success",
      "record_pending" in _merge and "self_target()" in _merge)
check("A2 the obligation rides the merge result (declared, never assumed)",
      '"post_merge"' in _merge or "'post_merge'" in _merge)

# ---- B) the obligation surfaces as service.stale ------------------------------
try:
    from longrun.core import post_merge as PM  # noqa: E402
except ImportError:
    PM = None
check("B0 post_merge module exists with record/pending/clear",
      PM is not None and hasattr(PM, "record_pending"))
if PM is None:
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

PM.record_pending("postmerge-gate-20261227", "abc123def456", now=_NOW, data_dir=_TMP)
check("B1 record_pending persists the obligation",
      PM.pending(data_dir=_TMP) is not None
      and PM.pending(data_dir=_TMP).get("name") == "postmerge-gate-20261227")
iss = D.service_freshness_issues(repo_root=_TMP, started=_NOW - 10, data_dir=_TMP)
stale = [i for i in iss if i.get("code") == "service.stale"]
check("B2 pending obligation surfaces as service.stale naming the experiment",
      len(stale) == 1 and "postmerge-gate-20261227" in stale[0].get("message", ""), iss)

# ---- C) cleared only by a restart at/after the merge --------------------------
iss2 = D.service_freshness_issues(repo_root=_TMP, started=_NOW + 10, data_dir=_TMP)
check("C1 a process started after the merge no longer reports the obligation",
      all(i.get("code") != "service.stale" for i in iss2), iss2)
PM.clear_pending(data_dir=_TMP)
iss3 = D.service_freshness_issues(repo_root=_TMP, started=_NOW - 10, data_dir=_TMP)
check("C2 after clear_pending the obligation stays cleared (diagnose read-back)",
      PM.pending(data_dir=_TMP) is None
      and all(i.get("code") != "service.stale" for i in iss3), iss3)

# ---- D) one restart owner only -------------------------------------------------
_SR = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics_remediation.py"),
           encoding="utf-8").read()
check("D1 stale watcher remains the sole restart scheduler (no second path)",
      "schedule_restart" in _SR and "service.stale" in _SR
      and "_restart.schedule_restart" in _SR)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
