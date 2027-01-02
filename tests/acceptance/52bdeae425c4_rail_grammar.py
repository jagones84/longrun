#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (ONE rail grammar: same head, movable + collapsed-by-default views.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""52bdeae425c4 — ONE rail grammar: same head, movable + collapsed-by-default views.

Operator, verbatim: *"no mi piace ancora RH panel non è il massimo, apri tutti i
menu vedi che roba vanno collassati … la barra sessions in alto è troppo grande e
non è simile a inspector, scegli una grafica e ripetila ovunque … i menu dell'RH
panel devono essere spostabili (come le sessioni), tutto collassabile"*.

Contract:
  A) both rails share ONE head metric (`--rail-hd`) and ONE row metric
     (`--rail-row`), and the sessions toolbar stops being a second big band;
  B) every inspector section starts COLLAPSED except Plan, and the collapsed row
     still carries its status summary;
  C) the stored "everything open" state is migrated ONCE, so the new default
     actually reaches the operator;
  D) inspector views are draggable to reorder on the shared DragSort engine and
     the order persists;
  E) the pins the old tests rely on survive (head/toolbar markup, ▲▼ controls);
  F) RH-1/RH-2/RH-14 (2026-11-02/03) — the inspector has the SAME anatomy as the
     sessions rail: a FIXED head on the same surface with the one hairline directly
     under the title. RH-14 moved the scroll OUT of `.insp-list` and onto the PANEL
     itself (`[data-col="context"]`), so the scrollbar runs the whole panel height
     on its right edge, and pinned the head with `position: sticky`.

Deterministic: source contracts only. No browser, no server, no model.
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

UI = _read_spa(REPO)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A: one head, one row ----------------------------------------------------
# 2026-11-22 (round 183): the operator asked for less vertical waste in the sessions
# rail. The head is one 24px control row, so its metric dropped 36px → 28px.
check("A1 the two rail heads are declared together and share one height token",
      ":root { --rail-hd: 28px; --rail-row: 29px;" in UI
      and "aside .rail-head, #inspector .insp-tools {" in UI
      and "height: var(--rail-hd)" in UI)
check("A2 both heads use the same label typography (11px, spaced, uppercase)",
      "aside .rail-head h2, #inspector .insp-tools h2 {" in UI
      and "letter-spacing: .09em" in UI and "text-transform: uppercase" in UI)
check("A3 the sessions toolbar is a compact strip, not a second band",
      # round 183: one 6px strip under the label, starting on the label's own edge.
      "aside .rail-tools { gap: 4px; padding: 0 0 6px;" in UI
      and "aside .rail-tools .rail-btn { width: 24px; height: 24px;" in UI)
check("A4 every inspector row uses the shared row height",
      "#inspector .insp-hd {" in UI and "height: var(--rail-row)" in UI
      and "flex-wrap: nowrap; overflow: hidden;" in UI)

# ---- B: collapsed by default -------------------------------------------------
sections = re.findall(r'<section data-insp="([a-z]+)"( class="insp-open")?>', UI)
open_default = [name for name, cls in sections if cls]
bodies = re.findall(r'<section data-insp="([a-z]+)"[^>]*>\s*<button[^>]*>.*?</button>\s*<div class="insp-body"([^>]*)>',
                    UI, flags=re.DOTALL)
check("B1 exactly ONE section is open by default and it is Plan",
      open_default == ["plan"], (open_default, len(sections)))
check("B2 every other section body starts hidden (no first-paint wall)",
      len(bodies) >= 8 and all(("hidden" in attrs) == (name != "plan") for name, attrs in bodies),
      [(n, a.strip()) for n, a in bodies])
check("B3 the collapsed row still carries its status summary",
      UI.count('class="ihd-s"') >= 8)

# ---- C: the migration that makes the default reachable ----------------------
check("C1 a versioned one-time migration drops the old per-section keys",
      'localStorage.getItem("sf_insp_v") !== "2"' in UI
      and 'k.indexOf("sf_insp_") === 0' in UI
      and 'localStorage.setItem("sf_insp_v", "2")' in UI)
check("C2 per-section state is still remembered after the migration",
      'localStorage.setItem("sf_insp_" + name, body.hidden ? "0" : "1")' in UI)

# ---- D: movable views -------------------------------------------------------
check("D1 a grip is injected into every inspector section (hover-only)",
      'g.className = "insp-grip"' in UI and "#inspector .insp-grip {" in UI
      and "section:hover .insp-grip" in UI)
check("D2 the reorder math is the same one the session list uses",
      # 2026-11-01: the inspector drives its own pointer drag (a plain vertical
      # stack — the grouped/region shape DragSort.bind models for the sessions
      # rail never produced a drop target here), while the pure reorder math stays
      # shared with the session list.
      # RH-1: the sections now sit inside `#inspector .insp-list`, so both the hit
      # test and the selector are DESCENDANT (a `>` child selector no longer matches).
      "grip.addEventListener(\"pointerdown\"" in UI
      and "DragSort.moveItem(_inspSections().map(s => s.dataset.insp)" in UI
      and 'const row = (under && under.closest) ? under.closest("#inspector section[data-insp]") : null;' in UI)
check("D3 the order is persisted and re-applied on load",
      'const INSP_ORDER_KEY = "sf_insp_order";' in UI
      and "DragSort.moveItem(_inspSections().map(s => s.dataset.insp)" in UI
      and "_initInspectorChrome();" in UI)

# ---- E: contracts the older tests pin --------------------------------------
check("E1 the rail markup keeps its named blocks",
      '<section class="rail">' in UI and 'class="rail-head"' in UI
      and 'class="rail-tools" role="toolbar"' in UI and 'class="card rail-list"' in UI
      # 2026-11-16 (operator): the fold toggle moved next to the section name
      # (`.hd-left`), still INSIDE the same h2, before the panel-icon strip.
      and '<h2><span class="hd-left"><span class="hd-name">Sessions</span>' in UI
      and UI.index('id="railToggleAll"') < UI.index('class="srail-tools"'))
check("E2 the inspector bulk control survives as ONE stateful toggle",
      'id="inspToggleAll"' in UI
      and '$("inspToggleAll").onclick = () => _setAllInspector(!_anyInspOpen());' in UI)
check("E3 the pinned flex declaration of .insp-hd is untouched",
      "#inspector .insp-hd { display: flex; align-items: center; flex-wrap: wrap;" in UI)

# ---- F: the head is FIXED in both rails (one anatomy, one divider) -----------
# RH-1/RH-2, operator verbatim: *"la barra inspector cosiccome la barra sessions nel lh
# panel deve essere fissa in alto no scrollable. uniforma anche lo stile tra i due"*.
# RH-14, operator verbatim: *"la scrollbar non dà tutto il rh panel andava rimossa
# solo inspector doveva rimanere in cima come header che non si muoveva al muovere
# della scrollbar"*. The scrollbar must span the WHOLE panel, so the panel itself is
# the scroller and the head is pinned inside it (sticky) instead of being a sibling
# of a nested scroller.
check("F1 the inspector is a flex column and is NOT a scroller any more",
      "#inspector { display: flex; flex-direction: column; flex: 0 0 auto;" in UI
      and "min-height: 0; overflow: visible; padding: 0; }" in UI
      and "#inspector { padding: 0; }" in UI)
check("F2 the CONTEXT panel is the ONE scroller, with the head pinned inside it",
      '[data-col="context"]  { flex: 0 0 238px; width: 238px; min-width: 150px; '
      'border-left: 1px solid var(--line); border-right: 0; overflow-y: auto; '
      'overflow-x: hidden; min-height: 0; }' in UI
      and "#inspector .insp-tools { position: sticky; top: 12px; z-index: 3; margin-top: 12px; }" in UI
      # the head's flow position == the scrollport top + 12px (the same gutter as the
      # sessions head), so it is pinned from the first pixel: no travel and no section
      # can show above it. 2026-11-22: the 12px offset replaces the 0px one (operator:
      # "non hanno stesso margine dal TOP bar").
      and "#rail { padding-top: 0; }" in UI)
check("F2b `.insp-list` is a plain content-height wrapper, not a second scroller",
      "#inspector .insp-list { flex: 0 0 auto; min-height: 0;" in UI
      and "overflow: visible; padding: 0 0 8px; }" in UI
      and "overflow-y: auto; overflow-x: hidden; padding: 0 0 8px; }" not in UI)
check("F3 the markup wraps the sections in exactly one `.insp-list`",
      UI.count('<div class="insp-list">') == 1
      and "<!-- /insp-list (RH-1) -->" in UI
      and UI.index('<div class="insp-list">') > UI.index('class="insp-tools"')
      and UI.index('<div class="insp-list">') < UI.index('<section data-insp="approvals">'))
check("F4 both heads are the SAME frameless label on the rail body",
      # 2026-11-22 (operator, second pass): *"io li toglierei dal frame oltre che
      # allinearli verticalmente"* — the head is a LABEL now: no surface, no border, no
      # radius, both under the same one rule. Re-pointed, not weakened.
      # round 183: the strip under the sessions label lost its 12px side gutter and
      # its 8px of air (the operator's "space wasted" pass).
      "aside .rail-head, #inspector .insp-tools {" in UI
      and "background: transparent; border: 0; border-radius: 0;" in UI
      and "aside .rail-tools { gap: 4px; padding: 0 0 6px; border-bottom: 0; }" in UI)

print("\n---\nv758: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
