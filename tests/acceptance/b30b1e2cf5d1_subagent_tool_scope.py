#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (I-1: a delegated role can only call the tools its role was granted.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b30b1e2cf5d1 — I-1: a delegated role can only call the tools its role was granted.

Longrun delegates through SEVERAL paths — the in-session `subagent` tool, the
in-session Session Job (`session_jobs` → `subagent.spawn`), a team job assigned
to another agent's session (`jobs.dispatch` → `chat_stream_gen` → `chat_once`),
and agent-to-agent messaging. They must not each invent their own rule:

  * ONE resolver  `subagent.role_tools(role)`  (config/subagents.yaml)
  * ONE predicate `registry.in_scope(tool, allow)` (exact name or namespace)
  * ONE rule       `registry.classify(..., allow=...)` — denied BEFORE every
                   other gate, including `approvals.mode=full`
  * TWO readers    `tool_action` (v2 loop: subagents, session jobs) reads
                   `RunState.tool_allow`; `gated_call` (chat + jobs + REST) reads
                   `api_v02.session_scope(session)` — the assignee agent's role
  * ONE writer     `subagent.merge_roles` for both settings writers and the
                   Subagents panel, so an edit never deletes a scope it does not
                   render.

A role WITHOUT a `tools` key stays unrestricted (the pre-I-1 behaviour).
"""
import os
import sys
import tempfile
import time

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

TMP = tempfile.mkdtemp(prefix="sf-v672-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR",
           "ROLES_DIR", "DATA_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_APPROVALS"] = os.path.join(TMP, "approvals.json")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "prices.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: F401,E402 — breaks the import cycle
from longrun.agent import agent as AGENT        # noqa: E402
from longrun.agent import agents as AGENTS      # noqa: E402
from longrun.agent import session_jobs as SJ    # noqa: E402
from longrun.agent import subagent as SUB       # noqa: E402
from longrun.core import api_v02 as API         # noqa: E402
from longrun.tools import registry              # noqa: E402

registry._external_tools = lambda: {}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---------------------------------------------------------------- A. parsing --
def _roles_probe(roles):
    """{name: (brief, tools)} against a temporary roles map (module cache)."""
    old = getattr(SUB.load_cfg, "_cache", None)
    SUB.load_cfg._cache = {"roles": roles}
    try:
        return {n: (SUB.role_brief(n), SUB.role_tools(n)) for n in roles}
    finally:
        SUB.load_cfg._cache = old


check("A1 an unknown role is unrestricted", SUB.role_tools("no-such-role") is None)
check("A2 a role without a `tools` key is unrestricted (coder)",
      SUB.role_tools("coder") is None, SUB.role_tools("coder"))
_rs_shipped = SUB.role_tools("researcher")
check("A3 the shipped researcher role is unrestricted (operator 2026-12-10: full = no limits)",
      _rs_shipped is None, _rs_shipped)
# The mechanism pins below still need A scoped role to probe against: use the
# HISTORIC shipped scope as the synthetic probe (the gate itself is unchanged —
# only the shipped config stopped carrying a whitelist).
_rs = ["fs.read"]
_SUB_REAL_CACHE = getattr(SUB.load_cfg, "_cache", None)
SUB.load_cfg._cache = {"roles": {"researcher": {"brief": "probe", "tools": list(_rs)},
                                 "coder": {"brief": "unrestricted role"}}}
_p = _roles_probe({"strrole": {"brief": "b", "tools": "fs.read"},
                   "emptyrole": {"brief": "b", "tools": []},
                   "legacyrole": "do the legacy thing"})
check("A4 a bare-string `tools` value is accepted", _p["strrole"][1] == ["fs.read"])
check("A5 an EMPTY `tools` list means unrestricted, not 'nothing allowed'",
      _p["emptyrole"][1] is None)
check("A6 a legacy bare-string role keeps its brief and stays unrestricted",
      _p["legacyrole"] == ("do the legacy thing", None), _p["legacyrole"])

# ------------------------------------------------------------- B. the rule --
check("B1 a namespace entry admits its whole namespace",
      registry.in_scope("fs.write", ["fs"]) and registry.in_scope("fs.read", ["fs"]))
check("B2 an exact entry admits only itself",
      registry.in_scope("fs.read", ["fs.read"])
      and not registry.in_scope("fs.write", ["fs.read"]))
check("B3 `*` admits everything", registry.in_scope("shell", ["*"]))
check("B4 None means unrestricted", registry.in_scope("shell", None))
_d, _why = registry.classify("fs.write", {"path": "x"}, None, None, allow=_rs,
                             scope_name="researcher")
check("B5 a scoped call outside the list is denied with a role_scope reason",
      _d == "denied" and "role_scope:researcher" in _why, (_d, _why))
_d2, _why2 = registry.classify("fs.read", {"path": "README.md"}, None, None,
                               allow=_rs, scope_name="researcher")
check("B6 an allowed tool keeps its normal decision", _d2 in ("auto", "required"), _d2)


def _mode_full(fn):
    orig = registry.load_config
    registry.load_config = lambda: {"approvals": {"mode": "full"}, "tools": {}}
    try:
        return fn()
    finally:
        registry.load_config = orig


_mf = _mode_full(lambda: registry.classify("fs.write", {"path": "x"}, None, None,
                                           allow=_rs, scope_name="researcher"))
check("B7 approvals.mode=full does NOT bypass a role scope", _mf[0] == "denied", _mf)

# --------------------------------------------------------- C. the v2 reader --
st = API.new_run("scope probe", "m", 2)
st.role = "researcher"
st.tool_allow = _rs
_events = []
_obs, _meta = API.tool_action(st, "fs.write", {"path": "v672-should-not-exist.txt",
                                               "content": "nope"},
                              lambda kind, **d: _events.append((kind, d)))
check("C1 the loop refuses a tool outside the run's role scope",
      "role_scope:researcher" in str(_obs), str(_obs)[:160])
check("C2 the refusal is published as tool.blocked",
      any(k == "tool.blocked" and "role_scope" in str(d.get("reason"))
          for k, d in _events), _events[-2:])
check("C3 an unrestricted run is unchanged (no scope, no refusal)",
      API.tool_action(API.new_run("g", "m", 1), "fs.read", {"path": "README.md"},
                      lambda *a, **k: None)[0] != "")

# -------------------------------------------- D. the chat/dispatch reader --
_reg = AGENTS.REGISTRY.designate("sess_v672_researcher", name="V672 Researcher",
                                 role="researcher")
check("D0 the agent registry really carries the role",
      _reg.get("ok") and (AGENTS.REGISTRY.get("sess_v672_researcher") or {}).get("role")
      == "researcher", _reg)
_allow, _role = API.session_scope("sess_v672_researcher")
check("D1 the session scope resolves to the assignee agent's role",
      _allow == _rs and _role == "researcher", (_allow, _role))
check("D2 an ordinary session has no scope", API.session_scope("sess_unregistered")
      == (None, None))
_res = API.gated_call("fs.write", {"path": "v672-gated.txt", "content": "x"},
                      run_id="sess_v672_researcher")
check("D3 a delegated chat turn (job/dispatch) is blocked by the same rule",
      _res.get("status") == "blocked" and "role_scope:researcher" in str(_res.get("reason")),
      _res.get("status"), )
_ok = API.gated_call("fs.read", {"path": "README.md"}, run_id="sess_v672_researcher")
check("D4 the same turn may still read", _ok.get("status") == "executed", _ok.get("status"))
_registry_get = AGENTS.REGISTRY.get


def _registry_read_failure(_sid):
    raise OSError("injected registry read failure")


AGENTS.REGISTRY.get = _registry_read_failure
try:
    _failed_scope = API.gated_call(
        "sessions.list", {}, run_id="sess_v672_researcher")
finally:
    AGENTS.REGISTRY.get = _registry_get
check("D5 a role lookup failure blocks instead of becoming unrestricted",
      _failed_scope.get("status") == "blocked"
      and "scope" in str(_failed_scope.get("reason", "")).lower(),
      _failed_scope)

_old_cfg = SUB.load_cfg._cache
SUB.load_cfg._cache = {"roles": "invalid-shape"}
try:
    _malformed_scope = API.gated_call(
        "sessions.list", {}, run_id="sess_v672_researcher")
finally:
    SUB.load_cfg._cache = _old_cfg
check("D6 a malformed role map blocks instead of becoming unrestricted",
      _malformed_scope.get("status") == "blocked"
      and "scope" in str(_malformed_scope.get("reason", "")).lower(),
      _malformed_scope)

_cfg_cache = SUB.load_cfg._cache
_cfg_path = SUB.CFG_PATH
_no_load_error = object()
_load_error = getattr(SUB.load_cfg, "_load_error", _no_load_error)
# 2026-12-13: pointing CFG_PATH at a missing file forces a reload, which
# re-stamps `_cache_mtime` — restoring `_cache` alone would leave a stale mtime
# that evicts the probe on the next load (E2/E3 below). Save/restore it too.
_no_mtime = object()
_cache_mtime = getattr(SUB.load_cfg, "_cache_mtime", _no_mtime)
SUB.CFG_PATH = os.path.join(TMP, "missing-subagents.yaml")
del SUB.load_cfg._cache
try:
    _unreadable_scope = API.gated_call(
        "sessions.list", {}, run_id="sess_v672_researcher")
finally:
    SUB.CFG_PATH = _cfg_path
    SUB.load_cfg._cache = _cfg_cache
    if _load_error is _no_load_error:
        if hasattr(SUB.load_cfg, "_load_error"):
            del SUB.load_cfg._load_error
    else:
        SUB.load_cfg._load_error = _load_error
    if _cache_mtime is _no_mtime:
        if hasattr(SUB.load_cfg, "_cache_mtime"):
            del SUB.load_cfg._cache_mtime
    else:
        SUB.load_cfg._cache_mtime = _cache_mtime
check("D7 an unreadable role config blocks instead of using unrestricted defaults",
      _unreadable_scope.get("status") == "blocked"
      and "scope" in str(_unreadable_scope.get("reason", "")).lower(),
      _unreadable_scope)

# ---------------------------------------------------------- E. the spawner --
_orig_run = SUB.api_v02.agent_run_v2


def _stub_run(goal, max_steps=1, model=None, on_event=None, run_id=None, **_k):
    return {"status": "done", "trace": [], "summary": "stub"}


SUB.api_v02.agent_run_v2 = _stub_run
try:
    _parent = API.new_run("restricted parent", "m", 1)
    _parent.role = "researcher"
    _parent.tool_allow = _rs
    _denied_spawn = SUB.spawn("must be refused", parent_run_id=_parent.id,
                              role="coder")
    check("E0 a role without the subagent grant cannot spawn",
          not _denied_spawn.get("subagent_id")
          and "role_scope" in str(_denied_spawn.get("error", "")),
          _denied_spawn)

    _before_v2 = set(SUB._running)
    _v2_action = server.apply_agent_action(
        {"action": "subagent", "goal": "must be refused"}, run_id=_parent.id)
    for _sid in set(SUB._running) - _before_v2:
        SUB.collect(_sid, timeout=2)
    check("E1 the v2 subagent action enforces the parent's tool scope",
          "role_scope:researcher" in str(_v2_action), _v2_action)

    _chat_sess = {"id": "sess_v672_researcher", "messages": [], "tool_cards": []}
    _chat_action = AGENT._apply_chat_subagent(
        _chat_sess, {"action": "subagent", "aim": "must be refused", "role": "coder"},
        lambda *a, **k: None)
    check("E2 the chat subagent action enforces the parent's tool scope",
          "role_scope:researcher" in str(_chat_action), _chat_action)

    _sp = SUB.spawn("b30b1e2cf5d1 researcher probe", role="researcher")
    _state = (SUB._running.get(_sp.get("subagent_id")) or {}).get("state")
    _state and (SUB._running[_sp["subagent_id"]]["done"].wait(2))
    check("E3 spawn stamps the role's scope onto the child run",
          _state is not None and _state.tool_allow == _rs and _state.role == "researcher",
          _state and (_state.role, _state.tool_allow))
    _sp2 = SUB.spawn("b30b1e2cf5d1 coder probe", role="coder",
                     worktree="/tmp/v672-coder-wt")
    _state2 = (SUB._running.get(_sp2.get("subagent_id")) or {}).get("state")
    _state2 and (SUB._running[_sp2["subagent_id"]]["done"].wait(2))
    check("E4 a role without `tools` stays unrestricted",
          _state2 is not None and _state2.tool_allow is None, _state2 and _state2.tool_allow)

    _parent_scope = list(_rs) + ["subagent"]
    SUB.load_cfg._cache = {
        "roles": {"researcher": {"tools": _parent_scope},
                  "coder": {"brief": "unrestricted role"}}}
    _chat_spawn = SUB.spawn("bounded chat child", parent_run_id="sess_v672_researcher",
                            role="coder", session="sess_v672_researcher",
                            worktree="/tmp/v672-coder-wt",
                            depth=SUB.depth_of("sess_v672_researcher") + 1)
    _chat_child = (SUB._running.get(_chat_spawn.get("subagent_id")) or {}).get("state")
    if _chat_spawn.get("subagent_id"):
        SUB.collect(_chat_spawn["subagent_id"], timeout=2)
    check("E5 a registered chat parent's scope bounds an unrestricted child role",
          _chat_child is not None and _chat_child.tool_allow == _parent_scope
          and "fs.write" not in (_chat_child.tool_allow or []),
          _chat_child and _chat_child.tool_allow)
finally:
    SUB.load_cfg._cache = _old_cfg
    SUB.api_v02.agent_run_v2 = _orig_run

# ------------------------------------------- F. in-session subjobs use the same funnel --
_c = SJ.create("sess_v672_sj", "b30b1e2cf5d1 subjobs", [
    {"label": "a", "goal": "look it up", "role": "researcher"},
    {"label": "b", "goal": "write it", "role": "coder"}])
_seen = []


def _spawn_fn(goal, parent_run_id=None, role=None, **_k):
    _seen.append(role)
    return {"subagent_id": "sub_%d" % len(_seen)}


SJ.run("sess_v672_sj", spawn_fn=_spawn_fn,
       collect_fn=lambda sid, timeout=None: {"status": "done", "summary": "ok"})
check("F1 a Session Job hands its subjob role to the SAME spawner",
      set(_seen) == {"researcher", "coder"}, _seen)

# ------------------------------------------------------------ G. the writers --
_cur = {"researcher": {"brief": "old", "tools": ["fs.read"]}}
_merged = SUB.merge_roles(_cur, {"researcher": "new brief"})
check("G1 editing a role's brief keeps its tool scope",
      _merged["researcher"].get("tools") == ["fs.read"]
      and _merged["researcher"].get("brief") == "new brief", _merged)
_merged2 = SUB.merge_roles(_cur, {"coder": "write code"})
check("G2 a new role lands as a plain brief",
      _merged2.get("coder") == "write code", _merged2)

_ui = _read_spa(REPO)
check("G3 the panel renders the brief, not the object",
      "function subRoleBrief(" in _ui and "ta.value = subRoleBrief(" in _ui)
check("G4 the panel states the real scope and preserves it on edit",
      "tools restricted to: " in _ui and "Object.assign({}, cur, { brief: ta.value })" in _ui)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
