#!/usr/bin/env python3
"""f8c00affa37e — sessions rail groups by PROJECT (workspace), TRAE parity.

WHY (operator 2026-12-10): the LH sessions panel grouped only by team. A new
teams/projects switch groups the SAME sessions by workspace instead: every
workspace is one bucket named by its FOLDER TITLE (never the full path),
sessions without a workspace land in "No project". Projects look, drag and sort
exactly like teams — one grouping control, one filter/sort panel, no second rail.

Run: python3 tests/acceptance/f8c00affa37e_sessions_rail_groups_by_project_workspace_with_folder_title_drag_sort_and_shared_filter.py
"""
import io
import os
import re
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


INDEX = _read("webui/index.html")
APP_CSS = _read("webui/assets/app.css")
SESS = _read("webui/assets/app/09-sessions.js")
BOOT = _read("webui/assets/app/23-layout-boot.js")

# 1. the switch exists in the rail toolbar, teams first (current default).
check("teams/projects switch lives in the rail toolbar",
      'id="railViewTeams"' in INDEX and 'id="railViewProjects"' in INDEX
      and 'aria-label="group sessions by"' in INDEX)
check("teams is the pressed default",
      re.search(r'id="railViewTeams"[^>]*aria-pressed="true"', INDEX) is not None)
check("switch has its own compact ghost styling",
      "aside .rail-tools .seg" in APP_CSS and ".seg-b[aria-pressed" in APP_CSS)

# 2. project identity: workspace path key, folder-title name, no-workspace bucket.
check("project key wraps the workspace path",
      'function _projKeyOf(s)' in SESS and '"p:" +' in SESS
      and '"__noproj__"' in SESS)
check("project name is the folder title, never the full path",
      'function _projNameOf(key)' in SESS
      and 'split(/[\\\\/]+/)' in SESS)
check("view choice persists in this browser",
      '_sessGroupBy' in SESS and '"lr.sessGroupBy"' in SESS
      and '_setSessGroupBy' in SESS)
check("switch paints its pressed state on every render",
      '_paintSessView()' in SESS)

# 2b. two checkouts sharing a folder title stay two buckets (measured live:
#     MyRepos/jevarium + Repositories/jevarium). The name stays the folder
#     title, parent-qualified only on collision; the full path rides the tooltip.
check("shared folder titles qualify with the parent",
      'function _projDisplay(key, keys)' in SESS
      and 'parent + "/" + base' in SESS)
check("headers and funnel use the qualified name",
      '_pname' in SESS and '_pdn' in BOOT
      and '_projDisplay' in BOOT)
check("full workspace path rides in the header tooltip",
      'g.proj.slice(2)' in SESS)

# 3. project headers are team headers: same .sgroup anatomy, same chev/gsym/gname
#    count line, same no-duplicate first claim, No project below Pinned like teams.
check("project headers use the same .sgroup anatomy as teams",
      'sec.dataset.projOrderId' in SESS
      and '<span class="chev">' in SESS and '<span class="gsym">' in SESS
      and '<span class="gname">' in SESS and '<span class="gcount">' in SESS)
check("Pinned bucket and first-claim rule shared with teams",
      'key: "__pinned__"' in SESS and '_drawn' in SESS
      and 'name: "No project"' in SESS)
check("no team bulk menu on project headers",
      'g.proj' in SESS and 'openTeamMenu' in SESS
      # 1 definition + 2 call sites, both in the TEAMS branch (click + right-click)
      and SESS.count('openTeamMenu(head, g') == 3)

# 4. grabbable + sortable: project headers and in-project sessions drag on the
#    same engine with a browser store (the server store knows teams only).
check("project headers drag on the shared engine",
      '"project"' in SESS and 'projOrderId' in SESS
      and 'lr.projOrder' in SESS)
check("in-project session order persists per project in the browser",
      'lr.projSessOrder' in SESS and '_projSessionOrderBase' in SESS)
check("a drag still switches the shared sort to manual",
      SESS.count('setSilent({ sort: "manual" })') >= 2)

# 5. ONE filter/sort truth: the funnel scopes projects through the same slot,
#    and the shared sort keys reach project rows (team key = folder title).
check("funnel lists projects in project view",
      'ALL projects' in BOOT and 'No project' in BOOT
      and '_projNameOf' in BOOT)
check("scope reads the shared slot in both views",
      '_scopeIsNoProj' in SESS and 'inScope' in SESS
      and 'groupBy === "projects"' in SESS)
check("team sort key orders by folder title in project view",
      '_firstProj' in SESS)
check("active session reveals its project group like its team group",
      '_forceExpandActive' in SESS
      and '_projKeyOf(me)' in SESS)
check("empty state names the project scope",
      '_projNameOf(teamScope)' in SESS)

# 6. no second backend: project order never touches /api/sidebar/order.
check("project drag never calls the server order api",
      SESS.count('api("GET", "/api/sidebar/order")') == 1
      and SESS.count('api("PATCH", "/api/sidebar/order"') == 1)
check("team view untouched by default (flat + teams branches intact)",
      'No teams configured' in SESS and 'name: "No team"' in SESS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
