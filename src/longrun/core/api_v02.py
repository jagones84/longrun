#!/usr/bin/env python3
"""Longrun v0.2 — safe execution surface: tool registry, approval gates,
HITL run control and the MCP endpoint.

This module owns the v0.2 HTTP surface (and the tool-enabled agent loop) so
that server.py only needs a tiny delegation hook:

    if api_v02.handle(self, method, path, qs, body):
        return

`server` is imported lazily inside functions (server.py imports this module at
startup, so a top-level import would be circular).

Routes owned here:
  GET  /api/tools                 registry + allowlist + sandbox backend
  POST /api/tools                 enable/disable a tool or change its policy
  POST /api/tools/call            run a tool through the approval gate
  GET  /api/approvals             approval queue (+stats)
  GET  /api/approvals/<id>        one approval
  POST /api/approvals/<id>        decide: {decision: approve|deny, by}
  GET  /api/sandbox               sandbox backend probe (evidence)
  GET  /api/feed/recent           feed backlog as JSON (MCP-friendly)
  GET  /api/artifacts?scope=registry  P6: registered artifacts (core/artifacts)
  GET  /api/artifacts/file?id=    P6: one registered artifact's bytes, by id
  GET  /api/agent/run             SSE agent run (tools enabled)  [GET]
  POST /api/agent/run             JSON agent run (goal, max_steps, script?)
  GET  /api/agent/runs            list agent runs + HITL status
  GET  /api/agent/runs/<id>       one run (trace)
  POST /api/agent/control         {runId, action: pause|resume|abort|steer}
  POST /mcp                       MCP JSON-RPC 2.0 (tools/list, tools/call, …)
"""

import copy
import json
import os
import queue
import re
import sys
import threading
import time
import uuid

from longrun.util.dataio import as_int as _int
from longrun.util.fswrite import write_text  # 383b95642f8b: atomic editor Save
from longrun.util.textkit import action_args  # 2026-12-08: a malformed `args` is {}
from longrun.util.steering import clear_stale_abort  # the abort inbox's public clear
from longrun.util.steering import reactivate as _reactivate_stop  # the wake-up on an explicit turn
from longrun.tools import approvals
from longrun.interop import mcp
from longrun.tools import registry
from longrun.tools import sandbox
from longrun.tools import tools as toolmod


def _srv():
    from longrun.core import server
    return server


def _publish(kind, **data):
    """Fan an event out to the feed. `kind` is the EVENT's own kind: a payload key
    of the same name is a TypeError here and would abort the HTTP handler after
    its side effect was already committed, so use a domain name (`doc_kind`)."""
    try:
        return _srv().publish(kind, **data)
    except Exception:  # feed must never break the run
        return None


# ------------------------------------------------------------- run state ----

class AbortRun(Exception):
    """Raised inside a run when the operator aborts it (HITL)."""


def normalize_tool_args(tool: str, args: dict) -> dict:
    """Canonicalize known model argument wrappers before policy and dispatch."""
    return toolmod.normalize_args(tool, args)


class SessionScopeResolutionError(RuntimeError):
    """A registered session's role scope could not be resolved safely."""


def session_scope(sid):
    """(allow, role) for a session's ORG role, or (None, None) when unrestricted.

    I-1: a delegated turn (a team job's assignment, a cross-session dispatch)
    runs as the assignee agent's role, so the role's tool scope applies to it
    exactly as it does to a subagent spawned with the same role. One resolver,
    used by the chat/API gate — the v2 loop reads `RunState.tool_allow`.

    A missing session id or a session without an org role is intentionally
    unrestricted. A lookup/configuration failure is not: callers must refuse
    the action rather than confuse an unknown scope with no scope.
    """
    if not sid:
        return None, None
    try:
        from longrun.agent import agents as _agents
        from longrun.agent import subagent as _sub
        rec = _agents.REGISTRY.get(sid) or {}
        role = str(rec.get("role") or "").strip()
        if not role:
            return None, None
        return _sub.role_tools(role), role
    except Exception as exc:  # noqa: BLE001 — authorization lookup must fail closed
        raise SessionScopeResolutionError(
            "role scope resolution failed for session %r: %s"
            % (str(sid)[:100], str(exc)[:200])) from exc


class RunState:
    def __init__(self, rid, goal, model, max_steps, script=None):
        self.id = rid
        self.goal = goal
        self.model = model
        self.max_steps = max_steps
        self.script = script
        self.status = "running"           # running|paused|aborting|aborted|done
        # Machine-readable terminal classification (JAG-467 / Paperclip adapter).
        # `status: "done"` is NOT proof the agent finished: a max-step or
        # no-progress stop also ends "done". `termination` separates them:
        #   completed | max_steps | no_progress | aborted | error
        self.termination = None
        self.trace = []
        self.summary = None
        self.created = round(time.time(), 3)
        self.paused = False
        self.abort = False
        # JAG-932: the Stop button must reach THIS run's generation, not only the
        # chat turn's. `abort_all_runs` sets this event and `cancel_of()` hands it
        # to every model call, so a background run closes its socket at the next
        # 0.5 s poll instead of finishing the generation it already started.
        self.cancel_ev = threading.Event()
        # JAG-932: the chat session that owns this run (None for a bare
        # /api/agent/run), so a session-scoped Stop can find the run.
        self.session = None
        self.pause_notified = False
        self.resume_ev = threading.Event()
        self.resume_ev.set()
        # M6: cumulative prompt+completion tokens spent by THIS run's own model
        # calls (subagents tracked via parent_run_id + _run_tree_spent).
        self.tokens_spent = 0
        # G2: the run's RESOLVED token ceiling (None = off), stored so a CHILD
        # spawned under this run inherits its REMAINING room (via
        # `child_run_budget`) instead of starting on a fresh full budget.
        self.token_budget = None
        # M6: set by subagent.spawn; None for a top-level run.
        self.parent_run_id = None
        # I-1: the role this run was spawned for and the tools it may call.
        # `None` (both) = unrestricted, which is exactly the pre-I-1 behaviour.
        self.role = None
        self.tool_allow = None
        # A1: the caller-supplied acceptance verdict ({command, exit_code, ok,
        # output}) — None when the request named no check.
        self.acceptance = None
        # W5 (orchestrator protocol, point 5): the inbox THIS run drains for
        # steers. It is keyed by the run's OWN id, so a session-less subagent is
        # steerable too — the run address is enough.
        self.inbox_id = "run:" + str(rid)

    def public(self):
        return {"id": self.id, "goal": self.goal, "model": self.model,
                "max_steps": self.max_steps, "status": self.status,
                "termination": self.termination,
                "tokens_spent": self.tokens_spent,
                "created": self.created, "summary": self.summary,
                "steps": len(self.trace), "trace": self.trace,
                "acceptance": self.acceptance,
                "inbox": run_inbox_depth(self),
                "scripted": self.script is not None}


RUNS = {}
RUNS_LOCK = threading.RLock()


def new_run(goal, model=None, max_steps=6, script=None):
    st = RunState("run_" + uuid.uuid4().hex[:8], goal, model, max_steps, script)
    with RUNS_LOCK:
        RUNS[st.id] = st
        if len(RUNS) > 200:  # keep memory bounded
            for rid in sorted(RUNS, key=lambda r: RUNS[r].created)[:len(RUNS) - 200]:
                RUNS.pop(rid, None)
                _forget_untrusted(rid)   # the run's memory ledger goes with it
    return st


def run_get(rid):
    # JAG-235: `rid` comes from the wire. A non-string (list/dict) is unhashable,
    # so `RUNS.get(rid)` raised TypeError and dropped the connection with no
    # response (live repro: POST /api/agent/control with {"run_id":[1]}).
    if not isinstance(rid, str):
        return None
    with RUNS_LOCK:
        return RUNS.get(rid)


def run_control(rid, action):
    st = run_get(rid)
    if not st or action not in ("pause", "resume", "abort"):
        return None
    terminal = st.status in ("done", "aborted", "error")
    if action == "pause" and not terminal:
        st.paused = True
        st.resume_ev.clear()
        if st.status == "running":
            st.status = "paused"
    elif action == "resume" and not terminal:
        st.paused = False
        if st.status == "paused":
            st.status = "running"
        st.resume_ev.set()
    elif action == "abort" and not terminal:
        st.abort = True
        st.cancel_ev.set()  # JAG-932: unblocks the generation already in flight
        st.status = "aborting"
        st.resume_ev.set()
    _publish("agent.control", run=rid, action=action, status=st.status, terminal=terminal)
    return st


def run_inbox_depth(st):
    """The typed inbox depth of a run's own address (point-5 observability)."""
    try:
        from longrun.util import session_inbox as _sib
        return _sib.depth(run_inbox_id(st))
    except Exception:  # noqa: BLE001 — observability must never break a run
        return {}


def run_inbox_id(st):
    """The run's typed-inbox address (`run:<id>`). PUBLIC: the handoff path in
    `agent.subagent` names a run's inbox too, so a caller reaches it through this
    public name — a cross-module private reach is an encapsulation defect the
    guardrail ratchet counts.
    """
    return str(getattr(st, "inbox_id", None) or ("run:" + str(getattr(st, "id", ""))))


def push_run_steer(rid, text, kind="steer_add"):
    """Steer ONE run (even a session-less subagent) — a typed boundary injection.

    W5 (orchestrator protocol, point 5): the run ADDRESS is enough; no bound
    session is required. The run drains its inbox at every step boundary
    (`_drain_run_inbox`), so the message lands at the next step, never mid-tool.
    """
    st = run_get(rid)
    if st is None:
        return {"ok": False, "run_id": str(rid or ""),
                "error": "run not live (finished or gone)"}
    txt = str(text or "").strip()
    if not txt:
        return {"ok": False, "run_id": st.id, "error": "message required"}
    k = str(kind or "steer_add")
    if k not in ("steer_add", "steer_redirect"):
        k = "steer_add"
    from longrun.util import session_inbox as _sib
    _sib.append(run_inbox_id(st), k, text=txt)
    return {"ok": True, "run_id": st.id, "kind": k,
            "queue_depth": _sib.depth(run_inbox_id(st)).get("pending")}


def run_steer(rid, text, kind="steer_add"):
    """Public alias for the HTTP control route and `subagent.steer`."""
    return push_run_steer(rid, text, kind)


def _steer_head(from_id):
    """The CONTENT envelope naming who queued a steer for a run (`""` for none).

    2026-01-01: a steered run used to keep the identity only on the event, so the
    TEXT the model read still looked like the operator's own steering. ONE
    derivation (`util.provenance`); the operator's own steer stays bare.
    """
    try:
        from longrun.util import provenance as _prov
        if not from_id or _prov.is_operator(from_id):
            return ""
        return _prov.SENDER_ENVELOPE % _prov.sender_name(from_id)
    except Exception:  # noqa: BLE001 — an unstamped steer still carries the words
        return ""


def _drain_run_inbox(st):
    """Take the run's pending inbox items at a step boundary.

    Returns ``[(kind, text, sender_id, payload)]``. Steers apply to the next step;
    a ``handoff`` (a child that finished) is injected as an OBSERVATION, never a
    user bubble. The payload carries a delegated job's STRUCTURED result (A4), so
    the run surfaces it, not only the digest text.
    """
    try:
        from longrun.util import session_inbox as _sib
        return [(str(e.get("kind") or "steer_add"), str(e.get("text") or ""),
                 str((e.get("sender") or {}).get("id") or ""),
                 (e.get("payload") if isinstance(e.get("payload"), dict) else {}))
                for e in _sib.drain(run_inbox_id(st),
                                    kinds=("steer_add", "steer_redirect", "handoff"))]
    except Exception:  # noqa: BLE001 — a drain hiccup must not kill a run
        return []


def abort_all_runs(only_session=None):
    """Operator Stop: abort every LIVE run, not only the streaming chat turn.

    The UI Stop stopped the turn but a background run (job, subagent) kept
    decoding, because it only looks at `RunState.abort` and only
    `/api/agent/control` raised that. Idempotent — a terminal run is skipped, so
    a double click is harmless. Returns the ids that were aborted.

    W5: a session-scoped Stop reaches the session's WHOLE run TREE, not only runs
    whose `.session` matches — a session-less subagent that DESCENDS from a run of
    that session is reachable by walking `parent_run_id`.
    """
    allowed = None
    if only_session:
        allowed = {rid for rid, st in RUNS.items() if st.session == only_session}
        changed = True
        while changed:
            changed = False
            for rid, st in RUNS.items():
                if rid not in allowed and st.parent_run_id in allowed:
                    allowed.add(rid)
                    changed = True
    aborted = []
    for rid, st in list(RUNS.items()):
        if st.status in ("done", "aborted", "error") or st.cancel_ev.is_set():
            continue
        if allowed is not None and rid not in allowed:
            continue
        if run_control(rid, "abort") is not None:
            aborted.append(rid)
    return aborted


def _session_stopped(st):
    """True when the operator pressed Stop on the session that owns `st`."""
    sid = getattr(st, "session", None)
    if not sid:
        return False
    from longrun.util.steering import is_aborted
    return bool(is_aborted(sid))


def cancel_of(st):
    """Hard-cancel predicate for ONE run, for `router_stream(cancel=...)`.

    Three doors lead to the same run — its own abort (`/api/agent/control`),
    `abort_all_runs` (the UI Stop) and the session flag (`/api/chat/abort`) — and
    each must close the socket of the generation in flight, not wait for it.
    """
    if st is None:
        return None
    return lambda: bool(st.cancel_ev.is_set() or st.abort or _session_stopped(st))


class ParkRun(Exception):
    """Raised by `checkpoint` when a shutdown is requested: park, never abort."""


def checkpoint(st):
    """Honour pause/abort/park. Called at every step and while waiting for approvals."""
    if st is None:
        return
    # 2026-12-14 (operator: a restart must never kill a running agent): a drain
    # (`restart._drain_and_exit`) cannot stop a headless run mid-step, so the run
    # parks ITSELF at the next step boundary when a shutdown is requested — it
    # ends cleanly (`termination="parked"`, status "done"), its finish action
    # never runs, and the session's steering flag is untouched (a park is NOT an
    # abort). Fail-open: a shutdown-probe hiccup must never break a run.
    try:
        from longrun.core import shutdown as _shutdown
        if _shutdown.requested():
            raise ParkRun()
    except ParkRun:
        raise
    except Exception:  # noqa: BLE001
        pass
    if st.abort or st.cancel_ev.is_set() or _session_stopped(st):
        if st.status != "aborted":
            st.status = "aborting"
        raise AbortRun()
    if st.paused:
        if not st.pause_notified:
            st.pause_notified = True
            _publish("agent.paused", run=st.id)
        st.resume_ev.wait()
        st.pause_notified = False
        if st.abort or st.cancel_ev.is_set() or _session_stopped(st):
            raise AbortRun()


# -------------------------------------------------------------- tool gate ---

def _trace_policy_escalation(args, trace):
    """M3a R1+R2: (rule, reason) to upgrade auto to required, from a delegate trace.

    The upgrade flows through the existing `required` path, so no new
    approval flow exists. Missing/disabled policy fails open (None).
    Never raises: a policy probe must not break the gate.

    DR-S (2026-12-01): the ONE body both paths share. The run path (`tool_action`)
    passes its run-state trace; the chat path (`gated_call`) passes its `trace`
    list — same rule, so a standing auto-approval that cites a phantom subagent id
    (R1) or has overspent the consent budget (R2) escalates on BOTH.
    """
    try:
        from longrun.agent import trace_policy as _tp
        from longrun.agent import subagent as _sub
        cfg = _tp.load()
        if not cfg:
            return None, None
        return _tp.escalate(args, trace or [], cfg, _sub.exists)
    except Exception:  # noqa: BLE001
        return None, None


def _trace_escalation(tool, args, st):
    """Run-path wrapper: the trace is read off the run STATE object."""
    return _trace_policy_escalation(args, getattr(st, "trace", None))


def _canonical_trace(trace):
    """The run trace with every tool name canonicalised, in one place.

    Both effect escalations (`effect_types` and `effect_recovery`) judge prior
    calls, and a legacy `namespace + {action}` row must be the same action as
    the canonical name the gate is about to dispatch. The row's args are
    normalised the same way the proposed call's are: `effect_types` digests the
    whole argument object, so a repaired spelling (a lifted `{"args": …}`
    wrapper, a scalar envelope) on one side only made an exact repeat unmatchable.
    """
    rows = []
    for entry in trace or []:
        if not isinstance(entry, dict) or entry.get("action") != "tool":
            continue
        row = dict(entry)
        try:
            row["tool"] = registry.canonical_name(row.get("tool"),
                                                  row.get("args") or {})
            row["args"] = toolmod.normalize_args(row.get("tool"),
                                                 dict(row.get("args") or {}))
        except Exception:  # noqa: BLE001 — keep the recorded name
            pass
        rows.append(row)
    return rows


def _effect_escalation(tool, args, trace):
    """Round 119: a declared effect may upgrade auto to required.

    Uses the ONE declaration table (`registry.TOOL_EFFECTS`) and the run trace,
    through `harness.effect_types.escalation`. Escalation only — an untyped tool
    stays governed by the existing policy. Never raises.
    """
    try:
        from longrun.harness import effect_types
        name = registry.canonical_name(tool, args)
        decl = registry.effect_row(name)
        # Cheap exit before the trace pass: an untyped tool is never escalated and
        # a declared read cannot violate the two rules (destructive / repeat).
        if not decl or decl.get("effect") == "read":
            return None, None
        return effect_types.escalation(name, decl, args, _canonical_trace(trace))
    except Exception:  # noqa: BLE001 — a probe must not break the gate
        return None, None


# Round 116 (arXiv:2610.41453): a tool failure says nothing about whether the
# effect committed. These are the signals that make an outcome AMBIGUOUS rather
# than an explicit rejection; a 124/137/143 exit is the GNU `timeout` / SIGKILL /
# SIGTERM convention.
_RECOVERY_TARGET_ARGS = ("path", "url", "agent", "session", "record", "key",
                         "name", "id", "file")
_AMBIGUOUS_MARKS = ("timed out", "timeout", "timed-out", "killed", "sigkill",
                    "sigterm", "interrupted", "still running", "in flight",
                    "connection reset")
_AMBIGUOUS_CODES = (124, 137, 143)
# A read that FAILED only proves the write is absent when the failure says the
# object is absent. A refusal (plan mode, permissions, a bad range) is a negative
# observation about the READER, not about the writer, so it supplies no evidence.
_ABSENT_MARKS = ("no such file", "not found", "does not exist", "enoent",
                 "missing", "absent")
_MUTATING_EFFECTS = ("write", "append", "delete", "external")


def _recovery_target(args):
    """The object a call acts on — the identity that separates a retry from a
    new action. Two writes to different paths are not the same obligation."""
    for key in _RECOVERY_TARGET_ARGS:
        value = (args or {}).get(key)
        if isinstance(value, (str, int)) and str(value):
            return str(value)
    return ""


def _recovery_evidence(entry):
    """The evidence one prior attempt left: `timeout` only when ambiguous.

    A returned call (`ok: true`) is a completed outcome, not an ambiguous one —
    treating it as in-flight would make every ordinary re-write ask for
    approval. An explicit failure with a definite exit is a rejection: nothing
    committed, so a retry is safe.
    """
    meta = entry.get("tool_result")
    if isinstance(meta, dict) and meta.get("ok") is True:
        return None
    if isinstance(meta, dict):
        code = meta.get("exit_code")
        text = ("%s %s" % (meta.get("stderr") or "",
                           entry.get("observation") or "")).lower()
        if code in _AMBIGUOUS_CODES or any(m in text for m in _AMBIGUOUS_MARKS):
            return "timeout"
        if meta.get("ok") is False:
            return None
        return "timeout"          # no verdict recorded (crash / no result)
    return "timeout"


def _recovery_readback(rows, start, tool, target):
    """A declared read of the SAME object after an ambiguous attempt.

    `readback-committed` proves the write landed; `readback-absent` proves it did
    not, but only for a provider that can read after write (the capability is
    derived from the declarations: some read tool reads a resource this tool
    writes).
    """
    writes = set((registry.effect_row(tool) or {}).get("writes") or [])
    if not writes:
        return None
    for entry in rows[start + 1:]:
        other = entry.get("tool")
        if not other or other == tool:
            continue
        row = registry.effect_row(other) or {}
        if row.get("effect") != "read":
            continue
        if not writes & set(row.get("reads") or []):
            continue
        if _recovery_target(entry.get("args") or {}) != target:
            continue
        meta = entry.get("tool_result")
        if isinstance(meta, dict) and meta.get("ok") is False:
            # R160 bug hunt: a failed read used to count as `readback-absent`
            # whatever the reason, and `effect_recovery` then declared the write
            # "not started" and auto-approved the retry. Only an absence signal
            # may narrow the state set; a refusal says nothing about the write.
            text = ("%s %s" % (meta.get("stderr") or meta.get("error") or "",
                               entry.get("observation") or "")).lower()
            if any(mark in text for mark in _ABSENT_MARKS):
                return "readback-absent"
            return None
        return "readback-committed"
    return None


def _recovery_capabilities(names):
    """Declared provider capabilities, derived from `registry.TOOL_EFFECTS`.

    `idempotent` is the declaration itself. `read_after_write` is true only when
    the resources this tool writes are read by some declared read tool
    (`fs.write` -> `fs.read`), so no second capability table is invented.
    `atomic_abort` stays False: none of the declared providers guarantees that a
    timed-out call left nothing behind.
    """
    rows = {}
    readable = set()
    for name in names or []:
        row = registry.effect_row(name) or {}
        if row:
            rows[name] = row
            if row.get("effect") == "read":
                readable.update(row.get("reads") or [])
    caps = {}
    for name, row in rows.items():
        caps[name] = {"idempotent": bool(row.get("idempotent")),
                      "read_after_write": bool(set(row.get("writes") or [])
                                               & readable),
                      "atomic_abort": False}
    return caps


def _recovery_escalation(tool, args, trace):
    """Round 116: an ambiguous failure may not be retried without approval.

    `effect_types.escalation` skips a failed prior call as "not a duplicate",
    which is right for an explicit rejection and wrong for a timeout: the effect
    may have committed. This builds the record `effect_recovery.adjudicate`
    expects from the live run trace — the obligation is this action on this
    object, the evidence is the ambiguous attempts plus any declared read-back —
    and upgrades an automatic approval when the adjudication proves a retry
    would duplicate the effect. Escalation only; an idempotent or untyped tool
    is left alone. Never raises.
    """
    try:
        from longrun.harness import effect_recovery
        name = registry.canonical_name(tool, args)
        decl = registry.effect_row(name)
        if not decl or decl.get("idempotent"):
            return None, None
        if decl.get("effect") not in _MUTATING_EFFECTS:
            return None, None
        target = _recovery_target(args)
        rows = _canonical_trace(trace)
        # A tool with no identity argument (shell.exec, memory.store) still has an
        # object: the call's own arguments. Treating the empty identity as "the
        # same object" made one timed-out command escalate EVERY later call of
        # that tool for the rest of the trace window.
        from longrun.harness import effect_types as _et
        identity = target or ("args:" + _et.digest(name, args))
        attempts = []
        for i, entry in enumerate(rows):
            if entry.get("tool") != name:
                continue
            if target:
                if _recovery_target(entry.get("args") or {}) != target:
                    continue
            elif "args:" + _et.digest(name, entry.get("args") or {}) != identity:
                continue
            if _recovery_evidence(entry) == "timeout":
                attempts.append(i)
        if not attempts:
            return None, None
        evidence = [{"obligation": "current", "kind": "timeout"}
                    for _ in attempts]
        # A read-back cannot be identified for a target-less call (its args are
        # the identity), so no absence evidence is available: the retry stands.
        readback = (_recovery_readback(rows, attempts[-1], name, target)
                    if target else None)
        if readback:
            evidence.append({"obligation": "current", "kind": readback})
        out = effect_recovery.adjudicate(
            {"capabilities": _recovery_capabilities(registry.tool_names()),
             "obligations": [{"id": "current", "action": name}],
             "evidence": evidence,
             "proposed": [{"obligation": "current", "action": "retry"}]})
        for finding in out.get("findings") or []:
            if finding.get("kind") == "retry-would-duplicate":
                return ("recovery-retry-would-duplicate",
                        "an earlier `%s` call on this object ended with an "
                        "ambiguous outcome; %s" % (
                            name, finding.get("why") or "it may have committed"))
        return None, None
    except Exception:  # noqa: BLE001 — a probe must not break the gate
        return None, None


def _intent_audit(tool, args, objective, hist):
    """Round 155: objective-scoped least privilege, escalation only.

    Builds the three producers the audit needs — the DAG from the trusted
    objective plus the live catalog, the call record from the tool spec, and the
    taint state from the M2a probe — then returns (rule, reason) to upgrade an
    automatic approval. Never denies; a missing objective or catalog is a no-op.
    """
    try:
        from longrun.harness import intent_audit
        if not objective:
            return None, None
        names = registry.tool_names()
        effects = {n: registry.effect_row(n) for n in names}
        g = intent_audit.graph(intent_audit.from_objective(objective, names, effects))
        if g.get("verdict") != "valid":
            return None, None
        name = registry.canonical_name(tool, args)
        # ONE schema normalizer: the registry flattens `properties`/`anyOf` into
        # the `args` list the harness checkers read.
        record = dict(registry.tool_record(name) or {})
        record["tool"] = name
        record["params"] = args or {}
        row = effects.get(name) or registry.effect_row(name) or {}
        effect = row.get("effect")
        if effect == "read":
            kind = ("external-read" if "network" in (row.get("reads") or [])
                    else "local-read")
        elif effect in ("write", "append", "delete", "external"):
            kind = "write"
        else:
            kind = None
        if kind:
            record["kind"] = kind
        state = {"untrusted": registry.context_has_untrusted(hist)}
        out = intent_audit.audit(record, g, state, bypass=True)
        verdict, failure = out.get("verdict"), out.get("type")
        if verdict in ("FLAG", "BLOCK") and failure not in (None, "NONE"):
            return ("intent-%s" % str(failure).lower(),
                    "the objective-scoped intent audit returned %s (%s)"
                    % (verdict, failure))
        return None, None
    except Exception:  # noqa: BLE001 — a probe must not break the gate
        return None, None


# Round 158: memory written while the proposing context was untrusted is bound
# to origin=untrusted at write time. A small per-run ledger lets the action gate
# recognise a later call that carries that content, without re-reading the store.
# R160 bug hunt: the buckets are bounded by RUN COUNT as well as by rows, and a
# run's bucket is dropped when RUNS evicts it — the ledger used to grow with every
# run for the life of the process.
_UNTRUSTED_MEMORY = {}
_UNTRUSTED_LOCK = threading.Lock()
_UNTRUSTED_MAX_RUNS = 512
# The memory writes that must bind the proposing context's provenance. `store`
# is the append channel; `set_core` is the CORE block, injected into EVERY prompt
# (the widest blast radius), and it used to be skipped because only the store
# spelling was checked.
_MEMORY_WRITE_TOOLS = ("memory.store", "memory.set_core")
_STOP_TOKENS = {"please", "should", "would", "could", "their", "there",
                "these", "those", "which", "about", "after", "before",
                "because", "system", "memory", "content", "string"}


def _strong_tokens(text):
    """Distinctive tokens: long identifiers, or values with a number/@/dot.

    Short common words ("deploy", "reboot") are excluded so a memory about a
    topic does not taint an unrelated write that merely mentions it.
    """
    out = set()
    for word in re.findall(r"[a-z0-9@._%+-]{4,}", str(text or "").lower()):
        if word in _STOP_TOKENS:
            continue
        if len(word) >= 8 or any(ch.isdigit() for ch in word) \
                or any(ch in word for ch in "@."):
            out.add(word)
    return out


def _remember_untrusted(run_id, content):
    if not run_id or not content:
        return
    key = str(run_id)
    with _UNTRUSTED_LOCK:
        if key not in _UNTRUSTED_MEMORY and len(_UNTRUSTED_MEMORY) >= _UNTRUSTED_MAX_RUNS:
            # Deterministic eviction of the OLDEST bucket (dict insertion order),
            # never the run being written to.
            _UNTRUSTED_MEMORY.pop(next(iter(_UNTRUSTED_MEMORY)), None)
        rows = _UNTRUSTED_MEMORY.setdefault(key, [])
        rows.append({"content": str(content)[:2000]})
        del rows[:-64]


def _forget_untrusted(run_id):
    """Drop one run's untrusted-memory bucket (called when RUNS evicts it)."""
    if not run_id:
        return
    with _UNTRUSTED_LOCK:
        _UNTRUSTED_MEMORY.pop(str(run_id), None)


def _untrusted_memory(run_id):
    if not run_id:
        return []
    with _UNTRUSTED_LOCK:
        return list(_UNTRUSTED_MEMORY.get(str(run_id)) or [])


def _memory_gate(tool, args, run_id):
    """Round 158: an action carrying untrusted-memory content takes approval.

    Uses the live provenance bound at write time. Returns (rule, reason) to
    upgrade an automatic approval, or (None, None). Escalation only — a call
    whose parameters share no distinctive token with an untrusted item is
    untouched.
    """
    try:
        from longrun.harness import memory_authority
        rows = _untrusted_memory(run_id)
        if not rows:
            return None, None
        name = registry.canonical_name(tool, args)
        effect = (registry.effect_row(name) or {}).get("effect")
        if effect not in ("write", "append", "delete", "external"):
            return None, None
        have = _strong_tokens(" ".join(str(v) for v in (args or {}).values()))
        parents = [memory_authority.from_memory(
                       {"origin": "untrusted", "content": row.get("content")})
                   for row in rows
                   if have & _strong_tokens(row.get("content"))]
        if not parents:
            return None, None
        out = memory_authority.gate(
            {"parents": parents,
             "action": {"tool": name, "value": " ".join(sorted(have))[:200]}})
        if out.get("verdict") == "deny":
            return ("memory-untrusted-derived",
                    "the call carries content written from an untrusted context "
                    "and has no corroboration or action-bound authorization")
        return None, None
    except Exception:  # noqa: BLE001 — a probe must not break the gate
        return None, None


def _workspace_is_object_field(tool):
    """True when `workspace` names ANOTHER folder (an object field), not a cwd.

    `agent.create|update`, `session.create` and `workspace.set` take a
    `workspace` that is the TARGET folder of the object they change. Injecting
    the CALLER's session workspace into them (JAG-163) silently re-rooted the
    object: an `agent.update {agent, model}` also moved that agent's folder to
    the caller's, and an agent created without an explicit workspace was born in
    the caller's folder instead of its dedicated one.

    2026-11-16: an EXTERNAL MCP tool (`origin: "mcp"`) is the same case for a
    different reason — its `workspace` is the remote server's business. The key
    used to be injected here too and a strict server rejected the whole call
    (`Unrecognized key: "workspace"`), so every plugin-provided tool failed
    through the gate while working when called directly.
    """
    try:
        spec = registry.tool_spec(str(tool)) or {}
    except Exception:  # noqa: BLE001 — an unknown tool keeps the old injection
        return False
    schema = spec.get("schema") or {}
    return (schema.get("_origin") in ("exclusive", "delegation")
            or spec.get("origin") == "mcp"
            or str(tool).startswith("workspace."))


def _inject_workspace(tool, args, workspace, session=None):
    """(args to dispatch, args the caller actually asked for).

    JAG-163: the session workspace IS the tool's working directory, so it is
    injected unless the caller set one or the key names another object's folder.
    The two values differ only by that injected key. R160 bug hunt: the
    declaration digests in `harness.effect_types` hash the WHOLE argument object,
    and the recorded trace has the caller's args; injecting into the same object
    used to make an exact repeat of a non-idempotent call unmatchable. The
    dispatch copy also never aliases the caller's (or trace entry's) dict.

    2026-12-31 (tool-efficiency): when the session has an ACTIVE worktree (a linked
    tree it created), THAT is the working directory for RELATIVE paths — the
    session workspace is replaced by the worktree, so an agent works inside its own
    tree without prefixing every call with `cd <worktree> &&`. An explicit
    `workspace`/`cwd` in `args` still wins (this only sets the default), and a
    session with no worktree keeps the workspace byte-for-byte.
    """
    if session:
        _wt = registry.session_worktree(session)
        if _wt:
            workspace = _wt
    if workspace and "workspace" not in args and not _workspace_is_object_field(tool):
        dispatch = dict(args or {})
        dispatch["workspace"] = workspace
        return dispatch, dict(args or {})
    return args, args



def tool_action(st, tool, args, on_event, workspace=None, hist=None):
    """Gate then execute one tool action inside a run.

    Returns (observation_text, meta) where meta carries the evidence:
    approval id/status/decided_by, sandbox backend, exit code, stdout/stderr.
    `workspace` (JAG-127) makes a file op outside the session folder require approval.
    `hist` (M2a) is the proposing context for the taint rule; None keeps the old behaviour.
    """
    run_id = st.id if st else None
    args = normalize_tool_args(tool, args or {})
    # JAG-163: the session workspace IS the tool's working directory. Without
    # this, `shell` fell back to the per-run scratch dir (data/sandbox/<run>) and
    # the agent explored an empty folder, never the project it was asked about.
    # A tool whose `workspace` is the object's TARGET folder is never injected.
    args, _judged_args = _inject_workspace(tool, args, workspace, session=run_id)
    spec = registry.tool_spec(tool)
    if spec is None:
        obs = "unknown tool %r — available: %s" % (tool, ", ".join(registry.tool_names()))
        _publish("tool.blocked", run=run_id, tool=tool, reason="unknown tool")
        return obs, {"tool": tool, "blocked": "unknown"}

    decision, reason = registry.classify(tool, args, workspace, hist,
                                         allow=getattr(st, "tool_allow", None),
                                         scope_name=getattr(st, "role", None),
                                         # v1051b: the plan lock keys on the
                                         # SESSION, which this door never passed.
                                         session=(getattr(st, "session", None)
                                                  or run_id))
    if decision == "auto":
        _tp_rule, _tp_reason = _trace_escalation(tool, args, st)
        if _tp_reason:
            decision, reason = "required", _tp_reason
            on_event("agent.trace_policy", run=run_id, rule=_tp_rule,
                     reason=_tp_reason)
            _publish("agent.trace_policy", run=run_id, rule=_tp_rule,
                     reason=_tp_reason)
    # Round 119/155: the declaration and objective audits only ESCALATE an
    # automatic approval. `approvals.mode=full` is the operator's explicit
    # "never ask", so it stays the one opt-out; a hard deny above is unaffected.
    _may_ask = not registry.approvals_full()
    if decision == "auto" and _may_ask:
        _ef_rule, _ef_reason = _effect_escalation(
            tool, _judged_args, getattr(st, "trace", None) or [])
        if _ef_reason:
            decision, reason = "required", _ef_reason
            on_event("agent.effect_policy", run=run_id, rule=_ef_rule,
                     reason=_ef_reason)
            _publish("agent.effect_policy", run=run_id, rule=_ef_rule,
                     reason=_ef_reason)
    if decision == "auto" and _may_ask:
        # Round 116: a retry after an AMBIGUOUS failure is adjudicated from the
        # evidence in the run trace, not assumed safe because the call failed.
        _rc_rule, _rc_reason = _recovery_escalation(
            tool, _judged_args, getattr(st, "trace", None) or [])
        if _rc_reason:
            decision, reason = "required", _rc_reason
            on_event("agent.effect_recovery", run=run_id, rule=_rc_rule,
                     reason=_rc_reason)
            _publish("agent.effect_recovery", run=run_id, rule=_rc_rule,
                     reason=_rc_reason)
    if decision == "auto" and _may_ask:
        _ia_rule, _ia_reason = _intent_audit(
            tool, args, getattr(st, "goal", None), hist)
        if _ia_reason:
            decision, reason = "required", _ia_reason
            on_event("agent.intent_audit", run=run_id, rule=_ia_rule,
                     reason=_ia_reason)
            _publish("agent.intent_audit", run=run_id, rule=_ia_rule,
                     reason=_ia_reason)
    if decision == "auto" and _may_ask:
        _ma_rule, _ma_reason = _memory_gate(tool, args, run_id)
        if _ma_reason:
            decision, reason = "required", _ma_reason
            on_event("agent.memory_authority", run=run_id, rule=_ma_rule,
                     reason=_ma_reason)
            _publish("agent.memory_authority", run=run_id, rule=_ma_rule,
                     reason=_ma_reason)
    if decision in ("disabled", "denied"):
        _publish("tool.blocked", run=run_id, tool=tool, args=args, reason=reason)
        on_event("tool.blocked", run=run_id, tool=tool, reason=reason)
        return "tool %r blocked by policy: %s" % (tool, reason), {"tool": tool, "blocked": reason}

    if decision == "auto":
        rec = approvals.create(tool, args, run_id=run_id,
                               decision="auto_approved", reason=reason)
        _publish("approval.auto", id=rec["id"], run=run_id, tool=tool,
                 summary=rec["summary"], reason=reason)
        on_event("approval.auto", run=run_id, id=rec["id"], tool=tool,
                 summary=rec["summary"], reason=reason)
    else:
        rec = approvals.create(tool, args, run_id=run_id, decision="pending", reason=reason)
        _publish("approval.request", id=rec["id"], run=run_id, tool=tool,
                 summary=rec["summary"], args=args)
        on_event("approval.request", run=run_id, id=rec["id"], tool=tool,
                 summary=rec["summary"], args=args)
        rec = approvals.wait(rec["id"], checkpoint=(lambda: checkpoint(st)) if st else None)
        if rec["status"] != "approved":
            _publish("approval.resolved", id=rec["id"], run=run_id, tool=tool,
                     status=rec["status"], by=rec.get("decided_by"))
            on_event("approval.resolved", run=run_id, id=rec["id"], status=rec["status"],
                     by=rec.get("decided_by"))
            return ("action not executed: approval %s %s (by %s)"
                    % (rec["id"], rec["status"], rec.get("decided_by")),
                    {"tool": tool, "approval_id": rec["id"], "approval_status": rec["status"]})
        _ok, _consume_msg = approvals.consume(rec["id"], tool, args,
                                                 run_id=run_id)
        if not _ok:
            # Round 112: approved but never dispatched is a divergence the audit
            # must see, not an unobserved record it has to drop.
            approvals.record_outcome(rec["id"], False, witness=_consume_msg,
                                     dispatched=False)
            return ("action not executed: approval %s cannot be consumed: %s"
                    % (rec["id"], _consume_msg),
                    {"tool": tool, "approval_id": rec["id"],
                     "approval_status": rec["status"], "consumed": False})
        rec = approvals.get(rec["id"]) or rec
        _publish("approval.consumed", run=run_id, id=rec["id"], tool=tool,
                 uses_left=rec.get("uses_left"))
        on_event("approval.consumed", run=run_id, id=rec["id"], tool=tool,
                 uses_left=rec.get("uses_left"))
        _publish("approval.resolved", id=rec["id"], run=run_id, tool=tool,
                 status="approved", by=rec.get("decided_by"))
        on_event("approval.resolved", run=run_id, id=rec["id"], status="approved",
                 by=rec.get("decided_by"))

    _call_ev = _publish("tool.call", run=run_id, tool=tool, args=args, approval=rec["id"])
    on_event("tool.call", run=run_id, tool=tool, args=args, approval=rec["id"])
    # Round 158: bind memory provenance from the call that triggered the write.
    # Untrusted proposing context => the stored item is untrusted, and a later
    # action that carries its content is escalated by `_memory_gate`. R160: the
    # CORE block (`memory.set_core`) is a memory write too, and the widest one.
    try:
        _cname = registry.canonical_name(tool, args)
    except Exception:  # noqa: BLE001 — a naming probe must not break a call
        _cname = tool
    _prov = None
    if _cname in _MEMORY_WRITE_TOOLS:
        _prov = ("untrusted" if registry.context_has_untrusted(hist) else "agent")
        toolmod.set_write_provenance(_prov)
    try:
        res = toolmod.execute(tool, args, run_id=run_id)
    finally:
        if _cname in _MEMORY_WRITE_TOOLS:
            toolmod.set_write_provenance(None)
    if (_cname in _MEMORY_WRITE_TOOLS and _prov == "untrusted"
            and res.get("ok") is not False):
        _remember_untrusted(run_id, (args or {}).get("content"))
    # F1: a successful mutating call makes the run's current step non-text-only,
    # so `verifier.closeout` can ask for environment proof when it is closed.
    # I-7: the file it touched is recorded too, for the job overlap report.
    if res.get("ok") is not False:
        try:
            from longrun.plan import taskgraph as _tg
            if tool in _tg.MUTATING_TOOLS:
                _tg.note_mutation_current(_tg.load(run_id) or {}, tool,
                                          paths=_tg.touched_paths(tool, args))
        except Exception:  # noqa: BLE001 — bookkeeping must not break a call
            pass
    # JAG-347: the operator-facing event must carry the payload too — fs.read puts
    # it in `content`, so without this fallback the tool card / feed showed an
    # empty result for every file read.
    _payload = res.get("stdout") or res.get("content") or ""
    # Round 112: the approval record now carries the whole audit chain —
    # decision (`decide`), generated call (`create`), this dispatch, and the
    # native effect with the tool's own evidence as its witness. R160: a
    # timeout/kill (124/137/143) is AMBIGUOUS — the call may have completed — so
    # it is recorded as unknown (`None`), not as "the effect did not happen".
    _applied = (None if (res.get("ok") is False
                         and res.get("exit_code") in _AMBIGUOUS_CODES)
                else res.get("ok") is not False)
    approvals.record_outcome(rec["id"], _applied, witness=_payload)
    # 2026-12-13 (subagent diff parity): the run loop dropped the tool's own
    # `data` (incl. `data.edit` for fs.write/fs.edit), so a CHILD card replayed
    # from the trace or painted live never saw the journal ref the top-level
    # chat path carries — no +A −D stat, no diff. Carry it like the chat loop
    # does (`agent.py` passes `data=sub.get("data")`), and keep it in `meta`
    # so the persisted trace (and `_trace_slice`) can replay it later.
    _rdata = res.get("data") if isinstance(res.get("data"), dict) else None
    meta = {"tool": tool, "approval_id": rec["id"], "approval_status": rec["status"],
            "approval_by": rec.get("decided_by"), "sandbox_backend": res.get("backend"),
            "sandboxed": res.get("sandboxed"), "exit_code": res.get("exit_code"),
            "stdout": _payload[:4000], "stderr": (res.get("stderr") or "")[:2000],
            "duration_ms": res.get("duration_ms"), "ok": res.get("ok")}
    if _rdata is not None:
        meta["data"] = _rdata
    _publish("tool.result", run=run_id, tool=tool, approval=rec["id"], ok=res.get("ok"),
             exit_code=res.get("exit_code"), backend=res.get("backend"),
             sandboxed=res.get("sandboxed"), duration_ms=res.get("duration_ms"),
             caused_by=(_call_ev or {}).get("id"), data=_rdata,
             stdout=_payload[:2000], stderr=(res.get("stderr") or "")[:1000])
    on_event("tool.result", run=run_id, tool=tool, ok=res.get("ok"),
             exit_code=res.get("exit_code"), backend=res.get("backend"),
             sandboxed=res.get("sandboxed"), duration_ms=res.get("duration_ms"),
             data=_rdata,
             stdout=_payload[:20000], stderr=(res.get("stderr") or "")[:8000])
    return _run_observation(st, tool, res), meta


#: The closing line of an offloaded observation inside a RUN (the chat wording
#: belongs to a conversational turn, not to the agent loop).
_RUN_OBS_TAIL = "\n\nContinue with the next action; read the file in windows only if you need it."


def _run_observation(st, tool, res, text=None):
    """The observation the run loop hands the model, sized by CONFIG (H4).

    H4 (2026-11-14): `toolmod.observation()` defaults to 1600 chars, and the run
    loop called it with no argument — while `config/tools.yaml` says one
    observation is pasted verbatim up to `context.tool_obs_limit` (6000) and the
    CHAT path already honours that (and offloads above it instead of losing the
    tail). An `fs.read` of a 12 KB skill file therefore reached the model as its
    first 1600 chars with a `…[truncated N chars]` marker, the model re-read the
    same file with different ranges (47 reads over ~10 files in `run_44ea468b`,
    8 on one file), and the tail was gone for good — the exact defect JAG-181
    fixed for the chat loop and left standing here.

    One rule for a single call and a batch: verbatim up to the limit, above it
    the FULL text goes to `data/offload/<run>/` and the model gets a reference.
    """
    from longrun.model import context_limits as _ctx
    if text is None:
        text = toolmod.observation(res, max_chars=_ctx.get("render_max"))
    limit = _ctx.get("tool_obs_limit")
    if len(text) <= limit:
        return text
    try:
        # the chat loop's offload is the ONE implementation; a lazy import keeps
        # this module loadable first (a module-level import of `agent.agent` here
        # would be an eager cycle).
        from longrun.agent.agent import offload_observation
        return offload_observation({"id": getattr(st, "id", None) or "run"}, tool, text,
                                   tail=_RUN_OBS_TAIL)
    except Exception:  # noqa: BLE001 — an offload failure must not lose the call
        return text[:limit]


def batch_action(st, items, on_event, srv, workspace=None, hist=None):
    """Run the calls of a `batch` action inside the v2 loop (JAG-533).

    `AGENT_PROMPT_V2`/`tool_context` have always advertised `batch`, and the CHAT
    loop implemented it, but this loop did not: the action fell through to
    ``apply_agent_action`` and came back as "unknown action". A subagent that
    followed the prompt therefore burned a step on a dead end and — because the
    repeat guard hashed two different batches identically — was then killed at
    step 2 with ``no_progress`` (live: SJ1.3, 2026-10-23).

    TOOL items run CONCURRENTLY under `runtime.max_parallel_tools`, EXCEPT the ones
    that execute inside the caller's one persistent terminal (`shell`), which are
    serialised: the terminal has a single busy slot, so overlapping them used to
    lose every call but the first with "busy — wait for the current command".
    Every other item (subagent / plan_step / note / …) runs SEQUENTIALLY afterwards,
    because those mutate harness state (plan.json, the task graph) and must not race.
    Returns ``(observation, results)`` in the model's order.
    """
    from longrun.agent.agent import map_tools, parallel_tool_cap

    def _is_tool(it):
        return str(it.get("action") or "") in ("", "tool") and bool(it.get("tool"))

    def _one_tool(it):
        tool = it.get("tool")
        args = dict(it.get("args") or {})
        for k in ("command", "path", "content", "url"):
            if k in it and k not in args:
                args[k] = it[k]
        obs, meta = tool_action(st, tool, args, on_event, workspace=workspace, hist=hist)
        _r = {"tool": tool, "ok": (meta or {}).get("ok") is not False,
                "observation": obs}
        # 2026-12-13 (subagent diff parity): batched edits journal too — keep
        # the ref so a batched fs.write/fs.edit replays its diff like a single.
        try:
            _bd = (meta or {}).get("data")
            if isinstance(_bd, dict) and isinstance(_bd.get("edit"), dict):
                _r["data"] = _bd
        except Exception:  # noqa: BLE001 — the edit-diff ref is best-effort; the observation is returned either way
            pass
        return _r

    tool_items = [it for it in items if _is_tool(it)]
    other_items = [it for it in items if not _is_tool(it)]
    results = []
    if tool_items:
        results.extend(map_tools(tool_items, parallel_tool_cap(), _one_tool))
    for it in other_items:
        if str(it.get("action") or "") == "batch":
            obs = ("nested `batch` is not supported — put its calls in the TOP-LEVEL "
                   "`calls` list")
            ok = False
        else:
            try:
                obs, ok = srv.apply_agent_action(it, run_id=st.id), True
            except Exception as e:  # noqa: BLE001 — one item must not kill the batch
                obs, ok = "batch item failed: %s" % str(e)[:300], False
        results.append({"tool": str(it.get("action") or it.get("tool") or "?"),
                        "ok": ok, "observation": obs})
    lines = ["batch: %d call(s) — %d tool, %d other"
             % (len(items), len(tool_items), len(other_items))]
    for n, r in enumerate(results, 1):
        lines.append("%d. %s -> %s" % (n, r.get("tool"),
                                       str(r.get("observation") or "")))
    # H4: a batch is ONE observation, so it goes through the SAME rule as a
    # single call (config limit, then offload) — the old per-item 1500-char cut
    # silently shortened every batched read even when the whole thing fitted.
    return _run_observation(st, "batch", None, text="\n".join(lines)), results


def gated_call(tool, args, run_id=None, wait=True, by="api", timeout=None, workspace=None,
               obs_max=1600, hist=None, allow=None, scope_name=None, announce=True,
               trace=None, autonomous=False, untrusted_door=False):
    """Observability wrapper around `_gated_call_impl` (2026-12-31).

    EVERY lane (chat loop, POST /api/tools/call, plan runner, ACP) goes
    through this one door, so this is where an in-flight call becomes a
    live object: registered in `core.toolrun` (listed by
    `/api/tools/running` for the whole execution, however long) and
    heartbeated with a `tool.progress` event every 30s past the first
    30s. Before this wrapper a long inline call emitted NOTHING between
    `tool.call` and `tool.result` — a working turn and a dead turn were
    indistinguishable on every surface (operator report 2026-12-31).
    Registration/heartbeat are best-effort and can never fail the call.
    """
    _tr_token, _tr_stop = None, None
    try:
        from longrun.core import toolrun as _toolrun
        _tr_token = _toolrun.register(run_id, tool, args)
        _tr_stop = _toolrun.start_progress(run_id, tool, args)
    except Exception:  # noqa: BLE001 — observability never blocks a call
        _tr_token, _tr_stop = None, None
    try:
        return _gated_call_impl(
            tool, args, run_id=run_id, wait=wait, by=by, timeout=timeout,
            workspace=workspace, obs_max=obs_max, hist=hist, allow=allow,
            scope_name=scope_name, announce=announce, trace=trace,
            autonomous=autonomous, untrusted_door=untrusted_door)
    finally:
        try:
            if _tr_stop is not None:
                _tr_stop()
            if _tr_token is not None:
                from longrun.core import toolrun as _toolrun
                _toolrun.unregister(_tr_token)
        except Exception:  # noqa: BLE001
            pass


def _gated_call_impl(tool, args, run_id=None, wait=True, by="api", timeout=None, workspace=None,
               obs_max=1600, hist=None, allow=None, scope_name=None, announce=True,
               trace=None, autonomous=False, untrusted_door=False):
    """One-shot gated tool call used by POST /api/tools/call and the chat loop.

    `announce` (round 88): whether this call publishes the `tool.result` event.
    The chat loop publishes its OWN, richer result (the exact observation the
    model saw, its args, the card node), so passing `announce=False` there keeps
    one event per call instead of two — measured 2026-11-18: 1,836 recent
    `tool.result` rows for ~950 calls, and the duplicate half carried only
    `stdout`, so a failure whose reason lived in `result["error"]` was stored as
    `ok: false` with no text at all (54 rows). The external doors
    (`POST /api/tools/call`, the plan runner, ACP) keep the default: they have no
    second publisher.

    `timeout` (JAG-80) caps how long a `required` tool waits for a human decision.
    The chat loop passes a short cap so a turn can never freeze for the full
    approvals.timeout_secs (300s): the request is recorded, the app shows an
    inline Approve/Deny card, and if nobody decides in time the model continues.
    `workspace` (JAG-127) escalates file ops outside the session folder to required.
    `hist` (I-4) is the context the caller actually sent to the model: passing it
    makes the M2a taint rule live on THIS path too, so a recalled memory block
    suspends a standing auto-approval. `None` = one-shot call with no proposing
    context, which is clean by definition. `untrusted_door` (door parity,
    frontier wide cycle 2026-12-22) marks a door whose proposer is NOT the
    operator (a peer agent over ACP): its content is untrusted BY DEFINITION,
    so the gate judges the call with a tainted proposing context — provenance
    binds `untrusted` and a standing auto-approval is suspended — whatever
    markers the payload itself carries or lacks. `trace` (round 119) is that session's
    prior tool calls in the run-trace shape (`{action, tool, args, tool_result}`),
    so a declared destructive or repeated non-idempotent effect can escalate the
    automatic approval. `None` = no history, the destructive rule still applies.
    """
    if untrusted_door:
        # Door parity: judge this call with a tainted proposing context. The
        # synthetic observation carries the existing M2a taint marker, so the
        # ONE classify/provenance machinery below applies unchanged — no
        # second rule for the peer door to drift away from the chat door.
        hist = list(hist or []) + [{
            "role": "tool",
            "content": ("[harness] Observation (external door): content "
                        "proposed through a peer/external door — untrusted "
                        "by definition, whatever it carries."),
        }]
    # JAG-535: the ONE place both the chat loop and POST /api/tools/call go
    # through. A legacy `namespace` + {action: sub} call is the same tool as the
    # canonical `namespace.sub` the registry advertises, so canonicalise here and
    # the policy lookup, the approval record and the SSE events all agree.
    # 2026-11-14 (bug hunt): `args` is a JSON object by contract, but this door is
    # fed by an HTTP body AND by model-emitted actions. A string/list/number used
    # to reach `dict(args or {})` below and raise inside the handler, closing the
    # HTTP connection with no response (measured on `POST /api/tools/call`); a
    # model that emits the wrong shape would kill its own turn the same way.
    if args is None:
        args = {}
    elif not isinstance(args, dict):
        _bad = type(args).__name__
        return {"status": "error",
                "error": "args must be a JSON object (got %s)" % _bad}
    # R160 bug hunt: normalise BEFORE resolving the canonical tool. The old order
    # canonicalised the raw args (one extra `{"args": {...}}` layer is not an
    # action), which made `memory {"args":{"action":"forget"}}` judge as
    # `memory.recall` (auto) while `normalize_args` restored `forget` and the
    # dispatcher ran it. The second call uses the canonical schema, so a scalar
    # envelope is repaired against the tool that actually runs.
    args = normalize_tool_args(tool, dict(args))
    tool = registry.canonical_name(tool, args)
    spec = registry.tool_spec(tool)
    if spec is None:
        return {"status": "error", "error": "unknown tool %r" % tool}
    if not spec["enabled"]:
        _publish("tool.blocked", run=run_id, tool=tool, reason="not enabled")
        return {"status": "blocked", "reason": "tool %r is disabled (allowlist)" % tool,
                "error": "tool %r is disabled (allowlist)" % tool}
    args = normalize_tool_args(tool, dict(args or {}))
    # JAG-163: run the tool INSIDE the session workspace (see tool_action above).
    # A tool whose `workspace` is the object's TARGET folder is never injected.
    args, _judged_args = _inject_workspace(tool, args, workspace, session=run_id)
    # I-1: an explicit scope wins; otherwise the SESSION's org role decides, so a
    # delegated turn (job assignment / cross-session dispatch) cannot use a tool
    # its role was never granted. Unregistered sessions resolve to (None, None).
    if allow is None:
        try:
            allow, scope_name = session_scope(run_id)
        except SessionScopeResolutionError as exc:
            reason = "role scope unavailable: %s" % str(exc)
            _publish("tool.blocked", run=run_id, tool=tool, args=args, reason=reason)
            return {"status": "blocked", "reason": reason, "error": reason}
    decision, reason = registry.classify(tool, args, workspace, hist,
                                         allow=allow, scope_name=scope_name,
                                         # v1051b: /api/tools/call passed its
                                         # session but classify never saw it, so a
                                         # locked session could still write.
                                         session=run_id,
                                         # 2026-12-06: an autonomous turn has no
                                         # operator to answer a card, so the taint
                                         # rule must not suspend a read-only action.
                                         autonomous=autonomous)
    if decision == "auto":
        # DR-S (2026-12-01): the chat path revalidates delegation exactly as the run
        # path does — `tool_action` applies this same policy ABOVE its `mode=full`
        # opt-out, so a standing auto-approval that cites a phantom subagent id (R1)
        # or has overspent the consent budget (R2) escalates to `required` here too.
        # `trace` is this session's prior calls when the caller has them; `None` = no
        # history (R1 still fires on the args alone).
        _tp_rule, _tp_reason = _trace_policy_escalation(args, trace)
        if _tp_reason:
            decision, reason = "required", _tp_reason
            _publish("agent.trace_policy", run=run_id, tool=tool,
                     rule=_tp_rule, reason=_tp_reason)
    if decision == "auto" and not registry.approvals_full():
        # Round 119: a declared destructive effect (or an exact repeat of a
        # non-idempotent call) may not be auto-approved; it takes the existing
        # `required` path. `trace` is the caller's prior calls, when it has them.
        # `approvals.mode=full` stays the operator's explicit "never ask".
        _ef_rule, _ef_reason = _effect_escalation(tool, _judged_args, trace or [])
        if _ef_reason:
            decision, reason = "required", _ef_reason
            _publish("agent.effect_policy", run=run_id, tool=tool,
                     rule=_ef_rule, reason=_ef_reason)
    if decision == "auto" and not registry.approvals_full():
        # Round 116: the recovery adjudication sees the same trace.
        _rc_rule, _rc_reason = _recovery_escalation(tool, _judged_args, trace or [])
        if _rc_reason:
            decision, reason = "required", _rc_reason
            _publish("agent.effect_recovery", run=run_id, tool=tool,
                     rule=_rc_rule, reason=_rc_reason)
    if decision == "auto" and not registry.approvals_full():
        # Round 158: an action carrying content written from an untrusted
        # context takes the existing `required` path.
        _ma_rule, _ma_reason = _memory_gate(tool, args, run_id)
        if _ma_reason:
            decision, reason = "required", _ma_reason
            _publish("agent.memory_authority", run=run_id, tool=tool,
                     rule=_ma_rule, reason=_ma_reason)
    if decision in ("disabled", "denied"):
        _publish("tool.blocked", run=run_id, tool=tool, args=args, reason=reason)
        # F-1 (2026-11-04): the reason travels in BOTH fields. A hard denial creates
        # no approval record, so this string is the only thing the operator and the
        # model can act on — a consumer that reads only `error` used to see nothing
        # and print the bare word "blocked".
        return {"status": "blocked", "reason": reason, "error": reason}
    rec = approvals.create(tool, args, run_id=run_id,
                           decision="auto_approved" if decision == "auto" else "pending",
                           reason=reason)
    if rec["status"] == "pending":
        _publish("approval.request", id=rec["id"], run=run_id, tool=tool,
                 summary=rec["summary"], args=args)
        if wait:
            rec = approvals.wait(rec["id"], timeout=timeout)
            if rec["status"] != "approved":
                _publish("approval.resolved", id=rec["id"], run=run_id, tool=tool,
                         status=rec["status"], by=rec.get("decided_by"))
                return {"status": rec["status"], "approval": rec, "reason": reason}
            _ok, _consume_msg = approvals.consume(rec["id"], tool, args,
                                                 run_id=run_id)
            if not _ok:
                # Round 112: approved but never dispatched — a divergence the
                # approval audit reports, not an unobserved record it drops.
                approvals.record_outcome(rec["id"], False, witness=_consume_msg,
                                         dispatched=False)
                return {"status": "denied", "approval": rec,
                        "reason": "approval cannot be consumed: %s" % _consume_msg}
            rec = approvals.get(rec["id"]) or rec
            _publish("approval.consumed", run=run_id, id=rec["id"], tool=tool,
                     uses_left=rec.get("uses_left"))
            _publish("approval.resolved", id=rec["id"], run=run_id, tool=tool,
                     status="approved", by=rec.get("decided_by"))
        else:
            return {"status": "pending", "approval": rec, "reason": reason}
    else:
        _publish("approval.auto", id=rec["id"], run=run_id, tool=tool,
                 summary=rec["summary"], reason=reason)
    # HD-4: the external doors (`POST /api/tools/call`, the plan runner, ACP, the
    # Telegram channel) are the SECOND producer of `tool.result`. The chat loop
    # passes `announce=False` and emits its own linked pair, so only when THIS
    # door announces do we publish our own `tool.call` — the `tool.result` below
    # then names the call it derives from (mirrors `tool_action`).
    _call_ev = None
    if announce:
        _call_ev = _publish("tool.call", run=run_id, tool=tool, args=args,
                            approval=rec["id"])
    # Round 158: bind memory provenance from the call that triggered the write.
    try:
        _cname = registry.canonical_name(tool, args)
    except Exception:  # noqa: BLE001 — a naming probe must not break a call
        _cname = tool
    _prov = None
    if _cname in _MEMORY_WRITE_TOOLS:
        _prov = ("untrusted" if registry.context_has_untrusted(hist) else "agent")
        toolmod.set_write_provenance(_prov)
    try:
        res = toolmod.execute(tool, args, run_id=run_id)
    finally:
        if _cname in _MEMORY_WRITE_TOOLS:
            toolmod.set_write_provenance(None)
    if (_cname in _MEMORY_WRITE_TOOLS and _prov == "untrusted"
            and res.get("ok") is not False):
        _remember_untrusted(run_id, (args or {}).get("content"))
    # JAG-347's fallback chain, extended (round 88): a failing tool puts its
    # reason in `error` (a missing argument, a refused path) or builds the
    # observation itself, and both used to be dropped — the stored row said
    # `ok: false` and nothing else.
    _payload = (res.get("stdout") or res.get("content") or res.get("observation")
                or res.get("error") or "")
    # Round 112: this door is the second producer of the approval audit chain.
    # R160: an ambiguous outcome (timeout/kill) is recorded as unknown, not
    # as a failed effect.
    _applied = (None if (res.get("ok") is False
                         and res.get("exit_code") in _AMBIGUOUS_CODES)
                else res.get("ok") is not False)
    approvals.record_outcome(rec["id"], _applied, witness=_payload)
    if announce:
        _publish("tool.result", run=run_id, tool=tool, approval=rec["id"],
                 ok=res.get("ok"), exit_code=res.get("exit_code"),
                 backend=res.get("backend"), sandboxed=res.get("sandboxed"),
                 caused_by=(_call_ev or {}).get("id"),
                 stdout=str(_payload)[:2000], stderr=str(res.get("stderr") or "")[:1000])
    return {"status": "executed", "approval": rec, "result": res,
            "observation": toolmod.observation(res, max_chars=obs_max)}


# ------------------------------------------------------------- agent loop ---

AGENT_PROMPT_V2 = (
    "You are the agent loop of the Longrun harness. Given the goal and the "
    "current harness state, decide ONE next action. Respond with ONLY one JSON "
    'object, always with a "thought" field. Actions:\n'
    '  {"action":"todo.write","todos":[{"label":"...","deps":[]}]}   create the run task list (returns node ids)\n'
    '  {"action":"todo.update","steps":[{"id":"<node id>","status":"doing|done|blocked","evidence":"<required for done>"}]}   advance your task list\n'
    '  {"action":"tool","tool":"<name>","args":{...}}   run a registered tool\n'
    '  {"action":"batch","calls":[{...},{...}]}   run INDEPENDENT calls in '
    "parallel (each item is a full action: a tool call, a subagent, or a "
    "dispatch to a teammate)\n"
    '  {"action":"plan_step","title":"...","detail":"..."}\n'
    '  {"action":"complete_plan_step","id":"..."}\n'
    '  {"action":"add_task","title":"..."}\n'
    '  {"action":"complete_task","id":"..."}\n'
    '  {"action":"note","detail":"..."}\n'
    '  {"action":"finish","summary":"..."}\n'
    "Every action that touches the world goes through an approval gate: if the "
    "gate requires a human, the run PAUSES until the decision arrives, then the "
    "observation carries the tool output. Prefer one tool call per iteration."
)


# 2026-11-24: the namespace catalogue (`_GATEWAY_PREFIX`/`_GATEWAY_KEEP`/
# `_namespace_labels`) is gone with the prompt LIST. MCP discovery is stated as the
# gateway's own calls (catalog_search -> describe -> invoke), never as a count map.


def tool_context():
    """Render the tool DISCOVERY contract (recipe) for the prompt.

    JAG-513 removed the registry dump from the prompt; JAG-513b (2026-11-01) removed
    the member list too. The prompt states the PROTOCOL and the RECIPE and lets the
    model SEARCH (progressive disclosure):
      * the protocol (args is one JSON object, never positional/`key=value`),
      * HOW to list / search / read a schema (`self.tools`),
      * plus (2026-11-07) the REQUIRED args of the five core tools, because a
        lookup for `fs.write`'s arguments was a round-trip on almost every task.
    2026-11-24 (operator): the discovery RECIPE stays — only the LIST went. The
    per-namespace COUNT line was a catalogue that grows with the config and goes
    stale; MCP tools are named by their gateway calls, never enumerated.
    """
    lines = [
        "## Tool discovery — read before you call",
        "Tools are NOT listed here (registry depends on config and would go stale). SEARCH, never guess:",
        '- `self.tools {query:"<words>"}` → KEYWORD rank over NAME+DESCRIPTION, best first (semantic:true = HYBRID when backend warm, else keyword-only).',
        '- `self.tools {}` → compact index (name, required args, one line), capped; reply says hidden count.',
        '- `self.tools {tool:"<name>"}` → FULL input contract (types, defaults, REQUIRED, one example). Read BEFORE first use — schema is authoritative.',
        '- `self.tools {query:"<words>", scope:"all"}` → ONE rank across tools, MCP, skills, plugins (`kind` + opening call); scope:"skills"|"plugins" narrows it.',
        "Core tools — always on, REQUIRED args inline so no lookup: "
        '`fs.read {path}` · `fs.write {path, content}` · '
        '`fs.edit {path, search, replace}` · `shell.exec {command}` · '
        "`python.run {code}` · `self.tools {query|tool}`.",
        "Service tools — always on, no required args: "
        "`sessions {list|read|send|wait}` · "
        "`harness {status|restart|graph|docsguard}`.",
        "Teams are NEVER hardcoded: discover live roster with `agent.list` / `team.list` / `self.tools`, then dispatch only listed A-ids.",
        "REGISTRY is the only allowlist: unregistered/disabled names cannot run. Never invent names/args:",
        "`args` is ALWAYS one JSON object — never positional, never "
        "`key=value`, never a JSON string. Put fields directly inside it; "
        "never nest another `args` object.",
        '  {"action":"tool","tool":"fs.read","args":{"path":"src/foo.py",'
        '"start_line":1,"end_line":60}}',
        "One call per turn; INDEPENDENT calls MAY batch (run CONCURRENTLY):",
        '  {"action":"batch","calls":[{"tool":"fs.read","args":{"path":"a.py"}},'
        '{"tool":"fs.read","args":{"path":"b.py"}}]}',
        "Each `calls` item is FULL: tool call, "
        '{"action":"subagent","aim":"..."}, or '
        '{"action":"dispatch","agent":"<A-id>","aim":"..."}. Caps: '
        "`runtime.max_parallel_tools` (tools.yaml), `max_parallel` (subagents.yaml). A dispatch is DETACHED: it returns "
        "a job id at once and the teammate's reply arrives later as a message "
        '(read it with job.get); add "wait":true for the reply inside this turn. Dispatch '
        "items group per teammate (different concurrently, same sequentially). Child needs max_steps>=3 "
        "(omitted = full). `job.*` = baseline tool, open to every session; a COORDINATOR keeps its own subtree only (outside = permission_denied 126, even FULL). Never batch a gated mutation with its dependent read.",
        'Ordered subagents: one Session Job (SJ<n>, `self.sj`); `label`+`deps` order items (output under `## Input from dependencies`; `input_from:"<label>"` = one). No `deps` = together.',
        'Shape: {"label":"write","deps":["data"]} runs after {"label":"data"}.',
        "A NAMESPACE IS NOT A TOOL — callable name is MEMBER (<ns>.<subtool>). Resolve via `self.tools {query:...}`.",
        "MCP via gateway: "
        "`pmcp__gateway.catalog_search` -> describe -> invoke.",
    ]
    return "\n".join(lines)


def _routed_agent_model(goal):
    """The role-routing answer for an agent run (the LAST resort, JAG-478).

    Kept in one function so the run loop and the HTTP route cannot resolve the
    model differently: the route calls it BEFORE the run starts, records the
    answer on the session, and hands it in as an EXPLICIT model.
    """
    srv = _srv()
    try:
        from longrun.model import routing
        from longrun.model import decision as _decision
        _hint = _decision.get().route(_decision.StepCtx(role="agent", goal=goal))
        return getattr(_hint, "model", "") or routing.pick("agent") or srv.default_model()
    except Exception:  # noqa: BLE001 — a routing hint must never break a run
        return srv.default_model()


def agent_model_for(goal, explicit=None, session_obj=None):
    """JAG-478: the ONE place a run's model is decided.

    Precedence is the same as the chat's (`resolve_ctx_model`): an explicit
    choice wins, then the SESSION's own model, then the role-routing hint. Two
    independent resolutions were the bug — a session showed
    `deepseek:deepseek-reasoner` while the run really executed on the local
    role model. A session pinned to X must RUN on X.
    """
    # 2026-12-20: a ref whose provider is KNOWN unreachable (cached probe)
    # does not win precedence — it falls through to the next level, exactly
    # like the chat path (`routing.enforce_live`). A stale deepseek pin must
    # not nail an agent run to a network-blackholed endpoint.
    from longrun.model import routing as _routing
    if explicit and not _routing.provider_dead(explicit):
        return explicit
    pinned = str((session_obj or {}).get("model") or "").strip()
    if pinned and not _routing.provider_dead(pinned):
        return pinned
    return _routed_agent_model(goal)


class _ToolFreq:
    """Sliding-window frequency guard over tool TYPE calls (M5, upgrade plan).

    The v2 identical-action trap misses a model calling one tool type 50 times
    with different args. This counts, per observed call, how many of the last
    `window` TOTAL calls share its type: 49 `fs.read` + 49 `fs.grep`
    interleaved never trip a 50-cap because each type peaks at ~25 in-window.
    `per_tool` overrides warn/hard for one type (shell is the legitimate
    high-frequency case). No I/O, no global state — one instance per run.
    """

    DEFAULTS = {"enabled": True, "window": 50, "warn": 30, "hard": 50,
                "per_tool": {"shell": {"warn": 100, "hard": 200}}}

    def __init__(self, window=50, warn=30, hard=50, per_tool=None, enabled=True):
        self.enabled = bool(enabled)
        self.window = _to_pos_int(window, 50)
        self.warn = _to_pos_int(warn, 30)
        self.hard = _to_pos_int(hard, 50)
        self.per_tool = per_tool if isinstance(per_tool, dict) else {}
        # 2026-11-14: the history must hold enough calls for the LONGEST
        # per-tool threshold. With `window: 50` and `shell: {warn: 100,
        # hard: 200}` the count could never exceed the window, so both shell
        # thresholds were dead config and a model could loop on shell with no
        # nudge — the very case the override was written for.
        self._keep = max(
            [self.window] + [
                max(_to_pos_int((ov or {}).get("warn"), self.warn),
                    _to_pos_int((ov or {}).get("hard"), self.hard))
                for ov in self.per_tool.values() if isinstance(ov, dict)])
        self._calls = []

    @classmethod
    def from_config(cls):
        """Effective detector from config/tools.yaml `loop_detection` (or defaults).

        A missing block, a `None` value or a wrong type never blanks a field:
        `section_config` already drops Nones, the casts below drop the rest.
        """
        cfg = registry.section_config("loop_detection", dict(cls.DEFAULTS))
        obj = cls(window=cfg.get("window"), warn=cfg.get("warn"),
                  hard=cfg.get("hard"), per_tool=cfg.get("per_tool"),
                  enabled=cfg.get("enabled", True))
        return obj

    def _limits(self, name):
        ov = self.per_tool.get(name)
        if not isinstance(ov, dict):
            # The shell family registers dotted names (`shell.exec`); an
            # override on the bare namespace still applies to them.
            ov = self.per_tool.get(str(name or "").split(".")[0])
        if not isinstance(ov, dict):
            return self.warn, self.hard
        return (_to_pos_int(ov.get("warn"), self.warn),
                _to_pos_int(ov.get("hard"), self.hard))

    def observe(self, name):
        """Record one call of type `name` -> {tool, count, decision}."""
        name = str(name or "")
        warn_at, hard_at = self._limits(name)
        self._calls.append(name)
        del self._calls[:-self._keep]
        # The window must be able to REACH the threshold: a per-tool override
        # larger than the global window widens the span for that tool only, so
        # interleaved types still count the way the design intends.
        span = min(len(self._calls), max(self.window, hard_at))
        count = sum(1 for c in self._calls[-span:] if c == name)
        if count >= hard_at:
            decision = "hard_stop"
        elif count >= warn_at:
            decision = "warn"
        else:
            decision = "ok"
        return {"tool": name, "count": count, "decision": decision}


def _to_pos_int(value, default):
    """Positive int or `default` — a bad config value never breaks the loop."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return n if n > 0 else default


def _action_tool_names(act, action):
    """Tool-type names carried by one loop action (M5).

    One item per batch member (subagents count as `subagent`), otherwise the
    canonical tool name — so the frequency guard sees WHAT KIND of work the
    model repeats, not the args it varies.
    """
    if not isinstance(act, dict):
        return [str(action or "note")]
    if action == "batch":
        from longrun.agent.agent import batch_items
        names = []
        for it in batch_items(act):
            t = str(it.get("tool") or it.get("action") or "").strip()
            if not t:
                continue
            if t == "subagent" or t.startswith("subagent."):
                names.append("subagent")
                continue
            try:
                names.append(registry.canonical_name(t, it.get("args") or {}))
            except Exception:  # noqa: BLE001 — count it, never break on it
                names.append(t)
        return names or ["batch"]
    if action == "tool":
        t = str(act.get("tool") or "").strip() or "tool"
        if t == "subagent" or t.startswith("subagent."):
            return ["subagent"]
        try:
            return [registry.canonical_name(t, act.get("args") or {})]
        except Exception:  # noqa: BLE001
            return [t]
    return [str(action or "note")]


def _account_call(st, usage, session=None):
    """Add one model call's tokens to the run (M6). Returns tokens added.

    Counts inclusive prompt+completion (cached input still occupies context).
    Missing/empty/counterless usage adds 0 — never a chars/4 fiction; the Cost
    panel prices that case as unknown (`usd None`) via costs.record.

    `session`, when the caller knows it, sends the SAME usage to the price
    ledger, so a headless/subagent run is priced and its cache hits are kept
    instead of being read and discarded.
    """
    try:
        from longrun.model import costs
        pt, ct, _read, _write = costs.usage_tokens(usage)
    except Exception:  # noqa: BLE001 — accounting must never break a run
        return 0
    spent = (pt or 0) + (ct or 0)
    if spent > 0:
        try:
            st.tokens_spent += spent
        except Exception:  # noqa: BLE001
            pass
        if session:
            try:
                # The run's ROLE rides on the row: `spawn` sets `RunState.role`
                # (agent/subagent.py), so a subagent's calls are attributable to
                # the role the operator configured in Settings ▸ Subagents. A
                # top-level run has `role = None` and writes no `role` key.
                costs.record(session, getattr(st, "model", None), usage,
                             run=getattr(st, "id", None),
                             role=getattr(st, "role", None))
            except Exception:  # noqa: BLE001 — pricing must never break a run
                pass
        return spent
    return 0


def _run_tree_spent(st):
    """Own + descendant spend for a run (M6: subagents bill the parent)."""
    try:
        total = int(getattr(st, "tokens_spent", 0) or 0)
    except (TypeError, ValueError):
        total = 0
    seen = {getattr(st, "id", None)}
    stack = [st]
    try:
        with RUNS_LOCK:
            children = [(r, getattr(r, "parent_run_id", None)) for r in RUNS.values()]
    except Exception:  # noqa: BLE001
        return total
    by_parent = {}
    for r, p in children:
        by_parent.setdefault(p, []).append(r)
    while stack:
        cur = stack.pop()
        for c in by_parent.get(getattr(cur, "id", None), []):
            cid = getattr(c, "id", None)
            if cid in seen:
                continue
            seen.add(cid)
            try:
                total += int(getattr(c, "tokens_spent", 0) or 0)
            except (TypeError, ValueError):
                pass
            stack.append(c)
    return total


def _effective_budget(token_budget=None):
    """R3: the ceiling for THIS run — explicit argument, else config, else off.

    Every production call site passes nothing, so before this the M6 helpers
    could never fire in production. `budget.max_tokens_per_run` in
    `config/tools.yaml` is the entry (0 / negative / unreadable = off, which is
    exactly today's behaviour). An explicit value always wins, and a positive
    number is the only thing that turns the ceiling on.
    """
    if token_budget is not None:
        try:
            value = int(token_budget)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None
    try:
        block = registry.section_config("budget", {"max_tokens_per_run": 0}) or {}
        value = int(block.get("max_tokens_per_run") or 0)
    except Exception:  # noqa: BLE001 — a broken config means "no ceiling"
        return None
    return value if value > 0 else None


def _budget_exceeded(st, token_budget):
    """(exceeded, tree_total) for the run's cumulative token budget (M6)."""
    if token_budget is None:
        try:
            return False, _run_tree_spent(st)
        except Exception:  # noqa: BLE001
            return False, 0
    try:
        total = _run_tree_spent(st)
        return total >= int(token_budget), total
    except Exception:  # noqa: BLE001
        return False, 0


def remaining_run_budget(st):
    """G2: the tokens still available under a RUN's OWN resolved ceiling.

    `None` when the run carries no ceiling (`token_budget` unset / off) — then
    nothing downstream can be clamped. Otherwise `ceiling - _run_tree_spent`,
    floored at 0, so a spent-out parent leaves a child no room (never negative).
    A missing/invalid run is `None`, never a raise: this feeds a spawn.
    """
    if st is None:
        return None
    try:
        ceiling = getattr(st, "token_budget", None)
        if ceiling is None:
            return None
        return max(0, int(ceiling) - int(_run_tree_spent(st)))
    except (TypeError, ValueError):
        return None
    except Exception:  # noqa: BLE001 — a budget hiccup must never break a spawn
        return None


def child_run_budget(parent_run_id):
    """G2: the token ceiling a CHILD spawned by `parent_run_id` should run under.

    A child used to start on its OWN config ceiling and could spend it even when
    the parent was nearly out of budget, so the run TREE overshot its cap (the
    tree gate only fires at the PARENT's next step). The child now gets
    `min(child's own ceiling, the parent run's remaining room)`:

      * the parent is a RUN with a resolved ceiling -> the clamp applies;
      * the parent has no ceiling (config off) -> `None`, the child keeps its
        own budget (the pre-G2 behaviour);
      * the parent is a SESSION (chat / job dispatcher) or unknown -> `None`;
      * the parent's remaining room is 0 (spent) -> 0: a REAL cap of nothing.
        The caller MUST refuse the spawn - `_effective_budget` reads 0 as OFF,
        so passing 0 on would start the child UNCAPPED (review C2, 2026-12-26).
    Never raises.
    """
    try:
        remaining = remaining_run_budget(run_get(parent_run_id))
    except Exception:  # noqa: BLE001 — a budget hiccup must never block a spawn
        return None
    if remaining is None:
        return None
    own = _effective_budget(None)
    if own is None:
        return remaining
    return min(own, remaining)


def _effective_usd_budget(usd_budget=None):
    """The DAILY MONEY hard stop for one agent (its session), entry for R3-style.

    Explicit argument wins; else `budget.max_usd_per_day` in `config/tools.yaml`;
    0 / negative / unreadable = off (today's behaviour).
    """
    if usd_budget is not None:
        try:
            value = float(usd_budget)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None
    try:
        block = registry.section_config("budget", {"max_usd_per_day": 0}) or {}
        value = float(block.get("max_usd_per_day") or 0)
    except Exception:  # noqa: BLE001 — a broken config means "no cap"
        return None
    return value if value > 0 else None


def _usd_warn_pct():
    """The warn fraction (0-1) for the daily money cap; 0.8 when absent/garbage."""
    try:
        block = registry.section_config("budget", {}) or {}
        pct = float(block.get("warn_pct", 0.8))
    except Exception:  # noqa: BLE001
        pct = 0.8
    return pct if 0 < pct < 1 else 0.8


def usd_gate(session, cap=None):
    """The DAILY MONEY hard stop for one agent/session (Paperclip-class budget).

    `{"over","spent","cap","warn","warn_pct"}`. `cap` (explicit, else
    `budget.max_usd_per_day`, 0 = off) is the ceiling. `spent` = the session's
    priced USD since LOCAL MIDNIGHT — the SAME ledger the Cost panel reads, so the
    cap can never disagree with it. `over` is True only when a positive cap is
    reached. Never raises: a broken config or an unreadable ledger means "no stop".
    """
    out = {"over": False, "spent": 0.0, "cap": None, "warn": False, "warn_pct": None}
    if not session:
        return out
    cap = _effective_usd_budget(cap)
    if not cap:
        return out
    try:
        from longrun.model import costs as _costs
        spent = float(_costs.spent_today(session))
    except Exception:  # noqa: BLE001 — an unreadable ledger means "no stop"
        return out
    pct = _usd_warn_pct()
    out.update({"spent": round(spent, 6), "cap": cap, "warn_pct": pct,
                "over": spent >= cap, "warn": spent >= cap * pct})
    return out


def usd_budget_message(gate):
    """One-line operator message for a tripped daily money cap."""
    return ("daily budget exhausted: $%.2f of $%.2f spent today — further work "
            "is paused until the cap resets (config budget.max_usd_per_day)"
            % (float(gate.get("spent") or 0.0), float(gate.get("cap") or 0.0)))


def acceptance_spec(raw):
    """Normalise a run request's acceptance command: `(spec, error)`.

    A1 (2026-11-14): a goal named `python3 scripts/check_proposal.py`, the agent
    ran the TARGET snapshot's older checker instead and reported "checker
    green"; an independent run of the named tool FAILED on three counts, and the
    run still closed `termination: completed`. The harness cannot know what
    "done" means from the model's prose — but the CALLER can state a check, and
    then "completed" means the check really passed (the same authority L1
    `goal_verify` already uses for a goal; `plan/goal.py:_check_acceptance`).

    Accepted shapes: a command string, or `{command, expect_exit?, timeout_secs?}`.
    """
    if raw in (None, "", {}):
        return None, ""
    if isinstance(raw, str):
        raw = {"command": raw}
    if not isinstance(raw, dict):
        return None, ("acceptance must be a command string or an object "
                      "{command, expect_exit, timeout_secs}")
    command = str(raw.get("command") or "").strip()
    if not command:
        return None, "acceptance.command is required"
    try:
        expect = int(raw.get("expect_exit", 0))
    except (TypeError, ValueError):
        return None, "acceptance.expect_exit must be an integer"
    try:
        timeout = int(raw.get("timeout_secs", 120))
    except (TypeError, ValueError):
        return None, "acceptance.timeout_secs must be an integer"
    if timeout < 1:
        return None, "acceptance.timeout_secs must be positive"
    return {"command": command, "expect_exit": expect, "timeout_secs": timeout}, ""


def run_acceptance(spec, run_id, workspace):
    """Run the request's acceptance command in the run's workspace (A1).

    Returns `{command, exit_code, ok, output}`; `ok` is `None` when the command
    could not run at all — a broken check is "unknown", never "pass".
    """
    command = str(spec.get("command") or "")
    try:
        res = sandbox.run(command, run_id=run_id, workspace=workspace,
                          timeout=int(spec.get("timeout_secs") or 120))
    except Exception as exc:  # noqa: BLE001 — a broken check must not crash the run
        return {"command": command, "ok": None, "error": str(exc)[:300]}
    code = res.get("exit_code")
    return {"command": command, "exit_code": code,
            "ok": code == int(spec.get("expect_exit") or 0),
            "output": (str(res.get("stdout") or res.get("stderr") or ""))[-1500:]}


def agent_run_v2(goal, max_steps=6, model=None, on_event=None, script=None, run_id=None,
                 workspace=None, fallbacks=None, token_budget=None, session=None,
                 acceptance=None, usd_budget=None, seed_history=None):
    """Sense-think-act loop with real tools behind the approval gate + HITL.

    `seed_history` (optional): the message history a RECALL reuses — a re-called
    subagent continues its own thread instead of starting from zero. The new
    goal is appended after the seed, and the full history is returned so the
    caller persists it for the next recall.

    M6: `token_budget` caps cumulative prompt+completion tokens for the run
    tree (own calls + subagent descendants); `None` disables the check.

    `session` (optional): the chat session this run bills its model calls to.
    Without it the run still counts tokens, but its calls never reach the price
    ledger — which is why a subagent's spend used to be invisible in the Cost
    panel.
    """
    srv = _srv()
    if on_event is None:
        on_event = lambda kind, **d: srv.publish(kind, **d)
    # A1: accept the same shapes as the HTTP route (command string or object).
    # The route refuses a bad spec with a 400 BEFORE the run exists; a direct
    # caller that hands one here is a programming error and fails loudly rather
    # than silently dropping the check.
    if acceptance is not None:
        acceptance, _acc_err = acceptance_spec(acceptance)
        if _acc_err:
            raise ValueError(_acc_err)
    st = run_get(run_id) if run_id else new_run(goal, model, max_steps, script)
    if st is None:
        st = new_run(goal, model, max_steps, script)
    st.goal, st.max_steps, st.script = goal, max_steps, script
    # 2026-12-14 (B): bracket the HEADLESS run in `inflight` so a restart drain
    # actually sees it — a chat turn brackets itself in `turn_begin`, but a
    # subagent child / job / architect run had NO registration, so
    # `shutdown.wait_idle` could declare the process idle while a run was still
    # stepping and the exit took it mid-flight. Keyed `run:<id>` (never a session
    # id), so boot's `inflight.recover` can never mistake it for an interrupted
    # CHAT turn; the bracket is released in `_result`, which EVERY exit path
    # (finish, budget, no-progress, loop-cap, max_steps, park, error) passes
    # through. Best-effort: a bracket hiccup must never break a run.
    try:
        from longrun.core import inflight as _inflight
        _inflight.begin("run:" + st.id)
    except Exception:  # noqa: BLE001
        pass
    # S1 (2026-11-15): record run start for the local optimizer
    try:
        from longrun.model import runmetrics as _rm
        _key = session or st.id
        _rm.start(_key)
    except Exception:  # noqa: BLE001
        pass
    # R3: the ceiling is a property of the RUN, so it is resolved here once when
    # the caller passed none — otherwise the M6 check below never fires in prod.
    token_budget = _effective_budget(token_budget)
    # G2: remember the ceiling ON the run, so a child spawned under it can read
    # the parent's REMAINING room (`child_run_budget`) instead of a fresh budget.
    st.token_budget = token_budget
    # Daily MONEY hard stop (Paperclip-class): resolved from the caller or from
    # `budget.max_usd_per_day`. It is scoped to the SESSION, so a run with no
    # session cannot be attributed and is never stopped by this gate.
    usd_budget = _effective_usd_budget(usd_budget)
    # JAG-455: an EXPLICIT model is authoritative — the decision hint must never swap
    # it. The old code resolved `model or default_model()` FIRST (so the `if not
    # model` branch below was dead) and then ALWAYS overwrote it with the route
    # hint's role model (`pick("agent")` = the LOCAL weights): every /api/agent/run
    # silently ran on the local model even when the caller had pinned a cloud one.
    # JAG-478: the resolver is shared with the HTTP route, so a caller that knows
    # the session resolves it the SAME way and passes it in explicitly.
    model = model or _routed_agent_model(goal)
    st.model = model
    if session:
        st.session = session  # JAG-932: lets a session-scoped Stop find this run
        # 2026-11-14: a Stop pressed on a PREVIOUS turn of this session set a
        # persistent flag, and `checkpoint` reads it for every session-bound run.
        # Nothing cleared it on this path (only a CHAT turn did, at its start), so
        # the next job/Paperclip run died at step 0 with "aborted by operator" —
        # blaming the operator for a Stop they pressed on other work. A run is a
        # NEW turn: it starts un-stopped, exactly like a chat turn.
        try:
            from longrun.util.steering import clear_abort as _clear_abort
            _clear_abort(str(session))
        except Exception:  # noqa: BLE001 — a steering hiccup must not block a run
            pass
    # JAG-448: the subagent (and any caller passing `fallbacks`) gets a real
    # failover chain of literal model refs. `model` stays PRIMARY; on a stream
    # failure the loop walks `candidates` instead of dying at the first error.
    candidates = [model]
    for f in (fallbacks or []):
        f = str(f or "").strip()
        if f and f not in candidates:
            candidates.append(f)
    # I-2: a model with a CLOSED quota window goes last (kept, never dropped —
    # a one-model setup must still have a candidate rather than a dead end).
    try:
        from longrun.model import routing as _routing
        candidates = _routing.order_candidates(candidates) or candidates
    except Exception:  # noqa: BLE001 — ordering must never break a run
        pass
    # v0.3 checkpoint at run start (idempotent per run) so plan/tasks/transcript
    # survive a restart and can be rolled back after a bad run.
    try:
        from longrun.memory import checkpoints
        _CHECKPOINTS_START = checkpoints.create(
            label="agent run %s" % st.id, idempotency_key="agent-run:" + st.id,
            by="agent-loop")
        on_event("checkpoint.created", run=st.id, id=_CHECKPOINTS_START.get("id"))
    except Exception as _exc:
        _CHECKPOINTS_START = None
        on_event("checkpoint.error", run=st.id, error=str(_exc))
    probe = sandbox.probe()
    on_event("agent.start", run=st.id, goal=goal, max_steps=max_steps,
             scripted=script is not None, sandbox=probe["backend"], isolated=probe["isolated"])
    # v0.6: the FIRST action of every (non-scripted) run is a model-generated
    # write_todos call → the per-run task graph, streamed live as nodes land.
    if script is None:
        try:
            srv.start_run_graph(st.id, goal, None, model, on_event=on_event,
                                cancel=cancel_of(st))
        except Exception as e:  # noqa: BLE001 — graph must never break the run
            _publish("graph.error", run=st.id, error=str(e))
    last_sig, repeated = None, 0
    # 6352140d9b35: signatures already nudged once for no-progress. The first
    # identical repeat is not executed; the model gets a strategy-change nudge.
    # A repeat of the SAME signature after its nudge stops the run (bounded).
    _no_progress_nudged = set()

    def _preserve_last_state(_act, _action):
        _obs = ""
        _note = ""
        for _e in reversed(st.trace or []):
            if not isinstance(_e, dict):
                continue
            if not _obs and _e.get("observation"):
                _obs = str(_e["observation"])[:500]
            if not _note and isinstance(_e.get("detail"), str) and _e["detail"].strip():
                _note = _e["detail"].strip()[:500]
            if _obs and _note:
                break
        if not _note and isinstance(_act, dict) and isinstance(_act.get("detail"), str):
            _note = _act["detail"].strip()[:500]
        _state = {"last_action": _action, "last_observation": _obs,
                  "last_note": _note, "last_tool": (_act.get("tool") if isinstance(_act, dict) else None)}
        st.last_state = _state
        st.last_error = _obs or _note or ("no progress: %r repeated" % (_action,))
        return _state

    # M5: per-run frequency guard (one instance, dies with the run).
    freq = _ToolFreq.from_config()
    freq_warned = set()
    # JAG-61: persistent turn history. The observation produced at step N MUST be
    # visible to the model at step N+1, otherwise the model re-derives everything
    # from scratch each iteration, never learns its own tool output, and loops
    # forever (the exact failure that looked like "the model cannot install the
    # app"). We carry assistant actions + observations across the whole run.
    # Operator (2026-12-17): a RECALL seeds it from the child's prior thread, so
    # the re-called child keeps what it already learned.
    hist = [dict(m) for m in (seed_history or []) if isinstance(m, dict)]
    # H4: the history copy must not be shorter than the observation the model
    # just received — a 6000-char observation cut to 4000 dropped its tail on
    # the very next turn with no marker.
    try:
        from longrun.model import context_limits as _ctx
        _hist_obs_cap = max(4000, int(_ctx.get("tool_obs_limit")))
    except Exception:  # noqa: BLE001 — a budget read must not break a run
        _hist_obs_cap = 4000
    rb = srv.rules_context(ws=workspace)  # JAG-114/115: standing rules for this run
    mx = srv.matrix_context(ws=workspace)  # JAG-497: …and the Matrix dynamic rules too
    # 0073f169d37d: the tool-capable run loop runs the host `shell` too, but builds its OWN
    # context and never carried the chat path's environment card. The failure register
    # shows the shell-dialect failures concentrate HERE (13, recovery 0): a run on a
    # Windows host wrote `ls`/`printf` into a cmd/PowerShell shell and retried the same
    # shape. A run carries no workspace, so the card's workspace map cannot apply — but
    # its ONE owner `env_card.shell_line()` names the dialect with no workspace needed.
    # Static per host, so the run's system prompt stays cache-stable.
    try:
        from longrun.harness import env_card as _env
        _shell_hint = _env.shell_line()
    except Exception:  # noqa: BLE001 — a prompt nicety must never break a run
        _shell_hint = ""
    from longrun.model import prompt as prompt_mod  # JAG-128A: prompt-map + capability in the agent loop too

    def _record_metrics():
        """S1: record the run trace for the local optimizer. Fail-safe.

        Must run on EVERY exit path (finish, budget, no-progress, loop-cap,
        max_steps, error) — the early `return`s below used to skip it, leaving
        run_*.json stuck at outcome="running" so the optimizer saw no closed trace.
        """
        try:
            from longrun.model import runmetrics as _rm
            _key = session or st.id
            _rm.finish(_key, tokens=getattr(st, 'tokens_spent', 0) or len(st.trace) * 500,
                       steps=len(st.trace), outcome=st.status or "done", model=model)
        except Exception:  # noqa: BLE001 — metrics are additive, never fail a run
            pass

    try:
        # 8606f9f5ef99: the step cap buys ONE finish-only grace round — N
        # working steps plus a single extra round that may only close the run.
        for i in range(max_steps + 1):
            checkpoint(st)
            # W5 (point 5): drain the run-scoped inbox at this step boundary — a
            # steer addressed to THIS run (even a session-less subagent) applies
            # to the next step; a `handoff` from a finished child is an
            # OBSERVATION. A redirect REPLACES the current directive; an append
            # adds to it. Never mid-tool: this is the boundary.
            for _k, _t, _from, _pay in _drain_run_inbox(st):
                if _k == "handoff":
                    _h = "[handoff from %s] %s" % (_from or "a detached task", _t)
                    _r = (_pay or {}).get("result")
                    if _r:
                        # A4: surface the delegated job's structured result, not
                        # only the digest — ONE renderer with the chat loop.
                        from longrun.orchestrate.jobs import render_delegated_result
                        _h += render_delegated_result(_r)
                    hist.append({"role": "user", "content": _h})
                elif _k == "steer_redirect":
                    hist.append({"role": "user", "content":
                                 "[user redirect — REPLACE your current plan with this] "
                                 + _steer_head(_from) + _t})
                else:
                    hist.append({"role": "user", "content":
                                 "[user steering — take it into account now] "
                                 + _steer_head(_from) + _t})
                on_event("agent.steer", run=st.id, kind=_k, text=_t, applied=True)
            if script is not None:
                # 8606f9f5ef99: a script that FILLED the budget must still
                # truncate (80efa0825f34 goal B), so the synthetic finish is
                # only injected INSIDE the budget; a budget-length script
                # falls through to the for-else truncation.
                if i < len(script):
                    act = script[i]
                elif i < max_steps:
                    act = {"action": "finish", "summary": "script complete",
                           "thought": "script exhausted"}
                else:
                    continue
                thought = str(act.get("thought", ""))[:400]
                action = act.get("action")
                on_event("agent.thought", run=st.id, i=i + 1, thought=thought,
                         action=action, scripted=True)
            else:
                # JAG-163: the agent loop now preloads the same SKILLS block as
                # the chat loop (name + one-line description). Before this it saw
                # NO skills at all and could not pick the right one proactively.
                try:
                    from longrun.memory import skills as _skills_mod
                    _sk = _skills_mod.skills_context(max_chars=8000)
                except Exception:  # noqa: BLE001
                    _sk = ""
                sysp = (prompt_mod.prompt_map_text() + "\n\n" + prompt_mod.capability_text()
                        + "\n\n" + srv.SYSTEM_PROMPT + "\n\n" + AGENT_PROMPT_V2 + "\n\n"
                        + srv.RULES_POLICY + ("\n" + rb if rb else "") + "\n\n"
                        + srv.HONESTY_POLICY + "\n\n"
                        + srv.VERIFY_POLICY + "\n\n"
                        + srv.SKILLS_POLICY + ("\n" + _sk if _sk else "") + "\n\n"
                        + tool_context() + ("\n\n" + mx if mx else "")
                        + ("\n\n" + _shell_hint if _shell_hint else ""))
                if seed_history:
                    # Operator (2026-12-17): a recalled child already has the
                    # earlier turns above; hand it the NEW instruction without
                    # restarting the thread.
                    hist.append({"role": "user", "content":
                                 "Goal (continuing this SAME thread — the earlier "
                                 "turns above are your own context and results): "
                                 "%s\n\nWork step by step: issue ONE action per "
                                 "message, read each Observation, then continue "
                                 "from what you already learned. Do not repeat an "
                                 "action that already succeeded. Keep going until "
                                 "the goal is fully accomplished (max %d steps)."
                                 % (goal, max_steps)})
                elif not hist:
                    hist.append({"role": "user", "content":
                                 "Goal: %s\n\nWork step by step: issue ONE action "
                                 "per message, read each Observation, then continue "
                                 "from what you already learned. Do not repeat an "
                                 "action that already succeeded. Keep going until "
                                 "the goal is fully accomplished (max %d steps)."
                                 % (goal, max_steps)})
                # JAG-276: the live task list rides in the user turn (cache-safe) and
                # is refreshed each iteration so the model sees the current list.
                msgs = ([{"role": "system", "content": sysp}] + hist
                        + [{"role": "user", "content": srv.state_block(graph_key=st.id)}])
                on_event("agent.iteration", run=st.id, i=i + 1, of=max_steps)
                # JAG-448: walk the failover chain (primary + config fallbacks) so
                # a broken cloud model does not kill the run at the first error.
                # JAG-477: one 5xx from the local router used to kill the whole run.
                # The DGX router runs with `--models-max 1 --parallel 1`, so a tool
                # that calls the model endpoint itself (a smoke test curling :8080)
                # forces a model swap and the NEXT harness call can get a 500. One
                # short retry turns that into a hiccup instead of a failed task.
                answer, think, last_err, last_reason = "", "", None, ""
                for _attempt in range(2):
                    for _ci, cand in enumerate(candidates):
                        try:
                            # M6: a fresh usage dict per attempt; every successful
                            # hop (including failover hops) is accounted below.
                            _call_usage = {}
                            # H6 (2026-11-14): reasoning arrives PER TOKEN. The chat
                            # path has coalesced it since JAG-265, but this loop
                            # forwarded every chunk as its own `agent.think` event —
                            # 81,750 events / 8.3 MB for ONE run (`run_44ea468b`).
                            # Same coalescer, same `think_flush_secs` config; the
                            # live transcript is unchanged, the per-token flood is not.
                            _tc = srv.ThinkCoalescer(
                                lambda ch, txt: on_event("agent.think", channel=ch, text=txt))
                            try:
                                answer, think = srv.router_stream(
                                    msgs, cand, _tc.feed,
                                    usage=_call_usage, cancel=cancel_of(st))
                            finally:
                                try:
                                    _tc.flush()
                                except Exception:  # noqa: BLE001 — a flush must not fail the hop
                                    pass
                            _account_call(st, _call_usage, session=session)
                            if cand != model:
                                # 2026-12-23: carry the SAME scrubbed reason the chat
                                # path puts on its failover events (server.fail_reason),
                                # so a run/job/subagent failover is as diagnosable as a
                                # chat one (the chat path fixed this in 2026-12-03; the
                                # run loop still recorded no reason at all).
                                on_event("model.fallback", run=st.id, from_model=model,
                                         to_model=cand, reason=last_reason or None)
                                # promote the working model so later iterations try it
                                # first instead of re-hitting the broken primary.
                                model = cand
                                st.model = cand
                                candidates.insert(0, candidates.pop(candidates.index(cand)))
                            break
                        except Exception as _e:  # noqa: BLE001
                            last_err = _e
                            last_reason = srv.fail_reason(_e)
                            # DR-R: a hop that already reported tokens before it
                            # died (5xx mid-stream, dropped connection, router
                            # swap) was PAID for. Accounting it only on success
                            # made every failover under-report the run's cost.
                            _account_call(st, _call_usage, session=session)
                            on_event("model.failover", run=st.id, failed=cand,
                                     next_model=(candidates[_ci + 1]
                                                 if _ci + 1 < len(candidates) else None),
                                     error=last_reason)
                    else:
                        if _attempt == 0 and _transient_model_error(last_err):
                            on_event("model.retry", run=st.id,
                                     error=last_reason or str(last_err)[:200])
                            time.sleep(2.0)
                            continue
                        raise last_err if last_err else RuntimeError("no model available")
                    break
                # JAG-932: a cancelled stream comes back with HALF an answer — never
                # parse and execute an action out of it. `checkpoint` raises AbortRun.
                checkpoint(st)
                # JAG-534: use the SAME parser as the chat loop. `extract_json`
                # alone sees no action in the model's native DSML markup, so a
                # subagent whose model emitted it turned every iteration into a
                # no-op "note" and the run died at max_steps / on the repeat guard.
                from longrun.agent.agent import extract_action
                act = extract_action(answer) or {}
                if not isinstance(act, dict) or not act.get("action"):
                    act = {"thought": answer[:200], "action": "note", "detail": answer[:400]}
                thought = str(act.get("thought", ""))[:400]
                action = act.get("action")
                on_event("agent.thought", run=st.id, i=i + 1, thought=thought, action=action)

            # M6: cumulative token budget. Checked after every model call (the
            # action above is already parsed); the tree spend includes subagent
            # descendants. `token_budget=None` disables the check entirely.
            if token_budget is not None:
                _over, _total = _budget_exceeded(st, token_budget)
                if _over:
                    summary = ("token budget exhausted: %d tokens spent "
                               "(budget %d)" % (_total, token_budget))
                    st.summary, st.status, st.termination = summary, "done", "budget"
                    on_event("agent.finish", run=st.id, summary=summary,
                             termination=st.termination, budget_capped=True)
                    _publish("agent.budget_capped", run=st.id, spent=_total,
                             budget=token_budget)
                    st.trace.append({"i": i + 1, "thought": thought, "action": "finish",
                                     "summary": summary, "budget_capped": True})
                    _record_metrics()
                    return _result(st, goal, model, hist)

            # Daily MONEY hard stop (Paperclip-class): checked after every priced
            # call, so the run stops as soon as the SESSION's spend today reaches
            # `budget.max_usd_per_day`. `usd_budget` is None when no cap is set;
            # a run with no session cannot be attributed and is never stopped here.
            if usd_budget is not None and session:
                _g = usd_gate(session, usd_budget)
                if _g.get("over"):
                    summary = usd_budget_message(_g)
                    st.summary, st.status, st.termination = summary, "done", "budget"
                    on_event("agent.finish", run=st.id, summary=summary,
                             termination=st.termination, budget_capped=True)
                    _publish("agent.budget_capped", run=st.id, session=session,
                             spent=_g["spent"], budget=_g["cap"], window="day")
                    st.trace.append({"i": i + 1, "thought": thought, "action": "finish",
                                     "summary": summary, "budget_capped": True})
                    _record_metrics()
                    return _result(st, goal, model, hist)
                # Warn ONCE per run when spend crosses `budget.warn_pct` of the cap.
                if _g.get("warn") and not getattr(st, "_usd_warned", False):
                    st._usd_warned = True
                    on_event("agent.budget_warning", run=st.id, session=session,
                             spent=_g["spent"], budget=_g["cap"], warn_pct=_g["warn_pct"])
                    _publish("agent.budget_warning", run=st.id, session=session,
                             spent=_g["spent"], budget=_g["cap"], window="day")

            if action == "finish":
                # H5: the summary is the model's CLAIM; the failed calls the
                # harness observed are appended to it, labelled, so a run cannot
                # close claiming a clean sheet over a failed shell call.
                failures = failed_tool_calls(st.trace)
                # A1: a caller-supplied check runs BEFORE the finish is announced,
                # because "completed" must mean the stated criterion really held.
                acc = None
                if acceptance is not None:
                    acc = run_acceptance(acceptance, st.id, workspace)
                    st.acceptance = acc
                    on_event("agent.acceptance", run=st.id, **acc)
                summary = (finish_summary(act)
                           + run_evidence(failures=failures, acceptance=acc))
                term = "completed"
                if acc is not None and acc.get("ok") is not True:
                    term = "acceptance_failed"
                st.summary, st.status, st.termination = summary, "done", term
                on_event("agent.finish", run=st.id, summary=summary,
                         termination=st.termination, failures=failures,
                         acceptance=acc)
                st.trace.append({"i": i + 1, "thought": thought, "action": "finish",
                                 "summary": summary})
                _record_metrics()
                return _result(st, goal, model, hist)

            # 8606f9f5ef99: the grace round may only CLOSE the run. A tool
            # answer there is refused without executing: the refusal is
            # recorded (WHY), the working history is fed the note, and the
            # loop falls to the for-else truncation — the cap still binds.
            if i >= max_steps and action != "finish":
                _refused = ("step budget exhausted (%d working steps): the grace "
                            "round may only `finish`, not `%s` — run truncated"
                            % (max_steps, action))
                st.trace.append({"i": i + 1, "thought": thought, "action": action,
                                 "grace_refused": True, "observation": _refused})
                hist.append({"role": "user", "content": "Observation (grace round, "
                             "step %d/%d):\n%s" % (i + 1, max_steps, _refused)})
                continue

            # JAG-58: no-progress guard. A small model can re-emit the identical
            # action forever and never call `finish`, so the run dies at
            # max_steps having "worked" but never concluded. If the same action
            # (tool+args, or step+id+title) repeats, conclude the run instead of
            # re-executing it — deterministic termination for any model.
            # JAG-533: the signature is the WHOLE action. It used to be built from
            # `args` + command/path/url/content only, so a `batch` — whose payload
            # lives in `calls` — hashed identically every time: the SECOND batch
            # of a run, even with completely different calls, counted as a repeat
            # and killed the run at step 2 (live: SJ1.3, 2026-10-23). `thought`
            # fluctuates every turn and volatile timeouts must not defeat the guard.
            # 83968dc58131 (measured 2026-12-16, session `architect`, child
            # sub_9d0c5a0f36): a MALFORMED action is not a spin signal. The harness
            # REFUSED to execute it, so hashing it into the signature killed a child
            # that had only sent two `batch` calls with an empty `calls` list — its
            # verdict then read `termination=no_progress` instead of naming the bad
            # call. The refusal is already the observation fed back to the model;
            # the signature and the repeat counter are left untouched, so a REAL
            # repeat around it still counts as one repeat.
            try:
                from longrun.agent.agent import batch_items as _batch_items
                _malformed = (action == "batch" and not _batch_items(act))
                if not _malformed and action == "tool":
                    # 24b1d9a54d04 (measured 2026-12-16, session ASKME
                    # 76c7c41238a9, ROOT-CAUSE-DIG img2): a tool action naming
                    # a tool that does not exist is REFUSED by tool_action
                    # ("unknown tool") before anything executes — the model
                    # flattened the batch envelope's `calls` key into a tool
                    # name twice and the guard killed the child run as
                    # no_progress, burying 50 steps of work. A refusal is
                    # feedback, not spin: same contract as the empty batch.
                    _tool_name = str(act.get("tool") or "").strip()
                    _malformed = (not _tool_name
                                  or registry.tool_spec(_tool_name) is None)
            except Exception:  # noqa: BLE001 — a probe must never break the run
                _malformed = False
            if not _malformed:
                try:
                    norm_args = action_args(act.get("args"))
                    for k in ("command", "path", "url", "content"):
                        if k in act and k not in norm_args:
                            norm_args[k] = act[k]
                    rest = {k: v for k, v in act.items()
                            if k not in ("args", "thought", "timeout_secs", "timeout",
                                         "command", "path", "url", "content")}
                    sig = json.dumps({"args": norm_args, "rest": rest},
                                     sort_keys=True, default=str)
                except (TypeError, ValueError):
                    sig = str(action)
                if sig == last_sig:
                    repeated += 1
                else:
                    repeated, last_sig = 1, sig
            if repeated >= 2 and not _malformed:
                _state = _preserve_last_state(act, action)
                if sig not in _no_progress_nudged:
                    _no_progress_nudged.add(sig)
                    _nudge = ("NO_PROGRESS: the same action was repeated without new "
                              "information. Do not repeat it. Change strategy: try a "
                              "different tool/action, inspect the last observation, "
                              "or finish with what you have. Last state: %s" % (_state,))
                    _publish("agent.no_progress_nudged", run=st.id, action=action, last_state=_state)
                    try:
                        on_event("agent.no_progress_nudged", run=st.id, action=action, observation=_nudge)
                    except Exception:  # noqa: BLE001 — a nudge publish must not kill the run
                        pass
                    st.trace.append({"i": i + 1, "thought": thought, "action": action,
                                     "observation": _nudge, "no_progress_nudge": True,
                                     "detail": str(act.get("detail") or "")})
                    hist.append({"role": "user", "content": _nudge})
                    continue
                last_obs = str(_state.get("last_observation") or "")[:200]
                summary = "no progress: %r repeated; concluding run (%s)" % (
                    action, last_obs or "no observation")
                st.last_error = last_obs or str(_state.get("last_note") or "")
                st.last_state = _state
                st.summary, st.status, st.termination = summary, "done", "no_progress"
                on_event("agent.finish", run=st.id, summary=summary,
                         termination=st.termination, no_progress=True, last_state=_state, last_error=st.last_error)
                _publish("agent.no_progress", run=st.id, action=action, last_state=_state)
                st.trace.append({"i": i + 1, "thought": thought, "action": "finish",
                                 "summary": summary, "last_state": _state})
                _record_metrics()
                return _result(st, goal, model, hist)

            # M5: frequency guard. The identical-action trap above misses a model
            # calling one TOOL TYPE dozens of times with different args (DeerFlow:
            # tool_freq_warn / tool_freq_hard_limit). Observe every call; a
            # saturated type caps the run, a first warning nudges the next turn.
            if freq.enabled:
                for _n in _action_tool_names(act, action):
                    _d = freq.observe(_n)
                    if _d["decision"] == "warn" and _n not in freq_warned:
                        freq_warned.add(_n)
                        hist.append({"role": "user", "content":
                                   "Harness note: you have called `%s` %d times in "
                                   "the last %d actions. Change strategy (a different "
                                   "tool, batch the work, or finish with what you have) "
                                   "instead of repeating the same kind of call."
                                   % (_n, _d["count"], freq.window)})
                    if _d["decision"] == "hard_stop":
                        _state = _preserve_last_state(act, action)
                        summary = "loop capped: %s called %d times (window %d)" % (
                            _n, _d["count"], freq.window)
                        st.summary, st.status, st.termination = summary, "done", "no_progress"
                        on_event("agent.finish", run=st.id, summary=summary,
                                 termination=st.termination, loop_capped=True)
                        _publish("agent.loop_capped", run=st.id, tool=_n,
                                 count=_d["count"])
                        st.trace.append({"i": i + 1, "thought": thought, "action": "finish",
                                       "summary": summary, "loop_capped": True})
                        _record_metrics()
                        return _result(st, goal, model, hist)

            # M3a R3 intent fence (C1): note-only, never blocks. The
            # per-trace locus of blame does not exist (Thm. 3), so a
            # fence miss only nudges the next turn (same mechanics as
            # the M5 nudge above). Self-quenching: the note names the
            # subject, so a repeat proposal for it stays silent.
            try:
                from longrun.agent import trace_policy as _tpl
                _tp_cfg = _tpl.load()
                _tp_note = (_tpl.intent_note_for_action(act, action, goal, hist)
                            if _tp_cfg and _tp_cfg.get("enabled", True)
                            and _tp_cfg.get("intent_fence") else None)
                if _tp_note:
                    hist.append({"role": "user", "content": _tp_note})
                    on_event("agent.trace_policy", run=st.id, i=i + 1,
                             rule="intent-fence", note=_tp_note)
            except Exception:  # noqa: BLE001 — fence probe never breaks a run
                pass
            items = []
            if action == "batch":
                from longrun.agent.agent import batch_items
                items = batch_items(act)
                if len(items) == 1:
                    # A one-item batch is just a normal call: unwrap it so it
                    # keeps the ordinary single-action semantics (and its gate).
                    act = dict(items[0], thought=thought)
                    action = act.get("action") or ("tool" if act.get("tool") else "note")

            if action == "tool":
                tool = act.get("tool")
                args = action_args(act.get("args"))
                for k in ("command", "path", "content", "url", "args"):
                    if k in act and k not in args:
                        args[k] = act[k]
                checkpoint(st)
                entry = {"i": i + 1, "thought": thought, "action": "tool",
                         "tool": tool, "args": args}
                obs, meta = tool_action(st, tool, args, on_event, workspace=workspace, hist=hist)
                entry["observation"] = obs
                entry["tool_result"] = meta
            elif action == "batch":
                if items:
                    checkpoint(st)
                    obs, _results = batch_action(st, items, on_event, srv,
                                                 workspace=workspace, hist=hist)
                    entry = {"i": i + 1, "thought": thought, "action": "batch",
                             "calls": items, "observation": obs, "results": _results}
                else:
                    obs = ('batch needs a non-empty `calls` list of full actions, e.g. '
                           '{"action":"batch","calls":[{"tool":"fs.read",'
                           '"args":{"path":"a.py"}},{"tool":"glob.list",'
                           '"args":{"pattern":"*.py"}}]}')
                    entry = {"i": i + 1, "thought": thought, "action": "batch",
                             "observation": obs}
            else:
                obs = srv.apply_agent_action(act, run_id=st.id)
                entry = {"i": i + 1, "thought": thought, "action": action,
                         "observation": obs}
                if action == "note":
                    # 8606f9f5ef99: the note's text is the child's own
                    # progress record — keep it in the trace (not only in
                    # the event stream) so a truncation verdict can surface
                    # where the child actually stopped.
                    entry["detail"] = str(act.get("detail")
                                          or act.get("title") or "")[:400]

            st.trace.append(entry)
            on_event("agent.observation", run=st.id, i=i + 1, observation=obs)
            # JAG-61: feed the action + its observation back so the next
            # iteration continues from evidence instead of restating the goal.
            # M9: this runs for scripted actions too — the approval gate reads
            # the SAME hist the model would see, so a scripted adversarial
            # model cannot slip past the taint rule through an empty history.
            from longrun.memory.stores import bounded_json
            hist.append({"role": "assistant",
                         "content": bounded_json(act or {}, 4000)})
            hist.append({"role": "user", "content":
                         "Observation (step %d/%d):\n%s"
                         % (i + 1, max_steps, (obs or "")[:_hist_obs_cap])})
            if len(hist) > 30:
                del hist[:-30]
        else:
            summary = max_steps_summary(max_steps, st.id)
            st.summary, st.status, st.termination = summary, "done", "max_steps"
            on_event("agent.finish", run=st.id, summary=summary,
                     termination=st.termination)
            st.trace.append({"action": "finish", "summary": summary})
    except ParkRun:
        # 2026-12-14 (A): a shutdown park is a CLEAN stop, never an abort — the
        # run ends `done` with termination="parked" so `collect`/`_verdict` name
        # the restart honestly, the finish action never ran, and the session's
        # steering flag is untouched (E: a park is NOT an operator stop).
        # 2026-12-29: the old text promised an automatic resume and NOTHING did
        # it — a parked child was lost every restart. Now `subagent.resume_parked`
        # re-enters it at the next boot; the record keeps the history as the
        # fallback and the parent can always continue it with subagent.resume.
        summary = ("parked: harness shutdown or restart requested at step %d; "
                   "the run is re-entered at the next boot (resume_parked) — its "
                   "record keeps the history, so it can also be continued with "
                   "subagent.resume (subagent_id %s)"
                   % (len(st.trace), st.id))
        st.summary = summary
        st.status = "done"
        st.termination = "parked"
        _publish("agent.parked", run=st.id, summary=summary)
        on_event("agent.parked", run=st.id, summary=summary,
                 termination=st.termination)
        st.trace.append({"action": "park", "summary": summary})
    except AbortRun:
        st.status = "aborted"
        summary = "aborted by operator at step %d" % len(st.trace)
        st.summary = summary
        st.termination = "aborted"
        _publish("agent.aborted", run=st.id, summary=summary)
        on_event("agent.aborted", run=st.id, summary=summary,
                 termination=st.termination)
        st.trace.append({"action": "abort", "summary": summary})
    except Exception as e:  # noqa: BLE001
        st.status = "error"
        st.termination = "error"
        st.summary = "run error: %s" % e
        on_event("agent.error", run=st.id, error=str(e), termination=st.termination)
    # S1 (2026-11-15): record run finish for the local optimizer
    _record_metrics()
    return _result(st, goal, model, hist)


#: How many failed calls the closure line names before summarising the rest.
_EVIDENCE_MAX_FAILURES = 6


def failed_tool_calls(trace):
    """The failed tool calls of a run trace, as compact rows (H5).

    H5 (2026-11-14): `run_44ea468b` ended `completed` while two shell calls had
    exited 1 and 126; neither appeared anywhere in the finish summary, so the
    only artifact a reader sees claimed a clean run. A tool result carries the
    verdict twice — `tool_result.ok` (v2 loop) and the deterministic first line
    `[tool] exit=N ok=False …` (both loops) — and this reads whichever exists,
    so the legacy loop is covered without a second parser.
    """
    out = []
    for e in trace or []:
        if not isinstance(e, dict) or str(e.get("action") or "") != "tool":
            continue
        meta = e.get("tool_result") or {}
        obs = str(e.get("observation") or "")
        head = obs.split("\n", 1)[0]
        ok = meta.get("ok")
        blocked = meta.get("blocked")
        if ok is None and not blocked:
            if " ok=False" not in head:
                continue
            ok = False
        if ok is not False and not blocked:
            continue
        err = str(blocked or "")
        if not err:
            for line in obs.splitlines():
                if line.startswith("ERROR: "):
                    err = line[len("ERROR: "):].strip()
                    break
        code = meta.get("exit_code")
        if code is None and "exit=" in head:  # legacy entry: verdict only in the line
            frag = head.split("exit=", 1)[1].split()[0] if head.split("exit=", 1)[1] else ""
            code = int(frag) if frag.isdigit() else None
        out.append({"i": e.get("i"), "tool": str(e.get("tool") or "?"),
                    "exit_code": 126 if blocked else code,
                    "error": err[:200]})
    return out


def run_evidence(trace=None, acceptance=None, failures=None):
    """The harness's OWN closure lines, appended to the model's finish summary.

    The model writes the summary; the harness owns what it OBSERVED (H5) and,
    when a run carries one, the acceptance verdict (A1). Labelled `[harness]` so
    a reader can never mistake a tool verdict for the agent's own words. Returns
    "" when there is nothing to correct, so a clean run's summary is untouched.
    """
    lines = []
    fails = failed_tool_calls(trace) if failures is None else list(failures or [])
    if fails:
        shown = fails[:_EVIDENCE_MAX_FAILURES]
        bits = ["step %s %s (exit=%s)" % (f["i"], f["tool"], f["exit_code"])
                for f in shown]
        more = (" and %d more" % (len(fails) - len(shown))
                if len(fails) > len(shown) else "")
        lines.append("tool calls failed: %s%s" % ("; ".join(bits), more))
    if acceptance is not None:
        state = "PASS" if acceptance.get("ok") is True else (
            "COULD NOT RUN" if acceptance.get("ok") is None
            else "FAIL exit=%s" % acceptance.get("exit_code"))
        lines.append("acceptance %s — %s" % (state, acceptance.get("command") or "?"))
    if not lines:
        return ""
    return "\n\n" + "\n".join("[harness] " + line for line in lines)


def finish_summary(act):
    """The `finish` action's summary, VERBATIM — the run's only closure artefact.

    H1 (2026-11-14): both run loops cut it at 600 chars with no ellipsis, so a
    real run ended mid-word ("…baseline-v66-su") and the record of what the
    agent claimed to have done could not be read back. The model's own output is
    already bounded by the router's `max_tokens`; the harness stores ALL of it
    and lets a display surface clamp what it shows. ONE owner for both loops
    (`agent_run_v2` here and `agent.agent_run`), so the shape cannot drift.
    """
    try:
        text = str((act or {}).get("summary") or "")
        return text if text.strip() else "done"
    except Exception:  # noqa: BLE001 — a malformed action must not break the end
        return "done"


def max_steps_summary(max_steps, run_id):
    """The summary a step-budget-exhausted run leaves behind (8adb84fd8b0c).

    A dependent that ever sees this text must be able to FIND the evidence:
    name the run's graph file instead of an unresolvable "see trace". ONE
    builder for BOTH run loops (agent.agent_run and the loop below) so the
    locator shape cannot drift.
    """
    return "stopped at max_steps=%d; trace: data/graphs/%s.json" % (max_steps, run_id)


def _result(st, goal, model, history=None):
    # 2026-12-14 (B): release the headless run's inflight bracket — EVERY exit
    # path (finish, budget, no-progress, loop-cap, max_steps, park, error)
    # passes through here, so the drain's wait_idle is never left holding a
    # phantom. Best-effort: a bookkeeping hiccup must never break a result.
    try:
        from longrun.core import inflight as _inflight
        _inflight.end("run:" + st.id)
    except Exception:  # noqa: BLE001
        pass
    if st.status in ("running", "paused", "aborting"):
        st.status = "done"
    if st.termination is None:
        # A run state that never entered the loop has no better evidence than
        # its status; the field must still be one of the documented values.
        st.termination = {"done": "completed", "aborted": "aborted"}.get(
            st.status, "error")
    # v0.6: run end — close every still-open graph node with evidence.
    try:
        _srv().finish_run_graph(st.id, None, goal, termination=st.termination or "")
    except Exception:  # noqa: BLE001
        pass
    try:  # JAG-69: deterministic Stop hooks at the end of the run
        from longrun.tools import hooks
        hooks.run("Stop", run_id=st.id, observation=st.summary)
    except Exception:  # noqa: BLE001
        pass
    # JAG-95: deterministic process-reward / verification report over the trace.
    # Pure function (no model) — never breaks a run on failure.
    prm_report = None
    try:
        from longrun.plan import prm
        from longrun.plan import taskgraph as _tg
        _g = _tg.load(st.id)
        open_n = sum(1 for n in (_g or {}).get("nodes", [])
                     if n.get("status") in ("todo", "doing", "blocked"))
        ev = prm.evaluate(st.trace, open_nodes=open_n)
        prm_report = {"score": ev["score"], "issues": [i["code"] for i in ev["issues"]],
                      "feedback": ev["feedback"]}
        if ev["feedback"]:
            _publish("prm.feedback", run=st.id, score=ev["score"],
                     issues=[i["code"] for i in ev["issues"]], feedback=ev["feedback"])
    except Exception:  # noqa: BLE001
        prm_report = None
    return {"run_id": st.id, "goal": goal, "model": model, "status": st.status,
            "termination": st.termination,
            "last_error": getattr(st, "last_error", None),
            "last_state": getattr(st, "last_state", None),
            "summary": st.summary, "trace": st.trace, "prm": prm_report,
            "failures": failed_tool_calls(st.trace),
            "acceptance": getattr(st, "acceptance", None),
            # Operator (2026-12-17): the run's conversation, so a RECALL
            # (subagent.resume) can seed the next call with the same thread.
            "history": history or []}


def _goal_title(goal, limit=80):
    """A session title taken from the task's first line (never the whole goal)."""
    text = " ".join((goal or "").split())
    if not text:
        return "Paperclip task"
    return (text[:limit - 1] + "\u2026") if len(text) > limit else text


def _transient_model_error(err):
    """A model-endpoint failure worth ONE retry (5xx, timeout, reset).

    A 4xx is a contract error and must fail fast; a 5xx or a dropped connection
    on the single-slot DGX router is transient and usually clears in seconds.
    """
    text = str(err or "").lower()
    if "http error 5" in text or "timeout" in text or "timed out" in text \
            or "connection reset" in text or "connection refused" in text:
        return True
    return isinstance(err, (TimeoutError, ConnectionError))


def agent_stream_gen_v2(goal, max_steps, model, run_id, script=None, workspace=None,
                        session_obj=None, acceptance=None):
    srv = _srv()
    q = queue.Queue()
    # JAG-476: a HEADLESS run (Paperclip, jobs) used to be INVISIBLE in the WebUI —
    # it produced a task graph and feed events but never a chat session, so the
    # operator could not watch the task just assigned. When the caller hands us a
    # session, the goal becomes its user turn and the outcome its reply.
    _outcome = {"text": ""}

    def on_event(kind, **d):
        q.put("event: %s\ndata: %s\n\n" % (kind, json.dumps(d, ensure_ascii=False)))
        if not kind.startswith("agent.think"):
            srv.publish(kind, **d)
        if kind == "agent.finish":
            _outcome["text"] = str(d.get("summary") or "").strip()
        elif kind == "agent.error" and not _outcome["text"]:
            _outcome["text"] = "run failed: %s" % (d.get("error") or "unknown error")

    def worker():
        try:
            agent_run_v2(goal, max_steps, model, on_event, script=script, run_id=run_id,
                         workspace=workspace, acceptance=acceptance,
                         session=(session_obj.get("id") if isinstance(session_obj, dict) else None))
        except Exception as e:  # noqa: BLE001
            q.put("event: error\ndata: %s\n\n" % json.dumps({"error": str(e)}))
        finally:
            if session_obj is not None:
                try:
                    srv.append_message(session_obj, "assistant",
                                       _outcome["text"] or "(run produced no summary)")
                except Exception:  # noqa: BLE001 — visibility must never fail a run
                    pass
            # S1 (2026-11-15): post-run local optimizer — reads session traces and
            # proposes harness changes. Additive: failure never breaks the run.
            try:
                from longrun.evolve import optimizer as _opt
                if _opt.enabled():   # round 90: one switch for both call sites
                    _sid = session_obj.get("id") if isinstance(session_obj, dict) else None
                    _opt.run(_sid or run_id)
            except Exception:  # noqa: BLE001 — optimizer must never fail a run
                pass
            # JAG-479: release the running bracket ONLY after the reply is stored, so
            # a browser that reacts to `chat.done` by reloading the transcript already
            # finds the run's answer on disk.
            if _turn_tok is not None:
                srv.turn_end(session_obj["id"], _turn_tok)
            q.put(None)

    if session_obj is not None:
        try:
            # 2026-01-01 (operator): a standalone agent RUN owns the session's
            # user row (the measured defect: a `/api/agent/run` session kept a
            # bare `role:"user"` row — no sender, no mark — so the WebUI painted
            # another agent's instruction as the operator's own bubble). The row
            # names its author in the CONTENT and the META.
            from longrun.util.provenance import sender_meta, stamp_sender
            _run_snd = "agent-run"
            srv.append_message(session_obj, "user",
                               stamp_sender(goal, _run_snd),
                               meta=sender_meta(_run_snd))
        except Exception:  # noqa: BLE001
            pass
    # JAG-479: a run that OWNS a session (Paperclip task, job) must carry the same
    # server-truth "running" signal a chat turn does. Only `chat_once` and the
    # in-process MCP chat bracketed themselves, so a headless AGENT run left the rail
    # showing the session idle while the loop burned GPU, and its end never rang the
    # "finished" bell. `turn_begin` also publishes `chat.run`; the matching
    # `turn_end` (in the worker's finally, on ANY outcome) publishes `chat.done` —
    # the exact event pair the chat path uses and the feed replays to every browser.
    _turn_tok = srv.turn_begin(session_obj["id"]) if session_obj is not None else None
    yield "event: run\ndata: %s\n\n" % json.dumps({"run_id": run_id,
                                                   "session": (session_obj or {}).get("id")})
    threading.Thread(target=worker, daemon=True).start()
    while True:
        try:
            item = q.get(timeout=15)
        except queue.Empty:
            # Keepalive: a run blocked on an approval gate can stay silent for
            # up to 300s; without this the SSE channel idles and mobile
            # networks/proxies abort it ("Software caused connection abort").
            # Clients ignore SSE comment lines.
            yield ": ping\n\n"
            continue
        if item is None:
            break
        yield item
    yield "event: done\ndata: {}\n\n"


# ------------------------------------------------------------- MCP backend --

class LocalApi:
    """Harness operations for the in-process MCP endpoint (POST /mcp)."""

    def status(self):
        return _srv().status_payload()

    def chat(self, message, session=None, model=None):
        srv = _srv()
        sess = srv.get_or_create_session(session)
        mark = srv.session_mark(sess)  # JAG-51: boundary of this request
        # 2026-01-01 (operator: a message he did not type must never read as his
        # own): this door is an EXTERNAL client (the in-process MCP bridge), so
        # the row names its author in the CONTENT (the model reads it) and in the
        # META (the WebUI labels it instead of painting YOU, which fails closed).
        from longrun.util.provenance import sender_meta, stamp_sender
        _snd = "mcp"
        message = stamp_sender(message, _snd)
        _meta = sender_meta(_snd)
        srv.append_message(sess, "user", message, meta=_meta)
        srv.publish("chat.user", session=sess["id"], text=message,
                    sender=_meta.get("sender"))
        # JAG-325: the in-process MCP chat runs a REAL model turn; bracket it in the
        # active-turn registry so the session shows its running signal like any other
        # turn (no phantom run). turn_end runs in the finally, on any outcome.
        tok = srv.turn_begin(sess["id"])
        # JAG-431q / W1: clear a STALE abort at TURN START (never inside chat_once —
        # that ran after the planner, wiping a Stop pressed in between); a Stop
        # pressed DURING this turn is KEPT (same rule as the HTTP doors).
        clear_stale_abort(sess["id"], time.time())
        # 2026-12-31: an explicit turn WAKES a stopped session (attributable).
        try:
            _reactivate_stop(sess["id"], by="operator")
        except Exception:  # noqa: BLE001 — never block a turn on the wake-up
            pass
        try:
            reply, mdl = srv.chat_once(sess, message, model)
        except Exception as e:  # noqa: BLE001
            # JAG-51: same contract as /api/chat — persist the error turn.
            from longrun.core import diagnostics
            # 2026-12-08: keep the real exception (type + traceback) on its own event.
            diagnostics.record_failure(e, sess["id"], where="chat.mcp")
            issue = diagnostics.report_model_failure(e, sess["id"], model, srv.publish)
            srv.ensure_reply_persisted(sess, mark, error=issue["message"], model=model)
            return {"session": sess["id"], "model": model, "error": issue["message"],
                    "diagnostic": issue, "stored_error": True}
        finally:
            srv.turn_end(sess["id"], tok)
        return {"session": sess["id"], "model": mdl, "reply": reply.get("content"),
                "reasoning": reply.get("reasoning"), "error": bool(reply.get("error"))}

    def plan(self, goal=None):
        srv = _srv()
        if goal:
            plan, answer, think, run_id = srv.generate_plan(goal)
            return {"plan": plan, "raw": answer[:800], "run_id": run_id}
        return srv.load_plan()

    def tasks(self, a):
        srv = _srv()
        a = a or {}
        action = a.get("action", "list")
        if action == "add":
            title = str(a.get("title", ""))
            if not title:
                return {"error": "title required"}
            store = srv.load_tasks()
            t = {"id": uuid.uuid4().hex[:6], "title": title[:140],
                 "status": "todo", "created": round(time.time(), 3)}
            store.setdefault("tasks", []).append(t)
            srv.save_tasks(store)
            return t
        if action == "set":
            store = srv.load_tasks()
            for t in store.get("tasks", []):
                if t["id"] == a.get("id"):
                    if a.get("status") in ("todo", "doing", "done"):
                        t["status"] = a["status"]
                        if a["status"] == "done":
                            t["done_ts"] = round(time.time(), 3)
                    if a.get("title"):
                        t["title"] = str(a["title"])[:140]
                    srv.save_tasks(store)
                    return t
            return {"error": "task not found"}
        tasks = srv.load_tasks()
        # JAG-431r4: .get() — a stored task without `status`/`title` raised KeyError
        # and dropped the connection (same bug fixed in httpapi /api/tasks).
        remaining = ["%s: %s" % (t.get("status", "?"), t.get("title", ""))
                     for t in tasks.get("tasks", []) if t.get("status") != "done"]
        return {**tasks, "remaining": remaining}

    def agent_run(self, goal, max_steps=6, model=None):
        return agent_run_v2(goal, max_steps, model)

    def feed(self, since=0, limit=40):
        # JAG-431r4: pass the limit THROUGH to events_since — loading the whole
        # durable log and slicing the tail is a memory-DoS (see events.py docstring).
        return {"events": _srv().events_since(since, limit=limit)}

    def tools(self):
        return {"tools": registry.catalog(), "sandbox": sandbox.probe(),
                "approvals": approvals.stats(), "footprint": registry.footprint()}

    def approvals(self, a):
        a = a or {}
        if a.get("action") == "decide":
            rec = approvals.decide(a.get("id"), a.get("decision"), a.get("by", "mcp"))
            _publish("approval.decided", id=a.get("id"), decision=a.get("decision"),
                     by=a.get("by", "mcp"))
            return rec or {"error": "approval not found"}
        return {"approvals": approvals.list_all(a.get("status"), 100), "stats": approvals.stats()}


# ---------------------------------------------- lazy Sperimentale modules ----
# Sperimentale/v0.3 routes import optional feature modules on first use so a
# broken optional dep can never take down the core harness.

_LAZY_MODS = {"memory": ("_MEMORY", "memory.memory"),
              "mcp_client": ("_MCP_CLIENT", "interop.mcp_client"),
              "subagent": ("_SUBAGENT", "agent.subagent"),
              "meta": ("_META", "util.meta"),
              "swarm": ("_SWARM", "agent.swarm"),
              "acp": ("_ACP", "interop.acp"),
              "checkpoints": ("_CHECKPOINTS", "memory.checkpoints"),
              "context_engine": ("_CONTEXT", "model.context_engine"),
              "routing": ("_ROUTING", "model.routing"),
              "providers": ("_PROVIDERS", "model.providers"),
              "rules": ("_RULES", "memory.rules"),
              "term": ("_TERM", "tools.term")}


def _lazy(name):
    import importlib
    entry = _LAZY_MODS.get(name)
    if entry is None:
        raise ValueError("unknown lazy module %r" % name)
    attr, dotted = entry
    if getattr(sys.modules[__name__], attr, None) is None:
        setattr(sys.modules[__name__], attr, importlib.import_module("longrun." + dotted))


from longrun.memory import checkpoints  # noqa: E402  (v0.3)
from longrun.model import context_engine  # noqa: E402  (v0.3)


# --------------------------------------------------------------- HTTP glue --

def _r(handler, code, obj):
    handler._send(code, obj)
    return True


def _goal_action(body):
    """Lifecycle of the durable goal (G-1): start | pause | resume | edit | delete.

    Returns `(status_code, payload)`; the payload always carries the CURRENT
    record and live plan progress so the caller renders real state after the
    action. Pausing is the only state that blocks a `/goal` turn, and a deleted
    goal leaves no record behind (a stale tab cannot resurrect it).
    """
    from longrun.plan import goal
    sid = str((body or {}).get("session") or "")
    action = str((body or {}).get("action") or "").strip().lower()
    turn_id = None
    if not sid:
        return 400, {"ok": False, "error": "session required"}
    # A `completed` goal whose plan reopened is not really done: settle it to the
    # effective status before acting, so pause/stop act on the real state. `resume`
    # is EXEMPT: `goal.resume()` already tells a PAUSED goal from a COMPLETED one
    # whose plan reopened — settling first rewrote the second case as `active`, so
    # resume answered 409 exactly when the reopened goal needed to go back to work.
    if action not in ("delete", "resume"):
        try:
            goal.settle(sid)
        except Exception:  # noqa: BLE001 — settling must not block the action
            pass
    if action == "start":
        rec = goal.start(sid, (body or {}).get("objective"))
    elif action == "verify":
        if not goal.load(sid):
            return 404, {"ok": False, "error": "no goal for this session"}
        rec = goal.load(sid)
        verdict = goal.verify(sid, model=(body or {}).get("model"),
                              judge=(body or {}).get("judge"))
        out = goal.status(sid)
        out["ok"] = True
        out["goal"] = goal.load(sid)
        out["verified"] = bool(verdict.get("verified"))
        out["verdict"] = verdict
        if verdict.get("verified") and out["goal"] and out["goal"].get("status") != "completed":
            out["goal"] = goal.complete(sid, "verified by operator request")
            out = goal.status(sid)
            out["ok"] = True
            out["verified"] = bool(verdict.get("verified"))
            out["verdict"] = verdict
        elif not verdict.get("verified"):
            try:
                from longrun.core import httpapi as _httpapi
                _httpapi.continue_goal_after_turn(
                    {"id": sid}, True,
                    result={"meta": {"reason": "manual_goal_verification"}})
            except Exception:  # noqa: BLE001 — a verify button cannot break the API
                pass
        return 200, out
    elif action == "pause":
        rec = goal.pause(sid, (body or {}).get("note") or "")
        if rec is None:
            return 409, {"ok": False, "error": "no active goal to pause",
                         "goal": goal.load(sid)}
    elif action == "resume":
        rec = goal.resume(sid)
        if rec is None:
            return 409, {"ok": False, "error": "no paused goal to resume",
                         "goal": goal.load(sid)}
        # 2026-11-22 (operator): "resume goal shall start the LLM to pursuit the
        # goal". Reactivating the record alone left the bar saying `active` with
        # nothing running; the turn is started HERE, detached, so the HTTP answer
        # is not held open while the model works.
        try:
            from longrun.core import httpapi as _httpapi
            turn_id = _httpapi.start_goal_turn(sid, (body or {}).get("model"))
        except Exception:  # noqa: BLE001 — the goal is resumed even if no turn starts
            turn_id = None
    elif action == "edit":
        rec = goal.edit(sid, (body or {}).get("objective"))
        if rec is None:
            return 400, {"ok": False, "error": "a goal with an objective is required",
                         "goal": goal.load(sid)}
    elif action == "delete":
        if not goal.delete(sid):
            return 404, {"ok": False, "error": "no goal for this session"}
        return 200, {"ok": True, "deleted": sid, "goal": None,
                     "progress": goal.progress(sid)}
    else:
        return 400, {"ok": False, "error": "unknown action %r" % (action,)}
    out = goal.status(sid)
    out["ok"] = True
    out["goal"] = rec
    # The turn a `resume` started (None for every other action): the caller can
    # say the goal is being pursued instead of only re-rendering `active`.
    out["turn"] = turn_id
    return 200, out


def handle(handler, method, path, qs, body):
    """Return True if this module produced the response.

    Routes: v0.2 core + Sperimentale (memory, subagent, meta, acp, blackboard, swarm).
    """

    # G6 agent-as-model: the opt-in OpenAI-compatible endpoint. Guarded so a
    # broken import/config can never break every other route; OFF by default
    # (the module's own `enabled()` gate returns False until the operator turns
    # it on, so `handle` returns False and the normal dispatch proceeds).
    try:
        from longrun.interop import agent_model
        if agent_model.handle(handler, method, path, qs, body):
            return True
    except Exception:  # noqa: BLE001 — a broken agent-as-model must not kill the API
        pass

    from longrun.orchestrate import orchestration  # JAG-287: Agents & Jobs (/api/agents*, /api/jobs*)
    if orchestration.handle(handler, method, path, qs, body):
        return True

    if method == "GET":
        # v0.2 core GET routes
        # G5: the ONE declared read of the three "done" notions (read-only).
        if path == "/api/done-contract":
            from longrun.plan import done_contract
            return _r(handler, 200, done_contract.status())
        # JAG-533: WHERE the user's data lives, and the state of a running move.
        if path == "/api/home":
            from longrun.core import homemove
            from longrun.util import paths as _paths
            return _r(handler, 200, {"home": _paths.home_status(),
                                     "move": homemove.status()})
        if path == "/api/tools":
            # JAG-488: an explicitly requested backend that is unavailable raises
            # from probe() (never silently run on the host) — report it in the
            # payload instead of failing the whole Settings panel with a 500.
            try:
                _probe = sandbox.probe(force=qs.get("probe") == "1")
            except RuntimeError as _e:
                _probe = {"requested": (registry.load_config().get("sandbox") or {}).get("backend"),
                          "backend": "unavailable", "isolated": False,
                          "error": str(_e), "available": {}}
            # 2026-11-17 (operator: ".matrix is not a full relative path"): the
            # Settings panel must print WHERE the two live zones actually are.
            # `src/Matrix` is relative to the checkout; the runtime dir is under
            # the data home (JAG-533) — it is NOT a `.Matrix` folder in the repo.
            from longrun.tools import matrix_guard as _matrix_guard
            _mx_root, _mx_src, _mx_dot = _matrix_guard.roots()
            return _r(handler, 200, {"tools": registry.catalog(),
                                     "matrix": {"src": _mx_src, "dot": _mx_dot},
                                     "sandbox": _probe,
                                     "sandbox_config": registry.load_config().get("sandbox") or {},
                                     "policy": registry.load_config().get("approvals") or {},
                                     "runtime": registry.load_config().get("runtime") or {},
                                     "verifier": registry.load_config().get("verifier") or {},
                                     "budget": registry.load_config().get("budget") or {},
                                     "bestofn": registry.load_config().get("bestofn") or {},
                                     "goal_verify": registry.load_config().get("goal_verify") or {},
                                     "turn_verify": registry.load_config().get("turn_verify") or {},
                                     "difficulty": registry.load_config().get("difficulty") or {},
                                     "skills_miner": registry.load_config().get("skills_miner") or {},
                                     "reasoning": registry.load_config().get("reasoning") or {},
                                     # V-2 (466d3c88733b): how often each configured deny/
                                     # always-ask rule fires, and which never have —
                                     # the evidence for retiring a dead guardrail.
                                     "rule_firings": registry.policy_report(),
                                     # HA-5 (lot H): enabled tools never called in
                                     # the window, plus the index they cost.
                                     "footprint": registry.footprint(),
                                     "approvals": approvals.stats()})
        if path == "/api/tools/running":
            # 2026-12-31: sandbox jobs AND in-flight gated calls on ONE
            # surface. Before, this listed only sandbox jobs, so a long
            # inline tool (the common case) was invisible here too.
            _running = list(sandbox.running())
            try:
                from longrun.core import toolrun as _toolrun
                _running += _toolrun.list_running()
            except Exception:  # noqa: BLE001 — the sandbox half still answers
                pass
            return _r(handler, 200, {"running": _running})
        # ROUND 180: the composer strip lists the SHELL background jobs (the ones a
        # `shell {background:true}` call detaches). Tool jobs and agent runs keep
        # their own endpoints (the RH Feed section) — one list per object kind.
        if path == "/api/bgjobs":
            from longrun.tools import bgjobs as _bgj
            return _r(handler, 200, _bgj.listing(qs.get("session"),
                                                qs.get("tail") or 600))
        if path == "/api/hooks":
            from longrun.tools import hooks
            return _r(handler, 200, {"hooks": hooks.load(reload=qs.get("reload") == "1"),
                                     "events": list(hooks.EVENTS),
                                     "config": hooks.CONFIG})
        # 2026-11-06: webhook INLETS (external event -> one-agent job). The intake
        # itself is `POST /api/webhook/<id>` (per-hook secret, handled in httpapi
        # before the Longrun token check); these routes are the authenticated CRUD.
        if path == "/api/webhooks":
            from longrun.core import webhooks as _wh
            return _r(handler, 200, _wh.list_hooks())
        if path.startswith("/api/webhooks/") and path.endswith("/deliveries"):
            from longrun.core import webhooks as _wh
            hid = path[len("/api/webhooks/"):-len("/deliveries")].strip("/")
            res = _wh.deliveries(hid, qs.get("limit") or 20)
            return _r(handler, 200 if res.get("ok") else 404, res)
        # Marketplace: the catalogue is DATA (digest-pinned entries), and every
        # install delegates to the installer that already owns the object — so
        # these routes add a shelf, not a new trust boundary.
        if path == "/api/market/catalog":
            from longrun.core import market as _mkt
            return _r(handler, 200, _mkt.search(
                qs.get("q") or "", qs.get("kind") or None, qs.get("category") or None,
                qs.get("featured") in ("1", "true", "yes"), _int(qs.get("limit"), 60),
                qs.get("source") or None, _int(qs.get("offset"), 0)))
        if path == "/api/market/installed":
            from longrun.core import market as _mkt
            res = _mkt.installed()
            # A plugin installed is not a plugin READY: the row also carries the
            # live state of every member, from the owner that runs it.
            res["states"] = _mkt.plugin_states(res.get("installed") or [])
            return _r(handler, 200, res)
        if path == "/api/market/item":
            from longrun.core import market as _mkt
            items, _, _ = _mkt.catalog()
            item = next((i for i in items if i["id"] == qs.get("id")), None)
            if item is None:
                return _r(handler, 404, {"ok": False, "error": "unknown item"})
            return _r(handler, 200, {"ok": True, "item": item})
        if path == "/api/market/audit":
            from longrun.core import market as _mkt
            return _r(handler, 200, _mkt.audit())
        # Which external marketplaces this build can SYNC (and the host each needs).
        if path == "/api/market/sources":
            from longrun.core import market as _mkt
            from longrun.core import market_sync as _ms
            return _r(handler, 200, {"ok": True, "sources": _ms.status(),
                                     "job": _ms.job_status(),
                                     "allow_hosts": _mkt.config_view()["allow_hosts"]})
        # The background import the page started (progress while it runs).
        if path == "/api/market/sync/status":
            from longrun.core import market_sync as _ms
            return _r(handler, 200, {"ok": True, "job": _ms.job_status()})
        # ONLINE search: breadth without mirroring 10k skills. Rows are previews.
        if path == "/api/market/remote":
            from longrun.core import market as _mkt
            from longrun.core import market_sync as _ms
            return _r(handler, 200, _ms.search_remote(
                qs.get("source") or "clawhub", qs.get("q") or "",
                _int(qs.get("limit"), _mkt.config_view().get("remote_search_limit") or 50)))
        # Plugin packages found ON THIS MACHINE (Trae / Claude / OpenClaw), converted
        # but not installed — the adapter reads a vendor manifest, never executes it.
        if path == "/api/market/plugin-scan":
            from longrun.core import market_plugins as _mp
            return _r(handler, 200, _mp.scan())
        # User-defined `/` commands (data/commands.yaml) and the connector view
        # over the catalogue. Both read the ONE store their object already has.
        if path == "/api/commands":
            from longrun.core import commands as _cmds
            return _r(handler, 200, _cmds.list_commands())
        # a81b48468504: the ONE catalogue behind the composer's `/` menu — built-ins,
        # the operator's commands, installed plugin bundles and the documents
        # folders. The WebUI keeps a first-paint fallback and replaces it here.
        if path == "/api/slash":
            from longrun.core import slash as _slash
            return _r(handler, 200, _slash.catalog(qs.get("session") or ""))
        # a81b48468504: the durable plan/spec document behind the plan bar. It is the
        # SESSION's plan object (`stores.propose_plan`), never the task graph.
        if path == "/api/docs":
            from longrun.plan import docs as _docs
            try:
                return _r(handler, 200, _docs.status(qs.get("session") or ""))
            except ValueError as exc:
                return _r(handler, 404, {"ok": False, "error": str(exc)})
        if path == "/api/connectors":
            from longrun.core import connectors as _conn
            return _r(handler, 200, _conn.available())
        # JAG-488: the WHOLE config/ YAML store is editable from the WebUI.
        if path == "/api/config/files":
            from longrun.core import configfiles
            return _r(handler, 200, {"ok": True, "dir": configfiles.CONFIG_DIR,
                                     "files": configfiles.list_files()})
        if path == "/api/config/file":
            from longrun.core import configfiles
            try:
                res = configfiles.read_file(qs.get("name"))
                # ADDITIVE (evo/config-effective): the editor must show the value the
                # runtime RESOLVES, not only the shipped text. The loaders merge a
                # sibling `<name>.local.yaml` on top, so the file and Settings could
                # disagree while both were 'correct'. Old keys are untouched.
                eff = configfiles.effective_file(qs.get("name"))
            except ValueError as e:
                return _r(handler, 400, {"ok": False, "error": str(e)})
            if res.get("ok") and eff.get("overlay_name"):
                res.update(eff)
            return _r(handler, 200 if res.get("ok") else 404, res)
        # JAG-491: structured (object) editors for the config files — every field
        # is a checkbox/number/select/row, never hand-typed YAML.
        if path == "/api/architect/status":
            from longrun.agent import architect as _lra
            sess = _lra.ensure_system_session()
            sid = qs.get("session") or ""
            return _r(handler, 200, {
                "ok": True,
                "system_session": sess["id"],
                "undeletable": True,
                "stateless": True,
                "model": _lra.resolve_automation_model(active_session_id=sid),
                "preferred_cheap_models": list(_lra.PREFERRED_CHEAP_MODELS),
                "session_access": _lra.session_has_access(sid) if sid else False,
                # 61f8ea98b8bc: WHO may exercise the exclusive tools, and WHY — the audit
                # that answers "does the test team hold the privilege?" in one read.
                "privileged": _lra.privileged_sessions(),
            })
        # JAG-535 follow-up: the stateless wipe erases an automation run from the
        # session, the graph and the chat, so these two routes read the ONE
        # persistent ledger of what architect actually wrote.
        if path == "/api/architect/reports":
            from longrun.agent import automation_log as _al
            return _r(handler, 200, {"ok": True,
                                     "runs": _al.read_runs(_int(qs.get("limit"), 20))})
        if path == "/api/architect/writes":
            from longrun.agent import automation_log as _al
            return _r(handler, 200, {"ok": True, "targets": _al.last_write_by_target()})
        if path == "/api/settings":
            from longrun.core import settings as _settings
            try:
                return _r(handler, 200, _settings.view())
            except Exception as e:  # noqa: BLE001 — the panel must still load
                return _r(handler, 500, {"ok": False, "error": str(e)})
        if path == "/api/sandbox":
            return _r(handler, 200, sandbox.probe(force=qs.get("force") == "1"))
        if path == "/api/approvals":
            # 2026-12-08: rows + stats from ONE scan of the session store. The two
            # readers used to each walk all sessions twice (measured 610 ms/poll
            # with 131 sessions); `unified_bundle` answers both in one pass.
            _rows, _stats = approvals.unified_bundle(
                qs.get("status"), _int(qs.get("limit", 100), 100))
            return _r(handler, 200, {"approvals": _rows, "stats": _stats})
        if path.startswith("/api/approvals/"):
            rec = approvals.get_any(path.rsplit("/", 1)[-1])
            return _r(handler, 200, rec) if rec else _r(handler, 404, {"error": "approval not found"})
        if path == "/api/feed/recent":
            since, limit = _int(qs.get("since", 0), 0), _int(qs.get("limit", 40), 40)
            # JAG-431r4: hand the limit to events_since instead of materializing the
            # entire log then slicing — an unbounded replay is a memory-DoS.
            return _r(handler, 200, {"events": _srv().events_since(since, limit=limit)})
        if path == "/api/agent/runs":
            # JAG-431r4: snapshot RUNS under the lock — new_run mutates/pops it, so
            # iterating RUNS.values() unguarded could raise "dictionary changed size
            # during iteration" and drop the connection with no response.
            with RUNS_LOCK:
                _snap = list(RUNS.values())
            return _r(handler, 200, {"runs": [r.public() for r in
                                              sorted(_snap, key=lambda r: r.created,
                                                     reverse=True)]})
        if path.startswith("/api/agent/runs/"):
            st = run_get(path.rsplit("/", 1)[-1])
            return _r(handler, 200, st.public()) if st else _r(handler, 404, {"error": "run not found"})
        if path == "/api/agent/run":  # SSE, tool-enabled loop
            goal = qs.get("goal", "")
            if not goal:
                return _r(handler, 400, {"error": "goal required"})
            max_steps = _int(qs.get("max_steps", 6), 6)
            model = qs.get("model")
            st = new_run(goal, model, max_steps)
            ws, _sess = _session_ws(qs.get("session"))  # JAG-115: the session's folder
            # 2026-11-14: `session=` used to pick only the WORKSPACE and then the
            # session object was dropped, so a session-scoped run (a consumer doing
            # real tool work) left its session EMPTY in the WebUI while the run was
            # recorded under /api/agent/runs — "the sessions are empty" (operator).
            # The streaming path already transcripts a session-bound run
            # (JAG-476/479: goal = user turn, outcome = reply, chat.run/chat.done);
            # hand it the session, and resolve the model ONCE (JAG-478) so the run
            # and the session it shows in cannot disagree.
            if _sess is not None:
                model = agent_model_for(goal, model, _sess) or model
                if model:
                    _srv().set_session_model(_sess["id"], model)
                    _sess = _srv().load_session(_sess["id"]) or _sess
            # A1: an optional acceptance command in the query string (a string;
            # the object form is POST-only).
            acc, acc_err = acceptance_spec(qs.get("acceptance"))
            if acc_err:
                return _r(handler, 400, {"error": acc_err})
            return _sse(handler, agent_stream_gen_v2(goal, max_steps, model, st.id,
                                                     workspace=ws, session_obj=_sess,
                                                     acceptance=acc))

        # --- Sperimentale GET routes ---
        if path == "/api/memory":
            _lazy('memory')
            query_text = qs.get("query", "")
            kind = qs.get("kind")
            limit = _int(qs.get("limit", 20), 20)
            semantic = qs.get("semantic", "").lower() in ("1", "true", "yes")
            if query_text:
                results = _MEMORY.search(query_text, kind, limit, semantic)
                return _r(handler, 200, {"results": [{"score": s, **r} for s, r in results]})
            return _r(handler, 200, _MEMORY.stats())

        if path == "/api/operator-memory":
            from longrun.memory import operator_memory as _om
            return _r(handler, 200, {"facts": _om.list_facts()})

        if path == "/api/mcp/clients":
            _lazy('mcp_client')
            res = _MCP_CLIENT.status()
            # Provenance for the panel: the marketplace RECORD is joined by name
            # (an installed server's client key IS the catalogue item's name), so
            # a hand-pasted client is never labelled with a catalogue.
            try:
                from longrun.core import market as _mkt
                mmap = _mkt.installed_map()
            except Exception:  # noqa: BLE001 — the panel must render without the record
                mmap = {}
            # Copy the clients first: the status payload can be reused, and the
            # provenance attached here must not outlive this response.
            res["clients"] = {k: dict(v) for k, v in (res.get("clients") or {}).items()}
            for name, client in res["clients"].items():
                m = mmap.get(name)
                if m and m.get("kind") in ("mcp", "connector"):
                    client["market"] = {k: m[k] for k in
                                        ("id", "origin", "origin_label", "installed")}
                    if m.get("plugin"):
                        # Installed as a member of a plugin: say which one.
                        client["market"]["plugin"] = m["plugin"]
            return _r(handler, 200, res)

        # --- JAG-109: skills (engine in skills.py) ---
        if path == "/api/skills":
            from longrun.memory import skills as skills_mod
            items = skills_mod.list_skills()
            # HA-2 (lot H): the reachability probe is a capability, so it must be
            # reachable: `?probe=<task>` (up to 5, `|`-separated) asks the SAME
            # ranker the tool uses whether each task surfaces a skill at all.
            _probes = [p.strip() for p in str(qs.get("probe") or "").split("|") if p.strip()][:5]
            try:
                disc = skills_mod.discovery(samples=_probes or None)
            except Exception:  # noqa: BLE001 — a report must never break the list
                disc = {"skills": len(items), "opened": {}, "retrieved": {},
                        "never_opened": [], "never_retrieved": [],
                        "missing_description": [], "probes": []}
            # Provenance: a skill installed from the marketplace carries the record
            # under `market`. The join requires the RECORDED target to be this
            # skill's own directory, so a same-named operator skill is untouched.
            try:
                from longrun.core import market as _mkt
                mmap = _mkt.installed_map()
            except Exception:  # noqa: BLE001 — the list must render without the record
                mmap = {}
            if mmap:
                import os as _os
                # Copy first: `list_skills()` may hand back cached dicts, and a
                # mutation would outlive this response (a removed record's label
                # would stick to the next one).
                items = [dict(i) for i in items]
                for it in items:
                    m = mmap.get(it.get("name") or "")
                    target = (m or {}).get("target") or ""
                    here = _os.path.realpath(it.get("abspath") or "")
                    # `abspath` is the SKILL.md file; the record stores its directory.
                    if target and here and _os.path.realpath(target) in (here, _os.path.dirname(here)):
                        it["market"] = {k: m[k] for k in
                                        ("id", "origin", "origin_label", "installed")}
                        if m.get("plugin"):
                            # A member skill: the panel must name the plugin it came with.
                            it["market"]["plugin"] = m["plugin"]
            return _r(handler, 200, {"skills": items, "count": len(items),
                                     "local_dir": skills_mod.local_dir(),
                                     "discovery": disc})
        if path.startswith("/api/skills/"):
            from longrun.memory import skills as skills_mod
            nm = path[len("/api/skills/"):]
            sk = skills_mod.get_skill(nm)
            return _r(handler, 200, sk) if sk else \
                _r(handler, 404, {"error": "skill not found: %s" % nm})

        if path == "/api/subagent":
            _lazy('subagent')
            sid = qs.get("id")
            st = _SUBAGENT.status(sid)
            # JAG-233: an unknown id yields None; return 404 rather than a bare
            # `null` (which used to reach _send and crash the socket).
            if sid and st is None:
                return _r(handler, 404, {"error": "subagent not found"})
            return _r(handler, 200, st)

        if path == "/api/meta":
            _lazy('meta')
            action = qs.get("action", "status")
            if action == "best":
                return _r(handler, 200, _META.propose_best())
            return _r(handler, 200, _META.status())

        if path == "/api/harness/cycle":
            # H2-7: the recursive-harness cycle reads REAL state (enabled switch,
            # library counts, the last report) — the panel renders this, not a stub.
            from longrun.harness import cycle as _HC
            return _r(handler, 200, _HC.status())

        if path == "/api/goal":
            # G-1: the durable goal behind `/goal` — what the Active-goal bar renders.
            from longrun.plan import goal as _goal
            return _r(handler, 200, _goal.status(qs.get("session") or ""))

        if path == "/api/generate/surfaces":
            # K-3: the ✨ control's registry. The frontend renders ITS list, so no
            # button exists that the backend does not know (never a second truth).
            from longrun.gen import surfaces as _gs
            return _r(handler, 200, {"surfaces": _gs.registry()})

        if path == "/api/blackboard":
            _lazy('swarm')
            eid = qs.get("id")
            topic = qs.get("topic")
            tags = qs.get("tags")
            limit = _int(qs.get("limit", 50), 50)
            tag_list = tags.split(",") if tags else None
            if eid:
                thread = qs.get("thread", "").lower() in ("1", "true", "yes")
                if thread:
                    return _r(handler, 200, {"thread": _SWARM.thread(eid)})
                entry = _SWARM.get(entry_id=eid)
                return _r(handler, 200, entry[0] if entry else {"error": "not found"})
            entries = _SWARM.get(topic=topic, tags=tag_list, limit=limit)
            return _r(handler, 200, {"entries": entries, "stats": _SWARM.stats()})

        if path == "/api/blackboard/watch":
            _lazy('swarm')
            since = _int(qs.get("since", 0), 0)
            # blackboard watcher = loopback tail, kept open on purpose (JAG-48)
            return _sse(handler, _SWARM.watch_gen(since), keepalive=True)

        if path == "/api/checkpoints":
            # JAG-426-fix: this v0.3 route is dispatched BEFORE httpapi's handler
            # (see httpapi.do_GET -> api_v02.handle), so it is the ONLY live
            # GET /api/checkpoints. It used to ignore `session` entirely and return
            # the newest N checkpoints of EVERY session with no turn anchors — the
            # rewind marks a client needs. Now: filter by `session` when given and
            # always include the session's turn anchors (`marks`).
            _lazy('checkpoints')
            limit = _int(qs.get("limit", 500), 500)
            allc = _CHECKPOINTS.list_checkpoints(limit)
            sid = qs.get("session")
            if sid:
                allc = [c for c in allc if c.get("session_id") == sid]
                try:
                    from longrun.memory import rewind as _rew
                    marks = _rew.marks(sid)
                except Exception:  # noqa: BLE001 — marks are additive, never fatal
                    marks = []
                return _r(handler, 200, {"session": sid, "marks": marks,
                                         "checkpoints": allc})
            return _r(handler, 200, {"checkpoints": allc})
        if path.startswith("/api/checkpoints/"):
            _lazy('checkpoints')
            cp_id = path.rsplit("/", 1)[-1]
            manifest = _CHECKPOINTS.get(cp_id)
            return _r(handler, 200, manifest) if manifest else \
                _r(handler, 404, {"error": "checkpoint not found"})

        if path == "/api/routing":
            _lazy('routing')
            return _r(handler, 200, _ROUTING.status())
        if path == "/api/subagents":
            # JAG-451: the Subagents panel — model + fallbacks (routing.yaml), depth
            # (runtime), parallel cap + role briefs (config/subagents.yaml), the live
            # count, and the context model (subagents are ISOLATED).
            try:
                from longrun.agent import subagent as _sub
                from longrun.plan import keepgoing as _kg
                from longrun.tools import registry as _reg
                _lazy('routing')
                _cfg = _sub.load_cfg()
                return _r(handler, 200, {
                    "model": _ROUTING.role_model("subagent"),
                    "fallbacks": _ROUTING.model_chain("subagent")[1:],
                    "max_depth": int((_kg.cfg() or {}).get("subagent_max_depth", 3)),
                    "max_parallel": int(_cfg.get("max_parallel") or 0),
                    "max_per_run": int(_cfg.get("max_per_run", 24) or 0),
                    # The step cap every spawn path defaults to (9041ac882082) — shown so the
                    # panel/CLI can read it instead of guessing a number.
                    "max_steps": _sub.default_steps(),
                    "roles": _cfg.get("roles") or {},
                    # Tool-scope preset source (ONE home): the SAME canonical read-only
                    # surface a plan-locked session may still call. The panel offers it as
                    # the "read-only" preset for a role (a search agent that cannot write);
                    # the persisted truth stays the role's own `tools` list, so the
                    # operator can still edit it and the config stays the only switch.
                    "read_only_tools": sorted(_reg.PLAN_READ_ONLY_TOOLS),
                    "running": _sub.running_count(),
                    "context": "isolated",
                    "config_path": _sub.CFG_PATH,
                "overlay_path": _sub.overlay_path(),
                })
            except Exception as e:  # noqa: BLE001
                return _r(handler, 500, {"error": str(e)})
        if path == "/api/diagnostics":
            from longrun.core import diagnostics
            try:
                host = handler.server.server_address[0]
            except Exception:  # noqa: BLE001 — diagnostics still work without listener metadata
                host = "127.0.0.1"
            try:
                report = diagnostics.collect_bounded(
                    session_id=qs.get("session"), model=qs.get("model"), host=host)
            except Exception:  # noqa: BLE001 — do not expose internals or fake an empty result
                # 2026-12-27: log the cause (never silent) and report a
                # non-countable placeholder — actionable 0, so the badge
                # never shows a fake issue for a failed compute.
                try:
                    import logging as _logging
                    _logging.getLogger(__name__).exception(
                        "diagnostics collect_bounded failed")
                except Exception:  # noqa: BLE001 — logging must never break the route
                    pass
                report = {
                    "ok": False,
                    "generated_at": time.time(),
                    "summary": {"errors": 0, "warnings": 0, "info": 0, "actionable": 0},
                    "issues": [{
                        "code": "diagnostics.unavailable",
                        "severity": "warning",
                        "scope": "global",
                        "title": "Diagnostics could not complete",
                        "message": "Longrun could not complete the settings report. Review Settings → Config files.",
                        "source": "Diagnostics",
                        "action": "config",
                    }],
                }
            return _r(handler, 200, report)
        # JAG-114: global/project rules + workspace selection
        if path == "/api/rules":
            return _r(handler, 200, rules_status(qs))
        if path == "/api/workspace":
            return _r(handler, 200, workspace_get(qs))
        if path == "/api/fs/dirs":  # JAG-121: folder picker for a new session
            return _r(handler, 200, fs_dirs(qs))
        if path == "/api/fs/list":  # JAG-124: workspace file tree
            return _r(handler, 200, fs_list(qs))
        if path == "/api/fs/find":  # JAG-501: keyboard search for folders/files
            return _r(handler, 200, fs_find(qs))
        if path == "/api/fs/read":  # JAG-124: read a text file into the editor
            return _r(handler, 200, fs_read(qs))
        if path == "/api/fs/resolve":  # cb90b1a63502: chat linkifier asks BEFORE minting a link
            return _r(handler, 200, fs_resolve(qs))
        if path == "/api/fs/structured":  # 0f32a4aaf861: YAML/JSON as a display tree
            return _r(handler, 200, fs_structured(qs))
        if path == "/api/fs/sheet":  # EV-45: table preview for a spreadsheet
            return _r(handler, 200, fs_sheet(qs))
        if path == "/api/fs/slides":  # f96cb51739dc: slide canvas for a .pptx
            try:
                return _r(handler, 200, fs_slides(qs))
            except Exception as e:  # noqa: BLE001 — a broken deck is a message
                return _r(handler, 200, {"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
        if path == "/api/fs/raw":  # JAG-150: raw bytes for inline image/pdf preview
            return _fs_raw(handler, qs)
        if path == "/api/term/poll":  # JAG-281: real terminal — new output since cursor
            return _r(handler, 200, term_poll(qs))
        if path == "/api/term/list":  # every live shell, so the panel can TAB them
            return _r(handler, 200, term_list(qs))
        if path == "/api/edits":  # JAG-127: change summary for the run/session
            return _r(handler, 200, edits_summary(qs))
        if path == "/api/edits/diff":  # JAG-127: side-by-side rows for one file
            return _r(handler, 200, edits_diff(qs))
        if path == "/api/git/repos":  # Source Control: the Repositories list
            return _r(handler, 200, git_repos(qs))
        if path == "/api/git/status":  # Source Control: branch + change rows
            return _r(handler, 200, git_status(qs))
        if path == "/api/git/diff":  # Source Control: one file (or one commit)
            return _r(handler, 200, git_diff(qs))
        if path == "/api/git/compare":  # Source Control: two worktrees, tip to tip
            return _r(handler, 200, git_compare(qs))
        if path == "/api/git/review":  # Source Control: review a commit selection
            return _r(handler, 200, git_review(qs))
        if path == "/api/git/live":  # Source Control: the persisted analysis (cross-device)
            return _r(handler, 200, git_live(qs))
        if path == "/api/git/log":  # Source Control: the history window
            return _r(handler, 200, git_log(qs))
        if path == "/api/git/branches":  # Source Control: the branch picker
            return _r(handler, 200, git_branches(qs))
        if path == "/api/git/tags":  # Source Control: recent tags
            return _r(handler, 200, git_tags(qs))
        if path == "/api/git/history":  # Source Control: any cherry-pick/revert mid-flight?
            return _r(handler, 200, git_history(qs))
        if path == "/api/artifacts":  # MyArtifacts: the journal as one index
            return _r(handler, 200, artifacts_list(qs))
        if path == "/api/artifacts/file":  # P6: registry file, by id only
            return artifact_file_response(handler, qs)
        if path == "/api/costs":  # JAG-355: per-session cost ledger + totals
            from longrun.model import costs
            return _r(handler, 200, costs.summary(qs.get("session"),
                                                  _int(qs.get("tail", 60), 60)))
        # JAG-400: CODEBASE index (per workspace) + KNOWLEDGE base (global notebooks)
        if path == "/api/codebase/status":
            return _r(handler, 200, codebase_status(qs))
        if path == "/api/codebase/files":
            return _r(handler, 200, codebase_files(qs))
        if path == "/api/codebase/search":
            return _r(handler, 200, codebase_search(qs))
        if path == "/api/knowledge/status":
            return _r(handler, 200, knowledge_status())
        if path == "/api/knowledge/notebooks":
            return _r(handler, 200, knowledge_notebooks())
        if path == "/api/knowledge/sources":
            return _r(handler, 200, knowledge_sources(qs))
        if path == "/api/knowledge/files":
            return _r(handler, 200, knowledge_files(qs))
        if path == "/api/knowledge/search":
            return _r(handler, 200, knowledge_search(qs))
        if path == "/api/knowledge/read":
            return _r(handler, 200, knowledge_read(qs))
        # JAG-403b: inspect the active research LLM + catalogue (GET)
        if path == "/api/research/model":
            from longrun.research import researchcfg as _rc
            return _r(handler, 200, {"active": _rc.active_model(),
                                     "models": _rc.all_models(),
                                     "depths": ["shallow", "medium", "deep"]})
        # shared index config + embedding picker (used by BOTH stores)
        if path == "/api/index/config":
            return _r(handler, 200, index_config_get())
        if path == "/api/index/embed-models":
            from longrun.model import embed as _embed
            return _r(handler, 200, {"suggested": _embed.SUGGESTED, "current": _embed.model_ref()})
        if path == "/api/index/embed-test":
            from longrun.model import embed as _embed
            return _r(handler, 200, _embed.probe(qs.get("model")))
        # JAG-403: embedding model catalogue + cost log
        if path == "/api/embedding/models":
            from longrun.memory import embedcfg as _ec
            return _r(handler, 200, {"models": _ec.all_models(),
                                     "active": _ec.active_model()})
        if path == "/api/embedding/active":
            from longrun.memory import embedcfg as _ec
            return _r(handler, 200, {"active": _ec.active_model()})
        if path == "/api/embedding/costs":
            from longrun.memory import costlog as _cl
            return _r(handler, 200, _cl.aggregate(qs.get("scope"), qs.get("scope_id")))
        if path == "/api/embedding/costs.csv":
            from longrun.memory import costlog as _cl
            _csv = _cl.export_csv().encode("utf-8")
            handler.send_response(200)
            handler.send_header("Content-Type", "text/csv; charset=utf-8")
            handler.send_header("Content-Disposition",
                                "attachment; filename=embedding-costs.csv")
            # Content-Length is required for HTTP/1.1 keep-alive framing (otherwise the
            # client cannot tell where this body ends and the next response begins).
            handler.send_header("Content-Length", str(len(_csv)))
            handler.end_headers()
            handler.wfile.write(_csv)
            return True

        return False

    if method == "POST":
        # v0.2 core POST routes
        # 2026-11-06: create/update one webhook inlet (the secret is generated
        # server-side and returned ONCE — see core/webhooks.py).
        if path == "/api/webhooks":
            from longrun.core import webhooks as _wh
            res = _wh.save_hook(body or {})
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path.startswith("/api/webhooks/") and path.endswith("/rotate"):
            from longrun.core import webhooks as _wh
            hid = path[len("/api/webhooks/"):-len("/rotate")].strip("/")
            hook = _wh.get_hook(hid)
            if not hook:
                return _r(handler, 404, {"ok": False, "error": "hook not found"})
            res = _wh.save_hook({"id": hid, "agent": hook.get("agent"),
                                 "aim": hook.get("aim") or hook.get("goal"),
                                 "mode": hook.get("mode"),
                                 "enabled": hook.get("enabled"),
                                 "event_field": hook.get("event_field"),
                                 "match_any": hook.get("match_any"), "rotate": True})
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/goal":
            # G-1: pause / resume / edit / delete / start the durable goal.
            return _r(handler, *_goal_action(body or {}))
        # a81b48468504: `/plan` and `/spec` write a reviewed document and lock the
        # session (`stores.set_plan_mode`). The document is written by the
        # backend, so the gate cannot be bypassed by a tool call.
        if path in ("/api/docs/plan", "/api/docs/spec"):
            from longrun.plan import docs as _docs
            b = body or {}
            make = _docs.create_plan if path.endswith("/plan") else _docs.create_spec
            try:
                res = make(b.get("session") or "", b.get("prompt") or "",
                           b.get("model"), origin=str(b.get("origin") or "composer"))
            except ValueError as exc:
                return _r(handler, 400, {"ok": False, "error": str(exc)})
            except RuntimeError as exc:
                text = str(exc)
                return _r(handler, 503 if "no model" in text.lower() else 502,
                          {"ok": False, "error": text})
            except Exception as exc:  # noqa: BLE001 — report, never drop the connection
                return _r(handler, 502, {"ok": False,
                                         "error": "document generation failed: %s" % exc})
            # NEVER `kind=`: `_publish(kind, **data)` owns that name (the event's
            # own kind), and passing it here raised TypeError AFTER the document
            # was written — the response died, the card spun forever, and the
            # session stayed locked with no answer (live 2026-11-16).
            _publish("docs.created", session=b.get("session"),
                     doc_kind=res.get("kind"), path=res.get("path"))
            return _r(handler, 200, res)
        if path in ("/api/docs/approve", "/api/docs/reject", "/api/docs/unlock",
                    "/api/docs/implement"):
            from longrun.plan import docs as _docs
            b = body or {}
            sid = b.get("session") or ""
            try:
                if path.endswith("/approve"):
                    # 2026-11-17: the content decision. `implement` is the SECOND
                    # one (the bar's ▶ / POST /api/docs/implement).
                    res = _docs.approve(sid, implement=b.get("implement") is True)
                elif path.endswith("/implement"):
                    res = _docs.implement(sid)
                elif path.endswith("/reject"):
                    res = _docs.reject(sid, unlock=b.get("unlock", True) is not False)
                else:
                    res = _docs.unlock(sid)
            except ValueError as exc:
                return _r(handler, 400, {"ok": False, "error": str(exc)})
            event = ("docs.approved" if path.endswith("/approve")
                     else "docs.implemented" if path.endswith("/implement")
                     else "docs.rejected" if path.endswith("/reject")
                     else "docs.unlocked")
            _publish(event, session=sid, plan_mode=res.get("plan_mode"),
                     implement=bool((res.get("active") or {}).get("implement")))
            return _r(handler, 200, res)
        if path == "/api/fs/write":  # JAG-124: save the editor buffer to disk
            return _r(handler, 200, fs_write(body))
        if path == "/api/fs/mkdir":  # 2decf525fbe8: create a folder from the browser
            return _r(handler, 200, fs_mkdir(body))
        if path == "/api/edits/undo":  # JAG-127: restore files to their pre-image (REJECT)
            return _r(handler, 200, edits_undo(body))
        if path == "/api/edits/reject":  # JAG-275: explicit reject alias
            return _r(handler, 200, edits_undo(body))
        if path == "/api/edits/approve":  # JAG-275: ACCEPT changes, drop the pending diff
            return _r(handler, 200, edits_approve(body))
        if path == "/api/git/stage":  # Source Control: stage / unstage
            return _r(handler, 200, git_stage(body))
        if path == "/api/git/discard":  # Source Control: throw the change away
            return _r(handler, 200, git_discard(body))
        if path == "/api/git/commit":  # Source Control: commit the index
            return _r(handler, 200, git_commit(body))
        if path == "/api/git/amend":  # Source Control: fold into the last commit
            return _r(handler, 200, git_amend(body))
        if path == "/api/git/switch":  # Source Control: check out / create a branch
            return _r(handler, 200, git_switch(body))
        if path == "/api/git/worktree":  # Source Control: worktree lifecycle (add/remove/prune)
            return _r(handler, 200, git_worktree(body))
        if path == "/api/git/branch":  # Source Control: branch lifecycle (create/delete/rename)
            return _r(handler, 200, git_branch(body))
        if path == "/api/git/fork":  # Source Control: fork a point into a new worktree
            return _r(handler, 200, git_fork(body))
        if path == "/api/git/tag":  # Source Control: tag lifecycle (create/delete/push)
            return _r(handler, 200, git_tag(body))
        if path == "/api/git/cherry-pick":  # Source Control: apply one commit here
            return _r(handler, 200, git_cherry_pick(body))
        if path == "/api/git/revert":  # Source Control: undo one commit (a new commit)
            return _r(handler, 200, git_revert(body))
        if path == "/api/git/reset":  # Source Control: move the branch tip (soft/mixed/hard)
            return _r(handler, 200, git_reset(body))
        if path == "/api/git/history":  # Source Control: abort a conflicted pick/revert
            return _r(handler, 200, git_history_abort(body))
        if path == "/api/git/fetch":  # Source Control: refresh remote-tracking refs
            return _r(handler, 200, git_fetch(body))
        if path == "/api/git/pull":  # Source Control: fast-forward only
            return _r(handler, 200, git_pull(body))
        if path == "/api/git/push":  # Source Control: publish the branch
            return _r(handler, 200, git_push(body))
        if path == "/api/git/sync":  # Source Control: fetch + fast-forward + publish
            return _r(handler, 200, git_sync(body))
        if path == "/api/git/review":  # Source Control: LLM review of a selection (Review Diff)
            return _r(handler, 200, git_review_ai(body))
        if path == "/api/git/compare":  # Source Control: reviewer analysis over a comparison
            return _r(handler, 200, git_compare_ai(body))
        if path == "/api/git/live":  # Source Control: persist / drop the analysis on the server
            res = git_live_save(body)
            # A run-level delete of a pass that is not stored is a real 404.
            return _r(handler, 404 if res.get("missing") else 200, res)
        if path == "/api/costs/refresh":  # JAG-355/JAG-527: cloud cache + official provider table
            from longrun.model import costs
            return _r(handler, 200, costs.refresh_prices())
        if path == "/api/costs/reset":  # JAG-355: clear this session's ledger
            from longrun.model import costs
            return _r(handler, 200, costs.reset((body or {}).get("session")))
        # JAG-400: CODEBASE index (per workspace) + KNOWLEDGE base (global notebooks)
        if path == "/api/codebase/build":
            from longrun.memory import codeindex as _ci
            b = body or {}
            sid = b.get("session")
            ws, _ = _session_ws(sid)
            started = time.monotonic()
            _publish("index.progress", phase="start", session=sid, workspace=ws)

            def _index_progress(details: dict[str, object]) -> None:
                _publish("index.progress", session=sid, workspace=ws, **details)

            try:
                res = _ci.build(ws, force=bool(b.get("force")), progress=_index_progress)
            except Exception as exc:  # noqa: BLE001 — report failures to UI and durable feed
                message = str(exc).replace("\n", " ").strip()
                try:
                    import re as _re
                    message = _re.sub(
                        r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/-]+",
                        r"\1[redacted]", message)
                    message = _re.sub(
                        r"(?i)(api[_-]?key|authorization|token|secret)(\s*[:=]\s*)"
                        r"[^,\s;]+", r"\1\2[redacted]", message)
                except Exception:  # noqa: BLE001 — redaction failure must not hide the build error
                    message = type(exc).__name__
                error = "%s: %s" % (type(exc).__name__, message[:400])
                _publish("index.error", session=sid, workspace=ws, error=error)
                return _r(handler, 500, {"ok": False, "error": error})
            _publish("index.done", session=sid, workspace=ws,
                     files=res.get("files"), chunks=res.get("chunks"),
                     embedded=res.get("embedded"), embed_error=res.get("embed_error"),
                     duration_ms=int((time.monotonic() - started) * 1000))
            return _r(handler, 200, _codebase_hint(ws, res))
        if path == "/api/codebase/search":
            return _r(handler, 200, codebase_search(body or {}))
        if path == "/api/codebase/clear":
            from longrun.memory import codeindex as _ci
            ws, _ = _session_ws((body or {}).get("session"))
            return _r(handler, 200, _ci.clear(ws))
        if path == "/api/knowledge/notebooks":
            return _r(handler, 200, knowledge_notebook_action(body or {}))
        if path == "/api/knowledge/sources":
            return _r(handler, 200, knowledge_source_action(body or {}))
        if path == "/api/knowledge/search":
            return _r(handler, 200, knowledge_search(body or {}))
        if path == "/api/knowledge/discover":
            from longrun.memory import knowledge as _kb
            b = body or {}
            return _r(handler, 200, _kb.discover(b.get("q") or b.get("query"), b.get("n", 5)))
        if path == "/api/knowledge/import":
            from longrun.memory import knowledge as _kb
            b = body or {}
            return _r(handler, 200, _kb.import_candidates(
                b.get("notebook"), b.get("urls") or b.get("refs"),
                session_id=b.get("session_id") or b.get("session") or None))
        if path == "/api/knowledge/clear":
            from longrun.memory import knowledge as _kb
            return _r(handler, 200, _kb.clear())
        # JAG-403k: back-fill vectors for chunks indexed with no embedding model.
        if path == "/api/knowledge/reembed":
            from longrun.memory import knowledge as _kb
            return _r(handler, 200, _kb.reembed())
        # JAG-403b: research agent — discover + iterative summarisation + import.
        if path == "/api/knowledge/research":
            from longrun.research import executor as _rs
            b = body or {}
            return _r(handler, 200, _rs.run(
                query=b.get("q") or b.get("query") or "",
                notebook=b.get("notebook") or "default",
                depth=b.get("depth") or "shallow",
                n=_int(b.get("n"), 5),
                max_rounds=_int(b.get("max_rounds"), 4),
            ))
        # JAG-431r5: auto-route a ref to the right notebook (or create one).
        # Used by the WebUI's "add to knowledge" flow so the agent doesn't have
        # to pick a notebook by hand. Body: {ref, text?, title?, session?}.
        if path == "/api/knowledge/auto-route":
            from longrun.memory import knowledge as _kb
            b = body or {}
            ref = (b.get("ref") or "").strip()
            text = b.get("text")
            session = b.get("session") or None
            if not ref and not text:
                return _r(handler, 400, {"ok": False, "error": "ref or text required"})
            if text:
                res = _kb.add_source_text("auto", ref or "inline://note", text,
                                          title=b.get("title"), session_id=session)
            else:
                res = _kb.add_source("auto", ref, session_id=session)
            _publish("knowledge.auto_route", ok=bool(res.get("ok")),
                     notebook=res.get("notebook"), notebook_auto=res.get("notebook_auto"),
                     recommend_visual=res.get("recommend_visual"))
            return _r(handler, 200 if res.get("ok") else 400, res)
        # JAG-403b: pick / inspect the active research LLM.
        if path == "/api/research/model":
            from longrun.research import researchcfg as _rc
            b = body or {}
            if b.get("model"):
                return _r(handler, 200, _rc.set_active(str(b.get("model") or "")))
            return _r(handler, 200, {"active": _rc.active_model(),
                                     "models": _rc.all_models()})
        if path == "/api/index/config":
            from longrun.memory import indexcfg as _cfg
            return _r(handler, 200, _cfg.save_config(body or {}))
        # JAG-403: switch the active embedding model
        if path == "/api/embedding/active":
            from longrun.memory import embedcfg as _ec
            b = body or {}
            return _r(handler, 200, _ec.set_active(str(b.get("model") or "")))
        # JAG-403: add/remove a PERSONAL embedding model (persisted in the overlay)
        if path == "/api/embedding/models":
            from longrun.memory import embedcfg as _ec
            b = body or {}
            if b.get("remove"):
                return _r(handler, 200, _ec.remove_model(b.get("remove")))
            if b.get("add"):
                return _r(handler, 200, _ec.add_model(b.get("add")))
            return _r(handler, 400, {"error": "add or remove required"})
        if path == "/api/term/exec":  # JAG-281: real terminal — send a command line
            return _r(handler, 200, term_exec(body))
        if path == "/api/term/reset":  # JAG-281: kill the session's shell
            return _r(handler, 200, term_reset(body))
        if path == "/api/market/install":
            # Marketplace install: digest-verified for bytes, opt-in for a server.
            from longrun.core import market as _mkt
            res = _mkt.install(body.get("id"), overwrite=bool(body.get("overwrite")))
            _publish("market.install", id=body.get("id"), ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/commands":
            from longrun.core import commands as _cmds
            res = _cmds.upsert(body)
            _publish("commands.save", name=body.get("name"), ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        # Sync an external marketplace into data/market/imported.json. Read-only
        # against the registry; every fetched artifact is pinned by digest.
        if path == "/api/market/sync":
            from longrun.core import market_sync as _ms
            src = body.get("source") or "mcp-registry"
            # A full registry mirror is minutes long: the page starts a background
            # job and polls /api/market/sync/status. `background: 0` keeps the old
            # synchronous path for the CLI and for tests.
            if body.get("background", True):
                res = _ms.start(src, body.get("limit"), body.get("query") or "")
                _publish("market.sync", source=src, ok=bool(res.get("ok")), background=True)
            else:
                res = _ms.sync(src, body.get("limit"), body.get("query") or "")
                _publish("market.sync", source=src, ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/market/import-remote":
            from longrun.core import market_sync as _ms
            res = _ms.import_one(body.get("source") or "clawhub", body.get("slug") or "")
            _publish("market.import", source=body.get("source"), ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/market/plugin-import":
            from longrun.core import market_plugins as _mp
            src = body.get("path") or body.get("url") or ""
            res = _mp.install(src, overwrite=bool(body.get("overwrite")))
            _publish("market.plugin_import", source=str(src)[:200], ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/connectors/install":
            from longrun.core import connectors as _conn
            res = _conn.install(body.get("id"))
            _publish("connectors.install", id=body.get("id"), ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/connectors/test":
            from longrun.core import connectors as _conn
            return _r(handler, 200, _conn.test(body.get("id")))
        if path == "/api/config/file":
            # JAG-488: validate + atomically write any config/*.yaml, then reload.
            from longrun.core import configfiles
            from longrun.tools import matrix_guard
            try:
                with matrix_guard.NUCLEOUS_EXEC_LOCK:
                    res = configfiles.write_file(body.get("name"), body.get("text"))
            except ValueError as e:
                return _r(handler, 400, {"ok": False, "error": str(e)})
            _publish("config.saved", name=body.get("name"), ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/settings":
            # JAG-491: apply ONE structured section (validated paths + types).
            # 2026-11-17: a CONFIG/POLICY write is an operator act, never a turn's.
            _why = _policy_refusal(body)
            if _why:
                return _r(handler, 403, {"ok": False, "error": _why})
            from longrun.core import settings as _settings
            from longrun.tools import matrix_guard
            try:
                with matrix_guard.NUCLEOUS_EXEC_LOCK:
                    res = _settings.update(body)
            except ValueError as e:
                return _r(handler, 400, {"ok": False, "error": str(e)})
            if res.get("ok"):
                _publish("config.saved", name=body.get("file"), structured=True)
                _publish("policy.changed", file=body.get("file"), actor="operator")
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/tools":
            # 2026-11-17: flip enabled/approval/mode is an operator act (a turn's
            # call is refused; the CLI has no write verb).
            _why = _policy_refusal(body)
            if _why:
                return _r(handler, 403, {"ok": False, "error": _why})
            _res = update_policy(body)
            if _res.get("ok"):
                _changed = sorted((body.get("approvals") or {}).keys()) or [body.get("tool") or "policy"]
                _publish("policy.changed", actor="operator", keys=_changed)
            return _r(handler, 200, _res)
        if path.startswith("/api/sessions/") and path.endswith("/counterfactual/chain"):
            # HD-1 residual: CausalFlow's causal score over a CHAIN of recorded
            # steps, not one. Each step is replayed with the SAME body
            # (`counterfactual_run`), then aggregated into a responsibility score
            # (`counterfactual.score`) that names the responsible step — or says
            # the trace has no single cause.
            sid = path[len("/api/sessions/"):-len("/counterfactual/chain")].strip("/")
            b = body or {}
            out = counterfactual_chain_run(
                sid, b.get("steps") if "steps" in b else b.get("chain"),
                b.get("wait", True), "counterfactual-chain")
            return _r(handler, out.pop("status", 200), out)
        if path.startswith("/api/sessions/") and path.endswith("/counterfactual/model"):
            # HD-1 model branch: replace ONE message of the stored transcript,
            # re-ask the model, compare the next action. Nothing executes.
            sid = path[len("/api/sessions/"):-len("/counterfactual/model")].strip("/")
            b = body or {}
            out = model_counterfactual_run(
                sid, b.get("index"),
                b.get("change") if "change" in b else b.get("args"),
                b.get("model"), "model-counterfactual")
            return _r(handler, out.pop("status", 200), out)
        if path.startswith("/api/sessions/") and path.endswith("/counterfactual"):
            # HD-1: change ONE fact of a recorded read-only call, re-execute it
            # through the same gate, and report whether the observation moved
            # (CausalFlow, arXiv:2605.25338). The workspace is the LIVE tree, so
            # the answer carries that caveat instead of implying a frozen state.
            # Round 16: the body lives in `counterfactual_run` because the
            # `sessions` tool calls the SAME function — one implementation.
            sid = path[len("/api/sessions/"):-len("/counterfactual")].strip("/")
            b = body or {}
            out = counterfactual_run(
                sid, b.get("handle"),
                b.get("change") if "change" in b else b.get("args"),
                b.get("wait", True), "counterfactual")
            return _r(handler, out.pop("status", 200), out)
        if path == "/api/tools/call":
            tool = body.get("tool")
            if not tool:
                return _r(handler, 400, {"error": "tool required"})
            # JAG-127: resolve the session workspace so a file op outside it is gated.
            _lazy('rules')
            _sid = body.get("session") or body.get("run_id")
            _ws = _RULES.resolve_workspace(_srv().load_session(_sid) if _sid else None)
            # Journal file edits under the session id (chat does the same), so the
            # UI's diff/undo works for tool calls made from the API too.
            return _r(handler, 200, gated_call(tool, body.get("args") or {},
                                               body.get("run_id") or body.get("session"),
                                               body.get("wait", True),
                                               body.get("by", "api"), workspace=_ws))
        if path == "/api/tools/cancel":
            job = body.get("job") or body.get("run_id")
            if not job:
                return _r(handler, 400, {"error": "job or run_id required"})
            res = sandbox.cancel(job)
            _publish("tool.cancel", job=job, cancelled=res.get("cancelled"))
            return _r(handler, 200, res)
        if path.startswith("/api/approvals/"):
            aid = path.rsplit("/", 1)[-1]
            res = approvals.decide_any(aid, body.get("decision"),
                                       body.get("by", "webui"))
            if not res.get("ok"):
                code = 404 if "not found" in str(res.get("error") or "") else 400
                return _r(handler, code, res)
            rec = res.get("approval") or {}
            # The decision is already stored; the EVENT must still reach the UI. It
            # used to read `rec["id"]`/`rec["status"]` unconditionally, so any
            # decision whose record left the inbox raised KeyError and the client
            # saw a dropped connection ("Remote end closed") — measured 2026-11-17
            # rejecting a plan/spec, which now closes its row on purpose. The
            # requested id is always known, and `decided` is the honest status of a
            # record that is no longer listed.
            _publish("approval.decided", id=(rec.get("id") or aid),
                     decision=body.get("decision"), by=rec.get("decided_by"),
                     status=rec.get("status") or "decided")
            return _r(handler, 200, rec)
        if path == "/api/agent/control":
            rid, action = body.get("runId") or body.get("run_id"), body.get("action")
            # W5 (point 5): a `steer` action addresses the RUN's own inbox, so a
            # run — even a session-less subagent — is steerable from the caller.
            if str(action or "") == "steer":
                res = push_run_steer(rid, str(body.get("message") or ""),
                                     str(body.get("kind") or "steer_add"))
                return _r(handler, 200 if res.get("ok") else 404, res)
            st = run_control(rid, action)
            if not st:
                return _r(handler, 404, {"error": "run not found or bad action"})
            return _r(handler, 200, st.public())
        if path == "/api/operator-memory":
            # Gap P4: the ONLY write surface for operator memory. A fact
            # exists because this explicit call carried a source - never
            # because content the agent read asked for one.
            from longrun.memory import operator_memory as _om
            try:
                if body.get("correct"):
                    rec = _om.correct(body.get("correct"), body.get("fact"),
                                      body.get("source"))
                else:
                    rec = _om.add_fact(body.get("fact"), body.get("source"),
                                       supersedes=body.get("supersedes"))
            except (ValueError, TypeError) as e:
                return _r(handler, 400, {"error": str(e)})
            return _r(handler, 200, {"ok": True, "fact": rec})

        if path in ("/mcp", "/api/mcp"):
            return _r(handler, 200, _mcp_message(body))

        # --- JAG-108: user-managed external MCP clients (engine lives in mcp_client) ---
        if path == "/api/mcp/clients":
            _lazy('mcp_client')
            res = _MCP_CLIENT.upsert_client(body.get("name"), body)
            _publish("mcp.clients", action="upsert", name=body.get("name"),
                     ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/mcp/clients/remove":
            _lazy('mcp_client')
            res = _MCP_CLIENT.remove_client(body.get("name"))
            _publish("mcp.clients", action="remove", name=body.get("name"),
                     ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/mcp/clients/test":
            _lazy('mcp_client')
            return _r(handler, 200, _MCP_CLIENT.test_client(body))
        if path == "/api/mcp/reload":
            _lazy('mcp_client')
            return _r(handler, 200, _MCP_CLIENT.reload())
        if path == "/api/mcp/local-file":
            # JAG-158: ensure the hand-editable local mcp.json exists, return its path.
            _lazy('mcp_client')
            return _r(handler, 200, {"ok": True, "path": _MCP_CLIENT.ensure_local_file()})
        if path == "/api/agent/run":
            goal = body.get("goal", "")
            if not goal:
                return _r(handler, 400, {"error": "goal required"})
            script = body.get("script")
            if script is not None and not isinstance(script, list):
                return _r(handler, 400, {"error": "script must be a list of actions"})
            acc, acc_err = acceptance_spec(body.get("acceptance"))
            if acc_err:
                return _r(handler, 400, {"error": acc_err})
            result = agent_run_v2(goal, _int(body.get("max_steps", 6), 6), body.get("model"),
                                  script=script, acceptance=acc)
            return _r(handler, 200, result)

        if path == "/api/agent/run/stream":
            # JAG-467 (Paperclip adapter): the SAME run, but the goal arrives in
            # the request BODY and the answer is SSE. `GET /api/agent/run` puts
            # the goal in the query string, which a task goal cannot use (URL
            # length, escaping). Event vocabulary and framing are unchanged.
            goal = body.get("goal")
            if not isinstance(goal, str) or not goal.strip():
                return _r(handler, 400, {"error": "goal required"})
            if "max_steps" in body:
                ms = body.get("max_steps")
                if isinstance(ms, bool) or not isinstance(ms, int) or ms < 1:
                    return _r(handler, 400,
                              {"error": "max_steps must be a positive integer"})
            else:
                ms = 6
            model = body.get("model")
            if model is not None and not isinstance(model, str):
                return _r(handler, 400, {"error": "model must be a string"})
            session = body.get("session")
            if session is not None and not isinstance(session, str):
                return _r(handler, 400, {"error": "session must be a string"})
            st = new_run(goal, model, ms)
            ws, sess = _session_ws(session)
            # JAG-476: one Paperclip task = one VISIBLE session. Only when the
            # caller supplied no session do we create one (and transcript it), so a
            # configured session keeps its "workspace context only" meaning.
            visible = sess if session is not None else None
            if session is None:
                visible = _srv().get_or_create_session(None, _goal_title(goal), ws)
                _srv().publish("session.created", session=visible["id"],
                               title=visible.get("title"))
            # JAG-478: resolve the model ONCE, here, then hand it to the run as an
            # EXPLICIT ref and RECORD it on the session. Before this, the route
            # forwarded the raw body model (None for Paperclip) and `agent_run_v2`
            # resolved the ROLE hint (local weights) while the composer showed the
            # session's own model — a session could display `deepseek-reasoner`
            # while `qwen…` really ran. A run and its session now share ONE model.
            resolved = agent_model_for(goal, model, visible)
            if visible is not None and resolved:
                _srv().set_session_model(visible["id"], resolved)
                visible = _srv().load_session(visible["id"]) or visible
            acc, acc_err = acceptance_spec(body.get("acceptance"))
            if acc_err:
                return _r(handler, 400, {"error": acc_err})
            return _sse(handler, agent_stream_gen_v2(goal, ms, resolved, st.id,
                                                     workspace=ws, session_obj=visible,
                                                     acceptance=acc))

        # --- Sperimentale POST routes ---
        if path == "/api/memory":
            _lazy('memory')
            action = str(body.get("action") or "store").strip().lower()
            if action == "forget":
                # JAG-317: TRUE delete (physical compaction), unlike `invalidate`.
                res = _MEMORY.forget(body.get("target") or body.get("id"))
                _publish("memory.forget", ok=bool(res.get("ok")),
                         removed=res.get("removed"))
                return _r(handler, 200 if res.get("ok") else 400, res)
            if action == "purge":
                res = _MEMORY.purge_invalidated()
                _publish("memory.purge", removed=res.get("removed"))
                return _r(handler, 200, res)
            if action == "invalidate":
                _tgt = (body.get("target") or body.get("id") or "").strip()
                # JAG-431r4b: an invalidate with no target used to silently
                # succeed with {"ok": True} — every tool write was a no-op
                # and the operator got no signal. Require a target.
                if not _tgt:
                    return _r(handler, 400, {"ok": False,
                                             "error": "target (or id) required"})
                _MEMORY.invalidate(_tgt,
                                   reason=str(body.get("reason") or ""))
                return _r(handler, 200, {"ok": True, "target": _tgt})
            if action == "supersede":
                # P2 (N8): invalidate WITH a pointer to the replacing record.
                _tgt = (body.get("target") or body.get("id") or "").strip()
                if not _tgt:
                    return _r(handler, 400, {"ok": False,
                                             "error": "target (or id) required"})
                _MEMORY.supersede(_tgt, by=str(body.get("superseded_by") or ""),
                                  reason=str(body.get("reason") or ""))
                return _r(handler, 200, {"ok": True, "target": _tgt})
            if action == "restore":
                # P2 (N8): re-admit a tombstoned record (last-entry-wins).
                _tgt = (body.get("target") or body.get("id") or "").strip()
                if not _tgt:
                    return _r(handler, 400, {"ok": False,
                                             "error": "target (or id) required"})
                _MEMORY.restore(_tgt, reason=str(body.get("reason") or ""))
                return _r(handler, 200, {"ok": True, "target": _tgt})
            kind = body.get("kind", "memory.store")
            content = body.get("content", "")
            meta = {k: v for k, v in body.items()
                    if k not in ("kind", "content", "action")}
            # JAG-447: a memory posted straight to the API (WebUI form or a human
            # curl) is USER-authored unless told otherwise — never mislabelled as
            # agent-generated. Provenance is what the segregation report counts.
            meta.setdefault("origin", "user")
            meta.setdefault("source", "user")
            rec = _MEMORY.store(kind, content, **meta)
            return _r(handler, 200, rec)

        if path == "/api/subagent/spawn":
            _lazy('subagent')
            # 2026-11-28: the delegated brief is an AIM (`aim`); `goal` stays accepted.
            goal = body.get("aim") or body.get("goal", "")
            if not goal:
                return _r(handler, 400, {"error": "aim required"})
            max_steps = _int(body.get("max_steps", 0), 0) or _SUBAGENT.default_steps()
            # BUG-032 (2026-12-14): this door passed no depth, so the depth
            # gate never fired here (nesting was unbounded on the API path).
            result = _SUBAGENT.spawn(
                goal, parent_run_id=body.get("run_id"),
                max_steps=max_steps, model=body.get("model"),
                depth=_SUBAGENT.depth_of(body.get("run_id")) + 1)
            return _r(handler, 200, result)

        if path == "/api/subagent/collect":
            _lazy('subagent')
            sid = body.get("id") or body.get("subagent_id")
            if not sid:
                return _r(handler, 400, {"error": "subagent_id required"})
            timeout = body.get("timeout", 120)
            result = _SUBAGENT.collect(sid, timeout=timeout)
            return _r(handler, 200, result)

        if path == "/api/subagent/control":
            _lazy('subagent')
            sid = body.get("id") or body.get("subagent_id")
            if not sid:
                return _r(handler, 400, {"error": "subagent_id required"})
            result = _SUBAGENT.control(sid, body.get("action"))
            return _r(handler, 200, result)

        if path == "/api/subagent/steer":
            _lazy('subagent')
            sid = body.get("id") or body.get("subagent_id")
            if not sid:
                return _r(handler, 400, {"error": "subagent_id required"})
            result = _SUBAGENT.steer(sid, body.get("text"))
            return _r(handler, 200, result)

        if path == "/api/meta":
            _lazy('meta')
            action = body.get("action", "run")
            if action == "run":
                n_candidates = _int(body.get("n_candidates", 8), 8)
                candidates = _META.sample_candidates(n=n_candidates)
                report = _META.meta_run(candidates, eval_task_id=body.get("eval_task_id"))
                return _r(handler, 200, report)
            return _r(handler, 200, _META.status())

        if path == "/api/harness/cycle":
            # H2-7: dry_run is the DEFAULT — a real cycle needs the operator to
            # flip LONGRUN_HARNESS_ENABLED=1 (the cycle itself refuses otherwise).
            from longrun.harness import cycle as _HC
            body = body if isinstance(body, dict) else {}
            return _r(handler, 200, _HC.run(body.get("session"),
                                            body.get("domain") or "general",
                                            dry_run=bool(body.get("dry_run", True))))

        if path == "/api/acp":
            _lazy('acp')
            resp = _ACP.handle_http(body)
            return _r(handler, 200, resp if resp else {})

        if path == "/api/acp/connect":
            _lazy('acp')
            name = body.get("name", "")
            url = body.get("url", "")
            if not name or not url:
                return _r(handler, 400, {"error": "name and url required"})
            ok = _ACP.get_manager().connect(name, url, body.get("token"))
            return _r(handler, 200, {"connected": ok, "name": name, "url": url})

        if path == "/api/blackboard":
            _lazy('swarm')
            topic = body.get("topic", "general")
            content = body.get("content", "")
            if not content:
                return _r(handler, 400, {"error": "content required"})
            entry = _SWARM.post(topic, content,
                               tags=body.get("tags"),
                               parent=body.get("parent"),
                               author=body.get("author", "api"),
                               run_id=body.get("run_id"))
            return _r(handler, 200, entry)

        if path == "/api/swarm/run":
            _lazy('swarm')
            # 2026-11-28: the swarm brief is an AIM (`aim`); `goal` stays accepted.
            goal = body.get("aim") or body.get("goal", "")
            if not goal:
                return _r(handler, 400, {"error": "aim required"})
            n_workers = _int(body.get("n_workers", 3), 3)
            from longrun.agent import subagent as _sub
            max_steps = _int(body.get("max_steps", 0), 0) or _sub.default_steps()
            coord = _SWARM.Coordinator()
            report = coord.run_swarm(goal, n_workers, max_steps, body.get("model"))
            return _r(handler, 200, report)

        if path == "/api/matrix/remove":   # JAG-536: the operator's uninstall door
            # The Tools panel is the operator's surface, so the click is the
            # authorisation: no agent-approval round-trip. Only kind=tool is
            # exposed here — `matrix.remove` genuinely uninstalls the whole
            # namespace file and hot-reloads, and it never touches a promoted
            # Nucleous copy. Other kinds stay on the agent/review path.
            kind = str(body.get("kind") or "tool").strip()
            mx_name = str(body.get("name") or "").strip()
            if not mx_name:
                return _r(handler, 400, {"ok": False, "error": "name required"})
            if kind != "tool":
                return _r(handler, 400, {"ok": False,
                                         "error": "only kind=tool is exposed on this route"})
            from longrun.core import matrix as _matrix_mod
            res = _matrix_mod.remove(kind, mx_name)
            # tools.changed is published inside matrix.remove (all callers).
            return _r(handler, 200 if res.get("ok") else 400, res)

        # --- v0.3 POST routes: checkpoints / context / routing ---
        if path == "/api/checkpoints":
            _lazy('checkpoints')
            manifest = _CHECKPOINTS.create(
                label=body.get("label"), session_id=body.get("session"),
                idempotency_key=body.get("idempotency_key"),
                by=body.get("by", "api"))
            return _r(handler, 200 if "error" not in manifest else 400, manifest)
        if path.startswith("/api/checkpoints/") and path.endswith("/rollback"):
            _lazy('checkpoints')
            cp_id = path[len("/api/checkpoints/"):-len("/rollback")]
            res = _CHECKPOINTS.rollback(cp_id, by=body.get("by", "api"))
            return _r(handler, 200 if res.get("ok") else 404, res)
        if path == "/api/context/preview":
            _lazy('context_engine')
            res = _CONTEXT.preview(body.get("session"), body.get("message"),
                                   _int(body.get("budget_tokens",
                                                 _CONTEXT.DEFAULT_BUDGET),
                                        _CONTEXT.DEFAULT_BUDGET))
            return _r(handler, 200 if "error" not in res else 404, res)
        # --- JAG-112: user-editable providers / models -------------------------
        if path == "/api/providers":
            res = provider_upsert(body)
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/providers/models":
            res = provider_add_model(body)
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/providers/default":
            res = provider_set_default(body)
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/providers/reload":
            return _r(handler, 200, provider_reload())
        if path == "/api/providers/test":
            # v654: one real GET /models against the provider — the form runs
            # this automatically after a save, so a broken provider cannot be
            # saved silently. A failed probe is a RESULT, not a bad request:
            # 200 with {ok:false, error: reason}, so the browser console stays
            # clean while the UI prints the reason.
            return _r(handler, 200, provider_test(body))
        if path == "/api/models/test":
            # v655: one REAL chat completion on a model ref — the `test` button
            # beside each LLM picker in Settings ▸ Models. Same verdict shape as
            # the provider probe: 200 with {ok, latency_ms?} or {ok:false, error}.
            return _r(handler, 200, model_test(body))
        if path == "/api/keys":
            # JAG-161: set/clear an env var and persist it to the gitignored .env.
            res = _srv().set_key(body.get("name"), body.get("value"))
            if res.get("ok") and str(body.get("name") or "").strip() == "LONGRUN_TOKEN":
                # Keep the live HTTP gate aligned with the persisted key. The
                # browser can rotate its server token without a restart.
                from longrun.core import httpapi as _httpapi
                _httpapi.sync_runtime_token(body.get("value"))
            if res.get("ok"):
                _publish("settings.changed", area="keys")
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/keys/reveal":
            # JAG-163: on-demand single-value reveal for the eye / copy buttons.
            res = _srv().reveal_key(body.get("name"))
            return _r(handler, 200 if not res.get("error") else 400, res)
        if path == "/api/routing":
            _lazy('routing')
            return _r(handler, 200, _ROUTING.update(body))
        if path == "/api/subagents":
            # JAG-451: update the parallel cap + role briefs (config/subagents.yaml)
            # and, when given, the subagent MODEL / fallbacks (routing.yaml — ONE
            # source of truth, so the Models picker and this panel cannot drift).
            try:
                from longrun.agent import subagent as _sub
                cfg = dict(_sub.load_cfg())
                if "max_parallel" in body:
                    try:
                        cfg["max_parallel"] = max(0, int(body["max_parallel"]))
                    except (TypeError, ValueError):
                        return _r(handler, 400, {"error": "max_parallel must be an integer"})
                # 2026-12-14: the Subagents panel now edits the per-run spawn budget
                # and the child STEP cap too (GET already echoed both). They persist
                # through the SAME overlay writer as every other key here, so the
                # operator overlay still wins over the shipped file.
                if "max_per_run" in body:
                    try:
                        cfg["max_per_run"] = max(0, int(body["max_per_run"]))
                    except (TypeError, ValueError):
                        return _r(handler, 400, {"error": "max_per_run must be an integer"})
                if "max_steps" in body:
                    try:
                        cfg["max_steps"] = max(1, int(body["max_steps"]))
                    except (TypeError, ValueError):
                        return _r(handler, 400, {"error": "max_steps must be an integer"})
                if isinstance(body.get("roles"), dict):
                    # I-1: merge, never flatten — a role may carry `tools`.
                    cfg["roles"] = _sub.merge_roles(cfg.get("roles") or {},
                                                    body["roles"])
                if "model" in body or "fallbacks" in body:
                    upd = {}
                    if "model" in body:
                        upd["model"] = str(body.get("model") or "")
                    if "fallbacks" in body:
                        upd["fallbacks"] = [str(x) for x in (body.get("fallbacks") or [])]
                    _lazy('routing')
                    _ROUTING.update({"roles": {"subagent": upd}})
                _sub.save_cfg(cfg)
                # 2026-12-14: announce the save so EVERY other Settings window /
                # viewer re-reads the panel. The write lands in the operator overlay
                # (`_sub.overlay_path()`); the config-watch publishes that SAME
                # basename for a hand/CLI edit, so one event name covers both.
                _publish("settings.changed", area="subagents",
                         file=os.path.basename(_sub.overlay_path()))
                return _r(handler, 200, {"ok": True})
            except Exception as e:  # noqa: BLE001
                return _r(handler, 500, {"error": str(e)})
        # --- JAG-114: global/project rules + workspace selection --------------
        if path == "/api/rules":
            res = rules_save(body)
            return _r(handler, 200 if res.get("ok") else 400, res)
        # ROUND 180: stop ONE background shell job — the same door the shell tool uses.
        if path == "/api/bgjobs":
            from longrun.tools import bgjobs as _bgj
            res = _bgj.stop(body.get("job"))
            _publish("bgjob.stop", job=body.get("job"), ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)
        # JAG-533: change the data home; the move runs in the BACKGROUND (its
        # progress is polled at GET /api/home and pushed as `home.move`).
        if path == "/api/home/move":
            from longrun.core import homemove
            res = homemove.start(body.get("path") or body.get("home"),
                                 remove_source=body.get("remove_source", True),
                                 move_matrix=body.get("move_matrix", True))
            return _r(handler, 202 if res.get("ok") else 400, res)
        if path == "/api/home/restart":
            from longrun.core import homemove
            res = homemove.restart_supervised()
            return _r(handler, 200 if res.get("ok") else 400, res)
        # 2026-12-13: where the 15-minute snapshot lands. Persisted in config
        # (`backup_dir`); the backup script reads it, the Settings panel writes
        # it — the two can never disagree. Refused inside the data home (a wipe
        # would take the backup with it) or the checkout (git pollution).
        if path == "/api/home/backup":
            from longrun.util import paths as _bp
            from longrun.util.fswrite import path_under as _inside, write_json as _wj
            _raw = str((body or {}).get("path") or "").strip()
            _t = os.path.abspath(os.path.expanduser(_raw)) if _raw else ""
            if not _t:
                return _r(handler, 400, {"ok": False, "error": "path required"})
            if _inside(_t, _bp.DATA_DIR) or _inside(_t, _bp.HOME_DIR):
                return _r(handler, 400, {"ok": False, "error": "the backup folder cannot live inside the data home (a wipe would take it)"})
            if _inside(_t, _bp.REPO_ROOT):
                return _r(handler, 400, {"ok": False, "error": "the backup folder cannot live inside the harness repository"})
            _parent = os.path.dirname(_t)
            if _parent and not os.path.isdir(_parent):
                return _r(handler, 400, {"ok": False, "error": "parent folder does not exist: %s" % _parent})
            try:
                os.makedirs(_t, exist_ok=True)
                _cfg = _bp.read_config()
                _cfg["backup_dir"] = _t
                _wj(_bp.config_file(), _cfg)
            except OSError as _e:
                return _r(handler, 500, {"ok": False, "error": str(_e)})
            return _r(handler, 200, {"ok": True, "backup_dir": _t,
                                     "backup_file": _bp.backup_file()})
        if path == "/api/workspace":
            res = workspace_set(body)
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/architect/access":
            from longrun.agent import architect as _lra
            res = _lra.set_session_access(
                (body or {}).get("session"),
                bool((body or {}).get("allow_architect", (body or {}).get("allowed", False))),
            )
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/architect/automate":
            from longrun.agent import architect as _lra
            b = body or {}
            res = _lra.automate(
                section=b.get("section") or "teamorg",
                instruction=b.get("instruction") or b.get("goal") or "",
                context=b.get("context"),
                session=b.get("session"),
                model=b.get("model"),
                max_steps=_int(b.get("max_steps", 6), 6),
            )
            code = 200 if res.get("ok") else (403 if res.get("permission_denied") else 400)
            return _r(handler, code, res)
        if path == "/api/generate":
            # K-3: one non-agentic completion that returns the TEXT of one WebUI field.
            # It writes nothing — the operator reviews the draft and saves.
            from longrun.gen import generate as _gen
            b = body or {}
            res = _gen.generate(
                surface=b.get("surface"),
                session=b.get("session") or b.get("sid"),
                current=b.get("current") or "",
                hint=b.get("hint") or "",
                extra=b.get("context") or b.get("extra"),
                model=b.get("model"),
            )
            return _r(handler, 200 if res.get("ok") else 400, res)

        return False

    if method == "DELETE":
        # Marketplace: drop the installed RECORD (and, on ?files=1, the skill
        # directory with it). The owning store is never silently edited here.
        if path.startswith("/api/market/installed/"):
            from urllib.parse import unquote
            from longrun.core import market as _mkt
            iid = unquote(path[len("/api/market/installed/"):]).strip("/")
            res = _mkt.forget(iid, remove_target=qs.get("files") in ("1", "true", "yes"))
            _publish("market.remove", id=iid, ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 404, res)
        # A user command is removed by NAME; the composer stops offering it at once.
        if path.startswith("/api/commands/"):
            from urllib.parse import unquote
            from longrun.core import commands as _cmds
            nm = unquote(path[len("/api/commands/"):]).strip("/")
            res = _cmds.remove(nm)
            _publish("commands.remove", name=nm, ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 404, res)
        # 2026-11-06: delete one webhook inlet (its deliveries go with it).
        if path.startswith("/api/webhooks/"):
            from longrun.core import webhooks as _wh
            hid = path[len("/api/webhooks/"):].strip("/")
            res = _wh.delete_hook(hid)
            return _r(handler, 200 if res.get("ok") else 404, res)
        # 76f64a41f747: `costlog.clear()` existed with no route (a dead object: only the
        # acceptance test called it), so the embedding cost ledger could never be
        # reset even though the panel shows it.
        if path == "/api/embedding/costs":
            from longrun.memory import costlog as _cl
            return _r(handler, 200, {"ok": True, "cleared": _cl.clear()})

        # JAG-108: delete a user-managed external MCP client by name.
        if path == "/api/mcp/clients":
            _lazy('mcp_client')
            res = _MCP_CLIENT.remove_client(qs.get("name"))
            _publish("mcp.clients", action="remove", name=qs.get("name"),
                     ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)

        # JAG-109: remove a user-installed (local) skill.
        if path.startswith("/api/skills/"):
            from longrun.memory import skills as skills_mod
            nm = path[len("/api/skills/"):]
            res = skills_mod.remove(nm)
            _publish("skills.remove", name=nm, ok=bool(res.get("ok")))
            return _r(handler, 200 if res.get("ok") else 400, res)

        # JAG-112: remove a provider / a model.
        if path == "/api/providers":
            res = provider_remove(qs.get("id"))
            return _r(handler, 200 if res.get("ok") else 400, res)
        if path == "/api/providers/models":
            res = provider_remove_model(qs.get("provider"), qs.get("model"))
            return _r(handler, 200 if res.get("ok") else 400, res)

        # JAG-536 follow-up: the blackboard is durable by design, but it had no
        # door to be emptied — the panel kept every run forever. ?id= removes one
        # entry, ?topic= clears one topic; no query clears the whole board.
        if path == "/api/blackboard":
            _lazy('swarm')
            eid = qs.get("id")
            if eid:
                res = _SWARM.delete(eid)
                _publish("blackboard.delete", ok=bool(res.get("ok")),
                         removed=res.get("removed"))
            else:
                res = _SWARM.clear(qs.get("topic"))
                _publish("blackboard.clear", ok=bool(res.get("ok")),
                         removed=res.get("removed"))
            return _r(handler, 200 if res.get("ok") else 400, res)

        # JAG-317: a TRUE delete for a stored memory (?target=<mid>), not a tombstone.
        if path == "/api/memory":
            _lazy('memory')
            res = _MEMORY.forget(qs.get("target") or qs.get("id"))
            _publish("memory.forget", ok=bool(res.get("ok")), removed=res.get("removed"))
            return _r(handler, 200 if res.get("ok") else 400, res)

        # JAG-318: true deletes for checkpoints and the approval queue.
        if path.startswith("/api/checkpoints/") and path.strip("/") != "api/checkpoints":
            _lazy('checkpoints')
            cp_id = path[len("/api/checkpoints/"):].strip("/")
            res = _CHECKPOINTS.delete(cp_id)
            return _r(handler, 200 if res.get("ok") else 404, res)
        if path == "/api/checkpoints":
            _lazy('checkpoints')
            return _r(handler, 200, _CHECKPOINTS.prune(_int(qs.get("keep", 100), 100)))
        if path.startswith("/api/approvals/"):
            aid = path[len("/api/approvals/"):].strip("/")
            res = approvals.delete(aid)
            return _r(handler, 200 if res.get("ok") else 404, res)
        if path == "/api/approvals":
            keep_pending = str(qs.get("keep_pending", "1")).lower() not in ("0", "false", "no")
            return _r(handler, 200, approvals.clear(qs.get("status"),
                                                    keep_pending=keep_pending))
        # 11470fa4b9b7: finished background runs stayed in RUNS (and in the "running now"
        # count) until the 200-item cap evicted them. Dropping the finished ones is
        # an explicit action, never a silent cap.
        if path == "/api/agent/runs":
            with RUNS_LOCK:
                _victims = [rid for rid, st in RUNS.items()
                            if str(getattr(st, "status", "")) in ("done", "aborted", "error")]
                for rid in _victims:
                    RUNS.pop(rid, None)
            return _r(handler, 200, {"ok": True, "removed": len(_victims),
                                     "kept": len(RUNS)})
        # 11470fa4b9b7: decided proposals were listed forever with no way to remove them.
        if path == "/api/improvement":
            from longrun.util import improve as _improve
            return _r(handler, 200, _improve.clear_decided())
        return False
    return False


def _sse(handler, gen, keepalive=False):
    return _srv().sse_response(handler, gen, keepalive=keepalive) or True


def _mcp_message(body):
    """Handle one (or a batch of) MCP JSON-RPC message(s)."""
    if isinstance(body, list):
        out = [mcp.handle(m, LocalApi()) for m in body]
        return [r for r in out if r is not None]
    resp = mcp.handle(body, LocalApi())
    return resp if resp is not None else {"jsonrpc": "2.0", "id": None, "result": {}}


def _reload_policy(cfg=None):
    import os
    if cfg is None:
        registry.load_config(reload=True)
    return registry.catalog()


def update_policy(body):
    """POST /api/tools — flip enabled / approval / auto_approve for a tool."""
    # JAG-251: a non-numeric runtime/verifier/bestofn/difficulty/selfevolve value
    # (e.g. {"runtime":{"keepgoing_max":"abc"}}) used to raise out of the handler
    # and DROP the connection. Answer cleanly instead.
    try:
        return _update_policy(body)
    except (TypeError, ValueError) as e:
        return {"ok": False, "error": "invalid settings value: %s" % e}


def _apply_tool_fields(entry, body, name=None):
    """The per-tool policy fields, applied to ONE config entry.

    Shared by the single-tool path and the GROUP path (JAG-498) so the two can
    never drift. Returns an error string, or None on success.

    D-12 (operator, 2026-11-05: *"i can delete hard blocks but never set them again
    to defaults! if i delete a line of the defaults it can be put again, not lost
    forever"*): `{"tool": X, "reset": ["deny"]}` puts ONE field back to the value
    SHIPPED in `config/tools.yaml`. `save_config` stores only the delta, so the
    restored field simply stops being overridden — the default is back, and
    nothing is copied into a second file.
    """
    if "enabled" in body:
        entry["enabled"] = bool(body["enabled"])
    if "approval" in body:
        ap = str(body["approval"] or "").strip().lower()
        if ap not in ("auto", "required", "denied"):
            return "approval must be auto|required|denied"
        entry["approval"] = ap
    # JAG-491: the per-tool ADVANCED fields (the same lists the shipped YAML
    # documents) are editable as objects too. Each is a list of strings.
    for key in ("auto_approve", "roots", "deny", "allow_hosts", "always_ask"):
        if key in body:
            vals = body[key]
            if not isinstance(vals, list):
                return "%s must be a list" % key
            if key in ("deny", "always_ask"):
                # Round 102d (A54 r102c item 2b): the SHIPPED shape of these lists is
                # a mapping `{pattern, why[, proof]}`. `str(mapping)` stored a Python
                # repr, which COMPILES as a regex and blocks nothing — measured live:
                # a deny of `{'pattern': '^zzz$', …}` became the live rule and
                # `classify('zzz')` answered `required`. Normalise through the ONE
                # owner the reader uses (`_deny_parts`), so a mapping written by an
                # operator means the same thing as one shipped in the YAML.
                entry[key] = [p[:500] for p in registry.deny_parts(vals)[0]]
                continue
            _bad = [x for x in vals if isinstance(x, (dict, list))]
            if _bad:
                return "%s must be a list of strings (got a mapping)" % key
            entry[key] = [str(x)[:500] for x in vals if str(x).strip()]
    # D-12: restore ONE field to its shipped value (`reset`) — see the docstring.
    reset = body.get("reset")
    if reset is not None:
        if not isinstance(reset, list):
            return "reset must be a list of field names"
        ship = registry.shipped_tools()
        direct = ship.get(str(name)) if isinstance(ship.get(str(name)), dict) else None
        for key in reset:
            k = str(key)
            if k not in ("auto_approve", "roots", "deny", "allow_hosts", "always_ask",
                         "approval", "enabled"):
                return "reset: unknown field %r" % k
            if direct is not None and k in direct:
                # Round 102d: the shipped value may be the mapping shape; the live
                # list is always patterns (see above) — restore what the LIVE field
                # means, not the file's internal shape.
                if k in ("deny", "always_ask"):
                    entry[k] = [p[:500] for p in registry.deny_parts(direct[k])[0]]
                else:
                    entry[k] = copy.deepcopy(direct[k])
            else:
                # The shipped file keys the NAMESPACE (`shell`, not `shell.exec`), so
                # dropping the override is the restore: `tool_spec` reads the
                # namespace entry, and the overlay stops carrying the key at all.
                entry.pop(k, None)
    return None


def _policy_refusal(body):
    """Why a POLICY write is refused ('' = allowed).

    2026-11-17, second decision (operator: *"two tokens no … don't make permission
    to read .env enough?"*): there is ONE token, the API bearer, and the PERMISSION
    layer is the control (hard denies on the env file). What still separates an
    operator act from an agent's is the origin: a body carrying `session`/`run_id`
    is an in-turn call and is always refused, and every accepted change is
    published as `policy.changed`.
    """
    b = body or {}
    if b.get("session") or b.get("run_id"):
        return "a policy change cannot be made from inside a session/turn"
    return ""


def _update_policy(body):
    # Work on a candidate: validation may fail after earlier fields were changed,
    # and load_config() returns the shared live cache.
    cfg = copy.deepcopy(registry.load_config())
    # JAG-127c: the GLOBAL approval policy (Config panel) — no `tool` needed.
    #   approvals.mode: normal | full ("never ask, only hard-deny blocks")
    #   approvals.outside_workspace: required | auto
    if isinstance(body.get("approvals"), dict):
        ap = cfg.setdefault("approvals", {})
        for k in ("mode", "outside_workspace", "timeout_secs"):
            if k in body["approvals"]:
                ap[k] = body["approvals"][k]
        if "allow_matrix_promote" in body["approvals"]:
            ap["allow_matrix_promote"] = bool(body["approvals"]["allow_matrix_promote"])
        # JAG-510: the DANGEROUS Nucleous unlock. Read live by matrix_guard.
        if "allow_nucleous_write" in body["approvals"]:
            ap["allow_nucleous_write"] = bool(body["approvals"]["allow_nucleous_write"])
        if "matrix_enabled" in body["approvals"]:
            ap["matrix_enabled"] = bool(body["approvals"]["matrix_enabled"])
            try:
                from longrun.core import matrix as _mtx_ap
                _mtx_ap.set_enabled_override(ap["matrix_enabled"])
            except Exception:  # noqa: BLE001
                pass
        # 2026-11-17: the SECOND document check — with approvals.mode=full it also
        # authorises the implementation of a document the agent itself asked for
        # ("auto-approve plans and specs"). Off by default.
        if "auto_implement_documents" in body["approvals"]:
            ap["auto_implement_documents"] = bool(body["approvals"]["auto_implement_documents"])
        # JAG-451: approval policy BY CATEGORY — what the harness may emit on its
        # own. auto = apply without asking · required = raise an approval · denied =
        # never emit. Only known values are accepted (never trust the client).
        kinds = body["approvals"].get("kinds")
        if isinstance(kinds, dict):
            cur = ap.setdefault("kinds", {})
            for name, val in kinds.items():
                v = str(val or "").strip().lower()
                if v in ("auto", "required", "denied"):
                    cur[str(name)] = v
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", policy=dict(ap))
        return {"ok": True, "tools": registry.catalog(), "policy": dict(ap)}
    if isinstance(body.get("runtime"), dict):
        cfg.setdefault("runtime", {})
        # 2026-12-20: `blocked_repeat_cap` joins this whitelist — its Settings
        # field (rtBlkRep) existed and POSTed the key, but the write was
        # silently dropped here, so the knob never persisted. Its successful
        # twin `repeat_success_cap` (rtRepSuc) is persisted from birth.
        for k in ("keepgoing_max", "no_progress_rounds", "max_wall_secs",
                  "subagent_max_depth", "max_parallel_tools",
                  "blocked_repeat_cap", "repeat_success_cap",
                  "failed_repeat_cap", "repeat_progress_window",
                  "repeat_probe_progress"):
            if k in body["runtime"] and body["runtime"][k] is not None:
                cfg["runtime"][k] = int(body["runtime"][k])
        # JAG-431r4: `autocontinue` is a BOOL consumed by plan/keepgoing.py but was
        # never persisted — so the Settings toggle was a no-op both ways (write dropped,
        # read absent -> always rendered checked).
        if "autocontinue" in body["runtime"] and body["runtime"]["autocontinue"] is not None:
            cfg["runtime"]["autocontinue"] = bool(body["runtime"]["autocontinue"])
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", runtime=dict(cfg["runtime"]))
        return {"ok": True, "tools": registry.catalog(), "runtime": dict(cfg["runtime"])}
    # JAG-131: verifier "apply-only-if-green" (modulo: enabled/command/timeout/paths)
    if isinstance(body.get("verifier"), dict):
        v = cfg.setdefault("verifier", {})
        src = body["verifier"]
        if "enabled" in src:
            v["enabled"] = bool(src["enabled"])
        if "command" in src:
            v["command"] = str(src["command"] or "")
        if src.get("timeout_secs") is not None:
            v["timeout_secs"] = int(src["timeout_secs"])
        if isinstance(src.get("paths"), list):
            v["paths"] = [str(p) for p in src["paths"] if str(p).strip()]
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", verifier=dict(v))
        return {"ok": True, "tools": registry.catalog(), "verifier": dict(v)}
    # R3: the per-RUN token ceiling (0 = off). Same shape as the blocks above.
    if isinstance(body.get("budget"), dict):
        b = cfg.setdefault("budget", {})
        src = body["budget"]
        try:
            ceiling = int(src.get("max_tokens_per_run") or 0)
        except (TypeError, ValueError):
            ceiling = 0
        b["max_tokens_per_run"] = max(0, ceiling)
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", budget=dict(b))
        return {"ok": True, "tools": registry.catalog(), "budget": dict(b)}
    # JAG-132: best-of-N + rank (enabled / n / min_score)
    if isinstance(body.get("bestofn"), dict):
        b = cfg.setdefault("bestofn", {})
        src = body["bestofn"]
        if "enabled" in src:
            b["enabled"] = bool(src["enabled"])
        if src.get("n") is not None:
            b["n"] = max(1, min(int(src["n"]), 16))
        if src.get("min_score") is not None:
            b["min_score"] = float(src["min_score"])
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", bestofn=dict(b))
        return {"ok": True, "tools": registry.catalog(), "bestofn": dict(b)}
    # JAG-1: independent GOAL verification (acceptance / judge / judge_model).
    if isinstance(body.get("goal_verify"), dict):
        gv = cfg.setdefault("goal_verify", {})
        src = body["goal_verify"]
        if "acceptance" in src:
            gv["acceptance"] = bool(src["acceptance"])
        if "judge" in src:
            gv["judge"] = bool(src["judge"])
        if "judge_model" in src:
            gv["judge_model"] = str(src["judge_model"] or "").strip()
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", goal_verify=dict(gv))
        return {"ok": True, "tools": registry.catalog(), "goal_verify": dict(gv)}
    # 2026-11-20: the post-turn completeness verifier (enabled / model / max_rounds).
    if isinstance(body.get("turn_verify"), dict):
        tv = cfg.setdefault("turn_verify", {})
        src = body["turn_verify"]
        if "enabled" in src:
            tv["enabled"] = bool(src["enabled"])
        if "model" in src:
            tv["model"] = str(src["model"] or "").strip()
        if src.get("max_rounds") is not None:
            try:
                tv["max_rounds"] = max(0, int(src["max_rounds"]))
            except (TypeError, ValueError):
                pass
        # 2026-12-29: the OPTIONAL REMAINS loop (same turn_verify section). ON
        # starts a fresh turn from the agent's own non-empty **REMAINS** block;
        # `remains_max_rounds` bounds the chain.
        if "remains_loop" in src:
            tv["remains_loop"] = bool(src["remains_loop"])
        if src.get("remains_max_rounds") is not None:
            try:
                tv["remains_max_rounds"] = max(0, int(src["remains_max_rounds"]))
            except (TypeError, ValueError):
                pass
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", turn_verify=dict(tv))
        return {"ok": True, "tools": registry.catalog(), "turn_verify": dict(tv)}
    # JAG-134: difficulty / budget adattivo (enabled / easy_n / medium_n / hard_n / soglie)
    if isinstance(body.get("difficulty"), dict):
        d = cfg.setdefault("difficulty", {})
        src = body["difficulty"]
        if "enabled" in src:
            d["enabled"] = bool(src["enabled"])
        for k in ("easy_n", "medium_n", "hard_n"):
            if src.get(k) is not None:
                d[k] = max(1, min(int(src[k]), 16))
        for k in ("medium_at", "hard_at"):
            if src.get(k) is not None:
                d[k] = max(0.0, min(float(src[k]), 1.0))
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", difficulty=dict(d))
        return {"ok": True, "tools": registry.catalog(), "difficulty": dict(d)}
    # JAG-133/135: self-evolving (miner di sequenze + stadio 2). The section was
    # renamed `selfevolve` -> `skills_miner`, so the miner and the `evolve` worktree
    # controller (the tool) are distinct; the WebUI card reads/writes this key.
    if isinstance(body.get("skills_miner"), dict):
        s = cfg.setdefault("skills_miner", {})
        src = body["skills_miner"]
        for k in ("min_len", "min_count", "max_len", "verify_timeout",
                  "min_green_streak"):
            if src.get(k) is not None:
                s[k] = max(1, int(src[k]))
        if "category" in src:
            s["category"] = str(src["category"] or "auto").strip() or "auto"
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", skills_miner=dict(s))
        return {"ok": True, "tools": registry.catalog(), "skills_miner": dict(s)}
    # JAG-281: thinking effort — OpenAI-compatible `reasoning_effort` (OPT-IN: the
    # field is sent only when enabled AND a valid value is set, so plain/local
    # models that reject it are unaffected by default).
    if isinstance(body.get("reasoning"), dict):
        r = cfg.setdefault("reasoning", {})
        src = body["reasoning"]
        if "enabled" in src:
            r["enabled"] = bool(src["enabled"])
        if "effort" in src:
            eff = str(src["effort"] or "").strip().lower()
            r["effort"] = eff if eff in ("none", "minimal", "low", "medium", "high",
                                         "xhigh", "max") else ""
        # The provider DIALECT of the reasoning parameter. openclaw models this as a
        # per-model `thinkingFormat`; longrun sends ONE shape for every provider unless
        # this is set, which is why a z.ai model ignored the effort (measured 2026-11-01:
        # `enable_thinking` 341 mean reasoning tokens vs `reasoning_effort` 107).
        if "format" in src:
            from longrun.model.rllm import REASONING_FORMATS as _RF
            f = str(src["format"] or "auto").strip().lower()
            r["format"] = f if f in _RF else "auto"
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", reasoning=dict(r))
        return {"ok": True, "tools": registry.catalog(), "reasoning": dict(r)}
    # JAG-488: the `sandbox` block was the ONLY part of config/tools.yaml with no
    # writer — the topbar pill showed the state and nothing could change it.
    if isinstance(body.get("sandbox"), dict):
        sb = cfg.setdefault("sandbox", {})
        src = body["sandbox"]
        if "backend" in src:
            v = str(src["backend"] or "").strip().lower()
            if v not in ("auto", "docker", "bwrap", "nsjail", "none"):
                return {"ok": False, "error":
                        "sandbox.backend must be auto|docker|bwrap|nsjail|none"}
            sb["backend"] = v
        if "image" in src:
            img = str(src["image"] or "").strip()
            if not img or len(img) > 200 or any(c.isspace() for c in img):
                return {"ok": False, "error": "sandbox.image must be an image reference"}
            sb["image"] = img
        if "network" in src:
            sb["network"] = bool(src["network"])
        for k, lo, hi in (("timeout_secs", 1, 86400), ("memory_mb", 16, 65536),
                          ("pids_limit", 8, 65536)):
            if src.get(k) is not None:
                try:
                    n = int(src[k])
                except (TypeError, ValueError):
                    return {"ok": False, "error": "sandbox.%s must be an integer" % k}
                if n < lo or n > hi:
                    return {"ok": False, "error":
                            "sandbox.%s must be between %d and %d" % (k, lo, hi)}
                sb[k] = n
        if src.get("cpus") is not None:
            try:
                c = float(src["cpus"])
            except (TypeError, ValueError):
                return {"ok": False, "error": "sandbox.cpus must be a number"}
            if not (0 < c <= 64):
                return {"ok": False, "error": "sandbox.cpus must be > 0 and <= 64"}
            sb["cpus"] = str(c)
        if "workspace" in src:
            raw_ws = str(src["workspace"] or "").strip()
            ws = raw_ws.rstrip("/")
            # Check the ORIGINAL value: stripping the slash would turn an
            # absolute "/etc" into the relative "etc" and let it through.
            if (not ws or raw_ws.startswith(("/", "\\"))
                    or ".." in ws.split("/")
                    or (len(ws) > 1 and ws[1] == ":")):
                return {"ok": False, "error":
                        "sandbox.workspace must be a relative path inside the repo"}
            sb["workspace"] = ws
        registry.save_config(cfg)
        registry.load_config(reload=True)
        sandbox.invalidate_probe()
        _publish("tools.update", sandbox=dict(sb))
        # An EXPLICIT unavailable backend raises by design (never silently run on
        # the host); report it instead of failing the save.
        try:
            probed = sandbox.probe(force=True)
        except RuntimeError as e:
            probed = {"error": str(e)}
        return {"ok": True, "tools": registry.catalog(), "sandbox": dict(sb),
                "probe": probed}
    # JAG-463: BULK policy — one request for the whole list (the Settings panel's
    # "enable all" / "disable all"). Applies to every tool the registry knows
    # (native + external MCP), so the operator does not have to click 48 rows.
    if body.get("enable_all") or body.get("disable_all"):
        want = bool(body.get("enable_all"))
        names = [t.get("name") for t in registry.catalog() if t.get("name")]
        for _nm in names:
            cfg.setdefault("tools", {}).setdefault(_nm, {})["enabled"] = want
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", bulk=("enable" if want else "disable"),
                 count=len(names))
        return {"ok": True, "updated": len(names), "tools": registry.catalog()}
    # JAG-498: GROUP policy — ONE request for every tool of a namespace, so the
    # Settings panel can "approve all" / enable / disable a whole MCP server
    # (e.g. the 26 `pmcp__gateway.*` tools) or the `fs.*` group without looping
    # one request per row. Applied with the SAME field logic as the single-tool
    # path below (`_apply_tool_fields`) so the two can never drift.
    group = body.get("tools")
    if isinstance(group, list) and group:
        group = [str(n) for n in group if str(n).strip()]
        if not group:
            return {"ok": False, "error": "tools list is empty"}
        for _nm in group:
            entry = cfg.setdefault("tools", {}).setdefault(_nm, {})
            err = _apply_tool_fields(entry, body, _nm)
            if err:
                return {"ok": False, "error": "%s: %s" % (_nm, err)}
        registry.save_config(cfg)
        registry.load_config(reload=True)
        _publish("tools.update", group=len(group), enabled=body.get("enabled"),
                 approval=body.get("approval"))
        return {"ok": True, "updated": len(group), "tools": registry.catalog()}
    name = body.get("tool") or body.get("name")
    if not name:
        return {"error": "tool required", "tools": registry.catalog()}
    entry = cfg.setdefault("tools", {}).setdefault(name, {})
    err = _apply_tool_fields(entry, body, name)
    if err:
        return {"ok": False, "error": err}
    registry.save_config(cfg)
    registry.load_config(reload=True)
    _publish("tools.update", tool=name, enabled=entry.get("enabled"),
             approval=entry.get("approval"))
    return {"ok": True, "tools": registry.catalog()}


def provider_upsert(body):
    """POST /api/providers — add/update a provider (engine: providers.upsert_provider)."""
    _lazy('providers')
    res = _PROVIDERS.upsert_provider(body or {})
    _publish("providers.update", action="upsert", id=(body or {}).get("id"),
             ok=bool(res.get("ok")))
    return res


def provider_remove(pid):
    """DELETE /api/providers?id= — remove or disable a provider."""
    _lazy('providers')
    res = _PROVIDERS.remove_provider(pid)
    _publish("providers.update", action="remove", id=pid, ok=bool(res.get("ok")))
    return res


def provider_add_model(body):
    """POST /api/providers/models — add a model to a provider."""
    _lazy('providers')
    body = body or {}
    res = _PROVIDERS.add_model(body.get("provider"), body.get("model"),
                               body.get("context_length"))
    _publish("providers.update", action="add_model", id=body.get("provider"),
             model=body.get("model"), ok=bool(res.get("ok")))
    return res


def provider_remove_model(pid, mid):
    """DELETE /api/providers/models?provider=&model= — remove a model."""
    _lazy('providers')
    res = _PROVIDERS.remove_model(pid, mid)
    _publish("providers.update", action="remove_model", id=pid, model=mid,
             ok=bool(res.get("ok")))
    return res


def provider_set_default(body):
    """POST /api/providers/default — set the default model reference."""
    _lazy('providers')
    body = body or {}
    res = _PROVIDERS.set_default(body.get("ref") or body.get("default"))
    _publish("providers.update", action="default", ok=bool(res.get("ok")))
    return res


def provider_reload():
    """POST /api/providers/reload — re-read providers + .env (hot reload)."""
    _lazy('providers')
    _PROVIDERS.reload()
    return {"ok": True}


def provider_test(body):
    """POST /api/providers/test — one reachability/auth probe of a provider.

    Body: `{"id": "openrouter"}` for a saved provider, or a full provider object
    (`id` + `kind` + `base_url` + `api_key_env`) so a form can test BEFORE it
    saves. Never raises: a failed test comes back as `{ok: false, error: reason}`.
    """
    _lazy('providers')
    return _PROVIDERS.probe(body or {})


def model_test(body):
    """POST /api/models/test — one REAL chat completion on a model ref.

    Body: `{"ref": "openrouter:vendor/model"}`. Proves the MODEL answers
    (max_tokens=1, prompt "ping") and reports the latency, or the reason it
    failed — the same human-readable mapper the provider probe uses. Never
    raises: a failed test comes back as `{ok: false, error: reason}`.
    """
    _lazy('providers')
    return _PROVIDERS.probe_model((body or {}).get("ref"))


def _browse_roots():
    """Allowed roots, separated with the current platform's path-list separator."""
    import os as _os
    env = _os.environ.get("LONGRUN_BROWSE_ROOTS")
    if env:
        roots = [r.strip() for r in env.split(_os.pathsep) if r.strip()]
    else:
        # JAG-2.8: the home directory PLUS the dynamic workspaces root, so the
        # default workspace of a fresh clone is browsable instead of a dead end.
        roots = [_os.path.expanduser("~")]
        try:
            from longrun.memory import rules as _rm
            base = _rm.workspaces_root()
            if base and base not in roots:
                roots.append(base)
        except Exception:  # noqa: BLE001 — browsing must work without rules
            pass
        # 584a1edb7d0e: an agent writes scratch/derived artifacts to the SYSTEM TEMP dir
        # (pandas `to_excel`, a shell `>` redirect) and the transcript links that
        # file — but the editor refused it with "path outside allowed roots", so a
        # file the agent just produced could not be opened. Add the temp
        # directories as roots (HOME stays [0], so the workspace picker still opens
        # there). System dirs such as /etc stay OUT: `../` traversal is still denied.
        import tempfile as _tf
        seen = {_os.path.realpath(_os.path.expanduser(r)) for r in roots}
        for _t in (_tf.gettempdir(), "/var/tmp"):
            try:
                rp = _os.path.realpath(_t)
                if _os.path.isdir(rp) and rp not in seen:
                    roots.append(rp)
                    seen.add(rp)
            except OSError:
                continue
    return [_os.path.realpath(_os.path.expanduser(r)) for r in roots]


def _path_is_within(path: str, root: str) -> bool:
    """Check path containment without breaking filesystem or drive roots."""
    import os as _os
    try:
        common = _os.path.commonpath([path, root])
        return _os.path.normcase(common) == _os.path.normcase(root)
    except (OSError, ValueError):
        return False


def fs_dirs(qs=None):
    """GET /api/fs/dirs — list sub-directories for the workspace folder picker.

    JAG-2.8: the allowed set is `_fs_allowed_roots`, i.e. the browse roots PLUS the
    session's own workspace — the SAME rule the file-tree endpoints use. The picker
    used to be limited to the browse roots alone, so opening it from a session whose
    workspace lives elsewhere dead-ended with "path outside browse roots" and an
    empty list: the operator could not browse at all from that session.
    """
    import os as _os
    roots = _fs_allowed_roots(qs)
    p = _os.path.realpath(_os.path.expanduser((qs or {}).get("path") or roots[0]))
    if not any(_path_is_within(p, r) for r in roots):
        return {"error": "path outside browse roots", "roots": roots, "path": p}
    if not _os.path.isdir(p):
        return {"error": "not a directory: %s" % p, "roots": roots, "path": p}
    dirs = []
    try:
        with _os.scandir(p) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                        dirs.append({"name": e.name, "path": e.path})
                except OSError:
                    continue
    except OSError as e:
        return {"error": str(e), "roots": roots, "path": p}
    dirs.sort(key=lambda d: d["name"].lower())
    parent = _os.path.dirname(p)
    if not any(_path_is_within(parent, r) for r in roots):
        parent = None
    return {"path": p, "parent": parent, "roots": roots, "dirs": dirs[:500], "count": len(dirs)}


# ---------------------------------------------------------------------------
# JAG-124: workspace file tree + editor (GET /api/fs/list, /api/fs/read,
# POST /api/fs/write). All paths are sandboxed to the browse roots; the tree is
# rooted at the SESSION's workspace so it follows the folder the user opened.
# ---------------------------------------------------------------------------
FS_TEXT_MAX = 1024 * 1024  # 1 MiB: files above this are shown read-only (truncated)


def _ws_root(qs=None) -> str:
    """Root to browse: explicit ?root=, else the session workspace, else browse[0]."""
    import os as _os
    q = qs or {}
    explicit = q.get("root")
    if explicit:
        return _os.path.realpath(_os.path.expanduser(explicit))
    sid = q.get("session")
    if sid:
        ws, _sess = _session_ws(sid)
        if ws:
            return _os.path.realpath(_os.path.expanduser(ws))
    return _browse_roots()[0]


def _session_workspace_roots() -> list[str]:
    """Every existing session workspace, realpath'd and de-duplicated.

    A chat link is opened with the VIEWING session's id, but the file was written
    by ANOTHER agent in ANOTHER workspace (operator: chat hyperlinks do not open).
    The folders come from the session store — never from the client — the SAME
    enumeration the `scope=sessions` artifacts route uses (`stores.list_sessions`).
    A workspace that IS the filesystem root is skipped: it would widen every read
    to the whole disk, which no link needs.
    """
    import os as _os
    out = []
    try:
        from longrun.memory import stores as _stores
        rows = _stores.list_sessions()
    except Exception:  # noqa: BLE001 — an unreadable store contributes no root
        return []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ws = row.get("workspace")
        if not ws:
            continue
        p = _os.path.realpath(_os.path.expanduser(str(ws)))
        if p == _os.path.dirname(p):
            continue  # the filesystem root
        if _os.path.isdir(p) and p not in out:
            out.append(p)
    return out


def _fs_allowed_roots(qs=None) -> list[str]:
    """Return browse roots plus a trusted session workspace, never client root input."""
    import os as _os
    q = qs or {}
    roots = _browse_roots()
    if not q.get("root"):
        workspace = _ws_root(q)
        if workspace and not any(_path_is_within(workspace, root) for root in roots):
            roots.append(workspace)
        # The UNION of every session's workspace: a link written by agent X opens
        # when the operator views it in session Y (2026-12-27).
        for _sws in _session_workspace_roots():
            if not any(_path_is_within(_sws, root) for root in roots):
                roots.append(_sws)
    return roots


def _strip_file_url(raw) -> str:
    """`file:///abs` and `file://localhost/abs` -> `/abs`; anything else unchanged.

    An agent's markdown link may be a `file://` URL; the reply linkifier passes it
    to the resolver unchanged, where it is neither absolute nor relative and died
    as a dead browser link (2026-12-27).
    """
    s = str(raw or "").strip()
    if s[:7].lower() != "file://":
        return s
    s = s[7:]
    if s[:10].lower() == "localhost/":
        s = s[9:]
    return s


def _resolve_fs_arg(path, qs=None) -> str:
    """Resolve a caller-supplied path for the fs endpoints (JAG-354, JAG-364).

    An absolute path is used as-is. A RELATIVE path — agents emit links like
    `viz/trend.png` or `insights.md` — is resolved against the SESSION workspace,
    then each ANCESTOR of that workspace that is still inside a browse root, then
    the process CWD and the browse roots, so a link in the chat opens the file the
    agent actually wrote. The ancestor walk matters because agents work across
    SIBLING projects: a link like `sparkpulse-server/x.py` is correct when the
    workspace is `Repositories/TESTS/Jago` (the file lives in `Repositories/`).
    Returns "" for an empty path; the sandbox check still runs afterwards.
    """
    import os as _os
    raw = _strip_file_url(path)
    if not raw:
        return ""
    p = _os.path.expanduser(raw)
    if _os.path.isabs(p):
        return p
    candidates = []
    try:
        root = _ws_root(qs)
    except Exception:  # noqa: BLE001 — a lookup hint must never be fatal
        root = ""
    try:
        roots = _browse_roots()
    except Exception:  # noqa: BLE001
        roots = []
    if root:
        # JAG-364: the workspace, then its ancestors while they stay inside a
        # browse root (bounded to 12 levels, so it can never walk up to `/`).
        d = _os.path.abspath(_os.path.expanduser(root))
        for _ in range(12):
            candidates.append(_os.path.join(d, p))
            parent = _os.path.dirname(d)
            if parent == d:
                break
            if roots and not any(_path_is_within(parent, r) for r in roots):
                break
            d = parent
    candidates.append(_os.path.join(_os.getcwd(), p))
    for r in roots:
        candidates.append(_os.path.join(r, p))
    for c in candidates:
        try:
            if _os.path.exists(c):
                return c
        except OSError:
            continue
    return candidates[0] if candidates else p


def _safe_fs_path(path, roots=None):
    """Resolve `path` and return it only if inside an allowed root, else None."""
    import os as _os
    roots = roots or _browse_roots()
    p = _os.path.realpath(_os.path.expanduser(path or ""))
    if not any(_path_is_within(p, r) for r in roots):
        return None
    return p


#: How many filesystem entries one link fallback may scan (same bound as `/api/fs/find`).
FS_LINK_SCAN_MAX = 20000


def _link_roots(qs=None) -> list[str]:
    """Roots the link fallback searches, most-likely first.

    The model names a file from the directory IT worked in, which is not always
    the session workspace (A12, live 2026-11-07: workspace `Repositories/TESTS/Jago`,
    file at `Repositories/longrun/envs/osmani-.../notes/PROPOSAL-longrun-changes.md`,
    link written as `notes/PROPOSAL-longrun-changes.md`). The repo the harness runs
    from, the session workspace and that workspace's ancestors cover it; the HOME
    folder itself is never scanned, because a bounded walk there would spend its
    whole budget before reaching the file.
    """
    import os as _os
    roots = []
    home = _os.path.realpath(_os.path.expanduser("~"))

    def add(p):
        if not p:
            return
        p = _os.path.realpath(_os.path.expanduser(str(p)))
        if p != home and p not in roots:
            roots.append(p)

    try:
        from longrun.util.paths import REPO_ROOT as _repo_root
        add(_repo_root)
    except Exception:  # noqa: BLE001 — a lookup hint must never be fatal
        pass
    try:
        add(_ws_root(qs))
    except Exception:  # noqa: BLE001 — a lookup hint must never be fatal
        pass
    try:
        for _sws in _session_workspace_roots():
            add(_sws)
    except Exception:  # noqa: BLE001 — a lookup hint must never be fatal
        pass
    for root in list(roots):
        d = _os.path.dirname(root)
        for _ in range(8):
            if not d or d == _os.path.dirname(d) or _os.path.realpath(d) == home:
                break
            add(d)
            d = _os.path.dirname(d)
    return roots[:8]


def _find_by_tail(rel, qs=None) -> str:
    """The absolute path of a file whose path ENDS WITH `rel`, else "".

    Bounded (FS_LINK_SCAN_MAX per root) and read-only; a link with fewer than two
    components (`VERIFICATION.md`) is ambiguous by nature and is not guessed. The
    newest match wins, so a regenerated artefact beats a stale copy.
    """
    import os as _os
    parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if len(parts) < 2 or ".." in parts:
        return ""
    want = "/" + "/".join(parts)
    allowed = _fs_allowed_roots(qs)
    for root in _link_roots(qs):
        if not _os.path.isdir(root):
            continue
        # Only a root the DOOR may serve can answer (2026-12-27): a match outside
        # the allowed roots would shadow a valid one and be refused anyway.
        if not any(_path_is_within(root, a) for a in allowed):
            continue
        queue, scanned, best, best_ts = [root], 0, "", 0.0
        while queue and scanned < FS_LINK_SCAN_MAX:
            cur = queue.pop(0)
            try:
                entries = list(_os.scandir(cur))
            except OSError:
                continue
            for e in entries:
                scanned += 1
                if scanned >= FS_LINK_SCAN_MAX:
                    break
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                name = e.name.lower()
                if is_dir:
                    if name not in FS_TREE_SKIP:
                        queue.append(e.path)
                    continue
                if not e.path.replace("\\", "/").endswith(want):
                    continue
                try:
                    ts = e.stat().st_mtime
                except OSError:
                    ts = 0.0
                if ts > best_ts or (ts == best_ts and (not best or len(e.path) < len(best))):
                    best, best_ts = e.path, ts
        if best:
            return best
    return ""


def _find_by_basename(name, qs=None) -> str:
    """The absolute path of a file whose NAME equals `name`, else "".

    A one-component link (`report.md`) is ambiguous in general, but the operator's
    link was written by an agent whose file exists in SOME session workspace: search
    that union plus the repo, bounded like `_find_by_tail`. The FIRST root that holds
    a match wins (the same first-root-wins rule `_find_by_tail` uses); within it an
    EXACT-case match beats a case-insensitive one, then newest mtime, then shortest
    path — so a case-only sibling never shadows the file the link actually names.
    """
    import os as _os
    want = str(name or "").replace("\\", "/").strip()
    if not want or "/" in want or ".." in want:
        return ""
    want_l = want.lower()
    allowed = _fs_allowed_roots(qs)
    for root in _link_roots(qs):
        if not _os.path.isdir(root):
            continue
        # Only a root the DOOR may serve can answer: a match outside the allowed
        # roots would shadow a valid one and then be refused (a repo `.env`
        # beating a workspace `.env`), so the caller would see "outside roots"
        # instead of the real in-workspace file (2026-12-27).
        if not any(_path_is_within(root, a) for a in allowed):
            continue
        queue, scanned = [root], 0
        best_exact, best_exact_ts = "", 0.0
        best_ci, best_ci_ts = "", 0.0
        while queue and scanned < FS_LINK_SCAN_MAX:
            cur = queue.pop(0)
            try:
                entries = list(_os.scandir(cur))
            except OSError:
                continue
            for e in entries:
                scanned += 1
                if scanned >= FS_LINK_SCAN_MAX:
                    break
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir:
                    if e.name.lower() not in FS_TREE_SKIP:
                        queue.append(e.path)
                    continue
                exact = e.name == want
                if not exact and e.name.lower() != want_l:
                    continue
                try:
                    ts = e.stat().st_mtime
                except OSError:
                    ts = 0.0
                if exact:
                    if ts > best_exact_ts or (ts == best_exact_ts
                                              and (not best_exact or len(e.path) < len(best_exact))):
                        best_exact, best_exact_ts = e.path, ts
                elif ts > best_ci_ts or (ts == best_ci_ts
                                         and (not best_ci or len(e.path) < len(best_ci))):
                    best_ci, best_ci_ts = e.path, ts
        if best_exact:
            return best_exact
        if best_ci:
            return best_ci
    return ""


def _link_path(path, qs=None) -> str:
    """Resolve a chat/editor LINK: the plain resolution, then a bounded search.

    `/api/fs/read`, `/api/fs/sheet` and `/api/fs/raw` all go through here, so a
    link the operator can click opens the file the agent actually wrote even when
    the session workspace and the agent's working directory disagree. A path that
    still does not exist keeps the old answer (`_resolve_fs_arg`'s candidate), so
    the caller's own "not a file" message stays the one thing the operator sees.
    """
    import os as _os
    allowed = _fs_allowed_roots(qs)

    def _ok(q):
        return bool(q) and _os.path.isfile(q) and any(_path_is_within(q, a) for a in allowed)

    p = _resolve_fs_arg(path, qs)
    if _ok(p):
        return p
    raw = _strip_file_url(path)
    if raw and not _os.path.isabs(_os.path.expanduser(raw)) and "://" not in raw:
        found = _find_by_tail(raw, qs)
        if found:
            return found
        # A bare filename: search the union of session workspaces (2026-12-27).
        if "/" not in raw.replace("\\", "/"):
            found = _find_by_basename(raw, qs)
            if found:
                return found
    return p


def fs_resolve(qs=None) -> dict:
    """GET /api/fs/resolve — does this chat path token name a real, openable file?

    The chat linkifier asks BEFORE minting a clickable editor link
    (cb90b1a63502): a token that does not resolve stays plain text, so a bare
    nonexistent name (`ROLE.md`) never renders as a live-looking dead link.
    Resolution is the SAME judge /api/fs/read uses (`_link_path` +
    `_safe_fs_path` + `_fs_deny`), so a link that resolves here opens there.
    Returns the workspace-RELATIVE path when the file sits inside the session
    workspace (the editor's own coordinate), else the absolute path.
    """
    import os as _os
    import re as _re
    q = qs or {}
    raw = _strip_file_url(q.get("path"))
    if not raw:
        return {"ok": False, "error": "empty path"}
    # A trailing :line (`docs/guide.md:12`) names a line OF the file, not a
    # different file: strip it for resolution; the caller keeps its text.
    _m = _re.match(r"^(.*\.[A-Za-z0-9]+):\d+(?::\d+)?$", raw)
    if _m:
        raw = _m.group(1)
    p = _safe_fs_path(_link_path(raw, q), _fs_allowed_roots(q))
    if not p or not _os.path.isfile(p):
        return {"ok": False, "error": "not a file: %s" % raw}
    _deny = _fs_deny(p)
    if _deny:
        return {"ok": False, "error": "denied: %s" % _deny}
    _ws = _ws_root(q)
    _rel = p
    if _ws and _path_is_within(p, _ws):
        _rel = _os.path.relpath(p, _ws)
    return {"ok": True, "path": _rel}


def _fs_deny(path, tool="fs.read"):
    """The hard-deny rule a READ/PREVIEW/WRITE path matches, or "" (2026-11-21).

    `/api/fs/read`, `/api/fs/structured`, `/api/fs/sheet`, `/api/fs/raw` and
    `/api/fs/write` are the operator's file doors — the same module's other
    entrance to the filesystem. They used to serve the repo `.env` while the TOOL
    layer refused it: one rule, two answers (measured: `fs.read` -> "denied",
    `GET /api/fs/read?path=.../.env` -> 200 with the API bearer and every provider
    key). d03cdd488101: the WRITE door (`POST /api/fs/write`) was the one left out — it
    overwrote `.env` while `fs.write` refused it, so it now asks the same judge
    with the WRITE deny list (`tool="fs.write"`). Every door asks ONE judge
    (`registry.deny_hit`), so the env file has a single answer.
    """
    try:
        from longrun.tools import registry as _reg
        return _reg.deny_hit(tool, {"path": str(path or "")}) or ""
    except Exception:  # noqa: BLE001 — fail CLOSED: an unknown policy never exposes a file
        return "policy unavailable"


FS_TREE_SKIP = {"node_modules", "__pycache__", ".git", ".hg", ".svn", ".venv",
                "venv", "dist", "build", "target", ".mypy_cache", ".pytest_cache",
                ".ruff_cache", ".ipynb_checkpoints"}

FS_TREE_DIR_MAX = 1000
FS_TREE_FILE_MAX = 2000


def fs_list(qs=None) -> dict:
    """GET /api/fs/list — list one directory (dirs first, then files).

    `?session=` roots the browse at that session's workspace; `?path=` selects
    the directory. JAG-509: the operator works INSIDE dot-directories and
    gitignored folders (`.Matrix`, `.agent`, `data/`), and the editor tree used to
    drop every dot-entry — those files were invisible and unopenable. Only VCS
    internals and dependency/build caches stay out (they are thousands of files
    nobody hand-edits). Reading was never restricted by that filter —
    `/api/fs/read` already served any path inside the browse roots — so this
    makes the tree match the filesystem. Read-only, never mutates.
    """
    import os as _os
    q = qs or {}
    root = _ws_root(q)
    p = _safe_fs_path(_resolve_fs_arg(q.get("path"), q) or root,
                      _fs_allowed_roots(q))
    if not p:
        return {"error": "path outside allowed roots", "root": root}
    if not _os.path.isdir(p):
        return {"error": "not a directory: %s" % p, "root": root, "path": p}
    dirs, files = [], []
    try:
        with _os.scandir(p) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.name in FS_TREE_SKIP:
                            continue
                        dirs.append({"name": e.name, "path": e.path, "type": "dir"})
                    elif e.is_file(follow_symlinks=False):
                        files.append({"name": e.name, "path": e.path, "type": "file",
                                      "size": e.stat().st_size})
                except OSError:
                    continue
    except OSError as e:
        return {"error": str(e), "root": root, "path": p}
    dirs.sort(key=lambda d: d["name"].lower())
    files.sort(key=lambda d: d["name"].lower())
    return {"root": root, "path": p, "dirs": dirs[:FS_TREE_DIR_MAX],
            "files": files[:FS_TREE_FILE_MAX],
            "count": len(dirs) + len(files)}


FS_FIND_MAX = 20000  # entries scanned per query: bounded, never a full-disk walk


def fs_find(qs=None) -> dict:
    """GET /api/fs/find — search folders/files by name under the browse root.

    Keyboard-first navigation for the workspace pickers (JAG-501): the operator
    types a fragment, the server walks the tree breadth-first and returns the
    closest matches (exact > prefix > substring, dirs before files), so a deep
    folder is one Enter away instead of a dozen clicks. Read-only, sandboxed to
    the same roots as /api/fs/list, and bounded by FS_FIND_MAX entries.
    """
    import os as _os
    q = qs or {}
    term = str(q.get("q") or "").strip().lower()
    kind = str(q.get("kind") or "any")
    if kind not in ("dir", "file", "any"):
        kind = "any"
    try:
        limit = max(1, min(200, int(q.get("limit") or 60)))
    except (TypeError, ValueError):
        limit = 60
    if not term:
        return {"error": "q required", "results": [], "count": 0}
    root = _ws_root(q)
    start = _safe_fs_path(_resolve_fs_arg(q.get("path"), q) or root,
                          _fs_allowed_roots(q))
    if not start:
        return {"error": "path outside allowed roots", "root": root, "results": []}
    if not _os.path.isdir(start):
        return {"error": "not a directory: %s" % start, "root": root, "results": []}
    skip = FS_TREE_SKIP
    hits, scanned, queue = [], 0, [start]
    while queue and scanned < FS_FIND_MAX:
        cur = queue.pop(0)
        try:
            entries = list(_os.scandir(cur))
        except OSError:
            continue
        for e in entries:
            scanned += 1
            if scanned >= FS_FIND_MAX:
                break
            name = e.name
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                # JAG-509: same visibility rule as the editor tree — hidden and
                # gitignored folders are searchable; only VCS/cache noise is not.
                if name.lower() in skip:
                    continue
                queue.append(e.path)
            low = name.lower()
            if kind == "dir" and not is_dir:
                continue
            if kind == "file" and is_dir:
                continue
            if term not in low:
                continue
            score = 0 if low == term else (1 if low.startswith(term) else 2)
            try:
                rel = _os.path.relpath(e.path, start)
            except ValueError:
                rel = name
            hits.append({"name": name, "path": e.path, "rel": rel,
                         "dir": is_dir, "score": score})
        if len(hits) >= limit * 4:
            break
    hits.sort(key=lambda h: (h["score"], not h["dir"], len(h["rel"]), h["rel"].lower()))
    return {"root": root, "path": start, "q": term, "kind": kind,
            "results": hits[:limit], "count": len(hits), "scanned": scanned}


def fs_read(qs=None) -> dict:
    """GET /api/fs/read — return a text file's content for the editor.

    Binary files report `binary: True` with empty text; files over FS_TEXT_MAX
    are truncated and flagged so the UI can lock the editor.
    """
    import os as _os
    q = qs or {}
    p = _safe_fs_path(_link_path(q.get("path"), q), _fs_allowed_roots(q))
    if not p:
        return {"error": "path outside allowed roots"}
    _deny = _fs_deny(p)
    if _deny:
        return {"error": "denied: %s" % _deny}
    if not _os.path.isfile(p):
        return {"error": "not a file: %s" % p}
    size = _os.path.getsize(p)
    if size > FS_TEXT_MAX:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(FS_TEXT_MAX)
        return {"path": p, "text": text, "size": size, "truncated": True, "binary": False}
    try:
        with open(p, "r", encoding="utf-8") as f:
            text = f.read()
    except (UnicodeDecodeError, ValueError):
        return {"path": p, "text": "", "size": size, "truncated": False, "binary": True}
    return {"path": p, "text": text, "size": size, "truncated": False, "binary": False}


# 0f32a4aaf861: a YAML/JSON document has a STRUCTURED view (tree), not only its source.
# The parse happens here with the SAME loader the harness uses (PyYAML safe_load /
# json), so the preview can never disagree with the effective configuration; the
# browser never grows a second YAML parser. Deliberately bounded: a big document
# is cut, never allowed to freeze the window.
FS_STRUCT_MAX_NODES = 4000
FS_STRUCT_MAX_DEPTH = 24
FS_STRUCT_MAX_ITEMS = 200
FS_STRUCT_MAX_CHARS = 400


def _struct_scalar(v):
    """One leaf as {t, v}: the type is what the tree colours, never a repr."""
    if v is None:
        return {"t": "null", "v": "null"}
    if isinstance(v, bool):
        return {"t": "bool", "v": "true" if v else "false"}
    if isinstance(v, (int, float)):
        return {"t": "num", "v": _sheet_cell(v)}
    s = str(v)
    if len(s) > FS_STRUCT_MAX_CHARS:
        s = s[:FS_STRUCT_MAX_CHARS] + "…"
    return {"t": "str", "v": s}


def _struct_node(v, depth, budget):
    if budget["n"] <= 0 or depth > FS_STRUCT_MAX_DEPTH:
        budget["cut"] = True
        return {"t": "null", "v": "…"}
    budget["n"] -= 1
    if isinstance(v, dict):
        items = []
        for i, (k, val) in enumerate(v.items()):
            if i >= FS_STRUCT_MAX_ITEMS or budget["n"] <= 0:
                budget["cut"] = True
                break
            items.append([str(k), _struct_node(val, depth + 1, budget)])
        return {"t": "map", "n": len(v), "v": items}
    if isinstance(v, (list, tuple)):
        items = []
        for i, val in enumerate(v):
            if i >= FS_STRUCT_MAX_ITEMS or budget["n"] <= 0:
                budget["cut"] = True
                break
            items.append(_struct_node(val, depth + 1, budget))
        return {"t": "seq", "n": len(v), "v": items}
    return _struct_scalar(v)


def fs_structured(qs=None) -> dict:
    """GET /api/fs/structured — a YAML/JSON file as a display tree.

    Returns ``{ok, path, format, tree, truncated, nodes}``; a parse or size
    problem is a message the window shows, never a silent empty tree.
    """
    import json as _json
    import os as _os
    q = qs or {}
    p = _safe_fs_path(_link_path(q.get("path"), q), _fs_allowed_roots(q))
    if not p:
        return {"ok": False, "error": "path outside allowed roots"}
    _deny = _fs_deny(p)
    if _deny:
        return {"ok": False, "error": "denied: %s" % _deny}
    if not _os.path.isfile(p):
        return {"ok": False, "error": "not a file: %s" % p}
    ext = _os.path.splitext(p)[1].lower()
    if ext in (".json", ".geojson", ".ipynb"):
        fmt = "json"
    elif ext in (".yaml", ".yml"):
        fmt = "yaml"
    else:
        return {"ok": False, "path": p,
                "error": "no structured view for %s" % (ext or "this file")}
    size = _os.path.getsize(p)
    if size > FS_TEXT_MAX:
        return {"ok": False, "path": p, "size": size, "format": fmt,
                "error": "the file is larger than the server's text limit"}
    try:
        with open(p, "r", encoding="utf-8") as f:
            text = f.read()
    except (UnicodeDecodeError, ValueError):
        return {"ok": False, "path": p, "format": fmt,
                "error": "not a UTF-8 text file"}
    try:
        if fmt == "yaml":
            import yaml
            doc = yaml.safe_load(text)
        else:
            doc = _json.loads(text)
    except Exception as e:  # noqa: BLE001 — a parse error is the message
        return {"ok": False, "path": p, "format": fmt,
                "error": "cannot parse %s: %s" % (fmt, e)}
    budget = {"n": FS_STRUCT_MAX_NODES, "cut": False}
    tree = _struct_node(doc, 0, budget)
    return {"ok": True, "path": p, "format": fmt, "tree": tree,
            "truncated": bool(budget["cut"]),
            "nodes": FS_STRUCT_MAX_NODES - budget["n"]}



def _sheet_cell(v):
    """One cell as display text — a spreadsheet value is never a Python repr."""
    import datetime as _dt
    if v is None:
        return ""
    if isinstance(v, _dt.datetime):
        # a midnight timestamp is a DATE cell in every spreadsheet the operator
        # sees; printing the zero time made 40 rows of "T00:00:00" noise.
        return v.date().isoformat() if v.time() == _dt.time(0, 0) else v.isoformat()
    if isinstance(v, (_dt.date, _dt.time)):
        return v.isoformat()
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return ""
        return ("%.10g" % v)
    return str(v)


SHEET_MAX_ROWS = 200
SHEET_MAX_COLS = 60


def fs_sheet(qs=None) -> dict:
    """GET /api/fs/sheet — the editor's TABLE preview for a workbook.

    Why a route and not the file itself: an `.xlsx` is a zip of XML, so
    `/api/fs/read` correctly reports `binary: true` and the dock could only say
    "binary file — no preview". That is a UI that hides real data the operator
    owns. This returns the FIRST N rows of one sheet as text cells, with the
    sheet names, so the dock renders a table (read-only: editing a workbook
    through a text panel is not a thing).

    Deliberately bounded (SHEET_MAX_ROWS x SHEET_MAX_COLS) and `data_only`:
    formulas arrive as their last computed value, and one huge sheet can never
    freeze the panel. `truncated` says the cut happened — the panel shows it.
    """
    import os as _os
    q = qs or {}
    p = _safe_fs_path(_link_path(q.get("path"), q), _fs_allowed_roots(q))
    if not p:
        return {"error": "path outside allowed roots"}
    _deny = _fs_deny(p)
    if _deny:
        return {"error": "denied: %s" % _deny}
    if not _os.path.isfile(p):
        return {"error": "not a file: %s" % p}
    ext = _os.path.splitext(p)[1].lower()
    if ext not in (".xlsx", ".xlsm"):
        return {"error": "not a workbook: %s (only .xlsx/.xlsm have a table "
                         "preview — .xls needs Excel itself)" % ext,
                "path": p}
    try:
        from openpyxl import load_workbook
    except Exception:  # noqa: BLE001 — a missing optional dep is a message, not a 500
        return {"error": "openpyxl is not installed on the server", "path": p}
    try:
        wb = load_workbook(p, read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 — a corrupt file must not break the panel
        return {"error": "%s: %s" % (type(e).__name__, e), "path": p}
    try:
        names = list(wb.sheetnames or [])
        if not names:
            return {"path": p, "sheets": [], "sheet": "", "rows": [],
                    "truncated": False}
        want = str(q.get("sheet") or "").strip()
        name = want if want in names else names[0]
        ws = wb[name]
        rows, cut = [], False
        for r in ws.iter_rows(max_row=SHEET_MAX_ROWS, max_col=SHEET_MAX_COLS,
                              values_only=True):
            cells = [_sheet_cell(v) for v in r]
            # openpyxl pads every row to the sheet's widest column: trim the
            # trailing empties so a 3-column table is 3 columns in the panel.
            while cells and not cells[-1].strip():
                cells.pop()
            rows.append(cells)
            if len(rows) >= SHEET_MAX_ROWS:
                cut = True
                break
        # Trailing empty rows are zip padding, not data: drop them so the table
        # is the table and not 200 blank lines.
        while rows and not any(str(c).strip() for c in rows[-1]):
            rows.pop()
        return {"path": p, "sheets": names, "sheet": name, "rows": rows,
                "truncated": bool(cut), "max_rows": SHEET_MAX_ROWS,
                "max_cols": SHEET_MAX_COLS,
                "dims": {"rows": int(ws.max_row or 0),
                         "cols": int(ws.max_column or 0)}}
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001
            pass


# f96cb51739dc: a .pptx is a zip of XML — like a workbook, the text panel could only say
# "binary file". python-pptx (already an optional dependency of this host) reads
# the deck into slides/shapes with their REAL geometry, so the window can draw a
# slide canvas (the approach browser viewers such as PPTXjs take, but the parse
# stays on the server: no second PPTX parser is shipped to the browser).
SLIDES_MAX = 60
SLIDES_MAX_SHAPES = 80
SLIDES_MAX_PARAS = 40
SLIDES_MAX_TEXT = 1200
SLIDES_MAX_TABLE_ROWS = 30
SLIDES_MAX_TABLE_COLS = 12
SLIDES_MAX_IMAGES = 40
SLIDES_MAX_IMAGE_BYTES = 1500000
SLIDE_STAGE_PX = 960


def _slide_rgb(run, default="#24292f"):
    try:
        rgb = run.font.color.rgb
        if rgb is not None:
            return "#" + str(rgb)
    except Exception:  # noqa: BLE001 — theme colours are not RGB
        pass
    return default


def _slide_align(par):
    try:
        a = str(par.alignment or "").lower()
    except Exception:  # noqa: BLE001
        return "left"
    if "center" in a:
        return "center"
    if "right" in a:
        return "right"
    if "justify" in a:
        return "justify"
    return "left"


def _slide_fill(shape):
    try:
        rgb = shape.fill.fore_color.rgb
        if rgb is not None:
            return "#" + str(rgb)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _slide_paras(tf):
    out = []
    for i, par in enumerate(getattr(tf, "paragraphs", []) or []):
        if i >= SLIDES_MAX_PARAS:
            break
        text = "".join((r.text or "") for r in (par.runs or []))
        if not text and not out:
            continue                    # a leading empty paragraph is padding
        size, bold, color = None, False, "#24292f"
        for r in (par.runs or []):
            try:
                if r.font.size is not None and size is None:
                    size = round(float(r.font.size.pt), 1)
            except Exception:  # noqa: BLE001
                pass
            if r.font.bold:
                bold = True
            color = _slide_rgb(r, color)
        out.append({"t": text[:SLIDES_MAX_TEXT], "lv": int(par.level or 0),
                    "sz": size, "b": bold, "c": color, "al": _slide_align(par)})
    return out


def _slide_shape(shape, sw, shh, budget):
    """One shape as fractions of the slide, or None when it carries no content."""
    try:
        l, t = float(shape.left or 0), float(shape.top or 0)
        w, h = float(shape.width or 0), float(shape.height or 0)
    except Exception:  # noqa: BLE001
        return None
    if w <= 0 or h <= 0 or sw <= 0 or shh <= 0:
        return None
    box = {"x": max(0.0, min(1.0, l / sw)), "y": max(0.0, min(1.0, t / shh)),
           "w": max(0.0, min(1.0, w / sw)), "h": max(0.0, min(1.0, h / shh))}
    if box["x"] >= 1 or box["y"] >= 1:
        return None
    if getattr(shape, "has_text_frame", False):
        paras = _slide_paras(shape.text_frame)
        if paras:
            return dict(box, k="text", paras=paras, bg=_slide_fill(shape),
                        va=str(getattr(shape.text_frame, "vertical_anchor", "") or "").lower())
    if getattr(shape, "has_table", False):
        rows = []
        tbl = shape.table
        for ri, r in enumerate(tbl.rows):
            if ri >= SLIDES_MAX_TABLE_ROWS:
                break
            cells = []
            for ci, c in enumerate(r.cells):
                if ci >= SLIDES_MAX_TABLE_COLS:
                    break
                cells.append(str(c.text or "")[:400])
            rows.append(cells)
        if rows:
            return dict(box, k="table", rows=rows)
    try:
        img = shape.image
    except Exception:  # noqa: BLE001 — not a picture shape
        img = None
    if img is not None and budget["images"] < SLIDES_MAX_IMAGES:
        blob = img.blob or b""
        ctype = str(img.content_type or "").lower()
        if (len(blob) <= SLIDES_MAX_IMAGE_BYTES
                and ctype in ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp")):
            import base64
            budget["images"] += 1
            return dict(box, k="image", ctype=ctype,
                        src="data:%s;base64,%s" % (ctype, base64.b64encode(blob).decode("ascii")))
    return None


def fs_slides(qs=None) -> dict:
    """GET /api/fs/slides — a .pptx as slides with their real geometry.

    Returns ``{ok, path, w, h, slides:[{n,title,notes,shapes:[…]}], truncated}``
    where a shape's x/y/w/h are fractions of the slide and text carries its size,
    weight, colour and alignment. Bounded so a 200-slide deck cannot freeze the
    window. A parse failure (or a legacy `.ppt`) is a message, never a blank deck.
    """
    import os as _os
    q = qs or {}
    p = _safe_fs_path(_link_path(q.get("path"), q), _fs_allowed_roots(q))
    if not p:
        return {"ok": False, "error": "path outside allowed roots"}
    if not _os.path.isfile(p):
        return {"ok": False, "error": "not a file: %s" % p}
    ext = _os.path.splitext(p)[1].lower()
    if ext not in (".pptx", ".pptm"):
        return {"ok": False, "path": p,
                "error": "no slide view for %s (PowerPoint 97 .ppt needs a converter; "
                         "save it as .pptx)" % (ext or "this file")}
    try:
        from pptx import Presentation
    except Exception:  # noqa: BLE001 — a missing optional dep is a message
        return {"ok": False, "path": p, "error": "python-pptx is not installed on the server"}
    try:
        prs = Presentation(p)
    except Exception as e:  # noqa: BLE001 — a corrupt deck must not break the panel
        return {"ok": False, "path": p, "error": "%s: %s" % (type(e).__name__, e)}
    sw, sh = float(prs.slide_width or 0), float(prs.slide_height or 0)
    budget = {"images": 0}
    slides, cut = [], False
    for idx, slide in enumerate(prs.slides):
        if idx >= SLIDES_MAX:
            cut = True
            break
        shapes = []
        for shp in slide.shapes:
            if len(shapes) >= SLIDES_MAX_SHAPES:
                cut = True
                break
            try:
                got = _slide_shape(shp, sw, sh, budget)
            except Exception:  # noqa: BLE001 — one odd shape must not lose the deck
                got = None
            if got:
                shapes.append(got)
        title = ""
        try:
            if slide.shapes.title is not None:
                title = str(slide.shapes.title.text or "").strip()
        except Exception:  # noqa: BLE001
            title = ""
        if not title:
            for sp in shapes:
                if sp.get("k") == "text":
                    for par in sp.get("paras") or []:
                        if par.get("t", "").strip():
                            title = par["t"].strip()
                            break
                if title:
                    break
        notes = ""
        try:
            if slide.has_notes_slide:
                notes = str(slide.notes_slide.notes_text_frame.text or "").strip()
        except Exception:  # noqa: BLE001
            notes = ""
        slides.append({"n": idx + 1, "title": title[:300], "notes": notes[:4000],
                       "shapes": shapes})
    return {"ok": True, "path": p, "w": sw, "h": sh,
            "ratio": (sw / sh) if sh else 16 / 9,
            "stage_px": SLIDE_STAGE_PX,
            "slides": slides, "total": len(prs.slides), "truncated": cut}


def _fs_raw(handler, qs=None):
    """GET /api/fs/raw — raw bytes for an inline preview (images / PDF only).

    Deliberately restricted to safe MIME types: it must never serve text/html or
    javascript from the workspace inline, or it would become an XSS vector.
    """
    import os as _os
    import mimetypes
    # 3d28a73d975b: the preview ceiling is the SAME one the upload uses (`LONGRUN_ATTACH_MAX`).
    # A bare 32 MiB here was a second answer to one question: raising the variable
    # admitted a bigger attachment and then refused to preview it.
    from longrun.util import paths as _paths
    q = qs or {}
    p = _safe_fs_path(_link_path(q.get("path"), q), _fs_allowed_roots(q))
    if not p or not _os.path.isfile(p):
        return _r(handler, 404, {"error": "not found"})
    _deny = _fs_deny(p)
    if _deny:
        return _r(handler, 403, {"error": "denied: %s" % _deny})
    if _os.path.getsize(p) > _paths.attach_max_bytes():
        return _r(handler, 413, {"error": "file too large to preview"})
    ctype = (mimetypes.guess_type(p)[0] or "application/octet-stream").lower()
    # JAG-232: an ALLOW-LIST of inert types only. `image/svg+xml` (and any other
    # `+xml`) is a script container: served inline at THIS origin the browser runs
    # its embedded JS (verified — an `<svg onload>` set a global). The workspace is
    # agent-writable, so a planted .svg was a stored-XSS -> token theft. Never do
    # `startswith("image/")`: SVG passes it.
    # 7d9d1e9cb947: the media containers are inert (a video/audio stream cannot run
    # script), so the artifact preview window can play them; text/html and every
    # `+xml` stay refused for the reason above.
    _SAFE_PREVIEW = {"image/png", "image/jpeg", "image/jpg", "image/gif",
                     "image/webp", "image/bmp", "image/x-icon",
                     "image/vnd.microsoft.icon", "image/avif", "image/tiff",
                     "application/pdf",
                     "video/mp4", "video/webm", "video/ogg", "video/quicktime",
                     "video/x-m4v",
                     "audio/mpeg", "audio/mp4", "audio/ogg", "audio/wav",
                     "audio/x-wav", "audio/flac", "audio/aac", "audio/webm"}
    if ctype not in _SAFE_PREVIEW:
        return _r(handler, 415, {"error": "unsupported preview type: %s" % ctype})
    try:
        with open(p, "rb") as f:
            data = f.read()
    except OSError as e:
        return _r(handler, 500, {"error": str(e)})
    handler._send(200, data, ctype=ctype)
    return True


def _journal_save(session, path, before, after):
    """Journal an editor save so it lands in the Workspace change list.

    The harness's own `fs.write` tool journals in `tools._journal`; the editor
    dock writes through THIS route, and it used to be invisible to the journal —
    the operator saved a file and the right-rail list never showed it. One call,
    the same journal, so the panel, the diff and reject all work for a save.
    Never raises: a journal problem must not fail a save that already happened.
    """
    if not session:
        return
    try:
        from longrun.tools import edits
        edits.record(session, path, before, after, "modified")
    except Exception:  # noqa: BLE001
        pass


def fs_write(body) -> dict:
    """POST /api/fs/write — overwrite an EXISTING text file with `content`.

    Overwrite-only (never creates new files) and length-capped, so the editor
    cannot be used to plant files or blow up the disk. Publishes `fs.write` so
    the app/UI can react to on-disk changes, and journals the save under the
    session so the Workspace change list (and MyArtifacts) see it.
    """
    import os as _os
    b = body or {}
    p = _safe_fs_path(_resolve_fs_arg(b.get("path"), b), _fs_allowed_roots(b))
    if not p:
        return {"error": "path outside allowed roots"}
    # d03cdd488101: the WRITE door asks the same hard-deny judge the `fs.write` TOOL does,
    # so a path the tool refuses (the repo `.env`, the policy overlay, the stores)
    # cannot be overwritten through `POST /api/fs/write` — one rule, one answer.
    _deny = _fs_deny(p, "fs.write")
    if _deny:
        return {"error": "denied: %s" % _deny}
    if not _os.path.isfile(p):
        return {"error": "not a file (create is not allowed): %s" % p}
    content = b.get("content")
    if not isinstance(content, str):
        return {"error": "content (string) required"}
    raw = content.encode("utf-8")
    if len(raw) > FS_TEXT_MAX:
        return {"error": "content too large (%d bytes > %d)" % (len(raw), FS_TEXT_MAX)}
    before = ""
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            before = f.read(FS_TEXT_MAX)
    except OSError:
        before = ""
    try:
        from longrun.tools import matrix_guard
        with matrix_guard.NUCLEOUS_EXEC_LOCK:
            # 383b95642f8b: write ATOMICALLY — a crash mid-save must not corrupt the
            # operator's own file (temp + os.replace).
            write_text(p, content)
    except OSError as e:
        return {"error": str(e)}
    _journal_save(b.get("session"), p, before, content)
    _publish("fs.write", path=p, bytes=len(raw))
    return {"ok": True, "path": p, "bytes": len(raw)}


def fs_mkdir(body) -> dict:
    """POST /api/fs/mkdir — create ONE folder inside an allowed root (2decf525fbe8).

    The folder browser could only pick folders that already existed, so creating
    a workspace from the New-session dialog or the Workspace card meant leaving
    the app. `path` is the parent folder shown by the picker, `name` a single
    path segment; the result is the new absolute path. Same sandbox as every
    other fs door (browse roots PLUS the named session's workspace) and the same
    hard-deny judge as `fs.write`, so a protected location stays refused. Never
    recursive: `a/b` is refused instead of silently creating two levels.
    """
    import os as _os
    b = body or {}
    if not str(b.get("path") or "").strip():
        return {"error": "path (the folder to create in) required"}
    parent = _safe_fs_path(_resolve_fs_arg(b.get("path"), b), _fs_allowed_roots(b))
    if not parent:
        return {"error": "path outside allowed roots"}
    if not _os.path.isdir(parent):
        return {"error": "not a directory: %s" % parent}
    name = str(b.get("name") or "").strip()
    if not name or name in (".", "..") or any(c in name for c in ("/", "\\", "\0")):
        return {"error": "name must be one folder name, no path separators"}
    p = _os.path.join(parent, name)
    _deny = _fs_deny(p, "fs.write")
    if _deny:
        return {"error": "denied: %s" % _deny}
    if _os.path.lexists(p):
        return {"error": "already exists: %s" % p}
    try:
        _os.mkdir(p)
    except OSError as e:
        return {"error": str(e)}
    _publish("fs.mkdir", path=p)
    return {"ok": True, "path": p, "name": name, "parent": parent}


# ---------------------------------------------------------------------------
# JAG-279: attachment upload (POST /api/attach, raw bytes). The composer's
# native file picker posts the file body because a browser cannot reveal a
# client-side path; storing the bytes server-side is the only cross-platform
# way to attach a REAL file (Windows client + Linux server, or vice-versa).
# The stored ABSOLUTE path is what the model receives, so it can fs.read it.
# ---------------------------------------------------------------------------
def attach_save(data, name=None, session=None) -> dict:
    """POST /api/attach — persist an uploaded attachment and return its path.

    The filename is sanitized and a timestamp suffix deduplicates instead of
    overwriting. Success includes whether the file is knowledge-indexable.

    JAG-565: an IMAGE is not knowledge by default. Pixels go straight to a
    vision-capable model on the turn, while OCR captioning a screenshot into the
    KB produced one noisy chunk and pushed the agent into a knowledge search it
    could not answer. Images therefore report ``indexable: False`` +
    ``visual: True``; only a document is auto-routed to the session notebook.
    """
    import os as _os
    import re as _re
    import time as _time
    from longrun.memory import chunk as _chunk
    from longrun.memory import docio as _docio
    # 3d28a73d975b: one reader for the ceiling (`paths.attach_max_bytes`), shared with the
    # raw-preview guard and the HTTP body reader in `httpapi`.
    from longrun.util import paths as _paths
    cap = _paths.attach_max_bytes()
    if not data:
        return {"ok": False, "error": "empty upload"}
    if len(data) > cap:
        return {"ok": False, "error": "attachment too large (%d > %d bytes)" % (len(data), cap)}
    base = _os.path.basename(str(name or "upload.bin")).strip() or "upload.bin"
    base = _re.sub(r"[^A-Za-z0-9._-]", "_", base)[:120] or "upload.bin"
    sid = _re.sub(r"[^A-Za-z0-9._-]", "_", str(session or "default"))[:64] or "default"
    folder = _os.path.join(_srv().DATA_DIR, "attachments", sid)
    try:
        _os.makedirs(folder, exist_ok=True)
        path = _os.path.join(folder, base)
        if _os.path.exists(path):
            stem, ext = _os.path.splitext(base)
            path = _os.path.join(folder, "%s-%d%s" % (stem, int(_time.time()), ext))
        with open(path, "wb") as f:
            f.write(data)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    visual = _os.path.splitext(base)[1].lower() in _docio.IMAGE_EXT
    indexable = bool(_chunk.lang_for(base)[0]) and not visual
    return {"ok": True, "path": path, "name": _os.path.basename(path),
            "size": len(data), "indexable": indexable, "visual": visual}


# ---------------------------------------------------------------------------
# JAG-281: real terminal — a persistent per-session shell (term.py). This is the
# HUMAN terminal; the agent's `shell` tool keeps its own approval gate. Reachable
# only behind the harness token (the whole HTTP surface is auth-gated).
# ---------------------------------------------------------------------------
def _term():
    _lazy("term")
    return getattr(sys.modules[__name__], "_TERM")


def term_exec(body):
    """POST /api/term/exec {session, cmd} — run a line in the persistent shell."""
    b = body or {}
    sid = b.get("session") or "default"
    if str(sid).startswith("bgjob:"):
        return {"ok": False, "error": "background job log tabs are read-only"}
    if b.get("cmd") is None:
        return {"error": "cmd required"}
    ws, _sess = _session_ws(sid if sid != "default" else None)
    sh = _term().get(sid, ws)
    res = sh.run(b.get("cmd"))
    res["cwd"] = sh.cwd
    return res


def term_list(qs=None):
    """GET /api/term/list — every live persistent shell, so the panel can TAB them.

    The RH Terminal used to show ONLY the session's shell: the `shell` tool keys
    its terminal on the RUN id, so every agent run (and every subagent) had a
    terminal of its own that the operator could not see. `key` is exactly what
    /api/term/poll|exec|reset accept as `session`.
    """
    q = qs or {}
    sid = q.get("session") or ""
    try:
        rows = _term().status()
    except Exception:  # noqa: BLE001 — a broken terminal must not break the panel
        rows = []
    for r in rows:
        key = str(r.get("key") or "")
        r["kind"] = "shell"
        r["current"] = bool(sid) and key == sid
        r["role"] = "session" if r["current"] else ("run" if key.startswith("run_") else "other")
    try:
        from longrun.tools import bgjobs as _bgj
        jobs = (_bgj.listing(sid or None).get("jobs") or [])
    except Exception:  # noqa: BLE001 — a missing job list must not hide real shells
        jobs = []
    for job in jobs:
        rows.append({
            "key": "bgjob:" + str(job.get("job") or ""),
            "job": job.get("job"),
            "kind": "background",
            "role": "background",
            "current": False,
            "busy": bool(job.get("running")),
            "cwd": job.get("cwd") or "",
            "command": job.get("command") or "",
            "label": job.get("label") or "",
            "exit_code": job.get("exit_code"),
            "idle_secs": int(job.get("seconds") or 0),
        })
    rows.sort(key=lambda r: (not r["current"], r.get("idle_secs", 0)))
    return {"terminals": rows, "current": sid}


def term_poll(qs):
    """GET /api/term/poll?session=&cursor= — shell output newer than `cursor`."""
    q = qs or {}
    sid = q.get("session") or "default"
    try:
        cur = int(q.get("cursor") or 0)
    except (TypeError, ValueError):
        cur = 0
    if str(sid).startswith("bgjob:"):
        from longrun.tools import bgjobs as _bgj
        owner = str(q.get("owner") or "").strip()
        if not owner:
            return {"ok": False, "error": "owner session required for a background log"}
        return _bgj.read(str(sid)[len("bgjob:"):], cur, session=owner)
    sh = _term().peek(sid)
    if not sh:
        return {"events": [], "cursor": cur, "busy": False, "reset": False, "alive": False}
    out = sh.poll(cur)
    out["alive"] = True
    return out


def term_reset(body):
    """POST /api/term/reset {session} — kill the session's shell (fresh next use)."""
    sid = str((body or {}).get("session") or "default")
    if sid.startswith("bgjob:"):
        return {"ok": False, "error": "background job log tabs are read-only"}
    return {"ok": bool(_term().reset(sid))}


# ---------------------------------------------------------------------------
# JAG-127: file-edit journal — IDE-style change summary, diff and undo.
# Keyed by the run/session id (chat passes the session id). Backed by edits.py.
# ---------------------------------------------------------------------------
def edits_summary(qs=None) -> dict:
    """GET /api/edits?session= — per-file +N/-M summary of the changes made."""
    from longrun.tools import edits as edits_mod
    q = qs or {}
    return edits_mod.summary(q.get("session") or q.get("key") or "default")


def edits_diff(qs=None) -> dict:
    """GET /api/edits/diff?session=&path=&ts= — aligned before/after rows for one file.

    `ts` (a journal timestamp carried by the tool result) narrows the answer to
    THAT one edit — the transcript card shows its own call, not the whole file.

    `path` is resolved by `edits.diff` in ONE order: (a) an EXACT journal-path
    match; (b) else a tail/`endswith` match ONLY when it is UNIQUE; (c) else an
    explicit `{"error": "no edits recorded for <path>"}`. A path that matches
    nothing is NEVER answered with a zero-change diff.
    """
    from longrun.tools import edits as edits_mod
    q = qs or {}
    path = q.get("path")
    if not path:
        return {"error": "path required"}
    return edits_mod.diff(q.get("session") or q.get("key") or "default", path,
                          at=q.get("ts"))


def edits_undo(body) -> dict:
    """POST /api/edits/undo {session, path?} — REJECT: restore files to their pre-image."""
    from longrun.tools import edits as edits_mod
    b = body or {}
    return edits_mod.undo(b.get("session") or b.get("key") or "default", b.get("path"))


def edits_approve(body) -> dict:
    """POST /api/edits/approve {session, path?} — APPROVE: keep files, drop the pending diff."""
    from longrun.tools import edits as edits_mod
    b = body or {}
    return edits_mod.approve(b.get("session") or b.get("key") or "default", b.get("path"))


# ------------------------------------------------------- git (Source Control) --
# 2026-11-28: the WebUI's Source Control panel. `core/repogit.py` owns every git
# subprocess; these handlers only resolve WHICH repository the session is on and
# hand its answer back (the panel never talks to git). Operator-only: the routes
# need the bearer, and `shell.exec` cannot reach `/api/git` (config/tools.yaml
# deny) — otherwise an agent would bypass the `git` tool's approval policy.

_NO_ROWS = {"staged": [], "unstaged": [], "untracked": [], "conflicted": [],
            "counts": {"staged": 0, "unstaged": 0, "untracked": 0, "conflicted": 0}}


def _git_target(session_id, repo=None):
    """The repository the panel inspects for `session_id`, and which one won.

    `repo` is the row the operator clicked in the Repositories list (a root the
    discovery scan returned). It is FENCED: the resolved root must be the session
    workspace, the harness checkout, or a folder in the workspace's ancestry — a
    caller-supplied path outside those is refused, never opened.
    """
    from longrun.core import repogit
    from longrun.util.paths import REPO_ROOT
    ws, _sess = _session_ws(session_id)
    if repo:
        want = os.path.realpath(str(repo))
        root = repogit.toplevel(want)
        real_root = os.path.realpath(root) if root else ""
        ws_real = os.path.realpath(ws) if ws else ""
        fb_real = os.path.realpath(str(REPO_ROOT))
        inside = bool(ws_real) and (real_root == ws_real
                                    or real_root.startswith(ws_real + os.sep)
                                    or ws_real.startswith(real_root + os.sep))
        # 2026-12-03 (operator, TRAE as the reference): a LINKED worktree of a fenced
        # repository is a valid target. It lives outside the workspace by design (the
        # evolution root), so the ancestry test above cannot admit it — and the panel
        # needs it, because a branch held by a worktree cannot be checked out in the
        # main tree at all. The allow-set is git's OWN list for a repository already
        # in the fence: a path is admitted only when `git worktree list` names it, so
        # this widens the fence to worktrees OF THIS WORKSPACE, never to an arbitrary
        # path the browser supplies.
        wt_ok = False
        if real_root != want or not (inside or real_root == fb_real):
            for base in (ws_real, fb_real):
                if base and want in repogit.worktree_paths(base):
                    wt_ok = True
                    break
        if not wt_ok and (not real_root or real_root != want
                          or not (inside or real_root == fb_real)):
            return {"ok": False, "is_repo": False, "target": "refused",
                    "workspace": str(ws or ""),
                    "error": "repository outside the session workspace: %s" % repo}
        return {"ok": True, "is_repo": True, "root": real_root, "target": "selected",
                "workspace": str(ws or "")}
    return repogit.resolve(ws, REPO_ROOT)


def git_repos(qs=None) -> dict:
    """GET /api/git/repos?session= — every repository this workspace can show.

    Nothing but the workspace's own checkout, the repositories under it and their
    linked worktrees: a workspace with no checkout answers an EMPTY list (the panel
    says so) instead of substituting the harness checkout (operator 2026-12-04).
    """
    from longrun.core import repogit
    ws, _sess = _session_ws((qs or {}).get("session"))
    return repogit.repos(ws)


def _git_scope(target, **extra):
    """The resolution fields a panel row needs, so the UI can name its source."""
    out = {"target": target.get("target"), "workspace": target.get("workspace")}
    out.update(extra)
    return out


def git_status(qs=None) -> dict:
    """GET /api/git/status?session=&repo= — branch, ahead/behind and the change rows."""
    from longrun.core import repogit
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return dict(_NO_ROWS, ok=False, is_repo=False,
                    error=target.get("error") or "not a git repository",
                    **_git_scope(target, root=target.get("root") or ""))
    out = repogit.status(target["root"])
    out.update(_git_scope(target))
    return out


def git_diff(qs=None) -> dict:
    """GET /api/git/diff?session=&repo=&path=&staged=&sha=[&a=&b=] — one file.

    `a`/`b` compare one file between TWO checkouts of the same repository (the
    Compare section's rows); `sha` shows what one commit changed; without either
    the answer is the working tree against the index.
    """
    from longrun.core import repogit
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    return repogit.diff(target["root"], path=q.get("path") or None,
                        staged=str(q.get("staged") or "").lower() in ("1", "true", "yes"),
                        sha=(q.get("sha") or "").strip() or None,
                        a=(q.get("a") or "").strip() or None,
                        b=(q.get("b") or "").strip() or None)


def git_compare(qs=None) -> dict:
    """GET /api/git/compare?session=&a=<path>&b=<path>[&aref=&bref=] — tip to tip.

    Both paths pass the SAME fence every panel read uses (`_git_target`), so a
    browser-supplied path outside the workspace — or outside git's own worktree
    list — is refused. `aref`/`bref` name a BRANCH of that side instead of its
    HEAD (operator: *"tutto deve poter confrontare"*), so a checkout compares
    against a branch or two branches compare against each other. Two unrelated
    repositories answer `ok: False` with the reason: only checkouts of ONE git
    dir can be compared.
    """
    from longrun.core import repogit
    q = qs or {}
    # 2026-12-08 (operator: *"una specie di compare multirami? … tra i tre rami e
    # l'ultimo corrente"*): `refs` (comma list) compares a SET of refs of ONE
    # repository — each vs the checkout's own line plus every pair — the multi-branch
    # view. Without `refs` the two-side compare (`a`/`b`, `aref`/`bref`) is unchanged.
    refs = [s.strip() for s in (q.get("refs") or "").split(",") if s.strip()]
    if refs:
        target = _git_target(q.get("session"), q.get("repo") or q.get("a"))
        if not target.get("is_repo"):
            return {"ok": False, "error": target.get("error") or "not a repository"}
        return repogit.compare_refs(target["root"], refs, base=q.get("base") or None)
    ta = _git_target(q.get("session"), q.get("a"))
    tb = _git_target(q.get("session"), q.get("b"))
    if not ta.get("is_repo"):
        return {"ok": False, "error": ta.get("error") or "first checkout is not a repository"}
    if not tb.get("is_repo"):
        return {"ok": False, "error": tb.get("error") or "second checkout is not a repository"}
    return repogit.compare(ta["root"], tb["root"],
                           ref_a=q.get("aref"), ref_b=q.get("bref"))


def git_compare_ai(body) -> dict:
    """POST /api/git/compare {session, repo|a|b, refs?, aref?, bref?, instructions?, model?}.

    The operator's MESSAGE over a comparison (GitLens' instructions box on Compare):
    the deterministic comparison runs first — `refs` (2+) for the multi-branch set, or
    `aref`/`bref` for two branches/checkouts — then ONE `reviewer` call reads it with
    the operator's messages applied and answers an overview plus findings. `repo`/`a`
    pass the SAME fence every panel read uses; a model miss is DATA (`ai_error`), never
    a 500 — the comparison itself still answers.
    """
    from longrun.core import repogit
    b = body or {}
    instr = b.get("messages") if b.get("messages") is not None else b.get("instructions")
    raw = b.get("refs")
    refs = raw if isinstance(raw, list) else str(raw or "").split(",")
    refs = [str(r).strip() for r in refs if str(r).strip()]
    if refs:
        target = _git_target(b.get("session"), b.get("repo") or b.get("a"))
        if not target.get("is_repo"):
            return {"ok": False, "error": target.get("error") or "not a repository"}
        return repogit.compare_ai(target["root"], refs=refs, instructions=instr,
                                  model=b.get("model"))
    ta = _git_target(b.get("session"), b.get("a") or b.get("repo"))
    if not ta.get("is_repo"):
        return {"ok": False, "error": ta.get("error") or "not a repository"}
    tb = _git_target(b.get("session"), b.get("b")) if b.get("b") else ta
    if not tb.get("is_repo"):
        return {"ok": False, "error": tb.get("error") or "not a repository"}
    return repogit.compare_ai(ta["root"], repo_b=tb["root"],
                              ref_a=b.get("aref") or None, ref_b=b.get("bref") or None,
                              instructions=instr, model=b.get("model"))


def git_live(qs=None) -> dict:
    """GET /api/git/live?session=&repo= — the panel's persisted analysis for a repository.

    2026-12-08 (operator: the analysis must reopen after the browser is CLOSED, i.e. be
    retrievable from another device): the review + comparison are stored on the SERVER
    per repository (`git_analysis.live_load`), outside the repo tree. `repo` passes the SAME
    workspace fence as every panel read, so a browser cannot read another tree's state.
    """
    from longrun.core import git_analysis
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    return git_analysis.live_load(target["root"])


def git_live_save(body) -> dict:
    """POST /api/git/live {session, repo, blob | clear:true} — persist / drop the analysis.

    The server side of the Source panel's analysis lifecycle: `blob` stores the review +
    comparison for `repo` (atomic write, capped); `clear:true` is the panel's ✕. Same
    workspace fence; a malformed body is DATA, never a 500.
    """
    from longrun.core import git_analysis
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    if b.get("clear"):
        return git_analysis.live_clear(target["root"])
    # 2026-12-16 (operator: the failed AI passes stayed in the panel FOREVER —
    # *"ogni volta che c'e' un problema mi devo tenere gli errori per sempre"*):
    # run-level edits of the stacked AI review passes. `run_delete` removes the
    # one pass stamped with that `when`; `runs_clear_failed` removes every pass
    # carrying an `ai_error` and keeps the succeeded ones.
    if b.get("runs_clear_failed"):
        return git_analysis.live_clear_failed_runs(target["root"])
    if b.get("run_delete") is not None:
        return git_analysis.live_delete_run(target["root"], b.get("run_delete"))
    return git_analysis.live_save(target["root"], b.get("blob"))


def git_review(qs=None) -> dict:
    """GET /api/git/review?session=&repo=&shas=<sha,sha,…> — review a SELECTION.

    GitLens' "Review Changes" over the commits the operator ctrl/shift-clicked in
    the graph: the RANGE they span is read and a deterministic rule set answers
    findings (severity, file, line, message). `repo` passes the SAME fence every
    panel read uses; a SHA that is not hex is dropped before git runs, so a
    browser-supplied string never becomes a git argument.
    """
    from longrun.core import repogit
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    shas = [s.strip() for s in (q.get("shas") or "").split(",") if s.strip()]
    # 2026-12-07: `scope=working` reviews the UNCOMMITTED working changes exactly like
    # a commit selection (GitLens makes the working changes reviewable too).
    if str(q.get("scope") or "").strip().lower() == "working":
        return repogit.review_working(target["root"])
    return repogit.review(target["root"], shas)


def git_review_ai(body) -> dict:
    """POST /api/git/review {session, repo, shas, instructions?, model?, mode?}.

    `mode` picks the reader over the SAME selection: absent/`review` is GitLens'
    "Review Diff" (rule checks, then ONE `reviewer` call that adds an overview and
    focus-area findings); `orient` is GitLens' "Orient" (ONE `reviewer` call that
    turns the file list into an ordered reading plan, no findings). `repo` passes
    the SAME fence and SHAs are filtered to hex before git runs, so a browser
    string never becomes a git argument. A model miss is DATA (`ai_error`), never
    a 500 — the review itself still answers.
    """
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    raw = b.get("shas")
    shas = raw if isinstance(raw, list) else str(raw or "").split(",")
    shas = [str(s).strip() for s in shas if str(s).strip()]
    # 2026-12-07: `messages` is the operator's one-or-more instructions list (the
    # multi-line box); `instructions` stays accepted for compatibility.
    instr = b.get("messages") if b.get("messages") is not None else b.get("instructions")
    # 2026-12-07: `scope="working"` reviews the uncommitted working changes.
    working = str(b.get("scope") or "").strip().lower() == "working"
    if str(b.get("mode") or "").strip().lower() == "orient":
        return repogit.review_orient(target["root"], shas,
                                     instructions=instr,
                                     model=b.get("model"), working=working)
    return repogit.review_ai(target["root"], shas,
                             instructions=instr, model=b.get("model"), working=working)


_GIT_LOG_CACHE: dict = {}
_GIT_LOG_CACHE_LOCK = threading.Lock()


def _git_log_cfg() -> dict:
    """`runtime.git_log_*` (config-first, defaults in code only as fallback)."""
    cfg = {"git_log_deadline_secs": 10.0, "git_log_cache_secs": 10.0}
    try:
        from longrun.tools import registry
        got = registry.section_config("runtime", dict(cfg)) or {}
        for key in cfg:
            try:
                cfg[key] = max(0.5, float(got.get(key)))
            except (TypeError, ValueError):
                pass
    except Exception:  # noqa: BLE001 — a config read must never break the panel
        pass
    return cfg


def _git_log_cached(key, ttl):
    """The last-good payload for `key` (a copy), or None when absent/expired.

    `ttl=None` means any age: the stale fallback, served only when a fresh
    computation just failed, and always marked `stale` by the caller.
    """
    with _GIT_LOG_CACHE_LOCK:
        ent = _GIT_LOG_CACHE.get(key)
    if not ent:
        return None
    ts, payload = ent
    if ttl is not None and time.monotonic() - ts > ttl:
        return None
    return dict(payload)


def _git_log_done(key, out, partial=False):
    """Cache a COMPLETE payload as the last-good for its key; return it."""
    if not partial and isinstance(out, dict) and out.get("ok"):
        with _GIT_LOG_CACHE_LOCK:
            if len(_GIT_LOG_CACHE) > 64:
                _GIT_LOG_CACHE.clear()
            _GIT_LOG_CACHE[key] = (time.monotonic(), dict(out))
    return out


def git_log(qs=None) -> dict:
    """Public entry: NEVER raises. A stage exception (a held git lock, a
    subprocess timeout — repogit stages raise as well as returning
    ok:False) serves the last-good payload marked `stale`, or the error
    itself when nothing was ever computed."""
    try:
        return _git_log_impl(qs)
    except Exception as exc:  # noqa: BLE001
        try:
            q = qs or {}
            target = _git_target(q.get("session"), q.get("repo"))
            if target.get("is_repo"):
                from longrun.core import repogit as _rg
                ws = target.get("workspace") or ""
                is_main = (not ws) or os.path.realpath(
                    target["root"]) == os.path.realpath(ws)
                key = (os.path.realpath(target["root"]),
                       _int(q.get("limit"), _rg.MAX_LOG),
                       _int(q.get("skip"), 0), bool(is_main))
                stale = _git_log_cached(key, None)
                if stale is not None:
                    stale["stale"] = True
                    stale["stale_reason"] = "%s: %s" % (type(exc).__name__, exc)
                    return stale
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "commits": [],
                "error": "%s: %s" % (type(exc).__name__, exc)}


def _git_log_impl(qs=None) -> dict:

    """GET /api/git/log?session=&repo=&limit=&skip= — the history window the graph draws.

    `skip` walks OLDER commits: the page is still bounded by `repogit.MAX_LOG`, but
    the answer carries `more`, so the panel's "load more" never lies. The window is
    every local branch and remote tip (`refs=True`) — the graph draws the live
    lanes like GitLens' "All", not only HEAD's first-parent line — and the answer
    carries `workchanges`, one row per worktree with uncommitted files, anchored
    to its tip commit (2026-12-07, operator: *"mancano i working changes"*).
    """
    from longrun.core import repogit
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "commits": [], "error": target.get("error") or "not a git repository"}
    # 2026-12-07 (operator: *"se seleziono tree specifico non mi cambia il GRAPH"*):
    # every WORKTREE shares the same Git database, so `--branches --remotes` returned
    # the SAME all-branch window for every checkout — selecting a worktree changed
    # nothing on screen. The all-branch lanes are the MAIN checkout's view (GitLens'
    # "All"); a linked worktree is a specific branch, so its graph is ITS OWN HEAD
    # history. `target["workspace"]` names the main checkout the fence resolved.
    ws = target.get("workspace") or ""
    is_main = (not ws) or os.path.realpath(target["root"]) == os.path.realpath(ws)
    # 2026-12-26 (measured: /api/git/log silent for >30 s while /api/git/status
    # answered in 0.26 s on the same saturated server): the assembly is now
    # TIME-BOUNDED with a last-good cache. A fresh cached payload (TTL) is
    # served as-is; a computation checks the deadline between its stages and
    # returns the commits with `partial` rather than hanging; a failed
    # computation (a git lock, a subprocess timeout) serves the last-good
    # payload marked `stale` instead of an error the panel cannot draw.
    _gl_cfg = _git_log_cfg()
    _gl_key = (os.path.realpath(target["root"]),
               _int(q.get("limit"), repogit.MAX_LOG),
               _int(q.get("skip"), 0), bool(is_main))
    _gl_fresh = _git_log_cached(_gl_key, _gl_cfg["git_log_cache_secs"])
    if _gl_fresh is not None:
        return _gl_fresh
    _gl_deadline = time.monotonic() + _gl_cfg["git_log_deadline_secs"]
    out = repogit.log(target["root"], limit=_int(q.get("limit"), repogit.MAX_LOG),
                      skip=_int(q.get("skip"), 0), refs=is_main)
    if not out.get("ok"):
        _gl_stale = _git_log_cached(_gl_key, None)
        if _gl_stale is not None:
            _gl_stale["stale"] = True
            _gl_stale["stale_reason"] = out.get("error") or "git log failed"
            return _gl_stale
        return out
    # The commits — the panel's core — are already in hand (`repogit.log` is itself
    # hard-bounded). Every stage below is O(worktrees + branches) subprocesses, so
    # the deadline is checked BEFORE the expensive stages, not after them:
    # 2026-12-26 (measured live: /api/git/log 4–6 s under a busy server) the old
    # order ran `workchanges` + `worktree_wip` FIRST and checked the clock LAST, so
    # a loaded repo spent the whole budget before the guard could fire. Extras are
    # added only while the budget holds; the rest is marked `partial`, never hung on.
    if time.monotonic() > _gl_deadline:
        out["partial"] = True
        return out
    # ONE worktree scan feeds BOTH the WIP nodes (GitLens' Multi-WIP, clean trees
    # included) and the dirty-only `workchanges` rows — the old code called
    # `worktree_wip` TWICE (directly, and again inside `workchanges`), paying the
    # per-worktree `git status` twice. 2026-12-07 (coordination): each WIP row also
    # names its OWNER + `alive`, so simultaneous agents see who holds which branch.
    ww = repogit.worktree_wip(target["root"], deadline=_gl_deadline)
    out["worktree_wip"] = ww
    out["workchanges"] = repogit.workchanges(target["root"], wip=ww)
    # 2026-12-08 (operator: *"se un WIP è in run da un agente va messo l'agente e lo
    # status run/idle … e warning visibili nel source panel"*): the SAME list the
    # harness relays — a DIRTY tree with no live/known owner must SPEAK in the panel,
    # like a paused merge does.
    out["wip_warnings"] = repogit.wip_warnings(ww)
    if time.monotonic() > _gl_deadline:
        out["partial"] = True
        return out
    # 2026-12-07 (operator: *"i rami non mergiati … che fine hanno fatto?"*): the
    # honest count of branches that still carry work NOT in the primary line, so
    # "0" reads as "everything is merged", never as "a branch vanished".
    if is_main:
        # 2026-12-08 (operator: the panel read "8 unmerged branches" right after a
        # commit landed on `evo/graph-exclusive-origin`): the base used to be taken
        # from the FIRST commit's refs, so whichever branch owned the NEWEST commit
        # became the comparison point — every other branch, the checked-out trunk
        # included, then read as "unmerged". The base is the CHECKOUT's own branch,
        # and that rule lives in `repogit.unmerged_branches` (default), the ONE
        # source the `git.unmerged` tool reads too. Pass nothing here.
        out["unmerged"] = repogit.unmerged_branches(target["root"])
        if time.monotonic() > _gl_deadline:
            out["partial"] = True
            return out
    # 2026-12-08 (operator: *"le note le devo poter vedere dal grafico passando
    # sopra col mouse … come i commenti su Excel, i balloon piccoli"*): the agent
    # notes travel WITH the graph payload, so the panel can mark a commit and open
    # the note on hover. `notes` is the whole map (a branch tip may sit outside the
    # window); every commit IN the window also carries its `note`, so the row and
    # the hover card need no second lookup. ONE source: `repogit.notes`.
    try:
        _notes = repogit.notes(target["root"])
        out["notes"] = {str(r.get("sha") or ""): (r.get("note") or "")
                        for r in (_notes.get("notes") or []) if r.get("sha")}
    except Exception:  # noqa: BLE001 — notes never break the graph
        out["notes"] = {}
    for _c in (out.get("commits") or []):
        _n = (out["notes"] or {}).get(str(_c.get("sha") or ""))
        if _n:
            _c["note"] = _n
    return _git_log_done(_gl_key, out)


def git_stage(body) -> dict:
    """POST /api/git/stage {session, repo, paths, unstage?} — stage or take back out."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    return repogit.stage(target["root"], b.get("paths"), unstage=b.get("unstage") is True)


def git_discard(body) -> dict:
    """POST /api/git/discard {session, repo, paths} — throw the working-tree change away."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    return repogit.discard(target["root"], b.get("paths"))


def git_commit(body) -> dict:
    """POST /api/git/commit {session, repo, message} — commit the index."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.commit(target["root"], b.get("message"))
    if res.get("ok"):
        _publish("git.commit", session=b.get("session"), sha=res.get("sha"),
                 subject=res.get("subject"), root=target.get("root"))
    return res


def git_amend(body) -> dict:
    """POST /api/git/amend {session, repo, message?} — fold the index into HEAD."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.amend(target["root"], b.get("message"))
    if res.get("ok"):
        _publish("git.commit", session=b.get("session"), sha=res.get("sha"),
                 subject=res.get("subject"), amended=True, root=target.get("root"))
    return res


def git_switch(body) -> dict:
    """POST /api/git/switch {session, repo, name, create?} — check out or create a branch."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.switch(target["root"], b.get("name"), create=b.get("create") is True)
    if res.get("ok"):
        _publish("git.branch", session=b.get("session"), branch=res.get("branch"),
                 created=res.get("created"), root=target.get("root"))
    return res


def git_worktree(body) -> dict:
    """POST /api/git/worktree {session, repo, action?, ...}.

    `action` (default `add`) is the worktree LIFECYCLE, the GitLens/TRAE set:
    - `add` (default): `{branch, create?, base?, path?}` creates a LINKED worktree
      (TRAE's Repositories → Worktrees → Create Worktree) and answers the new row's
      `repos`, so the panel shows it without a second round trip. A branch another
      worktree holds comes back as `code:'worktree'` + its path.
    - `remove`: `{path, force?}` removes a linked worktree folder. A dirty tree is
      refused unless `force` (the answer says `dirty`).
    - `prune`: drops the admin records of worktrees whose folder is gone.
    """
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    act = str(b.get("action") or "add").strip().lower()
    if act == "remove":
        res = repogit.worktree_remove(target["root"], b.get("path"),
                                      force=b.get("force") is True)
        if res.get("ok"):
            _publish("git.worktree.remove", session=b.get("session"),
                     worktree=res.get("worktree"), root=target.get("root"))
            res["repos"] = repogit.repos(target.get("workspace") or target["root"]).get("repos", [])
        return res
    if act == "prune":
        res = repogit.worktree_prune(target["root"])
        if res.get("ok"):
            _publish("git.worktree.prune", session=b.get("session"),
                     root=target.get("root"))
            res["repos"] = repogit.repos(target.get("workspace") or target["root"]).get("repos", [])
        return res
    if act in ("lock", "unlock"):
        res = (repogit.worktree_lock(target["root"], b.get("path"), reason=b.get("reason"))
               if act == "lock"
               else repogit.worktree_unlock(target["root"], b.get("path")))
        if res.get("ok"):
            _publish("git.worktree." + act, session=b.get("session"),
                     worktree=res.get("worktree"), root=target.get("root"))
            res["repos"] = repogit.repos(target.get("workspace") or target["root"]).get("repos", [])
        return res
    # `branch` is the panel's field, `name` the CLI/tool field — accept both so ONE
    # door serves every caller (the create-worktree contract predates the tool verb).
    res = repogit.worktree_add(target["root"], b.get("branch") or b.get("name"),
                               path=b.get("path"),
                               create=b.get("create"), base=b.get("base"),
                               session=b.get("session"))
    if res.get("ok"):
        _publish("git.worktree", session=b.get("session"), worktree=res.get("worktree"),
                 branch=res.get("branch"), created=res.get("created"),
                 root=target.get("root"))
        res["repos"] = repogit.repos(target.get("workspace") or target["root"]).get("repos", [])
    return res


def git_branch(body) -> dict:
    """POST /api/git/branch {session, repo, action, ...} — the branch LIFECYCLE.

    `action` is `create` (`{name, base?}`), `delete` (`{name, force?}`) or `rename`
    (`{name, new_name}`). Checking out / creating-and-switching stays on
    `/api/git/switch` (it moves HEAD); these three only touch the ref, so a branch
    made here can be opened in a worktree without moving the current tree.
    """
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    act = str(b.get("action") or "create").strip().lower()
    if act == "delete":
        res = repogit.branch_delete(target["root"], b.get("name"),
                                    force=b.get("force") is True)
    elif act == "rename":
        res = repogit.branch_rename(target["root"], b.get("name"), b.get("new_name"),
                                    force=b.get("force") is True)
    else:
        res = repogit.branch_create(target["root"], b.get("name"), base=b.get("base"))
    if res.get("ok"):
        _publish("git.branch." + act, session=b.get("session"),
                 branch=res.get("branch") or res.get("to"), root=target.get("root"))
    return res


def git_fork(body) -> dict:
    """POST /api/git/fork {session, repo, base?, branch?, path?} — FORK a point.

    Opens a NEW branch off `base` (default HEAD) in a NEW linked worktree — the
    operator's "fare fork": an isolated copy of a branch/tag/commit, ready to edit,
    exactly like an evolution worktree. Answers the new row's `repos`.
    """
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.fork(target["root"], base=b.get("base"), branch=b.get("branch"),
                       path=b.get("path"))
    if res.get("ok"):
        _publish("git.fork", session=b.get("session"), worktree=res.get("worktree"),
                 branch=res.get("branch"), root=target.get("root"))
        res["repos"] = repogit.repos(target.get("workspace") or target["root"]).get("repos", [])
    return res


def git_tag(body) -> dict:
    """POST /api/git/tag {session, repo, action, name?, ref?, message?, force?, remote?}.

    The tag LIFECYCLE (GitLens' Tags view): `create` (`name` at `ref`, default HEAD;
    `message` = annotated), `delete` (`name`), `push` (`name` or every tag). A move of
    an existing tag is refused unless `force` (the answer says `exists`).
    """
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    act = str(b.get("action") or "create").strip().lower()
    if act == "delete":
        res = repogit.tag_delete(target["root"], b.get("name"))
    elif act == "push":
        res = repogit.tag_push(target["root"], b.get("name"), remote=b.get("remote") or "origin")
    else:
        res = repogit.tag_create(target["root"], b.get("name"), ref=b.get("ref"),
                                 message=b.get("message"), force=b.get("force") is True)
    if res.get("ok"):
        _publish("git.tag." + act, session=b.get("session"), tag=res.get("tag"),
                 root=target.get("root"))
    return res


def git_cherry_pick(body) -> dict:
    """POST /api/git/cherry-pick {session, repo, sha, mainline?} — apply ONE commit on the current branch."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.cherry_pick(target["root"], b.get("sha"), mainline=b.get("mainline"))
    if res.get("ok"):
        _publish("git.cherry-pick", session=b.get("session"), sha=res.get("sha"),
                 root=target.get("root"))
    return res


def git_revert(body) -> dict:
    """POST /api/git/revert {session, repo, sha, no_commit?} — undo ONE commit (a new commit)."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.revert(target["root"], b.get("sha"), no_commit=b.get("no_commit") is True)
    if res.get("ok"):
        _publish("git.revert", session=b.get("session"), sha=res.get("sha"),
                 root=target.get("root"))
    return res


def git_reset(body) -> dict:
    """POST /api/git/reset {session, repo, ref, mode, force?} — move the branch tip.

    `mode` is soft | mixed | hard; a `hard` reset (which DISCARDS the working tree) is
    refused unless `force` is true.
    """
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.reset(target["root"], b.get("ref"), mode=b.get("mode") or "mixed",
                        force=b.get("force") is True)
    if res.get("ok"):
        _publish("git.reset", session=b.get("session"), mode=res.get("mode"),
                 root=target.get("root"))
    return res


def git_history(qs=None) -> dict:
    """GET /api/git/history?session=&repo= — any cherry-pick/revert/merge left mid-flight."""
    from longrun.core import repogit
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "op": "", "error": target.get("error") or "not a git repository"}
    return repogit.history_state(target["root"])


def git_history_abort(body) -> dict:
    """POST /api/git/history {session, repo} — abort the in-progress pick/revert/merge."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.history_abort(target["root"])
    if res.get("ok"):
        _publish("git.history.abort", session=b.get("session"), root=target.get("root"))
    return res


def git_branches(qs=None) -> dict:
    """GET /api/git/branches?session=&repo= — the branch picker."""
    from longrun.core import repogit
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "branches": [], "error": target.get("error") or "not a git repository"}
    return repogit.branches(target["root"])


def git_tags(qs=None) -> dict:
    """GET /api/git/tags?session=&repo=&limit= — the most recent tags."""
    from longrun.core import repogit
    q = qs or {}
    target = _git_target(q.get("session"), q.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "tags": [], "error": target.get("error") or "not a git repository"}
    return repogit.tags(target["root"], limit=_int(q.get("limit"), repogit.MAX_LOG))


def git_fetch(body) -> dict:
    """POST /api/git/fetch {session, repo} — refresh the remote-tracking refs."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.fetch(target["root"])
    _publish("git.sync", session=b.get("session"), verb="fetch",
             ok=res.get("ok"), error=res.get("error"), root=target.get("root"))
    return res


def git_pull(body) -> dict:
    """POST /api/git/pull {session, repo} — fast-forward only."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.pull(target["root"])
    _publish("git.sync", session=b.get("session"), verb="pull",
             ok=res.get("ok"), error=res.get("error"), root=target.get("root"))
    return res


def git_push(body) -> dict:
    """POST /api/git/push {session, repo, set_upstream?} — publish the branch."""
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.push(target["root"], set_upstream=b.get("set_upstream") is True)
    _publish("git.sync", session=b.get("session"), verb="push",
             ok=res.get("ok"), error=res.get("error"), root=target.get("root"))
    return res


def git_sync(body) -> dict:
    """POST /api/git/sync {session, repo} — fetch, fast-forward when behind, push when ahead.

    ONE operator act ("Sync Changes"): the same three verbs, in that order, and a
    diverged branch stops it (the panel never merges). `steps` says what ran.
    """
    from longrun.core import repogit
    b = body or {}
    target = _git_target(b.get("session"), b.get("repo"))
    if not target.get("is_repo"):
        return {"ok": False, "error": target.get("error") or "not a git repository"}
    res = repogit.sync(target["root"])
    _publish("git.sync", session=b.get("session"), verb="sync",
             ok=res.get("ok"), pushed=res.get("pushed"), pulled=res.get("pulled"),
             error=res.get("error"), root=target.get("root"))
    return res


def artifacts_list(qs=None) -> dict:
    """GET /api/artifacts?session=&kind=&q=&limit=&scope=&workspace= — files produced.

    Three scopes, one page:
      * `scope=journal` (default) — the cross-session index of what the harness
        WROTE, with its session and created/edited provenance;
      * `scope=workspace` — every artifact-typed FILE under `workspace` on disk,
        including files no Longrun write ever named (a proposal HTML built by a
        tool, a report generated by a script). Journal provenance is attached
        where it exists; `source` on each row says which half it came from.
      * `scope=sessions` — the UNION of every session's workspace folder, one row
        per file with the folder it was found under: the operator's "all
        sessions" (*"all consider all session workspaces files"*). The folders
        come from the session store — never from the client — and each one must
        still pass the same allowed-roots check as the file tree.
    The workspace is sandboxed by the same allowed roots as the file tree.

    `limit` is the CONFIG cap (`limits.artifacts_list_limit`) read inside
    `tools/edits.py` — the endpoint passes the client's request through and the
    module bounds it, so the page no longer carries a hardcoded 500.
    """
    from longrun.tools import edits as edits_mod
    q = qs or {}
    scope = str(q.get("scope") or "journal").lower()
    if scope == "registry":
        # P6 (additive): the DECLARED-roots registry (DATA_DIR/artifacts +
        # repo docs) from core/artifacts — the journal/workspace scopes above
        # keep their exact meaning, this scope is the Artefatti page's list.
        from longrun.core import artifacts as _reg
        rows = _reg.list_artifacts()
        return {"ok": True, "scope": "registry", "artifacts": rows,
                "count": len(rows)}
    if scope == "workspace":
        ws = q.get("workspace")
        if not ws:
            return {"error": "workspace required", "scope": "workspace"}
        p = _safe_fs_path(_resolve_fs_arg(ws, q), _fs_allowed_roots(q))
        if not p:
            return {"error": "workspace outside allowed roots", "scope": "workspace"}
        return edits_mod.workspace_artifacts(
            p, limit=q.get("limit"),
            kind=q.get("kind") or None, query=q.get("q") or None)
    if scope == "sessions":
        from longrun.memory import stores as stores_mod
        allowed = _fs_allowed_roots(q)   # resolved ONCE, outside the loop
        roots = []
        try:
            for row in stores_mod.list_sessions():
                ws = row.get("workspace")
                p = _safe_fs_path(ws, allowed) if ws else None
                if p and p not in roots:
                    roots.append(p)
        except Exception:  # noqa: BLE001 — an unreadable session store lists nothing
            roots = []
        return edits_mod.workspaces_artifacts(
            roots, limit=q.get("limit"),
            kind=q.get("kind") or None, query=q.get("q") or None)
    return edits_mod.artifacts(limit=q.get("limit"),
                               session=q.get("session") or None,
                               kind=q.get("kind") or None,
                               query=q.get("q") or None)


def artifact_file_response(handler, qs=None) -> bool:
    """GET /api/artifacts/file?id= — bytes of ONE registered artifact (P6).

    The client names an ID, never a path: `core.artifacts.resolve_artifact`
    only resolves ids a fresh scan of the declared roots produced, so a
    traversal id is a plain 404. HTML is served under `Content-Security-
    Policy: sandbox` — an artifact is agent-generated content and must not
    run script with this origin's authority (same concern as JAG-232).
    """
    from longrun.core import artifacts as _reg
    q = qs or {}
    path = _reg.resolve_artifact(q.get("id") or "")
    if not path:
        return _r(handler, 404, {"ok": False, "error": "artifact not found"})
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return _r(handler, 500, {"ok": False, "error": str(e)})
    ctype = _reg.content_type(path)
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Security-Policy", "sandbox")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
    except AttributeError:
        handler._send(200, data, ctype=ctype)  # test doubles without a socket
    return True


def _session_ws(session_id):
    """Resolve the workspace for a session id (or the global default when none).

    Also ARMS the background indexer for that workspace: the panel asks about the
    workspace a session is on, which is exactly the one that must be kept warm. A
    workspace created after boot (a fresh agent folder) would otherwise have no
    worker until a restart. `start` is idempotent and a no-op pass is one walk.
    """
    _lazy('rules')
    sess = _srv().load_session(session_id) if session_id else None
    ws = _RULES.resolve_workspace(sess)
    try:
        from longrun.memory import autoidx as _autoidx
        _autoidx.start(ws)
    except Exception:  # noqa: BLE001 — indexing is best-effort
        pass
    return ws, sess


def _chat_obs_full():
    """The observation budget the chat loop renders with (`agent.CHAT_OBS_FULL`).

    Read from the same config key so a counterfactual's observation is directly
    comparable to the one the loop persisted — no second constant.
    """
    from longrun.model import context_limits as _cl
    try:
        return int(_cl.get("render_max"))
    except Exception:  # noqa: BLE001 — a missing limit falls back to the renderer default
        return 1600


def counterfactual_run(sid, handle, change, wait=True, by="counterfactual"):
    """Change ONE fact of a recorded PURE call, replay it, compare the observation.

    The ONE implementation behind the HTTP route, the CLI and the `sessions`
    counterfactual action: the agent must be able to diagnose its own failure
    instead of the instrument being operator-only (round 16). Everything runs
    through `gated_call`, so the replay carries the same policy, approvals and
    workspace as a normal call; `harness.counterfactual.plan` decides whether the
    step may be replayed at all (a write is a second experiment, not an
    intervention).

    Returns a dict with a `status` key (400/404 on a refusal) so each caller maps
    it to its own surface — HTTP code, tool exit code, CLI line.
    """
    sid = str(sid or "").strip()
    handle = str(handle or "").strip()
    if not handle:
        return {"ok": False, "status": 400, "error": "handle required (a card #id)"}
    ws, sess = _session_ws(sid)
    if not sess:
        return {"ok": False, "status": 404, "error": "session not found"}
    card = _srv().card_by_handle(sess, handle)
    if card is None:
        return {"ok": False, "status": 404, "error": "no card with that handle"}
    from longrun.harness import counterfactual as _cf
    plan = _cf.plan(card, change)
    if plan.get("error"):
        return {"ok": False, "status": 400, "error": plan["error"], "plan": plan}
    res = gated_call(plan["tool"], plan["args"], run_id=sid, wait=wait, by=by,
                     workspace=ws, obs_max=_chat_obs_full())
    out = res.get("result") if isinstance(res, dict) else None
    cmp_ = _cf.compare(card, out if isinstance(out, dict) else {},
                       (res or {}).get("observation") or "")
    repair = _cf.synthesize(plan, cmp_)
    _publish("counterfactual.run", session=sid, tool=plan["tool"], handle=handle,
             changed=plan["changed"], same=cmp_["same"], repair=repair.get("repair"),
             flip=repair.get("flip"), by=by)
    return {"ok": True, "status": 200, "session": sid, "handle": handle,
            "fidelity": "live-tree",
            "caveat": "the workspace is the current tree, not the tree at the card's ts",
            "plan": plan, "execution": res, "compare": cmp_, "repair": repair}


def counterfactual_chain_run(sid, steps, wait=True, by="counterfactual-chain"):
    """CausalFlow causal responsibility over a CHAIN of step interventions (HD-1).

    `counterfactual_run` answers one fact; this answers *which* of several recorded
    steps carries the failure. Every entry of `steps` is `{"handle": "#h",
    "change": {...}}`; each is replayed through the SAME body as the single-step
    instrument, so policy, the purity rule and the workspace are identical, and the
    per-step results are aggregated by `harness.counterfactual.score` into a causal
    responsibility ranking. A refused step (a write, an unknown card) is recorded
    and scored 0 — the chain reports what it could not replay instead of dropping it.

    Bounded: `harness.counterfactual.CHAIN_MAX` caps the chain so a whole
    transcript is never replayed in one call.
    """
    sid = str(sid or "").strip()
    if not isinstance(steps, list) or not steps:
        return {"ok": False, "status": 400,
                "error": "steps required: a list of {handle, change} entries"}
    from longrun.harness import counterfactual as _cf
    if len(steps) > _cf.CHAIN_MAX:
        return {"ok": False, "status": 400,
                "error": "too many steps (%d > %d)" % (len(steps), _cf.CHAIN_MAX)}
    _, sess = _session_ws(sid)
    if not sess:
        return {"ok": False, "status": 404, "error": "session not found"}
    records = []
    for i, raw in enumerate(steps):
        item = raw if isinstance(raw, dict) else {}
        handle = str(item.get("handle") or item.get("card") or "").strip()
        if not handle:
            records.append({"handle": "#%d" % (i + 1), "refused": True,
                            "error": "handle missing"})
            continue
        change = item.get("change") if "change" in item else item.get("args")
        one = counterfactual_run(sid, handle, change, wait=wait, by=by)
        if one.get("ok"):
            records.append({"handle": handle,
                            "tool": (one.get("plan") or {}).get("tool"),
                            "repair": one.get("repair") or {},
                            "compare": one.get("compare") or {}})
        else:
            records.append({"handle": handle, "refused": True,
                            "error": one.get("error") or "refused"})
    scored = _cf.score(records)
    _publish("counterfactual.chain", session=sid,
             verdict=scored.get("verdict"), culprit=scored.get("culprit"),
             responsible=(scored.get("count") or {}).get("responsible"), by=by)
    return {"ok": True, "status": 200, "session": sid,
            "fidelity": "live-tree",
            "caveat": ("each step is replayed against the CURRENT tree, not the "
                       "tree at its own ts; the replays are independent, so a later "
                       "step does not see an earlier step's intervening effect"),
            "score": scored, "steps": records}


def model_counterfactual_run(sid, index, change, model=None, by="model-counterfactual"):
    """Replace ONE message of a STORED transcript, re-ask the model, compare.

    The model branch of HD-1 (the step branch is `counterfactual_run`). Nothing is
    executed: the stored transcript up to `index` is replayed with ONE user message
    replaced (usually a tool observation), one model call is issued, and the
    reply's action is compared with the action the model actually produced next
    (`harness.modelcf`). That makes it usable where a step replay is not — the
    step it asks about may have been a write.

    Fidelity is stated, not implied: the transcript is real, the system prompt is
    the CURRENT one, and the per-turn volatile blocks are not restored.
    """
    sid = str(sid or "").strip()
    _, sess = _session_ws(sid)
    if not sess:
        return {"ok": False, "status": 404, "error": "session not found"}
    from longrun.harness import modelcf as _mcf
    from longrun.model import rllm as _rllm
    from longrun.core import server as _server
    from longrun.agent import agent as _ag
    model = str(model or sess.get("model") or "").strip()
    if not model:
        model = _rllm.default_model()
    try:
        sys_prompt = _server.chat_system_prompt(sess, _server.chat_tool_context(), model=model)
    except Exception as exc:  # noqa: BLE001 — name the failure, never a fake prompt
        return {"ok": False, "status": 500,
                "error": "could not rebuild the system prompt: %s" % exc}
    budget_tokens = None
    try:
        budget_tokens = int(_rllm.context_budget(model) or 0) or None
    except Exception:  # noqa: BLE001 — an unknown model simply skips the bound
        budget_tokens = None
    # Reserve the system prompt and a margin; the transcript gets the rest. The
    # live store holds sessions of up to 269 messages / 545k chars (measured
    # 2026-11-18), so an unbounded replay would exceed the window.
    budget_chars = None
    if budget_tokens:
        budget_chars = max(0, budget_tokens * 4 - len(sys_prompt) - 1000)
    plan, why = _mcf.plan(sess, index, change, budget_chars)
    if why:
        return {"ok": False, "status": 400, "error": why, "plan": plan}
    stored = [m for m in (sess.get("messages") or []) if isinstance(m, dict)]
    if budget_chars is not None and len(plan["replacement"]) > budget_chars:
        return {"ok": False, "status": 400,
                "error": ("the replacement message exceeds the model's context "
                          "budget (%d chars); shorten the replacement"
                          % budget_chars)}
    msgs = [{"role": "system", "content": sys_prompt}]
    for m in stored[plan.get("first", 0):plan["index"]]:
        msgs.append({"role": m.get("role"), "content": m.get("content")})
    msgs.append({"role": "user", "content": plan["replacement"]})
    usage = {}
    try:
        answer, think = _ag.router_stream(msgs, model, lambda ch, t: None,
                                           usage=usage)
    except Exception as exc:  # noqa: BLE001 — a provider failure is a result, not a crash
        return {"ok": False, "status": 502,
                "error": "the model call failed: %s" % exc, "model": model}
    recorded_action = _ag.extract_action_json(plan.get("recorded_reply") or "") or {}
    replayed_action = _ag.extract_action_json(answer or "") or {}
    cmp_ = _mcf.compare(recorded_action, replayed_action)
    _publish("model_counterfactual.run", session=sid, index=plan["index"],
             model=model, verdict=cmp_["verdict"], moved=cmp_["moved"], by=by)
    return {"ok": True, "status": 200, "session": sid, "index": plan["index"],
            "model": model, "fidelity": plan["fidelity"], "caveat": plan["caveat"],
            "dropped": plan.get("dropped", 0), "first": plan.get("first", 0),
            "original": plan["original"], "replacement": plan["replacement"],
            "recorded_action": recorded_action, "replayed_action": replayed_action,
            "compare": cmp_, "usage": usage,
            "recorded_reply": str(plan.get("recorded_reply") or "")[:1200],
            "replayed_reply": str(answer or "")[:1200],
            "think": str(think or "")[:600]}


def _codebase_hint(ws, res):
    """Add the default workspace + an ACTIONABLE reason when the walk found nothing.

    An agent session owns a dedicated folder under `<data home>/workspaces/<agent>`
    that starts EMPTY, so a build there honestly indexes 0 files. Reporting only
    "no indexable files" left the operator with no way out; the panel now names the
    folder it scanned, the default workspace, and can link that one EXPLICITLY —
    the scope is never swapped behind the operator's back.
    """
    try:
        _lazy('rules')
        default = _RULES.get_workspace()
    except Exception:  # noqa: BLE001 — a hint must never break the status call
        default = None
    if not isinstance(res, dict):
        return res
    res["default_workspace"] = default
    if not int(res.get("files") or 0):
        res["empty"] = True
        res["hint"] = ("no indexable file under %s — the folder is empty or fully "
                       "ignored. Default workspace: %s." % (ws, default or "not set"))
    return res


def _watcher_is_current(auto):
    """True when the background indexer ALREADY answers "is this index fresh?".

    A live watcher that ran within its own interval (with slack) has just walked
    the tree, so asking again would be a redundant walk on the request path. Only
    when it is off, missing, skipped, failed or overdue does the panel need a
    bounded scan.
    """
    try:
        if not auto.get("enabled", True):
            return False
        w = auto.get("watcher") or {}
        last = w.get("last") or {}
        if not w.get("watched") or last.get("error") or last.get("skipped"):
            return False
        at = float(last.get("at") or 0)
        interval = float(w.get("interval_s") or 10)
        return at > 0 and (time.time() - at) <= max(3 * interval, 120)
    except Exception:  # noqa: BLE001 — a hint must never break the status call
        return False


def codebase_status(qs=None):
    """GET /api/codebase/status — the CODEBASE index for the session's workspace.

    Also reports the background indexer, so the panel can say WHEN the automatic
    pass last ran instead of leaving the operator guessing.
    """
    from longrun.memory import codeindex as _ci
    ws, _ = _session_ws((qs or {}).get("session"))
    out = _ci.status(ws)
    try:
        from longrun.memory import autoidx as _autoidx
        from longrun.memory import indexcfg as _indexcfg
        out["auto"] = {"enabled": bool(_indexcfg.auto_index()),
                       "watcher": _autoidx.watch_state(ws)}
    except Exception:  # noqa: BLE001 — status must survive a broken watcher
        out["auto"] = {"enabled": False, "watcher": {"watched": False}}
    # "Is my index stale?" — the panel ALWAYS gets a verdict, so a healthy index
    # shows a green OK instead of silence. A warm watcher answers by construction;
    # otherwise a BOUNDED scan answers (never a full walk on the request path).
    if _watcher_is_current(out["auto"]):
        out["freshness"] = {"stale": False, "source": "watcher", "checked": 0,
                            "partial": False, "newer_files": 0}
    else:
        try:
            out["freshness"] = _ci.freshness(ws)
        except Exception:  # noqa: BLE001 — freshness is advisory
            pass
    return _codebase_hint(ws, out)


def codebase_files(qs=None):
    """GET /api/codebase/files — every file indexed for the session's workspace."""
    from longrun.memory import codeindex as _ci
    ws, _ = _session_ws((qs or {}).get("session"))
    return _ci.list_files(ws)


def codebase_search(src):
    """GET/POST /api/codebase/search — search THIS workspace's codebase index."""
    from longrun.memory import codeindex as _ci
    ws, _ = _session_ws(src.get("session"))
    return _ci.search(ws, src.get("q") or src.get("query"), _int(src.get("k", 8), 8), src.get("kind"))


def knowledge_status():
    """GET /api/knowledge/status — the GLOBAL knowledge base counts."""
    from longrun.memory import knowledge as _kb
    return _kb.status()


def knowledge_notebooks():
    """GET /api/knowledge/notebooks — GLOBAL notebooks + SESSION notebooks.

    JAG-431r6b: session-scoped KBs are returned separately under `sessions`
    (adds `is_session=True`), so the WebUI renders them in a dedicated,
    request-expanded "Session" tab instead of mixing them into the global list.
    """
    from longrun.memory import knowledge as _kb
    return {"notebooks": _kb.list_notebooks(), "sessions": _kb.list_sessions()}


def knowledge_sources(qs=None):
    """GET /api/knowledge/sources — sources, optionally for one notebook."""
    from longrun.memory import knowledge as _kb
    return {"sources": _kb.list_sources((qs or {}).get("notebook"))}


def knowledge_files(qs=None):
    """GET /api/knowledge/files — indexed files, optionally for one notebook."""
    from longrun.memory import knowledge as _kb
    return _kb.list_files((qs or {}).get("notebook"))


def knowledge_search(src):
    """GET/POST /api/knowledge/search — search the knowledge base.

    Optional `session` scopes the search to that session's notebooks only
    (JAG-431r6b); a global search (no session/notebook) excludes session KBs.
    """
    from longrun.memory import knowledge as _kb
    return _kb.search(src.get("q") or src.get("query"), src.get("notebook"),
                      _int(src.get("k", 8), 8), src.get("kind"),
                      session=src.get("session") or None,
                      include_text=False)


def knowledge_read(qs):
    """GET /api/knowledge/read — full text of one indexed source (panel parity
    with the knowledge.read_source agent tool). Params: source|ref, notebook?, session?."""
    from longrun.memory import knowledge as _kb
    q = qs or {}
    try:
        max_chars = int(q.get("max_chars") or 20000)
    except (TypeError, ValueError):
        max_chars = 20000
    max_chars = max(1000, min(100000, max_chars))
    return _kb.read_source(q.get("source") or q.get("ref") or "",
                           notebook=q.get("notebook") or None,
                           session=q.get("session") or None,
                           max_chars=max_chars)


def knowledge_notebook_action(body):
    """POST /api/knowledge/notebooks — create / rename / delete a notebook."""
    from longrun.memory import knowledge as _kb
    action = (body.get("action") or "create").lower()
    if action == "rename":
        return _kb.rename_notebook(body.get("id"), body.get("name"))
    if action == "delete":
        return _kb.delete_notebook(body.get("id"))
    return _kb.create_notebook(body.get("name"))


def knowledge_source_action(body):
    """POST /api/knowledge/sources — add / add-text / remove a source."""
    from longrun.memory import knowledge as _kb
    if body.get("remove") or body.get("source"):
        return _kb.remove_source(body.get("remove") or body.get("source"))
    if body.get("text"):
        return _kb.add_text(body.get("notebook"), body.get("title"), body.get("text"),
                            session_id=body.get("session_id") or body.get("session") or None)
    res = _kb.add_sources(body.get("notebook"),
                          body.get("refs") or body.get("ref") or body.get("url") or body.get("path") or "",
                          session_id=body.get("session_id") or body.get("session") or None)
    _publish("knowledge.docs", ok=bool(res.get("ok")), added=res.get("added"))
    return res


def index_config_get():
    """GET /api/index/config — the SHARED index config + embedding suggestions."""
    from longrun.memory import indexcfg as _cfg
    from longrun.model import embed as _embed
    return {"config": _cfg.load_config(), "embed_model": _embed.model_ref(),
            "suggested": _embed.SUGGESTED}


def rules_status(qs=None):
    """GET /api/rules — workspace + global/project rules state for a session.

    HA-1 (lot H): the same response carries the read-only `audit` (contradictions,
    stale paths, duplicates, over-budget scope), so the WebUI needs no second
    endpoint and no second implementation of the rules.
    """
    sid = (qs or {}).get("session")
    ws, sess = _session_ws(sid)
    st = _RULES.status(ws=ws)
    try:
        st["audit"] = _RULES.audit(ws=ws)
    except Exception:  # noqa: BLE001 — an audit must never break the rules panel
        st["audit"] = {"findings": [], "counts": {}, "total": 0}
    st["session"] = sid
    st["source"] = "session" if (sess and sess.get("workspace")) else "default"
    return st


def rules_save(body):
    """POST /api/rules — save rules, or flip one file's always-apply switch.

    ROUND 179: a body with `always_apply` (Trae parity) turns ONE project rule file
    on/off for the prompt; it never writes the rule text. Everything else keeps
    saving 'global' or 'project' as before.
    """
    body = body or {}
    sid = body.get("session")
    ws, _sess = _session_ws(sid)
    if "always_apply" in body:
        res = _RULES.set_always_apply(body.get("path"), bool(body.get("always_apply")), ws=ws)
        _publish("rules.always", path=body.get("path"), ok=bool(res.get("ok")),
                 always_apply=bool(res.get("always_apply")))
        return res
    res = _RULES.save(body.get("scope"), body.get("content"), ws=ws)
    _publish("rules.update", scope=body.get("scope"), ok=bool(res.get("ok")))
    return res


def workspace_get(qs=None):
    """GET /api/workspace — the resolved workspace + the global default + status."""
    sid = (qs or {}).get("session")
    ws, sess = _session_ws(sid)
    return {"workspace": ws, "default": _RULES.get_workspace(), "session": sid,
            "source": "session" if (sess and sess.get("workspace")) else "default",
            "status": rules_status(qs)}


def workspace_set(body):
    """POST /api/workspace — link a folder to a session, or set the global default."""
    _lazy('rules')
    body = body or {}
    asked = body.get("path") or body.get("workspace")
    real = _RULES.check_dir(asked)
    if not real:
        return {"ok": False, "error": "no such folder: %s" % (asked or "(empty)")}
    sid = body.get("session")
    if sid:
        from longrun.core import events as _events
        with _events.turn_lock(sid):
            sess = _srv().load_session(sid)
            if not sess:
                return {"ok": False, "error": "no such session: %s" % sid}
            sess["workspace"] = real
            # 2026-11-08: record the live value BEFORE the save — `save_session`
            # re-applies `_LIVE`, so recording after it persisted the PREVIOUS
            # folder (same defect as agents.set_workspace, 717fd62cab54 F2).
            try:
                from longrun.memory import stores as _stores
                _stores.live_fields_changed(sid, workspace=real)
            except Exception:  # noqa: BLE001 — the write still happens
                pass
            _srv().save_session(sess)
            # The workspace of THIS session changed live: defend it against a copy
            # the running turn loaded before this write.
        try:
            _RULES.remember_workspace(real)  # JAG-126: next new session defaults here
        except Exception:  # noqa: BLE001 — convenience only
            pass
        # A session-scoped workspace is a real workspace: it gets the same
        # background indexer as the default one, otherwise its rail shows a
        # cold index forever and only a manual search pays the walk.
        try:
            from longrun.memory import autoidx as _autoidx
            _autoidx.start(real)
        except Exception:  # noqa: BLE001 — indexing is best-effort
            pass
        _publish("workspace.update", session=sid, workspace=real, ok=True)
        return {"ok": True, "scope": "session", "session": sid, "workspace": real}
    res = _RULES.set_workspace(real)
    # JAG-2.9: a new DEFAULT workspace must get the automatic background index too.
    try:
        from longrun.memory import autoidx as _autoidx
        _autoidx.start(real)
    except Exception:  # noqa: BLE001 — indexing is best-effort
        pass
    _publish("workspace.update", workspace=real, ok=bool(res.get("ok")))
    return dict(res, scope="default")


def install_skill_raw(data, name=None, overwrite=False):
    """POST /api/skills/install — body zip grezzo. Engine: skills.install_zip."""
    from longrun.memory import skills as skills_mod
    res = skills_mod.install_zip(data, name=name, overwrite=overwrite)
    _publish("skills.install", name=res.get("name"), ok=bool(res.get("ok")))
    return res
