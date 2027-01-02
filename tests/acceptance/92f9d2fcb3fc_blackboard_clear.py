#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the blackboard can be emptied, and the editor survives the Control deck.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""92f9d2fcb3fc — the blackboard can be emptied, and the editor survives the Control deck.

Operator: "Swarm and blackboard non capisco … si possono cancellare le cose che
si fanno? rimangono per sempre lì? c'è un clear all?" and "se vado page control
l'editor è staccato alla sua finestra, non la riesco più a spostare o chiudere".

Contract:
  A) swarm.clear() really empties the board (one topic, or all), and the version
     counter restarts from #1 (ids follow the surviving entries).
  B) DELETE /api/blackboard is wired to it.
  C) The panel offers `clear all` with a confirm; the three explanatory prose
     cards are tooltips; the Subagents cross-link survives.
  D) The floating editor is moved out of the inert #app while Control is up and
     put back exactly where it was afterwards.

Run: python tests/acceptance/92f9d2fcb3fc_blackboard_clear.py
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

TMP = tempfile.mkdtemp(prefix="v642_")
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
EDITOR = src("webui", "assets", "editor.js")
API = src("src", "longrun", "core", "api_v02.py")

from longrun.agent import swarm as S   # noqa: E402 — after the env is set

# ---- A. the store ------------------------------------------------------------
S.post("t1", "first")
S.post("t2", "second")
S.post("t1", "third")
check("A1 three entries are stored", len(S.get(limit=10)) == 3, S.get(limit=10))
r = S.clear("t1")
check("A2 clear(topic) removes only that topic", r.get("removed") == 2
      and [e["topic"] for e in S.get(limit=10)] == ["t2"], r)
r2 = S.clear()
check("A3 clear() empties the board", r2.get("removed") == 1 and S.get(limit=10) == [], r2)
e = S.post("t", "after the clear")
check("A4 versions restart from #1 (ids follow the surviving entries)",
      e.get("version") == 1, e.get("version"))

# --- one entry at a time (operator: "i cant delete things 1 2 etcetera") ------
d1 = S.post("dl", "keep one")
d2 = S.post("dl", "delete me")
d3 = S.post("dl", "keep two")
rd = S.delete(d2["id"])
check("A5 delete(id) removes ONE entry and only that one",
      rd.get("ok") and [x["id"] for x in S.get(limit=10)] == [d3["id"], d1["id"], e["id"]], rd)
check("A6 the versions of the survivors are NOT renumbered",
      [x["version"] for x in S.get(limit=10)] == [4, 2, 1], S.get(limit=10))
check("A7 a deleted version is never minted again",
      S.post("dl", "after the delete").get("version") == 5)
check("A8 deleting an unknown id is a clean refusal, not a crash",
      S.delete("nope").get("ok") is False)

# ---- B. the route ------------------------------------------------------------
del_section = API[API.find('if method == "DELETE":'):]
check("B1 DELETE /api/blackboard exists", 'if path == "/api/blackboard":' in del_section)
check("B2 it calls swarm.clear with the topic filter", "_SWARM.clear(qs.get(\"topic\"))" in del_section)
check("B3 the store has the function", "def clear(topic=None):" in src("src", "longrun", "agent", "swarm.py"))
check("B4 ?id= removes ONE entry through swarm.delete",
      'qs.get("id")' in del_section and "_SWARM.delete(eid)" in del_section)

# ---- C. the panel ------------------------------------------------------------
check("C1 the panel offers a real clear-all", 'data-call="bbClearAll"' in UI)
check("C2 it asks before wiping", 'confirmDelete("delete every blackboard entry' in UI)
check("C3 it calls the DELETE door", 'api("DELETE", "/api/blackboard")' in UI)
check("C4 the three prose cards are gone", "What this tab is (and is not)" not in UI
      and "Two ways" not in UI and "One source of truth: <code>GET / POST /api/blackboard</code>" not in UI)
check("C5 what the tab is survives as a tooltip",
      'title="Not the subagent engine — the model, the parallel limit' in UI)
check("C6 the spend warning is still on screen", "costs N+1 model calls" in UI)
check("C7 the Subagents cross-link survives (JAG-536)", 'data-call="gotoSubagents"' in UI)
check("C8 every row has its own delete control",
      '"bbDeleteEntry"' in UI
      and "del.dataset.args = JSON.stringify([e.id, e.version])" in UI
      and "async function bbDeleteEntry(id, version)" in UI)
check("C9 the post field is a wrapping textarea and has no auto-reformat ✨",
      '<textarea aria-label="blackboard entry" id="bbContent"' in UI
      and '["blackboard.topic", "#bbContent"' not in UI)

# ---- D. the floating editor over Control -------------------------------------
check("D1 the settle helper exists", "function _dockControlSettle()" in UI)
check("D2 Control detaches the floating window from inert #app",
      'document.body.appendChild(dk)' in UI and 'app.setAttribute("inert", "")' in UI)
check("D3 leaving Control puts it back where it was",
      # 2026-11-29 (operator): showSessions gained a `keepPanel` parameter — an ORG float
      # panel's single click keeps the panel up while the session opens — so the old
      # `showSessions() {` skin is gone; the CONTRACT (the settle helper returns the editor
      # to its home slot) is unchanged.
      "dk._home.insertBefore(dk, dk._homeNext || null)" in UI
      and "function showSessions(keepPanel) {" in UI)
check("D4 both transitions call it", UI.count("_dockControlSettle();") >= 2)
check("D5 a dock/float switch re-places it too",
      "window._dockControlSettle();" in EDITOR)

print("\nv642: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
