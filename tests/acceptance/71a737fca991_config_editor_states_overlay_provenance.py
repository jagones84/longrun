#!/usr/bin/env python3
"""71a737fca991 — config_editor_states_overlay_provenance

WHY: measured 2026-12-13 from the operator. Settings ▸ Config opened
`config/compaction.yaml` and showed `trigger_pct: 70`, `target_pct: 30`,
`keep_recent: 4`, while Settings ▸ Compaction showed 72 / 55 / 14 — because the
card saves into `config/compaction.local.yaml`, which the runtime merges ON TOP.
Both surfaces were right; the raw editor never said so, so the operator read it
as 'sync is broken'.

This is a STATIC pin on webui/ (same style as the other webui pins): it reads the
two shipped files as TEXT and asserts the shape of the contract, no browser.
  - the banner SAYS the runtime uses the effective value and the textarea edits
    the winning local overlay (the words that stop the misreading);
  - the code FEATURE-DETECTS `overlay_present` (+ `effective`), so it works
    before and after the backend half lands;
  - with no overlay it renders NOTHING (hidden + emptied — zero visual noise);
  - the banner never writes the textarea or the file (it only states where the
    value comes from).

Run: python3 tests/acceptance/71a737fca991_config_editor_states_overlay_provenance.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JS = os.path.join(REPO, "webui", "assets", "app", "12-settings.js")
HTML = os.path.join(REPO, "webui", "index.html")
CSS = os.path.join(REPO, "webui", "assets", "app.css")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


js = io.open(JS, encoding="utf-8").read()
html = io.open(HTML, encoding="utf-8").read()
css = io.open(CSS, encoding="utf-8").read()

# The banner's own code lives in ONE function; assert over that slice so a match
# elsewhere in the file cannot satisfy the pin.
m = re.search(r"function _cfgOverlayBanner\(r\) \{.*?\n\}", js, re.S)
banner = m.group(0) if m else ""

check("the banner renderer exists", bool(banner), "no _cfgOverlayBanner(r) in 12-settings.js")

# 1. It SAYS which column the runtime uses, in plain words.
for words in ("effective", "shipped", "overridden", "local overlay", "textarea"):
    check("banner text names %r" % words, words in banner.lower(), "absent from the banner")
check("banner says the runtime uses the effective value",
      re.search(r"runtime uses the[^<]*<b>effective</b>|runtime uses .*effective", banner, re.I)
      is not None, "the operator is not told which value wins")
check("banner says the textarea edits the WINNING local overlay",
      re.search(r"textarea", banner, re.I) is not None and
      re.search(r"local overlay", banner, re.I) is not None and
      re.search(r"overlay that wins", banner, re.I) is not None,
      "the operator is not told what the textarea writes")
check("banner names the overlay FILE (overlay_name, with a fallback)",
      "overlay_name" in banner and ".local.yaml" in banner, "no overlay file named")
check("the overridden keys are LISTED shipped -> effective",
      "v.shipped" in banner and "v.effective" in banner and "<ul" in banner,
      "the dotted keys are not listed with both values")
check("the list is capped (cap 8) and says '+N more'",
      "CFG_OVERLAY_MAX" in banner and "slice(0, CFG_OVERLAY_MAX)" in banner
      and "more" in banner, "an unbounded list in a settings panel")
check("the cap is 8", re.search(r"CFG_OVERLAY_MAX = 8\b", js) is not None,
      "CFG_OVERLAY_MAX is not 8")

# 2. FEATURE-DETECT: absent keys must be tolerated, before the backend lands.
check("the banner feature-detects overlay_present AND effective",
      re.search(r"!r\.overlay_present \|\| !r\.effective", banner) is not None,
      "an older backend without those keys would throw or paint junk")
check("the old-backend path hides and EMPTIES the box (renders nothing)",
      re.search(r"box\.hidden = true; box\.innerHTML = \"\"", banner) is not None,
      "zero visual noise on a file with no overlay")
check("the box is hidden by default in the markup",
      re.search(r'id="cfgFileOverlay"[^>]*hidden', html) is not None,
      "the empty div would occupy space before the first load")
check("the banner sits ABOVE the textarea",
      html.find('id="cfgFileOverlay"') != -1 and
      html.find('id="cfgFileOverlay"') < html.find('id="cfgFileText"'),
      "provenance must be read BEFORE the content")
check("the load path feeds the banner from the GET response",
      re.search(r"ta\.value = r\.text;\s*\n\s*_cfgOverlayBanner\(r\);\s*\n\s*_cfgFileLoadedName", js)
      is not None, "the banner is never called with the response")
check("a failed read CLEARS the banner (no stale provenance)",
      "_cfgOverlayBanner(null)" in js, "a stale banner would outlive its file")

# 3. The textarea stays the shipped file: the banner never writes it.
check("the banner never assigns the textarea",
      "cfgFileText" not in banner and "ta.value" not in banner,
      "the banner must not rewrite the file from the provenance")
check("the banner never posts a save (no auto-merge)",
      "/api/config/file" not in banner and "api(" not in banner,
      "an implicit write from a status banner")

# 4. Styling in the sheet's own language, hidden rule included.
check("the CSS block for .cfg-ov exists", ".cfg-ov" in css, "no styling for the banner")
check("the CSS hides the banner explicitly", re.search(r"\.cfg-ov\[hidden\]\s*\{\s*display:\s*none", css)
      is not None, "a hidden div that still paints")

# 5. by_identity rows (providers/mcp) carry in_shipped/in_overlay/source, NOT
# shipped/effective leaf values: rendering v.shipped for them printed
# 'shipped undefined -> effective undefined' (measured live, 2026-12-15).
check("the banner branches on the by_identity row shape",
      "in_shipped" in banner and "in_overlay" in banner,
      "identity rows would render undefined leaf values")
check("the banner states where an identity lives (overlay only / shipped + overlay)",
      "overlay only" in banner and "in shipped" in banner,
      "the operator is not told where the identity lives")
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
