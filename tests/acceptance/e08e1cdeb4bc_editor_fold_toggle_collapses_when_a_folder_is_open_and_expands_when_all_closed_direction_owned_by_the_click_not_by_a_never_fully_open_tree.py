#!/usr/bin/env python3
"""e08e1cdeb4bc — editor fold toggle collapses when a folder is open and expands when all closed

WHY (operator 2026-12-27, verbatim): *"Il bottone icona editor collapse/expand non
collassa. Fix."* Measured live on the phone (500px viewport, zoom 1.45): the tree held
4360 dir rows with 3560 closed. The old toggle decided from `_anyClosedDir()` — "a
closed folder anywhere expands everything, a fully open tree collapses" — but expanding
is lazy AND budget-capped (`expandAll`, budget 400), so a multi-thousand-folder repo
NEVER becomes fully open: `_anyClosedDir()` stayed true forever and the button only ever
expanded. The collapse branch was unreachable.

The fix: the toggle OWNS its direction. The FIRST click reads the tree ONCE (any folder
open -> collapse, else expand); every later click flips the last action. `_paintFold`
names the NEXT click. `_anyClosedDir` is deleted (its rule was the bug).

Run: python3 tests/acceptance/e08e1cdeb4bc_editor_fold_toggle_collapses_when_a_folder_is_open_and_expands_when_all_closed_direction_owned_by_the_click_not_by_a_never_fully_open_tree.py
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

_TAIL = ED[ED.find("async function toggleAll()"):]

# --- A: static -------------------------------------------------------------
check("A1 one fold button in the header, the two old ones gone",
      'class="ed-fold ghost"' in ED
      and 'class="ed-expand ghost"' not in ED
      and 'class="ed-collapse ghost"' not in ED,
      "two buttons still present or toggle missing")
check("A2 the toggle OWNS its direction, seeded from the tree on the first click",
      "function _anyOpenDir()" in ED
      and "async function toggleAll()" in ED
      and "let _foldOpen = null;" in ED
      and "if (_foldOpen === null) _foldOpen = _anyOpenDir();" in _TAIL,
      "toggleAll missing or not seeded/seeded-less")
check("A3 the collapse branch is reachable (never left stuck expanding)",
      "collapseAll();" in _TAIL
      and "_foldOpen = false;" in _TAIL,
      "collapse branch missing — the button can only expand")
check("A4 the buggy helper is gone (a 'closed anywhere' rule cannot reach collapse)",
      "function _anyClosedDir(" not in ED
      and "if (_anyClosedDir()" not in ED,
      "_anyClosedDir definition or decision still present")
check("A5 the glyph follows the next click (expand vs collapse)",
      "function _paintFold(expanded)" in ED
      and "_paintFold(true)" in ED
      and "_paintFold(false)" in ED,
      "_paintFold missing or not updated on both paths")

# --- B: EXECUTED (_anyOpenDir over a stubbed tree; the direction rule) ------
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
function row(open) {
  return { nextElementSibling: open ? { hidden: false } : { hidden: true },
           querySelector: () => ({ textContent: "" }) };
}
const out = {};
// _anyOpenDir over stub rows: needs `state` with treeEl.querySelectorAll.
let _rows = [];
const state = { treeEl: { querySelectorAll: () => _rows }, dock: null };
const _anyOpenDir = eval("(" + grab("_anyOpenDir") + ")");
_rows = [row(true), row(true)];
out.allOpen = _anyOpenDir();      // -> true  => first click collapses
_rows = [row(false), row(false)];
out.allClosed = _anyOpenDir();    // -> false => first click expands
_rows = [];
out.noRows = _anyOpenDir();
// the glyph rule is one line, read straight from source.
out.glyphRule = src.includes('btn.textContent = expanded ? "\u229f" : "\u229e"');
// the direction is OWED by the click, not re-derived every time.
out.ownedDirection = src.includes("if (_foldOpen === null) _foldOpen = _anyOpenDir();")
  && src.includes("_foldOpen = false;") && src.includes("_foldOpen = true;");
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
    check("B1 an open tree reads as open (first click collapses)",
          J.get("allOpen") is True, str(J.get("allOpen")))
    check("B2 a fully closed tree reads as closed (first click expands)",
          J.get("allClosed") is False, str(J.get("allClosed")))
    check("B3 an empty tree never claims an open folder",
          J.get("noRows") is False, str(J.get("noRows")))
    check("B4 the glyph rule shows the next click (⊟ when open, ⊞ when shut)",
          J.get("glyphRule") is True, str(J.get("glyphRule"))[:80])
    check("B5 the toggle owns its direction (seed once, flip on each click)",
          J.get("ownedDirection") is True, str(J.get("ownedDirection"))[:80])
else:
    print("SKIP B: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
