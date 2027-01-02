#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the team header toggles on a click, the architect never runs local, and the) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5fe07bb7a727 — the team header toggles on a click, the architect never runs local, and the
deck stops growing.

Operator, 2026-11-08:
  *"still i can't manually expand a team in the Agents panel in Control"*
  *"the checkbox only agents without ROLE.md"* (it was the widest thing in the bar)
  *"can the architect edit specific things with no need to recreate from zero … does its
    tools enable to edit anything … everything settable by the webui?"*
  *"the architect is never finishing … its LLM model set in the session chatbox is not
    working (it's a local model)"*
  *"i cannot collapse the architect work by a single word"*
  *"make a bit smaller the setting gear and remove that frame"*
  *"the panels in control shall be bottom anchored to the bottom of the html page"*

Root cause of the click, found in the engine: `DragSort.bind` called
`setPointerCapture` on POINTERDOWN, which retargets the compatibility `click` to the
capture element — so the team header's own disclosure never received it (db4a5c28f295 only fixed
the suppression, not the retargeting). Capture is now taken when the drag really starts.

Pinned here:
  A) a click keeps its target; the capture is deferred past the move threshold;
  B) the deck: a two-word checkbox, a one-word disclosure for the record, a page-filling
     grid, and a bounded wait on the run;
  C) an automation turn NEVER runs on a local model;
  D) the settings gear is smaller and frameless;
  E) every field the WebUI can set on an object has a tool property that sets it.

Deterministic: temp dirs, no model, no network.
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

TMP = tempfile.mkdtemp(prefix="sf-888-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_WORKSPACES_ROOT"] = os.path.join(TMP, "ws")
for _d in ("sessions", "graphs", "roles", "ws"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


DRAG = open(os.path.join(REPO, "webui", "assets", "dragsort.js"), encoding="utf-8").read()
ORBIT = _read_deck(REPO)
INDEX = _read_spa(REPO)

# ---- A: a click on a control inside a drag handle keeps its target ----------
_down = DRAG[DRAG.index('handle.addEventListener("pointerdown"'):DRAG.index('handle.addEventListener("touchstart"')]
check("A1 pointerdown does NOT capture (that is what ate the click)",
      "setPointerCapture(e.pointerId)" not in _down)
check("A2 the capture happens when the drag really starts (threshold first)",
      "if (!state.live) {" in _down
      and "Math.hypot(ev.clientX - state.startX, ev.clientY - state.startY) < MOVE_PX" in _down
      and "handle.setPointerCapture(state.pointerId)" in _down)
check("A3 the move/up listeners live on window, so an uncaptured drag still ends",
      'window.addEventListener("pointermove", move)' in _down
      and 'window.addEventListener("pointerup", up, true)' in _down)
check("A4 a real drag still swallows its tail click",
      "state.live = true;\n    state.suppressClick = true;" in DRAG)

# ---- B: the deck stops growing --------------------------------------------
check("B1 the ROLE.md policy is a two-value choice, safe default selected",
      'id="lraAutoPrompts"' in ORBIT
      and '<option value="empty" selected>fill empty ROLE.md</option>' in ORBIT)
check("B2 the record is ONE disclosure a single word opens",
      '<details class="replog"><summary class="small muted">what Architect wrote · ' in ORBIT
      and ".replog>summary{cursor:pointer" in ORBIT)
check("B3 the page is a column and the agent grid takes the free height",
      "body{display:flex;flex-direction:column;height:100%}" in ORBIT
      # b393ef4ac309 added the clipping half: the deck body clips instead of producing a
      # page-level horizontal scrollbar (the row spread is unchanged).
      and ".wrap.deck{flex-direction:row;gap:8px;align-items:stretch;flex:1 1 auto;min-height:0;" in ORBIT
      and "min-width:0;overflow-x:hidden;overflow-y:auto}" in ORBIT
      and ".grid2.ab{flex:1 1 auto;min-height:0}" in ORBIT)
check("B4 the bar stops waiting instead of spinning forever",
      "Promise.race([" in ORBIT and "no answer after 4 minutes" in ORBIT)

# ---- C: an automation turn is never local ---------------------------------
from longrun.agent import architect as lra          # noqa: E402
from longrun.memory import stores                       # noqa: E402
from longrun.orchestrate import teams as teams_mod      # noqa: E402

_local = "dgx:qwen-3.8-27b-uncensored-q4"
_local_from_session = lra.resolve_automation_model(active_session_id=None, explicit_model=_local)
check("C1 an explicitly local model is refused for an automation run",
      teams_mod.machine_of(_local_from_session) is None, _local_from_session)
stores.save_session({"id": "sessLocal", "title": "t", "model": _local, "messages": []})
_resolved = lra.resolve_automation_model(active_session_id="sessLocal", explicit_model="@chat")
check("C2 a session model that is local does not leak into the run",
      teams_mod.machine_of(_resolved) is None, _resolved)
check("C3 a cloud choice is kept as it is",
      lra.resolve_automation_model(explicit_model="openrouter:z-ai/glm-5.3-flash")
      == "openrouter:z-ai/glm-5.3-flash")

# ---- D: the settings gear -------------------------------------------------
check("D1 the gear is smaller and frameless",
      "#settingsBtn { width: 26px; height: 26px; padding: 0; border: 0; background: transparent;" in INDEX)
check("D2 the old bordered rule is gone",
      "#settingsBtn { border-color: var(--line-2); color: var(--dim); }" not in INDEX)

# ---- E: everything the WebUI can set has a tool that sets it --------------
SET_BY_UI = {
    "agent.create": ["name", "role", "prompt", "model", "reports_to", "team",
                     "workspace", "daily_budget"],
    "agent.update": ["name", "role", "reports_to", "workspace", "daily_budget"],
    "team.create": ["name", "description", "symbol", "color", "members"],
    "team.update": ["name", "description", "symbol", "color"],
    "team.member_add": ["team", "agent"],
    "team.member_remove": ["team", "agent"],
    "job.create": ["goal", "coordinator", "agents", "deps", "mode", "blocked_by"],
    "job.update": ["goal", "coordinator", "agents", "deps", "mode", "blocked_by"],
    "routine.create": ["agent", "goal", "every_seconds"],
    "routine.update": ["agent", "goal", "every_seconds", "enabled", "model"],
    "session.rename": ["title"],
}
_missing = []
for tool, fields in SET_BY_UI.items():
    props = (lra.TOOL_SCHEMAS.get(tool) or {}).get("properties") or {}
    for f in fields:
        if f not in props:
            _missing.append(tool + "." + f)
check("E1 every settable field has a tool property", not _missing, _missing)
check("E2 model is the ONE deliberate exception (it is the operator's routing call)",
      "NEVER change an agent's model" in lra.SECTION_PROMPTS["teamorg"])

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
