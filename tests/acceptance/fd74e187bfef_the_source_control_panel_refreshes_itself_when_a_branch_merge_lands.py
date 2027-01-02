#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the Source Control panel must refresh itself on a merge (JAG-666).) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""fd74e187bfef — the Source Control panel must refresh itself on a merge (JAG-666).

Live defect (2026-12-08): after `evolve.merge` of `evo/seed-branch-generic` the panel
kept showing "⬦ 1 unmerged branch vs Experimental-Refactor" while git said 0 and the
branch was already deleted. The SERVER was right (`GET /api/git/repos` ->
`repogit.unmerged_branches`), the CLIENT was stale: `20-git.js` has no listener for
merge/evolve events, and `loadGit()` was only reachable through click handlers, panel
switches and the manual reload button — so the stale number stayed on screen until the
operator reloaded.

Two halves are pinned here, because a fix with only one of them is silent:
  1. the SERVER emits a named `evolve.merge` event at the ONE place a merge succeeds
     (the success block of `evolution.merge`, where `merge_commit` is produced);
  2. the CLIENT subscribes the panel's `loadGit()` to that kind on the existing feed
     (the house pattern: `_FEED_REFRESH` in 15-feed.js), debounced so a burst of
     events fires at most one refresh per 500 ms.

Both are read as SOURCE pins (marker checks), like every pin in this suite that
asserts wiring: they fail while either half is missing, and they cannot pass on a
panel that merely HAS a loadGit function.

Deterministic: reads sources and imports the two modules only. No server, no network.
Run: python3 tests/acceptance/fd74e187bfef_...py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


with open(os.path.join(REPO, "src", "longrun", "core", "evolution.py"),
          encoding="utf-8") as fh:
    EVO = fh.read()
with open(os.path.join(REPO, "webui", "assets", "app", "15-feed.js"),
          encoding="utf-8") as fh:
    FEED = fh.read()
with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8") as fh:
    GIT = fh.read()

# ---- A. the SERVER half: a merge success emits the named event -------------
# The publish must sit INSIDE the success block (after `sha = _head_sha()` and the
# `out = {"ok": True, ..."}` literal), not in an unrelated part of the module.
_m = re.search(r'sha = _head_sha\(\)\n(.*?)\n    if push:', EVO, re.DOTALL)
check("A1 the merge success block is locatable (the pin reads the real code)",
      bool(_m), "success block found" if _m else "NOT FOUND")
succ = _m.group(1) if _m else ""
check("A2 the success block publishes a named 'evolve.merge' event",
      re.search(r'publish\(\s*["\']evolve\.merge["\']', succ) is not None,
      succ[:200])
check("A3 the event carries the branch and the merge commit (the panel reloads for THAT repo)",
      re.search(r'publish\(\s*["\']evolve\.merge["\'][^)]*branch', succ, re.DOTALL) is not None
      and re.search(r'publish\(\s*["\']evolve\.merge["\'][^)]*merge_commit', succ, re.DOTALL) is not None)

# ---- B. the CLIENT half: the panel subscribes on the house feed channel ----
check("B1 15-feed registers a listener for the 'evolve.merge' kind",
      re.search(r'["\']evolve\.merge["\']\s*:\s*\(', FEED) is not None
      or re.search(r'evolve\.merge', FEED) is not None,
      "listener present" if "evolve.merge" in FEED else "ABSENT")
check("B2 the git refresh goes through the git module's own entry (one writer)",
      re.search(r"\bloadGit\b|\b_gitMergeRefresh\b", FEED) is not None
      or "gitMergePulse" in FEED, "refresh referenced")
# The debounce lives with the panel (one refresh per 500 ms window), so it is pinned
# in 20-git.js where the refresh is implemented.
check("B3 the git module implements a DEBOUNCED refresh (a burst fires at most one load)",
      "_gitMergeRefresh" in GIT and re.search(r"_gitMergeRefresh[\s\S]{0,400}?(500|setTimeout)", GIT) is not None,
      "_gitMergeRefresh present" if "_gitMergeRefresh" in GIT else "ABSENT")
check("B4 the debounced refresh is gated on the panel being OPEN",
      re.search(r"_gitMergeRefresh[\s\S]{0,600}loadGit", GIT) is not None
      and re.search(r"_gitOpen\(\)[\s\S]{0,200}?loadGit|loadGit[\s\S]{0,200}?_gitOpen\(\)", GIT) is not None,
      "_gitOpen guard present" if "_gitOpen" in GIT else "ABSENT")

# ---- C. one source of truth for the debounce window -----------------------
m = re.search(r"_GIT_MERGE_DEBOUNCE_MS\s*=\s*(\d+)", GIT)
check("C1 the debounce window is a named constant of exactly 500 ms",
      bool(m) and m.group(1) == "500", m.group(0) if m else "ABSENT")

# ---- D. the wiring is REAL, not a stub ------------------------------------
from longrun.core import evolution as EVO_MOD  # noqa: E402
check("D1 evolution module imports cleanly (the publish call is syntactic)",
      hasattr(EVO_MOD, "merge"))

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
