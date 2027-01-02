#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a phone/PWA is ASKED for the token, in the app's own dialog.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""1a7b485e6b6c — a phone/PWA is ASKED for the token, in the app's own dialog.

2026-11-11 (operator, from mobile): the installed PWA never asked for the token.
Reproduced with headless Chrome in mobile emulation (`.agent/trash/mobile_token_flow.py`):

  * fresh origin, no stored token -> a NATIVE `prompt()` is the only ask; the app's
    own dialog (the 2026-11-07 "every dialog is the app's own" rule) never opens;
  * a stored but REJECTED token -> no ask at all: every `/api` call 401s and the
    "Browser is not authenticated" card sits inside the sessions drawer, which is
    CLOSED by default on a phone, so the phone shows an empty app.

Pins: the ask is the app modal, a stored token is probed and a rejected one re-opens
the ask, and the probe is bounded so an offline phone does not stall boot.

Run: python3 tests/acceptance/1a7b485e6b6c_mobile_token_ask.py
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

UI = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# --- A: the ask is the app's own dialog, never the browser's -------------------
check("A1 the boot token ask is not a native prompt()",
      'prompt("Longrun API token' not in UI, "")
check("A2 the ask is the shared in-app modal (uiAsk)",
      "async function askServerToken(" in UI
      and "uiAsk({" in UI and 'title: "Connect to Longrun"' in UI, "")
check("A3 the typed token is probed before it is stored",
      "await tokenState(t)" in UI and 'if (st === "ok") return t;' in UI, "")
check("A4 a token the server cannot be asked about is kept, not discarded",
      'if (st !== "rejected") return t;' in UI, "")

# --- B: a stored but rejected credential asks again ---------------------------
check("B1 the stored token is validated at boot",
      "if (await tokenState(TOKEN) !== \"rejected\") return TOKEN;" in UI, "")
check("B2 a rejected stored token is cleared before the ask",
      'setTOKEN(""); localStorage.removeItem("sf_token");' in UI, "")
# 06cce0d (2026-11-14, "Never destroy a saved token on a rejected 401"): the ask now
# receives the rejected token as its initial value and its result is still the value
# written to `sf_token` — an accepted token replaces it, a cancelled dialog keeps the
# saved one. Same intent: what the dialog returned is what the browser stores.
check("B3 the ask result is what the browser stores",
      "const t = await askServerToken(TOKEN);" in UI
      and 'if (t) { setTOKEN(t); localStorage.setItem("sf_token", TOKEN); }' in UI
      and 'setTOKEN((await askServerToken("")) || "");' in UI
      and 'localStorage.setItem("sf_token", TOKEN);' in UI, "")

# --- C: an offline phone must not stall on the probe --------------------------
check("C1 the token probe is bounded (a dead network decides nothing)",
      "new AbortController()" in UI and "ctl.abort()" in UI, "")

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
