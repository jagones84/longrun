#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the same rule everywhere in the rail: one primary action, the rest inline.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""fcc018ad8dd5 — the same rule everywhere in the rail: one primary action, the rest inline.

v632-b34eb2491b9b established the pattern (data first, actions as inline links, prose only
where it is NOT self-evident). This locks it for the three sections that still
carried a paragraph and a row of full buttons: Terminal, Workspace ▸ pending
changes, Codebase.

Contract:
  A) Terminal: the 3-line "one shell per caller" paragraph left the body and
     lives in the section-header tooltip; clear / reset are inline links.
  B) Pending changes: refresh / approve all / reject all are inline links in the
     same `.acts` row (the data-call doors are untouched).
  C) Codebase: `⚡ build` stays the one button; files / status / clear are links.

Run: python tests/acceptance/fcc018ad8dd5_rail_actions.py
"""
import os
import sys
import tempfile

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

TMP = tempfile.mkdtemp(prefix="v635_")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPHS_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "threads", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


UI = _read_spa(REPO)

# ---- A. Terminal --------------------------------------------------------------
check("A1 the paragraph left the body", "One shell per caller —" not in UI)
check("A2 the rule stays reachable in the section tooltip",
      'title="one persistent shell per caller:' in UI)
check("A3 clear / reset are inline links, ids and handlers intact",
      '<button class="lnk" data-call="termClear"' in UI
      and '<button class="lnk" data-call="termReset"' in UI
      and "function termReset" in UI)

# ---- B. Pending changes -------------------------------------------------------
check("B1 the three review actions are inline links",
      '<button class="lnk" data-call="loadEdits"' in UI
      and '<button class="lnk" data-call="approveEdits"' in UI
      and '<button class="lnk" data-call="rejectEdits"' in UI)
check("B2 the verbs are still readable", ">approve all</button>" in UI
      and ">reject all</button>" in UI and ">refresh</button>" in UI)

# ---- C. Codebase --------------------------------------------------------------
check("C1 build stays the one primary button",
      '<button class="ghost" id="cbBuildBtn"' in UI)
check("C2 files / status / clear are inline links",
      '<button class="lnk" data-call="cbFiles"' in UI
      and '<button class="lnk" data-call="cbStatus"' in UI
      and '<button class="lnk" data-call="cbClear"' in UI)

print("\nv635: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
