#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (squeezing the sessions rail never makes a panel icon disappear (JAG-936).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""61326f4bdb10 — squeezing the sessions rail never makes a panel icon disappear (JAG-936).

Operator, 2026-11-17: *"squeezing session LH panel causes icon to disappear"* — with
a screenshot of a narrow rail where the head showed only two of its four panel
buttons.

Nothing hid them in code. Measured live (CDP, `#aside` forced to 150/180/220/280):
the head was ONE 36px flex row that had to hold the label, the fold control and four
24px buttons (~102px), and the rail is 220px wide BY DEFAULT (min 150) — so at the
default width the row already overflowed the `aside`'s `overflow: hidden` and the
last buttons were CLIPPED. Two of four were simply not there.

Contract pinned here (source — the browser geometry is measured by hand):
  A1 the head may grow instead of clipping (height auto, min-height keeps the token)
  A2 the row wraps as the fallback, with the icon block `flex: 0 0 auto` so buttons
     can never shrink below their 24px target
  A3 the label is the thing that gives way below 250px (container query), so the
     head is ONE row of controls at the 220px default
  A4 the four buttons keep their 24x24 target (WCAG 2.2 AA) — nothing is shrunk
  A5 the rule is declared AFTER the RH-2 head block that pins the old fixed-height
     geometry (an override placed before it would lose)
  A6 the grow rule is the SHARED one: 2026-11-22 gave both rail heads the same
     anatomy (the inspector no longer keeps a private fixed height)

Run: python3 tests/acceptance/61326f4bdb10_rail_head_icons_never_clip.py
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

HTML = _read_spa(REPO)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


RH2 = ("aside .rail-head, #inspector .insp-tools {\n"
       "    height: var(--rail-hd);")
I = HTML.find("aside .rail-head, #inspector .insp-tools { height: auto; min-height: var(--rail-hd);")
CQ = HTML.find("@container rail (max-width: 249px)")

check("A1 the head may grow instead of clipping",
      I > 0 and "height: auto; min-height: var(--rail-hd);" in HTML, "offset=%d" % I)
check("A2 the row wraps and the icon block cannot shrink",
      "aside .rail-head h2, #inspector .insp-tools h2 { flex-wrap: wrap; row-gap: 4px; min-width: 0; }" in HTML
      and "aside .rail-head h2 .srail-tools { flex: 0 0 auto; margin-left: auto; }" in HTML
      and "aside .rail-head h2 .srail-tools button { flex: 0 0 auto; }" in HTML, "")
check("A3 the label yields first below 250px (one row of controls at the 220px default)",
      CQ > 0 and '#aside { container-type: inline-size; container-name: rail; }' in HTML
      and "aside .rail-head h2 .hd-name { display: none; }" in HTML[CQ:CQ + 200],
      "container@%d" % CQ)
check("A3b the label ellipsizes rather than overlapping when it is shown",
      "aside .rail-head h2 .hd-name { min-width: 0; overflow: hidden;" in HTML, "")
check("A4 the four panel buttons keep their 24x24 target",
      ".srail-tools button { width: 24px; height: 24px; padding: 0; border-radius: 6px;" in HTML,
      "")
check("A5 declared AFTER the RH-2 head block it relaxes",
      I > 0 and RH2 in HTML and I > HTML.find(RH2), "rh2@%d" % HTML.find(RH2))
check("A6 both rail heads share the grow rule (no private fixed height left)",
      I > 0 and HTML.count("aside .rail-head, #inspector .insp-tools { height: auto") == 1
      and "\n  #inspector .insp-tools { height:" not in HTML, "")
check("A7 the four buttons are still in the DOM, in order",
      all(('id="%s"' % i) in HTML for i in ("railAgents", "railJobs", "railOrg", "railConst"))
      and HTML.find('id="railAgents"') < HTML.find('id="railConst"'), "")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
