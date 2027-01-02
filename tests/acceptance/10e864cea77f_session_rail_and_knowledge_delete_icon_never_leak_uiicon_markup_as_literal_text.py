#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (session rail and knowledge icons never leak as literal text.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""10e864cea77f — session rail and knowledge icons never leak as literal text.

WHY: 2026-12-13 the new drawn icons (`pin`, `trash`) were spliced into four
strings with `"`-quoting instead of a concatenation/`${…}` — the SOURCE of a
`uiIcon("pin")`/`uiIcon("trash")` call was baked INTO the string and painted as
text. The operator's screenshot showed session rows reading
`" + uiIcon("pin") + "Telegram` and notebook delete buttons reading
`" + uiIcon("trash") + "</button>`. The Pinned group header was worse: it passed
the drawn svg through `esc()`, so the whole `<svg …>` source appeared above the
list. Both are the same class b8c917a6eb93 (A6) already bans for the `/` menu:
our OWN drawn icon must render as markup, never as its source text.

Deterministic: static contract on the extracted SPA. No server, no model, no net.
Run: python3 tests/acceptance/10e864cea77f_session_rail_and_knowledge_delete_icon_never_leak_uiicon_markup_as_literal_text.py
"""
import io
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read_spa(root):
    """index.html plus the ordered /assets/app/*.js + the stylesheet, as one string."""
    with io.open(os.path.join(root, "webui", "index.html"), encoding="utf-8") as f:
        html = f.read()
    parts = [html]
    refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', html)
    for rel in refs:
        if not (rel.endswith(".css") or "/assets/app/" in rel):
            continue
        p = os.path.join(root, "webui", rel.lstrip("/"))
        if os.path.exists(p):
            with io.open(p, encoding="utf-8") as f:
                parts.append(f.read())
    return "\n".join(parts)


spa = _read_spa(REPO)

# --- A: the leaked concatenation never reappears ------------------------------
# A leaked site always has a `"` immediately before ` + uiIcon(` (inside a
# string); a LEGIT concatenation has a `'` there (`'…>' + uiIcon(…)`).
check("A1 no `\">\" + uiIcon(` leak inside a string",
      '">" + uiIcon(' not in spa,
      "found %d" % spa.count('">" + uiIcon('))

# --- B: the corrected call sites ---------------------------------------------
check("B1 the pinned-row prefix is a real concatenation",
      '\'<span class="pin" title="pinned session">\' + uiIcon("pin") + \'</span>\'' in spa)
check("B2 the system-session pin button interpolates the icon",
      '${uiIcon("pin")} Pinned (permanent)' in spa)
check("B3 both notebook delete buttons concatenate the trash icon",
      spa.count('+ uiIcon("trash") + \'</button>') >= 2)

# --- C: the group header renders the drawn symbol, never its source ----------
check("C1 the group symbol goes through the normaliser",
      spa.count("iconHTML(g.symbol)") >= 2)
check("C2 the group symbol is no longer escaped as text",
      "esc(g.symbol)" not in spa)

# --- D: the normaliser's contract (the pin svg passes through, text is safe) --
if shutil.which("node"):
    js = r"""
const _core = require("fs").readFileSync(process.argv[1], "utf8");
function grab(re){ const m = _core.match(re); return m ? m[0] : ""; }
function grabConst(n){ return grab(new RegExp("const " + n + " = \\{[\\s\\S]*?\\n\\};")); }
function grabFn(n){ return grab(new RegExp("function " + n + "\\([\\s\\S]*?\\n\\}")); }
function esc(s){ return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
eval(grabConst("UI_ICON").replace("const ", "var "));
eval(grabConst("_ICON_EMOJI").replace("const ", "var "));
eval("var _ICON_SVG = Object.keys(UI_ICON).map(k => UI_ICON[k]);");
var uiIcon = function(name) { return UI_ICON[name] || ""; };
eval(grabFn("iconHTML").replace("function iconHTML", "var iconHTML = function"));
const out = {
  passesOurSvg: iconHTML(uiIcon("pin")) === UI_ICON.pin,
  escapesText: iconHTML("<script>").indexOf("&lt;script&gt;") === 0,
  emojiMaps: iconHTML("\uD83D\uDCC1") === UI_ICON.folder,
};
process.stdout.write(JSON.stringify(out));
"""
    core = os.path.join(REPO, "webui", "assets", "app", "01-core.js")
    r = subprocess.run(["node", "-e", js, core], capture_output=True, text=True)
    try:
        import json
        d = json.loads(r.stdout)
    except Exception:
        d = {}
    check("D1 iconHTML passes OUR drawn svg through unchanged", d.get("passesOurSvg") is True, r.stdout[:200])
    check("D2 iconHTML still escapes unknown markup as text", d.get("escapesText") is True)
    check("D3 iconHTML still normalises a legacy emoji", d.get("emojiMaps") is True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
