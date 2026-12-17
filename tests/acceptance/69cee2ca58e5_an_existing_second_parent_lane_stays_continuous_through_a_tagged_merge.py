#!/usr/bin/env python3
"""69cee2ca58e5 — an existing second-parent lane stays continuous through a tagged merge

WHY: a merge row can reuse a parent lane that already continues from commits above.
The allocator marked that lane as a curve and then removed its lower vertical half,
leaving the branch visually detached at `evo/restore-20261207-143311`.

Run: python3 tests/acceptance/69cee2ca58e5_an_existing_second_parent_lane_stays_continuous_through_a_tagged_merge.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GIT_JS = os.path.join(REPO, "webui", "assets", "app", "20-git.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(GIT_JS, encoding="utf-8") as f:
    SRC = f.read()

if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let depth = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") depth++;
    else if (src[k] === "}" && --depth === 0) return src.slice(i, k + 1);
  }
  throw new Error("unterminated " + name);
}
const _GIT_COLORS = 6, _GIT_ROW_H = 44, _GIT_LANE_W = 22, _GIT_DOT_R = 4;
// 2026-12-18: the row caps the inline ref chips at `_GIT_REF_MAX` — read the
// constant from the source so this probe follows it instead of freezing today's value.
const _GIT_REF_MAX = +(src.match(/const _GIT_REF_MAX = (\d+)/) || [0, 3])[1];
const join = src.match(/const _GIT_DOT_JOIN = [^;]+;/)[0];
const _gitMselHas = () => false, GIT_STATE = {sha: ""};
const _gitRepo = () => "/repo", _gitMergeGlyph = () => "<span></span>";
const _gitAvatar = () => "", _gitAgo = () => "", _gitAbs = () => "";
const _attr = x => String(x || ""), esc = _attr;
// 2026-12-08: _gitGraphRow now also paints the git-note balloon (`_gitNoteMark`, the
// agent-notes feature 3437f395). The probe tests LANE CONTINUITY, not notes, so stub it —
// without it `render(...)` threw a ReferenceError and all three lane checks went red on
// an empty result (the same class of crash c83220692a03 had).
const _gitNoteMark = () => "";
// 2026-12-09: the row also paints the WORKER chip (`_gitActorChip`); this probe renders
// LANES, so stub it — without it every check dies on a ReferenceError.
const _gitActorChip = () => "";
eval(grab("_gitHue")); eval(grab("_gitRefName")); eval(grab("_gitRefBranch"));
eval(grab("_gitRefLabel")); eval(grab("_gitRefRemote")); eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitLanes")); eval(grab("_gitLaneHue"));
const render = eval(join + "\n" + grab("_gitGraphRow") + "\n;_gitGraphRow");
const S = x => x.repeat(40);
const mk = (id, parents, refs=[]) => ({
  sha:S(id), short:id.repeat(7), parents:parents.map(S), refs,
  subject:id, author:"test", date:""
});
// The first merge creates two histories. `fed902e` is already live in lane 1
// when the tagged restore merge also names it as its second parent.
const commits = [
  mk("a", ["b", "c"], ["HEAD -> Experimental-Refactor"]),
  mk("c", ["f"]),
  mk("b", ["d", "e"], ["tag: evo/restore-20261207-144634"]),
  mk("e", []),
  mk("d", ["h", "f"], ["tag: evo/restore-20261207-143311"]),
  mk("f", []),
  mk("h", []),
];
const layout = _gitLanes(commits, 6, "Experimental-Refactor");
const row144 = layout.rows.find(r => r.c.short === "bbbbbbb");
const row143 = layout.rows.find(r => r.c.short === "ddddddd");
const html = render(row143, layout.width, "/repo");
const svg = (html.match(/<svg class="gitg"[\s\S]*?<\/svg>/) || [""])[0];
console.log(JSON.stringify({
  restore144: {
    lane:row144.lane, up:row144.up, down:row144.down,
    incoming:row144.incoming, curves:row144.curves
  },
  restore143: {
    lane:row143.lane, up:row143.up, down:row143.down,
    incoming:row143.incoming, curves:row143.curves,
    hues:row143.hues, svg
  }
}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="git-existing-parent-"), "probe.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    proc = subprocess.run(["node", jsfile, GIT_JS], capture_output=True,
                          text=True, timeout=30)
    try:
        result = json.loads(proc.stdout.strip() or "{}")
    except ValueError:
        result = {}
    r144, r143 = result.get("restore144") or {}, result.get("restore143") or {}
    pink_lane = 1
    check("restore-144634 keeps the unrelated pink lane as a through-lane, not a false merge",
          pink_lane in (r144.get("up") or [])
          and pink_lane in (r144.get("down") or [])
          and pink_lane not in (r144.get("incoming") or [])
          and pink_lane not in (r144.get("curves") or []), r144)
    check("restore-143311 keeps the already-live second-parent lane below the merge dot",
          pink_lane in (r143.get("curves") or [])
          and pink_lane in (r143.get("down") or []), r143)
    check("the rendered SVG has a continuous pink lower segment and a curve into that lane",
          'class="gl gl-1" x1="30" y1="22" x2="30" y2="44"' in r143.get("svg", "")
          and 'class="gl gl-1" d="M8 26.5' in r143.get("svg", "")
          and '30 44"' in r143.get("svg", ""), r143.get("svg"))
else:
    print("SKIP js: node is not installed (the executed lane check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
