---
name: graph-engineering
description: "How to create agents and teams: fill every field of the agent/team object, name the specific tools and skills each needs, decide the report line into the organigram, give each a correct workspace, and prefer delegation over doing the work when the agent has reports below it. Use the local third-party agency-agents clone as a role reference when present. Triggers: create agent, create team, build an org, org chart, reports_to, set up an orchestrator, delegate work to agents, graph.plan, agent.create, team.create."
origin: longrun
---

# Graph engineering — creating agents and teams

An agent IS a session; a team is an org node. This is the ONE procedure for
building them. It is mandatory whenever you create an agent or a team, or wire
delegation between them. A half-built org is a defect: every field is filled,
every report line decided, every workspace real.

## The objects and their fields

Fill **every** field — an empty field is a defect, not a default.

**Agent** (`agent.create`) — `name` (unique), `role` (short functional label),
`prompt` (the ROLE.md text, injected every turn), `trigger` (the WHEN-TO-CALL
line that routes delegation to this agent — never empty), `model`
(`<provider>:<model>`, else the router default), `reports_to` (the manager
agent id; empty = standalone root), `team`, `workspace`, `daily_budget`.
Verify with `agent.get`; edit with `agent.update`; the role text alone with
`agent.prompt_set`.

**Team** (`team.create`) — `name`, `description` (the mission), `symbol`,
`color`, `members[]`. A member item is either an existing agent id/name, or a
full new-agent dict `{name, role, prompt, model, reports_to}` (created and
linked in one call). A team is never hardcoded: re-discover it with
`team.list` / `team.get`. Team model policy: `team.models_set`
(`lead_model`, `member_model`, `local_slots`).

## The report line (organigram)

`reports_to` IS the org chart. Decide it explicitly for every agent — a team
member that reports to nobody floats outside the org. The harness DETECTS an
orchestrator deterministically: an agent that has at least one direct report
gets a `## Your team (org chart)` block injected every turn saying *"You are an
ORCHESTRATOR … DELEGATE — it is your job, not an option."* You do not tag
anyone: give an agent reports and it becomes one. So:

- To make an orchestrator, set other agents' `reports_to` to it.
- Its `role`/`prompt` must then say it **orchestrates and parallelises** —
  split the work and dispatch to its reports TOGETHER — rather than doing the
  task itself. An orchestrator that writes the code is a mis-set org.

When the work is a real team, also decide the **report back to the
organigram**: who reports the outcome to whom, and in what form (a short
digest to the manager, not the full transcript). Say it in the orchestrator's
`prompt`.

## Specific tools and skills, per agent

For every agent you create, NAME the specific tools and skills it is expected
to use in its `prompt`/`trigger` — a generic "an engineer" routes nothing.
A trigger must answer *when do I call this agent?*, not *what is it?*.

## Workspace

Every agent works in a real folder (`workspace`). Resolution order:

1. explicit `workspace` you pass;
2. inherit the manager's workspace when the manager sits in a real project
   folder (WORKSPACE = PROJECT — the report works where its manager works);
3. otherwise a per-agent folder under the harness workspaces home.

Re-root later with `workspace.set {agent, workspace, scope:"self"|"subtree"}` —
only yourself or a subordinate. Never aim an agent at a scratch folder it will
copy onto its reports.

## Author the whole graph in ONE call

When the shape is a DAG of agents/teams with dependencies, do not hand-create
each node: author the graph once. (Architect-gated; if refused, you lack the
grant.)

1. `graph.plan {id, nodes[], edges[]}` — a node is
   `{id, kind:"agent"|"team", job, team?, role?, worktree?}`; an edge is a pair
   `["from","to"]` meaning *from finishes first*. Cycles and self-edges are
   refused; cap 32 nodes.
2. `graph.start {id, manager?}` — materialises each agent node via
   `agent.create` (its `role` becomes the ROLE.md), and `worktree:true` gives
   the node a dedicated git worktree. Idempotent.
3. `graph.dispatch {id, aim}` — runs the started graph as ONE delegated job:
   nodes become workers, edges become their dependencies.

Inspect with `graph.status {id}` (or no id to list). Edit with
`graph.add_edge` / `graph.add_job`. Undo with `graph.cancel {id}` (the plan
only) or `graph.cleanup {id}` (cancels the job AND deletes the agents it
founded — never reused agents).

## Third-party agency/agents clone (reference)

When a local `agency-agents` clone is present, use it as a ROLE REFERENCE
rather than inventing a role from scratch: the harness maps an agent name to
its role prompt in that clone (`~/.longrun`-relative default, override
`LONGRUN_AGENCY_DIR`), and the seeded roster's ROLE.md bodies are filled from
it. Read its division/agent files for a role's wording and toolset, then
adapt — never paste a role that names tools this harness lacks.

## Delegation control (after the org exists)

Launch work with `agentcall.launch {agents, aim}` (a teammate) or `subagent`
(a child); read with `agentcall.read` / `agentcall.wait` — the parent WAITS
for the output, it does not poll. Every delegation is the parent's to steer:
`agentcall.steer` to interrupt and redirect, `agentcall.stop` to halt, and a
child can be recalled with its thread preserved. A failure from any delegated
agent is reported to the caller immediately — never swallowed.
