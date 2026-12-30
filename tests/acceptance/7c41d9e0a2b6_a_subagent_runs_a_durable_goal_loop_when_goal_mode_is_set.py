#!/usr/bin/env python3
"""7c41d9e0a2b6 — a SUBAGENT can run a durable `/goal` objective (goal_mode)

WHY (operator request 2026-12-30, via Architect A1): the harness action
`subagent` accepted `goal` only as a legacy ALIAS for the brief text, so a child
got no durable goal record, no goal loop and no harness verdict. The `goal`
action refused anything that was not a DIRECT-REPORT registry agent (a subagent
is a run, not a session), so a child could never be given a `/goal` at all.

Contract pinned here (same backend — `plan/goal.py` + the goal loop, ONE store):
  a. `subagent` WITH `goal_mode: true` creates a durable goal record keyed on
     the child's OWN run id, readable with `goal.load(run_id)`;
  b. WITHOUT the flag NO goal record is created (plain brief, unchanged);
  c. the `goal` action addresses a child THIS session spawned (own child only)
     and REFUSES a child spawned by another session — `{ok: False, error}` shape,
     returned as a `goal error:` string, never an exception;
  d. the child's collected result/record carries the VERDICT (verified, or
     incomplete with the open steps named) so the parent needs no polling;
  e. the loop is bounded by the configured `max_steps` — budget exhausted with
     the goal unverified is recorded honestly, NEVER `completed`;
  f. the prompt + the architect schema document the flag.

Deterministic: the model run and the goal judge are stubbed, no network.
Run: python3 tests/acceptance/7c41d9e0a2b6_a_subagent_runs_a_durable_goal_loop_when_goal_mode_is_set.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-7c41d9e0a2b6-")
for _k, _sub in (("LONGRUN_DATA_DIR", "data"), ("LONGRUN_SESSIONS_DIR", "sessions"),
                 ("LONGRUN_SUBAGENT_DIR", "subagents"), ("LONGRUN_GOALS_DIR", "goals"),
                 ("LONGRUN_GRAPH_DIR", "graphs"), ("LONGRUN_PROJECTS_DIR", "projects"),
                 ("LONGRUN_CONFIG_DIR", "cfg"), ("LONGRUN_COSTS_DIR", "costs")):
    os.environ[_k] = os.path.join(TMP, _sub)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "subagents", "goals", "graphs"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A                     # noqa: E402
from longrun.agent import subagent as SA                  # noqa: E402
from longrun.agent import agent as AG                     # noqa: E402
from longrun.plan import goal as G                        # noqa: E402
from longrun.plan import taskgraph as TG                  # noqa: E402
from longrun.memory import stores as STORES               # noqa: E402
from longrun.agent import agents as AGENTS                # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def mk_session(title):
    s = STORES.get_or_create_session(None, title)
    return s["id"]


# The independent verifier: the JUDGE passes (acceptance command off) so a
# complete, evidence-backed plan verifies — no model call, no network.
G.verify_config = lambda: {"acceptance": False, "judge": True, "judge_model": "",
                           "max_auto_rounds": 10}
G._check_judge = lambda *a, **k: {"ok": True, "missing": [], "model": "stub"}

# ---- the stubbed child run: completes a plan (evidence-backed) for run_id ----
_STUB = {"mode": "complete", "calls": []}


def _stub_run(goal, max_steps=1, model=None, on_event=None, run_id=None, **_k):
    _STUB["calls"].append({"run_id": run_id, "max_steps": max_steps,
                           "goal": str(goal)[:120]})
    if _STUB["mode"] == "complete":
        g = TG.ensure(run_id, session_id=run_id, goal=goal)
        if not TG.plan_nodes(g):
            TG.add_node(g, "carry out the aim", source="stub")
        g = TG.load(run_id) or g
        n = TG.plan_nodes(g)[0]
        TG.update_node(g, n["id"], status="done",
                       evidence="done: the aim was carried out (stub)")
        return {"status": "done", "termination": "completed",
                "summary": "DONE — the aim is carried out", "trace": [{"i": 1}]}
    # "truncated": budget spent, the plan never closed
    if not TG.plan_nodes(TG.ensure(run_id, session_id=run_id, goal=goal)):
        TG.add_node(TG.ensure(run_id, session_id=run_id, goal=goal),
                    "carry out the aim", source="stub")
    return {"status": "done", "termination": "max_steps",
            "summary": "stopped at max_steps=%d" % max_steps,
            "trace": [{"i": k} for k in range(max_steps)]}


_orig_run = A.agent_run_v2
A.agent_run_v2 = _stub_run
try:
    # ================================================= A: the goal_mode contract
    _sp = SA.spawn("ship the widget", session=mk_session("A1"), goal_mode=True)
    _rid = _sp.get("run_id")
    _sid = _sp.get("subagent_id")
    check("A0 a goal_mode child spawned", bool(_rid and _sid), _sp)
    _rec = G.load(_rid or "") or {}
    # The child runs asynchronously: its goal may ALREADY be verified/completed by
    # the time we read it, so the contract is the RECORD itself (keyed on the run
    # id, status in the documented set) — never a transient state.
    check("A1 `subagent` WITH goal_mode creates a durable goal record at the child's run id",
          bool(_rec) and _rec.get("session") == _rid
          and _rec.get("status") in ("active", "paused", "completed"), _rec)
    check("A1b the record's objective is the child's aim",
          "ship the widget" in str(_rec.get("objective") or ""), _rec.get("objective"))
    check("A1c the record lives in the ONE goal store (goals/<key>.json)",
          os.path.isfile(G.path(_rid or "")) is False or os.path.dirname(
              G.path(_rid or "")) == os.path.join(TMP, "goals"),
          G.path(_rid or ""))
    _col = SA.collect(_sid, timeout=30) or {}
    check("A1d the child's collected result carries the goal VERDICT",
          isinstance(_col.get("goal"), dict)
          and _col["goal"].get("verified") is True, _col.get("goal"))
    check("A1e the goal record is completed only because the check PASSED",
          (G.load(_rid or "") or {}).get("status") == "completed"
          and bool(((G.load(_rid or "") or {}).get("verification") or {}).get("verified")),
          G.load(_rid or ""))

    _sp2 = SA.spawn("plain brief, no goal", session=mk_session("A2"))
    check("A2 `subagent` WITHOUT the flag creates NO goal record",
          G.load(_sp2.get("run_id") or "") is None, G.load(_sp2.get("run_id") or ""))
    _col2 = SA.collect(_sp2.get("subagent_id"), timeout=30) or {}
    check("A2b WITHOUT the flag the result carries no goal block",
          "goal" not in (_col2.get("result") or {}) and _col2.get("goal") is None,
          _col2.get("goal"))

    # ============================================ B: the harness `subagent` action
    _chat = mk_session("B1")
    _ev = []
    _out = AG._apply_chat_subagent(
        {"id": _chat, "messages": []},
        {"action": "subagent", "aim": "wire the action path", "goal_mode": True},
        lambda kind, **kw: _ev.append((kind, kw)))
    _kids = SA.children_of(_chat)
    _kid = (_kids[0] if _kids else {}).get("id")
    _krid = (SA.load_record(_kid) or {}).get("run_id") if _kid else None
    check("B1 the `subagent` ACTION with goal_mode gives the child a durable goal",
          bool(_krid) and bool(G.load(_krid)), (_out[:120], _krid))
    check("B1b the action's answer names the goal record", "goal" in str(_out).lower(),
          str(_out)[:160])

    _chat2 = mk_session("B2")
    _out2 = AG._apply_chat_subagent(
        {"id": _chat2, "messages": []},
        {"action": "subagent", "aim": "plain brief from the action"},
        lambda kind, **kw: None)
    _kids2 = SA.children_of(_chat2)
    _kid2 = (_kids2[0] if _kids2 else {}).get("id")
    _krid2 = (SA.load_record(_kid2) or {}).get("run_id") if _kid2 else None
    check("B2 the `subagent` ACTION without the flag creates NO goal record",
          bool(_kid2) and G.load(_krid2 or "") is None, (_kid2, _krid2))

    # ============================================ C: the `goal` action, ownership
    _lead_sid = mk_session("Lead")
    AGENTS.REGISTRY.designate(_lead_sid, name="Goal Mode Lead", role="role-lead",
                              reports_to=None)
    _mine = SA.spawn("lead's own child", session=_lead_sid, goal_mode=True)
    _mine_sid = _mine.get("subagent_id")
    SA.collect(_mine_sid, timeout=30)
    _other = SA.spawn("someone else's child", session=mk_session("Other"),
                      goal_mode=True)
    _other_sid = _other.get("subagent_id")
    SA.collect(_other_sid, timeout=30)

    def _call_goal(act):
        return AG._apply_chat_goal_action(
            {"id": _lead_sid}, act, lambda kind, **kw: None)

    _g_out = _call_goal({"action": "goal", "agent": _mine_sid, "op": "get"})
    check("C1 the `goal` action READS a child this session spawned",
          not str(_g_out).startswith("goal error"), _g_out[:160])
    check("C1b it reports the child goal's objective", "lead's own child" in _g_out,
          _g_out[:160])

    _g_ref = _call_goal({"action": "goal", "agent": _other_sid, "op": "get"})
    check("C2 a child spawned by ANOTHER session is REFUSED (goal error, not a raise)",
          str(_g_ref).startswith("goal error") and "subagent" in str(_g_ref), _g_ref[:160])
    check("C2b the refusal leaked NOTHING about the other child's objective",
          "someone else" not in str(_g_ref), _g_ref[:160])

    # op set / edit / pause / resume / delete on the own child, same store
    _set = _call_goal({"action": "goal", "agent": _mine_sid, "op": "set",
                       "objective": "a new objective for the child"})
    _key = (SA.load_record(_mine_sid) or {}).get("run_id")
    check("C3 op:set writes the durable objective on the child's run id",
          not str(_set).startswith("goal error")
          and G.load(_key or "").get("objective") == "a new objective for the child",
          (_set[:120], G.load(_key or "")))
    _call_goal({"action": "goal", "agent": _mine_sid, "op": "pause"})
    check("C4 op:pause pauses the child's goal",
          (G.load(_key or "") or {}).get("status") == "paused", G.load(_key or ""))
    _call_goal({"action": "goal", "agent": _mine_sid, "op": "resume"})
    check("C5 op:resume reactivates the child's goal",
          (G.load(_key or "") or {}).get("status") == "active", G.load(_key or ""))
    _call_goal({"action": "goal", "agent": _mine_sid, "op": "delete"})
    check("C6 op:delete removes the child's goal record", G.load(_key or "") is None,
          G.load(_key or ""))

    # ============================================ D/E: verdict + honest budget
    _STUB["mode"] = "truncated"
    _sp3 = SA.spawn("work that never closes", session=mk_session("D1"), goal_mode=True)
    _col3 = SA.collect(_sp3.get("subagent_id"), timeout=30) or {}
    _gv = _col3.get("goal") or {}
    check("D1 a budget-cut child reports the goal INCOMPLETE (never verified)",
          _gv.get("verified") is False, _gv)
    check("D1b the verdict names the open step / missing evidence",
          bool(_gv.get("missing")), _gv)
    check("D1c the goal record is NOT marked completed while unverified",
          (G.load(_sp3.get("run_id") or "") or {}).get("status") != "completed",
          G.load(_sp3.get("run_id") or ""))
    check("D1d the child verdict is NOT a success", _col3.get("ok") is False,
          _col3.get("ok"))
    _rec3 = SA.load_record(_sp3.get("subagent_id")) or {}
    check("D2 the DURABLE record keeps the goal verdict too",
          isinstance(_rec3.get("goal_verdict"), dict)
          and _rec3["goal_verdict"].get("verified") is False,
          _rec3.get("goal_verdict"))
    check("D2b the record's `goal` field is still the child's BRIEF",
          "work that never closes" in str(_rec3.get("goal") or ""),
          _rec3.get("goal"))

    _max = SA.default_steps()
    check("E1 the goal loop's budget is the CONFIGURED child budget, not a literal",
          all(int(c.get("max_steps") or 0) <= _max for c in _STUB["calls"])
          and bool(_STUB["calls"])
          and max(int(c.get("max_steps") or 0) for c in _STUB["calls"]) == _max,
          [(c.get("max_steps"), _max) for c in _STUB["calls"][-4:]])

    # ============================================ F: the documented opt-in
    _src_p = os.path.join(REPO, "src", "longrun", "agent", "prompts.py")
    _src_a = os.path.join(REPO, "src", "longrun", "agent", "architect.py")
    _src_s = os.path.join(REPO, "src", "longrun", "agent", "subagent.py")
    _txt = (open(_src_p, encoding="utf-8").read()
            + open(_src_a, encoding="utf-8").read()
            + open(_src_s, encoding="utf-8").read())
    check("F1 the prompt/schema documents the `goal_mode` opt-in on `subagent`",
          "goal_mode" in _txt, "goal_mode missing from prompts/architect/subagent")
finally:
    A.agent_run_v2 = _orig_run
    SA._running.clear()

_bad = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _bad, len(RESULTS),
                                  "" if not _bad else " — FAILED"))
sys.exit(1 if _bad else 0)
