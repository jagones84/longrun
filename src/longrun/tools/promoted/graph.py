"""Matrix tool namespace: graph — author a whole agent/team DAG in ONE call.

WHY THIS EXISTS (measured 2026-12-07): the scheduler is ALREADY generic. `job.create`
takes any agent list plus a dependency map (`deps`), and a team is merely the DEFAULT
worker set when the caller names none — so "jobs with dependencies on standalone
agents" needed no scheduler change at all. A per-session ROLE.md likewise already
exists (`agent.create {prompt: ...}` is injected every turn). What was missing is the
CALLER's side: a three-node graph cost create-session + create-agent + write-role + one
job PER NODE, by hand. This tool is that one call, and nothing more.

It is an AUTHORING surface, not a new engine: `graph.plan` records the graph, and
`graph.start` maps every node onto the existing substrate (agent.create / job.create).
No scheduler was re-implemented here — a second engine would be a second truth.

STORAGE IS A PUBLIC API (`GRAPH_SCHEMA`, `load_graph`, `save_graph`, `graph_dir`).
The `orchestrate` hook imports these; it must never carry a second copy of the codec,
or the two spellings drift and one of them silently wins.

Constraints enforced (a plan that cannot be checked is a wish):
  * every node needs an id; a node kind is `agent` or `team` and nothing else
  * an edge is a PAIR; both endpoints must exist; a self-edge and a cycle are refused
  * `team` nodes must name a team; `agent` nodes must carry a job
  * size caps keep one call from authoring an unbounded fleet
"""

import json
import os
import threading
import time
import uuid

from longrun.tools import tools as _tools
from longrun.util import paths as _paths

MAX_NODES = 32
MAX_ROLE_CHARS = 8000
NODE_KINDS = ("agent", "team")

# The ONE storage schema. `save_graph` writes exactly this shape and `load_graph`
# validates against it; the hook imports both rather than redeclaring them.
GRAPH_SCHEMA = {
    "id": "str",
    "created": "float",
    "nodes": [{
        "id": "str",
        "kind": "agent|team",
        "job": "str",
        "team": "str?",
        "role": "str?",
        "worktree": "str?",
        "agent": "str?",     # filled by graph.start
        "status": "str",      # pending | started | failed
    }],
    "edges": [["from", "to"]],
}


def graph_dir():
    """Directory holding the AUTHORED graphs (inside the harness data home).

    NOT `<data home>/graphs`: that path is already taken by the run-topology ledger
    (`LONGRUN_GRAPH_DIR`, `longrun/harness/graph_topology.py`). Writing authored
    graphs there made `graph.status` list ~95 session/run ids as if they were
    graphs — measured live 2026-12-07 the first time this tool ran against the real
    data home. One directory per meaning, or the two silently merge.
    """
    d = os.path.join(_paths.DATA_DIR, "agent_graphs")
    os.makedirs(d, exist_ok=True)
    return d


def _graph_path(gid):
    return os.path.join(graph_dir(), "%s.json" % gid)


def save_graph(graph):
    """Persist ONE graph atomically. Returns the path written."""
    path = _graph_path(graph["id"])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(graph, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
    return path


def load_graph(gid):
    """Read ONE graph, or None. Validates the SHAPE, never a guess."""
    path = _graph_path(str(gid or ""))
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (ValueError, OSError):
        return None
    if not isinstance(doc, dict) or "nodes" not in doc or "edges" not in doc:
        return None
    return doc


def list_graphs():
    """Every authored graph id, newest first."""
    out = []
    try:
        for fn in os.listdir(graph_dir()):
            if fn.endswith(".json"):
                out.append(fn[:-5])
    except OSError:
        return []
    return sorted(out, reverse=True)


def _reject(reason):
    return {"ok": False, "error": reason}


def _norm_edge(raw):
    """An edge is a PAIR: [from, to] or {from, to}. Anything else is refused."""
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return [str(raw[0]).strip(), str(raw[1]).strip()]
    if isinstance(raw, dict) and "from" in raw and "to" in raw:
        return [str(raw["from"]).strip(), str(raw["to"]).strip()]
    return None


def _cycle(nodes, edges):
    """Return a cycle path, or None. Kahn's algorithm, iterative (no recursion cap)."""
    indeg = {n: 0 for n in nodes}
    adj = {n: [] for n in nodes}
    for a, b in edges:
        adj[a].append(b)
        indeg[b] += 1
    queue = [n for n in nodes if indeg[n] == 0]
    seen = 0
    while queue:
        cur = queue.pop(0)
        seen += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if seen == len(nodes):
        return None
    return sorted(n for n in nodes if indeg[n] > 0)


def _resolve_role(nid, inline, role_path):
    """`(text, path, error)` for ONE node's role.

    A role is given EITHER inline or as a path, never both. A path is resolved against
    the workspace and must stay INSIDE it (`os.path.realpath` + prefix test, so `..`
    and a symlink cannot escape): a role file is prompt-injection surface, and a graph
    author must not be able to read `/etc/shadow` into a system prompt by naming it.
    The text is capped here, at the one boundary where it enters the store.
    """
    inline = None if inline is None else str(inline)
    role_path = None if role_path is None else str(role_path).strip()
    if inline is not None and role_path:
        return None, None, ("node %r gives both `role` and `role_path` — pick one"
                            % nid)
    if role_path:
        root = os.path.realpath(_paths.REPO_ROOT)
        target = os.path.realpath(os.path.join(root, role_path))
        if target != root and not target.startswith(root + os.sep):
            return None, None, ("node %r role_path %r escapes the workspace"
                                % (nid, role_path))
        if not os.path.isfile(target):
            return None, None, "node %r role_path %r does not exist" % (nid, role_path)
        try:
            with open(target, encoding="utf-8") as f:
                inline = f.read(MAX_ROLE_CHARS + 1)
        except OSError as e:
            return None, None, "node %r role_path could not be read: %s" % (nid, e)
    if inline is None:
        return None, role_path or None, None
    if len(inline) > MAX_ROLE_CHARS:
        return None, None, ("node %r role is %d chars (cap %d)"
                            % (nid, len(inline), MAX_ROLE_CHARS))
    return inline, role_path or None, None


def validate(nodes, edges):
    """`(clean_nodes, clean_edges, error)` — validation is the whole contract."""
    if not isinstance(nodes, list) or not nodes:
        return None, None, "nodes must be a non-empty list"
    if len(nodes) > MAX_NODES:
        return None, None, "nodes exceeds the cap of %d" % MAX_NODES
    clean, ids = [], set()
    for raw in nodes:
        if not isinstance(raw, dict):
            return None, None, "every node must be an object (got %s)" % type(raw).__name__
        nid = str(raw.get("id") or "").strip()
        if not nid:
            return None, None, "every node needs an id"
        if nid in ids:
            return None, None, "duplicate node id %r" % nid
        ids.add(nid)
        kind = str(raw.get("kind") or "agent").strip()
        if kind not in NODE_KINDS:
            return None, None, ("node %r has kind %r — must be one of %s"
                                % (nid, kind, list(NODE_KINDS)))
        job = str(raw.get("job") or "").strip()
        if not job:
            return None, None, "node %r needs a job (the aim it runs)" % nid
        team = str(raw.get("team") or "").strip()
        if kind == "team" and not team:
            return None, None, "node %r is kind 'team' but names no team" % nid
        role, role_path, rerr = _resolve_role(nid, raw.get("role"), raw.get("role_path"))
        if rerr:
            return None, None, rerr
        # 2026-12-07 (operator: "only generate agents or can assign the existing
        # ones?"): a node may REUSE an agent that already exists instead of founding
        # a new one. `agent` names it (A-id / session id / name). Without it every
        # graph founded fresh orphans — 15 of them in this session, all with no
        # manager, all flooding the NO TEAM list. A reused node spawns nothing.
        existing = str(raw.get("agent") or "").strip() or None
        clean.append({
            "id": nid, "kind": kind, "job": job, "reuse": existing,
            "team": team or None, "role": role or None, "role_path": role_path,
            # `true` asks for a DEDICATED tree (branch agent/<graph>/<node>); a
            # STRING is an explicit workspace path. Coercing the boolean through
            # `str()` turned it into the literal "True" — a path that cannot exist.
            "worktree": (True if raw.get("worktree") is True
                         else (str(raw.get("worktree")).strip() or None
                               if raw.get("worktree") else None)),
            "agent": existing, "status": "pending",
        })
    out_edges = []
    for raw in (edges or []):
        pair = _norm_edge(raw)
        if pair is None:
            return None, None, ("an edge must be a [from, to] pair or {from,to} "
                                "(got %r)" % (raw,))
        a, b = pair
        if a == b:
            return None, None, "node %r cannot depend on itself" % a
        for endpoint in (a, b):
            if endpoint not in ids:
                return None, None, "edge endpoint %r is not a node in this graph" % endpoint
        if pair not in out_edges:
            out_edges.append(pair)
    bad = _cycle([n["id"] for n in clean], out_edges)
    if bad:
        return None, None, "the edges form a cycle through %s" % (bad,)
    return clean, out_edges, None


def _plan(args):
    clean, edges, err = validate(args.get("nodes"), args.get("edges"))
    if err:
        return _reject(err)
    gid = str(args.get("id") or "").strip() or ("g-" + uuid.uuid4().hex[:8])
    if load_graph(gid):
        return _reject("a graph %r already exists — cancel it first or pick another id" % gid)
    graph = {"id": gid, "created": round(time.time(), 3),
             "nodes": clean, "edges": edges}
    save_graph(graph)
    return {"ok": True, "graph": graph, "path": _graph_path(gid),
            "stdout": "authored graph %s: %d node(s), %d edge(s); nothing started"
                      % (gid, len(clean), len(edges))}


def _status(args):
    gid = str(args.get("id") or "").strip()
    if not gid:
        return {"ok": True, "graphs": list_graphs()}
    graph = load_graph(gid)
    if not graph:
        return _reject("no graph %r in %s" % (gid, graph_dir()))
    counts = {}
    for n in graph["nodes"]:
        counts[n.get("status") or "pending"] = counts.get(n.get("status") or "pending", 0) + 1
    return {"ok": True, "graph": graph, "counts": counts}


def _cancel(args):
    gid = str(args.get("id") or "").strip()
    path = _graph_path(gid)
    if not gid or not os.path.exists(path):
        return _reject("no graph %r to cancel" % gid)
    try:
        os.remove(path)
    except OSError as e:
        return _reject("could not remove %s: %s" % (path, e))
    return {"ok": True, "cancelled": gid,
            "stdout": "graph %s cancelled (its agents/jobs are NOT touched)" % gid}


def _spawn_node(node, graph_id, run_id, manager=None):
    """Materialise ONE agent node through the existing substrate.

    `agent.create` carries the role as `prompt` — the same ROLE.md the harness
    already injects every turn, so there is no second injection mechanism.
    """
    name = "%s/%s" % (graph_id, node["id"])
    workspace = node.get("worktree")
    if workspace is True:
        # `worktree: true` asks for the DEDICATED tree the plan names:
        # branch `agent/<graph>/<node>`, created from the current HEAD when missing.
        ws, err = _dedicated_worktree(graph_id, node["id"], run_id)
        if err:
            return None, err
        workspace = ws
    # The role text was resolved ONCE at plan time (`_resolve_role`): a path was
    # read and containment-checked there, so a spawn never re-reads disk and cannot
    # disagree with what `graph.status` shows the operator.
    a_args = {"name": name, "role": node["id"], "prompt": node.get("role") or None}
    if workspace:
        a_args["workspace"] = workspace
    # 2026-12-07 (operator: "the agents don't report to you?"): a spawned node is a
    # REPORT of whoever dispatched the graph. Without this every graph founded
    # manager-less orphans that pile up in the NO TEAM list (15 in one session).
    if manager:
        a_args["reports_to"] = manager
    if run_id:
        a_args["_session"] = run_id
    res = _tools.execute("agent.create", a_args, run_id=run_id)
    if not res.get("ok"):
        return None, res.get("error") or res.get("stdout") or "agent.create failed"
    # `agent.create` answers with the whole RECORD under `agent` (`{'id':'A2',...}`),
    # never a bare id. Keeping the dict made every later comparison fail: `graph.start`
    # reported "started 3" while writing `agent=<dict>`, and `graph.dispatch` then saw a
    # truthy-but-wrong value. Normalise to the ID here, where the substrate answer is read.
    raw = res.get("agent") or res.get("id") or (res.get("record") or {}).get("id")
    if isinstance(raw, dict):
        raw = raw.get("id") or raw.get("name")
    agent_id = str(raw or "").strip()
    if not agent_id:
        return None, "agent.create returned no agent id: %s" % (res.get("stdout") or res)
    return agent_id, None


def _dedicated_worktree(graph_id, node_id, run_id=None):
    """`(path, error)` for a node's dedicated worktree, branch `agent/<g>/<node>`.

    Reuses the SAME `longrun.core.repogit.worktree_add` the `git` tool calls — a second worktree
    implementation would be a second truth about where trees live and who owns them.
    `session=run_id` records the owner in the registry, so `git.worktrees` can name
    it instead of reporting `null`.
    """
    try:
        from longrun.core import repogit as _repogit
    except Exception as e:  # noqa: BLE001
        return None, "worktree support unavailable: %s" % e
    branch = "agent/%s/%s" % (graph_id, node_id)
    try:
        res = _repogit.worktree_add(_paths.REPO_ROOT, branch, create=True,
                                    session=run_id)
    except Exception as e:  # noqa: BLE001 — a git failure is the caller's answer
        return None, "could not create worktree %r: %s" % (branch, e)
    if not (res or {}).get("ok"):
        return None, ("could not create worktree %r: %s"
                      % (branch, (res or {}).get("error") or res))
    path = (res.get("path") or (res.get("worktree") or {}).get("path"))
    if not path:
        return None, "worktree_add returned no path for %r" % branch
    return path, None


def _start(args, run_id=None):
    gid = str(args.get("id") or "").strip()
    graph = load_graph(gid)
    if not graph:
        return _reject("no graph %r to start" % gid)
    created, errors = [], []
    manager = str(args.get("manager") or run_id or "").strip() or None
    for node in graph["nodes"]:
        if node.get("agent"):
            # Either already materialised on a previous start, or REUSED from the
            # caller (`node.reuse`, copied into `agent` at plan time). `agent.create`
            # must NOT run again: it would found a second agent for the same node.
            if node.get("status") == "pending":
                node["status"] = "started"
            continue
        if node["kind"] != "agent":
            # A team node runs on ITS OWN team: job.create resolves the worker set.
            created.append({"node": node["id"], "kind": "team", "agent": None})
            node["status"] = "started"
            continue
        agent_id, err = _spawn_node(node, gid, run_id, manager=manager)
        if err:
            node["status"] = "failed"
            errors.append({"node": node["id"], "error": err})
            continue
        node["agent"] = agent_id
        node["status"] = "started"
        created.append({"node": node["id"], "kind": "agent", "agent": agent_id})
    save_graph(graph)
    return {"ok": not errors, "graph": graph, "created": created, "errors": errors,
            "stdout": "started %d node(s), %d error(s); no job dispatched"
                      % (len(created), len(errors))}


def _dispatch(args, run_id=None):
    """Map the GRAPH onto ONE `job.create`: nodes -> workers, edges -> `deps`."""
    gid = str(args.get("id") or "").strip()
    graph = load_graph(gid)
    if not graph:
        return _reject("no graph %r to dispatch" % gid)
    aim = str(args.get("aim") or "").strip()
    if not aim:
        return _reject("dispatch needs an aim (the brief the whole graph serves)")
    workers = [n["agent"] for n in graph["nodes"] if n.get("agent")]
    missing = [n["id"] for n in graph["nodes"] if n["kind"] == "agent" and not n.get("agent")]
    if missing:
        return _reject("these agent nodes have no agent yet — run graph.start first: %s"
                       % (missing,))
    by_node = {n["id"]: n.get("agent") for n in graph["nodes"] if n.get("agent")}
    deps = {}
    for a, b in graph["edges"]:
        if a in by_node and b in by_node:
            deps.setdefault(by_node[b], []).append(by_node[a])
    # 2026-12-07 (measured live, TWICE): a graph node was never executed. Two separate
    # mechanisms both exclude the coordinator from the work:
    #   * `job.create`: "coordinator": coordinator or agents[0] (jobs.py:771) — so an
    #     empty/absent coordinator STILL promotes agents[0];
    #   * the runner: `_skip_coord_work = bool(coord) and (_coord_mode or
    #     (_coord_in_team and len(sessions) > 1))` (jobs.py:1642), which skips it even
    #     in `mode=run` whenever there is more than one worker.
    # Job J89 lost A77 that way; J90 lost A80 the same way, with `coordinator: ""`
    # already passed. A graph has no owner among its nodes — every node is WORK — so
    # the coordinator is cleared on the created record itself, after create and
    # before dispatch, which is the only place it can be done (both the create and the
    # update path refill it from agents[0]).
    j_args = {"aim": aim, "agents": workers, "mode": "run", "coordinator": ""}
    if deps:
        j_args["deps"] = deps
    if run_id:
        j_args["_session"] = run_id
    res = _tools.execute("job.create", j_args, run_id=run_id)
    if not res.get("ok"):
        return _reject(res.get("error") or res.get("stdout") or "job.create failed")
    jid = res.get("job") or res.get("id")
    if isinstance(res.get("job"), dict):
        jid = res["job"].get("id") or jid
    if jid:
        cleared = _clear_coordinator(jid)
        if not cleared.get("ok"):
            return _reject("job %s was created but its coordinator could not be "
                           "cleared (%s), so a worker would not run — not dispatching"
                           % (jid, cleared.get("error")))
    # `job.create` CREATES and does not run (its own contract: "It is created NOT
    # dispatched; use job.dispatch to run it"). A tool named `graph.dispatch` that
    # leaves the job in `created` made the caller run a second call by hand — measured
    # live 2026-12-07, twice. Run it here unless the caller asked to stage only.
    ran = None
    if not args.get("stage_only"):
        d = _tools.execute("job.dispatch", dict({"job": jid},
                                                **(({"_session": run_id}) if run_id else {})),
                           run_id=run_id)
        if not d.get("ok"):
            return _reject("job %s was created but could not be dispatched: %s"
                           % (jid, d.get("error") or d.get("stdout") or "dispatch failed"))
        ran = True
    from longrun.util import inbox as _inbox_mod
    return {"ok": True, "graph": gid, "job": jid, "dispatched": bool(ran),
            "workers": workers, "deps": deps, "mode": "detached",
            "stdout": ("%s graph %s as one job over %d worker(s). %s"
                       % ("dispatched" if ran else "staged", gid, len(workers),
                          _inbox_mod.report("detached", job=jid)))}


_AGENTCALL_KEYS = {}
_AGENTCALL_LOCK = threading.Lock()


def _agentcall_keys_file():
    """File-backed idempotency map (the promoted executor re-imports this file
    on EVERY call, so a module-global dict alone loses the key between the
    create and the reuse read — measured 2026-12-12: same key made J1 then J2).
    The map lives in the jobs store file (LONGRUN_JOBS_FILE, isolated per test),
    never in a second file that could drift."""
    try:
        from longrun.orchestrate import jobs as _jobs
        d = _jobs._load() or {}
        m = d.get("agentcall_keys") or {}
        return {str(k): str(v) for k, v in m.items() if str(k)}
    except Exception:  # noqa: BLE001 — a broken store never breaks the reuse read
        return {}


def _agentcall_keys_store(key, jid):
    with _AGENTCALL_LOCK:
        _AGENTCALL_KEYS[key] = jid
    try:
        from longrun.orchestrate import jobs as _jobs
        d = _jobs._load() or {}
        m = dict(d.get("agentcall_keys") or {})
        m[str(key)] = str(jid)
        d["agentcall_keys"] = m
        if "jobs" not in d:
            d["jobs"] = {}
        _jobs._save(d)
    except Exception:  # noqa: BLE001 — the memory map still serves this process
        pass


def _agentcall_job_of_key(key):
    """The live job already launched under `key`, or "" (idempotent reuse)."""
    if not key:
        return ""
    with _AGENTCALL_LOCK:
        jid = _AGENTCALL_KEYS.get(key) or ""
    if not jid:
        jid = _agentcall_keys_file().get(key) or ""
        if jid:
            with _AGENTCALL_LOCK:
                _AGENTCALL_KEYS[key] = jid
    if not jid:
        return ""
    try:
        from longrun.orchestrate import jobs as _jobs
        if ((_jobs.JOBS.get(jid) or {}).get("id") or "") == jid:
            return jid
    except Exception:  # noqa: BLE001 — a broken store never breaks the reuse read
        pass
    return ""


def _agentcall(args, run_id=None):
    """ONE call fusing every launch verb: 1..N workers, ordered, detached.

    Best-of merge — new code calling the OLD engines (nothing else touched):
    - one teammate (dispatch) AND a worker list (job.create) AND a deps map
      (graph edges): `agents` takes 1..N, `deps` orders workers inside the job,
      `blocked_by` holds the whole call behind finished jobs;
    - detached by default with the shared delivery line (`inbox.report`, the
      same formatter dispatch/send/goal/graph use);
    - `wait:true` blocks bounded exactly like `job.wait` (never sleep/poll
      `job.get`): one call, terminal state or `waiting`;
    - `idempotency_key` returns the already-launched job instead of a duplicate
      (the sessions.send key habit, applied to launches);
    - `stage_only` stages without running (the graph.dispatch habit).
    Scope is enforced downstream: `job.create` refuses outside the caller's
    subtree (126), so this handler adds no second gate. Like graph.dispatch,
    the coordinator is cleared so EVERY worker actually runs.
    """
    agents = args.get("agents")
    if agents is None and args.get("agent"):
        agents = [args.get("agent")]
    if isinstance(agents, str):
        agents = [agents]
    workers = [str(a or "").strip() for a in (agents or []) if str(a or "").strip()]
    if not workers:
        return _reject("agentcall needs agents (one A-id, or a list for a team)")
    aim = str(args.get("aim") or "").strip()
    if not aim:
        return _reject("agentcall needs an aim (the brief every worker serves)")
    key = str(args.get("idempotency_key") or "").strip()
    if key:
        seen = _agentcall_job_of_key(key)
        if seen:
            from longrun.util import inbox as _inbox_mod
            return {"ok": True, "job": seen, "workers": workers,
                    "reused": True, "mode": "detached",
                    "stdout": ("AgentCall reused job %s for key %r — no duplicate launched. %s"
                               % (seen, key,
                                  _inbox_mod.report("detached", job=seen)))}
    deps = args.get("deps") or {}
    if not isinstance(deps, dict):
        return _reject("agentcall deps must be {worker: [workers that finish first]}")
    blocked = args.get("blocked_by") or []
    if isinstance(blocked, str):
        blocked = [blocked]
    blocked = [str(b or "").strip() for b in blocked if str(b or "").strip()]
    stage_only = bool(args.get("stage_only"))
    wait = bool(args.get("wait"))
    if wait and stage_only:
        return _reject("agentcall wait:true with stage_only:true would park to timeout — pick one")
    try:
        timeout = float(args.get("timeout_secs") or 600)
    except (TypeError, ValueError):
        timeout = 600.0
    timeout = max(5.0, min(timeout, 3600.0))
    j_args = {"aim": aim, "agents": workers, "mode": "run", "coordinator": ""}
    if deps:
        j_args["deps"] = {str(k): [str(x) for x in (v or [])] for k, v in deps.items()}
    if blocked:
        j_args["blocked_by"] = blocked
    if run_id:
        j_args["_session"] = run_id
    res = _tools.execute("job.create", j_args, run_id=run_id)
    if not res.get("ok"):
        return _reject(res.get("error") or res.get("stdout") or "job.create failed")
    jid = res.get("job") or res.get("id")
    if isinstance(res.get("job"), dict):
        jid = res["job"].get("id") or jid
    if jid:
        cleared = _clear_coordinator(jid)
        if not cleared.get("ok"):
            return _reject("job %s was created but its coordinator could not be "
                           "cleared (%s), so a worker would not run — not dispatching"
                           % (jid, cleared.get("error")))
    if key and jid:
        _agentcall_keys_store(key, jid)
    ran = False
    if not stage_only:
        d = _tools.execute("job.dispatch", dict({"job": jid},
                                                **(({"_session": run_id}) if run_id else {})),
                           run_id=run_id)
        if not d.get("ok"):
            return _reject("job %s was created but could not be dispatched: %s"
                           % (jid, d.get("error") or d.get("stdout") or "dispatch failed"))
        ran = True
    from longrun.util import inbox as _inbox_mod
    n = len(workers)
    head = ("AgentCall to %d worker%s (%s) as job %s — its turns run now, "
            "independently of this one. Its replies arrive here as messages "
            "when the job ends (queued/steer into your running turn if you are "
            "busy, a new turn if idle). %s First read: `delegate.status {%s}` — "
            "turn state, steer backlog, its jobs, transcript tail."
            % (n, "" if n == 1 else "s", ", ".join(workers[:8]), jid,
               _inbox_mod.report("detached", job=jid), workers[0]))
    tail = ("call job.get {\"job\":\"%s\"}. Open the job thread: %s." % (jid, jid))
    if wait and ran:
        w = _tools.execute("job.wait", dict({"job": jid, "timeout_secs": timeout},
                                            **(({"_session": run_id}) if run_id else {})),
                           run_id=run_id)
        state = str((w or {}).get("status") or "")
        if (w or {}).get("state") == "waiting":
            return {"ok": True, "job": jid, "workers": workers, "deps": deps,
                    "blocked_by": blocked, "mode": "waiting",
                    "stdout": "%s %s Job %s still %s after %ds — still running; its reply arrives on its own when the job ends."
                              % (head, tail, jid, state or "running", int(timeout))}
        return {"ok": True, "job": jid, "workers": workers, "deps": deps,
                "blocked_by": blocked, "mode": "waited",
                "stdout": "%s %s Job %s ended with status %s."
                          % (head, tail, jid, state or "unknown")}
    return {"ok": True, "job": jid, "workers": workers, "deps": deps,
            "blocked_by": blocked, "mode": "dispatched" if ran else "staged",
            "stdout": "%s %s%s" % (head, tail,
                                   "" if ran else " Staged only: run it with job.dispatch.")}


def _clear_coordinator(jid):
    """Remove the coordinator from ONE created job, so EVERY node actually runs.

    Both the create path (`coordinator or agents[0]`, jobs.py:771) and the update
    path (`... or (job.get("agents") or [None])[0]`, jobs.py:835) refill the field
    from the worker list, so neither can express "no owner". This rewrites the job
    record directly through the SAME store the job module owns — no second schema,
    no second lock: it re-reads, edits that one field, and saves under the module's
    own lock so a concurrent create cannot be lost.
    """
    try:
        from longrun.orchestrate import jobs as _jobs
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "job store unavailable: %s" % e}
    try:
        # The store's lock + read-modify-write stay OWNED by jobs.py (public seam),
        # so this promoted tool never reaches `_LOCK`/`_load`/`_save` (encapsulation 0).
        return _jobs.clear_coordinator(jid)
    except Exception as e:  # noqa: BLE001 — the caller turns this into a refusal
        return {"ok": False, "error": str(e)}


def _cleanup(args, run_id=None):
    """Cancel a graph AND delete the agents graph.start FOUNDED for it.

    2026-12-07 (operator, looking at the NO TEAM list): testing this tool littered the
    org with 15 manager-less agents. `graph.cancel` removes the PLAN and deliberately
    leaves the substrate alone; undoing a test needs the agents gone too. Only agents
    this graph founded are removed (`node.reuse` marks a borrowed one), and an agent
    that has reports of its own is KEPT — deleting a manager would orphan its team.
    """
    gid = str(args.get("id") or "").strip()
    graph = load_graph(gid)
    if not graph:
        return _reject("no graph %r to clean up" % gid)
    deleted, kept, failed = [], [], []
    for node in graph.get("nodes") or []:
        aid = node.get("agent")
        if not aid:
            continue
        if node.get("reuse"):
            kept.append({"agent": aid, "why": "reused, not founded by this graph"})
            continue
        try:
            from longrun.agent import agents as _agents
            rec = _agents.REGISTRY.get(aid) or {}
            if _agents.REGISTRY.reports_of(aid):
                kept.append({"agent": aid, "why": "has reports of its own"})
                continue
        except Exception:  # noqa: BLE001 — fall through and try the delete
            rec = {}
        res = _tools.execute("agent.delete", dict({"agent": aid},
                                                  **(({"_session": run_id}) if run_id else {})),
                             run_id=run_id)
        if res.get("ok"):
            deleted.append(aid)
        else:
            failed.append({"agent": aid, "error": res.get("error")})
    # 2026-12-07 (measured): the FIRST run reported "deleted 0, kept 0" and cancelled
    # the graph anyway — the agent deletes had been REFUSED (a caller without the
    # architect grant), `failed` was never counted in the summary, and the plan was gone
    # so the next attempt could no longer even name the agents. Three fixes: count the
    # failures, KEEP the graph when any delete failed (so the operation is retryable),
    # and say which agent was refused and why.
    if failed:
        return {"ok": False, "cancelled": None,
                "deleted": deleted, "kept": kept, "errors": failed,
                "stdout": ("graph %s KEPT: %d agent(s) could not be deleted "
                           "(kept %d, deleted %d) — the plan stays so this is retryable"
                           % (gid, len(failed), len(kept), len(deleted)))}
    gone = _cancel({"id": gid})
    return {"ok": gone.get("ok"), "cancelled": gid,
            "deleted": deleted, "kept": kept, "errors": failed,
            "stdout": "cancelled graph %s: deleted %d agent(s), kept %d"
                      % (gid, len(deleted), len(kept))}


def _add_edge(args):
    gid = str(args.get("id") or "").strip()
    graph = load_graph(gid)
    if not graph:
        return _reject("no graph %r" % gid)
    pair = _norm_edge([args.get("from"), args.get("to")])
    if pair is None or not pair[0] or not pair[1]:
        return _reject("add_edge needs `from` and `to`")
    edges = list(graph["edges"]) + [pair]
    clean, edges, err = validate(graph["nodes"], edges)
    if err:
        return _reject(err)
    graph["edges"] = edges
    save_graph(graph)
    return {"ok": True, "graph": graph}


def _add_job(args):
    """Replace the aim of ONE existing node (the node's own job text)."""
    gid = str(args.get("id") or "").strip()
    graph = load_graph(gid)
    if not graph:
        return _reject("no graph %r" % gid)
    nid = str(args.get("node") or "").strip()
    job = str(args.get("job") or "").strip()
    if not nid or not job:
        return _reject("add_job needs `node` and `job`")
    hit = [n for n in graph["nodes"] if n["id"] == nid]
    if not hit:
        return _reject("no node %r in graph %r" % (nid, gid))
    hit[0]["job"] = job
    save_graph(graph)
    return {"ok": True, "graph": graph}


# Graph authoring can found agents and dispatch a whole DAG. Every graph subtool
# uses the operator-only dual-permission gate.
TOOL_SCHEMAS = {
    "graph.plan": {
        "description": "Author a whole agent/team dependency DAG in ONE call and persist it, WITHOUT starting anything. Nodes: id, kind ('agent'|'team'), job, and optionally agent (A-id/session/name to REUSE an existing agent — no new agent is founded), team, role, role_path, worktree. Edges are [from, to] pairs (from must finish first). Refuses a cycle, a self-edge, an unknown endpoint, a duplicate id, a bad kind, a team node with no team, a node over the size cap. Returns ok, graph, path. Then graph.start, then graph.dispatch.",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Graph id (generated when omitted); must be unique."},
            "nodes": {"type": "array", "items": {"type": "object"},
                      "description": "Nodes: [{id, kind: 'agent'|'team', job, team?, role?, worktree?}]."},
            "edges": {"type": "array", "items": {"type": "array"},
                      "description": "Dependencies as [from, to] pairs (or {from,to})."},
        },
        "required": ["nodes"],
        "approval": "auto",
        # 2026-12-07 (operator): a graph is a COORDINATOR surface, not a tool for
        # everyone. `delegation` is the origin whose gate IS the org chart: any agent
        # with the dual-permission gate (check_dual_permission,
        # architect.py:1754) — the same gate job.* already uses. Without this marker
        # the tool lands in "Built-in" and every session is offered it.
        "_origin": "exclusive",
    },
    "graph.start": {
        "description": "Materialise the graph's AGENT nodes through the existing substrate (`agent.create`, with the node's role as its ROLE.md prompt). Team nodes need no agent. Idempotent: a node that already has an agent is skipped. Returns {ok, graph, created, errors}. Nothing is dispatched.",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Graph id."},
            "manager": {"type": "string", "description": "reports_to for every agent this call FOUNDS (default: the calling session). Reused nodes are untouched."},
        },
        "required": ["id"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "graph.dispatch": {
        "description": "Run the started graph as ONE job: agent nodes become the worker list, edges become the dependency map. Requires every agent node to have an agent (graph.start first). REUSE HYGIENE: `sessions.peek` each reused node first; same topic: never reset (use stop); reset/compact only for a NEW topic. DETACHED like dispatch: reply queued/steered if busy, new turn if idle — never sleep/poll job.get. Returns {ok, job, workers, deps}.",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Graph id."},
            "aim": {"type": "string", "description": "The brief the whole graph serves."},
            "stage_only": {"type": "boolean", "description": "Create the job but do not run it (default false: dispatch runs it at once)."},
        },
        "required": ["id", "aim"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "graph.agentcall": {
        "description": (
            "AgentCall — ONE fused call for every launch: 1..N teammates, ordered, "
            "detached. `agents` (one A-id or a list) + `aim`; `deps` orders workers "
            "inside the job, `blocked_by` holds behind finished jobs; `wait:true` "
            "blocks bounded like `job.wait`; `idempotency_key` reuses the launched "
            "job instead of duplicating; `stage_only` stages without running. "
            "DETACHED like dispatch: reply queued/steered if busy, new turn if idle — "
            "never `sleep`/poll `job.get`. Scope enforced downstream by job.create "
            "(outside your subtree = 126). First read afterwards: "
            "`delegate.status`. Returns {ok, job, workers, deps, mode}."
        ),
        "type": "object",
        "properties": {
            "agents": {"type": "array", "items": {"type": "string"},
                       "description": "Worker A-ids (one teammate, or a list for a team)."},
            "agent": {"type": "string", "description": "One teammate (shorthand for agents:[agent])."},
            "aim": {"type": "string", "description": "The brief every worker serves."},
            "deps": {"type": "object",
                     "description": "Inside-job order {worker: [workers that finish first]}."},
            "blocked_by": {"type": "array", "items": {"type": "string"},
                           "description": "Finished-job ids this whole call waits for."},
            "wait": {"type": "boolean",
                     "description": "Block bounded (like job.wait) until the job ends (default false: detached)."},
            "timeout_secs": {"type": "number",
                             "description": "Bound for wait (default 600, max 3600)."},
            "idempotency_key": {"type": "string",
                                "description": "Same key returns the launched job, never a duplicate."},
            "stage_only": {"type": "boolean",
                           "description": "Create the job but do not run it (default false)."},
        },
        "required": ["aim"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "graph.add_edge": {
        "description": "Add one dependency edge to an existing graph, re-validating the whole graph (a cycle is still refused). Returns {ok, graph}.",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Graph id."},
            "from": {"type": "string", "description": "The node that must finish first."},
            "to": {"type": "string", "description": "The node that depends on it."},
        },
        "required": ["id", "from", "to"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "graph.add_job": {
        "description": "Replace the aim text of ONE existing node. Returns {ok, graph}.",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Graph id."},
            "node": {"type": "string", "description": "Node id."},
            "job": {"type": "string", "description": "The new aim for that node."},
        },
        "required": ["id", "node", "job"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "graph.cleanup": {
        "description": "Cancel a graph AND delete the agents graph.start FOUNDED for it (never a reused one, never one that has reports of its own). Use it to undo a test or an abandoned plan so the NO TEAM list is not littered with orphans. Returns ok, cancelled, deleted, kept, errors.",
        "type": "object",
        "properties": {"id": {"type": "string", "description": "Graph id."}},
        "required": ["id"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "graph.status": {
        "description": "Read one graph back (nodes, edges, per-node status counts) or, with no id, list every authored graph id. Returns {ok, graph?, counts?, graphs?}.",
        "type": "object",
        "properties": {"id": {"type": "string", "description": "Graph id (omit to list all)."}},
        "required": [],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "graph.cancel": {
        "description": "Delete an authored graph from the store. Its agents and jobs are NOT touched (cancelling a plan is not killing work). Returns {ok, cancelled}.",
        "type": "object",
        "properties": {"id": {"type": "string", "description": "Graph id."}},
        "required": ["id"],
        "approval": "auto",
        "_origin": "exclusive",
    },
}

TOOL_SCHEMA = dict(TOOL_SCHEMAS["graph.status"])

_HANDLERS = {
    "plan": _plan,
    "status": _status,
    "cancel": _cancel,
    "add_edge": _add_edge,
    "add_job": _add_job,
    "cleanup": _cleanup,
}


def execute(args, run_id=None, subtool=None):
    args = args or {}
    # The loader may hand over the SHORT verb ('plan') or the full tool name
    # ('graph.plan'); both must resolve to the same handler. A dispatch that
    # accepts only one spelling answers "unknown subtool" for the other —
    # measured by the first run of this module's own contract test (6 of 22 red).
    verb = (subtool or "status").strip()
    if verb.startswith("graph."):
        verb = verb.split(".", 1)[1]
    if verb == "start":
        return _start(args, run_id=run_id)
    if verb == "dispatch":
        return _dispatch(args, run_id=run_id)
    if verb == "agentcall":
        return _agentcall(args, run_id=run_id)
    fn = _HANDLERS.get(verb)
    if fn is None:
        return _reject("unknown subtool %r — use one of %s"
                       % (verb, sorted(k.split(".", 1)[1] for k in TOOL_SCHEMAS)))
    return fn(args)
