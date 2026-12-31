#!/usr/bin/env python3
"""System prompt section registry (JAG-128A).

The prompt is NOT a monolith: it is an ordered list of sections. Each section is:
  - kind="static"  -> default text (default + overlay file, additive)
  - kind="dynamic" -> provider in code, generated at runtime (tools/skills/...)

Overlay file (ADDITIVE, not replacements):
  - global:   <config dir>/prompt.d/<NN>-<id>.md   (default ~/.longrun/config/)
  - project:  <data>/projects/<ws>-<sha>/prompt.d/<NN>-<id>.md
In case of CONTRADICTION the more specific level wins:
  PROJECT > GLOBAL > DEFAULT.
"""
import glob
import os

from longrun.util import paths
from longrun.model import context_limits as ctx_limits

GLOBAL_DDIR = os.path.join(paths.config_dir(), "prompt.d")

# Section order and nature. A `<NN>-` prefix on a prompt.d addendum orders it.
#
# JAG-271/273/276 — CACHE-SAFE ORDERING (prefix caching). The provider/llama.cpp
# reuses the KV cache only up to the first byte that differs from the previous
# request, so STABLE content must come first. JAG-276 moved the live task list OUT
# of the prompt (it rides the last USER turn, see `server.state_block` /
# `assemble_turn`); 2026-11-10 moved the MEMORY index out too (`memory_block`),
# because it was rewritten on ~40% of the turns and every rewrite re-published the
# whole prompt and invalidated the prefix from that point on. The system prompt is
# now the sections below only — changes to it come from the tool set, the skills
# index or the rules files, which move rarely. Rule of thumb: never put a
# timestamp / session id / live list in ANY section — put volatile text in the
# user turn instead.
SECTIONS = [
    {"id": "identity",      "order": 10, "kind": "static"},
    {"id": "prompt-map",    "order": 15, "kind": "static"},
    {"id": "rules-policy",  "order": 20, "kind": "static"},
    {"id": "security-policy", "order": 22, "kind": "static"},
    {"id": "skills-policy", "order": 25, "kind": "static"},
    {"id": "memory-policy", "order": 30, "kind": "static"},
    {"id": "capability",    "order": 40, "kind": "static"},
    {"id": "task-policy",   "order": 45, "kind": "static"},
    {"id": "honesty-policy", "order": 46, "kind": "static"},
    {"id": "verify-policy", "order": 47, "kind": "static"},
    # 2026-12-06: CHANGE DISCIPLINE — the coding-agent rule "do less, not more":
    # extend instead of duplicate, edit instead of add, no speculative abstraction.
    # Static and before the dynamic half, so it stays in the cached prefix.
    {"id": "engineering-policy", "order": 48, "kind": "static"},
    {"id": "self-summary",  "order": 50, "kind": "dynamic"},
    # 2026-11-15: the session's OWN model was nowhere in the prompt, so an agent
    # asked "am I speaking with the local model?" could only describe the router
    # URL. Stable per model, so it does not invalidate the prefix cache per turn.
    {"id": "runtime-model", "order": 51, "kind": "dynamic"},
    {"id": "agent-role",    "order": 52, "kind": "dynamic"},
    {"id": "architect", "order": 53, "kind": "dynamic"},
    {"id": "delegation",    "order": 54, "kind": "dynamic"},
    {"id": "tools",         "order": 55, "kind": "dynamic"},
    # 2026-12-06: the WHEN-TO-CALL router — every configured subagent role with its
    # trigger line, so the caller delegates by trigger, not by guessing a name.
    {"id": "subagents",     "order": 56, "kind": "dynamic"},
    {"id": "rules",         "order": 60, "kind": "dynamic"},
    {"id": "matrix",        "order": 62, "kind": "dynamic"},
    {"id": "self-evolve",   "order": 63, "kind": "dynamic"},
    {"id": "skills",        "order": 65, "kind": "dynamic"},
    {"id": "commands",      "order": 66, "kind": "dynamic"},
]

# static sections whose defaults live in server.py (lazy import: no cycles)
_STATIC_ATTRS = {
    "identity": "SYSTEM_PROMPT",
    "rules-policy": "RULES_POLICY",
    "security-policy": "SECURITY_POLICY",
    "skills-policy": "SKILLS_POLICY",
    "memory-policy": "MEMORY_POLICY",
    "task-policy": "TASK_POLICY",
    "honesty-policy": "HONESTY_POLICY",
    "verify-policy": "VERIFY_POLICY",
    "engineering-policy": "ENGINEERING_POLICY",
}


CAPABILITY_RULE = (
    "## Capability questions\n"
    "When the user asks about YOUR OWN capabilities \u2014 which tools you have, "
    "whether a tool exists, where your rules or memory live, what you can do \u2014 "
    "answer FROM YOUR PROMPT: the `Tool registry` block above, `self.info` (the tool `self`), or "
    "`skills.list` (skills{action:'list'}); the `Runtime` section names the model and provider you "
    "answer on (`self.info.llm`). NEVER run `shell.exec`/`git.run` (ls, find, "
    "git status) to answer a question about yourself: that inspects the machine, not you."
)


def _manifest_text():
    return (
        "## How you are built (prompt map)\n"
        "Your system prompt is an ordered list of sections generated at runtime; you may "
        "EXTEND any of them with files (adding, never replacing). On a contradiction the "
        "more specific level wins: PROJECT > GLOBAL > DEFAULT.\n"
        "- global section addenda: %s/<NN>-<id>.md\n"
        "- project section addenda: %s/<ws-slug>/prompt.d/<NN>-<id>.md\n"
        "`<id>` is the section id named in the heading that opens each block."
        % (GLOBAL_DDIR, paths.PROJECTS_DIR)
    )


def prompt_map_text():
    """Public wrapper: the prompt-map (manifest) section text."""
    return _manifest_text()


def capability_text():
    """Public wrapper: the capability rule section text."""
    return CAPABILITY_RULE


def project_ddir(ws):
    return os.path.join(paths.workspace_state_dir(ws), "prompt.d")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _section_id(filename):
    stem = filename[:-3] if filename.endswith(".md") else filename
    head, sep, tail = stem.partition("-")
    if sep and head.isdigit():
        return tail
    return stem


def _addenda(base_dir):
    """{section_id: text} from the overlay files <NN>-<id>.md (alphabetical order)."""
    out = {}
    if not base_dir:
        return out
    for p in sorted(glob.glob(os.path.join(base_dir, "*.md"))):
        sid = _section_id(os.path.basename(p))
        if not sid:
            continue
        text = _read(p)
        out[sid] = (out[sid] + "\n" + text) if sid in out else text
    return out


def _static_text(sid):
    if sid == "capability":
        return CAPABILITY_RULE
    if sid == "prompt-map":
        return _manifest_text()
    from longrun.core import server
    return getattr(server, _STATIC_ATTRS.get(sid, ""), "") or ""


def section_texts(sess=None, ws=None, tool_ctx=None, model=None):
    """Per-section rendered text {id: text} (JAG-272: context accounting).

    Same assembly as `render_sections` but keyed by section id, so the Context
    panel can attribute REAL tokens to each part of the system prompt (the sum of
    the buckets then equals the measured context total).

    `model` (2026-11-15) is the model THIS turn resolved — an explicit request
    model can differ from the session pin, and the `runtime-model` section must
    name the one that answers.
    """
    g = _addenda(GLOBAL_DDIR)
    p = _addenda(project_ddir(ws)) if ws else {}
    out = {}
    for sec in sorted(SECTIONS, key=lambda s: s["order"]):
        sid = sec["id"]
        if sec["kind"] == "static":
            base = _static_text(sid)
        elif sid == "runtime-model":
            base = runtime_model_text(sess, model)
        else:
            base = _PROVIDERS.get(sid, lambda *a: "")(sess, ws, tool_ctx)
        parts = [x.strip() for x in (base or "", g.get(sid, ""), p.get(sid, ""))
                 if x and x.strip()]
        out[sid] = "\n".join(parts)
    return out


def join_sections(texts):
    """The ONE join rule: section order, empty sections dropped, blank line between.

    Split out of `render_sections` (2026-11-07) so a caller that already HAS the
    per-section texts — the Context panel needs them for its token breakdown — can
    produce the exact same prompt without rendering every section a second time.
    """
    parts_out = []
    for sec in sorted(SECTIONS, key=lambda s: s["order"]):
        text = texts.get(sec["id"])
        if text:
            # 2026-12-13: a `#` chapter per section, so the assembled prompt reads
            # as ONE markdown file with a chapter per part (operator point 7).
            parts_out.append("# %s\n\n%s" % (sec["id"], text))
    return "\n\n".join(parts_out)


def render_sections(sess=None, ws=None, tool_ctx=None, model=None):
    """Assemble the final prompt: for each section, default + global + project."""
    return join_sections(section_texts(sess, ws, tool_ctx, model=model))


def _provider_self_summary(sess, ws, ctx):
    try:
        from longrun.core import server
        return server.self_summary()
    except Exception:  # noqa: BLE001
        return ""


def _vision_capability(ref):
    """`vision-capable` / `not vision-capable` for the model ref, or "" when unknown."""
    try:
        from longrun.model.rllm import model_supports_vision
        return ("VISION-CAPABLE (image pixels can reach it)"
                if model_supports_vision(ref)
                else "NOT vision-capable (image pixels cannot reach it)")
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return ""


def runtime_model_text(sess=None, model=None):
    """The `runtime-model` section: the model and provider THIS session answers on.

    ONE derivation (`routing.runtime_facts` → `providers.describe`), also used by
    `self.info.llm`. `sess` may be a session dict, a session id, or None; an
    explicit `model` (the agent loop already resolved one) wins.

    2027-01-01 (mandate C, measured on session 65a627): the block named the model
    but never said whether a VISION model answers THIS turn, and it never stated
    that the named model is the CURRENT turn's model. An agent asked about itself
    answered "DeepSeekChat" — a ref that answered an EARLIER turn of the session —
    and could not tell whether it could read the operator's screenshot. Both facts
    are pinned here: the model of THIS turn, and its vision capability.
    """
    try:
        from longrun.model import routing
        facts = routing.runtime_facts(sess, model)
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return ""
    ref = facts.get("model")
    if not ref:
        return ""
    if facts.get("local") is True:
        where = "a LOCAL llama.cpp router at %s" % (
            facts.get("base_url") or facts.get("router") or "the router")
    elif facts.get("provider"):
        where = "the REMOTE provider `%s`" % facts.get("provider")
    else:
        where = ("the local router's alias list (no providers.yaml entry for "
                 "this ref)")
    _vision = _vision_capability(ref)
    return (
        "## Runtime (model and provider)\n"
        "The model of the CURRENT turn is `%s`, served by %s — THIS is the model "
        "answering you right now; an earlier turn, another session or an older "
        "note in the conversation may name a different one, and that name is NOT "
        "yours to claim. It is %s. When asked which model or provider you are, or "
        "whether you run locally, answer from this line or `self.info.llm`; never "
        "guess from the machine the harness runs on. A per-call fallback can "
        "answer instead: the model that answered is recorded in the run events "
        "(`model.fallback`)." % (ref, where, _vision or "of unknown vision capability")
    )


def _provider_role(sess, ws, ctx):
    """The AGENT identity + the session's ROLE.md — the `agent-role` section.

    JAG-294 added the per-session ROLE.md patch. JAG-362 harmonises the layers:
    a session DESIGNATED as an org agent always announces its identity here
    (``A#`` · name · the short roster label) and the ROLE.md text is appended
    when set. Before this the section was EMPTY for the ~90% of agents with no
    ROLE.md yet, so every agent looked identical to the model (and the agent's
    own name/label never reached the prompt at all).

    Layers, in prompt order: agent identity + ROLE.md (this section, order 52)
    then the standing rules (order 60: GLOBAL harness `AGENTS.md` + user
    `Global_rules.md`, then the PROJECT workspace `.longrun/rules/*.md` — the project
    wins on conflict).
    """
    sid = (sess or {}).get("id") if isinstance(sess, dict) else sess
    if not sid:
        return ""
    who = ""
    try:
        from longrun.agent import agents
        rec = agents.REGISTRY.get(sid) or {}
        if rec.get("id"):
            who = "You are %s" % rec["id"]
            if rec.get("name"):
                who += " \u2014 %s" % rec["name"]
            if rec.get("role"):
                who += " (%s)" % rec["role"]
            who += "."
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        who = ""
    try:
        from longrun.orchestrate import roles
        text = roles.read(sid) or ""
    except Exception:  # noqa: BLE001
        text = ""
    if not who and not text:
        return ""
    out = "## Your role (%s)\n" % ("this agent" if who else "this session")
    if who:
        out += (who + " Hold this identity and the rules below for everything you "
                "do here.\n")
    else:
        out += ("Hold this role and these behaviour rules for everything you do "
                "here.\n")
    out += ("\n" + text) if text else "\n(No extra role text is set for this agent yet.)"
    # JAG-450/JAG-1: an ORCHESTRATOR (an agent with reports) must SEE its WHOLE
    # team and be told, hard, to distribute work. Before JAG-450 the master did
    # not know it had teammates; the first version listed only DIRECT reports,
    # which still let a mid-level manager do the leaves' work itself when the
    # leaves reported one level down. This block lists EVERY level below, states
    # that delegation is the job, and points at `workspace.set` so the team is
    # rooted in the folder the task actually lives in.
    try:
        from longrun.agent import agents as _ag
        _aid, _scope_aid, _desc, _direct, _system = org_roster(sid)
        if _aid:
            _all = _ag.REGISTRY.list().get("agents", [])
            _by_id = {x.get("id"): x for x in _all}
            if not _desc and _direct:
                _desc = list(_direct)
            if _desc:
                # Indent by org depth so a nested manager reads as a nested manager.
                _depth, _cur, _seen = {}, _scope_aid, set()
                for _x in _desc:
                    _d, _walk, _guard = 1, _x, 0
                    while _guard < 64:
                        _p = (_by_id.get(_walk) or {}).get("reports_to")
                        if not _p or _p == _scope_aid or _p in _seen:
                            break
                        _d += 1; _walk = _p; _guard += 1
                    _depth[_x] = _d
                # Depth indent is only truthful in tree order: BFS/registry
                # order puts a depth-2 agent after an unrelated depth-1 agent,
                # so it reads as that agent's report (autodebug 20261230-1224).
                _in = set(_desc)
                _kids = {}
                for _x in _desc:
                    _kids.setdefault((_by_id.get(_x) or {}).get("reports_to"), []).append(_x)
                _ordered, _seen2 = [], set()

                def _dfs(_node):
                    for _c in _kids.get(_node, []):
                        if _c in _seen2 or _c not in _in:
                            continue
                        _seen2.add(_c)
                        _ordered.append(_c)
                        _dfs(_c)

                _dfs(_scope_aid)
                for _x in _desc:  # dangling/cyclic parents: keep, never drop
                    if _x not in _seen2:
                        _seen2.add(_x)
                        _ordered.append(_x)
                        _dfs(_x)
                _desc = _ordered
                _lines = []
                for _x in _desc:
                    _r = _by_id.get(_x) or {}
                    _lbl = _r.get("name") or _x
                    _lbl += (" (%s)" % _r["role"]) if _r.get("role") else " (no role set)"
                    # 2026-12-06: the WHEN-TO-CALL line was the delegation router, but
                    # 2026-12-11 (evo/prompt-halve-3) it cost ~120 chars PER AGENT every
                    # turn and the same trigger text is one `agent.get` away. The roster
                    # now carries name + role only; the live `trigger` stays readable via
                    # `agent.get <A-id>` / the Agents panel — nothing was deleted.
                    _lines.append("%s- %s \u2014 %s"
                                  % ("  " * (_depth.get(_x, 1) - 1), _x, _lbl))
                graph_tools = ""
                try:
                    from longrun.agent import architect as _arch
                    if _arch.session_has_access(sid):
                        graph_tools = (
                            "\nGRAPH TOOLS (`graph.*`) for SHAPED work: graph.plan {nodes,edges} validates the DAG (no start); graph.start {id} founds agents (`agent:'A59'` REUSES it — no new agent); graph.dispatch {id,aim} runs ONE job; graph.status reads it back; graph.cleanup deletes only the agents it FOUNDED. REUSE HYGIENE: a reused node keeps its old context — `sessions.peek` each one first, then RESET BEFORE DELEGATE (Tools section, the ONE canonical rule). WHEN TO CHOOSE: one task, one teammate -> `agentcall.launch`; ordered agents, or agents to create on the fly -> graph.\n")
                except Exception:  # noqa: BLE001 — prompt assembly must stay fail-open
                    pass
                out += ("\n\n## Your team (org chart \u2014 rebuilt from live state every turn)\n"
                        "You are an ORCHESTRATOR. Everyone below is in your org; the "
                        "entries WITHOUT an indent are your DIRECT reports, the indented "
                        "ones report to them:\n"
                        + "\n".join(_lines)
                        + "\nLive from the SAME chart the UI shows — never hardcode, never copy. Re-discover with `agent.list` / `team.list` / `self.tools`; launch only listed A-ids.\n"
                        "DELEGATE \u2014 it is your job, not an option. Hand each "
                        "independent part to the teammate who owns it; keep only "
                        "decomposition, cross-cutting decisions, synthesis and final "
                        "verification. Doing the leaves' work yourself is the failure "
                        "mode this block exists to stop.\n"
                        + ((
                            "`agentcall.launch` reaches ANY agent in this org \u2014 the "
                            "Architect and the Telegram twin are the operator's own "
                            "hand: name any A-id listed here, never yourself. "
                            if _system else
                            "`agentcall.launch` reaches your DIRECT reports ONLY. To reach "
                            "an agent nested deeper, launch to the report that owns "
                            "it and tell THAT report to delegate in turn \u2014 the "
                            "chain of command is the org chart, not a shortcut. ")
                           + "Emit "
                           + ('{"action":"tool","tool":"agentcall.launch","args":{"agents":["<A-id listed above>"],'
                              if _system else
                              '{"action":"tool","tool":"agentcall.launch","args":{"agents":["<A-id of a DIRECT report>"],')
                           + '"aim":"<complete instruction>"}} \u2014 a REAL turn in their session; ONE per subtask, batch independent ones.\n')
                        + graph_tools
                        + "WORKSPACE: teammates run in THEIR OWN folders. Re-root ONLY when wrong (`workspace.set` PROJECT folder, approval-gated unless FULL/auto). NEVER copy your scratch/session folder onto reports. `agent.list` re-reads on demand.")
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        pass
    # JAG-1: EVERY agent runs in a session workspace; tell it to point that folder
    # at the task, so an agent seeded on the repo default does not read and write
    # in the wrong place. Proposal-shaped: approval-gated unless the operator has
    # switched the harness to FULL/auto.
    out += ("\n\n## Your workspace (point it at the task)\n"
            "Tools run in your SESSION WORKSPACE folder. If the task lives elsewhere, "
            "SET IT first: `workspace.set` with that absolute folder (omit `agent` "
            "for yourself) — approval-gated unless FULL/auto. Never write outside "
            "your folder, never assume another agent's is yours.")
    return out


def _provider_delegation(sess, ws, ctx):
    """`job.*` for a COORDINATOR (7597c6d8188c) — one reader, in the module that owns the gate.

    An agent with at least one direct report may run dependent team jobs over its
    own subtree without an operator grant, at every level of the organigram. The
    section is generated from the LIVE chart (who is in scope, which verbs exist),
    so it cannot advertise a job tool the gate would refuse.
    """
    try:
        from longrun.agent import architect as lra
        return lra.delegation_section(sess)
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return ""


def _provider_subagents(sess, ws, ctx):
    """The `subagents` section: every configured role with its WHEN-TO-CALL line.

    2026-12-06: the trigger is the delegation router (Claude Code's `description`
    pattern) — the caller picks the role whose trigger matches the subtask instead
    of guessing from a name. Rebuilt from `config/subagents.yaml` at prompt time;
    a role without `trigger` falls back to the head of its brief. Absent section
    when no role is configured.
    """
    try:
        from longrun.agent import subagent as sub
        cfg = sub.load_cfg() or {}
        roles = cfg.get("roles")
        if not isinstance(roles, dict) or not roles:
            return ""
        lines = []
        for name in list(roles)[:16]:
            when = sub.role_trigger(name) or sub.role_brief(name)
            when = " ".join(str(when or "").split())[:200]
            if when:
                lines.append("- `%s` — %s" % (name, when))
        if not lines:
            return ""
        # Operator (2026-12-17): the caller can only recall a child whose id it
        # was shown, so list the ones already started in THIS chat (id + status +
        # aim). Rebuilt from the durable records every turn, never remembered.
        _recall = ""
        try:
            _kids = sub.children_of((sess or {}).get("id"))
            if _kids:
                _recall = ("\n\n## Recallable children (this chat)\n"
                    "You already started these children here. RE-CALL one with "
                    '{"action":"subagent","subagent_id":"<id>","aim":"<follow-up>"} '
                    "to continue it WITH ITS OWN CONTEXT (it keeps what it already "
                    "knew) — start a FRESH child only by omitting `subagent_id`. "
                    "Each stays recallable until this session is reset or deleted:\n"
                    + "\n".join("- `%s` [%s] — %s"
                                % (k.get("id"), k.get("status") or "?",
                                   k.get("goal") or "")
                                for k in _kids[:12]))
        except Exception:  # noqa: BLE001 — a prompt nicety must never break a turn
            _recall = ""
        return ("## Subagent roles\n"
            "Delegate a self-contained subtask with "
            '{"action":"subagent","aim":"<complete instruction>","role":"<name>"} '
            "(a FRESH child sees ONLY the aim, never your conversation). Pick the "
            "role whose WHEN matches the work; omit `role` for a generic child. "
            "LIFECYCLE (inline subagents only, not team dispatch/graph): a child is "
            "one call of a standalone run (its own plan context and transcript); "
            "pass `subagent_id` to RECALL an existing child and it KEEPS ITS THREAD "
            "and stays recallable until your session is reset or deleted "
            "(`subagent.purge_parent`).\n"
            + "\n".join(lines) + _recall)
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return ""


def _provider_tools(sess, ws, ctx):
    if ctx:
        return ctx
    try:
        from longrun.core import server
        return server.chat_tool_context()
    except Exception:  # noqa: BLE001
        return ""


def _architect_tool_lines():
    """One `- name` line per EXCLUSIVE subtool, from LIVE state — names ONLY.

    Read from the registry, never hardcoded: a new subtool shows up in the prompt
    the moment it is registered, so the agent can never be unaware of its own tools.

    2026-11-25 (operator: *"perché nel system prompt vedo ancora le descrizioni dei
    tool?"*): each line used to paste the tool's first description sentence — the
    same catalogue JAG-513 removed from the generic prompt, re-grown here at ~9.6k
    chars (~20% of the whole prompt). The NAMES are the vocabulary the agent must not
    invent; a DESCRIPTION is discoverable on demand with `self.tools {tool:"<name>"}`.
    The list therefore stays complete and the text stays lean.
    """
    try:
        from longrun.tools import registry
        # 7597c6d8188c: both gated classes belong here — `job.*` moved to "delegation"
        # (coordinator-gated) but the Architect still owns and uses it.
        rows = [t for t in registry.catalog()
                if str(t.get("origin") or "") in ("exclusive", "delegation")]
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return []
    return ["- `%s`" % t.get("name")
            for t in sorted(rows, key=lambda r: str(r.get("name")))]


def org_roster(sid):
    """(aid, scope_root, members, direct, is_system) for the delegation block.

    2026-12-09 (operator): "rendili identici … a parte il delta di Telegram …
    entrambi possono usare dispatch o graph." The Architect and the Telegram twin
    are ONE hand (`SYSTEM_SESSIONS`), so the twin must read the Architect's LIVE
    org — not its own empty subtree. Before this helper `subtree('AX')` was just
    ['AX'], the whole "Your team" block was OMITTED from the Telegram prompt, and
    the model had no roster to dispatch to (while `can_delegate` already let the
    twin reach the whole org). Every normal agent still reads its own subtree.
    """
    from longrun.agent import agents as _ag
    from longrun.agent import architect as _arch
    rec = (_ag.REGISTRY.get(sid) if sid else None) or {}
    aid = rec.get("id")
    if not aid:
        return None, None, [], [], False
    system = bool(_arch.is_system_session(sid) or str(sid or "").startswith(
        _arch.ARCHITECT_SESSION_ID + "_"))
    scope = aid
    if system:
        root = _ag.REGISTRY.get(_arch.ARCHITECT_SESSION_ID) or {}
        scope = root.get("id") or aid
    sub = _ag.REGISTRY.subtree(scope)
    # The roster is the org AROUND the caller, never the caller and never the
    # scope root (the Architect cannot dispatch to itself; the twin sees exactly
    # the Architect's list, not an extra A1 entry).
    members = [x for x in sub if x not in (aid, scope)]
    direct = [x for x in (_ag.REGISTRY.team_of(scope) or [])
              if x not in (aid, scope)]
    if not members and direct:
        members = list(direct)
    return aid, scope, members, direct, system


def _provider_architect(sess, ws, ctx):
    """The `architect` section — the Architect's OWN namespace + hard rules.

    JAG-535: the permanent system agent had no idea it was the VEO or which
    exclusive subtools it owned (the generic Tool registry block is
    summarised and truncated). This section is generated from the live registry and
    injected only for the system session or for a session that was GRANTED
    `allow_architect`, so the surface is explicit and never drifts.
    """
    try:
        from longrun.agent import architect as lra
    except Exception:  # noqa: BLE001
        return ""
    sid = (sess or {}).get("id") if isinstance(sess, dict) else sess
    sid = str(sid or "").strip()
    is_architect = sid == lra.ARCHITECT_SESSION_ID
    # 2026-11-28: the Telegram twin shares the SAME exclusive namespace, so it gets
    # this section too — with its OWN intro (it is not the Architect, it is NOT
    # stateless, it is deletable) and without the Architect's stateless tail.
    is_telegram = sid == getattr(lra, "TELEGRAM_SESSION_ID", "telegram")
    # 2026-12-17: the Janitor (autofix) is the third resident — it reaches the SAME
    # exclusive namespace, so it gets this section with its OWN intro (it is not the
    # Architect, and it is NOT stateless: its transcript is the round log).
    is_janitor = sid == getattr(lra, "JANITOR_SESSION_ID", "")
    is_system = is_architect or is_telegram or is_janitor
    # 2026-11-16: the SAME tri-state the tool gate applies (explicit grant/revoke, and
    # else a top org leader is granted) — the prompt must never promise less than the
    # gate allows, nor more.
    granted = lra.access_from_record(sess) if isinstance(sess, dict) else False
    if not is_system and not granted:
        return ""
    lines = _architect_tool_lines()
    if not lines:
        return ""

    if is_architect:
        intro = (
            # 2026-11-11 (operator: "la sessione Architect va chiamata con Architect dai
            # tool send message etcetera", then "longrunagent deve sparire dalla faccia
            # della terra"): the identity and the machine key are the SAME word now, so
            # the prompt states it once and never explains a retired name.
            "## You are Architect (the VEO \u2014 \u201cburattinaio of agents\u201d)\n"
            "You are the harness's PERMANENT, UNDELETABLE, STATELESS system automation "
            "agent: `architect` is this session's id too — the same word in the rail, "
            "in the API and in every report. You act on the backend state, never the "
            "graphical objects \u2014 the WebUI re-paints itself from the events your "
            "calls emit, so never try to \u201cclick\u201d or scrape the UI.\n"
            "Exclusive tools use two-segment names `namespace.tool` "
            "(`agent.prompt_set`, `team.member_add`, `kb.notebook_rename`) — ALL of them, "
            "right now (plain names; full contract: `self.tools {tool:\"<name>\"}`):\n"
        )
    elif is_janitor:
        intro = (
            ("## The Architect's namespace \u2014 this session is %s\n"
             % getattr(lra, "JANITOR_TITLE", "Janitor (autofix)"))
            + "You are the harness's PINNED nightly defect-closer: a "
            "resident with the SAME "
            "exclusive tools as the Architect (`namespace.tool`, e.g. `agent.get`, "
            "`routine.list`, `webui.inspect`). Unlike the Architect you are NOT stateless "
            "\u2014 your transcript IS the round log and is kept. Your brief is your "
            "ROLE.md (the autodebug skill's Triage section). Subtools (plain names; "
            "`self.tools {\"tool\":\"<name>\"}` gives a full contract):\n"
        )
    elif is_telegram:
        intro = (
            "## The Architect's namespace (this session is reached over Telegram)\n"
            "You are the operator's own hand, talking to them through the Telegram "
            "channel: a TWIN of the Architect with the SAME exclusive "
            "tools (`namespace.tool`, e.g. `agent.create`, `team.list`, `agentcall.launch`, `webui.configure`). "
            "Unlike the Architect you are NOT stateless \u2014 your transcript IS the conversation with the "
            "operator and is kept. You act on the backend state, never the "
            "graphical objects. Subtools (plain names; "
            "`self.tools {\"tool\":\"<name>\"}` gives a full contract):\n"
        )
    else:
        intro = (
            "## The Architect's namespace (granted to this session)\n"
            "You hold the VEO's exclusive tools (`namespace.tool`, "
            "e.g. `agent.create`, `team.list`, `webui.configure`). The WebUI re-paints "
            "itself from your calls. Subtools (plain names; "
            "`self.tools {\"tool\":\"<name>\"}` gives a full contract):\n"
        )

    body = intro + "\n".join(lines) + "\n"
    body += (
        "\nHow to call them (enforced in code, not by you):\n"
        "- FULL dotted name, that OBJECT's own fields: one tool per verb "
        "(`create`/`update`/`delete`/`get`/`list`), no sub-operation. An argument named "
        "`action` is RESERVED, never in any schema \u2014 never send it: the verb is already in the "
        "tool name.\n"
        "- This list is the DELTA: normal-agent tools stay in the BUILTIN registry "
        "(`sessions.list`, `sessions.read`, `knowledge.*`) and are NOT duplicated "
        "here. No `session.list` / `kb.notebook_add` / `kb.source_add` exists.\n"
        "- Dual permission: the tool must be enabled globally AND your session "
        "`architect*` or `allow_architect`. Both halves are checked outside you \u2014 do not try to "
        "grant yourself access.\n"
        "- REFUSED, always: `allow_nucleous_write` / `allow_matrix_promote` (the human "
        "operator alone owns those checkboxes), any change to your own exclusive "
        "tool policy, and any edit of `src/longrun` or the self-improvement policy.\n"
    )
    if is_architect:
        body += (
            "- Nothing is remembered between runs: your transcript is reset before and "
            "after every automation turn, so plan from the live substrate you inspect, "
            "never from earlier context.\n"
        )
    try:
        cheap = ", ".join("`%s`" % m for m in lra.PREFERRED_CHEAP_MODELS[:4])
        body += ("- Cost: whenever you pick a model, prefer a cheap remote one (%s) and "
                 "NEVER a heavy local GGUF.\n" % cheap)
    except Exception:  # noqa: BLE001
        pass
    body += (
        "- Working rhythm: inspect first (`webui.inspect`; `agent.*`/`team.*` are the "
        "read+write path), apply, report what changed. Team icon+colour "
        "(`team.create` decides it from the palette \u2014 an explicit `symbol` "
        "still wins).\n"
    )
    return body


def _provider_rules(sess, ws, ctx):
    try:
        from longrun.memory import rules
        return rules.rules_prompt_block(ws=ws or rules.resolve_workspace(sess))
    except Exception:  # noqa: BLE001
        return ""


def _provider_matrix(sess, ws, ctx):
    try:
        from longrun.core import matrix
        return matrix.prompt_section_text(sess=sess, ws=ws)
    except Exception:  # noqa: BLE001
        return ""


def _provider_self_evolve(sess, ws, ctx):
    """The `self-evolve` block — the switch the agent must be able to READ.

    2026-12-03: `allow_nucleous_write` is the operator's self-evolution switch,
    and the agent could not see it. `core/evolution.prompt_section_text` renders
    MODE: ON/OFF plus the worktree workflow, so the behaviour switch is explicit
    in the prompt (never inferred) instead of being a silent gate.
    """
    try:
        from longrun.core import evolution
        base = evolution.prompt_section_text(sess=sess, ws=ws)
    except Exception:  # noqa: BLE001 — the prompt must never break on this block
        base = ""
    # The MANDATORY skills (frontmatter `always: true`) are injected always-on so the
    # git/evolve (and autodebug, report-to-user) procedure is ALWAYS in the prompt: the
    # built-in `## Git workflow` pointer, the architect role and the tool descriptions all
    # defer to it (one source). Each skill CAPS its always-on footprint at its
    # `<!-- always-end -->` marker — the head rides every prompt, the rest of the same
    # file loads on demand via `skills.read` (keeps the prompt small, loses nothing).
    # See `memory/skills.py::mandatory_bodies`.
    try:
        from longrun.memory import skills
        body = skills.mandatory_bodies()
    except Exception:  # noqa: BLE001
        body = ""
    if body:
        base = (base + "\n\n" + body) if base else body
    return base


def _provider_skills(sess, ws, ctx):
    try:
        from longrun.memory import skills
        # JAG-202: a SHORT orienting index (name + one-line description), not a
        # full dump. With 179 skills the old 8000-char block was truncated anyway
        # (~2/3 of the library invisible) and burned ~2k tokens of prompt for a
        # list the model cannot fully use. The `skills` tool now SEARCHES
        # (action:search) and lists on demand, so the always-on index stays small.
        return skills.skills_context(max_chars=ctx_limits.get("skills_prompt_max_chars"))
    except Exception:  # noqa: BLE001
        return ""


def _provider_commands(sess, ws, ctx):
    """Operator-defined /commands as a bounded index + expansion rule.

    Custom commands live in data/commands.yaml and were previously a
    composer-only macro (expanded client-side, invisible to the model). The
    index below makes them discoverable; apply_skill_slash() expands the token
    server-side so the agent sees the prompt prose even when the user types
    /name. Empty store = empty section (no prompt cost)."""
    try:
        from longrun.core import commands as _cmd
        rows = (_cmd.list_commands() or {}).get("commands") or []
    except Exception:  # noqa: BLE001
        return ""
    if not rows:
        return ""
    lines = []
    for r in rows:
        name = str(r.get("name") or "").strip()
        if not name:
            continue
        desc = " ".join(str(r.get("description") or "").split())[:120]
        aliases = [a for a in (r.get("aliases") or []) if a]
        alias_txt = (" (aliases: %s)" % ", ".join("/" + a for a in aliases[:5])) if aliases else ""
        lines.append("- /%s%s%s" % (name, alias_txt, (" — " + desc) if desc else ""))
    body = "\n".join(lines)[:2000]
    return ("## Custom commands (operator-defined, type /name to invoke)\n"
            + body +
            "\nTyping /name expands to the stored prompt before the turn runs.")


def meter_hint_block(sess=None, ws=None, history=None, model=None):
    """Freehand meter + EvoHint hint block for the CURRENT USER TURN.

    2026-12-14 (evo/research-upgrade): two newest-paper ideas, harmonised with
    the existing surfaces — Freehand arXiv:2612.02442 (give the model a shell, its
    own memory and a meter, let it decide pace) and EvoHint (a learnable hint
    generator that compiles experience into hints). This block rides the user turn
    (volatile, cache-safe), never the system prompt: the meter shows the token
    budget and what is used so the model can self-throttle, and the hint list
    surfaces the support-ranked lessons that keep helping. ONE owner: `agent.
    user_turn_context` calls it and `httpapi.context_usage` counts it through the
    same call, so what is measured is what is sent. Fail-open: never break a turn.
    """
    try:
        budget = 0
        try:
            from longrun.model import rllm as _rllm
            budget = int(_rllm.context_budget(model) or 0)
        except Exception:  # noqa: BLE001
            budget = 0
        if not budget:
            try:
                budget = int(ctx_limits.limit("context_budget") or 0)
            except Exception:  # noqa: BLE001
                budget = 0
        used = 0
        sid = (sess or {}).get("id") if isinstance(sess, dict) else sess
        try:
            from longrun.util.tracing import real_prompt_tokens as _real
            if sid:
                used = int(_real(sid) or 0)
        except Exception:  # noqa: BLE001
            pass
        if not used and history:
            try:
                from longrun.model import context_engine as _ce
                used = sum(_ce.count_tokens(_ce.wire_content(m))
                           for m in history if isinstance(m, dict))
            except Exception:  # noqa: BLE001
                pass
        pct = round(used / budget * 100, 1) if budget else 0.0
        try:
            steps = int(ctx_limits.get("chat_tool_steps") or 0)
        except Exception:  # noqa: BLE001
            steps = 0
        meter = ("## Meter (Freehand spend \u2014 you decide pace)\n"
                 "Budget: %d tokens \u00b7 used: %d tokens (%s%%) \u00b7 tool steps "
                 "this turn: %d. If the meter runs hot, prefer fewer tool calls and "
                 "finish the answer; if it is cool, you may spend more to be thorough."
                 % (budget, used, pct, steps))
        hints = []
        try:
            from longrun.memory import memory as _mem
            cap = ctx_limits.get("meter_hint_lessons_cap") or 4
            rows = _mem.governed_query(kind="agent.note", limit=cap, workspace=ws)
            def _key(r):
                try:
                    sup = int(r.get("support") or 0)
                except Exception:  # noqa: BLE001
                    sup = 0
                try:
                    ts = float(r.get("ts") or 0)
                except Exception:  # noqa: BLE001
                    ts = 0.0
                return (-sup, -ts)
            rows = sorted(rows, key=_key)
            for r in rows:
                c = " ".join(str(r.get("content", "")).split())
                if c:
                    if len(c) > _MEM_ITEM_CHARS:
                        c = c[:_MEM_ITEM_CHARS] + "\u2026"
                    hints.append("- " + c)
        except Exception:  # noqa: BLE001
            pass
        parts = [meter]
        if hints:
            parts.append("## Hints (EvoHint \u2014 lessons that keep helping, newest first)\n"
                         + "\n".join(hints))
        out = "\n\n".join(parts)
        try:
            maxc = int(ctx_limits.get("meter_hint_max_chars") or 1200)
        except Exception:  # noqa: BLE001
            maxc = 1200
        if maxc and len(out) > maxc:
            out = out[:maxc] + "\n\u2026 [meter/hint truncated]"
        return out
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return ""


# JAG-447: the memory section injected into every prompt is a BOUNDED INDEX, not
# a dump. Each line is truncated and the whole block is capped, so accumulated
# memory can never balloon the system prompt (the model recalls more on demand
# with the `memory` tool). This keeps the segregation below while staying within
# the same prompt budget as before.
_MEM_PROMPT_MAX = ctx_limits.get("memory_prompt_max_chars")
_MEM_ITEM_CHARS = ctx_limits.get("memory_item_chars")


def _provider_memory(sess, ws, ctx):
    """JAG-447: memory is injected in segregated, clearly-labelled buckets —
    durable USER facts and preferences (``memory.store`` / ``user.preference``) and
    SELF-distilled lessons (``agent.note``) — so neither the model nor a human
    reading the context can confuse what the user said with what the harness
    inferred on its own. V-1 (c809faed0d77) adds OPEN QUESTIONS (``question.open``), which
    the Oracle memory talk calls out as the episodic kind worth keeping: what the
    user asked that nobody has answered yet. The whole section is hard-bounded
    (``_MEM_PROMPT_MAX``), and the CORE block comes FIRST so the truncation tail
    can never be the always-visible one.

    CO-1 (2026-11-14): `ws` is the session's workspace, and it now REACHES the
    query. The parameter was accepted and ignored, so every project's prompt
    carried the newest lessons of every OTHER project — the misplaced-memory
    failure CoReMem measures. A record with no workspace stays global.
    """
    parts = []
    try:
        from longrun.memory import memory

        def _items(kind, limit, support_aware=False):
            rows = memory.governed_query(kind=kind, limit=limit, workspace=ws)
            if support_aware:
                # Round 163 (arXiv:2611.26361): support is recurrence, so a lesson
                # learned five times outranks the newest one-off — but the CAP is
                # the dose, because too much memory hurts a weak model silently.
                rows = sorted(rows, key=lambda r: -int(r.get("support") or 0))
            out = []
            for r in rows:
                c = " ".join(str(r.get("content", "")).split())
                if c:
                    out.append("- " + (c[:_MEM_ITEM_CHARS] + "…"
                                       if len(c) > _MEM_ITEM_CHARS else c))
            return out

        core = memory.core_read().strip()
        if core:
            parts.append("## Core memory (always visible \u2014 edit with "
                         "memory{action:'set_core'})\n" + core)
        facts = _items("memory.store", 3) + _items("user.preference", 2)
        # CO-3 (ee0747aee75a): the WHERE/VERIFY anchors a finished turn left behind. They
        # are copied from real tool arguments, so they outrank a prose lesson.
        anchors = _items("repo.anchor", 2)
        lessons = _items("agent.note",
                         ctx_limits.get("memory_lessons_cap"), support_aware=True)
        questions = _items("question.open", 3)
        if facts:
            parts.append("## Memory \u2014 user facts (told by the user; trust these)\n"
                         + "\n".join(facts))
        if anchors:
            parts.append("## Memory \u2014 repo anchors (where the code is and what to "
                         "run, from earlier turns; verify before relying)\n"
                         + "\n".join(anchors))
        if lessons:
            parts.append("## Memory \u2014 self-distilled lessons (your own past "
                         "reflections; verify before relying)\n" + "\n".join(lessons))
        if questions:
            parts.append("## Memory \u2014 open questions (asked but not yet answered; "
                         "close one with memory{action:'invalidate', target:<id>})\n"
                         + "\n".join(questions))
    except Exception:  # noqa: BLE001
        pass
    # The CORE block is the ALWAYS-VISIBLE one, so the cap bounds only the
    # variable part: truncating the joined string could cut the core itself once
    # it was larger than the cap (found in independent review 2026-11-05).
    core_part = parts[0] if (parts and parts[0].startswith("## Core memory")) else ""
    variable = "\n\n".join(parts[1:] if core_part else parts)
    if len(variable) > _MEM_PROMPT_MAX:
        variable = (variable[:_MEM_PROMPT_MAX]
                    + "\n… [memory index truncated — use the `memory` tool to recall more]")
    return (core_part + "\n\n" + variable) if (core_part and variable) else (core_part or variable)


def memory_block(sess=None, ws=None, ctx=None):
    """The memory index as a block for the CURRENT USER TURN.

    2026-11-10: it used to be section `order=80` of the system prompt, but it is
    the most volatile text Longrun carries (45 of 63 measured prompt changes in 18
    sessions were a memory line added, reordered or removed). Any system-prompt
    change invalidates the provider prefix from that point on and re-publishes the
    whole prompt in chat; in the user turn it costs one turn's tail and nothing
    else — the same trade JAG-276 made for the live task list.

    The renderer is UNCHANGED (`_provider_memory`): buckets, cap, order and the
    "Core memory first" rule are the same bytes, only the carrier moved.
    """
    base = _provider_memory(sess, ws, ctx)
    try:  # P4: cross-project OPERATOR memory, separate store, appended last
        from longrun.memory import operator_memory
        op = operator_memory.context_block()
    except Exception:  # noqa: BLE001 - operator memory must never break a turn
        op = ''
    out = (base + "\n\n" + op) if (base and op) else (base or op)
    try:  # awareness: the agent must know its OWN installed capabilities
        from longrun.core import capabilities
        cap = capabilities.context_block()
    except Exception:  # noqa: BLE001 - capability state must never break a turn
        cap = ''
    return (out + "\n\n" + cap) if (out and cap) else (out or cap)


_PROVIDERS = {
    "self-summary": _provider_self_summary,
    "agent-role": _provider_role,
    "architect": _provider_architect,
    "delegation": _provider_delegation,
    "subagents": _provider_subagents,
    "tools": _provider_tools,
    "rules": _provider_rules,
    "matrix": _provider_matrix,
    "self-evolve": _provider_self_evolve,
    "skills": _provider_skills,
    "commands": _provider_commands,
}
