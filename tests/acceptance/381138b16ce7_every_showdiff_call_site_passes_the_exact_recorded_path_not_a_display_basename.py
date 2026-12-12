#!/usr/bin/env python3
"""381138b16ce7 — every showDiff() call site passes the EXACT recorded path.

MEASURED (operator, 2026-12-13): the edit card's diff button passed the model's
short `args.path` (`_toolFilePath` read only `data.args`), so the journal resolved
it by a tail match and opened a context-only, zero-change diff. Source-level pin
(the task accepts this for the WebUI): the card reads the path the tool RESULT
recorded (`data.data.path`), the +A −D stat click and the diff button both use it,
and the Changes-list call sites (already journal paths) are unchanged.

A tiny node probe executes the REAL `_toolFilePath` on both shapes.

Deterministic, offline: no server, no model, no network.
Run: python3 tests/acceptance/381138b16ce7_every_showdiff_call_site_passes_the_exact_recorded_path_not_a_display_basename.py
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


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


CARDS = _read("webui/assets/app/04-toolcards.js")
GIT = _read("webui/assets/app/20-git.js")
TOOLS = _read("src/longrun/tools/tools.py")

# C1 the card path helper reads the RECORDED path first
i = GIT.index("function _toolFilePath(data)")
fp = GIT[i:GIT.index("function _editLine", i)]
check("C1 _toolFilePath reads the tool result's recorded path (data.data.path)",
      "data.data.path" in fp and "rec" in fp)
check("C2 _toolFilePath still falls back to the call's args.path",
      "args" in fp and "a.path" in fp)

# C3 the +A −D stat click + the diff button open the RECORDED path
check("C3 the +A −D stat click uses the recorded path",
      "card.dataset.recpath || nm.dataset.path" in CARDS)
check("C4 the card binds the recorded path from the result",
      "card.dataset.recpath = String(_fp)" in CARDS)
check("C5 the diff button opens showDiff(_fp, ts) with the recorded _fp",
      "showDiff(_fp, _er && _er.ts)" in CARDS)

# C6 the Changes-list call sites pass a JOURNAL path (not a basename)
check("C6 the Changes-list call sites pass the journal path",
      "showDiff(p)" in GIT and "showDiff(f.path)" in GIT)
check("C7 NO call site passes a basename/short path to showDiff",
      "showDiff(_short(" not in GIT and "showDiff(_short(" not in CARDS)

# C8 the server carries the resolved path into the tool result so the card can read it
check("C8 _with_edit forwards the resolved path into the tool data",
      'data["path"] = res["path"]' in TOOLS)

# --- executed probe: the REAL _toolFilePath on both shapes -------------------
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
const _toolFilePath = eval("(" + grab("_toolFilePath") + ")");
const out = {};
out.rec = _toolFilePath({ tool: "fs.edit", args: { path: "src/x.py" }, data: { path: "/wrk/evo-y/src/x.py" } });
out.args = _toolFilePath({ tool: "fs.edit", args: { path: "src/x.py" } });
out.none = _toolFilePath({ tool: "fs.read", args: { path: "src/x.py" } });
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(js)
        jsfile = f.name
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "app", "20-git.js")],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("D1 the recorded path wins when both are present",
          J.get("rec") == "/wrk/evo-y/src/x.py", (p.stderr or p.stdout)[:160])
    check("D2 the args path is the fallback", J.get("args") == "src/x.py", J.get("args"))
    check("D3 a non-edit tool has no path", J.get("none") is None, J.get("none"))
else:
    print("SKIP D: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
