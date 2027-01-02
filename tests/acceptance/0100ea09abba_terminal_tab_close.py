#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Terminal panel's "×": an extra tab can be CLOSED, not only opened.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0100ea09abba — the Terminal panel's "×": an extra tab can be CLOSED, not only opened.

54bcb4239f44 gave the operator a "+"; without a per-tab door the only way to free one
was to SELECT it and hit `reset` — one tab at a time, and undocumented. This test
pins the closing half, without a browser and without spawning a shell:

  A) the tab markup really carries a × for an OPERATOR tab, and ONLY for one:
     the session shell has `reset`, and a `run_` tab belongs to a live agent run
     (an × there would kill an agent's shell mid-command, with no way back);
  B) `termClose()` resets THAT key (not the selected one) and, when the closed
     tab is the one on screen, falls back to the session shell instead of leaving
     the panel pointing at a dead key;
  C) it refuses the session shell and an empty key, so the two cases A) excludes
     cannot be reached through the function either — the markup and the function
     agree;
  D) the kill route is `/api/term/reset` (which pops the key from the pool and
     kills the process), not a second endpoint nobody serves.

Run: python tests/acceptance/0100ea09abba_terminal_tab_close.py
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

UI_PATH = os.path.join(REPO, "webui", "index.html")

UI = _read_spa(REPO)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# The three blocks under test, sliced out of the SPA so an assertion cannot be
# satisfied by a match elsewhere in a 16k-line file.
def block(start, end_marker, span=2600):
    i = UI.find(start)
    if i < 0:
        return ""
    j = UI.find(end_marker, i + len(start))
    return UI[i:(j if j > 0 else i + span)]


TABS = block("async function termTabs()", "function termSelect(")
CLOSE = block("async function termClose(", "/* JAG-1602", 1200)

# --- A. the markup carries a × for an operator tab only -------------------
check("termTabs() exists and is non-empty", len(TABS) > 400, len(TABS))
check("termTabs() renders a close control (data-termx)",
      'data-termx="' in TABS)
check("the × is gated on THIS session's tab namespace",
      'indexOf("t_" + sessionId + "_") === 0' in TABS)
check("the × is labelled (accessible name, not a bare glyph)",
      'aria-label="close shell"' in TABS and "\\u00d7" in TABS)
check("closing a tab does NOT also select it",
      "ev.stopPropagation()" in TABS)
# A <button> inside a <button> is invalid HTML: the pair is wrapped.
check("tab + × are wrapped, not nested buttons",
      'class="term-tabwrap"' in TABS and "<span class=\"term-tabwrap\">" in TABS)
# A run tab must stay un-closable: its shell dies with the run.
check("a run_/session tab gets NO × (only closable() ones are wrapped)",
      "if (!closable(t)) return tab;" in TABS)
check("CSS styles the ×", ".term-tabx" in UI and ".term-tabx:hover" in UI)

# --- B. termClose kills THAT key and falls back on screen --------------
check("termClose() exists", len(CLOSE) > 200, len(CLOSE))
check("termClose() is called with the CLICKED key",
      "termClose(el.getAttribute(\"data-termx\"))" in TABS)
check("termClose resets the key it was given (not the selected one)",
      'api("POST", "/api/term/reset", { session: key })' in CLOSE)
check("closing the tab on screen falls back to the session shell",
      'if (_termKey === key) { _termKey = "";' in CLOSE)
check("termClose refreshes the tab list AND the log",
      "termTabs()" in CLOSE and "_termTick()" in CLOSE)

# --- C. the function refuses what the markup hides ---------------------
check("termClose refuses the session shell",
      "if (!key || key === sessionId) return;" in CLOSE)
check("the markup and the function agree on what is closable",
      'indexOf("t_" + sessionId + "_") === 0' in TABS
      and "key === sessionId" in CLOSE)

# --- D. the kill route is the served reset, not a phantom endpoint -----
reset_path = os.path.join(REPO, "src", "longrun", "core", "api_v02.py")
API = open(reset_path, encoding="utf-8").read()
check("a /api/term/reset route is served", '"/api/term/reset"' in API)
# Count the endpoints termClose actually CALLS (the surrounding prose names
# `/api/term/reset` too, and a raw grep over the block counts the comment).
CLOSE_CALLS = re.findall(r'api\("POST",\s*"(/api/term/[a-z]+)"', CLOSE)
check("termClose invents no second endpoint",
      CLOSE_CALLS == ["/api/term/reset"], CLOSE_CALLS)
# reset is the KILL: it pops the key from the pool and kills the process.
TERM = open(os.path.join(REPO, "src", "longrun", "tools", "term.py"),
            encoding="utf-8").read()
RESET_FN = TERM[TERM.find("def reset(key):"):][:420]
check("term.reset pops the key and kills the shell",
      "_SHELLS.pop(" in RESET_FN and ".kill()" in RESET_FN)

print("\nv1603: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
