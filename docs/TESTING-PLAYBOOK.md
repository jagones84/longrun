# Longrun — Harness Testing Playbook

How we test the harness **the smart way**: drive the real thing, distrust the happy
path, and verify the seams (reload, session swap, concurrent turns, topic pivot).
Written down so a future session does not have to rediscover it.

> Origin: this file exists because driving the live WebUI (not just unit tests) is
> what surfaced the real bugs — truncated observations (JAG-181), the unreachable
> subagent + stale-plan hijack (JAG-189), and the "reload eats the chat"
> regression (JAG-190). Static tests were green the whole time.

---

## 1. Ground rules (the mindset)

1. **Evidence over belief.** Never say "works" without a number/proof: a DOM count,
   a session-JSON field, an HTTP status, a screenshot. If a claim has no evidence,
   it is a guess.
2. **Test the seams, not the straight line.** The bugs live in transitions:
   refresh, session switch, switching *while* a turn runs, a new message arriving
   *while* a plan is open, a big observation, a deleted session, an approval.
3. **Drive the app through its real controls.** Use Chrome DevTools MCP `fill` /
   `click` / keyboard actions on a disposable test session. Use `evaluate_script`
   only for read-only inspection; never call UI mutation functions from page JS.
4. **Know the three layers** (test all three, they fail independently):
   - **Static** — unit tests / the battery (`tests/battery.sh`).
   - **Runtime data** — the artifacts on disk, all RELATIVE TO THE DATA HOME
     (`~/.longrun/data`, resolved by `util/paths.py`; never inside the checkout):
     `sessions/<sid>.json`, `graphs/<sid>.json`, `runs/`, `edits/`, `events.db`,
     `offload/<sid>/`.
   - **Live UI** — the browser: DOM, console, network, screenshots (chrome-devtools MCP).
5. **Always restore state.** Delete throwaway sessions/test artifacts when done;
   never leave the harness polluted (that was itself a past complaint).
6. **Never test inside the harness repo.** Bind every live test session to a
   dedicated workspace OUTSIDE the checkout (e.g. `~/harness-tests/e2e`) — never
   the clone itself. Driving an
   agent/tool loop in the harness's own repo pollutes `data/`, risks edits to the
   source and muddies git state.
7. Before a browser reload, check `/api/chat/live` and the editor's dirty/save
   state. Never reload a page with an unsaved editor buffer.

---

## 2. The gate (run this first, after every change)

Static layer — the ONLY canonical regression set:

```bash
bash tests/battery.sh --status                 # checkable flag: who holds the one host lock (check BEFORE launching)
bash tests/battery.sh                          # FAST gate: heavy tests skipped, tests PARALLEL
LONGRUN_BATTERY_FULL=1 bash tests/battery.sh   # FULL suite
LONGRUN_BATTERY_JOBS=1 bash tests/battery.sh   # force sequential (debug a flaky test)
```

Host protection (2026-12-27): ONE battery per host (a flock — a second run fails fast
with the holder named; `LONGRUN_BATTERY_WAIT=1` queues). The default job count leaves
desktop headroom (`nproc/3`, floor 2, cap 12), the whole tree runs `nice`d, and the
whisper/XTTS worker-boot tests run LAST in a single-worker phase so their real model
loads never overlap the sweep. `LONGRUN_BATTERY_WORKERS=0` skips that phase.

`LONGRUN_OFFLINE=1` is the LOCAL-MODEL KILLSWITCH, not a hint: the battery exports it
(`tests/battery.sh` `_isolated_py`), and with it set NO process of the run opens a socket —
the router roster, embeddings, rerank, the provider and model probes, the TTS worker boot and
the vision-capability probe all return offline instead of connecting. Every NEW live probe
must honour that one predicate (`model/rllm.py` `_offline()`, `model/embed.py`,
`model/providers.py`); an unguarded one makes a deterministic test reach the machine's real
router (measured repeatedly, last on the prompt-render path's vision probe, 2027-01-01, pin
`a63949d17f06`). A test that NEEDS a fake answer to a network call opens it explicitly with
`model/rllm.py` `stubbed_network()` — an opt-in context manager, never a silent monkeypatch,
so the killswitch stays honest for every other process of the run (pins `a63949d17f06`,
`6280a54b4d02`, `d5a89d5d80d2`).

**Run the gate on the FINAL tree.** A runtime change also needs the service restarted on that
tree; project rules §"The testing head verifies ONLY what it can reach — check before you
dispatch" owns the freshness gate (idle restart, `ActiveEnterTimestamp` newer than the newest
`src/`/`webui/` mtime, re-restart after any later edit) and says when a dispatch is pointless.

- `e3684d931378_chat_core` is the chat-loop contract test (LLM + tool gate mocked):
  normal turn, anti-loop (JAG-183), subagent delegation (JAG-189), stale-plan
  pivot (D), harness-card persistence (E).
- `e320b82742e8_memory_failure_attribution` traces a synthetic correction from the
  memory store through keyword retrieval to the assembled prompt. Its scripted
  answers test diagnosis, not model accuracy. Run it directly with
  `python3 tests/acceptance/e320b82742e8_memory_failure_attribution.py`.
- Also useful helpers in `trash/` (gitignored): `jscheck.sh` (extract + `node --check`
  the WebUI `<script>` blocks), `sf_push.sh`.

Green here is necessary, **not sufficient** — the battery was green while the live
chat silently lost its cards. That is why section 4 exists.

---

## 3. Live probes (copy-paste, read-only)

Run these in the authenticated tab via the chrome-devtools `evaluate_script` tool.
They are the "eyes" for the seams.

**A. DOM census + "what is hidden inside collapsed nodes"**
```js
() => {
  const log = document.getElementById('log');
  const inClosed = el => { let d = el.parentElement && el.parentElement.closest('details');
    while (d) { if (!d.open) return true; d = d.parentElement && d.parentElement.closest('details'); } return false; };
  const cards = [...log.querySelectorAll('.toolcard')];
  const ai = [...log.querySelectorAll('.msg.ai')];
  const nodes = [...log.querySelectorAll('details.tctree')];
  return { cards: cards.length, hidden_cards: cards.filter(inClosed).length,
           ai: ai.length, hidden_ai: ai.filter(inClosed).length,
           nodes: nodes.map(d => ({ id: d.dataset.id, open: d.open,
             st: d.querySelector('.st').textContent, kids: d.querySelector('.tc-kids').children.length })) };
}
```
> `hidden_* > 0` means a reload/regression is hiding turn content inside a collapsed
> todo node — the exact JAG-190 failure (measured 10 cards / 13 replies all hidden).

**B. Which server-side turns are running** (multi-session, background work)
```js
async () => await api("GET", "/api/chat/live")   // {active:[sid,...]}
```

**C. Session state in one shot**
```js
() => ({ selected: document.querySelector('.sess.active')?.dataset.sid || null,
         sessions: [...document.querySelectorAll('.sess[data-sid]')].map(d => ({
           sid: d.dataset.sid, t: (d.querySelector('.t')||{}).textContent,
           running: d.classList.contains('running') })) })
```

**D. Console + network** — `list_console_messages` (expect **zero error/warn**) and
`list_network_requests` (must show **no 404 churn**; watch for repeated
`/api/status` + `/api/approvals`).

**E. Static files on disk** — read `data/sessions/<sid>.json`: does `tool_cards`
contain the cards you just saw? (`todo.write` / `todo.update` / `subagent` cards
must be there, not only `shell`.) This catches "shown live, never persisted".

**F. Accessibility, live (axe-core, never shipped)** — `7ae0eea9ae0f_ui_a11y_gate` is the
deterministic half; this is the part a text battery cannot see. Run it in the
authenticated tab, save the JSON next to the plan:
```js
async () => {
  if (!window.axe) {
    const src = await (await fetch('https://cdn.jsdelivr.net/npm/axe-core@4.14.0/axe.min.js')).text();
    new Function(src)();                      // cdnjs 404s on 4.14.0 — jsdelivr works
  }
  const r = await axe.run(document, {runOnly: {type: 'tag',
    values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'best-practice']}});
  return {passes: r.passes.length,
          violations: r.violations.map(v => ({id: v.id, impact: v.impact,
            nodes: v.nodes.length, targets: v.nodes.slice(0, 3).map(n => n.target.join(' '))})),
          incomplete: r.incomplete.map(v => ({id: v.id, nodes: v.nodes.length}))};
}
```
> Expect **zero violations**. `incomplete` is "axe could not decide" (gradients,
> dynamic text) — report it, never count it as a pass. Open a real session with
> tool cards and the diff/image viewers first: `nested-interactive` and `region`
> live ONLY in rendered state (2026-11-07).

---

## 4. High-risk scenarios — what to try, what to watch

For each: **trigger → what to watch → pass criteria**. These are the seams that
have actually broken.

1. **Refresh after a turn.** → reload the tab; run probe A. Pass: `hidden_* === 0`
   and the card/reply/node counts match the pre-refresh counts. Watch: harness-action
   cards (`todo.write`, `todo.update`, `subagent`) must survive (they are usually the
   first to vanish).
2. **Refresh WHILE a turn runs.** In a disposable session, send through the composer
   with MCP `fill` + `click`, immediately reload that same test tab, then poll probes
   B + A. Pass: `/api/chat/live` still lists the session right after reload, and the
   final reply + cards appear without a second send (JAG-181 re-attach).
3. **Session switch away and back.** → click session B, then A. Pass: B is clean
   (0 cards/0 nodes), A is fully restored (counts equal to before). Watch: no
   cross-session bleed, no stale plan from A painted into B.
4. **Switch away DURING a running turn.** In a disposable test session A, submit via
   MCP controls, click B, wait, check probe B (`active` still contains A) and the A
   row has class `running`; click A again. Pass: the turn was NOT interrupted and its
   output is there on return (JAG-168). Never interrupt a user's active turn.
5. **Topic pivot with an open plan.** → with ≥1 open todo, send an unrelated
   question ("ignore the plan, answer …"). Pass: a direct answer, the plan is left
   untouched, and NO `CONTINUE — your TASK LIST still has …` is forced (JAG-189).
   Verify in `data/sessions/<sid>.json`: new injects of kind `continue` should not
   appear for that turn.
6. **Goal to completion.** In a disposable test session, submit `/goal <task>` via
   MCP controls. Pass: the current plan closes with evidence and the loop stops on
   `goal_reached`. A configured wall-clock cap, blocker, error, or Stop is explicitly
   incomplete, never completion. Watch `plan.stopped` and the persisted result.
7. **Two sessions, two turns at once.** In disposable sessions A and B, start a
   turn in A, switch to B, then start a turn in B. Pass: both streams stay
   independent; output never paints into the wrong log (JAG-168); both appear in
   probe B.
8. **Big observation (offload).** → a command with >6 KB output. Pass: the model
   gets a head+tail preview + a `FULL OUTPUT FILE: data/offload/<sid>/…` reference;
   nothing is truncated in the file (JAG-181).
9. **Approval gate.** → a `required` tool (e.g. `fs.write`). Pass: an inline
   Approve card appears, the turn does NOT freeze (bounded wait), and approving
   re-runs it. Watch: `pending`/`denied`/`executed` handling.
10. **Delete a session with artifacts.** → delete a session that has a graph /
    edits / offload. Pass: all artifacts removed (100ee2ae6adc), UI drops the dead id, no
    404 churn afterwards (JAG-189/JAG-190).
11. **Slash commands / skills.** Use MCP controls for the `/` palette and a skill read.
    Pass: no raw JSON reaches the chat and the command is parsed, not sent as text.
12. **Model / provider swap + context meter.** → change model, run a turn. Pass:
    the `ctx` meter grows with real `prompt_tokens` and never lies (JAG-98/172).
13. **Responsive / small viewport.** → `resize_page` narrow. Pass: rail and panels
    collapse sanely, the composer row stays aligned (JAG-188).

---

## 5. Smells — the instant "something is wrong" tells

- Cards on screen but missing from `tool_cards` in the session JSON → live-only,
  will vanish on reload.
- `hidden_* > 0` in probe A → content trapped in a collapsed node.
- Console `400/404/500`, or the same `/api/status` poll erroring → endpoint/poll bug.
- `ctx` meter not growing after tool calls → observations not persisted to the prompt.
- A reply that is a PROMISE ("Procedo con…") with no tool run → act-don't-announce broke.
- The same tool card appearing twice → reload/live duplication.
- Output from session A in session B's log → cross-session bleed.
- Any raw `{"action": ...}` JSON visible in a chat bubble → JSON-leak guard broke.

---

## 6. Rules of thumb (being smart about it)

- **Reproduce through the actual UI**: fill the composer and click Send with DevTools
  MCP, or select `.sess[data-sid="…"]`. It exercises the real wiring; internal
  shortcuts can hide integration defects.
- **Measure before and after**, and report the numbers (cards, nodes, `active`).
- **Prefer a scripted async probe** that triggers + waits + measures in one call
  (fewer round-trips, no races): `const sleep=ms=>new Promise(r=>setTimeout(r,ms));`.
- **Read the artifact, not just the screen**: the session JSON is the ground truth
  for what was persisted vs merely streamed.
- **One scenario per probe**; if it fails, capture the decisive line (status, count,
  reason) and stop — do not pile on.
- **Clean up** throwaway sessions and stop stray turns (`POST /api/chat/abort`).

---

## 7. Regression invariants (keep these true)

- Exactly one `done` per turn; a reply is ALWAYS persisted (never an orphan user turn).
- The model's todo list is the single plan; `done` requires evidence.
- A new user message can always supersede a stale plan (no forced hijack).
- The subagent action is reachable from the model and returns its summary.
- Reload reconstructs the FULL turn (cards + injects + replies + nodes), nothing hidden.
- No 404s for "not yet created" graph endpoints; no polling a deleted session.
- Switching sessions never interrupts a running turn and never bleeds state.
- Battery results are tree-bound and reused: a completed run whose summary records the
  same clean tree, the same selection (`sel=`) and no `tree_end` is replayed by
  `tests/battery.sh` instead of re-run (decision: `tests/battery_reuse.py`, pin
  e79f10bd7a49). Dirty trees, moved trees and `LONGRUN_BATTERY_NO_REUSE=1` always
  run fresh; a red is only adjudicable against the tree named in its summary.

---

## 7b. Pin authoring (the generic rules)

Pins break on deliberate changes when they freeze text instead of behaviour
(diagnosed 2027-01-01: at least 519 of 2161 pins were text-freeze; on
2027-01-02 all 784 lint-flagged pins were triaged — `docs/pin-triage.jsonl`,
class a/b/c/d per pin — and the lint became a GATE, so these rules govern
every NEW or re-derived pin):

- **Assert observable behaviour and outcomes** — a return value, a state
  transition, an HTTP response, a rendered structure. Never the exact text of
  source, prompts or UI labels, never a call shape, never membership in a
  hand-maintained central enumeration. Those belong in the quarantine lane
  (`# PIN-LANE: quarantine` header) and need a justification at repin time;
  full doctrine: `CODING_STANDARDS.md` §Acceptance pins.
- **One pin = one behaviour of one entity.** A pin that fails must name the
  single behaviour that broke.
- **A pin is environment-isolated.** Own throwaway dirs and fixtures only:
  no live host state, no operator data, no other session's files, no network
  or clock dependence the pin does not control.
- **A red pin on a deliberate change is suspect first.** Re-derive it from
  the behaviour it was meant to protect; never just re-freeze the new text.
  Re-pins go through `forge.py pins repin --accept` with a justification.
- **The lint is a gate.** A new or modified gate-lane pin in the text-freeze
  shape fails `scripts/check.sh` (and so preship): assert behaviour, or
  declare `# PIN-LANE: quarantine (text-freeze|enumeration-ratchet) — <reason>`
  and record the triage row in `docs/pin-triage.jsonl`.

## 8. The SELF-only live self-test prompt (Longrun testing ITSELF)

**Scope: SELF only — Longrun testing Longrun.** It is NOT a rule for other codebases in
other workspaces; there the operator's own rules apply.

The sections above test SURFACES. This one tests BEHAVIOUR: put the whole ORG under load in
one live session and read every byte of every chat. A green battery proves the code runs; it
says nothing about who the coordinator is, who may approve, or what a headless worker may do —
those only fail when the machine is DRIVEN. Origin: the 2026-12-06 live session (a team job
whose "you are the COORDINATOR" turn went to a WORKER, and whose workers could not run a single
read-only tool) — the battery was green the whole time.

**The prompt (copy-paste to a Longrun session, or to `forge.py chat`):**

> You are testing Longrun ITSELF. Run ONE live, end-to-end exercise and then audit it:
>
> 1. Create a small org: designate a LEAD and two WORKERS that report to the lead
>    (`reports_to`), form a team, and create a team job `mode=coordinator` whose coordinator is
>    the LEAD and whose members are the workers. Aim — a generic request that forces almost
>    every subsystem: *"Analyse the repository and write a short report: (1) count the Python
>    files under `src/`, (2) list the top-level modules under `src/longrun` and name the largest
>    file, (3) confirm the service responds. Write the result to `REPORT.md`."* Dispatch it.
> 2. Let it run. Do NOT stub the model; this is a real dispatch, watchable in the WebUI.
> 3. Then READ every chat: for the lead and for each worker, every user/assistant turn, every
>    TOOL call and its observation, and every HARNESS message (`nudge`, `observation`, `final`,
>    `forced-close-verify`, `report.audit`, `delegation`, `model-fallback`).
> 4. For each anomaly, name the defect with its evidence (session id, event, the exact bytes),
>    fix it in a SEPARATE git worktree, restart the app, and re-drive the SAME request.
>
> Answer with: the three sessions (lead/workers), what the LEAD planned, what EACH worker did,
> and every place where the chat or a harness message contradicted what actually happened.

**What to look for (each was a real defect on 2026-12-06):**

| Check | Healthy | Defect (what it looked like) |
| --- | --- | --- |
| Coordinator | the LEAD's session got the "you are the COORDINATOR" turn | a WORKER got it; the lead ran 0 turns (job named a coordinator not in `agents`) |
| Subjobs | one subjob per worker | a worker swallowed (became the coordinator) so another never got an assignment |
| Unattended tools | read-only tools run | `glob.list`/`self.tools`/read-only `shell` → `required` → `expired` (no operator to approve) |
| Plan turn | the lead records its plan and stops | the planning turn graded as a deliverable; a mutating call allowed |
| Convergence | the job reaches `done`/`partial` | a runaway that never converges (thousands of events) — abort and name the loop |
| Truth | banner statuses match reality | "router unreachable" while the model answers; a green that is not green |

**Never** finish before: the battery is 100% green on the fix, the app has been restarted on
that tree, and the operator can WATCH the fixed behaviour in the WebUI.

## 9. The single live session test (S1–S7) — the session/orchestrator protocol

> The generic live-test method for ANY change (gate, bounds, output table)
> has ONE home: the `livetest` core skill (`skills/core/livetest/SKILL.md`).
> This section is only its specialised protocol for session/orchestrator
> changes; do not generalise from it and do not copy it elsewhere.


**When:** after ANY change to session messaging, steering, jobs, the scheduler or peer
(`agentcall`) calls, BEFORE claiming it done. Pins and the battery are the PREREQUISITE for this
run, never its substitute: they prove the code runs; this proves the BEHAVIOUR on the real API
surface.

**Setup.** One dedicated FRESH session, `livetest-<YYYYMMDD-HHMM>`, never an operator session;
the cheapest routed model; deterministic tasks with known markers (`LT-<run>-<scenario>`). Drive
and observe from OUTSIDE the session (`/api/chat/live`, `/api/chat/steer`, `/api/chat/abort`,
`sessions.peek`) — the session under test never grades itself. Restart on the merged tree first
(`/api/diagnostics` 0/0/0/0).

**The scenarios (in order; each with a deliberate ~20 s slow step so a steer lands mid-turn, not
before or after it):**

| # | Scenario | Pass |
| --- | --- | --- |
| S1 | a message sent mid-turn does NOT abort it | the same run finishes A+B, zero abort |
| S2 | a `steer_redirect` during a slow step does not interrupt the step and applies at the NEXT step | the step completes; the redirect takes effect next; never retro-applied |
| S3 | only an explicit `stop` aborts | after a steer the turn is still running; after the abort it closes ≤10 s |
| S4 | a detached job leaves the session free and returns as a typed `handoff` the next turn integrates | session free during the job; the handoff arrives as an event, never a fake user bubble |
| S5 | an `agentcall` peer is readable, steerable and stoppable by its caller WHILE running | the read returns the real state; the steer changes the marker; the stop lands ≤10 s — all from the caller |
| S6 | a routine fires a fresh run and hands off to its origin session without interrupting it | a separate run; the origin is not interrupted; the handoff is delivered (if fired manually instead of by clock, report the clock path as unproven) |
| S7 | the repeat-success guard steers a repeated call without killing the turn (regression) | the turn survives the repetition |

**Verdict table — one row per changed item, never a global "done":** DONE (worked and was seen
in this run) / VERIFIED (live evidence: run_id, marker, timestamp) / REMAINS (skipped or
ambiguous — stated as such, never "probably ok").

**Stall rule.** Check progress on the live stream every 30 s; two consecutive checks with no new
events and no tool running → `POST /api/chat/abort`, read the partial state, mark the scenario
FAILED (stall), move on. Never re-send inside a blocked turn; a timeout is a FAIL, not a retry.

**Bounds.** ≤15 min wall-clock, ≤6 mother-session turns. Keep the `livetest-…` session afterwards
(never clear it); open an autodebug entry for every FAIL. The test is valid for the commit it ran
on.
