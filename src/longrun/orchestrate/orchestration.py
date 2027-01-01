"""HTTP surface for the Agents & Jobs model (JAG-287).

Routed from `api_v02.handle` (one delegation line), so it adds no new hook to the
server. Routes:
  GET    /api/agents            list designated agents
  GET    /api/agents/tree       the org chart (reports_to)
  GET    /api/agents/<sid>/chain  chain of command (agent -> manager -> root)
  GET    /api/agents/<sid>      delete-guards for a session
  POST   /api/agents            designate a session as an agent
  DELETE /api/agents/<sid>      un-designate (release) — blocked if it has reports
  GET    /api/jobs              list jobs (JN)
  GET    /api/jobs/<id>         one job
  POST   /api/jobs              create a job (optional blocked_by: [JN])
  POST   /api/jobs/<id>/dispatch  run it (coordinator + workers, dependency waves)
  POST   /api/jobs/<id>/comment   e5e95e78dede: append to a job's discussion thread
  POST   /api/jobs/wake         release blocked jobs whose blockers are done
  DELETE /api/jobs/<id>         remove a job (refused while running)
  GET    /api/roles?session=    the session's ROLE.md (any session)
  POST   /api/roles             set {session, text} (empty text clears it)
  POST   /api/roles/restore     set {session} -> the seed body THIS REPO carries
  DELETE /api/roles?session=    remove the session's ROLE.md
  POST   /api/teams/<tid>/reset    team bulk: reset every member session (chat+tasks)
  POST   /api/teams/<tid>/compact  team bulk: compact every member session
  POST   /api/teams/<tid>/drop-old-plans  team bulk: delete every plan below
         the current one in every member session (transcripts untouched)
  POST   /api/teams/<tid>/delete-sessions  8b6ff15dc187: REAL delete of every member
         session AND its agent (the one delete cascade)
  POST   /api/teams/__none__/<action>  8b6ff15dc187: the SAME bulk engine over the
         "No team" bucket (every session with no team membership): reset,
         compact, drop-old-plans — plus delete-sessions, the REAL delete of
         every bucket session AND its agent through the full cascade
"""
from longrun.agent import agents as agents_mod
from longrun.orchestrate import teams as teams_mod
from longrun.util.dataio import json_body as _body


def _json(handler, code, obj):
    handler._send(code, obj)
    return True


def _is(path, base):
    return path == base or path.startswith(base + "/")


def _aid_of(reg, ref):
    """Resolve a member reference (``A3`` or a session id) to an agent id."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    if ref[:1].upper() == "A" and ref[1:].isdigit():
        return ref.upper()
    a = reg.resolve(ref)
    return a["id"] if a else None


def member_aid(reg, ref):
    """Resolve a TEAM-MEMBER reference to an agent id; designate a plain session.

    JAG-2.4: Control ▸ AGENTS lists EVERY session (the same roster as the Sessions
    page), so a membership request may name a chat that was never designated. Rather
    than dead-ending with "agent or session required", designate it on the spot (its
    session title becomes the agent name when that name is free) and use the new id.

    Returns ``(aid, error)`` — exactly one of them is None.
    """
    aid = _aid_of(reg, ref)
    if aid:
        return aid, None
    sid = str(ref or "").strip()
    if not sid:
        return None, "agent or session required"
    try:
        from longrun.core import server as _srv
        sess = _srv.load_session(sid) or {}
    except Exception:  # noqa: BLE001 — a session lookup must never 500 the route
        sess = {}
    if not sess:
        return None, "unknown session: %s" % sid
    made = reg.designate(sid, name=str(sess.get("title") or "").strip()[:80] or None)
    if not made.get("ok"):
        made = reg.designate(sid)   # a title collision must not block the assignment
    aid = (made.get("agent") or {}).get("id")
    if not aid:
        return None, made.get("error") or "could not designate the session"
    return aid, None


def _member_row(reg, aid):
    a = reg.by_id(aid) or {}
    # 2026-12-10: the WHEN-TO-CALL trigger rides with the team roster too — a
    # boss reading its team (not just the org subtree) gets the same delegation
    # router line the prompt block carries. Missing/empty stays absent (None).
    return {"id": aid, "name": a.get("name") or aid, "session": a.get("session"),
            "role": a.get("role"), "reports_to": a.get("reports_to"),
            "trigger": a.get("trigger") or None}


def _team_payload(t, reg):
    """A team plus its members resolved to agent rows (JAG-339)."""
    out = dict(t)
    out["members"] = list(t.get("members") or [])
    out["member_rows"] = [_member_row(reg, m) for m in out["members"]]
    return out


def _bulk_apply(sids, action):
    """Apply ONE bulk action to an EXPLICIT list of sessions (JAG-482 engine).

    `reset`   -> ``stores.clear_session``: wipe the transcript, the tool cards,
                 the harness injects and the task graph. The session, its agent
                 and its ROLE.md stay — nothing is deleted.
    `compact` -> ``httpapi.compact_session`` (the MANUAL policy, identical to the
                 single-session "compact now" action): summarise the old half of
                 the transcript so the context actually shrinks.
    `drop-old-plans` -> ``taskgraph.drop_old_plans`` per session: delete every
                 plan below the current one, keep current work, transcripts
                 untouched. "Everything" stays `reset`.

    The sessions are ACTUAL backend sessions; one session failing never aborts
    the batch, it is reported per session in ``results``. 8b6ff15dc187: this is the ONE
    engine — a team route and the "No team" bucket route both resolve their
    session list first and land here, so the two surfaces cannot drift.
    """
    from longrun.core import httpapi as httpapi_mod
    from longrun.memory import stores as stores_mod
    from longrun.plan import taskgraph as taskgraph_mod
    results = []
    for sid in sids:
        try:
            if action == "compact":
                results.append({"session": sid,
                                "result": httpapi_mod.compact_session(sid, origin="manual")})
            elif action == "drop-old-plans":
                results.append({"session": sid,
                                "result": taskgraph_mod.drop_old_plans(sid)})
            else:
                stores_mod.clear_session(sid)
                results.append({"session": sid, "ok": True})
        except Exception as exc:  # noqa: BLE001 — one bad session must not abort the batch
            results.append({"session": sid, "error": str(exc)})
    return {"ok": True, "action": action,
            "sessions": sids, "count": len(sids), "results": results}


def no_team_sessions(reg):
    """8b6ff15dc187: the session ids of the "No team" bucket — the SAME set the Sessions
    rail and the Control deck group under ``__none__``.

    A session is in the bucket when its agent record is missing or carries no
    team membership (``teams_for`` resolves memberships from the teams registry,
    so a deleted team never counts). The pinned system sessions are never in
    scope: ``architect`` is permanent and ``delete_session`` refuses it anyway.
    """
    skip = set(agents_mod.PINNED_AGENT_IDS)
    have_team = set()
    for a in reg.list().get("agents", []):
        sid = a.get("session")
        if sid and (a.get("teams") or []):
            have_team.add(sid)
    from longrun.memory import stores as stores_mod
    out = []
    for s in stores_mod.list_sessions():
        sid = (s or {}).get("id")
        if sid and sid not in skip and sid not in have_team:
            out.append(sid)
    return sorted(out)


def _bulk_delete_sessions(sids):
    """8b6ff15dc187: DELETE every listed session through the ONE cascade
    (``httpapi.delete_session``): abort a running turn, purge the artifacts,
    release the agent — jobs scrubbed, routines deleted, team links dropped,
    reports re-parented to nobody. The same end state as deleting each session
    by hand from the rail; one session failing never aborts the batch."""
    from longrun.core import httpapi as httpapi_mod
    results, deleted = [], 0
    for sid in sids:
        try:
            res = httpapi_mod.delete_session(sid)
            if res.get("ok"):
                deleted += 1
                results.append({"session": sid, "ok": True})
            else:
                results.append({"session": sid,
                                "error": res.get("error") or "delete failed"})
        except Exception as exc:  # noqa: BLE001 — one bad session must not abort the batch
            results.append({"session": sid, "error": str(exc)})
    return {"ok": True, "action": "delete-sessions", "sessions": sids,
            "count": len(sids), "deleted": deleted, "results": results}


def _team_bulk(tid, action, reg):
    """JAG-482: apply ONE action to EVERY session (= agent) of a team.

    8b6ff15dc187: the per-session engine lives in ``_bulk_apply`` (shared with the
    "No team" bucket route); this wrapper only resolves the team's members.
    """
    if not teams_mod.REGISTRY.get(tid):
        return {"ok": False, "error": "team not found"}
    sids, seen = [], set()
    for a in reg.agents_of_team(tid):
        sid = a.get("session")
        if sid and sid not in seen:
            seen.add(sid)
            sids.append(sid)
    out = (_bulk_delete_sessions(sids) if action == "delete-sessions"
           else _bulk_apply(sids, action))
    out["team"] = tid
    return out


def _teams(handler, method, path, qs, body, reg):
    """JAG-339: the /api/teams surface (CRUD + multi-team membership)."""
    R = teams_mod.REGISTRY
    if method == "GET":
        if path == "/api/teams":
            d = R.list()
            d["teams"] = [_team_payload(t, reg) for t in d["teams"]]
            # JAG-536: the icon picker renders from the ONE palette the backend
            # chooses from, so the UI can never offer an icon it would refuse.
            d["palette"] = teams_mod.palette()
            return _json(handler, 200, d)
        t = R.get(path[len("/api/teams/"):].split("/")[0])
        if not t:
            return _json(handler, 404, {"error": "team not found"})
        payload = _team_payload(t, reg)
        payload["agents"] = reg.agents_of_team(t["id"])
        return _json(handler, 200, payload)
    if method == "POST":
        data = _body(body)
        if path == "/api/teams":
            return _json(handler, 200, R.create(
                data.get("name"), symbol=data.get("symbol"), color=data.get("color"),
                description=data.get("description")))
        parts = path[len("/api/teams/"):].split("/")
        tid = parts[0]
        if tid == "__none__":   # 8b6ff15dc187: the No-team bucket is a SCOPE, not a team
            if len(parts) >= 2 and parts[1] == "delete-sessions":
                return _json(handler, 200, _bulk_delete_sessions(no_team_sessions(reg)))
            if len(parts) >= 2 and parts[1] in ("reset", "compact", "drop-old-plans"):
                return _json(handler, 200, _bulk_apply(no_team_sessions(reg), parts[1]))
            return _json(handler, 404, {"ok": False, "error": "unknown no-team action"})
        if len(parts) >= 2 and parts[1] == "members":
            # JAG-2.4: a plain session is designated on the spot (see member_aid).
            aid, err = member_aid(reg, data.get("agent") or data.get("session"))
            if err:
                return _json(handler, 400, {"ok": False, "error": err})
            if str(data.get("action") or "add").lower() == "remove":
                return _json(handler, 200, R.remove_member(tid, aid))
            return _json(handler, 200, R.add_member(tid, aid))
        if len(parts) >= 2 and parts[1] == "models":   # JAG-343: apply the model policy
            return _json(handler, 200, R.assign_models(
                tid, lead_model=data.get("lead_model"),
                member_model=data.get("member_model"),
                local_slots_n=data.get("local_slots")))
        if len(parts) >= 2 and parts[1] in ("reset", "compact", "drop-old-plans", "delete-sessions"):
            # JAG-482/28f2ba89bdb8: TEAM-WIDE bulk action over the team's member sessions.
            # "reset" wipes each session (chat + tasks), "compact" shrinks each
            # transcript, "drop-old-plans" deletes every plan below the current
            # one in each session — those three NEVER delete a session or its
            # agent. 8b6ff15dc187: "delete-sessions" is the REAL delete of every member
            # session AND its agent, through the one delete cascade.
            res = _team_bulk(tid, parts[1], reg)
            return _json(handler, 404 if res.get("error") else 200, res)
        return _json(handler, 200, R.update(
            tid, name=data.get("name"), symbol=data.get("symbol"),
            color=data.get("color"), description=data.get("description"),
            regenerate_icon=bool(data.get("regenerate_icon"))))
    if method == "DELETE":
        return _json(handler, 200, R.delete(path[len("/api/teams/"):].split("/")[0]))
    return _json(handler, 404, {"error": "unknown teams route"})


def handle(handler, method, path, qs, body):
    if not (_is(path, "/api/agents") or _is(path, "/api/jobs") or _is(path, "/api/routines")
            or _is(path, "/api/roles") or _is(path, "/api/teams")):
        return False
    reg = agents_mod.REGISTRY
    if _is(path, "/api/teams"):   # JAG-339: teams (a group of agents)
        return _teams(handler, method, path, qs, body, reg)
    if _is(path, "/api/routines"):   # JAG-287 D: scheduled heartbeats
        from longrun.orchestrate import routines as routines_mod
        rr = routines_mod.REGISTRY
        if method == "GET":
            if path == "/api/routines":
                return _json(handler, 200, rr.list())
            r = rr.get(path[len("/api/routines/"):].split("/")[0])
            return _json(handler, 200, r) if r else _json(handler, 404, {"error": "routine not found"})
        if method == "POST":
            if path == "/api/routines/tick":
                return _json(handler, 200, {"fired": rr.tick()})
            if path.endswith("/enable") or path.endswith("/disable"):
                rid = path[len("/api/routines/"):].split("/")[0]
                return _json(handler, 200, rr.set_enabled(rid, path.endswith("/enable")))
            if path.endswith("/fire"):     # v1454: run ONE routine now (API trigger)
                rid = path[len("/api/routines/"):].split("/")[0]
                res = rr.run_now(rid)
                return _json(handler, 200 if res.get("ok") else 400, res)
            if path.startswith("/api/routines/"):   # JAG-536: edit in place
                rid = path[len("/api/routines/"):].split("/")[0]
                data = _body(body)
                return _json(handler, 200, rr.update(
                    rid, agent=data.get("agent"),
                    aim=(data.get("aim") if data.get("aim") is not None else data.get("goal")),
                    every_seconds=data.get("every_seconds"), enabled=data.get("enabled"),
                    model=data.get("model"), disabled=data.get("disabled"),
                    cron=data.get("cron"), name=data.get("name")))
            data = _body(body)
            # 43d9654c1039: pass `enabled` through as-given (no `True` default here) — a
            # `True` default in the route overruled the `disabled:true` spelling.
            # 2026-11-28: the brief is `aim`; `goal` is accepted for older clients.
            # v1453: `cron` (5-field) is an alternative cadence to `every_seconds`.
            return _json(handler, 200, rr.create(
                data.get("agent"),
                (data.get("aim") if data.get("aim") is not None else data.get("goal")),
                data.get("every_seconds"),
                enabled=data.get("enabled"), model=data.get("model"),
                disabled=data.get("disabled"), cron=data.get("cron"),
                name=data.get("name")))
        if method == "DELETE":
            return _json(handler, 200, rr.delete(path[len("/api/routines/"):].split("/")[0]))
        return _json(handler, 404, {"error": "unknown routines route"})
    if _is(path, "/api/roles"):   # JAG-294: per-session ROLE.md (any session)
        from longrun.orchestrate import roles as roles_mod
        if path == "/api/roles/restore":   # reset the ROLE.md to the seed the repo carries
            if method != "POST":
                return _json(handler, 405, {"error": "use POST /api/roles/restore"})
            data = _body(body)
            res = roles_mod.restore_default(data.get("session"))
            return _json(handler, 200 if res.get("ok") else 400, res)
        if method == "GET":
            sid = qs.get("session")
            if not sid:
                return _json(handler, 400, {"error": "session required"})
            return _json(handler, 200, {"session": sid, "path": roles_mod.path_for(sid),
                                        "text": roles_mod.read(sid)})
        if method == "POST":
            data = _body(body)
            return _json(handler, 200, roles_mod.write(data.get("session"), data.get("text")))
        if method == "DELETE":
            return _json(handler, 200, roles_mod.delete(qs.get("session")))
        return _json(handler, 404, {"error": "unknown roles route"})
    if method == "GET":
        if path == "/api/agents":
            return _json(handler, 200, reg.list())
        if path == "/api/agents/tree":
            return _json(handler, 200, reg.tree())
        if path.startswith("/api/agents/") and path.endswith("/chain"):
            sid = path[len("/api/agents/"):-len("/chain")]
            return _json(handler, 200, {"agent": sid, "chain": reg.chain_of_command(sid)})
        if path.startswith("/api/agents/"):
            return _json(handler, 200, reg.guards(path[len("/api/agents/"):]))
        from longrun.orchestrate import jobs as jobs_mod
        if path == "/api/jobs":
            return _json(handler, 200, jobs_mod.JOBS.list())
        if path.startswith("/api/jobs/"):
            jid = path[len("/api/jobs/"):].split("/")[0]
            job = jobs_mod.JOBS.detail(jid)   # JAG-324: subjobs + their todos
            return _json(handler, 200, job) if job else _json(handler, 404, {"error": "job not found"})
    if method == "POST":
        data = _body(body)
        if path == "/api/agents":
            sid = data.get("session")
            # JAG-343: at most ONE local model per machine within a team. Refuse a
            # second local assignment (a team-wide action, `POST /api/teams/<id>/models`,
            # is the sanctioned way to set many at once).
            model_in = data.get("model")
            if model_in:
                aid_in = _aid_of(reg, sid)
                if aid_in:
                    clash = teams_mod.REGISTRY.local_conflict(aid_in, model_in)
                    if clash:
                        return _json(handler, 200, {
                            "ok": False,
                            "error": "team %s already uses a local model on %s (%s)"
                                     % (clash["team"], clash["machine"], clash["other_name"]),
                            "conflict": clash})
            res = reg.designate(
                sid, name=data.get("name"), reports_to=data.get("reports_to"),
                role=data.get("role"), model=data.get("model"),
                workspace=data.get("workspace"), daily_budget=data.get("daily_budget"),
                trigger=data.get("trigger"))
            # JAG-309: an agent IS a session — keep its model identical to the
            # session's so the Orbit table (agent model, used by jobs) and the
            # composer (session model, used by chat) can never disagree. A chosen
            # model (even "" to clear) is pushed to the session; with no choice,
            # the agent inherits whatever the session already uses.
            if res.get("ok"):
                try:
                    from longrun.core import server as srv
                    if "model" in data:
                        srv.set_session_model(sid, data.get("model") or "")
                    else:
                        sess = srv.load_session(str(sid or ""))
                        if sess and sess.get("model"):
                            srv.set_session_model(sid, sess["model"])
                except Exception:  # noqa: BLE001 — model sync must never fail the call
                    pass
                # JAG-339: optional team membership at designate time.
                if isinstance(data.get("teams"), list):
                    aid = (res.get("agent") or {}).get("id")
                    for t in data["teams"] or []:
                        teams_mod.REGISTRY.add_member(t, aid)
            return _json(handler, 200, res)
        from longrun.orchestrate import jobs as jobs_mod
        if path == "/api/jobs":
            assignee, agents, coordinator = (data.get("assignee"), data.get("agents"),
                                             data.get("coordinator"))
            if assignee and not agents:
                # JAG-293: a job is "aim + who you give it to"; the team is the
                # assignee plus its reports in the org chart.
                # 1ff7d486083f/v629.1: the DEPTH of that subtree is a policy knob
                # (config/jobs.yaml `subjob_depth`, default 3) and the derivation
                # lives in ONE place (jobs.org_agents) shared with the tool.
                agents = jobs_mod.org_agents(assignee)
                coordinator = coordinator or assignee
            # 2026-11-28: the job's brief is `aim`; `goal` is accepted for old clients.
            return _json(handler, 200, jobs_mod.JOBS.create(
                (data.get("aim") if data.get("aim") is not None else data.get("goal")),
                coordinator=coordinator,
                agents=agents, deps=data.get("deps"),
                mode=data.get("mode") or "coordinator",
                blocked_by=data.get("blocked_by"),
                # 55e40a9f2961 (IS-1): the issue's categorization at creation.
                labels=data.get("labels"), priority=data.get("priority", 0)))
        if path == "/api/jobs/wake":   # JAG-292: sweep blocked jobs on demand
            return _json(handler, 200, jobs_mod.JOBS.wake())
        if path == "/api/jobs/prune":
            # 2027-01-01 (operator: "when are they supposed to be deleted as
            # objects?"): the retention sweep on demand — the store's only bulk
            # deletion door. `days` overrides `config/jobs.yaml →
            # jobs.retention_days` for THIS call only; absent = the config.
            from longrun.orchestrate import job_retention as _job_retention
            return _json(handler, 200, _job_retention.prune(days=data.get("days")))
        if path.startswith("/api/jobs/") and path.endswith("/dispatch"):
            jid = path[len("/api/jobs/"):-len("/dispatch")]
            return _json(handler, 200, jobs_mod.JOBS.dispatch(jid))
        if path.startswith("/api/jobs/") and path.endswith("/comment"):
            # e5e95e78dede (IS-3): append a comment to the job's discussion thread. The
            # body is {text, author?}; author defaults to "operator" (an agent's
            # tool passes its own id). Same per-id inline shape as /dispatch.
            jid = path[len("/api/jobs/"):-len("/comment")]
            return _json(handler, 200, jobs_mod.JOBS.add_comment(
                jid, author=data.get("author"), text=data.get("text")))
    if method == "PATCH" and path == "/api/jobs":
        # 55e40a9f2961 (IS-1): edit a non-running job in place (labels / priority / aim /
        # workers…). The body carries the job id — the same shape `jobs set` sends,
        # so the CLI, the panel and the architect tool share ONE update door.
        from longrun.orchestrate import jobs as jobs_mod
        data = _body(body)
        jid = str(data.get("id") or data.get("job") or "").strip()
        if not jid:
            return _json(handler, 400, {"ok": False, "error": "id required"})
        return _json(handler, 200, jobs_mod.JOBS.update(
            jid, aim=data.get("aim"), coordinator=data.get("coordinator"),
            agents=data.get("agents"), deps=data.get("deps"),
            mode=data.get("mode"), blocked_by=data.get("blocked_by"),
            labels=data.get("labels"), priority=data.get("priority")))
    if method == "DELETE" and path.startswith("/api/jobs/"):
        from longrun.orchestrate import jobs as jobs_mod
        jid = path[len("/api/jobs/"):].split("/")[0]
        return _json(handler, 200, jobs_mod.JOBS.delete(jid))
    if method == "DELETE" and path.startswith("/api/agents/"):
        sid = path[len("/api/agents/"):]
        g = reg.guards(sid)
        if g.get("blocked"):
            return _json(handler, 409, {"ok": False, "error": "agent has reports", "guards": g})
        return _json(handler, 200, reg.release(sid))
    return _json(handler, 404, {"error": "unknown agents/jobs route"})

