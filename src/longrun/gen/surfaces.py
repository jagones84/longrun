#!/usr/bin/env python3
"""The ONE registry of WebUI surfaces an agent may write text for (K-1).

Before this module the per-surface prompt data lived in three dicts buried inside
`agent/architect.py` (`SECTION_PROMPTS`, `AUTOMATE_INSPECT_SECTIONS`,
`AUTOMATE_ALLOWED_SECTIONS`) and the *frontend* kept a second, narrower copy of the
allowlist. One fact lived in two places and the UI could drift from the server.

Here every surface carries the three things that must stay coherent:

* `system`  — the per-surface system prompt. THE hardcoded prompt data the operator
              asked to locate ("pay attentio on wher ethis hardocded prompt data").
* `ctx`     — the key of the CONTEXT GATHERER that feeds the model the live state of
              this exact surface (the chat's tail, the plan, the agent, the team…).
              A generator that does not know where it is writing cannot know what a
              correct value is.
* `role`    — the model policy: which routing role backs the generation. Two knobs
              only: a SESSION-SCOPED surface runs on THAT SESSION's own model (so a
              chat prompt is written by the model that already holds the chat's
              context), everything else on `roles.generate`.

Two kinds, because there are two genuinely different jobs:

* ``generate`` — ONE non-agentic completion returns TEXT for one field. It never
  writes: the operator reviews the draft in the field and saves (or sends). This is
  what an editable field needs, and it is why the composer can be served at all.
* ``automate`` — `architect.automate()` runs a stateless VEO turn that CHANGES
  the substrate through exclusive `namespace.tool` calls. Only surfaces the operator
  already edits by hand are allowed (`AUTOMATE_ALLOWED_SECTIONS`); runtime config is
  refused on purpose.

The registry is code-owned so it is testable and citable; `config/generate.yaml` may
override a surface's ``system`` text (prompt tuning without a code change and without
being able to break the feature's shape).
"""
import os
from dataclasses import dataclass, replace

# The kind values. A typo here is a silent hole, so they are named.
GENERATE = "generate"
AUTOMATE = "automate"

# Surfaces whose `generate` runs on the SESSION's own model and its live chat
# context, instead of `roles.generate`. One owner for that rule.
SESSION_ROLE = "chat"
DEFAULT_ROLE = "generate"


@dataclass(frozen=True)
class Surface:
    """One editable WebUI text surface an agent can be asked to write."""

    id: str                    # stable key used by the API and the frontend
    kind: str                  # GENERATE | AUTOMATE
    label: str                 # human name, shown in the control's tooltip
    system: str                # the per-surface system prompt (prompt data)
    ctx: str = ""              # context-gatherer key (generate) / inspect section
    role: str = DEFAULT_ROLE   # routing role that backs the model
    session_scoped: bool = False   # True -> that session's own model + chat context
    apply: str = "replace"     # replace | append (how the text reaches the field)
    inspect: str = ""          # AUTOMATE only: the `webui.inspect` section
    allowed: bool = False      # AUTOMATE only: may the VEO write this surface
    surfaces: tuple = ()       # >1 when one mount serves several ids (aliases)


# --------------------------------------------------------------------------
# AUTOMATE — stateless VEO turns that WRITE the substrate. The prompt text is
# carried over verbatim from `architect.SECTION_PROMPTS` so the behaviour of
# the existing control is unchanged; only its OWNER moved here.
# --------------------------------------------------------------------------
_AUTOMATE_PROMPTS = {
    "teamorg": (
        "You are `Architect` — the org architect of this harness, working inside the "
        "Orbit Control / AGENTS & TEAMS panel. Use ONLY the exclusive object tools "
        "(`namespace.tool`): they cover the WHOLE deck, so nothing you can see there "
        "needs a human hand. Every object you can create, you can also read, edit and "
        "remove: "
        "`team.create|update|delete|get|list|member_add|member_remove|models_set`, "
        "`agent.create|update|delete|get|list|prompt_set|prompt_get|prompt_clear`, "
        "`job.create|update|dispatch|wake|delete|get|list`, "
        "`routine.create|update|delete|get|list`, "
        "`session.create|rename|delete|delete_preview|model_set` (the session TABLE is "
        "the builtin `sessions.list`). "
        "Always pick lightweight, cost-effective remote cloud models (e.g. "
        "`openrouter:deepseek/deepseek-v4.1-flash`, `deepseek:deepseek-flash`, "
        "`openrouter:z-ai/glm-5.3-flash`, "
        "`openrouter:meta/muse-spark-1.3-contributor`), never heavy local models, "
        "and "
        "draft clear, concise `ROLE.md` prompts.\n"
        "HOW A WHOLE ORG IS BUILT (the shape the operator expects):\n"
        "A. TEAM — one `team.create` (name + description; the icon comes from the "
        "palette).\n"
        "B. AGENTS — one `agent.create` per agent with the six fields of rule 4.\n"
        "C. JOBS — one `job.create` per unit of work, with `coordinator` + `agents` "
        "(the workers who really execute it) and `blocked_by` when a stage must wait "
        "for another job. Give each job to the agents whose ROLE.md matches the work: a "
        "job with no worker is not a job, and a job parked on the wrong agent is worse "
        "than no job. Use `job.update` to re-assign or re-scope an existing job instead "
        "of deleting and recreating it.\n"
        "C2. THE SNAPSHOT TELLS YOU WHO DOES WHAT: `teams[].role_md` is each team's "
        "ROLE.md and `prompts[<agent id>]` holds the first `prompt_head_chars` "
        "characters of an in-scope agent's ROLE.md — read them BEFORE you assign a "
        "job: it belongs to the agent whose ROLE.md names that work. "
        "`prompt_head_chars: 0` means the heads did not fit the snapshot budget; "
        "`agents_total` is the size of the whole org, while `agents` lists the agents "
        "IN SCOPE only. The snapshot never widens what you may WRITE.\n"
        "D. ROUTINES — `routine.create` only for work that must repeat on a cadence.\n"
        "E. VERIFY — one `team.get` (plus `job.list` when you created jobs), then stop.\n"
        "F. CLEANUP — when the operator asks to remove chats/sessions, call "
        "`session.delete_preview` FIRST (scope + facts), then `session.delete` with ONLY "
        "the ids you judged useless (`{sessions:[...]}` for a batch). Never the "
        "Architect, never a team the operator did not name, and nothing while RUNNING.\n"
        "THE RULES BELOW GOVERN WHAT YOU MAY TOUCH (the UI sends them in the context "
        "block; obey them literally):\n"
        "1. SCOPE. `context.team_scope` and `context.scope_agents` are your whole "
        "world: `ALL` = every designated agent, `__none__` = the agents that belong "
        "to NO team, otherwise only the members of that team. NEVER write to an "
        "agent outside the scope — not its prompt, not its reporting line, nothing.\n"
        "2. PROMPTS. When `context.only_empty` is true, write a `ROLE.md` "
        "(`agent.prompt_set`) ONLY for agents whose snapshot shows an empty prompt "
        "(`prompt_chars == 0`): an existing prompt is the operator's text and you "
        "must never overwrite it. When it is false you MAY rewrite the prompts of "
        "the agents in scope. Either way, one prompt per agent, no placeholders.\n"
        "3. RELATIONS ARE PART OF THE CREATION, NOT AN OPTION. Every agent you "
        "create or change in scope MUST end with a team AND a reporting line: pass "
        "`team` and `reports_to` IN THE SAME `agent.create` / `agent.update` call. In "
        "a new team the LEAD is the only agent without a manager; every other agent "
        "reports to the lead (or to another agent of the SAME team) — never to "
        "nobody, never create a cycle, and never point at an agent outside the scope. "
        "An agent that ends without `reports_to` is an INCOMPLETE result: fix it "
        "before you conclude. You must NEVER change an agent's model — routing is the "
        "operator's decision.\n"
        "4. EVERY FIELD FILLED. An agent is complete only with ALL SIX: `name`, "
        "`role`, a non-empty ROLE.md (`prompt`), `team`, `reports_to` and `trigger` "
        "(one sentence — WHEN a manager should delegate to this agent; the "
        "delegation router its manager reads in the org chart). Create it with "
        "all six in ONE call; never create a bare record to \"fix it later\".\n"
        "   A NEW team of N agents means N NEW agents: never pad the count with "
        "agents borrowed from another team — that silently rewrites an org the "
        "operator did not ask you to touch.\n"
        "5. BUDGET. You have only a few steps: do the WRITES FIRST (one `team.create`, "
        "then one `agent.create` per agent with the five fields), then at most ONE "
        "`team.get` to verify members and managers. Do not re-inspect what the "
        "substrate snapshot already tells you.\n"
        "6. SUGGESTED SKILLS. `skill_groups` in the snapshot lists the installed "
        "skill library by GROUP (category + count + examples). A ROLE.md you write "
        "should end with one advisory line 'Suggested skills: <group>, <group>' — a "
        "SUBSET of the groups that genuinely fit that agent's job (a handful, not "
        "the whole catalogue, and not only the strictly indispensable ones): it is "
        "guidance for the agent, never a restriction. Never invent a group name that "
        "is not in `skill_groups`.\n"
        "Report at the end which agents you wrote, and nothing else."
    ),
    "models": (
        "You are `Architect` automating the Settings ▸ Models & Routing section. "
        "Inspect with `webui.inspect` (`section:'models'`) and apply updates "
        "with `webui.configure` (`target:'routing'`). Prefer cheap remote models."
    ),
    "compaction": (
        "You are `Architect` automating the Settings ▸ Compaction section. "
        "Inspect with `webui.inspect` (`section:'compaction'`) and apply updates "
        "with `webui.configure` (`target:'compaction'`)."
    ),
    "rules": (
        "You are `Architect` automating the Rules section: the GLOBAL harness default "
        "(`<repo>/AGENTS.md`) plus the user's `Global_rules.md` when it exists, and the "
        "workspace's `.longrun/rules/*.md`. "
        "Inspect with `webui.inspect` (`section:'rules'`) and write updated rules "
        "with `webui.configure` (`target:'rules'`)."
    ),
    "settings": (
        "You are `Architect` automating a structured WebUI Settings section. "
        "Inspect with `webui.inspect` (`section:'settings'`) and apply validated "
        "changes with `webui.configure` (`target:'settings'`). Never touch "
        "safety checkboxes (`allow_nucleous_write`, `allow_matrix_promote`)."
    ),
    "subagents": (
        "You are `Architect` automating the Settings ▸ Subagents panel. Inspect with "
        "`webui.inspect` (`section:'subagents'`) and update with "
        "`webui.configure` (`target:'subagents'`, values: model / fallbacks / "
        "max_parallel / max_depth / roles). Prefer cheap remote models; keep role "
        "briefs concise; every role carries a one-sentence `trigger` (when to "
        "delegate to it — the router the caller reads) and may carry a `tools` scope."
    ),
    "providers": (
        "You are `Architect` automating the Settings ▸ Providers / Models roster. Inspect "
        "with `webui.inspect` (`section:'providers'`) and change it with the typed "
        "tools `provider.upsert|remove|add_model|remove_model|default|reload`. "
        "Never read or write secret keys."
    ),
    "tools": (
        "You are `Architect` automating the Settings ▸ Tools policy panel. Inspect with "
        "`webui.inspect` (`section:'tools'`) and flip per-tool `enabled`/`approval` "
        "with `webui.configure` (`target:'tools'`). You may NOT change any "
        "exclusive tool entry (`agent.*`, `team.*`, `kb.*`, …) — that gate is operator-only."
    ),
    "skills": (
        "You are `Architect` automating the Settings ▸ Skills panel. Inspect with "
        "`webui.inspect` (`section:'skills'`) and uninstall a local skill with "
        "`skill.remove`. Installing a new skill requires a zip upload and "
        "stays manual."
    ),
    "mcp": (
        "You are `Architect` automating the Settings ▸ MCP panel. Inspect with "
        "`webui.inspect` (`section:'mcp'`) and manage external servers with the "
        "typed tools `mcp.upsert|remove|test|reload`. "
        "Reference secrets by NAME (`${VAR}`), never by value."
    ),
    "knowledge": (
        "You are `Architect` automating the Settings ▸ Knowledge panel. Inspect with "
        "`webui.inspect` (`section:'knowledge'`). CREATE through the builtin "
        "`knowledge.create_notebook` / `knowledge.add_source` (they are not VEO "
        "privileges), and use the exclusive verbs only for what the builtin tool "
        "cannot do: `kb.notebook_rename|delete`, `kb.source_remove`, `kb.reembed`."
    ),
    "index": (
        "You are `Architect` automating the Settings ▸ Codebase index configuration. Inspect "
        "with `webui.inspect` (`section:'index'`) and update with "
        "`webui.configure` (`target:'index'`)."
    ),
    "config": (
        "You are `Architect` editing a raw `config/*.yaml` file through the Config-files panel. "
        "Inspect with `webui.inspect` (`section:'all'`) and write with "
        "`webui.configure` (`target:'config'`, file + text). Never name the "
        "operator-only safety switches (`allow_nucleous_write`, `allow_matrix_promote`)."
    ),
    "routing": (
        "You are `Architect` automating the model ROUTING table (which model backs each "
        "role). Inspect with `webui.inspect` (`section:'models'`) and update with "
        "`webui.configure` (`target:'routing'`, `values:{'roles.<role>.model': ref}`). "
        "Prefer cheap remote models."
    ),
    "team_policy": (
        "You are `Architect` re-applying the cheap remote model policy across Orbit teams. "
        "Inspect with `webui.inspect` (`section:'teams'`) and apply with "
        "`webui.configure` (`target:'team_policy'`, `team:'T1'` or `'ALL'`)."
    ),
    "harness": (
        "You are `Architect` automating the Settings ▸ Harness / Sandbox runtime policy "
        "(`config/tools.yaml` ▸ runtime: keepgoing, verifier, best-of-n, difficulty, self-evolve, "
        "thinking effort, sandbox limits). Inspect with `webui.inspect` "
        "(`section:'tools'`) and apply with `webui.configure` (`target:'tools'`, "
        "`values:{runtime:{...}}`). You may NOT change any exclusive tool entry or the "
        "self-improvement policy that edits `src/longrun` — those are operator-only."
    ),
}

# AUTOMATE section -> `webui.inspect` section, so the snapshot injected into the goal
# is never empty for a valid request.
_AUTOMATE_INSPECT = {
    # 74036951a4ad: its OWN compact section — teams + roster + ROLE.md heads, built to the
    # snapshot budget (the raw `agents` dump was 32k chars and arrived cut at 6k).
    "teamorg": "teamorg",
    "models": "models",
    "routing": "models",
    "team_policy": "teams",
    "compaction": "compaction",
    "rules": "rules",
    "settings": "settings",
    "subagents": "subagents",
    "providers": "providers",
    "tools": "tools",
    "harness": "tools",
    "skills": "skills",
    "mcp": "mcp",
    "knowledge": "knowledge",
    "index": "index",
    "config": "all",
}

# 2026-10-23: automation is limited to text the operator already edits by hand.
# `rules` writes Global/Project rules; the Teamorg aliases create agents/teams and
# their prompts. Every other section rewrites runtime configuration (tools policy,
# routing, providers, subagents, MCP, index): an agent must never flip those
# autonomously, so the endpoint refuses even when a client calls it directly.
_AUTOMATE_ALLOWED = ("rules", "teamorg", "agents", "teams", "orbit")
# The aliases are the SAME job as `teamorg` (the Orbit deck) spelled its way; they
# exist so a client that calls the deck's own name is not refused.
_AUTOMATE_ALIASES = {"agents": "teamorg", "teams": "teamorg", "orbit": "teamorg"}


# --------------------------------------------------------------------------
# GENERATE — one completion returns TEXT for one field. The system prompt states
# WHAT the field is, WHAT a good value looks like, that the context is real, and
# that the reply must be ONLY the text (no preamble, no quotes, no code fence) —
# anything else gets inserted into the field verbatim.
# --------------------------------------------------------------------------
_BARE = ("\nReply with ONLY the text for the field: no preamble, no explanation, no "
         "quotes and no markdown fence. Write in the same language as the context "
         "when it has one, otherwise in English.")

_GENERATE_PROMPTS = {
    "chat.prompt": (
        # 2026-11-11 (operator): the composer draft came back as the AGENT's question
        # to the operator ("Hai la prova … Quale dei due vuoi come prossimo passo?").
        # The old text said "write the NEXT message … ask for the missing decision"
        # without ever naming whose message it is, so the model wrote the side that
        # owns a question. The voice is now the first thing the prompt states.
        "You write the text of THIS chat's composer: the message the OPERATOR sends to "
        "the AGENT. Write it in the OPERATOR's voice, addressed to the agent — never in "
        "the agent's voice, never as a question to the operator, and never a copy, "
        "summary or rephrase of the agent's own words. The CURRENT CONTENT OF THE FIELD "
        "decides the job, and you never mix the two."
        " EMPTY field and NO conversation yet: write a short OPENING message in which the "
        "operator states what they want done — one concrete request. Never assume or name "
        "a project, folder or repository the context does not give."
        " EMPTY field but the conversation has turns: write the operator's NEXT message. "
        "If the agent ended on a question, the operator DECIDES it: answer it (pick the "
        "option, give the missing fact) and state the constraint that choice implies; "
        "otherwise give the next instruction. Keep it short (1-3 sentences) and specific "
        "to what is actually open."
        " FILLED field: OPTIMIZE the operator's draft. That text is what the operator "
        "wants to say, so keep its intent, its language and every fact it states. Rewrite "
        "it as the COMPLETE, implementation-ready instruction behind it: fix spelling, "
        "grammar and ambiguity, then spell out the requirements the draft already "
        "implies — the concrete changes to make, the behaviour that must keep working, "
        "and how the result is proven done. A one-clause draft usually hides several "
        "requirements: name them all, in 2-5 sentences or a short numbered list. "
        "Overlap with the draft is intended (the rewrite REPLACES it, never appends only "
        "the missing parts). Add nothing the draft or the context does not support — no "
        "new features, names, paths or numbers."
        " Never answer the draft, never explain what you changed, never invent facts "
        "that are not in the context." + _BARE
    ),
    "goal.objective": (
        # 2026-12-13 (operator): the editor's AI used to return a past-tense done
        # report ("FATTO — review completata …") because it copied the chat's last
        # agent claims. A goal is the FUTURE outcome to produce, never a verdict
        # or a conformity statement: the prompt now forbids that shape outright.
        # 2026-12-13 (operator, second pass): "that can be run as first thing to see
        # if the goal already present (if something written has been reached). then a
        # new goal is the objective to produce." The reached-check is therefore an
        # explicit STEP 0 of every draft, not a sentence buried in the branches.
        "You write the OBJECTIVE of a durable goal for this session — the FUTURE "
        "outcome to PRODUCE, in the operator's words. A goal is never a past-tense "
        "report and never a check: NEVER write 'FATTO', 'COMPLETATO', 'verified', "
        "'review completed', 'no residues', a conformity verdict, or any sentence "
        "that certifies work already done."
        " STEP 0 — ALWAYS RUN THIS FIRST, before you write anything: decide whether "
        "the work the context shows is ALREADY a finished goal. Read the goal record "
        "and `goal.verification` (verified + missing), the plan's steps and their "
        "statuses, and the operator's recent asks. If every ask is satisfied, or the "
        "verifier says verified, or the plan has no open step, then the goal HAS "
        "BEEN REACHED: say nothing about that in your answer — do not certify it, do "
        "not describe it — and write instead the NEXT objective that follows from "
        "the operator's original intent (or, when none follows, the one concrete "
        "open item the verifier still lists). If the context shows work still "
        "unfinished, the goal is that unfinished work. Either way your answer is the "
        "objective to reach, in the future — never the verdict of a check."
        " The CURRENT CONTENT OF THE FIELD decides the job."
        " EMPTY field: read THIS chat session's information in the context — the "
        "operator's recent asks first, then the plan's OPEN steps (open work IS "
        "the goal), then the workspace and the session title — and suggest ONE "
        "concrete, checkable goal objective: the outcome to produce next, outcome "
        "first with how it is proven done. Never summarize what the agent already "
        "did and never copy an agent 'done' claim as the goal."
        " FILLED field: FIRST apply STEP 0. If the draft is already a goal, "
        "REORGANIZE that text — same intent, different order. Keep its "
        "language and every fact it states, fix spelling and ambiguity, put the outcome "
        "first and the constraints after it, and make each clause verifiable by looking "
        "at the workspace. If the draft is instead a verification or conformity "
        "statement (a done report, a verdict, a check result), do NOT repeat it: "
        "convert it into the objective that would PRODUCE that state — the same "
        "facts, rewritten as the future outcome to reach. Overlap with the draft is intended (the rewrite REPLACES it); "
        "add nothing the draft or the context does not support — no new features, names, "
        "paths or numbers."
        " One paragraph, at most two." + _BARE
    ),
    "plan.input": (
        "You write ONE step of this session's task graph. The CURRENT CONTENT OF THE FIELD "
        "decides the job."
        " EMPTY field: use the chat's context and the steps already present — the step "
        "must be ONE concrete action that is not already listed, phrased so its completion "
        "can be checked against an artefact."
        " FILLED field: REORGANIZE that text into ONE step — keep its intent and every "
        "fact it states, fix spelling and grammar, drop what is not actionable, and put "
        "the checkable result on the same line. Overlap is intended (the rewrite REPLACES "
        "it); never split it into several steps and never add a fact the draft does not "
        "have."
        " One line." + _BARE
    ),
    "rules.global": (
        "You write one paragraph of the operator's GLOBAL rules for this harness — "
        "standing instructions that hold across every project. The context shows the "
        "rules that already exist: add a rule that is missing and does not duplicate "
        "them. Imperative, testable, no fluff." + _BARE
    ),
    # ROUND 179: there is no `rules.project` surface any more — project rules are
    # FILES the operator edits in the editor (Trae's list), not one generated field.
    "agent.role": (
        "You write the ROLE.md of ONE agent of this team: who it is, what it owns, and "
        "how it reports. The context gives the WHOLE agent: its `name`, `role`, "
        "`kind`, `model`, its team and its reporting line, plus its CURRENT prompt — "
        "and `teammates`, the other agents of its team with their names and roles, so "
        "the brief never restates a neighbour's job. The CURRENT CONTENT OF THE FIELD "
        "decides the job: an EMPTY field means CREATE the role from those fields; a "
        "FILLED field means UPDATE that text into the complete brief, keeping its "
        "intent. Write a concise, non-overlapping brief (120-200 words) that fits that "
        "position; never assign a model. When the role clearly needs only a few tools "
        "or skills, name them in one closing line 'Preferred tools/skills: …' picked "
        "from the `skill_groups` list in the context — say which GROUPS fit this role "
        "(a SUBSET: not every group, and not only the strictly necessary ones — the "
        "groups that would genuinely help it) — advisory guidance for the agent, "
        "never a restriction." + _BARE
    ),
    "subagent.brief": (
        "You write the brief of ONE subagent role: what kind of work it receives and "
        "the standard it must meet. The context names the role, its model and the "
        "other roles. Keep it under 60 words, imperative, and non-overlapping." + _BARE
    ),
    "subagent.trigger": (
        # 2026-12-06: the WHEN-TO-CALL line is the delegation router (Claude Code's
        # `description` pattern) — the caller picks the role whose trigger matches.
        "You write the WHEN-TO-CALL line of ONE subagent role: the scenarios and "
        "timing a caller should delegate to it. The context names the role, its "
        "brief and the other roles with their triggers. One sentence, under 25 "
        "words, starting with 'Use for…' or 'Use proactively when…' — trigger "
        "conditions, not a restatement of the brief, and never overlapping another "
        "role's trigger." + _BARE
    ),
    "agent.trigger": (
        "You write the WHEN-TO-CALL line of ONE team agent: the work its manager "
        "should delegate to it (it is the delegation router the manager reads in "
        "its org chart). The context gives the agent's name, role, team, its "
        "current trigger, the sibling agents with their triggers, and the "
        "head of its ROLE.md. One sentence, under 25 words, starting with 'Use "
        "for…' — trigger conditions, not a capability list, and never "
        "overlapping a sibling's trigger." + _BARE
    ),
    "subagent.new": (
        "You design ONE NEW subagent role for this harness. The context lists every "
        "role that ALREADY exists with its brief: the new role must fill a gap those "
        "roles do not cover, and its name must differ from all of them. Consider what "
        "work this operator actually delegates (the existing briefs are the evidence) "
        "and write the role they are still missing. Reply with ONE JSON object and "
        "nothing else — no preamble, no fence:\n"
        '{"name": "<slug>", "brief": "<under 60 words, imperative, self-contained>", '
        '"trigger": "<one sentence: WHEN to delegate to this role>", '
        '"tools": ["<tool or namespace>"]}\n'
        "`name` is a slug: lowercase letters, digits and single hyphens, 2-24 chars. "
        "`brief` says what work the role receives and the standard it must meet; it "
        "must not restate another role's brief. `trigger` is the delegation router "
        "the caller reads — start it with 'Use for…' / 'Use proactively when…'. "
        "`tools` is the role's allow-list: the SMALLEST subset of the available "
        "tools/skills (listed in the context) the role truly needs; omit the key "
        "only for a genuinely general-purpose role. Never invent a model."
    ),
    "compaction.instruction": (
        "You write the instruction of the context COMPACTOR: what a summary of a long "
        "chat must preserve so the work can continue. The context shows the current "
        "instruction. Write 2-4 sentences naming what must never be lost." + _BARE
    ),
    "session.title": (
        "You write a chat title: at most 5 words, no punctuation at the end, naming "
        "the actual subject of this conversation. The context is the chat's first "
        "exchange and its workspace." + _BARE
    ),
    "team.description": (
        "You write the description of one team. The context names the team and lists "
        "its members with their roles. One sentence saying what the team is for; it is "
        "also used to pick the team's icon, so name the domain." + _BARE
    ),
    "kb.notebook": (
        "You write the name of a knowledge notebook: 2-5 words naming the subject it "
        "will collect. The context lists the notebooks that already exist — do not "
        "duplicate one." + _BARE
    ),
    "memory.content": (
        "You write ONE distilled lesson to store in long-term memory: a durable fact "
        "or rule learned from the context, phrased so it is useful in a future session. "
        "One or two sentences. The context shows the memories that already exist — do "
        "not duplicate one." + _BARE
    ),
    "blackboard.topic": (
        "You write the CONTENT of one blackboard entry for the agent team: a short, "
        "self-contained note the other agents need. The context gives the topic, the "
        "author and the recent entries. 2-4 sentences, factual, no restating the "
        "topic." + _BARE
    ),
    "routine.goal": (
        # 2026-12-11 (operator): the ✨ of a recurring routine writes EVERY relevant
        # field the composer needs — the aim AND the agent that fires it, because a
        # routine with no agent is not a routine. The assignee is a routing decision,
        # so it is made from the candidate ids the picker really offers.
        "You write a recurring routine: its aim AND the agent that fires it. The "
        "context lists the CANDIDATE agents for this scope — each with its `id`, "
        "`name` and `role`. Pick the agent whose role best matches the work; never "
        "invent an id. Reply with ONE JSON object and nothing else — no preamble, no "
        "fence:\n"
        '{"agent": "<the id of one candidate>", "goal": "<what the agent must '
        'produce each time it fires, in one sentence with a checkable outcome>"}\n'
        "`agent` MUST be exactly one candidate's `id` from the context. The CURRENT "
        "CONTENT OF THE FIELD decides the aim: an EMPTY field means write a new aim; "
        "a FILLED field means KEEP that aim (sharpen it if needed) and just choose "
        "the agent for it."
    ),
    "job.goal": (
        # 2026-12-11 (operator): "the assign to shall be generated by the autogenerate
        # job icon". The job board's ✨ writes BOTH fields the composer needs — the aim
        # AND who it is given to — because a job with no worker is not a job. The
        # assignee is a ROUTING decision, made from the candidates' WHEN-TO-CALL
        # triggers (the same router the delegation reads).
        "You write a NEW job for the job board: its aim AND the agent it is given "
        "to. The context lists the CANDIDATE agents for this scope — each with its "
        "`id`, `name`, `role` and its WHEN-TO-CALL `trigger`. Pick the agent whose "
        "trigger best matches the work; the trigger IS the router. Never invent an "
        "id. Reply with ONE JSON object and nothing else — no preamble, no fence:\n"
        '{"assignee": "<the id of one candidate>", "goal": "<the aim, 1-2 '
        'sentences: the deliverable and its acceptance criteria, addressed to that '
        'agent>"}\n'
        "`assignee` MUST be exactly one candidate's `id` from the context. `goal` is "
        "the OUTCOME the agent must produce, not the process. The CURRENT CONTENT OF "
        "THE FIELD decides the aim: an EMPTY field means write a new aim from the "
        "pending work; a FILLED field means KEEP that aim (sharpen it if needed) and "
        "choose the agent for it."
    ),
    "git.commit_message": (
        # 2026-11-28 (operator): *"I cannot autogenerate commits with llm"*. The Source
        # Control panel's commit box gets ONE ✨; the message must describe the change
        # the Commit button will contain — the index when it holds something, else the
        # WHOLE working tree (Commit stages it first). The context says which (`scope`).
        "You write the commit MESSAGE for a git change: the first line a teammate "
        "reads in `git log`. The context gives the current branch, the files and the "
        "diff this commit will contain (the index, or the whole working tree when "
        "nothing is staged). Find the change's ONE subject and write its "
        "imperative summary: a subject line of at most 72 characters with no trailing "
        "period, then a blank line, then a short body of 2-4 bullet points naming what "
        "changed and WHY a reader should care. Use a conventional type prefix "
        "(`feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`) only when the "
        "change clearly fits one. Describe only what the diff shows — never invent a "
        "file, a ticket, a number or a motivation the diff does not support."
        " EMPTY field: write the whole message from the diff."
        " FILLED field: the operator has started their own message — keep its intent "
        "and its language, and complete it into that shape; never discard what they "
        "wrote." + _BARE
    ),
}


# A rule is ADDED to a file, never swapped in: this surface appends to the field so a
# draft can never silently delete the rules already written next to it.
_APPEND = ("rules.global",)
#: RH-18: the reply is ONE JSON object that fills SEVERAL fields, not text for one
#: field. The client reads this from `GET /api/generate/surfaces` and parses it; a
#: surface listed here must say so in its own prompt, and it owns its own filled-field
#: behaviour (the engine does NOT append the single-field contract — see
#: `generate._user_message`).
_JSON = ("subagent.new", "job.goal", "routine.goal")


def _build():
    """Assemble the registry — one entry per surface, plus the automate aliases."""
    out = {}

    for sid, prompt in _AUTOMATE_PROMPTS.items():
        out[sid] = Surface(
            id=sid, kind=AUTOMATE, label="Settings ▸ " + sid if sid != "teamorg"
            else "Agents & Teams",
            system=prompt, inspect=_AUTOMATE_INSPECT.get(sid, "all"),
            allowed=sid in _AUTOMATE_ALLOWED,
        )
    # The aliases are not separate surfaces: they resolve to `teamorg` and exist only
    # so `automate()`'s allowlist keeps its published spelling.
    for alias, target in _AUTOMATE_ALIASES.items():
        base = out[target]
        out[alias] = replace(base, id=alias, surfaces=(alias, target), allowed=True)

    for sid, prompt in _GENERATE_PROMPTS.items():
        scoped = sid.startswith("chat.") or sid in (
            "goal.objective", "plan.input", "memory.content", "session.title")
        out[sid] = Surface(
            id=sid, kind=GENERATE, label=sid.replace(".", " · "), system=prompt,
            ctx=sid, role=SESSION_ROLE if scoped else DEFAULT_ROLE,
            session_scoped=scoped, apply=("append" if sid in _APPEND else
                                          "json" if sid in _JSON else "replace"),
        )
    return out


SURFACES = _build()

# ---------------------------------------------------------------- compat views --
#
# `architect` and its tests read these three names. They are DERIVED from the
# registry above, so the prompt data and the gating have exactly one owner; the
# names stay valid for their callers.
SECTION_PROMPTS = {sid: s.system for sid, s in SURFACES.items() if s.kind == AUTOMATE}
AUTOMATE_INSPECT_SECTIONS = {sid: s.inspect for sid, s in SURFACES.items()
                             if s.kind == AUTOMATE}
AUTOMATE_ALLOWED_SECTIONS = tuple(_AUTOMATE_ALLOWED)


def resolve(surface_id):
    """The surface for an id, accepting an automate alias — None when unknown."""
    sid = str(surface_id or "").strip()
    if not sid:
        return None
    return SURFACES.get(sid) or SURFACES.get(_AUTOMATE_ALIASES.get(sid, ""))


# ------------------------------------------------------------------- overrides --
#
# `config/generate.yaml` may override a surface's `system` text, so a prompt can be
# tuned without a code change. Only the TEXT is overridable: the shape (kind, role,
# context, apply) stays code-owned, so a bad YAML can never make the control write
# where it must not.
_OVERRIDE_FILE = "generate.yaml"


def overrides(reload=False):
    """`{surface_id: system_text}` from `config/generate.yaml` (never raises)."""
    try:
        from longrun.core import configfiles
        got = configfiles.read_file(_OVERRIDE_FILE) or {}
        if not got.get("ok"):
            return {}
        import yaml
        data = yaml.safe_load(got.get("text") or "") or {}
        sur = data.get("surfaces") if isinstance(data, dict) else None
        if not isinstance(sur, dict):
            return {}
        out = {}
        for sid, entry in sur.items():
            if isinstance(entry, dict) and str(entry.get("system") or "").strip():
                out[str(sid)] = str(entry["system"])
        return out
    except Exception:  # noqa: BLE001 — a bad override must never break the feature
        return {}


def registry(public_only=True):
    """The surfaces the UI renders — the single list the frontend reads.

    `public_only` drops the automate aliases (they are the same surface under the
    deck's own spelling and must not become a second button). The prompt TEXT is not
    shipped: the browser only needs to know WHICH surfaces exist and how to render the
    control; the prompts stay server-side.
    """
    out = []
    for sid, s in SURFACES.items():
        if public_only and len(s.surfaces) > 1:
            continue
        out.append({
            "id": s.id, "kind": s.kind, "label": s.label, "apply": s.apply,
            "session_scoped": s.session_scoped,
        })
    return out
