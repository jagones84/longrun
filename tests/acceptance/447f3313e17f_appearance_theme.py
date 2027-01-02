#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Appearance: themes + compaction model in the chat menu + panel handles (JAG-352/353).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""447f3313e17f — Appearance: themes + compaction model in the chat menu + panel handles (JAG-352/353).

Static guards for the WebUI/Bridge work:
  A) five English themes with real CSS token blocks (no "Sabbia");
  B) an Appearance settings category renders a swatch grid and persists the choice;
  C) the theme is applied PRE-PAINT (no flash) in BOTH the main app and Bridge;
  D) a "bolder text" preference;
  E) the chat model menu carries the compaction-model control (POST /api/routing);
  F) panel collapse is a circular handle on the border (topbar icon buttons gone);
  G) the composer bar is token-driven (contrast on light themes);
  H) the deck is renamed Bridge.

Deterministic, no model/browser. Run: python3 tests/acceptance/447f3313e17f_appearance_theme.py
"""
import os
import sys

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

HTML = _read_spa(REPO)
ORBIT = _read_deck(REPO)
API = open(os.path.join(REPO, "src", "longrun", "orbit", "api.py"), encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- A: themes ---------------------------------------------------------------
# 2026-12-10 INTENT CHANGE (operator: darker sand/celestial/sakura + 3 new
# impeccable-inspired themes): 9 -> 12 themes; sand/celestial/sakura grounds
# deepened; kinpaku/instrument/verdigris added.
check("A1 twelve themes defined (English names)",
      all(s in HTML for s in ('id: "indigo"', 'id: "dark"', 'id: "midnight"',
                              'id: "forest"', 'id: "sand"', 'id: "sepia"',
                              'id: "celestial"', 'id: "sakura"', 'id: "haze"',
                              'id: "kinpaku"', 'id: "instrument"',
                              'id: "verdigris"')), "")
check("A2 no Italian theme name remains",
      "Sabbia" not in HTML and "sabbia" not in HTML, "")
check("A3 a real token block per theme",
      all(s in HTML for s in ('html[data-theme="dark"]', 'html[data-theme="midnight"]',
                              'html[data-theme="forest"]', 'html[data-theme="sand"]',
                              'html[data-theme="sepia"]', 'html[data-theme="celestial"]',
                              'html[data-theme="sakura"]', 'html[data-theme="haze"]',
                              'html[data-theme="kinpaku"]',
                              'html[data-theme="instrument"]',
                              'html[data-theme="verdigris"]')), "")
check("A4 Sand is a deeper dune pastel (no longer the old grey-beige)",
      # 2026-12-10 INTENT CHANGE: --bg #d9d1c0 -> #c9b68f.
      "--bg: #c9b68f" in HTML and "--bg: #d9d1c0" not in HTML, "")
check("A5 Sand and Sepia are no longer identical",
      "--bg: #c9b68f" in HTML and "--bg: #16120c" in HTML, "")
check("A6 four light themes (Sand + Celestial + Sakura + Kinpaku)",
      HTML.count("color-scheme: light") == 4, str(HTML.count("color-scheme: light")))

# --- B: Appearance settings + persistence -----------------------------------
check("B1 an Appearance settings category exists",
      '["appearance", "Appearance"]' in HTML, "")
check("B2 swatch grid + applyTheme persist the choice",
      'id="themeGrid"' in HTML and "function applyTheme" in HTML
      and 'localStorage.setItem("sf_theme", id)' in HTML, "")
check("B3 settingsCategory wires the appearance panel",
      'else if (name === "appearance")' in HTML and "renderThemeGrid()" in HTML, "")

# --- C: pre-paint (no flash), main app + Bridge -----------------------------
check("C1 the main app applies the saved theme before paint",
      'localStorage.getItem("sf_theme") || "indigo"' in HTML and "dataset.theme = t" in HTML, "")
check("C2 Bridge applies the same saved theme before paint",
      'localStorage.getItem("sf_theme")' in ORBIT and "dataset.theme=_t" in ORBIT, "")

# --- D: bolder text ---------------------------------------------------------
check("D1 a bolder-text preference exists",
      'html.bold-text body' in HTML and 'id="boldText"' in HTML
      and "function applyBold" in HTML, "")
check("D2 bolder-text OFF is a real normal baseline (chrome labels not bold)",
      "html:not(.bold-text) .sess .t" in HTML
      and "html:not(.bold-text) button.primary" in HTML, "")
# JAG-389: the session row is compact — the NAME is on its OWN full-width line
# below the badges (never truncated) and the meta rides the badge line, pushed right.
# 2026-11-22 ROUND 172 (operator: *"nel LH panel sessions le cose stanno tutte in una
# riga, non andare accapo con l'ID agent e il contesto"*): ONE row, the name truncates.
check("D3 the session row is ONE line (name · A-id · ring · age)",
      ".sess { display: flex; flex-wrap: nowrap;" in HTML
      and ".sess .t { flex: 1 1 auto;" in HTML and ".sess .col" not in HTML, "")
check("D4 the meta (msgs · age) rides the badge line, pushed right",
      ".sess .n { margin-left: auto" in HTML, "")

# --- E: compaction model in the chat model menu -----------------------------
check("E1 the model menu renders the compaction bar",
      'className = "mm-bar"' in HTML, "")
check("E2 selecting a model in compact mode pins the summarizer",
      "function chooseCompactionModel" in HTML
      and 'roles: { summarizer: { model: ref } }' in HTML, "")
# 2026-12-08: the boot deferral split the top-level calls into two groups (critical
# `loadSessions(); loadCtx(); loadSkills();` then an idle-tick `loadImprovement();
# loadRole(); loadCompactionRef(); loadCosts();`). The compaction ref is STILL loaded at
# boot — it just moved to the second group — so the pin follows the real call site instead
# of the old adjacency with loadSkills().
check("E3 the current compaction ref is loaded at boot",
      "function loadCompactionRef" in HTML
      and "loadImprovement(); loadRole(); loadCompactionRef();" in HTML, "")

# --- F: pane toggles live in the TOPBAR (2026-11-08: the floating edge arrows are
#     gone — the operator asked for Trae-style toggles "on top") --------------------
check("F1 there is no legacy toggle pair from the first shell",
      'id="toggle-left"' not in HTML and 'id="toggle-right"' not in HTML, "")
check("F2 the two pane toggles are topbar buttons, one per pane",
      'id="paneLeftBtn"' in HTML and 'id="paneRightBtn"' in HTML
      and '<button class="ghost pane-tog" id="paneLeftBtn"' in HTML
      and '<button class="ghost pane-tog" id="paneRightBtn"' in HTML
      and '<span class="pane-tog-grp">' in HTML, "")
check("F3 each toggle reports its OWN pane through aria-pressed",
      'L.setAttribute("aria-pressed", _panelShown(\'[data-col="sessions"]\') ? "true" : "false")' in HTML
      and 'R.setAttribute("aria-pressed", _panelShown(\'[data-col="context"]\') ? "true" : "false")' in HTML, "")
check("F3b the toggles are FRAMELESS (Trae look: bare glyph, no box, filled side)",
      "#topbar .pane-tog { width: 26px; height: 26px; min-height: 26px; padding: 0;" in HTML
      and "border: 0; background: transparent; box-shadow: none;" in HTML
      and '#topbar .pane-tog[aria-pressed="true"] .pt-pane { opacity: .95; }' in HTML
      and '<span class="pane-tog-grp">' in HTML
      and "padding-right: 6px; border-right: 1px solid var(--line);" in HTML, "")
check("F4 the floating edge arrows are gone for good",
      'id="handle-left"' not in HTML and 'id="handle-right"' not in HTML
      and ".edge-handle {" not in HTML, "")
check("F5 the toggle behaviour is preserved (collapsed/show + resize)",
      "function toggleLeftPanel" in HTML and "function toggleRightPanel" in HTML
      and "collapsed-left" in HTML and "collapsed-right" in HTML, "")
check("F6 the collapsed panes are remembered across a reload",
      "function _persistPanes" in HTML and 'localStorage.setItem("sf_panes"' in HTML
      and "function _restorePanes" in HTML and "_restorePanes();" in HTML, "")
check("F7 an ordinary button needs no press guard",
      '$("paneLeftBtn").onclick = () => toggleLeftPanel();' in HTML
      and '$("paneRightBtn").onclick = () => toggleRightPanel();' in HTML, "")

# --- G: composer contrast ---------------------------------------------------
check("G1 the composer background is token-driven",
      "--composer:" in HTML and "#composer { background: var(--composer); }" in HTML, "")
check("G2 Sand gives the composer a light background; dark themes stay dark",
      # 2026-12-10 INTENT CHANGE: sand composer #e6dfcf -> #d8c8a6.
      "--composer: #d8c8a6" in HTML and "--composer: #221c14" in HTML, "")

# --- H: the deck is renamed Control (top-level tabs) ------------------------
check("H1 the WebUI has top-level Sessions + Control tabs",
      # 2026-11-15 (operator): the tabs are icon-only at every width, so their identity
      # is the id + accessible name, not a text node inside the anchor.
      'id="tabSessions"' in HTML and 'id="tabControl"' in HTML
      and 'aria-label="sessions"' in HTML and 'aria-label="control deck"' in HTML
      and "location.href='/orbit'" in HTML, "")
check("H2 the Control page title + its active tab",
      "<title>Control · Longrun beta</title>" in ORBIT and ">Control</span>" in ORBIT
      and ">Sessions</a>" in ORBIT, "")
check("H3 the API fallback page says Control",
      "Control beta" in API, "")

# --- I: Bridge is themed too ------------------------------------------------
# 2026-12-10 INTENT CHANGE: + kinpaku/instrument/verdigris mirror blocks.
check("I1 Bridge carries the per-theme token override blocks",
      all(s in ORBIT for s in ('html[data-theme="sand"]', 'html[data-theme="midnight"]',
                               'html[data-theme="forest"]', 'html[data-theme="sepia"]',
                               'html[data-theme="celestial"]', 'html[data-theme="sakura"]',
                               'html[data-theme="haze"]', 'html[data-theme="kinpaku"]',
                               'html[data-theme="instrument"]',
                               'html[data-theme="verdigris"]')), "")
check("I2 Bridge re-points its hardcoded dark bits at tokens",
      ".cbody{background:var(--cbody)}" in ORBIT and ".cnode text{fill:var(--linktext)}" in ORBIT, "")

# --- J: minimal GUI copy + a real bolder-text (JAG-356) ---------------------
check("J1 the instructional paragraphs are gone from the panels/subwindows",
      "This panel is the persistent view of the plan" not in HTML
      and "Known servers, ready to use" not in HTML
      and "Each model is <code>id</code> or" not in HTML
      and "Stored in <code>localStorage</code> (key <code>sf_token</code>)" not in HTML
      and "the session will be bound to this folder" not in HTML, "")
check("J2 the Harness tab keeps its detailed explanations",
      "keeps long jobs alive without getting stuck forever" in HTML
      and "applies them only if it passes" in HTML, "")
check("J3 bolder text bumps the app chrome, never the transcript body",
      # 2026-11-22 (operator: "perché il testo di risposta è BOLD di default?"): the
      # preference no longer reaches `.bubble`; the answer/thought body is pinned at 400.
      "html.bold-text body, html.bold-text .card" in HTML
      and "html.bold-text input," in HTML and "font-weight: 600" in HTML
      and "html.bold-text body, html.bold-text .bubble" not in HTML
      and "html.bold-text .bubble p" not in HTML
      and "font-size: 12.5px; font-weight: 400; line-height: 1.55;" in HTML, "")

# --- K: handles stay glued + the collapsed session name (JAG-357/358) --------
check("K1 the pane state is repainted while a panel is being resized",
      "_paintPaneState();   // keep the pane toggles honest while the width moves" in HTML
      and "new ResizeObserver(() => _paintPaneState())" in HTML, "")
check("K2 a collapsed panel drops its resize grip",
      "body.collapsed-left #resize-left, body.collapsed-right #resize-right { display: none; }" in HTML, "")
check("K3 the active session name shows in the topbar whenever the panel is off screen",
      'id="sessBadge"' in HTML and "function updateSessBadge" in HTML
      and "!_panelShown('[data-col=\"sessions\"]')" in HTML, "")
check("K4 the drawer grips compensate the real page scale (engine-agnostic)",
      "function _pageScale" in HTML and "p.getBoundingClientRect().left / 100" in HTML
      and "const z = _pageScale();" in HTML, "")
check("K5 a zoom change re-glues the grips",
      "_settleHandles();    // JAG-358: a zoom change rescales the page" in HTML, "")
check("K6 a panel parked off screen is not treated as shown",
      "r.right > 1 && r.left < _vw() - 1" in HTML, "")
check("K7 the toggle thresholds match the CSS overlays (900 / 1100)",
      '_overlayLeft() ? "show-left" : "collapsed-left"' in HTML
      and '_overlayRight() ? "show-right" : "collapsed-right"' in HTML
      and "return _vw() <= 900" in HTML
      and "return _vw() <= 1100" in HTML, "")

# --- L: the side panels are OPAQUE (JAG-391) --------------------------------
# `aside { background: var(--aside); }` paints BOTH the left sessions panel and the
# right inspector rail. A translucent --aside let the chat bleed through the panel
# (the user reported the right rail as "transparent"). Every theme must use a SOLID
# colour for the token — no alpha channel — so the panels read as real surfaces.
# 2026-12-10 INTENT CHANGE: 9 -> 12 solid panel tokens (3 new themes).
check("L1 the panel token is a solid colour (no alpha) in every theme",
      "--aside: rgba(" not in HTML and HTML.count("--aside: #") == 12,
      str(HTML.count("--aside: #")))
check("L2 both panels paint from that token",
      "aside { background: var(--aside); }" in HTML, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

