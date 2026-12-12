#!/usr/bin/env python3
"""ec9aa19b8452 — the editor dock tree buttons are frameless, and the path row is click-to-copy.

Operator, 2026-12-12 (screenshot): the five tree buttons (🗂 ＋ ⊞ ⊟ ↻) each
rendered inside a visible rectangular frame, and the workspace path showed as a
truncated one-liner the operator could neither read fully nor copy.

WHY (the two measurements that show the defects):
  1. `button.ghost` carries a 1px border in `app.css`; the five dock buttons use
     that class, so they drew a frame. The identical "remove that frame" fix had
     already been applied to the settings gear — the dock was missed.
  2. `#editorDock .ed-status` used `white-space:nowrap; overflow:hidden;
     text-overflow:ellipsis`, so the absolute path set by `setStatus` was cut off
     and could not be selected or copied.

This pin locks the fix so neither defect can silently return:
  A. the frameless rule is SCOPED to `#editorDock .ed-head .ghost` (a global
     change to `app.css` would strip the frame from every other ghost button);
  B. the path row wraps (no more nowrap/ellipsis) and is a pointer;
  C. `.ed-status` has a click handler wired to the existing `copyPath()` so the
     full path reaches the clipboard and confirms through `setStatus`;
  D. the module still parses (node --check when node exists).

Run: python3 tests/acceptance/ec9aa19b8452_editor_dock_tree_buttons_are_frameless_and_the_path_row_is_click_to_copy.py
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


# --- A: the frameless rule exists and is scoped to the dock ------------------
GHOST = re.search(r'#editorDock \.ed-head \.ghost\{([^}]*)\}', SRC)
_ghost = GHOST.group(1) if GHOST else ""
check("A1 the dock header ghost rule exists", GHOST is not None, _ghost[:200])
check("A2 the rule removes the border (border:0)", "border:0" in _ghost, _ghost[:200])
check("A3 the rule makes the background transparent", "background:transparent" in _ghost, _ghost[:200])
check("A4 the hover affordance survives (background on hover)",
      re.search(r'#editorDock \.ed-head \.ghost:hover\{[^}]*background:rgba\(255,255,255', SRC) is not None)

# --- B: the path row wraps and is a pointer ----------------------------------
STATUS = re.search(r'#editorDock \.ed-status\{([^}]*)\}', SRC)
_status = STATUS.group(1) if STATUS else ""
check("B1 the path row no longer truncates (no nowrap/ellipsis)",
      "white-space:nowrap" not in _status and "text-overflow:ellipsis" not in _status, _status[:200])
check("B2 the path row wraps (white-space:normal)", "white-space:normal" in _status, _status[:200])
check("B3 the path row shows a pointer cursor", "cursor:pointer" in _status, _status[:200])

# --- C: the click handler copies the path ------------------------------------
# The handler is wired in buildDock right after state.statusEl is resolved.
WIRED = re.search(r'state\.statusEl\.onclick\s*=\s*[^\n]*copyPath\(', SRC)
check("C1 .ed-status has a click handler wired to copyPath()", WIRED is not None,
      "no `state.statusEl.onclick = … copyPath(…)` binding")
check("C2 the existing copyPath helper still exists (reused, not duplicated)",
      re.search(r"function copyPath\(path\)", SRC) is not None)
check("C3 the path row carries the copy tooltip",
      re.search(r'<span class="ed-status" title="click to copy the path">', SRC) is not None)

# --- D: the module still parses ---------------------------------------------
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
    check("D1 webui/assets/editor.js parses as a module", p.returncode == 0,
          (p.stderr or "").strip()[:300])

print()
bad = [i for i, r in enumerate(results, 1) if not r]
if bad:
    print("FAILED %d/%d checks: %s" % (len(bad), len(results), bad))
    sys.exit(1)
print("OK %d/%d checks" % (len(results), len(results)))
