#!/usr/bin/env python3
"""d2cef1db3512 - the Jobs board lists every job the API returns, and its count matches.

WHY (operator, phone screenshot 2026-12-31): the Jobs header counted jobs while the
board read EMPTY. Two independent causes, both proven live:

1  SCOPE. `_refreshOnce` built `fJobs` from `designated.filter(inTeam)` ids, so with NO
   team chosen every job carrying `agents: []` (24 of 90 live) or naming a
   non-designated agent (2 more) was dropped from the list AND from the header count -
   the panel read 64 against the API's 90. The team filter must apply ONLY to a real
   team choice; "ALL"/unset shows exactly what `GET /api/jobs` returned.
2  WIDTH. `.jobboard` was `flex:0 0 176px; overflow-x:auto`: at 390px the 7 columns
   (1296px of content) put only the two EMPTY ones (created, blocked) on screen, so the
   64 jobs sat off-screen and the panel looked empty. The columns now wrap and share
   the panel width.

Run: python3 tests/acceptance/d2cef1db3512_the_jobs_board_lists_every_job_get_api_jobs_returns_and_its_count_reconciles_for_the_same_scope.py
"""
import io
import json
import os
import re
import shutil
import subprocess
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


APP = _read("webui/assets/orbit/09-app.js")
JOBS = _read("webui/assets/orbit/06-jobs.js")
CSS = _read("webui/assets/orbit/orbit.css")

# --- A. the team filter no longer drops jobs unless a REAL team is chosen -----
check("A1 the filter is gated on a real team choice",
      'const teamScope = team && team !== "ALL";' in APP)
check("A2 the old unconditional agent-id filter is gone",
      '.filter(j => (j.agents || []).some(x => ids.has(x)))} : null;' not in APP)

# the deck's own two lines, run for real
_i = APP.find("const teamScope =")
_j = APP.find("const fRoutines", _i)
check("A3 the filter snippet is extractable", _i >= 0 and _j > _i)
SNIPPET = APP[_i:_j] if (_i >= 0 and _j > _i) else ""

if shutil.which("node") and SNIPPET:
    NODE = (
        "const jobs = JSON.parse(process.argv[1]);\n"
        "const ids = new Set(['A1']);\n"
        "const team = process.argv[2];\n"
        + SNIPPET +
        "\nprocess.stdout.write(String(fJobs ? fJobs.jobs.length : -1));\n"
    )

    def kept(all_jobs, team):
        p = subprocess.run(["node", "-e", NODE, json.dumps({"jobs": all_jobs}), team],
                           capture_output=True, text=True, timeout=20)
        return (None, p.stderr) if p.returncode != 0 else (int(p.stdout), "")

    payload = [
        {"id": "J1", "status": "done", "agents": ["A1"]},
        {"id": "J2", "status": "done", "agents": []},
        {"id": "J3", "status": "partial", "agents": ["A9"]},
        {"id": "J4", "status": "running", "agents": ["A1"]},
    ]
    n, err = kept(payload, "ALL")
    check("B1 with NO team chosen every API job survives (was: only the designated ones)",
          n == 4, "%s %s" % (n, err))
    n, err = kept(payload, "T1")
    check("B2 a REAL team choice still scopes to that team's agents",
          n == 2, "%s %s" % (n, err))
else:
    check("B0 node ran the deck's filter", False, "node or snippet missing")

# --- C. the header count and the rows read the SAME array --------------------
check("C1 the count is computed from the rendered rows (one scope, one number)",
      'this.jobs = this.allJobs.filter(j => this._inScope(j) && this._matchFilter(j));' in JOBS
      and '$("jobsCount").textContent = this._countText(this.jobs);' in JOBS)
check("C2 the board groups that same array",
      "this.jobs.forEach(j => {" in JOBS and "_boardHtml()" in JOBS)

# --- D. the board is reachable at every width -------------------------------
board = re.search(r"\n  \.jobboard\{([^}]*)\}", CSS)
check("D1 the board wraps instead of hiding columns off-screen",
      board is not None and "flex-wrap:wrap" in board.group(1)
      and "overflow-x:visible" in board.group(1),
      board.group(1) if board else "rule not found")
col = re.search(r"\n  \.jobboard \.jcol\{([^}]*)\}", CSS)
check("D2 a column shrinks to share the panel and never pins 176px",
      col is not None and "flex:1 1 176px" in col.group(1)
      and "min-width:176px" not in col.group(1),
      col.group(1) if col else "rule not found")
check("D3 every status still has its own column (the lanes were not dropped)",
      '["created", "blocked", "queued", "running", "partial", "done", "error"]' in JOBS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
