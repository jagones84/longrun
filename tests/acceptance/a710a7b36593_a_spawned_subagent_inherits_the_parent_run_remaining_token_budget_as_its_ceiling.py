#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a spawned subagent inherits the parent run's remaining token budget as its ceiling) — pins wording/structure/call-shape in agent, core, src/longrun/agent; drift reddens it with the behaviour intact
"""a710a7b36593 — a spawned subagent inherits the parent run's remaining token budget as its ceiling

WHY: `_run_tree_spent` (core/api_v02.py) lets a parent SEE what its children
spent, but a child was started with its OWN config ceiling (`agent_run_v2`'s
`_effective_budget(None)`), never `min(child, parent_remaining)`. So a parent
that spent 900 of its 1000-token cap could spawn a child with a fresh
1000-token budget and the run TREE overshot the cap — the tree gate only fires
at the PARENT's next step, long after the child blew the budget. G2 closes the
seam: a child inherits the parent run's remaining room.

Deterministic, no model, no network (the router is stubbed for the runtime
checks; every path is a temp dir).

Run: python3 tests/acceptance/a710a7b36593_a_spawned_subagent_inherits_the_parent_run_remaining_token_budget_as_its_ceiling.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v710-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A            # noqa: E402
from longrun.tools import registry               # noqa: E402

registry._external_tools = lambda: {}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _budget_cfg(value):
    block = registry.load_config().setdefault("budget", {})
    saved = block.get("max_tokens_per_run")
    block["max_tokens_per_run"] = value
    return saved


def _restore(saved):
    registry.load_config().setdefault("budget", {})["max_tokens_per_run"] = saved


# ---- A: the two helpers exist ------------------------------------------------
_reb = getattr(A, "remaining_run_budget", None)
_crb = getattr(A, "child_run_budget", None)
check("A0 api_v02.remaining_run_budget exists", callable(_reb))
check("A1 api_v02.child_run_budget exists", callable(_crb))

# ---- B: remaining = ceiling - tree spend, floored at 0, None with no ceiling --
if callable(_reb):
    _r = A.new_run("g2 remaining", "m", 2)
    _r.token_budget = 1000
    _r.tokens_spent = 250
    try:
        check("B1 remaining is the ceiling minus own spend", _reb(_r) == 750, _reb(_r))
        _r.token_budget = None
        check("B2 a run with no ceiling has no remaining", _reb(_r) is None, _reb(_r))
        _r.token_budget = 1000
        _r.tokens_spent = 1000
        check("B3 a spent-out run leaves 0", _reb(_r) == 0, _reb(_r))
        _r.tokens_spent = 1500
        check("B4 an overspent run never goes negative", _reb(_r) == 0, _reb(_r))
        check("B5 a missing run (None) has no remaining", _reb(None) is None, _reb(None))
        _r.tokens_spent = 100
        _c = A.new_run("g2 remaining child", "m", 2)
        _c.parent_run_id = _r.id
        _c.tokens_spent = 200
        try:
            check("B6 a descendant's spend counts against the parent's remaining",
                  _reb(_r) == 700, _reb(_r))
        finally:
            A.RUNS.pop(_c.id, None)
    finally:
        A.RUNS.pop(_r.id, None)
else:
    for n in ("B1 remaining is the ceiling minus own spend",
              "B2 a run with no ceiling has no remaining",
              "B3 a spent-out run leaves 0", "B4 an overspent run never goes negative",
              "B5 a missing run (None) has no remaining",
              "B6 a descendant's spend counts against the parent's remaining"):
        check(n, False, "remaining_run_budget missing")

# ---- C: child_run_budget = min(child's own ceiling, parent's remaining) ------
if callable(_crb):
    _p = A.new_run("g2 parent", "m", 2)
    _p.token_budget = 1000
    _p.tokens_spent = 700  # remaining 300
    try:
        saved = _budget_cfg(0)
        try:
            check("C1 with the child's own ceiling off, the parent's room is the cap",
                  _crb(_p.id) == 300, _crb(_p.id))
        finally:
            _restore(saved)
        saved = _budget_cfg(1000)
        try:
            check("C2 the parent's smaller room wins over a larger child ceiling",
                  _crb(_p.id) == 300, _crb(_p.id))
        finally:
            _restore(saved)
        saved = _budget_cfg(500)
        _p.tokens_spent = 0  # remaining 1000
        try:
            check("C3 a smaller child ceiling wins over a larger parent room",
                  _crb(_p.id) == 500, _crb(_p.id))
        finally:
            _restore(saved)
        saved = _budget_cfg(1000)
        _p.token_budget = None
        try:
            check("C4 a parent with no ceiling imposes none", _crb(_p.id) is None, _crb(_p.id))
        finally:
            _restore(saved)
        check("C5 an unknown/session parent imposes none",
              _crb("sess-not-a-run") is None, _crb("sess-not-a-run"))
        check("C6 no parent id imposes none", _crb(None) is None, _crb(None))
    finally:
        A.RUNS.pop(_p.id, None)
else:
    for n in ("C1 with the child's own ceiling off, the parent's room is the cap",
              "C2 the parent's smaller room wins over a larger child ceiling",
              "C3 a smaller child ceiling wins over a larger parent room",
              "C4 a parent with no ceiling imposes none",
              "C5 an unknown/session parent imposes none",
              "C6 no parent id imposes none"):
        check(n, False, "child_run_budget missing")

# ---- D: agent_run_v2 records the resolved ceiling on the run (so G2 can read it) --
from longrun.core import server as srv_mod      # noqa: E402

_orig_router = getattr(srv_mod, "router_stream", None)


def _fake_router(msgs, model, on_delta, usage=None, **kw):
    if usage is not None:
        usage.update({"prompt_tokens": 3, "completion_tokens": 1})
    return '{"thought":"x","action":"finish","summary":"done"}', ""


def _ev(kind, **data):
    pass


srv_mod.router_stream = _fake_router
A._srv = lambda: srv_mod
try:
    saved = _budget_cfg(0)
    try:
        out = A.agent_run_v2("a710a7b36593 store none", max_steps=2, model="m", on_event=_ev)
        _st = A.RUNS.get(out.get("run_id"))
        check("D1 with no ceiling the run records token_budget None",
              _st is not None and getattr(_st, "token_budget", "missing") is None,
              getattr(_st, "token_budget", "missing"))
    finally:
        _restore(saved)
    saved = _budget_cfg(5)
    try:
        out = A.agent_run_v2("a710a7b36593 store 5", max_steps=2, model="m", on_event=_ev)
        _st = A.RUNS.get(out.get("run_id"))
        check("D2 the run records the resolved ceiling",
              _st is not None and getattr(_st, "token_budget", None) == 5,
              getattr(_st, "token_budget", "missing"))
    finally:
        _restore(saved)
finally:
    if _orig_router is not None:
        srv_mod.router_stream = _orig_router


# ---- F: a SPENT parent refuses the spawn (review C2, 2026-12-26) ------------
# child_run_budget returns a REAL 0 for a spent parent, and 0 is the OFF
# sentinel of _effective_budget - spawn must refuse, never pass it on.
from longrun.agent import subagent as _submod              # noqa: E402

_p2 = A.new_run("g2 spent parent", "m", 2)
_p2.token_budget = 1000
_p2.tokens_spent = 1000
try:
    _out = _submod.spawn("g2 child of a spent parent", parent_run_id=_p2.id)
    check("F1 a spent parent's spawn is refused",
          _out.get("subagent_id") is None
          and "budget" in str(_out.get("error") or ""), _out)
    check("F2 the refusal created no child run", _out.get("run_id") is None, _out)
finally:
    A.RUNS.pop(_p2.id, None)


# ---- E: source locks — spawn really derives and passes it --------------------
def _read(*parts):
    try:
        with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


_SUB = _read("src", "longrun", "agent", "subagent.py")
_API = _read("src", "longrun", "core", "api_v02.py")
check("E1 spawn derives the child ceiling from the parent run",
      "api_v02.child_run_budget(" in _SUB)
check("E2 the child run is started WITH that ceiling",
      "token_budget=child_budget" in _SUB)
check("E3 agent_run_v2 stores the resolved ceiling on the run state",
      "st.token_budget = token_budget" in _API)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
