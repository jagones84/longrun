#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (delete an older plan for real, compact Workspace rail, clickable policy (JAG-514).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""4bd50962facc — delete an older plan for real, compact Workspace rail, clickable policy (JAG-514).

Three operator asks, each pinned at the level where it can actually regress:

  A  an "older plan" can be DELETED — not hidden. The nodes ARE the plan (the tasks
     panel, the model prompt and the Control constellation all read the same graph),
     so dropping them clears every surface at once, dangling deps are pruned, the
     CURRENT plan is refused, and the write is persisted + published;
  B  the UI offers the ✕ per older plan (OUTSIDE the <details>, so it is clickable
     while the group is collapsed) and posts to the session-scoped endpoint;
  C  the right rail lost the duplicate card: save sits next to the path, the editor
     hand-off sits next to browse, and the old Files card is gone from markup AND code;
  D  one shared Compaction settings form owns policy fields and clickable files;
     the Context rail has no duplicate policy editor.

Deterministic: temp graph dir, no server, no model, no network.
Run: python3 tests/acceptance/4bd50962facc_plan_delete_workspace.py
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

TMP = tempfile.mkdtemp(prefix="sf-v512-")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "data")
os.environ.setdefault("LONGRUN_DATA_DIR", os.path.join(TMP, "appdata"))
os.environ.setdefault("LONGRUN_CONFIG_DIR", os.path.join(TMP, "cfg"))
os.environ.setdefault("LONGRUN_DB", os.path.join(TMP, "events.db"))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import taskgraph as TG   # noqa: E402


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)
HTTPAPI = _read("src", "longrun", "core", "httpapi.py")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ------------------------------------------- A: deleting a plan is REAL ------
G = TG.ensure("v512s", session_id="v512s", goal="demo")
OLD = TG.add_node(G, "old plan step")
OLD2 = TG.add_node(G, "old plan step 2")
TG.begin_plan(G)                                   # -> plan 2 (current)
NEW = TG.add_node(G, "current step", deps=[OLD["id"]])   # a dep that will dangle

res = TG.drop_plan("v512s", 1)
g2 = TG.load("v512s")
ids = [n["id"] for n in g2["nodes"]]
check("A1 drop_plan removes every node of that plan from the graph",
      res.get("ok") is True and res.get("removed") == 2 and ids == [NEW["id"]],
      res)
check("A2 the removal is PERSISTED (a reload does not bring the plan back)",
      OLD["id"] not in ids and OLD2["id"] not in ids)
check("A3 a dep pointing at a dropped step is pruned (nothing waits forever)",
      g2["nodes"][0]["deps"] == [], g2["nodes"][0]["deps"])
check("A4 it reports what it did (counts for the toast)",
      res.get("plan") == 1 and res.get("node_count") == 1, res)

cur = TG.drop_plan("v512s", 2)
check("A5 the CURRENT plan is refused (the model may be working on it)",
      cur.get("ok") is False and "CURRENT" in (cur.get("error") or ""), cur.get("error"))
missing = TG.drop_plan("v512s", 9)
check("A6 a plan with no steps is refused, not silently 'ok'",
      missing.get("ok") is False and "no steps" in (missing.get("error") or ""))
nograph = TG.drop_plan("never-existed", 0)
check("A7 an unknown session is an honest error",
      nograph.get("ok") is False and "no task graph" in (nograph.get("error") or ""))

# --------------------------------- B: the UI wires the ✕ to that route ------
check("B1 the panel renders a ✕ per older plan",
      '<button class="plan-drop" data-plan="' in HTML)
check("B2 the ✕ sits OUTSIDE the <details> (a closed group hides its children)",
      '<div class="older-wrap"><details class="older-plans">' in HTML
      and ".older-wrap > .plan-drop" in HTML)
check("B3 clicking it calls the delete, with a confirm (no accidental wipe)",
      "async function dropPlan(p)" in HTML and "confirmDelete(" in HTML
      and '"/graph/plan/drop"' in HTML)
check("B4 the endpoint exists server-side, session-scoped",
      '"/graph/plan/drop"' in HTTPAPI and "taskgraph.drop_plan(" in HTTPAPI)
check("B5 the click does not toggle the <details> around it",
      "e.preventDefault(); e.stopPropagation(); dropPlan(" in HTML)

# ------------------------------------------- C: the rail lost the copy ------
check("C1 the duplicate Files card is gone from the markup",
      'Files · workspace' not in HTML and 'id="filesRoot"' not in HTML
      and 'id="fileMsg"' not in HTML)
check("C2 no dead references to the removed card remain in the code",
      'filesRoot' not in HTML and 'fileMsg' not in HTML)
check("C3 save sits on the same row as the path (vertical space saved)",
      'id="wsSave"' in HTML[HTML.index('id="wsPath"'):HTML.index('id="wsPath"') + 420])
check("C4 the editor hand-off moved next to browse",
      # 67f6ac7fc0bd: the caps "Pending changes" title is gone, so the card boundary is
      # the end of the Workspace section instead of a heading that no longer exists.
      'data-call="SparkEditorToggle"' in HTML[HTML.index('id="wsCard"'):HTML.index('data-insp="codebase"')])
check("C5 the hand-off still goes through ONE function (no inline handler)",
      HTML.count("window.SparkEditor.toggle()") == 1
      and HTML.count('data-call="SparkEditorToggle"') == 2)

# ------------------------------- D: the policy file is clickable ------------
SETTINGS = _read("src", "longrun", "core", "settings.py")
check("D1 Context has no duplicate auto-compaction policy controls",
      all(token not in HTML for token in (
          'id="cmpTrigger"', 'id="cmpTarget"', 'id="cmpKeep"',
          "saveCompactionPolicy", "loadCompactionPolicy")))
check("D2 Compaction Settings links config files into the editor",
      'data-cat="compaction"' in HTML and "data-config-files" in HTML
      and "function _settingsFileLinks(files)" in HTML
      and 'openInEditor(link.dataset.configFile, { mode: "code" })' in HTML)
check("D3 saving Compaction refreshes links for the new local overlay",
      "config/compaction.local.yaml" in SETTINGS
      and "if (Array.isArray(r.files))" in HTML
      and "fileList.innerHTML = \"· \" + _settingsFileLinks(r.files)" in HTML)

print("---")
ok = sum(results)
print("\nv512: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
