"""Agents — every Longrun session is a full-harness AGENT (id AX).

EV-30: a session is BORN with an `A<n>` id (`kind="session"`), because an agent IS
a session (object model below). The registry owns that number, so it resets on
delete exactly like every other id (`fswrite.retract`) — the old monotonic `J<n>`
session counter was the one exception, and it contradicted the operator rule
"IDs reset after resets/deletes — agent numbers, todos, jobs, every object".

A session agent may additionally become an *ORG AGENT*: it then carries a name, a
role and a `reports_to` link (the org chart) and can take part in team JOBS. Those
are the ones the org table shows; `kind="session"` agents are deliberately hidden
there (they have no reports and are not team members) while staying in `list()`,
which is what the WebUI reads to badge every session with its `A<n>`.

Object model (see .agent/docs/architecture/designs/design-agents-jobs.md):
  * Agent  = a session, id ``AX``  (todos are ``AX.nY``)
  * Job    = a higher-level goal ``JN`` that orchestrates several agents (jobs.py)

Storage: one JSON file (``LONGRUN_AGENTS_FILE``, default ``data/agents.json``).
"""
import logging
import os
import threading
import time

from longrun.util import paths
from longrun.util.fswrite import free_number, read_registry, retract_seq, safe_id, write_json

_LOCK = threading.RLock()
_LOG = logging.getLogger(__name__)
AGENTS_FILE = paths.registry_file("LONGRUN_AGENTS_FILE", "agents.json")

#: Agent codes that are RESERVED, not drawn from the sequence. The permanent
#: system session (`architect`) is the harness's own supervisor: it exists
#: before any operator session and cannot be deleted, so giving it the first
#: number makes the label stable across resets instead of depending on which
#: session happened to be born first. `seq` never goes below a pinned number.
#:
#: `telegram` (2026-11-28) is the second resident of the same idea — the
#: operator's messaging twin of the Architect — but its code is the fixed string
#: `AX`, NOT a sequence number: it must never consume an `A<n>` the org chart
#: would have handed to a real agent (operator: "codice riservato fisso, nessun
#: numero di sequenza"). A string pin yields the literal id and no `n`.
#:
#: `bfd5e48fdc50` (2026-12-17) is the Janitor (autofix) resident: its `A8` is
#: pinned so the `autodebug-janitor` routine's `agent: A8` binding survives a
#: registry reset — a renumbered janitor would orphan the night round.
#:
#: `doc-keeper` (2026-12-31) is the Doc Keeper resident, the same idea for the
#: documentation round: the fixed literal `DK` (no sequence number consumed) so
#: the `doc-keeper` routine's binding survives a reset.
PINNED_AGENT_IDS = {"architect": 1, "telegram": "AX", "bfd5e48fdc50": 8,
                    "doc-keeper": "DK"}


def pin_code(pin):
    """The id a pinned agent gets: `A<n>` for an int pin, the literal for a str."""
    return ("A%d" % pin) if isinstance(pin, int) else str(pin)


def _load():
    return read_registry(AGENTS_FILE, agents={}, seq=0)


def _save(d):
    write_json(AGENTS_FILE, d)


def _free_number(d, exclude=None):
    """The LOWEST positive agent number no live record holds (A1 is pinned).

    e7f1b410adab: `designate` used to draw `seq + 1`, so a deleted session never gave its
    number back — measured 2026-11-07 on the live store: `seq` 299, 204 records
    for 150 sessions, 95 holes nobody could reuse. The operator rule is "IDs reset
    after resets/deletes — agent numbers, todos, jobs, every object", so a new
    agent takes the first free number; `seq` stays the highest one in use.
    Delegates to `fswrite.free_number` (same rule jobs/routines/teams use);
    `start=2` keeps A1 for the supervisor and `reserved` pins the fixed ids.
    """
    return free_number(d, "agents", start=2,
                       reserved=PINNED_AGENT_IDS.values(), exclude=exclude)


class AgentRegistry:
    """Designated org agents: create, read, tree and delete-guards."""

    def list(self):
        with _LOCK:
            d = _load()
        agents = sorted(d["agents"].values(), key=lambda a: a.get("n", 0))
        # JAG-431r4: index direct reports by manager so BOTH managers' tooltips and the
        # delete-confirmation sentence can read `reports` from THIS payload. Only
        # guards() used to compute it, so the WebUI's `ag.reports` was always undefined.
        by_mgr = {}
        for _aid, _rec in d["agents"].items():
            _m = _rec.get("reports_to")
            if _m:
                by_mgr.setdefault(_m, []).append(_aid)
        for a in agents:                       # JAG-339: expose team membership
            a["teams"] = self.teams_for(a.get("id"))
            a["reports"] = sorted(by_mgr.get(a.get("id"), []))
        return {"agents": agents, "seq": d["seq"], "count": len(agents)}

    @staticmethod
    def teams_for(aid):
        """JAG-339: the team ids an agent belongs to ([] on any failure)."""
        try:
            from longrun.orchestrate import teams as teams_mod
            return teams_mod.REGISTRY.teams_of(aid)
        except Exception:  # noqa: BLE001 — team lookup must never break the registry
            return []

    def agents_of_team(self, team_ref):
        """JAG-339: the agent records that belong to a team."""
        try:
            from longrun.orchestrate import teams as teams_mod
            ids = set(teams_mod.REGISTRY.members_of(team_ref))
        except Exception:  # noqa: BLE001
            return []
        return [a for a in self.list()["agents"] if a.get("id") in ids]

    def get(self, session_id):
        with _LOCK:
            return _load()["agents"].get(str(session_id))

    def is_agent(self, session_id):
        return self.get(session_id) is not None

    def resolve(self, ref):
        """Find an agent by session id, by A-id, or by its NAME.

        The name is what the operator and the model READ ("Architect"), the id is a
        machine key. 2026-11-11 (operator: "la sessione Architect va chiamata con
        Architect dai tool send message etcetera"): a target written as a name
        resolves here, so every caller (the `sessions` tool, the permission gates)
        accepts it and the raw id is never the only address.
        """
        ref = str(ref or "")
        with _LOCK:
            d = _load()
        if ref in d["agents"]:
            return d["agents"][ref]
        for a in d["agents"].values():
            if a["id"] == ref:
                return a
        low = ref.strip().lower()
        if low:
            for a in d["agents"].values():
                if str(a.get("name") or "").strip().lower() == low:
                    return a
        return None

    def by_id(self, aid):
        a = self.resolve(aid)
        return a if a and a.get("id") == aid else None

    @staticmethod
    def _find(d, ref):
        """Locate an agent record in a loaded store by session id or by A-id."""
        ref = str(ref or "")
        if ref in d["agents"]:
            return d["agents"][ref]
        for a in d["agents"].values():
            if a["id"] == ref:
                return a
        return None

    @staticmethod
    def _reaches(d, start, goal):
        """True when `goal` is an ancestor of `start` in the reports_to chain."""
        seen, cur = set(), start
        while cur and cur not in seen:
            if cur == goal:
                return True
            seen.add(cur)
            rec = next((x for x in d["agents"].values() if x["id"] == cur), None)
            cur = rec.get("reports_to") if rec else None
        return False

    def chain_of_command(self, ref):
        """The ordered chain from `ref` up to the root: [agent, its manager, ...].

        Empty when the agent is unknown. Terminates on a malformed cycle.
        """
        with _LOCK:
            d = _load()
        a = self._find(d, ref)
        if not a:
            return []
        chain, seen, cur = [], set(), a["id"]
        while cur and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            rec = next((x for x in d["agents"].values() if x["id"] == cur), None)
            cur = rec.get("reports_to") if rec else None
        return chain

    def _subtree(self, ref, depth=1):
        """1ff7d486083f: [(agent, parent_id)] breadth-first under `ref`, capped at `depth`.

        `depth` counts ORG LEVELS: 1 = the agent plus its direct reports, 2 adds
        their reports, and so on. Cycle-safe (a malformed reports_to loop stops),
        de-duplicated, and stable (registry order). One traversal shared by
        `team_of` (flat ids) and `team_tree` (parent links) — no second walker.
        """
        with _LOCK:
            d = _load()
        root = self._find(d, ref)
        if not root:
            return []
        by_parent = {}
        for a in d["agents"].values():
            par = a.get("reports_to")
            if par:
                by_parent.setdefault(par, []).append(a)
        out, seen, level = [], {root["id"]}, [(root, None)]
        expand = max(0, int(depth))     # how many ORG levels BELOW the root
        while level:
            nxt = []
            for a, parent in level:
                out.append((a, parent))
                if expand > 0:
                    for c in by_parent.get(a["id"], []):
                        if c["id"] in seen:
                            continue
                        seen.add(c["id"])
                        nxt.append((c, a["id"]))
            level = nxt
            expand -= 1
        return out

    def reports_of(self, ref):
        """The A-ids that report DIRECTLY to `ref` ([] when unknown).

        7597c6d8188c: this is the "is a coordinator" test the `job.*` gate uses — an
        agent with nobody below it in the organigram may not create team jobs,
        and every manager at every level may (the cascade is the org chart).
        """
        a = self.resolve(ref)
        if not a:
            return []
        with _LOCK:
            d = _load()
        aid = a.get("id")
        return sorted(x["id"] for x in d["agents"].values()
                      if x.get("reports_to") == aid and x["id"] != aid)

    def is_top(self, ref):
        """True when the agent has NO manager — the top of its own line.

        COMPAT SHIM (kept for existing callers/tests): the Architect-access
        predicate is `is_team_top` below. `is_top` alone never grants access —
        it ignores both reports and team membership.
        """
        a = self.resolve(ref)
        return bool(a) and not str(a.get("reports_to") or "").strip()

    def is_team_top(self, ref, team=None):
        """ONE deterministic predicate for direct Architect access (J53).

        True iff ALL of: the agent exists; it has >=1 direct report sharing
        the qualifying team (or `team` when given); it is in at least one
        team; and NO ancestor in its manager chain shares a team with it —
        an overlay boss anywhere above in the same team disqualifies, while
        the Architect (session "architect", exempt even if ever teamed) or
        managers outside its teams do not. A dangling (unresolvable) manager
        fails closed. Multiple roots per team each qualify. Derived from
        the live org graph at check time — no stored flag; every reports_to
        or membership change is reflected on the next call. Cycle-safe: a
        malformed reports_to cycle terminates and its members are not top.
        """
        try:
            a = self.resolve(ref)
            if not a:
                return False
            mine = set(self.teams_for(a["id"]))
            if team is not None:
                if str(team) not in mine:
                    return False
                scope = {str(team)}
            elif not mine:
                return False
            else:
                scope = mine
            # >=1 direct report in the qualifying team(s) (cross-team-only
            # reports do not qualify a boss of another team).
            if not any(scope & set(self.teams_for(r))
                       for r in self.reports_of(a["id"])):
                return False
            mgr_id = str(a.get("reports_to") or "").strip()
            if not mgr_id:
                return True
            mgr = self.resolve(mgr_id)
            if mgr is None:
                # Unresolvable reports_to fails closed — including a dangling
                # literal "architect" with no Architect record in the store.
                return False
            if str(mgr.get("session") or "") == "architect":
                return True  # the Architect: never disqualifies
            # Walk the manager chain (cycle-safe): any same-team ancestor
            # disqualifies; the Architect and outside-team managers do not.
            seen = {a["id"]}
            cur = mgr
            while cur is not None:
                if str(cur.get("session") or "") == "architect":
                    break  # Architect is the root: never disqualifies
                cid = cur.get("id")
                if cid in seen:
                    return False
                seen.add(cid)
                if scope & set(self.teams_for(cid)):
                    return False
                nxt = str(cur.get("reports_to") or "").strip()
                if not nxt:
                    break
                cur = self.resolve(nxt)
                if cur is None:
                    return False  # dangling ancestor: fail closed
            return True
        except Exception:  # noqa: BLE001 — a roster must never break the gate
            return False

    def team_of(self, ref, depth=1):
        """The agent plus its reports — the team a job assigned to it runs with.

        `depth=1` (default) = the agent plus its DIRECT reports (stable,
        de-duplicated A-ids; [] when the agent is unknown). A deeper value
        includes the whole subtree, which is what makes a team job cover an
        org chart taller than two levels.
        """
        return [a["id"] for a, _ in self._subtree(ref, depth)]

    def subtree(self, ref):
        """Every agent at or below `ref` — ALL org levels, cycle-safe.

        `team_of(depth=1)` is capped by the caller; a re-rooting operation needs
        the whole descendancy (an intermediate orchestrator's reports included).
        [] when the agent is unknown.
        """
        return [a["id"] for a, _ in self._subtree(ref, 10 ** 6)]

    def can_manage(self, manager_ref, target_ref):
        """True when `target` is BELOW `manager` in the reporting line (any level).

        2026-11-10 (operator): a chief may compact or reset the chat of any member
        below it in the line of report — at every level, transitive, never itself
        and never sideways/upward. When both carry team memberships they must
        share at least one team; an org chart with no teams is judged by the line
        alone. Cycle-safe through `subtree`.
        """
        mgr = self.resolve(manager_ref)
        tgt = self.resolve(target_ref)
        if not mgr or not tgt or mgr.get("id") == tgt.get("id"):
            return False
        if tgt["id"] not in self.subtree(mgr["id"]):
            return False
        mt, tt = set(self.teams_for(mgr["id"])), set(self.teams_for(tgt["id"]))
        return not (mt and tt) or bool(mt & tt)

    def team_tree(self, ref, depth=1):
        """1ff7d486083f: {agent_id: parent_agent_id} for the subtree under `ref`.

        The root maps to None. This is the ONE org link the job engine reads to
        nest subjob ids (J8.1 → J8.1.1), so the numbering mirrors the organigram.
        """
        return {a["id"]: parent for a, parent in self._subtree(ref, depth)}

    def name_taken(self, name, exclude_sid=None):
        """True when `name` is already used by another agent OR a session title.

        The agent registry is the primary source; session titles are checked too
        (best effort) so a new agent cannot shadow an existing session by name.
        """
        nm = str(name or "").strip().lower()
        if not nm:
            return False
        ex = str(exclude_sid or "")
        with _LOCK:
            d = _load()
            for sid, a in d["agents"].items():
                if sid != ex and str(a.get("name") or "").strip().lower() == nm:
                    return True
        try:
            from longrun.core import server
            for s in server.list_sessions():
                if str(s.get("id")) != ex and str(s.get("title") or "").strip().lower() == nm:
                    return True
        except Exception:  # noqa: BLE001 — titles are a best-effort extra guard
            pass
        return False

    def charge(self, ref):
        """Consume one run from the agent's daily budget. False when exhausted.

        `daily_budget` 0/absent means unlimited; the counter resets on a new day.
        """
        with _LOCK:
            d = _load()
            a = d["agents"].get(str(ref)) or next(
                (x for x in d["agents"].values() if x["id"] == ref), None)
            if not a:
                return True
            today = time.strftime("%Y-%m-%d")
            if a.get("day") != today:
                a["day"] = today
                a["runs_today"] = 0
            try:
                limit = int(a.get("daily_budget") or 0)
            except (TypeError, ValueError):
                limit = 0
            if limit and int(a.get("runs_today") or 0) >= limit:
                _save(d)
                return False
            a["runs_today"] = int(a.get("runs_today") or 0) + 1
            _save(d)
            return True

    def designate(self, session_id, name=None, reports_to=None, role=None,
                  model=None, workspace=None, daily_budget=None, kind=None,
                  trigger=None):
        """Mark a session as an agent (idempotent) and bind its metadata.

        `kind="session"` (EV-30) marks the record every session is born with: it
        keeps the session OUT of the org chart and out of the "risky to delete"
        guard, because it is an identity, not a team membership.
        """
        sid = str(session_id or "")
        if not sid:
            return {"ok": False, "error": "session required"}
        with _LOCK:
            d = _load()
            a = d["agents"].get(sid)
            pin = PINNED_AGENT_IDS.get(sid)
            if not a:
                if pin is None:
                    # e7f1b410adab: a new agent takes the LOWEST free number, never
                    # `seq + 1` — deleting a session must give its number back
                    # (the operator rule "IDs reset after resets/deletes").
                    d["seq"] = _free_number(d)
                # A string pin (e.g. "AX") yields the literal id and NO `n`: it is
                # a reserved CODE, not a sequence number, so it never collides with
                # the `A<n>` free-list (`_free_number` starts at 2 and skips it).
                a = {"id": pin_code(pin) if pin is not None else "A%d" % d["seq"],
                     "n": pin if isinstance(pin, int)
                          else (None if pin is not None else d["seq"]),
                     "session": sid, "created": round(time.time(), 3)}
                if a["n"] is None:
                    a.pop("n")
                d["agents"][sid] = a
            if pin is not None:
                pid = pin_code(pin)
                # A registry written BEFORE the reservation existed (or a second
                # holder) must never keep this label: move those records to the
                # next free numbers, then take the slot.
                for other_sid, other in d["agents"].items():
                    if other_sid != sid and other.get("id") == pid:
                        # e7f1b410adab: the displaced record takes the lowest free number —
                        # `seq + 1` collided once the counter stopped being monotonic.
                        d["seq"] = _free_number(d)
                        other["id"], other["n"] = "A%d" % d["seq"], d["seq"]
                a["id"] = pid
                if isinstance(pin, int):
                    a["n"] = pin
                    # The pinned number is a FLOOR for the counter, so a retract after
                    # deleting everything can never re-issue `A1` to a new session.
                    d["seq"] = max(int(d.get("seq") or 0), pin)
                else:
                    a.pop("n", None)
            # e7f1b410adab: `seq` is the HIGHEST number in use (what `retract_seq` keeps),
            # never "one past the last allocation" — the free-list does the picking.
            retract_seq(d, "agents")
            if name:
                nm = str(name)[:80].strip()
                # JAG-294: names are unique across agents AND sessions. Reusing a
                # session's title as a new agent name is refused (the id exists).
                if nm.lower() != (a.get("name") or "").strip().lower() \
                        and self.name_taken(nm, exclude_sid=sid):
                    return {"ok": False, "error": "name already in use: %s" % nm}
                a["name"] = nm
            if role:
                a["role"] = str(role)[:80]
            if trigger is not None:
                # WHEN-TO-CALL line (the delegation router the manager reads).
                # "" clears it; None leaves it unchanged.
                trig = str(trigger)[:500].strip()
                if trig:
                    a["trigger"] = trig
                else:
                    a.pop("trigger", None)
            if kind:
                a["kind"] = str(kind)[:20]
            elif (role or name or reports_to is not None or trigger) \
                    and a.get("kind") == "session":
                # EV-30: naming / giving a role or a manager to a session's own
                # record is a DELIBERATE act — it becomes a TEAM agent and joins the
                # org chart. `ensure_agent` always passes kind="session", so the
                # birth record can never be promoted by its own title.
                a["kind"] = "team"
            if model is not None:
                # JAG-309: "" clears the choice (back to the router default);
                # None means "leave this field unchanged". An agent IS a session
                # and both must share ONE model, so a cleared choice here has to
                # be able to clear it too (stores.set_session_model is the
                # single writer that keeps the two in lockstep).
                a["model"] = (str(model)[:120] or None)
            if workspace:
                a["workspace"] = str(workspace)
            if daily_budget is not None:
                try:
                    a["daily_budget"] = int(daily_budget)
                except (TypeError, ValueError):
                    pass
            if reports_to is not None:
                target = self._resolve(d, reports_to)
                # JAG-292: the org chart must stay a forest. Refuse a self-link or
                # a link that would close a cycle (A -> B -> A) so tree() and
                # getChainOfCommand can never loop.
                if target is not None and (target == a["id"] or self._reaches(d, target, a["id"])):
                    return {"ok": False, "error": "reports_to would create a cycle"}
                a["reports_to"] = target
            a.setdefault("name", a["id"])
            # J63.1: a re-live designation of a previously released session
            # recovers its intended teams from the release tombstone. Only a
            # team (org) designation does this — a kind="session" birth record
            # leaves the tombstone untouched until the session is promoted.
            # The tombstone is READ here, not popped: it is consumed only
            # after the membership restore below succeeds, so a failed
            # restore never permanently loses the intent.
            _restore_tomb = []
            if a.get("kind") != "session":
                _tomb = d.setdefault("released_teams", {})
                _restore_tomb = list(_tomb.get(str(sid), []) or [])
                if _restore_tomb:
                    _cur = list(a.get("intended_teams") or [])
                    for _t in _restore_tomb:
                        if _t not in _cur:
                            _cur.append(_t)
                    a["intended_teams"] = _cur
            _save(d)
            _res = {"ok": True, "agent": dict(a)}
        # J63.1: restore membership for a re-live designation. Intended teams
        # live on the agent record (and in the release tombstone); teams.json
        # stays the membership truth, so restore means re-adding there — only
        # for teams that still exist. Also backfills intended_teams for legacy
        # records created before membership was remembered. Runs AFTER the
        # agents lock is released: the lock order is teams -> agents (the
        # membership sync in teams.py), never the reverse.
        if _res["agent"].get("kind") != "session":
            _restored = False
            try:
                from longrun.orchestrate import teams as teams_mod
                _aid = _res["agent"].get("id")
                # Re-check under lock: the snapshot may be stale if the agent
                # was released/reused after the agents lock was dropped.
                with _LOCK:
                    _live = _load()["agents"].get(sid)
                if not _live or _live.get("id") != _aid:
                    raise RuntimeError("agent record changed during designate")
                _intended = [str(t) for t in (_res["agent"].get("intended_teams") or [])]
                _added = []
                for _tid in list(_intended):
                    if teams_mod.REGISTRY.get(_tid):
                        teams_mod.REGISTRY.add_member(_tid, _aid)
                        _added.append(_tid)
                        # Re-verify after each add: a release/reuse racing the
                        # restore must not leave a dead/reused id in a team.
                        with _LOCK:
                            _live = _load()["agents"].get(sid)
                        if not _live or _live.get("id") != _aid:
                            for _rb in _added:
                                try:
                                    teams_mod.REGISTRY.remove_member(_rb, _aid)
                                except Exception:  # noqa: BLE001
                                    pass
                            raise RuntimeError("agent record changed during restore")
                    else:
                        _intended = [t for t in _intended if t != _tid]
                _current = teams_mod.REGISTRY.teams_of(_aid)
                _merged = _intended + [t for t in _current if t not in _intended]
                if _merged != list(_res["agent"].get("intended_teams") or []):
                    with _LOCK:
                        _d = _load()
                        _rec = _d["agents"].get(sid)
                        if _rec and _rec.get("id") == _aid:
                            if _merged:
                                _rec["intended_teams"] = _merged
                            else:
                                _rec.pop("intended_teams", None)
                            _save(_d)
                            _res["agent"] = dict(_rec)
                _restored = True
            except Exception:  # noqa: BLE001 — restore must never fail a designate, but never silently
                _LOG.exception("J63.1 team restore failed for session %s; tombstone kept for retry", sid)
                _res["restore_error"] = "team membership restore failed; see log"
            if _restored and _restore_tomb:
                # Consume the tombstone only now that the restore succeeded.
                with _LOCK:
                    _d = _load()
                    _tomb = _d.setdefault("released_teams", {})
                    _tomb.pop(str(sid), None)
                    _save(_d)
        # JAG-322: an agent's NAME and its session TITLE are the same identity seen
        # from two panels. Keep them in lockstep so renaming in the Orbit table
        # updates the main app immediately (the reverse is the /rename endpoint).
        if name:
            self.sync_title(sid, _res["agent"].get("name"))
        # JAG-2.8: publish so the WebUI hot-reloads the sessions rail on ANY
        # agent metadata change (reports_to, role, model, workspace, budget).
        try:
            from longrun.core import server
            server.publish("agent.updated", session=sid, agent=dict(_res["agent"]))
        except Exception:  # noqa: BLE001 — publish must never fail a designate
            pass
        return _res

    def sync_title(self, session_id, name):
        """JAG-322: mirror an agent's NAME onto its session TITLE (best effort).

        Loop-free: this only writes the session file, never the agent registry;
        it publishes `session.renamed` so the main app's session list refreshes
        live instead of staying stale until the next full load.
        """
        nm = str(name or "").strip()[:80]
        sid = str(session_id or "")
        if not sid or not nm:
            return False
        try:
            from longrun.core import server
            s = server.load_session(sid)
            if s is None or (s.get("title") or "") == nm:
                return False
            s["title"] = nm
            server.save_session(s)
            server.publish("session.renamed", session=sid, title=nm)
            return True
        except Exception:  # noqa: BLE001 — title sync must never fail a designate
            return False

    def set_name(self, session_id, name):
        """JAG-322: set an agent's NAME from the session side (session rename).

        Deliberately bypasses the uniqueness guard: a rename is explicit operator
        intent and must not be silently dropped, which would re-introduce the very
        desync this fixes. Unknown sessions are a no-op.
        """
        nm = str(name or "").strip()[:80]
        if not nm:
            return {"ok": False, "error": "name required"}
        with _LOCK:
            d = _load()
            a = self._find(d, session_id)
            if not a:
                return {"ok": False, "error": "not an agent"}
            a["name"] = nm
            _save(d)
            return {"ok": True, "agent": a}

    def set_model(self, session_id, ref):
        """JAG-343: set an agent's model AND its session's — they are ONE identity.

        Kept in lockstep with ``stores.set_session_model`` so the Orbit table (the
        agent model, used by jobs) and the composer (the session model, used by chat)
        can never disagree. An empty ref clears the choice (router default).
        """
        sid = str(session_id or "")
        with _LOCK:
            d = _load()
            a = self._find(d, sid)
            if not a:
                return {"ok": False, "error": "not an agent"}
            a["model"] = (str(ref)[:120] or None)
            _save(d)
        try:
            from longrun.memory import stores as _stores
            _stores.set_session_model(sid, ref or "")
        except Exception:  # noqa: BLE001 — the sync must never fail the call
            pass
        return {"ok": True, "agent": a}

    def set_workspace(self, ref, path):
        """Set an agent's workspace in BOTH stores — record + session.

        The session's `workspace` is the RUNTIME authority
        (`rules.resolve_workspace`), so a record-only write shows the new folder in
        the org table while every tool keeps running in the old one. Mirrors
        `set_model`: one identity, two stores, one writer.
        """
        p = str(path or "").strip()
        if not p:
            return {"ok": False, "error": "workspace path required"}
        with _LOCK:
            d = _load()
            a = self._find(d, ref)
            if not a:
                return {"ok": False, "error": "agent not found: %s" % ref}
            previous = a.get("workspace")
            a["workspace"] = p
            a.setdefault("name", a["id"])
            _save(d)
            rec = dict(a)
        sid = rec.get("session")
        session_previous = None
        try:
            from longrun.memory import stores
            sess = stores.load_session(sid) if sid else None
            if sess is not None:
                session_previous = sess.get("workspace")
                # 2026-11-08: record the live value BEFORE the save. `save_session`
                # re-applies `_LIVE` (adopt_live_choices), so recording AFTER the
                # write made it persist the PREVIOUS value and silently drop this
                # one — the org table moved, the runtime did not (measured: the
                # second `set_workspace` on one agent, 717fd62cab54 F2).
                stores.live_fields_changed(sid, workspace=p)
                if session_previous != p:
                    sess["workspace"] = p
                    stores.save_session(sess)
                    # A turn that is RUNNING holds a session dict it loaded before
                    # this write; its end-of-turn save would put the OLD workspace
                    # back and every tool would keep running in the previous folder
                    # while the org table shows the new one (measured 2026-11-07:
                    # A12's record said `Repositories/longrun`, its session said
                    # `Repositories/TESTS/Jago`, and its links pointed nowhere).
                    # `live_fields_changed` re-applies the value on every write.
        except Exception:  # noqa: BLE001 — the registry write already succeeded
            pass
        try:
            from longrun.core import server as srv
            srv.publish("agent.updated", session=sid, agent=dict(rec))
        except Exception:  # noqa: BLE001 — publish must never fail a write
            pass
        if sid:
            try:
                from longrun.core.events import publish
                publish("workspace.update", session=sid, workspace=p, ok=True)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "agent": rec, "session": sid, "workspace": p,
                "previous": previous, "session_previous": session_previous}

    @staticmethod
    def _resolve(d, ref):
        ref = str(ref or "").strip()
        if not ref:
            return None
        if ref in d["agents"]:
            return d["agents"][ref]["id"]
        for a in d["agents"].values():
            if a["id"] == ref:
                return ref
        return None

    def note_team_memberships(self, edits):
        """J63.1: batch form of note_team_membership — one load/save for many
        (aid, tid, member) edits, so set_members/delete stay O(1) file writes
        instead of one full agents load+save per member."""
        edits = [(str(a or ""), str(t or ""), bool(m)) for a, t, m in (edits or [])
                 if str(a or "") and str(t or "")]
        if not edits:
            return False
        with _LOCK:
            d = _load()
            by_id = {}
            for rec in d["agents"].values():
                by_id.setdefault(rec.get("id"), rec)
            changed = False
            found = False
            for aid, tid, member in edits:
                rec = by_id.get(aid)
                if rec is None:
                    continue
                found = True
                cur = list(rec.get("intended_teams") or [])
                if member and tid not in cur:
                    cur.append(tid)
                elif not member:
                    cur = [t for t in cur if t != tid]
                if cur != list(rec.get("intended_teams") or []):
                    changed = True
                    if cur:
                        rec["intended_teams"] = cur
                    else:
                        rec.pop("intended_teams", None)
            if changed:
                _save(d)
            return found

    def note_team_membership(self, aid, tid, member):
        """J63.1: keep `intended_teams` in sync with a membership edit.

        Called by the teams registry after add/remove/set_members/delete so
        the agent record always remembers its intended team(s). An explicit
        removal clears the intent — a later re-designation must NOT resurrect
        a membership the operator deliberately removed. (The release path is
        the exception: `drop_agent` does not call this, and `release` stores
        the intent in the tombstone instead.)
        """
        aid = str(aid or "")
        tid = str(tid or "")
        if not aid or not tid:
            return False
        with _LOCK:
            d = _load()
            for rec in d["agents"].values():
                if rec.get("id") == aid:
                    cur = list(rec.get("intended_teams") or [])
                    if member and tid not in cur:
                        cur.append(tid)
                    elif not member:
                        cur = [t for t in cur if t != tid]
                    if cur:
                        if list(rec.get("intended_teams") or []) == cur:
                            return True
                        rec["intended_teams"] = cur
                    else:
                        if not rec.get("intended_teams"):
                            return True
                        rec.pop("intended_teams", None)
                    _save(d)
                    return True
            return False

    def release(self, session_id):
        """Un-designate. Any direct reports are re-parented to nobody.

        JAG-314: also scrub the agent from jobs (members/coordinator) and delete
        its routines, so neither is left pointing at an agent that no longer
        exists. The session itself is untouched (that is session delete's job).

        J63.1: the scrub from teams/jobs/routines is unchanged (a DELETED
        agent still leaves everything), but the intended teams are remembered
        in a `released_teams` tombstone keyed by session, so a later re-live
        designation of the SAME session restores membership instead of
        silently ending up team-less. Only that re-live designation recovers.
        """
        _pre = self.get(session_id)
        _intended = []
        if _pre:
            _intended = list(_pre.get("intended_teams") or [])
            for _t in self.teams_for(_pre.get("id")):
                if _t not in _intended:
                    _intended.append(_t)
        with _LOCK:
            d = _load()
            a = d["agents"].pop(str(session_id), None)
            if a:
                for other in d["agents"].values():
                    if other.get("reports_to") == a["id"]:
                        other["reports_to"] = None
                # J63.1 review: only a live agent actually released by THIS
                # call may write/pop the tombstone. An idempotent second
                # release (a is None here) must leave an existing tombstone
                # untouched, or it would erase the first release's intent.
                # The intent comes from the popped record itself, not the
                # pre-lock snapshot, so a racing release cannot leak stale
                # intent onto a reused number.
                _tomb_intended = list(a.get("intended_teams") or [])
                for _t in _intended:
                    if _t not in _tomb_intended:
                        _tomb_intended.append(_t)
                _tomb = d.setdefault("released_teams", {})
                if _tomb_intended:
                    _tomb[str(session_id)] = _tomb_intended
                else:
                    _tomb.pop(str(session_id), None)
                retract_seq(d, "agents")
                _save(d)
        released = a["id"] if a else None
        _team_error = None
        if released:
            try:
                from longrun.orchestrate import teams as teams_mod
                _drop = teams_mod.REGISTRY.drop_agent(released, session_id=str(session_id))   # JAG-339/J64.1
                if isinstance(_drop, dict) and not _drop.get("ok", True):
                    _team_error = _drop.get("error") or "drop_agent refused"
                    _LOG.warning("J64.1 release(%s): team strip refused: %s", session_id, _team_error)
            except Exception:  # noqa: BLE001
                _LOG.exception("J64.1 release(%s): drop_agent failed", session_id)
                _team_error = "drop_agent failed"
            try:
                from longrun.orchestrate import jobs as jobs_mod
                jobs_mod.JOBS.scrub_agent(released)
            except Exception:  # noqa: BLE001
                pass
            try:
                from longrun.orchestrate import routines as routines_mod
                routines_mod.REGISTRY.delete_for_agent(released)
            except Exception:  # noqa: BLE001
                pass
        # JAG-2.8: publish so the WebUI hot-reloads the sessions rail
        try:
            from longrun.core import server
            server.publish("agent.released", session=session_id, agent=released)
        except Exception:  # noqa: BLE001
            pass
        _out = {"ok": True, "released": released, "team_strip": "ok"}
        if _team_error:
            _out["ok"] = False
            _out["team_strip"] = "refused"
            _out["team_error"] = _team_error
        return _out

    def reconcile(self):
        """Forget agent records whose session no longer exists (e7f1b410adab).

        A record can outlive its session — a session removed by an older build, a
        driver/test script deleting the file, a reset. Left alone it keeps a
        number reserved and the counter drifts from reality: measured 2026-11-07,
        54 dead records (all `kind="session"`) for 150 live sessions, the highest
        being A296. The removal goes through `release()` on purpose: jobs,
        routines and teams are scrubbed by the SAME cascade a normal delete uses,
        so there is one cleanup rule, not two.

        The pinned system session is never pruned. Returns the released agent ids.
        """
        gone = []
        try:
            with _LOCK:
                d = _load()
                for sid in list(d.get("agents") or {}):
                    if sid in PINNED_AGENT_IDS:
                        continue
                    path = os.path.join(paths.SESSIONS_DIR, safe_id(sid) + ".json")
                    if not os.path.isfile(path):
                        gone.append(sid)
        except Exception:  # noqa: BLE001 — the sweep never breaks startup
            return []
        out = []
        for sid in gone:
            try:
                rel = self.release(sid)
            except Exception:  # noqa: BLE001
                continue
            if rel.get("released"):
                out.append(rel["released"])
        return out

    def tree(self):
        with _LOCK:
            d = _load()
        # EV-30: the org chart is made of TEAM agents. A session's own identity
        # record (`kind="session"`) is not a membership, so it never shows here —
        # otherwise every chat would appear as an org root.
        agents = sorted((a for a in d["agents"].values()
                         if a.get("kind") != "session"), key=lambda a: a.get("n", 0))
        for a in agents:                       # JAG-339: teams travel with the tree
            a["teams"] = self.teams_for(a.get("id"))
        by_id = {a["id"]: a for a in agents}
        roots = []
        for a in agents:
            a["children"] = [c["id"] for c in agents if c.get("reports_to") == a["id"]]
            a["manager"] = a.get("reports_to") if a.get("reports_to") in by_id else None
            if not a.get("reports_to"):
                roots.append(a["id"])
        return {"agents": agents, "roots": roots}

    def guards(self, session_id):
        """Whether deleting this session is risky (used by the main GUI)."""
        a = self.get(session_id)
        # EV-30: every session has an identity record now; only a TEAM agent can
        # own reports or jobs, so a plain chat deletes exactly as it always did.
        if not a or a.get("kind") == "session":
            return {"is_agent": False, "blocked": False}
        reports = [x["id"] for x in self.list()["agents"]
                   if x.get("reports_to") == a["id"]]
        try:
            from longrun.orchestrate import jobs as jobs_mod
            member = [j["id"] for j in jobs_mod.JOBS.list()["jobs"]
                      if a["id"] in (j.get("agents") or [])]
        except Exception:  # noqa: BLE001
            member = []
        return {"is_agent": True, "agent": a["id"], "name": a.get("name"),
                "reports": reports, "jobs": member, "blocked": bool(reports)}


REGISTRY = AgentRegistry()


def missing_refs(ids):
    """Read-only: which of ``ids`` name no live agent (the roster is the truth).

    RI-1b: the orchestration layers reference agents by A-id (a job's ``agents`` and
    ``coordinator``, a team's ``members``). The write path deliberately TOLERATES an
    unresolved id (a job with a gone agent fails loudly at dispatch/run — c8a3f8dd8080 E1-E3),
    so a create must never be blocked here; this only tells the caller which refs did
    not resolve, so the drift is VISIBLE in the response instead of silent. ``[]`` on
    any store failure — a reference check must never block a write.
    """
    try:
        have = {str(r.get("id")) for r in _load()["agents"].values() if r.get("id")}
    except Exception:  # noqa: BLE001 — a reference check must never block a write
        return []
    out, seen = [], set()
    for i in (ids or ()):
        s = str(i or "")
        if s and s not in have and s not in seen:
            seen.add(s)
            out.append(s)
    return out

