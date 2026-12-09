#!/usr/bin/env python3
"""b02ce715d8bc — project kebab + locked new-session + shared group sort.

WHY (operator 2026-12-10, three reports in one batch):
  1. Project headers get their own right-side dot menu (TRAE parity): "New session
     agent" opens the ONE new-session dialog with the folder preset AND locked to
     that project's workspace — no second dialog. The No-project bucket opens the
     same dialog unlocked.
  2. The repeated workspaces are two checkouts sharing a folder title
     (MyRepos/jevarium + Repositories/jevarium) — still two buckets, the name
     qualifies with the parent only on collision (pinned by f8c00affa37e).
  3. The row filter never reordered teams/projects. A second button beside it
     opens the SAME shared panel, whose new groups row orders the headers —
     rail teams, rail projects and the deck's team headers, all through
     FilterSort.groupCmp, no second spec.

Run: python3 tests/acceptance/b02ce715d8bc_project_kebab_menu_with_workspace_locked_new_session_agent_and_shared_upper_level_group_sort.py
"""
import io
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


SESS = _read("webui/assets/app/09-sessions.js")
ACT = _read("webui/assets/app/10-session-actions.js")
FS = _read("webui/assets/filtersort.js")
INDEX = _read("webui/index.html")
BOOT = _read("webui/assets/app/23-layout-boot.js")
DECKHTML = _read("src/longrun/orbit/web/orbit.html")
AGENTS = _read("webui/assets/orbit/03-agents.js")
APP = _read("webui/assets/orbit/09-app.js")

# 1. the project kebab: same popover shape, project actions only.
check("project headers carry a kebab like team headers",
      'aria-label="project actions"' in SESS
      and 'title="project actions' in SESS
      and 'aria-label="no-project actions"' in SESS)
check("one project menu, same popover engine as teams",
      "function openProjMenu(head, g, ev)" in SESS
      and "openProjMenu(head, g)" in SESS
      and "sess-menu" in SESS)
check("menu offers new session agent + copy workspace path",
      "newsess" in SESS and "New session agent" in SESS
      and "Copy workspace path" in SESS)
check("right-click opens the same menu",
      "openProjMenu(head, g, e)" in SESS)
check("menu exported for reuse",
      "openProjMenu" in SESS.split("// M3: module exports")[1])

# 1b. workspace-locked creation reuses the one dialog, no second copy.
check("one dialog entry point takes the project workspace",
      "async function newSessionIn(ws)" in ACT
      and "await newSession()" in ACT)
check("the folder is preset AND locked",
      "_nsLockWs" in ACT
      and "inp.disabled = true" in ACT)
check("closing unlocks the dialog for plain sessions",
      "closeNewSess" in ACT and "_nsLockWs = null" in ACT
      and "inp.disabled = false" in ACT)
check("creation still flows through the one create path",
      ACT.count("createNewSession") >= 1
      and 'createSession($("nsTitle").value, $("nsWs").value)' in ACT)
check("rail menu calls the locked entry, No-project the plain one",
      "newSessionIn(ws)" in SESS and "newSession()" in SESS)

# 2. repeated workspaces: collision qualification (behaviour pinned before).
check("collision qualifies with the parent, never merges buckets",
      "function _projDisplay(key, keys)" in SESS
      and 'parent + "/" + base' in SESS)

# 3. shared upper-level sort: spec + comparator live once.
check("module owns GROUP_SORTS with name/recent/count/manual",
      "GROUP_SORTS" in FS
      and all(x in FS for x in ('"manual"', '"name"', '"recent"', '"count"')))
check("module exports the one header comparator",
      "groupCmp: groupCmp" in FS and "function groupCmp(key, dir)" in FS)
check("second buttons open the same panel on both surfaces",
      'id="railGroupBtn"' in INDEX and 'button2: $("railGroupBtn")' in BOOT
      and 'id="agGroupBtn"' in DECKHTML and 'button2: $("agGroupBtn")' in APP)
check("rail reads the shared group state for both views",
      "fs.gsort" in SESS and "fs.gdir" in SESS
      and "FilterSort.groupCmp(" in SESS)
check("deck reads the same shared group state",
      "this.agents.gsort = st.gsort" in APP
      and "this.gsort" in AGENTS and "_gmetric" in AGENTS
      and "FilterSort.groupCmp(" in AGENTS)
check("header drops switch the shared group key to manual on both pages",
      '_sessFs.setSilent({ gsort: "manual" })' in SESS
      and "onManualGroupOrder" in AGENTS and "onManualGroupOrder" in APP)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
