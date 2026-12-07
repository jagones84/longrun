#!/usr/bin/env python3
"""12fc162e7964 — orchestration parity: plan first, fan out, verify the close.

Operator, 2026-12-05: the SAME prompt that TRAE answered with a todo list and
three PARALLEL subagent cards made Longrun run a flat 12-step loop, write no
plan, delegate nothing (0 `subagent` calls) and close `goal_reached` on an
answer whose own text said "NON ANCORA DIMOSTRATO — manca la parte decisiva".

This pins the five fixes:

  A  BUDGET      one round fits a research/audit turn, and the iterations
                 backstop still cannot preempt the continuation loop
  B  ROUTING     chat and agent are two DISTINCT tiers (so the cascade is live,
                 small = the chat role, never the cheap child), and the reviewer
                 keeps its own tier
  C  FAN-OUT     the standing prompt carries the rule, the independence test is
                 deterministic (a chain is serial, a fan is parallel), and the
                 directive is wired BOTH at plan-write and at round refill
  D  PLAN-FIRST  a long turn with no task list earns ONE round to write it
                 instead of closing `goal_reached` (full scripted turn)
  E  HONEST CLOSE the independent verifier runs on the FORCED close too; an
                 incomplete verdict is recorded `incomplete`, never `goal_reached`
  F  SKILLS      a SYMLINKED skill (yt-whisper) is discovered and keyword-ranked

Deterministic: scripted model, isolated state, no network, no server, no model.

Run: python3 tests/acceptance/12fc162e7964_orchestration_parity.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1673-")
for _key in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "DATA_DIR", "THREADS_DIR", "COSTS_DIR", "MEMORY_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key)
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")

# F: the skill store is bound at IMPORT, so build the symlinked fixture first.
_REAL_SKILL = os.path.join(TMP, "real-yt-whisper")
os.makedirs(_REAL_SKILL, exist_ok=True)
with open(os.path.join(_REAL_SKILL, "SKILL.md"), "w", encoding="utf-8") as _fh:
    _fh.write("---\nname: yt-whisper-skill\nversion: 1.0.0\n"
              "description: Transcribe YouTube videos locally with Whisper on CUDA.\n"
              "---\n\n# yt-whisper-skill\n\nTranscribe a YouTube video and pack the "
              "transcript as a research source.\n")
_SKILLS = os.path.join(TMP, "skills")
os.makedirs(os.path.join(_SKILLS, "media"), exist_ok=True)
os.symlink(_REAL_SKILL, os.path.join(_SKILLS, "media", "yt-whisper-skill"))
os.environ["LONGRUN_SKILLS_DIR"] = _SKILLS

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry                   # noqa: E402
registry._external_tools = lambda: {}                # noqa: E731
from longrun.core import server                      # noqa: E402
from longrun.agent import agent as A                 # noqa: E402
from longrun.memory import skills as SK              # noqa: E402
from longrun.model import context_limits as CL       # noqa: E402
from longrun.model import routing                    # noqa: E402
from longrun.harness import model_cascade as MC      # noqa: E402

try:
    import yaml
except Exception:  # noqa: BLE001 — stdlib-only fallback: a tiny roles scan
    yaml = None

SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
CFG = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
RCFG = open(os.path.join(REPO, "config", "routing.yaml"), encoding="utf-8").read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# ── A · the per-round budget ────────────────────────────────────────────────
from longrun.plan import keepgoing as KG                       # noqa: E402

check("A1 one chat round fits a research/audit turn (>= 24 real tool calls)",
      A.CHAT_TOOL_MAX_STEPS >= 24, A.CHAT_TOOL_MAX_STEPS)
check("A2 the iterations backstop cannot preempt the continuation loop",
      A.CHAT_TOOL_MAX_ITERS >= A.CHAT_TOOL_MAX_STEPS * int(KG.cfg()["keepgoing_max"]),
      (A.CHAT_TOOL_MAX_STEPS, A.CHAT_TOOL_MAX_ITERS, KG.cfg()["keepgoing_max"]))
check("A3 plan-first is a config value, not a literal",
      A.PLAN_FIRST_STEPS == CL.get("plan_first_steps")
      and "plan_first_steps" in CL.DEFAULTS
      and "LONGRUN_PLAN_FIRST_STEPS" in CL.ENV.values(),
      A.PLAN_FIRST_STEPS)
check("A4 config/tools.yaml carries the row (the resolver's schema)",
      "plan_first_steps:" in CFG)

# ── B · routing: orchestrator != child tier ─────────────────────────────────
def _role_models():
    if yaml is not None:
        data = yaml.safe_load(RCFG) or {}
    else:
        data = {}
    return (data.get("roles") or {})


_roles = _role_models()
_chat = routing.role_model("chat")
_agent = routing.role_model("agent")
_sub = routing.role_model("subagent")
# 2026-12-05 (operator's call): B1/B2 used to assert `chat != subagent` and `agent ==
# chat` — i.e. that chat and agent are BOTH the strong tier. The operator chose the
# other shape: chat on the CHEAP tier, agent on the strong one, because `small = chat`
# and `large = agent` are the cascade's two tiers and identical tiers make it inert
# (`plan()` -> "tiers identical"). Measured: before this change all three roles ran
# `deepseek-flash`, so the cascade had never escalated once. These pins now assert the
# INVARIANT (two real, different tiers) instead of one particular price tag.
_plan = MC.plan(MC.load(), interactive=True)
check("B1 chat and agent are DIFFERENT models (the cascade has two real tiers)",
      bool(_chat) and bool(_agent) and _chat != _agent, (_chat, _agent))
check("B2 the cascade is actually ENABLED on this routing (not 'tiers identical')",
      bool(_plan.get("enabled")) and str(_plan.get("reason") or "") != "tiers identical",
      (_plan.get("enabled"), _plan.get("reason"), _plan.get("small"), _plan.get("large")))
check("B3 the cascade starts a chat on the CHAT tier and escalates to the AGENT tier",
      str(_plan.get("small") or "") == str(_chat or "")
      and str(_plan.get("large") or "") == str(_agent or ""), _plan)
check("B4 routing.yaml keeps the reviewer on its own tier (74cf68917061's rule)",
      "reviewer:" in RCFG and routing.role_model("reviewer") != _chat,
      routing.role_model("reviewer"))
check("B5 the child tier is not the escalation tier",
      bool(_sub) and _sub != _agent, _sub)

# ── C · the fan-out rule and its deterministic test ──────────────────────────
check("C1 the standing task policy carries the parallel-steps rule",
      "may run TOGETHER" in A.TASK_POLICY and "`batch` call" in A.TASK_POLICY
      and "`subagent` per step" in A.TASK_POLICY)
check("C2 the tool prompt names independent workstreams + the batch form",
      "INDEPENDENT workstreams" in A.CHAT_TOOL_PROMPT
      and '"action":"subagent"' in A.CHAT_TOOL_PROMPT)
_chain = [{"id": "n1", "label": "measure coupling", "status": "todo", "deps": []},
          {"id": "n2", "label": "write the report", "status": "todo", "deps": ["n1"]}]
_fan = [{"id": "n1", "label": "SoC audit", "status": "todo", "deps": []},
        {"id": "n2", "label": "cohesion audit", "status": "todo", "deps": []},
        {"id": "n3", "label": "abstraction audit", "status": "todo", "deps": []}]
_mixed = list(_fan) + [{"id": "n4", "label": "synthesis", "status": "todo",
                        "deps": ["n1", "n2", "n3"]}]
_child = [{"id": "n1", "label": "parent", "status": "todo", "deps": []},
          {"id": "n2", "label": "child", "status": "todo", "deps": [],
           "parent": "n1"}]
check("C3 a dependency CHAIN is serial (only its head is independent)",
      [n["id"] for n in A._independent_open_nodes(_chain)] == ["n1"],
      A._independent_open_nodes(_chain))
check("C4 a FAN of independent steps is returned whole",
      [n["id"] for n in A._independent_open_nodes(_fan)] == ["n1", "n2", "n3"],
      A._independent_open_nodes(_fan))
check("C5 the synthesis step is held back by its open deps",
      [n["id"] for n in A._independent_open_nodes(_mixed)] == ["n1", "n2", "n3"])
check("C6 a child of an OPEN parent is not fanned out on its own",
      [n["id"] for n in A._independent_open_nodes(_child)] == ["n1"])
_txt = A._fanout_text(_fan)
check("C7 the directive names the steps and the batch envelope",
      "FAN-OUT" in _txt and "SoC audit" in _txt and '"action":"batch"' in _txt
      and '"action":"subagent"' in _txt)
check("C8 it is wired at plan-write AND at round refill (one wording, 2 sites)",
      SRC.count("_fanout_text(") >= 3, SRC.count("_fanout_text("))

# ── the scripted-turn harness (same shape as e0537d43d519) ───────────────────────────
def scoped(keepgoing_max, turn_verify_max_rounds=2):
    base = registry.load_config()
    cfg = dict(base)
    cfg["runtime"] = dict(base.get("runtime") or {}, keepgoing_max=keepgoing_max)
    cfg["difficulty"] = dict(base.get("difficulty") or {}, enabled=False)
    cfg["bestofn"] = dict(base.get("bestofn") or {}, n=1)
    cfg["turn_verify"] = dict(base.get("turn_verify") or {}, enabled=False,
                              max_rounds=turn_verify_max_rounds)
    return cfg


TOOL = '{"action":"tool","tool":"shell","args":{"command":"echo work"}}'
PLAN2 = ('{"action":"write_todos","todos":[{"label":"SoC audit","deps":[]},'
         '{"label":"Cohesion audit","deps":[]}]}')
CLOSE2 = ('{"action":"todo.update","steps":['
          '{"id":"n1","status":"done","evidence":"SoC measured"},'
          '{"id":"n2","status":"done","evidence":"cohesion measured"}]}')


def run_turn(sid, script, keepgoing_max, turn_verify_max_rounds=2):
    """Drive one full turn with a scripted model. Returns (events, session)."""
    state = {"n": 0}
    sess = {"id": sid, "messages": [], "workspace": ""}

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        state["n"] += 1
        text = script(msgs, state["n"])
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        return {"status": "executed", "observation": "[stub] ok",
                "result": {"ok": True, "exit_code": 0, "stdout": "", "stderr": "",
                           "backend": "stub"}}

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    with registry.scoped_config(scoped(keepgoing_max, turn_verify_max_rounds)):
        server.chat_once(sess, "audit the five design concepts everywhere in longrun",
                         model="mock", on_delta=lambda c, t: None,
                         on_event=lambda kind, **d: events.append((kind, d)))
    return events, sess


def injected(events, needle=""):
    out = []
    for kind, data in events:
        if kind != "harness.inject":
            continue
        text = str(data.get("text") or "")
        if needle in text:
            out.append((str(data.get("inject_kind") or ""), text))
    return out


# ── D · plan first, then fan out (full scripted turn) ───────────────────────
_A_CHAT_STEPS, _A_PLAN_FIRST = A.CHAT_TOOL_MAX_STEPS, A.PLAN_FIRST_STEPS
_A_VERDICT = A._turn_verify_verdict
A.CHAT_TOOL_MAX_STEPS, A.PLAN_FIRST_STEPS = 2, 1
A._turn_verify_verdict = lambda *a, **k: None      # no verifier model in this test
try:
    def script_d(msgs, n):
        last = str((msgs[-1] or {}).get("content") or "")
        if "NO task list" in last:
            return PLAN2
        if "Task list saved" in last:
            return CLOSE2
        if "every step is now closed" in last:
            return "Nessun passo aperto."
        return TOOL

    ev_d, sess_d = run_turn("v1673d", script_d, keepgoing_max=2)
    _plan_first = injected(ev_d, "NO task list")
    _saved = injected(ev_d, "Task list saved")
    check("D1 a long turn with NO list earns ONE plan-first round",
          len(_plan_first) == 1
          and _plan_first[0][0] == "plan-first", _plan_first)
    _stops_d = [d for k, d in ev_d if k == "plan.stopped"]
    check("D2 the turn never stops on an EMPTY list (it continued on the plan)",
          bool(_stops_d) and all(int(d.get("total") or 0) >= 2 for d in _stops_d),
          _stops_d)
    check("D3 the saved plan carries the FAN-OUT directive with both steps",
          bool(_saved) and "FAN-OUT" in _saved[0][1]
          and "SoC audit" in _saved[0][1] and "Cohesion audit" in _saved[0][1],
          _saved[0][1][-400:] if _saved else "(no saved-plan injection)")
    from longrun.plan import taskgraph as TG
    graph = TG.load("v1673d") or {}
    labels = [n.get("label") for n in (graph.get("nodes") or [])]
    check("D4 the two steps are PERSISTED nodes (keepgoing can continue on them)",
          labels == ["SoC audit", "Cohesion audit"], labels)
finally:
    A.CHAT_TOOL_MAX_STEPS, A.PLAN_FIRST_STEPS = _A_CHAT_STEPS, _A_PLAN_FIRST

# ── E · the forced close is verified, and an incomplete turn says so ────────
INCOMPLETE = "Metà dell'audit è fatta; manca la parte decisiva."
A.CHAT_TOOL_MAX_STEPS, A.PLAN_FIRST_STEPS = 2, 99   # no plan-first: force the close
A._turn_verify_verdict = lambda answer, request, sess: (
    {"ok": False, "missing": ["the decisive second half"]})


def script_e(msgs, n):
    last = str((msgs[-1] or {}).get("content") or "")
    if ("Answer the user now" in last or "INDEPENDENT verifier" in last
            or "report the RESULT" in last):
        return INCOMPLETE
    return TOOL


try:
    ev_e, sess_e = run_turn("v1673e", script_e, keepgoing_max=1)
    _verifier = injected(ev_e, "INDEPENDENT verifier")
    _stops = [d for k, d in ev_e if k == "plan.stopped"]
    check("E1 the forced close faces the independent verifier",
          len(_verifier) >= 1, _verifier[:1])
    check("E2 an incomplete verdict grants bounded work rounds (max_rounds=2)",
          len(_verifier) == 2, len(_verifier))
    check("E3 the LAST stop reason is `incomplete`, never `goal_reached`",
          bool(_stops) and _stops[-1].get("reason") == "incomplete",
          _stops[-2:])
    _last = (sess_e.get("messages") or [{}])[-1]
    check("E4 the persisted turn carries stop_reason=incomplete",
          _last.get("stop_reason") == "incomplete", _last.get("stop_reason"))
finally:
    A.CHAT_TOOL_MAX_STEPS, A.PLAN_FIRST_STEPS = _A_CHAT_STEPS, _A_PLAN_FIRST
    A._turn_verify_verdict = _A_VERDICT

# ── F · a symlinked skill is discovered and keyword-ranked ──────────────────
_skills = SK.list_skills(reload=True)
_names = [s.get("name") for s in _skills]
check("F1 a SYMLINKED skill is discovered", "yt-whisper-skill" in _names, _names[:10])
_hits = SK.search_skills("transcribe youtube video", limit=3, semantic=False)
check("F2 it ranks first for a transcription request",
      bool(_hits) and _hits[0].get("name") == "yt-whisper-skill",
      [h.get("name") for h in _hits])

print("\n---")
print("12fc162e7964: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
