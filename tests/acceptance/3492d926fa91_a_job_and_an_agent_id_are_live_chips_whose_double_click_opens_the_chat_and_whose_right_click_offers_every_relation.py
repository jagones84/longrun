#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a job and an agent id are live chips whose double click opens the chat and whose right click off) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""3492d926fa91 — a job and an agent id are live chips whose double click opens the chat and whose right click offers every relation

WHY (measured 2026-12-13): the operator, on an AgentCall card, saw *"no interactive
hyperlink on jobs and AGENTS … right mouse menu to go … on the relevant sessions
called … or seeing the job into the job panel … put ALL the relations"*. Three gaps:
  1. the AgentCall output was NOT in the linkified set (`_isJobText` excluded it), so
     its `J210`/`A121` were plain, dead text;
  2. `_linkJobs` linked only JOB ids — agent ids had no chip anywhere;
  3. a right-click on a chip (inside a `<pre>` output) hit nothing: the SPA object
     dispatcher deliberately bails on `pre`/`code`, and no chip carried a menu.

This pin locks the fix:
  A. `_linkJobs(html, agents)` links agent ids as `.jt-agent` chips when `agents` is
     on (job-only when it is not) — proven by running the REAL function;
  B. `_wireJobChips` wires an agent chip's DOUBLE-CLICK to `_openAgentRef`, and the
     ONE document net wires the RIGHT-CLICK on `.jt-job`/`.jt-agent` to `_refMenu`;
  C. `_refMenu` (13-plan-goal) carries the FULL relation set — a job's coordinator and
     workers, the Control jumps; `_openAgentRef` resolves by `A…`, name or session id;
  D. `04-toolcards.js` links the AgentCall family — output AND arguments, with agents.

Deterministic, offline: source reads + one node run of the REAL `_linkJobs`.
Run: python3 tests/acceptance/3492d926fa91_a_job_and_an_agent_id_are_live_chips_whose_double_click_opens_the_chat_and_whose_right_click_offers_every_relation.py
"""
import io as _io
import json as _json
import os
import re as _re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with _io.open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


CORE = _read("webui", "assets", "app", "01-core.js")
PLAN = _read("webui", "assets", "app", "13-plan-goal.js")
GIT = _read("webui", "assets", "app", "20-git.js")
CARDS = _read("webui", "assets", "app", "04-toolcards.js")

# ---- A. `_linkJobs(html, agents)` links jobs AND agents (behavioural) ---------
check("A1 `_linkJobs` takes the `agents` flag",
      "function _linkJobs(html, agents) {" in CORE
      and "const wantA = !!agents;" in CORE)
check("A2 an agent token maps to a `.jt-agent` chip carrying `data-agent`",
      'class="jt jt-agent" data-agent=' in CORE)
check("A3 the agent pattern is guarded to 2-5 digits (never `A4`)",
      r"\bA\d{2,5}\b" in CORE)


def _extract_fn(src, header):
    """Brace-match a function body from its header, so a non-greedy regex cannot
    truncate on an inner brace."""
    i = src.find(header)
    if i < 0:
        return None
    j = src.find("{", i)
    depth = 0
    for k in range(j, len(src)):
        c = src[k]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    return None


def _behaviour():
    fn = _extract_fn(CORE, "function _linkJobs(html, agents) {")
    if not fn:
        check("A4 behavioural: `_linkJobs` was extracted", False, "not found")
        return
    if not shutil.which("node"):
        print("SKIP js: node is not installed")
        return
    js = (
        "function _attr(s){ return String(s==null?'':s).replace(/&/g,'&amp;').replace(/\"/g,'&quot;').replace(/</g,'&lt;'); }\n"
        "function esc(s){ return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;'); }\n"
        "function _fullJ(id){ var s=String(id==null?'':id).trim(); if(/^\\d/.test(s)) return 'J'+s; return s; }\n"
        + fn + "\n"
        "const on = _linkJobs('job J210 done by A121', true);\n"
        "const off = _linkJobs('job J210 done by A121', false);\n"
        "console.log(JSON.stringify({\n"
        "  onJob: (on.match(/jt-job/g)||[]).length, onAgent: (on.match(/jt-agent/g)||[]).length,\n"
        "  offJob: (off.match(/jt-job/g)||[]).length, offAgent: (off.match(/jt-agent/g)||[]).length,\n"
        "  jobData: /data-job=\"J210\"/.test(on), agentData: /data-agent=\"A121\"/.test(on)}));\n"
    )
    p = os.path.join(tempfile.mkdtemp(prefix="sf-reflink-"), "t.js")
    with open(p, "w", encoding="utf-8") as f:
        f.write(js)
    r = subprocess.run(["node", p], capture_output=True, text=True, timeout=60)
    try:
        d = _json.loads((r.stdout or "").strip())
    except Exception:
        d = {}
    check("A4 behavioural: with `agents` on, ONE job chip AND ONE agent chip",
          d.get("onJob") == 1 and d.get("onAgent") == 1, (r.stdout or r.stderr)[:200])
    check("A5 behavioural: with `agents` off, the agent id stays plain text",
          d.get("offJob") == 1 and d.get("offAgent") == 0, (r.stdout or r.stderr)[:200])
    check("A6 behavioural: the chips carry their ids (`data-job` / `data-agent`)",
          d.get("jobData") is True and d.get("agentData") is True, (r.stdout or r.stderr)[:200])


_behaviour()

# ---- B. the wiring: dbl-click opens the chat, right-click opens the MENU ------
check("B1 `_wireJobChips` wires an agent chip's DOUBLE-CLICK to `_openAgentRef`",
      'querySelectorAll(".jt-agent")' in CORE and "_openAgentRef(a.dataset.agent)" in CORE)
check("B2 the document net wires the agent double-click (for an unwired chip)",
      'addEventListener("dblclick"' in CORE and 'closest(".jt-agent")' in CORE)
check("B3 the document net wires the RIGHT-CLICK MENU for BOTH chips",
      'addEventListener("contextmenu"' in CORE and 'closest(".jt-job, .jt-agent")' in CORE
      and "_refMenu(e," in CORE)

# ---- C. the relation menu exists and carries the FULL vocabulary -------------
check("C1 `_refMenu` + `_openAgentRef` are declared in 13-plan-goal",
      "function _refMenu(ev, kind, id) {" in PLAN and "function _openAgentRef(ref) {" in PLAN)
check("C2 they are exported and registered on R (for the leaf 01-core)",
      _re.search(r"export \{[^}]*_refMenu[^}]*\}", PLAN) is not None
      and 'Object.defineProperty(R, "_refMenu"' in PLAN
      and 'Object.defineProperty(R, "_openAgentRef"' in PLAN)
check("C3 the JOB menu walks its relations (coordinator + workers) and the Control jumps",
      "Open the job thread" in PLAN and "Open in Control" in PLAN
      and "coordinator's chat" in PLAN and "worker " in PLAN)
check("C4 the AGENT menu offers chat / Agents / Org / Constellation",
      "Open " in PLAN and "Show in Agents" in PLAN
      and "Show in the Org chart" in PLAN and "Show in Constellation" in PLAN)
check("C5 `_openAgentRef` resolves through `_sessOfAgentLabel` then opens the session",
      "_sessOfAgentLabel(ref)" in PLAN and "selectSession({ id: sid })" in PLAN)
check("C6 `_sessOfAgentLabel` resolves a NAME and a raw session id too",
      "if (_agents[raw]) return raw;" in GIT and 'String(a.name || "") === raw' in GIT)
check("C7 the SPA object dispatcher offers the chat + thread for a found id",
      "Open " in GIT and "'s chat" in GIT and "Open the job thread " in GIT)

# ---- D. the AgentCall family is linkified (output AND arguments) -------------
check("D1 `_refTool` includes the AgentCall family",
      "function _refTool(tool) {" in CARDS and 't.startsWith("agentcall")' in CARDS
      and 't === "graph.agentcall"' in CARDS)
check("D2 the output is linkified WITH agents",
      '_linkJobs(esc("output: " + String(body)), true)' in CARDS)
check("D3 the arguments fold is linkified on BOTH paths (live card + reload write)",
      "if (_refTool(name))" in CARDS and "_linkJobsIn(a, true)" in CARDS
      and "if (_refTool(tool))" in CARDS and "_linkJobsIn(argsEl, true)" in CARDS)
check("D4 the job sheet links agents too", "_linkJobs(sh.innerHTML, true)" in CARDS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
