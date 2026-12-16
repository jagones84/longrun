#!/usr/bin/env python3
"""The generate engine (K-2): the TEXT of one WebUI field, from its REAL context.

One completion, one surface, one returned string. It never writes: the operator
reviews the draft inside the field and saves (or sends it). That is what makes the
composer servable at all — a tool-running agent could not "draft a message".

Two things the operator asked for are decided here, and nowhere else:

* the CONTEXT. Each surface names a gatherer key; the gatherer reads the live state
  of that exact surface from the stores (the chat's recent turns, the plan, the goal,
  the workspace, the object the field belongs to). A generator that does not know
  where it is writing cannot know what a correct value is.
* the MODEL. A session-scoped surface runs on THAT SESSION's own model
  (`routing.turn_model`), so a chat prompt is written by the model that already holds
  the chat's context. Everything else runs on the `generate` role, one knob the
  operator can route in Settings ▸ Models.

Model policy lives in `_model_for`; prompt text lives in `longrun.gen.surfaces`. This
module owns neither.
"""
import json
import os

from longrun.gen import surfaces as S

MAX_CONTEXT_CHARS = 6000
_TIMEOUT = 120
_MAX_TOKENS = 1500


# ----------------------------------------------------------------- gatherers ---
#
# Each returns a JSON-able dict of REAL state. Everything is guarded: a gatherer
# that cannot read a store must degrade to "less context", never to an exception —
# the field's own current text is always sent anyway, so a thin context still
# produces a usable draft.
def _clip(text, n=400):
    return ("" if text is None else str(text))[:n]


def _tail(sid, n=8):
    """The last `n` transcript turns as `[{role, text}]` (compacted sessions included)."""
    try:
        from longrun.memory import stores
        sess = stores.load_session(sid) or {}
        out = []
        for m in (sess.get("messages") or [])[-n:]:
            if not isinstance(m, dict):
                continue
            txt = m.get("content")
            if not isinstance(txt, str) or not txt.strip():
                continue
            out.append({"role": str(m.get("role") or "?"), "text": _clip(txt, 500)})
        return out
    except Exception:  # noqa: BLE001
        return []


def _session_ctx(sid, own_workspace_only=False):
    """What most surfaces need: the workspace, the recent turns, the plan and the goal.

    `own_workspace_only` is for the composer (`chat.prompt`). That surface drafts a
    message for THIS conversation, so the folder is a fact about the chat ONLY when
    the session OWNS one; the global default is not. It used to be substituted here
    (`rules.resolve_workspace` falls back to `get_workspace()`), and because that
    default is the operator's setting it can be the harness's OWN repo: with an empty
    chat the workspace was then the only fact in the context, so the ✨ drafted
    "explore the repository at <harness repo>" in a conversation about something else
    (live, 2026-11-03). A chat with no folder and no turns now has a genuinely empty
    context, and the surface prompt asks the operator instead of inventing a project.
    """
    out = {"session": sid}
    try:
        from longrun.memory import stores, rules
        sess = stores.load_session(sid) or {}
        out["title"] = sess.get("title") or ""
        out["model"] = sess.get("model") or ""
        ws = None
        try:
            ws = (rules.check_dir(sess.get("workspace")) if own_workspace_only
                  else rules.resolve_workspace(sess))
        except Exception:  # noqa: BLE001
            ws = sess.get("workspace")
        if ws:
            out["workspace"] = ws
    except Exception:  # noqa: BLE001
        pass
    out["recent_turns"] = _tail(sid)
    try:
        from longrun.plan import taskgraph, goal as goal_mod
        g = taskgraph.load(sid) or {}
        nodes = taskgraph.plan_nodes(g)
        out["plan"] = [{"id": n.get("id"), "step": _clip(n.get("label"), 160),
                        "status": n.get("status")} for n in nodes[:40]]
        st = goal_mod.status(sid) or {}
        rec = st.get("goal") or {}
        if rec:
            # 2026-12-13: the goal editor's AI must see whether the goal is
            # ALREADY reached (the verifier's missing items) before it can
            # suggest a NEW outcome to produce — an objective alone tells it
            # nothing about what is still open.
            _goal_ctx = {"objective": _clip(rec.get("objective"), 400),
                         "status": st.get("effective_status")}
            _ver = st.get("verification") or rec.get("verification") or {}
            if _ver:
                _goal_ctx["verification"] = {
                    "verified": bool(_ver.get("verified")),
                    "missing": [_clip(m, 200) for m in (_ver.get("missing") or [])][:6],
                }
            out["goal"] = _goal_ctx
    except Exception:  # noqa: BLE001
        pass
    return out


def _read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return _clip(f.read(), 2500)
    except OSError:
        return ""


def _rules(extra):
    """Both rules files, so a new paragraph never duplicates the other one."""
    out = {}
    try:
        from longrun.memory import rules
        sid = (extra or {}).get("session")
        ws = None
        if sid:
            from longrun.memory import stores
            sess = stores.load_session(sid) or {}
            ws = rules.resolve_workspace(sess)
        out["global_rules"] = _read_text(rules.global_rules_path())
        out["project_rules"] = rules.read_project_rules(ws)
    except Exception:  # noqa: BLE001
        pass
    return out


def _agent(extra):
    """The agent this ROLE.md belongs to: identity, team, reporting line, current prompt.

    2026-12-10: the `agent.trigger` surface (the team's ✨ button) promises the
    agent's team in its context — and a trigger draft that cannot see the
    CURRENT trigger or the SIBLINGS' triggers will restate or collide with
    them (the trigger is the delegation router). So the gatherer ships all
    three: `trigger` (this agent's line, "" when none), `teams` (names), and
    `sibling_triggers` (same `reports_to`, this agent excluded, clipped).

    2026-12-11: `agent.role` promises the agent's OWN fields AND the agents it
    works beside. A ROLE.md is "non-overlapping", so it must see the teammates
    (their name + role) it must not restate — `teammates`, this agent excluded,
    one entry per other member of each team it belongs to. `kind` and
    `workspace` join the identity so the brief fits where the agent actually
    runs (a team agent vs a plain session).
    """
    sid = str((extra or {}).get("agent") or (extra or {}).get("session") or "")
    out = {}
    tids = []
    try:
        from longrun.agent import agents as agents_mod
        rec = agents_mod.REGISTRY.get(sid) or {}
        aid = rec.get("id") or sid
        out["agent"] = {"id": sid, "name": rec.get("name"), "role": rec.get("role"),
                        "kind": rec.get("kind"), "model": rec.get("model"),
                        "workspace": rec.get("workspace"),
                        "reports_to": rec.get("reports_to"),
                        "trigger": rec.get("trigger") or ""}
        try:
            tids = agents_mod.AgentRegistry.teams_for(aid) or []
            names = []
            for tid in tids:
                from longrun.orchestrate import teams as teams_mod
                t = teams_mod.REGISTRY.get(tid) or {}
                if t.get("name"):
                    names.append(t["name"])
            out["teams"] = names
        except Exception:  # noqa: BLE001
            out.setdefault("teams", [])
        # 2026-12-11: the OTHER agents of each team (name + role) — the neighbours a
        # ROLE.md must not restate. Capped so the roles stay visible inside the
        # context budget (`bounded_json` shortens leaves when the object overflows).
        try:
            mates = []
            for tid in tids:
                for a in agents_mod.REGISTRY.agents_of_team(tid):
                    if a.get("id") == aid:
                        continue
                    mates.append({"name": a.get("name") or a.get("id"),
                                  "role": a.get("role") or ""})
                    if len(mates) >= 12:
                        break
            out["teammates"] = mates
        except Exception:  # noqa: BLE001
            out.setdefault("teammates", [])
        try:
            mgr = rec.get("reports_to")
            sibs = []
            if mgr:
                pool = (agents_mod.REGISTRY.list() or {}).get("agents", [])
                for a in pool:
                    if a.get("id") == aid or a.get("reports_to") != mgr:
                        continue
                    trig = " ".join(str(a.get("trigger") or "").split())
                    if trig:
                        sibs.append({"name": a.get("name") or a.get("id"),
                                   "trigger": trig[:160]})
                    if len(sibs) >= 8:
                        break
            out["sibling_triggers"] = sibs
        except Exception:  # noqa: BLE001
            out.setdefault("sibling_triggers", [])
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.orchestrate import roles as roles_mod
        cur = roles_mod.read(sid)
        if cur:
            out["current_prompt"] = _clip(cur, 2500)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-16: the prompt below promises a closing line 'Preferred tools/skills: …'
    # "picked from the available list in the context" — and the gatherer sent NO
    # list, so the line was invented. Ship the installed skills as GROUPS
    # (category + count + examples): a ROLE.md names the groups it needs, not the
    # ~450 individual names, and the category IS the group on disk.
    try:
        from longrun.memory import skills as skills_mod
        groups = skills_mod.skill_groups()
        if groups:
            out["skill_groups"] = groups
    except Exception:  # noqa: BLE001 — a context list must never break a draft
        pass
    out.update(_session_ctx(sid))
    return out


def _role_brief(v):
    """The brief of one configured role, whatever shape it was stored in.

    RH-18: a role is `{brief, tools}` OR a plain string (both are legal, the panel
    writes the object form). The old `(v or {}).get("brief")` raised on the string
    form and the whole `roles` map was then dropped by the caller's except — so a
    single string role silently removed EVERY neighbour from the context.
    """
    if isinstance(v, dict):
        return v.get("brief") or v.get("text") or ""
    return v if isinstance(v, str) else ""


def _subagent(extra):
    out = {"role": (extra or {}).get("role") or ""}
    try:
        from longrun.agent import subagent as sub
        cfg = sub.load_cfg() or {}
        roles = cfg.get("roles") or {}
        # RH-18: a NEW role must not duplicate an existing one, so the neighbours'
        # BRIEFS are context, not just their names. 12 roles x 500 chars stays inside
        # MAX_CONTEXT_CHARS even when a config grows.
        pairs = list(roles.items())[:12]
        out["existing_names"] = [str(k) for k, _ in pairs]
        out["roles"] = {str(k): _clip(_role_brief(v), 500) for k, v in pairs}
        # 2026-12-06: the neighbours' TRIGGERS too — a new/rewritten trigger must
        # not overlap them (the trigger is the delegation router).
        out["triggers"] = {str(k): _clip(sub.role_trigger(k), 200)
                           for k, _ in pairs if sub.role_trigger(k)}
        # The Smart-Generate `tools` scope is picked from the REAL catalogue:
        # namespaces the harness actually exposes + the installed skill names.
        try:
            from longrun.tools import registry as treg
            out["available_tools"] = sorted(
                {str(n).split(".")[0] for n in treg.tool_names()})[:40]
        except Exception:  # noqa: BLE001
            pass
        try:
            from longrun.memory import skills as skills_mod
            names = skills_mod.list_skills() or []
            out["available_skills"] = [
                str((s or {}).get("name") if isinstance(s, dict) else s)
                for s in names][:40]
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass
    return out


def _compaction(extra):
    try:
        from longrun.core import settings
        return {"sections": [s for s in (settings.view() or {}).get("sections", [])
                             if s.get("id") == "compaction"]}
    except Exception:  # noqa: BLE001
        return {}


def _team(extra):
    """The team this description belongs to: its members and its existing description."""
    tid = str((extra or {}).get("team") or "")
    out = {"team": tid, "name": (extra or {}).get("name") or ""}
    try:
        from longrun.orchestrate import teams as teams_mod
        rec = teams_mod.REGISTRY.get(tid) or {}
        out["name"] = rec.get("name") or out["name"]
        out["existing_description"] = _clip(rec.get("description"), 400)
        out["existing"] = [t.get("name") for t in (teams_mod.REGISTRY.list() or {})
                           .get("teams", [])][:20]
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.agent import agents as agents_mod
        out["members"] = [{"name": a.get("name"), "role": a.get("role")}
                          for a in agents_mod.REGISTRY.agents_of_team(tid)][:20]
    except Exception:  # noqa: BLE001
        pass
    return out


def _kb(extra):
    out = {}
    try:
        from longrun.memory import knowledge
        out["notebooks"] = [n.get("name") for n in (knowledge.list_notebooks() or [])][:30]
    except Exception:  # noqa: BLE001
        pass
    return out


def _memory(extra):
    out = {}
    try:
        from longrun.memory import memory as mem
        recs = mem.query(limit=25) or []
        out["existing"] = [_clip(r.get("content"), 220) for r in recs][:25]
    except Exception:  # noqa: BLE001
        pass
    return out


def _blackboard(extra):
    out = {"topic": (extra or {}).get("topic") or ""}
    try:
        from longrun.agent import swarm
        entries = swarm.entries(topic=out["topic"], limit=5) if hasattr(swarm, "entries") else []
        out["recent"] = [_clip(e.get("content"), 240) for e in entries][:5]
    except Exception:  # noqa: BLE001
        pass
    return out


def _assignable(extra):
    """A routine/job the ✨ writes WHOLE: the object identity PLUS the agents it can
    be given to, by the id the picker actually stores.

    2026-12-11 (operator: *"the assign to shall be generated by the autogenerate job
    icon … everything relevant shall be generated"*): the job/routine ✨ now writes the
    assignee too, so the context must name every CANDIDATE by its `id` (the picker's
    option value), with the `role` and the WHEN-TO-CALL `trigger` the choice is made
    on. The client sends the picker's OWN options (`candidates`), so the model can only
    return an id that is really selectable; the registry enriches each with its role and
    trigger. A caller that sends none falls back to the whole registry.
    """
    extra = extra or {}
    out = {k: extra.get(k)
           for k in ("routine", "job", "team", "agent", "name", "goal")
           if extra.get(k)}
    ids = []
    for c in (extra.get("candidates") or []):
        if isinstance(c, dict) and c.get("id"):
            ids.append(str(c["id"]))
        elif isinstance(c, str) and c.strip():
            ids.append(c.strip())
    try:
        from longrun.agent import agents as agents_mod
        reg = {a.get("id"): a for a in (agents_mod.REGISTRY.list() or {}).get("agents", [])
               if a.get("id")}
    except Exception:  # noqa: BLE001
        reg = {}
    rows = []
    for aid in (ids or list(reg))[:60]:
        a = reg.get(aid) or {}
        rows.append({"id": aid, "name": a.get("name") or aid,
                     "role": a.get("role") or "",
                     "trigger": _clip(a.get("trigger"), 160)})
    out["agents"] = rows
    return out


def _git_commit(extra):
    """What the panel's Commit will contain, for the AI commit-message surface.

    Resolves the repository the SESSION is on (or the one the panel names in
    `extra["repo"]` — the multi-repository Changes view renders one commit box per
    repository), then reads what that commit will contain: the index when it holds
    something, else the whole working tree (`Commit` stages every change first).
    """
    sid = str((extra or {}).get("session") or "")
    repo = str((extra or {}).get("repo") or "")
    try:
        from longrun.memory import stores, rules
        from longrun.core import repogit
        from longrun.util.paths import REPO_ROOT
        sess = stores.load_session(sid) if sid else None
        ws = rules.resolve_workspace(sess)
        if repo:
            # The panel only offers roots its discovery returned (inside the
            # workspace); re-fence here so a hand-made call cannot read elsewhere.
            root = repogit.toplevel(repo)
            ws_real = os.path.realpath(str(ws)) if ws else ""
            real = os.path.realpath(root) if root else ""
            if not real or not ws_real:
                return {"error": "not a git repository"}
            inside = (real == os.path.realpath(str(REPO_ROOT)) or real == ws_real
                      or real.startswith(ws_real + os.sep)
                      or ws_real.startswith(real + os.sep))
            if not inside:
                return {"error": "repository outside the session workspace"}
            target = {"is_repo": True, "root": real}
        else:
            target = repogit.resolve(ws, REPO_ROOT)
        if not target.get("is_repo"):
            return {"error": "not a git repository"}
        st = repogit.commit_scope(target["root"])
        out = {"branch": st.get("branch"), "files": st.get("files") or [],
               "scope": st.get("scope")}
        if not (st.get("files") or []):
            out["note"] = "the working tree is clean — there is nothing to commit"
        elif st.get("scope") == "working":
            out["note"] = ("nothing is staged — Commit stages and commits the whole "
                           "working tree; this message describes it")
        out["diff"] = _clip(st.get("diff") or "", MAX_CONTEXT_CHARS)
        if st.get("truncated"):
            out["truncated"] = True
        return out
    except Exception:  # noqa: BLE001 — a git read must never break a draft
        return {}


_GATHER = {
    # The composer drafts a message for the CONVERSATION: the folder counts only when
    # the session owns one (never the global default — see `_session_ctx`).
    "chat.prompt": lambda e: _session_ctx((e or {}).get("session"),
                                          own_workspace_only=True),
    "goal.objective": lambda e: _session_ctx((e or {}).get("session")),
    "plan.input": lambda e: _session_ctx((e or {}).get("session")),
    "session.title": lambda e: _session_ctx((e or {}).get("session")),
    "memory.content": lambda e: dict(_session_ctx((e or {}).get("session")), **_memory(e)),
    "rules.global": _rules,
    "agent.role": _agent,
    "agent.trigger": _agent,
    "subagent.brief": _subagent,
    "subagent.trigger": _subagent,
    "subagent.new": _subagent,
    "compaction.instruction": _compaction,
    "team.description": _team,
    "kb.notebook": _kb,
    "blackboard.topic": _blackboard,
    "routine.goal": _assignable,
    "job.goal": _assignable,
    "git.commit_message": _git_commit,
}


def context_for(surface, extra=None):
    """The gathered context for one surface (public: the acceptance test pins it)."""
    fn = _GATHER.get(surface.ctx)
    if fn is None:
        return {}
    try:
        got = fn(extra or {}) or {}
    except Exception:  # noqa: BLE001 — a gatherer must never break a generation
        return {}
    return got if isinstance(got, dict) else {}


# -------------------------------------------------------------------- engine ---
def _model_for(surface, session):
    """The model that writes this surface — one rule, in one place.

    A session-scoped surface runs on the SESSION's own model (`routing.turn_model`),
    which is what makes a chat prompt contextually right. Anything else runs on the
    `generate` role, so the operator has ONE knob in Settings ▸ Models.
    """
    from longrun.model import routing
    if surface.session_scoped and session:
        m = routing.turn_model(session)
        if m:
            return m
    try:
        m = routing.role_model(S.DEFAULT_ROLE)
        if m:
            return m
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.agent import architect as lra
        return lra.resolve_automation_model(active_session_id=session)
    except Exception:  # noqa: BLE001
        return None


# The FILLED-field contract, applied to EVERY generate surface that does not spell
# out its own (chat.prompt / goal.objective / plan.input already do). The engine can
# therefore promise the same job for all controls: empty -> write from the surface's
# real context, filled -> optimize that text and spell out its details.
_FILLED_REPLACE = (
    "\nThe field ALREADY holds text: that text is the operator's draft. OPTIMIZE it "
    "in place — keep its intent, language and every fact it states, fix spelling, "
    "grammar and ambiguity, and spell out the details it implies so the result is "
    "more complete and precise. The rewrite REPLACES the field's text: return the "
    "whole result, never only the missing part, and add nothing the draft or the "
    "context does not support.")
# `rules.*` APPEND their draft (a rule is never silently swapped in), so their filled
# branch completes the operator's text instead of replacing it.
_FILLED_APPEND = (
    "\nThe field ALREADY holds text: that text belongs to the operator and is kept. "
    "Produce ONLY the paragraph that completes it — sharpen the idea it already "
    "states and spell out the details it implies, without repeating a line that is "
    "already there and without inventing facts.")


def _user_message(surface, ctx, current, hint):
    # 7682a178efaf (arXiv:2610.36114, §S1): a serialized payload sliced at a fixed length
    # is BROKEN JSON the model cannot read — a late field vanishes whole while an
    # early one always survives, and `json.loads` rejects the cut text. `stores.
    # bounded_json` is the project's answer to this exact defect: it keeps ONE
    # valid, bounded JSON object (it shortens leaves, never slices the serialized
    # text), so the model always receives parseable context.
    from longrun.memory.stores import bounded_json
    parts = ["CONTEXT (the real state of this surface — do not contradict it):",
             bounded_json(ctx, MAX_CONTEXT_CHARS)]
    cur = (current or "").strip()
    parts.append("\nCURRENT CONTENT OF THE FIELD:\n" + (cur[:4000] if cur
                                                        else "(empty)"))
    # A `json` surface fills SEVERAL fields and owns its own filled-field behaviour in
    # its system prompt (job.goal / routine.goal keep the operator's aim and only pick
    # the assignee), so the single-field contract must NOT be appended — it would tell
    # the model to "return the whole text" and fight the JSON shape.
    if cur and surface.apply != "json":
        parts.append(_FILLED_APPEND if surface.apply == "append" else _FILLED_REPLACE)
    if (hint or "").strip():
        parts.append("\nOPERATOR HINT (obey it):\n" + _clip(hint, 600))
    return "\n".join(parts)


def _clean(text):
    """The reply as a field value: no fences, no wrapping quotes, no stray blank shell."""
    t = str(text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    t = t.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'"):
        t = t[1:-1].strip()
    return t


def generate(surface, session=None, current="", hint="", extra=None, model=None):
    """Draft the text of ONE field. Returns `{ok, text, model, surface}`; never writes."""
    s = S.resolve(surface)
    if s is None:
        return {"ok": False, "error": "unknown surface %r" % (surface,)}
    if s.kind != S.GENERATE:
        return {"ok": False, "surface": s.id,
                "error": ("surface %r is an automate surface: it runs `architect` "
                          "through POST /api/architect/automate" % s.id)}
    sid = str(session or (extra or {}).get("session") or "")
    extra = dict(extra or {})
    if sid:
        extra.setdefault("session", sid)
    ctx = context_for(s, extra)
    msgs = [{"role": "system", "content": s.system},
            {"role": "user", "content": _user_message(s, ctx, current, hint)}]
    used = None
    try:
        from longrun.util import improve
        answer, used = improve.single_shot(
            msgs, model=model or _model_for(s, sid or None), role=s.role,
            timeout=_TIMEOUT, max_tokens=_MAX_TOKENS)
    except Exception as exc:  # noqa: BLE001 — a failed draft is reported, not raised
        return {"ok": False, "surface": s.id, "error": _clip(exc, 300)}
    text = _clean(answer)
    if not text:
        return {"ok": False, "surface": s.id, "error": "the model returned no text",
                "model": used}
    return {"ok": True, "surface": s.id, "text": text, "model": used,
            "context_keys": sorted(ctx)[:20]}
