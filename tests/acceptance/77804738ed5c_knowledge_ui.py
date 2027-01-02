# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (knowledge/research UI + Browser removal + org-chart click (JAG-403h).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""77804738ed5c — knowledge/research UI + Browser removal + org-chart click (JAG-403h).

Stdlib-only, deterministic, no browser. Covers the user's 6 points:

  0) the duplicate BROWSER tab is removed (its search half duplicated Discover)
  1) org-chart single click previews the constellation AND highlights + scrolls to
     the agent in the AGENTS table (JAG-451 — was preview-only in JAG-403h)
  3) a `text` source (pasted text / research summary) is NOT a false file link
  4) the notebooks list is bounded (scrolls when there are many)
  5) depth + max-sources are ALWAYS visible and drive both modes
  6) Knowledge status/clear sit to the RIGHT of the counts (wrap when narrow)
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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if (detail and not ok) else ""))


# ------------------------------------------------------------------ 0) Browser gone
check("0 the Browser tab + its code are removed",
      'data-insp="browser"' not in HTML and "function browserGo" not in HTML
      and "function _renderBrowserUrls" not in HTML and '["browser", "Browser"]' not in HTML)

# ------------------------------------------------------------------ 1) org chart click
check("1a org-chart single click also highlights the agent in the AGENTS table (5bbfde468f54: select, no camera — scroll only when asked)",
      "this.agents.focusAgent(a.session)" in ORBIT and "focusAgent(sid, scroll)" in ORBIT
      and "_applyFocus()" in ORBIT and 'classList.add("rowsel")' in ORBIT
      and "scrollIntoView" in ORBIT and "_scrollNext" in ORBIT)
check("1b the constellation opens from the right-click menu, not a single click (2026-11-28)",
      # The owner is the menu's explicit "Constellation" action; the single click
      # still only SELECTS. The callback is an arrow that calls the same opener.
      'this.tac.open(a, "agent")' in ORBIT
      and "if (this.onSelect) this.onSelect(this.bySid[n.dataset.sid]);" in ORBIT)

# ------------------------------------------------------------------ 3) text source
_i = HTML.find("function _kbSourceRow")
_seg = HTML[_i:_i + 2000]
check("3 a `text` source is shown as plain text (no false file link)",
      'else if (s.kind === "text")' in _seg
      and _seg.index('s.kind === "text"') < _seg.index("else if (ref) {"))

# ------------------------------------------------------------------ 4) notebooks bounded
check("4 the notebooks list adds NO second scrollbar inside the panel",
      # d7acd3275bf7 re-pin: the 200px inner window is gone on purpose — the settings
      # panel already scrolls, and two scrollbars for one page was part of the
      # disorder the operator flagged ("applica fix qui e ovunque").
      'id="kbNotebooks" class="u-mt8"' in HTML
      and 'id="kbNotebooks" style="max-height' not in HTML
      and "#swMain .kb-list { max-height" not in HTML)

# ------------------------------------------------------------------ 5) research options
check("5a depth + max-sources are ALWAYS visible (before the auto-only block)",
      0 <= HTML.index('id="researchDepth"') < HTML.index('id="kbAutoOpts" hidden'))
check("5b max sources still has its input",
      'id="researchN"' in HTML)
check("5c manual discover uses the chosen max-sources value",
      'parseInt(($("researchN") && $("researchN").value)' in HTML
      and '/api/knowledge/discover", { q: q, n: n }' in HTML)
check("5d the deep/shallow depth select is present",
      '<option value="deep">deep</option>' in HTML and '<option value="shallow">shallow</option>' in HTML)

# ------------------------------------------------------------------ 6) status/clear right
check("6a the Knowledge counts + buttons share one wrapping flex row",
      # JAG-425: the repeated inline style became utility classes (u-df u-g6 u-f0a).
      # d7acd3275bf7 re-pin: the counts are labelled values (.kb-meta), not a sentence.
      'id="indexMeta"' in HTML and 'class="kb-meta" id="indexMeta"' in HTML
      and ('style="display:flex;gap:6px;flex:0 0 auto"' in HTML
           or 'class="u-df u-g6 u-f0a"' in HTML))
check("6b status/clear no longer sit in their own row below",
      'title="refresh the counts">↻ status</button>' in HTML
      and 'onclick="kbStatus()"' not in HTML)

print("---")
ok = sum(results)
print("%d/%d checks passed" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
