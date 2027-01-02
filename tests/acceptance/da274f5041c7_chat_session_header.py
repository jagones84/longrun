#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the chat shows the ACTIVE session's name in its own header (JAG-480).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""da274f5041c7 — the chat shows the ACTIVE session's name in its own header (JAG-480).

Operator request: "the name of the current chat session shall be put in the chat
window on top, as a small top bar with the session name, so one can copy/paste it
into the left panel search to find the session if it was previously collapsed".

Contract locked here (WebUI source lock, the same style as f9de68340d7a):
  * the chat hosts a header element of its own;
  * the header names the session from the REAL /api/sessions payload
    (`_sessTitle`), never a locally invented label;
  * it exposes the exact text (name + id) as a one-click copy that uses the
    existing `copyText` helper;
  * it is refreshed on every sessions load, and hidden when no session is open.

Deterministic and offline: source-only.
Run: python3 tests/acceptance/da274f5041c7_chat_session_header.py
"""
import os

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

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("A1 the chat owns a header element",
      'id="chatHead"' in HTML, "")
check("A2 the header shows a title slot and the session id",
      'id="chatHeadTitle"' in HTML and 'id="chatHeadId"' in HTML, "")
check("A3 a copy affordance sits in the header",
      'id="chatHeadCopy"' in HTML and "copy name" in HTML, "")
check("A4 the header is styled as a compact top bar",
      "#chatHead {" in HTML and "#chatHead[hidden] { display: none; }" in HTML
      and "#chatHead .ch-title" in HTML, "")
check("A5 the title comes from the REAL sessions payload",
      "function renderChatHead(" in HTML and "_sessTitle[sessionId]" in HTML, "")
check("A6 the header hides when no session is open",
      "head.hidden = !sessionId;" in HTML, "")
check("A7 the copy uses the shared clipboard helper",
      "function _copySessionName(" in HTML and "copyText(payload)" in HTML, "")
check("A8 the header is refreshed on every sessions load",
      HTML.count("renderChatHead()") >= 2, HTML.count("renderChatHead()"))
check("A9 the copy button is wired at init",
      '$("chatHeadCopy"); if (_chc) _chc.onclick = _copySessionName;' in HTML, "")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
