# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (mobile theme + Plan goal box (JAG-431h).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""000af65f041a — mobile theme + Plan goal box (JAG-431h).

Two WebUI fixes:
  1. On a phone the sessions drawer (`#aside`) and the bottom tab bar (`#tabbar`)
     hardcoded a dark background, so the sand/light theme was NOT applied there.
     They now use the theme tokens (`--aside` / `--menubg`).
  2. The Plan panel's goal input sat on the same row as the ▶ goal / clear / reset
     buttons, leaving it a sliver on a narrow panel. It is now a full-width row of
     its own, BELOW the buttons, spanning the panel width.

Pins the markup/CSS in webui/index.html. Deterministic, offline.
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



def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- 1: the mobile drawers follow the theme ---------------------------------
check("1a the mobile #aside drawer no longer hardcodes a dark background",
      "rgba(10,12,24,.96)" not in HTML, "")
check("1b the mobile #aside drawer uses the theme token --aside",
      # 2026-10-31: the WebUI refactor retired the decorative backdrop blur; the
      # contract pinned here is the THEME TOKEN, not the blur.
      "background: var(--aside);" in HTML and "rgba(10,12,24,.96)" not in HTML, "")
check("1c the mobile #tabbar no longer hardcodes a dark background",
      "rgba(8,10,20,.85)" not in HTML, "")
check("1d the mobile #tabbar uses the theme token --menubg",
      # 2026-10-31: same as 1b — the token is the contract, the blur is gone.
      "background: var(--menubg);" in HTML and "rgba(8,10,20,.85)" not in HTML, "")

# --- 2: the Plan goal box owns its row and its action ------------------------
# b34eb2491b9b: the four-button wall became two input rows with their action beside them;
# the goal field keeps the full remaining width of its row.
check("2a the goal input owns its row and keeps the remaining width",
      'id="planInp" class="inp u-f1 u-p610 u-fs12"' in HTML, "")
check("2b the goal action sits on the SAME row as its input",
      HTML.index('id="planInp"') < HTML.index('data-call="planGoal"'), "")
check("2c the goal/clear/reset buttons are still present",
      'data-call="planGoal"' in HTML and 'data-call="clearSession"' in HTML
      and 'data-call="resetPlan"' in HTML, "")
check("2d the Plan body starts with the goal row (no button wall above it)",
      HTML.index('id="planInp"') < HTML.index('data-call="showConstellation"'), "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
