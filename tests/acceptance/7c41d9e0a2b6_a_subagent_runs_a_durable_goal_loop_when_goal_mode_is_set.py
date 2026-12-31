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
_VCFG = {"acceptance": False, "judge": True, "judge_model": "",
         "max_auto_rounds": 2}
# 2026-12-31 (review): these two global patches are RESTORED in the finally below
# (a monkey-patch that outlives the test pollutes every other test in-process).
_G_VERIFY_CONFIG = G.verify_config
_G_CHECK_JUDGE = G._check_judge
G.verify_config = lambda: dict(_VCFG)
G._check_judge = lambda *a, **k: {"ok": True, "missing": [], "model": "stub"}

# ---- the stubbed child run: completes a plan (evidence-backed) for run_id ----
_STUB = {"mode": "complete", "calls": [], "per_run": {}}


def _stub_run(goal, max_steps=1, model=None, on_event=None, run_id=None, **_k):
    # PER-CHILD invocation counter: a continuation is the SAME run id called
    # again, so the stub must count per run, never across children.
    _seen = _STUB["per_run"].get(run_id, 0)
    _STUB["per_run"][run_id] = _seen + 1
    _STUB["calls"].append({"run_id": run_id, "max_steps": max_steps,
                           "goal": str(goal)[:120],
                           "worktree": _k.get("worktree"),
                           "seed_history": _k.get("seed_history")})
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
    if _STUB["mode"] == "done_later" and _seen >= 1:
        # a CONTINUATION round finally closes the plan — the loop really works
        g = TG.ensure(run_id, session_id=run_id, goal=goal)
        g = TG.load(run_id) or g
        n = TG.plan_nodes(g)[0]
        TG.update_node(g, n["id"], status="done",
                       evidence="done on the continuation round (stub)")
        return {"status": "done", "termination": "completed",
                "summary": "DONE — the aim is carried out", "trace": [{"i": 1}]}
    # "truncated": budget spent, the plan never closed. Returns FEWER steps than
    # the budget so at least one CONTINUATION round really runs (finding 9).
    if not TG.plan_nodes(TG.ensure(run_id, session_id=run_id, goal=goal)):
        TG.add_node(TG.ensure(run_id, session_id=run_id, goal=goal),
                    "carry out the aim", source="stub")
    return {"status": "done", "termination": "max_steps",
            "summary": "stopped at max_steps=%d" % max_steps,
            "trace": [{"i": 0}]}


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
    # Real pin (finding 8): the record EXISTS and lives in goal._dir() — never a
    # tautology that passes when the file is missing.
    check("A1c the record EXISTS in the ONE goal store (goal._dir())",
          os.path.isfile(G.path(_rid or ""))
          and os.path.dirname(G.path(_rid or "")) == G._dir(),
          (G.path(_rid or ""), G._dir()))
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
    _mine = SA.spawn("lead's own child", parent_run_id=_lead_sid,
                     session=_lead_sid, goal_mode=True)
    _mine_sid = _mine.get("subagent_id")
    SA.collect(_mine_sid, timeout=30)
    _other = SA.spawn("someone else's child",
                      parent_run_id=mk_session("OtherParent"),
                      session=_lead_sid, goal_mode=True)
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
    _res = _call_goal({"action": "goal", "agent": _mine_sid, "op": "resume"})
    # Finding 6: a child has no turn to re-enter, so resume is REFUSED and the
    # record is left exactly as it was (no orphaned `active` goal).
    check("C5 op:resume on a CHILD is refused (no orphaned active goal)",
          str(_res).startswith("goal error")
          and (G.load(_key or "") or {}).get("status") == "paused",
          (_res[:130], (G.load(_key or "") or {}).get("status")))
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
    # 2026-12-31 (review): scope E1 to the run_id under test — an assertion over
    # ALL accumulated stub calls could pass on an unrelated child's budget.
    _trunc_calls = [c for c in _STUB["calls"]
                    if c.get("run_id") == _sp3.get("run_id")]
    check("E1 the goal loop's budget is the CONFIGURED child budget, not a literal (run_id scoped)",
          bool(_trunc_calls)
          and all(int(c.get("max_steps") or 0) <= _max for c in _trunc_calls)
          and max(int(c.get("max_steps") or 0) for c in _trunc_calls) == _max,
          [(c.get("max_steps"), _max) for c in _trunc_calls])

    # ============================ G: the review findings each get a guard
    # G1 (finding 2): the continuation rounds obey the CONFIGURED cap, not a
    # literal 3. With max_auto_rounds=1 exactly ONE continuation may run.
    _VCFG["max_auto_rounds"] = 1
    _before_n = len(_STUB["calls"])
    _sp4 = SA.spawn("one continuation only", session=mk_session("G1"), goal_mode=True)
    SA.collect(_sp4.get("subagent_id"), timeout=30)
    _n_calls = len(_STUB["calls"]) - _before_n
    check("G1 the continuation rounds are bound by the CONFIGURED cap (max_auto_rounds=1 -> 1 round)",
          _n_calls == 2, _n_calls)
    _VCFG["max_auto_rounds"] = 2

    # G2 (finding 3): the continuation run keeps the child's WORKTREE, so a
    # worktree-spawned goal_mode child is never continued outside its tree.
    _wt = os.path.join(TMP, "wt-g2")
    _STUB["mode"] = "done_later"
    _before_n = len(_STUB["calls"])
    _sp5 = SA.spawn("worktree child", session=mk_session("G2"), goal_mode=True,
                    role="researcher", worktree=_wt)
    _col5 = SA.collect(_sp5.get("subagent_id"), timeout=30) or {}
    _new_calls = _STUB["calls"][_before_n:]
    check("G2 the continuation round really RAN (at least 2 runs for one child)",
          len(_new_calls) >= 2, len(_new_calls))
    check("G2b every CONTINUATION run carries the child's WORKTREE",
          bool(_new_calls[1:])
          and all(c.get("worktree") == _wt for c in _new_calls[1:]),
          [c.get("worktree") for c in _new_calls])
    check("G2c the continuation that closed the plan verifies the goal",
          (SA.load_record(_sp5.get("subagent_id")) or {}).get("goal_verdict", {})
          .get("verified") is True,
          (SA.load_record(_sp5.get("subagent_id")) or {}).get("goal_verdict"))
    _STUB["mode"] = "truncated"

    # G3 (finding 1): a goal-start FAILURE is never a silent downgrade — the
    # parent sees it on collect and on the durable record.
    _real_start = G.start

    def _boom(*a, **k):
        raise RuntimeError("goal store unavailable")

    G.start = _boom
    try:
        _sp6 = SA.spawn("goal start fails", session=mk_session("G3"), goal_mode=True)
        _col6 = SA.collect(_sp6.get("subagent_id"), timeout=30) or {}
    finally:
        G.start = _real_start
    check("G3 a failed goal start is REPORTED on collect (never a silent plain brief)",
          bool(_col6.get("goal_mode_failed"))
          and "goal store unavailable" in str(_col6.get("goal_mode_failed")),
          _col6.get("goal_mode_failed"))
    check("G3b the child is NOT reported ok when its durable goal never started",
          _col6.get("ok") is False, _col6.get("ok"))
    _r6 = SA.load_record(_sp6.get("subagent_id")) or {}
    check("G3c the durable record carries the goal_mode_failed reason too",
          bool(_r6.get("goal_mode_failed")), _r6.get("goal_mode_failed"))
    check("G3d the REQUESTED goal_mode is persisted separately from the failed start",
          _r6.get("goal_mode_requested") is True, _r6.get("goal_mode_requested"))
    # Resume after a failed start (finding 4): the no-silent-downgrade signal must
    # survive — resume re-requests goal_mode and re-reports the failure.
    G.start = _boom
    try:
        _rs6 = SA.resume(_sp6.get("subagent_id"), "retry after failed start")
        _col6b = SA.collect(_rs6.get("subagent_id"), timeout=30) or {}
    finally:
        G.start = _real_start
    check("G3e resume-after-failed-start keeps goal_mode_failed (not erased)",
          bool(_col6b.get("goal_mode_failed")), _col6b.get("goal_mode_failed"))
    _r6b = SA.load_record(_sp6.get("subagent_id")) or {}
    check("G3f the resumed record still carries goal_mode_requested + failed",
          _r6b.get("goal_mode_requested") is True and bool(_r6b.get("goal_mode_failed")),
          (_r6b.get("goal_mode_requested"), _r6b.get("goal_mode_failed")))

    # G4 (finding 4): a DELETED goal record is never RESURRECTED by a note-only
    # save — the loop stops and says so.
    _ev6 = []
    _gone = "run_gone_record"
    TG.ensure(_gone, session_id=_gone, goal="x")
    _g = TG.load(_gone)
    TG.add_node(_g, "open step", source="stub")
    G.start(_gone, "gone objective")
    G.delete(_gone)
    SA._goal_loop({"status": "done", "trace": [{"i": 0}]}, _gone, "gone objective",
                  100, on_event=lambda kind, **d: _ev6.append((kind, d)))
    check("G4 a deleted goal record is NOT resurrected by the loop",
          G.load(_gone) is None, G.load(_gone))
    check("G4b the loop reported WHY it stopped",
          any(k == "goal.loop" and "no longer exists" in str(d.get("reason"))
              for k, d in _ev6), _ev6[-2:])

    # G5 (finding 5): malformed progress never breaks collect — the verdict just
    # degrades to None instead of raising.
    _saved_status = G.status
    G.status = lambda rid: {"goal": {"objective": "x", "status": "active"},
                            "verification": "not-a-dict",
                            "progress": {"steps": "many", "open": None}}
    try:
        _bad_v = SA._goal_verdict("run_bad_progress")
    finally:
        G.status = _saved_status
    # 2026-12-31 (round 3, finding 3): a malformed progress read no longer
    # DISCARDS the verdict — the bad field degrades, the verdict survives.
    check("G5 a malformed progress read never raises out of collect (bad fields degrade)",
          isinstance(_bad_v, dict) and _bad_v.get("verified") is False
          and _bad_v.get("steps") == 0, _bad_v)

    # G6 (finding 3): verify_config() raising must not escape the child run — the
    # loop returns the last result with goal_loop_error recorded.
    _vc_run = "run_vcfg_raises"
    TG.ensure(_vc_run, session_id=_vc_run, goal="vcfg objective")
    _gv6 = TG.load(_vc_run)
    if not TG.plan_nodes(_gv6):
        TG.add_node(_gv6, "open step", source="stub")
    G.start(_vc_run, "vcfg objective")
    _real_vc = G.verify_config
    G.verify_config = lambda: (_ for _ in ()).throw(RuntimeError("config boom"))
    try:
        _loop_res = SA._goal_loop({"status": "done", "trace": [{"i": 0}]},
                                  _vc_run, "vcfg objective", 100)
    finally:
        G.verify_config = _real_vc
    # G7 (round 3, finding 2): an explicit max_auto_rounds=0 switches the
    # automatic continuation OFF (only a MISSING value takes the default).
    _VCFG["max_auto_rounds"] = 0
    _before_z = len(_STUB["calls"])
    _spz = SA.spawn("zero auto rounds", session=mk_session("G7"), goal_mode=True)
    SA.collect(_spz.get("subagent_id"), timeout=30)
    _nz = len(_STUB["calls"]) - _before_z
    check("G7 max_auto_rounds=0 runs NO continuation round (0 is honoured, not coerced to 10)",
          _nz == 1, _nz)
    _VCFG["max_auto_rounds"] = 2

    # G8 (finding 3): ONE malformed progress field degrades that field only —
    # the verdict (verified/missing) must survive.
    _saved_status = G.status
    G.status = lambda rid: {"goal": {"objective": "keep me", "status": "active"},
                            "verification": {"verified": False,
                                             "missing": ["one gap"]},
                            "progress": {"steps": "many", "open": 2, "done": 1}}
    try:
        _v8 = SA._goal_verdict("run_bad_progress2")
    finally:
        G.status = _saved_status
    check("G8 a malformed numeric field degrades that field only (verdict survives)",
          isinstance(_v8, dict) and _v8.get("verified") is False
          and _v8.get("missing") == ["one gap"] and _v8.get("steps") == 0
          and _v8.get("open") == 2, _v8)

    # G9 (finding 4): a goal_mode child whose verdict is UNREADABLE is never a
    # success — ok=False and the reason says the verdict is unreadable.
    _saved_status = G.status
    G.status = lambda rid: None
    try:
        _spu = SA.spawn("unreadable verdict child", session=mk_session("G9"),
                        goal_mode=True)
        _colu = SA.collect(_spu.get("subagent_id"), timeout=30) or {}
    finally:
        G.status = _saved_status
    check("G9 an unreadable verdict on a goal_mode child forces ok=False",
          _colu.get("ok") is False, _colu.get("ok"))
    check("G9b the error says the verdict is unreadable",
          "unreadable" in str(_colu.get("error") or ""), _colu.get("error"))

    # G10 (finding 7): each continuation gets the REMAINING token budget, never
    # the child's full allowance again.
    _tb_seen = []
    _orig_stub = _stub_run

    def _tb_stub(goal, max_steps=1, model=None, on_event=None, run_id=None, **_k):
        _tb_seen.append(_k.get("token_budget"))
        r = _orig_stub(goal, max_steps, model, on_event=on_event,
                       run_id=run_id, **_k)
        r = dict(r)
        r["tokens_spent"] = 100       # each round spends 100 tokens
        return r

    A.agent_run_v2 = _tb_stub
    _saved_crb = A.child_run_budget
    A.child_run_budget = lambda parent=None: 1000   # a real child allowance
    try:
        _spt = SA.spawn("token budget child", session=mk_session("G10"),
                        goal_mode=True, max_steps=10)
        SA.collect(_spt.get("subagent_id"), timeout=30)
    finally:
        A.agent_run_v2 = _stub_run
        A.child_run_budget = _saved_crb
    check("G10 a continuation gets a REDUCED token budget (remaining, never the full allowance)",
          len(_tb_seen) >= 2 and _tb_seen[0] is not None
          and _tb_seen[-1] is not None and _tb_seen[-1] < _tb_seen[0],
          _tb_seen)

    # G11 (round 4, finding 1): a raise in a LATER round returns the LATEST result
    # (the continuation's summary/trace), never the pre-loop original.
    _r11 = "run_latest_result"
    TG.ensure(_r11, session_id=_r11, goal="latest objective")
    _g11 = TG.load(_r11)
    if not TG.plan_nodes(_g11):
        TG.add_node(_g11, "open step", source="stub")
    G.start(_r11, "latest objective")
    _orig_vc11 = G.verify_config
    _calls11 = {"n": 0}

    def _vc11():
        _calls11["n"] += 1
        # goal.verify() calls verify_config() internally too, so the raise must
        # come AFTER the first continuation really ran (call 1 = verify, 2 = cap).
        if _calls11["n"] > 2:
            raise RuntimeError("late boom")
        return {"acceptance": False, "judge": True, "judge_model": "",
                "max_auto_rounds": 3}

    G.verify_config = _vc11
    _cont = {"status": "done", "termination": "completed",
             "summary": "LATEST CONTINUATION SUMMARY", "trace": [{"i": 1}, {"i": 2}]}
    _saved_run = A.agent_run_v2
    A.agent_run_v2 = lambda *a, **k: _cont
    try:
        _loop11 = SA._goal_loop({"status": "done", "summary": "ORIGINAL",
                                 "trace": [{"i": 1}]},
                                _r11, "latest objective", 100)
    finally:
        G.verify_config = _orig_vc11
        A.agent_run_v2 = _saved_run
    check("G11 a raise returns the LATEST continuation result (not the pre-loop one)",
          isinstance(_loop11, dict)
          and "LATEST CONTINUATION" in str(_loop11.get("summary") or ""),
          str((_loop11 or {}).get("summary"))[:80])
    check("G11b the error path still records goal_loop_error",
          "late boom" in str((_loop11 or {}).get("goal_loop_error") or ""),
          (_loop11 or {}).get("goal_loop_error"))

    # G12 (round 4, finding 2): a CUMULATIVE tokens_spent is not double-subtracted
    # and an exhausted allowance BREAKS instead of calling with token_budget=0.
    _tb12 = []
    _orig12 = _stub_run

    def _tbstub12(goal, max_steps=1, model=None, on_event=None, run_id=None, **_k):
        _tb12.append(_k.get("token_budget"))
        r = dict(_orig12(goal, max_steps, model, on_event=on_event, run_id=run_id, **_k))
        return r

    A.agent_run_v2 = _tbstub12
    _r12 = "run_tb_cumulative"
    TG.ensure(_r12, session_id=_r12, goal="tb objective")
    _g12 = TG.load(_r12)
    if not TG.plan_nodes(_g12):
        TG.add_node(_g12, "open step", source="stub")
    G.start(_r12, "tb objective")
    _saved_run2 = A.agent_run_v2
    try:
        SA._goal_loop({"status": "done", "trace": [{"i": 1}], "tokens_spent": 600},
                      _r12, "tb objective", 100, token_budget=1000)
    finally:
        A.agent_run_v2 = _saved_run2
    check("G12 an exhausted token allowance passes NO zero budget (never token_budget=0)",
          all(t is None or int(t) > 0 for t in _tb12), _tb12)

    # G13 (round 4, finding 3): the step count is the monotonic HIGH-WATER mark,
    # never a sum nor a first-element comparison.
    check("G13 _trace_steps uses the monotonic step index (cumulative trace counted once)",
          SA._trace_steps([{"i": 1}, {"i": 2}, {"i": 3}]) == 3
          and SA._trace_steps([{"i": 5}]) == 5
          and SA._trace_steps([]) == 0,
          (SA._trace_steps([{"i": 1}, {"i": 2}, {"i": 3}]),
           SA._trace_steps([{"i": 5}]), SA._trace_steps([])))

    # G13b (round 5, finding 2): a NON-CUMULATIVE continuation whose first step
    # repeats the previous first step must still be counted IN FULL — first-entry
    # equality alone under-counted and let a child exceed max_steps.
    _r13b = "run_non_cumulative"
    TG.ensure(_r13b, session_id=_r13b, goal="nc objective")
    _g13b = TG.load(_r13b)
    if not TG.plan_nodes(_g13b):
        TG.add_node(_g13b, "open step", source="stub")
    G.start(_r13b, "nc objective")
    _nc_rounds = {"n": 0}
    _nc_max = []

    def _nc_stub(goal, max_steps=1, model=None, on_event=None, run_id=None, **_k):
        _nc_rounds["n"] += 1
        _nc_max.append(max_steps)
        # each round returns a FRESH 2-step trace that starts at i=1 (same first
        # entry as the previous round) — NOT cumulative.
        return {"status": "done", "termination": "max_steps",
                "summary": "r%d" % _nc_rounds["n"], "trace": [{"i": 1}, {"i": 2}]}

    _saved_nc = A.agent_run_v2
    A.agent_run_v2 = _nc_stub
    _orig_vc13 = G.verify_config
    G.verify_config = lambda: {"acceptance": False, "judge": True,
                               "judge_model": "", "max_auto_rounds": 5}
    try:
        SA._goal_loop({"status": "done", "trace": [{"i": 1}, {"i": 2}]},
                      _r13b, "nc objective", 6)
    finally:
        A.agent_run_v2 = _saved_nc
        G.verify_config = _orig_vc13
    check("G13b a NON-cumulative trace with a repeated first entry is counted in FULL (budget shrinks)",
          bool(_nc_max) and max(_nc_max) < 6, _nc_max)

    # G12b (round 5, finding 1): a CUMULATIVE tokens_spent (same run id) must not
    # be double-subtracted — the allowance is tracked as the MAX-SEEN spend.
    _tb12b = []

    def _tb_stub_cum(goal, max_steps=1, model=None, on_event=None, run_id=None, **_k):
        _tb12b.append(_k.get("token_budget"))
        return {"status": "done", "termination": "max_steps",
                "summary": "cum", "trace": [{"i": 1}], "tokens_spent": 600}

    _r12b = "run_tb_cum2"
    TG.ensure(_r12b, session_id=_r12b, goal="cum objective")
    _g12b = TG.load(_r12b)
    if not TG.plan_nodes(_g12b):
        TG.add_node(_g12b, "open step", source="stub")
    G.start(_r12b, "cum objective")
    _saved_cum = A.agent_run_v2
    A.agent_run_v2 = _tb_stub_cum
    _orig_vc12b = G.verify_config
    G.verify_config = lambda: {"acceptance": False, "judge": True,
                               "judge_model": "", "max_auto_rounds": 2}
    try:
        SA._goal_loop({"status": "done", "trace": [{"i": 1}],
                       "tokens_spent": 600}, _r12b, "cum objective", 100,
                      token_budget=1000)
    finally:
        A.agent_run_v2 = _saved_cum
        G.verify_config = _orig_vc12b
    # 600 cumulative reported twice must leave 400 — not 1000-600-600.
    check("G12b a CUMULATIVE tokens_spent is not double-subtracted (max-seen spend)",
          len(_tb12b) >= 2 and all(int(t) == 400 for t in _tb12b if t is not None),
          _tb12b)

    # G14 (round 4, finding 6): bool is rejected as a number.
    _saved_st = G.status
    G.status = lambda rid: {"goal": {"objective": "x", "status": "active"},
                            "verification": {"verified": False, "missing": []},
                            "progress": {"steps": True, "open": 1, "done": 0}}
    try:
        _v14 = SA._goal_verdict("run_bool_steps")
    finally:
        G.status = _saved_st
    check("G14 a bool progress field is rejected, not coerced to 1",
          isinstance(_v14, dict) and _v14.get("steps") == 0
          and _v14.get("open") == 1, _v14)

    # G15 (round 4, finding 5): a non-list `missing` is not joined character-wise.
    _saved_st2 = G.status
    G.status = lambda rid: {"goal": {"objective": "x", "status": "active"},
                            "verification": {"verified": False,
                                             "missing": "one gap"},
                            "progress": {"steps": 1, "open": 1, "done": 0}}
    try:
        _v15 = SA._goal_verdict("run_missing_str")
    finally:
        G.status = _saved_st2
    check("G15 a non-list `missing` yields an empty list (never char-joined)",
          isinstance(_v15, dict) and _v15.get("missing") == [], _v15)

    # G16 (round 4, finding 4): the collect verdict resolves the run id from the
    # durable record, with a GUARDED state fallback (dict state never raises).
    import inspect as _inspect
    _src_collect = _inspect.getsource(SA.collect)
    check("G16 collect resolves the goal run id from the durable record (guarded state)",
          "load_record(subagent_id)" in _src_collect
          and "getattr(_st, \"id\", None)" in _src_collect,
          "run-id resolution not guarded")

    check("G6 a raising verify_config degrades to goal_loop_error (never raises out)",
          isinstance(_loop_res, dict)
          and "config boom" in str(_loop_res.get("goal_loop_error") or ""),
          _loop_res.get("goal_loop_error") if isinstance(_loop_res, dict) else _loop_res)

    # ============ SJ: a BATCHED subagent keeps goal_mode (autodebug 20261231-1118)
    # The batch lane builds its own subjob spec (session_jobs.create) and the SJ
    # scheduler spawns from it: the flag used to be dropped there, a SILENT
    # downgrade to a plain brief (child record goal_mode:false, ok:True).
    from longrun.agent import session_jobs as SJ
    _bsess = mk_session("SJ-batch")
    _bcre = SJ.create(_bsess, "batch of two children", [
        {"label": "s1", "aim": "batched goal child", "goal_mode": True},
        {"label": "s2", "aim": "batched plain child"},
    ])
    _bspec = [v for v in (_bcre.get("subjobs") or [])]
    check("SJ1 session_jobs.create KEEPS goal_mode per subjob",
          _bcre.get("ok") and bool(_bspec), _bcre)
    _bdoc = SJ._load(_bsess)
    # 2026-12-31 (review suggestion): guard the index — a short list must FAIL as a
    # check, never raise IndexError out of the pin.
    _sids = list(_bcre.get("subjobs") or [])
    _s1 = _bdoc["subjobs"].get(_sids[0]) if len(_sids) > 0 else {}
    _s2 = _bdoc["subjobs"].get(_sids[1]) if len(_sids) > 1 else {}
    check("SJ1b the spec carries goal_mode:true for the flagged subjob only",
          len(_sids) >= 2 and _s1.get("goal_mode") is True
          and _s2.get("goal_mode") is False,
          (_sids, _s1.get("goal_mode"), _s2.get("goal_mode")))

    # SJ1c (round 2, finding 1): the STRICT parse — a model can send the STRING
    # "false"/"0"; bool() turned that into True and silently ENABLED the goal loop.
    # A missing helper must FAIL as a check, never raise AttributeError out of
    # the pin (so this test also reads as a clean red before the fix).
    _gmf = getattr(SA, "goal_mode_flag", None)
    check("SJ1c goal_mode_flag parses strictly (string false/0 is NOT set)",
          callable(_gmf)
          and _gmf(True) is True
          and _gmf("true") is True
          and _gmf("1") is True
          and _gmf(" false ") is False
          and _gmf("0") is False
          and _gmf(False) is False
          and _gmf(None) is False,
          (callable(_gmf), _gmf("false") if callable(_gmf) else None))
    _bsess2 = mk_session("SJ-batch-strfalse")
    _bcre2 = SJ.create(_bsess2, "batch with a string-false flag", [
        {"label": "s1", "aim": "string false child", "goal_mode": "false"}])
    _sids2 = list(_bcre2.get("subjobs") or [])
    _bdoc2 = SJ._load(_bsess2)
    _s2a = _bdoc2["subjobs"].get(_sids2[0]) if _sids2 else {}
    check("SJ1d a subjob with goal_mode:\"false\" is stored as NOT set",
          bool(_sids2) and _s2a.get("goal_mode") is False, _s2a.get("goal_mode"))
    _bran2 = SJ.run(_bsess2, _bcre2.get("job"), timeout=30)
    _subs2 = _bran2.get("subjobs") or []
    _kid2 = (_subs2[0].get("subagent_id") if _subs2 else None)
    _rec2 = SA.load_record(_kid2) or {} if _kid2 else {}
    check("SJ1e a goal_mode:\"false\" subjob gets NO durable goal record",
          bool(_kid2) and _rec2.get("goal_mode") is False
          and G.load(_rec2.get("run_id") or "") is None,
          (_kid2, _rec2.get("goal_mode")))

    _STUB["mode"] = "complete"
    _bran = SJ.run(_bsess, _bcre.get("job"), timeout=30)
    check("SJ2 the batched goal_mode child ran", _bran.get("ok") is True,
          _bran.get("error"))
    _bsubs = _bran.get("subjobs") or []
    _bgoal = next((s for s in _bsubs if (s.get("label") or "") == "s1"), {})
    _bplain = next((s for s in _bsubs if (s.get("label") or "") == "s2"), {})
    _bkid = _bgoal.get("subagent_id")
    _brun = (SA.load_record(_bkid) or {}).get("run_id") if _bkid else None
    check("SJ2b the batched goal_mode child has a DURABLE GOAL RECORD at its run id",
          bool(_brun) and G.load(_brun) is not None, (_bkid, _brun, G.load(_brun or "")))
    _brec = SA.load_record(_bkid) or {}
    check("SJ2c the batched child's record carries goal_mode + goal_mode_requested",
          _brec.get("goal_mode") is True
          and _brec.get("goal_mode_requested") is True, _brec.get("goal_mode"))
    check("SJ2d the batched child's record carries the goal VERDICT",
          isinstance(_brec.get("goal_verdict"), dict)
          and _brec["goal_verdict"].get("verified") is True,
          _brec.get("goal_verdict"))
    check("SJ2e the batch OBSERVATION carries the goal verdict line",
          "Goal verdict:" in str(_bgoal.get("result") or ""),
          str(_bgoal.get("result"))[:120])
    # WITHOUT the flag the batch path is unchanged: no goal record, no verdict.
    _bplain_rec = SA.load_record(_bplain.get("subagent_id")) or {}
    check("SJ3 a batched child WITHOUT goal_mode creates NO goal record",
          G.load(_bplain_rec.get("run_id") or "") is None,
          _bplain_rec.get("run_id"))
    check("SJ3b and its record says goal_mode false with no verdict",
          _bplain_rec.get("goal_mode") is False
          and _bplain_rec.get("goal_verdict") is None,
          (_bplain_rec.get("goal_mode"), _bplain_rec.get("goal_verdict")))
    check("SJ3c and its observation carries no Goal verdict line",
          "Goal verdict:" not in str(_bplain.get("result") or ""),
          str(_bplain.get("result"))[:120])

    # ===== RS: RESUMING a goal_mode child keeps the flag (autodebug 20261231-1212)
    # A parked child resumed through the chat action used to lose goal_mode (the
    # caller passed an explicit False), and its pre-restart goal stayed `active`.
    _STUB["mode"] = "complete"
    _rs_sess = mk_session("RS-resume")
    _rs_sp = SA.spawn("resumable goal child", parent_run_id=_rs_sess,
                      session=_rs_sess, goal_mode=True)
    _rs_sid = _rs_sp.get("subagent_id")
    _rs_run1 = _rs_sp.get("run_id")
    _col_rs1 = SA.collect(_rs_sid, timeout=30) or {}
    _rec_rs1 = SA.load_record(_rs_sid) or {}
    check("RS0 the goal_mode child completed its first run with a verified goal",
          (_col_rs1.get("goal") or {}).get("verified") is True,
          _col_rs1.get("goal"))

    # RS1: resume THROUGH THE CHAT ACTION with NO goal_mode given — the flag must
    # be inherited from the child record (this is the reported bug).
    _rs_act = AG._apply_chat_subagent(
        {"id": _rs_sess, "messages": []},
        {"action": "subagent", "subagent_id": _rs_sid,
         "aim": "continue the goal child"},
        lambda kind, **kw: None)
    _rec_rs2 = SA.load_record(_rs_sid) or {}
    _rs_run2 = _rec_rs2.get("run_id")
    check("RS1 a resumed goal_mode child (no flag given) runs in goal mode again",
          _rec_rs2.get("goal_mode") is True
          and _rec_rs2.get("goal_mode_requested") is True,
          (_rec_rs2.get("goal_mode"), _rec_rs2.get("goal_mode_requested")))
    check("RS1b the resumed run has its OWN durable goal record",
          bool(_rs_run2) and _rs_run2 != _rs_run1
          and G.load(_rs_run2 or "") is not None, (_rs_run1, _rs_run2))
    check("RS1c the resumed child's record carries the goal VERDICT",
          isinstance(_rec_rs2.get("goal_verdict"), dict)
          and _rec_rs2["goal_verdict"].get("verified") is True,
          _rec_rs2.get("goal_verdict"))
    check("RS1d the chat answer names the goal verdict",
          "Goal verdict:" in str(_rs_act or ""), str(_rs_act)[:140])

    # RS2: the PRE-RESTART attempt's goal must NOT stay `active` for ever.
    _rs_old = G.load(_rs_run1 or "") or {}
    check("RS2 the previous attempt's goal is NOT left active after the resume",
          str(_rs_old.get("status") or "") != "active",
          _rs_old.get("status"))
    check("RS2b it was closed honestly (completed if verified, else paused)",
          _rs_old.get("status") in ("completed", "paused"), _rs_old.get("status"))

    # RS3: the resume path also closes an UNVERIFIED orphan (paused, not active).
    _rs3_sess = mk_session("RS-orphan")
    _STUB["mode"] = "truncated"
    _rs3 = SA.spawn("parked orphan child", parent_run_id=_rs3_sess,
                    session=_rs3_sess, goal_mode=True)
    SA.collect(_rs3.get("subagent_id"), timeout=30)
    _rs3_run1 = _rs3.get("run_id")
    check("RS3 the truncated attempt left an active (unverified) goal",
          (G.load(_rs3_run1 or "") or {}).get("status") == "active",
          (G.load(_rs3_run1 or "") or {}).get("status"))
    _rs3_res = SA.resume(_rs3.get("subagent_id"), "continue after park") or {}
    SA.collect(_rs3.get("subagent_id"), timeout=30)
    _rs3_old = G.load(_rs3_run1 or "") or {}
    check("RS3b an UNVERIFIED pre-resume goal is PAUSED, never left active",
          _rs3_old.get("status") == "paused", _rs3_old.get("status"))
    check("RS3c the resume carries goal_superseded on its result",
          bool(_rs3_res.get("goal_mode"))
          and isinstance((SA.load_record(_rs3.get("subagent_id")) or {})
                         .get("goal_superseded"), dict),
          (SA.load_record(_rs3.get("subagent_id")) or {}).get("goal_superseded"))
    _STUB["mode"] = "complete"

    # RS4: WITHOUT goal_mode a resume is unchanged (no goal record, no verdict).
    _rs4_sess = mk_session("RS-plain")
    _rs4 = SA.spawn("plain resumable child", parent_run_id=_rs4_sess,
                    session=_rs4_sess)
    SA.collect(_rs4.get("subagent_id"), timeout=30)
    SA.resume(_rs4.get("subagent_id"), "plain follow-up")
    _rs4_col = SA.collect(_rs4.get("subagent_id"), timeout=30) or {}
    _rs4_rec = SA.load_record(_rs4.get("subagent_id")) or {}
    check("RS4 a plain child resumed stays a plain brief (no goal_mode, no record)",
          _rs4_rec.get("goal_mode") is False
          and _rs4_col.get("goal") is None
          and G.load(_rs4_rec.get("run_id") or "") is None,
          (_rs4_rec.get("goal_mode"), _rs4_col.get("goal")))
    import inspect as _inspect_rs
    check("RS4b the card builder still carries the TRI-STATE flag logic",
          "goal_mode_arg" in _inspect_rs.getsource(AG._apply_chat_subagent))

    # SJ4 (round 2, finding 3): the agent.py CARD BUILDER must carry goal_mode for
    # a flagged spec only — SJ.create/SJ.run alone never proved the card lane.
    import inspect as _insp
    _src_batch = _insp.getsource(AG._apply_chat_batch)
    check("SJ4 the batch card brief carries goal_mode from the spec (strict parse)",
          "\"goal_mode\": _sj.goal_mode_flag(spec.get(\"goal_mode\"))" in _src_batch,
          "card brief does not carry goal_mode")
    check("SJ4b the batch card builder uses the ONE PUBLIC strict parser",
          "_sj.goal_mode_flag(" in _src_batch and "_sj._gm_flag(" not in _src_batch,
          _src_batch[:0])

    # ============================================ F: the documented opt-in
    _src_p = os.path.join(REPO, "src", "longrun", "agent", "prompts.py")
    _src_a = os.path.join(REPO, "src", "longrun", "agent", "architect.py")
    _src_s = os.path.join(REPO, "src", "longrun", "agent", "subagent.py")
    _txt = (open(_src_p, encoding="utf-8").read()
            + open(_src_a, encoding="utf-8").read()
            + open(_src_s, encoding="utf-8").read())
    # 2026-12-31 (round 5, finding 3): assert the SPECIFIC documented phrase in
    # prompts.py AND the goal_mode mention in the architect.py schema line — a
    # miswired opt-in must fail this pin, not just a substring anywhere.
    _prompts_txt = open(_src_p, encoding="utf-8").read()
    _arch_txt = open(_src_a, encoding="utf-8").read()
    # Escape-proof: inspect the SNIPPET around the opt-in, so the pin names the
    # real documented phrase (the literal `\"goal_mode\":true` + the DURABLE text)
    # regardless of how the source string is quoted.
    _pi = _prompts_txt.find("goal_mode")
    _snip = _prompts_txt[max(0, _pi - 12):_pi + 120] if _pi >= 0 else ""
    check("F1 prompts.py documents the goal_mode opt-in on subagent (specific phrase)",
          _pi >= 0 and "true" in _snip and "DURABLE /goal objective" in _snip,
          _snip or "goal_mode opt-in phrase missing from prompts.py")
    check("F1b the architect.py schema line names goal_mode for a CHILD run",
          "goal_mode:true" in _arch_txt and "CHILD run" in _arch_txt,
          "goal_mode missing from the architect.py schema description")
finally:
    A.agent_run_v2 = _orig_run
    G.verify_config = _G_VERIFY_CONFIG
    G._check_judge = _G_CHECK_JUDGE
    SA._running.clear()

# The restore itself is asserted — a leaked patch is the defect being fixed.
check("R1 goal.verify_config is restored after the run",
      G.verify_config is _G_VERIFY_CONFIG)
check("R2 goal._check_judge is restored after the run",
      G._check_judge is _G_CHECK_JUDGE)

_bad = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _bad, len(RESULTS),
                                  "" if not _bad else " — FAILED"))
sys.exit(1 if _bad else 0)
