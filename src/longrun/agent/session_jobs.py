#!/usr/bin/env python3
"""Session Jobs (SJ) — dependency-ordered subagents INSIDE one chat session.

An SJ is the in-session twin of the MULTI-SESSION job
(``longrun.orchestrate.jobs``): the session's agent declares ONE job (``SJ<n>``)
split into subjobs (``SJ<n>.<k>``), each handed to a subagent. A subjob may
declare ``deps`` on other subjobs of the same job, so the batch is DISPATCHED in
parallel but every subjob STARTS only when its dependencies finished, and then
receives their output as input (``## Input from dependencies``).

Deliberately SEGREGATED from the multi-session layer — different ids, different
store, different lifecycle — while REUSING the shared primitives instead of
duplicating them:

  * ids      ``SJ<n>`` / ``SJ<n>.<k>``          vs  ``J<n>`` / ``J<n>.<k>``
  * store    ``data/session_jobs/<sid>.json``   (own dir, dies with the session)
  * graph    ``longrun.util.dag``               (waves / ready / blockers_state)
  * workers  ``longrun.agent.subagent``         (spawn / collect, now durable)

Lifecycle: ``create`` → ``run`` (ready-queue scheduler, capped workers) →
``describe`` (model + REST introspection). ``delete(sid)`` is called by the
session-delete cascade in ``longrun.memory.stores.purge_session_artifacts``, so
an SJ never outlives the chat that created it.

**The ledger MUST NOT live in ``data/sessions/``.** The first version wrote
``data/sessions/<sid>.sj.json``: ``stores.list_sessions()`` globs that directory
for ``*.json`` and reads ``s["id"]``, so ONE SJ ledger raised ``KeyError: 'id'``
and the whole ``/api/sessions`` endpoint died with an empty response — the WebUI
showed "Sessions unavailable" (live, 2026-10-22). A per-session store gets its
OWN directory, exactly like graphs/runs/edits/threads.
"""
from __future__ import annotations

import os
import threading
import time

from longrun.util import dag
from longrun.util.paths import DATA_DIR

STORE_DIR = os.environ.get("LONGRUN_SJ_DIR") or os.path.join(DATA_DIR, "session_jobs")
TERMINAL = ("done", "error", "blocked")
_LOCK = threading.RLock()
# ed97c186abba: the moment this process loaded the module. A subjob row already `running`
# with a `started` older than this cannot have a worker HERE — the process that
# ran it is gone (restart / crash). The scheduler only ever picks `pending` rows,
# so such a row stayed `running` forever and its dependents sat until the deadlock
# breaker called them "dependency never satisfied".
_BOOT_TS = time.time()

# Hard bounds: an SJ is a batch of SUBAGENTS, so the model cannot ask for an
# unbounded fan-out by accident (a typo in `calls` would otherwise spawn 500
# children). 0 disables the guard (operator decision in config, not here).
MAX_SUBJOBS = 32


def _safe(ident):
    return "".join(c for c in str(ident or "") if c.isalnum() or c in "-_.")[:120]


def path_for(sid):
    """The SJ ledger of one session (the cascade deletes exactly this file)."""
    return os.path.join(STORE_DIR, _safe(sid) + ".json")


def _empty(sid):
    return {"sid": sid, "seq": 0, "jobs": {}, "subjobs": {}}


def _load(sid):
    from longrun.util.fswrite import read_json
    doc = read_json(path_for(sid), None)
    if not isinstance(doc, dict):
        return _empty(sid)
    doc.setdefault("sid", sid)
    doc.setdefault("seq", 0)
    doc.setdefault("jobs", {})
    doc.setdefault("subjobs", {})
    return doc


def _save(sid, doc):
    from longrun.util.fswrite import write_json
    os.makedirs(STORE_DIR, exist_ok=True)
    write_json(path_for(sid), doc)


def _publish(kind, **data):
    try:
        from longrun.core.events import publish
        publish(kind, **data)
    except Exception:  # noqa: BLE001 — an event must never break the scheduler
        pass


# ------------------------------------------------------------------ create ----
def _normalise(specs):
    """(labels, specs) with a stable label per subjob (``s1``..``sN`` fallback)."""
    out = []
    labels = []
    for i, raw in enumerate(specs or []):
        s = raw if isinstance(raw, dict) else {}
        label = str(s.get("label") or s.get("name") or ("s%d" % (i + 1))).strip()
        out.append(dict(s, label=label))
        labels.append(label)
    return labels, out


def create(sid, aim, subjobs, mode="parallel"):
    """Declare one Session Job. Returns ``{ok, job}`` or ``{ok: False, error}``.

    2026-11-28 (operator): the Session-Job brief is an AIM (a delegation brief),
    never the durable `/goal` objective of `plan/goal.py`.

    Validation (refusing is the point — a malformed plan must not run):
      * at least one subjob, at most ``MAX_SUBJOBS``;
      * labels unique and non-empty;
      * every ``deps`` entry names a declared label (or subjob id);
      * the dependency graph is acyclic.
    """
    if not sid:
        return {"ok": False, "error": "session id required"}
    specs = [s for s in (subjobs or []) if isinstance(s, dict)]
    if not specs:
        return {"ok": False, "error": "an SJ needs at least one subjob"}
    if len(specs) > MAX_SUBJOBS:
        return {"ok": False, "error": "an SJ may hold at most %d subjobs" % MAX_SUBJOBS}
    labels, specs = _normalise(specs)
    if len(set(labels)) != len(labels):
        return {"ok": False, "error": "duplicate subjob labels: %s" % ", ".join(labels)}
    known = set(labels)
    for s in specs:
        for d in (s.get("deps") or []):
            if str(d) not in known:
                return {"ok": False,
                        "error": "subjob %r depends on unknown %r" % (s["label"], d)}
    dep_map = {s["label"]: [str(d) for d in (s.get("deps") or [])] for s in specs}
    if dag.has_cycle(labels, dep_map):
        return {"ok": False, "error": "the subjob dependencies form a cycle"}
    with _LOCK:
        doc = _load(sid)
        n = int(doc.get("seq") or 0) + 1
        doc["seq"] = n
        jid = "SJ%d" % n
        now = round(time.time(), 3)
        ids = {}
        for k, s in enumerate(specs, start=1):
            ids[s["label"]] = "%s.%d" % (jid, k)
        order = [ids[s["label"]] for s in specs]
        for s in specs:
            sub_id = ids[s["label"]]
            doc["subjobs"][sub_id] = {
                "id": sub_id, "job": jid, "label": s["label"],
                "aim": str(s.get("aim") or s.get("goal") or s.get("detail") or "").strip(),
                "role": (str(s.get("role")).strip() or None) if s.get("role") else None,
                "worktree": (str(s.get("worktree")).strip() or None) if s.get("worktree") else None,
                "model": s.get("model") or None,
                "max_steps": _steps(s.get("max_steps")),
                # 2026-12-31 (autodebug 20261231-1118): a batched subagent carries
                # the durable-goal opt-in too — dropping it here silently turned a
                # goal_mode child into a plain brief. STRICT parse (one helper):
                # the string "false"/"0" must NOT enable the goal loop.
                "goal_mode": _gm_flag(s.get("goal_mode")),
                "deps": [ids[str(d)] for d in (s.get("deps") or [])],
                "input_from": (str(s.get("input_from")).strip()
                               if s.get("input_from") else None),
                # Operator (2026-12-17): a subjob may RECALL an existing child
                # instead of spawning a fresh one — `subagent_id` (alias `recall`)
                # names the child whose thread it continues. Distinct from the
                # `subagent_id` RESULT field set below when the child starts.
                "recall_id": (str(s.get("subagent_id") or s.get("recall")).strip()
                              or None)
                if (s.get("subagent_id") or s.get("recall")) else None,
                "status": "pending", "subagent_id": None, "result": None,
                "error": None, "created": now, "started": None, "ended": None,
            }
        doc["jobs"][jid] = {
            "id": jid, "n": n, "sid": sid, "aim": str(aim or "")[:500],
            "mode": str(mode or "parallel"), "status": "created",
            "order": order, "labels": ids, "created": now,
            "started": None, "ended": None,
        }
        _save(sid, doc)
        job = doc["jobs"][jid]
    _publish("sj.created", session=sid, job=jid, subjobs=order)
    return {"ok": True, "kind": "session", "job": jid, "session": sid,
            "subjobs": order,
            "labels": {v: k for k, v in ids.items()}, "record": job}


def _gm_flag(v):
    """The ONE strict parser of the `goal_mode` opt-in (subagent.goal_mode_flag)."""
    return goal_mode_flag(v)


def goal_mode_flag(v):
    """PUBLIC seam for the strict `goal_mode` parse (agent.py must not reach into
    a private name across modules — guardrail 706ef75d1914 C1)."""
    try:
        from longrun.agent import subagent as _sub
        return _sub.goal_mode_flag(v)
    except Exception:  # noqa: BLE001 — an import hiccup must not flip the flag
        return v is True


def _steps(raw):
    """The subjob's step cap: its own value, else the configured child budget."""
    try:
        n = int(raw)
    except (TypeError, ValueError):
        from longrun.agent import subagent as _sub
        return max(1, _sub.default_steps())
    return max(1, n)


# -------------------------------------------------------------------- run ----
def _input_block(doc, spec):
    """The `## Input from dependencies` block for one subjob ("" when none)."""
    deps = spec.get("deps") or []
    if not deps:
        return ""
    labels = (doc.get("jobs", {}).get(spec.get("job"), {}) or {}).get("labels") or {}
    src = spec.get("input_from")
    if src is None:
        src = list(deps)
    elif isinstance(src, (list, tuple)):
        src = [str(x) for x in src]
    else:
        src = [str(src)]
    blocks, missing = [], []
    for x in src:
        sub_id = labels.get(x, x)
        dep = (doc.get("subjobs") or {}).get(sub_id)
        if dep and dep.get("status") == "done" and str(dep.get("result") or "").strip():
            blocks.append("### %s\n%s" % (x, str(dep["result"]).strip()))
        else:
            missing.append(x)
    if not blocks and not missing:
        return ""
    out = "\n\n## Input from dependencies\n"
    if blocks:
        out += "\n\n".join(blocks)
    if missing:
        out += ("\n\n(no usable output from: %s — proceed from the task alone)"
                % ", ".join(missing))
    return out


def run(sid, job_id=None, hook=None, spawn_fn=None, collect_fn=None,
        cap=None, timeout=None, on_event=None, resume_fn=None):
    """Run (or resume) one SJ: parallel, dependency-ordered.

    ``hook(kind, spec)`` is called with ``kind`` in ``{"start", "done"}`` so the
    caller (the chat loop) can emit its cards without this module knowing about
    the chat. ``spawn_fn``/``collect_fn`` default to the real subagent layer and
    are injectable so the scheduler is testable without a model.

    JAG-662: ``on_event`` is the PARENT's emitter. Without it a batched child
    emitted `tool.call`/`agent.thought` with only `run=<child>` and no session, and
    the live transcript DROPS every such frame (it paints frames carrying a
    session) — so a batched subagent stayed a flat row in the chat while a single
    subagent showed its nested activity. Passed through to `spawn`, which tags
    each child frame with the child id + parent and sends it on this emitter.

    A subjob starts only when every dependency reached ``done``; a dependency
    that ended in ``error``/``blocked`` fails it as ``blocked`` with the reason
    (never an infinite wait). Returns the combined observation text plus the
    per-subjob records.
    """
    if not sid:
        return {"ok": False, "error": "session id required"}
    if spawn_fn is None or collect_fn is None or resume_fn is None:
        from longrun.agent import subagent as _sub
        spawn_fn = spawn_fn or _sub.spawn
        collect_fn = collect_fn or _sub.collect
        # Operator (2026-12-17): a subjob with a `recall_id` re-calls an existing
        # child (same thread) instead of spawning; this is that entry point.
        resume_fn = resume_fn or _sub.resume
    if cap is None:
        cap = _worker_cap()
    with _LOCK:
        doc = _load(sid)
        job = _pick(doc, job_id)
        if not job:
            return {"ok": False, "kind": "session",
                    "error": ("no such SJ: %s" % job_id) if job_id
                             else "no SJ to run in this session"}
        job_id = job["id"]
        # ed97c186abba: reap the subjobs a DEAD process left `running`. They cannot have a
        # worker here (nothing re-spawns a non-pending row), so mark them failed
        # with the reason — the dependents then block loudly instead of hanging.
        reaped = []
        for _sid_row, _s in (doc.get("subjobs") or {}).items():
            if _s.get("job") != job_id or _s.get("status") != "running":
                continue
            try:
                _started = float(_s.get("started") or 0)
            except (TypeError, ValueError):
                _started = 0.0
            if _started >= _BOOT_TS:
                continue          # started by THIS process — a live worker
            _s["status"] = "failed"
            _s["error"] = ("interrupted by restart — this subjob was running when the "
                           "service restarted; re-run the batch")
            _s["ended"] = round(time.time(), 3)
            reaped.append(_sid_row)
        job["status"] = "running"
        job["started"] = job.get("started") or round(time.time(), 3)
        _save(sid, doc)
    _publish("sj.running", session=sid, job=job_id)
    for _rid in reaped:
        # Visible in the feed: a subjob did not "finish", it was orphaned by a restart.
        _publish("sj.subjob.done", session=sid, job=job_id, subjob=_rid, status="failed")

    running = []      # subjob ids currently in flight, FIFO
    while True:
        with _LOCK:
            doc = _load(sid)
            subs = doc["subjobs"]
            # 1) fail every pending subjob whose dependency can never succeed
            for sub_id, s in subs.items():
                if s.get("job") != job_id or s.get("status") != "pending":
                    continue
                _done, failed = dag.blockers_state(
                    s.get("deps") or [],
                    {k: v.get("status") for k, v in subs.items()},
                    missing_ok=False)
                if failed:
                    s["status"] = "blocked"
                    s["error"] = "dependency failed: %s" % ", ".join(failed)
                    s["ended"] = round(time.time(), 3)
            pending = [i for i in job["order"]
                       if subs[i].get("status") == "pending"]
            done_ids = [i for i, s in subs.items() if s.get("status") == "done"]
            if not pending and not running:
                _save(sid, doc)
                break
            # 2) spawn every ready subjob while a worker is free
            #
            # 2026-12-12: `cap` is the SAME `max_parallel` row `subagent.spawn`
            # reads, so a falsy cap means "no cap" here too (see `_worker_cap`).
            # `max(1, int(cap or 1))` silently turned 0 into ONE worker and
            # serialised a batch the panel advertised as unlimited.
            _cap_n = int(cap or 0)
            for sub_id in dag.ready(pending, {i: subs[i].get("deps") or [] for i in job["order"]},
                                    done_ids):
                if _cap_n > 0 and len(running) >= _cap_n:
                    break
                spec = subs[sub_id]
                aim = (spec.get("aim") or spec.get("goal") or "").strip() or "(no aim)"
                aim += _input_block(doc, spec)
                spec["status"] = "running"
                spec["started"] = round(time.time(), 3)
                _save(sid, doc)
                if hook:
                    hook("start", dict(spec, aim_prompt=aim))
                try:
                    # JAG-662: hand the child the PARENT's emitter. `spawn` tags each
                    # child frame with its id + parent run, and the chat's own `_emit`
                    # (httpapi.py:710) stamps `session`/`turn_id` on it — so the frame
                    # reaches the live transcript instead of being dropped for carrying
                    # no session (a batched child stayed a flat row with no activity).
                    #
                    # Operator (2026-12-17): a `recall_id` re-calls the SAME child
                    # (its own thread) via `resume_fn`; otherwise a fresh `spawn_fn`.
                    _recall = str(spec.get("recall_id") or "").strip()
                    # 2026-12-31: pass goal_mode ONLY when the subjob asked for it,
                    # so a plain batch subjob keeps the exact pre-existing call
                    # shape (injected spawn_fn/resume_fn stubs take no such kwarg).
                    _gm_kw = ({"goal_mode": True} if _gm_flag(spec.get("goal_mode"))
                              else {})
                    if _recall:
                        spawned = resume_fn(
                            _recall, aim, parent_run_id=sid,
                            max_steps=spec.get("max_steps") or _steps(None),
                            model=spec.get("model"),
                            depth=_depth(sid) + 1,
                            role=spec.get("role"),
                            worktree=spec.get("worktree"),
                            session=sid,
                            on_event=on_event, **_gm_kw) or {}
                    else:
                        spawned = spawn_fn(aim, parent_run_id=sid,
                                           max_steps=spec.get("max_steps") or _steps(None),
                                           model=spec.get("model"),
                                           depth=_depth(sid) + 1,
                                           role=spec.get("role"),
                                           worktree=spec.get("worktree"),
                                           session=sid,
                                           on_event=on_event, **_gm_kw) or {}
                except Exception as e:  # noqa: BLE001 — one item must not sink the SJ
                    spawned = {"subagent_id": None, "error": "spawn raised: %s" % str(e)[:200]}
                sub_agent = spawned.get("subagent_id")
                if not sub_agent:
                    spec["status"] = "error"
                    spec["error"] = str(spawned.get("error") or "spawn failed")
                    spec["ended"] = round(time.time(), 3)
                    _save(sid, doc)
                    if hook:
                        hook("done", dict(spec))
                    _publish("sj.subjob.done", session=sid, job=job_id,
                             subjob=sub_id, status="error")
                    continue
                spec["subagent_id"] = sub_agent
                _save(sid, doc)
                running.append(sub_id)
                _publish("sj.subjob.start", session=sid, job=job_id, subjob=sub_id)
            if not running:
                # Recomputed from the FRESH statuses: the list captured before the
                # spawn loop is stale by now (items just errored), and using it here
                # would overwrite a terminal subjob with a bogus "blocked".
                still = [i for i in job["order"] if subs[i].get("status") == "pending"]
                if not still:
                    _save(sid, doc)
                    break
                # break a deadlock (should not happen: cycles are refused at create)
                forced = still[0]
                subs[forced]["status"] = "blocked"
                subs[forced]["error"] = "dependency never satisfied"
                subs[forced]["ended"] = round(time.time(), 3)
                _save(sid, doc)
                if hook:
                    hook("done", dict(subs[forced]))
                continue
        # 3) collect one finished subjob (FIFO) and record its result
        sub_id = running.pop(0)
        with _LOCK:
            doc = _load(sid)
            spec = doc["subjobs"][sub_id]
        try:
            res = collect_fn(spec.get("subagent_id"), timeout=timeout) or {}
        except Exception as e:  # noqa: BLE001 — one bad child must not sink the SJ
            res = {"ok": False, "error": str(e)[:300]}
        ok = bool(res.get("ok"))
        out = (str(res.get("summary") or "").strip()
               or str(res.get("error") or "no summary"))
        # 2026-12-31 (autodebug 20261231-1118): a goal_mode child's VERDICT rides
        # the batch observation too — the parent must not have to poll a goal it
        # asked for in a batch (the single path already appends this line).
        _gv = res.get("goal") if isinstance(res.get("goal"), dict) else None
        if _gv is not None:
            _gm = _gv.get("missing")
            _gm = ([str(m) for m in _gm[:6]] if isinstance(_gm, list)
                   else ([str(_gm)] if _gm else []))
            out += ("\nGoal verdict: %s%s"
                    % ("VERIFIED" if _gv.get("verified") else "INCOMPLETE (not verified)",
                       (" — %s" % "; ".join(_gm)[:300]) if _gm else ""))
        # A child that SPUN produced nothing, so it cannot be a dependency. The
        # api_v02 no-progress guard ends such a run with status "done" +
        # termination "no_progress", which used to mark the subjob `done` and hand
        # the sentinel text ("no progress: 'note' repeated; concluding run") to
        # every dependent as if it were input (observed live, 2026-10-22: a child
        # of a spinning child spun too). Record it as a FAILURE instead, so golden
        # rule 3 blocks the dependents loudly. Cause of the spin is usually a long
        # or ambiguous child aim: keep child aims short and literal.
        if ok and str((res.get("result") or {}).get("termination") or "") == "no_progress":
            ok = False
            res = dict(res, error="no progress: the subagent spun and produced no "
                                  "usable output (keep child aims short and literal)")
        # 8adb84fd8b0c: ANY non-completed termination is the same defect family. A child
        # stopped at max_steps (or aborted) ends status "done" with a sentinel
        # summary, which used to be handed to every dependent as if it were input
        # (live 2026-11-09: a dependent worked "based on" a truncation). Record it
        # as a FAILURE so the dependency rule blocks the dependents loudly.
        if ok and str((res.get("result") or {}).get("termination") or "") not in ("", "completed"):
            ok = False
            res = dict(res, error="subagent truncated: termination=%s"
                                  % (res.get("result") or {}).get("termination"))
        with _LOCK:
            doc = _load(sid)
            spec = doc["subjobs"][sub_id]
            spec["status"] = "done" if ok else "error"
            spec["result"] = out[:8000]
            spec["goal_verdict"] = _gv
            spec["error"] = None if ok else str(res.get("error") or "failed")[:500]
            spec["ended"] = round(time.time(), 3)
            _save(sid, doc)
            snapshot = dict(spec)
        if hook:
            hook("done", snapshot)
        _publish("sj.subjob.done", session=sid, job=job_id, subjob=sub_id,
                 status=snapshot["status"])

    with _LOCK:
        doc = _load(sid)
        job = doc["jobs"].get(job_id) or {}
        order = job.get("order") or []
        stats = [doc["subjobs"][i].get("status") for i in order]
        if stats and all(s == "done" for s in stats):
            final = "done"
        elif any(s == "done" for s in stats):
            final = "partial"
        else:
            final = "error"
        job["status"] = final
        job["ended"] = round(time.time(), 3)
        _save(sid, doc)
        view = describe(sid, job_id)
    _publish("sj.done", session=sid, job=job_id, status=final)
    text = _render_text(view)
    return {"ok": final == "done", "kind": "session", "job": job_id,
            "status": final,
            "subjobs": view.get("jobs", [{}])[0].get("subjobs", []) if view.get("jobs") else [],
            "text": text}


def _pick(doc, job_id):
    jobs = doc.get("jobs") or {}
    if job_id and job_id in jobs:
        return jobs[job_id]
    if job_id and not str(job_id).strip().upper().startswith("SJ"):
        # 2026-11-20: an explicit NON-SJ id (a team job `J<n>`, a team subjob
        # `J<n>.<k>`, or garbage) must never be answered with the newest Session
        # Job. The same `"job"` key exists in both layers, so silently resolving
        # a foreign id here made `self.sj {job:"J21"}` impersonate unrelated
        # in-chat work. SJ-shaped unknown ids keep the legacy fallback (72e626dcba52 T11,
        # e68b7f7dd7cb T4); anything else means "no such SJ".
        return None
    open_jobs = [j for j in jobs.values()
                 if j.get("status") not in ("done", "error", "partial")]
    if open_jobs:
        return sorted(open_jobs, key=lambda j: j.get("n") or 0)[-1]
    if jobs:
        return sorted(jobs.values(), key=lambda j: j.get("n") or 0)[-1]
    return None


def _depth(sid):
    try:
        from longrun.agent import subagent as _sub
        return _sub.depth_of(sid)
    except Exception:  # noqa: BLE001
        return 0


def _worker_cap():
    """The parallel-subagent cap: config/subagents.yaml `max_parallel`, 0 = no cap.

    2026-12-12 (measured defect): TWO readers of this ONE row disagreed about
    what `0` means. `subagent.spawn` tests `if _cap and running_count() >= _cap`
    and the WebUI label promises "0 = no cap", but this function returned 1 and
    `run()` forced `max(1, int(cap or 1))` — so a stored 0 serialised every batch
    through a SINGLE worker while the panel advertised no limit. The operator's
    overlay carried `max_parallel: 0` and every parallel delegation ran one child
    at a time.

    One meaning, the one `subagent.spawn`, the panel label and the neighbouring
    `max_per_run` row already document: 0 (or a negative) = NO CAP, returned as 0
    so the caller's truthiness test skips the gate exactly as `spawn` does. The
    batch is still bounded by `max_per_run` (LIVE children per parent) and by the
    shipped `8` whenever the row is absent.
    """
    try:
        from longrun.agent import subagent as _sub
        n = int((_sub.load_cfg() or {}).get("max_parallel") or 0)
        return n if n > 0 else 0
    except Exception:  # noqa: BLE001
        return 4


# --------------------------------------------------------------- reporting ----
def describe(sid, job_id=None, max_result=600):
    """The SJ graph as a plain dict (the model view AND the REST payload)."""
    doc = _load(sid)
    jobs = doc.get("jobs") or {}
    chosen = [_pick(doc, job_id)] if job_id else sorted(
        jobs.values(), key=lambda j: j.get("n") or 0, reverse=True)
    out = []
    for job in chosen:
        if not job:
            continue
        subs = []
        for sub_id in job.get("order") or []:
            s = (doc.get("subjobs") or {}).get(sub_id) or {}
            subs.append({
                "id": sub_id, "label": s.get("label"),
                "status": s.get("status"), "deps": s.get("deps") or [],
                "subagent_id": s.get("subagent_id"),
                "result": (str(s.get("result"))[:max_result]
                           if s.get("result") else None),
                "error": s.get("error"),
            })
        out.append({"kind": "session", "id": job.get("id"),
                    "aim": job.get("aim") or job.get("goal"),
                    "status": job.get("status"), "created": job.get("created"),
                    "ended": job.get("ended"), "subjobs": subs})
    # 2026-11-20: self-describing payload. SJ is the in-chat subagent ledger —
    # NOT a team job (J<n>, /api/jobs); it is never dispatched and is read-only
    # from every surface. `read_only` is stated here so a consumer cannot
    # mistake the route for a control door.
    return {"ok": True, "kind": "session", "read_only": True, "session": sid,
            "jobs": out, "file": _rel(path_for(sid))}


def _rel(path):
    """The repo-relative path of the ledger (the WebUI opens these in the editor)."""
    try:
        from longrun.util.paths import REPO_ROOT
        return os.path.relpath(path, REPO_ROOT).replace("\\", "/")
    except Exception:  # noqa: BLE001
        return path


def _render_text(view):
    """The combined observation the chat loop injects as the next step."""
    lines = []
    for job in view.get("jobs") or []:
        lines.append("Session job %s (%s) — %d subjob(s)."
                     % (job.get("id"), job.get("status"),
                        len(job.get("subjobs") or [])))
        for s in job.get("subjobs") or []:
            deps = (" deps=%s" % ",".join(s.get("deps") or [])) if s.get("deps") else ""
            lines.append("\n### %s %s%s%s\n%s"
                         % (s.get("id"), s.get("label") or "", deps,
                            " [" + str(s.get("status")).upper() + "]",
                            s.get("result") or s.get("error") or "(no output)"))
    lines.append("\nContinue: use the results, call the next tool, or report.")
    return "\n".join(lines)


def delete(sid):
    """Delete one session's SJ ledger — part of the session-delete cascade."""
    if not sid:
        return []
    p = path_for(sid)
    try:
        if os.path.isfile(p):
            os.remove(p)
            return ["sj:" + os.path.basename(p)]
    except OSError:
        pass
    return []
