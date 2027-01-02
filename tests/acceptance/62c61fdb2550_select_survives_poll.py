#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Orbit 5s poll must not destroy an OPEN <select> (JAG-329).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""62c61fdb2550 — the Orbit 5s poll must not destroy an OPEN <select> (JAG-329).

The agents table is rebuilt every 5 seconds (`setInterval(() => this.refresh(), 5000)`
-> AgentsView.render -> body.innerHTML = ...). It already deferred the rebuild while a
text field was focused, but NOT while a native <select> (the MODEL / REPORTS-TO
dropdown) was open — so choosing a model closed itself "after a timer, even while it
is open for selection". The guard must cover every form control.

Deterministic, source-locked. Run: python3 tests/acceptance/62c61fdb2550_select_survives_poll.py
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
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


o = _read_deck(REPO)

check("A1 the poll guard covers SELECT (model / reports-to dropdowns)",
      'ae.tagName === "SELECT"' in o)
check("A2 the guard still covers INPUT and TEXTAREA",
      'ae.tagName === "INPUT"' in o and 'ae.tagName === "TEXTAREA"' in o)
check("A3 the rebuild is still deferred while a control is live",
      "if (editing || roleDirty" in o)
check("A4 the 5s auto-poll that this guards still exists",
      "setInterval(() => this.refresh(), 5000)" in o)
check("A5 the model editor is the popover's own <select> (64dc10710223: no inline control)",
      'data-aedit-f="model"' in o and "openAgentEditor(ev, a, kind){" in o)

check("A6 the same guard also defers a poll rebuild mid-drag (ec021d5524a9)",
      'body.querySelector(".dragging")' in o)

print("---")
ok = sum(1 for r in results if r)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

