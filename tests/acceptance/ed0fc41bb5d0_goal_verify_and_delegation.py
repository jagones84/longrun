#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a GOAL is verified INDEPENDENTLY; the bar never lies; work is delegated.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ed0fc41bb5d0 — a GOAL is verified INDEPENDENTLY; the bar never lies; work is delegated.

Operator report (2026-11-02), five incoherences turned into contracts:

  1. a running tool card shows its INPUT at once and its OUTPUT as it arrives;
  2. an orchestrator must DELEGATE to its whole team (every level), not do it all;
  3. best-of-N and the verifier are ON by default (checked in the Harness panel);
  4. every agent is TOLD to point its workspace at the task, and `workspace.set`
     is approval-gated by default;
  5. the GOAL bar can be read in full, pause/resume always works, and completion
     needs an INDEPENDENT check — not just "the todo list is closed".

This test pins the backend contracts (deterministic, no live model, no network).
Run: python3 tests/acceptance/ed0fc41bb5d0_goal_verify_and_delegation.py
"""
import atexit
import inspect
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

TMP = tempfile.mkdtemp(prefix="sf-v768-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "ROLES_DIR", "DB",
           "COSTS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR",
           "AGENTS_FILE", "TEAMS_FILE", "WORKSPACES_ROOT", "GOALS_DIR"):
    val = os.path.join(TMP, _k.lower() + (".json" if _k.endswith("_FILE") else ""))
    if not _k.endswith("_FILE") and _k != "DB":
        os.makedirs(val, exist_ok=True)
    os.environ["LONGRUN_" + _k] = val
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as A              # noqa: E402
from longrun.memory import stores                  # noqa: E402
from longrun.model import prompt as P              # noqa: E402
from longrun.plan import goal as G                 # noqa: E402
from longrun.plan import taskgraph as TG           # noqa: E402
from longrun.tools import registry, sandbox, term, tools as T  # noqa: E402

registry._external_tools = lambda: {}

results = []


def check(name, cond, detail=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- helpers ----------------------------------------------------------------
def mk_session(title):
    s = stores.get_or_create_session(None, title)
    return s["id"]


def write_graph(sid, nodes, goal_text="do the thing"):
    g = {"key": sid, "run_id": sid, "session_id": sid, "plan": 1,
         "goal": goal_text, "plan_base": 1, "nodes": nodes}
    TG.save(g)
    return g


def node(nid, status, sources=None, text="did it"):
    ev = {"ts": 1.0, "text": text}
    if sources is not None:
        ev["sources"] = [{"path": p} for p in sources]
    return {"id": nid, "label": nid, "status": status, "plan": 1, "evidence": [ev]}


# ============================================================================
# A — independent goal verification
# ============================================================================
sid = mk_session("verify-goal")
ws = os.path.join(TMP, "wsA")
os.makedirs(ws, exist_ok=True)
sess = stores.load_session(sid)
sess["workspace"] = ws
stores.save_session(sess)
open(os.path.join(ws, "out.txt"), "w", encoding="utf-8").write("done")

# A1: an OPEN plan is not a finished goal.
write_graph(sid, [node("n1", "done", ["out.txt"]), node("n2", "todo")])
v = G.verify(sid)
check("A1 an open plan fails verification", v["verified"] is False
      and any("not complete" in m for m in v["missing"]), v["missing"][:2])

# A2: a closed plan whose cited ARTEFACT exists verifies.
write_graph(sid, [node("n1", "done", ["out.txt"]), node("n2", "done", ["out.txt"])])
_real_goal_judge = G._check_judge
G._check_judge = lambda *a, **k: {"ok": True, "missing": []}
v = G.verify(sid)
G._check_judge = _real_goal_judge
check("A2 a closed plan with real artefacts verifies", v["verified"] is True, v["missing"])

# A3: a DONE step that cites a file that does not exist fails (the claim is checked).
write_graph(sid, [node("n1", "done", ["out.txt"]), node("n2", "done", ["ghost.md"])])
v = G.verify(sid)
check("A3 a cited-but-missing artefact fails verification",
      v["verified"] is False and any("ghost.md" in m for m in v["missing"]), v["missing"][:3])

# A4: the configured acceptance command is an independent authority (L1).
write_graph(sid, [node("n1", "done", ["out.txt"])])
_real_cfg = G.__dict__.get("verify_config")
G.verify_config = lambda: {"acceptance": True, "judge": False, "judge_model": ""}
_real_verify_cfg = __import__("longrun.plan.verify", fromlist=["cfg"]).cfg
__import__("longrun.plan.verify", fromlist=["cfg"]).cfg = lambda override=None: {
    "enabled": True, "command": "pytest -q", "timeout_secs": 5, "paths": []}
_real_run = sandbox.run
sandbox.run = lambda *a, **k: {"exit_code": 1, "stdout": "1 failed"}
v = G.verify(sid)
check("A4a a FAILING acceptance command blocks completion",
      v["verified"] is False and any("acceptance" in m for m in v["missing"]), v["missing"][:3])
sandbox.run = lambda *a, **k: {"exit_code": 0, "stdout": "ok"}
v = G.verify(sid)
check("A4b a PASSING acceptance command allows completion", v["verified"] is True, v["missing"])
sandbox.run = _real_run
__import__("longrun.plan.verify", fromlist=["cfg"]).cfg = _real_verify_cfg
G.verify_config = _real_cfg

# ============================================================================
# B — truthfulness: a completed goal whose plan REOPENED is not "done"
# ============================================================================
# B1: a goal stored "completed" whose plan has an OPEN step reports "reopened".
write_graph(sid, [node("n1", "done", ["out.txt"]), node("n2", "todo")])
G.start(sid, "ship it")
G.complete(sid, "plan complete with evidence")   # force a stale completion
st = G.status(sid)
check("B1 a completed goal with a reopened plan reports 'reopened'",
      st["effective_status"] == "reopened", st["effective_status"])
check("B3 a stored 'verified' is invalidated once the plan reopened",
      (st.get("verification") is None) or (st["verification"].get("verified") is False))
# settle writes the truth back; resume works on a reopened goal
G.settle(sid)
check("B4 settle flips the stale 'completed' back to 'active'",
      (G.load(sid) or {}).get("status") == "active")
G.complete(sid, "again")
rec = G.resume(sid)
check("B5 resume works on a completed-but-reopened goal",
      rec is not None and rec.get("status") == "active", rec)
# start() on a reopened goal keeps the SAME goal (objective kept, turns++)
turns_before = (G.load(sid) or {}).get("turns")
G.complete(sid, "x")
write_graph(sid, [node("n1", "done", ["out.txt"]), node("n2", "todo")])
G.start(sid, "")
check("B6 start() continues a reopened goal (no objective reset, turns++)",
      (G.load(sid) or {}).get("status") == "active"
      and (G.load(sid) or {}).get("turns") == (turns_before or 0) + 1,
      G.load(sid))

# The API exposes the verify action + status carries the verdict.
_ga = inspect.getsource(__import__("longrun.core.api_v02", fromlist=["_goal_action"])._goal_action)
check("B7 POST /api/goal exposes a 'verify' action", '"verify"' in _ga or "'verify'" in _ga)
_h = inspect.getsource(__import__("longrun.core.httpapi", fromlist=["_goal_end"])._goal_end)
check("B8 the goal closes only on an independent verdict (goal.verify)",
      "verify(" in _h and "verified" in _h)

# ============================================================================
# C — delegation: the orchestrator sees EVERY level and is told to delegate
# ============================================================================
def agent(name, reports_to=None):
    sid_ = mk_session(name)
    A.REGISTRY.designate(sid_, name=name, role="role-" + name, reports_to=reports_to)
    return A.REGISTRY.get(sid_)["id"], sid_


top_id, top_sid = agent("Top Orchestrator")
mid_id, _ = agent("Middle Manager", top_id)
leaf_id, _ = agent("Deep Leaf", mid_id)
txt = P.render_sections(sess={"id": top_sid, "title": "Top"}, ws=None, tool_ctx="TOOLS")
check("C1 the team block lists EVERY level below the orchestrator, not only direct reports",
      mid_id in txt and leaf_id in txt, "%s/%s" % (mid_id, leaf_id))
check("C2 it states that delegation is the job",
      "ORCHESTRATOR" in txt and "DELEGATE" in txt)
check("C2b it tells the truth that `dispatch` reaches DIRECT reports only",
      "DIRECT reports ONLY" in txt and "DIRECT report>" in txt)
check("C2c it says a deeper agent is reached by telling its owner to delegate",
      "delegate in turn" in txt and "chain of command" in txt)
check("C2d the org list distinguishes direct (un-indented) from nested",
      "entries WITHOUT an indent are your DIRECT reports" in txt)
check("C3 it points at workspace.set for the whole subtree",
      "workspace.set" in txt and "subtree" in txt)
check("C4 EVERY agent is told to point its workspace at the task",
      "## Your workspace" in txt and "workspace.set" in txt)
leaf_txt = P.render_sections(sess={"id": stores.load_session(
    A.REGISTRY.resolve(leaf_id)["session"])["id"]}, ws=None, tool_ctx="TOOLS")
check("C5 a leaf has no team block but still gets the workspace rule",
      "## Your team" not in leaf_txt and "## Your workspace" in leaf_txt)

# ============================================================================
# D — defaults: workspace.set is approval-gated; best-of-N/verifier are ON
# ============================================================================
cfg = registry.load_config()
ws_tool = (cfg.get("tools") or {}).get("workspace") or {}
check("D1 workspace.set requires approval by default",
      ws_tool.get("enabled") is True and ws_tool.get("approval") == "required", ws_tool)
check("D2 the verifier is enabled by default", bool((cfg.get("verifier") or {}).get("enabled")))
# 2026-11-07 (operator decision): best-of-N is OFF by default. Measured on the
# harness ladder: the extra prose sample cost 2 full-context calls per turn (~14%
# of all calls) for a ranker that scores TEXT, not the delivered artefact. The
# block must still be MERGED and reachable (D4) so the setting can be turned back
# on from config/tools.yaml — this pin guards the default, not the feature.
check("D3 best-of-N is OFF by default (block still merged, D4)",
      (cfg.get("bestofn") or {}).get("enabled") is False, cfg.get("bestofn"))
# The block must be REACHABLE: `_merge_into` walks a fixed section list, so a new
# block the list does not name is silently dropped — tools.yaml would hold it,
# `load_config()` would not, and `section_config(...)` would fall back to defaults
# (a saved Goal-verification setting could never take effect).
check("D4 the goal_verify block in tools.yaml is really merged, not dropped",
      bool(cfg.get("goal_verify")), cfg.get("goal_verify"))
check("D5 goal.verify_config() reflects the YAML block",
      G.verify_config().get("acceptance") is True
      and G.verify_config().get("judge") is True
      and G.verify_config().get("max_auto_rounds") == 10, G.verify_config())

# ============================================================================
# E — live tool output plumbing
# ============================================================================
check("E1 Shell.run_capture accepts an on_output callback",
      "on_output" in inspect.signature(term.Shell.run_capture).parameters)
check("E2 the shell tool passes a streaming callback",
      "on_output=" in inspect.getsource(T._shell))
check("E3 the harness forwards output inside the shell's live sink",
      "tool.output" in inspect.getsource(T._shell))
_attach = __import__("longrun.core.httpapi", fromlist=["_ATTACH_KINDS"])._ATTACH_KINDS
check("E4 tool.output is replayed on a chat re-attach", "tool.output" in _attach)

# ============================================================================
# F — WebUI wiring (static contract on webui/index.html)
# ============================================================================
ui = _read_spa(REPO)
check("F1 the tool card shows its INPUT as soon as it starts",
      'toolCard(d.tool, d.args)' in ui)
check("F2 tool.output streams into the card", "liveToolOutput" in ui
      and 'addEventListener("tool.output"' in ui)
check("F3 the objective is read/edited in a real editor window (no duplicate block)",
      'id="goalEditPanel"' in ui and 'id="goalEditBox"' in ui
      and "<textarea" in ui[ui.find('id="goalEditPanel"'):ui.find('id="goalEditPanel"') + 700]
      and 'id="goalFull"' not in ui and "function goalExpand" not in ui)
check("F4 the goal bar offers an independent verify",
      'id="goalVerify"' in ui and "function goalVerify" in ui)
check("F5 the bar renders the EFFECTIVE status (reopened is not done)",
      "effective_status" in ui and '"reopened"' in ui)
_goal_api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
                     encoding="utf-8").read()
check("F12 a completed goal leaves the active UI but stays in backend history",
      # 2026-12-13: the bar no longer hides on EVERY completed — only a VERIFIED
      # completion hides (goalVisible checks the server verdict); an unverified
      # completion keeps its row. Pin the new shape, not the old one-liner.
      'if (status !== "completed") return true;' in ui
      and 'goal.complete(sid' in _goal_api_src
      and 'if action == "delete":' in _goal_api_src)
check("F6 verifier + best-of-N checkboxes default checked",
      'id="vfOn" type="checkbox" checked' in ui
      and 'id="bnOn" type="checkbox" checked' in ui)
check("F7 the Harness panel exposes the goal judge and retry cap",
      'id="gvAcc"' in ui and 'id="gvJudge"' in ui
      and 'id="gvJudge" type="checkbox" checked' in ui
      and 'id="gvRounds"' in ui and "max_auto_rounds" in ui
      and "function loadGoalVerify" in ui and "function saveGoalVerify" in ui)

# F9-F11 (JAG-504/JAG-2, operator report): the bar must not overflow a narrow chat,
# the objective opens a real multi-line editor WINDOW, and the verdict is closable AND
# re-openable.
check("F9 the goal bar wraps instead of overflowing a narrow chat",
      "flex-wrap: wrap" in ui and "max-width: 100%" in ui
      and ".gb-editor" in ui and ".gb-editor[hidden]" in ui)
check("F10 the editor is a scrollable multi-line window (no modal prompt)",
      "min-height: 96px" in ui and "overflow: auto" in ui and "resize: vertical" in ui
      and "function goalEditSave" in ui and "function goalEditCancel" in ui
      and "prompt(" not in ui[ui.find("function goalEdit()"):ui.find("function goalEditCancel")])
check("F11 the verdict is a compact badge whose detail opens on demand",
      'id="goalVerdictBadge"' in ui and "function goalVerdictToggle" in ui
      and "function goalVerdictClose" in ui and "_goalVerdictOpen" in ui
      and ".gb-badge[hidden]" in ui and ".gb-verdict[hidden]" in ui
      and 'id="goalVerdictChip"' not in ui)
check("F11b the verdict names WHOSE check it is in the badge tooltip, not as a body heading",
      "the harness's independent check" in ui and "not the agent's claim" in ui
      and 'id="goalVerdictHead"' not in ui and ".gb-vh" not in ui)
check("F11c the goal row stays one line: no turn counter, actionable counts only",
      "p.struck" in ui and '" dropped"' in ui and "g.turns || 1" not in ui
      and 'class="ghost gb-act"' in ui)

# The config block is owned by a documented dedicated panel (f523e771060d contract).
from longrun.core import settings as S                   # noqa: E402
check("F8 goal_verify is owned by Settings ▸ Harness",
      (S.DEDICATED.get("tools.yaml") or {}).get("goal_verify") == "Settings ▸ Harness")

# ============================================================================
# G — the OWN-turn stream carries the tool output (the gap the first pass missed)
# ============================================================================
# The page renders its OWN turn from `/api/chat/stream`; `/api/chat/attach` only
# serves a refresh. Wiring `tool.output` into the attach kinds alone left the card
# blank until `tool.result`. The active turn now registers its `_emit` as the
# session's render sink, and the shell prints into it line by line.
from longrun.core import events as EV                    # noqa: E402
_tok = EV.turn_begin("v768-sink")
_seen = []
EV.set_turn_sink("v768-sink", lambda kind, **d: _seen.append((kind, d)))
check("G1 the active turn's sink is retrievable", EV.turn_sink("v768-sink") is not None)
_sres = T.execute("shell", {"command": "printf V768SENTINEL"}, run_id="v768-sink")
check("G2 a running shell streams its output into the turn sink",
      any(k == "tool.output" and "V768SENTINEL" in str(d.get("text")) for k, d in _seen),
      _seen[:2])
EV.turn_end("v768-sink", _tok)
check("G3 the sink is dropped when the turn ends", EV.turn_sink("v768-sink") is None)
_http = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8").read()
check("G4 the chat stream registers its _emit as the turn sink",
      'set_turn_sink(sess["id"], _emit)' in _http)
check("G5 the shell prefers the turn sink and falls back to publish",
      "turn_sink(_sid)" in inspect.getsource(T._shell)
      and "publish(\"tool.output\"" in inspect.getsource(T._shell))

# ============================================================================
# H — the CLOSURE layer (JAG-504): answer the ORIGINAL request, close the todos,
#     and a FURTHER control on the goal before a `/goal` turn may close.
# ============================================================================
from longrun.core import server as _srv                                # noqa: E402,F401
from longrun.agent import agent as _ag                                 # noqa: E402

# H1: the enforced closure verdict is anchored to the operator's ORIGINAL request.
_req = "rename the widget and re-run its tests"
_p = _ag._closure_check_prompt(_req)
check("H1 the closure verdict names the ORIGINAL request",
      _req in _p and "ORIGINAL request" in _p and "finish" in _p, _p[:80])
# H2: with no request it keeps the original wording (974f9b370067 pins that string).
check("H2 no-arg closure prompt is unchanged",
      _req not in _ag._closure_check_prompt()
      and "COMPLETE" in _ag._closure_check_prompt()
      and "keep working" in _ag._closure_check_prompt())
# H3: the goal-closure layer is anchored to BOTH the request and the objective.
_gp = _ag._goal_closure_prompt(_req, "ship the widget")
check("H3 the goal-closure layer anchors request AND objective",
      _req in _gp and "ship the widget" in _gp and "OBJECTIVE" in _gp)
# H4: the standing CLOSING CONTRACT is a policy bullet every model sees.
check("H4 the closing contract is a standing task-policy rule",
      "CLOSING CONTRACT" in _ag.TASK_POLICY
      and "ORIGINAL" in _ag.TASK_POLICY and "superseded" in _ag.TASK_POLICY)
# H5/H6: the goal-closure round is real, bounded once per turn, and gated on goal
#         mode + evidence-backed completion — wired at every acceptance point.
import _prompt_source  # noqa: E402 — prose pins
# Same rule: the prose (and the loop slicing it) comes from the PROMPT.
_src = _prompt_source.prompt_text()
_gr = _src[_src.find("def _goal_close_round():"):]
_gr = _gr[:_gr.find("def _trim_midturn():")]
check("H5 the round is once-per-turn and gated on goal mode + completion",
      "nonlocal _goal_close_used" in _gr and "_goal_close_used = True" in _gr
      and "not goal_mode" in _gr and "goal_complete(" in _gr)
check("H6 it is wired at every acceptance point (>=4 call sites)",
      _src.count("if _goal_close_round():") >= 4, _src.count("if _goal_close_round():"))
check("H7 the goal-closure prompt is the one it injects",
      "_goal_closure_prompt(" in _gr and "_goal_rec_objective(" in _gr)

# H8/H9 (JAG-3): the verdict is a REAL object the AGENT can read — injected into the
# per-turn harness state, not only rendered in the bar. Deterministic: L1 is switched
# off so no sandbox command runs; L2 (artefacts on disk) is what fails here.
_saved_vc = G.verify_config
G.verify_config = lambda: {"acceptance": False, "judge": False, "judge_model": ""}
G.complete(sid, "force a verdict")
G.verify(sid)                       # stores the verdict on the goal record
G.verify_config = _saved_vc
_blk = _ag._goal_block(sid)
check("H8a the goal + its independent verdict reach the agent's context",
      "GOAL (" in _blk and "objective:" in _blk and "INDEPENDENT verification" in _blk,
      _blk[:120])
check("H8b the injected text says the check is the harness's, not the agent's claim",
      "NOT your own claim" in _blk and "NOT VERIFIED" in _blk, _blk[-160:])
check("H8c what the check could NOT confirm is listed, with the instruction to fix it",
      "could NOT confirm" in _blk and "do not close the goal by restating" in _blk)
check("H8d a session with no goal injects nothing", _ag._goal_block("") == "")
check("H9 context_summary injects the goal block with the task list",
      "goal_block = _goal_block(" in _src)

# ============================================================================
# I — the goal IS the loop's contract (JAG-10, operator report): the counts are the
#     actionable ones, a durable ACTIVE goal owns EVERY turn of its session, and the
#     verdict is re-computed at EVERY goal turn end (never a stale badge).
# ============================================================================
from longrun.core import httpapi as H                              # noqa: E402

# I1: cancelled/superseded steps are not work the goal still owes.
_sid2 = mk_session("counts")
write_graph(_sid2, [node("n1", "done", ["out.txt"]),
                    node("n2", "done", ["out.txt"]),
                    {"id": "n3", "label": "n3", "status": "superseded", "plan": 1,
                     "reason": "no longer needed"},
                    {"id": "n4", "label": "n4", "status": "cancelled", "plan": 1},
                    node("n5", "todo")])
_pr = G.progress(_sid2)
check("I1a the denominator counts only ACTIONABLE steps (2 done + 1 open = 3)",
      _pr["steps"] == 3 and _pr["done"] == 2 and _pr["open"] == 1, _pr)
check("I1b struck (cancelled+superseded) steps are reported apart, not as open",
      _pr["struck"] == 2 and _pr["total"] == 5, _pr)
write_graph(_sid2, [node("n1", "done", ["out.txt"]),
                    {"id": "n2", "label": "n2", "status": "superseded",
                     "plan": 1, "reason": "not needed"}])
_pr2 = G.progress(_sid2)
check("I1c a plan whose only remaining work was superseded is COMPLETE",
      _pr2["steps"] == 1 and _pr2["open"] == 0 and _pr2["complete"] is True, _pr2)

# I2: the durable goal is the AUTHORITY — an ordinary message inside an ACTIVE goal is
#     a goal turn; a PAUSED or COMPLETED goal never hijacks the chat.
_sid3 = mk_session("durable")
G.start(_sid3, "finish the widget")
check("I2a an ACTIVE goal makes every turn a goal turn (no /goal flag needed)",
      H._goal_mode_of({"id": _sid3}, False) is True)
check("I2b a requested /goal is a goal turn even with no record",
      H._goal_mode_of({"id": mk_session("none")}, True) is True)
check("I2c a session without a goal runs a normal turn",
      H._goal_mode_of({"id": mk_session("plain")}, False) is False)
G.pause(_sid3)
check("I2d a PAUSED goal does not hijack an ordinary message",
      H._goal_mode_of({"id": _sid3}, False) is False)
G.resume(_sid3)
G.complete(_sid3, "done")
check("I2e a COMPLETED goal does not hijack an ordinary message",
      H._goal_mode_of({"id": _sid3}, False) is False)
# I2f: the stored `completed` is a CLAIM — the plan is the truth. A completed goal
#      whose plan reopened is work in progress again, so it owns the turn.
write_graph(_sid3, [node("n1", "done", ["out.txt"]), node("n2", "todo")])
check("I2f a COMPLETED goal whose plan REOPENED owns the turn again",
      H._goal_mode_of({"id": _sid3}, False) is True,
      (G.load(_sid3) or {}).get("status"))
_sid3b = mk_session("completed-no-plan")
G.start(_sid3b, "done and gone")
G.complete(_sid3b, "done")
check("I2g a completed goal with NO plan (nothing to pursue) stays a normal turn",
      H._goal_mode_of({"id": _sid3b}, False) is False)

# I3: an ordinary message inside an active goal must NOT replace its objective.
_sid4 = mk_session("objective-kept")
G.start(_sid4, "the real objective")
H._goal_begin({"id": _sid4}, True, "just a normal follow-up question",
              requested=False)
check("I3 an ordinary message keeps the goal's objective",
      (G.load(_sid4) or {}).get("objective") == "the real objective",
      (G.load(_sid4) or {}).get("objective"))

# I4: the verdict is re-computed at EVERY goal turn end, not only on a complete plan.
_sid5 = mk_session("verdict-always")
ws5 = os.path.join(TMP, "wsI5")
os.makedirs(ws5, exist_ok=True)
_s5 = stores.load_session(_sid5)
_s5["workspace"] = ws5
stores.save_session(_s5)
write_graph(_sid5, [node("n1", "done", ["out.txt"]), node("n2", "todo")])
G.start(_sid5, "ship it")
_one = {"id": _sid5, "workspace": ws5}
_saved_vc2 = G.verify_config
G.verify_config = lambda: {"acceptance": False, "judge": False, "judge_model": ""}
H._goal_end(_one, True)
G.verify_config = _saved_vc2
_rec5 = G.load(_sid5) or {}
check("I4 a goal turn with an OPEN plan still records a fresh verdict",
      bool(_rec5.get("verification"))
      and _rec5["verification"].get("verified") is False
      and _rec5.get("status") == "active", _rec5.get("verification"))
check("I4b the unverified goal keeps a note naming the first gap",
      "unverified" in str(_rec5.get("note") or ""), _rec5.get("note"))

# I5: the loop's own decision — an active goal with open steps CONTINUES.
from longrun.plan import keepgoing as KG                            # noqa: E402
_dec = KG.decide(open_nodes=2, rounds=1, stale=0,
                 started=__import__("time").time(), goal_mode=True,
                 goal_complete=False)
check("I5 a goal turn cannot stop on open steps (the loop insists)",
      _dec["continue"] is True, _dec)

# I6: a step marked done with NO evidence is neither open nor proven. The old verdict
#     said "0/N steps still open", which contradicts itself; the gap is the evidence.
_sid6 = mk_session("unproven")
write_graph(_sid6, [{"id": "n1", "label": "n1", "status": "done", "plan": 1,
                     "evidence": []}])
_pr6 = G.progress(_sid6)
check("I6a a done step without evidence is counted as unproven, not as open",
      _pr6["open"] == 0 and _pr6["unproven"] == 1 and _pr6["complete"] is False, _pr6)
_saved_vc6 = G.verify_config
G.verify_config = lambda: {"acceptance": False, "judge": False, "judge_model": ""}
_v6 = G.verify(_sid6)
G.verify_config = _saved_vc6
check("I6b the verdict names the missing EVIDENCE (never '0 steps still open')",
      any("carry no evidence" in m for m in _v6["missing"])
      and not any("steps still open" in m for m in _v6["missing"]), _v6["missing"][:2])

# I7: a verdict OLDER than the plan is stale — its counts are about another plan.
_sid7 = mk_session("stale-verdict")
write_graph(_sid7, [node("n1", "done", ["out.txt"]), node("n2", "todo")])
G.start(_sid7, "ship it")
G.verify_config = lambda: {"acceptance": False, "judge": False, "judge_model": ""}
G.verify(_sid7)
G.verify_config = _saved_vc6
check("I7a a fresh verdict is not stale", not (G.status(_sid7)["verification"] or {}).get("stale"))
import time as _time                                                 # noqa: E402
_future = _time.time() + 30
os.utime(TG.path(_sid7), (_future, _future))
_st7 = G.status(_sid7)
check("I7b a verdict older than the plan reports stale (and says to re-verify)",
      _st7["verification"].get("stale") is True
      and any("re-verify" in m for m in _st7["verification"]["missing"]),
      _st7["verification"].get("missing", [])[-1:])

# ============================================================================
# J — the `goal` HARNESS ACTION (operator 2026-11-28): a LEAD hands a DIRECT
#     REPORT the SAME durable goal the `/goal` slash command creates — one
#     backend (plan/goal.py + httpapi.start_goal_turn), never a second one — and
#     reads/edits the report's live steps. The job/routine `goal` field stays a
#     delegation BRIEF (an aim); THIS is the durable, verified objective.
# ============================================================================
_lead_id, _lead_sid = agent("Goal Lead")
_rep_id, _rep_sid = agent("Goal Report", _lead_id)
_other_id, _ = agent("Not My Report")   # no reports_to -> not a direct report


def _call_goal(act):
    seen = []
    out = _ag._apply_chat_goal_action(
        {"id": _lead_sid}, act, lambda kind, **d: seen.append((kind, d)))
    return out, seen


# Patch the SAME backend the action must reuse: `start_goal_turn` (the detached
# turn `/goal resume` starts). A deterministic test must not spawn a real turn.
_http_mod = __import__("longrun.core.httpapi", fromlist=["start_goal_turn"])
_real_sgt = _http_mod.start_goal_turn
_calls = {"n": 0}
_http_mod.start_goal_turn = (lambda sid, model=None:
                             _calls.__setitem__("n", _calls["n"] + 1) or "turn-" + sid[:4])

# J1: op:set writes the durable goal on the REPORT's session and pursues it.
_out, _ = _call_goal({"action": "goal", "agent": _rep_id, "op": "set",
                      "objective": "ship the widget"})
_rec = G.load(_rep_sid) or {}
check("J1 op:set creates the durable goal on the report's session",
      _rec.get("objective") == "ship the widget" and _rec.get("status") == "active",
      _rec)
check("J1b op:set starts the SAME pursuing turn the slash command starts",
      _calls["n"] == 1 and "started the pursuing turn" in _out, _out[:90])
check("J1c the goal lands on the REPORT's session, not the lead's",
      G.load(_lead_sid) is None, G.load(_lead_sid))

# J2: op:get reads the live objective + status + step counts back.
_out2, _ = _call_goal({"action": "goal", "agent": _rep_id, "op": "get"})
check("J2 op:get reports the objective, status and step counts",
      "ship the widget" in _out2 and "status: active" in _out2 and "steps:" in _out2,
      _out2[:120])

# J3: op:edit rewrites the objective in place (live).
_call_goal({"action": "goal", "agent": _rep_id, "op": "edit",
            "objective": "ship it twice"})
check("J3 op:edit replaces the objective in place",
      (G.load(_rep_sid) or {}).get("objective") == "ship it twice"
      and (G.load(_rep_sid) or {}).get("status") == "active", G.load(_rep_sid))

# J4/J5: op:pause pauses; op:resume reactivates AND restarts the pursuing turn.
_call_goal({"action": "goal", "agent": _rep_id, "op": "pause"})
check("J4 op:pause pauses the report's active goal",
      (G.load(_rep_sid) or {}).get("status") == "paused", G.load(_rep_sid))
_before = _calls["n"]
_call_goal({"action": "goal", "agent": _rep_id, "op": "resume"})
check("J5 op:resume reactivates the goal AND restarts the pursuing turn",
      (G.load(_rep_sid) or {}).get("status") == "active"
      and _calls["n"] == _before + 1, (_calls, G.load(_rep_sid)))

# J6: op:delete leaves no record; a later get says so plainly.
_call_goal({"action": "goal", "agent": _rep_id, "op": "delete"})
check("J6 op:delete removes the goal record entirely", G.load(_rep_sid) is None,
      G.load(_rep_sid))
_out6b, _ = _call_goal({"action": "goal", "agent": _rep_id, "op": "get"})
check("J6b op:get on a session with no goal says so (never a blank)",
      "NO durable goal" in _out6b, _out6b[:90])

# J7: SCOPE — only a DIRECT report may be addressed (same rule as dispatch).
_out7, _ = _call_goal({"action": "goal", "agent": _other_id, "op": "set",
                       "objective": "nope"})
check("J7 a non-direct-report is refused (scope mirrors dispatch)",
      _out7.startswith("goal error") and "not one of your direct reports" in _out7,
      _out7[:100])

# J8: a `goal` action is never misrouted as a dispatch or a subagent job.
check("J8a _is_dispatch_item() refuses a `goal` action",
      _ag._is_dispatch_item({"action": "goal", "agent": _rep_id, "op": "set",
                             "goal": "x"}) is False)
_tools, _subs, _disp = _ag._split_batch_items(
    [{"action": "goal", "agent": _rep_id, "op": "get", "goal": "x"}])
check("J8b a `goal` action is not classified as a subagent job", not _subs and not _disp)
check("J8c the tool envelope \"goal\" is coerced to the harness action",
      _ag.normalize_action({"action": "tool", "tool": "goal",
                             "args": {"agent": _rep_id, "op": "get"}}).get("action")
      == "goal")
check("J8d `goal` is a recognised harness action name",
      "goal" in _ag.HARNESS_ACTION_NAMES)

# J9: the loop routes it, and the delegation contract teaches the distinction.
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the contract is found wherever the split put it.
_src_ag = _prompt_source.prompt_text()
check("J9a the chat loop routes the top-level `goal` action",
      'act.get("action") == "goal"' in _src_ag
      and "_apply_chat_goal_action(" in _src_ag)
check("J9b the contract documents `goal` vs the delegation brief (aim)",
      '"action":"goal"' in _src_ag and "delegation BRIEF" in _src_ag
      and "an AIM" in _src_ag)

_http_mod.start_goal_turn = _real_sgt

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
