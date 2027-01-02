#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (ONE language control, for BOTH capture paths, NO auto.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ef9a10b65065 — ONE language control, for BOTH capture paths, NO auto.

2026-12-10 INTENT CHANGE (operator: the it/en control belongs in the sidebar,
above the three dots, as an icon opening a lang menu). The composer select is
GONE — the rail FOOT carries a globe (#langBtn) with it/en in its popover
(#langMenu). Same ONE reader, same memory; only the surface moved. A1–A4 below
were updated for this INTENDED change, not weakened to land a branch.
"""
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string."""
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


UI = os.path.join(REPO, "webui", "index.html")
VOICE = os.path.join(REPO, "src", "longrun", "util", "voice.py")
HTTP = os.path.join(REPO, "src", "longrun", "core", "httpapi.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO) if os.path.isfile(UI) else ""


# A check must judge CODE, not prose: a comment that NAMES the old
# `navigator.language` behaviour is evidence the fix happened, not a regression.
def _strip_comments(_s):
    _s = re.sub(r"<!--.*?-->", "", _s, flags=re.S)
    _s = re.sub(r"/\*.*?\*/", "", _s, flags=re.S)
    # `//` starts a comment only when it is NOT part of a URL: `https://` inside a
    # string literal is payload, and stripping it corrupts the code being judged.
    _s = re.sub(r"(?<!:)//[^\n]*", "", _s)
    return _s


code = _strip_comments(ui)
src = open(VOICE, encoding="utf-8").read() if os.path.isfile(VOICE) else ""
http = open(HTTP, encoding="utf-8").read() if os.path.isfile(HTTP) else ""

# =====================================================================
# A. the control exists, offers it/en ONLY (auto removed 2026-12-10), and
#    DEFAULTS TO THE BROWSER LOCALE
# =====================================================================
check("A1 the rail foot carries the language icon (above the three dots)",
      'id="langBtn"' in ui and 'id="langMenu"' in ui)
check("A1b the composer select is gone (its space belongs to the message box)",
      '<select id="sttLang"' not in ui)
# scope to the popover itself: other menus have their own unrelated options.
_stt = ""
_m = re.search(r'<div id="langMenu".*?</div>', ui, re.S)
if _m:
    _stt = _m.group(0)
check("A2 auto is GONE from the voice menu (it never worked)",
      bool(_stt) and 'auto' not in _stt)
check("A3 it offers it", 'data-lang="it"' in _stt)
check("A4 it offers en", 'data-lang="en"' in _stt)
_fn = ""
_fi = code.find("function _sttLang()")
if _fi >= 0:
    _fn = code[_fi:(_fi + 900)]
check("A5 the DEFAULT is the browser locale (it when Italian, else en)",
      bool(_fn) and 'startsWith("it")' in _fn
      and '"auto"' not in _fn, _fn[:160])
check("A6 the choice is remembered per browser", 'lr.sttLang' in ui)

# =====================================================================
# B. ONE resolver feeds BOTH paths
# =====================================================================
check("B1 _sttLang() is the single reader", "function _sttLang()" in ui)
check("B2 the whisper upload asks it", "_sttLangHeader()" in ui)
check("B3 the browser recognizer asks it", "_sttRecLang()" in ui)
check("B4 the recognizer no longer takes its language from navigator alone",
      "_rec.lang = navigator.language" not in ui)
check("B5 navigator.language survives ONLY as the default picker (no auto fallback)",
      code.count("navigator.language") == 1, code.count("navigator.language"))

# The upload header must carry the control's value, not a sliced browser locale.
_f = code.find("async function _sttFallbackStop()")
_stop = code[_f:(_f + 2000)] if _f >= 0 else ""
check("B6 the mic upload sends the control's language",
      "_sttLangHeader()" in _stop, _stop[:200])
check("B7 the old navigator-derived tag is gone from the upload",
      "navigator.language" not in _stop)
_l = code.find("function _liveFinishUtterance(st)")
_live = code[_l:(_l + 2600)] if _l >= 0 else ""
check("B8 live mode sends the control's language too",
      "_sttLangHeader()" in _live, _live[:200])
check("B9 live mode no longer slices navigator.language",
      "navigator.language" not in _live)

# =====================================================================
# C. the SERVER honours auto as "let whisper detect"
# =====================================================================
check("C1 voice_stt treats an explicit `auto` as no language",
      # 2026-12-09: the rule lives in ONE owner now, `resolve_language()`, which
      # returns "" for the literal `auto`. Same intent, single source of truth.
      re.search(r'v\.lower\(\)\s*==\s*"auto"', src) is not None
      or 'resolve_language(' in src)
check("C2 it still falls back to the configured language when nothing is said",
      # 2026-12-09: `resolve_language` reads LONGRUN_STT_LANG itself; `_detect_lang()`
      # remains the env accessor it delegates to.
      "LONGRUN_STT_LANG" in src and ("_detect_lang()" in src or "resolve_language(" in src))
check("C3 the route passes the header through",
      'X-STT-Lang' in http and "voice_stt(tmp, _lang)" in http)

# =====================================================================
# D. the script still parses
# =====================================================================
node = None
for cand in ("node", os.path.expanduser("~/.local/bin/node")):
    try:
        if subprocess.run([cand, "--version"], capture_output=True).returncode == 0:
            node = cand
            break
    except Exception:
        pass
check("D1 node is available", bool(node), node)
if node:
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", ui, re.S)
    all_ok, errs = True, []
    for idx, b in enumerate(blocks):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
            tf.write(b)
            p = tf.name
        try:
            r = subprocess.run([node, "--check", p], capture_output=True, text=True)
        finally:
            try:
                os.unlink(p)
            except OSError:
                pass
        if r.returncode != 0:
            all_ok = False
            errs.append("block %d: %s" % (idx, (r.stderr or "")[:300]))
    check("D2 every inline script parses", all_ok, "; ".join(errs)[:400])

print()
passed = sum(1 for r in RESULTS if r)
print("ef9a10b65065: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
