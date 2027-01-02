#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((RED) — the Plan panel header no longer silently truncates the run goal.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""2286b5279c16 (RED) — the Plan panel header no longer silently truncates the run goal.

- the 40-char hard cut (`goal.slice(0, 40)` with no ellipsis) is gone;
- the header shows a short preview ending in an ellipsis + the FULL goal in
  the usual expandable dropdown (`details.goalfull`), escaped;
- the evidence badge (`N` count) explains itself (title: click the row).

Static, deterministic, no model/browser.
Run: python3 tests/acceptance/2286b5279c16_plan_header_expand.py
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

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# The plan-header block. 2026-12-14: a new `$("graphHead").textContent = ""` reset
# line shifted the old positional `split('graphHead")')[2]`; anchor the block on its
# ONE header-building assignment instead (up to the following taskCount write).
_head = (HTML.split('$("graphHead").innerHTML =')[1].split("taskCount")[0]
         if '$("graphHead").innerHTML =' in HTML else "")

check("T1 no silent 40-char goal cut in the header",
      "goal.slice(0, 40)" not in _head)
check("T2 the full goal is rendered escaped in an expandable dropdown",
      "goalfull" in _head and "esc(_goalFull)" in _head
      and "<details" in _head)
check("T3 the preview ends with an ellipsis when the goal is long",
      # 2286b5279c16/e040bdd8274a code + comments sit ~1.5k chars before the dropdown; the
      # preview itself is `_goalPrev = _cut + "…"`.
      "_goalPrev" in HTML
      and "\u2026" in HTML.split('<details class="goalfull">')[0][-2500:])
check("T4 the evidence badge explains itself (click the row to view)",
      'class="ev"' in HTML and "click the row" in HTML.split('class="ev"')[1][:400])
check("T5 counts + history + rewind survive (no regression)",
      '" nodes \u00b7 "' in HTML and "OLD PLAN" in HTML
      and "rewind to just before this todo" in HTML)

check("T6 the full-goal body keeps its line breaks (pre-wrap, not collapsed)",
      ".goalfull-body { white-space: pre-wrap;" in HTML)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
