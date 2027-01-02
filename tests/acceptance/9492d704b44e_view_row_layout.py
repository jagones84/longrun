#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (view layout: rows × columns grid with reversible resize.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""9492d704b44e — view layout: rows × columns grid with reversible resize.

  A  panels chunk into rows of N columns (N = columns the deck fits ≥280px):
     a wrapped panel FILLS its row (rows are full-width flex lines).
  B  column widths persist as per-row RATIOS (not px) → drags are reversible
     and scale with the window; structure can flow back to the first row.
  C  row heights resize per ROW via a horizontal splitter between rows.
  D  mobile (≤1100px) keeps the plain vertical stack; resize re-flow triggers
     only when the column count changes.
  E  reset layout clears the ratio + row-height keys.

Deterministic: static source contract, no server, no model, no network.
Run: python3 tests/acceptance/9492d704b44e_view_row_layout.py
"""
import os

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


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("A1 panels chunk into full-width rows of N fitting columns",
      'for (let i = 0; i < vis.length; i += ncols) rows.push(vis.slice(i, i + ncols))' in ORBIT
      and 'row.className = "vrow"' in ORBIT
      and "deck.clientWidth - 12) / minCol" in ORBIT)
check("A2 a wrapped row fills the row width (rows are full-width lines)",
      "main.view-cols .deckBody.vrows{flex-direction:column;flex-wrap:nowrap;gap:0;overflow:hidden}" in ORBIT
      and "main.view-cols .vrow{display:flex;flex-direction:row;gap:0;width:100%;" in ORBIT)
check("B1 column widths persist as per-row RATIOS, not px",
      # 4ba7e14e7c7f re-pin: the share is taken over the columns' own total (the row also
      # holds gaps + splitters), so the saved ratios always sum to 1.
      '"vrat:" + this.view + ":" + r + ":" + c' in ORBIT
      and "widths[c] / total" in ORBIT)
check("B2 ratios are stored as GROW factors (reversible, window-scaling)",
      # 4ba7e14e7c7f re-pin: a percentage BASIS overflowed the deck (gaps + splitters are
      # not part of the share) and pushed the last panel past the right border —
      # operator: "la fine dell'ultimo RH panel non si allinea al bordo esterno".
      'p.style.flex = ratios[c] + " 1 0"' in ORBIT)
check("B3 panels restore home via slot markers BEFORE rows are dropped (re-entrant safe)",
      'p._vmark.parentElement.insertBefore(p, p._vmark)' in ORBIT
      and 'p._vmark = document.createComment("vslot:" + (p.dataset.panel || ""))' in ORBIT
      and ORBIT.index("p._vmark.parentElement.insertBefore") < ORBIT.index('".vrow,.rz-vcol,.rz-vrow"'))
check("B4 a panel list change drops the view's index-keyed ratios",
      # 2026-11-08 (operator): "the attached shall be the default format of the Desk
      # view" — the Desk view gained Constellation, but the saved ratios stayed keyed
      # by INDEX, so they described the OLD columns and Jobs rendered at 32px (header
      # only). A panel added/removed/moved invalidates the view's shape; a column
      # below 5% is repaired to an even share.
      "  _dropRatios(vid){" in ORBIT
      and "v.panels.push(key); this._dropRatios();" in ORBIT
      and ORBIT.count("this._dropRatios(); this.saveViews(); this.applyView(this.view);") >= 2
      and "saved[k] < 0.05" in ORBIT)
check("C1 a horizontal splitter resizes the whole ROW above, per row",
      'sp.className = "rz-vrow"; sp.title = "drag to resize this row"' in ORBIT
      and '"vrowh:" + this.view + ":" + r' in ORBIT
      and "const h = Math.max(220, Math.min(3000, h0 + (ev.clientY - y0)))" in ORBIT)
check("C2 row splitter sits between the two rows",
      "deck.insertBefore(sp, rowB)" in ORBIT)
check("D1 mobile (<=1200px) keeps the plain vertical stack (no rows built)",
      'if (window.matchMedia("(max-width:1200px)").matches) return; // mobile stack' in ORBIT
      and "@media (max-width:1200px){" in ORBIT
      and ".rz-vrow{display:none}" in ORBIT
      and "main.view-cols .vrow{flex-direction:column;overflow:visible}" in ORBIT
      and "main.view-cols .vrow > section.panel[data-panel],"
          in ORBIT
      and "main.view-cols .deckBody section.panel[data-panel]{width:100%;max-width:100%;min-width:0;"
          in ORBIT
      and "flex:0 0 auto !important;min-height:320px !important}" in ORBIT)
check("D2 window resize re-flows only when the column count changes (live panel count)",
      "if (c !== this._vlastNCols) this._layoutViewCols()" in ORBIT
      and "this._vlastNCols = ncols" in ORBIT
      and "count VISIBLE panels live" in ORBIT)
check("E1 reset layout clears ratio + row-height keys",
      'k.indexOf("vcol:") === 0 || k.indexOf("vrat:") === 0 || k.indexOf("vrowh:") === 0' in ORBIT)
check("F1 rows chunk in the VIEW's panel order (◀ ▶ arrows actually move panels)",
      "vcur.panels.indexOf(a.dataset.panel) - vcur.panels.indexOf(b.dataset.panel)" in ORBIT
      and "vcur = this.view.indexOf(\"view:\") === 0 ? this.findView(this.view.slice(5)) : null" in ORBIT)

print("---")
ok = sum(results)
print("\nv626: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
