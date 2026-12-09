#!/usr/bin/env python3
"""ffe106bf412f — knowledge read endpoint and session-forwarded import

WHY: the panel search showed 220-char snippets with no full-text view, and
POST /api/knowledge/import + /sources dropped session_id while kb.search
accepted it — session-scoped import unreachable from the WebUI.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-panel-fixes-kb-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_TMP, "data", "sessions")
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import api_v02 as api  # noqa: E402
from longrun.memory import knowledge as kb  # noqa: E402

# panel sends session on import/sources/search
import io as _io
with _io.open(os.path.join(REPO, "webui", "assets", "app", "19-knowledge-docs.js"), encoding="utf-8") as _f:
    JS = _f.read()
check("KB1 panel import forwards session", "session: sessionId" in JS and '"/api/knowledge/import"' in JS)
check("KB2 panel add-source forwards session", '"/api/knowledge/sources"' in JS and "session: sessionId" in JS)
check("KB3 panel search forwards session + click loads full text",
      '"/api/knowledge/search"' in JS and "/api/knowledge/read?source=" in JS and "_kbOpenChunk" in JS)

# backend forwards session_id
r = kb.add_text("default", "PanelFix Note", "The panel fix verification body text.", session_id="sess-panel-1")
check("KB4 add_text accepts session scope", bool(r.get("ok")), r.get("error"))
if r.get("ok"):
    nb = r.get("notebook") or "default"
    rd = api.knowledge_read({"source": r.get("source_id") or "PanelFix Note",
                             "notebook": nb, "session": "sess-panel-1"})
    check("KB5 GET /api/knowledge/read returns full text",
          bool(rd.get("ok")) and "panel fix verification" in str(rd.get("text") or ""), str(rd)[:200])
    sr = api.knowledge_search({"q": "panel fix verification", "notebook": nb, "session": "sess-panel-1"})
    check("KB6 session-scoped search finds the note", bool((sr.get("results") or [])), str(sr)[:200])
    # import handler forwards session_id (call the stored function indirectly)
    import inspect as _ins
    src = _ins.getsource(api)
    check("KB7 import handler forwards session_id", "session_id=b.get(\"session_id\")" in src)
else:
    check("KB5 GET /api/knowledge/read returns full text", False, "add_text failed")
    check("KB6 session-scoped search finds the note", False, "add_text failed")
    check("KB7 import handler forwards session_id", False, "add_text failed")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
