#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the inspector's order and the empty states that were pure decoration.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""67f6ac7fc0bd — the inspector's order and the empty states that were pure decoration.

Operator, verbatim: "il serch deve stare sopra", "togli quel titolone pending
changes non serve a un cazzo", and the Codebase card printed the same verdict
twice (auto-index line + freshness banner).

Contract:
  A) Codebase: the search card is the FIRST card of the section; the status card
     comes after it.
  B) Workspace / pending changes: no caps title, and the state (`#editsStat`)
     lives on the action row next to refresh / approve all / reject all.
  C) Codebase status: auto-index + freshness are ONE `.cb-line.cb-wrap` line;
     the old banner classes are colours, not boxes.

Run: python tests/acceptance/67f6ac7fc0bd_inspector_order.py
"""
import os
import re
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

TMP = tempfile.mkdtemp(prefix="v640_")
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

# ---- A. Codebase: search on top ---------------------------------------------
sec = UI[UI.find('data-insp="codebase"'):]
sec = sec[:sec.find("</section>")]
check("A1 the search input is the first control of the Codebase section",
      sec.find('id="cbQuery"') > 0 and sec.find('id="cbQuery"') < sec.find('id="cbMeta"'),
      "cbQuery=%d cbMeta=%d" % (sec.find('id="cbQuery"'), sec.find('id="cbMeta"')))
check("A2 the status card still exists (the counts are real state)",
      'id="cbMeta"' in sec and 'role="status"' in sec)

# ---- B. pending changes ------------------------------------------------------
check("B1 no caps title for pending changes",
      "Pending changes \u00b7" not in UI and "PENDING CHANGES" not in UI)
acts = UI[UI.find('id="editsList"'):]
acts = acts[:acts.find("</section>")]
check("B2 the state is the first item of the action row",
      re.search(r'<div class="acts">\s*<span id="editsStat"', acts) is not None, acts[:160])
check("B3 the three actions survive as inline links",
      'data-call="loadEdits"' in acts and 'data-call="approveEdits"' in acts
      and 'data-call="rejectEdits"' in acts)

# ---- C. one auto-index line --------------------------------------------------
check("C1 auto-index and freshness share ONE wrapping line",
      '<div class="cb-line cb-wrap">auto-index <b>' in UI)
check("C2 the freshness verdict is a colour, not a banner",
      ".cb-stale { color: var(--warn); }" in UI and ".cb-fresh { color: var(--ok); }" in UI
      and ".cb-auto" not in UI)
check("C3 the wrap rule is explicit",
      ".cb-line.cb-wrap { white-space: normal; }" in UI)

print("\nv640: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
