#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (architect automation is scoped to text surfaces (Rules + Teamorg).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0e33646a6857 — architect automation is scoped to text surfaces (Rules + Teamorg).

The operator's rule: an agent may help with prompts and rules, never rewrite
runtime configuration on its own. The code stays in place, but every other
section is neither mounted in the WebUI nor accepted by the endpoint.
"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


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

TMP = tempfile.mkdtemp(prefix="sf-v540-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(ROOT, "src"))

from longrun.agent import architect as LRA  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


UI = _read_spa(ROOT)
ORBIT = _read_deck(ROOT)

check("A1 the UI keeps NO local allowlist — the ✨ renders the BACKEND registry",
      "const AUTOMATE_ALLOWED_SECTIONS = new Set" not in UI
      and "async function loadGenSurfaces(" in UI
      and '"/api/generate/surfaces"' in UI
      and "function genSurface(id)" in UI)
check("A2 the widget still refuses a section the registry does not call automate",
      "function makeAutomateWidget(section, getContext)" in UI
      and "if (!_automateAllowed(section)) {" in UI
      and "bar.hidden = true;   // code stays" in UI)
check("A3 ONE entry point mounts a control, and only for a surface the server owns",
      "async function mountSparkle(host, surfaceId, opts)" in UI
      and "await loadGenSurfaces();" in UI
      and "const s = genSurface(surfaceId);\n  if (!s) return null;" in UI)
check("A4 the Codebase inspector still has no agent control",
      'mountSectionAutomate(\'section[data-insp="codebase"]\'' not in UI
      and 'mountSparkle(\'section[data-insp="codebase"]\'' not in UI)
check("A5 the Settings mapping keeps the codebase and is now a TEXT-FIELD map",
      "const SETTINGS_GEN = {" in UI and "async function mountStaticSparkles()" in UI
      and '["chat.prompt", "#inp"' in UI and '["goal.objective", "#goalEditBox"' in UI)
check("A6 Orbit keeps the Teamorg control, now with the ✨ glyph",
      'id="lraAutoBtn"' in ORBIT and "automate with Architect" in ORBIT
      and "teamorg" in LRA.SECTION_PROMPTS)
check("A7 the server allowlist is unchanged (the operator's safety rule)",
      LRA.AUTOMATE_ALLOWED_SECTIONS == ("rules", "teamorg", "agents", "teams", "orbit"))
# The Rules panel mounts ONE control (global), bound to that textarea and its generate
# surface. ROUND 179: project rules are FILES, so no generated field exists for them.
check("A8 the Rules panel owns the ONE remaining control (global), bound to its field",
      '["rulesGlobalCard", "rulesGlobalText", "rules.global"]' in UI
      and '["rulesProjectCard", "rulesProjectText", "rules.project"]' not in UI
      and '"rules.project"' not in UI
      and "mountSparkle(c, sid, { field: ta });" in UI
      and "const AUTOMATE_CAT_SKIP" not in UI)
check("A9 an automate run refreshes the surface it edited (both paths)",
      "loadSessions(); loadAgents(); loadSettingsForms(); loadRulesPanel(); loadRules();" in UI
      and "loadSettingsForms();\n        loadRulesPanel();\n        loadRules();" in UI)

blocked = LRA.automate("tools", "disable the sandbox")
check("B1 a config section is refused with a disabled marker",
      blocked.get("ok") is False and blocked.get("disabled") is True
      and "disabled for section 'tools'" in str(blocked.get("error")), blocked)
check("B2 the refusal names the allowed surfaces",
      blocked.get("allowed_sections") == list(LRA.AUTOMATE_ALLOWED_SECTIONS))
for section in ("models", "subagents", "harness", "mcp", "config", "index",
                "knowledge", "providers", "routing", "team_policy"):
    res = LRA.automate(section, "change it")
    check("B3 %s is refused before any session reset" % section,
          res.get("disabled") is True and res.get("ok") is False, res)

allowed = LRA.automate("rules", "")
check("B4 Rules passes the gate and then asks for an instruction",
      allowed.get("error") == "instruction required"
      and not allowed.get("disabled"), allowed)
teamorg = LRA.automate("teamorg", "")
check("B5 Teamorg passes the gate too",
      teamorg.get("error") == "instruction required"
      and not teamorg.get("disabled"), teamorg)

shutil.rmtree(TMP, ignore_errors=True)
print("0e33646a6857: %d/%d PASS" % (sum(results), len(results)))
raise SystemExit(0 if all(results) else 1)
