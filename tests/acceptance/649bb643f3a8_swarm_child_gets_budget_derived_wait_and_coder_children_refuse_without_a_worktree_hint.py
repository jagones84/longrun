#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (swarm child gets budget-derived wait; coder children need a worktree.) — pins wording/structure/call-shape in agent, src/longrun/agent; drift reddens it with the behaviour intact
"""649bb643f3a8 — swarm child gets budget-derived wait; coder children need a worktree.

Defects (diagnosis, 2026-12-15):
  1. swarm.run_swarm collected with a hardcoded timeout=300 while children
     run up to max_steps=10000 under a SUBAGENT_WAIT of 144000 s
     (config/tools.yaml context.subagent_wait_secs) — the guillotine fired
     first, then the parent posted "no summary" silently.
  2. subagent.spawn created no worktree/branch: coder/editor children
     edited the shared tree directly, so the hand-merge later hit
     guard_git.py exit 126 and the work was stranded.

Contracts:
  A) run_swarm collects with the configured wait
     (context.subagent_wait_secs), never a literal — swarm source must
     not contain the old 300 literal and must read the config chain.
  B) spawn(..., role="coder") without a worktree refuses in the usual
     refusal shape, naming the missing worktree; role="editor" too.
  C) spawn(..., role="researcher") still spawns (read-only roles
     unchanged), and a coder WITH a worktree hint still spawns.
  D) the chat subagent path forwards the worktree hint it receives
     (act/args) to spawn — the plumbing that makes the guard usable.

Deterministic — no model, no network, no server. Ends restore fakes.
Run: python3 tests/acceptance/649bb643f3a8_swarm_child_gets_budget_derived_wait_and_coder_children_refuse_without_a_worktree_hint.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-swarm-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("LONGRUN_SESSIONS_DIR", "LONGRUN_GRAPH_DIR"):
    os.makedirs(os.environ[_d], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as SA  # noqa: E402
from longrun.agent import swarm as SW     # noqa: E402
from longrun.core import api_v02          # noqa: E402
from longrun.model import context_limits  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# --------------------------------------------------- A: swarm wait source
_src = _read("src", "longrun", "agent", "swarm.py")
check("A1 swarm source has no hardcoded collect timeout",
      "timeout=300" not in _src)
check("A2 swarm reads the configured subagent wait (one source)",
      'get("subagent_wait_secs")' in _src
      or "SUBAGENT_WAIT" in _src
      or "subagent_wait_secs" in _src)

# Behaviour: capture the timeout run_swarm actually passes to collect.
_o_spawn, _o_collect = SA.spawn, SA.collect
_got = {"timeouts": []}


def _fake_spawn(goal, **kw):
    return {"subagent_id": "sub_fake_%d" % len(_got["timeouts"]),
            "run_id": "run_fake", "goal": goal}


def _fake_collect(sid, timeout=None):
    _got["timeouts"].append(timeout)
    return {"ok": True, "status": "done", "summary": "fake done"}


SA.spawn, SA.collect = _fake_spawn, _fake_collect
try:
    report = SW.Coordinator(name="pin").run_swarm("pin goal", n_workers=2)
finally:
    SA.spawn, SA.collect = _o_spawn, _o_collect

_want = context_limits.get("subagent_wait_secs")
check("A3 run_swarm collects with the configured wait, not 300",
      len(_got["timeouts"]) == 2
      and all(t == _want for t in _got["timeouts"]) and _want != 300,
      (_got["timeouts"], _want))
check("A4 the swarm report still carries worker summaries",
      len(report.get("summaries") or []) == 2)

# --------------------------------------------------- B/C: the worktree guard
_cls = type("_St", (), {})


def _stub_new_run(goal, model=None, max_steps=6, script=None):
    st = _cls()
    st.id = "run_%d" % (len(SA._running) + 1)
    st.status = "running"
    st.parent_run_id = None
    st.role = None
    st.tool_allow = None
    st.delegation = {}
    return st


_o_new, _o_run_v2 = api_v02.new_run, api_v02.agent_run_v2
api_v02.new_run = _stub_new_run
api_v02.agent_run_v2 = lambda *a, **k: {
    "status": "done", "summary": "done", "termination": "completed",
    "trace": []}
try:
    SA._running.clear()

    for role in ("coder", "editor"):
        res = SA.spawn("do the edit", role=role)
        check("B1 %s without a worktree refuses, naming it" % role,
              res.get("subagent_id") is None
              and "worktree" in (res.get("error") or "").lower()
              and res.get("run_id") is None,
              res)
        check("B2 %s refusal consumed no live child" % role,
              not SA._running, list(SA._running))
        SA._running.clear()

    for role in ("researcher", "reviewer"):
        res = SA.spawn("look it up", role=role)
        check("C1 %s still spawns without a worktree hint" % role,
              bool(res.get("subagent_id")), res)
        if res.get("subagent_id"):
            SA.collect(res["subagent_id"], timeout=10)
        SA._running.clear()

    res = SA.spawn("do the edit", role="coder",
                   worktree="~/.config/superpowers/worktrees/longrun/fix-x")
    check("C2 coder WITH a worktree hint still spawns",
          bool(res.get("subagent_id")), res)
    if res.get("subagent_id"):
        SA.collect(res["subagent_id"], timeout=10)
    SA._running.clear()
finally:
    api_v02.new_run, api_v02.agent_run_v2 = _o_new, _o_run_v2
    SA._running.clear()

# --------------------------------------------------- D: chat path forwards it
_agent_src = _read("src", "longrun", "agent", "agent.py")
check("D1 the chat subagent path forwards the worktree hint to spawn",
      '"worktree"' in _agent_src or "'worktree'" in _agent_src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
