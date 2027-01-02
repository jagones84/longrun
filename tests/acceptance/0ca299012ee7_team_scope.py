#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a selected TEAM scopes the whole board; todos are AX.nY (JAG-339).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0ca299012ee7 — a selected TEAM scopes the whole board; todos are AX.nY (JAG-339).

Item 5 (user): the team selection on Orbit changes everything (org, chats,
constellation) for that team. Item (naming): the chat todo id is AX.nY, not AX.TY —
`T` is the TEAM namespace, and node ids were already `n1`, `n2`.

Deterministic, no model. Run: python3 tests/acceptance/0ca299012ee7_team_scope.py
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
    """index.html plus the extracted assets as one source string (M1-M3)."""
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
TMP = tempfile.mkdtemp(prefix="sf-340-")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "teams.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents  # noqa: E402
from longrun.orchestrate import teams  # noqa: E402
from longrun.orchestrate import jobs  # noqa: E402
from longrun.orbit import api as orbit_api  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


teams.REGISTRY.create("Alpha")
teams.REGISTRY.create("Beta")
a1 = agents.REGISTRY.designate("s1", name="Alpha One")["agent"]
a2 = agents.REGISTRY.designate("s2", name="Beta One")["agent"]
teams.REGISTRY.add_member("T1", a1["id"])
teams.REGISTRY.add_member("T2", a2["id"])
jobs.JOBS.create("alpha work", coordinator=a1["id"], agents=[a1["id"]])
jobs.JOBS.create("beta work", coordinator=a2["id"], agents=[a2["id"]])

allc = orbit_api._constellation("ALL")
check("A1 ALL shows both agents", sorted(x["id"] for x in allc["agents"]) == [a1["id"], a2["id"]])
check("A2 ALL shows both jobs", len(allc["jobs"]) == 2)
check("A3 the payload always lists the teams", len(allc["teams"]) == 2)
check("A4 each agent carries its teams", allc["agents"][0]["teams"] in (["T1"], ["T2"]))

t1c = orbit_api._constellation("T1")
check("B1 a team scopes the agents", [x["id"] for x in t1c["agents"]] == [a1["id"]])
check("B2 a team scopes the jobs", len(t1c["jobs"]) == 1 and t1c["jobs"][0]["agents"] == [a1["id"]])
check("B3 the payload echoes the selected team", t1c["team"] == "T1")

# --- C: the todo id is AX.nY in both GUIs -----------------------------------
html = _read_spa(REPO)
check("C1 the main app renders AX.nY", '(y ? ".n" + y : "")' in html and '".T" + y' not in html)
check("C2 the docstring no longer claims AX.TY", "AX.nY is its todo Y" in html)
orbit = _read_deck(REPO)
check("C3 Orbit renders AX.nY everywhere (label + SVG node text + hint)",
      '".n" + String(node.id)' in orbit          # the popover label
      and "'.n' + esc(y)" in orbit               # the SVG node text (JAG-342 miss)
      and "'.T'" not in orbit and '".T"' not in orbit
      and ".TY" not in orbit and ".TX" not in orbit)
# f853eef9ef04: the scope control moved into the shared filter panel; its id is declared by
# the mount config, so #teamSel still exists in the rendered page and still scopes.
check("C4 Orbit has a team selector that scopes the board",
      'team: "teamSel"' in orbit and "renderTeams" in orbit and "inTeam" in orbit)

# --- D: an EMPTY team is assignable and visible (live bug, 2026-10-22) --------
# Operator: "i cant add agents to a team, i created a new team and where are the
# list of agents that can be assigned?" — an empty team was filtered OUT of the
# grouped table (`if (ms.length)`), so a brand-new team rendered nothing and the
# only membership picker lived on an agent row that did not exist.
check("D1 a team with zero agents is still rendered when it is the scoped team",
      # a36188345680: the two ideas were one predicate before (`scoped` also meant "ALL"), so
      # under a team scope EVERY team counted as scoped and the other teams' groups
      # came back (operator: "se filtro per team mi appaiono altri team"). They are
      # two predicates now: `visible` (in the view) gates the group, `selected`
      # (IS the scope) is the only reason to render an EMPTY one.
      "if (ms.length || selected(t.id))" in orbit
      and "const selected = id => scope === id;" in orbit
      and 'this.scope = "ALL"' in orbit)
check("D2 every team header can assign agents (＋ assign -> full-roster picker)",
      "data-tmadd=" in orbit and "openAssignPicker" in orbit
      and "this.roster && this.roster.length" in orbit)
check("D3 the assign picker stays open for a multi-select",
      "setTeamMembership(cb.dataset.asg, tid, cb.checked, true)" in orbit
      and "keepOpen" in orbit)
check("D4 an empty team says HOW to fill it instead of a blank panel",
      "no agents in this team yet" in orbit)
check("D5 the sessions outside the org chart are their OWN group, not a counter line",
      # RH-20: the sentence in the panel head used to state the roster gap, and it read
      # "without an agent id" until every session was born with its A<n>.
      # 2026-11-08 (operator): that counter line cost a whole row of the panel head to
      # restate what the table already says, so it is GONE — every session without a
      # team is LISTED under "No team". The pin asserts the row is the truth now.
      'id: "__none__", name: "No team"' in orbit
      and '$("agHint")' not in orbit)

# --- E: a PLAIN session is listed and assignable (live complaint, 2026-10-22) --
# Operator: "in agents no teams ... non ci sono delle sessioni del sessions page ...
# tipo kb test ... non sono sincronizzate". Control must show the SAME roster as the
# Sessions page, and assigning a chat that was never designated must work instead of
# dead-ending: the server designates it on the spot (title -> agent name).
from longrun.core import server as _server  # noqa: E402
from longrun.orchestrate import orchestration as orch  # noqa: E402

_server.save_session({"id": "s_plain_kb", "title": "kb test", "messages": []})
aid, err = orch.member_aid(agents.REGISTRY, "s_plain_kb")
check("E1 a plain session gets an agent id on demand (title becomes the name)",
      bool(aid) and not err
      and (agents.REGISTRY.get("s_plain_kb") or {}).get("name") == "kb test",
      "%s | %s" % (aid, err))
added = teams.REGISTRY.add_member("T1", aid)
check("E2 that new agent can then join a team",
      added.get("ok") is True and aid in (teams.REGISTRY.get("T1") or {}).get("members", []))
missing, merr = orch.member_aid(agents.REGISTRY, "no_such_session")
check("E3 an unknown session is refused (never a silent no-op)",
      missing is None and "unknown session" in str(merr))
check("E4 the members route designates on demand instead of answering 'required'",
      "aid, err = member_aid(reg, data.get(\"agent\") or data.get(\"session\"))"
      in open(os.path.join(REPO, "src", "longrun", "orchestrate",
                           "orchestration.py"), encoding="utf-8").read())
check("E5 Control lists EVERY session (designated + plain) and posts a session ref",
      "designated.concat(extras)" in orbit and "undesignated: true" in orbit
      and 'data-asg="\' + esc(a.session)' in orbit
      and '{session: ref, action:' in orbit)

# --- F: keyboard-reachable menus (live complaint, 2026-10-22) ----------------
# Operator: "the menu bars in AGENTS panel, report to, model search do not go to item
# by keyboard, example pressing ab shall go to agents starting name ab". A native
# <select> type-ahead matches the option TEXT PREFIX only, and the agent options led
# with the A-id ("A8 Master"), so typing a NAME hit nothing. And the deck's popovers
# were click-only: no arrow keys, no Enter.
import re  # noqa: E402

# 2026-11-08: the two option builders write the same "NAME · A-id" text, but the
# deck spells the separator differently in each (a literal `·` in `fillSelect`,
# the `\u00b7` escape in the agent editor). The pin used to hard-code one spelling
# and failed on the other after a formatter pass — the ORDER it protects (name
# first, id second, so a native select's type-ahead finds a name) is unchanged.
_NAME_FIRST = re.compile(
    r"esc\([ax]\.name \|\| [ax]\.id\) \+\s*' (?:·|\\u00b7) ' \+ esc\([ax]\.id\)")
check("F1 the Reports-to / assign options lead with the NAME, then the A-id",
      len(_NAME_FIRST.findall(orbit)) >= 2, str(len(_NAME_FIRST.findall(orbit))))
check("F2 every popover is keyboard navigable (arrows + Enter + Escape)",
      "function _popoverKeys" in orbit and "_popoverKeys(m)" in orbit
      and "ArrowDown" in orbit and "if (m.__nav) m.removeEventListener" in orbit)
# 2026-11-08: 64dc10710223 replaced the `__browse`/`onblur` guard with a POPOVER EDITOR.
# 2026-11-28 (operator): the ONE-CHOICE pickers (model, reports_to) now auto-commit
# on `change` — picking an option used to dismiss the popover before Save could be
# pressed. The FREE-TEXT editor (name/role) still binds no change handler and writes
# only when Save is pressed, so a keystroke never writes.
_ed_i = orbit.find("openAgentEditor(ev, a, kind){")
_ed_j = orbit.find("/* a2214b96efd4", _ed_i) if _ed_i >= 0 else -1
_editor = orbit[_ed_i:_ed_j] if (_ed_i >= 0 and _ed_j > _ed_i) else ""
check("F3 free-text editing writes only on Save; one-choice pickers commit on selection",
      bool(_editor)
      and "data-aedit-save" in _editor
      and "if (sel) sel.onchange = commit;" in _editor
      and "if (saveBtn) saveBtn.onclick = commit;" in _editor
      and '<input class="inp" data-aedit-f="name"' in _editor
      and "data-aedit-f=\"name\"]').onchange" not in _editor,
      str(len(_editor)))

# --- G: a VOID prompt is visible, and the lead leads (JAG-2.8) ---------------
# Operator: "if in AGENTS panel the prompt is void, highlight the prompt button
# somehow with an asterisk red of warning"; and "in sessions, in teams, the
# orchestrator agents shall be up in the display order".
from longrun.core import server as _srv  # noqa: E402
from longrun.orchestrate import roles as roles_mod  # noqa: E402

_srv.get_or_create_session("sess-void", title="Void Bot")
roles_mod.delete("sess-void")
_roster = {r["id"]: r for r in orbit_api._REGISTRY.list()["sessions"]}
check("G1 the session roster reports the prompt size (0 = VOID)",
      _roster.get("sess-void", {}).get("prompt_chars") == 0,
      str(_roster.get("sess-void")))
roles_mod.write("sess-void", "Role: tester")
_roster = {r["id"]: r for r in orbit_api._REGISTRY.list()["sessions"]}
check("G2 a written prompt reports its real size",
      _roster.get("sess-void", {}).get("prompt_chars") == len("Role: tester"),
      str(_roster.get("sess-void")))
# 2026-11-08: a2214b96efd4 moved the mark from a pill "on the prompt button" to a tiny
# `*` on the row's second line (and the expanded brief keeps the red warning) —
# the operator's request ("highlight it somehow with a red asterisk of warning")
# is still met; the ids this pin named (`pbtn`, `missing`) no longer exist.
check("G3 the deck marks an empty prompt (red asterisk with a title + the warning)",
      'const voidP = (a.prompt_chars === 0);' in orbit
      and 'class="req"' in orbit and "EMPTY ROLE.md" in orbit
      and "This prompt is <b>EMPTY</b>" in orbit)
check("G4 an empty prompt is marked on its ROW, not counted in a panel-head line",
      # 2026-11-08 (operator): the "… · K with an EMPTY prompt" counter was part of the
      # roster sentence removed from the head — the `*` on the row (G3) and the expanded
      # brief's warning say it in place, so no head line may count it again.
      'const voidP = (a.prompt_chars === 0);' in orbit
      and '" with an EMPTY prompt"' not in orbit)
# f853eef9ef04: the mode ids now come from the shared filter panel (webui/assets/filtersort.js);
# "org" was renamed "leader" (same walk) and the inline <option> list moved there.
check("G5 leadership first is the DEFAULT order (flat id mode still offered)",
      'this.sort = "leader"; this.dir = "asc";' in orbit
      and 'defaults: { sort: "leader", dir: "asc" }' in orbit
      and 'else if (k === "id") list.sort((a, b) => byN(a, b) * mul);' in orbit)
check("G6 the deck's default sort ranks by the reports_to tree (orchestrator first)",
      "const r = this._orgRank(list);" in orbit and "depth-first reports_to walk" in orbit)
check("G7 a team group header is keyboard-operable (groups start collapsed)",
      # 2026-11-08: the disclosure is its own `.grp-toggle` (axe nested-interactive),
      # so the pin follows the control that actually carries the role.
      'class="grp-toggle" tabindex="0" role="button" aria-expanded="' in orbit
      and 'if (e.key === "Enter" || e.key === " "){ e.preventDefault(); toggleGroup(); }' in orbit
      and ".grp-toggle:focus-visible{outline:1px solid var(--acc)" in orbit)
check("G8 an in-place toggle keeps the caret and aria-expanded in sync",
      'h.setAttribute("aria-expanded", closed ? "false" : "true");' in orbit)

print("---")
ok = sum(1 for r in results if r)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

