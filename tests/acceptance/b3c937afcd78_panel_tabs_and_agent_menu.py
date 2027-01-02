#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Control window: tabs pinned left, the agent menu reaches the other) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b3c937afcd78 — the Control window: tabs pinned left, the agent menu reaches the other
sheets, and the ONE selection is visible on every sheet you open.

Operator, 2026-12-02:

  *"job, org etcetera tabs in panel shall be left side otherwise change positions
    because what's on left pushes them ... organize better"*
  *"still selecting sessions, AGENT panel, some agents doesnt align other sheets to
    that agent, org, constellation (map)"*
  *"the dot menu in the AGENT panel doesnt allow to go to map ... integrate best that
    panel"*

Contract:
  A) the hosted window's tab strip is the FIRST thing in its header — the panel name
     is visually hidden (aria only) and the scope text comes AFTER the tabs, so a
     longer session title can never shift them;
  B) the Agents row's ⋮ carries the SAME gather verbs as every other object
     ("show in Org chart" / "show in Map"), wired through the app (which owns the
     panel switch);
  C) opening a sheet re-applies the app's selection to it: Org centres the node, Map
     focuses that agent; and the host's chat-session seed never overrides the row the
     operator clicked (only an explicit "show in organigram" forces);
  D) a click anywhere on an agent row selects (before this only the A-id cell did).

Deterministic: static contract on the two files. No server, model or network.
Run: python3 tests/acceptance/b3c937afcd78_panel_tabs_and_agent_menu.py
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
ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A: tabs pinned left in the hosted window --------------------------------
_head = UI.split('class="pv-head"')[1].split("</div>")[0]
check("A1 the tab strip comes before the scope text in the header",
      _head.find('class="pv-tabs"') != -1
      and _head.find('class="pv-tabs"') < _head.find('id="pvScope"'))
check("A2 the panel name is visually hidden (aria only), so it cannot push the tabs",
      '<b id="pvTitle" class="pv-srtitle">' in UI
      and "#panelView .pv-srtitle { position: absolute; width: 1px; height: 1px;" in UI)
check("A3 the tabs neither grow nor shrink (fixed left edge)",
      "#panelView .pv-tabs { display: inline-flex; align-items: center; gap: 2px; min-width: 0;\n    flex: 0 0 auto; }" in UI)

# ---- B: the Agents ⋮ reaches the other sheets --------------------------------
check("B1 the row menu carries the gather verbs",
      'data-amenu="org">\\u25c6 show in Org chart' in ORBIT
      and 'data-amenu="const">\\u25c6 show in Map' in ORBIT)
check("B2 the verbs are wired through the app (one navigation path)",
      "if (this.onShowOrg) this.onShowOrg(a);" in ORBIT
      and "if (this.onShowConst) this.onShowConst(a);" in ORBIT
      and "this.agents.onShowOrg = (a) => {" in ORBIT
      and "this.agents.onShowConst = (a) => {" in ORBIT)
check("B3 show-in-Map switches the panel and focuses that agent",
      'this.applyView("const"); try { this.tac.selectSession(a.session); }' in ORBIT)

# ---- C: the selection is visible on whatever sheet opens ---------------------
check("C1 applyView re-applies the selection (Org centres, Map focuses)",
      'const _sel = (this.agents && this.agents.focusSid) || "";' in ORBIT
      and 'if (show.includes("org") && this.org) { try { this.org.selectNode(_sel, true); }' in ORBIT
      and 'if (show.includes("const") && this.tac' in ORBIT)
check("C2 the host's chat-session seed only fills an EMPTY selection",
      "if (d.force || !(app.agents && app.agents.focusSid)) app.focusAgentSession(d.session);" in ORBIT)
check("C3 an explicit 'show in organigram' forces its target",
      'type: "longrun-focus-agent", session: sid, force: true' in UI)

# ---- D: clicking the row selects --------------------------------------------
check("D1 a click anywhere on an agent row selects that agent",
      'body.querySelectorAll("tr[data-sid]").forEach(tr => {\n      tr.onclick = (ev) => {' in ORBIT
      and "this.focusAgent(tr.dataset.sid, true);" in ORBIT)

print("---")
print("b3c937afcd78: %d/%d PASS" % (sum(results), len(results)))
raise SystemExit(0 if all(results) else 1)
