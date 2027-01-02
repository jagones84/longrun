#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (WebUI: commit click/menu, new-session placement, new-team hotload.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""WebUI: commit click/menu, new-session placement, new-team hotload.

1) A commit click must NOT auto-expand the review findings or jump the view;
   right-click on a commit opens the backend actions menu (Review, View
   findings, Copy id, Tag, Branch, Fork, Cherry-pick, Revert, Reset, Clear).
2) A brand-new session must not sink to the bottom of No team (unranked rows
   are ordered by the sort fallback, not +Infinity), and its group is revealed.
3) A brand-new (empty) team must render its header in the Sessions rail after
   teams.updated hotloads it (loadSessions + loadAgents), no restart needed.

Deterministic: static source contract, no server, no model, no network.
Run: python3 tests/acceptance/webui_commit_sessions_teams_hotload.py
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()

GIT = _read("webui", "assets", "app", "20-git.js")
SESS = _read("webui", "assets", "app", "09-sessions.js")
ACT = _read("webui", "assets", "app", "10-session-actions.js")
DRAG = _read("webui", "assets", "dragsort.js")
FEED = _read("webui", "assets", "app", "15-feed.js")

results = []
def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))

# --- 1: commit click/menu ---
check("1a review commit not auto-open", 'class="gitrv-commit" open' not in GIT)
check("1b findings not auto-open", 'class="gitrv-findings"' in GIT and 'gitrv-findings" open' not in GIT and 'gitrv-findings" + (vis.length' not in GIT)
check("1c render preserves scroll/view", "_gitScroller" in GIT and "_gitAnchorSha" in GIT and "scrollIntoView" in GIT)
check("1d right-click opens menu first (stopPropagation, deferred render)",
      "ev.stopPropagation()" in GIT and "setTimeout(() => { _gitRender(); openMenu(); }, 0)" in GIT)
check("1e menu reuses existing backend actions",
      all(s in GIT for s in ["gitReviewSelection", "gitCopySelection", "gitCreateTag",
                             "gitCreateBranchAt", "gitForkBranch", "gitCherryPick",
                             "gitRevert", "gitResetMenu", "_gitMselClear"]))
check("1f menu offers View findings without auto-expand on click",
      "View findings" in GIT)
check("1g right-click repaints the selection once, deferred past the menu",
      "const _wasSel = _gitMselHas(sha);" in GIT
      and "if (!_wasSel) { setTimeout(() => { _gitRender(); openMenu(); }, 0); }" in GIT
      and "else openMenu();" in GIT)
check("1h an already-selected commit does not re-render under the open menu",
      "if (!_wasSel)" in GIT and "if (!_gitMselHas(sha)) { _gitRender(); setTimeout(openMenu, 0); }" not in GIT)

# --- 2: new session placement ---
check("2a unranked rows ordered by fallback, not +Infinity",
      "aKnown" in DRAG and "Number.POSITIVE_INFINITY" not in DRAG)
check("2b new session reveals its group",
      "_setForceExpandActive(true)" in ACT and "_setForceExpandActive" in ACT.split("09-sessions.js")[0] if "09-sessions.js" in ACT else "_setForceExpandActive" in ACT)

# --- 3: new team hotload ---
check("3a empty teams always render their header",
      "groups.push({ key: t.id" in SESS and "if (ss.length || t.id === teamScope) groups.push" not in SESS)
check("3b teams.updated hotloads rail without restart",
      '"teams.updated": () => { loadSessions(); loadAgents(); }' in FEED)
check("3c fresh team opens once on hotload",
      "_fresh" in SESS and "_setOpenGroups(open)" in SESS)

print("---")
ok = sum(results)
print("\nwebui_commit_sessions_teams_hotload: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
