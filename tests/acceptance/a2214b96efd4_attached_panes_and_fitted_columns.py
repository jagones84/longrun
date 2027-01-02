#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (panes are ONE continuous surface, the ROLE.md pencil lives in the row's ⋮) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a2214b96efd4 — panes are ONE continuous surface, the ROLE.md pencil lives in the row's ⋮
menu, the two prompt marks are glyphs on the row's second line, and the Model column
is as wide as the refs it shows.

Operator, 2026-11-08:
  *"too much space between panes shall be continuous attached"* ·
  *"the edit button shall be placed in the three dot menu inside edit prompt"* ·
  *"the AI made shall be put with a symbol, the prompt role.md void with asterisks but
  small and occupy low horiz space shall be put in vertical space to save it"* ·
  *"the llm model shall be all visible if there is space and squeeze only if stretched
  and no more space available"*.

Deterministic: reads the Control deck, no browser, no network.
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
ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---------------- A: the panes touch, the splitters cost nothing ---------------
check("A1 a view row has no gap (panels share one hairline)",
      "main.view-cols .vrow{display:flex;flex-direction:row;gap:0;width:100%;" in ORBIT)
check("A2 the column splitter is a zero-width overlay with its own hit-area",
      "main.view-cols .vrow > .rz-vcol{flex:0 0 0;width:0;min-width:0;position:relative;z-index:6}" in ORBIT
      and 'main.view-cols .vrow > .rz-vcol::before{content:"";position:absolute;top:0;bottom:0;left:-4px;right:-4px}' in ORBIT)
check("A3 a multi-pane deck is square and drops the doubled border",
      "main.view-cols section.panel[data-panel]{border-radius:0}" in ORBIT
      and "main.view-cols .vrow > section.panel[data-panel] + .rz-vcol + section.panel[data-panel]{border-left:0}" in ORBIT)
check("A4 the BOARD columns touch too (0 track + 0 gap + square panes)",
      "grid-template-columns:var(--cA,minmax(0,1.38fr)) 0 var(--cB,minmax(0,1fr));gap:0;align-items:stretch}" in ORBIT
      and ".rz-cols{align-self:stretch;justify-self:center;width:0;position:relative;z-index:6;" in ORBIT
      and ".col{display:flex;flex-direction:column;gap:0;min-width:0}" in ORBIT
      and ".col > .panel + .panel{border-top:0}" in ORBIT
      and ".grid2.ab section.panel,.grid2.oc section.panel{border-radius:0}" in ORBIT)
check("A5 stacked ROWS touch as well (zero-height splitter, overlay hit-area)",
      ".rz-vrow{width:100%;height:0;flex:0 0 0;position:relative;z-index:6;cursor:ns-resize;" in ORBIT
      and '.rz-vrow::before{content:"";position:absolute;left:0;right:0;top:-4px;bottom:-4px}' in ORBIT)
check("A6 a LONE panel keeps its rounded frame",
      "main.view-one section.panel[data-panel]{min-height:0;flex:1 1 auto;border-radius:var(--r)}" in ORBIT)

# ---------------- B: the ROLE.md pencil moved INTO the ⋮ menu -------------------
check("B1 four columns (ID | Agent | Model | menu), no Role.md header",
      '<col class="c-model"><col class="c-act">' in ORBIT
      and "<th>Role.md</th>" not in ORBIT and 'class="c-file"' not in ORBIT)
check("B2 the old prompt cell and its CSS are GONE (no dead object)",
      'data-brief' not in ORBIT and "pbtn" not in ORBIT
      and "col.c-file" not in ORBIT)
check("B3 the menu item is 'edit prompt (ROLE.md)' and it calls the one opener",
      'data-amenu="prompt">\\u270E edit prompt (ROLE.md)' in ORBIT
      and "m.querySelector('[data-amenu=\"prompt\"]').onclick = () => { closePopover(); this.openPrompt(a); };" in ORBIT)
check("B4 ONE implementation: AgentsView.openPrompt + togglePrompt (org menu delegates)",
      "openPrompt(a){" in ORBIT and "togglePrompt(sid){" in ORBIT
      # 2026-12-16: openPrompt now TOGGLES directly (the guarded open + the onPrompt
      # callback hook were removed) — the ONE opener still owns both behaviours.
      and "this.togglePrompt(a.session);" in ORBIT
      # 2026-12-08: the org door now REVEALS the Agents pane before delegating (it used to
      # build the editor inside a hidden section in single-panel frames).
      and "this.applyView(\"agents\"); this.agents.openPrompt(a);" in ORBIT)
check("B5 the brief still opens through the SAME endpoint",
      '"/api/roles?session=" + encodeURIComponent(sid)' in ORBIT)

# ---------------- C: the two prompt marks are glyphs on the second line --------
check("C1 the AI provenance badge is a bare glyph (no box, no padding)",
      ".aibadge{display:inline-block;margin:0;padding:0;border-radius:0;font-size:10px;line-height:1;" in ORBIT
      and "background:none;color:var(--acc);vertical-align:middle;cursor:help}" in ORBIT)
check("C2 it renders the symbol, not the word",
      '\'">\\u2726</span>\'' in ORBIT and '\'">AI</span>\'' not in ORBIT)
check("C3 the empty-prompt star is a 10px glyph with no margin",
      ".req{color:var(--err);font-weight:700;margin-left:0;font-size:10px;line-height:1}" in ORBIT)
# 92ca0af (2026-11-15, "context saturation visibility"): a third mark, `ctxChip`,
# joined the row's second line between the two prompt marks. The contract is
# unchanged — aiBadge and voidMark still ride inside the `.asub` line (vertical
# space), they were not moved back into a column.
check("C4 both marks ride the row's SECOND line (vertical space, not a column)",
      "const voidMark = voidP ?" in ORBIT
      # 2026-12-08: the role is a BUTTON on that same second line (it opens ROLE.md), so the
      # assertion follows the mark chain and the arole class instead of the old inert span.
      and "'<span class=\"asub\">' + aiBadge + voidMark + ctxChip +" in ORBIT
      and 'class="linklike arole"' in ORBIT)

# ---------------- D: the model column fits what it shows ----------------------
check("D1 the cell shows the WHOLE model ref (no last-segment truncation)",
      'const modelLabel = a.model ? String(a.model) : "default";' in ORBIT
      and 'String(a.model).split("/").slice(-1)[0]' not in ORBIT)
check("D2 the cell is a .mcell so the fitter can find it",
      '\'<td class="mcell">' in ORBIT)
check("D3 the width is measured from the rendered text, never past the table",
      'document.createElement("canvas").getContext("2d")' in ORBIT
      and 'col.style.width = Math.min(w, room) + "px";' in ORBIT)
check("D4 it re-fits after every render AND on every panel width change",
      "this._applyFocus();\n    this._fitModelCol();" in ORBIT
      and "this._mcolRO = new ResizeObserver(() => this._fitModelCol()); this._mcolRO.observe(wrap);" in ORBIT)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
