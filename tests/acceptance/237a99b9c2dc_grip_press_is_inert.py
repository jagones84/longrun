#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a pressed edge grip must stay PUT until the user really drags it.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""237a99b9c2dc — a pressed edge grip must stay PUT until the user really drags it.

2026-12-03 (operator): "this edge, moving it, causes a strange edge move once the mouse is
held pressed on it — when grabbed it shall stay fixed if the user does not move". Both
editor-dock borders computed their size from the cursor's ABSOLUTE X against a rect, so
the first `pointermove` (Chrome fires one when pointer capture is taken) snapped the edge
onto the pointer with zero travel; the tree splitter also mixed visual px with the zoomed
tree's layout px, so its one move overshot by the page zoom.

Locked here:
  * one rule, `_gripDx(x0, x, z)`: the travelled distance in LAYOUT px, or null under
    `GRIP_PX` (4px) — the same gate the main panel border has always used;
  * both grips grow by `startWidth ± distance` from the press point (delta), never to the
    cursor's absolute position;
  * `.active` is lit only once the drag engages — a press is visually inert too;
  * the Orbit Control deck's column divider obeys the same gate + delta rule (a second
    surface, one contract).
Deterministic, no browser. Run: python3 tests/acceptance/237a99b9c2dc_grip_press_is_inert.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
with open(os.path.join(REPO, "webui", "assets", "editor.js"), encoding="utf-8") as f:
    EDITOR = f.read()
ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def slice_between(src, start, end):
    a = src.find(start)
    if a < 0:
        return ""
    b = src.find(end, a)
    return src[a:] if b < 0 else src[a:b]


# --- A: ONE gate, used by both editor grips ------------------------------------
check("A1 the shared gate exists: 4px of travel, measured in layout px",
      "const GRIP_PX = 4;" in EDITOR
      and "function _gripDx(x0, x, z) {" in EDITOR
      and "return Math.abs(dx) < GRIP_PX ? null : dx;" in EDITOR
      and "const dx = (x - x0) / (z || 1);" in EDITOR, "")

dock_move = slice_between(EDITOR, "const _dockMove = (e) => {", "const _dockUp = () => {")
tree_move = slice_between(EDITOR, "const _treeMove = (e) => {", "const _treeUp = () => {")
check("A2 the dock edge follows the distance travelled from the press (delta)",
      "_gripDx(dockX0, e.clientX, z)" in dock_move
      and "if (dx === null) return;" in dock_move
      and "dockW0 - dx" in dock_move
      and "getBoundingClientRect().right" not in dock_move, dock_move[:160])
check("A3 the tree splitter follows the distance travelled (delta, zoomed)",
      "_gripDx(treeX0, e.clientX, z)" in tree_move
      and "if (dx === null) return;" in tree_move
      and "treeW0 + dx" in tree_move
      and "e.clientX - left" not in tree_move, tree_move[:160])
check("A4 each press records the origin and the start width (nothing absolute survives)",
      "dockX0 = e.clientX;" in EDITOR
      and "dockW0 = dock.getBoundingClientRect().width / z;" in EDITOR
      and "treeX0 = e.clientX;" in EDITOR
      and "treeW0 = state.treeEl.getBoundingClientRect().width / z;" in EDITOR, "")

# --- B: a press is visually inert (`.active` only once the drag engages) --------
check("B1 the dock's highlight is lit AFTER the gate, not on pointerdown",
      dock_move.find("if (dx === null) return;") != -1
      and dock_move.find('state.resizeEl.classList.add("active")')
      > dock_move.find("if (dx === null) return;")
      and 'state.resizeEl.classList.add("active");' not in
      slice_between(EDITOR, "state.resizeEl.addEventListener(\"pointerdown\"",
                    "state.resizeEl.setPointerCapture"), "")
check("B2 the tree's highlight is lit AFTER the gate, not on pointerdown",
      tree_move.find("if (dx === null) return;") != -1
      and tree_move.find('treeResize.classList.add("active")')
      > tree_move.find("if (dx === null) return;")
      and 'treeResize.classList.add("active");' not in
      slice_between(EDITOR, "treeResize.addEventListener(\"pointerdown\"",
                    "treeResize.setPointerCapture"), "")

# --- C: the SAME contract on the Control deck's column divider ------------------
_rz = slice_between(ORBIT, 'document.querySelectorAll(".grid2 .rz-cols")',
                    "/* ONE horizontal bar per row")
check("C1 the deck's column divider is press-inert too (4px gate + delta from the press)",
      "const x0 = (e.clientX - rect.left) / (rect.width || 1);" in _rz
      and "if (Math.abs(ev.clientX - e.clientX) < 4) return;" in _rz
      and "let x = x0 + (ev.clientX - e.clientX) / (rect.width || 1);" in _rz
      and "let x = (ev.clientX - rect.left) / rect.width;" not in _rz, "")

# --- D: the gate, EXECUTED (the boundary and the zoom division) ----------------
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
const GRIP_PX = 4;
eval(grab("_gripDx"));
console.log(JSON.stringify({
  same: _gripDx(100, 100, 1),
  wobble3: _gripDx(100, 103, 1),
  at4: _gripDx(100, 104, 1),
  left20: _gripDx(100, 80, 1),
  right20: _gripDx(100, 120, 1),
  zoomAt4: _gripDx(100, 108, 2),
  zoomWobble6: _gripDx(100, 106, 2),
  noZoom: _gripDx(100, 110, 0),
}));
"""
    tmp = tempfile.mkdtemp(prefix="v1496_")
    jsfile = os.path.join(tmp, "grip.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "editor.js")],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("D1 a press (0px) and a 1-3px wobble never engage the grip",
          bool(J) and J.get("same") is None and J.get("wobble3") is None,
          (p.stderr or p.stdout)[:200])
    check("D2 4px of travel DOES engage it, in both directions",
          J.get("at4") == 4 and J.get("left20") == -20 and J.get("right20") == 20,
          str(J)[:160])
    check("D3 the travel is divided by the page zoom (visual px -> layout px)",
          J.get("zoomAt4") == 4 and J.get("zoomWobble6") is None, str(J)[:160])
    check("D4 a missing/zero zoom is read as 1, never NaN",
          J.get("noZoom") == 10, str(J)[:160])
else:
    print("SKIP D: node is not installed (the gate boundary cannot be executed here)")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
