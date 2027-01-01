"""AgentCall namespace — the ONE delegation family, one row in every table.

WHY THIS EXISTS: delegation grew four launch spellings, three read spellings and
two wait spellings over one engine, and every comparison table had to list
namespaces that each cover only part of the lifecycle. This namespace covers it
ALL — launch, steer, read, wait, stop — with ONE addressing rule (every verb
takes `agent`: an A-id, a name or a session id).

OWNERSHIP (2026-12-12, evo/agentcall-own): this module OWNS the launch engine.
`_launch` calls the delegation engine's gated entry (`architect.execute` for
`job.create`/`job.dispatch`/`job.wait` — the SAME gate and the SAME handlers
the `job.*` tools use, never a second copy of the scope rule) plus the shared
libraries (`jobs.clear_coordinator`, `util.inbox.report`). It forwards to NO
other tool: `grep '_tools.execute("job\\.'` must find nothing here. The only
module allowed to call another tool is `graph` (the integrator); every other
namespace owns its engine and shares only libraries and the engine entry.
`_read` and the `job` branch of `_wait` are owned the same way
(`delegate.status` / `job.wait` through `architect.execute`).
`_steer`, `_stop` and the `message_id` branch of `_wait` are owned through
the shared delivery library (`util.delivery`: send / wait_on / abort —
the SAME engine the message-box and `sessions.*` use, with delegation
addressing and the delegation scope instead of the peer-message rule).
This module calls NO other tool: `grep '_tools.execute' src/longrun/tools/promoted/agentcall.py`
must print nothing. The only module allowed to call another tool is
`graph` (the integrator).
"""

import threading
import time


def _peer_wait_event(phase, caller, job, workers, timeout=None, state=None,
                     t0=None, what="job"):
    """Durable, VISIBLE peer-wait state for the caller's session (2027-01-01).

    Mandate Case 3: a session blocked on a worker and a DEAD session looked
    identical on the operator's surface — the operator could not tell "waiting for
    A44 since 18:44" from "stopped". This publishes the wait as a harness notice on
    the CALLER's session (`harness.inject`, so the chat renders it live and it is
    persisted for a reload), naming the workers, the job, since when and the
    outcome. Purely observational: it never changes the call.

    EVERY blocking wait goes through here: `launch wait:true`, and BOTH branches of
    `agentcall.wait` (a terminal job AND a peer reply — a session waiting on a reply
    is just as blocked, so `what` names which of the two is being awaited).
    """
    try:
        # ONE subject phrase, built once: with a known worker it leads with WHO
        # ("A44 (job J9.1)"), otherwise with WHAT is awaited ("job J9.1"). The label
        # is never repeated — the first shipped wording read "J9.1 job (job J9.1)".
        who = ", ".join([str(w) for w in (workers or [])][:8])
        subj = ("%s (%s %s)" % (who, what, job or "?")) if who \
            else ("%s %s" % (what, job or "?"))
        if phase == "start":
            text = ("waiting for %s since %s — up to %.0fs. The peer runs "
                    "independently; this session stays blocked on it."
                    % (subj, time.strftime("%H:%M:%S"), float(timeout or 0)))
            kind = "peer-wait"
        else:
            waited = max(0.0, time.time() - float(t0 or time.time()))
            text = ("%s settled after %.0fs — state: %s."
                    % (subj, waited, state or "unknown"))
            kind = "peer-wait-end"
        from longrun.core.events import publish
        publish("harness.inject", session=str(caller or ""), inject_kind=kind,
                text="[harness] " + text, role="user")
        try:
            from longrun.core import server
            from longrun.memory.stores import persist_inject
            _sess = server.load_session(str(caller or ""))
            if _sess:
                persist_inject(_sess, kind, "[harness] " + text)
        except Exception:  # noqa: BLE001 — a record must never break a call
            pass
    except Exception:  # noqa: BLE001 — observability must never break a call
        pass


def _reject(reason):
    return {"ok": False, "error": reason}


#: Peer-call DEPTH cap (operator, 2026-12-16). agentcall is open to every
#: session, so the one NEW guardrail is recursion: a caller already sitting
#: this deep in a peer-call chain may not launch another link. Aligned with
#: the handoff-depth check (<=3 agent-to-agent handoffs). The other limits
#: predate the opening and are unchanged: per-agent daily budget (a spent
#: agent runs no turn), bounded waits (<=3600s), idempotency keys.
MAX_PEER_DEPTH = 3


def _peer_depth(run_id):
    """How deep `run_id`'s agent already sits in a peer-call chain (0 = free).

    Follows RUNNING jobs: caller is a worker -> that job's `assigned_by`
    agent -> that agent is a worker of another running job -> ... The walk
    is capped and cycle-safe; any unreadable store reads as 0 (the budget
    and wait bounds still apply — depth is an addition, not the only wall).
    """
    try:
        from longrun.agent import agents as _agents_mod
        from longrun.orchestrate import jobs as _jobs_mod
        me = _agents_mod.REGISTRY.resolve(str(run_id or "")) or {}
        aid = str(me.get("id") or "")
        jobs = _jobs_mod.JOBS.list().get("jobs") or []
        depth = 0
        seen = set()
        while aid and aid not in seen and depth <= 8:
            seen.add(aid)
            nxt = ""
            for j in jobs:
                if str(j.get("status") or "") not in ("running", "retrying"):
                    continue
                if aid in [str(a) for a in (j.get("agents") or [])]:
                    nxt = str(j.get("assigned_by") or "")
                    break
            if not nxt or nxt == aid:
                break
            depth += 1
            aid = nxt
        return depth
    except Exception:  # noqa: BLE001 — an unreadable chain must not crash a call
        return 0


_AGENTCALL_KEYS: dict = {}
_AGENTCALL_LOCK = threading.Lock()


def _agentcall_keys_file():
    """File-backed idempotency map (the promoted executor re-imports this file
    on EVERY call, so a module-global dict alone loses the key between the
    create and the reuse read — measured 2026-12-12: same key made J1 then J2).
    The map lives in the jobs store file (LONGRUN_JOBS_FILE, isolated per test),
    never in a second file that could drift; the store's PUBLIC seam owns the
    lock and the read (`jobs.kv_section`)."""
    try:
        from longrun.orchestrate import jobs as _jobs
        return _jobs.kv_section("agentcall_keys")
    except Exception:  # noqa: BLE001 — a broken store never breaks the reuse read
        return {}


def _agentcall_keys_store(key, jid):
    with _AGENTCALL_LOCK:
        _AGENTCALL_KEYS[key] = jid
    try:
        from longrun.orchestrate import jobs as _jobs
        _jobs.kv_put("agentcall_keys", key, jid)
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


def _clear_coordinator(jid):
    """Remove the coordinator from ONE created job, so EVERY worker actually runs.

    Both the create path and the update path refill the field from the worker
    list, so neither can express "no owner". This rewrites the job record
    directly through the SAME store the job module owns — no second schema,
    no second lock.
    """
    try:
        from longrun.orchestrate import jobs as _jobs
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "job store unavailable: %s" % e}
    try:
        return _jobs.clear_coordinator(jid)
    except Exception as e:  # noqa: BLE001 — the caller turns this into a refusal
        return {"ok": False, "error": str(e)}


def _launch(args, run_id=None):
    """1..N workers, ordered, detached — the OWNED launch engine.

    One teammate (the old `dispatch` shape) AND a worker list (the old
    `job.create` shape) AND a deps map (the old graph-edge shape): `agents`
    takes 1..N, `deps` orders workers inside the job, `blocked_by` holds the
    whole call behind finished jobs (a blocked job refuses dispatch until its
    blockers are done — dependencies are between JOBS, never between agents).
    Detached by default with the shared delivery line (`inbox.report`, the
    same formatter every delegation verb uses). `wait:true` blocks bounded
    exactly like `job.wait` (never sleep/poll `job.get`). `idempotency_key`
    returns the already-launched job instead of a duplicate.
    `stage_only` stages without running.

    Scope is enforced by the SAME gate `job.create` uses
    (`architect.execute` runs it): outside your subtree = 126.
    """
    from longrun.agent import architect as _arch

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
    if _peer_depth(run_id) >= MAX_PEER_DEPTH:
        return _reject("agentcall depth cap: this session already sits %d "
                       "peer-call link(s) deep (max %d) — finish this link "
                       "instead of launching another chain"
                       % (_peer_depth(run_id), MAX_PEER_DEPTH))
    import re as _re
    if _re.match(r"^(?:\.{2,}|…|<\s*[^>\n]{0,80}\s*>)$", aim):
        return _reject("aim is a placeholder (%r), not a subtask — send the real "
                       "instruction text" % aim)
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
    for _dk, _dv in deps.items():
        if isinstance(_dv, str) or not isinstance(_dv, (list, tuple)):
            return _reject("agentcall deps values must be lists of worker ids "
                           "({%r: [...]}), not a bare string" % (str(_dk),))
        for _x in _dv:
            if not isinstance(_x, str) or not _x.strip():
                return _reject("agentcall deps values must be lists of non-empty "
                               "worker ids ({%r: [...]})" % (str(_dk),))
        if str(_dk) in [str(_x).strip() for _x in _dv]:
            return _reject("agentcall deps must not list a worker as its own "
                           "dependency (%r)" % (str(_dk),))
    blocked = args.get("blocked_by") or []
    if isinstance(blocked, str):
        blocked = [blocked]
    blocked = [str(b or "").strip() for b in blocked if str(b or "").strip()]
    stage_only = bool(args.get("stage_only"))
    wait = bool(args.get("wait"))
    if wait and stage_only:
        return _reject("agentcall wait:true with stage_only:true would park to timeout — pick one")
    # J67.1 reuse-hygiene gate: a reuse of an EXISTING teammate session is
    # inspected before job.create (fail-closed dict, never an exception).
    # The registry resolve happens OUTSIDE the gate's try: an unresolvable
    # worker is NOT a stale session, and the scope gate below owns that answer.
    from longrun.agent import reuse_hygiene as _rh
    from longrun.agent import agents as _agents_mod2
    for _w in workers:
        try:
            _rec = _agents_mod2.REGISTRY.resolve(_w)
        except Exception:  # noqa: BLE001 — an unreadable roster is not a gate verdict
            _rec = None
        _sid = str((_rec or {}).get("session") or "") if isinstance(_rec, dict) else ""
        if not _sid:
            continue
        _verdict = _rh.check_reuse(_sid, aim, reuse=args.get("reuse"))
        if not _verdict.get("ok"):
            return {"ok": False, "error": _verdict.get("error"),
                    "code": _verdict.get("code") or "reuse_hygiene_reset_required"}
    try:
        timeout = float(args.get("timeout_secs") or 600)
    except (TypeError, ValueError):
        timeout = 600.0
    timeout = max(5.0, min(timeout, 3600.0))
    j_args = {"aim": aim, "agents": workers, "mode": "run", "coordinator": "",
              "_peer_call": True}
    if deps:
        j_args["deps"] = {str(k): [str(x) for x in (v or [])] for k, v in deps.items()}
    if blocked:
        j_args["blocked_by"] = blocked
    try:
        from longrun.agent import agents as _agents_mod
        _me = (_agents_mod.REGISTRY.get(str(run_id or "")) or {})
        _by = str(_me.get("id") or "").strip()
        if _by:
            j_args["assigned_by"] = _by
    except Exception:  # noqa: BLE001 — assigned_by is metadata; job.create below is the outcome
        pass
    res = _arch.execute("job.create", j_args, run_id=run_id)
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
        d = _arch.execute("job.dispatch", {"job": jid, "_peer_call": True},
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
        # 2027-01-01 (mandate Case 3): while this call blocks, the CALLER's chat
        # must say so — "waiting for <worker> (job <j>) since HH:MM:SS" — and must
        # say how it ended. Without it, a session waiting on a live worker was
        # indistinguishable from a dead one.
        _pw_t0 = time.time()
        _peer_wait_event("start", run_id, jid, workers, timeout=timeout)
        try:
            w = _arch.execute("job.wait", {"job": jid, "timeout_secs": timeout,
                                           "_peer_call": True},
                              run_id=run_id)
        except Exception:
            _peer_wait_event("end", run_id, jid, workers, state="error", t0=_pw_t0)
            raise
        _peer_wait_event("end", run_id, jid, workers, t0=_pw_t0,
                         state=str((w or {}).get("status") or (w or {}).get("state") or ""))
        state = str((w or {}).get("status") or "")
        if (w or {}).get("state") == "waiting":
            return {"ok": True, "job": jid, "workers": workers, "deps": deps,
                    "blocked_by": blocked, "mode": "waiting",
                    "stdout": "%s %s Job %s still %s after %ds — still running; its reply arrives on its own when the job ends."
                              % (head, tail, jid, state or "running", int(timeout))}
        # J161.1: the waited result travels back in stdout — a caller
        # that blocked on wait:true must receive the workers' output in
        # this same turn, not only the terminal status.
        _wres = str((w or {}).get("result") or "")
        return {"ok": True, "job": jid, "workers": workers, "deps": deps,
                "blocked_by": blocked, "mode": "waited",
                "result": _wres,
                "stdout": "%s %s Job %s ended with status %s.%s"
                          % (head, tail, jid, state or "unknown",
                             ("\n" + _wres) if _wres else "")}
    return {"ok": True, "job": jid, "workers": workers, "deps": deps,
            "blocked_by": blocked, "mode": "dispatched" if ran else "staged",
            "stdout": "%s %s%s" % (head, tail,
                                   "" if ran else " Staged only: run it with job.dispatch.")}


def _resolve_delegate(agent, run_id=None):
    """`(session_id, agent_id) or (None, error)` for a delegate.

    ONE addressing rule for the whole family: an A-id, a name or a session
    id resolve through the SAME resolver `delegate.status` uses, and the
    caller must cover the target in its delegation scope (`coordinator_scope`:
    None = the whole org for the architect/twin/granted hand, else the
    caller's subtree). No second copy of either rule lives here.
    """
    from longrun.agent import architect as _arch
    target = str(agent or "").strip()
    if not target:
        return None, "agent required (a teammate A-id)"
    sid, member = _arch.resolve_agent_session(target)
    member = member or {}
    aid = str(member.get("id") or "")
    if not aid:
        return None, _arch.agent_ref_error(target)
    scope = _arch.coordinator_scope(run_id)
    # Peer opening (2026-12-16): a caller with NO delegation scope of its own
    # (a leaf, a plain session) may address ANY agent — that is the point of
    # opening agentcall. A coordinator keeps its subtree rule unchanged.
    if scope and aid not in scope:
        return None, "agent %s is outside your org subtree" % aid
    if not sid:
        return None, "agent %s has no session" % aid
    return (sid, aid), ""


def _steer(args, run_id=None):
    """Talk to a running delegate (steer) or an idle one (new turn) — owned.

    Same shared delivery library every sender uses (`util.delivery.send`:
    the message-box, `sessions.send` and this verb all deliver through it),
    with delegation addressing (A-id, uniform for the family) and the
    delegation scope instead of the peer-message rule. The busy/idle mode
    is decided by the harness, never forced; the result names it.
    """
    from longrun.util import delivery as _delivery
    agent = str(args.get("agent") or args.get("to") or args.get("session") or "").strip()
    text = str(args.get("message") or args.get("text") or "").strip()
    if not agent or not text:
        return _reject("agentcall.steer needs agent + message")
    from longrun.util import textkit as _tk
    _ph = _tk.message_placeholder_reason(text)
    if _ph:
        return _reject("agentcall.steer refused: message is a placeholder — %s" % _ph)
    dest, err = _resolve_delegate(agent, run_id)
    if err:
        return _reject(err)
    res = _delivery.send(dest[0], text, from_session=run_id,
                         idempotency_key=str(args.get("idempotency_key") or ""),
                         via="agentcall.steer",
                         job=str(args.get("job") or ""),
                         subjob=str(args.get("subjob") or ""),
                         attempt=args.get("attempt") or 1)
    if not isinstance(res, dict):
        return _reject("delivery gave no result")
    out = dict(res)
    out["via"] = "agentcall.steer"
    return out


def _read(args, run_id=None):
    """ONE first read for a delegate — owned (same engine as `delegate.status`)."""
    from longrun.agent import architect as _arch
    agent = str(args.get("agent") or args.get("to") or "").strip()
    if not agent:
        return _reject("agentcall.read needs agent")
    res = _arch.execute("delegate.status", {"agent": agent, "_peer_call": True},
                        run_id=run_id)
    if not isinstance(res, dict):
        return _reject("delegate.status gave no result")
    out = dict(res)
    out["via"] = "agentcall.read"
    return out


def _wait(args, run_id=None):
    """Block bounded: a terminal job state (`job`) or a reply (`message_id`).

    Both owned through the shared engines: `job.wait` through the delegation
    gate, the reply through the shared wait registry every waiter reads.
    Never `sleep`/poll in a loop."""
    message_id = str(args.get("message_id") or "").strip()
    job = str(args.get("job") or "").strip()
    if bool(message_id) == bool(job):
        return _reject("agentcall.wait needs exactly one of message_id (a reply) or job (a terminal state)")
    try:
        timeout = float(args.get("timeout_secs") or 180)
    except (TypeError, ValueError):
        timeout = 180.0
    timeout = max(5.0, min(timeout, 3600.0))
    if job:
        from longrun.agent import architect as _arch
        # 2027-01-01 (mandate Case 3): an EXPLICIT wait blocks the caller exactly
        # like `launch wait:true` does, so it carries the same visible state.
        _t0 = time.time()
        _peer_wait_event("start", run_id, job, [], timeout=timeout)
        try:
            res = _arch.execute("job.wait", {"job": job, "timeout_secs": timeout,
                                             "_peer_call": True},
                                run_id=run_id)
        except Exception:
            _peer_wait_event("end", run_id, job, [], state="error", t0=_t0)
            raise
        _peer_wait_event("end", run_id, job, [], t0=_t0,
                         state=str((res or {}).get("status")
                                   or (res or {}).get("state") or ""))
        if not isinstance(res, dict):
            return _reject("job.wait gave no result")
        out = dict(res)
        out["via"] = "agentcall.wait"
        return out
    from longrun.util import delivery as _delivery
    _t0 = time.time()
    _peer_wait_event("start", run_id, message_id, [], timeout=timeout,
                     what="message")
    try:
        res = _delivery.wait_on(message_id, timeout, caller_session=run_id)
    except Exception:
        _peer_wait_event("end", run_id, message_id, [], state="error", t0=_t0,
                         what="message")
        raise
    _peer_wait_event("end", run_id, message_id, [], t0=_t0, what="message",
                     state=str((res or {}).get("state") or ""))
    if not isinstance(res, dict):
        return _reject("delivery wait gave no result")
    out = dict(res)
    out["via"] = "agentcall.wait"
    return out


def _stop(args, run_id=None):
    """Hard abort a delegate now — owned.

    Same shared abort every halt uses (`util.delivery.abort`: session flag
    plus background runs), with delegation addressing and the delegation
    scope. Steering needs no stop — use `agentcall.steer` to redirect.
    """
    from longrun.util import delivery as _delivery
    agent = str(args.get("agent") or args.get("to") or args.get("session") or "").strip()
    if not agent:
        return _reject("agentcall.stop needs agent")
    dest, err = _resolve_delegate(agent, run_id)
    if err:
        return _reject(err)
    res = _delivery.abort(dest[0])
    if not isinstance(res, dict):
        return _reject("delivery abort gave no result")
    out = dict(res)
    out["via"] = "agentcall.stop"
    return out


TOOL_SCHEMAS = {
    "agentcall.launch": {
        "description": (
            "AgentCall launch — ONE fused call for every launch: 1..N teammates, "
            "ordered, detached. `agents` (one A-id or a list for a team) + `aim`; "
            "`deps` orders workers inside the job, `blocked_by` holds behind "
            "finished jobs (dependencies are between JOBS, never between agents); "
            "`wait:true` blocks bounded like `job.wait`; `idempotency_key` reuses "
            "the launched job; `stage_only` stages without running. DETACHED like "
            "dispatch: reply queued/steered if busy, new turn if idle — never "
            "`sleep`/poll `job.get`. First read afterwards: `agentcall.read`. "
            "See the reset-before-delegate rule (Tools section) in the system prompt. "
            "Returns {ok, job, workers, deps, mode}."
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
        "_origin": "delegation",
    },
    "agentcall.steer": {
        "description": (
            "AgentCall steer — talk to ONE delegate by A-id: a running peer is "
            "steered into its turn, an idle one starts a new turn. The delivery "
            "mode (steer vs turn) is decided by the harness from busy/idle — it "
            "cannot be forced; the result names the mode. Same shared "
            "delivery library as sessions.send and the message-box. First read "
            "afterwards: `agentcall.read`; wait for the "
            "reply with `agentcall.wait` + message_id."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Teammate A-id (or name/session)."},
            "message": {"type": "string", "description": "The text to deliver."},
            "text": {"type": "string", "description": "Alias of message."},
            "idempotency_key": {"type": "string",
                                "description": "Same key returns the delivered message, never a duplicate."},
            "job": {"type": "string",
                    "description": "Job whose subjob this hand-off carries, when it IS a subjob dispatch. Idempotency key of the unit."},
            "subjob": {"type": "string",
                       "description": "Subjob id this hand-off delivers. With `job`, a redelivery of a subjob already OPEN is a no-op (job.subjob.duplicate) and never preempts its running turn."},
            "attempt": {"type": "integer",
                        "description": "Attempt number of the subjob unit (default 1). A new attempt is a new unit."},
        },
        "required": ["agent", "message"],
        "approval": "auto",
        "_origin": "delegation",
    },
    "agentcall.read": {
        "description": (
            "AgentCall read — ONE first read for a delegate: turn state, steer "
            "backlog, its jobs with last notice mode, transcript tail. Owned — "
            "same engine as delegate.status; `job.get` / `sessions.read` only "
            "for depth."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Teammate A-id (or session id)."},
        },
        "required": ["agent"],
        "approval": "auto",
        "_origin": "delegation",
    },
    "agentcall.wait": {
        "description": (
            "AgentCall wait — block bounded for exactly one thing: a reply "
            "(`message_id`, like sessions.wait) or a terminal job state (`job`, "
            "owned — same engine as job.wait). Never `sleep`/poll in a loop."
        ),
        "type": "object",
        "properties": {
            "message_id": {"type": "string", "description": "Wait for this reply."},
            "job": {"type": "string", "description": "Wait for this job's terminal state."},
            "timeout_secs": {"type": "number",
                             "description": "Bound (default 180, max 3600)."},
        },
        # 2026-12-16 (operator screenshot: `agentcall.wait input {"{}"}` answered the
        # RAW gate rejection "needs exactly one of message_id or job"): the either-or
        # contract was enforced in `_wait` but DECLARED nowhere, so `required` was
        # empty — the provider could not see it, `_empty_required` returned () and an
        # empty call reached the validator instead of being taught. Same shape the
        # other either-or tools already publish (`skills.install`, `session.delete`).
        "anyOf": [{"required": ["message_id"]}, {"required": ["job"]}],
        "approval": "auto",
        "_origin": "delegation",
    },
    "agentcall.stop": {
        "description": (
            "AgentCall stop — hard abort ONE delegate now: its in-flight chat turn "
            "AND every background run it owns. Same shared abort as sessions.stop. "
            "Steering needs no stop — use `agentcall.steer` to redirect."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Teammate A-id (or name/session)."},
        },
        "required": ["agent"],
        "approval": "auto",
        "_origin": "delegation",
    },
}

_HANDLERS = {
    "launch": _launch,
    "steer": _steer,
    "read": _read,
    "wait": _wait,
    "stop": _stop,
}


def execute(args, run_id=None, subtool=None):
    args = args or {}
    verb = (subtool or "launch").strip()
    if verb.startswith("agentcall."):
        verb = verb.split(".", 1)[1]
    fn = _HANDLERS.get(verb)
    if fn is None:
        return _reject("unknown subtool %r — use one of %s"
                       % (verb, sorted(k.split(".", 1)[1] for k in TOOL_SCHEMAS)))
    return fn(args, run_id=run_id)
