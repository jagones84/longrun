#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((evolved 8a74f5953eca) — the Plan header carries no session/job number.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""e040bdd8274a (evolved 8a74f5953eca) — the Plan header carries no session/job number.

A bare "J155"/"J182" prefix read as a team job that does not exist (registry
holds J12-J22; the number was the session's own JAG-169 sequence). The run id
identifies the run; the session lives in the sidebar (roster A id or honest
J sequence, 0d040769599f). Kept: run-start goal label, word-boundary preview.

Static, deterministic, no model/browser.
Run: python3 tests/acceptance/e040bdd8274a_plan_header_truth.py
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


# the whole header-building block: everything before the dropdown body,
# wide enough to include the preview/stale consts above the innerHTML line.
_wide = HTML.split('<div class="goalfull-body">')[0][-2500:]
# The plan-header block. 2026-12-14: a new `$("graphHead").textContent = ""` reset
# line shifted the old positional `split('graphHead")')[2]`; anchor the block on its
# ONE header-building assignment instead (up to the following taskCount write).
_head = (HTML.split('$("graphHead").innerHTML =')[1].split("taskCount")[0]
         if '$("graphHead").innerHTML =' in HTML else "")

check("T1 the plan header carries no session/job number prefix",
      # 2026-12-13: scope the `_jid` clause to the HEADER block, not the whole SPA.
      # `04-toolcards.js` legitimately reuses the name `_jid` for a job-sheet regex
      # (unrelated to this header), which made the old whole-HTML scan a false
      # positive. The header's own prefix is gone; the intent is unchanged.
      "const _jid" not in _head and '"J" + curJob + " · "' not in HTML
      and "session number" not in _head,
      "run id identifies the run, nothing else")
check("T2 a run-start goal is labelled as such once plans moved on",
      "run-start goal" in _wide and "plan_base" in _wide)
check("T3 the preview cuts at a word boundary, not mid-word",
      'lastIndexOf(" ")' in _wide)
check("T4 no regression (run id, counts, dropdown, history, rewind)",
      # 2026-12-05: the run id is printed WHOLE (`_rid`) instead of being sliced.
      "esc(_rid)" in _head and "graph.run_id" in HTML and "nodes \u00b7 " in _head
      and "goalfull" in _head
      and "OLD PLAN" in HTML and "rewind to just before this todo" in HTML)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
