# UserPrompts.md — concise development manual from operator prompts

Raw chat prompts are never pasted here. Each section is the distilled
normative spec those prompts contained, in English (the product is
English-only). Partial by construction: a section lands here only when the
operator stated a rule that holds for the WHOLE app. One-off fixes and
workflow notes stay in `HANDOFF.md`; agent workflow stays in project rules.

How to rebuild from zero with this file: implement §1–§5 literally; every
MUST below is load-bearing. Dates mark when each rule was agreed.

## 1. Object identity — every id resolves against its owning store (2026-10-25)

Stores and their namespaces (single source of truth, no overlaps):

| Object | Store (truth) | Label | Example |
|---|---|---|---|
| Designated agent | roster (`/api/agents`) | `A<agent#>` | A49 |
| Chat session | session record (`JAG-169` number) | `J<session#>` | J155 = A49's session |
| Team job | jobs registry (`/api/jobs`) | `J<job#>` | J21 (registry only: J12–J22) |
| Subjob | parent job (`subjobs`) | `J<job>.<sub>` | J21.1 |
| Todo node | graph (`id` field is the ONLY key) | `<owner>.n<seq>` | A49.n40 |

1.1 Todo labels name the owner, resolved live: designated session goes to
its agent id (`A49.n40`); plain session goes to its own session number
(`J180.n87`); never a fabricated id, never a bare `A?` (bb3c440cabf6).
1.2 The Plan header carries no session/job number: a bare `J155` prefix
read as a team job that does not exist (registry holds J12–J22). The run
id identifies the run; the session lives in the sidebar — roster `A49`
or honest `J189` (0d040769599f/8a74f5953eca). Kept: run-start goal label on moved-on
plans, 80-char word-boundary preview (2286b5279c16/e040bdd8274a).
1.3 Per-row job context renders ONLY from node fields (`jid`/`subjob`);
goal prose never counts as structure (e040bdd8274a).
1.4 Node identity for resolution is the raw `id` (`n40`); display
prefixes MUST NOT leak into stored ids (JAG-194).
1.5 Session Jobs (`SJ<n>` / `SJ<n>.<k>`) live in `data/session_jobs/<sid>.json`
and die with their session; team jobs (`J<n>`) live in the registry. A
`batch` with subagent items becomes ONE SJ; a bare `subagent` spawn leaves
no SJ record (pinned, 72e626dcba52). `describe` falls back to the latest open job
on unknown id, never a traceback.
Rationale: `A155.n40` was a phantom — node `n40`, agent A49, session J155;
no A155 exists anywhere.

## 2. Navigation — one panel, one shared opener (2026-10-25)

2.1 Cross-panel "go to chat session" buttons in EVERY panel route
through the deck's shared `onOpenAgent` callback; rows carry the id, never
a second opener, no duplicated open logic (JAG-335/484, 7af7bb90f2a8).
2.2 Row clicks must not leak through action buttons (`stopPropagation`);
destructive row actions confirm in place.
2.3 A J-chip in the RH Plan panel opens the TEAM job, not the todo: job
text from the same `GET /api/jobs/<id>` the Control deck renders, plus an
"open in Control Jobs" button that hands the deck the id via
`longrun-focus-job` (deck expands + scrolls + rings it, stacked board never
stolen). Job and subjob are different entities (J17 rings the job row, J17.4
its subjob row); ids are full store ids end to end, bare digits normalised
at lookup (b45a709c376e/670b74bf0bd6). Row click still shows the todo.
2.4 Batch lanes never mix: tool calls run inline, `subagent`/goal items
become the ONE Session Job, dispatches (any spelling, never a `subagent`
action) run as real turns in the peer session. A dispatch never becomes an
SJ subjob (e56c11a133f9). Inter-session chat validates first: missing args → 64,
unknown session → clean error, no self-send (e68b7f7dd7cb).
2.5 Old plans delete in bulk, per session AND per team: graph nodes ARE
the plan (panel, model prompt and constellation read the one session
graph — nothing is display-only), so deleting clears all three at once.
One `✕ all` per session plus `Drop OLD plans…` in the deck team kebab;
the current plan, chats and agents are never touched — wiping everything
is the session reset (28f2ba89bdb8).
2.6 Permits are two systems, and FULL is only one of them: approval mode
FULL never bypasses the dual-permission gate — exclusive tools
(team/agent/session/webui/kb) need the per-session Teamorg grant
(session menu), while the DELEGATION tools (`job.*`) need org position
instead: any agent with at least one direct report runs dependent team
jobs over its own subtree, at any level (7597c6d8188c). Each class is decided AND
worded by the ONE function both paths call.
Operator secret VALUES never reach the model: one scrub at the tool
execute choke point redacts them from every observation, so a stolen
token can't curl around the gate (79bc40383511). The gate itself is closed too:
shell hard-deny blocks the bypass ingredients (LONGRUN_TOKEN, grep of
.env, curl to the local jobs/agents/teams API), and the denial names
FULL as non-bypass with the exact grant call and states the gate is
OPERATOR-ONLY — a teammate `dispatch` does NOT bypass it (its own session
is gated identically), so the agent escalates to the operator (fe32740e830a).
2.7 Control deck is a left rail over the same stacked board: LH names
every pane, click shows it ALONE center-RH (same applyView truth, zero
logic/button/endpoint change). A lone panel fills the page (stacked
height caps lifted, charts refit on switch); the board stays agents,
routines+jobs, org+constellation, feed, with column AND row resize grips
persisted locally. Feed never shows void: SSE backlog + JSON recent
first, explicit empty state otherwise (7fe5458e44a9/bb6b46322604).
2.8 IDs never run away: delete-forever retracts the counter to the highest
live number via ONE helper (`fswrite.retract_seq`, called in every delete
path) — wipe everything and numbering restarts at 1; deleting the top
reuses the number; deleting from the middle leaves it dead so no new
object inherits a deleted id's transcript history. Sessions are uuid-hex
(no counter) and todos already gap-fill per plan, so only A/J/R/T needed
it (8d5807c8a550). Control has PWA parity with the main app: token-carrying
manifest, same worker (never /api), notch safe-areas — one installable
app (584f4f03d99f).

## 3. Knowledge & research — web → notebook contract (2026-10-25)

3.1 Research is a backend capability (plan + executor + notebook
import), not an agent: it runs inline in the caller's turn with the
configured research model, and lands results as notebook sources.
3.2 Every research claim carries inline `[title](url)` citations plus
a link-only Sources section — in the researcher role brief AND in the
summary prompt. "Cited summary" is a contract, not a wish (ca1b708becd3).
3.3 The research model is operator-settable in Settings ▸ Models AND the
Knowledge panel picker (same `POST /api/research/model` writer, one truth,
documented in `config/index.yaml`); out-of-the-box default is
`local:default` (DGX router, no key needed), stored in the index overlay
(b45a709c376e; was KB-picker-only defaulting to key-gated `perplexity:sonar-pro`).
Launch paths are Knowledge panel (manual discover / auto agent), `POST
/api/knowledge/research`, and `forge knowledge research`.
3.4 Search providers are an explicit ordered fall-through chain
(tavily → brave → duckduckgo, one function per provider), overridable via
`search_providers` in `config/index.yaml` or the per-call `providers`
argument; unknown names are ignored, a dead provider never kills the search
— never a single hardcoded call (93774768badc).
3.5 Verified live 2026-10-25: search + fetch + import + notebook UI all
work (shallow run, 5 sources, zero console errors). The summary step needs
a LIVE model: no key or a retired catalogue id degrades it to the stub
`Research summary about: …` (observed: missing `PERPLEXITY_API_KEY`,
retired `openai/gpt-4o-mini-search-preview` 404). Keep catalogue ids live
and the default key present, or the "cited summary" contract of 3.2 is void.

## 4. Themes — completeness contract (2026-10-25)

4.1 Every theme ships FULL token sets in WebUI + Bridge + swatch
preview (text `Aa` + accent dot); light/dark counts and solid-aside
invariants are pinned by tests (447f3313e17f/a696772be592 evolved with each addition).
4.2 Pastels are backgrounds, never text; accents are darkened to WCAG
AA; dark themes use desaturated surfaces and off-white text.

## 5. Lists, filters and empty states — a view never empties itself (2026-11-14)

Operator: *"if i put this session disappear the artifacts!!! all counted zero. BUG!"* (My Artifacts).

5.1 One population per page. A control that narrows a list (session, kind, text) is a FILTER on that
population, never a scope that swaps the data set behind the operator's eyes; the default state shows
everything the page can see.
5.2 A filter can narrow a list to zero but must never do it silently: the counter names the active filter
("0 of 1862 files · Head of Longrun Testing") and the empty state says why plus a one-click way back.
5.3 Changing the SUBJECT of a page elsewhere (selecting another session, tab, workspace) must not empty
the page: either the content stays, or the page says what changed.
5.4 A filter's options come from the data on screen, never from a second hand-written list, and a count
of zero is a fact about the filter — not an error state.

## Admission criterion

A generic operator prompt becomes a section here only if it states a rule
that holds for the WHOLE app across sessions (identity, navigation, truth
sources, UI contracts). One-off fixes go to tests + CHANGELOG. Workflow goes
to project rules.
