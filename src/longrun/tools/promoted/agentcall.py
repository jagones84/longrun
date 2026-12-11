"""AgentCall namespace — the ONE delegation family, one row in every table.

WHY THIS EXISTS: delegation grew four launch spellings, three read spellings and
two wait spellings over one engine, and every comparison table had to list
namespaces that each cover only part of the lifecycle. This namespace covers it
ALL — launch, steer, read, wait, stop — with ONE addressing rule (every verb
takes `agent`: an A-id, a name or a session id, resolved downstream by the same
`_session_id` every verb already uses).

It is a FACADE, not an engine: every verb forwards to the existing verb through
`_tools.execute` (full lifecycle: hooks, decision layer, hard deny, gates) and
adds nothing but uniform addressing, the shared delivery line and the
first-read pointer. No second scheduler, no second inbox, no second gate. The
old spellings keep working untouched.
"""

from longrun.tools import tools as _tools


def _reject(reason):
    return {"ok": False, "error": reason}


def _launch(args, run_id=None):
    """1..N workers, ordered, detached — the fused launch (graph.agentcall)."""
    fwd = {}
    for k in ("agents", "agent", "aim", "deps", "blocked_by", "wait",
              "timeout_secs", "idempotency_key", "stage_only"):
        if args.get(k) is not None:
            fwd[k] = args.get(k)
    if run_id:
        fwd["_session"] = run_id
    return _tools.execute("graph.agentcall", fwd, run_id=run_id)


def _steer(args, run_id=None):
    """Talk to a running delegate (steer) or an idle one (new turn)."""
    agent = str(args.get("agent") or args.get("to") or args.get("session") or "").strip()
    text = str(args.get("message") or args.get("text") or "").strip()
    if not agent or not text:
        return _reject("agentcall.steer needs agent + message")
    fwd = {"to": agent, "message": text}
    if args.get("idempotency_key"):
        fwd["idempotency_key"] = args.get("idempotency_key")
    if run_id:
        fwd["_session"] = run_id
    res = _tools.execute("sessions.send", fwd, run_id=run_id)
    if not isinstance(res, dict):
        return _reject("sessions.send gave no result")
    out = dict(res)
    out["via"] = "agentcall.steer"
    return out


def _read(args, run_id=None):
    """ONE first read for a delegate (delegate.status)."""
    agent = str(args.get("agent") or args.get("to") or "").strip()
    if not agent:
        return _reject("agentcall.read needs agent")
    fwd = {"agent": agent}
    if run_id:
        fwd["_session"] = run_id
    res = _tools.execute("delegate.status", fwd, run_id=run_id)
    if not isinstance(res, dict):
        return _reject("delegate.status gave no result")
    out = dict(res)
    out["via"] = "agentcall.read"
    return out


def _wait(args, run_id=None):
    """Block bounded: a reply (message_id, like sessions.wait) or a terminal job state (job, like job.wait)."""
    message_id = str(args.get("message_id") or "").strip()
    job = str(args.get("job") or "").strip()
    if bool(message_id) == bool(job):
        return _reject("agentcall.wait needs exactly one of message_id (a reply) or job (a terminal state)")
    try:
        timeout = float(args.get("timeout_secs") or 180)
    except (TypeError, ValueError):
        timeout = 180.0
    timeout = max(5.0, min(timeout, 3600.0))
    fwd = {"timeout_secs": timeout}
    if message_id:
        fwd["message_id"] = message_id
    else:
        fwd["job"] = job
    if run_id:
        fwd["_session"] = run_id
    name = "sessions.wait" if message_id else "job.wait"
    res = _tools.execute(name, fwd, run_id=run_id)
    if not isinstance(res, dict):
        return _reject("%s gave no result" % name)
    out = dict(res)
    out["via"] = "agentcall.wait"
    return out


def _stop(args, run_id=None):
    """Hard abort a delegate now (sessions.stop)."""
    agent = str(args.get("agent") or args.get("to") or args.get("session") or "").strip()
    if not agent:
        return _reject("agentcall.stop needs agent")
    fwd = {"to": agent}
    if run_id:
        fwd["_session"] = run_id
    res = _tools.execute("sessions.stop", fwd, run_id=run_id)
    if not isinstance(res, dict):
        return _reject("sessions.stop gave no result")
    out = dict(res)
    out["via"] = "agentcall.stop"
    return out


TOOL_SCHEMAS = {
    "agentcall.launch": {
        "description": (
            "AgentCall launch — ONE fused call for every launch: 1..N teammates, "
            "ordered, detached. `agents` (one A-id or a list) + `aim`; `deps` orders "
            "workers inside the job, `blocked_by` holds behind finished jobs; "
            "`wait:true` blocks bounded like `job.wait`; `idempotency_key` reuses "
            "the launched job; `stage_only` stages without running. DETACHED like "
            "dispatch: reply queued/steered if busy, new turn if idle — never "
            "`sleep`/poll `job.get`. First read afterwards: `agentcall.read`. "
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
        "_origin": "exclusive",
    },
    "agentcall.steer": {
        "description": (
            "AgentCall steer — talk to ONE delegate by A-id: a running peer is "
            "steered into its turn, an idle one starts a new turn. The delivery "
            "mode (steer vs turn) is decided by the harness from busy/idle — it "
            "cannot be forced; the result names the mode. Same engine as "
            "sessions.send. First read afterwards: `agentcall.read`; wait for the "
            "reply with `agentcall.wait` + message_id."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Teammate A-id (or name/session)."},
            "message": {"type": "string", "description": "The text to deliver."},
            "text": {"type": "string", "description": "Alias of message."},
            "idempotency_key": {"type": "string",
                                "description": "Same key returns the delivered message, never a duplicate."},
        },
        "required": ["agent", "message"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "agentcall.read": {
        "description": (
            "AgentCall read — ONE first read for a delegate: turn state, steer "
            "backlog, its jobs with last notice mode, transcript tail. Same engine "
            "as delegate.status; `job.get` / `sessions.read` only for depth."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Teammate A-id (or session id)."},
        },
        "required": ["agent"],
        "approval": "auto",
        "_origin": "exclusive",
    },
    "agentcall.wait": {
        "description": (
            "AgentCall wait — block bounded for exactly one thing: a reply "
            "(`message_id`, like sessions.wait) or a terminal job state (`job`, "
            "like job.wait). Never `sleep`/poll in a loop."
        ),
        "type": "object",
        "properties": {
            "message_id": {"type": "string", "description": "Wait for this reply."},
            "job": {"type": "string", "description": "Wait for this job's terminal state."},
            "timeout_secs": {"type": "number",
                             "description": "Bound (default 180, max 3600)."},
        },
        "approval": "auto",
        "_origin": "exclusive",
    },
    "agentcall.stop": {
        "description": (
            "AgentCall stop — hard abort ONE delegate now: its in-flight chat turn "
            "AND every background run it owns. Same engine as sessions.stop. "
            "Steering needs no stop — use `agentcall.steer` to redirect."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Teammate A-id (or name/session)."},
        },
        "required": ["agent"],
        "approval": "auto",
        "_origin": "exclusive",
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
