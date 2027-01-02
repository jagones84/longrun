#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (every Settings menu is as wide as its content, not as wide as the panel.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""caa99cefec52 — every Settings menu is as wide as its content, not as wide as the panel.

Source (operator): "ma poi in generale tutti i menu sono poco compatti, super
larghi .. non mi sta benissimo".

Measured live before the change: the window restored a saved 850px, the main
column was 640px, and every control had been built to FILL it — a 577px select
for the value `openrouter:z-ai/glm-5.3-flash`, a 577px box for the number `2`,
a 577px field for a skill filter. The panel was a landing page, not a panel.

Contract:
  A) a Settings control stops stretching at a content width (340px);
  B) a number stops much earlier (110px) and keeps a usable minimum;
  C) a textarea KEEPS the full width — its content is long text;
  D) checkboxes / radios / ranges are untouched by the width cap;
  E) the rule is scoped to Settings, so the chat composer and the Inspector
     keep their own sizing;
  F) a saved window size is clamped to the design width, so an older roomy
     layout cannot re-inflate every field.

Deterministic: static contract checks on webui/index.html. No server, no model.
Run: python3 tests/acceptance/caa99cefec52_settings_density.py
"""
import os
import sys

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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO)

# ---- A/B/C/D. the density rule ----------------------------------------------
RULE = "#swMain select,\n  #swMain input:not([type=checkbox]):not([type=radio]):not([type=range]),\n  #swMain .u-w100:not(textarea) { max-width: 340px; min-width: min(160px, 100%); }"
check("A1 selects and text inputs cap at a content width",
      RULE in ui and "max-width: 340px" in ui)
check("B1 numbers cap at 110px with a usable minimum",
      # d7acd3275bf7: the rule must repeat the `:not(...)` chain, otherwise the 160px
      # control minimum above outranks it and a count box keeps stretching
      # (live: "max sources" wrapped because its 160px input squeezed the label).
      "#swMain input[type=number]:not([type=checkbox]):not([type=radio]):not([type=range]) {\n    max-width: 110px; min-width: 72px; }" in ui)
check("C1 a textarea is excluded from the cap (its content IS long text)",
      "#swMain .u-w100:not(textarea)" in ui)
check("D1 checkbox / radio / range keep their intrinsic size",
      ":not([type=checkbox]):not([type=radio]):not([type=range])" in ui)
check("E1 the cap is scoped to the Settings main column",
      ui.count("#swMain select,") == 1
      and "#composer" not in ui.split("#swMain select,")[1].split("}")[0])

# ---- F. the window cannot re-inflate ---------------------------------------
check("F1 a saved window width is clamped to the design width",
      "w.style.width = Math.min(pos.w, innerWidth, 760) + \"px\";" in ui)
check("F2 the clamp keeps the phone case working (innerWidth is still a bound)",
      'const w = settingsWin();' in ui
      and "if (pos.h) w.style.height = Math.min(pos.h, innerHeight) + \"px\";" in ui)

# ---- the two panels that carry the most fields still cap ------------------
check("G1 the generated settings forms inherit the cap (they live in #swMain)",
      'id="swMain"' in ui and "_setFieldEl" in ui)
check("G2 the obsolete duplicate select rule is gone",
      "#swMain .card select.u-w100 { max-width: 340px; text-overflow: ellipsis; }" not in ui)

# ---- H. no prose paragraph left inside a Settings card -----------------------
PARAS = [
    # 2026-12-18: the auto-toggle's description was reworded (the "automate this
    # section with Architect" tooltip replaced the old visible "Stateless system
    # automation agent" paragraph). Same fact, current copy.
    "Automate this section with Architect (stateless system automation)",
    # 2026-12-05: the row is now "Deep-search model · web → notebook" and its tooltip
    # names the deep-search surface (the Research wording is gone).
    "Model that writes the cited summary for deep search",
    "Semantic vectors for the codebase",
    "One topic bar, two modes",
    "Manual sources for the selected notebook",
]
for i, text in enumerate(PARAS, 1):
    check("H%d the explanation of %r is a tooltip, not a paragraph" % (i, text[:28]),
          'class="remaining u-m006"' not in ui and ('title="' + text) in ui,
          text[:28])

print("---")
passed = sum(results)
print("\nv650: %d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
