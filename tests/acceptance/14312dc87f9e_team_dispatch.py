#!/usr/bin/env python3
"""14312dc87f9e — an orchestrator can DISTRIBUTE work to its ORG-CHART team (JAG-450),
and the Improvement panel shows SIGNAL (JAG-450).

Operator feedback:
  * "Master is a team orchestrator — why has he never called their ORG CHART
    sessions agents to help to distribute work?"  The chat had NO way to hand a
    subtask to a teammate's OWN session: the prompt never listed the team and
    `subagent` spawns an anonymous child. Now the orchestrator's role prompt lists
    its direct reports and a `dispatch` action runs a real turn in a teammate's
    session and returns the reply (only a DIRECT report, no recursion).
  * "Improvement panel still useless — file changed, see diff, monitoring nothing
    clearly".  The panel now DE-DUPES proposals and shows only MEANINGFUL ledger
    events (no more 'turn wrote=[]' noise), plus a methodology block with the
    thresholds.

Deterministic, no model, no server. Run: python3 tests/acceptance/14312dc87f9e_team_dispatch.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (M1-M3).

    Same contract used across the suite: the asset list is parsed from
    index.html itself and wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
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
TMP = tempfile.mkdtemp(prefix="sf-450-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.agent.agent import (_apply_chat_dispatch)

from longrun.core import server as S              # noqa: E402
from longrun.agent import agents as A             # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- mock the session/turn machinery so no model runs -----------------------
_store = {}


def _goc(sid):
    _store.setdefault(sid, {"id": sid, "messages": []})
    return _store[sid]


def _load(sid):
    return _store.get(sid) or {"id": sid, "messages": []}


def _stream(sess, message, model, *a, **k):
    sess.setdefault("messages", []).append({"role": "user", "content": message})
    sess["messages"].append({"role": "assistant",
                             "content": "ACK from %s" % sess.get("id")})
    return iter(())


S.get_or_create_session = _goc
S.load_session = _load
S.chat_stream_gen = _stream

ev = []
on_event = lambda kind, **kw: ev.append((kind, kw))  # noqa: E731

# ---- build an org chart: Master (A1) -> coder 1 (A2) ------------------------
M = A.REGISTRY.designate("sess_master", name="Master", role="orchestrator")["agent"]
C = A.REGISTRY.designate("sess_coder1", name="coder 1", role="coding agent",
                         reports_to=M["id"])["agent"]
_ = A.REGISTRY.designate("sess_other", name="unrelated")   # not on the team
master_sess = {"id": "sess_master", "messages": []}

check("A1 the master's team lists its direct report",
      A.REGISTRY.team_of(M["id"]) == [M["id"], C["id"]], A.REGISTRY.team_of(M["id"]))

# ---- A) dispatch to a teammate runs a real turn in THEIR session ------------
# 2026-11-08: a dispatch is DETACHED by default (it becomes a job and the reply
# arrives as a message — d18e02fe349e covers that). This test pins the INLINE path, which
# is now the explicit `wait:true` mode.
ev.clear()
out = _apply_chat_dispatch(master_sess,
                             {"action": "dispatch", "agent": C["id"], "goal": "write the parser",
                              "wait": True},
                             on_event)
check("A2 dispatch returns the teammate's reply", "ACK from sess_coder1" in out, out[:120])
check("A3 the teammate's OWN session received the turn",
      any(m.get("role") == "assistant" and "ACK from sess_coder1" in (m.get("content") or "")
          for m in _store["sess_coder1"]["messages"]))
check("A4 the delegated user message is attributed to the dispatcher",
      any(m.get("role") == "user" and "delegated by" in (m.get("content") or "")
          for m in _store["sess_coder1"]["messages"]))
check("A5 a dispatch tool.result event is emitted",
      any(k == "tool.result" and kw.get("tool") == "dispatch" for k, kw in ev))

# ---- A2) the CASCADE: a delegated manager dispatches to ITS OWN report ------
# 2026-11-22 (operator): "qualsiasi agente dispatchato puo e deve poter usare
# dispatch a cascata sui suoi riporti diretti". coder1 is itself a delegated
# agent in this org; it must still be able to hand work to its own report.
L = A.REGISTRY.designate("sess_leaf", name="leaf", role="worker",
                         reports_to=C["id"])["agent"]
ev.clear()
out_cascade = _apply_chat_dispatch(
    {"id": "sess_coder1", "messages": []},
    {"action": "dispatch", "agent": L["id"], "goal": "leaf subtask", "wait": True},
    on_event)
check("A6 a manager can cascade a dispatch to its own direct report",
      "ACK from sess_leaf" in out_cascade, out_cascade[:120])
check("A7 the leaf's OWN session received the cascaded turn",
      any(m.get("role") == "assistant" and "ACK from sess_leaf" in (m.get("content") or "")
          for m in _store["sess_leaf"]["messages"]))

# ---- B) guard rails ---------------------------------------------------------
res_b = _apply_chat_dispatch(master_sess,
                               {"action": "dispatch", "agent": "A99", "goal": "x"}, on_event)
check("B1 dispatching to a NON-report is refused", "not one of your direct reports" in res_b, res_b)
# B1b pins the 2026-12-04 fix: the refusal NAMES the caller's real direct reports
# (`agent.list {of:X}` shows the whole subtree, so an agent picks a grandchild and
# only learns its mistake one round later).
check("B1b the refusal names the caller's direct reports",
      "direct reports are" in res_b and C["id"] in res_b, res_b)
res_c = _apply_chat_dispatch({"id": "sess_nobody", "messages": []},
                               {"action": "dispatch", "agent": C["id"], "goal": "x"}, on_event)
check("B2 a non-agent session cannot dispatch", "not an org agent" in res_c, res_c)
res_d = _apply_chat_dispatch(master_sess, {"action": "dispatch", "agent": C["id"]}, on_event)
check("B3 an aim is required", "aim required" in res_d, res_d)
res_e = _apply_chat_dispatch(master_sess,
                               {"action": "dispatch", "agent": C["id"], "goal": "..."},
                               on_event)
check("B4 a placeholder goal is refused (no teammate turn burned)",
      "placeholder" in res_e, res_e)

# ---- C) the static wiring: prompt roster + loop branch + tool prompt ---------
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the wiring AND the prose are still both visible.
agent_src = _prompt_source.prompt_text()
prompt_src = open(os.path.join(REPO, "src", "longrun", "model", "prompt.py"), encoding="utf-8").read()
check("C1 the loop has the dispatch action branch",
      'act.get("action") == "dispatch"' in agent_src and "_apply_chat_dispatch(sess, act" in agent_src)
check("C2 only a PLAN-ONLY turn is refused dispatch; a delegated turn may cascade",
      "if plan_only:" in agent_src and "plan_only or autonomous" not in agent_src
      and '_single == "dispatch" and not plan_only' in agent_src)
check("C3 the chat tool prompt advertises dispatch",
      '"action":"dispatch"' in agent_src and "DISTRIBUTE work" in agent_src)
check("C4 the role prompt lists the team (org chart) for an orchestrator",
      "## Your team (org chart" in prompt_src and "team_of(" in prompt_src
      # EV-43: the roster is rebuilt at prompt time and says so, so an orchestrator
      # never trusts a stale copy of its own team.
      and "rebuilt from live state every turn" in prompt_src)
check("C5 the dispatch handler is owned by agent.agent (no longer re-exported by server)",
      "_apply_chat_dispatch" in open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
                                     encoding="utf-8").read()
      and "_apply_chat_dispatch" not in open(os.path.join(REPO, "src", "longrun", "core", "server.py"),
                                             encoding="utf-8").read())

# ---- D) improvement panel shows SIGNAL --------------------------------------
htt = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8").read()
idx = _read_spa(REPO)
check("D1 /api/improvement de-duplicates proposals",
      "Collapse DUPLICATE proposals" in htt and '"proposals_total"' in htt)
check("D2 /api/improvement drops no-op ledger rows",
      "no-op" in htt and "meaningful = [e for e in all_ledger" in htt)
check("D3 it exposes the methodology config",
      '"importance_threshold"' in htt and '"auto_kinds"' in htt)
check("D4 the panel renders the methodology + thresholds",
      # 6142e7117962: the disclosure is titled "How the loop works" now that the panel is a
      # list of disclosures instead of caps headings.
      "impHow" in idx and "How the loop works" in idx
      and "importance_threshold" in idx)
check("D5 the panel shows per-section counts",
      "impRecCount" in idx and "impLedCount" in idx)
# JAG-534: the improvement files live under the DATA HOME now, so the API exposes
# the home as the absolute base and the panel resolves `data/...` links against it.
check("D6 /api/improvement exposes an absolute root + harness files",
      '"root": _paths.HOME_DIR' in htt and '"data/memory/agent_notes.md"' in htt)
check("D7 the panel resolves repo-relative file links against that root",
      "let _impRoot" in idx and "_impRoot = d.root" in idx and "function _impAbs" in idx
      and "data-p=\"' + _attr(_impAbs(" in idx)
check("D8 the history is grouped by DAY (collapsible) + states retention",
      "_impByDay(lg)" in idx and "_impByDay(records)" in idx and "Retention:" in idx)

print("---")
ok = sum(results)
print("\nv450: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
