#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Settings: no LIVE/SAVE chips, no card frames, one row per model stage.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f289942ac8d2 — Settings: no LIVE/SAVE chips, no card frames, one row per model stage.

Operator (2026-12-04): "cancella live save da tutta la webui. togli i frame fanno
schifo davvero... non capisco distinzione tra routing.yaml e box in settings models...
si può selezionare tutto a menu come nella prima parte ma più compatto... compattare i
menu di settings".

Locked here (all STATIC — deterministic, no browser, no network):
  * the LIVE/SAVE vocabulary is GONE from the panel body: the legend in the window
    header, the hand-written chips, the chip the generated cards emitted and the
    DOM pass that derived one per card. What a control does is still in its tooltip.
  * a settings card is a SECTION, not a box: no border, no radius, no shadow.
  * the Models panel is a table of rows (`.mx-row`: key left, control right) — the
    eight stacked cards are gone, the fields and their handlers are not.
  * the two halves of Models say WHICH half they are: `model per stage` (one model
    per pipeline stage, writes on change) and `every role · route + fallbacks`
    (config/routing.yaml, one save for the table). That was the operator's question.
Run: python3 tests/acceptance/f289942ac8d2_settings_no_chips_no_frames.py
"""
import os
import re
import subprocess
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

HTML = _read_spa(REPO)

BASE_REF = "evo/base-settings-compact-ui"

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def _fn(start, end):
    """The text between two markers (the file is one big HTML+JS document)."""
    a = HTML.find(start)
    if a < 0:
        return ""
    b = HTML.find(end, a)
    return HTML[a:b if b > 0 else a + 4000]


MODELS = _fn('<div class="sw-cat" data-cat="models" hidden>',
             '<div class="sw-cat" data-cat="subagents" hidden>')
HEAD = _fn('<div id="settingsWin"', '<div class="sw-body">')
SECTION = _fn("function _setSectionEl(sec, merged)", "function _setSectionValues(sec")
SUBCAT = _fn('<div class="sw-cat" data-cat="subagents" hidden>',
             '<div class="sw-cat" data-cat="orchestrate" hidden>')

# ---------------------------------------------------------------- A) no chips --
check("A1 the window header carries no live/save legend",
      "sw-legend" not in HTML and "applies on change" not in HTML
      and "needs the save button" not in HTML)
check("A2 no hand-written chip is left anywhere in the document",
      'class="set-chip' not in HTML and ".set-chip" not in HTML)
check("A3 a generated card emits no chip of its own",
      'class="set-chip save"' not in SECTION
      and "only when you press this button" not in SECTION)
check("A4 the DOM pass that derived a chip per card is gone",
      "function _markApplyModes" not in HTML and "_markApplyModes()" not in HTML)
check("A5 what a control does is still said — in the tooltip",
      'title="applies the moment you pick a model' in HTML
      or 'title="applies the moment you change it' in HTML)

# --------------------------------------------------------------- B) no frames -
CARDCSS = _fn("  #settingsWin .sw-main .card {", "  #settingsWin .sw-main .remaining {")
check("B1 a settings card has no frame",
      CARDCSS and "border: 0" in CARDCSS and "background: transparent" in CARDCSS
      and "box-shadow: none" in CARDCSS and "border-radius: 0" in CARDCSS)
check("B2 a category heading no longer draws a rule",
      "#settingsWin .sw-main .sw-cat h2 {\n    margin: 16px 0 6px; padding-bottom: 0; border-bottom: 0;" in HTML)

# ------------------------------------------------------- C) Models is a table --
check("C1 every stage is a row: key on the left, control on the right",
      "  #swMain .mx-row { display: grid; grid-template-columns: 168px 1fr;" in HTML
      and 'class="mx-k"' in MODELS and 'class="mx-v"' in MODELS)
# 2026-12-16 (D4, operator): the ROUTING-role pickers (compaction/architect and
# every other role) are no longer static rows - they are GENERATED into
# #roleModelGrid from GET /api/routing, so the static segment keeps only the
# thinking-effort row and the four non-role stages (turn verifier, deep-search,
# embedding, re-ranker), grouped under #otherModelStages.
check("C2 the role pickers are generated, the non-role stages stay static rows",
      MODELS.count('<div class="mx-row">') == 5
      and 'id="roleModelGrid"' in MODELS and 'id="otherModelStages"' in MODELS
      and 'id="compactionModel"' not in MODELS and 'id="architectModel"' not in MODELS
      and '<h2>Thinking effort' not in MODELS
      # 2026-12-18: the Voice card (transcription picker) joined the segment, so the
      # two intentional frames are Voice + Providers; the LAST one is the Providers
      # card and it still starts with provCardBody (no stray framed settings box).
      and MODELS.count('<div class="card">') == 2
      and 'id="provCardBody"' in MODELS[MODELS.rindex('<div class="card">'):][:200])
check("C3 the panel's one list names itself",
      'class="mx-sec"' in MODELS and "models \u00b7 one list" in MODELS)
check("C4 there is no second half: no Default-models list anywhere in the SPA",
      "Default models" not in HTML)
check("C5 a row collapses to one column on a narrow panel",
      "@media (max-width: 640px) {\n    #swMain .mx-row { grid-template-columns: 1fr;" in HTML)

# ------------------------- C6) the merged sheet breathes inside its column ------ #
# 2026-12-04 (operator: "non mi piace rerank model la grafica delle textboxes"): the
# re-ranker knobs render in a MERGED section that is a SIBLING of the picker inside
# `.mx-v` — a flex ROW — so without `flex: 1 1 100%` it shared the line with the
# select and every input was crushed. And a 2-column GRID inside the 1fr column of a
# `.mx-row` gave each of the five fields ~100px. The sheet must own a full line and
# lay its fields out by wrapping.
MERGED_CSS = _fn("  #swMain .set-merged {", "  #swMain .set-merged .set-foot {")
check("C6 the merged sheet claims a full line beside its picker",
      "flex: 1 1 100%" in MERGED_CSS)
check("C7 its fields wrap instead of sitting in a grid of two narrow columns",
      "display: flex; flex-wrap: wrap;" in _fn("  #swMain .set-merged .hrow {",
                                               "  #swMain .set-merged .hrow > div {")
      # scope the negative to the merged sheet: other panels legitimately own their
      # own 2-col grids (`.sbx-grid` in the sandbox panel) — a page-wide assertion
      # would pin THOSE by accident and fail on unrelated code.
      and "repeat(2" not in MERGED_CSS)
check("C8 a field never shrinks below a usable width, label OVER control",
      "flex: 1 1 220px; min-width: 180px; display: flex; flex-direction: column;" in HTML
      and '#swMain .set-merged .hrow input:not([type="checkbox"]),' in HTML)
check("C9 the old crush rules are gone (`width: 96px` on a number box)",
      '#swMain .set-merged .hrow input[type="number"] { width: 96px; }' not in HTML)

# ------------------------------------ D) NOTHING WAS LOST (the real regression) -
def _tokens(html):
    return {
        "id": set(re.findall(r'id="([A-Za-z0-9_-]+)"', html)),
        "call": set(re.findall(r'data-call="([A-Za-z0-9_]+)"', html)),
        "change": set(re.findall(r'data-change="([A-Za-z0-9_]+)"', html)),
    }


try:
    base = subprocess.run(["git", "show", BASE_REF + ":webui/index.html"],
                          cwd=REPO, capture_output=True, text=True, check=True).stdout
except Exception as e:  # noqa: BLE001
    base = ""
    print("note: base ref unavailable (%s) — D1/D2 fall back to their own counts" % (e,))

b, n = _tokens(base) if base else ({}, {}), _tokens(HTML)
if base:
    # 2026-12-16 (D4): four ids left the static document BY DESIGN - the role
    # pickers are generated at runtime with the SAME ids (ROLE_PICKER_IDS in
    # 17-settings-window.js). A lost id is a regression only if the generator
    # does not recreate it.
    _GEN_IDS = {"compactionModel", "compactionResult",
                "architectModel", "architectResult"}
    _lost = (b["id"] - n["id"])
    check("D1 every id, call and change of the base document survives",
          _lost <= _GEN_IDS
          and all(('"%s"' % i) in HTML for i in _lost)
          and not (b["call"] - n["call"])
          and not (b["change"] - n["change"] - {"saveCompactionModel", "saveArchitectModel"})
          and "saveCompactionModel" in HTML and "saveArchitectModel" in HTML,
          "lost ids=%s calls=%s changes=%s" % (sorted(_lost)[:6],
                                               sorted(b["call"] - n["call"])[:6],
                                               sorted(b["change"] - n["change"])[:6]))
else:
    check("D1 the panel still declares its controls", len(n["id"]) > 500)

check("D2 the Models controls still exist with their handlers",
      all(k in MODELS for k in ('id="reOn"', 'id="reEffort"', 'id="tvModel"',
                                'id="emModel"', 'id="rerankModel"', 'id="provCard"',
                                'id="modelsList"', 'id="roleModelGrid"'))
      and all(k in MODELS for k in ('saveReasoning', 'saveTurnVerify',
                                    'saveRerankModel'))
      and all(k in HTML for k in ('"compactionModel"', '"architectModel"',
                                  'saveCompactionModel', 'saveArchitectModel')))
check("D3 the routing table still renders through its own grammar",
      'if (sec.id === "routing") _setRoutingFields(box, sec);' in HTML
      and "function _setRoutingFields(box, sec)" in HTML)
check("D4 Subagents and the rest of the panel body are untouched by the fold",
      'id="subModel"' in SUBCAT and 'id="subDepth"' in SUBCAT
      and "function _setSectionValues(card, sec)" in HTML)

# ------------------------------------ E: the section header attaches SAFELY -----
# 2026-12-04: the "every role" header was inserted with `cat.insertBefore(t, host)`
# while `host` was a FRESH node (created in the same block, appended only LATER), so
# opening Settings ▸ Models rejected with `NotFoundError: insertBefore … is not a
# child of this node`. A static pin cannot run the DOM, but it CAN forbid the
# detached-node reference: the header must be APPENDED before the host is attached.
HOSTFN = _fn("function _settingsSectionHost(panel, id)", "async function loadSettingsForms")
check("E1 no detached second-list header is injected into the Models host",
      "cat.insertBefore(t, host)" not in HOSTFN and "Default models" not in HOSTFN
      and 'id === "routing"' not in HOSTFN)

# --- E2: a generated field is the `.set-f` CLASS (label over its control) --------
# 2026-12-05: the picker/input wrapper was an inline `flex:1 1 240px` div whose
# <label> and <input> shared the `.hrow` baseline, so a row of numeric knobs came
# out ragged (operator: "la grafica delle textboxes … quanto fa schifo"). It is now
# the `.set-f` class (column: label ABOVE its control); the inline style must not
# come back.
FIELDFN = _fn("function _setFieldEl(f, val)", "function _setRowEl(")
check("E2 a generated config field is the .set-f class, not an inline flex wrapper",
      'wrap.className = "set-f";' in FIELDFN and "flex:1 1 240px" not in FIELDFN
      and "#swMain .set-f {" in HTML)

print("\n---\nv1532: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
