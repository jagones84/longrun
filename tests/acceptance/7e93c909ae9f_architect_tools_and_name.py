#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the architect can shape the whole deck (jobs included), and is named Architect.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7e93c909ae9f — the architect can shape the whole deck (jobs included), and is named Architect.

Operator: *"the create jobs shall be made better … capability of longrunagents to assign
and create jobs to the right agents, etcetera. make sure the tools longrun agents has are
enough deep to change, create, edit, remove everything from the control panels objects
referred to the backend so we make an automatic way to design teams agents jobs, assigned
to agents in structural dependant form, assign roles, workspaces, etcetera from the
control panel. make sure all is possible and automatable. longrun agent is architect.
replace its name please everywhere."*

Gap analysis against `src/` (2026-11-08): agents and teams already had the full
create/update/delete/get/list/member set, but JOBS could only be created, dispatched,
read and deleted — no edit, no dependency release door. That is what "assign a job to the
right agents" needs, so it is added here (one method, one tool) with tests, and the
Teamorg prompt is rewritten from "write ROLE.md files" into the WHOLE-ORG shape
(team → agents → jobs → routines → verify).

Pinned here:
  A) `JOBS.update` edits a job in place and refuses a RUNNING one;
  B) `job.update` + `job.wake` are real tools (schema + handler + dispatch map);
  C) the prompt states the whole-org shape and keeps every guard of 6c5d0368b323/db4a5c28f295;
  D) the operator-facing NAME is `Architect` (session title, deck copy, Settings row),
     while the machine ids stay stable (session id, /api/architect/*).

Deterministic: temp data dirs, no model, no network, no server.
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
TMP = tempfile.mkdtemp(prefix="sf-887-")
os.environ["LONGRUN_DATA_DIR"] = TMP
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


from longrun.orchestrate import jobs as jobs_mod          # noqa: E402
from longrun.agent import agents as agents_mod           # noqa: E402
from longrun.agent import architect as lra           # noqa: E402
from longrun.gen import surfaces                         # noqa: E402
from longrun.memory import stores                        # noqa: E402

ORBIT = _read_deck(REPO)
INDEX = open(os.path.join(REPO, "webui", "index.html"), encoding="utf-8").read()
SETTINGS_JS = open(os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js"),
                   encoding="utf-8").read()
PROMPT = surfaces.SECTION_PROMPTS["teamorg"]

# ---- A: jobs can be edited in place ---------------------------------------
JOBS_SRC = open(os.path.join(REPO, "src", "longrun", "orchestrate", "jobs.py"),
                encoding="utf-8").read()
check("A1 the store exposes one public edit door",
      callable(getattr(jobs_mod.JOBS, "update", None))
      and "is running — abort it first" in JOBS_SRC)

_created = jobs_mod.JOBS.create("draft the api", coordinator="s1", agents=["s1", "s2"])
_jid = (_created.get("job") or {}).get("id")
check("A2 a job is created (baseline)", bool(_jid), _created.get("error"))

_res = jobs_mod.JOBS.update(_jid, aim="draft the API v2")
check("A3 only the passed field changes",
      _res.get("ok") and _res["job"]["aim"] == "draft the API v2"
      and _res["job"]["agents"] == ["s1", "s2"], _res.get("error"))

_res = jobs_mod.JOBS.update(_jid, agents=["s2"])
check("A4 re-assigning the workers drops an empty worker list",
      _res.get("ok") and _res["job"]["agents"] == ["s2"], _res.get("error"))
check("A5 a coordinator that is no longer a worker is replaced by one that is",
      _res.get("ok") and _res["job"]["coordinator"] == "s2", _res["job"].get("coordinator"))
check("A6 an empty aim is refused",
      jobs_mod.JOBS.update(_jid, aim="  ").get("ok") is False)

_res = jobs_mod.JOBS.update(_jid, mode="swarm", blocked_by=["J999"])
check("A7 a blocker that does not exist is dropped (no dead edge)",
      _res.get("ok") and _res["job"]["mode"] == "swarm"
      and _res["job"]["blocked_by"] == [], _res["job"].get("blocked_by"))

jobs_mod.JOBS._update(_jid, lambda j: j.update({"status": "running"}))
check("A8 a RUNNING job cannot be edited",
      jobs_mod.JOBS.update(_jid, aim="nope").get("ok") is False
      and "running" in jobs_mod.JOBS.update(_jid, aim="nope").get("error", ""))
jobs_mod.JOBS._update(_jid, lambda j: j.update({"status": "created"}))

# ---- B: the tools exist and are wired -------------------------------------
_agent = agents_mod.REGISTRY.designate("sessLead", name="Lead", role="coordinator")
check("B0 an agent to resolve names against exists", bool(_agent.get("ok")), _agent.get("error"))
_tool = lra._job_update({"job": _jid, "agents": ["Lead"], "coordinator": "Lead"})
check("B1 job.update resolves a NAME to the agent id and edits the same store",
      _tool.get("ok") and _tool["job"]["agents"] == [_agent["agent"]["id"]],
      _tool.get("error"))
_wake = lra._job_wake({})
check("B2 job.wake reports what it released",
      _wake.get("ok") is True and "stdout" in _wake, _wake)
check("B3 both are registered as exclusive tools with a handler",
      "job.update" in lra.TOOL_SCHEMAS and "job.wake" in lra.TOOL_SCHEMAS
      and lra.TOOL_SCHEMAS["job.update"]["_namespace"] == "job"
      and "job.update" in lra._SUBTOOL_MAP and "job.wake" in lra._SUBTOOL_MAP)

# ---- C: the prompt describes the whole org --------------------------------
check("C1 the identity is Architect",
      "the org architect of this harness" in PROMPT
      and lra._LEGACY_SESSION_ID not in PROMPT)
check("C2 the tool list covers jobs end to end",
      "`job.create|update|dispatch|wake|delete|get|list`" in PROMPT)
check("C3 the shape is spelled out step by step",
      all(s in PROMPT for s in ("A. TEAM", "B. AGENTS", "C. JOBS", "D. ROUTINES", "E. VERIFY")))
check("C4 a job is assigned to the agents who execute it, with dependencies",
      "`coordinator` + `agents`" in PROMPT and "`blocked_by`" in PROMPT
      and "job.update" in PROMPT and "a job with no worker is not a job" in PROMPT.lower())
# 2026-12-06 (21ebc16e1cdf): "ALL FIVE" became "ALL SIX" — the WHEN-TO-CALL `trigger`
# is now the sixth REQUIRED field of an agent.create. The pin is updated for the
# intended new behaviour, never weakened (the count word is still pinned).
check("C5 the guards of 6c5d0368b323/db4a5c28f295 survive",
      "NEVER write to an agent outside the scope" in PROMPT
      and "context.only_empty" in PROMPT
      and "never create a cycle" in PROMPT
      and "NEVER change an agent's model" in PROMPT
      and "ALL SIX" in PROMPT and "INCOMPLETE result" in PROMPT
      and "never pad the count with" in PROMPT)

# ---- D: the name the operator reads ---------------------------------------
check("D1 the session/agent title is Architect",
      lra.ARCHITECT_TITLE == "Architect")
check("D2 the machine ids are contracts and did NOT move",
      lra.ARCHITECT_SESSION_ID == "architect"
      and '"/api/architect/automate"' in ORBIT)
check("D3 the deck copy says Architect and no longer the old name",
      ">automate with Architect</span>" in ORBIT
      and "what Architect wrote" in ORBIT
      and "Architect is working…" in ORBIT
      and "automate with architect" not in ORBIT
      and "what architect wrote" not in ORBIT)
check("D4 the Settings row for the architect role carries the new name",
      # 2026-12-16 (D4): the row is GENERATED with every other routing role (the old
      # static "Architect · automation model" row left index.html), so the pin follows
      # the generator's ROLE_PICKER_ALIAS entry: the new name, never the legacy title.
      'architect: "architect · automation"' in SETTINGS_JS
      and (lra._LEGACY_TITLE + " automation model") not in SETTINGS_JS
      and (lra._LEGACY_TITLE + " automation model") not in INDEX)

stores.save_session({"id": "architect", "title": lra._LEGACY_TITLE, "messages": []})
lra.ensure_system_session()
_migrated = (stores.load_session("architect") or {}).get("title")
check("D5 an existing store migrates the OLD title once (and keeps a typed one)",
      _migrated == "Architect", _migrated)
stores.save_session({"id": "architect", "title": "my own name", "messages": []})
lra.ensure_system_session()
check("D6 a title the operator typed is never overwritten",
      (stores.load_session("architect") or {}).get("title") == "my own name")

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
