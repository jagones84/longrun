#!/usr/bin/env python3
"""ca077df34fa0 — the converging lane at a merge keeps the hue it had ABOVE.

Operator (2026-12-07, live graph): *"see image graph problem not solved … still
error"*, after the ordered-palette fix. Measured on the running WebUI (CDP, the
main Sources panel): at a merge row the column that a branch CONVERGES FROM was
repainted in the colour of the branch that reused its freed slot in the SAME
row — column 1 read `gl-1` in the row above, `gl-3` at the merge and below.

Root cause: `_gitLanes` frees the converging column (`incoming`) and a parent
curve may CLAIM that freed slot LOWER in the same row, whose birth overwrites
`hues[j]`; the renderer read the live `col(j)` for the incoming path, so the
branch changed colour exactly where it met the trunk.

THE FIX: `_gitLanes` freezes the PRE-rebirth hue of every converging lane
(`row.inHues`), and `_gitGraphRow` / `_gitGraphDayRow` draw the incoming line
with it.

  A  `_gitLanes` records `inHues[j]` at the moment it frees the column.
  B  both renderers read `row.inHues` for `row.incoming` (static).
  C  EXECUTED: a merge whose freed column is reused in the same row has
     `inHues[j]` equal to the hue that column carried in the PREVIOUS row, and
     DIFFERENT from the live hue it would otherwise take — the exact defect.

Deterministic, no server, no network. Needs node for C (skipped without it).
Run: python3 tests/acceptance/ca077df34fa0_the_converging_lane_at_a_merge_keeps_the_hue_it_had_above_not_the_reborn_column_s.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GIT_JS = os.path.join(REPO, "webui", "assets", "app", "20-git.js")
SRC = open(GIT_JS, encoding="utf-8").read()
LANES = SRC[SRC.index("function _gitLanes(commits, maxLanes)"):SRC.index("function _gitGraphRow")]
ROW = SRC[SRC.index("function _gitGraphRow"):SRC.index("function _gitGraphWcRow")]

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- A: the freeze happens where the column is freed -------------------------
check("A1 the converging lane's hue is frozen BEFORE the column is freed",
      "const inHues = {};" in LANES
      and "incoming.push(j); inHues[j] = hues[j];" in LANES)
check("A2 the row carries the frozen hues",
      "inHues: Object.assign({}, inHues)" in LANES)

# --- B: both renderers read the frozen hue for the incoming line -------------
check("B1 the commit row draws the incoming curve with `row.inHues`",
      "row.inHues[j] != null" in ROW and "const h = (row.inHues" in ROW)
check("B2 the day header does the same for a converging lane",
      "sat[j] && row.inHues && row.inHues[j] != null" in SRC)

# --- C: EXECUTED — the bug would fire without the fix ------------------------
if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++; else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const _GIT_COLORS = 6;
eval(grab("_gitHue")); eval(grab("_gitRefName")); eval(grab("_gitRefBranch"));
eval(grab("_gitRefLabel")); eval(grab("_gitRefRemote")); eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitLanes")); eval(grab("_gitLaneHue"));
const S = ch => ch.repeat(40);
const mk = (sha, parents, refs) => ({ sha: S(sha), short: sha.repeat(7),
  parents: parents.map(p => p.repeat(7)), refs: refs || [], subject: "s", date: "" });
// A merge (d) whose freed converging column (lane 1) is REUSED in the same row by a
// second parent (g) — the exact shape that repainted the colour.
const rows = _gitLanes([
  mk("a", ["b", "e"], ["HEAD -> main"]),
  mk("e", ["d"], ["evo/second"]),
  mk("b", ["d"], ["evo/first"]),
  mk("d", ["f", "g"], []),
  mk("f", [], []),
  mk("g", [], []),
], 6, "main").rows;
let found = null;
rows.forEach((r, i) => {
  if ((r.incoming || []).length && i) {
    const j = r.incoming[0];
    found = {
      frozen: r.inHues[j],
      above: _gitLaneHue(rows[i - 1], j),
      live: _gitLaneHue(r, j),
    };
  }
});
console.log(JSON.stringify(found || {}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="sf-mergehue-"), "p.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, GIT_JS], capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("C1 the frozen hue EQUALS the hue the lane had in the row above",
          bool(J) and J.get("frozen") == J.get("above") and J.get("above") is not None,
          str(J)[:200] or (p.stderr or "")[:200])
    check("C2 the live hue would DIFFER (the defect the fix removes)",
          bool(J) and J.get("live") != J.get("frozen"), str(J)[:200])
else:
    print("SKIP js: node is not installed (the executed check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
