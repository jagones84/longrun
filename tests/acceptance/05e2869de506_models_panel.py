# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Settings ▸ Models reorg + Workspace panel trim (JAG-403i).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""05e2869de506 — Settings ▸ Models reorg + Workspace panel trim (JAG-403i).

Stdlib-only, deterministic, no browser. Covers two UI points:

  A) the Workspace panel no longer prints the redundant "session ▸ … · N chars of
     rules" line nor the "default ▸ …" echo (the path is already in the input box);
  B) Settings ▸ Models is reordered + de-duplicated: Thinking effort first, then
     Compaction model, then ONE merged Embedding section (model select + catalogue +
     add + costs), then the provider add/list. The old separate "Embedding models ·
     personal" / "Embedding costs" heading sections are gone.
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

HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if (detail and not ok) else ""))


# ------------------------------------------------------------------ A) workspace trim
check("A1 the wsCurrent info line is gone (element + JS)",
      'id="wsCurrent"' not in HTML and '$("wsCurrent")' not in HTML)
check("A2 the wsResult echo line is gone (element + JS)",
      'id="wsResult"' not in HTML and '$("wsResult")' not in HTML)
check("A3 setWorkspace still gives feedback (toast) and reloads",
      "async function setWorkspace()" in HTML and 'toast("folder path required"' in HTML
      and "loadRules(); loadSessions();" in HTML)

# ------------------------------------------------------------------ B) models order
_sec = HTML[HTML.index('data-cat="models"'):HTML.index('data-cat="knowledge"')]
# 2026-11-05: the re-ranker joined the panel as a normal live MODEL picker (it
# used to be a bare text input inside the generic config form, appended at the
# very end of the panel), and the model pickers come before the providers. The
# standalone "Add / edit provider" and "Available models" HEADINGS are gone: the
# editor is a section of the Providers card and the fallback line lives in it.
# 2026-12-16 (D4): the Compaction (summarizer) / Architect pickers are no longer
# static rows — they are GENERATED into #roleModelGrid from GET /api/routing, so the
# ordering pin names the grid that now holds every role (compaction included) instead
# of the removed static "Compaction model" heading. The Providers heading gained a
# collapse button, so it is matched together with that button, not as `>Providers</h2>`.
_order = ["Thinking effort", 'id="roleModelGrid"', "Embedding · knowledge index",
          "Re-ranker model", ">Providers <button"]
_pos = [_sec.find(h) for h in _order]
check("B1 the Models section is ordered: thinking, role models, embedding, re-ranker, providers",
      all(p >= 0 for p in _pos) and _pos == sorted(_pos), str(_pos))
check("B2 Thinking effort is the FIRST block",
      # v654: the heading carries the `live` chip that says the picker writes at
      # once, so the exact `</h2>` form gained a span. The block right after it is the
      # generated role grid (Compaction/Architect live inside it now).
      _sec.find("Thinking effort") < _sec.find('id="roleModelGrid"'))

# merged embedding section (one card holds model + catalogue + add + costs)
check("B3 the embedding card is merged (model select + catalogue + add + costs together)",
      'id="emModel"' in _sec and 'id="emModelList"' in _sec and 'id="emNewId"' in _sec
      and 'id="emCostTotal"' in _sec)
check("B4 the old separate embedding HEADING sections are gone",
      "<h2>Embedding models · personal</h2>" not in HTML and "<h2>Embedding costs</h2>" not in HTML)
check("B5 add + costs are now collapsible <details> (less clutter)",
      "＋ add a model to the catalogue</summary>" in _sec and ">Embedding costs</summary>" in _sec)
check("B6 the provider editor sits ABOVE the list it edits, in the same section",
      # 2026-11-05: `provCard` moved inside the Providers card and the fallback
      # line moved above the list, so the old provId < provList < modelsList
      # order no longer describes the panel.
      _sec.find('id="provId"') < _sec.find('id="provList"')
      and _sec.find('id="modelsList"') < _sec.find('id="provList"'))
check("B7 the embedding picker + cost ids survive (02f70e92c1ae contract)",
      # v654: `emActive` is gone (it repeated the selected option); the probe
      # line `emTestOut` is the surviving status element.
      "emTestOut" in HTML and "emCostByModel" in HTML and "emAddModel" in HTML
      and "emRemoveModel" in HTML)

print("---")
ok = sum(results)
print("%d/%d checks passed" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
