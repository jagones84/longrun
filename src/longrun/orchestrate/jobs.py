"""Jobs — higher-level aims (JN) that orchestrate one or many agents (AX).

A job has an AIM (a delegation brief — NOT the durable `/goal` objective of
`plan/goal.py`), a coordinator agent, a set of member agents, optional ``deps`` (a
DAG: who runs before whom), optional ``blocked_by`` (inter-job dependencies) and a
mode:

  * ``coordinator`` (default): the coordinator decomposes the aim, every worker runs
    its slice, then the coordinator aggregates the team's results.
  * ``run``: every agent receives the aim directly, with no planning turn (a
    detached dispatch is one of these: one agent, `assigned_by` = the dispatcher).

Execution reuses the normal per-session turn machinery (``server.chat_stream_gen``),
so each agent turn is a real, persisted turn with its own task list. Independent agents
are scheduled by DEPENDENCY (`_schedule`): a worker starts the instant its own
dependencies are done, up to ``jobs.max_parallel_subjobs`` at once (0 = unlimited) — this is Longrun's "several agents working together", and it is safe
because turns serialise per session, never globally.

Storage: ``LONGRUN_JOBS_FILE`` (default ``data/jobs.json``).
"""
import os
import re
import sys
import threading
import time
import uuid

from longrun.util.dag import blockers_state as _dag_blockers_state
from longrun.util.dag import ready as _dag_ready          # per-node readiness (parity)
from longrun.util.dag import validate as _dag_validate    # G3: pre-schedule topology gate
from longrun.util.dag import waves  # noqa: F401 — shared DAG helper (was local, JAG-533)
from longrun.util import paths
from longrun.model import context_limits as ctx_limits
from longrun.orchestrate.job_overlay import live_overlay
from longrun.orchestrate import receipts
from longrun.util.fswrite import free_number, read_registry, retract_seq, write_json
from longrun.util.paths import REPO_ROOT as REPO
from longrun.util.provenance import strip_sender as _strip_sender

_LOCK = threading.RLock()
#: Jobs this PROCESS already re-armed after a restart. Boot reconcile idempotence:
#: a second sweep must never start a second runner for the same job.
_REARMED: set = set()
JOBS_FILE = paths.registry_file("LONGRUN_JOBS_FILE", "jobs.json")

# 0529d55d15c4: the marker the boot sweep (`reconcile`) leaves on a job the previous
# process was still running. NOT a failure: that work may be re-armed and
# complete, so a blocked dependent of such a job stays `blocked` instead of
# being failed with a false "dependency failed" (observed on every restart,
# 2026-11-09: J25 <- J24 and J35 <- J34, both blockers later done).
INTERRUPTED_BY_RESTART = "interrupted by restart"

# 2026-12-31: ONE delivery per subjob unit. Live incident (session 0503fade9ec5,
# subjob J91.1): the drain boundary was honoured by the agent loop (a draining
# turn PARKS) and by `reconcile` (boot re-arms a running job), but NOT by the
# dispatch RETRY loop — after the turn parked at the drain it re-dispatched the
# subjob ("Resume subjob J91.1 …"), which parked again at 0 iterations while boot
# delivered the real work. A draining process therefore starts NO new turn (it hands
# the continuation to boot's `reconcile`), and a delivery is claimed ONCE by
# (job, subjob, attempt) so a genuine double dispatch is a no-op with a
# `job.subjob.duplicate` receipt — never a second run. The receipt itself lives in
# `longrun.orchestrate.receipts` (2027-01-01), the ONE home every delivery door reads.


def _drain_requested():
    """True while the service is draining for a restart/stop (new turns refused)."""
    try:
        from longrun.core import shutdown as _shutdown
        return bool(_shutdown.requested())
    except Exception:  # noqa: BLE001 — an unreadable flag is "not draining"
        return False


def _turn_parked(sid):
    """True when the child's durable turn checkpoint says PARKED (a suspension)."""
    if not sid:
        return False
    try:
        from longrun.core import turnstate as _turnstate
        return str((_turnstate.load(sid) or {}).get("state") or "") == "parked"
    except Exception:  # noqa: BLE001 — no checkpoint is "not parked"
        return False


# 1ff7d486083f: team-job policy (config/jobs.yaml). Missing file / bad value = shipped
# defaults, so an old checkout keeps working untouched.
JOBS_YAML = os.path.join(REPO, "config", "jobs.yaml")
# Settings > Harness writes there (gitignored overlay), so the shipped file and
# the operator's overrides stay separate — same pattern as decisions/trace_policy.
JOBS_OVERLAY = os.path.join(paths.DATA_DIR, "jobs.overlay.yaml")


def _bridge_trace(line):
    """Append ONE diagnostic line to `<data>/bridge_trace.log`; never raise.

    2026-12-12: the previous version called `fswrite.write_text(..., append=True)`
    and `write_text` has no `append` keyword (`fswrite.py:109`), so EVERY call
    raised `TypeError` inside a bare `except: pass` — the trace was dead code and
    its absence was misread for hours as "the bridge never ran". Two rules:
    append means `open(..., "a")`, and a broken diagnostic never fails the job
    but is RECORDED on stderr instead of swallowed.
    """
    try:
        with open(os.path.join(paths.DATA_DIR, "bridge_trace.log"), "a",
                  encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")
    except Exception as exc:  # noqa: BLE001 — diagnostics never fail the job
        sys.stderr.write("bridge_trace write failed: %s\n" % (exc,))
_JOBS_DEFAULTS = {
    # How many ORG levels a team job may cover (1 = the assignee + direct
    # reports, i.e. the pre-1ff7d486083f behaviour; deeper = the whole subtree, so a
    # subjob can nest as J8.1.1 under the lead that owns it).
    "subjob_depth": 3,
    # Hard ceiling on minted subjobs for one job (a runaway org must not
    # explode a single dispatch).
    "max_subjobs": 64,
    # Orchestration parity: how many WORKERS of one job may run at once. Default 4
    # on a single-GPU host (the recommendation the shipped `config/jobs.yaml` now
    # carries) so a wide job cannot thrash the router; 0 = unlimited (every ready
    # worker starts together). Mirrors the Session-Job cap (`config/subagents.yaml`
    # max_parallel).
    "max_parallel_subjobs": 4,
    # Days a FINISHED job is kept before the sweep reaps it (0 = keep for ever).
    # The sweep itself lives in `orchestrate/job_retention` (this module's size
    # ratchet); the shipped value and its clamp are HERE, the ONE home.
    "retention_days": 30,
}


def config():
    """The team-job policy: shipped `config/jobs.yaml` + the operator overlay."""
    out = dict(_JOBS_DEFAULTS)
    _handoff = {"max_hops": 0, "fields": []}
    for path in (JOBS_YAML, JOBS_OVERLAY):
        try:
            import yaml
            with open(path, "r", encoding="utf-8") as f:
                blk = (yaml.safe_load(f) or {}).get("jobs") or {}
            for k in out:
                if blk.get(k) is not None:
                    out[k] = int(blk[k])
            _hb = blk.get("handoff") or {}
            if isinstance(_hb, dict):
                if _hb.get("max_hops") is not None:
                    try:
                        _handoff["max_hops"] = max(0, int(_hb["max_hops"]))
                    except (TypeError, ValueError):
                        pass  # malformed YAML keeps the shipped default
                _fl = _hb.get("fields")
                if isinstance(_fl, str):
                    _handoff["fields"] = [_fl] if _fl else []
                elif isinstance(_fl, list):
                    _handoff["fields"] = [str(x) for x in _fl]
        except Exception:  # noqa: BLE001 — a broken file must never block a job
            continue
    out["handoff"] = _handoff
    out["subjob_depth"] = max(1, min(int(out["subjob_depth"]), 6))
    out["max_subjobs"] = max(1, min(int(out["max_subjobs"]), 512))
    out["max_parallel_subjobs"] = max(0, min(int(out["max_parallel_subjobs"]), 512))
    # 0 = keep for ever; the ceiling matches the settings form's own bound.
    out["retention_days"] = max(0, min(int(out["retention_days"]), 3650))
    return out


# Handoff admission policy (config/jobs.yaml `jobs.handoff`). Shipped defaults are
# PERMISSIVE on purpose: wiring `orchestrate/handoff_policy` into the live path
# must not alter a single delivery until the operator DECLARES a rule.
_HANDOFF_DEFAULTS = {
    "max_hops": 0,     # 0 = no cap (a hop budget only bites once declared)
    "topology": {},    # {} = edges undeclared -> not enforced
    "schema": {},      # {} = no typed-I/O check
    "fields": [],      # [] = forward the payload as-is (no projection)
}


def handoff_policy_config():
    """The handoff admission policy: shipped `config/jobs.yaml` + the overlay.

    Reads the `jobs.handoff` block from the SAME two files `config()` reads.
    Absent / malformed = shipped defaults, which are permissive (no topology, no
    hop cap, no schema, no field projection), so the policy only acts once the
    operator declares a rule. Never raises — a broken file keeps the default.
    """
    out = {"max_hops": _HANDOFF_DEFAULTS["max_hops"], "topology": {},
           "schema": {}, "fields": []}
    for path in (JOBS_YAML, JOBS_OVERLAY):
        try:
            import yaml
            with open(path, "r", encoding="utf-8") as f:
                hb = (((yaml.safe_load(f) or {}).get("jobs") or {})
                      .get("handoff") or {})
            if not isinstance(hb, dict):
                continue
            if hb.get("max_hops") is not None:
                out["max_hops"] = int(hb["max_hops"])
            if isinstance(hb.get("topology"), dict):
                _topo = {}
                for _k, _v in hb["topology"].items():
                    if isinstance(_v, str):
                        _lane = [_v]
                    elif isinstance(_v, (list, tuple, set)):
                        _lane = list(_v)
                    else:
                        _lane = []  # malformed lane (int/dict/None): no recipients
                    _topo[str(_k)] = [str(x) for x in _lane]
                out["topology"] = _topo
            if isinstance(hb.get("schema"), dict):
                out["schema"] = hb["schema"]
            if isinstance(hb.get("fields"), list):
                out["fields"] = [str(x) for x in hb["fields"]]
        except Exception:  # noqa: BLE001 — a broken file must never block a handoff
            continue
    try:
        out["max_hops"] = max(0, int(out["max_hops"]))
    except (TypeError, ValueError):
        out["max_hops"] = 0
    return out


def org_agents(ref, depth=None):
    """The TEAM of a job given to `ref`: its ORG SUBTREE (who reports to whom).

    v629.1: ONE derivation for every caller — the Jobs panel / `POST /api/jobs`
    and the Teamorg automation tool (`jobs.create`) must produce the SAME team,
    otherwise a tool-created job silently collapses to a flat list while a
    panel-created one nests to the configured org depth. `depth` defaults to
    `config()["subjob_depth"]`.
    """
    if not ref:
        return []
    depth = config()["subjob_depth"] if depth is None else depth
    try:
        from longrun.agent import agents as _agents_mod
        # An UNKNOWN ref returns [] on purpose: the caller must still refuse a job
        # for an agent that does not exist (5160c6071509). Only a broken registry falls
        # back to the ref itself.
        return _agents_mod.REGISTRY.team_of(ref, depth=depth)
    except Exception:  # noqa: BLE001 — an agent-less job must still be creatable
        return [ref]


def _load():
    return read_registry(JOBS_FILE, jobs={}, seq=0)


def _save(d):
    write_json(JOBS_FILE, d)


def kv_section(section):
    """Public read of ONE extra section in the job store (agentcall idempotency).

    The lock + read stay OWNED here, so a promoted tool never reaches
    `_load`/`_save` directly (encapsulation == 0). Returns a copy of the section
    as `{key: str}`, `{}` when absent or unreadable.
    """
    try:
        with _LOCK:
            d = _load() or {}
            return {str(k): str(v) for k, v in (d.get(str(section)) or {}).items() if str(k)}
    except Exception:  # noqa: BLE001 — a broken store reads as empty
        return {}


def kv_put(section, key, value):
    """Public write of ONE entry in an extra job-store section (same file, same lock).

    Read-modify-write under `_LOCK`, mirroring `clear_coordinator`: a concurrent
    create cannot be lost. Returns True; an IO failure propagates to the caller.
    """
    with _LOCK:
        d = _load() or {}
        sec = dict(d.get(str(section)) or {})
        sec[str(key)] = str(value)
        d[str(section)] = sec
        if "jobs" not in d:
            d["jobs"] = {}
        _save(d)
    return True


def clear_coordinator(jid):
    """Atomically clear a job's ``coordinator`` field — the graph tool's teardown seam.

    The lock + read-modify-write stay OWNED here, so a promoted tool never reaches
    `_LOCK`/`_load`/`_save` directly (encapsulation == 0). Re-reading under the lock
    keeps a concurrent create from being lost. Returns ``{"ok": True, "job": <jid>}``
    or ``{"ok": False, "error": ...}``; an IO failure propagates to the caller, which
    turns it into a refusal.
    """
    jid = str(jid).strip()
    with _LOCK:
        d = _load()
        job = (d.get("jobs") or {}).get(jid)
        if not isinstance(job, dict):
            return {"ok": False, "error": "job %s not found" % jid}
        job["coordinator"] = ""
        _save(d)
    return {"ok": True, "job": jid}


def _norm_jid(jid):
    """Normalise a job id for store lookup (670b74bf0bd6).

    Records are keyed ``JN`` (``J17``) and subjobs ``JN.j`` (``J17.4``), but
    callers historically pass bare numbers (``17``) or lowercase (``j17``) —
    a lookup miss then reads as "job not found" while the deck (which passes
    the full id) shows it fine. Never raises; unknown shapes pass through.
    """
    s = str(jid or "").strip()
    if re.fullmatch(r"\d+(\.\d+)*", s):
        return "J" + s
    m = re.match(r"(?i)^j(\d+(\.\d+)*)$", s)
    if m:
        return "J" + m.group(1)
    return s


def _srv():
    from longrun.core import server
    return server


def _report_jobs(ok, error=""):
    """Tell the health board how the job runner is doing (2026-11-06)."""
    try:
        from longrun.core import health
        health.BOARD.report("jobs", ok, error)
    except Exception:  # noqa: BLE001 — health is additive, never fatal
        pass


def handoff_state(receipt, target_len, subjob):
    """CCCC delivery facts, adapted: stored / delivered / replied (pure).

    `stored` = the handoff inject was persisted in the target session.
    `delivered` = the target session advanced past the receipt (`target_len`,
    its message count, exceeds the receipt's `after` boundary), so the handoff
    entered the context of a later turn. `replied` = the subjob finished with
    a result (done) or a reason (failed). Malformed input is `stored`, never
    a crash.
    """
    try:
        r = receipt or {}
        sj = subjob or {}
        if sj.get("status") in ("done", "failed") and (sj.get("result") or sj.get("error")):
            return "replied"
        after = r.get("after")
        if (isinstance(after, int) and isinstance(target_len, int)
                and target_len > after):
            return "delivered"
        return "stored"
    except Exception:  # noqa: BLE001 — classification never breaks the run
        return "stored"


def record_handoff(jid, sub_id, to_sid, text, kind):
    """Persist a handoff inject AND a delivery receipt (best-effort).

    The receipt {id, ts, to, kind, after} is appended to the subjob's
    `handoffs` list in the shared job store; `after` is the target session's
    message count at delivery, the boundary `handoff_state` measures against.
    Returns the receipt, or None when anything fails (the run continues).

    Hop budget: when the operator declares `jobs.handoff.max_hops`, the
    subjob's OWN `handoffs` list is the trail (`handoff_policy.budget_ok`), so a
    bouncing escalation is refused once the chain hits the cap. Default 0 = no
    cap, so today's behaviour is unchanged until a rule is declared.
    """
    try:
        pol = handoff_policy_config()
        if pol.get("max_hops"):
            from longrun.orchestrate import handoff_policy as _hp
            job = JOBS.get(jid) or {}
            sub = ((job.get("subjobs") or {}).get(sub_id)) or {}
            _bv = _hp.budget_ok(sub.get("handoffs") or [], pol["max_hops"])
            if not _bv.get("ok"):
                _report_jobs(False, "handoff budget refused %s/%s: %s"
                             % (jid, sub_id, _bv.get("reason") or "hop budget"))
                return None
        srv = _srv()
        sess = srv.get_or_create_session(to_sid)
        before = len((sess or {}).get("messages", []))
        srv.persist_inject(sess, "handoff", text)
        rec = {"id": uuid.uuid4().hex[:10], "ts": round(time.time(), 3),
               "to": to_sid, "kind": str(kind or "handoff"), "after": before}
        def _fn(j):
            s = (j.get("subjobs") or {}).get(sub_id)
            if s is not None:
                s.setdefault("handoffs", []).append(rec)
        JOBS._update(jid, _fn)
        return rec
    except Exception:  # noqa: BLE001 — receipts never break the run
        return None


def handoff_status(jid, sub_id):
    """Live [(receipt, state)] for a subjob's handoffs (best-effort)."""
    try:
        job = JOBS.get(jid) or {}
        sub = ((job.get("subjobs") or {}).get(sub_id)) or {}
        out = []
        for r in sub.get("handoffs") or []:
            try:
                sess = _srv().get_or_create_session(r.get("to"))
                tlen = len((sess or {}).get("messages", []))
            except Exception:  # noqa: BLE001
                tlen = r.get("after") or 0
            out.append((r, handoff_state(r, tlen, sub)))
        return out
    except Exception:  # noqa: BLE001
        return []


def _error_turn(text):
    """True when a turn's reply is the harness's EXPLICIT error record.

    `stores.ensure_reply_persisted` appends `⚠️ error: <reason>` when a turn
    produced no assistant message (provider 500, timeout, crashed stream). That
    is a FAILED turn, not a result: before this check a job marked the subjob
    `done` with the error text as its deliverable, and the job itself `done`
    with the error as the final answer.
    """
    try:
        from longrun.memory import stores
        prefix = stores.ERROR_PREFIX
    except Exception:  # noqa: BLE001
        prefix = "\u26a0\ufe0f error: "
    return str(text or "").strip().startswith(prefix)


def _fatal_turn(reason):
    """True when a FAILED turn can never succeed on a retry (JAG-337 / 2026-12-08).

    A provider REFUSAL is permanent: HTTP 403 means "authorised but forbidden"
    (region, account policy, model access), and 400/401/404/405/409/422 belong to
    the same class of contract failure. Retrying burns wall clock and tokens on an
    attempt that CANNOT change outcome — measured on job J122 subjob J122.1
    (agent A74, 48.2 s): both attempts died on the same 403.

    The rule is NOT re-implemented here: `rllm.classify_retry` already publishes a
    typed budget (disposition 'fatal' -> retries 0) and it reads the persisted TEXT
    of the error turn, which is all this layer has — the exception died upstream.
    Transient classes (5xx, timeout, connection reset) keep their full budget.
    """
    text = str(reason or "")
    if not text:
        return False
    try:
        from longrun.model import rllm
        budget = rllm.classify_retry(text) or {}
    except Exception:  # noqa: BLE001 — a classifier hiccup must never lose the work
        return False
    if budget.get("disposition") == "fatal" and int(budget.get("retries") or 0) == 0:
        return True
    # A persisted error turn carries the diagnostics code beside the message
    # (`provider.request_forbidden`); it is fatal even if the text lost its 403.
    return "provider.request_forbidden" in text or "provider.auth_rejected" in text


def _error_reason(text):
    """The reason carried by an error turn (or '' when the text is not one)."""
    s = str(text or "").strip()
    if not _error_turn(s):
        return ""
    try:
        from longrun.memory import stores
        s = s[len(stores.ERROR_PREFIX):]
    except Exception:  # noqa: BLE001
        s = s.split("error:", 1)[-1]
    return s.strip()[:300]


def subjob_id(jid, n, parent_sub=None):
    """JAG-334: a subjob id, NESTED when it comes from inside another subjob.

    Top level:  JN.j        (e.g. J8.1)
    Nested:     JN.j.x[.y]  (e.g. J8.2.1 — a piece the agent that received J8.2
                itself hands out). The extra level mirrors the ORGANIGRAM depth of
                the agent session that receives it.
    """
    root = parent_sub or jid
    return "%s.%d" % (root, n)


def plan_subjobs(jid, agents, coord, plan, deps, parent_sub=None, tree=None):
    """JAG-322/324/1ff7d486083f: split a job into numbered SUBJOBS, one per agent.

    Paperclip-style, and a first-class level of the object model:

        Job JN ──▶ Subjob JN.j (one per agent, with deps among subjobs)
                     └─ embraces the subset of that agent's todos (nY)

    The coordinator master owns the job (J6); each assignment it hands out becomes
    a tracked subjob J6.1, J6.2, ... bound to ONE agent, with its own status,
    timings and DEPENDENCIES. A subjob depends on the subjobs of the agents it
    waits on (the job's agent-level `deps`), so the subjob DAG mirrors the wave
    order — higher-level than todos, same idea. The coordinator is not a subjob.

    JAG-334: `parent_sub` nests the ids one level (`J8.2.1`) when the work is handed
    out FROM inside another subjob, so the numbering follows the org depth.

    1ff7d486083f: `tree` = {agent_id: parent_agent_id} (the org subtree of the assignee).
    A direct report of an agent that already owns a subjob NESTS under it
    (J8.1.1, J8.1.2), so the ids mirror the ORGANIGRAM at any depth — the
    numbering is per-parent (never a global counter, which produced J8.1.5).
    """
    agents = list(agents)
    deps = deps or {}
    tree = tree or {}
    limit = config()["max_subjobs"]
    # Pass 1: assign a subjob id to each delegable agent. Parents must be minted
    # BEFORE their children (a child nests under its parent's id), so a member
    # whose parent has no id yet is deferred to the next round.
    order, aid_to_sub, counters = [], {}, {}
    pending = []
    for wave_i, wave in enumerate(waves(agents, deps)):
        for aid in wave:
            if aid != coord:
                pending.append((aid, wave_i))
    while pending and len(order) < limit:
        rest, progressed = [], False
        for aid, wave_i in pending:
            parent_aid = tree.get(aid)
            # Only defer when the parent is ANOTHER TEAM MEMBER that still needs
            # its own subjob id. The coordinator never gets one (it owns the
            # job), so its direct reports hang off the JOB id (J8.1, J8.2).
            if (parent_aid and parent_aid in agents and parent_aid != coord
                    and parent_aid not in aid_to_sub):
                rest.append((aid, wave_i))
                continue
            host = aid_to_sub.get(parent_aid) if parent_aid else parent_sub
            root = host or jid
            counters[root] = counters.get(root, 0) + 1
            sub_id = subjob_id(jid, counters[root], host)
            aid_to_sub[aid] = sub_id
            order.append((aid, sub_id))
            progressed = True
            if len(order) >= limit:
                break
        if not progressed:
            # A cycle in the org link (malformed registry): mint the rest flat.
            for aid, wave_i in rest:
                counters[jid] = counters.get(jid, 0) + 1
                sub_id = subjob_id(jid, counters[jid], parent_sub)
                aid_to_sub[aid] = sub_id
                order.append((aid, sub_id))
            break
        pending = rest
    # Pass 2: a subjob depends on the subjobs of the agents it waits on.
    out = {}
    for aid, sub_id in order:
        sdeps = [aid_to_sub[a] for a in (deps.get(aid) or []) if a in aid_to_sub]
        out[sub_id] = {
            "id": sub_id, "parent": jid,
            "parent_sub": aid_to_sub.get(tree.get(aid)) or parent_sub,
            "agent": aid,
            "deps": sdeps,
            "assignment": JobRegistry._assignment_for(plan, aid) if plan else "",
            "status": "pending", "started": None, "ended": None,
            "result": "", "error": "",
        }
    return out


def subjob_num(sub_id):
    """JAG-326: the numeric index of a subjob id, for NATURAL order.

    Subjobs are JN.1, JN.2, ... JN.10. Sorting the ids as STRINGS puts JN.10 before
    JN.2 (and JN.10 before JN.2 everywhere a list sorts them), so a job with 10+
    subjobs shows in the wrong order. Sort by this index instead.
    """
    try:
        return int(str(sub_id).rsplit(".", 1)[-1])
    except (TypeError, ValueError):
        return 0


def subjob_path(sub_id):
    """1ff7d486083f: the numeric PATH of a subjob id — J8.1.2 -> (1, 2), J8 -> ().

    This is the one ordering key for any depth: sorting by the tuple keeps a
    child IMMEDIATELY after its parent (J8.1, J8.1.1, J8.1.2, J8.2) instead of
    interleaving it with its uncles the way `subjob_num` (trailing number only)
    did once nesting exists.
    """
    parts = str(sub_id or "").split(".")[1:]
    out = []
    for p in parts:
        try:
            out.append(int(p))
        except (TypeError, ValueError):
            return tuple(out) or (0,)
    return tuple(out) or (0,)


def subjob_depth(sub_id):
    """1ff7d486083f: the org LEVEL of a subjob id (J8 -> 0, J8.1 -> 1, J8.1.2 -> 2)."""
    return max(0, str(sub_id or "").count("."))


def subjob_children(subs, sub_id):
    """1ff7d486083f: the DIRECT children of a subjob id, in NATURAL path order."""
    pref = str(sub_id or "") + "."
    kids = [k for k in (subs or {}) if str(k).startswith(pref)
            and "." not in str(k)[len(pref):]]
    return sorted(kids, key=subjob_path)


def latest_plan_nodes(nodes):
    """JAG-327: the nodes of the HIGHEST plan number present (all when none is set).

    A re-run of a job reuses the SAME subjob ids (J6.1 is J6.1 again) but in a NEW
    plan; taking the latest plan a subjob appeared in scopes it to ITS run, without
    losing the mapping when a LATER, unrelated plan opens on the same session.
    """
    nodes = nodes or []
    if not nodes:
        return []
    top = max(n.get("plan", 1) for n in nodes)
    return [n for n in nodes if n.get("plan", 1) == top]


_AFTER_RE = re.compile(r"\(\s*after\s+([^)]*)\)", re.I)
_AGENT_RE = re.compile(r"\bA\d+\b")


def parse_plan_deps(plan):
    """JAG-330: the dependency DAG a coordinator DECLARED inside its plan.

    Paperclip-style: the master not only decomposes the aim, it states WHAT MUST
    HAPPEN IN ORDER. A bullet may end with ``(after AX, AY)``; we read those into
    ``{agent: [deps]}`` so the runner can ENFORCE the order — a dependent subjob does
    not start until the ones it waits on are done — instead of running every worker
    in parallel (the SEVERE case where coder 2 never waited for coder 1).
    """
    out = {}
    for line in str(plan or "").splitlines():
        s = line.strip()
        if not s:
            continue
        m = _AFTER_RE.search(s)
        if not m:
            continue
        own = _AGENT_RE.findall(s[:m.start()])
        if not own:
            continue
        deps = [d for d in _AGENT_RE.findall(m.group(1)) if d != own[0]]
        if deps:
            cur = out.setdefault(own[0], [])
            for d in deps:
                if d not in cur:
                    cur.append(d)
    return out


def merge_deps(job_deps, declared):
    """JAG-330: the user's job deps UNION the deps the coordinator declared."""
    out = {k: list(v) for k, v in (job_deps or {}).items()}
    for aid, ds in (declared or {}).items():
        cur = out.setdefault(aid, [])
        for d in ds:
            if d not in cur:
                cur.append(d)
    return out


def normalize_deps(deps, agents):
    """The canonical `{agent: [agents]}` map from EITHER documented shape.

    2026-11-22 (operator, live J53): `job.create`'s published schema declares
    `deps` as an ARRAY, while the store and the runner read a MAP. The array was
    swallowed by `isinstance(deps, dict)`: the job was created with `deps: {}`
    and the worker ordering silently vanished. Both shapes are accepted now, and
    the map form is unchanged.

    Array items: ``{"agent": "A61", "depends_on": "A60"}`` (a string or a list;
    ``deps`` / ``after`` are accepted as aliases). Only members of `agents`
    survive, on both ends — the same filter the map form always applied.
    """
    agents = set(agents or [])
    out = {}

    def _add(aid, vals, any_key=False):
        aid = str(aid or "").strip()
        if not aid or (not any_key and aid not in agents):
            return
        if isinstance(vals, str):
            vals = [vals]
        clean = []
        for v in (vals or []):
            v = str(v or "").strip()
            if v in agents and v not in clean:
                clean.append(v)
        if clean or any_key:      # the MAP form keeps a key with no valid value
            cur = out.setdefault(aid, [])
            for v in clean:
                if v not in cur:
                    cur.append(v)

    if isinstance(deps, dict):
        # The MAP form keeps its keys untouched (historical behaviour); only the
        # values are filtered to the job's members.
        for k, v in deps.items():
            _add(k, v, any_key=True)
        return out
    if isinstance(deps, list):
        for it in deps:
            if isinstance(it, dict):
                _add(it.get("agent") or it.get("id"),
                     it.get("depends_on", it.get("deps", it.get("after"))))
    return out


# 55e40a9f2961 (IS-1, Paperclip tracker parity): a job IS the durable issue, so it gains
# the one axis it was missing — free categorization. Kept SHORT and bounded so a
# runaway caller cannot bloat the store or a panel row.
_MAX_LABELS = 12
_MAX_LABEL_LEN = 24


def _clean_labels(labels):
    """Canonical label list: trimmed, deduped case-insensitively, bounded.

    A bare string is one label; junk degrades to [] (never raises — a tag is a
    sort hint, never worth a failed write).
    """
    if isinstance(labels, str):
        labels = [labels]
    out, seen = [], set()
    for raw in (labels or []):
        s = str(raw or "").strip()[:_MAX_LABEL_LEN]
        if not s:
            continue
        k = s.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
        if len(out) >= _MAX_LABELS:
            break
    return out


def _clean_priority(p):
    """Paperclip's fixed 0–4 scale (0 = none, 1 = urgent, 4 = low), clamped."""
    try:
        return max(0, min(int(p), 4))
    except (TypeError, ValueError):
        return 0


# e5e95e78dede (IS-3, Paperclip tracker parity): a job IS the durable issue, so it also
# carries the DISCUSSION — the back-and-forth about the work, recorded ON the
# work instead of dying with a session. Free text, bounded: a runaway caller
# cannot bloat the store, and the read model stays small.
_MAX_COMMENTS = 100
_MAX_COMMENT_LEN = 2000
_MAX_AUTHOR_LEN = 48


def _clean_comment(text):
    """Canonical comment body: trimmed and truncated; empty degrades to "".

    A comment is human prose, never worth a failed write — junk becomes "" which
    the caller refuses explicitly (an empty comment is nothing to record).
    """
    return str(text or "").strip()[:_MAX_COMMENT_LEN]


_STATUS_RE = re.compile(r"^[ \t]*STATUS[ \t]*:[ \t]*(DONE|OK|COMPLETE|BLOCKED|FAILED)\b[:\-]?[ \t]*(.*)$",
                        re.I | re.M)


def parse_status(reply):
    """JAG-337: the terminal STATUS a worker declares (Paperclip-style).

    Returns (status, reason); status is "DONE"/"BLOCKED"/"FAILED" or None when the
    worker declared none. Workers are asked to end with `STATUS: DONE` (or
    `STATUS: BLOCKED: <why>`); a missing status is treated by the CALLER as DONE only
    when the worker left no open steps.

    2026-11-14 (bug hunt): the LAST declaration wins, because the contract is
    "END with it". `search` took the FIRST one, so a reply that rehearsed the
    format before reporting the real outcome was recorded with the rehearsal — a
    reply ending `STATUS: BLOCKED: migration error 1064` came back `DONE`, and a
    subjob marked DONE is handed to the synthesis as delivered work.
    """
    m = None
    for cand in _STATUS_RE.finditer(str(reply or "")):
        m = cand
    if m is None:
        return None, ""
    word = m.group(1).upper()
    if word in ("DONE", "OK", "COMPLETE"):
        status = "DONE"
    elif word == "FAILED":
        status = "FAILED"
    else:
        status = "BLOCKED"
    return status, m.group(2).strip()[:300]


def open_steps(sid):
    """JAG-337: labels of the OPEN steps in a session's CURRENT plan."""
    try:
        from longrun.plan import taskgraph as tg
        g = tg.load(sid) or {}
        return [n.get("label") or n.get("id") for n in tg.plan_nodes(g)
                if n.get("status") in tg.OPEN_STATUSES]
    except Exception:  # noqa: BLE001
        return []


def job_retries():
    """JAG-337: extra attempts per subjob (`limits.job_retries`, default 1)."""
    return ctx_limits.limit("job_retries")


def readable_text(text):
    """A brief / result as the OPERATOR can read it (2026-11-08).

    A job's free-text fields are written by a model, and a model can answer with
    its NATIVE tool-call markup instead of prose (measured on J30: the same 2.8 KB
    `<｜｜DSML｜｜ parameter …>` envelope was stored as ALL THREE subjobs'
    assignment). That markup is a call the harness already executed, never a
    brief.

    The PROSE is usually still there, inside the call's `content` argument (the
    coordinator's per-agent brief, A88's report): it is RECOVERED and shown, since
    that is what the person who wrote the call meant to say. Only a call with no
    written payload (a shell command, a read) is labelled as such.
    """
    from longrun.util.textkit import is_tool_markup, markup_text
    if not is_tool_markup(text):
        return text
    return markup_text(text) or "(a raw tool call was recorded here — no written text)"


def aim_of(job):
    """The delegation BRIEF (an AIM) of a job — the `aim` field, or the legacy `goal`.

    2026-11-28 (operator): the job/routine brief is an AIM; the durable, verified
    per-session objective is the GOAL (`plan/goal.py`). The stored field is `aim`;
    records written before the rename carry `goal`, so every reader goes through
    here — one place, so the two can never disagree.
    """
    if not isinstance(job, dict):
        return ""
    return str(job.get("aim") or job.get("goal") or "").strip()


#: A trailing SERIAL/counter a loop mutates to defeat a duplicate check
#: (`dummy-…-23`, `…_24`, `… #25`), and the GLUED form (`dummy8`, `aim7`). Both are
#: stripped from an aim before the create-dedup compare, so varying only the number
#: cannot mint a second job out of the same intent (measured 2026-12-26: a cleaning
#: turn DECLARED "deleting dummy jobs" yet issued `create` with aims `…-23/24/25`,
#: each a NEW job — the exact compare let every mutation through). A trailing
#: SPACE-separated number is deliberately kept: it is an ordinal in prose
#: ("phase 1"/"phase 2"), a genuine distinct brief, not a loop counter.
_AIM_SERIAL_SEP_RE = re.compile(r"[-_.:#]+\d+$")
_AIM_SERIAL_GLUE_RE = re.compile(r"([a-z])\d+$")


def _normalize_aim(aim):
    """`aim` reduced to its INTENT: case/space-folded, trailing serials stripped.

    The base text is preserved (only a counter goes), so two briefs that differ in
    more than a trailing serial never collapse; the dedup in `create` still requires
    the SAME coordinator and worker set, and only an undispatched ("created", no
    runs) job, so a real dispatch is never shadowed.
    """
    s = " ".join(str(aim or "").lower().split())
    while True:
        n = _AIM_SERIAL_SEP_RE.sub("", s).strip()
        n = _AIM_SERIAL_GLUE_RE.sub(r"\1", n)
        if n == s:
            return s
        s = n


def readable_job(job):
    """A COPY of `job` whose briefs and results are readable — the store is untouched.

    The registry's in-memory job dicts are handed out by `list()` / `detail()`, so
    sanitising in place would rewrite the DATA (the runner reads the same objects).
    Every surface that PRINTS a job — the Jobs panel, the constellation popover,
    the chat's job detail — reads it through here.
    """
    if not isinstance(job, dict):
        return job
    out = dict(job)
    # 2026-11-28: the read model speaks `aim` (the delegation brief). A legacy
    # `goal` key on an old record is projected ONTO `aim` and dropped, never
    # exposed — one name for one fact in every response.
    out["aim"] = aim_of(job)
    out.pop("goal", None)
    # 2026-11-20: every read model says WHICH kind of work this is. Team jobs
    # (J<n>, data/jobs.json) and in-chat Session Jobs (SJ<n>, session_jobs.py)
    # are different objects; a consumer must never infer the kind from a
    # container it happens to be listed in.
    out["kind"] = "team"
    # 55e40a9f2961 (IS-1): every read model exposes the issue's categorization, so a
    # pre-55e40a9f2961 record (no such keys) reads back uniformly as `[], 0`.
    out.setdefault("labels", [])
    out.setdefault("priority", 0)
    # e5e95e78dede (IS-3): the issue's discussion thread. A pre-e5e95e78dede record has none and
    # reads back as `comments: []`; the list is COPIED, never aliased, so this read
    # view can never rewrite the store the runner holds.
    out["comments"] = [dict(c) for c in (job.get("comments") or [])
                       if isinstance(c, dict)]
    runs = job.get("runs")
    if isinstance(runs, dict):
        out["runs"] = {k: (dict(v, result=readable_text(v.get("result")))
                           if isinstance(v, dict) else v)
                       for k, v in runs.items()}
    subs = job.get("subjobs")
    if isinstance(subs, dict):
        out["subjobs"] = {k: (dict(v, assignment=readable_text(v.get("assignment")),
                                   result=readable_text(v.get("result")))
                              if isinstance(v, dict) else v)
                          for k, v in subs.items()}
    return out


def render_delegated_result(result):
    """Render a delegated job's STRUCTURED results for the calling agent (A4).

    `_notify` rides the typed handoff's payload with `_results_payload(job)`, so
    a delegated agent's OUTPUT reaches the caller as a structured result, never
    only as the bounded prose digest (operator symptom, J161.1: the caller had
    to open the job thread to read what its worker produced). Bounded by
    `context.tool_obs_limit` — the same cap a tool observation obeys — so a huge
    worker result cannot devastate the caller's context; the full text still
    lives in the job record the notice already names.

    ONE renderer: both the chat loop (`agent._drain_inbound`) and the run loop
    (`api_v02._drain_run_inbox`) call this, so a handoff renders identically.
    """
    import json as _json
    try:
        from longrun.model import context_limits as _ctx
        _limit = int(_ctx.get("tool_obs_limit") or 16000)
    except Exception:  # noqa: BLE001 — a bound is best-effort, never fatal
        _limit = 16000
    try:
        _txt = _json.dumps(result, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001 — a non-serialisable payload still renders
        _txt = str(result)
    if _limit > 0 and len(_txt) > _limit:
        _txt = (_txt[:_limit] + "\n…[delegated result truncated at %d chars — "
                "the full text is in the job record]" % _limit)
    return "\n\n[delegated result]\n" + _txt


class JobRegistry:
    """Create, inspect and run jobs (JN)."""

    def list(self):
        with _LOCK:
            d = _load()
        jobs = sorted(d["jobs"].values(), key=lambda j: j.get("n", 0), reverse=True)
        for j in jobs:                          # JAG-292: uniform contract for old jobs
            j.setdefault("blocked_by", [])
        # 2026-11-08: what every UI prints is `readable_job`, so a brief recorded
        # as raw tool markup (legacy rows) never reaches the operator verbatim.
        jobs = [readable_job(live_overlay(j)) for j in jobs]
        out = {"kind": "team", "jobs": jobs, "seq": d["seq"], "count": len(jobs)}
        try:
            from longrun.core import matrix as _mtx
            _mtx.call_hook("orchestrate", "on_job_change", out, "list", default=None)
        except Exception:  # noqa: BLE001
            pass
        return out

    def get(self, jid):
        with _LOCK:
            return _load()["jobs"].get(_norm_jid(jid))

    def read(self, jid):
        """The READ door for one job: `get` plus the LIVE-session overlay.

        Register 20261230-1851: every SURFACE (`job.get` through `detail`, `job.wait`,
        `job.list`, `delegate.status`) must read a failed attempt whose session is
        still live as `resuming` — while the WRITER path (`_one_impl`, `_run`) keeps
        reading the raw record through `get`, so the job's own verdict is never
        computed on the overlay (a live worker must not let a job close `done`).
        """
        job = self.get(jid)
        return live_overlay(job) if job is not None else None

    def delete(self, jid):
        """Remove a job from the store. Refused while it is running.

        JAG-314: scrub the id from every OTHER job's ``blocked_by`` too, else a
        dependent job is wedged forever pointing at a job that no longer exists
        (dispatch says "blocked by <gone>", wake() neither releases nor fails it).
        """
        jid = str(jid or "")
        if not jid.strip():
            return {"ok": False, "error": "job id required"}
        jid = _norm_jid(jid)
        with _LOCK:
            d = _load()
            job = d["jobs"].get(jid)
            if not job:
                return {"ok": False, "error": "job not found"}
            if job.get("status") == "running":
                return {"ok": False, "error": "job is running"}
            d["jobs"].pop(jid, None)
            dependents = self._scrub_blocker(d, jid)
            retract_seq(d, "jobs")
            _save(d)
        return {"ok": True, "deleted": jid, "unblocked": dependents}

    @staticmethod
    def _scrub_blocker(d, jid):
        """Drop a deleted job id from every other job's blocked_by (in place)."""
        unblocked = []
        for other in d["jobs"].values():
            bb = other.get("blocked_by") or []
            if jid in bb:
                other["blocked_by"] = [x for x in bb if x != jid]
                if not other["blocked_by"] and other.get("status") == "blocked":
                    other["status"] = "created"
                unblocked.append(other["id"])
        return unblocked

    def scrub_agent(self, aid):
        """JAG-314: an agent was released/deleted — drop it from every job.

        Removes the agent id from each job's ``agents`` list and re-points (or
        clears) ``coordinator`` so a dispatch does not silently skip a member.
        The coordinator is re-pointed even when it is NOT one of the workers:
        a coordinator-only job (`agents: []`) otherwise keeps a dangling
        coordinator no dispatch can satisfy (refcheck
        `dangling-job-coordinator`, 2026-12-30).
        """
        aid = str(aid or "")
        with _LOCK:
            d = _load()
            changed = []
            for j in d["jobs"].values():
                if not aid:
                    continue
                hit = False
                if aid in (j.get("agents") or []):
                    j["agents"] = [x for x in j["agents"] if x != aid]
                    hit = True
                if (j.get("coordinator") or "") == aid:
                    j["coordinator"] = (j["agents"][0] if j.get("agents") else None)
                    hit = True
                if hit:
                    changed.append(j["id"])
            if changed:
                _save(d)
            return changed

    def create(self, aim, coordinator=None, agents=None, deps=None, mode="coordinator",
               blocked_by=None, assigned_by=None, labels=None, priority=0):
        # 2026-11-28 (operator): the job's brief is an AIM, not the durable GOAL.
        aim = (aim or "").strip()
        agents = [a for a in (agents or []) if a]
        if not aim:
            return {"ok": False, "error": "aim required"}
        if not agents:
            return {"ok": False, "error": "at least one agent required"}
        clean_deps = normalize_deps(deps, agents)
        coord = str(coordinator or (agents[0] if agents[:1] else "")).strip() if (coordinator or agents[:1]) else ""
        if str(mode or "coordinator") == "run" and coord:
            bad_vals = sorted({k for k, v in (clean_deps or {}).items()
                               if coord in (v or [])})
            bad_key = bool((clean_deps or {}).get(coord))
            if bad_vals or bad_key:
                where = ("deps of %s" % ", ".join(bad_vals)) if bad_vals else ""
                if bad_key:
                    where = ((where + " + ") if where else "") + "deps for %s itself" % coord
                return {"ok": False, "error":
                        "mode=run: coordinator %s owns the job and gets no subjob — "
                        "%s can never run. Use a worker as the dep source "
                        "(fan: source with no deps in wave 1, dependents in wave 2), "
                        "or switch to mode=coordinator." % (coord, where)}
        with _LOCK:
            d = _load()
            # 2026-12-22 (session 76c7c41238a9, ASKME): dedup. A degraded
            # turn re-issued the same create and filled the board with
            # J20-J30 — identical aim + coordinator + workers, all still
            # "created", never dispatched, zero cost. An identical job that
            # is still sitting undispatched IS that job. A job that has run
            # (runs non-empty) or moved on (done/failed/…) never blocks a
            # fresh identical create — re-running the same brief later is
            # legitimate.
            #
            # 2026-12-26 (operator, addendum 3): the compare uses a NORMALISED
            # aim (trailing serial/counter stripped, `_normalize_aim`), so a
            # loop that mutates its aim only by a number (`…-23/24/25`) can no
            # longer slip past, and a duplicate returns an IDEMPOTENT SUCCESS
            # naming the existing job — the same "already there is the goal
            # state" shape `team.delete` uses — NEVER an error, because an
            # error note instructs the model to "fix the arguments and call
            # the tool again", and THAT is what fabricated the evasion.
            _want_coord = coordinator or agents[0]
            _want_aim = _normalize_aim(aim)
            for _ex in d["jobs"].values():
                if (_ex.get("status") == "created"
                        and not _ex.get("runs")
                        and _normalize_aim(aim_of(_ex)) == _want_aim
                        and (_ex.get("coordinator") or "") == (_want_coord or "")
                        and sorted(_ex.get("agents") or []) == sorted(agents)):
                    return {"ok": True,
                            "job": readable_job(_ex),
                            "already_exists": True,
                            "existing": _ex["id"],
                            "note": "an identical job %s (same intent, "
                                    "coordinator and workers) is already created "
                                    "and never dispatched — REUSING it: run it "
                                    "with job.dispatch {job:%r} or remove it with "
                                    "job.delete {job:%r}. Do NOT create another."
                                    % (_ex["id"], _ex["id"], _ex["id"])}
            # 2026-12-27 (operator): the id is the LOWEST free number, not
            # `seq + 1` — a deleted job gives its number back, same rule as
            # agents/routines/teams (`fswrite.free_number`). A monotonic counter
            # left 121 holes in the live store (seq 170, 49 jobs) nobody reused.
            d["seq"] = free_number(d, "jobs")
            jid = "J%d" % d["seq"]
            # clean_deps computed pre-lock (J200 guard); reuse here.
            # JAG-292: inter-job dependencies. A job may declare `blocked_by` — a
            # set of OTHER jobs (paperclip issue_blockers / ruflo Task.resolveExecutionOrder).
            # It stays "blocked" until every blocker is done, then wake() releases it.
            blockers = self._clean_blockers(d, jid, blocked_by)
            unresolved = [b for b in blockers
                          if (d["jobs"].get(b) or {}).get("status") != "done"]
            job = {"id": jid, "n": d["seq"], "aim": aim, "mode": mode,
                   "coordinator": coordinator or agents[0], "agents": agents,
                   "deps": clean_deps, "blocked_by": blockers,
                   # 55e40a9f2961 (IS-1): the issue's categorization — free tags + a
                   # Paperclip 0–4 priority. Additive; an old record reads back
                   # `labels: [], priority: 0` (readable_job defaults).
                   "labels": _clean_labels(labels), "priority": _clean_priority(priority),
                   # 2026-11-08: WHO assigned the job. When it ends, this agent is
                   # told (the same rule an agent message uses: queued if busy, a
                   # turn if idle) — `assigned_to` is `agents`, `assigned_by` is
                   # this field. Empty = an operator/REST job, nothing to tell.
                   "assigned_by": str(assigned_by or ""),
                   "status": "blocked" if unresolved else "created",
                   "created": round(time.time(), 3), "runs": {}}
            d["jobs"][jid] = job
            _save(d)
        # 2026-11-20: the write response is a READ model too — it must say which
        # kind it is (`J<n>`, team job), like list/detail. Additive field only.
        # RI-1b: name any worker/coordinator that does not resolve to a live agent,
        # so the drift is visible at write time (the create itself is never blocked).
        try:
            from longrun.agent import agents as agents_mod
            unresolved = agents_mod.missing_refs(list(agents) + ([coordinator] if coordinator else []))
        except Exception:  # noqa: BLE001 — the reference report must never block a create
            unresolved = []
        return {"ok": True, "job": readable_job(job), "unresolved": unresolved}

    def update(self, jid, aim=None, coordinator=None, agents=None, deps=None,
               mode=None, blocked_by=None, labels=None, priority=None):
        """7e93c909ae9f: edit a job IN PLACE — the architect's `job.update` door.

        Only the fields you pass are touched. A RUNNING job cannot be edited (its
        workers are executing the old plan) — abort it first. Re-deriving `blocked_by`
        keeps the dependency graph honest: a blocker that does not exist is dropped
        (same rule as create), so an edit cannot invent a cycle or a dead edge.

        55e40a9f2961: `labels` / `priority` are the issue's categorization — editable
        (Paperclip workflow states keep their metadata until changed).
        """
        jid = str(jid or "").strip()
        with _LOCK:
            d = _load()
            job = d["jobs"].get(jid)
            if not job:
                return {"ok": False, "error": "job not found: %s" % jid}
            if job.get("status") == "running":
                return {"ok": False, "error": "job %s is running — abort it first" % jid}
            if aim is not None:
                g = str(aim).strip()
                if not g:
                    return {"ok": False, "error": "aim cannot be empty"}
                job["aim"] = g
                job.pop("goal", None)   # one name for one fact: migrate the old key
            if agents is not None:
                al = [a for a in (agents or []) if a]
                if not al:
                    return {"ok": False, "error": "at least one agent required"}
                job["agents"] = al
                job["deps"] = {k: [x for x in (v or []) if x in al]
                               for k, v in (job.get("deps") or {}).items()}
                if job.get("coordinator") not in al:
                    job["coordinator"] = al[0]
            if coordinator is not None:
                job["coordinator"] = (str(coordinator or "").strip()
                                      or (job.get("agents") or [None])[0])
            if mode is not None:
                job["mode"] = str(mode or "coordinator")
            if isinstance(deps, (dict, list)):
                al = job.get("agents") or []
                job["deps"] = normalize_deps(deps, al)
            if blocked_by is not None:
                job["blocked_by"] = self._clean_blockers(d, jid, blocked_by)
                done, _failed = self._blockers_state(job, d)
                if not done:
                    job["status"] = "blocked"
                elif job.get("status") == "blocked":
                    job["status"] = "created"
            if labels is not None:
                job["labels"] = _clean_labels(labels)
            if priority is not None:
                job["priority"] = _clean_priority(priority)
            # J200 guard (same as create): in mode=run the coordinator owns the
            # job and gets no subjob, so a dep naming it can never run — refuse
            # the edit instead of dropping it silently in plan_subjobs.
            if str(job.get("mode") or "coordinator") == "run":
                _c = str(job.get("coordinator") or "").strip()
                _dd = job.get("deps") or {}
                _bad = sorted({k for k, v in _dd.items() if _c and _c in (v or [])})
                if (_bad or (_c and bool(_dd.get(_c)))):
                    return {"ok": False, "error":
                            "mode=run: coordinator %s owns the job and gets no subjob — "
                            "deps naming it can never run. Use a worker as the dep source, "
                            "or switch to mode=coordinator." % (_c or "?")}
            _save(d)
        try:
            from longrun.agent import agents as agents_mod
            unresolved = agents_mod.missing_refs(
                list(job.get("agents") or []) + ([job.get("coordinator")] if job.get("coordinator") else []))
        except Exception:  # noqa: BLE001 — the reference report must never block an edit
            unresolved = []
        return {"ok": True, "job": readable_job(job), "unresolved": unresolved}

    def add_comment(self, jid, author=None, text=None):
        """e5e95e78dede (IS-3): append a comment to a job's discussion thread.

        The job record IS the thread — there is no parallel comment store (one
        truth). Append-only: a comment is never edited or deleted here. `author`
        defaults to "operator" (a REST/CLI caller); an agent's tool passes its
        own id. Bounded by `_MAX_COMMENTS` (oldest dropped) and `_MAX_COMMENT_LEN`
        so no caller can bloat the store.
        """
        jid = _norm_jid(jid)
        body = _clean_comment(text)
        if not body:
            return {"ok": False, "error": "comment text required"}
        with _LOCK:
            d = _load()
            job = d["jobs"].get(jid)
            if not job:
                return {"ok": False, "error": "job not found: %s" % jid}
            who = str(author or "").strip()[:_MAX_AUTHOR_LEN] or "operator"
            comment = {"id": "c" + uuid.uuid4().hex[:8], "author": who,
                       "text": body, "ts": round(time.time(), 3)}
            comments = job.get("comments")
            if not isinstance(comments, list):
                comments = []
            comments.append(comment)
            if len(comments) > _MAX_COMMENTS:
                del comments[:len(comments) - _MAX_COMMENTS]
            job["comments"] = comments
            _save(d)
        return {"ok": True, "comment": comment, "job": readable_job(job)}

    @staticmethod
    def _clean_blockers(d, jid, blocked_by):
        """Keep only real, distinct blocker ids (never the job itself)."""
        out = []
        for ref in blocked_by or []:
            ref = str(ref or "").strip()
            if ref and ref != jid and ref in d["jobs"] and ref not in out:
                out.append(ref)
        return out

    @staticmethod
    def _blockers_state(job, d):
        """(all_done, failed) for a job's blocked_by set, read from a loaded store.

        JAG-348: a blocker in ANY terminal state other than `done` (`partial` or
        `error`) is a FAILED dependency. Before, only `error` counted, so a
        dependent of a job that ended `partial` — a NORMAL outcome (one worker
        failed) — was neither released nor failed: it stayed `blocked` FOREVER
        (open loop). Terminal-and-not-done must fail the dependent loudly.
        A blocker that no longer EXISTS is satisfied (JAG-314), never a wedge.
        JAG-533/SJ: the evaluation itself is the shared ``util.dag`` helper.
        0529d55d15c4: a blocker carrying the boot sweep's ``interrupted by restart``
        marker is NOT failed work — it may be re-armed and complete. Such a
        blocker keeps the dependent `blocked` (never a false "dependency
        failed"); only a blocker that genuinely ended `error` fails it.
        """
        jobs = d.get("jobs") or {}
        blocked_by = job.get("blocked_by") or []
        interrupted = [b for b in blocked_by
                       if str((jobs.get(b) or {}).get("error") or "")
                       == INTERRUPTED_BY_RESTART]
        status = {k: (v or {}).get("status") for k, v in jobs.items()}
        all_done, failed = _dag_blockers_state(
            [b for b in blocked_by if b not in interrupted], status,
            missing_ok=True)
        if interrupted:
            all_done = False  # waiting on a blocker that may still finish
        return all_done, failed

    def _update(self, jid, fn):
        with _LOCK:
            d = _load()
            job = d["jobs"].get(jid)
            if not job:
                return None
            fn(job)
            _save(d)
            return job

    def dispatch(self, jid):
        job = self.get(jid)
        if not job:
            return {"ok": False, "error": "job not found"}
        if job.get("status") == "running":
            return {"ok": False, "error": "job already running"}
        # JAG-292: a job whose blockers are not all done may not start (can_dispatch).
        if job.get("blocked_by"):
            with _LOCK:
                d = _load()
                done, _failed = self._blockers_state(d["jobs"].get(jid) or job, d)
            if not done:
                wait = ", ".join(b for b in job["blocked_by"]
                                 if (self.get(b) or {}).get("status") != "done")
                return {"ok": False, "error": "job blocked by %s" % wait}
        # JAG-322: a job left with NO agents (its members were scrubbed when they
        # were deleted) has literally no one to run — refuse with a reason instead
        # of starting a worker that walks an empty roster and marks the job `done`
        # (started == ended, no work). A job that still LISTS agents whose records
        # are gone is caught by `_run` (-> status error).
        if not (job.get("agents") or []):
            return {"ok": False,
                    "error": "no agents available for this job — its agent(s) were "
                             "deleted; re-assign the job before running it"}
        # c958a600db99: this check and the write below used to be separate store calls, so
        # two blockers finishing at the same instant (or two dispatch requests)
        # both saw a free job, both wrote `running`, and TWO runners started —
        # every worker ran twice with the same subjob ids. One `_LOCK` now covers
        # the test and the write, so a loser is told instead of duplicating work.
        with _LOCK:
            d = _load()
            fresh = d["jobs"].get(jid)
            if not fresh:
                return {"ok": False, "error": "job not found"}
            if fresh.get("status") == "running":
                return {"ok": False, "error": "job already running"}
            fresh.update({"status": "running", "started": round(time.time(), 3),
                          "error": "", "ended": None})
            _save(d)
        threading.Thread(target=self._run, args=(jid,), name="job-" + str(jid), daemon=True).start()
        return {"ok": True, "kind": "team", "job": jid, "status": "running"}

    def _release(self, jid):
        """Atomically flip a `blocked` job to `created`; False when beaten to it.

        c958a600db99: two sweeps that read the same `blocked` snapshot must not both
        release (and dispatch) the same dependent.
        """
        with _LOCK:
            d = _load()
            job = d["jobs"].get(jid)
            if not job or job.get("status") != "blocked":
                return False
            job.update({"status": "created", "error": ""})
            _save(d)
            return True

    def _live_sessions(self, job):
        """{agent id -> session id} for the job's LIVE agents — its members AND its
        coordinator.

        JAG-322: the roster is read fresh every time — an agent may have been
        released since the job was created (JAG-314 scrubs it from `agents`, but an
        explicitly-created job may still list a gone agent's id).

        2026-12-06 (live J1): the COORDINATOR is added even when the caller's
        explicit `agents` list omits it. A job may legitimately name a coordinator
        that is not a worker (`jobs new --agents A3,A4 --coordinator A2`), and that
        coordinator STILL plans and synthesises. Reading the roster from `agents`
        alone made `_run` fall through `if coord not in sessions: coord = next(...)`
        and SILENTLY PROMOTE THE FIRST WORKER to coordinator: the worker received
        the "You are the COORDINATOR" brief, was then excluded from the subjobs
        (a real worker never got its assignment), and the named lead ran ZERO
        turns. Only a coordinator that is truly GONE (no live session) is left
        out, so `_run` can still fall back deliberately (JAG-322).
        """
        from longrun.agent import agents as agents_mod
        try:
            roster = {a["id"]: a for a in agents_mod.REGISTRY.list()["agents"]}
        except Exception:  # noqa: BLE001
            return {}
        out = {}
        for aid in (job.get("agents") or []):
            sid = (roster.get(aid) or {}).get("session")
            if sid:
                out[aid] = sid
        coord = job.get("coordinator")
        if coord and coord not in out:
            csid = (roster.get(coord) or {}).get("session")
            if csid:
                out[coord] = csid
        return out

    def subjob_todos(self, jid):
        """{subjob id -> [todo node ids]} for a job (JAG-324).

        A subjob embraces the subset of its agent's todos tagged with that subjob
        id while the subjob ran. Read-only view: the todo store is the source of
        truth (each node carries `jid` + `subjob`); this just pivots it.
        """
        job = self.get(jid) or {}
        subs = job.get("subjobs") or {}
        out = {sid: [] for sid in subs}
        try:
            from longrun.agent import agents as agents_mod
            from longrun.plan import taskgraph as tg
            roster = {a["id"]: a for a in agents_mod.REGISTRY.list()["agents"]}
            for sid, s in subs.items():
                asid = (roster.get(s.get("agent")) or {}).get("session")
                if not asid:
                    continue
                g = tg.load(asid) or {}
                # JAG-327: scope to the LATEST plan this subjob appeared in, so a
                # re-run's subjob embraces only ITS run's todos, not the previous one's.
                mine = latest_plan_nodes([n for n in (g.get("nodes") or [])
                                          if n.get("subjob") == sid])
                out[sid] = [n.get("id") for n in mine]
        except Exception:  # noqa: BLE001 — a read-only view must never raise
            pass
        return out

    def _subjob_writes(self, job):
        """{subjob_id: {"agent": AX, "paths": [str, ...]}} for ONE job.

        The task graph is the source of truth: each step node carries the `paths`
        its mutating tool calls touched (`agent._note_mutation` →
        `taskgraph.note_mutation`). ONE resolver feeds BOTH the write-conflict
        report (`write_overlaps`) and the work-product list (`products`), so the
        two views of "what this job wrote" can never disagree.

        Only the LATEST plan a subjob appeared in is read (a re-run reuses the
        subjob id — `latest_plan_nodes`). Read-only; never raises (a missing graph
        or roster yields an empty map). A subjob that touched no path is omitted.
        """
        out = {}
        subs = (job or {}).get("subjobs") or {}
        try:
            from longrun.agent import agents as agents_mod
            from longrun.plan import taskgraph as tg
            roster = {a["id"]: a for a in agents_mod.REGISTRY.list()["agents"]}
            cache = {}
            for sid, s in subs.items():
                asid = (roster.get(s.get("agent")) or {}).get("session")
                if not asid:
                    continue
                if asid not in cache:
                    cache[asid] = tg.load(asid) or {}
                g = cache[asid]
                mine = latest_plan_nodes([n for n in (g.get("nodes") or [])
                                          if n.get("subjob") == sid])
                paths = []
                for n in mine:
                    for p in (n.get("paths") or []):
                        p = str(p or "").strip()
                        if p and p not in paths:
                            paths.append(p)
                if paths:
                    out[str(sid)] = {"agent": str(s.get("agent") or sid),
                                     "paths": paths[:64]}
        except Exception:  # noqa: BLE001 — a read-only view must never raise
            pass
        return out

    def write_overlaps(self, jid, job=None, writes=None):
        """I-7: paths written by MORE THAN ONE agent of this job.

        Two teammates of one job run concurrently (different addresses are
        dispatched in parallel, `agent._dispatch_key`), so two sessions can write
        one file — the second write may rest on a stale read and one agent's work
        is lost while both report success. Built on `_subjob_writes` (the one
        resolver of a job's per-subjob paths); read-only, and it never raises.

        A path written twice by the SAME agent is not a conflict: that overwrite
        is sequential and the agent owns both writes.
        """
        job = job if isinstance(job, dict) else (self.get(jid) or {})
        if writes is None:
            writes = self._subjob_writes(job)
        owners = {}
        for sid, info in writes.items():
            who = info["agent"]
            for p in info["paths"]:
                seen = owners.setdefault(p, [])
                if who not in seen:
                    seen.append(who)
        return [{"path": p, "agents": sorted(a)}
                for p, a in sorted(owners.items()) if len(a) > 1]

    def products(self, jid, job=None, writes=None):
        """IS-4: the WORK PRODUCT of a job — the files its subjobs touched.

        Paperclip parity: an issue lists what the work PRODUCED, not only its
        status. Read from the SAME task-graph seam as `write_overlaps` (each
        subjob's latest plan nodes carry the `paths` its mutating tools touched),
        so a job's deliverable file is named on the issue itself. Read-only; never
        raises. A subjob that touched no path is omitted.
        """
        job = job if isinstance(job, dict) else (self.get(jid) or {})
        if writes is None:
            writes = self._subjob_writes(job)
        subs = job.get("subjobs") or {}
        rows = []
        for sid in sorted(writes, key=str):
            info = writes[sid]
            rows.append({"subjob": sid, "agent": info["agent"],
                         "status": (subs.get(sid) or {}).get("status"),
                         "files": info["paths"]})
        return rows

    def detail(self, jid):
        """A job enriched with its subjobs' todo membership (JAG-324).

        1ff7d486083f: every subjob also carries `depth` (its org level) and `children`
        (the subjobs nested directly under it), so the tree is readable at any
        depth without re-deriving it from the id string on the client.
        I-7: `conflicts` lists the paths more than one member agent wrote.
        IS-4: `products` lists, per subjob, the files its work touched — the
        issue's WORK PRODUCT. Both read the SAME `_subjob_writes` map, resolved
        ONCE here so the two views can never disagree and the graphs are loaded
        a single time.
        """
        job = self.get(jid)
        if not job:
            return None
        # live_overlay BEFORE the readable projection: a worker whose session is
        # still resolving must not read `failed` (register 20261230-1851).
        j = readable_job(live_overlay(job))
        todos = self.subjob_todos(jid)
        subs = job.get("subjobs") or {}
        j["subjobs"] = {sid: dict(s,
                                  assignment=readable_text(s.get("assignment")),
                                  result=readable_text(s.get("result")),
                                  todos=todos.get(sid, []),
                                  depth=subjob_depth(sid),
                                  children=subjob_children(subs, sid))
                        for sid, s in subs.items()}
        writes = self._subjob_writes(job)
        j["conflicts"] = self.write_overlaps(jid, job, writes=writes)
        j["products"] = self.products(jid, job, writes=writes)
        return j

    def reconcile(self):
        """Re-arm jobs left `running` by a previous process (a restart kills the
        in-process worker thread). Mirrors `reconcile_orphan_turns` for sessions.

        2026-11-08: the job's CHILDREN are closed with it. Before, the job ended
        `error` while `runs[<agent>].state` and `subjobs[<id>].status` stayed
        `running`/`retrying` forever — the panel showed a spinner on work nobody
        was doing and `subjob_todos` reported it as live.

        2026-12-16 (operator: *"in all cases the runs shall survive restarts"*):
        a job interrupted by a restart is NOT failed work. It is RE-ARMED — the
        same treatment a record that already carries this module's own
        `interrupted by restart` marker gets — and re-dispatched through the
        normal `dispatch` path. A job that ended for a REAL reason (terminal
        status, error is not that marker) is never touched, and a job this
        process already re-armed is skipped, so the sweep stays idempotent and
        can never start a second runner.
        """
        n, rearmed = 0, []
        with _LOCK:
            d = _load()
            # Drop ids that no longer exist in THIS store: another jobs file (a
            # data-dir reset, a rotated store, a test fixture) reuses J<n> ids,
            # and a stale entry would silently skip its re-arm.
            _REARMED.intersection_update(
                {str(j.get("id") or "") for j in d["jobs"].values()})
            for job in d["jobs"].values():
                jid = str(job.get("id") or "")
                status = str(job.get("status") or "")
                marked = str(job.get("error") or "") == INTERRUPTED_BY_RESTART
                if status != "running" and not (status == "error" and marked):
                    continue
                if jid and jid in _REARMED:
                    continue
                now = round(time.time(), 3)
                _done, _bad = self._blockers_state(job, d)
                # A job whose blockers still have to finish goes back to
                # `blocked`: it is NOT dispatchable, and `wake()` releases it the
                # moment its last blocker really ends.
                job["status"] = ("created" if (_done or not job.get("blocked_by"))
                                 else "blocked")
                job["error"] = ""
                job["ended"] = None
                job["resumed_after_restart"] = {"at": now,
                                                "reason": INTERRUPTED_BY_RESTART}
                revived = set()
                # A subjob whose child turn PARKED is a SUSPENSION, not a closure
                # (mandate 2027-01-01): the state stays `parked`, its receipt stays,
                # no new delivery is ever made — the parked turn is continued by
                # boot's `inflight.recover` and `_one_parked` concludes it ONCE.
                _sessions = self._live_sessions(job) or {}
                parked_agents = set()
                for _sub_id, sub in (job.get("subjobs") or {}).items():
                    if not isinstance(sub, dict):
                        continue
                    _aid = str(sub.get("agent") or "")
                    _st = str(sub.get("status") or "")
                    _sid_sub = _sessions.get(_aid) or ""
                    if _st == "parked" or (
                            _st in ("running", "retrying", "delivered", "pending")
                            and _turn_parked(_sid_sub)):
                        receipts.apply_transition(
                            sub, "parked",
                            "boot: parked child continues (no redelivery)")
                        parked_agents.add(_aid)
                for aid, run in (job.get("runs") or {}).items():
                    if not isinstance(run, dict):
                        continue
                    if str(aid) in parked_agents:
                        continue
                    state = str(run.get("state") or "")
                    if state == "running" or (
                            state == "failed"
                            and str(run.get("error") or "") == INTERRUPTED_BY_RESTART):
                        run.update({"state": "pending", "error": "", "ended": None,
                                    "started": now,
                                    "resumed_after_restart": now})
                        revived.add(str(aid))
                for _sub_id, sub in (job.get("subjobs") or {}).items():
                    if not isinstance(sub, dict):
                        continue
                    if str(sub.get("agent") or "") in parked_agents:
                        continue
                    st = str(sub.get("status") or "")
                    if st in ("running", "retrying") or (
                            st == "failed"
                            and str(sub.get("error") or "") == INTERRUPTED_BY_RESTART):
                        receipts.apply_transition(
                            sub, "delivered", "boot re-arm", error="", ended=None,
                            resumed_after_restart=now)
                        if sub.get("agent"):
                            revived.add(str(sub.get("agent")))
                # The re-dispatched job OWNS its workers' next turn: a stale
                # session checkpoint (or inflight cursor) for one of those
                # sessions would make boot's `inflight.recover()` resume the SAME
                # work a second time. One delivery per interruption, never two.
                # A PARKED child is the opposite: its checkpoint is kept so boot's
                # recovery continues the very turn that suspended.
                try:
                    from longrun.core import inflight as _inflight
                    from longrun.core import turnstate as _turnstate
                    for _aid in revived:
                        _sid = _sessions.get(_aid)
                        if _sid:
                            _inflight.end(_sid)
                            _turnstate.drop(_sid)
                except Exception:  # noqa: BLE001 — the drop is best-effort
                    pass
                if jid:
                    _REARMED.add(jid)
                if job.get("status") == "created":
                    rearmed.append(jid)
                n += 1
            if n:
                _save(d)
        if n:
            # JAG-348: the sweep must re-evaluate the blocked dependents. A
            # re-armed blocker is `created` — neither done nor failed — so
            # `_blockers_state` keeps its dependents `blocked` (never a false
            # "dependency failed", never released onto work nobody did).
            self.wake()
            for jid in rearmed:
                if not jid:
                    continue
                try:
                    res = self.dispatch(jid) or {}
                except Exception as _e:  # noqa: BLE001 — one job must not stop the sweep
                    res = {"ok": False, "error": str(_e)}
                if not res.get("ok"):
                    # A refused re-dispatch is NOT hidden: the job keeps its state
                    # and carries the reason, so the panel says why it is idle.
                    self._update(jid, lambda j, _err=res.get("error") or "dispatch refused":
                                 j.update({"resume_error": _err,
                                           "resumed_after_restart": dict(
                                               j.get("resumed_after_restart") or {},
                                               dispatch_error=_err)}))
        return n

    def wake(self, only=None):
        """Level-triggered sweep over blocked jobs (never a busy poll).

        Called whenever ANY job ends. A ``blocked`` job whose blockers ALL finished
        is released (status -> created) and dispatched. A blocked job with a FAILED
        blocker can never resolve, so it is failed too (``dependency failed``) —
        mirroring paperclip's "cancelled blockers never unblock" without a deadlock.
        A blocker that only carries the boot sweep's ``interrupted by restart``
        marker (0529d55d15c4) is NOT failed work: its dependent stays blocked.

        `only` (7597c6d8188c): restrict the sweep to these job ids — a coordinator's
        `job.wake` releases its own blocked jobs, never a sibling's.

        Returns ``{"released": [...], "failed": [...]}``.
        """
        released, failed = [], []
        _only = None if only is None else {str(x) for x in only}
        with _LOCK:
            pending = [j["id"] for j in _load()["jobs"].values()
                       if j.get("status") == "blocked"
                       and (_only is None or j["id"] in _only)]
        for jid in pending:
            with _LOCK:
                d = _load()
                job = d["jobs"].get(jid)
                if not job or job.get("status") != "blocked":
                    continue
                done, bad = self._blockers_state(job, d)
            if done:
                # c958a600db99: compare-and-set — a second sweep that read the same
                # `blocked` snapshot must not overwrite a job already dispatched.
                if not self._release(jid):
                    continue
                res = self.dispatch(jid)
                released.append({"job": jid, "ok": bool(res.get("ok")),
                                 "error": res.get("error", "")})
            elif bad:
                reason = "dependency failed: %s" % ", ".join(bad)
                self._update(jid, lambda j, r=reason: j.update(
                    {"status": "error", "error": r, "ended": round(time.time(), 3)}))
                failed.append(jid)
        return {"released": released, "failed": failed}

    # ---- execution ----------------------------------------------------------
    def _sessions(self):
        from longrun.agent import agents as agents_mod
        return {a["id"]: a["session"] for a in agents_mod.REGISTRY.list()["agents"]}

    @staticmethod
    def _scope_graph(sid, jid, aim):
        """JAG-299: bind the agent's task graph to THIS job (JN).

        Two effects: (a) a FRESH plan per job, so a previous job's still-open todos
        stop leaking into the current one — they were gating/confusing the model
        (J2's library todos showing up while the agent worked J3's HTTP-caching
        aim, then a HUMAN-IN-THE-LOOP pivot demanding a choice); and (b) a `jid`
        tag on every node this job creates, so the UI can attribute a todo to its
        job instead of showing one undifferentiated list.
        """
        try:
            from longrun.plan import taskgraph as tg
            with tg.GRAPH_LOCK:
                g = tg.ensure(sid, session_id=sid, goal=aim)
                if g.get("jid") != jid:
                    tg.begin_plan(g)
                    g["jid"] = jid
                    tg.save(g)
        except Exception:  # noqa: BLE001 — graph bookkeeping must never break a run
            pass

    @staticmethod
    def _assignment_for(plan, aid):
        """The single plan line that names THIS agent (the whole plan when unnamed).

        JAG-303: the coordinator replies with one bullet per teammate
        ("- A5 (api-designer): ..."). Handing a worker the WHOLE list made it unsure
        which slice was its own and it tended to redo everyone's work; give it only
        its line, falling back to the full plan when the coordinator did not name it.

        JAG-344: pick the MOST SPECIFIC line for this agent. A plan can also carry
        an aggregate line that lists several ids ("critical path: A13 -> A14 -> A15");
        the old "first line containing the id" matched that line for EVERY agent, so
        all workers were handed the same assignment. Prefer a line whose FIRST agent
        id is this one and that names the FEWEST other agents.

        2026-11-08 (job J30): a plan that is a TOOL CALL — the DSML/JSON markup
        of a write the coordinator attempted instead of answering — is not an
        assignment: no worker can read it, and all three were handed the same
        2.8 KB envelope. Such a plan is refused (""), so the caller falls back to
        the job's aim.
        """
        from longrun.util.textkit import is_tool_markup
        text = str(plan or "").strip()
        if not text or is_tool_markup(text):
            return ""
        best, best_score = "", None
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            ids = _AGENT_RE.findall(s)
            if aid not in ids:
                continue
            score = (0 if ids[0] == aid else 1, len(set(ids) - {aid}), len(s))
            if best_score is None or score < best_score:
                best, best_score = s, score
        return best or text

    @staticmethod
    def _best_reply(messages):
        """The most substantial assistant reply of a TURN (JAG-303).

        A turn can END with a short harness-prompted summary ("report the RESULT
        you already have") AFTER the real deliverable. Returning the LAST message
        therefore lost the work — a job aim asking for content got back a one-line
        description of it. The longest assistant message is the one carrying the
        deliverable. Shared with the `dispatch` path via `stores.turn_reply`.
        """
        from longrun.memory import stores
        return stores.turn_reply(messages, longest=True)

    @staticmethod
    def _close_open_todos(sid):
        """JAG-303: mark the current plan's open steps DONE once the team has run.

        The coordinator's decomposition todos ("Assign A4 to ...") are the job's
        assignments; when the worker wave has finished they ARE done. Left open,
        the FINAL synthesis turn was nagged by the harness ("you left N open") into
        a keepgoing loop instead of producing the deliverable.
        """
        try:
            from longrun.plan import taskgraph as tg
            with tg.GRAPH_LOCK:
                g = tg.load(sid)
                if not g:
                    return 0
                closed = 0
                for n in list(tg.plan_nodes(g)):
                    if n.get("status") not in tg.OPEN_STATUSES:
                        continue
                    try:
                        tg.complete_node(g, n["id"], evidence="job: team turn completed",
                                         source="job")
                        closed += 1
                    except Exception:  # noqa: BLE001 — a risky step needs observed proof
                        try:
                            tg.complete_node(g, n["id"], evidence="job: team turn completed",
                                             source="job", observed=True)
                            closed += 1
                        except Exception:  # noqa: BLE001
                            pass
                return closed
        except Exception:  # noqa: BLE001 — graph bookkeeping must never break a run
            return 0

    def _run_agent(self, sid, message, model=None, jid=None, sender=None, subjob=None,
                   plan_only=False, parent_event=None, sender_session=None):
        """Run one real turn on an agent's session; return its final prose reply.

        The session's ROLE.md rides in the system prompt (section `agent-role`),
        so every turn — coordinator, worker or routine — already carries the
        agent's role and behaviour rules. Nothing is prepended here (JAG-294).

        `jid` (JAG-299) scopes this job's work on the session's task graph so one
        job's todos never bleed into the next. `sender` / `subjob` (JAG-322) mark a
        DELEGATED turn: the worker's chat shows the delegation came from its
        coordinator for a specific subjob, not from the human operator.
        `sender_session` (JAG-465) is that dispatcher's SESSION id: it rides the
        same turn so the worker's chat links back to the exact dispatch card
        (`sender` is only the label, it can never carry the link).
        """
        # Paperclip-class daily MONEY hard stop: an agent whose session already
        # spent its `budget.max_usd_per_day` today runs NO further turn. We REFUSE
        # here (return "") — the job reads that as "nothing produced" and fails
        # loudly (JAG-310), instead of burning past the cap unattended (routines,
        # dependency waves). A no-op when no cap is configured.
        try:
            from longrun.core import api_v02 as _av02
            _gate = _av02.usd_gate(sid)
        except Exception:  # noqa: BLE001 — a broken gate must never block a job
            _gate = {"over": False}
        if _gate.get("over"):
            try:
                from longrun.core.events import publish as _publish
                _publish("agent.budget_capped", session=sid, spent=_gate.get("spent"),
                         budget=_gate.get("cap"), window="day", job=jid,
                         message=_av02.usd_budget_message(_gate))
            except Exception:  # noqa: BLE001 — the announcement must not block the refusal
                pass
            return ""
        srv = _srv()
        sess = srv.get_or_create_session(sid)
        # 2026-11-08: the turn is NOT wrapped in the session turn lock here.
        # `chat_stream_gen` runs the turn in its own WORKER thread and that worker
        # acquires the lock (httpapi.chat_stream_gen:431) — holding it in this
        # thread deadlocked the worker. Two jobs for one teammate still never
        # interleave: the second worker simply waits on that same lock.
        if jid:
            self._scope_graph(sid, jid, message)
        before = len((srv.load_session(sid) or {}).get("messages", []))
        for _ in srv.chat_stream_gen(sess, message, model, None, autonomous=True, jid=jid,
                                     sender=sender, subjob=subjob, plan_only=plan_only,
                                     sender_session=sender_session,
                                     parent_event=parent_event):
            pass
        # 2026-12-30 (J62, autodebug 20261230-1555): draining the stream is NOT
        # proof the session turn ended - the chat worker puts its None sentinel
        # before its finally redelivers a stranded steer as a follow-on turn on
        # this same session, so the job used to close done on the interim first
        # reply while the session kept running. Wait until the session is
        # inactive for a stable window (a follow-on turn registers within ms of
        # turn_end; the window covers that gap), then read the reply.
        # session_active sweeps stale registrations, so a dead worker cannot
        # pin this wait forever.
        try:
            from longrun.core import events as _ev
            _idle_since = None
            while True:
                if _ev.session_active(sid):
                    _idle_since = None
                elif _idle_since is None:
                    _idle_since = time.monotonic()
                elif time.monotonic() - _idle_since >= 0.5:
                    break
                time.sleep(0.05)
        except Exception:  # noqa: BLE001 - a liveness probe must never fail a job
            pass
        s = srv.load_session(sid) or {}
        # JAG-303: return THIS turn's substantial reply, not the trailing summary.
        # JAG-310: only THIS turn may answer. Scanning the WHOLE session returned
        # the last assistant message from a PREVIOUS run, so a job could be marked
        # `done` with a stale/duplicate "reply" — the coordinator looked like it
        # had answered a report it never answered. If this turn produced nothing,
        # return nothing and let the job fail loudly.
        #
        # 2026-11-08: the slice is anchored on the USER MESSAGE this turn wrote
        # (`meta.subjob` / `meta.sender`, httpapi.py:470), not on a message count
        # captured before the worker took the lock. With a detached dispatch the
        # teammate may be in the middle of an operator turn when the job starts,
        # so that count landed BEFORE the other turn's reply and the job would
        # report someone else's work as its own.
        reply = self._best_reply(self._turn_tail(s.get("messages") or [], before,
                                                 sender, subjob, sent=message))
        return self._note_cost(jid, sid, reply)

    @staticmethod
    def _note_cost(jid, sid, reply):
        """Record this delegated turn in the per-job cost ledger (R6), then return.

        `runmetrics` already finished this session's turn (tokens, seconds, and
        the priced `usd` when the cost ledger had one). This adds the JOB key the
        routing decision is made in; it never changes the reply or the job.
        """
        if jid:
            try:
                from longrun.model import runmetrics as _rm
                from longrun.orchestrate import jobcost as _jc
                m = _rm.get(sid) or {}
                _jc.record(jid, session=sid, tokens=m.get("tokens"),
                           usd=m.get("usd"), seconds=m.get("duration_s"))
            except Exception:  # noqa: BLE001 — accounting must never fail a job
                pass
        return reply

    @staticmethod
    def _propagate_feedback(jid, sessions, job, failed):
        """S2 (2026-11-15): backward feedback through the job DAG.

        After all agents in a job complete, traverse the dependency DAG in REVERSE
        topological order (HarnessNet §3.1.2, Algorithm 2) and compose, for each
        agent, the consequence of what it PRODUCED: did a downstream agent that
        consumed this output fail — its own turn, or deeper in the chain?

        The record names the output that was consumed, the immediate consumer, and
        the agent the chain actually failed at, so the local optimizer (S1) can tie
        one agent's work to a downstream result instead of seeing only a local error.

        The traversal is a read-only walk of completed job data. A chain where
        nothing fails writes NOTHING — records exist only for failures.
        """
        if not failed:
            return  # No failures — nothing to propagate
        try:
            from longrun.orchestrate import jobcost as _jc
            from longrun.util.dag import waves as _waves

            runs = job.get("runs") or {}
            # deps[agent] = the upstream agents whose output it consumes. The
            # effective DAG is the job's own deps UNION what the coordinator
            # declared in its plan (JAG-330).
            deps = merge_deps(job.get("deps") or {}, job.get("declared_deps") or {})
            agents = list(dict.fromkeys(list(sessions.keys()) + list(runs.keys())))

            # successors[a] = the agents that CONSUME a's output.
            succ = {}
            for a in agents:
                for up in (deps.get(a) or []):
                    if up in sessions or up in runs:
                        succ.setdefault(up, []).append(a)

            # Which agents failed, and why.
            failed_by = {}
            for _sub, agent, err in (failed or []):
                if agent:
                    failed_by.setdefault(agent, str(err or ""))

            # Reverse topological order: sinks first, so a successor's verdict is
            # composed before its predecessors read it.
            order = [a for wave in _waves(agents, deps) for a in wave]
            downstream = {}
            for a in reversed(order):
                sig = None
                for s in succ.get(a, []):
                    if s in failed_by:
                        sig = {"consumed_by": s, "failed_agent": s,
                               "error": failed_by[s], "chain": [s]}
                        break
                    if s in downstream:
                        f = downstream[s]
                        sig = {"consumed_by": s, "failed_agent": f["failed_agent"],
                               "error": f["error"], "chain": [s] + f.get("chain", [])}
                        break
                if sig:
                    downstream[a] = sig

            for a, sig in downstream.items():
                sid = sessions.get(a)
                if not sid:
                    continue
                out = str((runs.get(a) or {}).get("result") or "")
                summary = ("downstream agent %s consumed this output; the chain failed "
                           "at %s: %s" % (sig["consumed_by"], sig["failed_agent"],
                                          sig["error"][:160]))
                _jc.record_feedback(jid, sid, summary,
                                    {"failed_agent": sig["failed_agent"],
                                     "consumed_by": sig["consumed_by"],
                                     "chain": sig["chain"],
                                     "error": sig["error"][:200],
                                     "output_excerpt": out[:200]})
        except Exception:  # noqa: BLE001 — feedback is additive, never fails a job
            pass

    @staticmethod
    def _turn_tail(messages, before, sender, subjob, sent=None):
        """This turn's messages: from ITS OWN user message, else from `before`.

        5146ea684a88: the coordinator's plan and synthesis turns carry NO `sender` /
        `subjob` (they are not a delegation to a teammate), so they used to fall
        back to `messages[before:]` — and `before` is captured BEFORE the worker
        takes the turn lock. With an operator turn in flight on that session the
        slice started inside the operator's turn, and the length-based reply pick
        could record the operator's answer as the job's plan or deliverable.
        The turn's own user message carries the EXACT text this call sent, so that
        text is the anchor when nothing else identifies the turn.
        """
        for i in range(len(messages) - 1, -1, -1):
            m = messages[i] or {}
            if m.get("role") != "user":
                continue
            meta = m.get("meta") or {}
            if subjob and meta.get("subjob") == subjob:
                return messages[i:]
            if not subjob and sender and meta.get("sender") == sender:
                return messages[i:]
            if sent and _strip_sender(m.get("content") or "") == _strip_sender(sent):
                return messages[i:]
        return messages[before:]

    def _run(self, jid):
        from longrun.agent import agents as agents_mod
        try:
            job = self.get(jid)
            if not job:
                return
            roster = {a["id"]: a for a in agents_mod.REGISTRY.list()["agents"]}
            sessions = self._live_sessions(job)
            coord = job.get("coordinator")
            # Did the job ACTUALLY list its coordinator as a member? A job whose
            # coordinator was deleted falls back to the first live agent below —
            # that fallback is a WORKER and must never be skipped in `mode=run`.
            _coord_in_team = bool(coord) and coord in sessions
            failed = []                    # JAG-337: subjobs that could not be finished
            if coord not in sessions:                 # JAG-322: coordinator was deleted
                coord = next(iter(sessions), None)
            if not sessions:
                raise RuntimeError(
                    "no agents available for this job — its agent(s) were deleted; "
                    "re-assign the job before running it")
            # JAG-327: a RUN owns a FRESH plan per participating agent. On a RE-RUN the
            # job id is unchanged, so `_scope_graph` (keyed on the job id) would NOT
            # open a new plan and a subjob id would then span TWO plans (J6.1 twice) —
            # `subjob_todos` would merge the runs. A FIRST run is bumped by
            # `_scope_graph` when the jid changes from None; here we cover the re-run.
            try:
                from longrun.plan import taskgraph as _tg
                for _sid in set(sessions.values()):
                    with _tg.GRAPH_LOCK:
                        _g = _tg.ensure(_sid, session_id=_sid, goal=aim_of(job))
                        if _g.get("jid") == jid:
                            _tg.begin_plan(_g)
            except Exception:  # noqa: BLE001 — graph bookkeeping must never break a run
                pass
            plan = ""
            if job.get("mode") == "coordinator" and coord:
                team = ", ".join("%s (%s)" % (aid, roster.get(aid, {}).get("role")
                                              or roster.get(aid, {}).get("name") or "")
                                 for aid in job["agents"])
                plan = self._run_agent(sessions[coord],
                    "You are the COORDINATOR of a small team of agents.\nAim: %s\nTeam: %s\n\n"
                    "Plan the work and decompose the aim into a short, concrete assignment for "
                    "EACH teammate, one bullet per agent id.\n"
                    "You MAY use your tools and skills to inspect the workspace and inform the "
                    "plan, and you SHOULD record your plan in your own task list (todos).\n"
                    "DEPENDENCIES (enforced): if a teammate must WAIT for another to finish "
                    "first, end its bullet with \"(after AX)\" naming the agent id(s) it depends "
                    "on — the dependent will NOT start until they are done. Add a dependency "
                    "ONLY when the order truly matters (e.g. coder 2 after coder 1).\n"
                    "End your reply with that bullet list (plain text).\n"
                    "This turn is for PLANNING ONLY: inspect the workspace if useful, "
                    "record your plan in your todos, then STOP. Do NOT write the "
                    "deliverable and do NOT execute the teammates' tasks yourself — the "
                    "workers do the work and you synthesise their results afterwards.\n"
                    "Rules: do NOT spawn subagents; do NOT do the teammates' work yourself."
                    % (aim_of(job), team),
                    model=roster.get(coord, {}).get("model"), jid=jid, plan_only=True)
                if _error_turn(plan):
                    # A provider/turn failure is not a plan: without this the job
                    # ran its workers against an error string and could finish `done`.
                    raise RuntimeError("coordinator planning turn failed: %s"
                                       % (_error_reason(plan) or "provider error"))
                self._update(jid, lambda j: j["runs"].__setitem__(
                    coord, {"state": "done", "result": plan}))

            # JAG-330: the EFFECTIVE dependency DAG = the job's own deps UNION the ones the
            # coordinator DECLARED in its plan ("(after AX)"). This is what ORDERS the
            # subjobs; without it every subjob ran in parallel (SEVERE — coder 2 never
            # waited for coder 1). It is stored so the structure is visible and reusable.
            declared = parse_plan_deps(plan)
            deps = merge_deps(job.get("deps") or {}, declared)
            # G3 (2026-12-26): VALIDATE the effective dep DAG before it orders the
            # subjobs. A malformed plan — a dep id outside the team, a self-dep, a
            # cycle — was absorbed in SILENCE (`_schedule` pre-satisfies an unknown
            # id; `waves` breaks a cycle), so the operator never learned the declared
            # order was impossible. ONE gate: report it (`plan.topology`), drop the
            # edges that can never fire so the schedule still proceeds, and log the
            # defect loudly. A WELL-FORMED plan is byte-identical to before.
            _topo = _dag_validate(list(sessions.keys()), deps)
            deps = _topo["deps"]
            try:
                from longrun.core.events import publish as _publish
                _publish("plan.topology", job=jid, ok=_topo["ok"],
                         nodes=len(_topo["nodes"]), edges=_topo["edges"],
                         waves=_topo["waves"], unknown=_topo["unknown"],
                         self_deps=_topo["self_deps"], cycle=_topo["cycle"])
            except Exception:  # noqa: BLE001 — observability must never block a run
                pass
            if not _topo["ok"]:
                sys.stderr.write(
                    "job %s: malformed plan topology — unknown=%s self_deps=%s cycle=%s\n"
                    % (jid, _topo["unknown"], _topo["self_deps"], _topo["cycle"]))
            # JAG-322: the plan becomes numbered, attributable SUBJOBS (J6.1, J6.2...)
            # and the delegation is written into the coordinator's own chat.
            _coord_mode = job.get("mode") == "coordinator"
            # 2026-11-22 (operator, live J53): a coordinator LEADS — it is not also
            # a worker when the job has a team. `job.create` auto-adds the
            # coordinator's org subtree, so the coordinator IS in `agents`; in
            # `mode=run` the old `_coord_mode` guard let it receive the aim as a
            # worker too, and (now that cascades are allowed) re-delegate it to the
            # reports that already had it — two full turns per worker. Skip it
            # whenever there are OTHER agents; a single-agent run job (a detached
            # dispatch: coordinator == its only worker) must still run.
            _skip_coord_work = bool(coord) and (
                _coord_mode or (_coord_in_team and len(sessions) > 1))
            coord_label = (("%s (%s)" % (coord, roster.get(coord, {}).get("name") or coord))
                           if (_coord_mode and coord) else None)
            # 2026-11-08: a job can also be assigned by an AGENT (a detached
            # dispatch, or a coordinator handing work down). The assigner's name
            # rides the delegation message and the turn's `sender`, so the worker
            # always knows who asked — not only in coordinator mode.
            _by = str(job.get("assigned_by") or "")
            sender_label = coord_label or (
                ("%s (%s)" % (_by, roster.get(_by, {}).get("name") or _by)) if _by else None)
            # 1ff7d486083f: the ORG tree of this job's team drives the subjob numbering.
            # Only links whose BOTH ends are on this job's team are used, so an
            # explicit `agents` list never invents a parent outside the job.
            _team = set(sessions.keys())
            try:
                from longrun.agent import agents as _agents_mod
                _root = coord or ((job.get("agents") or [None])[0])
                _sub = _agents_mod.REGISTRY.team_tree(
                    _root, depth=config()["subjob_depth"]) if _root else {}
            except Exception:  # noqa: BLE001 — a broken registry must not block
                _sub = {}
            _tree = {k: v for k, v in (_sub or {}).items()
                     if v and k in _team and v in _team}
            subs = plan_subjobs(jid, list(sessions.keys()),
                                (coord if _skip_coord_work else None), plan, deps,
                                tree=_tree)
            # 1ff7d486083f: MERGE, never replace — a deeper org level mints children
            # under ids that already exist (J8.1.1), and a re-dispatch must not
            # drop the subjobs a previous pass recorded.
            def _merge_subs(j, _subs=subs, _decl=declared):
                j.setdefault("subjobs", {}).update(_subs)
                j["declared_deps"] = _decl
            self._update(jid, _merge_subs)
            self._announce_delegation(sessions.get(coord) if _coord_mode else None, jid, roster, subs)
            # JAG-333: give the MASTER a visible plan (one todo per delegated subjob).
            self._seed_coordinator_plan(
                sessions.get(coord) if _coord_mode else None, jid, subs, roster)

            # Dependency-driven scheduling (orchestration parity, mirrors the
            # Session-Job scheduler in `session_jobs.run`): a worker starts the
            # instant ITS OWN dependencies are done — NOT when its whole `waves()`
            # group finished. The old per-wave barrier (`waves` + `t.join()`) made
            # an independent subjob wait for unrelated siblings in the same wave.
            self._schedule(jid, job, deps, sessions, subs, plan, coord,
                           _skip_coord_work, sender_label, roster)

            # 2026-12-31: a drain owns the continuation. The workers above DEFERRED
            # (no turn started while draining) and the job is still `running` — the
            # exact state `reconcile()` re-arms on boot. Closing it now (and running
            # the coordinator's synthesis turn) would drop re-armable work and would
            # itself be a doomed turn. Leave it running and let boot deliver it once.
            if _drain_requested():
                return

            # 12ba3fa81bc0: the failed list is the JOB's verdict, not the coordinator's.
            # It used to be computed INSIDE the coordinator branch, so a
            # `mode=run` job (a detached dispatch) whose only worker ended in an
            # error record closed as `done` with `failed_subjobs: []` — and
            # `wake()` then released its dependents on top of work that never
            # happened. Read BOTH records: the subjob row is authoritative, and
            # `runs` covers a job whose subjob row was never created.
            cur = self.get(jid) or {}
            failed = [(s.get("id"), s.get("agent"), s.get("error") or "")
                      for s in (cur.get("subjobs") or {}).values()
                      if s.get("status") == "failed"]
            _seen = {a for _, a, _ in failed}
            for _raid, _rrun in (cur.get("runs") or {}).items():
                if ((_rrun or {}).get("state") == "failed") and _raid not in _seen:
                    failed.append((None, _raid, (_rrun or {}).get("error") or ""))
            if job.get("mode") == "coordinator" and coord:
                # JAG-303: the team has run — close the coordinator's decomposition
                # steps, so the synthesis turn is not nagged by its own open todos.
                self._close_open_todos(sessions[coord])
                # JAG-337: the master must be TOLD which subjobs were NOT finished, so
                # the "ball" never comes back silently. Failed subjobs are excluded from
                # the team report and listed explicitly as OPEN work.
                res = "\n\n".join("%s: %s" % (aid, (cur.get("runs", {}).get(aid) or {}).get("result", ""))
                                  for aid in job["agents"] if aid != coord)
                warn = ""
                if failed:
                    warn = ("\n\n!! UNFINISHED SUBJOBS (the workers could NOT deliver these — "
                            "say so in your deliverable, do NOT pretend they are done):\n"
                            + "\n".join("  - %s (%s): %s" % (a, b, (c or "-")[:200]) for a, b, c in failed))
                final = self._run_agent(sessions[coord],
                    "Team results:\n%s%s\n\nProduce the COMPLETE final deliverable for this aim, "
                    "in full, as your reply:\n%s\n\nOutput the ACTUAL content (the endpoints, the "
                    "schema, the error payload, the examples) — not a description of it and not "
                    "the word 'done'. Rules: do NOT call tools."
                    % (res, warn, aim_of(job)), model=roster.get(coord, {}).get("model"), jid=jid)
                if not (final or "").strip():
                    # JAG-310: never mark a job `done` when its coordinator produced
                    # NO reply to the team report — that is "accepted without an
                    # answer". Fail loudly so it is visible and re-runnable.
                    raise RuntimeError("coordinator produced no final reply")
                if _error_turn(final):
                    raise RuntimeError("coordinator final turn failed: %s"
                                       % (_error_reason(final) or "provider error"))
                self._update(jid, lambda j: j["runs"].__setitem__(
                    coord, {"state": "done", "result": final}))
            self._update(jid, lambda j, _f=list(failed): j.update(
                {"status": "partial" if _f else "done", "failed_subjobs":
                 [a for a, _, _ in _f], "ended": round(time.time(), 3)}))
            # S2 (2026-11-15): backward feedback propagation — after all agents
            # complete, record per-agent feedback so the local optimizer (S1) can
            # connect tool calls to downstream consequences.
            try:
                self._propagate_feedback(jid, sessions, cur, failed)
            except Exception:  # noqa: BLE001 — feedback is additive, never fails a job
                pass
            self.wake()   # JAG-292: release jobs that were blocked on this one
            _report_jobs(True)
            self._notify(jid)
        except Exception as _e:  # noqa: BLE001
            _err = str(_e)
            # 8b66b8065004 (BUG-13 variant): this handler's OWN write was unguarded, and
            # `_run` is a detached thread — a raising write (the same store failure
            # that broke the body) escaped `_run` and the thread died BEFORE
            # `wake()`, so the job stayed `running` and every dependent stayed
            # blocked until the next restart's reconcile. Record best effort, then
            # ALWAYS sweep and report.
            try:
                self._update(jid, lambda j, _err=_err: j.update(
                    {"status": "error", "error": _err, "ended": round(time.time(), 3)}))
            except Exception:  # noqa: BLE001 — the store may be what failed
                pass
            try:
                self.wake()   # a failed blocker must still sweep its dependents
            except Exception:  # noqa: BLE001 — a broken store must not hide the report
                pass
            _report_jobs(False, "job %s: %s" % (jid, _err))
            self._notify(jid)

    def _notify(self, jid):
        """Tell the AGENT that assigned this job that it ended (2026-11-08).

        Operator: *"when the delegated agent has finished he shall send the
        message to the delegating agent even if it is busy (that command is put
        on queue automatically)"*. So the notice goes through `util.inbox.deliver`
        — the same busy → queue / idle → turn rule `sessions.send` uses — and the
        job RECORD stays the source of truth: the notice names it, and `job.get`
        still answers in full. Delivered once (`notified` guards a re-run); never
        raises, because a notice must not turn a finished job into an error.
        """
        try:
            job = self.read(jid) or {}
            target = str(job.get("assigned_by") or "").strip()
            state = dict(job.get("notified") or {})
            if not target or state.get("at"):
                return state
            if target == str(job.get("coordinator") or "") and job.get("mode") == "coordinator":
                # Its own synthesis turn already wrote the deliverable into its
                # chat — a second copy would be noise.
                state = {"at": round(time.time(), 3), "mode": "self", "ok": True}
            else:
                sid = self._session_of(target)
                if not sid:
                    state = {"at": round(time.time(), 3), "mode": "", "ok": False,
                             "error": "agent %s has no session" % target}
                else:
                    from longrun.util import inbox as inbox_mod
                    # W3 (orchestrator protocol): the completion is a TYPED
                    # `handoff` event in the origin session's inbox, not prose.
                    # BUSY -> a pending event the loop drains and renders as an
                    # OBSERVATION (never a fake user bubble); IDLE -> a real turn
                    # plus an applied record. The job id travels WITH the event so
                    # the handoff is answerable against the job record.
                    _notice = self._notice_text(job)
                    _payload = {"job": str(jid), "status": job.get("status"),
                                "text": _notice}
                    # A4: the delegated agent's OUTPUT must reach the calling
                    # agent as a STRUCTURED result, never only the prose digest
                    # above. A team job keeps NO top-level `result` (its
                    # deliverable lives under `runs`), so the previous
                    # `if job.get("result")` never fired — every job dropped it.
                    _structured = self._results_payload(job)
                    if _structured:
                        _payload["result"] = _structured
                    res = inbox_mod.deliver(
                        sid, _notice, kind="handoff",
                        sender={"type": "job", "id": str(jid)},
                        payload=_payload)
                    state = {"at": round(time.time(), 3),
                             "ok": bool(res.get("ok")),
                             "mode": str(res.get("mode") or ""),
                             "error": str(res.get("error") or "")[:200]}
            self._update(jid, lambda j, _s=state: j.update(notified=dict(_s)))
            try:
                from longrun.core.events import publish
                publish("job.finished", session=self._session_of(target), job=jid,
                        status=job.get("status"), mode=state.get("mode"),
                        ok=state.get("ok"))
            except Exception:  # noqa: BLE001 — the feed is not worth a crash
                pass
            return state
        except Exception as e:  # noqa: BLE001 — a notice must never fail a job
            return {"ok": False, "error": str(e)[:200]}

    @staticmethod
    def _notice_text(job):
        """The completion message a job sends to its assigner (bounded, one block).

        2026-12-09 (operator screenshot: a machine notice rendered as HIS OWN
        message): the block is authored by the harness, so it opens with the ONE
        marker the harness already uses for synthetic turns (`HARNESS_MARK`,
        agent.py:979 — `[harness] `). The SPA turns that prefix into a NOTICE
        instead of a `YOU` bubble, and the model reads it as harness context
        (prompts.py:356) rather than as an operator instruction.

        The literal `job.get {"job":…}` command was DROPPED: a command in prose
        is copyable data nobody types, and its CODE span is exactly what
        `_linkJobsIn` refuses to chip. The ONE actionable reference is the plain
        prose line, and it is emitted BEFORE the per-worker digests so the
        `[:1800]` slice can never cut the only clickable thing (measured: 14 of
        113 finished jobs lost it when it sat last).
        """
        def _clip(text, limit):
            """Clip a digest at a word boundary with an ellipsis marker.

            2026-12-10 (operator: the BOSS digest ended mid-word — "raw ca" — so it
            read as a different message than the worker's chat): a hard slice cuts
            words, hiding that the line IS a truncated digest of a longer result.
            Cut at the last space and mark it, so the notice stays coherent with
            the full record in job.get. The longest-vs-last selection is intended
            (JAG-303: the deliverable beats a trailing harness summary); only the
            CUT is fixed here.
            """
            text = str(text or "")
            if len(text) <= limit:
                return text
            cut = text[:limit].rsplit(" ", 1)[0].rstrip()
            return (cut or text[:limit].rstrip()) + "…"
        jid = job.get("id") or "?"
        status = str(job.get("status") or "")
        head = ("[tasks] job %s FINISHED — status: %s" % (jid, status)
                if status in ("done", "partial")
                else "[tasks] job %s ENDED — status: %s" % (jid, status))
        # 20261230-1851: a worker whose session is STILL LIVE is not a dead end —
        # the notice must never read as if the work had stopped.
        if status == "resuming":
            head = ("[tasks] job %s STILL RUNNING — status: resuming (%s)"
                    % (jid, ", ".join((job.get("resuming") or {}).get("agents") or [])))
        # HARNESS_MARK, inlined (importing agent.py from here would be a cycle).
        lines = ["[harness] " + head, "Aim: %s" % _clip(aim_of(job), 200)]
        # The ONE plain-prose reference, EARLY: `_linkJobsIn` chips it, and no
        # worker digest below can push it past the slice.
        lines.append("Open the job thread: %s." % jid)
        lines.append("Delivery: this notice is queued/steered into your running turn if you are busy, else it starts a new turn (see its mode on the job record).")
        failed = [str(a) for a in (job.get("failed_subjobs") or [])]
        if failed:
            lines.append("Workers that did NOT deliver: %s" % ", ".join(failed[:8]))
        # J161.1: digests share the 1800 budget instead of each being
        # clipped at 600 — a result that FITS the notice is carried in
        # full (measured on J150: the caller received 600-char heads of
        # 6205/2426/3120-char results and had to open the job thread).
        # Overflow still clips at a word boundary with the ellipsis mark,
        # and the final slice keeps the bound (pin 65b0a9ae9735 C5).
        _runs = [(aid, run or {}) for aid, run
                 in list((job.get("runs") or {}).items())[:6]
                 if str((run or {}).get("state")) in ("done", "failed")]
        _bodies = [(aid, run, str(run.get("result") or run.get("error") or ""))
                   for aid, run in _runs]
        _bodies = [(a, r, b) for a, r, b in _bodies if b]
        _head_len = len("\n".join(lines)) + 1
        _room = max(0, 1800 - _head_len)
        for _i, (aid, run, body) in enumerate(_bodies):
            _prefix = "%s (%s): " % (aid, run.get("state"))
            # Sequential share of the REMAINING room: a body that fits its
            # share is carried in full (no clip); overflow clips at a word
            # boundary with the marker, never past the 1800 bound.
            _left = max(1, len(_bodies) - _i)
            _share = max(0, _room) // _left
            _clipped = _clip(body, max(0, _share - len(_prefix) - 1))
            lines.append(_prefix + _clipped)
            _room = max(0, _room - len(_prefix) - len(_clipped) - 1)
        if job.get("error"):
            lines.append("Error: %s" % _clip(str(job.get("error")), 300))
        return "\n".join(lines)[:1800]

    @staticmethod
    def _results_payload(job):
        """The STRUCTURED per-agent results of a finished job (A4).

        Distinct from `_notice_text`: that is the bounded PROSE digest; this is
        the machine-readable twin that rides the typed handoff's payload, so a
        delegated agent's output reaches the calling agent as a STRUCTURED
        result, never only a message. ``{agent_id: {state, result}}`` for every
        ``done``/``failed`` run that produced output; ``{}`` when there is none.
        """
        out = {}
        for aid, run in list((job.get("runs") or {}).items()):
            if not isinstance(run, dict):
                continue
            if str(run.get("state")) not in ("done", "failed"):
                continue
            body = run.get("result") or run.get("error") or ""
            if not body:
                continue
            out[str(aid)] = {"state": str(run.get("state")), "result": str(body)}
        return out

    @staticmethod
    def _session_of(ref):
        """The session for an agent id/name, or `ref` itself when it is a session id."""
        ref = str(ref or "").strip()
        if not ref:
            return ""
        try:
            from longrun.agent import agents as agents_mod
            ag = agents_mod.REGISTRY.resolve(ref) or {}
            if ag.get("session"):
                return str(ag["session"])
        except Exception:  # noqa: BLE001 — fall through to the session lookup
            pass
        try:
            return ref if _srv().load_session(ref) else ""
        except Exception:  # noqa: BLE001
            return ""


    def _schedule(self, jid, job, deps, sessions, subs, plan, coord,
                  skip_coord, sender_label, roster):
        """Dependency-driven worker scheduler (orchestration parity).

        Starts each worker the instant every dependency IT declared is `done` —
        not when its whole `waves()` group finished (the old per-wave barrier made
        an independent subjob wait for unrelated siblings). It fails a worker whose
        dependency FAILED (never an infinite wait) and honours
        `jobs.max_parallel_subjobs` (0 = unlimited). Mirrors the Session-Job
        scheduler (`longrun.agent.session_jobs.run`) on the SAME `longrun.util.dag`
        primitives, so both job engines share one graph library.

        `deps` is agent-id keyed. Writes subjob rows via `_sub_update`; the caller
        reads those rows afterwards (the run tail is unchanged).
        """
        order = [a for a in (job.get("agents") or []) if a in sessions]
        runnable = [a for a in order if not (skip_coord and a == coord)]
        # D1: pre-satisfy the skipped coordinator, missing agents, and any dep id
        # that is not a runnable worker — a dep OUTSIDE the scheduled set never
        # blocks, exactly like the old wave model (a dep not in `items` was free).
        done = (set(sessions) - set(runnable)) \
            | {d for ds in deps.values() for d in ds if d not in runnable}
        failed = set()
        cap = self._parallel_cap(len(runnable))

        def _sub_of(aid):
            return next((s for s in subs.values() if s.get("agent") == aid), None)

        def _fail(aid, reason):
            sub = _sub_of(aid)
            if sub:
                receipts.subjob_transition(jid, sub["id"], "failed", "scheduler",
                                           error=reason)

        running = []        # [(thread, aid)] in launch order
        while True:
            # (a) fail every pending worker whose dependency FAILED.
            for aid in [a for a in runnable if a not in done and a not in failed]:
                bad = [d for d in (deps.get(aid) or []) if d in failed]
                if bad:
                    failed.add(aid)
                    _fail(aid, "dependency failed: %s" % ", ".join(bad))
            pending = [a for a in runnable if a not in done and a not in failed]
            # (b) the ready set: deps all `done` (the shared dag primitive), minus
            # any worker already in flight (a running worker is still `pending`).
            _in_flight = {aid for _, aid in running}
            ready = [a for a in _dag_ready(pending, deps, done) if a not in _in_flight]
            if not ready and not running:
                if not pending:
                    break
                # A dependency that can never be satisfied (a cycle the plan should
                # not produce): break it loudly instead of hanging.
                aid = pending[0]
                failed.add(aid)
                _fail(aid, "dependency never satisfied")
                continue
            # (c) start ready workers while a slot is free.
            for aid in ready:
                if len(running) >= cap:
                    break
                sub = _sub_of(aid)
                # A PARKED subjob is a suspension, not a closure: no new delivery,
                # no retry — a watcher reads the child's durable state and concludes
                # the subjob ONCE when the continued turn ends.
                _row = (((self.get(jid) or {}).get("subjobs") or {})
                        .get(str((sub or {}).get("id") or "")) or {})
                if str(_row.get("status") or "") == "parked":
                    t = threading.Thread(
                        target=self._one_parked,
                        args=(jid, aid, sessions.get(aid), (sub or {}).get("id")),
                        daemon=True)
                    t.start()
                    running.append((t, aid))
                    continue
                mine = ((sub or {}).get("assignment")
                        or (self._assignment_for(plan, aid) if plan else "")
                        # The AIM is always a usable brief: a non-coordinator job
                        # (a detached dispatch) has no plan, and a plan that carried
                        # no readable line for this agent must not leave it empty.
                        or aim_of(job))
                msg = self._delegation_msg(jid, sender_label, sub, aim_of(job), mine,
                                           self._ancestry(aid))
                t = threading.Thread(
                    target=self._one,
                    args=(jid, aid, sessions.get(aid), msg,
                          roster.get(aid, {}).get("model"), (sub or {}).get("id"),
                          sender_label),
                    daemon=True)
                t.start()
                running.append((t, aid))
            if not running:
                continue
            # (d) join ONE finished worker; classify it from its subjob row.
            t, aid = running.pop(0)
            t.join()
            sub = _sub_of(aid) or {}
            row = ((self.get(jid) or {}).get("subjobs") or {}).get(sub.get("id")) or {}
            if row.get("status") == "done":
                done.add(aid)
            else:
                failed.add(aid)

    @staticmethod
    def _parallel_cap(n):
        """`jobs.max_parallel_subjobs` (0 = unlimited), never below 1."""
        try:
            cap = int(config().get("max_parallel_subjobs") or 0)
        except Exception:  # noqa: BLE001 — a broken config means "unlimited"
            cap = 0
        return cap if cap > 0 else max(1, int(n))

    @staticmethod
    def _ancestry(agent_id):
        """The reporting line of `agent_id` ("AX → AY → …", bounded), or "".

        Derived from the EXISTING org chart (`AgentRegistry.chain_of_command`), so a
        worker brief names the chain of command / "why" with no new state.
        """
        try:
            from longrun.agent import agents as _agents_mod
            chain = [str(a) for a in
                     (_agents_mod.REGISTRY.chain_of_command(agent_id) or []) if a]
        except Exception:  # noqa: BLE001 — the org chart is an extra, never required
            return ""
        if len(chain) < 2:
            return ""
        if len(chain) > 3:
            chain = chain[:3] + ["…"]
        return " → ".join(chain)

    @staticmethod
    def _upstream_results(jid, dep_sub_ids, budget=1200):
        """`[{sub, agent, result}]` for the COMPLETED subjobs a worker waits on.

        Read-only and LOCK-FREE on purpose: `_delegation_msg` runs inside the
        scheduler's start loop, which may already hold the store lock while it opens a
        worker. Taking `_LOCK` again there deadlocked the dispatch path — measured:
        with the lock cc27c2261779 went 15/17 (the lead's run record vanished and the
        job never closed); without it, 17/17. `_load()` reads a file atomically and an
        upstream that is not `done` yet is skipped, the same guard a lock would give.
        """
        try:
            d = _load()
            job = (d.get("jobs") or {}).get(jid) or {}
            subs = job.get("subjobs") or {}
            out = []
            for sub_id in dep_sub_ids:
                row = subs.get(sub_id) or {}
                if str(row.get("status") or "") != "done":
                    continue
                text = str(row.get("result") or "").strip()
                if not text:
                    continue
                if len(text) > budget:
                    text = (text[:budget]
                            + "\n… [result truncated at %d chars — the full text "
                              "is in subjob %s]" % (budget, sub_id))
                out.append({"sub": sub_id,
                            "agent": str(row.get("agent") or "?"),
                            "result": text})
            return out
        except Exception:  # noqa: BLE001 — a brief must never break the run
            return []

    @staticmethod
    def _delegation_msg(jid, by_label, sub, aim, mine, ancestry=""):
        """The message a worker receives for a delegated subjob (JAG-322/330/331).

        JAG-331: a subjob is WORK TO DO, not a paragraph to write. The old text ended
        with a plain-text-only instruction ("keep the reply short"), so a worker answered
        with a PLAN and "this turn exposes no callable tools" instead of executing
        (the SEVERE "deployment is pending" report). It now tells the worker to DO its
        assignment end to end with its tools and skills, then report the RESULT.

        `by_label` is the agent that handed the work over — the coordinator in
        coordinator mode, the ASSIGNER for a run-mode job (a detached dispatch).
        """
        sub_id = (sub or {}).get("id") or "-"
        if by_label:
            head = "Delegation from %s — subjob %s (job %s)." % (by_label, sub_id, jid)
        else:
            head = "Subjob %s (job %s)." % (sub_id, jid)
        # JAG-330: the worker is told what it WAITS FOR (the scheduler already enforces
        # the order, so by the time this turn runs they are done — state it for clarity).
        dep_note = ""
        if (sub or {}).get("deps"):
            dep_note = "\nWaits for (already completed): %s." % ", ".join(sub["deps"])
            upstream = JobRegistry._upstream_results(jid, sub.get("deps") or [])
            if upstream:
                dep_note += ("\n\n## Input from dependencies\n"
                             "These results are ALREADY PRODUCED by the agents you "
                             "waited for — use these values as given facts and do "
                             "NOT re-run their commands to obtain them again.\n")
                for item in upstream:
                    dep_note += ("\n### %s (%s)\n%s\n"
                                 % (item["sub"], item["agent"], item["result"]))
        # O-2 (orchestration parity): name the reporting line / "why" so a worker
        # sees the chain of command behind its slice, not just the task title.
        why = ""
        if ancestry:
            why = ("\nReporting line: %s.\nWhy: this subjob serves the team aim above; "
                   "the assignment below is your slice of it." % ancestry)
        return ("%s\nAim: %s%s%s\n\nYour assignment (yours only):\n%s\n\n"
                "DO this now, end to end. You HAVE tools: use them to inspect the "
                "workspace, read/write files and run shell commands, and consult skills "
                "with the `skills` tool when one helps (skills{action:'search'|'list'}). "
                "Do NOT merely describe the steps or say you cannot — carry them out, "
                "then report what you DID and the concrete result (output, files, "
                "commands, errors).\n"
                "End your report with a line `STATUS: DONE` (or `STATUS: BLOCKED: <why>` "
                "if you truly cannot finish).\n"
                "Rules: you MAY spawn subagents (agentcall) to carry out YOUR part "
                "when that helps; do NOT do the other agents' parts."
                % (head, aim, dep_note, why, mine))

    @staticmethod
    def _announce_delegation(coord_sid, jid, roster, subs):
        """Write the delegation into the coordinator's chat (JAG-322).

        Without this the master's transcript showed only its own plan: no record
        that it handed a subjob to a specific agent, nor any timing. The worker
        side gets the matching "Delegation from ..." message, so BOTH chats carry
        the hand-off.
        """
        if not coord_sid or not subs:
            return
        srv = _srv()
        lines = []
        for s in sorted(subs.values(), key=lambda x: subjob_num(x.get("id"))):
            a = roster.get(s["agent"], {})
            # JAG-330: show the DECLARED order in the master's chat (who waits for whom).
            dep = (" [after %s]" % ", ".join(s.get("deps") or [])) if s.get("deps") else ""
            lines.append("%s → %s (%s) [session %s]: %s%s"
                         % (s["id"], s["agent"], a.get("name") or "",
                            a.get("session") or "?", (s["assignment"] or "").strip()[:160], dep))
        try:
            csess = srv.get_or_create_session(coord_sid)
            srv.persist_inject(
                csess, "delegation",
                "↳ Delegated %d subjob(s) of %s:\n%s\n"
                "Inspect any teammate's transcript with the `sessions` tool "
                "(sessions{action:'list'}, then sessions{action:'read', "
                "session:'<id>'}) to see why one is failing and help it."
                % (len(subs), jid, "\n".join(lines)))
        except Exception:  # noqa: BLE001 — the record must never break the run
            pass

    def _seed_coordinator_plan(self, coord_sid, jid, subs, roster):
        """JAG-333: the MASTER's task list = its own decomposition (the subjobs).

        Job turns are NEVER auto-planned (JAG-308), so historically the master ended up
        with NO plan and its panel looked empty. The harness seeds one todo node per
        subjob (tagged with the subjob id), so the master's persistent plan shows what
        it delegated and to whom — and the workers' subjobs map onto the same hierarchy.

        JAG-338: now that the coordinator MAY author its own plan, seeding is only a
        FALLBACK. If the master already wrote todos into this run's plan, keep them and
        do not duplicate the decomposition.
        """
        if not coord_sid or not subs:
            return
        try:
            from longrun.plan import taskgraph as tg
            with tg.GRAPH_LOCK:
                g = tg.ensure(coord_sid, session_id=coord_sid, goal=jid)
                if tg.plan_nodes(g):
                    return          # the master planned itself — do not duplicate it
                for s in sorted(subs.values(), key=lambda x: subjob_num(x.get("id"))):
                    a = roster.get(s.get("agent"), {})
                    label = "%s %s (%s): %s" % (
                        s["id"], s["agent"], a.get("name") or "",
                        (s.get("assignment") or "").strip()[:120] or "assigned")
                    _prev = g.get("subjob")
                    g["subjob"] = s["id"]
                    try:
                        tg.add_node(g, label, source="job")
                    finally:
                        g["subjob"] = _prev
                tg.save(g)
        except Exception:  # noqa: BLE001 — a convenience plan must never break the run
            pass

    def _sub_update(self, jid, sub_id, patch):
        """Patch one subjob in place (status/timing/result) — JAG-322."""
        def _fn(j):
            s = (j.get("subjobs") or {}).get(sub_id)
            if s is not None:
                s.update(patch)
        self._update(jid, _fn)

    def _coord_session(self, jid):
        """The coordinator agent's SESSION for a job (None when unresolved)."""
        try:
            from longrun.agent import agents as agents_mod
            aid = (self.get(jid) or {}).get("coordinator")
            if not aid:
                return None
            roster = {a["id"]: a for a in agents_mod.REGISTRY.list()["agents"]}
            return (roster.get(aid) or {}).get("session")
        except Exception:  # noqa: BLE001
            return None

    def _log_escalation(self, jid, aid, sid, sub_id, status, reason, retry):
        """JAG-337: record in BOTH chats that a subjob could not be finished.

        Paperclip rule: never sit silently on blocked work. The WORKER's chat gets the
        "returning it" note; the COORDINATOR's chat gets the "it came back to you" note.
        Without these the ball silently passed to the master with no trace.
        Both notes go through `record_handoff` (same words as before) so each
        carries a delivery receipt (stored/delivered/replied).
        """
        record_handoff(jid, sub_id, sid,
                       "\u21a9 returning subjob %s to the coordinator%s\n%s"
                       % (sub_id or "-", " (retrying)" if retry else "",
                          reason or "-"),
                       "escalation")
        csid = self._coord_session(jid)
        if not csid:
            return
        # 2026-12-08 (job J122.1; handoffs c1ab8b8d11/7c4ab351c7 at ts 1796764256):
        # when the worker IS the coordinator the SAME chat received the note twice —
        # once as "returning it", once as "it came back to you". One guard, after the
        # worker note: there is no second chat to notify.
        if csid == sid:
            return
        head = ("\u21a9 %s (%s) could not finish subjob %s%s" %
                (aid, status, sub_id or "-", " \u2014 retrying" if retry else " \u2014 BACK TO YOU"))
        record_handoff(jid, sub_id, csid, "%s\n%s" % (head, reason or "-"),
                       "escalation")

    def _parked_reply(self, sid, subjob):
        """The resumed parked turn's reply, anchored on its own subjob message."""
        try:
            from longrun.core import server as _srv
            msgs = (_srv.load_session(sid) or {}).get("messages") or []
        except Exception:  # noqa: BLE001 — an unreadable session is "no reply"
            return ""
        tail = self._turn_tail(msgs, 0, "", subjob)
        return self._best_reply(tail) or ""

    def _one_parked(self, jid, aid, sid, sub_id):
        """Wait on a PARKED child's durable state and conclude its subjob ONCE.

        A park is a suspension of the ONE entity (mandate 2027-01-01): the child's
        parked turn is continued by boot (`inflight.recover`); this watcher only
        READS the durable state (subjob row + child turnstate) — never re-delivers,
        never retries on its own. When the child's turn reaches a terminal state the
        subjob is concluded through the SAME `receipts.subjob_transition` the live
        worker writes, so the conclusion happens once whichever lane gets there.
        """
        if not sub_id:
            return
        try:
            while True:
                st = receipts.subjob_state(jid, sub_id)
                if not st or st in receipts.STATE_TERMINAL:
                    return
                if _drain_requested():
                    return                  # stopping: boot re-arms this watcher
                if not sid:
                    receipts.subjob_transition(jid, sub_id, "failed",
                                               "parked child has no session")
                    return
                if _turn_parked(sid):
                    time.sleep(0.25)
                    continue
                try:
                    from longrun.core import events as _ev
                    if _ev.session_active(sid):
                        time.sleep(0.25)
                        continue
                except Exception:  # noqa: BLE001 — a liveness probe is best-effort
                    pass
                out = self._parked_reply(sid, sub_id)
                turn_status, reason = parse_status(out)
                if turn_status is None:
                    steps = open_steps(sid)
                    turn_status = "BLOCKED" if steps else "DONE"
                    if steps:
                        reason = ("%d open step(s): %s"
                                  % (len(steps), "; ".join(steps[:5])))
                if turn_status == "DONE":
                    self._update(jid, lambda j: j.setdefault("runs", {}).__setitem__(
                        aid, {"state": "done", "result": out,
                              "ended": round(time.time(), 3)}))
                    receipts.subjob_transition(jid, sub_id, "done",
                                               "parked turn resumed and finished",
                                               result=out)
                else:
                    err = reason or "worker did not finish"
                    self._update(jid, lambda j, _err=err: j.setdefault(
                        "runs", {}).__setitem__(
                        aid, {"state": "failed", "error": _err, "result": out,
                              "ended": round(time.time(), 3)}))
                    receipts.subjob_transition(jid, sub_id, "failed",
                                               "parked turn resumed and failed",
                                               error=err, result=out)
                    self._log_escalation(jid, aid, sid, sub_id, turn_status, err,
                                         retry=False)
                return
        except Exception:  # noqa: BLE001 — a watcher must never kill the job thread
            return

    def _one(self, jid, aid, sid, msg, model, sub_id=None, sender=None):
        """BUG-13 (2026-12-01): the worker thread body must NEVER die silently.

        `_one_impl` opens with two UNGUARDED store writes (`runs[aid] = running`,
        then the subjob row). The thread target runs detached (`Thread.join` never
        re-raises), so a raising write — disk-full / permission on the shared jobs
        store — killed the thread, wrote NO run row, and `_run`'s `failed` list
        (built from `runs`/`subjobs`) saw nothing: the job closed `done` as if the
        worker had RUN. Silent lost work. Guard the body: a failure while starting
        the worker records it as `failed` (best effort — the store itself may be
        what failed) so the loss is visible and the job closes `partial`, not `done`.
        """
        try:
            return self._one_impl(jid, aid, sid, msg, model, sub_id, sender)
        except Exception as _e:  # noqa: BLE001 — a detached thread has no caller
            err = "worker %s never finished: %s" % (aid, _e)
            try:
                self._update(jid, lambda j, _err=err: j["runs"].__setitem__(
                    aid, {"state": "failed", "error": _err, "result": "",
                          "ended": round(time.time(), 3)}))
            except Exception:  # noqa: BLE001 — the store may be the thing that failed
                pass
            if sub_id:
                try:
                    receipts.subjob_transition(jid, sub_id, "failed",
                                               "worker crashed", error=err)
                except Exception:  # noqa: BLE001
                    pass
            return None

    def _one_impl(self, jid, aid, sid, msg, model, sub_id=None, sender=None):
        """Run ONE worker's subjob with bounded RETRY + explicit ESCALATION (JAG-337).

        Paperclip rule: never sit silently on blocked work. A worker that does not finish
        (declares `STATUS: BLOCKED`/`FAILED`, or leaves OPEN steps) is RETRIED up to
        `limits: job_retries` extra times; if it still cannot finish, the subjob is
        marked `failed` (NEVER `done`) and the handoff is RECORDED IN BOTH CHATS.
        """
        self._update(jid, lambda j: j["runs"].__setitem__(
            aid, {"state": "running", "started": round(time.time(), 3)}))
        if sub_id:
            receipts.subjob_transition(jid, sub_id, "working", "dispatch",
                                       started=round(time.time(), 3))
        attempts = 1 + job_retries()
        cur, out, status, reason = msg, "", None, ""
        fatal = False
        # 2026-12-12: a worker turn must be VISIBLE in the chat that launched the job
        # (see `httpapi.parent_bridge`). `assigned_by` names the launching AGENT; the
        # bridge needs its SESSION, so resolve it ONCE per worker. No assigner (a
        # coordinator-planned job, a routine) => `parent_event` stays None and this
        # whole path is byte-identical to before.
        _parent_ev = None
        # 2026-12-12 (5bf3dab97900): `job` is NOT a parameter of `_one_impl` and
        # nothing in this module binds it — it was a FREE variable. Line 2393 read
        # it INSIDE the `except` guard, so the bridge silently never built; the
        # trace below read it OUTSIDE any guard, so `NameError: name 'job' is not
        # defined` escaped the worker body and `_one` (the BUG-13 guard) recorded
        # `worker <aid> never finished: name 'job' is not defined`: EVERY delegated
        # worker died before its first turn and the job closed `partial`. Read the
        # record ONCE, here, from the store this method already speaks to.
        _job_rec = {}
        try:
            _job_rec = self.get(jid) or {}
        except Exception:  # noqa: BLE001 — a failed read is "no assigner", not a crash
            _job_rec = {}
        # 2026-12-12: initialised BEFORE the try so the trace below can never
        # name an unbound local (a NameError there was swallowed too).
        _by_rec, _psid = {}, ""
        try:
            from longrun.agent import agents as _agmod
            _by_rec = _agmod.REGISTRY.resolve(_job_rec.get("assigned_by") or "") or {}
            _psid = str(_by_rec.get("session") or "").strip()
            if _psid and _psid != sid:
                from longrun.core import httpapi as _httpapi_mod
                _parent_ev = _httpapi_mod.parent_bridge(
                    _psid, agent=sid, subjob=sub_id, job=jid)
        except Exception:  # noqa: BLE001 — a bridge must never fail the job
            _parent_ev = None
        _bridge_trace(
            "%s jid=%s sid=%s assigned_by=%r resolved=%r psid=%r parent_ev=%s"
            % (time.strftime("%H:%M:%S"), jid, sid, _job_rec.get("assigned_by"),
               bool(_by_rec), _psid, "YES" if _parent_ev else "NO"))
        # JAG-465: the dispatcher's SESSION id rides the delegated turn so the
        # worker's chat links back to the exact dispatch card. `sender` (the
        # label) can never build that link; only the session id can. Skipped
        # when it names no session or the worker's OWN session — a self-link is
        # meaningless.
        _sender_sid = _psid if (_psid and _psid != sid) else ""
        # 2026-12-31: a drain (systemctl restart / stop) OWNS the continuation —
        # `reconcile()` re-arms the job on boot. Starting a turn now would only park
        # at the boundary (0 iterations) and show up as a spurious `TURN.0.0s` beside
        # the boot delivery (the live J91.1 double-dispatch). Defer SILENTLY: the run
        # and subjob stay `running`, exactly the state `reconcile()` revives.
        if _drain_requested():
            return
        # 2027-01-01 (operator): a schedule-only resident (the Doc Keeper)
        # never takes a DELEGATED turn — other agents kept delegating
        # "DOC KEEPER ROUND" subjobs to it all day (19 turns, none of them
        # the scheduled round). The subjob closes FAILED here, before any
        # turn starts, with the refusal as its error: the assigner reads
        # exactly why, and no retry can change it. Policy owner:
        # `orchestrate.doc_keeper.refusal_for` (the inbox door enforces the
        # same policy for sessions.send / agentcall).
        _dk_refusal = None
        try:
            from longrun.orchestrate import doc_keeper as _dk
            _dk_refusal = _dk.refusal_for(sid, "agent")
        except Exception:  # noqa: BLE001 — the guard must never break a job
            _dk_refusal = None
        if _dk_refusal:
            self._update(jid, lambda j, _err=_dk_refusal: j["runs"].__setitem__(
                aid, {"state": "failed", "error": _err, "result": "",
                      "ended": round(time.time(), 3)}))
            if sub_id:
                receipts.subjob_transition(jid, sub_id, "failed",
                                           "doc-keeper refusal",
                                           error=_dk_refusal, result="")
            self._log_escalation(jid, aid, sid, sub_id, "BLOCKED",
                                 _dk_refusal, retry=False)
            return
        deferred = False
        turn_parked = False
        for attempt in range(1, attempts + 1):
            if _drain_requested():
                deferred = True
                break
            if sub_id:
                _owned, _receipt = receipts.claim_delivery(jid, sub_id, attempt)
                if not _owned:
                    # A second lane already owns THIS unit (job, subjob, attempt): a
                    # no-op with a receipt, never a second run.
                    deferred = True
                    try:
                        from longrun.core.events import publish as _publish
                        _publish("job.subjob.duplicate", job=jid, subjob=sub_id,
                                 attempt=attempt, receipt=_receipt)
                    except Exception:  # noqa: BLE001 — a receipt is observability, not control
                        pass
                    break
            try:
                out = self._run_agent(sid, cur, model=model, jid=jid,
                                      sender=sender, subjob=sub_id,
                                      sender_session=_sender_sid,
                                      parent_event=_parent_ev)
            except Exception as _e:  # noqa: BLE001
                out, status, reason = "", "FAILED", str(_e)
            else:
                turn_parked = _turn_parked(sid)
                if _error_turn(out):
                    # The turn ended in the harness error record (provider 500,
                    # timeout): that is a FAILED subjob, never a deliverable.
                    status = "FAILED"
                    reason = "turn error: %s" % (_error_reason(out) or "provider error")
                else:
                    status, reason = parse_status(out)
                    steps = open_steps(sid)
                    if status is None:
                        status = "BLOCKED" if steps else "DONE"
                        if steps:
                            reason = "%d open step(s): %s" % (len(steps), "; ".join(steps[:5]))
            if status == "DONE":
                break
            if _drain_requested() or turn_parked:
                # The turn PARKED (the shutdown boundary, or a wait that suspended
                # at the boundary): a park is a STATE of the subjob, never a
                # closure — record it and do NOT retry (a retry would double the
                # lane; boot continues the parked turn and concludes it ONCE).
                deferred = True
                break
            # 2026-12-08: a PERMANENT refusal ends the attempts HERE. Only transient
            # classes (5xx / timeout / reset) reach the retry branch below; a fatal
            # one would fail identically and is already classified.
            if _fatal_turn(reason):
                fatal = True
                if sub_id:
                    receipts.subjob_transition(jid, sub_id, "failed", "fatal turn",
                                               error=reason, attempt=attempt)
                self._log_escalation(jid, aid, sid, sub_id, status, reason, retry=False)
                break
            if attempt < attempts:
                if sub_id:
                    receipts.subjob_transition(jid, sub_id, "working", "retrying",
                                               attempt=attempt, result=out, error=reason)
                self._log_escalation(jid, aid, sid, sub_id, status, reason, retry=True)
                cur = ("Resume subjob %s \u2014 your previous attempt did NOT finish (%s).\n"
                       "Finish the work now with your tools and end with a line "
                       "`STATUS: DONE`, or `STATUS: BLOCKED: <why>` if it is truly impossible."
                       % (sub_id or "-", reason or "incomplete"))
        if deferred:
            # The drain/park owns this turn: the subjob is PARKED (open, the receipt
            # stays), so boot continues the same turn — zero redelivery and one
            # conclusion. A drain requested BEFORE any turn parked leaves `running`
            # untouched for `reconcile()` to revive.
            if sub_id and (turn_parked or _drain_requested()):
                receipts.subjob_transition(jid, sub_id, "parked",
                                           "turn parked at shutdown boundary")
            return
        if status == "DONE":
            self._update(jid, lambda j: j["runs"].__setitem__(
                aid, {"state": "done", "result": out, "ended": round(time.time(), 3)}))
            if sub_id:
                receipts.subjob_transition(jid, sub_id, "done", "turn done", result=out)
            return
        err = reason or "worker did not finish"
        self._update(jid, lambda j, _err=err: j["runs"].__setitem__(
            aid, {"state": "failed", "error": _err, "result": out,
                  "ended": round(time.time(), 3)}))
        if sub_id:
            receipts.subjob_transition(jid, sub_id, "failed", "turn failed",
                                       error=err, result=out)
        if not fatal:
            # A fatal refusal already logged its escalation when the loop broke —
            # logging again here would double the note in the same chat.
            self._log_escalation(jid, aid, sid, sub_id, status, err, retry=False)


JOBS = JobRegistry()

