#!/usr/bin/env python3
"""45385f4b55e8 — git graph branch curves join the commit node at its centre,
under a node layer that is never stretched.

WHY: the curves used to stop at the node's edge (`_GIT_DOT_JOIN`, a viewBox-unit
offset) so the branch colour visibly touched the dot's outline. That held only
while the lane svg was 44px tall: on a phone the row grows and the svg
stretches (`preserveAspectRatio="none"`), so the offset drifted AND the node
itself — a circle inside the same svg — deformed into a long oval (operator,
2026-12-26: *"deformed shapes"*). Now the node rides its OWN fixed-geometry
svg (`.gitgnode`, centred on the lane cell, painted after the lanes), and the
curves run into the node's CENTRE: the node paints over their ends, so the
join is exact at any row height and the dot keeps its shape.

Run: python3 tests/acceptance/45385f4b55e8_git_graph_branch_curves_visibly_touch_commit_node_edges.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8") as f:
    SRC = f.read()

check("the renderer no longer stops curves at a viewBox dot-edge offset",
      "const _GIT_DOT_JOIN" not in SRC)
check("the node layer is built beside the lane svg (cell + fixed node svg)",
      'class="gitgcell"' in SRC and 'class="gitgnode"' in SRC)

if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}" && --d === 0) return src.slice(i, k + 1);
  }
}
const _GIT_ROW_H = 44, _GIT_LANE_W = 22, _GIT_DOT_R = 4;
// 2026-12-18: the row caps the inline ref chips at `_GIT_REF_MAX` — read the
// constant from the source so this probe follows it instead of freezing today's value.
const _GIT_REF_MAX = +(src.match(/const _GIT_REF_MAX = (\d+)/) || [0, 3])[1];
const _gitLaneHue = (row, j) => row.hues[j];
const _gitMselHas = () => false;
const GIT_STATE = {sha: ""};
const _gitRepo = () => "/repo";
const _gitMergeGlyph = () => '<span class="merge"></span>';
const _gitAvatar = () => '<span class="avatar"></span>';
const _gitNoteMark = () => "";
// 2026-12-18: `_gitGraphRow` now labels a chip through `_gitRefLabel` and dashes a
// remote-only lane through `_gitRefRemote` — this probe renders LANES, so both are stubs.
const _gitRefLabel = x => String(x || "").replace(/^HEAD -> /, "");
const _gitRefRemote = () => false;
// 2026-12-09: the row also paints the WORKER chip (`_gitActorChip`, `repogit._actor_of`);
// this probe renders LANES, so stub it — without it every check dies on a ReferenceError.
const _gitActorChip = () => "";
const _gitAgo = () => "";
const _gitAbs = () => "";
const _attr = x => String(x || "");
const esc = _attr;
const render = eval(grab("_gitGraphRow")
  + "\n;_gitGraphRow({lane:0,up:[0],down:[0],curves:[1],incoming:[2],"
  + "names:['main','pink','pink'],hues:[0,1,1],inHues:{2:1},"
  + "c:{sha:'a',short:'a',parents:['b','c'],refs:[],subject:'merge',author:'a',date:''}},3,'/repo')");
const laneSvg = (render.match(/<svg class="gitg"[\s\S]*?<\/svg>/) || [])[0] || "";
const nodeSvg = (render.match(/<svg class="gitgnode"[\s\S]*?<\/svg>/) || [])[0] || "";
const paths = [...laneSvg.matchAll(/<path class="gl ([^"]+)" d="([^"]+)"/g)]
  .map(m => ({cls:m[1], d:m[2], at:m.index}));
console.log(JSON.stringify({render, laneSvg, nodeSvg, paths}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="sf-git-join-"), "probe.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "app", "20-git.js")],
                       capture_output=True, text=True, timeout=30)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    paths = J.get("paths") or []
    outgoing = next((x for x in paths if x["d"].startswith("M8 ")), {})
    incoming = next((x for x in paths if x["d"].startswith("M52 ")), {})
    check("the stretched lane svg carries NO node (a circle there would deform)",
          bool(J.get("laneSvg")) and "<circle" not in J.get("laneSvg", ""),
          (p.stderr or J.get("laneSvg", ""))[:180])
    check("the merge node rides its own fixed layer, painted after the lanes",
          bool(J.get("nodeSvg"))
          and '<circle class="gdm gl-0 gd-0"' in J.get("nodeSvg", "")
          and J.get("render", "").find('class="gitgnode"')
              > J.get("render", "").find('class="gitg"'),
          (p.stderr or J.get("nodeSvg", ""))[:180])
    check("the outgoing pink curve begins at the node's centre",
          "gl-1" in outgoing.get("cls", "")
          and outgoing.get("d", "").startswith("M8 22"),
          outgoing)
    check("the incoming pink curve reaches the node's centre",
          "gl-1" in incoming.get("cls", "")
          and incoming.get("d", "").endswith("8 22"),
          incoming)
else:
    print("SKIP js: node is not installed (the executed renderer check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
