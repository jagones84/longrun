#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (WebUI "reveal the active session in the rail" (JAG-428).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7fdf0f539f29 — WebUI "reveal the active session in the rail" (JAG-428).

The user, while talking in a chat, could collapse the active session's team group in
the left rail (or collapse the whole panel) with no quick way back: the rail offered
no control to re-expand the group AND center the row you are actually talking to.

Pinned here (static guards on webui/index.html):
  * a topbar 🎯 control exists and calls `revealActiveSession`, shown only with an open
    session;
  * `revealActiveSession` opens the panel, forces the active group(s) open (via the
    existing `_forceExpandActive` path), clears the search filter and centers the row;
  * `_centerActiveRow` scrolls the active row into view and flashes it;
  * clicking the collapsed-panel session badge does the same (same gesture).

Deterministic (no model, no network).

Run: python3 tests/acceptance/7fdf0f539f29_reveal_active_session.py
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



def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- 1: the chat tools bar (JAG-429: moved next to the todo controls) --------
check("1a the reveal button exists", 'id="revealSessionBtn"' in HTML, "")
check("1b it is wired to revealActiveSession",
      'data-call="revealActiveSession"' in HTML, "")
# JAG-429/JAG-457: the control moved into #toolsBar (the vertical tools bar
# between the chat and the right inspector, also holding the todo controls).
tt = HTML[HTML.index('id="toolsBar"'):]
tt = tt[:tt.index("</aside>")]
check("1c it lives inside #toolsBar (the chat tools bar)",
      'id="revealSessionBtn"' in tt, "")
check("1f chat refresh lives in #toolsBar",
      'id="chatReloadBtn"' in tt, "")
check("1g chat refresh calls the transcript reload path",
      'id="chatReloadBtn"' in tt and '$("chatReloadBtn").onclick = () => reloadChat();' in HTML
      and "function reloadChat()" in HTML
      and "loadHistory(); loadPlan(); loadCtx();" in HTML, "")
# JAG-526: the book button opens Settings ▸ Knowledge already expanded on THIS
# session's notebook (the row carries data-owner, so no list scanning).
check("1h the session-notebook book button sits ABOVE the chat refresh",
      'id="kbSessionBtn"' in tt
      and tt.index('id="kbSessionBtn"') < tt.index('id="chatReloadBtn"'), "")
check("1i it opens Knowledge expanded on the session's own notebook",
      'data-call="openSessionNotebook"' in tt
      and "async function openSessionNotebook(" in HTML
      and "box.open = true" in HTML
      and "r.dataset.owner === owner" in HTML
      and 'data-owner="' in HTML, "")
# JAG-527 / d2e58ffba442: the chain-of-thought control is ONE eye toggle that gains a slash
# while the reasoning is hidden. It used to be 🧠 with a painted bar; a colour emoji
# in the rail read as a sticker next to six other controls.
check("1j the chain-of-thought control is one eye toggle (no emoji, no painted bar)",
      # 2026-11-22: the visible block is TRAE's "Thought" and the control names the same
      # object ("show every thought block") — one vocabulary. Same assertion, new copy.
      'data-call="toggleThoughts"' in tt
      and "🧠" not in tt
      and "#toolsBar button.slashed::after" not in HTML
      and tt.count('aria-label="show every thought block"') == 1, "")
# JAG-526: the notebook that belongs to the chat on screen is marked `* current`
# and the mark moves on every session switch while Knowledge is open.
_sel = HTML[HTML.index("function selectSession("):]
_sel = _sel[:_sel.index("\n}\n")]
check("1k the session notebook of the live chat is always marked",
      "kb-current" in HTML and "* current" in HTML
      and "function _kbSyncCurrent(" in HTML
      and "_kbSyncCurrent();" in _sel, "")
# RH-27 (operator, 2026-11-03): the rail is no longer session-gated as a WHOLE — only
# its MID cluster is. Its FOOT (settings + the ✨ AI draft) must stay reachable with no
# session: settings configures a fresh install, and the ✨ writes the empty-chat opener.
check("1d #toolsBar keeps its initial hidden attr (JS reveals it on load)",
      re.search(r'id="toolsBar"[^>]*hidden', HTML) is not None, "")
check("1e visibility is driven by _updateTreeTools() (mid gated, rail not)",
      "function _updateTreeTools(" in HTML
      and re.search(r'mid\.hidden\s*=\s*!sessionId', HTML) is not None
      and re.search(r't\.hidden\s*=\s*false', HTML) is not None, "")

# --- 2: the functions --------------------------------------------------------
check("2a revealActiveSession() is defined", "function revealActiveSession(" in HTML, "")
check("2b _centerActiveRow() is defined", "function _centerActiveRow(" in HTML, "")
check("2c _bindSessBadgeReveal() is defined and invoked",
      "function _bindSessBadgeReveal(" in HTML and "_bindSessBadgeReveal();" in HTML, "")

body = HTML[HTML.index("function revealActiveSession("):]
body = body[:body.index("\n/* JAG-358")] if "\n/* JAG-358" in body else body[:2500]

# --- 3: revealActiveSession opens the panel ---------------------------------
check("3a it opens the sessions panel when hidden",
      "_panelShown('[data-col=\"sessions\"]')" in body and '"show-left"' in body
      and '"collapsed-left"' in body, "")
check("3b it forces the active group(s) open (reuses _forceExpandActive)",
      "_setForceExpandActive(true)" in body, "")
check("3c it re-renders the rail", "loadSessions()" in body, "")
check("3d it clears a search filter that could hide the row",
      "session-search" in body, "")
check("3e it centers the row after render", "_centerActiveRow" in body, "")

# --- 4: _centerActiveRow actually centers + flashes -------------------------
cbody = HTML[HTML.index("function _centerActiveRow("):]
cbody = cbody[:cbody.index("\n}") + 2]
check("4a it targets the ACTIVE row", "#sessions .sess.active" in cbody, "")
check("4b it uses scrollIntoView with block:center",
      "scrollIntoView" in cbody and 'block: "center"' in cbody, "")
check("4c it flashes the row", "dotflash" in cbody, "")

# --- 5: the flash style exists ----------------------------------------------
check("5 a .sess.dotflash style is defined", ".sess.dotflash" in HTML, "")

# --- 6: the collapsed-panel badge is clickable to the same effect ------------
bbody = HTML[HTML.index("function _bindSessBadgeReveal("):]
bbody = bbody[:bbody.index("\n}") + 2]
check("6 clicking the session badge reveals the session",
      "sessBadge" in bbody and "revealActiveSession" in bbody, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
