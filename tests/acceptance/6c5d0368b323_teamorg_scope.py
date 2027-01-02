#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Teamorg automate is scoped, empty-only by default, relations yes / models no (I-8).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""6c5d0368b323 — the Teamorg automate is scoped, empty-only by default, relations yes / models no (I-8).

The ⚡ automate (Teamorg) control writes ROLE.md files, so what it is ALLOWED to
touch must be decided by the backend, not inferred by the model:

  A) the control carries a checkbox DIRECTLY UNDER the run button (stacked, not
     beside it), checked by default = only the EMPTY ROLE.md, and the run sends
     that flag plus the scope
  B) the teamorg section prompt states the three rules: scope (the Team filter),
     only-empty prompts, and reporting lines YES / models NEVER
  C) "only empty" is DECIDABLE from the snapshot: `webui.inspect section agents`
     carries each agent's `prompt_chars`, so the automation checks instead of guesses
  D) the endpoint still refuses a non-automatable section and an empty instruction

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/6c5d0368b323_teamorg_scope.py
"""
import os
import re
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

TMP = tempfile.mkdtemp(prefix="sf-678-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


ORBIT = _read_deck(REPO)
LRA = read("src", "longrun", "agent", "architect.py")

from longrun.agent import agents as agents_mod  # noqa: E402
from longrun.agent import architect as lra  # noqa: E402
from longrun.orchestrate import roles as roles_mod  # noqa: E402

# ---- A: the control itself -------------------------------------------------
# 3fb3b361c31a: the prompt policy is a two-value CHOICE in the run bar ("fill empty" |
# "rewrite all"), not a checkbox whose unchecked state silently widened the run.
toolbar_btn = ORBIT.find('id="lraAutoBtn"')
chk_i = ORBIT.find('id="lraAutoPrompts"')
bar_i = ORBIT.find('id="lraAutoBar"')
inp_i = ORBIT.find('id="lraAutoInp"')
check("A1 the choice lives inside the run bar it scopes",
      -1 < toolbar_btn < bar_i < chk_i,
      "btn=%d bar=%d chk=%d" % (toolbar_btn, bar_i, chk_i))
check("A2 it comes AFTER the goal input (state the goal, then the option)",
      inp_i < chk_i, "inp=%d chk=%d" % (inp_i, chk_i))
check("A3 exactly ONE such choice exists (no second control, no duplicate truth)",
      ORBIT.count('id="lraAutoPrompts"') == 1, str(ORBIT.count('id="lraAutoPrompts"')))
check("A4 the toolbar itself carries NO such control (no second row under the ✨)",
      'id="lraAutoPrompts"' not in ORBIT[toolbar_btn:bar_i])
check("A5 the safe option is the default",
      '<option value="empty" selected>fill empty ROLE.md</option>' in ORBIT)
check("A6 the toolbar stack is a COLUMN (under, never beside)",
      ".toolbar>.stack{display:inline-flex;flex-direction:column" in ORBIT)
check("A7 the choice states both branches",
      "fill empty ROLE.md" in ORBIT and "rewrite all ROLE.md" in ORBIT
      and "may also rewrite an existing prompt" in ORBIT)
scope_src = ORBIT[ORBIT.find("labelTeamorgScope"):ORBIT.find("async runTeamorgAutomate")]
check("A8 the scope is stated (team name + how many agents, how many have no ROLE.md)",
      "scope: " in scope_src and "without ROLE.md" in scope_src
      and "this.team === \"ALL\"" in scope_src and "(this.teams || [])" in scope_src)
post_src = ORBIT[ORBIT.find("async runTeamorgAutomate"):ORBIT.find("renderTeams")]
check("A9 the run sends the scope AND the empty-only flag",
      "team_scope: this.team" in post_src and "only_empty: onlyEmpty" in post_src
      and "scope_agents:" in post_src)
check("A10 the flag is read from the choice (all = may rewrite every prompt)",
      'const onlyEmpty = (($("lraAutoPrompts") || {}).value || "empty") !== "all";' in post_src)

# ---- B: the section prompt carries the rules -------------------------------
# Read the EVALUATED prompt (the source splits it across string literals, so a
# raw-source grep would test the formatting instead of the instruction).
block = lra.SECTION_PROMPTS["teamorg"]
check("B0 the prompt the automate actually sends is the one under test",
      "teamorg" in lra.SECTION_PROMPTS and "Orbit Control / AGENTS & TEAMS" in block)
check("B1 the scope rule is stated (team filter, ALL, __none__, outside = forbidden)",
      "SCOPE" in block and "context.team_scope" in block and "context.scope_agents" in block
      and "NEVER write to an agent outside the scope" in block)
check("B2 the prompt rule: empty-only when asked, never overwrite otherwise",
      "context.only_empty" in block and "prompt_chars == 0" in block
      and "never overwrite it" in block)
check("B3 relations YES / models NEVER",
      "reports_to" in block and "NEVER change an agent's model" in block)
check("B4 the reporting-line rule also forbids cycles and out-of-scope managers",
      "never create a cycle" in block and "outside the scope" in block)

# ---- C: the snapshot makes "empty" decidable -------------------------------
agents_mod.REGISTRY.designate("sessX", name="Filled")
agents_mod.REGISTRY.designate("sessY", name="Empty")
roles_mod.write("sessX", "Role: keep the API surface stable\n- answer with the schema")
snap = lra._webui_inspect({"section": "agents"})
by_name = {a.get("name"): a for a in (snap.get("agents", {}).get("agents") or [])}
check("C1 the snapshot carries prompt_chars per agent",
      by_name.get("Filled", {}).get("prompt_chars", None) is not None
      and by_name.get("Empty", {}).get("prompt_chars", None) is not None,
      str({k: v.get("prompt_chars") for k, v in by_name.items()}))
check("C2 a written ROLE.md counts as filled, an untouched one as EMPTY",
      by_name.get("Filled", {}).get("prompt_chars", 0) > 0
      and by_name.get("Empty", {}).get("prompt_chars", 1) == 0,
      str({k: v.get("prompt_chars") for k, v in by_name.items()}))
check("C3 the scope is decidable too (teams travel with the tree)",
      "teams" in (by_name.get("Filled") or {}))

# ---- D: the guards still hold ---------------------------------------------
refused = lra.automate("models", "make it fast")
check("D1 a non-automatable section is refused (no model call, no write)",
      refused.get("ok") is False and refused.get("disabled") is True
      and "disabled for section" in str(refused.get("error")), str(refused)[:120])
empty = lra.automate("teamorg", "   ")
check("D2 an empty instruction is refused", empty.get("ok") is False
      and "instruction required" in str(empty.get("error")), str(empty)[:80])
check("D3 teamorg stays in the allowlist", "teamorg" in lra.AUTOMATE_ALLOWED_SECTIONS)

# ---- F: the control cannot die on a member it cannot reach -----------------
# The first version of this control called `this.teamById(...)` and `this.agents
# .filter(...)` from OrbitApp, where `teamById` belongs to AgentsView and
# `this.agents` is that VIEW, not a list: the label threw, the click handler died
# before `addBar`, and the button "did nothing" (operator report).
APP = "class OrbitApp {"
app_body = ORBIT[ORBIT.find(APP):]
app_body = app_body[:app_body.find("\nclass ", 3)] if "\nclass " in app_body[3:] else app_body
label_src = ORBIT[ORBIT.find("labelTeamorgScope(){"):ORBIT.find("async runTeamorgAutomate")]
used = set(re.findall(r"this\.([A-Za-z_$][\w$]*)", label_src + post_src))
assigned = set(re.findall(r"this\.([A-Za-z_$][\w$]*)\s*=", app_body))
methods = set(re.findall(r"^  (?:async )?([A-Za-z_$][\w$]*)\(", app_body, re.M))
unreachable = sorted(used - assigned - methods)
check("F1 every `this.…` the control touches really exists on OrbitApp",
      not unreachable, "unreachable: %s" % unreachable)
check("F2 it never calls a method of another view (the exact trap)",
      "this.teamById" not in (label_src + post_src) and "this.agents.filter" not in post_src)
check("F3 the scope comes from this app's own scoped roster, prompt sizes included",
      "this.lastAgents" in label_src and "this.lastAgents" in post_src
      and "this.lastAgents = fTree.agents" in app_body
      and "a.prompt_chars = promptChars[a.session]" in ORBIT)
check("F4 a label failure cannot swallow the click (the bar still opens)",
      "try { this.labelTeamorgScope(); } catch (_) {}" in ORBIT)


def class_body(marker):
    """The body of a `class X {` block: from the marker to the next top-level class."""
    i = ORBIT.find(marker)
    if i < 0:
        return ""
    j = ORBIT.find("\nclass ", i + len(marker))
    return ORBIT[i:j if j > 0 else len(ORBIT)]


# The same defect in general form: a call into a SIBLING view must name a member
# that view actually defines (the first version called AgentsView's own method
# from OrbitApp, which does not exist there).
VIEW_CLASS = {"agents": "class AgentsView", "org": "class OrgChartView",
              "jobs": "class JobsView", "routines": "class RoutinesView",
              "feed": "class FeedView", "tac": "class Constellation"}
unknown = []
for view, marker in VIEW_CLASS.items():
    body = class_body(marker)
    members = (set(re.findall(r"this\.([A-Za-z_$][\w$]*)\s*=", body))
               | set(re.findall(r"^  (?:async )?([A-Za-z_$][\w$]*)\(", body, re.M)))
    # 9a2b583: OrbitApp may INJECT an optional callback onto a sibling instance
    # (`this.tac.onFocus = …`, called defensively as `if (this.onFocus)`), so an
    # assignment from the app is a member too — the trap this check guards
    # (`this.teamById` on AgentsView) still stays red, as nothing injects it.
    members |= set(re.findall(r"this\.%s\.([A-Za-z_$][\w$]*)\s*=" % view, app_body))
    for member in sorted(set(re.findall(r"this\.%s\.([A-Za-z_$][\w$]*)" % view, app_body))):
        if member not in members:
            unknown.append("%s.%s" % (view, member))
check("F5 no call into a sibling view that does not define that member",
      not unknown, str(unknown))

# ---- E: the deck cannot go stale silently ---------------------------------
from longrun.orbit import api as oapi  # noqa: E402

INDEX = _read_spa(REPO)
ver = oapi.shell_version()
check("E1 the backend reports a REAL version of the shell it would serve",
      isinstance(ver, str) and ver.count(".") == 1
      and ver == "%d.%d" % (int(os.stat(os.path.join(REPO, "src", "longrun", "orbit",
                                                     "web", "orbit.html")).st_mtime),
                            os.path.getsize(os.path.join(REPO, "src", "longrun", "orbit",
                                                         "web", "orbit.html"))),
      ver)
check("E2 the served shell is not cacheable (a stale byte-level copy is impossible)",
      "no-store" in read("src", "longrun", "core", "httpapi.py"))
check("E3 the deck's url carries the theme AND the version when known",
      "function _ctlShellUrl(v)" in INDEX and '"&v=" + encodeURIComponent(v)' in INDEX)
check("E4 opening a stale deck re-navigates exactly once, to the CURRENT shell",
      "async function _ctlShellWatch(f)" in INDEX and "_ctlShellSeen !== v" in INDEX
      and 'api("GET", "/api/orbit/shell")' in INDEX)
check("E5 the watcher is wired into the Control entry point",
      "_ctlShellWatch(f);" in INDEX[INDEX.find("function showControl()"):])

print("---")
ok = sum(1 for r in results if r)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
