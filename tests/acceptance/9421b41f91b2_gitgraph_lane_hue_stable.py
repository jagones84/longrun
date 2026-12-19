#!/usr/bin/env python3
"""9421b41f91b2 — a graph LANE keeps ONE colour for its whole life (no mid-line flicker).

Operator (2026-12-07, live graph beside GitLens'): *"sembra longrun si sia perso di
rappresentare dei passaggi … rami spezzati e multicolore!!!"*. Measured: the main lane
(column 0) drew `2,2,…,2,5,5,5,5,2,2,…` — the SAME line changed hue mid-flight.

Root cause, at the lowest level: `_gitLanes` retitled a LIVE column whenever a commit on
it carried a ref (`if (refOf[k]) names[lane] = refOf[k]`), and a MERGED branch tip sitting
ON the main line (`evo/verifier-walks-role-chain` on `516a5dfa`) repainted the main lane.
`_gitLaneHue` then re-derived the hue from that name PER ROW, so two consecutive rows
disagreed. The fix freezes the hue at the column's BIRTH (`hues[lane]`), set once and
never changed while the column lives.

Pinned here:
  * `_gitLanes` carries a parallel `hues[]`, snapshotted per row (`row.hues`);
  * the hue is set only when a column is BORN (`if (!above) hues[lane] = birthHue(...)`),
    never on an interior commit;
  * `_gitLaneHue` reads `row.hues` first;
  * EXECUTED: a linear history whose interior commit carries a branch ref keeps the SAME
    hue on its single column for every row (the exact flicker, now impossible).

Deterministic, no server, no network. Needs node (skipped, not failed, without it).
Run: python3 tests/acceptance/9421b41f91b2_gitgraph_lane_hue_stable.py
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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# --- A. structural: the hue is frozen at birth, and read from `row.hues` ----------
_lanes = SRC[SRC.index("function _gitLanes"):SRC.index("function _gitGraphRow")]
check("A1 `_gitLanes` carries a parallel `hues` array",
      "const lanes = [], names = [], hues = [], rems = [], rows = [];" in _lanes)
check("A2 a column is coloured ONCE, at its birth (never on an interior commit)",
      "if (!above) { hues[lane] = birthHue(refOf[k]);" in _lanes)
check("A3 every row snapshots its hues",
      "hues: hsnap" in _lanes
      and "const snap = names.slice(), hsnap = hues.slice(), rsnap = rems.slice();" in _lanes)
check("A4 a freed column's hue is released with it (no stale colour on reuse)",
      "lanes.pop(); names.pop(); hues.pop();" in _lanes)
check("A5 `_gitLaneHue` reads the frozen slot first",
      "const hs = (row && row.hues) || [];" in SRC
      and "if (hs[j] != null) return hs[j];" in SRC)

# --- B. EXECUTED on the real algorithm: one column, ONE hue for its whole life ----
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
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const _GIT_COLORS = 6;
// 2026-12-18: `_gitLanes` gained the remote-only lane flag (`rems[]`) — it scans the
// refs through `_gitRefRemote` (-> `_gitRefLabel`) and flags each lane through
// `_gitRefRemoteOnly`. Load all three or eval throws ReferenceError and the probe
// prints nothing (the checks then read an empty object).
eval(grab("_gitHue")); eval(grab("_gitRefName")); eval(grab("_gitRefBranch"));
eval(grab("_gitRefLabel")); eval(grab("_gitRefRemote")); eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitLanes")); eval(grab("_gitLaneHue"));
const S = ch => ch.repeat(40);
const mk = (sha, parents, refs) => ({ sha: sha, short: sha.slice(0, 7),
  parents: parents.map(p => p.slice(0, 7)), refs: refs || [], subject: "s", date: "" });
// A LINEAR history: one column. The interior commit CARRIES a branch ref (a merged
// branch tip sitting on the line) — exactly what repainted the main lane before.
const A = S("a"), B = S("b"), C = S("c"), D = S("d"), E = S("e");
const rows = _gitLanes([
  mk(A, [B], ["HEAD -> main"]),
  mk(B, [C], []),
  mk(C, [D], ["evo/merged-branch"]),
  mk(D, [E], []),
  mk(E, [], []),
], 6).rows;
const col0 = rows.map(r => _gitLaneHue(r, 0));
console.log(JSON.stringify({
  hues: col0,
  distinct: new Set(col0).size,
  allDefined: rows.every(r => (r.hues || []).every(h => h != null)),
}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="v1714-"), "lane.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, GIT_JS], capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("B1 one column keeps ONE hue for every row (the flicker is impossible)",
          bool(J) and J.get("distinct") == 1, str(J)[:200] or (p.stderr or "")[:200])
    check("B2 every drawn column has a defined hue (no undefined slot)",
          bool(J) and J.get("allDefined") is True, str(J)[:160])
else:
    print("SKIP js: node is not installed (the executed hue check cannot run here)")

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
