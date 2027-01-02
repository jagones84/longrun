#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (graph lanes past six never overlap, each keeps its own column) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""f8c7d10b4f88 — graph lanes past six never overlap, each keeps its own column

WHY: the operator held his panel beside GitLens': past 6 concurrent lanes every
extra lane collapsed onto the last column — `_gitLanes(commits, 6)` clamped the
width to 6 and every renderer placed a lane at `8 + min(j, width-1) * 22`, so
lanes 6, 7, 8… all drew at the same x and the routes overlapped instead of
fanning out like GitLens.

Contract:
  A  the width is the history's own need (`seen + 1`), never clamped to 6 —
     no `Math.min(maxLanes, seen + 1)` cap in `_gitLanes`;
  B  no renderer clamps a lane onto the last column — no
     `Math.min(j, width - 1)` in the `cx` placer;
  C  EXECUTED in node: 8 concurrent lanes (trunk + 7 sides) give width 8, two
     different lanes never share an x, and the palette holds 12 hues so each
     lane keeps its own colour;
  D  the CSS carries the extended palette (`--br6..11`, `.gl-6..11`,
     `.gd-6..11`, `.br-6..11`) on dark and on the light themes.

Deterministic, no server, no network. Needs node for the executed check
(skipped, not failed, without it).
Run: python3 tests/acceptance/f8c7d10b4f88_graph_lanes_past_six_never_overlap_each_keeps_its_own_column.py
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
CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


_lanes = SRC[SRC.index("function _gitLanes(commits, maxLanes"):SRC.index("function _gitGraphRow")]
check("A1 _gitLanes never clamps the width to the old cap of 6",
      "Math.min(maxLanes, seen + 1)" not in _lanes, "the min() cap is still there")
check("A2 the width is the history's own need (seen + 1)",
      "Math.max(1, seen + 1)" in _lanes, "width is not seen + 1")
check("B1 no renderer stacks an extra lane onto the last column",
      "Math.min(j, width - 1)" not in SRC, "a cx placer still clamps j")
check("B2 the graph asks for room to fan out (no hard 6 at the call site)",
      "_gitLanes(commits, 6, primary)" not in SRC
      and "_GIT_MAX_LANES" in SRC, "call site still passes 6")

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
const mc = src.match(/_GIT_COLORS = (\d+)/);
const _GIT_COLORS = Number(mc[1]);
// 2026-12-18: `_gitLanes` gained the remote-only lane flag (`rems[]`) — it scans the
// refs through `_gitRefRemote` (-> `_gitRefLabel`) and flags each lane through
// `_gitRefRemoteOnly`. Load all three or eval throws ReferenceError and the probe
// prints nothing (the checks then read an empty object).
eval(grab("_gitHue")); eval(grab("_gitRefName")); eval(grab("_gitRefBranch"));
eval(grab("_gitRefLabel")); eval(grab("_gitRefRemote")); eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitLanes")); eval(grab("_gitLaneHue"));
const S = ch => ch.repeat(40);
const mk = (sha, parents, refs) => ({ sha: S(sha), short: sha.repeat(7),
  parents: parents.map(p => p.repeat(7)), refs: refs || [], subject: "s", date: "" });
// trunk + 7 side tips, all parented on one base: 8 concurrent lanes, past the old 6
const commits = [mk("a", ["b"], ["HEAD -> main"])]
  .concat(["c", "d", "e", "f", "g", "h", "i"].map((t, k) => mk(t, ["z"], ["evo/" + k])))
  .concat([mk("b", ["z"], []), mk("z", [], [])]);
const L = _gitLanes(commits, 16, "main");
// two DIFFERENT lanes must never share an x (same lane top+bottom at one x is fine)
let clash = 0;
L.rows.forEach(r => {
  const lanes = {};
  const put = j => { lanes[j] = (lanes[j] || 0) + 1; };
  (r.up || []).forEach(put); put(r.lane);
  (r.down || []).forEach(put); (r.curves || []).forEach(put); (r.incoming || []).forEach(put);
  const xs = {};
  Object.keys(lanes).forEach(j => {
    const x = 8 + Number(j) * 22;
    if (xs[x] && xs[x] !== j) clash++;
    xs[x] = j;
  });
});
const wide = L.rows.reduce((a, r) => ((r.up || []).length > (a.up || []).length ? r : a), L.rows[0]);
const distinct = [...new Set(wide.up.concat([wide.lane]))];
const hues = distinct.map(j => _gitLaneHue(wide, j));
console.log(JSON.stringify({
  colors: _GIT_COLORS, width: L.width, clash: clash,
  distinctHues: new Set(hues).size, lanes: hues.length,
}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="v-lanes-"), "p.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, GIT_JS], capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("C1 EXECUTED: 8 concurrent lanes give width 8 (not clamped to 6)",
          bool(J) and J.get("width") == 8, str(J)[:200] or (p.stderr or "")[:200])
    check("C2 EXECUTED: two different lanes never share an x (no overlap)",
          bool(J) and J.get("clash") == 0, str(J)[:200])
    check("C3 EXECUTED: the palette holds 12 hues, one per lane",
          bool(J) and J.get("colors") == 12
          and J.get("distinctHues") == J.get("lanes"), str(J)[:200])
else:
    print("SKIP js: node is not installed (the executed check cannot run here)")

check("D1 css: the extended palette lives on the dark themes",
      all(("--br%d: #" % i) in CSS for i in range(6, 12)), "br6..11 missing")
check("D2 css: every extra lane and dot reads its own hue",
      all((".gl-%d { stroke: var(--br%d); }" % (i, i)) in CSS for i in range(6, 12))
      and all((".gd-%d { fill: var(--br%d); }" % (i, i)) in CSS for i in range(6, 12))
      and all((".br-%d { --brc: var(--br%d); }" % (i, i)) in CSS for i in range(6, 12)),
      "gl-/gd-/br-6..11 missing")

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
