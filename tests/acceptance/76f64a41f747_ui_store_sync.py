# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (one row per session, one shape per model, one exit per store.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""76f64a41f747 — one row per session, one shape per model, one exit per store.

Operator: "riguarda tutta la webui e codebase (che devono essere synced) per
questa tipologia di schifezze" — after 11470fa4b9b7 fixed the Improvements panel, the
same audit was run over the rest of the UI/backend pair. Three findings were
real:

  A) the session rail drew the SAME session once per group it qualified for
     (Pinned AND its team, Pinned AND "No team", once per team when it belonged
     to several) — one object, two or three rows.
  B) `memory.costlog.clear()` existed with no route and no control: a dead
     object, and the embedding cost ledger could never be reset.
  C) the same model printed as `deepseek/...` in the Control deck and as
     `openrouter:deepseek/...` in Settings ▸ Models — two shapes, one object.

Stdlib only, deterministic, isolated temp dirs.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)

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

tmp = tempfile.mkdtemp(prefix="v652-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
os.environ["LONGRUN_CODEBASE_DIR"] = os.path.join(tmp, "codebase")
os.environ["LONGRUN_KNOWLEDGE_DIR"] = os.path.join(tmp, "knowledge")
os.environ["LONGRUN_EMBEDDING_DIR"] = os.path.join(tmp, "embedding")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name +
          ((" :: " + str(detail)) if (detail and not ok) else ""))


UI = _read_spa(REPO)
API = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
           encoding="utf-8").read()
ORBIT = _read_deck(REPO)

# ---- A. the session rail draws a session ONCE --------------------------------
check("A1 the rail keeps a drawn set for the render pass",
      "const _drawn = new Set();" in UI)
# f853eef9ef04: the pinned group is ordered by the shared sort comparator (_sessSort), which
# still guarantees the system row first and pins before anything else.
check("A2 Pinned claims its rows first",
      "pinGroup.forEach(s => _drawn.add(s.id));" in UI
      and "visible.filter(s => isPinned(s.id)).sort(_sessSort)" in UI)
check("A3 'No team' skips what Pinned already drew",
      "teamsOf(s).length === 0 && !_drawn.has(s.id)" in UI
      and "adhoc.forEach(s => _drawn.add(s.id));" in UI)
check("A4 a team skips every session drawn above it",
      "teamsOf(s).includes(t.id) && !_drawn.has(s.id)" in UI
      and "ss.forEach(s => _drawn.add(s.id));" in UI)
check("A5 the old 'drawn once per group' contract is gone from the CSS note",
      "DRAWN once per group" not in UI)

# ---- B. the embedding cost log has an exit -----------------------------------
from longrun.memory import costlog  # noqa: E402

costlog.clear()
check("B1 clear() on an empty log returns 0", costlog.clear() == 0)
costlog.record("m1", provider="p", tokens=10, est_cost_usd=0.1)
costlog.record("m2", provider="p", tokens=20, est_cost_usd=0.2)
n = costlog.clear()
check("B2 clear() reports what it removed", n == 2, n)
check("B3 the log is actually empty afterwards", costlog.list_all() == [],
      costlog.list_all())
check("B4 the route is wired",
      'if path == "/api/embedding/costs":' in API.split('if method == "DELETE":')[1]
      and "_cl.clear()" in API)
check("B5 the panel has the control, behind a confirm",
      'data-call="emCostsClear"' in UI
      and "async function emCostsClear()" in UI
      and 'api("DELETE", "/api/embedding/costs")' in UI
      and "wipe the whole embedding cost log?" in UI)
check("B6 the module docstring no longer claims 'never pruned'",
      "never pruned" not in open(os.path.join(REPO, "src", "longrun", "memory",
                                              "costlog.py"), encoding="utf-8").read())

# ---- C. one model, one name ---------------------------------------------------
check("C1 the deck labels a model with its canonical ref",
      "return {ref: ref, label: ref};" in ORBIT)
check("C2 no surface relabels it as a bare id",
      "label: m.id" not in ORBIT)
check("C3 the canonical form is provider:id",
      'return "%s:%s"' in open(os.path.join(REPO, "src", "longrun", "model",
                                            "providers.py"), encoding="utf-8").read())

print("\n---\nv652: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
