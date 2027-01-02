#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the drawn-icon vocabulary and the full-border status bars.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b8c917a6eb93 — the drawn-icon vocabulary and the full-border status bars.

Two operator-visible chrome fixes, both from the "graphics" round (2026-12-02):

  A. ONE drawn-icon vocabulary. 4872b8b231d7 queued the 🧱/🗺/📐/🧩/🔌 chrome group ("an icon
     is not an emoji"); this ships it — a shared `uiIcon(name)` + `iconHTML(v)` in the
     shell normalises BOTH a name and the legacy emoji (the `/` catalogue still arrives
     from the server as emoji) to the SAME inline svg. The five glyphs leave the shell.
  B. The goal / plan status bars drop the one-sided accent bar (craft-floor "refuse")
     for a FULL accent-tinted border; the state keeps travelling on border-color and the
     leading state icon, never on the left edge alone.

Deterministic: static contract on webui/index.html. No server, no model, no net.
Run: python3 tests/acceptance/b8c917a6eb93_ui_icon_and_status_bars.py
"""
import json
import os
import shutil
import subprocess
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

UI = os.path.join(REPO, "webui", "index.html")
TMP = tempfile.mkdtemp(prefix="sf-v1480-")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO)

# ---------------- A: the shared drawn-icon vocabulary ----------------
check("A1 the icon vocabulary is declared once (UI_ICON + uiIcon + iconHTML)",
      "const UI_ICON = {" in ui
      and 'function uiIcon(name) { return UI_ICON[name] || ""; }' in ui
      and "function iconHTML(v) {" in ui)
check("A2 iconHTML normalises BOTH a name and the legacy emoji to the same svg",
      "const _ICON_EMOJI = {" in ui
      and "const name = UI_ICON[v] ? v : _ICON_EMOJI[v];" in ui)
check("A3 the palette / menus / doc cards use the vocabulary",
      'icon: uiIcon("map")' in ui and 'icon: uiIcon("ruler")' in ui
      and 'icon: uiIcon("box")' in ui and 'icon: uiIcon("puzzle")' in ui
      and 'uiIcon("plug")' in ui
      and 'uiIcon("box") + \' Plugins…' in ui)

# the five chrome glyphs LEFT the shell; 🗺/🧩 survive ONLY in the two event-log lines.
check("A4 the 🧱 📐 🔌 chrome glyphs are gone from the shell",
      "\U0001F9F1" not in ui and "\U0001F4D0" not in ui and "\U0001F50C" not in ui)
check("A5 🗺 and 🧩 survive only as the two event-log lines (content, not chrome)",
      ui.count("\U0001F5FA") == 1 and ui.count("\U0001F9E9") == 1
      and 'push("\U0001F5FA plan updated")' in ui
      and 'push("\U0001F9E9 task graph' in ui)

# ---------------- A6/A7: a drawn icon handed over is NOT re-escaped --------------
# The `/` catalogue stores `uiIcon("map")` (markup) while the server sends emoji; the
# normaliser must accept all three forms, or typing `/` paints the whole `<svg …>`
# source into the popover (operator 2026-12-02: "horrible noise").
check("A6 iconHTML passes OUR OWN drawn icons through (never escapes them as text)",
      "const _ICON_SVG = Object.keys(UI_ICON).map(k => UI_ICON[k]);" in ui
      and "if (_ICON_SVG.indexOf(v) >= 0) return v;" in ui)
if shutil.which("node"):
    _js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grabFn(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
function grabConst(name) {
  const i = src.indexOf("const " + name + " = {");
  if (i < 0) throw new Error("missing " + name);
  return src.slice(i, src.indexOf("\n};", i) + 3);
}
function grabLine(prefix) {
  const i = src.indexOf(prefix);
  if (i < 0) throw new Error("missing " + prefix);
  return src.slice(i, src.indexOf("\n", i));
}
const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
  .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
eval(grabConst("UI_ICON").replace("const ", "var "));
eval(grabConst("_ICON_EMOJI").replace("const ", "var "));
eval(grabLine("const _ICON_SVG").replace("const ", "var "));
eval(grabFn("uiIcon"));
eval(grabFn("iconHTML"));
console.log(JSON.stringify({
  byName: iconHTML("map") === UI_ICON.map,
  byMarkup: iconHTML(uiIcon("map")) === UI_ICON.map,
  byEmoji: iconHTML("\uD83D\uDDFA") === UI_ICON.map,
  markupIsSvg: iconHTML(uiIcon("puzzle")).indexOf("<svg") === 0,
  unknownSvgEscaped: iconHTML('<svg onload="alert(1)">').indexOf("<svg") !== 0,
  plain: iconHTML("/") === "/",
}));
"""
    _jsfile = os.path.join(TMP, "icons.js")
    with open(_jsfile, "w", encoding="utf-8") as f:
        f.write(_js)
    _p = subprocess.run(["node", _jsfile, _spa_tmp(REPO)], capture_output=True, text=True, timeout=60)
    try:
        I = json.loads(_p.stdout.strip() or "{}")
    except ValueError:
        I = {}
    check("A7 iconHTML, EXECUTED: name, markup and legacy emoji all reach the same svg",
          bool(I) and I.get("byName") and I.get("byMarkup") and I.get("byEmoji")
          and I.get("markupIsSvg"), (_p.stderr or _p.stdout)[:200])
    check("A8 a foreign `<svg …>` is still escaped (a plugin manifest cannot inject)",
          I.get("unknownSvgEscaped") is True and I.get("plain") is True, str(I)[:160])
else:
    print("SKIP A7/A8: node is not installed (the normaliser cannot be executed here)")

# ---------------- B: the status bars use a FULL accent border ----------------
check("B1 the goal bar carries a full accent-tinted border, not a one-sided bar",
      "#goalBar { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; padding: 6px 10px;\n"
      "    border: 1px solid color-mix(in srgb, var(--acc) 34%, var(--line)); border-radius: 10px;" in ui)
check("B2 the plan/spec bar matches the goal bar",
      "#docBar { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; padding: 6px 10px;\n"
      "    border: 1px solid color-mix(in srgb, var(--acc) 34%, var(--line)); border-radius: 10px;" in ui)
check("B3 the transcript document card matches too",
      ".docCard { border: 1px solid color-mix(in srgb, var(--acc) 34%, var(--line));" in ui)
check("B4 the state rides on the FULL border, not the left edge",
      "#goalBar.paused { border-color: color-mix(in srgb, var(--warn) 48%, var(--line));" in ui
      and "#docBar.approved { border-color: color-mix(in srgb, var(--ok) 48%, var(--line));" in ui)
check("B5 the old one-sided bar is gone from the three bar rules",
      "#goalBar.paused { border-left-color: var(--warn);" not in ui
      and ".docCard { border: 1px solid var(--line); border-left: 2px solid var(--acc);" not in ui
      and "#docBar.approved { border-left-color: var(--ok);" not in ui)

print("---")
ok = sum(results)
print("\nv1480: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
