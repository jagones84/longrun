#!/usr/bin/env python3
"""45dd000c113f — a converging lane keeps its above-hue INSIDE the WIP card too.

Operator, 2026-12-08 (screenshot of the source-control graph): "colours of same
branches in source control graph is multicolor in proximity of WIP — fix only
that behaviour".

Root cause: `_gitGraphWcRow` painted every lane of the WIP card's SVG with
`col(j) = _gitLaneHue(tip, j)`. For a lane CONVERGING into the tip commit
(`tip.incoming`), that re-read the CURRENT hue of the column — but the column is
freed at the merge and re-born lower down by a different branch, which overwrote
`hues[j]`. The commit row and the day header already freeze the incoming hue in
`row.inHues` (the "second error" fix); the WIP card, sitting directly ABOVE the
tip, skipped that rule — so the converging line changed colour exactly at the
card, the multi-colour band the screenshot shows.

Contract (EXECUTED in node, not a string match): on the merge shape that re-births
a freed column, the WIP card's SVG for the converging lane must carry the FROZEN
hue (`tip.inHues[j]`, what the lane had above) — never the re-born column's current
hue. Also pins the lockstep: the day header keeps its own inHues guard.

Deterministic: executes the real renderer in node; skips the executed check without
it. No server, model or network.
Run: python3 tests/acceptance/45dd000c113f_a_converging_lane_keeps_its_above_hue_inside_the_wip_card_too.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GIT_JS = os.path.join(REPO, "webui", "assets", "app", "20-git.js")


def check(name, ok, detail=""):
    print(("PASS" if ok else "FAIL") + " %s" % name + (" :: %s" % detail if detail and not ok else ""))
    return ok


def main():
    with open(GIT_JS, encoding="utf-8") as f:
        src = f.read()
    wc_lo = src.index("function _gitGraphWcRow")
    wc_hi = src.index("function _gitGraphHtml")
    wc_body = src[wc_lo:wc_hi]

    ok = True
    # A1 (static, backstop): the card consults the frozen hue, in lockstep with the
    # reference implementation in the day header.
    ok &= check("A1 the WIP card consults tip.inHues (the frozen above-hue)",
                "tip.inHues" in wc_body)
    ok &= check("A2 the day header keeps its inHues rule (renderers stay in lockstep)",
                "inHues[j] != null) ? row.inHues[j] : col(j)" in src)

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
const _GIT_ROW_H = 36, _GIT_LANE_W = 14, _GIT_DOT_R = 3.2, _GIT_NODE_OFF = 12;
function grabExpr(name) {
  const i = src.indexOf("const " + name + " =");
  if (i < 0) throw new Error("missing const " + name);
  let d = 0, started = false;
  for (let k = src.indexOf("=", i) + 1; k < src.length; k++) {
    const c = src[k];
    if (c === "{" || c === "(") { d++; started = true; }
    else if (c === "}" || c === ")") { d--; if (started && !d) return src.slice(i, k + 1) + ";"; }
    else if (!started && c === ";") return src.slice(i, k + 1);
  }
}
eval(grab("_gitHue")); eval(grab("_gitRefName")); eval(grab("_gitRefBranch"));
eval(grab("_gitRefLabel")); eval(grab("_gitRefRemote")); eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitLanes")); eval(grab("_gitLaneHue"));
// 2026-12-09: `_gitGraphWcRow` now also calls `_gitLifecycleChip` (the branch-life
// chip). Eval the REAL function (it is self-contained: esc/_attr/Date only) so the
// renderer executes exactly as shipped — `wc.lifecycle` is absent here, so it
// returns "", and the lane under test is unaffected.
eval(grab("_gitLifecycleChip"));
// 2026-12-26: `_gitGraphWcRow` now also calls `_gitLcWhoDup` (the owner/lifecycle
// de-dup verdict) — grab it too, the 2026-12-09 precedent below for the chip.
eval(grab("_gitLcWhoDup"));
eval(grab("_gitGraphWcRow"));
// The renderer's DOM-free helpers: escape/attribute with the same semantics as the
// module's own (the rendered class attribute is ASCII, so identity is fine here).
const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
const _attr = esc;
const S = ch => ch.repeat(40);
const mk = (sha, parents, refs) => ({ sha: S(sha), short: sha.repeat(7),
  parents: parents.map(p => p.repeat(7)), refs: refs || [], subject: "s", date: "" });
// The merge shape that re-births the freed column: merge (d) receives e and b
// (lane 1 converges), and its second parent (g) REUSES lane 1 below the merge.
const L = _gitLanes([
  mk("a", ["b", "e"], ["HEAD -> main"]),
  mk("e", ["d"], ["evo/second"]),
  mk("b", ["d"], ["evo/first"]),
  mk("d", ["f", "g"], []),
  mk("f", [], []),
  mk("g", [], []),
], 6, "main");
const rows = L.rows;
let tipIdx = -1;
rows.forEach((r, i) => { if ((r.incoming || []).length && i >= 0) tipIdx = i; });
const tip = rows[tipIdx];
const j = tip.incoming[0];
// A minimal DOM-free render: _gitGraphWcRow returns an HTML string; find the line
// element painted at the converging column and read its class.
const html = _gitGraphWcRow(
  { branch: "evo/second", files: 2, head: tip.c.short.slice(0, 7), path: "/wt/x" },
  tip, L.width);
const re = new RegExp('<line class="gl gl-(\\d+)" x1="' + (8 + Math.min(j, L.width - 1) * _GIT_LANE_W));
const m = html.match(re);
const painted = m ? Number(m[1]) : null;
console.log(JSON.stringify({
  frozen: tip.inHues[j],
  live: _gitLaneHue(tip, j),
  painted: painted,
}));
"""
        jsfile = os.path.join(tempfile.mkdtemp(prefix="sf-wiphue-"), "p.js")
        with open(jsfile, "w", encoding="utf-8") as f:
            f.write(js)
        p = subprocess.run(["node", jsfile, GIT_JS], capture_output=True, text=True, timeout=60)
        try:
            J = json.loads(p.stdout.strip() or "{}")
        except ValueError:
            J = {}
        if not J:
            ok &= check("B1 the renderer executes in node",
                        False, (p.stderr or "")[:300])
        else:
            ok &= check("B1 the card paints the converging lane with its FROZEN hue",
                        J.get("painted") == J.get("frozen"), str(J)[:200])
            ok &= check("B2 the frozen hue DIFFERS from the live column hue (the defect class)",
                        J.get("frozen") is not None and J.get("live") != J.get("frozen"),
                        str(J)[:200])
    else:
        print("SKIP js: node is not installed (the executed check cannot run here)")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
