#!/usr/bin/env python3
"""8a9dde82e48c — editor fold toggle expands when a folder is closed and collapses when all open

WHY (operator 2026-12-13): the editor dock header had TWO buttons (⊞ expand-all,
⊟ collapse-all). One toggle does both: click expands, click again collapses.
The toggle reads the tree — a closed folder anywhere expands everything, a
fully open tree collapses — and its glyph names the next click.

Run: python3 tests/acceptance/8a9dde82e48c_editor_fold_toggle_expands_when_a_folder_is_closed_and_collapses_when_all_open.py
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


with open(os.path.join(REPO, "webui", "assets", "editor.js")) as f:
    ED = f.read()

# --- A: static -------------------------------------------------------------
check("A1 one fold button in the header, the two old ones gone",
      'class="ed-fold ghost"' in ED
      and 'class="ed-expand ghost"' not in ED
      and 'class="ed-collapse ghost"' not in ED,
      "two buttons still present or toggle missing")
check("A2 the toggle decides from the tree, never from a stored flag",
      "function _anyClosedDir()" in ED
      and "async function toggleAll()" in ED
      and "_anyClosedDir()" in ED[ED.find("async function toggleAll()"):],
      "toggleAll missing or not DOM-driven")
check("A3 the glyph follows the next click (expand vs collapse)",
      "function _paintFold(expanded)" in ED
      and '_paintFold(!_anyClosedDir())' in ED
      and "_paintFold(false)" in ED,
      "_paintFold missing or not updated on both paths")

# --- B: EXECUTED (toggle decision + glyph, stubbed tree, no DOM) -----------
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
function row(closed) {
  return { nextElementSibling: closed ? { hidden: true } : { hidden: false },
           querySelector: () => ({ textContent: "" }) };
}
const out = {};
// _anyClosedDir over stub rows: needs `state` with treeEl.querySelectorAll.
let _rows = [];
const state = { treeEl: { querySelectorAll: () => _rows }, dock: null };
const setStatus = () => {};
const _anyClosedDir = eval("(" + grab("_anyClosedDir") + ")");
_rows = [row(false), row(false)];
out.allOpen = _anyClosedDir();
_rows = [row(false), row(true)];
out.oneClosed = _anyClosedDir();
_rows = [];
out.noRows = _anyClosedDir();
// _paintFold's glyph rule is read straight from the source (it only needs a
// button stub, and the rule is one line): expanded -> collapse glyph.
out.glyphRule = src.includes('btn.textContent = expanded ? "⊟" : "⊞"');
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(js)
        jsfile = f.name
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "editor.js")],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("B0 the harness ran", "allOpen" in J, (p.stderr or p.stdout)[:160])
    check("B1 all open reads as no closed folder (next click collapses)",
          J.get("allOpen") is False, str(J.get("allOpen")))
    check("B2 one closed folder reads as closed (next click expands)",
          J.get("oneClosed") is True, str(J.get("oneClosed")))
    check("B3 an empty tree never claims a closed folder",
          J.get("noRows") is False, str(J.get("noRows")))
    check("B4 the glyph rule shows the next click (⊟ when open, ⊞ when shut)",
          J.get("glyphRule") is True, str(J.get("glyphRule"))[:80])
else:
    print("SKIP B: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
