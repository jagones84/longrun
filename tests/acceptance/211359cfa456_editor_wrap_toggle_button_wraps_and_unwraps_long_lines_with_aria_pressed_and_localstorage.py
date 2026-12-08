#!/usr/bin/env python3
"""211359cfa456 — the editor dock carries ONE wrap button: click wraps, re-click unwraps.

Operator, 2026-12-07: *"i want a button to wrap text into the editor wrap on click
unwrap on reclick"*. The dock's CodeMirror had NO wrap toggle at all: a long line
scrolled sideways inside a 320px dock, and the only way to read it was a horizontal
drag. This pin locks the five properties that make the switch real instead of
decorative, because each one is a way it can silently do nothing:

  A. the button EXISTS in the dock markup, and starts NOT pressed
     (`aria-pressed="false"`) — a button with no state reads as a one-way action;
  B. the CLICK is WIRED to the toggle — a markup-only button is the classic
     "lit indicator over a dead pipeline";
  C. the toggle PERSISTS (`localStorage`) — a wrap that resets on every reload is
     not a preference, it is a per-page accident;
  D. it RECONFIGURES the live view through a Compartment instead of re-mounting
     the document — a remount throws away the cursor, the undo history and the
     open folds, so "wrap" would cost the operator their place in the file;
  E. the MOUNT honours the persisted value, so a reload comes back wrapped (the
     state C stores is actually read, not only written), and the pill's
     `aria-pressed` is painted from that SAME source (one truth, two surfaces).

Deterministic, no browser, no network, no server. It also runs `node --check` on
the module when node exists, so a syntax break in the edited file is RED here.

Run: python3 tests/acceptance/211359cfa456_editor_wrap_toggle_button_wraps_and_unwraps_long_lines_with_aria_pressed_and_localstorage.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EDITOR = os.path.join(REPO, "webui", "assets", "editor.js")

with open(EDITOR, encoding="utf-8") as f:
    SRC = f.read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# --- A: the button exists, and it declares its own state ---------------------
BTN = re.search(r'<button class="ed-wrap ghost"[^>]*>', SRC)
check("A1 the dock markup carries a wrap button", BTN is not None, BTN and BTN.group(0))
check("A2 the button declares a state (aria-pressed) instead of reading as one-way",
      BTN is not None and 'aria-pressed="false"' in BTN.group(0),
      BTN and BTN.group(0))
# A wrap glyph alone is not a label: the button must be nameable for a screen reader.
_bt = BTN.group(0) if BTN else ""
check("A3 the button has an accessible name and a tooltip",
      'aria-label="' in _bt and 'title="' in _bt, _bt)

# --- B: the click is wired ------------------------------------------------
WIRED = re.search(r'querySelector\("\.ed-wrap"\)\.onclick\s*=\s*\(\)\s*=>\s*toggleWrap\(\)', SRC)
check("B1 clicking the button calls the wrap toggle", WIRED is not None,
      "no `.ed-wrap` onclick -> toggleWrap() binding")
check("B2 a toggleWrap function exists", re.search(r"function toggleWrap\(\)", SRC) is not None)

# --- C: the choice persists ----------------------------------------------
LS = re.search(r'const LS_WRAP = "([a-z0-9_]+)";', SRC)
check("C1 the wrap state has a localStorage key", LS is not None, LS and LS.group(1))
TOGGLE = re.search(r"function toggleWrap\(\)\s*\{(.*?)\n\}", SRC, re.S)
_body = TOGGLE.group(1) if TOGGLE else ""
# The write may name the key through its ONE constant (preferred) or repeat the
# literal — either way the same key the reader uses must be the one written.
_writes = bool(LS) and ("localStorage.setItem(LS_WRAP," in _body
                        or ("localStorage.setItem(\"" + LS.group(1) + "\"") in _body)
check("C2 the toggle WRITES that key", _writes, _body.strip()[:200])
check("C3 the key is flipped, not set to a constant (a re-click unwraps)",
      "wrapOn()" in _body and re.search(r'wrapOn\(\)\s*\?\s*"0"\s*:\s*"1"', _body) is not None,
      _body.strip()[:200])
# The reader: one function, so the button, the mount and the toggle cannot disagree.
check("C4 one reader decides the state for every caller",
      re.search(r'function wrapOn\(\)\s*\{\s*return localStorage\.getItem\(LS_WRAP\)\s*===\s*"1";', SRC) is not None)

# --- D: reconfigure in place, never re-mount -----------------------------
check("D1 the view holds a wrap Compartment", "this.wrap = new Compartment()" in SRC)
SETWRAP = re.search(r"setWrap\(on\)\s*\{\s*if \(this\.view\)\s*this\.view\.dispatch\(\{\s*effects:\s*this\.wrap\.reconfigure\(", SRC)
check("D2 toggling RECONFIGURES the live view (cursor, undo and folds survive)", SETWRAP is not None)
check("D3 the toggle reaches the live view through the host",
      re.search(r"state\.host\.setWrap\(wrapOn\(\)\)", SRC) is not None)

# --- E: the persisted value is read at mount, and the pill paints from it ---
check("E1 a fresh mount honours the persisted wrap state",
      re.search(r"this\.wrap\.of\(wrapOn\(\)\s*\?\s*EditorView\.lineWrapping\s*:\s*\[\]\)", SRC) is not None)
PAINT = re.search(r"function paintWrap\(\)\s*\{(.*?)\n\}", SRC, re.S)
_p = PAINT.group(1) if PAINT else ""
check("E2 the button's aria-pressed is painted from the SAME reader the view uses",
      "wrapOn()" in _p and "aria-pressed" in _p, _p.strip()[:200])
check("E3 the paint runs at build time, so a reloaded wrapped dock shows as pressed",
      re.search(r"querySelector\(\"\.ed-wrap\"\)\.onclick[^\n]*\n\s*paintWrap\(\);", SRC) is not None)
check("E4 the pressed state is VISIBLE (accent), not only in the attribute",
      re.search(r'\.ed-wrap\[aria-pressed="true"\]\{[^}]*color:var\(--acc', SRC) is not None)

# --- F: the module still parses -----------------------------------------
node = shutil.which("node") or shutil.which("nodejs")
if not node:
    print("SKIP: node/nodejs not found — editor.js was NOT parsed on this host")
else:
    tmp = tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8")
    tmp.write(SRC)
    tmp.close()
    try:
        p = subprocess.run([node, "--check", tmp.name], capture_output=True, text=True)
    finally:
        os.unlink(tmp.name)
    check("F1 webui/assets/editor.js parses as a module", p.returncode == 0,
          (p.stderr or "").strip()[:300])

print()
bad = [i for i, r in enumerate(results, 1) if not r]
if bad:
    print("FAILED %d/%d checks: %s" % (len(bad), len(results), bad))
    sys.exit(1)
print("OK %d/%d checks" % (len(results), len(results)))
