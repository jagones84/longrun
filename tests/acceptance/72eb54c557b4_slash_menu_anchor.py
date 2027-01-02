#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the `/` menu is pinned to the INPUT box and never leaves the window.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""72eb54c557b4 — the `/` menu is pinned to the INPUT box and never leaves the window.

2026-12-03 (operator, with a screenshot): *"slash command in the msg chat box opens a menu
too high, not correspondent and visible wrt the window page (whatever the height of the
browser window)"*. The menu hung off the COMPOSER CARD's top and grew to a flat 46vh.
With the status strip (tabs, goal, queue) above the textarea that left it ~90px away from
the line being typed, and on a short window its top ran past the page.

Locked here:
  * `_placeSlashMenu()` anchors the box to the INPUT (`bottom` = composer bottom − input
    top + 6), never to the composer's own top;
  * its height is the space that actually exists above the input (below the fixed header),
    still capped at 46% of the window — so it is always inside the viewport;
  * it follows the composer (ResizeObserver) and the window (resize);
  * it is called on every render (rows and both empty states), after `hidden = false`;
  * the box paints ABOVE the z-70 status strip it now overlaps;
  * the geometry is EXECUTED in node: tall window, short window, 125% page zoom.
Deterministic, no browser. Run: python3 tests/acceptance/72eb54c557b4_slash_menu_anchor.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

UI = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def between(src, start, end):
    a = src.find(start)
    if a < 0:
        return ""
    b = src.find(end, a + len(start))
    return src[a:] if b < 0 else src[a:b]


PLACE = between(UI, "function _placeSlashMenu()", "function _slashPluginHits(")

# --- A: the placer exists and anchors to the INPUT ------------------------------
check("A1 `_placeSlashMenu` reads the menu, the INPUT and the composer",
      PLACE.startswith("function _placeSlashMenu()")
      and '$("slashMenu")' in PLACE and '$("inp")' in PLACE and '$("composer")' in PLACE,
      PLACE[:120])
check("A2 the box hangs off the INPUT's top edge, not the composer card's",
      "const cr = comp.getBoundingClientRect(), ir = inp.getBoundingClientRect();" in PLACE
      and "box.style.bottom = ((cr.bottom - ir.top) / z + gap) + \"px\";" in PLACE,
      "")
check("A3 its height is the room above the input (the header is the ceiling), capped at 46%",
      'const head = document.querySelector("header");' in PLACE
      and "const avail = (ir.top - topLimit) / z - gap - 8;" in PLACE
      and "const cap = Math.round((window.innerHeight / z) * 0.46);" in PLACE
      and "box.style.maxHeight = Math.max(80, Math.min(avail, cap)) + \"px\";" in PLACE,
      "")
check("A4 the visual/layout px trap is divided out (page zoom)",
      'const z = (typeof _pageScale === "function") ? _pageScale() : 1;' in PLACE
      and PLACE.count("/ z") >= 4, PLACE[:120])

# --- B: it runs on every render, and follows the composer + the window ----------
RENDER = between(UI, "function skillsAutocomplete()", "/* JAG-150: movable settings window")
check("B1 every render places it, AFTER the box is shown",
      RENDER.count("_placeSlashMenu();") >= 2
      and RENDER.rfind("_placeSlashMenu();") > RENDER.rfind("box.hidden = false;"), "")
check("B2 the empty / loading states are placed too (they show the box without rows)",
      "_placeSlashMenu();\n    _setSlashSkillsOnly(false);" in RENDER, "")
check("B3 the composer is observed and the window resize re-places it",
      'const _sro = new ResizeObserver(() => _placeSlashMenu());' in UI
      and 'const _compBox = $("composer"); if (_compBox) _sro.observe(_compBox);' in UI
      and 'window.addEventListener("resize", () => _placeSlashMenu());' in UI, "")

# --- C: it paints above the status strip it now overlaps ------------------------
CSBODY = between(UI, ".cs-body { position: absolute;", ".cs-body[hidden]")
check("C1 the menu out-stacks the z-70 status strip (its rows stay pressable)",
      "#slashMenu { padding: 0; border-radius: 10px; z-index: 80; }" in UI
      and ".cs-body { position: absolute; left: 0; right: 0; bottom: calc(100% + 6px);" in UI
      and "z-index: 70;" in CSBODY, CSBODY[-80:])

# --- D: the geometry, EXECUTED (tall window, short window, 125% zoom) ----------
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
const nodes = {};
let headerBox = null, vh = 913, z = 1;
const box = r => ({ getBoundingClientRect: () => r });
const $ = id => nodes[id];
const document = { querySelector: s => (s === "header" && headerBox) ? box(headerBox) : null };
const window = { get innerHeight() { return vh; } };
const _pageScale = () => z;
eval(grab("_placeSlashMenu"));
function run(comp, inp, hb, v, zz) {
  nodes.slashMenu = { hidden: false, style: {} };
  nodes.composer = box(comp); nodes.inp = box(inp);
  headerBox = hb; vh = v; z = zz;
  _placeSlashMenu();
  const s = nodes.slashMenu.style, px = k => parseFloat(s[k]);
  const limit = (hb && hb.height && hb.bottom < inp.top) ? hb.bottom : 8;
  const gap = 6;
  const menuBottom = comp.bottom - px("bottom") * z;   // visual px
  const menuTop = menuBottom - px("maxHeight") * z;
  return {
    left: +px("left").toFixed(2), right: +px("right").toFixed(2),
    bottom: +px("bottom").toFixed(2), maxH: +px("maxHeight").toFixed(2),
    gapPx: +(inp.top - menuBottom).toFixed(2),
    insideTop: menuTop >= limit + 8 - 0.5,
    insideBottom: menuBottom <= inp.top + 0.5,
  };
}
const comp = { top: 716, bottom: 901, left: 239, right: 823, height: 186, width: 584 };
const inp = { top: 806, bottom: 846, left: 250, right: 812, height: 40, width: 562 };
const compS = { top: 423, bottom: 608, left: 234, right: 666, height: 186, width: 432 };
const inpS = { top: 513, bottom: 553, left: 245, right: 655, height: 40, width: 410 };
const compZ = { top: 895, bottom: 1126, left: 299, right: 1029, height: 231, width: 730 };
const inpZ = { top: 1007, bottom: 1057, left: 312, right: 1015, height: 50, width: 703 };
console.log(JSON.stringify({
  tall: run(comp, inp, null, 913, 1),
  short: run(compS, inpS, { height: 52, bottom: 52, top: 0 }, 620, 1),
  zoom: run(compZ, inpZ, { height: 65, bottom: 65, top: 0 }, 1141, 1.25),
  hidden: (() => { nodes.slashMenu = { hidden: true, style: {} };
                   nodes.composer = box(comp); nodes.inp = box(inp);
                   _placeSlashMenu(); return Object.keys(nodes.slashMenu.style).length; })(),
}));
"""
    tmp = tempfile.mkdtemp(prefix="v1497_")
    jsfile = os.path.join(tmp, "place.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, _spa_tmp(REPO)],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    tall, short, zoom = J.get("tall") or {}, J.get("short") or {}, J.get("zoom") or {}
    check("D1 tall window: the menu sits 6px above the INPUT, aligned to it",
          tall.get("gapPx") == 6 and tall.get("left") == 11 and tall.get("right") == 11
          and tall.get("maxH") == 420, str(tall))
    check("D2 tall window: it stays inside the window (46% cap, not more)",
          tall.get("insideTop") is True and tall.get("insideBottom") is True,
          str(tall))
    check("D3 short window: the height shrinks to the room above the input (no clipping)",
          short.get("maxH") == 285 and short.get("maxH") < tall.get("maxH", 0)
          and short.get("insideTop") is True and short.get("gapPx") == 6, str(short))
    check("D4 125% zoom: the same geometry in layout px (rects are visual px)",
          abs(zoom.get("bottom", 0) - 101.2) < 0.2 and abs(zoom.get("left", 0) - 10.4) < 0.2
          and zoom.get("maxH") == 420 and zoom.get("insideTop") is True, str(zoom))
    check("D5 a hidden menu is left untouched",
          J.get("hidden") == 0, str(J.get("hidden")))
else:
    print("SKIP D: node is not installed (the placement cannot be executed here)")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
