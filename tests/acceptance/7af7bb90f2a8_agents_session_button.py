#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((RED) — the AGENTS table gets the same explicit "go to chat session") — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7af7bb90f2a8 (RED) — the AGENTS table gets the same explicit "go to chat session"
button the JOBS list already has, reusing the deck's shared `onOpenAgent`
callback (no duplicated open logic, JAG-335/484 precedent).

- `AgentsView` accepts `onOpenAgent` like `JobsView` does;
- each designated-agent row renders a `data-go` session button
  (plain sessions have no A-id: no button, nothing to open);
- the deck wires the same `(aid) => this.openAgent(aid)` into both views;
- clicks stopPropagation (a row click must not toggle/select anything else).

Static, deterministic, no model/browser.
Run: python3 tests/acceptance/7af7bb90f2a8_agents_session_button.py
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


_av = ORBIT.split("class AgentsView")[1].split("class Constellation")[0]
_jv = ORBIT.split("class JobsView")[1].split("class RoutinesView")[0]

check("A1 AgentsView accepts the shared onOpenAgent callback",
      "constructor(api, onChanged, onOpenAgent)" in _av
      and "this.onOpenAgent = onOpenAgent" in _av)
check("A2 an agent row carries the session opener in its ⋮ menu",
      'data-amenu="go"' in _av and "session" in _av.split('data-amenu="go"')[1][:160].lower())
check("A3 the button only fires the shared callback (no second opener)",
      "_deckGo" not in _av and "gotoAgent" not in _av and "postMessage" not in _av)
check("A4 the row click does not leak through the action button",
      "ev.stopPropagation()" in _av.split('querySelectorAll("[data-amore]")')[1][:400]
      if 'querySelectorAll("[data-amore]")' in _av else False)
check("A5 the deck wires the SAME opener into both views",
      "new AgentsView(this.api, () => this.refresh(), (aid) => this.openAgent(aid))" in ORBIT
      and "new JobsView(this.api, () => this.refresh(), (aid) => this.openAgent(aid))" in ORBIT)
check("A6 the jobs view still owns its own button (untouched)",
      'data-go="' in _jv and "this.onOpenAgent(b.dataset.go)" in _jv)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
