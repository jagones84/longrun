#!/usr/bin/env python3
"""45385f4b55e8 — git graph branch curves visibly touch commit node edges.

WHY: the incoming pink curve ended at the node centre, then the opaque dot and its
background-coloured outline painted over the last pixels. The outgoing curve had the
same paint-order problem at the bottom of a merge node.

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

check("the renderer defines a small dot-edge overlap for branch joins",
      "const _GIT_DOT_JOIN = _GIT_DOT_R + 0.5;" in SRC)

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
const joinDecl = src.match(/const _GIT_DOT_JOIN = [^;]+;/);
const _GIT_ROW_H = 44, _GIT_LANE_W = 22, _GIT_DOT_R = 4;
// 2026-12-18: the row caps the inline ref chips at `_GIT_REF_MAX` — read the
// constant from the source so this probe follows it instead of freezing today's value.
const _GIT_REF_MAX = +(src.match(/const _GIT_REF_MAX = (\d+)/) || [0, 3])[1];
const joinSource = joinDecl ? joinDecl[0] : "const _GIT_DOT_JOIN = 4.5;";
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
const render = eval(joinSource + "\n" + grab("_gitGraphRow")
  + "\n;_gitGraphRow({lane:0,up:[0],down:[0],curves:[1],incoming:[2],"
  + "names:['main','pink','pink'],hues:[0,1,1],inHues:{2:1},"
  + "c:{sha:'a',short:'a',parents:['b','c'],refs:[],subject:'merge',author:'a',date:''}},3,'/repo')");
const svg = (render.match(/<svg class="gitg"[\s\S]*?<\/svg>/) || [])[0] || "";
const circle = svg.indexOf("<circle");
const paths = [...svg.matchAll(/<path class="gl ([^"]+)" d="([^"]+)"/g)]
  .map(m => ({cls:m[1], d:m[2], at:m.index}));
console.log(JSON.stringify({circle, paths, svg}));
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
    check("branch curves are painted after the merge node",
          bool(J.get("svg")) and J.get("circle", -1) >= 0 and len(paths) == 2
          and all(x["at"] > J["circle"] for x in paths),
          (p.stderr or J.get("svg", ""))[:180])
    check("the outgoing pink curve begins at the node's lower edge",
          "gl-1" in outgoing.get("cls", "")
          and outgoing.get("d", "").startswith("M8 26.5"),
          outgoing)
    check("the incoming pink curve reaches the node's upper edge",
          "gl-1" in incoming.get("cls", "")
          and incoming.get("d", "").endswith("8 17.5"),
          incoming)
else:
    print("SKIP js: node is not installed (the executed renderer check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
