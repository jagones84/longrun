#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the chrome is ONE instrument: monochrome icons, one box, no colour emoji.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b0844a242519 — the chrome is ONE instrument: monochrome icons, one box, no colour emoji.

Source (operator, 2026-11-01): "what is on top that orrible icon? a folder? thats
confusing... in general the settings button and the other on top are not standard
well placed" + "see for any other things to change according to your personal
screenshots in desktop and mobile image view".

Gap analysis (live, before this change):
  * the phone tab bar carried five COLOUR emoji (💬 🗂 ✅ 📊 📡) and each tab was a
    bordered pill, so the bar read as a row of stickers, not navigation;
  * the chat tool rail carried four colour emoji (📖 🎯 🧠 🏷) plus two text glyphs
    (⊞ ⊟) mixed with a painted diagonal bar over 🧠;
  * the composer mic was 🎙 (renders colour on Android);
  * the topbar session badge prefixed its title with 🗂 and, clipped to a sliver,
    rendered as a lone folder glyph — the icon the operator asked about.

Contract:
  A) the bottom tab bar is icon OVER label, one CSS truth, accent on the active tab;
  B) the chat tool rail is monochrome SVG, and the painted "slashed" bar is gone;
  C) the mic is an SVG with an accessible name;
  D) the session badge has no glyph, and its text is the title alone.

Deterministic: static contract checks on webui/index.html. No server, no model.
Run: python3 tests/acceptance/b0844a242519_ui_icons.py
"""
import os
import re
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

TABBAR = ui[ui.index('<div id="tabbar">'):]
TABBAR = TABBAR[:TABBAR.index("</div>")]
TOOLSBAR = ui[ui.index('<aside id="toolsBar"'):]
TOOLSBAR = TOOLSBAR[:TOOLSBAR.index("</aside>")]

# ---- A. the bottom tab bar ----------------------------------------------------
check("A1 seven tabs, each an icon plus a label",
      # 2026-12-10 INTENT CHANGE (operator: phone bar carries Source Control too):
      # chat · sessions · tasks · context · git · feed. Updated, not weakened.
      # 2026-12-16 INTENT CHANGE (operator: "how to open the editor? it's not
      # intuitive"): + editor — the phone bar is the ONE navigation surface, so it
      # names every pane the rail can open. Updated, not weakened.
      TABBAR.count("<button data-tab=") == 7 and TABBAR.count("<svg") == 7
      and TABBAR.count("<span>") == 7)
check("A2 no colour emoji left in the tab bar",
      not re.search("[💬🗂✅📊📡]", TABBAR), "")
# RH-21 (ccf0b0e, 2026-11-03) gave the tab button a SECOND declaration: the landscape
# rail override (36px, icon only). The icon-over-label truth is still declared ONCE —
# the base/mobile rule — so the count is 2 and the FIRST one carries the 48px column shape.
check("A3 the tab button is declared ONCE (icon over label, 48px target)",
      ui.count("#tabbar button {") == 2
      and "flex-direction: column" in ui.split("#tabbar button {")[1].split("}")[0]
      and "min-height: 48px" in ui.split("#tabbar button {")[1].split("}")[0])
check("A4 the active tab is the single accent, not a second frame",
      "#tabbar button.active { color: var(--accent); background: transparent; }" in ui
      and "#tabbar button.active { color: var(--txt); border-color: var(--line-2)" not in ui)
check("A5 the bar keeps the theme token for its own background",
      "background: var(--menubg)" in ui[ui.index("#tabbar {"):ui.index("#tabbar button {")])

# ---- B. the chat tool rail ----------------------------------------------------
# RH-27 (operator, 2026-11-03): 8, not 7 — the settings gear moved into the rail's
# foot (level with the send button), so the static rail markup carries one more SVG.
# 2026-11-03 (later): 11 — the editor toggle (242f25f1c9e8) plus the two pending-state controls
# (26902f99d2e4: changes / approvals), all wearing exactly this anatomy.
check("B1 every rail control is an SVG (9 session/view controls + the 3 menu rows)",
      # 2026-11-07 (operator): the ⋯ and its menu moved INTO the rail's foot (the gear
      # left it for the topbar): 6 session controls + 3 tree controls + ⋯ + 3 menu
      # rows = 13, and every one of them is an SVG (the menu's rows used to carry a
      # colour emoji).
      # 2026-12-10 INTENT CHANGE (operator: it/en above the three dots as an icon):
      # +1 globe icon button (SVG, rail anatomy) and +2 language menu rows. The rows
      # are TEXT — the same pattern as the composer's delivery-mode rows (steer/queue
      # carry no icon either, marked ✓ when chosen) — so buttons are 16, SVGs 14.
      # Updated for this INTENDED change, not weakened: no emoji, no text glyph.
      TOOLSBAR.count("<button") == 16 and TOOLSBAR.count("<svg") == 14)
check("B2 no colour emoji and no box-drawing glyph left in the rail",
      not re.search("[📖🎯🧠🏷⊞⊟↻]", TOOLSBAR), "")
check("B3 the painted diagonal bar is gone (the icon carries the meaning)",
      "#toolsBar button.slashed" not in ui and 'class="ghost slashed"' not in ui)
check("B4 each rail control keeps its accessible name",
      # 2026-12-10: 13 -> 16 with the globe button + its two it/en rows (same change).
      len(re.findall(r"<button[^>]*>", TOOLSBAR)) == 16
      and all("aria-label=" in b and "title=" in b
              for b in re.findall(r"<button[^>]*>", TOOLSBAR)))

# ---- C. the composer mic ------------------------------------------------------
mic = ui[ui.index('id="micBtn"'):]
mic = mic[:mic.index("</button>")]
check("C1 the mic is an SVG, not the colour emoji",
      "<svg" in mic and "🎙" not in mic and 'aria-label="voice input"' in mic)

# ---- D. the topbar session badge ---------------------------------------------
check("D1 the badge shows the title alone (no 🗂 prefix)",
      'if (on) b.textContent = _activeTitle;' in ui and "\\uD83D\\uDDC2" not in ui)
check("D2 a phone hides it (the chat head directly below already names the session)",
      "#sessBadge { display: none !important; }" in ui)

# ---- E. the two topbar actions ----------------------------------------------
# 2026-12-13: the second clause counted the gear's centre circle
# (`<circle cx="12" cy="12" r="3">`) over the WHOLE SPA, expecting exactly ONE.
# The `emoji-ratchet` merge added an `eye:` glyph to the drawn vocabulary
# (`01-core.js`) with the SAME centre-circle geometry, so the count legitimately
# became 2 and the pin went red. Scope the clause to the settings BUTTON: the
# intent — the gear is one monochrome drawn SVG, not a text glyph — is unchanged.
_SETTINGS_BTN = ui[ui.index('id="settingsBtn"'):]
_SETTINGS_BTN = _SETTINGS_BTN[:_SETTINGS_BTN.index("</button>")]
check("E1 settings and search share one monochrome 32px box",
      "#settingsBtn, #palette-open { width: 32px; height: 32px; padding: 0; border-radius: 8px;" in ui
      and "<circle cx=\"12\" cy=\"12\" r=\"3\"" in _SETTINGS_BTN)
PAL = ui[ui.index("function paletteItems() {"):]
PAL = PAL[:PAL.index("\n}\n")]
check("E2 the command palette rows carry no colour glyph (⚙ / 🗂)",
      "\\u2699" not in PAL and "\\uD83D\\uDDC2" not in PAL
      and 'label: "Open settings"' in PAL and 'label: "Settings \\u25B8 "' in PAL)

# ---- F. the two document decisions are two named controls (2026-11-17) -------
# Approving the CONTENT and authorising the IMPLEMENTATION are separate acts, so
# the bar must show which one is missing: ✓ approves, ▶ authorises, ✕ rejects.
DOCBAR = ui[ui.index('<div id="docBar"'):]
DOCBAR = DOCBAR[:DOCBAR.index("</div>")]
check("F1 the bar carries ✓ approve and ▶ implement as separate NAMED buttons",
      'id="docApprove"' in DOCBAR and 'id="docImplement"' in DOCBAR
      and 'aria-label="approve the document"' in DOCBAR
      and 'aria-label="authorise the implementation"' in DOCBAR)
check("F2 Settings carries the auto-approve checkbox, and NO operator-token field",
      'id="apAutoDocs"' in ui and "auto_implement_documents" in ui
      and 'id="apOperator"' not in ui and "X-Longrun-Operator" not in ui
      and "sf_operator" not in ui)

# ---- G. ONE glyph size for an icon control (2026-12-31) -----------------------
# Operator: *"in mobile le icone di +, x etcetera devono essere corrette di dimensione,
# cosi come tutte le icone"* and *"…la X di chiusura e l'icona ingranaggio troppo
# piccole, soprattutto in mobile"*. Measured live 2026-12-31: the gear SVG was the ONLY
# topbar icon under the set's 17px (16px), and every close/plus control drawn as a TEXT
# glyph (`＋ ✕ ×` — `#plusBtn` 12px, settings ✕ 11.5px, deck ✕ 11px, `.cs-x` 12px,
# `.gb-x` 11px) kept its own button font inside a 26–30px box, so it read as a speck.
check("G1 the gear carries the topbar set's 17px glyph",
      "#settingsBtn svg { width: 17px; height: 17px; }" in ui)
check("G2 ONE rule gives every text-glyph icon control the icon set's 16px",
      "#composerBar #plusBtn, #panelView #pvClose, #pvWin .pv-btn," in ui
      and ".gb-editor-hd .gb-x, .gb-verdict .gb-x, .brbtn { font-size: 16px; line-height: 1; }" in ui)
# The phone tiers gave EVERY topbar control `min-width` (the box may not be squashed) —
# except the three status pills, which alone had none, so under any squeeze they collapsed
# to slivers (measured on a phone-sized bar: sandbox 9px, approvals 16px, remains 18px
# instead of their 30px box). Same rule as their neighbours now.
check("G3 the phone tiers pin the status pills to their box size too",
      re.search(r"#topbar #sbxPill, #topbar #apprPill \{[^}]*min-width: 30px", ui) is not None
      and re.search(r"#topbar #remainsPill \{ width: 30px; min-width: 30px", ui) is not None)

print("---\n\nv763: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
