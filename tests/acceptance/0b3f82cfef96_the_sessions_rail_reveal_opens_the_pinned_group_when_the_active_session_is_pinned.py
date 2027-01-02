#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the sessions rail reveal opens the PINNED group when the active session is pinned) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""0b3f82cfef96 — the sessions rail reveal opens the PINNED group when the active session is pinned

WHY: the operator (2026-12-13): *"the pinned sessions in lh panel dind auto expand on
selection … for example from the run menu"*. A session is DRAWN under the FIRST group that
claims it (Pinned -> No team -> team/project), so a PINNED session lives under `__pinned__`,
NOT under its team/project. `revealActiveSession()` (and `selectSession`) force the active
session's group open through `_forceExpandActive`, but the render opened only the TEAM (or
PROJECT) key — the `__pinned__` group stayed collapsed, so the revealed row was invisible.

Contract (static, on the shipped rail source):
  A  BOTH rail views (teams + projects) push `__pinned__` for a pinned active session — one
     reveal per view, so the grid is right in either group-by mode;
  B  the push is GUARDED by `!scoped` — a scoped rail draws no cross-team Pinned bucket, so
     opening it would be a key the operator asked to hide;
  C  the Pinned bucket IS keyed `__pinned__` and is drawn only when not scoped (the group A
     opens is the one that exists);
  D  the reveal path reuses `_forceExpandActive` + a FULL render (`loadSessions`), which is
     where A/B take effect.

Run: python3 tests/acceptance/0b3f82cfef96_the_sessions_rail_reveal_opens_the_pinned_group_when_the_active_session_is_pinned.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SESS = open(os.path.join(REPO, "webui", "assets", "app", "09-sessions.js"),
            encoding="utf-8").read()
BOOT = open(os.path.join(REPO, "webui", "assets", "app", "23-layout-boot.js"),
            encoding="utf-8").read()

# The ONE line the fix adds, identical in the teams and the projects view.
_LINE = 'if (!scoped && isPinned(sessionId)) actGroups.push("__pinned__");'

check("A both rail views (teams + projects) reveal the Pinned group for a pinned active session",
      SESS.count(_LINE) == 2, SESS.count(_LINE))
check("B the reveal is guarded by `!scoped` (no cross-team Pinned bucket under a scope)",
      _LINE.startswith("if (!scoped"), _LINE)
check("C the Pinned bucket is keyed `__pinned__` and drawn only when not scoped",
      'key: "__pinned__"' in SESS and "if (!scoped && pinGroup.length)" in SESS, "")
check("D revealActiveSession reuses `_forceExpandActive` + a full render (`loadSessions`)",
      "_setForceExpandActive(true)" in BOOT and "loadSessions()" in BOOT
      and "if (_forceExpandActive && sessionId)" in SESS, "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
