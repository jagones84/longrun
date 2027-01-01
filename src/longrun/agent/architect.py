"""architect (VEO — the burattinaio of agents) — JAG-535.

Permanent, undeletable, stateless system automation agent that manages the
substrate (Layer 2) of the Longrun harness:
  - Teamorg (`agent.*`, `team.*`, `job.*`, `routine.*`, `session.*`): full
    lifecycle of Orbit AGENTS & TEAMS (creating teams with semantic icon/colour
    chosen from the palette, provisioning agent records + dedicated workspace
    folders, assigning cheap remote LLM models, setting functional roles,
    writing system prompts in ROLE.md, and assigning agents to teams).
  - Universal WebUI substrate automation (`webui.*`, `provider.*`, `mcp.*`,
    `skill.*`, `kb.*`): reading and updating any configurable section of the
    platform (settings forms, rules, routing, compaction) while strictly
    enforcing safety boundaries (NEVER allowed to enable `allow_nucleous_write`
    or `allow_matrix_promote` — those belong exclusively to the human operator).
  - Naming: every exclusive tool is exactly `namespace.tool` (two segments, one
    object namespace, one explicative verb: `agent.prompt_set`, `team.member_add`,
    `kb.notebook_rename`). No deeper dotted paths: they produced unreadable names
    (`architect.teamorg.agents.prompt.set`) and unordered panels.
  - Dual-permission gate: an exclusive tool can execute ONLY when:
      1) the tool is enabled in the global Tool registry (`config/tools.yaml` /
         overlay), AND
      2) the calling session is either the permanent `architect` system
         session itself or a session explicitly granted `allow_architect`
         access.
  - Stateless execution: every automation invocation clears the `architect`
    session history before and after running, injects a section-specific system
    prompt, and uses the configured `roles.architect.model` (or `@chat` to
    follow the active session's model, preferring cheap cloud models).
"""
import json
import logging
import os
import re
import time

log = logging.getLogger("longrun.architect")

from longrun.agent import automation_log
from longrun.util import paths
from longrun.util.fswrite import safe_id

ARCHITECT_SESSION_ID = "architect"
ARCHITECT_TITLE = "Architect"

#: 2026-11-28: the Telegram channel's dedicated session — a TWIN of the Architect.
#: It shares every SYSTEM-session behaviour (always `allow_architect`, the system
#: prompt namespace, the whole-org job scope), so any future change to the
#: Architect's systemic handling applies to it automatically. It keeps its OWN
#: transcript and, unlike the Architect, it CAN be deleted (deleting clears the
#: Telegram binding ⇒ re-onboarding).
TELEGRAM_SESSION_ID = "telegram"
TELEGRAM_TITLE = "Telegram"
#: 2026-12-17 (operator): the Janitor (autofix) is a PINNED resident session, like
#: the Architect — undeletable, reaching the exclusive tools through the SAME
#: `SYSTEM_SESSIONS` set. Its session id is the one the `autodebug-janitor` routine
#: already drives; it keeps its OWN transcript (the round log) and is NOT stateless.
JANITOR_SESSION_ID = "bfd5e48fdc50"
JANITOR_TITLE = "Janitor (autofix)"
#: 2026-12-31 (operator): the Doc Keeper is the second pinned resident of the
#: same idea — the recurring round that REVISES the documents against the code
#: and keeps their freshness dates honest. Its session id is the one the
#: `doc-keeper` routine drives (`orchestrate/doc_keeper.py`); it keeps its own
#: transcript (the round log) and is NOT stateless.
DOC_KEEPER_SESSION_ID = "doc-keeper"
DOC_KEEPER_TITLE = "Doc Keeper"
#: Titles the janitor carried BEFORE the operator's 2026-12-17 rename: a store
#: written under one of these is repaired to `JANITOR_TITLE` at boot, the same
#: one-time rule the Architect's `_LEGACY_TITLE` follows.
_LEGACY_JANITOR_TITLES = ("Autodebug Janitor",)
#: The ONE table of resident SYSTEM sessions: (id, title, stateless, undeletable).
#: `SYSTEM_SESSIONS` (who is systemic), `UNDELETABLE_SESSIONS` (who the delete guard
#: refuses) and the boot ensure all derive from THIS, so a new resident is added
#: ONCE and the gates can never drift apart.
RESIDENTS = (
    (ARCHITECT_SESSION_ID, ARCHITECT_TITLE, True, True),
    (TELEGRAM_SESSION_ID, TELEGRAM_TITLE, False, False),
    (JANITOR_SESSION_ID, JANITOR_TITLE, False, True),
    (DOC_KEEPER_SESSION_ID, DOC_KEEPER_TITLE, False, True),
)
#: The ONE set of resident SYSTEM sessions. Every "is this a system session?"
#: question (`is_system_session`, the access gates, `coordinator_scope`) reads
#: THIS, never a bare literal, so the residents cannot drift apart.
SYSTEM_SESSIONS = tuple(r[0] for r in RESIDENTS)
#: The residents the delete guard refuses by IDENTITY (`is_undeletable`). Telegram
#: is deliberately absent: the operator may remove it (that clears the binding).
UNDELETABLE_SESSIONS = tuple(r[0] for r in RESIDENTS if r[3])
# 2026-11-11 (operator: "longrunagent deve sparire dalla faccia della terra"):
# the identity is `architect` in every surface — session id and file name,
# /api/architect/*, roles.architect, allow_architect, the prompt section and the
# event kinds. The retired name survives in ONE place only, `_LEGACY_*` below,
# because the migration must recognise the files and fields it renames.
_LEGACY_SESSION_ID = "longrunAgent"
_LEGACY_FIELD = "allow_longrun_agent"
_LEGACY_KIND = "longrun_agent."
_LEGACY_TITLE = "longrunAgent · VEO"
_MIGRATED = False
#: The access GRANT lives on the sessions it was given to, whose file names never
#: carried the retired id — so it needs its own pass and its own marker.
_FLAGS_MIGRATED = False
_FLAGS_MARKER = ".identity-flags-migrated"

# Identifier-bearing JSON keys: only these carry a session/run id, so only these
# are rewritten by the migration. Prose (a message body, a note) is never touched.
# `key` is the address a task GRAPH is stored under — omitting it renamed
# `longrunAgent.json` to `architect.json` while the file still claimed `key:
# longrunAgent`, and the next `taskgraph.save()` wrote a SECOND file there while
# every read by session id served the frozen one (2026-11-14).
_IDENT_KEYS = frozenset({
    "id", "key", "session", "sessions", "session_id", "sid", "run", "run_id",
    "agent", "agent_id", "by", "from", "to", "sender", "target", "owner",
    "workspace", "path", "source", "deleted", "allow_architect",
})


# Prefer cheap remote cloud models by default; never a heavy local GGUF unless
# the operator explicitly selects one.
# 2026-12-20 (routing reality, measured): the workhorse is Muse Ember 1.1 and
# the quality fallback is Muse Ember — the refs the live routing actually
# resolves. `deepseek:` direct is network-unreachable from this host and glm
# is out of every chain, so neither is offered here any more: a preference
# list naming dead models teaches delegates to pick them.
PREFERRED_CHEAP_MODELS = (
    "openrouter:meta/muse-ember-1.1",
    "openrouter:meta/muse-ember",
)

# 74036951a4ad: the Teamorg automation snapshot is BUILT to this budget, not cut to it.
# Measured 2026-11-08: the `agents` section was 32,162 chars for 94 agents and the
# model received its first 6,000 — invalid JSON, no teams, a fifth of the org.
# 24k holds the WHOLE 94-agent roster (measured 17,095 chars) and still leaves
# room for the in-scope ROLE.md heads; a scope of one team costs ~4k.
AUTOMATE_SNAPSHOT_MAX_CHARS = 24000
AUTOMATE_PROMPT_HEAD_CHARS = 400     # how much of one ROLE.md a snapshot may carry
TEAM_ROLE_HEAD_CHARS = 300           # how much of a team ROLE.md the snapshot may carry

# Safety boundary: keys that architect is strictly forbidden from mutating.
FORBIDDEN_SAFETY_KEYS = frozenset({
    "allow_nucleous_write",
    "allow_matrix_promote",
    "approvals.allow_nucleous_write",
    "approvals.allow_matrix_promote",
})

# Semantic keyword map over teams._PALETTE so architect picks an icon+colour
# that matches the team's domain/meaning from the palette, falling back to
# teams.symbol_for_name(name) when no keyword matches.
_SEMANTIC_PALETTE_KEYWORDS = (
    # index 0: ("🚀", "#3B82F6") — launch, deploy, release, infra, devops, core, platform, velocity
    (0, ("launch", "deploy", "release", "infra", "devops", "ops", "core", "platform", "rocket", "ship", "prod", "build", "cloud")),
    # index 1: ("📣", "#F97316") — comms, marketing, outreach, social, pr, media, content, support, sales
    (1, ("comm", "market", "outreach", "social", "pr", "media", "content", "brand", "voice", "sales", "support", "growth", "news")),
    # index 2: ("🚨", "#EF4444") — security, redteam, incident, sre, guard, alert, audit, defense, triage
    (2, ("sec", "red", "incident", "sre", "guard", "alert", "audit", "defen", "triage", "risk", "vuln", "SOC", "fire")),
    # index 3: ("🧪", "#F59E0B") — qa, test, lab, research, benchmark, eval, experiment, science
    (3, ("qa", "test", "lab", "research", "bench", "eval", "experim", "scien", "verify", "quality", "probe")),
    # index 4: ("🧠", "#8B5CF6") — ai, ml, llm, agent, brain, planner, arch, data,rag, memory, knowledge
    (4, ("ai", "ml", "llm", "agent", "brain", "plan", "arch", "data", "rag", "mem", "know", "think", "reason", "model", "neural")),
    # index 5: ("💰", "#22C55E") — fin, cost, billing, quant, trade, rev, budget, econ, commerce
    (5, ("fin", "cost", "bill", "quant", "trad", "rev", "budget", "econ", "pay", "money", "bank", "invest")),
    # index 6: ("🗺️", "#14B8A6") — nav, map, discovery, search, web, scrape, explore, route, Product, design
    (6, ("map", "nav", "discov", "search", "web", "scrap", "explor", "rout", "product", "ux", "ui", "design", "front")),
    # index 7: ("🎮", "#A855F7") — game, sim, creative, studio, video, audio, mobile, android, app
    (7, ("game", "sim", "creat", "studio", "video", "audio", "mobile", "android", "app", "play", "3d", "render")),
)


def choose_team_symbol(name, description="", explicit_symbol=None, explicit_color=None):
    """Pick `(symbol, color)` from `teams._PALETTE` based on semantic meaning of `name`/`description`.

    An explicit symbol or colour always wins. Otherwise architect matches the
    team name/description against the semantic domain map over `_PALETTE`, and
    falls back to `teams.symbol_for_name(name)` so the choice is always from the
    official palette and deterministic.
    """
    from longrun.orchestrate import teams as teams_mod
    palette = teams_mod.PALETTE
    sym_default, col_default = teams_mod.symbol_for_name(name)
    text = ("%s %s" % (name or "", description or "")).lower()
    chosen_sym, chosen_col = sym_default, col_default
    best_hits = 0
    for idx, words in _SEMANTIC_PALETTE_KEYWORDS:
        if idx >= len(palette):
            continue
        hits = sum(1 for w in words if w.lower() in text)
        if hits > best_hits:
            best_hits = hits
            chosen_sym, chosen_col = palette[idx]
    final_sym = str(explicit_symbol).strip()[:8] if explicit_symbol else chosen_sym
    final_col = str(explicit_color).strip()[:16] if explicit_color else chosen_col
    return final_sym, final_col


# ------------------------------------------------------------------ schemas ---

TOOL_SCHEMAS = {
    "agent.create": {
        "description": (
            "agent.create — Provision a new org agent record (and its underlying "
            "session + dedicated workspace directory under ~/.longrun/workspaces), optionally setting its "
            "functional role, cheap remote LLM model, system prompt (ROLE.md), manager (`reports_to`), "
            "and team membership in one atomic substrate operation."
        ),
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Unique human-readable agent name (e.g. 'Backend Lead')."},
            "role": {"type": "string", "description": "Short functional role label (e.g. 'backend-architect')."},
            "prompt": {"type": "string", "description": "System prompt / ROLE.md instructions for this agent."},
            "trigger": {"type": "string", "description": "WHEN TO CALL this agent — one sentence naming the scenarios/timing a manager should delegate to it (the delegation router the manager reads in its prompt). Trigger conditions, not capabilities."},
            "model": {"type": "string", "description": "Optional <provider>:<model> ref (defaults to a cheap remote model)."},
            "reports_to": {"type": "string", "description": "Optional manager agent ID (e.g. 'A1') or session ID."},
            "team": {"type": "string", "description": "Optional team ID ('T1') or team name to assign the agent into."},
            "workspace": {"type": "string", "description": "Optional workspace folder path (auto-created under workspaces/ if omitted)."},
            "daily_budget": {"type": "integer", "description": "Optional daily run cap (0 = unlimited)."},
        },
        "required": ["name"],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "create",
    },
    "agent.update": {
        "description": (
            "agent.update — Update the editable properties of an existing org agent "
            "in ONE call: display name, functional role, manager (`reports_to`), LLM model, workspace "
            "folder and daily budget. Only the properties you pass are touched, so this one tool replaces "
            "the old per-property setters. `model:'auto'` re-picks a cheap remote cloud model."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Target agent ID ('A3'), session ID, or agent name."},
            "name": {"type": "string", "description": "New display name."},
            "role": {"type": "string", "description": "Functional role title (e.g. 'qa-engineer', 'researcher')."},
            "trigger": {"type": "string", "description": "WHEN TO CALL this agent — one sentence of trigger conditions a manager should delegate on ('' clears it)."},
            "reports_to": {"type": "string", "description": "Manager agent ID ('A1'), or '' to make the agent a root."},
            "model": {"type": "string", "description": "Model ref (`<provider>:<model>`), or 'auto' for the cheap remote default."},
            "workspace": {"type": "string", "description": "Workspace folder path (created if missing)."},
            "daily_budget": {"type": "integer", "description": "Daily run cap (0 = unlimited)."},
        },
        "required": ["agent"],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "update",
    },
    "agent.get": {
        "description": (
            "agent.get — Read ONE agent's full record (id, session, name, role, model, "
            "manager, teams, budget) plus its ROLE.md size. Ground truth before any update or delete."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Agent ID ('A3'), session ID, or agent name."},
        },
        "required": ["agent"],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "get",
    },
    "agent.list": {
        "description": (
            "agent.list — List the designated agents as a readable org tree, ONE line "
            "per agent (id, name, role, manager, SESSION id); read one with agent.get. "
            "Pass `of` to list only ONE agent's SUBTREE (a boss lists its own team). "
            "Read-only; available to every session — no grant."
        ),
        "type": "object",
        "properties": {
            "of": {"type": "string",
                   "description": "List only this agent's subtree (an A-id, session id or name). Omit for the whole org."},
        },
        "required": [],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "list",
    },
    "agent.delete": {
        "description": (
            "agent.delete — Remove an agent COMPLETELY: un-designate it (its direct "
            "reports are re-parented to nobody), scrub it from jobs and teams, delete its routines, and by "
            "default also delete its session (with graph/run artifacts and its knowledge notebook) and its "
            "workspace folder. Session and workspace are only removed when they are safe to remove."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Agent ID ('A3'), session ID, or agent name."},
            "session": {"type": "boolean", "description": "Delete the underlying session too (default true)."},
            "workspace": {"type": "boolean", "description": "Delete the dedicated workspace folder too (default true; only folders under the workspaces root are removed)."},
        },
        "required": ["agent"],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "delete",
    },
    "agent.prompt_set": {
        "description": (
            "agent.prompt_set — Write an agent's system prompt (`ROLE.md`) in the "
            "substrate and broadcast `roles.update` so the WebUI and Orbit table refresh immediately."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Target agent ID ('A3'), session ID, or agent name."},
            "prompt": {"type": "string", "description": "Full ROLE.md system prompt text for the agent."},
        },
        "required": ["agent", "prompt"],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "prompt_set",
    },
    "agent.prompt_get": {
        "description": (
            "agent.prompt_get — Read an agent's system prompt (`ROLE.md`) together "
            "with its path and size, so an edit is never blind."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Target agent ID ('A3'), session ID, or agent name."},
        },
        "required": ["agent"],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "prompt_get",
    },
    "agent.prompt_clear": {
        "description": (
            "agent.prompt_clear — Delete an agent's `ROLE.md` system prompt, so the "
            "agent falls back to the harness defaults. Broadcasts `roles.update`."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Target agent ID ('A3'), session ID, or agent name."},
        },
        "required": ["agent"],
        "_origin": "exclusive",
        "_namespace": "agent",
        "_subtool": "prompt_clear",
    },
    "team.create": {
        "description": (
            "team.create — Spin up a new team (`TN`) with a semantic icon and colour "
            "selected by architect from the official palette based on the team name/purpose, plus a dedicated "
            "team workspace directory, and optionally provision or assign member agents in one call."
        ),
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Team name (e.g. 'Security Red Team', 'Frontend Platform')."},
            "description": {"type": "string", "description": "Optional team mission / description."},
            "symbol": {"type": "string", "description": "Optional explicit emoji/symbol override from palette."},
            "color": {"type": "string", "description": "Optional explicit hex colour override."},
            "members": {
                "type": "array",
                "description": "Optional list of existing agent IDs/names OR new agent spec dicts ({name, role, prompt, model, reports_to}) to provision and assign.",
            },
        },
        "required": ["name"],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "create",
    },
    "team.update": {
        "description": (
            "team.update — Edit a team's own properties: name, description, symbol, "
            "colour, and (with `regenerate_icon`) re-ask architect for the palette icon that matches the "
            "current name + description. Members are NOT touched here."
        ),
        "type": "object",
        "properties": {
            "team": {"type": "string", "description": "Team ID ('T1') or team name."},
            "name": {"type": "string", "description": "New team name."},
            "description": {"type": "string", "description": "New team mission / description."},
            "symbol": {"type": "string", "description": "Explicit symbol from the palette."},
            "color": {"type": "string", "description": "Explicit hex colour."},
            "regenerate_icon": {"type": "boolean", "description": "Ask architect to pick the symbol+colour that matches the name and description."},
        },
        "required": ["team"],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "update",
    },
    "team.delete": {
        "description": (
            "team.delete — Delete a team. Member agents are NOT deleted: they only "
            "lose the team link. This cannot be undone."
        ),
        "type": "object",
        "properties": {
            "team": {"type": "string", "description": "Team ID ('T1') or team name."},
        },
        "required": ["team"],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "delete",
    },
    "team.get": {
        "description": (
            "team.get — Read ONE team's record (id, name, description, symbol, colour, "
            "members) plus the official palette."
        ),
        "type": "object",
        "properties": {
            "team": {"type": "string", "description": "Team ID ('T1') or team name."},
        },
        "required": ["team"],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "get",
    },
    "team.list": {
        "description": (
            "team.list — List every team with its members, plus the official icon palette."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "list",
    },
    "team.member_add": {
        "description": (
            "team.member_add — Put an existing agent into a team and sync the Orbit "
            "constellation."
        ),
        "type": "object",
        "properties": {
            "team": {"type": "string", "description": "Team ID ('T1') or team name."},
            "agent": {"type": "string", "description": "Agent ID ('A3'), session ID, or agent name."},
        },
        "required": ["team", "agent"],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "member_add",
    },
    "team.member_remove": {
        "description": (
            "team.member_remove — Take an agent out of a team (the agent itself is "
            "untouched) and sync the Orbit constellation."
        ),
        "type": "object",
        "properties": {
            "team": {"type": "string", "description": "Team ID ('T1') or team name."},
            "agent": {"type": "string", "description": "Agent ID ('A3'), session ID, or agent name."},
        },
        "required": ["team", "agent"],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "member_remove",
    },
    "team.models_set": {
        "description": (
            "team.models_set — Apply the team model policy in ONE call: a lead model "
            "for the agents someone inside the team reports to, a member model for "
            "everyone else, and at most `local_slots` local models kept per machine "
            "among the non-leads. Omitted models fall back to the harness defaults; "
            "each agent's session model is updated with its record."
        ),
        "type": "object",
        "properties": {
            "team": {"type": "string", "description": "Team ID ('T1') or team name."},
            "lead_model": {"type": "string", "description": "Model ref for team leads (default: the cheap cloud lead model)."},
            "member_model": {"type": "string", "description": "Model ref for non-lead members (default: the cheap cloud member model)."},
            "local_slots": {"type": "integer", "description": "How many LOCAL models to keep per machine among non-leads (0 = none)."},
        },
        "required": ["team"],
        "_origin": "exclusive",
        "_namespace": "team",
        "_subtool": "models_set",
    },
    "job.create": {
        "description": (
            "job.create — Create a team job (J<n>; not an in-chat Session Job SJ<n>): "
            "an AIM (a delegation brief — NOT the durable `/goal` objective) assigned to "
            "a coordinator agent and optional workers, with optional dependencies. It is "
            "created NOT dispatched; use `job.dispatch` to run it. If you name `agents`, "
            "EXACTLY those workers run; if you name none, the coordinator's org team runs. "
            "Scope: your own "
            "subtree; the one exception is naming another team's LEAD as `coordinator` "
            "with every worker inside that lead's subtree."
        ),
        "type": "object",
        "properties": {
            "aim": {"type": "string", "description": "The job's AIM (delegation brief), in plain language. `goal` is a legacy alias. For a CHILD run, the `subagent` harness action takes `goal_mode:true` to give that child a durable /goal objective (same verifier; verdict on the collected result)."},
            "goal": {"type": "string", "description": "Legacy alias of `aim` (older clients/models)."},
            "coordinator": {"type": "string", "description": "Coordinator agent ID/name (optional)."},
            "agents": {"type": "array", "description": "Worker agent IDs/names. When you name workers, exactly those run; when omitted, the coordinator's org team runs."},
            "deps": {
                "anyOf": [{"type": "array"}, {"type": "object"}],
                "description": "Worker dependencies: the map {agent: [agents]} "
                               '(canonical) or an array of {"agent": "A61", '
                               '"depends_on": ["A60"]} items.',
            },
            "mode": {"type": "string",
                     "description": "'coordinator' (default: the coordinator plans, then "
                                    "aggregates) or 'run' (every worker gets the aim "
                                    "directly, no planning turn)."},
            "blocked_by": {"type": "array", "description": "Optional list of job IDs that must finish first."},
            "labels": {"type": "array",
                       "description": "Optional free-form tags (55e40a9f2961), e.g. ['security','ui']."},
            "priority": {"type": "integer",
                         "description": "Optional issue priority 0-4 (55e40a9f2961; 0 = none, 1 = urgent, 4 = low)."},
        },
        "required": [],
        "anyOf": [{"required": ["aim"]}, {"required": ["goal"]}],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "create",
    },
    "job.update": {
        "description": (
            "job.update — Edit an EXISTING job in place: aim, coordinator, workers, "
            "mode, worker deps, blocked_by. Only the fields you pass are touched; a "
            "running job cannot be edited. Use it to re-assign a job to the right "
            "agents instead of deleting and recreating it."
        ),
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "Job ID ('J2')."},
            "aim": {"type": "string", "description": "New AIM (delegation brief), in plain language. `goal` is a legacy alias."},
            "goal": {"type": "string", "description": "Legacy alias of `aim` (older clients/models)."},
            "coordinator": {"type": "string", "description": "New coordinator agent ID/name."},
            "agents": {"type": "array", "description": "New worker list (agent IDs/names)."},
            "deps": {
                "anyOf": [{"type": "array"}, {"type": "object"}],
                "description": "Worker dependencies: the map {agent: [agents]} "
                               '(canonical) or an array of {"agent": "A61", '
                               '"depends_on": ["A60"]} items.',
            },
            "mode": {"type": "string",
                     "description": "'coordinator' (default: plan + aggregate) or 'run' "
                                    "(workers get the aim directly)."},
            "blocked_by": {"type": "array", "description": "Job IDs that must finish first."},
            "labels": {"type": "array",
                       "description": "Replace the job's tags (55e40a9f2961), e.g. ['security','ui']."},
            "priority": {"type": "integer",
                         "description": "Set the issue priority 0-4 (55e40a9f2961; 0 = none, 1 = urgent, 4 = low)."},
        },
        "required": ["job"],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "update",
    },
    "job.comment": {
        "description": (
            "job.comment — Append a note to a job's discussion thread, so the "
            "back-and-forth about an issue is RECORDED on the issue itself and "
            "readable later (job.get carries `comments`), instead of dying with the "
            "session that wrote it. The author is you. Use it to report progress, "
            "flag a blocker, or hand a finding to whoever owns the job next."
        ),
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "Job ID ('J2')."},
            "text": {"type": "string", "description": "The comment text (plain language)."},
        },
        "required": ["job", "text"],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "comment",
    },
    "job.dispatch": {
        "description": (
            "job.dispatch — Run an existing job (coordinator + workers in dependency "
            "waves). This spends real model calls."
        ),
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "Job ID ('J2')."},
        },
        "required": ["job"],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "dispatch",
    },
    "job.wake": {
        "description": (
            "job.wake — Release every blocked job whose blockers are all done, and RUN "
            "it (this spends real model calls). A blocked job with a failed blocker is "
            "failed instead of waiting forever."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "wake",
    },
    "job.get": {
        "description": (
            "job.get — Read ONE job in full: workers, subjobs, their todos and state."
        ),
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "Job ID ('J2')."},
        },
        "required": ["job"],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "get",
    },
    "job.wait": {
        "description": (
            "job.wait — Block (ONE call, no model round-trips) until a job ends, "
            "then return its terminal result. The sanctioned wait: polling "
            "job.get in a loop burns a turn per read, this costs none. Bounded "
            "by timeout_secs (default 600, max 3600); on timeout it returns the "
            "live state with state=waiting instead of failing."
        ),
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "Job ID ('J2')."},
            "timeout_secs": {"type": "number", "description": "Max seconds to wait (default 600, max 3600)."},
        },
        "required": ["job"],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "wait",
    },
    "delegate.status": {
        "description": (
            "delegate.status — ONE read for a delegate: turn state, steer "
            "backlog, its jobs with last notice mode, transcript tail. The "
            "first monitor; job.get / sessions.read only for depth."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Teammate A-id (or session id)."},
        },
        "required": ["agent"],
        "_origin": "delegation",
        "_namespace": "delegate",
        "_subtool": "status",
    },
    "job.list": {
        "description": "job.list — List every job with its state, coordinator and workers.",
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "list",
    },
    "job.delete": {
        "description": (
            "job.delete — Delete a job. Refused while the job is still running."
        ),
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "Job ID ('J2')."},
        },
        "required": ["job"],
        "_origin": "exclusive",
        "_namespace": "job",
        "_subtool": "delete",
    },
    "routine.create": {
        "description": (
            "routine.create — Schedule a recurring AIM (a delegation brief — NOT the "
            "durable `/goal` objective) for one agent (a heartbeat routine). "
            "Pass a cadence: `every_seconds` OR a `cron` expression (one at a time)."
        ),
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Agent ID ('A3'), session ID, or agent name the routine runs as."},
            "aim": {"type": "string", "description": "The AIM the agent re-runs on every tick. `goal` is a legacy alias."},
            "goal": {"type": "string", "description": "Legacy alias of `aim` (older clients/models)."},
            "every_seconds": {"type": "integer", "description": "Cadence in seconds (minimum 30). Pass this OR `cron`."},
            "cron": {"type": "string", "description": "Calendar cadence, 5-field cron ('0 5 1 * *' = 05:00 on the 1st). Pass this OR `every_seconds`."},
            "name": {"type": "string", "description": "Optional short label for the routine (empty string clears it)."},
            "enabled": {"type": "boolean", "description": "Start enabled (default true)."},
            "disabled": {"type": "boolean", "description": "Start disabled — the reverse spelling of `enabled`. Pass ONE of the two."},
            "model": {"type": "string", "description": "Optional model override for the tick."},
        },
        "required": ["agent"],
        "anyOf": [
            {"required": ["aim", "every_seconds"]},
            {"required": ["aim", "cron"]},
            {"required": ["goal", "every_seconds"]},
            {"required": ["goal", "cron"]},
        ],
        "_origin": "exclusive",
        "_namespace": "routine",
        "_subtool": "create",
    },
    "routine.update": {
        "description": (
            "routine.update — Edit a routine in place: re-target the agent, rewrite the "
            "aim, change the cadence or flip the switch. Only the fields you pass are touched."
        ),
        "type": "object",
        "properties": {
            "routine": {"type": "string", "description": "Routine ID ('R1')."},
            "agent": {"type": "string", "description": "New agent ID/name for the routine."},
            "aim": {"type": "string", "description": "New AIM text (delegation brief). `goal` is a legacy alias."},
            "goal": {"type": "string", "description": "Legacy alias of `aim` (older clients/models)."},
            "every_seconds": {"type": "integer", "description": "New cadence in seconds."},
            "cron": {"type": "string", "description": "New calendar cadence, 5-field cron ('0 5 1 * *'). Empty string clears the cron — pass every_seconds with it."},
            "name": {"type": "string", "description": "New short label for the routine."},
            "enabled": {"type": "boolean", "description": "Enable or disable the routine."},
            "disabled": {"type": "boolean", "description": "Disable/enable — the reverse spelling of `enabled`. Pass ONE of the two."},
            "model": {"type": "string", "description": "New model override."},
        },
        "required": ["routine"],
        "_origin": "exclusive",
        "_namespace": "routine",
        "_subtool": "update",
    },
    "routine.get": {
        "description": "routine.get — Read ONE routine (agent, aim, cadence, runs, last_run).",
        "type": "object",
        "properties": {
            "routine": {"type": "string", "description": "Routine ID ('R1')."},
        },
        "required": ["routine"],
        "_origin": "exclusive",
        "_namespace": "routine",
        "_subtool": "get",
    },
    "routine.list": {
        "description": "routine.list — List every routine with its agent, cadence and last run.",
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "routine",
        "_subtool": "list",
    },
    "routine.delete": {
        "description": "routine.delete — Remove a routine (it stops being scheduled).",
        "type": "object",
        "properties": {
            "routine": {"type": "string", "description": "Routine ID ('R1')."},
        },
        "required": ["routine"],
        "_origin": "exclusive",
        "_namespace": "routine",
        "_subtool": "delete",
    },
    "session.create": {
        "description": (
            "session.create — Open a new bare session (optionally with its own workspace "
            "folder). Sessions are the substrate under every agent, job and routine."
        ),
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Optional session title."},
            "workspace": {"type": "string", "description": "Optional workspace folder path for the session."},
        },
        "required": [],
        "_origin": "exclusive",
        "_namespace": "session",
        "_subtool": "create",
    },
    "session.rename": {
        "description": "session.rename — Rename a session.",
        "type": "object",
        "properties": {
            "session": {"type": "string", "description": "Session ID."},
            "title": {"type": "string", "description": "New title."},
        },
        "required": ["session", "title"],
        "_origin": "exclusive",
        "_namespace": "session",
        "_subtool": "rename",
    },
    # NO `session.list` here. Reading the session table is NOT a VEO privilege:
    # the nucleous `sessions.list` already does it, better (query + limit + the
    # owning agent + RUNNING state). Two names for one read is a second truth —
    # the operator sees a duplicate tool and the model has to guess.
    "session.delete": {
        "description": (
            "session.delete — Delete ONE session, or a BATCH (`sessions`), with the full "
            "cascade: running turn aborted, graph, run metrics, edit journal, ROLE.md "
            "and its knowledge notebook removed, and the agent record RELEASED (jobs "
            "scrubbed, routines deleted, reports re-parented to nobody). `workspace:true` "
            "also removes the dedicated workspace folder, only when it sits under the "
            "workspaces root. The permanent `architect` session can never be deleted. "
            "Preview a scope with `session.delete_preview` before a large batch."
        ),
        "type": "object",
        "properties": {
            "session": {"type": "string", "description": "Session ID, agent ID ('A3'), or agent name."},
            "sessions": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Batch of session/agent references (max 200), each through the same cascade.",
            },
            "workspace": {
                "type": "boolean",
                "description": "Also remove each agent's dedicated workspace folder (default false; only folders under the workspaces root).",
            },
        },
        "required": [],
        "anyOf": [{"required": ["session"]}, {"required": ["sessions"]}],
        "_origin": "exclusive",
        "_namespace": "session",
        "_subtool": "delete",
    },
    "session.delete_preview": {
        "description": (
            "session.delete_preview — Read-only preview of the sessions a delete would "
            "hit for a scope (`__none__` = the no-team bucket, `ALL`, or one team) and "
            "optional filters, with the facts needed to judge a chat useless: title, "
            "agent, teams, message count, age, RUNNING state, direct reports, jobs, "
            "routines and workspace. Nothing is deleted: pass the chosen ids to "
            "`session.delete`."
        ),
        "type": "object",
        "properties": {
            "team": {
                "type": "string",
                "description": "'__none__' (default: sessions with no team), 'ALL', or a team ID/name.",
            },
            "max_messages": {
                "type": "integer",
                "description": "Only sessions with at most this many messages (0 = empty chats).",
            },
            "older_than_days": {
                "type": "number",
                "description": "Only sessions not updated in the last N days.",
            },
            "include_running": {
                "type": "boolean",
                "description": "Include sessions with a turn in flight (default false).",
            },
            "limit": {
                "type": "integer",
                "description": "Max rows to return (default 50, max 200).",
            },
        },
        "required": [],
        "_origin": "exclusive",
        "_namespace": "session",
        "_subtool": "delete_preview",
    },
    "session.model_set": {
        "description": (
            "session.model_set — Pin ONE session's LLM in both stores (session and its "
            "agent record, when it has one) so chat and jobs cannot disagree. Use 'auto' "
            "for the cheap remote default; an empty value clears the pin back to the router."
        ),
        "type": "object",
        "properties": {
            "session": {"type": "string", "description": "Session ID, agent ID ('A3'), or agent name."},
            "model": {"type": "string", "description": "Model ref (`<provider>:<model>`), 'auto' for the cheap remote default, or '' to clear."},
        },
        "required": ["session", "model"],
        "_origin": "exclusive",
        "_namespace": "session",
        "_subtool": "model_set",
    },
    "webui.inspect": {
        "description": (
            "webui.inspect — Read the current live substrate state of ANY WebUI "
            "section (`agents`, `teams`, `models`, `subagents`, `providers`, `settings`, `rules`, "
            "`compaction`, `tools`, `skills`, `mcp`, `knowledge`, `index`, `keys`) so architect "
            "has exact ground truth before applying an automation update."
        ),
        "type": "object",
        "properties": {
            "section": {
                "type": "string",
                "enum": ["agents", "teams", "models", "subagents", "providers", "settings",
                         "rules", "compaction", "tools", "skills", "mcp", "knowledge",
                         "index", "keys", "all"],
                "description": "WebUI section to inspect.",
            },
            "session": {"type": "string", "description": "Optional session ID for session-scoped sections (e.g. rules)."},
        },
        "required": ["section"],
        "_origin": "exclusive",
        "_namespace": "webui",
        "_subtool": "inspect",
    },
    "webui.configure": {
        "description": (
            "webui.configure — Write a CONFIGURATION SECTION of the substrate: the "
            "structured settings forms, the rules files, the compaction policy, the role routing "
            "table, the team model policy, the subagent policy, the tool policy, the code index "
            "config and raw `config/*.yaml`. Emits live-sync SSE events. Object CRUD (providers, "
            "models, skills, MCP clients, knowledge notebooks/sources) has its OWN typed tools. "
            "Strictly refuses the safety-gate keys (`allow_nucleous_write`, `allow_matrix_promote`)."
        ),
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "enum": ["settings", "rules", "compaction", "routing", "team_policy",
                         "subagents", "tools", "index", "config"],
                "description": "Substrate configuration section to update.",
            },
            "file": {"type": "string", "description": "For target='settings'/'config': config filename (e.g. 'index.yaml', 'compaction.yaml')."},
            "values": {"type": "object", "description": "Key-value map of the fields to update (settings / routing / compaction / subagents / tools / index)."},
            "scope": {"type": "string", "description": "For target='rules': 'global' or 'project'."},
            "content": {"type": "string", "description": "For target='rules': full markdown content to save."},
            "team": {"type": "string", "description": "For target='team_policy': team ID ('T1') or 'ALL'."},
            "text": {"type": "string", "description": "For target='config': the full YAML body to persist."},
        },
        "required": ["target"],
        "_origin": "exclusive",
        "_namespace": "webui",
        "_subtool": "configure",
    },
    "provider.upsert": {
        "description": (
            "provider.upsert — Add or update ONE provider (its `id`, base URL, "
            "model list). Reference API keys by environment NAME (`${VAR}`), never by value."
        ),
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Provider id (e.g. 'openrouter')."},
            "values": {"type": "object", "description": "Provider fields to upsert (id, base_url, keys, models…)."},
        },
        "required": ["id"],
        "_origin": "exclusive",
        "_namespace": "provider",
        "_subtool": "upsert",
    },
    "provider.remove": {
        "description": "provider.remove — Remove (or disable) one provider by id.",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Provider id to remove."},
        },
        "required": ["id"],
        "_origin": "exclusive",
        "_namespace": "provider",
        "_subtool": "remove",
    },
    "provider.add_model": {
        "description": "provider.add_model — Add ONE `<provider>:<model>` to a provider's roster.",
        "type": "object",
        "properties": {
            "provider": {"type": "string", "description": "Provider id."},
            "model": {"type": "string", "description": "Model id to add."},
        },
        "required": ["provider", "model"],
        "_origin": "exclusive",
        "_namespace": "provider",
        "_subtool": "add_model",
    },
    "provider.remove_model": {
        "description": "provider.remove_model — Remove ONE model from a provider's roster.",
        "type": "object",
        "properties": {
            "provider": {"type": "string", "description": "Provider id."},
            "model": {"type": "string", "description": "Model id to remove."},
        },
        "required": ["provider", "model"],
        "_origin": "exclusive",
        "_namespace": "provider",
        "_subtool": "remove_model",
    },
    "provider.set_default": {
        "description": "provider.set_default — Set the harness default model reference.",
        "type": "object",
        "properties": {
            "ref": {"type": "string", "description": "Model reference, e.g. 'openrouter:z-ai/glm-5.3-flash'."},
        },
        "required": ["ref"],
        "_origin": "exclusive",
        "_namespace": "provider",
        "_subtool": "set_default",
    },
    "provider.reload": {
        "description": "provider.reload — Re-read the provider catalogue and `.env` (hot reload).",
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "provider",
        "_subtool": "reload",
    },
    "provider.test": {
        "description": (
            "provider.test — Probe ONE configured provider (reachability and accepted "
            "key) or, when `model` is given, run ONE real minimal chat completion on "
            "that model to prove it answers. Read-only: it changes no configuration."
        ),
        "type": "object",
        "properties": {
            "provider": {"type": "string", "description": "Provider id (e.g. 'openrouter')."},
            "model": {"type": "string", "description": "Optional model id (or full `<provider>:<model>` ref) to ping with a real completion."},
            "timeout": {"type": "number", "description": "Optional timeout in seconds (default 10 for a provider probe, 25 for a model ping)."},
        },
        "required": ["provider"],
        "_origin": "exclusive",
        "_namespace": "provider",
        "_subtool": "test",
    },
    "skill.remove": {
        "description": (
            "skill.remove — Uninstall one local skill by name. Installing a new "
            "skill needs a zip upload and stays manual."
        ),
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Skill name to uninstall."},
        },
        "required": ["name"],
        "_origin": "exclusive",
        "_namespace": "skill",
        "_subtool": "remove",
    },
    "mcp.upsert": {
        "description": (
            "mcp.upsert — Add or update ONE external MCP client (transport, "
            "command/url). Reference secrets by NAME, never by value."
        ),
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "MCP client name."},
            "values": {"type": "object", "description": "Client spec (command, args, url, headers, env…)."},
        },
        "required": ["name", "values"],
        "_origin": "exclusive",
        "_namespace": "mcp",
        "_subtool": "upsert",
    },
    "mcp.remove": {
        "description": "mcp.remove — Remove ONE external MCP client by name.",
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "MCP client name."},
        },
        "required": ["name"],
        "_origin": "exclusive",
        "_namespace": "mcp",
        "_subtool": "remove",
    },
    "mcp.test": {
        "description": "mcp.test — Probe ONE configured MCP client and report whether it answers.",
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "MCP client name to test."},
        },
        "required": ["name"],
        "_origin": "exclusive",
        "_namespace": "mcp",
        "_subtool": "test",
    },
    "mcp.reload": {
        "description": "mcp.reload — Re-read the MCP client configuration and reconnect.",
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "mcp",
        "_subtool": "reload",
    },
    # NO `kb.notebook_add` / `kb.source_add` here: creating a notebook and
    # attaching a source are ordinary knowledge operations that every agent can
    # do through the nucleous `knowledge.create_notebook` / `knowledge.add_source`
    # (the same `kb.create_notebook` / `kb.add_sources` underneath). Only the
    # verbs the nucleous tool genuinely LACKS stay exclusive: rename, delete,
    # source removal and a full re-embed.
    # BUG-018 (2026-12-13): the notebook API was split across two namespaces
    # (`kb.notebook_delete` here, `knowledge.list_notebooks` in the registry).
    # Alias the natural spelling kb.list_notebooks so the family is reachable
    # under ONE namespace and one noun form (61b87e750a41 pins the alias).
    "kb.list_notebooks": {
        "description": "kb.list_notebooks — List knowledge notebooks (alias of knowledge.list_notebooks).",
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "kb",
        "_subtool": "list_notebooks",
    },
    "kb.notebook_rename": {
        "description": "kb.notebook_rename — Rename ONE knowledge notebook.",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Notebook id."},
            "name": {"type": "string", "description": "New notebook name."},
        },
        "required": ["id", "name"],
        "_origin": "exclusive",
        "_namespace": "kb",
        "_subtool": "notebook_rename",
    },
    "kb.notebook_delete": {
        "description": (
            "kb.notebook_delete — Delete ONE knowledge notebook and its "
            "sources. This cannot be undone."
        ),
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Notebook id."},
        },
        "required": ["id"],
        "_origin": "exclusive",
        "_namespace": "kb",
        "_subtool": "notebook_delete",
    },
    "kb.source_remove": {
        "description": "kb.source_remove — Detach ONE source from the knowledge base.",
        "type": "object",
        "properties": {
            "source": {"type": "string", "description": "Source id/ref to remove."},
        },
        "required": ["source"],
        "_origin": "exclusive",
        "_namespace": "kb",
        "_subtool": "source_remove",
    },
    "kb.reembed": {
        "description": "kb.reembed — Re-embed the whole knowledge base (spends compute).",
        "type": "object",
        "properties": {},
        "required": [],
        "_origin": "exclusive",
        "_namespace": "kb",
        "_subtool": "reembed",
    },
}

# 7597c6d8188c (operator: "job tools shall be allowed to all the agents that have other
# agents reporting to them … cascade level … not an exclusive tool"): `job.*` is
# a DELEGATION tool, not an exclusive one. Every coordinator — an agent with at
# least one direct report, at ANY level of the organigram — may create and run
# dependent jobs over its own subtree. The origin drives the gate (`check_delegation`)
# and the router (`tools._gated_tool`), so the class is declared here, once.
for _job_name in [k for k in TOOL_SCHEMAS if k.startswith("job.")]:
    TOOL_SCHEMAS[_job_name]["_origin"] = "delegation"

# The dual-permission gate and the SAFETY_GUARD both key off this set: every
# exclusive tool lives in one of these namespaces, so protecting the namespace
# protects the whole surface even when a caller sends a bare namespace key.
EXCLUSIVE_NAMESPACES = frozenset(k.split(".", 1)[0] for k in TOOL_SCHEMAS)
#: The namespaces whose gate is ORG POSITION instead of a session grant.
DELEGATION_NAMESPACES = frozenset(
    k.split(".", 1)[0] for k, v in TOOL_SCHEMAS.items()
    if v.get("_origin") == "delegation")

#: The delegation tools that only OBSERVE a job RECORD. They share the coordinator
#: gate (a leaf does not manage work), but a refusal must NOT tell a reader to
#: "give it a direct report … or delegate" — that is advice for CREATING work, and
#: it is why the failure register showed a leaf retrying `job.get` and never
#: recovering (0/3, live 2026-12-02). A read refusal names the read instead.
DELEGATION_READS = frozenset({"job.get", "job.list", "delegate.status"})


def is_exclusive_name(name):
    """True when a built-in or promoted tool is gated, including its namespace."""
    raw = str(name or "").strip()
    namespace = raw.split(".", 1)[0]
    if namespace in EXCLUSIVE_NAMESPACES:
        return True
    try:
        from longrun.tools import registry
        if "." in raw:
            spec = registry.tool_spec(raw)
            origin = ((spec or {}).get("schema") or {}).get("_origin")
            return origin in ("exclusive", "delegation")
        return any(
            tool.startswith(namespace + ".")
            and ((row.get("schema") or {}).get("_origin") in ("exclusive", "delegation"))
            for tool, row in registry.promoted_tools().items()
        )
    except Exception:  # noqa: BLE001 — a broken catalog must not open the gate
        return True


# --------------------------------------------------- session & access gate ---

def is_system_session(sid):
    """True when `sid` is a resident SYSTEM session (`architect` or `telegram`).

    ONE set (`SYSTEM_SESSIONS`) for every "is this systemic?" question. It is NOT
    the delete guard: the Architect is undeletable (`is_undeletable`) and the
    onboarded Telegram twin is undeletable too (`telegram.is_bound`) — both are
    enforced in `core/httpapi.delete_session` (and `_agent_delete`).
    """
    return str(sid or "").strip() in SYSTEM_SESSIONS


def is_architect_session(sid):
    """True for the Architect itself and its stateless run ids (`architect_*`).

    ONE owner for “this caller is the operator's own hand”: the work scope
    (`coordinator_scope`) and the session rules (`tools._may_message`,
    `tools._may_manage`) all ask this, so they cannot drift apart.
    """
    sid = str(sid or "").strip()
    return bool(sid) and (sid == ARCHITECT_SESSION_ID
                          or sid.startswith(ARCHITECT_SESSION_ID + "_"))


def _legacy_value(v):
    """Rewrite ONE identifier string; prose never matches (values are compared)."""
    if not isinstance(v, str):
        return v
    if v == _LEGACY_SESSION_ID:
        return ARCHITECT_SESSION_ID
    if v.startswith(_LEGACY_SESSION_ID + "_"):
        return ARCHITECT_SESSION_ID + v[len(_LEGACY_SESSION_ID):]
    if "/" in v or "\\" in v:
        return v.replace(_LEGACY_SESSION_ID, ARCHITECT_SESSION_ID)
    return v


def _legacy_obj(obj):
    """Rewrite identifier FIELDS of a decoded JSON value, recursively."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            nk = "allow_architect" if k == _LEGACY_FIELD else k
            if isinstance(v, (dict, list)):
                out[nk] = _legacy_obj(v)
            elif isinstance(v, str) and (k in _IDENT_KEYS or k == _LEGACY_FIELD):
                out[nk] = _legacy_value(v)
            else:
                out[nk] = v
        return out
    if isinstance(obj, list):
        return [_legacy_obj(v) for v in obj]
    return obj


def _legacy_rename(root):
    """Rename every entry under `root` whose NAME starts with the retired id.

    Returns the destination paths so the caller can rewrite their identifier
    fields (a renamed file still carries the old id inside).
    """
    if not root or not os.path.isdir(root):
        return []
    moved = []
    for dirpath, dirnames, filenames in os.walk(root.rstrip(os.sep)):
        for name in list(dirnames) + list(filenames):
            if not name.startswith(_LEGACY_SESSION_ID):
                continue
            src = os.path.join(dirpath, name)
            dst = os.path.join(dirpath, ARCHITECT_SESSION_ID
                               + name[len(_LEGACY_SESSION_ID):])
            if os.path.exists(dst):
                continue
            try:
                os.replace(src, dst)
                moved.append(dst)
            except OSError:
                continue
    return moved


def _legacy_rewrite_json(path):
    """Rewrite the identifier fields of ONE JSON file; returns True when it changed."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    new = _legacy_obj(data)
    if new == data:
        return False
    try:
        tmp = path + ".legacytmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def _legacy_events(conn_path):
    """Rename the retired id inside the event log (kind + identifier fields).

    Returns the rewritten row count, or -1 when the DB could not be read/written
    (the caller then leaves the one-shot marker unwritten, so the next boot retries).
    """
    import sqlite3
    if not os.path.exists(conn_path):
        return 0
    try:
        conn = sqlite3.connect(conn_path, timeout=5.0)
    except sqlite3.Error:
        return -1
    rows = 0
    try:
        cur = conn.execute(
            "SELECT id, kind, data FROM events WHERE kind LIKE ? OR data LIKE ?",
            (_LEGACY_KIND + "%", "%" + _LEGACY_SESSION_ID + "%"))
        todo = []
        for rid, kind, data in cur.fetchall():
            nkind = kind.replace(_LEGACY_KIND, ARCHITECT_SESSION_ID + ".",
                                 1) if kind.startswith(_LEGACY_KIND) else kind
            try:
                ndata = json.dumps(_legacy_obj(json.loads(data)), ensure_ascii=False)
            except (TypeError, ValueError):
                ndata = data
            if (nkind, ndata) != (kind, data):
                todo.append((nkind, ndata, rid))
        for nkind, ndata, rid in todo:
            conn.execute("UPDATE events SET kind=?, data=? WHERE id=?",
                         (nkind, ndata, rid))
        conn.commit()
        rows = len(todo)
    except sqlite3.Error:
        rows = -1
    finally:
        conn.close()
    return rows


def _legacy_access_flag(path):
    """Rename the retired ACCESS FIELD in ONE session record; True when it changed.

    `_legacy_rename` rewrites the files it RENAMES — that is the Architect's own
    record. A GRANT, though, lives on the sessions it was given to, whose file
    names never carried the retired id: 2026-11-11 (verified live) session
    `b7329cccf94c` kept `allow_longrun_agent: true` and no `allow_architect`, so
    `session_has_access` refused it every exclusive tool. Only the flag is
    rewritten here, so no transcript prose is touched.
    """
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or _LEGACY_FIELD not in data:
        return False
    data["allow_architect"] = bool(data.pop(_LEGACY_FIELD))
    try:
        tmp = path + ".legacytmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def _legacy_access_flags():
    """Rewrite the retired access field on EVERY session record; returns the count.

    Separate from `_legacy_rename` because the grant is data on records whose NAME
    never matched the retired id. Guarded by its own marker, so a data home that
    was already migrated by the previous code still gets repaired.
    """
    d = paths.SESSIONS_DIR
    if not d or not os.path.isdir(d):
        return 0
    n = 0
    for name in sorted(os.listdir(d)):
        if name.endswith(".json") and _legacy_access_flag(os.path.join(d, name)):
            n += 1
    return n


def migrate_legacy_identity():
    """Rename the retired identity to `architect` across the data home — idempotent.

    Runs once per process (boot, or the first `ensure_system_session`): files and
    directories named after it, identifier fields inside their JSON, the access
    GRANT on every session, the agent registry key, the tombstone list and the
    event log. Message prose is never rewritten — only identifier fields are.
    """
    global _MIGRATED, _FLAGS_MIGRATED
    marker = os.path.join(paths.DATA_DIR, ".identity-migrated")
    flags_marker = os.path.join(paths.DATA_DIR, _FLAGS_MARKER)
    flags = 0
    if not _FLAGS_MIGRATED and not os.path.exists(flags_marker):
        flags = _legacy_access_flags()
        _FLAGS_MIGRATED = True
        try:
            with open(flags_marker, "w", encoding="utf-8") as f:
                f.write(ARCHITECT_SESSION_ID + "\n")
        except OSError:
            pass
    if _MIGRATED or os.path.exists(marker):
        _MIGRATED = True
        return {"moved": 0, "rewritten": False, "events": 0, "flags": flags,
                "skipped": True}
    moved = _legacy_rename(paths.DATA_DIR) + _legacy_rename(paths.WORKSPACES_DIR)
    for path in moved:
        if path.endswith(".json"):
            _legacy_rewrite_json(path)
    sess_path = os.path.join(paths.SESSIONS_DIR, ARCHITECT_SESSION_ID + ".json")
    rewrote = _legacy_rewrite_json(sess_path) or bool(moved)
    agents_path = os.environ.get("LONGRUN_AGENTS_FILE") or os.path.join(
        paths.DATA_DIR, "agents.json")
    try:
        with open(agents_path, encoding="utf-8") as f:
            store = json.load(f)
        recs = store.get("agents") or {}
        if _LEGACY_SESSION_ID in recs or any(
                isinstance(r, dict) and (
                    r.get("session") == _LEGACY_SESSION_ID
                    or r.get("id") == _LEGACY_SESSION_ID)
                for r in recs.values()):
            rec = recs.pop(_LEGACY_SESSION_ID, None)
            if isinstance(rec, dict):
                recs[ARCHITECT_SESSION_ID] = _legacy_obj(rec)
            store["agents"] = {(_legacy_value(k)): _legacy_obj(v)
                               for k, v in recs.items()}
            tmp = agents_path + ".legacytmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(store, f, ensure_ascii=False, indent=1)
            os.replace(tmp, agents_path)
            rewrote = True
    except (OSError, ValueError):
        pass
    tomb = os.path.join(paths.SESSIONS_DIR, ".deleted")
    try:
        with open(tomb, encoding="utf-8") as f:
            lines = f.read()
        if _LEGACY_SESSION_ID in lines:
            with open(tomb, "w", encoding="utf-8") as f:
                f.write(lines.replace(_LEGACY_SESSION_ID, ARCHITECT_SESSION_ID))
            rewrote = True
    except OSError:
        pass
    from longrun.core import events as events_mod
    rows = _legacy_events(events_mod.DB_PATH)
    _MIGRATED = True
    if rows >= 0:
        try:
            with open(marker, "w", encoding="utf-8") as f:
                f.write(ARCHITECT_SESSION_ID + "\n")
        except OSError:
            pass
    moved_n = len(moved)
    if moved_n or rewrote or rows > 0 or flags:
        try:
            from longrun.core.events import publish
            publish("identity.migrated", moved=moved_n, rewritten=bool(rewrote),
                    events=rows, flags=flags, id=ARCHITECT_SESSION_ID)
        except Exception:  # noqa: BLE001 — logging never blocks the boot
            pass
    return {"moved": moved_n, "rewritten": rewrote, "events": rows, "flags": flags}


def _ensure_resident_record(sid, title, stateless, undeletable):
    """Create-or-repair ONE resident system session's FILE on disk.

    Shared body of `ensure_system_session` (architect) and
    `ensure_telegram_session` (telegram): the same flags, the same un-tombstone and
    the same one-time title repair, so the two residents cannot drift. Returns the
    (possibly updated) session dict.
    """
    from longrun.memory import stores
    with stores.deleted_lock:
        if sid in stores.DELETED_SESSIONS:
            stores.DELETED_SESSIONS.discard(sid)
            stores.persist_tombstones()
    sess = stores.load_session(sid)
    changed = False
    if not isinstance(sess, dict):
        # 2026-12-09 (operator: a resident session's default workspace must be
        # longrun unless changed afterwards, like the architect's): a RESIDENT's
        # default workspace is the
        # harness's OWN repo — the folder the Architect already runs in — not a
        # generated `WORKSPACES_DIR/<sid>` scratch folder. It stays a DEFAULT,
        # never a pin: `agent.update`/`set_workspace` moves the session and this
        # function does not overwrite that choice (see the repair branch below).
        ws = paths.REPO_ROOT
        try:
            os.makedirs(ws, exist_ok=True)
        except OSError:
            ws = paths.REPO_ROOT
        sess = {
            "id": sid,
            "title": title,
            "created": round(time.time(), 3),
            "workspace": ws,
            "system": True,
            "undeletable": bool(undeletable),
            "stateless": bool(stateless),
            "allow_architect": True,
            "messages": [],
            "tool_cards": [],
            "injects": [],
        }
        stores.ensure_agent(sess)   # EV-30: the singleton session is an agent too
        changed = True
    else:
        # A resident still sitting on the OLD generated default was never
        # customised, so the new default moves it. Any OTHER folder is the
        # operator's explicit choice and is left untouched.
        if str(sess.get("workspace") or "") == os.path.join(paths.WORKSPACES_DIR, sid):
            sess["workspace"] = paths.REPO_ROOT
            changed = True
        for k, v in (("system", True), ("undeletable", bool(undeletable)),
                     ("stateless", bool(stateless)), ("allow_architect", True)):
            if sess.get(k) is not v:
                sess[k] = v
                changed = True
        # 2026-11-11: one-time rename for an existing store (old label only, never a
        # title the operator typed).
        if not sess.get("title") or sess.get("title") == _LEGACY_TITLE \
                or (sid == JANITOR_SESSION_ID
                    and sess.get("title") in _LEGACY_JANITOR_TITLES):
            sess["title"] = title
            changed = True
    if changed:
        stores.save_session(sess)
    # JAG-641: a fresh install gets a DEFAULT ROLE.md for the residents — the
    # orchestrator discipline (decompose, delegate, verify at the source) must not
    # live only in one machine's runtime data. NON-DESTRUCTIVE: fills ONLY an empty
    # role; an operator/agent-written role is never touched (role_seeds contract).
    try:
        from longrun.agent import role_seeds
        seeded = role_seeds.seed_session_role(sid)
        if not seeded.get("ok"):
            # A resident with no seed boots prompt-less: loud, never silent
            # (autodebug 20261231-2311-architect-resident-session-doc-keeper-
            # ships-with-no-role-seed). Computed ONCE here and scoped to this
            # sid — never re-read every seed per resident as a log argument.
            # The diagnostics surface carries the same gap as
            # `residents.role_seed_missing`.
            try:
                _missing = role_seeds.missing_seed_sessions()
            except Exception:  # noqa: BLE001 — the sid line below still names it
                _missing = []
            log.error("role seed missing for resident %s: %s "
                      "(missing_seed_sessions: %s)", sid, seeded.get("error"),
                      _missing)
    except Exception as exc:  # noqa: BLE001 — a seed must never stop the boot, but never silently
        log.error("role seed failed for resident %s: %s", sid, exc)
    return sess


def _ensure_pinned_agent(sid):
    """Make sure `sid`'s agent record carries its PINNED code (A1 / AX).

    One body for both residents: the pin lives in `agents.PINNED_AGENT_IDS`, so a
    registry written before the reservation (or a reset that emptied it) still
    shows the right code for the session.
    """
    try:
        from longrun.agent import agents as agents_mod
        want = agents_mod.pin_code(agents_mod.PINNED_AGENT_IDS.get(sid))
        rec = agents_mod.REGISTRY.get(sid)
        if not rec or rec.get("id") != want:
            agents_mod.REGISTRY.designate(sid, kind="session")
    except Exception:  # noqa: BLE001 — the session must exist even if the registry is broken
        pass


def ensure_system_session():
    """Ensure the permanent `architect` session exists on disk and is never tombstoned."""
    try:
        migrate_legacy_identity()
    except Exception:  # noqa: BLE001 — a migration bug must never stop the boot
        pass
    sess = _ensure_resident_record(ARCHITECT_SESSION_ID, ARCHITECT_TITLE,
                                   stateless=True, undeletable=True)
    # the agent record's display name follows the title, same one-time rule.
    try:
        from longrun.agent import agents as agents_mod
        _rec = agents_mod.REGISTRY.get(ARCHITECT_SESSION_ID) or {}
        if _rec.get("name") in (_LEGACY_TITLE, _LEGACY_SESSION_ID, "architect"):
            agents_mod.REGISTRY.set_name(ARCHITECT_SESSION_ID, ARCHITECT_TITLE)
    except Exception:  # noqa: BLE001 — a rename must never stop the service booting
        pass
    # EV-40: the supervisor owns the FIRST agent number.
    _ensure_pinned_agent(ARCHITECT_SESSION_ID)
    return sess


def ensure_telegram_session():
    """Ensure the `telegram` TWIN session exists: system, own transcript, deletable.

    Same system behaviour as the Architect (`allow_architect`, the system prompt,
    the whole-org job scope) via `SYSTEM_SESSIONS`, but `stateless=False` (it keeps
    the conversation) and `undeletable=False` (the operator may remove it, which
    clears the Telegram binding ⇒ re-onboarding). Its agent code is the reserved
    `AX`, never a sequence number.
    """
    sess = _ensure_resident_record(TELEGRAM_SESSION_ID, TELEGRAM_TITLE,
                                   stateless=False, undeletable=False)
    try:
        from longrun.agent import agents as agents_mod
        _rec = agents_mod.REGISTRY.get(TELEGRAM_SESSION_ID) or {}
        if _rec.get("name") in (TELEGRAM_SESSION_ID, "AX", _LEGACY_TITLE):
            agents_mod.REGISTRY.set_name(TELEGRAM_SESSION_ID, TELEGRAM_TITLE)
    except Exception:  # noqa: BLE001 — a rename must never stop the boot
        pass
    _ensure_pinned_agent(TELEGRAM_SESSION_ID)
    return sess


def ensure_janitor_session():
    """Ensure the Janitor (autofix) resident exists: system, undeletable, keeps its log.

    Same SYSTEM behaviour as the Architect and the Telegram twin (`allow_architect`,
    the exclusive namespace, the whole-org scope) via `SYSTEM_SESSIONS`, but
    `stateless=False` (the round log IS its transcript) and `undeletable=True`
    (operator, 2026-12-17). Its agent code is the reserved `A8`.
    """
    sess = _ensure_resident_record(JANITOR_SESSION_ID, JANITOR_TITLE,
                                   stateless=False, undeletable=True)
    _sync_janitor_agent_name()
    _ensure_pinned_agent(JANITOR_SESSION_ID)
    return sess


def _sync_janitor_agent_name():
    """Move the janitor's agent NAME off a retired title, once (boot + ensure).

    Same one-time rule the Architect's and the Telegram twin's entities follow:
    only a name that IS a retired title is rewritten, an operator's own choice
    is left alone. Never raises — a rename must not stop the boot.
    """
    try:
        from longrun.agent import agents as agents_mod
        _rec = agents_mod.REGISTRY.get(JANITOR_SESSION_ID) or {}
        if _rec.get("name") in _LEGACY_JANITOR_TITLES:
            agents_mod.REGISTRY.set_name(JANITOR_SESSION_ID, JANITOR_TITLE)
    except Exception:  # noqa: BLE001 — a rename must never stop the boot
        pass


def ensure_resident_sessions():
    """Ensure EVERY resident in `RESIDENTS` exists with its flags, at boot.

    ONE loop over the ONE table: adding a resident is one row there, never a new
    call site here — the Architect, the Telegram twin and the Janitor (autofix)
    are repaired by the same body, so their flags can never drift apart. Returns
    the list of (possibly updated) session dicts.
    """
    out = []
    for sid, title, stateless, undeletable in RESIDENTS:
        try:
            out.append(_ensure_resident_record(sid, title, stateless, undeletable))
            if sid == JANITOR_SESSION_ID:
                _sync_janitor_agent_name()
            _ensure_pinned_agent(sid)
        except Exception:  # noqa: BLE001 — one bad resident must not block the boot
            continue
    return out


def is_undeletable(sid):
    """True when `sid` is a session the operator must not delete.

    Decoupled from `is_system_session` (2026-11-28): the undeletable residents
    (`UNDELETABLE_SESSIONS`: the Architect and, since 2026-12-17, the Janitor
    (autofix)) are undeletable by identity; any other session by its own
    `undeletable` flag. The onboarded Telegram twin is a separate case, guarded by
    `telegram.is_bound` (2026-12-13). One of the delete guard's questions
    (`core/httpapi.delete_session`).
    """
    sid = str(sid or "").strip()
    if not sid:
        return False
    if sid in UNDELETABLE_SESSIONS:
        return True
    from longrun.memory import stores
    sess = stores.load_session(sid)
    return bool(isinstance(sess, dict) and sess.get("undeletable"))


def reset_stateless_session():
    """Wipe `architect` messages, tool cards, injects, and taskgraph before/after a run.

    2027-01-01: it delegates to `stores.wipe_transcript`, the ONE body the `/clear`
    path also uses. Hand-rolling the field list here is what let the transcript-derived
    context-meter state (`sess["ctx"]`, the rail backfill, the router's real-token
    register) survive a stateless wipe: `/api/context` then served the DELETED
    transcript's 111840 tokens as the numerator of the empty chat that replaced it.
    """
    from longrun.memory import stores
    from longrun.memory import threads as threads_mod
    from longrun.plan import taskgraph
    sess = ensure_system_session()
    sess = stores.wipe_transcript(ARCHITECT_SESSION_ID, sess) or sess
    stores.save_session(sess, truncate=True)
    try:
        taskgraph.reset(ARCHITECT_SESSION_ID)
    except Exception:  # noqa: BLE001
        pass
    try:
        threads_mod.clear(ARCHITECT_SESSION_ID)
    except Exception:  # noqa: BLE001
        pass
    return sess


def _is_top_leader(sid):
    """A team's TOP boss — delegates to the ONE predicate `is_team_top` (J53).

    The old definition required NO manager at all, which locked out a boss
    like A3 (top of T6, reports to the Architect). The unified predicate
    requires >=1 direct report and no same-team manager above it; an
    Architect/outside manager does not disqualify. Falls back to the old
    shape only for registries without `is_team_top` (test doubles).
    """
    try:
        from longrun.agent import agents as _agents
        reg = _agents.REGISTRY
        pred = getattr(reg, "is_team_top", None)
        if pred is not None:
            return bool(pred(sid))
        rec = reg.resolve(sid)
        if not rec or str(rec.get("reports_to") or "").strip():
            return False
        return bool(reg.reports_of(sid))
    except Exception:  # noqa: BLE001 — a roster must never break the gate
        return False


def access_from_record(sess):
    """Effective Teamorg/Architect access for ONE session record.

    Three states, not two (operator, 2026-11-16): *"why grant Teamorg/Architect to
    the orchestrator, the total boss of the team, if it is already enabled by
    default? … the boss of the ORG shall have it naturally, then I can revoke."*

      1. the `architect` system session (and its stateless `architect_*` runs): always;
      2. an explicit `allow_architect` bool on the record WINS — that is the grant or
         the revoke the operator performed;
      3. no explicit value: a TOP leader (no manager in the org chart) is granted by
         default.

    A plain chat session has no org record, so it keeps the old behaviour (no access
    until granted).
    """
    if not isinstance(sess, dict):
        return False
    sid = str(sess.get("id") or "").strip()
    if not sid:
        return False
    if sid in SYSTEM_SESSIONS or sid.startswith(ARCHITECT_SESSION_ID + "_"):
        return True
    explicit = sess.get("allow_architect")
    if isinstance(explicit, bool):
        return explicit
    return _is_top_leader(sid)


def effective_access_map(rows):
    """`{session_id: bool}` for a whole roster, with ONE registry read.

    `list_sessions()` serves hundreds of rows on every rail refresh, so the org is
    read once here instead of once per row.
    """
    tops = set()
    try:
        from longrun.agent import agents as _agents
        pool = _agents.REGISTRY.list().get("agents") or []
        managed = set()
        for a in pool:
            mgr = str(a.get("reports_to") or "").strip()
            if mgr:
                managed.add(mgr)
        for a in pool:
            if str(a.get("reports_to") or "").strip():
                continue
            sid = str(a.get("session") or "")
            if sid and str(a.get("id") or "") in managed:
                tops.add(sid)
    except Exception:  # noqa: BLE001
        tops = set()
    out = {}
    for r in rows or []:
        sid = str((r or {}).get("id") or "")
        if not sid:
            continue
        if sid in SYSTEM_SESSIONS or sid.startswith(ARCHITECT_SESSION_ID + "_"):
            out[sid] = True
            continue
        v = (r or {}).get("allow_architect")
        out[sid] = v if isinstance(v, bool) else (sid in tops)
    return out


def privileged_sessions():
    """61f8ea98b8bc: WHO may invoke the exclusive (`namespace.tool`) tools, and WHY.

    Operator (recurring): *"why shall the test team exercise exclusive tools?"* —
    this is the audit that answers it in one read. The privilege is a per-session
    tri-state (`access_from_record`): the SYSTEM sessions always; an EXPLICIT
    `allow_architect` grant/revoke the operator set; otherwise a TOP leader is
    granted by default. One row per holder carries its `source`, so the operator can
    SEE — and revoke — a privilege that should not be there (a verification/testing
    agent must run the SAME public surfaces, unprivileged). Read-only; never raises
    (an audit must always answer).
    """
    from longrun.memory import stores
    try:
        rows = stores.list_sessions()
    except Exception:  # noqa: BLE001 — an audit must always answer
        rows = []
    eff = effective_access_map(rows)
    roster = {}
    try:
        from longrun.agent import agents as _agents
        for a in (_agents.REGISTRY.list().get("agents") or []):
            sid = str((a or {}).get("session") or "")
            if sid:
                roster[sid] = {"agent": a.get("id"), "name": a.get("name"),
                               "role": a.get("role")}
    except Exception:  # noqa: BLE001 — a roster must never break the audit
        roster = {}
    out, seen = [], set()
    for r in rows:
        sid = str((r or {}).get("id") or "")
        if not sid or not eff.get(sid):
            continue
        seen.add(sid)
        if sid in SYSTEM_SESSIONS or sid.startswith(ARCHITECT_SESSION_ID + "_"):
            source = "system"
        else:
            # A list ROW carries the EFFECTIVE bool (a top leader reads True with NO
            # decision); the SOURCE needs the record's tri-state, so read it.
            rec = stores.load_session(sid) or {}
            source = ("explicit" if isinstance(rec.get("allow_architect"), bool)
                      else "top-leader")
        ag = roster.get(sid) or {}
        out.append({"session": sid, "agent": ag.get("agent"), "name": ag.get("name"),
                    "role": ag.get("role"), "source": source,
                    "top_leader": _is_top_leader(sid)})
    # A SYSTEM session is always privileged; name it even if the store listing omits it.
    for sid in SYSTEM_SESSIONS:
        if sid not in seen:
            ag = roster.get(sid) or {}
            out.append({"session": sid, "agent": ag.get("agent"), "name": ag.get("name"),
                        "role": ag.get("role"), "source": "system", "top_leader": False})
    out.sort(key=lambda e: (e["source"], str(e.get("agent") or e["session"])))
    return out


def authority_root(sid):
    """The SESSION that carries the authority for a run id (`sub_…` → its parent).

    A subagent is a CHILD of a session, not an identity of its own: it runs its
    own transcript with `run_id = sub_<id>` but under the parent's session.
    Every permission gate must therefore read the PARENT's record — exactly like
    a subshell inheriting its shell's rights. Measured live 2026-12-11 (job
    J179, subagent `sub_305af412e7`): the child of the top-leader session was
    refused `agentcall.read` AND `delegate.status` with exit 126 while its
    parent had just used both, so the child reported a fabricated "0" and the
    parent paid three extra rounds. The child's TOOL SCOPE is still clamped by
    `subagent.bind_authority`; this only stops the session gate from erasing the
    authority the parent already holds.

    Walks the `parent` chain (a subagent of a subagent resolves to the session),
    capped, and returns `sid` unchanged when the id is not a subagent or its
    record is gone (fail closed, never widen).
    """
    sid = str(sid or "").strip()
    seen = set()
    for _ in range(8):
        if not sid or sid in seen:
            return sid
        seen.add(sid)
        try:
            from longrun.agent import subagent as _sub
            parent = _sub.authority_parent(sid)
        except Exception:  # noqa: BLE001 — an unreadable chain must not widen access
            return sid
        if not parent:
            return sid
        sid = parent
    return sid


def session_has_access(sid):
    """True when `sid` is permitted to invoke the exclusive (`namespace.tool`) tools.

    Dual-permission model:
      1) `architect` itself (or a stateless `architect` run id
         `architect*`) always has session privilege;
      2) any other session follows `access_from_record`: an explicit
         `allow_architect` wins, otherwise a TOP leader is granted by default.

    A SUBAGENT run id resolves to its parent session first (`authority_root`).
    """
    sid = str(sid or "").strip()
    if not sid:
        return False
    sid = authority_root(sid)
    if sid in SYSTEM_SESSIONS or sid.startswith(ARCHITECT_SESSION_ID + "_"):
        return True
    from longrun.memory import stores
    return access_from_record(stores.load_session(sid))


def set_session_access(sid, allowed):
    """Grant or revoke `allow_architect` privilege on a session."""
    from longrun.memory import stores
    from longrun.core.events import publish
    sid = str(sid or "").strip()
    if not sid:
        return {"ok": False, "error": "session required"}
    if sid == ARCHITECT_SESSION_ID and not allowed:
        return {"ok": False, "error": "cannot revoke architect access from the system session itself"}
    sess = stores.load_session(sid)
    if not sess:
        return {"ok": False, "error": "session not found: %s" % sid}
    sess["allow_architect"] = bool(allowed)
    stores.save_session(sess)
    publish("session.updated", session=sid, allow_architect=bool(allowed))
    return {"ok": True, "session": sid, "allow_architect": bool(allowed)}


#: Exclusive tools that only OBSERVE the substrate. Everything else in the
#: namespace rewrites config (mcp.upsert/remove/reload, provider.*, session.* …),
#: which is why the gate exists. A probe that reports whether an
#: already-configured MCP client answers cannot rewire anything, so a normal chat
#: may run it — the operator asked for exactly that in a chat and got
#: "not authorized" with `approvals.mode=full` on (live 2026-10-30), which reads as
#: a harness bug rather than a safety boundary.
#: EV-43: the READ side of the org chart joins it for the same reason — an
#: orchestrator must be able to look up who it may delegate to (`agent.list`,
#: `agent.get`, `team.list`, `team.get` return records and counts, never config).
#: Writes stay behind the gate: agent.create/update/delete, team.member_*.
READ_ONLY_EXCLUSIVE = frozenset({
    "mcp.test",
    "agent.get", "agent.list",
    "team.get", "team.list",
})
#: 3fb3b361c31a (operator: "by default only the risky tools shall be required approval … the FULL
#: unlock everything except permissions"). Designing the org is ORDINARY work and runs
#: without a prompt; what DESTROYS data or REWRITES the harness configuration asks first.
#: `approvals.mode=full` still lifts every `required` (that is a POLICY), while the
#: permission switches (`approvals.allow_*`) are hard rules no mode can lift.
def access_class(name, origin=None):
    """WHO may call `name`, in operator terms — computed from the gate's own sets.

    `everyone`    — a read-only observation lookup (`READ_ONLY_EXCLUSIVE`) OR a
                    baseline tool (`job.*`, `agentcall.*`): any session, no grant.
    `coordinator` — a delegation tool that still needs org position
                    (`delegate.status`): an agent with at least one direct report.
    `architect`   — the Architect session or a session granted
                    `allow_architect` (`check_dual_permission`).
    None          — not a gated built-in tool: its policy row is the whole gate.

    `origin` is the schema-owned marker for promoted tools; the static namespace
    sets remain the fallback for hand-written Architect tools.
    """
    nm = str(name or "").strip()
    if not nm:
        return None
    if nm in READ_ONLY_EXCLUSIVE:
        return "everyone"
    if nm.startswith("agentcall."):
        # Operator, 2026-12-16: peer calls are open to every session (the
        # gate itself is check_delegation's agentcall exception).
        return "everyone"
    if nm.startswith("job."):
        # Operator, 2026-12-19: job.* is a BASELINE tool — every session may call
        # it, so the panel must not label it "team lead".
        return "everyone"
    if origin == "exclusive":
        return "architect"
    if origin == "delegation":
        return "coordinator"
    ns = nm.split(".", 1)[0]
    if ns in DELEGATION_NAMESPACES:
        return "coordinator"
    if ns in EXCLUSIVE_NAMESPACES:
        return "architect"
    return None


EXCLUSIVE_NEEDS_APPROVAL = frozenset({
    # data loss
    "agent.delete", "team.delete", "job.delete", "routine.delete", "session.delete",
    "graph.cancel", "graph.cleanup",
    "agent.prompt_clear", "kb.notebook_delete", "kb.source_remove",
    # harness configuration / credentials
    "provider.upsert", "provider.remove", "provider.add_model", "provider.remove_model",
    "provider.set_default", "provider.reload",
    "mcp.upsert", "mcp.remove", "mcp.reload",
    "skill.remove", "kb.reembed", "webui.configure",
})


def exclusive_default_approval(tool):
    """The DEFAULT approval class of one exclusive tool (`required` = ask first).

    The operator may override any row in `config/tools.yaml`; this is only the shipped
    default, so a fresh install does not prompt for "create an agent" but does prompt
    before it deletes one or rewires a provider.
    """
    return "required" if str(tool or "").strip() in EXCLUSIVE_NEEDS_APPROVAL else "auto"




#: MCP client management — the exclusive tools that rewrite the MCP client
#: store (`config/mcp_clients.local.json`): `mcp.upsert`, `mcp.remove`,
#: `mcp.reload` (`mcp.test` is read-only and already `everyone`-class).
#: 2026-12-19 (operator: "no hardcoded gates — every restriction is a config
#: parameter with a WebUI counterpart"): the dual-permission gate used to
#: demand a per-session `allow_architect` grant for these REGARDLESS of the
#: operator's approvals policy, so `approvals.mode=full` (Settings > Tools &
#: approvals) auto-approved `market.install` while `mcp.upsert` stayed blocked
#: by an invisible second gate. The gate for THIS namespace now derives from
#: the same config parameter as every other approval: with
#: `approvals.mode=full` the operator has already decided and no extra grant
#: applies; in any other mode the grant gate stands, exactly as configured.
#: Other exclusive namespaces keep the dual gate unchanged.
MCP_MANAGEMENT_TOOLS = frozenset({"mcp.upsert", "mcp.remove", "mcp.reload"})


def check_dual_permission(tool, run_id=None):
    """Verify BOTH global tool enablement AND session privilege for an exclusive tool.

    Returns `(ok, reason)`.
    """
    from longrun.tools import registry
    spec = registry.tool_spec(tool)
    if spec is None:
        return False, "unknown tool %r" % tool
    if not spec.get("enabled"):
        return False, "tool %r is disabled in the global Tool panel (enable architect tools first)" % tool
    origin = (spec.get("schema") or {}).get("_origin")
    if access_class(tool, origin=origin) != "everyone" and not session_has_access(run_id):
        if tool in MCP_MANAGEMENT_TOOLS and registry.approvals_full():
            return True, (
                "authorized (MCP client management: approvals.mode=full in "
                "config/tools.yaml — the operator's configured policy replaces "
                "the per-session grant for mcp.* management tools)")
        mode_note = (
            "approvals.mode is not 'full', so the configured policy keeps "
            "the grant gate for this tool. "
            if tool in MCP_MANAGEMENT_TOOLS else
            "approvals.mode=full does NOT bypass this gate. ")
        template = (
            "session %r is not authorized to use %r — dual-permission gate "
            "requires either the permanent 'architect' system session or "
            "explicit session grant (`allow_architect: true`). "
            + mode_note +
            "Operator: grant "
            "via POST /api/architect/access {\"session\": \"<sid>\", "
            "\"allow_architect\": true} or the session menu Teamorg grant. "
            "Agent: this gate is OPERATOR-ONLY — a teammate turn (`dispatch`) "
            "and the `job.*` tools do NOT bypass it (the teammate's own "
            "session is gated identically): escalate to the operator for the "
            "grant and never shell/curl around the gate")
        return False, template % (run_id or "anonymous", tool)
    return True, "authorized (dual-permission: tool enabled + session privileged)"


def check_delegation(tool, run_id=None, peer=False):
    """Gate for a DELEGATION tool: `job.*` is a baseline tool, `delegate.status` is not.

    2026-12-19 (operator: *"the job tool namespace is no more achievable only by
    coordinators, but it's a baseline general tool"*): `job.*` is open to EVERY
    session, like `subagent`/`batch`/`agentcall` — no org position, no grant. The
    CASCADE scope below is unchanged: a coordinator still reaches only its subtree.

    7597c6d8188c: a team job is ordinary work for anyone who already has teammates, so the
    requirement is the ORG CHART, not an operator grant — an agent with at least one
    direct report may run dependent jobs over its own subtree, at every level.
    The Architect / a granted session keeps the unrestricted path (it may organise
    jobs across the whole org). Returns `(ok, reason)` like the dual gate.

    TWO peer exceptions (operator, 2026-12-16 — "open agent_call to every
    session, cut the knot"):
      * `agentcall.*` itself: a PEER call (ask a teammate's session, read its
        reply) is ordinary conversation, not team management — ANY session
        may use it, coordinator or not, agent or not. The anti-abuse limits
        live in the engine (per-agent daily budget, bounded waits,
        idempotency, the peer depth cap in `agentcall`), not in this gate.
      * `peer=True`: the internal engine calls `agentcall` makes on the
        caller's behalf (`job.create/dispatch/wait/get`, `delegate.status`,
        marked `_peer_call` in the args by the agentcall module ONLY) pass
        the same way; their handlers then treat the caller's scope as the
        whole org for THAT job (which stays `assigned_by` the caller).
    A direct `job.*` call needs neither the marker nor a coordinator: since
    2026-12-19 the whole namespace is a baseline tool (see the top of this docstring).
    """
    from longrun.tools import registry
    spec = registry.tool_spec(tool)
    if spec is None:
        return False, "unknown tool %r" % tool
    if not spec.get("enabled"):
        return False, "tool %r is disabled in the global Tool panel" % tool
    if str(tool or "").startswith("agentcall."):
        return True, ("authorized (peer call: agentcall is open to every "
                      "session — operator, 2026-12-16)")
    if str(tool or "").startswith("job."):
        # 2026-12-19 (operator: *"the job tool namespace is no more achievable only
        # by coordinators, but it's a baseline general tool"*): a team job is
        # ordinary work for EVERY session, like `subagent`/`batch`/`agentcall`.
        # A coordinator keeps its subtree scope (`coordinator_scope`), so the
        # cascade rule is unchanged for a manager.
        return True, ("authorized (baseline tool: job.* is open to every "
                      "session — operator, 2026-12-19)")
    if peer:
        return True, ("authorized (peer engine call on behalf of an "
                      "agentcall caller — operator, 2026-12-16)")
    # A subagent answers to its parent SESSION (same rule as the dual gate).
    run_id = authority_root(run_id)
    if session_has_access(run_id):
        return True, "authorized (Architect / granted session: whole org)"
    try:
        from longrun.agent import agents as agents_mod
        me = agents_mod.REGISTRY.resolve(run_id) if run_id else None
    except Exception:  # noqa: BLE001 — a broken registry must deny, not crash
        me = None
    if not me:
        if str(tool or "").strip() in DELEGATION_READS:
            return False, (
                "session %r is not an org agent — reading a job record (`%s`) is a "
                "COORDINATOR action: a worker's own brief already carries its job, and "
                "only a coordinator (an agent with at least one report) or the operator "
                "reads the job table" % (run_id or "anonymous", tool))
        return False, (
            "session %r is not an org agent — `%s` needs a coordinator: designate "
            "this session as an agent that has at least one teammate reporting to "
            "it (Agents & Teams), or use `dispatch` for a teammate turn"
            % (run_id or "anonymous", tool))
    reports = agents_mod.REGISTRY.reports_of(me.get("id"))
    if not reports:
        if str(tool or "").strip() in DELEGATION_READS:
            return False, (
                "agent %s (%s) is not a coordinator — reading a job record (`%s`) is a "
                "COORDINATOR action: your own brief already carries the job, and only a "
                "coordinator (an agent with at least one report) or the operator reads "
                "the job table" % (me.get("id"), me.get("name") or "", tool))
        return False, (
            "agent %s (%s) is not a coordinator — it has nobody reporting to it, so "
            "there is no team job to run: give it a direct report in the org chart "
            "first, or delegate to a teammate with `dispatch`"
            % (me.get("id"), me.get("name") or ""))
    return True, "authorized (coordinator of %d direct report(s))" % len(reports)


def coordinator_scope(run_id):
    """The agents a `job.*` caller may act on: None = the whole org, else A-ids.

    The rule, in three words — ALL · SUBTREE · NOTHING:
      all      the Architect session (`architect`, `architect_*`) and a call
               with no caller (the operator's CLI / REST hand);
      subtree  a coordinator (an agent with at least one direct report), at every
               level below it (7597c6d8188c cascade);
      nothing  everyone else — a leaf delegates nothing.

    `job.*` is a BASELINE tool since 2026-12-19 and each job handler reads
    `job_scope()` (this scope, plus the baseline unfencing) — this function keeps
    its ORG-CHART meaning for every other caller (`delegate.status`, `agentcall`).

    A Teamorg grant (`allow_architect`) is NOT an identity: it unlocks the
    CONFIG tools (agent/team/provider/webui/kb/skill/mcp/routine), never work on
    another team. It used to return None here, so a granted lead could create a
    job for any agent (case J38, 2026-11-10) while its prompt said exit 126.
    """
    sid = str(run_id or "").strip()
    # A SUBAGENT run resolves to its parent SESSION (the child inherits the
    # authority of the agent that spawned it; its tool scope stays clamped).
    sid = authority_root(sid)
    # The Architect (and its stateless runs) and the Telegram twin are the
    # operator's own hand: neither is scoped, they may organise jobs everywhere.
    if not sid or is_system_session(sid) or sid.startswith(ARCHITECT_SESSION_ID + "_"):
        return None
    try:
        from longrun.agent import agents as agents_mod
        me = agents_mod.REGISTRY.resolve(sid)
        if not me or not agents_mod.REGISTRY.reports_of(me.get("id")):
            return set()
        return set(agents_mod.REGISTRY.subtree(me.get("id")))
    except Exception:  # noqa: BLE001 — a broken registry must deny, not widen
        return set()


def job_scope(caller):
    """The agents a `job.*` caller may act on: None = the whole org, else A-ids.

    2026-12-19 (operator: *"the job tool namespace is no more achievable only by
    coordinators, but it's a baseline general tool"*): `job.*` is a BASELINE tool,
    so a caller with no subtree of its own (a leaf agent, a plain chat) is NOT
    fenced to an empty set — it reaches the org, like the Architect. A coordinator
    keeps its own subtree (the cascade rule is unchanged), and `coordinator_scope`
    keeps its org-chart meaning for every other caller (`delegate.status`,
    `agentcall`).
    """
    scope = coordinator_scope(caller)
    if scope:
        return scope                                   # a coordinator: its subtree
    # An empty `coordinator_scope` means ONE of three things, and only two of them
    # may widen (job.* is a baseline tool):
    #   * a LEAF agent (record exists, no direct report)      -> widen (None)
    #   * a session with NO org record (a plain chat, an
    #     unknown id: an ordinary chat session)               -> widen (None)
    #   * the ORG CHART COULD NOT BE READ (a registry error)  -> FAIL CLOSED (set())
    # The third case is the one this re-read exists for: a lookup that broke must
    # never hand a coordinator the whole org.
    sid = authority_root(str(caller or "").strip())
    try:
        from longrun.agent import agents as agents_mod
        reg = agents_mod.REGISTRY
        me = reg.resolve(sid) if sid else None
        if me and reg.reports_of(me.get("id")):
            return set(reg.subtree(me.get("id")))     # a coordinator: its subtree
    except Exception:  # noqa: BLE001 — a broken registry must deny, not widen
        return set()
    return None                                        # leaf / plain chat: baseline


def _scope_denied(tool, detail):
    return {"ok": False, "exit_code": 126, "permission_denied": True,
            "error": "%s refused: %s" % (tool, detail)}


def can_delegate(caller_sid, target_ref):
    """May `caller_sid` delegate to `target_ref`? -> (ok, member_record).

    ONE delegation rule for the three gates that ask it — the chat `dispatch`
    action, its `goal` twin and the `docs` tool (plan/spec/status on another
    agent's session). The rule mirrors `coordinator_scope`:

      * the Architect and the Telegram twin (the operator's own hand,
        `SYSTEM_SESSIONS`) reach the WHOLE org;
      * everyone else reaches only its DIRECT reports (`team_of`, depth 1);
      * never yourself, and an unknown target is never reachable.

    Before this helper the three call sites each did `team_of` inline, so the
    twin (which has no reports of its own) was refused a teammate the Architect
    could reach — the reported "A54 is not one of your direct reports (none)".
    The direct-report rule is unchanged for every normal agent.
    """
    try:
        from longrun.agent import agents as _agents
        member = _agents.REGISTRY.resolve(target_ref)
    except Exception:  # noqa: BLE001 — a broken registry must deny, not widen
        return False, None
    if not member or not member.get("id"):
        return False, None
    me = _agents.REGISTRY.get(caller_sid) or {}
    if not me.get("id") or member.get("id") == me.get("id"):
        return False, member
    if is_system_session(caller_sid) or str(caller_sid or "").startswith(
            ARCHITECT_SESSION_ID + "_"):
        return True, member
    return member.get("id") in _agents.REGISTRY.team_of(me.get("id")), member


def delegation_section(sess):
    """The `job.*` brief for a COORDINATOR session ("" for anyone else).

    7597c6d8188c: the tool is baseline for a manager, so the manager must be told — and
    told WHO is inside its scope, from the live org chart, not from a prompt list
    that would go stale. The Architect keeps its own full namespace section.
    """
    sid = str((sess or {}).get("id") if isinstance(sess, dict) else (sess or "")).strip()
    if not sid or is_system_session(sid):
        return ""
    try:
        from longrun.agent import agents as agents_mod
        reg = agents_mod.REGISTRY
        me = reg.resolve(sid)
        if not me:
            return ""
        reports = reg.reports_of(me.get("id"))
        if not reports:
            return ""
        scope = reg.subtree(me.get("id"))
    except Exception:  # noqa: BLE001 — the prompt must never break the chat
        return ""
    names = []
    for aid in scope:
        try:
            rec = reg.by_id(aid) or {}
        except Exception:  # noqa: BLE001
            rec = {}
        # The WHEN-TO-CALL line is the delegation router: the manager picks the
        # teammate whose trigger matches the work (2026-12-06).
        trig = " ".join(str(rec.get("trigger") or "").split())[:160]
        names.append("%s %s%s" % (aid, rec.get("name") or "",
                                  (" — call when: %s" % trig) if trig else ""))
    shown = ", ".join(n.strip() for n in names[:20])
    if len(names) > 20:
        shown += " (+%d more)" % (len(names) - 20)
    tools = [k for k, v in TOOL_SCHEMAS.items() if v.get("_origin") == "delegation"]
    return (
        "## Your team jobs (`job.*`)\n"
        "%d teammate(s) report to you, so dependent TEAM JOBS are yours — no "
        "operator grant needed, at every level for its own subtree. Never hardcode the roster: the team list below is live; re-read it with agent.list / team.list / self.tools (self:true = harness) — dispatch only A-ids listed there.\n"
        "- `job.create {aim, agents?, coordinator?, deps?, blocked_by?}` — CREATE (runs on dispatch; `agents` = exactly those workers, else whole subtree; `coordinator` defaults to you).\n"
        "- `job.dispatch {job}` — run in waves (real calls). `job.wake` releases YOUR blocked jobs.\n"
        "- `job.get` · `job.list` — read; `job.update` edits while idle; `job.comment` notes thread; `job.delete` removes (approval).\n"
        "- `delegate.status {agent}` — ONE read for a delegate FIRST: turn state, steer backlog, its jobs + last notice mode, transcript tail; `job.get` / `sessions.read` only for depth.\n"
        "- ORDER: `blocked_by` waits JOB on JOB; `deps` orders WORKERS inside one. Prefer ONE job with `blocked_by` over sequential dispatches.\n"
        "- HOW TO CALL (one call, then continue): `agentcall.launch {agents, aim}` — detached, the reply arrives as a message. FIRST read: `agentcall.read {agent}`. Wait bounded: `agentcall.wait {job}` or `{message_id}` — never `sleep`/poll `job.get`. Talk mid-turn: `agentcall.steer {agent, message}`. `agentcall.stop {agent}` only for a stuck delegate.\n"
        "- SCOPE: ONLY own subtree — %s. Outside = refused (126); a grant does not widen it. Hand-off: another team's LEAD as `coordinator` with workers inside its subtree (you keep `assigned_by`); bare member refused.\n"
        "- REUSE HYGIENE (existing agents): PEEK first — `sessions.peek {session}` (todos + justifications + FREE titles/summaries, never the full transcript) — then RESET BEFORE DELEGATE (Tools section of the system prompt, the ONE canonical rule). Same rule for `graph.dispatch`: peek every reused node before the run. Never read the whole transcript to decide this.\n"
        "- Verbs now: %s.\n"
        # 2026-12-01 (session 777378644e9c, "Studio Director"): a boss asked to reset
        # its team read `agents.json` with a shell script because NOTHING told it that
        # the org-read tools exist. `agent.list` is read-only ("everyone") but was named
        # only to the Architect, so a coordinator never learned it. Name them HERE, in
        # the section that already lists the team and the `job.*` verbs.
        "- TEAM GROUND TRUTH (read-only, no grant): `agent.list` → live org tree; `agent.get` → record; `team.list`/`team.get` → teams. Reset via `sessions.reset {session:\"<A-id>\"}` (own subtree only, irreversible; one call per teammate, batch in ONE turn).\n"
        % (len(reports), shown or "none", ", ".join("`%s`" % t for t in sorted(tools)))
    )


def _caller_agent_id(caller):
    """The A-id behind a `job.*` caller (session id, agent id or name)."""
    raw = str(caller or "").strip()
    if not raw:
        return ""
    try:
        from longrun.agent import agents as _agents_mod
        rec = _agents_mod.REGISTRY.resolve(raw) or {}
        return str(rec.get("id") or raw)
    except Exception:  # noqa: BLE001 — a broken registry keeps the raw value
        return raw


def _job_in_scope(job, scope, mutate=False, caller=None):
    """Whether a `job.*` caller may touch `job` (read: any member; write: coordinator).

    Work-scope B (2026-11-15): the ASSIGNER keeps a handle on the job it
    created, even when the coordinator is another team's lead. Without this
    the cross-team hand-off was creatable but invisible and undispatchable —
    a create with no next verb.
    """
    if scope is None:
        return True
    if not isinstance(job, dict):
        return False
    assigned = str(job.get("assigned_by") or "")
    if caller and assigned and assigned in (str(caller), _caller_agent_id(caller)):
        return True
    if mutate:
        return str(job.get("coordinator") or "") in scope
    members = list(job.get("agents") or []) + [job.get("coordinator") or ""]
    return any(str(m) in scope for m in members if m)


# -------------------------------------------------------- model resolution ---

def pick_cheap_remote_model():
    """Pick the best available cheap remote cloud model (never a local GGUF)."""
    try:
        from longrun.model import routing
        from longrun.orchestrate import teams as teams_mod
        cfg = routing.load_config() or {}
        roles = cfg.get("roles") or {}
        # Check team_lead / subagent / summarizer roles first if they point to cloud
        for rname in ("architect", "team_lead", "subagent", "summarizer", "team_member"):
            m = (roles.get(rname) or {}).get("model") or ""
            if m and not routing.is_dynamic_ref(m) and teams_mod.machine_of(m) is None:
                return m
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.model import providers
        cat = providers.providers() or []
        avail_refs = set()
        cloud_refs = []
        for p in cat:
            if p.get("local"):
                continue
            # `rerank: true` models are cross-encoders, not chat targets: a
            # fallback list must never propose one.
            for m in providers.chat_models(p):
                ref = m.get("ref") or ("%s:%s" % (p.get("id"), m.get("id")))
                cloud_refs.append(ref)
                if p.get("available") is not False:
                    avail_refs.add(ref)
        for pref in PREFERRED_CHEAP_MODELS:
            if pref in avail_refs:
                return pref
        for pref in PREFERRED_CHEAP_MODELS:
            if pref in cloud_refs:
                return pref
        if avail_refs:
            return sorted(avail_refs)[0]
    except Exception:  # noqa: BLE001
        pass
    return PREFERRED_CHEAP_MODELS[0]


def resolve_automation_model(active_session_id=None, explicit_model=None):
    """Resolve the model `architect` uses for an automation run.

    Precedence:
      1. `explicit_model` (if non-empty and not `@chat`);
      2. `roles.architect.model` in `config/routing.yaml`;
      3. when `@chat` (or dynamic), the active session's model (if cloud) or
         the harness chat model;
      4. `pick_cheap_remote_model()`.
    """
    from longrun.model import routing
    from longrun.memory import stores
    ref = str(explicit_model or "").strip()
    if not ref:
        cfg = routing.load_config() or {}
        ref = str(((cfg.get("roles") or {}).get("architect") or {}).get("model") or "").strip()
    if not ref or routing.is_dynamic_ref(ref):
        if active_session_id:
            sess = stores.load_session(active_session_id)
            if sess and sess.get("model") and not routing.is_dynamic_ref(sess.get("model")):
                ref = sess["model"]
        if not ref:
            return pick_cheap_remote_model()
    # 5fe07bb7a727 (operator: "the architect is never finishing … its LLM model set in the
    # session chatbox is not working (it's a local model)"). An automation turn is a
    # LONG tool loop — the worst possible fit for a local GGUF (slow, and its tool
    # calling is what stalls). A local ref therefore never runs: it falls back to the
    # cheap remote cloud model, which is also what the section prompt asks for.
    try:
        from longrun.orchestrate import teams as teams_mod
        if teams_mod.machine_of(ref) is not None:
            return pick_cheap_remote_model() or pick_cheap_remote_model()
    except Exception:  # noqa: BLE001 — a resolver hiccup must not block the run
        pass
    return ref


# --------------------------------------------------------- helper resolvers ---

def _resolve_agent_session(ref):
    """Resolve an agent ID (`A3`), session ID, or agent name to `(session_id, agent_dict_or_None)`."""
    from longrun.agent import agents as agents_mod
    from longrun.memory import stores
    raw = str(ref or "").strip()
    if not raw:
        return None, None
    a = agents_mod.REGISTRY.get(raw)
    if a:
        return a.get("session"), a
    # Search by agent ID ('A2', case-insensitive) or agent name (case-insensitive)
    low = raw.lower()
    for item in agents_mod.REGISTRY.list().get("agents", []):
        if str(item.get("id") or "").strip().lower() == low:
            return item.get("session"), item
        if str(item.get("name") or "").strip().lower() == low:
            return item.get("session"), item
    # Check if raw is an existing session id or title
    s = stores.load_session(raw)
    if s:
        return s["id"], agents_mod.REGISTRY.get(s["id"])
    for srow in stores.list_sessions():
        if str(srow.get("title") or "").strip().lower() == low:
            sid = srow["id"]
            return sid, agents_mod.REGISTRY.get(sid)
    return None, None


def agent_ref_error(ref):
    """The ONE message for an agent ref that resolved to nobody.

    A job id (``J7``, ``J7.2``) is a valid identifier that simply is not an
    agent: saying only "no such agent" hid the real mistake from the caller
    (autodebug 20261216-2350). Name the tool that DOES take it instead.
    """
    target = str(ref or "").strip()
    if re.match(r"(?i)^j\d+(\.\d+)*$", target):
        return ("%s is a job id, not an agent — this verb needs an agent "
                "(A-id, name or session id); read the job with "
                'job.get {"job": "%s"} or job.wait' % (target, target))
    return "no such agent: %s" % target


def resolve_agent_session(ref):
    """Public accessor for the ONE agent/session resolver (`_resolve_agent_session`).

    The promoted delegation namespace (`agentcall`) addresses a delegate through
    this seam instead of reaching the private function, so the addressing rule
    has one home and no module crosses the encapsulation boundary.
    """
    return _resolve_agent_session(ref)


def _resolve_session_strict(ref):
    """Resolve a session id / A-id / agent name WITHOUT matching a title.

    A title is not unique, so a destructive call (`session.delete`,
    `session.model_set`) must never guess one: the id is tried first, then the
    agent registry (session id, A-id, name), and nothing else.
    """
    from longrun.agent import agents as agents_mod
    from longrun.memory import stores

    raw = str(ref or "").strip()
    if not raw:
        return None, None
    if stores.load_session(raw):
        return raw, agents_mod.REGISTRY.get(raw)
    ag = agents_mod.REGISTRY.resolve(raw)
    sid = (ag or {}).get("session")
    if sid:
        return sid, ag
    return None, None


def _ensure_agent_workspace(name, explicit_ws=None, mgr_ws=None):
    """Create or validate a workspace folder for an agent.

    WORKSPACE = PROJECT (operator, 2026-12-09): every agent of a project shares the
    project's folder, and `paths.WORKSPACES_DIR/<slug>` is NOT a project — it is the
    scratch area that made 20 fake projects appear in the rail out of 151 agents.
    So when the caller names NO workspace, the agent INHERITS its manager's, provided
    that manager sits in a real project folder (anything OUTSIDE WORKSPACES_DIR).
    Otherwise the old per-agent scratch folder is still the answer: a manager who is
    himself on a scratch folder has no project to hand down.
    """
    if explicit_ws:
        p = os.path.abspath(os.path.expanduser(str(explicit_ws).strip()))
    elif mgr_ws and not os.path.abspath(os.path.expanduser(str(mgr_ws).strip())).startswith(
            os.path.abspath(paths.WORKSPACES_DIR) + os.sep):
        p = os.path.abspath(os.path.expanduser(str(mgr_ws).strip()))
    else:
        slug = safe_id(str(name or "agent").lower(), default="agent", max_len=48)
        p = os.path.join(paths.WORKSPACES_DIR, slug)
    try:
        os.makedirs(p, exist_ok=True)
    except OSError:
        p = paths.REPO_ROOT
    return p


# --------------------------------------------------------- subtool handlers ---

def _agent_create(args):
    from longrun.agent import agents as agents_mod
    from longrun.memory import stores
    from longrun.orchestrate import roles as roles_mod
    from longrun.orchestrate import teams as teams_mod

    name = str(args.get("name") or "").strip()[:80]
    if not name:
        return {"ok": False, "error": "name required"}
    # If an agent with this name already exists, update it idempotently
    existing_sid, existing_ag = _resolve_agent_session(name)
    # WORKSPACE = PROJECT (2026-12-09): resolve the manager BEFORE the workspace, so an
    # agent created without an explicit one inherits its manager's project folder
    # instead of minting another `WORKSPACES_DIR/<slug>` scratch project.
    reports_to = args.get("reports_to")
    _mgr = None
    if reports_to:
        _, _mgr = _resolve_agent_session(reports_to)
        if _mgr:
            reports_to = _mgr.get("id")
    ws = _ensure_agent_workspace(name, args.get("workspace"),
                                 (_mgr or {}).get("workspace"))
    model = str(args.get("model") or "").strip()
    if not model or model.lower() == "auto":
        model = pick_cheap_remote_model()

    if existing_sid:
        sid = existing_sid
        sess = stores.load_session(sid) or stores.get_or_create_session(sid, name)
        if args.get("workspace"):
            sess["workspace"] = ws
            stores.save_session(sess)
    else:
        sess = stores.get_or_create_session(None, name)
        sid = sess["id"]
        sess["workspace"] = ws
        stores.save_session(sess)

    role = str(args.get("role") or "").strip()[:80] or "specialist"
    des = agents_mod.REGISTRY.designate(
        sid,
        name=name,
        role=role,
        model=model,
        workspace=ws,
        reports_to=reports_to,
        daily_budget=args.get("daily_budget"),
        trigger=args.get("trigger"),
    )
    if not des.get("ok"):
        return des
    agent_rec = des["agent"]
    stores.set_session_model(sid, model)

    prompt = args.get("prompt")
    if prompt is not None and str(prompt).strip():
        roles_mod.write(sid, str(prompt))

    team_ref = str(args.get("team") or "").strip()
    team_assigned = None
    if team_ref:
        t = teams_mod.REGISTRY.get(team_ref)
        if not t:
            tc = teams_mod.REGISTRY.create(team_ref)
            t = tc.get("team") if tc.get("ok") else None
        if t:
            teams_mod.REGISTRY.add_member(t["id"], agent_rec["id"])
            team_assigned = t["id"]

    return {
        "ok": True,
        "agent": agent_rec,
        "session": sid,
        "workspace": ws,
        "model": model,
        "team": team_assigned,
        "prompt_set": bool(prompt and str(prompt).strip()),
        "stdout": "created/updated agent %s (%s) [role=%s, model=%s, workspace=%s%s]" % (
            agent_rec["id"], name, role, model, ws,
            (", team=%s" % team_assigned) if team_assigned else "",
        ),
    }


def _agent_update(args):
    """JAG-537: ONE update door for every editable property of an agent record.

    Replaces the per-property setters (`agents.setllm` / `agents.setrole`): only the
    properties the caller passes are touched, so `{agent, model}` behaves exactly as
    the old `setllm` did, while `{agent, role, reports_to}` covers the old `setrole`.
    """
    from longrun.agent import agents as agents_mod
    from longrun.memory import stores
    from longrun.orchestrate import teams as teams_mod

    sid, ag = _resolve_agent_session(args.get("agent"))
    if not sid:
        return _not_found("agent", args.get("agent"))
    if not ag:
        des = agents_mod.REGISTRY.designate(sid)
        if not des.get("ok"):
            return des
        ag = des["agent"]

    kw = {}
    if args.get("name") is not None:
        nm = str(args.get("name") or "").strip()[:80]
        if not nm:
            return {"ok": False, "error": "name cannot be empty"}
        kw["name"] = nm
    if args.get("role") is not None:
        role = str(args.get("role") or "").strip()[:80]
        if not role:
            return {"ok": False, "error": "role cannot be empty"}
        kw["role"] = role
    if "reports_to" in args and args.get("reports_to") is not None:
        rep = str(args.get("reports_to") or "").strip()
        if rep:
            _, mgr = _resolve_agent_session(rep)
            kw["reports_to"] = mgr["id"] if mgr else rep
        else:
            kw["reports_to"] = ""
    if args.get("workspace") is not None and str(args.get("workspace") or "").strip():
        kw["workspace"] = _ensure_agent_workspace(
            kw.get("name") or ag.get("name"), args.get("workspace"))
    if args.get("daily_budget") is not None:
        kw["daily_budget"] = args.get("daily_budget")
    if args.get("trigger") is not None:
        # WHEN-TO-CALL line; "" clears it (designate owns the semantics).
        kw["trigger"] = str(args.get("trigger") or "")

    model = str(args.get("model") or "").strip()
    if model:
        if model.lower() == "auto":
            model = pick_cheap_remote_model()
        conflict = teams_mod.REGISTRY.local_conflict(ag["id"], model)
        if conflict:
            return {
                "ok": False,
                "error": "local model conflict on %s in team %s (held by %s); prefer a cheap remote model"
                         % (conflict["machine"], conflict["team"], conflict["other"]),
                "conflict": conflict,
            }
        kw["model"] = model

    if not kw:
        return {
            "ok": False,
            "error": "nothing to update — pass at least one of "
                     "name/role/reports_to/model/workspace/daily_budget/trigger",
        }
    # A workspace is a two-store value: the org record AND the session (the
    # runtime authority `rules.resolve_workspace`). `designate` only writes the
    # record, so hand this one field to the single two-store writer instead —
    # otherwise the table showed the new folder while every tool kept running in
    # the old one. A subtree re-root is `workspace.set`.
    ws_new = kw.pop("workspace", None)
    res = agents_mod.REGISTRY.designate(sid, **kw)
    if not res.get("ok"):
        return res
    if ws_new:
        ws_res = agents_mod.REGISTRY.set_workspace(res["agent"]["id"], ws_new)
        if not ws_res.get("ok"):
            return ws_res
        kw["workspace"] = ws_new
        res["agent"] = ws_res["agent"]
    if "model" in kw:
        try:
            stores.set_session_model(sid, kw["model"])
        except Exception:  # noqa: BLE001
            pass
    rec = res["agent"]
    return {
        "ok": True,
        "agent": rec,
        "session": sid,
        "changed": sorted(kw),
        "stdout": "updated agent %s (%s): %s" % (
            rec["id"], rec.get("name"),
            ", ".join("%s=%s" % (k, kw[k]) for k in sorted(kw)),
        ),
    }


def _agent_get(args):
    from longrun.orchestrate import roles as roles_mod

    sid, ag = _resolve_agent_session(args.get("agent"))
    if not sid:
        return _not_found("agent", args.get("agent"))
    try:
        text = roles_mod.read(sid) or ""
        path = roles_mod.path_for(sid)
    except Exception:  # noqa: BLE001
        text, path = "", ""
    return {
        "ok": True,
        "agent": ag,
        "session": sid,
        "designated": bool(ag),
        "prompt_path": path,
        "prompt_chars": len(text),
    }

def _not_found(noun, ident):
    """BUG-016 (2026-12-13): ONE not-found envelope for get/status tools —
    same `code` + shape everywhere instead of four spellings across six tools."""
    return {"ok": False, "exit_code": 1, "code": "not_found",
            "subject": ident, "error": "%s not found: %s" % (noun, ident)}


def _agent_list(args=None):
    """The org as a readable tree the MODEL can actually SEE.

    2026-12-02 (session 777378644e9c, "Studio Director"): the model received only
    `stdout: "103 designated agent(s)"` — the tree lived in the `agents` field, which
    the observation renderer (agent.py `_clean_offload`) never surfaces: it shows the
    stdout/content body ONLY. So a boss could not see its team and shelled into
    `agents.json`. Put the tree IN the stdout (one line per agent) and accept `of` to
    scope it to one subtree, so a boss enumerates its own team in ONE call.
    """
    from longrun.agent import agents as agents_mod

    reg = agents_mod.REGISTRY
    a = args if isinstance(args, dict) else {}
    ref = str(a.get("of") or a.get("subtree") or "").strip()
    tree = reg.tree()
    agents = tree.get("agents") if isinstance(tree, dict) else (tree or [])
    agents = [x for x in agents if isinstance(x, dict)]
    mid = ""
    if ref:
        mid = str((reg.resolve(ref) or {}).get("id") or "")
        if not mid:
            # BUG-017 (2026-12-13): an unknown subject used to return the hard
            # error AND a benign empty agents/count payload at once. One
            # answer: hard error, no payload.
            return {"ok": False, "exit_code": 1, "code": "not_found",
                    "subject": ref, "unknown": True,
                    "error": "unknown agent: %s" % ref,
                    "backend": "host", "sandboxed": False}
        want = set(reg.subtree(mid))
        agents = [x for x in agents if str(x.get("id")) in want]
    limit = 80
    shown = agents[:limit]
    lines = ["  %s | %s | %s | mgr=%s | sess=%s"
             % (x.get("id"), str(x.get("name") or "")[:30],
                str(x.get("role") or "")[:26], x.get("manager") or "-",
                x.get("session") or "-")
             for x in shown]
    body = "\n".join(lines) or "  (none)"
    if len(agents) > len(shown):
        body += ("\n  … showing %d of %d — narrow with agent.list {of:\"<A-id>\"}"
                 % (len(shown), len(agents)))
    head = ("%d agent(s)%s — read one with agent.get {agent}:\n"
            % (len(agents), (" under %s" % mid) if mid else ""))
    if mid:
        # The list shows the whole SUBTREE, but `dispatch` reaches only an agent's
        # DIRECT reports — naming them keeps the two in step (2026-12-04: an agent
        # picked a grandchild and the dispatch was refused one round later).
        try:
            _reports = [str(i) for i in reg.team_of(mid) if str(i) != mid]
        except Exception:  # noqa: BLE001 — a note must never break the listing
            _reports = []
        if _reports:
            head += ("  direct reports of %s (the only agents that can be dispatched "
                     "to): %s\n" % (mid, ", ".join(_reports)))
    return {"ok": True, "exit_code": 0,
            "agents": agents, "count": len(agents),
            "stdout": head + body, "stderr": "",
            "backend": "host", "sandboxed": False}


def _remove_workspace_path(path):
    """Delete a workspace folder, but ONLY when it sits under the workspaces root.

    A workspace is user data: an explicit path outside `paths.WORKSPACES_DIR` (for
    example the repo itself) is never removed — the caller gets `skipped` instead.
    """
    import shutil

    try:
        target = os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))
        root = os.path.realpath(paths.WORKSPACES_DIR)
    except Exception:  # noqa: BLE001
        return {"removed": False, "skipped": str(path), "error": "unresolvable path"}
    if target == root or not target.startswith(root + os.sep):
        return {"removed": False, "skipped": target,
                "reason": "outside the workspaces root (%s)" % root}
    if not os.path.isdir(target):
        return {"removed": False, "skipped": target, "reason": "not a directory"}
    try:
        shutil.rmtree(target)
    except OSError as exc:
        return {"removed": False, "skipped": target, "error": str(exc)}
    return {"removed": True, "path": target}


def _workspace_removal(path, exclude_sids=()):
    """Remove a workspace ONLY when it is dedicated to `exclude_sids`.

    A session is born with the GLOBAL default workspace, and many sessions can
    share one folder. Deleting the chat must never delete a folder another live
    session (or the global default) still uses, so the removal is refused with a
    reason instead of trusting the path alone.
    """
    from longrun.agent import agents as agents_mod
    from longrun.memory import rules as rules_mod
    from longrun.memory import stores

    raw = str(path or "").strip()
    if not raw:
        return {"removed": False, "skipped": "", "reason": "no workspace"}
    try:
        target = os.path.realpath(os.path.abspath(os.path.expanduser(raw)))
    except Exception:  # noqa: BLE001
        return {"removed": False, "skipped": raw, "error": "unresolvable path"}
    try:
        default = os.path.realpath(os.path.abspath(os.path.expanduser(
            str(rules_mod.get_workspace() or ""))))
    except Exception:  # noqa: BLE001
        default = ""
    if default and target == default:
        return {"removed": False, "skipped": target,
                "reason": "global default workspace — shared by every session"}
    exclude = {str(s) for s in (exclude_sids or ()) if s}
    users = set()
    for row in stores.list_sessions():
        sid = row.get("id")
        ws = row.get("workspace")
        if sid in exclude or not ws:
            continue
        try:
            if os.path.realpath(os.path.abspath(os.path.expanduser(str(ws)))) == target:
                users.add(sid)
        except Exception:  # noqa: BLE001 — one bad path must not block the sweep
            continue
    for a in agents_mod.REGISTRY.list().get("agents") or []:
        sid = a.get("session")
        ws = a.get("workspace")
        if sid in exclude or not ws:
            continue
        try:
            if os.path.realpath(os.path.abspath(os.path.expanduser(str(ws)))) == target:
                users.add(sid or ("agent:%s" % a.get("id")))
        except Exception:  # noqa: BLE001
            continue
    if users:
        return {"removed": False, "skipped": target,
                "reason": "workspace is shared with %d other session(s)" % len(users),
                "shared_with": sorted(users)[:10]}
    return _remove_workspace_path(target)


def _agent_delete(args):
    """JAG-537: remove an agent and everything that only exists for it.

    Full cascade (the operator's contract): un-designate + re-parent reports, scrub
    jobs/teams, drop its routines, delete its ROLE.md, and by default delete the
    session (its artifacts and knowledge notebook) and the workspace folder.
    """
    from longrun.agent import agents as agents_mod
    from longrun.orchestrate import roles as roles_mod

    sid, ag = _resolve_agent_session(args.get("agent"))
    if not sid:
        return _not_found("agent", args.get("agent"))
    if sid == ARCHITECT_SESSION_ID:
        return {"ok": False,
                "error": "architect is a permanent system session and cannot be deleted"}
    # 2026-12-13 (operator): deleting the resident would delete its session and,
    # with it, wipe the Telegram channel binding. Same guard as
    # `core/httpapi.delete_session` — one predicate (`telegram.is_bound`).
    from longrun.core import telegram as _tg_guard
    if _tg_guard.is_bound(sid):
        return {"ok": False,
                "error": ("agent %s is bound to the live Telegram channel; logout "
                          "the channel first to delete it" % (args.get("agent"),))}
    aid = (ag or {}).get("id")
    workspace = (ag or {}).get("workspace") or ""

    released = agents_mod.REGISTRY.release(sid) if ag else {"ok": True, "released": None}
    try:
        roles_mod.delete(sid)
        prompt_removed = True
    except Exception:  # noqa: BLE001
        prompt_removed = False

    session_deleted = None
    if args.get("session") is not False:
        from longrun.core import httpapi
        session_deleted = bool(httpapi.delete_session(sid).get("ok"))

    workspace_res = None
    if args.get("workspace") is not False and workspace:
        workspace_res = _workspace_removal(workspace, exclude_sids={sid})

    return {
        "ok": True,
        "agent": aid,
        "session": sid,
        "released": released.get("released"),
        "prompt_removed": prompt_removed,
        "session_deleted": session_deleted,
        "workspace": workspace_res,
        "stdout": "deleted agent %s (session deleted=%s, workspace=%s)" % (
            aid or sid, session_deleted,
            (workspace_res or {}).get("reason") or ("removed" if (workspace_res or {}).get("removed")
                                                    else "kept"),
        ),
    }


def _agent_prompt_set(args):
    from longrun.agent import agents as agents_mod
    from longrun.orchestrate import roles as roles_mod

    target = args.get("agent")
    sid, ag = _resolve_agent_session(target)
    if not sid:
        return _not_found("agent", target)
    if not ag:
        des = agents_mod.REGISTRY.designate(sid)
        if des.get("ok"):
            ag = des["agent"]
    prompt = str(args.get("prompt") or "")
    wres = roles_mod.write(sid, prompt)
    if not wres.get("ok"):
        return wres
    aid = (ag or {}).get("id") or sid
    return {
        "ok": True,
        "agent": aid,
        "session": sid,
        "path": wres.get("path"),
        "bytes": wres.get("bytes", 0),
        "stdout": "configured system prompt (ROLE.md, %d bytes) for %s" % (
            wres.get("bytes", 0), aid
        ),
    }


def _agent_prompt_get(args):
    from longrun.orchestrate import roles as roles_mod

    sid, ag = _resolve_agent_session(args.get("agent"))
    if not sid:
        return _not_found("agent", args.get("agent"))
    text = ""
    try:
        text = roles_mod.read(sid) or ""
    except Exception:  # noqa: BLE001
        text = ""
    return {
        "ok": True,
        "agent": (ag or {}).get("id") or sid,
        "session": sid,
        "path": roles_mod.path_for(sid),
        "chars": len(text),
        "prompt": text,
    }


def _agent_prompt_clear(args):
    from longrun.orchestrate import roles as roles_mod

    sid, ag = _resolve_agent_session(args.get("agent"))
    if not sid:
        return _not_found("agent", args.get("agent"))
    res = roles_mod.delete(sid)
    res.setdefault("ok", True)
    res["agent"] = (ag or {}).get("id") or sid
    res["session"] = sid
    res["stdout"] = "removed ROLE.md for %s" % res["agent"]
    return res


def _team_get(args):
    from longrun.orchestrate import teams as teams_mod

    t = teams_mod.REGISTRY.get(args.get("team"))
    if not t:
        return _not_found("team", args.get("team"))
    return {"ok": True, "team": t, "palette": teams_mod.palette()}


def _team_list(_args=None):
    from longrun.orchestrate import teams as teams_mod

    out = teams_mod.REGISTRY.list()
    out["ok"] = True
    out["palette"] = teams_mod.palette()
    out["stdout"] = "%d team(s)" % len(out.get("teams") or [])
    return out


def _team_update(args):
    from longrun.orchestrate import teams as teams_mod

    t = teams_mod.REGISTRY.get(args.get("team"))
    if not t:
        return _not_found("team", args.get("team"))
    kw = {}
    if args.get("name") is not None:
        nm = str(args.get("name") or "").strip()[:80]
        if not nm:
            return {"ok": False, "error": "name cannot be empty"}
        kw["name"] = nm
    for key in ("description", "symbol", "color"):
        if args.get(key) is not None:
            kw[key] = str(args.get(key) or "").strip()
    regen = bool(args.get("regenerate_icon"))
    if not kw and not regen:
        return {"ok": False,
                "error": "nothing to update — pass name/description/symbol/color/regenerate_icon"}
    res = teams_mod.REGISTRY.update(t["id"], regenerate_icon=regen, **kw)
    if not res.get("ok"):
        return res
    team = res["team"]
    return {
        "ok": True,
        "team": team,
        "changed": sorted(kw) + (["icon"] if regen else []),
        "stdout": "updated team %s (%s %s) [%s]" % (
            team["id"], team.get("symbol"), team.get("name"),
            ", ".join(sorted(kw)) + (" + icon" if regen else ""),
        ),
    }


def _team_delete(args):
    from longrun.orchestrate import teams as teams_mod

    t = teams_mod.REGISTRY.get(args.get("team"))
    if not t:
        # 2026-12-26 (operator): deletion is idempotent — "already gone" IS
        # the goal state, reported as success with the exact cause, never
        # as a not-found failure an agent can loop against.
        return {"ok": True, "deleted": None, "already_absent": True,
                "stdout": "team %s is already absent — nothing to delete "
                          "(deletion is idempotent)" % (args.get("team"),)}
    members = list(t.get("members") or [])
    res = teams_mod.REGISTRY.delete(t["id"])
    if not res.get("ok"):
        return res
    # Postcondition, verified against a FRESH registry load (REGISTRY.get
    # re-reads the file): a delete that did not take is a failure WITH its
    # cause, never a success the caller discovers by re-listing.
    if teams_mod.REGISTRY.get(t["id"]) is not None:
        return {"ok": False,
                "error": "delete did not take: team %s (%s) is still "
                         "present after REGISTRY.delete" % (t["id"],
                                                             t.get("name"))}
    res["members_kept"] = members
    res["stdout"] = "deleted team %s (%s); %d member agent(s) kept" % (
        t["id"], t.get("name"), len(members))
    return res


def _team_member_add(args):
    return _team_membership(args, remove=False)


def _team_member_remove(args):
    return _team_membership(args, remove=True)


def _team_membership(args, remove):
    from longrun.agent import agents as agents_mod
    from longrun.orchestrate import teams as teams_mod

    t = teams_mod.REGISTRY.get(args.get("team"))
    if not t:
        return _not_found("team", args.get("team"))
    sid, ag = _resolve_agent_session(args.get("agent"))
    if not sid:
        return _not_found("agent", args.get("agent"))
    if not ag:
        des = agents_mod.REGISTRY.designate(sid)
        if not des.get("ok"):
            return des
        ag = des["agent"]
    res = (teams_mod.REGISTRY.remove_member(t["id"], ag["id"]) if remove
           else teams_mod.REGISTRY.add_member(t["id"], ag["id"]))
    if not res.get("ok"):
        return res
    return {
        "ok": True,
        "agent": ag["id"],
        "team": res["team"],
        "stdout": "agent %s (%s) %s team %s (%s)" % (
            ag["id"], ag.get("name"), "removed from" if remove else "assigned to",
            res["team"]["id"], res["team"]["name"]
        ),
    }


def _team_models_set(args):
    """Apply the team model policy (leads / members / local slots) in one call."""
    from longrun.orchestrate import teams as teams_mod

    t = teams_mod.REGISTRY.get(args.get("team"))
    if not t:
        return _not_found("team", args.get("team"))
    kw = {}
    for key in ("lead_model", "member_model"):
        if args.get(key) is not None:
            kw[key] = str(args.get(key) or "").strip()
    if args.get("local_slots") is not None:
        try:
            kw["local_slots_n"] = max(0, int(args.get("local_slots")))
        except (TypeError, ValueError):
            return {"ok": False, "error": "local_slots must be an integer"}
    res = teams_mod.REGISTRY.assign_models(t["id"], **kw)
    res.setdefault("ok", False)
    if res.get("ok"):
        res["stdout"] = (
            "team %s model policy applied: %d agent(s) reassigned "
            "(lead=%s, member=%s, local_kept=%d)"
            % (t["id"], int(res.get("assigned") or 0),
               res.get("lead_model"), res.get("member_model"),
               len(res.get("local_kept") or []))
        )
    return res


#: Words/phrases that mark a `job.create` aim as a PLACEHOLDER. Measured live
#: 2026-12-26 (session `architect`): ONE turn minted 43 jobs with aims like
#: "dummy-placeholder-do-not-create-N" (J111–J185) — every create SUCCEEDED, so no
#: repeat cap (which needs a FAILED signature) ever fired. The guard sits at the
#: tool boundary, refuses with the EXACT cause, and its refusal now ALSO feeds the
#: existing `failed_repeat_cap` (one error signature) as a second arm.


def _placeholder_aim_reason(aim):
    """Delegate to the shared guard (util.textkit.placeholder_reason)."""
    from longrun.util import textkit as _tk
    return _tk.placeholder_reason(aim)


def _open_job_cap():
    """`runtime.job_create_open_cap` (config-first); 0 = the anti-flood guard is OFF."""
    try:
        from longrun.plan import keepgoing as _kg
        cap = int((_kg.cfg() or {}).get("job_create_open_cap"))
        return cap if cap > 0 else 0
    except Exception:  # noqa: BLE001 — a config read must never block a create
        return 0


def _open_jobs_for(assigned_by, jobs_mod):
    """Ids of NON-TERMINAL jobs (created/blocked/running) this agent holds open.

    Counted from the job store — the ONE source — by `assigned_by`, so no second
    ledger exists. A job that ran or ended never counts: a fresh create after a
    real dispatch is legitimate (same rule the store's own dedup applies).
    """
    try:
        rows = jobs_mod.JOBS.list() or []
    except Exception:  # noqa: BLE001 — a broken read must never block a create
        return []
    # `JOBS.list()` returns the read MODEL (`{"kind","jobs","seq","count"}`), not a
    # bare list: iterating it directly walked the dict's KEYS and raised
    # `'str' object has no attribute 'get'` the moment a caller with a cap existed
    # (the Addendum-2 pin stubbed this function, so the defect shipped hidden —
    # caught 2026-12-26 by an EXECUTED `_job_create` path).
    if isinstance(rows, dict):
        rows = rows.get("jobs") or []
    return [str(j.get("id") or "") for j in rows
            if str(j.get("assigned_by") or "") == str(assigned_by)
            and str(j.get("status") or "") in ("created", "blocked", "running")]


def _consume_session_create_budget(cap_key):
    """Charge ONE `job.create` to the caller's per-SESSION budget: "ok" or a reason.

    The general wall for a session that mints a NEW object every round (create →
    dispose → create): each create is a new FACT, so the fact-free / no_progress
    guard cannot see the loop, and the open-job cap stays low because the jobs are
    not held. It REUSES the existing rate machinery (`registry.rate_consume`) under
    a key that carries the caller, so no second ledger is invented. The window is a
    session HORIZON (config), not a burst: `job_create_session_cap` creations per
    `job_create_session_window_secs`, `0` cap turns the budget off. A config/read
    failure fails OPEN (never blocks a create on bookkeeping).
    """
    if not cap_key:
        return "ok"
    try:
        from longrun.plan import keepgoing as _kg
        from longrun.tools import registry as _reg
        cfg = _kg.cfg() or {}
        cap = int(cfg.get("job_create_session_cap") or 0)
        if cap <= 0:
            return "ok"
        window = float(cfg.get("job_create_session_window_secs") or 86400)
    except Exception:  # noqa: BLE001 — a config read must never block a create
        return "ok"
    return _reg.rate_consume("job.create@%s" % cap_key, cap, window)


def _job_create(args, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    # 2026-11-28: the brief is an AIM; the legacy `goal` key is still accepted.
    aim = str(args.get("aim") if args.get("aim") is not None
              else (args.get("goal") or "")).strip()
    if not aim:
        return {"ok": False, "error": "aim required"}
    # 2026-12-26 (operator, live): a placeholder aim is not a unit of work. Refuse
    # it AT THE TOOL BOUNDARY with the exact cause, so the model reads why and
    # stops minting jobs (and the refusal feeds `failed_repeat_cap`).
    reason = _placeholder_aim_reason(aim)
    if reason:
        # `code`/`retryable` are the STRUCTURED contract the harness note reads:
        # a refusal is NOT an argument error, so the note must never tell the model
        # to "fix the arguments and call the tool again" (that instruction minted
        # the evasion — a mutated aim to slip past the guard, 2026-12-26).
        return {"ok": False, "code": "refused", "retryable": False, "error":
                "job.create refused: the aim is not a unit of work — %s: %r. "
                "State the WORK another agent can execute (what to do and on "
                "what), or use job.dispatch/job.delete if a job already exists. "
                "This is a REFUSAL, not an argument error — do not re-issue the "
                "create with a reworded aim."
                % (reason, aim[:80])}
    # 2026-12-26 (operator, live): a session must not mint jobs it never runs.
    # The caller's A-id (the EXISTING `_caller_agent_id` resolver) keys the cap,
    # counted from the job store by `assigned_by` — no second ledger.
    cap_key = _caller_agent_id(caller)
    cap = _open_job_cap()
    if cap_key and cap:
        open_ids = _open_jobs_for(cap_key, jobs_mod)
        if len(open_ids) >= cap:
            return {"ok": False, "code": "refused", "retryable": False, "error":
                    "job.create refused: %s already holds %d open jobs "
                    "(cap %d: %s). Dispatch or delete one first "
                    "(job.dispatch / job.delete) — a session does not mint jobs "
                    "it never runs. This is a REFUSAL, not an argument error — "
                    "do not re-issue the create."
                    % (cap_key, len(open_ids), cap, ", ".join(open_ids[:12]))}
    # 2026-12-26 (operator, addendum 3): the GENERAL wall — a session may CREATE at
    # most `job_create_session_cap` jobs per window. The open-job cap above misses a
    # create→dispose loop (the jobs are not held); this one counts the creations
    # themselves, so ANY session that mints objects in a loop is bounded. Reuses
    # the existing rate machinery — no second ledger.
    _budget = _consume_session_create_budget(cap_key)
    if _budget != "ok":
        return {"ok": False, "code": "refused", "retryable": False, "error":
                "job.create refused: %s reached its per-session creation budget "
                "(%s). A session that keeps minting jobs is looping — STOP "
                "creating; reuse or dispatch an existing job (job.list / "
                "job.dispatch). This is a REFUSAL, not an argument error — do not "
                "re-issue the create." % (cap_key, _budget)}
    # 7597c6d8188c: a coordinator's job may only name agents BELOW it; the Architect (no
    # scope) keeps the whole org. The coordinator defaults to the caller, so a lead
    # cannot accidentally assign its job to an unrelated manager.
    # Peer exception (2026-12-16): a job created THROUGH agentcall
    # (`_peer_call`, set only by that module) may name ANY agent — a peer
    # call is conversation, and the job stays assigned_by the caller.
    scope = None if args.get("_peer_call") else job_scope(caller)
    me = None
    if scope is not None:
        if not scope:
            return _scope_denied("job.create",
                                 "only a coordinator (an agent with direct reports) "
                                 "may create a team job")
        from longrun.agent import agents as agents_mod
        me = agents_mod.REGISTRY.resolve(caller) or {}
    workers = []
    for item in (args.get("agents") or []):
        sid, ag = _resolve_agent_session(item)
        workers.append((ag or {}).get("id") or sid or str(item))
    coordinator = args.get("coordinator")
    if coordinator:
        sid, ag = _resolve_agent_session(coordinator)
        coordinator = (ag or {}).get("id") or sid or str(coordinator)
    elif me:
        coordinator = me.get("id")
    if scope is not None:
        from longrun.agent import agents as agents_mod
        # Work-scope B (R7, 2026-11-15): a coordinator may hand a job to ANOTHER
        # team's LEAD — every worker must then be inside that lead's subtree. A
        # bare member (nobody reporting to it) stays refused: the hand-off is to
        # a team, not to an individual outside your org. The creator keeps the
        # job visible and dispatchable through `assigned_by` (`_job_in_scope`).
        allowed = scope
        cross_team = False
        if coordinator and coordinator not in scope:
            if not agents_mod.REGISTRY.reports_of(coordinator):
                return _scope_denied(
                    "job.create",
                    "coordinator %s is outside your org subtree and is not a lead "
                    "(nobody reports to it)" % coordinator)
            allowed = set(agents_mod.REGISTRY.subtree(coordinator))
            cross_team = True
        outside = [w for w in workers if w not in allowed]
        if outside:
            where = ("the coordinator's subtree" if cross_team
                     else "your org subtree")
            return _scope_denied(
                "job.create", "agents outside %s: %s (yours: %s)"
                % (where, ", ".join(outside[:6]), ", ".join(sorted(scope)[:12])))
    if coordinator and not workers:
        # bd9e22388aa4: the TEAM is derived from the coordinator's ORG SUBTREE **only when
        # the caller named NO worker**. When the caller names workers, that list IS
        # the team — a `job.create {agents:["A50"]}` runs A50 alone, exactly like the
        # CLI/API path (which honours an explicit `agents` list) and like Paperclip's
        # single-assignee precision (doc/TASKS.md §Assignees: multi-agent work = one
        # sub-issue per agent). The Jobs PANEL still derives the team because it sends
        # only `assignee` (no `agents`), so panel and tool stay ONE derivation.
        # v629.1 had unconditionally unioned the subtree, so an explicit list could
        # never NARROW — a "job for one worker" billed the whole subtree (A54 live:
        # 3 probes → ~2M tokens). One helper (`jobs_mod.org_agents`), no second walker.
        try:
            for _aid in jobs_mod.org_agents(coordinator):
                if _aid and _aid not in workers:
                    workers.append(_aid)
        except Exception:  # noqa: BLE001 — an explicit list must still work
            pass
    if not workers:
        # Autodebug 20261225-0917: the bare refusal was retried verbatim 4x
        # until the failed_repeat cap killed the turn — it named no next
        # step. Keep the leading phrase (pins grep it) and add the exits:
        # discover A-ids with agent.list, or delegate one child via subagent.
        _who = coordinator or caller or "?"
        return {"ok": False,
                "error": "at least one worker agent required in 'agents' "
                         "(or a coordinator with reports in the org chart): "
                         "%s yielded no workers — pass agents:[<A-id>] "
                         "(discover ids with agent.list) or coordinator:<A-id "
                         "with direct reports>; for a single child use "
                         "subagent instead of job.create" % _who}
    # 2026-11-08: the ASSIGNER is recorded, so the job can tell it when it ends
    # (queued if busy, a turn if idle — `util.inbox.deliver`). A raw REST/job
    # created without an agent caller has no assigner and notifies nobody.
    assigned_by = ""
    try:
        from longrun.agent import agents as _agents_mod
        assigned_by = str((_agents_mod.REGISTRY.get(caller) or {}).get("id") or "")
    except Exception:  # noqa: BLE001 — bookkeeping must never block a create
        assigned_by = ""
    res = jobs_mod.JOBS.create(
        aim, coordinator=coordinator, agents=workers, deps=args.get("deps"),
        mode=str(args.get("mode") or "coordinator"), blocked_by=args.get("blocked_by"),
        assigned_by=assigned_by,
        # 55e40a9f2961 (IS-1): the issue's categorization at creation.
        labels=args.get("labels"), priority=(args.get("priority") or 0))
    if res.get("ok"):
        job = res["job"]
        res["stdout"] = "created job %s [%s, coordinator=%s, workers=%d]" % (
            job["id"], job.get("status"), job.get("coordinator"), len(job.get("agents") or []))
    return res



def _job_update(args, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    jid = str(args.get("job") or "").strip()
    if not jid:
        return {"ok": False, "error": "job required"}
    scope = job_scope(caller)
    if scope is not None:
        job = jobs_mod.JOBS.get(jid)
        if not _job_in_scope(job, scope, mutate=True, caller=caller):
            return _scope_denied("job.update",
                                 "job %s is not coordinated by you" % jid)
    workers = None
    if args.get("agents") is not None:
        workers = []
        for item in (args.get("agents") or []):
            sid, ag = _resolve_agent_session(item)
            workers.append((ag or {}).get("id") or sid or str(item))
        if not workers:
            return {"ok": False,
                    "error": "at least one worker agent required in 'agents': "
                             "pass agents:[<A-id>] (discover ids with "
                             "agent.list); an empty list would leave the job "
                             "with nobody to run it"}
        if scope is not None:
            outside = [w for w in workers if w not in scope]
            if outside:
                return _scope_denied(
                    "job.update", "agents outside your org subtree: %s"
                    % ", ".join(outside[:6]))
    coordinator = None
    if args.get("coordinator") is not None:
        sid, ag = _resolve_agent_session(args.get("coordinator"))
        coordinator = (ag or {}).get("id") or sid or str(args.get("coordinator") or "")
        if scope is not None and coordinator not in scope:
            return _scope_denied("job.update",
                                 "coordinator %s is outside your org subtree" % coordinator)
    res = jobs_mod.JOBS.update(
        jid,
        aim=(args.get("aim") if args.get("aim") is not None else args.get("goal")),
        coordinator=coordinator, agents=workers,
        deps=args.get("deps"), mode=args.get("mode"), blocked_by=args.get("blocked_by"),
        labels=args.get("labels"), priority=args.get("priority"))
    if res.get("ok"):
        job = res["job"]
        res["stdout"] = "updated job %s [%s, coordinator=%s, workers=%d]" % (
            job["id"], job.get("status"), job.get("coordinator"),
            len(job.get("agents") or []))
    return res


def _job_comment(args, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    jid = str(args.get("job") or "").strip()
    if not jid:
        return {"ok": False, "error": "job required"}
    scope = job_scope(caller)
    if scope is not None:
        job = jobs_mod.JOBS.get(jid)
        if not _job_in_scope(job, scope, mutate=True, caller=caller):
            return _scope_denied("job.comment",
                                 "job %s is not coordinated by you" % jid)
    author = ""
    try:
        from longrun.agent import agents as _agents_mod
        author = str((_agents_mod.REGISTRY.get(caller) or {}).get("id") or "")
    except Exception:  # noqa: BLE001 — bookkeeping must never block a comment
        author = ""
    res = jobs_mod.JOBS.add_comment(jid, author=author or "agent", text=args.get("text"))
    if res.get("ok"):
        res["stdout"] = "commented on job %s" % jid
    return res


def _job_wake(_args=None, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    scope = job_scope(caller)
    if scope is None:
        res = jobs_mod.JOBS.wake()
    else:
        # 7597c6d8188c: a coordinator wakes only the blocked jobs it coordinates; the sweep
        # itself is global, so it is handed the ids it may act on.
        if not scope:
            return _scope_denied("job.wake",
                                 "only a coordinator may release blocked jobs")
        mine = [j["id"] for j in jobs_mod.JOBS.list().get("jobs") or []
                if j.get("status") == "blocked"
                and _job_in_scope(j, scope, mutate=True, caller=caller)]
        res = jobs_mod.JOBS.wake(only=mine)
    res.setdefault("ok", True)
    res["stdout"] = "%d released, %d failed" % (
        len(res.get("released") or []), len(res.get("failed") or []))
    return res


def _job_dispatch(args, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    jid = str(args.get("job") or "").strip()
    if not jid:
        return {"ok": False, "error": "job required"}
    scope = None if args.get("_peer_call") else job_scope(caller)
    if scope is not None and not _job_in_scope(jobs_mod.JOBS.get(jid), scope,
                                               mutate=True, caller=caller):
        return _scope_denied("job.dispatch",
                             "job %s is not coordinated by you" % jid)
    res = jobs_mod.JOBS.dispatch(jid)
    res.setdefault("ok", True)
    if res.get("ok"):
        res["stdout"] = "dispatched job %s" % jid
    return res


def _job_get(args, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    jid = str(args.get("job") or "").strip()
    job = jobs_mod.JOBS.detail(jid) if jid else None
    if not job:
        return _not_found("job", jid)
    scope = None if args.get("_peer_call") else job_scope(caller)
    if scope is not None and not _job_in_scope(job, scope, caller=caller):
        return _scope_denied("job.get",
                             "job %s has none of your team in it" % jid)
    # R6: one aggregate keyed by job id, additive to the job record.
    try:
        from longrun.orchestrate import jobcost as _jobcost
        job = dict(job)
        job["cost"] = _jobcost.aggregate(jid)
    except Exception:  # noqa: BLE001 — cost is additive, never a read failure
        pass
    return {"ok": True, "job": job}


def _job_read(jid):
    """Read one job through the overlay door, tolerating a stubbed registry.

    20261230-1851: `job.wait` reads through `JOBS.read` (the overlay: a failed
    attempt whose session is still live reads `resuming`). A test that swaps
    `JOBS` for a minimal fake exposing only `get` must keep working — the door
    degrades to `get` instead of raising `AttributeError`.
    """
    from longrun.orchestrate import jobs as jobs_mod
    reader = getattr(jobs_mod.JOBS, "read", None) or jobs_mod.JOBS.get
    return reader(jid)


def _job_wait(args, caller=None):
    """Block server-side until a job reaches a terminal state, then report it.

    The sanctioned replacement for sleep+job.get polling loops: ONE tool call,
    store reads only (no model round-trips), bounded by timeout_secs. On
    timeout it reports the live state with state=waiting — never an error, so
    the caller can decide to wait again or move on. Read-only: same scope rule
    as job.get, never mutates.
    """
    import time as _time

    from longrun.orchestrate import jobs as jobs_mod

    jid = str(args.get("job") or "").strip()
    if not jid:
        return {"ok": False, "error": "job required"}
    try:
        timeout = float(args.get("timeout_secs") or 600)
    except (TypeError, ValueError):
        timeout = 600.0
    timeout = max(5.0, min(timeout, 3600.0))
    # 20261230-1851: read through the READ door (`read`), so a failed ATTEMPT whose
    # session is still live reads `resuming` — non-terminal — and the wait keeps
    # waiting instead of returning a verdict about a turn that is still running.
    job = _job_read(jid)
    if not job:
        return _not_found("job", jid)
    scope = None if args.get("_peer_call") else job_scope(caller)
    if scope is not None and not _job_in_scope(job, scope, caller=caller):
        return _scope_denied("job.wait",
                             "job %s has none of your team in it" % jid)
    terminal = ("done", "partial", "error")
    deadline = _time.monotonic() + timeout
    _steer_session = str(args.get("caller_session") or caller or "").strip()
    while str((_job_read(jid) or {}).get("status")) not in terminal:
        if _steer_session:
            # 8b96d68f741a: steer-aware wait (mirrors subagent.collect). Poll
            # in 0.5s slices; on a pending steer for the caller return early
            # WITHOUT dropping the job — it stays waitable via job.wait.
            try:
                from longrun.util import steering as _steering
                _pending = _steering.has_steer(_steer_session)
            except Exception:  # noqa: BLE001 — a steer check must never break the wait
                _pending = False
            if _pending:
                live = _job_read(jid) or {}
                return {"ok": True, "job": jid, "steer_pending": True,
                        "status": str(live.get("status") or "running"),
                        "state": "waiting",
                        "notified": dict(live.get("notified") or {}),
                        "stdout": ("steer pending — job %s still %s. Act on "
                                   "the steer now; call job.wait again with "
                                   "this job to collect it."
                                   % (jid, str(live.get("status") or "running"))),
                        "backend": "host", "sandboxed": False}
        if _time.monotonic() >= deadline:
            live = _job_read(jid) or {}
            return {"ok": True, "job": jid,
                    "status": str(live.get("status") or "running"),
                    "state": "waiting",
                    "notified": dict(live.get("notified") or {}),
                    "stdout": ("job %s still %s after %ds — still running; "
                               "call job.wait again or continue other work, its "
                               "reply arrives on its own when the job ends."
                               % (jid, str(live.get("status") or "running"),
                                  int(timeout))),
                    "backend": "host", "sandboxed": False}
        _time.sleep(0.5)
    final = _job_read(jid) or {}
    try:
        notice = jobs_mod.JOBS._notice_text(final)
    except Exception:  # noqa: BLE001 — the digest is additive, never a failure
        notice = ""
    # J161.1: the synchronous waiter gets the workers' FULL results when
    # they fit the notice bound (the notice itself now carries them);
    # on overflow the bounded notice stands. stdout names the result so
    # a caller reading only stdout still receives the output.
    # 20261230-1851: a FAILED run keeps its verdict visible. The old join preferred
    # `result` over `error`, so a failed worker that had left any partial reply read
    # as if it had answered — the failure vanished from the wait result.
    def _run_line(aid, run):
        run = run or {}
        state = str(run.get("state") or "")
        text = str(run.get("result") or "")
        err = str(run.get("error") or "")
        # 20261230-1851: the overlay rewrites a STILL-LIVE failed run to
        # `resuming` and keeps its verdict under `attempt_state` — the join must
        # still say the attempt failed, never present it as a plain answer.
        if state == "failed" or str(run.get("attempt_state") or "") == "failed":
            head = "%s [%s]: %s" % (aid,
                                     "resuming" if state == "resuming" else "failed",
                                     err or text)
            if err and text and text.strip() != err.strip():
                head += "\n%s" % text
            return head
        return "%s: %s" % (aid, text or err)

    _full = "\n\n".join(
        _run_line(aid, run)
        for aid, run in list((final.get("runs") or {}).items())
        if str((run or {}).get("state")) in ("done", "failed", "resuming")
        and ((run or {}).get("result") or (run or {}).get("error")))
    _result = _full if _full and len(_full) <= 1800 else notice[:1800]
    return {"ok": True, "job": jid, "status": str(final.get("status") or ""),
            "state": "done", "notified": dict(final.get("notified") or {}),
            "result": _result,
            "stdout": ("job %s ended: %s\n%s"
                       % (jid, str(final.get("status") or ""), _result)),
            "backend": "host", "sandboxed": False}


def _child_durable_state(sid, aid, running):
    """``(state, since, on, units)`` for a delegate, read from DURABLE sources.

    2027-01-01 (restart-proof dispatch, mandate pt 3): the parent reads the child as
    ONE fact — working (and the tool in flight, since when), waiting (and on what),
    parked, done, failed — never from process memory, so the answer holds before and
    after a restart. `units` is the per-subjob view (owned by `orchestrate.receipts`,
    which reads the job store); the wait registry is the ONE home of "waiting on a
    peer". Never raises.
    """
    try:
        from longrun.orchestrate import receipts as _receipts
        units = _receipts.subjob_units(aid)
    except Exception:  # noqa: BLE001 — an unreadable store reports no unit
        units = []
    _ts = {}
    if sid:
        try:
            from longrun.core import turnstate as _turnstate
            _ts = _turnstate.load(sid) or {}
        except Exception:  # noqa: BLE001 — no checkpoint is "no state"
            _ts = {}
    state, since, on = "idle", None, ""
    _tst = str(_ts.get("state") or "")
    if _tst == "parked":
        state, since = "parked", _ts.get("started_ts")
        on = "suspended — resumed by boot, not lost"
    elif _tst == "running":
        state, since = "working", _ts.get("started_ts")
        _pt = _ts.get("pending_tool") or {}
        if isinstance(_pt, dict) and _pt.get("tool"):
            on = "tool %s" % _pt.get("tool")
            since = _pt.get("dispatched_ts") or since
    if state == "idle":
        # ONE state machine: the subjob unit's durable `state` (receipts) names
        # parked / waiting / working — the same vocabulary the job engine and the
        # dispatcher read, never a private re-derivation.
        _open = [u for u in units if str(u.get("state") or "") in
                 ("delivered", "working", "parked", "waiting")]
        if _open:
            _u = _open[0]
            _ust = str(_u.get("state") or "")
            state = "parked" if _ust == "parked" else (
                "waiting" if _ust == "waiting" else "working")
            since = _u.get("since")
            on = "%s %s" % (_u.get("job"), _u.get("subjob"))
            if _u.get("status") == "parked" and not on.endswith("parked"):
                on += " (parked)"
            elif _u.get("on"):
                on += " (%s)" % _u.get("on")
        elif running:
            state, on = "working", "turn in flight"
    if state == "idle":
        _ended = [u for u in units if str(u.get("state") or "") in ("done", "failed")]
        if _ended and len(_ended) == len(units):
            state = "done" if all(u.get("state") == "done" for u in _ended) else "failed"
            since = _ended[0].get("ended")
    if state == "idle":
        try:
            from longrun.util import delivery as _delivery
            _load = getattr(_delivery, "sends_load", None)
            if callable(_load):
                _load()
            with _delivery.LOCK:
                for _rec in list(_delivery.SENDS.values()):
                    if (str(_rec.get("from_session") or "") == str(sid or "")
                            and str(_rec.get("state") or "") == "running"):
                        state, since = "waiting", _rec.get("created")
                        on = "peer session %s" % _rec.get("session")
                        break
        except Exception:  # noqa: BLE001 — an unreadable registry is "not waiting"
            pass
    return state, since, on, units


def _delegate_status(args, caller=None):
    """ONE read for a delegate: turn state, steer backlog, jobs, tail."""
    from longrun.orchestrate import jobs as jobs_mod
    from longrun.util import steering as _steering
    target = str((args or {}).get("agent") or (args or {}).get("to") or "").strip()
    if not target:
        return {"ok": False, "error": "agent required (a teammate A-id)"}
    sid, member = _resolve_agent_session(target)
    member = member or {}
    aid = str(member.get("id") or "")
    if not aid:
        return {"ok": False, "error": agent_ref_error(target)}
    scope = None if (args or {}).get("_peer_call") else coordinator_scope(caller)
    if scope is not None and aid not in scope:
        return _scope_denied("delegate.status",
                             "agent %s is outside your org subtree" % aid)
    running = False
    if sid:
        try:
            from longrun.core import events as _events
            running = bool(_events.turn_active(sid))
        except Exception:
            running = False
    try:
        backlog = int(_steering.pending_count(sid)) if sid else 0
    except Exception:
        backlog = 0
    # 2027-01-01 (restart-proof dispatch, mandate pt 3): the parent reads the child
    # as ONE durable fact — the deriva lives in `_child_durable_state` (ONE home).
    child_state, child_since, child_on, units = _child_durable_state(sid, aid, running)
    mine = []
    try:
        for j in (jobs_mod.JOBS.list().get("jobs") or []):
            if aid in (j.get("agents") or []) or j.get("coordinator") == aid:
                noted = j.get("notified") or {}
                mine.append({"job": j.get("id"), "status": j.get("status"),
                             "notified_mode": noted.get("mode") or "",
                             "aim": str(j.get("aim") or "")[:120]})
                if len(mine) >= 5:
                    break
    except Exception:
        mine = []
    tail = ""
    if sid:
        try:
            from longrun.core import server as _srv
            sess = _srv.load_session(sid) or {}
            msgs = sess.get("messages") or []
            if msgs:
                tail = str((msgs[-1] or {}).get("content") or "")[:200]
        except Exception:
            tail = ""
    if mine:
        jobs_txt = "; ".join(
            "%s %s%s" % (m["job"], m["status"],
                         (" (notice: %s)" % m["notified_mode"]) if m["notified_mode"] else "")
            for m in mine)
    else:
        jobs_txt = "no jobs"
    _state_txt = "%s%s%s" % (child_state.upper(),
                             (" on %s" % child_on) if child_on else "",
                             (" since %s" % child_since) if child_since else "")
    return {"ok": True, "agent": aid, "session": sid or "",
            "running": running, "steer_backlog": backlog,
            "state": child_state, "state_since": child_since, "state_on": child_on,
            "units": units,
            "jobs": mine, "transcript_tail": tail,
            "stdout": ("%s · session %s · %s · %s · steer backlog %d · jobs: %s"
                       % (aid, sid or "-", "TURN RUNNING" if running else "idle",
                          _state_txt, backlog, jobs_txt)),
            "backend": "host", "sandboxed": False}


def _job_list(_args=None, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    out = jobs_mod.JOBS.list()
    scope = job_scope(caller)
    if scope is not None:
        out["jobs"] = [j for j in out.get("jobs") or []
                       if _job_in_scope(j, scope, caller=caller)]
        out["count"] = len(out["jobs"])
    out["ok"] = True
    out["stdout"] = "%d job(s)" % len(out.get("jobs") or [])
    return out


def _job_delete(args, caller=None):
    from longrun.orchestrate import jobs as jobs_mod

    jid = str(args.get("job") or "").strip()
    if not jid:
        return {"ok": False, "error": "job required"}
    scope = job_scope(caller)
    if scope is not None and not _job_in_scope(jobs_mod.JOBS.get(jid), scope,
                                               mutate=True, caller=caller):
        return _scope_denied("job.delete",
                             "job %s is not coordinated by you" % jid)
    res = jobs_mod.JOBS.delete(jid)
    res.setdefault("ok", True)
    if res.get("ok"):
        res["stdout"] = "deleted job %s" % jid
    return res


def _routine_create(args):
    from longrun.orchestrate import routines as routines_mod

    sid, ag = _resolve_agent_session(args.get("agent"))
    if not sid:
        return _not_found("agent", args.get("agent"))
    # 042bd2933c1e: the switch has TWO spellings (`enabled` / `disabled`) and the layer
    # below already reads both (`routines._enabled_arg`). This mapping hardcoded
    # `bool(args.get("enabled", True))`, so `disabled:true` was silently overruled
    # and the routine came back ENABLED (the operator's retest: "routine.create
    # disabled:true ignorato"). Forward BOTH and let the ONE reader decide.
    # autodebug 20261217-0715: `cron` and `name` were added to the registry AFTER
    # this wrapper was written; the kw list stopped at every_seconds/model, so a
    # calendar routine (05:00 on the 1st) could not be created at all — the registry
    # already validates the expression and enforces ONE cadence at a time.
    res = routines_mod.REGISTRY.create(
        sid,
        (args.get("aim") if args.get("aim") is not None else args.get("goal")),
        args.get("every_seconds"),
        enabled=args.get("enabled"), model=args.get("model"),
        disabled=args.get("disabled"), cron=args.get("cron"),
        name=args.get("name"))
    if res.get("ok"):
        rec = res["routine"]
        res["agent"] = (ag or {}).get("id") or sid
        if rec.get("cron"):
            cadence = "on cron '%s'" % rec["cron"]
        elif rec.get("every_seconds"):
            cadence = "every %ss" % rec["every_seconds"]
        else:
            cadence = "(no cadence)"
        res["stdout"] = "created routine %s for %s %s" % (
            rec["id"], rec.get("agent"), cadence)
    return res


def _routine_update(args):
    from longrun.orchestrate import routines as routines_mod

    rid = str(args.get("routine") or "").strip()
    if not rid:
        return {"ok": False, "error": "routine required"}
    kw = {}
    if args.get("agent") is not None:
        sid, _ag = _resolve_agent_session(args.get("agent"))
        if not sid:
            return _not_found("agent", args.get("agent"))
        kw["agent"] = sid
    # 042bd2933c1e: `disabled` is part of the same switch — it was dropped here, so a patch
    # that ONLY disables answered "nothing to update" (the operator's retest).
    for key in ("every_seconds", "cron", "name", "enabled", "disabled", "model"):
        if args.get(key) is not None:
            kw[key] = args.get(key)
    # 2026-11-28: the brief is `aim`; `goal` is accepted for older callers.
    _aim = args.get("aim") if args.get("aim") is not None else args.get("goal")
    if _aim is not None:
        kw["aim"] = _aim
    if not kw:
        return {"ok": False, "error": "nothing to update"}
    res = routines_mod.REGISTRY.update(rid, **kw)
    res.setdefault("ok", True)
    if res.get("ok"):
        res["stdout"] = "updated routine %s (%s)" % (rid, ", ".join(sorted(kw)))
    return res


def _routine_get(args):
    from longrun.orchestrate import routines as routines_mod

    rid = str(args.get("routine") or "").strip()
    rec = routines_mod.REGISTRY.get(rid) if rid else None
    if not rec:
        return _not_found("routine", rid)
    return {"ok": True, "routine": rec}


def _routine_list(_args=None):
    from longrun.orchestrate import routines as routines_mod

    out = routines_mod.REGISTRY.list()
    out["ok"] = True
    out["stdout"] = "%d routine(s)" % len(out.get("routines") or [])
    return out


def _routine_delete(args):
    from longrun.orchestrate import routines as routines_mod

    rid = str(args.get("routine") or "").strip()
    if not rid:
        return {"ok": False, "error": "routine required"}
    res = routines_mod.REGISTRY.delete(rid)
    res["stdout"] = "deleted routine %s" % rid
    return res


def _session_create(args):
    from longrun.memory import stores

    title = str(args.get("title") or "").strip() or None
    sess = stores.get_or_create_session(None, title)
    sid = sess["id"]
    ws = str(args.get("workspace") or "").strip()
    if ws:
        sess["workspace"] = os.path.abspath(os.path.expanduser(ws))
        stores.save_session(sess)
    return {
        "ok": True,
        "session": sid,
        "title": sess.get("title"),
        "workspace": sess.get("workspace"),
        "stdout": "created session %s (%s)" % (sid, sess.get("title") or "untitled"),
    }


def _session_rename(args):
    from longrun.memory import stores

    sid = str(args.get("session") or "").strip()
    title = str(args.get("title") or "").strip()
    if not sid:
        return {"ok": False, "error": "session required"}
    if not title:
        return {"ok": False, "error": "title required"}
    sess = stores.load_session(sid)
    if not sess:
        return {"ok": False, "error": "session not found: %s" % sid}
    sess["title"] = title
    # 2026-12-07 (measured on `architect` itself): the rename was accepted and written,
    # then the RUNNING turn's final save put the old title back — the turn loaded the
    # session at its start. `title` is a live operator field (`stores.LIVE_OPERATOR_FIELDS`),
    # so the owner records it here and every later writer re-applies it.
    stores.live_fields_changed(sid, title=title)
    stores.save_session(sess)
    try:
        from longrun.core.events import publish
        publish("session.renamed", session=sid, title=title, by="architect")
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "session": sid, "title": title,
            "stdout": "renamed session %s -> %s" % (sid, title)}


def _session_delete_preview(args):
    """Read-only list of the sessions a delete would hit, with decision facts.

    `__none__` reuses `orchestration._no_team_sessions`, so this preview and the
    WebUI "No team" bucket can never disagree. Nothing is written.
    """
    from longrun.agent import agents as agents_mod
    from longrun.memory import stores
    from longrun.orchestrate import jobs as jobs_mod
    from longrun.orchestrate import routines as routines_mod
    from longrun.orchestrate import teams as teams_mod

    scope_arg = str(args.get("team") or "__none__").strip()
    rows = {r.get("id"): r for r in stores.list_sessions() if r.get("id")}
    agent_rows = {}
    for a in agents_mod.REGISTRY.list().get("agents") or []:
        sid = a.get("session")
        if sid:
            agent_rows[sid] = a

    if scope_arg.lower() in ("__none__", "none", "no-team", "no team", ""):
        from longrun.orchestrate import orchestration
        ids = list(orchestration.no_team_sessions(agents_mod.REGISTRY))
        scope = "__none__"
    elif scope_arg.upper() == "ALL":
        ids = sorted(rows)
        scope = "ALL"
    else:
        t = teams_mod.REGISTRY.get(scope_arg)
        if not t:
            return _not_found("team", scope_arg)
        ids = [a.get("session") for a in agents_mod.REGISTRY.agents_of_team(t["id"])
               if a.get("session")]
        scope = t["id"]

    try:
        limit = max(1, min(int(args.get("limit") or 50), 200))
    except (TypeError, ValueError):
        limit = 50
    try:
        max_messages = (None if args.get("max_messages") is None
                        else max(0, int(args.get("max_messages"))))
    except (TypeError, ValueError):
        max_messages = None
    try:
        older = (None if args.get("older_than_days") is None
                 else max(0.0, float(args.get("older_than_days"))))
    except (TypeError, ValueError):
        older = None
    include_running = bool(args.get("include_running"))
    cutoff = (time.time() - older * 86400.0) if older is not None else None

    # Counts only — the preview never reads job/routine contents.
    jobs_by_agent, routines_by_agent = {}, {}
    try:
        for j in jobs_mod.JOBS.list().get("jobs") or []:
            touched = set(j.get("agents") or [])
            if j.get("coordinator"):
                touched.add(j.get("coordinator"))
            for aid in touched:
                jobs_by_agent[aid] = jobs_by_agent.get(aid, 0) + 1
    except Exception:  # noqa: BLE001 — a preview must survive a bad job store
        pass
    try:
        for r in routines_mod.REGISTRY.list().get("routines") or []:
            aid = r.get("agent")
            if aid:
                routines_by_agent[aid] = routines_by_agent.get(aid, 0) + 1
    except Exception:  # noqa: BLE001 — a preview must survive a bad routine store
        pass

    out = []
    for sid in ids:
        row = rows.get(sid)
        if not row:
            continue
        if is_system_session(sid) or row.get("system") or row.get("undeletable"):
            continue
        if row.get("running") and not include_running:
            continue
        msgs = int(row.get("messages") or 0)
        if max_messages is not None and msgs > max_messages:
            continue
        upd = row.get("updated") or 0
        if cutoff is not None and upd > cutoff:
            continue
        ag = agent_rows.get(sid) or {}
        aid = ag.get("id")
        out.append({
            "session": sid,
            "title": row.get("title") or "",
            "agent": aid,
            "agent_name": ag.get("name") if ag else None,
            "teams": list(ag.get("teams") or []),
            "messages": msgs,
            "age": row.get("age") or "",
            "updated": upd,
            "running": bool(row.get("running")),
            "reports": len(ag.get("reports") or []),
            "jobs": jobs_by_agent.get(aid, 0) if aid else 0,
            "routines": routines_by_agent.get(aid, 0) if aid else 0,
            "workspace": row.get("workspace") or ag.get("workspace"),
            "empty": msgs == 0,
        })
    # Empty/oldest first: the chats most likely to be useless surface at the top.
    out.sort(key=lambda r: (r["messages"], r["updated"] or 0))
    out = out[:limit]
    return {
        "ok": True,
        "scope": scope,
        "count": len(out),
        "sessions": out,
        "stdout": (
            "%d candidate(s) in scope %s — nothing deleted; pass the chosen ids to "
            "session.delete" % (len(out), scope)
        ),
    }


def _session_delete(args):
    """Delete one session, or a batch, through the ONE cascade.

    A batch returns a per-session result and never aborts on a single failure;
    a single call keeps the historical response shape (`ok`, `deleted`, `removed`).
    """
    from longrun.core import httpapi
    from longrun.memory import stores

    refs = []
    raw = str(args.get("session") or "").strip()
    if raw:
        refs.append(raw)
    many = args.get("sessions")
    if isinstance(many, (list, tuple)):
        refs.extend(str(x).strip() for x in many if str(x or "").strip())
    seen, ordered = set(), []
    for ref in refs:
        if ref not in seen:
            seen.add(ref)
            ordered.append(ref)
    if not ordered:
        return {"ok": False, "error": "session or sessions required"}
    ordered = ordered[:200]
    want_workspace = bool(args.get("workspace"))
    batch_sids = {sid for sid, _ag in (_resolve_session_strict(r) for r in ordered) if sid}

    def _delete_one(ref):
        sid, ag = _resolve_session_strict(ref)
        if not sid:
            return {"session": ref, "ok": False,
                    "error": "session not found: %s" % ref}
        workspace = ""
        try:
            sess = stores.load_session(sid) or {}
            workspace = str(sess.get("workspace") or (ag or {}).get("workspace") or "")
        except Exception:  # noqa: BLE001 — an unreadable field must not block the delete
            workspace = ""
        res = httpapi.delete_session(sid)
        item = {"session": sid, "ok": bool(res.get("ok")),
                "removed": res.get("removed") or []}
        if not item["ok"]:
            item["error"] = res.get("error") or "delete failed"
            return item
        if want_workspace and workspace:
            item["workspace"] = _workspace_removal(workspace, exclude_sids=batch_sids)
        return item

    if len(ordered) == 1:
        item = _delete_one(ordered[0])
        if item.get("ok"):
            out = {
                "ok": True,
                "deleted": item["session"],
                "removed": item.get("removed") or [],
                "stdout": "deleted session %s" % item["session"],
            }
            if item.get("workspace"):
                out["workspace"] = item["workspace"]
            return out
        return {"ok": False, "error": item.get("error"),
                "session": item.get("session")}

    results, deleted = [], 0
    for ref in ordered:
        item = _delete_one(ref)
        results.append(item)
        if item.get("ok"):
            deleted += 1
    return {
        "ok": True,
        "deleted": deleted,
        "count": len(ordered),
        "failed": len(ordered) - deleted,
        "results": results,
        "stdout": "deleted %d/%d session(s)%s" % (
            deleted, len(ordered),
            "" if deleted == len(ordered) else " — see results for the failures"),
    }


def _session_model_set(args):
    """Pin one session's model in both stores (the session and its agent record)."""
    from longrun.memory import stores

    ref = str(args.get("session") or "").strip()
    sid, ag = _resolve_session_strict(ref)
    if not sid:
        return {"ok": False, "error": "session not found: %s" % ref}
    if args.get("model") is None:
        return {"ok": False, "error": "model required ('' clears the pin)"}
    model = str(args.get("model") or "").strip()
    if model.lower() == "auto":
        model = pick_cheap_remote_model()
    got = stores.set_session_model(sid, model)
    return {
        "ok": True,
        "session": sid,
        "agent": (ag or {}).get("id"),
        "model": got,
        "stdout": "session %s model -> %s" % (sid, got or "(router default)"),
    }


def _team_create(args):
    from longrun.orchestrate import teams as teams_mod

    name = str(args.get("name") or "").strip()[:80]
    if not name:
        return {"ok": False, "error": "name required"}
    desc = str(args.get("description") or "").strip()[:400]
    sym, col = choose_team_symbol(
        name, desc,
        explicit_symbol=args.get("symbol"),
        explicit_color=args.get("color"),
    )
    existing = teams_mod.REGISTRY.get(name)
    if existing:
        res = teams_mod.REGISTRY.update(
            existing["id"], name=name, symbol=sym, color=col,
            description=desc if desc else existing.get("description"),
        )
    else:
        res = teams_mod.REGISTRY.create(name, symbol=sym, color=col, description=desc)
    if not res.get("ok"):
        return res
    team = res["team"]
    team_ws = _ensure_agent_workspace("team-" + name)

    provisioned = []
    members_arg = args.get("members") or []
    if isinstance(members_arg, list):
        for item in members_arg:
            if isinstance(item, dict) and item.get("name"):
                sub = dict(item)
                sub["team"] = team["id"]
                sub_res = _agent_create(sub)
                if sub_res.get("ok") and sub_res.get("agent"):
                    provisioned.append(sub_res["agent"]["id"])
            elif isinstance(item, str) and item.strip():
                _, ag = _resolve_agent_session(item.strip())
                if ag:
                    teams_mod.REGISTRY.add_member(team["id"], ag["id"])
                    provisioned.append(ag["id"])

    team = teams_mod.REGISTRY.get(team["id"]) or team
    return {
        "ok": True,
        "team": team,
        "workspace": team_ws,
        "provisioned_members": provisioned,
        "stdout": "team %s (%s %s) ready [color=%s, members=%d, workspace=%s]" % (
            team["id"], team.get("symbol"), team.get("name"),
            team.get("color"), len(team.get("members") or []), team_ws
        ),
    }


def _webui_inspect(args):
    section = str(args.get("section") or "all").strip().lower()
    sid = str(args.get("session") or "").strip()
    out = {"ok": True, "section": section}
    if section in ("agents", "all"):
        from longrun.agent import agents as agents_mod
        tree = agents_mod.REGISTRY.tree()
        # I-8: "write only the EMPTY ROLE.md" must be DECIDABLE, not guessed — the
        # automation snapshot carries each agent's prompt size (the same number the
        # Sessions list shows), so the scope rule can be checked instead of assumed.
        try:
            from longrun.orchestrate import roles as roles_mod
            for a in (tree.get("agents") or []):
                try:
                    a["prompt_chars"] = len(roles_mod.read(a.get("session")) or "")
                except Exception:  # noqa: BLE001 — one unreadable prompt, not all
                    a["prompt_chars"] = None
        except Exception:  # noqa: BLE001
            pass
        out["agents"] = tree
    if section in ("teams", "all"):
        from longrun.orchestrate import teams as teams_mod
        out["teams"] = teams_mod.REGISTRY.list()
    if section in ("models", "all"):
        from longrun.model import routing
        out["routing"] = routing.load_config()
        out["preferred_cheap_models"] = list(PREFERRED_CHEAP_MODELS)
    if section in ("subagents", "all"):
        from longrun.agent import subagent as sub_mod
        from longrun.plan import keepgoing as kg
        out["subagents"] = {
            "config": sub_mod.load_cfg(),
            "max_depth": int((kg.cfg() or {}).get("subagent_max_depth", 3)),
            "running": sub_mod.running_count(),
            "context": "isolated",
        }
    if section in ("providers", "all"):
        from longrun.model import providers as providers_mod
        out["providers"] = providers_mod.catalog()
        out["providers_default"] = providers_mod.default_ref()
    if section in ("settings", "all"):
        from longrun.core import settings as settings_mod
        out["settings"] = settings_mod.view()
    if section in ("rules", "all"):
        from longrun.memory import rules as rules_mod
        ws = None
        if sid:
            from longrun.memory import stores
            s = stores.load_session(sid)
            ws = (s or {}).get("workspace")
        out["rules"] = rules_mod.status(ws)
    if section in ("compaction", "all"):
        from longrun.model import compaction_config
        out["compaction"] = compaction_config.load()
    if section in ("tools", "all"):
        from longrun.tools import registry
        cfg = registry.load_config()
        out["approvals"] = cfg.get("approvals") or {}
        out["tools_count"] = len(registry.catalog())
        out["tool_policy"] = {
            str(t.get("name")): {"enabled": t.get("enabled"), "approval": t.get("approval"),
                                 "origin": t.get("origin")}
            for t in registry.catalog() if not t.get("group")
        }
    if section in ("skills", "all"):
        from longrun.memory import skills as skills_mod
        items = skills_mod.list_skills()
        out["skills"] = [{"name": (s or {}).get("name"), "source": (s or {}).get("source")}
                         for s in (items if isinstance(items, list) else items.get("skills", []))]
    if section in ("mcp", "all"):
        from longrun.interop import mcp_client as mcp_client_mod
        out["mcp_clients"] = mcp_client_mod.status()
    if section in ("knowledge", "all"):
        from longrun.memory import knowledge as kb
        out["knowledge"] = {"status": kb.status(), "notebooks": kb.list_notebooks()}
    if section in ("index", "all"):
        from longrun.core import api_v02
        out["index"] = api_v02.index_config_get()
    if section in ("keys", "all"):
        # Names only — architect never reads or writes secret VALUES.
        from longrun.model import keys as keys_mod
        ks = keys_mod.keys_status()
        out["keys"] = sorted([str(k.get("env")) for k in (ks.get("keys") or [])])
        out["keys_note"] = "secret values are operator-only and never exposed to architect"
    if section == "teamorg":
        # 74036951a4ad: the ONE compact, budgeted view of the org the automation reads
        # (teams + roster + the in-scope ROLE.md heads). It never needs a slice.
        out.update(_teamorg_snapshot(args.get("scope") or {}))
    out["stdout"] = "inspected WebUI substrate section=%s" % section
    return out


def _teamorg_snapshot(scope=None, budget=None):
    """74036951a4ad — the Teamorg automation's snapshot, BUILT to a budget.

    The model used to receive the first 6,000 characters of a 32,162-character
    `agents` dump: a truncated JSON, no teams, and no ROLE.md text to decide who
    should get a job. This builder returns a COMPLETE object instead:

      1. the teams (name + its ROLE.md head) and the agents IN SCOPE (the whole
         roster when no explicit scope was sent) as
         {id, name, role, model, manager, teams, prompt_chars};
      2. the room that is left funds the ROLE.md heads (`prompts[id]`, at most
         AUTOMATE_PROMPT_HEAD_CHARS each) and `prompt_head_chars` states how much
         each one actually carries (0 = none fit — the org is too big for one);
      3. a fallback chain (team text, then team list, then a one-line-per-agent
         roster) keeps the JSON whole on a pathological org.

    The result serializes within `budget`, so nothing is ever cut mid-structure.
    """
    from longrun.agent import agents as agents_mod
    from longrun.orchestrate import roles as roles_mod
    from longrun.orchestrate import teams as teams_mod

    budget = int(budget or AUTOMATE_SNAPSHOT_MAX_CHARS)
    scope = scope if isinstance(scope, dict) else {}
    wanted = {str(x) for x in (scope.get("scope_agents") or []) if x}

    teams = []
    try:
        # `list()` returns a WRAPPER: {"teams": [...], "seq": n, "count": n}.
        for t in ((teams_mod.REGISTRY.list() or {}).get("teams") or []):
            teams.append({"id": t.get("id"), "name": t.get("name"),
                          "role_md": str(t.get("description") or "")[:TEAM_ROLE_HEAD_CHARS]})
    except Exception:  # noqa: BLE001 — an unreadable team list must not kill the run
        teams = []

    rows = []   # (row, session, prompt text) — ONE read per in-scope agent
    total = 0
    try:
        tree = agents_mod.REGISTRY.tree() or {}
    except Exception:  # noqa: BLE001
        tree = {}
    for a in (tree.get("agents") or []):
        total += 1
        if wanted and a.get("id") not in wanted:
            continue
        sid = a.get("session")
        try:
            text = (roles_mod.read(sid) or "") if sid else ""
        except Exception:  # noqa: BLE001 — one unreadable prompt, not all
            text = ""
        rows.append(({"id": a.get("id"), "name": a.get("name"), "role": a.get("role"),
                      "model": a.get("model"), "manager": a.get("manager"),
                      "teams": a.get("teams") or [],
                      # I-8: "write only the EMPTY ROLE.md" stays DECIDABLE.
                      "prompt_chars": len(text)}, sid, text))

    # 2026-12-16: the writer of a ROLE.md picks the skill GROUPS it needs from
    # the installed library (`skills/<category>/<name>/`). Without this list the
    # "suggested skills" line could only be guessed. One row per category.
    skill_groups = []
    try:
        from longrun.memory import skills as skills_mod
        skill_groups = skills_mod.skill_groups()
    except Exception:  # noqa: BLE001 — a context list must never kill the run
        skill_groups = []

    def _pack(agent_rows, heads):
        p = {"section": "teamorg",
             "scope": {"team_scope": scope.get("team_scope") or "ALL",
                       "only_empty": bool(scope.get("only_empty")),
                       "agents_in_scope": len(rows)},
             "teams": teams,
             "agents": agent_rows}
        if heads:
            p["prompts"] = heads
        if skill_groups:
            p["skill_groups"] = skill_groups
        return p

    def _size(p):
        return len(json.dumps(p, ensure_ascii=False, default=str))

    packed = _pack([r for r, _sid, _t in rows], None)
    if wanted:
        packed["agents_total"] = total
    room = budget - _size(packed) - 300     # 300 = the `prompts` key and its framing
    cap = 0
    if rows and room > 800:
        cap = max(0, min(AUTOMATE_PROMPT_HEAD_CHARS, room // len(rows)))
    heads = {}
    if cap >= 80:
        for r, sid, text in rows:
            if text:
                heads[r.get("id") or sid or ""] = text[:cap]
    packed = _pack(packed["agents"], heads)
    if wanted:
        packed["agents_total"] = total
    packed["prompt_head_chars"] = cap if heads else 0
    if not heads and rows:
        packed["prompts_note"] = ("ROLE.md heads omitted: the %d agents in scope do not "
                                  "fit the %d-character snapshot budget"
                                  % (len(rows), budget))

    # Fallback chain — the structure the model reads is never cut in the middle.
    if _size(packed) > budget:
        # The suggestions are ADVISORY: drop them before anything the run needs to
        # decide (the scope, the agents, the ROLE.md heads).
        packed.pop("skill_groups", None)
    if _size(packed) > budget:
        for t in (packed.get("teams") or []):
            t.pop("role_md", None)
    if _size(packed) > budget:
        packed["teams"] = [{"id": t.get("id"), "name": t.get("name")}
                           for t in (packed.get("teams") or [])]
    if _size(packed) > budget:
        packed["agents"] = [
            " · ".join(x for x in (
                str(r.get("id") or ""), str(r.get("name") or ""), str(r.get("role") or ""),
                ",".join(r.get("teams") or []), ("↳" + str(r.get("manager"))) if r.get("manager") else "",
                ("role %dch" % int(r.get("prompt_chars") or 0))) if x)
            for r in packed["agents"]]
        packed["agents_compact"] = True
    return packed


def _contains_forbidden_safety_key(obj, prefix=""):
    """Return the forbidden key name if `obj` attempts to touch any safety-only setting."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k).strip()
            path = ("%s.%s" % (prefix, ks)) if prefix else ks
            if ks in FORBIDDEN_SAFETY_KEYS or path in FORBIDDEN_SAFETY_KEYS:
                return path
            hit = _contains_forbidden_safety_key(v, path)
            if hit:
                return hit
    return None


def _contains_forbidden_safety_text(text):
    """Return the forbidden key name if a raw text body (config/rules content) names one.

    Raw file writes bypass the key-path guard, so any string payload that will be
    persisted must also be scanned for the safety-only key names.
    """
    body = str(text or "")
    if not body:
        return None
    for key in ("allow_nucleous_write", "allow_matrix_promote"):
        if key in body:
            return key
    return None


def _webui_configure(args):
    from longrun.core.events import publish

    hit = _contains_forbidden_safety_key(args)
    if hit:
        return {
            "ok": False,
            "error": (
                "SAFETY_GUARD: architect is forbidden from modifying %r "
                "(Nucleous write and Matrix promotion checkboxes may only be "
                "changed manually by the human operator)." % hit
            ),
        }

    target = str(args.get("target") or "").strip().lower()
    values = args.get("values") if isinstance(args.get("values"), dict) else {}

    if target == "config":
        # Raw config/*.yaml write takes a free-form text body, so the KEY-PATH scan
        # above cannot see it — scan the text itself before it is persisted.
        hit_text = _contains_forbidden_safety_text(
            "%s %s" % (args.get("file") or args.get("name") or "", args.get("text") or args.get("content") or "")
        )
        if hit_text:
            return {
                "ok": False,
                "error": (
                    "SAFETY_GUARD: architect is forbidden from naming %r in a persisted "
                    "config payload (operator-only safety switch)." % hit_text
                ),
            }

    if target == "settings":
        from longrun.core import settings as settings_mod
        fname = str(args.get("file") or "").strip()
        if not fname:
            return {"ok": False, "error": "file required for target='settings'"}
        res = settings_mod.update({"file": fname, "values": values})
        if res.get("ok"):
            publish("settings.changed", file=fname, by="architect")
            res["stdout"] = "updated settings %s (%s)" % (fname, ", ".join(sorted(values)))
        return res

    if target == "rules":
        from longrun.memory import rules as rules_mod
        scope = str(args.get("scope") or "project").strip().lower()
        content = args.get("content")
        if content is None:
            return {"ok": False, "error": "content required for target='rules'"}
        res = rules_mod.save(scope, str(content))
        if res.get("ok"):
            publish("rules.update", scope=scope, chars=res.get("chars", 0), by="architect")
            res["stdout"] = "updated %s rules (%d chars)" % (scope, res.get("chars", 0))
        return res

    if target == "compaction":
        from longrun.model import compaction_config
        patch, top = {}, {}
        for k, v in values.items():
            if str(k).startswith("summarizer."):
                patch.setdefault("summarizer", {})[str(k).split(".", 1)[1]] = v
            elif k == "summarizer" and isinstance(v, dict):
                patch.setdefault("summarizer", {}).update(v)
            elif k not in ("trigger_pct", "target_pct", "keep_recent"):
                # every other top-level key (today `overflow_note`) rides
                # along — a form field with no ride-along is a silent drop.
                top[k] = v
        saved = compaction_config.save(
            trigger_pct=values.get("trigger_pct"),
            target_pct=values.get("target_pct"),
            keep_recent=values.get("keep_recent"),
            patch=patch or None,
            top_patch=top or None,
        )
        publish("settings.changed", file="compaction.yaml", by="architect")
        return {
            "ok": True,
            "compaction": saved,
            "stdout": "updated compaction policy",
        }

    if target == "routing":
        from longrun.model import routing
        cfg = routing.load_config()
        roles = cfg.setdefault("roles", {})
        for k, v in values.items():
            if k.startswith("roles."):
                parts = k.split(".")
                if len(parts) == 3:
                    roles.setdefault(parts[1], {})[parts[2]] = v
            elif isinstance(v, dict):
                roles.setdefault(k, {}).update(v)
        routing.save_config(cfg)
        publish("settings.changed", file="routing.yaml", by="architect")
        return {
            "ok": True,
            "routing": cfg,
            "stdout": "updated model routing configuration",
        }

    if target == "team_policy":
        from longrun.orchestrate import teams as teams_mod
        team_ref = str(args.get("team") or "ALL").strip()
        if team_ref.upper() == "ALL":
            tms = [t["id"] for t in teams_mod.REGISTRY.list().get("teams", [])]
        else:
            tms = [team_ref]
        results = [teams_mod.REGISTRY.assign_models(tid) for tid in tms]
        return {
            "ok": True,
            "results": results,
            "stdout": "applied cheap remote model policy across %d team(s)" % len(results),
        }

    if target == "config":
        # JAG-488: validated + atomic write of any config/*.yaml, then hot reload.
        from longrun.core import configfiles
        from longrun.tools import matrix_guard
        name = args.get("file") or args.get("name")
        text = args.get("text") if args.get("text") is not None else args.get("content")
        try:
            with matrix_guard.NUCLEOUS_EXEC_LOCK:
                res = configfiles.write_file(name, text)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if res.get("ok"):
            publish("config.saved", name=name, ok=True, by="architect")
            res["stdout"] = "wrote config file %s" % name
        return res

    if target == "subagents":
        # Reuses the exact writers behind POST /api/subagents so the Subagents
        # panel can never drift from the WebUI.
        from longrun.agent import subagent as sub_mod
        from longrun.model import routing
        cfg = dict(sub_mod.load_cfg())
        if "max_parallel" in values:
            try:
                cfg["max_parallel"] = max(0, int(values["max_parallel"]))
            except (TypeError, ValueError):
                return {"ok": False, "error": "max_parallel must be an integer"}
        if isinstance(values.get("roles"), dict):
            # I-1: merge, never flatten — a role may carry `tools`, which this
            # panel does not edit and must not delete.
            cfg["roles"] = sub_mod.merge_roles(cfg.get("roles") or {}, values["roles"])
        upd = {}
        if "model" in values:
            upd["model"] = str(values.get("model") or "")
        if "fallbacks" in values:
            upd["fallbacks"] = [str(x) for x in (values.get("fallbacks") or [])]
        if upd:
            routing.update({"roles": {"subagent": upd}})
        if "max_depth" in values:
            from longrun.core import api_v02
            res = api_v02.update_policy({"runtime": {"subagent_max_depth": values["max_depth"]}})
            if not res.get("ok", True):
                return res
        sub_mod.save_cfg(cfg)
        publish("settings.changed", file="subagents.yaml", by="architect")
        return {
            "ok": True,
            "subagents": sub_mod.load_cfg(),
            "model": routing.role_model("subagent"),
            "stdout": "updated subagents policy (%s)" % ", ".join(sorted(values)),
        }

    if target == "tools":
        from longrun.core import api_v02
        body = dict(values)
        # The dual-permission gate on the exclusive namespaces is operator-only: the
        # agent may flip policy for ANY other tool, but never for its own tools.
        targets = [str(k) for k in body]
        targets += [str(body.get("tool") or ""), str(body.get("name") or "")]
        targets += [str(x) for x in (body.get("tools") or []) if isinstance(body.get("tools"), list)]
        self_hit = next((t for t in targets if is_exclusive_name(t)), None)
        if self_hit:
            return {
                "ok": False,
                "error": (
                    "SAFETY_GUARD: architect may not change its own tool policy "
                    "(%r) — the dual-permission gate is operator-only." % self_hit
                ),
            }
        res = api_v02.update_policy(body)
        if res.get("ok"):
            publish("tools.policy", by="architect")
            # The writer answers with the FULL catalog (one schema per tool); that is
            # noise in an agent observation, so report counts + what changed instead.
            tools = res.pop("tools", None)
            if isinstance(tools, list):
                res["tools_count"] = len(tools)
            res["stdout"] = "updated tool policy (%s)" % ", ".join(sorted(body))
        return res

    if target == "index":
        from longrun.memory import indexcfg as indexcfg_mod
        res = indexcfg_mod.save_config(values)
        if "ok" not in res:
            res = {"ok": True, "config": res}
        if res.get("ok"):
            publish("settings.changed", file="index.yaml", by="architect")
            res["stdout"] = "updated index config (%s)" % ", ".join(sorted(values))
        return res

    return {"ok": False, "error": "unknown configure target %r" % target}


def _webui_providers(args, op):
    """JAG-537: the provider/model roster, one typed tool per operation.

    `op` is fixed by the tool NAME (see `_SUBTOOL_MAP`), never chosen by the model,
    so `provider.remove` can only ever remove.
    """
    from longrun.core import api_v02
    from longrun.core.events import publish

    pid = str(args.get("id") or args.get("provider") or "").strip()
    if op == "reload":
        api_v02.provider_reload()
        publish("providers.update", action="reload", by="architect")
        return {"ok": True, "stdout": "providers reloaded"}
    if not pid:
        return {"ok": False, "error": "id required"}
    if op == "test":
        from longrun.model import providers as prov
        model = str(args.get("model") or "").strip()
        # f14e4a036039: `ref` is only built when a model is named, but the stdout line
        # below formats it inside a ternary. Initialise it so a future reorder of
        # that ternary cannot raise NameError (codeql py/uninitialized-local-variable).
        ref = ""
        try:
            default_timeout = 25.0 if model else 10.0
            timeout = float(args.get("timeout") or default_timeout)
        except (TypeError, ValueError):
            timeout = default_timeout
        if model:
            ref = model if ":" in model else ("%s:%s" % (pid, model))
            res = prov.probe_model(ref, timeout=max(1.0, min(timeout, 120.0)))
        else:
            res = prov.probe(pid, timeout=max(1.0, min(timeout, 120.0)))
        res.setdefault("ok", False)
        if res.get("ok"):
            res["stdout"] = ("model %s answered in %sms" % (ref, res.get("latency_ms"))
                             if model else "provider %s reachable (%s models)"
                             % (pid, res.get("models")))
        return res
    if op == "upsert":
        body = dict(args.get("values") or {})
        body.setdefault("id", pid)
        res = api_v02.provider_upsert(body)
    elif op == "remove":
        res = api_v02.provider_remove(pid)
    elif op == "add_model":
        res = api_v02.provider_add_model({
            "provider": args.get("provider") or pid, "model": args.get("model")})
    elif op == "remove_model":
        res = api_v02.provider_remove_model(args.get("provider") or pid, args.get("model"))
    else:  # default
        res = api_v02.provider_set_default({"ref": args.get("ref")})
    res.setdefault("ok", "error" not in res)
    if res.get("ok"):
        res["stdout"] = "providers %s applied" % op
    return res


def _webui_skills_remove(args):
    from longrun.core.events import publish
    from longrun.memory import skills as skills_mod

    nm = str(args.get("name") or "").strip()
    if not nm:
        return {"ok": False, "error": "name required"}
    res = skills_mod.remove(nm)
    res.setdefault("ok", False)
    if res.get("ok"):
        publish("skills.remove", name=nm, ok=True, by="architect")
        res["stdout"] = "removed skill %s" % nm
    return res


def _webui_mcp(args, op):
    from longrun.core.events import publish
    from longrun.interop import mcp_client as mcp_client_mod

    nm = str(args.get("name") or "").strip()
    if op == "reload":
        mcp_client_mod.reload()
        publish("mcp.clients", action="reload", ok=True, by="architect")
        return {"ok": True, "stdout": "reloaded MCP clients"}
    if not nm:
        return {"ok": False, "error": "name required"}
    if op == "remove":
        res = mcp_client_mod.remove_client(nm)
    elif op == "test":
        res = mcp_client_mod.test_client({"name": nm})
    else:  # upsert
        values = args.get("values") if isinstance(args.get("values"), dict) else {}
        res = mcp_client_mod.upsert_client(nm, dict(values))
    res.setdefault("ok", False)
    publish("mcp.clients", action=op, name=nm, ok=bool(res.get("ok")))
    if res.get("ok"):
        res["stdout"] = "MCP client %s %s" % (nm, op)
    return res


def _webui_knowledge(args, op):
    from longrun.core import api_v02
    from longrun.core.events import publish

    if op == "notebook.list":
        from longrun.memory import knowledge as kb
        res = {"ok": True, "notebooks": kb.list_notebooks(),
               "stdout": "knowledge notebook.list applied"}
    elif op == "notebook.create":
        res = api_v02.knowledge_notebook_action({"action": "create", "name": args.get("name")})
    elif op == "notebook.rename":
        res = api_v02.knowledge_notebook_action({
            "action": "rename", "id": args.get("id"), "name": args.get("name")})
    elif op == "notebook.delete":
        res = api_v02.knowledge_notebook_action({"action": "delete", "id": args.get("id")})
    elif op == "source.add":
        res = api_v02.knowledge_source_action({
            "notebook": args.get("notebook"), "title": args.get("title"),
            "text": args.get("content"), "ref": args.get("ref")})
    elif op == "source.remove":
        res = api_v02.knowledge_source_action({"remove": args.get("source")})
    else:  # reembed
        from longrun.memory import knowledge as kb
        res = kb.reembed()
    res.setdefault("ok", "error" not in res)
    publish("knowledge.docs", action=op, ok=bool(res.get("ok")), by="architect")
    if res.get("ok"):
        res["stdout"] = "knowledge %s applied" % op
    return res


_SUBTOOL_MAP = {
    "agent.create": _agent_create,
    "agent.update": _agent_update,
    "agent.get": _agent_get,
    "agent.list": _agent_list,
    "agent.delete": _agent_delete,
    "agent.prompt_set": _agent_prompt_set,
    "agent.prompt_get": _agent_prompt_get,
    "agent.prompt_clear": _agent_prompt_clear,
    "team.create": _team_create,
    "team.update": _team_update,
    "team.get": _team_get,
    "team.list": _team_list,
    "team.delete": _team_delete,
    "team.member_add": _team_member_add,
    "team.member_remove": _team_member_remove,
    "team.models_set": _team_models_set,
    "job.create": _job_create,
    "job.update": _job_update,
    "job.comment": _job_comment,
    "job.dispatch": _job_dispatch,
    "job.wake": _job_wake,
    "job.get": _job_get,
    "job.wait": _job_wait,
    "delegate.status": _delegate_status,
    "job.list": _job_list,
    "job.delete": _job_delete,
    "routine.create": _routine_create,
    "routine.update": _routine_update,
    "routine.get": _routine_get,
    "routine.list": _routine_list,
    "routine.delete": _routine_delete,
    "session.create": _session_create,
    "session.rename": _session_rename,
    "session.delete_preview": _session_delete_preview,
    "session.delete": _session_delete,
    "session.model_set": _session_model_set,
    "webui.inspect": _webui_inspect,
    "webui.configure": _webui_configure,
    # Typed object tools: the operation is bound HERE, by name, so the model can only
    # pick the verb it asked for (no `op` string to get wrong).
    "provider.upsert": lambda a: _webui_providers(a, "upsert"),
    "provider.remove": lambda a: _webui_providers(a, "remove"),
    "provider.add_model": lambda a: _webui_providers(a, "add_model"),
    "provider.remove_model": lambda a: _webui_providers(a, "remove_model"),
    "provider.set_default": lambda a: _webui_providers(a, "default"),
    "provider.reload": lambda a: _webui_providers(a, "reload"),
    "provider.test": lambda a: _webui_providers(a, "test"),
    "skill.remove": _webui_skills_remove,
    "mcp.upsert": lambda a: _webui_mcp(a, "upsert"),
    "mcp.remove": lambda a: _webui_mcp(a, "remove"),
    "mcp.test": lambda a: _webui_mcp(a, "test"),
    "mcp.reload": lambda a: _webui_mcp(a, "reload"),
    "kb.list_notebooks": lambda a: _webui_knowledge(a, "notebook.list"),
    "kb.notebook_rename": lambda a: _webui_knowledge(a, "notebook.rename"),
    "kb.notebook_delete": lambda a: _webui_knowledge(a, "notebook.delete"),
    "kb.source_remove": lambda a: _webui_knowledge(a, "source.remove"),
    "kb.reembed": lambda a: _webui_knowledge(a, "reembed"),
}


def execute(tool, args, run_id=None):
    """Execute ONE gated `namespace.tool` after its own gate.

    Two classes, one dispatcher: an EXCLUSIVE tool needs the dual permission
    (enabled + privileged session); a DELEGATION tool (`job.*`, 7597c6d8188c) needs the
    caller to be a coordinator, and its handlers then restrict the work to that
    coordinator's org subtree.
    """
    args = dict(args or {})
    # `action` is RESERVED: no schema carries it, and the dispatcher already
    # resolved the verb from the tool NAME (`team.member_add`), never from args.
    args.pop("action", None)
    tool = str(tool or "").strip()
    _origin = (TOOL_SCHEMAS.get(tool) or {}).get("_origin")
    if _origin is None:
        # A promoted tool (`agentcall.*`, `graph.*`) lives in its own module,
        # not in this map — but the REGISTRY knows its schema-owned `_origin`.
        # Without this fallback every promoted delegation tool fell through to
        # the dual-permission gate: a top leader passed by its default grant
        # while a mid-level coordinator (reports of its own) was refused 126
        # (measured live 2026-12-12: M-mid denied `agentcall.launch`).
        try:
            from longrun.tools import registry as _reg
            _origin = ((_reg.tool_spec(tool) or {}).get("schema") or {}).get("_origin")
        except Exception:  # noqa: BLE001 — an unreadable catalog denies, never widens
            _origin = None
    if _origin == "delegation":
        ok, reason = check_delegation(tool, run_id=run_id,
                                      peer=bool(args.get("_peer_call")))
    else:
        ok, reason = check_dual_permission(tool, run_id=run_id)
    if not ok:
        return {
            "ok": False,
            "tool": tool,
            "exit_code": 126,
            "permission_denied": True,
            "error": reason,
        }
    fn = _SUBTOOL_MAP.get(tool)
    if fn is None:
        return {
            "ok": False,
            "tool": tool,
            "exit_code": 127,
            "error": "unknown exclusive tool %r — available: %s"
                     % (tool, ", ".join(sorted(_SUBTOOL_MAP))),
        }
    if _origin == "delegation":
        return fn(args, caller=run_id)
    return fn(args)


# ---------------------------------------------- stateless automation runner ---

# The per-surface prompt data now lives in ONE place: the registry in
# `longrun.gen.surfaces` (context gatherer + model role + prompt, per surface). These
# three names are kept because their callers and their tests read them, but they are
# DERIVED from that registry — there is no second copy of the prompt text here.
# K-1, 2026-11-02: the dicts used to sit in this module, mixing prompt data with the
# VEO loop and giving the frontend a chance to drift from the server's allowlist.
from longrun.gen.surfaces import (  # noqa: E402
    AUTOMATE_INSPECT_SECTIONS, AUTOMATE_ALLOWED_SECTIONS, SECTION_PROMPTS,
)


def automate(section, instruction, context=None, session=None, model=None, max_steps=6):
    """Run a stateless `architect` automation turn for a WebUI section.

    1. Resets the permanent `architect` session before starting (stateless);
    2. Checks that `architect` tools are enabled in the global registry;
    3. Builds a section-specific goal + live substrate snapshot;
    4. Runs `agent_run_v2` under `ARCHITECT_SESSION_ID` with the resolved
       cheap remote (or `@chat`) model;
    5. Resets the `architect` session transcript afterwards so no residual
       memory leaks into future runs.
    """
    from longrun.core import api_v02
    from longrun.core.events import publish

    section = str(section or "teamorg").strip().lower()
    instruction = str(instruction or "").strip()
    if section not in AUTOMATE_ALLOWED_SECTIONS:
        return {
            "ok": False, "disabled": True,
            "error": ("automation is disabled for section %r: only text surfaces "
                      "(rules) and Teamorg prompts may be automated; runtime config "
                      "stays manual" % section),
            "allowed_sections": list(AUTOMATE_ALLOWED_SECTIONS),
        }
    if not instruction:
        return {"ok": False, "error": "instruction required"}

    # Verify global tool enablement before launching
    probe_tool = ("team.create"
                  if section in ("teamorg", "agents", "teams", "orbit")
                  else "webui.configure")
    ok_perm, reason = check_dual_permission(probe_tool, run_id=ARCHITECT_SESSION_ID)
    if not ok_perm:
        return {"ok": False, "error": reason, "permission_denied": True}

    reset_stateless_session()
    resolved_model = resolve_automation_model(active_session_id=session, explicit_model=model)
    sec_prompt = SECTION_PROMPTS.get(section, SECTION_PROMPTS["settings"])
    # 74036951a4ad: the Teamorg snapshot is BUILT to the budget (teams + the in-scope ROLE.md
    # heads), so its JSON arrives WHOLE; the slice below is the belt for the other
    # sections, which keep their historical cap.
    inspect_section = AUTOMATE_INSPECT_SECTIONS.get(section, "all")
    snap = _webui_inspect({"section": inspect_section,
                           "session": session,
                           "scope": context if inspect_section == "teamorg" else None})
    snap_json = json.dumps({k: v for k, v in snap.items() if k not in ("ok", "stdout")},
                           ensure_ascii=False, default=str)[:AUTOMATE_SNAPSHOT_MAX_CHARS]
    # `ctx_json` is embedded in the model's instruction below, so it must stay VALID
    # JSON: a raw slice would hand the model a broken object (arXiv:2610.36114).
    from longrun.memory.stores import bounded_json
    ctx_json = bounded_json(context or {}, 2000)

    full_goal = (
        "[ARCHITECT STATELESS AUTOMATION — SECTION: %s]\n"
        "%s\n\n"
        "Current section context from UI: %s\n"
        "Current substrate state: %s\n\n"
        "Operator instruction: %s\n"
        "Execute the required exclusive (`namespace.tool`) calls now, then conclude with `final`."
        % (section, sec_prompt, ctx_json, snap_json, instruction)
    )

    publish("architect.start", section=section, model=resolved_model,
            session=ARCHITECT_SESSION_ID)
    st = None
    run_res = {}
    try:
        st = api_v02.new_run(full_goal, resolved_model, max(1, min(int(max_steps or 6), 12)))
        st.id = "%s_%s" % (ARCHITECT_SESSION_ID, st.id)
        with api_v02.RUNS_LOCK:
            api_v02.RUNS[st.id] = st
        run_res = api_v02.agent_run_v2(
            full_goal,
            max_steps=max(1, min(int(max_steps or 6), 12)),
            model=resolved_model,
            run_id=st.id,
            session=ARCHITECT_SESSION_ID,
        )
    finally:
        # The ledger is written BEFORE the reset: the stateless wipe is exactly
        # what erases this run from the session, the graph and the chat, so this
        # file is the only surface that can say what the run wrote.
        try:
            automation_log.record(
                section=section,
                run_id=(st.id if st else ""),
                model=resolved_model,
                ok=(run_res.get("status") == "done"),
                summary=run_res.get("summary") or "",
                trace=run_res.get("trace") or [],
            )
        except Exception:  # noqa: BLE001 — a broken ledger must not fail the run
            pass
        reset_stateless_session()
        publish("architect.done", section=section, model=resolved_model,
                session=ARCHITECT_SESSION_ID)

    writes = automation_log.writes_from_trace(run_res.get("trace") or [])
    return {
        "ok": run_res.get("status") == "done",
        "section": section,
        "session": ARCHITECT_SESSION_ID,
        "stateless": True,
        "model": resolved_model,
        # `result` is the run's summary text. It was read from a key this response
        # never had ("result"/"steps" instead of "_result"'s "summary"/"trace"),
        # so the WebUI reported every automation as a bare "done" (2026-10-26).
        "result": run_res.get("summary") or "",
        "summary": run_res.get("summary") or "",
        "writes": writes,
        "run_id": run_res.get("run_id") or (st.id if st else ""),
    }
