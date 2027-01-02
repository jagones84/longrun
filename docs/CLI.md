# Longrun CLI — `forge.py`

> Verified 2026-11-18: structure current (thin stdlib client over `/api/*`,
> same surface as WebUI). If a command 404s, §3 is stale — fix it same-commit.
> Behavioural proof: `tests/acceptance/e1bc47d8e723_cli_command_cases.py` (67 cases,
> handlers driven with `req` stubbed).

Command the harness from the terminal. `forge.py` is a thin, **stdlib-only** client
over the *same* REST API the WebUI and the mobile app use: it duplicates **no**
harness logic, it just calls `/api/*` and prints the result. If a command exists in
the UI, its endpoint is reachable from here.

---

## 0. How to use this document as a skill

Read this section if you are an agent (or a person) landing in Longrun with no
context. It is the order you act in, not another command list; §2 stays the
manual.

### 0.1 The one fact that unlocks everything

**An agent IS a session.** The org chart's `AX` is a *handle*; the session id is
the *address*. Every chat verb targets a session, so `--session A50` and
`--session 0e13bdb23c5b` now reach the same transcript (the CLI resolves `AX` for
you, §2). Everything the CLI writes is the same store the WebUI renders: a turn you
send from here appears in that agent's chat, with its tool cards, on reload.

### 0.2 The loop: find → talk → watch → inspect → act

| You want to | Run | What you get |
|---|---|---|
| see the org chart and each agent's session | `agents ls` | `AX  name  role  session  model  -> reports-to` |
| talk to one agent | `chat "…" --session A50` | the reply; `session:` printed; the CLI remembers it |
| **watch it work, live** | `chat "…" --session A50 --stream` | the model's text **and** the flow: `→ tool args`, `← result`, `[harness:…]`, `[approval]`, `[plan]`, `[verify]` |
| follow a turn that was started elsewhere (WebUI, a job, a routine) | §4.2 `/api/chat/live` + `/api/chat/attach` | the same event stream, replayed from the durable log |
| reconstruct a finished turn | `sessions history A50 --full` | every message untruncated + every card with args/exit/result/thought |
| see the raw event ledger of a session | `events --session A50 --kind tool.result --limit 50` | one line per event, newest first |
| know why a turn failed | `sessions tree A50` | stage→step tree, first failed step, its reason |
| know what the model actually sees | `context show --session A50` | tokens, `pct`, the assembled context |
| start a job / release a wave / approve | `jobs new … --to A54`, `jobs run J12`, `jobs wake`, `approvals ls/approve` | §2 |

### 0.3 The three things that must appear in the WebUI

1. **A turn**: `chat` writes to the session you named; open that agent's chat and
   reload — the transcript is the same file the WebUI reads.
2. **A team job**: `jobs new` + `jobs run` create the `J<n>` row the Control deck's
   Jobs panel lists (scoped to the session by `agents`/`coordinator`). In-chat Session
   Jobs (`SJ<n>`) are a different object: they never appear as team rows and are read
   with `self.sj` / `GET /api/sessions/<sid>/sj`.
3. **A document**: `docs plan|spec` write under the session's workspace and lock
   the session; `docs approve` / `docs implement` are the two decisions the
   composer bar shows.

If a surface looks stale, the page's shell fingerprint changed: accept the reload
banner instead of re-sending the command.

### 0.4 Guard rails (they cost real work if ignored)

* **Never wrap `chat` in `timeout`** — the socket is the turn's lifeline; closing it
  aborts the turn server-side (§2).
* **Check `context show --session <SID>` `pct` before a long brief**; above ~10%
  compact first (`context compact --session <SID>`), or the brief competes with the
  transcript it is meant to steer.
* **Restart only when idle** (`GET /api/chat/live` = `{"active": []}` **and**
  `GET /api/tools/running` = `{"running": []}`), then `systemctl --user restart longrun`.
  **Then prove the new code is the running code**: `ActiveEnterTimestamp` must be newer than
  the newest `src/`/`webui/` mtime. Any edit after the restart voids it — restart again.
  Full procedure: project rules §"The testing head verifies ONLY what it can reach — check
  before you dispatch". Canonical update sequence (pull → restart-needed? → idle-proof
  → restart → proof-live): [`docs/UPDATING.md`](UPDATING.md).
  A CLI change needs no restart — it is a client, not the service.
* **Never invent ids.** `AX` from `agents ls`, `JN` from `jobs ls`, `SID` from
  `sessions ls`; an unknown one fails loudly instead of creating a row.

### 0.5 What this document cannot prove

It drives the backend, so it proves *data and control*. It does not prove *rendering*:
a screenshot + `getComputedStyle` through the browser is a separate act (project
rules §"Testing the WebUI live"). Say which of the two you did.

---

## 0.9 TL;DR

```bash
cd /path/to/longrun                                # your clone, wherever it lives
export LONGRUN_URL=http://127.0.0.1:8790          # default already
export LONGRUN_TOKEN=$(grep '^LONGRUN_TOKEN=' ~/.longrun/config/env | cut -d= -f2)
python3 forge.py --help
```

* **Data commands** print pretty JSON (or aligned tables for `ls` commands).
* **Streaming commands** print live text: `chat --stream` (text **and** the render
  flow: tool calls, results, harness injects, approvals, plan/verify notes),
  `agent`, `feed`, `blackboard watch`, `swarm` finishes with a summary.
* The token is **never** stored in the repo; it lives in `~/.longrun/config/env`.
* **Testing the CLI against a live service:** §6 is the one recipe — every session +
  document verb, on a throwaway pointer and workspace, failing loudly on the first red.

---

## 1. Prerequisites

1. The server must be running (`./run.sh`, or `.\run.ps1` on Windows).
2. If the server requires a token (`--token ...`), export `LONGRUN_TOKEN`.
3. `forge.py` uses only the Python standard library (no `pip install`).

Exit codes: `0` success; `1` when chat/plan/history/roles show return `{"error": ...}`;
`2` when a `'<json>'` argument is malformed.

---

## 2. Command reference

Legend: `[x]` = optional, `<x>` = required, `A | B` = alternatives.

### Chat & agent

| Command | Endpoint | Notes |
|---|---|---|
| `chat "msg" [--session ID|AX] [--model ALIAS] [--stream] [--new]` | `POST /api/chat` (or `SSE /api/chat/stream`) | no `--session`: this CLI's CURRENT session (printed as `session: ID`); an agent id (`A50`) resolves to that agent's session — an UNKNOWN `AX` exits 1 instead of creating a row; `--new` forces a fresh one |
| `agent "goal" [--max-steps N] [--model ALIAS]` | `SSE /api/agent/run` | tool-enabled loop, iterations printed |
| `control pause\|resume\|abort RUN_ID` | `POST /api/agent/control` | stop/pause a running agent |
| `control steer RUN_ID --message "…" [--kind steer_add\|steer_redirect]` | `POST /api/agent/control` | inject a typed steer at the run's next step (works for a session-less subagent) |

```bash
python3 forge.py chat "spiega questo repo" --session demo
python3 forge.py chat "ping" --stream          # lands in the current session, id printed
python3 forge.py agent "trova e correggi un typo nel README" --max-steps 4
python3 forge.py control abort run_abc123
```

**The current session.** The CLI remembers one session per machine
(`data/cli_session.json`, override with `LONGRUN_CLI_STATE`). `sessions new` and
`sessions fork` set it, `sessions use ID` switches it, `sessions current` prints it and `sessions ls` marks
it with `*`. A `chat` without `--session` uses it, and every chat prints the id it
wrote to — so a turn can never land in an anonymous row again. Without a stored
session, a bare `chat` creates one and adopts its id (as before); `--new` keeps the
old one-shot behaviour explicitly.

**Identify yourself INSIDE the message you send.** Anyone who uses a session to send
a message — an agent, a subagent, `agentcall`, a job notice, a harness/restart
injection, the REMAINS loop — SHALL name itself in the message TEXT itself, not only in
the message metadata (`sender` / `sender_session` / `subjob`): the receiving transcript
is read by a model and by the operator, and neither can see a field the text does not
carry. A turn whose text does not say who wrote it is indistinguishable from one the
operator typed himself, so the WebUI paints it as his own and the operator cannot tell
who addressed him. ONE line is enough — e.g. `[harness] [tasks] job J5 FINISHED — …`,
`Delegation from AX (Telegram) — subjob J5.1`, `[handoff from <session-id>] …` — give it
the named sender the harness already has for that door, never an invented one.

**`chat` waits for the turn, however long it runs** (up to 6 h). The client socket
is the turn's lifeline: if it closes, the server's `watch_client` aborts the turn
(measured 2026-11-16 20:48:37 — a 5-minute CLI timeout killed a live turn). So do not
wrap `chat` in `timeout 60`; use `--stream` when you want to watch progress, or
`control abort` when you mean to stop one.

### Paperclip adapter (child process)

| Command | Endpoint | Notes |
|---|---|---|
| `paperclip-bot` | `POST /api/agent/run/stream` + `GET /api/agent/runs/<id>` | Paperclip's external adapter spawns this; **not** an operator command |

`paperclip-bot` is the child process Paperclip's Longrun adapter starts:

```bash
python forge.py paperclip-bot     # one invocation JSON on stdin, NDJSON frames on stdout
```

* **stdin** — one object with schema `longrun.paperclip.invocation.v1`
  (`goal`, `paperclip_run_id`, `agent_id`, `company_id`, optional `task_id`,
  `model`, `max_steps`, `session_id`).
* **stdout** — one protocol frame per line, schema
  `longrun.paperclip.event.v1`, strictly increasing `seq`; the allowlist is
  `longrun.run.started`, `longrun.run.progress`, `longrun.run.completed`,
  `longrun.run.failed`, `longrun.run.cancelled`. Reasoning, raw observations,
  tool arguments, and credentials are never emitted.
* **environment** — `LONGRUN_URL` and `LONGRUN_TOKEN` only; never argv or stdin.
* **exit codes** — `0` only for a corroborated `completed` run, `1` for anything
  else (incomplete, failed, indeterminate, rejected input), `130` after
  SIGINT/SIGTERM (the known run id is aborted first).

See `integrations/paperclip/README.md` for the adapter install and configuration.

### Metaharness paperclip: an external harness is a provider

An already installed external harness (Claude Code, Codex CLI, OpenClaw,
Hermes, Trae, Longrun itself — see `HARNESS_PATH.md`) is offered as a
**provider with `kind: harness`** in the model catalogue. Pick `claude-code`
(or `codex`) as a session's model — in the WebUI model menu, or with
`sessions fork … --model claude-code` — and every turn of that session runs on
the harness binary instead of the in-process LLM. There is **no dedicated CLI
verb**: the model pick IS the wiring. The binary authenticates with its OWN
account/login, so no Longrun provider key is needed. The harness keeps its own
conversation; Longrun stores its session id per session and resumes it on the
next turn. The driver table (which argv/flags each binary matches, plus its
resume shape) is `config/harness.yaml`.

```bash
python3 forge.py sessions fork 4f503dc92a29 --model claude-code   # this session's turns run on the harness
```

### Sessions & history

| Command | Endpoint |
|---|---|
| `sessions ls` | `GET /api/sessions` |
| `sessions new "title" [--workspace DIR]` | `POST /api/sessions` (or `GET /api/sessions/new?workspace=…` when a folder is named) |
| `sessions fork ID [--at N] [--title T] [--model M] [--workspace DIR]` | `POST /api/sessions/<id>/fork` (new session with `messages[:N]`; the source is untouched; the reply carries `replay` — `transcript-only`, `unverified-effects` or `effects-not-restored`, plus the workspace `head`/`dirty`) |
| `sessions use ID` | `GET /api/history?session=ID` (validates, then remembers) |
| `sessions current` | — (the local pointer) |
| `sessions rm ID` | `DELETE /api/sessions/<id>` |
| `sessions history [ID|AX] [--full]` | `GET /api/history?session=ID` (ID omitted → current; `--full` = every message untruncated + every tool card with args/exit/result/thought) |
| `sessions card HANDLE` | `GET /api/history?session=<current>&card=<handle>` (ONE tool card by the handle the compacted manifest prints: `#id`, or `t<ms>` for a card persisted before ids) |
| `sessions counterfactual HANDLE --arg k=v` | `POST /api/sessions/<id>/counterfactual` (change ONE argument of a recorded **read-only** call, re-execute it through the same gate, report `same-observation` / `different-observation`; a mutating card is refused. The answer also **synthesizes the repair** the moved fact implies — `fail->ok` names the key from → to, and `fail->fail` / `ok->ok` / `ok->fail` say why the flip is not a repair) |
| `sessions model-counterfactual INDEX --content "text"` | `POST /api/sessions/<id>/counterfactual/model` (replace ONE stored message's CONTENT, re-ask the session's model, report `same-action` / `different-action` / `no-action`; nothing executes, one model call; INDEX is the `#N` from `sessions history` or a negative offset, `-1` = the last intervenable message — see below) |
| `sessions counterfactual-chain '[{"handle":"#a","change":{…}}, …]'` | `POST /api/sessions/<id>/counterfactual/chain` (CausalFlow causal score over a **chain** of recorded steps: each entry replayed like a single counterfactual, then aggregated into a responsibility ranking — `single-culprit` names the one step that alone flips the outcome, `multiple-sufficient` says several do and there is no unique cause, `no-single-culprit` says no single fact explains it. Bounded at 12 steps) |
| `sessions graph [ID]` | `GET /api/sessions/<id>/graph` |
| `sessions tree [ID]` | `GET /api/sessions/<id>/trace-tree` |
| `sessions reset ID` | `POST /api/sessions/<id>/graph/reset` |

```bash
python3 forge.py sessions ls
python3 forge.py sessions new "probe docs" --workspace /tmp/lr-probe   # becomes current
python3 forge.py sessions current
python3 forge.py sessions history              # no id: the current session
python3 forge.py sessions card 3f2a91c4        # one tool card by its manifest handle
python3 forge.py sessions counterfactual 3f2a91c4 --arg path=README.md   # one fact changed
python3 forge.py sessions model-counterfactual 211 --content '[harness] exit=124 timed out'
python3 forge.py sessions fork 4f503dc92a29 --at 12 --model gpt-local   # A/B arm
python3 forge.py sessions use 4f503dc92a29
python3 forge.py sessions tree                 # stage→step tree + the first failed step
python3 forge.py sessions rm 4f503dc92a29
python3 forge.py sessions reset my-session      # clears the persistent task list
python3 forge.py sessions audits 4f503dc92a29   # tamper-check the per-session audit ledgers
```

**`model-counterfactual`: what INDEX means, and what comes back.** A positive
INDEX is the 0-based position printed by `sessions history`. A negative INDEX
counts INTERVENABLE messages from the end — `-1` is the last message an
intervention can target, `-2` the one before it — and an offset past the
available ones is refused with how many exist (`-1 .. -N`). An intervenable
message is a text USER message — an observation or a nudge — whose successor is
the assistant's recorded reply. The final message, and any message without a
recorded assistant successor, is refused, because there is nothing to compare
the replayed action against; so is an assistant message (editing the model's own
reply is history editing, not an intervention on its input), a structured-content
message, and an unchanged replacement.

Three verdicts: `same-action` (same tool and arguments), `different-action`
(named in `moved`) and `no-action` (neither reply carried a tool action — a plain
answer on both sides). The JSON body carries: `ok`, `status`, `session`, `index`,
`model`, `fidelity` (`transcript+live-system` or `transcript-window+live-system`),
`caveat`, `dropped`, `first`, `original`, `replacement`, `recorded_action`,
`replayed_action`, `compare`, `usage`, `recorded_reply`, `replayed_reply`, `think`.
A refused plan returns `ok: false` with `status`, `error` and, when a plan was
built, `plan`. A provider failure is `status: 502` with `error` and `model`.

### Documents (`/plan` and `/spec`)

The reviewed **document** behind the plan/spec bar — not the task graph of the
section below. `plan`/`spec` write the markdown, record it on the session and
lock the session. `--session ID` is optional: it defaults to the CLI's current
session.

There are **two decisions**: `approve` accepts the CONTENT (the session stays
locked), `implement` authorises the IMPLEMENTATION and opens the write gate. A
spec can be approved without authorising its implementation.

| Command | Endpoint |
|---|---|
| `docs status [--session ID]` | `GET /api/docs?session=ID` |
| `docs plan "request" [--session ID]` | `POST /api/docs/plan` (origin `cli`: document only) |
| `docs spec "request" [--session ID]` | `POST /api/docs/spec` (origin `cli`: document only) |
| `docs approve [--implement] [--session ID]` | `POST /api/docs/approve` (`--implement` also opens the gate) |
| `docs implement [--session ID]` | `POST /api/docs/implement` (the bar's ▶; requires an approved document) |
| `docs reject [--session ID]` | `POST /api/docs/reject` |
| `docs unlock [--session ID]` | `POST /api/docs/unlock` (release the gate and forget the record; the file stays) |

**The CLI inherits the server's policy and cannot change it.** With
`approvals.mode=full` the server auto-approves the document as it is created; the
"auto-approve plans and specs" checkbox (`approvals.auto_implement_documents`)
additionally authorises the implementation — but only for a request that ASKED to
implement, i.e. the agent's `docs` tool. The composer's `/plan`·`/spec` and the
CLI never implement, so with `full`+checkbox they still land `approved` with the
gate closed. There is **no CLI verb that writes the policy**: `POST /api/tools`
and `POST /api/settings` refuse a body that carries a `session`/`run_id` (a turn's
call is never an operator act) and publish every accepted change as
`policy.changed`. There is ONE token — the API bearer in `.env` — and the
**permission layer** is the control: `fs.read`/`fs.write`/`fs.edit` hard-deny the
env file, `shell.exec` hard-denies reading it (`cat`, `grep`, …) and reaching the
control API (`curl …/api/tools|settings|docs|fs|edits`). Honest limit: that is a
set of hard denies, not a sandbox.

```bash
SID=$(python3 forge.py sessions new "docs probe" --workspace /tmp/lr-probe | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
python3 forge.py docs plan "add a /health endpoint" --session "$SID"
python3 forge.py docs status                         # no --session: the current session
python3 forge.py docs approve                        # content only: still locked
python3 forge.py docs implement                      # ▶: the write gate opens
python3 forge.py chat "Reply with exactly PONG"      # same session, id printed
python3 forge.py docs unlock                         # bar gone, file kept
python3 forge.py sessions rm "$SID"
```

A document write refuses while a chat turn is running in that session
(`error: a chat turn is running…`, exit 1), and a second `docs plan|spec` for the
same session is refused while the first is still generating.


### Context (the token meter / compaction)

| Command | Endpoint |
|---|---|
| `context show [--session ID]` | `GET /api/context` |
| `context compact [--session ID]` | `POST /api/context/compact` |
| `context preview "msg" [--session ID]` | `POST /api/context/preview` |

```bash
python3 forge.py context show --session demo
python3 forge.py context compact --session demo     # model-generated summary (JAG-103)
python3 forge.py context preview "nuova domanda" --session demo
```

`context show` returns `tokens_used` (the model's REAL prompt size when known),
`estimate_tokens_used` (chars/4 proxy), `budget_tokens`, `auto_compact_pct`,
`auto_compact_target_pct`, `pct`, `over_threshold`, `over_budget`, `source`.
`context compact` shrinks the transcript to a fraction of its current size and
stores a summary — written by the model when `compaction.summarizer.mode=llm` (the
default), or the engine's mechanical merge when it is `extractive` (no model call);
the local merge is still the fallback if the router fails.

### Plan & tasks

The **plan** is the PER-SESSION persistent task graph (the same list the model
owns and re-receives every turn) — pass `--session ID` or you get the empty
default. **tasks** targets the legacy global `/api/tasks` board and is unrelated
to the per-session plan.

| Command | Endpoint |
|---|---|
| `plan show [--session ID]` | `GET /api/plan` |
| `plan generate "goal"` | `POST /api/plan/generate` |
| `plan toggle STEP_ID [--session ID]` | `POST /api/plan/toggle` |
| `plan set "goal" [--steps '<json>'] [--session ID]` | `POST /api/plan` |
| `tasks ls` | `GET /api/tasks` |
| `tasks add "title"` | `POST /api/tasks` |
| `tasks done ID` | `PATCH /api/tasks` |
| `tasks set ID STATUS` | `PATCH /api/tasks` (status: todo/doing/done) |

```bash
python3 forge.py plan show --session 48c6e90156c5    # this session's task graph
python3 forge.py plan generate "migliora la UI della WebUI"
python3 forge.py plan toggle n3 --session 48c6e90156c5
python3 forge.py tasks add "scrivere i test per la CLI"
python3 forge.py tasks set t_42 done
```

### Tools, approvals, hooks

| Command | Endpoint |
|---|---|
| `tools ls` | `GET /api/tools` |
| `tools call <tool> '<json-args>'` | `POST /api/tools/call` |
| `tools running` | `GET /api/tools/running` |
| `tools cancel JOB` | `POST /api/tools/cancel` |
| `approvals ls` | `GET /api/approvals` |
| `approvals show ID` | `GET /api/approvals/<id>` |
| `approvals approve\|deny ID` | `POST /api/approvals/<id>` |
| `hooks` | `GET /api/hooks` |
| `sandbox` | `GET /api/sandbox?force=1` |

```bash
python3 forge.py tools ls
python3 forge.py tools call shell.exec '{"command":"ls -la"}'
python3 forge.py approvals ls
python3 forge.py approvals approve ap_123
python3 forge.py approvals audit   # no FILE: refusal safety + completeness over the LIVE store
python3 forge.py hooks            # configured git/event hooks
python3 forge.py sandbox          # sandbox backend + isolation state (force probe)
```

### Docs guard (`forge docsguard`)

One local, report-only check over the **tracked** docs (no server, no token): the six
root docs, `docs/**/*.md` and `.github/**/*.md`. It resolves every relative link,
every `#anchor` (GitHub slug of a heading) and every `file://` target — the class of
breakage a moved checkout or a renamed heading produces silently. Fenced blocks and
inline code are skipped, so an example is not a claim; `CHANGELOG.md` and the
`benchmarks/`/`market/` fixtures are out of scope.

```bash
python3 forge.py docsguard      # {"verdict":"clean","stats":{"docs":23,"links":39,"anchors":33}}
```

Exit `0` clean, `1` any finding (`broken-link`, `missing-anchor`, `stale-absolute`,
each with file and line). The same check is pinned by
`tests/acceptance/acc5e2f4f085_docs_guard.py` and runs in CI; an **agent** reaches the same
function through the `harness` tool's `docsguard` action (`harness.docsguard`,
read-only, no approval gate), so a turn can verify the docs it just edited.

### Dreaming & prompt audit (`forge dreaming`, `forge promptaudit`)

Two local, report-only verbs (no server, no token), added 2026-12-17:

- `dreaming extract|reflect|consolidate FILE.json` — the Observer/Reflector
  checker over one JSON record (`{transcript:[...]}`, `{observations:[...]}`
  or `{session_logs:[...]}`), like every per-paper group. `dreaming run`
  (no file) is the LIVE pass: `memory/dreaming_runner.py` reads the real
  session store, digests it through those same actions via this CLI, and
  writes one report under `<data>/dreaming/` with shared learnings and
  PROPOSED operator-memory corrections — proposal-only, it never writes
  the operator memory itself.
- `promptaudit FILE.json` — the prompt anti-pattern audit over
  `{texts: {name: text}}` (or `{text: ...}`): imposed step-by-step,
  verification rituals, booster phrases, rigid format mandates and
  contradictory directive pairs, per current models. Findings exit `0`
  (report-only evidence for the skill-value review round); patterns are
  the checker module's constants and can be extended per run through the
  doc's `patterns`/`disabled` keys.

```bash
python3 forge.py dreaming run        # {"format":"longrun-dreaming-run/1","sessions":23,...}
python3 forge.py promptaudit /tmp/texts.json   # {"format":"longrun-prompt-audit/1","verdict":"findings",...}
```

### The autodebug register (`forge autodebug`)

One local, read-only verb (no server, no token), added 2026-12-17. The register at
`<data home>/autodebug/` was WRITE-ONLY — nothing under `src/` read it, so the janitor's round
cleared the OPEN queue while nothing measured whether a fix HELD. `forge autodebug` prints the
register's OWN model, and the janitor's round starts from it (the `autodebug` skill, Triage
step 1):

- the OPEN queue, already ordered by severity × occurrences;
- the REPEATS — an entry seen AFTER a fix closed the original: declared by the author with
  `repeat_of: <id>`, or a class-key overlap the reader names `suspected` (a pointer, never a
  claim);
- the `--FIXED` entries carrying no `pin:`/`pin_exempt:` — a close-protocol violation;
- the FAILURE-MODE distribution (the FIXED enum on each entry's `failure_mode:`; the dominant
  modes surface first — triage follows the dominant class, not the next stranger);
- the GRADUATION clusters — a failure CLASS (one `failure_mode` + class slug) recurring past
  `runtime.autodebug_graduation_threshold` is flagged `graduation: required` on each entry: it
  needs a DETERMINISTIC guard, not another LLM-handled instance;
- the MAINTENANCE metrics — opened / closed, mean-time-to-close (seconds), reopenings and the
  maintenance share of activity (janitor round sessions ÷ sessions active in the period);
- the per-day rounds (opened / closed / repeats) and a trend verdict that stays
  `not-enough-data` below 3 days of activity, so "better each round" is a number.

`path` overrides the directory; `--json` prints the raw report (`counts`, `open`, `closed`,
`repeats`, `failure_modes`, `graduations`, `maintenance`, `rounds`, `trend`, `findings`,
`strict`); `--strict` turns the read into the round's OWN gate — it exits `1` while any
`--FIXED` entry carries no `pin:`/`pin_exempt:`, pins a test id that resolves to NO file on
disk, or records a `prediction_outcome:` that is not `verified` (pending/refuted), or any entry
carries a `failure_mode:` outside the enum. Otherwise reports exit `0` — the read never writes,
renames or deletes a register file.

`--reverify` is the corpus re-verification (2026-12-31): it lists every `--FIXED` entry whose
`pin:` names a minted test; with `--run` it executes them through the project's isolated battery
runner (`tests/battery.sh`) and REOPENS IN PLACE (`status: open`, `occurrences` bumped,
`reopened_at:`/`reopen_reason:`) each entry whose pin FAILED — a fix that stopped holding comes
back to the open queue, never a rename (the data home is never moved). Bounded by
`runtime.autodebug_reverify_max_pins`; gated by `runtime.autodebug_reverify_enabled`. The
janitor round runs it as its closing step, then `--strict`.

```bash
python3 forge.py autodebug                  # the card for <data home>/autodebug
python3 forge.py autodebug --json           # {"format":"longrun-autodebug-register/1","counts":{...},...}
python3 forge.py autodebug --strict         # exit 1 if any --FIXED entry is unguarded/unproven
python3 forge.py autodebug --reverify       # list the --FIXED pins (dry plan)
python3 forge.py autodebug --reverify --run # re-run the pins; reopen the ones that fail
```

### The key-success-metrics rollup (`forge metrics`, `GET /api/metrics`)

One local, read-only verb (no server, no token), added 2026-12-31. The agentic-AI
map's metrics quadrant — task success rate, cost & latency per task, human escalation
rate and tool-call accuracy — was fully recorded on disk but nothing ROLLED IT UP:
the operator read the run ledger, goals, the HITL approval queue, the harness step
records and the priced cost ledger by hand. `forge metrics` (and `GET /api/metrics`)
turns them into one model over the last `--days` window (default
`runtime.metrics_window_days`):

- TASKS — `completed` (a run whose stored `failure_cause` is None, or a `completed`
  goal), `failed` (a classified `failure_cause`), `abandoned` (a run that ended with
  `interrupted`/`user_abort`, or a goal still `active`/`paused` in the window) and the
  `success_rate` = completed / (completed + failed);
- COST per task — the priced cost ledger's calls in the window (`usd_total`,
  `usd_per_completed`, `tasks_with_cost`);
- LATENCY per task — the run ledger's `duration_s` (mean, median, p50, p90, n);
- ESCALATIONS — the HITL approval records in the window (raised = every status except
  `auto_approved`, plus approved/denied/pending and `per_completed_task`);
- TOOL CALLS — the harness step records in the window (`calls`, `errors`, `error_rate`;
  a step with `ok` null is unknown, never an error);
- BY AGENT — the same subset split per agent/session label.

Every store is optional: an absent one is named under `sources` and its derived
numbers stay `n/a` (never a fabricated 0). `--json` prints the raw rollup dict.

```bash
python3 forge.py metrics              # the rollup card (last 7 days)
python3 forge.py metrics --days 30    # a wider window
python3 forge.py metrics --json       # {"window_days":7,"tasks":{...},"sources":{...},...}
```

### Operator audit docs (`harness-audit`, `evals-baseline`, `golden-answers`)

Three local, report-only operator docs (no server, no token): `harness-audit` (the per-paper
harness audit record), `evals-baseline` (the eval-baseline record) and `golden-answers`
(the golden set for agent answers: reference answers scored through answer grounding).
Each reads or updates one JSON file; the same surface is reachable as read-only
`harness` actions.

```bash
harness-audit audit FILE.json
evals-baseline check FILE.json     # or: update FILE.json
golden-answers load                # or: evaluate FILE.json
```

### Per-paper harness groups (`forge harness`)

The ~140 groups added from rounds 110–159 are all one shape: a JSON record in,
one deterministic verdict out. Their index is generated from the parser, not
hand-maintained:

```bash
python3 forge.py harness              # every group, its actions, and where its JSON goes
python3 forge.py harness recovery     # one group's own -h
python3 forge.py recovery adjudicate /tmp/record.json
```

- **Input**: `FILE` is a positional (or `value` where the parser keeps the path
  there — `skills value FILE.json`). `harness` prints which one a group uses.
- **Exit codes**: `0` clean/complete, `1` the checker's negative verdict, `2`
  bad or missing input, `3` not decidable (only the tri-state groups, e.g.
  `effects verify`).
- **FORMAT**: every result carries the module's own `format` string; the CLI
  refuses (exit 2) a result whose format does not match, so a renamed key cannot
  silently flip the exit code.

**`graph` — the one LIVE group in this family (round 169).** Its input is either a
census JSON or nothing at all, in which case it reads the running system:

```bash
python3 forge.py graph report        # the topology card + the census payload (LIVE)
python3 forge.py graph audit         # audit the LIVE census (exit 1 on a defect)
python3 forge.py graph audit /tmp/census.json
```

It joins the shipped graph checkers (`tool_graph`, `intent_audit`, `skill_cfi`,
`hypergraph_ke`): those each read ONE synthesized graph, while this reads the
*persisted* orchestration graphs (agents, teams, jobs + subjobs) as one census and
names an orphan edge, an undeclared `dep` cycle, or a dead blocker. The same census
is the `topology` field of `GET /api/orbit/constellation`.

**`refcheck` — the reference-integrity audit (round 174).** A second LIVE group in
this family; it reads the same three registries (through
`harness.graph_topology.sources`) and answers a different question — does every
reference to an agent id resolve?

```bash
python3 forge.py refcheck report     # the raw snapshot: {agents, jobs, teams} (LIVE)
python3 forge.py refcheck audit      # exit 1 when a job/team names a missing agent
python3 forge.py refcheck audit /tmp/registries.json
```

Where the graph census node-ifies every team member so a membership edge "has no
orphan", this check KNOWS the roster: deleting an agent FILTERS its id out of every
job and team silently (`orchestrate/jobs.scrub_agent`) and `jobs.create` accepts any
id, so a job can be born pointing at an agent that does not exist. The audit names a
`dangling-job-worker`, a `dangling-job-coordinator` and a `dangling-team-member`.

**`setup` — a LOCAL command in this family.** It runs on *your* machine, not the
server's: the workspace it touches is the caller's. `setup run PLAN.json
[--workspace DIR] [--state DIR] [--reuse]` executes the round-106 semantic setup
blocks (arXiv:2611.18443), printing one line per block and a cost line; `--reuse`
skips a block whose digest and pre-state match its checkpoint. `setup status` prints
where those checkpoints live (default `data/setup`).

**`constraint` — the candidate-harness anti-cheating audit (round 177).** A
report-only group in this family; where every other group reads a JSON record,
this one audits the candidate harness SOURCE — a `{files: {path: text}}` map,
exactly what a caller lifts before a merge. It names the integrity shortcuts a
HarnessDev-style benchmark forbids (arXiv:2609.01437): a hardcoded dev/test id,
an embedded answer or expected patch, a grader read, an evaluation-artifact
write, a hardcoded provider (base URL, key or model name), a decorative
(uncalled) symbol, a placeholder stub, and invocation-contract drift.

```bash
python3 forge.py constraint audit /tmp/candidate.json    # exit 1 on any shortcut
python3 forge.py constraint patterns /tmp/candidate.json # the lexical half only
python3 forge.py constraint symbols /tmp/candidate.json  # the uncalled symbols only
python3 forge.py constraint advise /tmp/profile.json     # remediation from a findings profile
```

A `violations` verdict exits `1`, `clean` exits `0`. The lexical rules are a
deterministic PROXY: a grader read through an alias, or a symbol used only
through a reflective `getattr`, is not seen.

### Runs & observability

| Command | Endpoint |
|---|---|
| `runs ls` | `GET /api/agent/runs` |
| `runs show RUN_ID` | `GET /api/agent/runs/<id>` |
| `runs summary` | `GET /api/runs` |
| `runs trace RUN_ID` | `GET /api/runs/<id>/trace` |
| `runs node RUN_ID '<json>'` | `POST /api/runs/<id>/graph/nodes` |
| `events [--since N] [--limit N]` | `GET /api/events` |
| `events --lineage ID [--depth N]` | `GET /api/events/<id>/lineage` (typed provenance chain) |
| `feed` | `SSE /api/feed` (loopback tail, live) |
| `status` | `GET /api/status` |
| `self` / `selfcheck` | `GET /api/self` / `GET /api/selfcheck` |
| `optimizer runs [N]` | — (local: the RSI optimizer's own audit trail, `optimizer_runs.jsonl`, newest last; the evolve loop writes it and nothing else surfaced it. `[]` when the optimizer never ran — a valid state, not an error) |

```bash
python3 forge.py runs summary
python3 forge.py runs trace 4f503dc92a29
python3 forge.py events --limit 20
python3 forge.py feed
python3 forge.py status           # service + router + model roster + telemetry
python3 forge.py self             # this process's own identity/capabilities
python3 forge.py selfcheck        # deterministic self-diagnosis
python3 forge.py optimizer runs 10   # the last 10 self-improvement runs the optimizer logged
```

### Models & providers

| Command | Endpoint |
|---|---|
| `models ls` | `GET /api/models` |
| `models ensure ALIAS` | `POST /api/model/ensure` (loads/switches, can take ~60s) |
| `providers` | `GET /api/providers` |

`models ls` prints the **local router roster** (`alias · LOADED/unloaded · Nk ctx`)
followed by the configured **providers** and their models (ref · context length).

```bash
python3 forge.py models ls
python3 forge.py models ensure qwen-3.8-27b-uncensored-q8
python3 forge.py providers
```

### Memory & blackboard

| Command | Endpoint |
|---|---|
| `memory store <kind> <content>` | `POST /api/memory` |
| `memory search "q" [--kind K] [--semantic] [--limit N]` | `GET /api/memory` |
| `memory forget <target>` | `DELETE /api/memory?target=` |
| `memory purge` | `POST /api/memory` (`{"action": "purge"}`) |
| `blackboard post <topic> <content> [--tags a,b]` | `POST /api/blackboard` |
| `blackboard get [--id I] [--topic T] [--limit N]` | `GET /api/blackboard` |
| `blackboard search "q" [--limit N]` | `GET /api/blackboard?query=` |
| `blackboard stats` | `GET /api/blackboard` |
| `blackboard watch` | `SSE /api/blackboard/watch` |

```bash
python3 forge.py memory store note "lo staging gira su 8790"
python3 forge.py memory search "porta staging" --semantic
python3 forge.py blackboard post idea "usare SQLite per i checkpoint" --tags db,arch
```

### Knowledge, research, index, embeddings

| Command | Endpoint | Notes |
|---|---|---|
| `knowledge status` | `GET /api/knowledge/status` | counts |
| `knowledge notebooks` | `GET /api/knowledge/notebooks` | id + name + sources |
| `knowledge create "name"` | `POST /api/knowledge/notebooks` | make a notebook |
| `knowledge add <url-or-ref> [--notebook NB]` | `POST /api/knowledge/sources` | fetch + index into NB |
| `knowledge search "q" [--notebook NB] [--limit N]` | `GET /api/knowledge/search` | lexical (+ vectors when configured) |
| `knowledge discover "q" [--limit N]` | `POST /api/knowledge/discover` | web candidates, pick before import |
| `knowledge import <url…> [--notebook NB]` | `POST /api/knowledge/import` | import chosen URLs |
| `knowledge research "q" [--notebook NB] [--depth shallow\|medium\|deep] [--limit N] [--max-rounds M]` | `POST /api/knowledge/research` | auto agent: search + fetch + summarise + import (the agent reaches the same engine as the tool `web.deep_search`) |
| `research ls` / `research active` / `research set <id>` | `GET`/`POST /api/research/model` | pick the research LLM |
| `index status` / `index build [--force]` / `index search "q"` | `GET /api/codebase/status`, `POST /api/codebase/build`, `GET /api/codebase/search` | the workspace code index |
| `embedding models` / `active` / `set <id>` / `add '<json>'` / `remove <id>` / `costs` / `cost-test` | `GET`/`POST /api/embedding/*` | embedding model catalogue + cost log (`cost-test` probes in-process) |

```bash
python3 forge.py knowledge notebooks
python3 forge.py knowledge research "llama.cpp server options" --depth shallow --limit 3
python3 forge.py research ls
python3 forge.py index status     # codebase index: files, chunks, last build
python3 forge.py index build --force
python3 forge.py index search "system_prompt" --limit 5
python3 forge.py embedding models # ids, dims, local-vs-paid, active model
python3 forge.py embedding costs   # spend log: total, by model, last 30 days
```

### Subagents, meta, swarm

The sender-identifies-itself rule for anything sent into a session (a `subagent`/`agentcall`
brief, a job notice, a steer) lives in §2 "Chat & agent": name yourself inside the message
text, not only in the metadata.

| Command | Endpoint |
|---|---|
| `subagent spawn "aim" [--max-steps N]` | `POST /api/subagent/spawn` |
| `subagent collect ID` | `POST /api/subagent/collect` |
| `subagent status [ID]` | `GET /api/subagent` |
| `meta run [--n-candidates N]` | `POST /api/meta` |
| `meta status` / `meta best` | `GET /api/meta` |
| `swarm "aim" [--n-workers N] [--max-steps N]` | `POST /api/swarm/run` |

```bash
python3 forge.py subagent spawn "riassumi il file X" --max-steps 3
python3 forge.py meta run --n-candidates 6
python3 forge.py swarm "progetta una CLI" --n-workers 4
```

### Teams, agents, jobs, routines, roles

The orchestration layer: designate sessions as **agents**, organise them into an
**org chart**, create **jobs** and dispatch them in dependency waves, schedule
**routines**, and give a session a **role**.

| Command | Endpoint |
|---|---|
| `agents ls` | `GET /api/agents/tree` |
| `agents new NAME [--role R] [--model M] [--reports-to AX]` | `POST /api/orbit/sessions` + `POST /api/agents` |
| `agents set AX [--name N] [--role R] [--model M] [--reports-to AX]` | `POST /api/agents` |
| `agents rm AX` | `DELETE /api/agents/<sid>` (blocked while it has reports) |
| `jobs ls` | `GET /api/jobs` |
| `jobs get JN` | `GET /api/jobs/<id>` |
| `jobs new "aim" [--to AX] [--blocked-by JN,JN] [--agents AX,AX] [--coordinator AX] [--deps '{"A69":["A68"]}'] [--mode m] [--labels a,b] [--priority 0-4]` | `POST /api/jobs` |
| `jobs set JN [--aim TEXT] [--labels a,b] [--priority 0-4]` | `PATCH /api/jobs` (edit an issue in place; 55e40a9f2961) |
| `jobs run JN` | `POST /api/jobs/<id>/dispatch` (coordinator + workers, dependency waves) |
| `jobs comment JN --text "…" [--author NAME]` | `POST /api/jobs/<id>/comment` (append to an issue's thread; e5e95e78dede) |
| `jobs wake` | `POST /api/jobs/wake` (release blocked jobs whose blockers are done) |
| `jobs prune [--days N]` | `POST /api/jobs/prune` (retention sweep — FINISHED jobs `done`/`partial`/`error` only, at any age when the whole crew is gone; `--days N` overrides `jobs.retention_days`, `0` = no age rule) |
| `routines ls` | `GET /api/routines` |
| `routines new "aim" --agent AX [--every N]` | `POST /api/routines` |
| `routines enable RID` / `routines disable RID` | `POST /api/routines/<id>/<action>` |
| `routines rm RID` | `DELETE /api/routines/<id>` |
| `webhooks ls` | `GET /api/webhooks` |
| `webhooks new ID --agent AX [--mode run\|observe\|triage] [--aim T] [--event-field F] [--match-any a,b] [--disabled]` | `POST /api/webhooks` (the secret is returned ONCE) |
| `webhooks rm ID` | `DELETE /api/webhooks/<id>` |
| `webhooks deliveries ID [--limit N]` | `GET /api/webhooks/<id>/deliveries` |
| `webhooks rotate ID` | `POST /api/webhooks/<id>/rotate` |
| `webhooks enable ID` / `webhooks disable ID` | `POST /api/webhooks` (the panel's pause/enable: the stored inlet is re-posted with `enabled` flipped) |
| `teams ls` | `GET /api/teams` |
| `teams get TID` | `GET /api/teams/<id>` |
| `teams new "name" [--symbol S] [--color C] [--description D]` | `POST /api/teams` |
| `teams set TID [--name/--symbol/--color/--description/--regen]` | `POST /api/teams/<id>` |
| `teams rm TID` | `DELETE /api/teams/<id>` |
| `teams add TID --agent AX` / `teams remove TID --agent AX` | `POST /api/teams/<id>/members` |
| `teams models TID [--lead M] [--member M] [--slots N]` | `POST /api/teams/<id>/models` |
| `teams bulk TID reset\|compact\|drop-old-plans\|delete-sessions` | `POST /api/teams/<id>/<action>` |
| `roles show --session SID` | `GET /api/roles?session=` |
| `roles set --session SID [--text T]` | `POST /api/roles` (no `--text` reads stdin) |
| `roles clear --session SID` | `POST /api/roles {text:""}` |
| `roles reset --session SID` | `DELETE /api/roles?session=` |
| `rules show [--session SID]` | `GET /api/rules?session=` (state + the read-only `audit`) |
| `rules audit [--session SID]` | `GET /api/rules?session=` (prints only the `audit` block — the rules doctor) |
| `rules save --scope global\|project [--session SID] [--content T]` | `POST /api/rules {scope, content}` (no `--content` reads stdin) |
| `rules apply PATH --on\|--off [--session SID]` | `POST /api/rules {path, always_apply}` |
| `goal show --session SID` | `GET /api/goal?session=` (the Active-goal bar's twin) |
| `goal start --session SID --objective "…"` | `POST /api/goal {action:start}` |
| `goal pause SID` / `goal resume SID` / `goal delete SID` | `POST /api/goal {action:pause\|resume\|delete}` |
| `goal edit SID --objective "…"` / `goal verify SID [--model M] [--judge J]` | `POST /api/goal {action:edit\|verify}` |
| `costs [show\|refresh\|reset] [--session SID] [--tail N]` | `GET /api/costs?session=`, `POST /api/costs/refresh\|reset` (the Cost panel's twin) |
| `artifacts [--session SID] [--kind K] [--q TEXT] [--scope journal\|workspace\|sessions] [--limit N]` | `GET /api/artifacts` (the MyArtifacts page's twin) |
| `git repos\|status\|branches [--session SID] [--repo ROOT]` | `GET /api/git/repos\|status\|branches` (the Source Control panel's twin) |
| `git diff [--session SID] [--repo ROOT] [--path F] [--staged] [--sha SHA]` | `GET /api/git/diff` |
| `git log\|tags [--session SID] [--repo ROOT] [--limit N]` | `GET /api/git/log\|tags` |
| `git stage PATHS... [--session SID] [--repo ROOT] [--unstage]` | `POST /api/git/stage {paths, unstage?}` |
| `git discard PATHS... [--session SID] [--repo ROOT]` | `POST /api/git/discard {paths}` |
| `git commit --message "…" [--session SID] [--repo ROOT]` | `POST /api/git/commit {message}` |
| `git amend [--message "…"] [--session SID] [--repo ROOT]` | `POST /api/git/amend` |
| `git switch --name B [--create] [--session SID] [--repo ROOT]` | `POST /api/git/switch {name, create?}` |
| `git fetch\|pull\|sync [--session SID] [--repo ROOT]` | `POST /api/git/fetch\|pull\|sync` |
| `git push [--set-upstream] [--session SID] [--repo ROOT]` | `POST /api/git/push {set_upstream?}` |
| `git branch-create --name B [--base REF]` | `POST /api/git/branch {action:create}` |
| `git branch-delete --name B [--force]` | `POST /api/git/branch {action:delete}` |
| `git branch-rename --name B --new-name C` | `POST /api/git/branch {action:rename}` |
| `git worktree-add --name B [--path P] [--base REF]` | `POST /api/git/worktree {action:add}` |
| `git worktree-remove --path P [--force]` | `POST /api/git/worktree {action:remove}` |
| `git worktree-prune` | `POST /api/git/worktree {action:prune}` |
| `git worktree-lock --path P [--reason R]` | `POST /api/git/worktree {action:lock}` |
| `git worktree-unlock --path P` | `POST /api/git/worktree {action:unlock}` |
| `git fork [--base REF] [--name B] [--path P]` | `POST /api/git/fork` |
| `git tag-create --name T [--ref R] [--message M] [--force]` | `POST /api/git/tag {action:create}` |
| `git tag-delete --name T` | `POST /api/git/tag {action:delete}` |
| `git tag-push [--name T] [--remote R]` | `POST /api/git/tag {action:push}` |
| `git cherry-pick --sha S` | `POST /api/git/cherry-pick` |
| `git revert --sha S [--no-commit]` | `POST /api/git/revert` |
| `git reset --ref R [--mode soft\|mixed\|hard] [--force]` | `POST /api/git/reset` |
| `git history` / `git conflicts` | `GET /api/git/history` (any cherry-pick/revert/merge/rebase left mid-flight — `in_progress`, unmerged files, one-line `summary`) |
| `git history-abort` | `POST /api/git/history` (abort the in-progress operation) |
| `worktrees` | `git.worktrees` / `repogit.worktrees_report` — the ownership table (owner/liveness/dirty/drift); liveness asks the server's `GET /api/chat/live`, then the durable turn record (`inflight`), so a CLI never reads "nobody works" while a turn is in flight |
| `workspace show [--session SID]` | `GET /api/workspace` (the resolved folder + the global default) |
| `workspace set PATH [--session SID]` | `POST /api/workspace {path}` (with `--session`: link to it; without: the global default) |
| `fs ls [PATH] [--session SID]` / `fs dirs [PATH] [--session SID]` | `GET /api/fs/list` / `GET /api/fs/dirs` (the file tree's twin) |
| `fs find TERM [--kind dir\|file\|any] [--limit N] [--session SID]` | `GET /api/fs/find` |
| `fs read PATH [--session SID]` | `GET /api/fs/read` (text; binary files report `binary:true`) |
| `fs write PATH [--content T] [--session SID]` | `POST /api/fs/write` (overwrite-only; no `--content` reads stdin; the editor dock's twin) |
| `improve ls` / `improve show` | `GET /api/improve` (proposals) / `GET /api/improvement` (the aggregated "what changed" view) — the Improvement panel's twin |
| `improve approve ID` / `improve deny ID` | `POST /api/improve {id, decision}` |
| `improve review [--limit N] [--model M]` | `POST /api/improvement/review` (spends a model call — the panel's "Run review") |
| `improve review-apply [--limit N]` | `POST /api/improvement/review/apply` (memory-only, idempotent verdict application; `--limit` sets min confidence) |
| `edits ls [--session SID]` | `GET /api/edits` (per-file +N/-M summary of the changes an agent made) |
| `edits diff PATH [--ts TS] [--session SID]` | `GET /api/edits/diff` (aligned before/after rows for one file) |
| `edits approve [PATH] [--session SID]` | `POST /api/edits/approve` (keep the files, drop the pending diff) |
| `edits reject [PATH] [--session SID]` | `POST /api/edits/reject` (restore the pre-image — the file-change reviewer's twin) |
| `diagnostics [--session SID] [--model M]` | `GET /api/diagnostics` (config errors/warnings + the actionable issues — the Settings → Diagnostics panel's twin) |
| `health` | `GET /api/health` (the full health report — probes, parts, llm, host; names WHY the service is `degraded`) |
| `threads [--session SID]` | `GET /api/threads` (a session's chat turns grouped into named threads — the WebUI thread picker's twin) |
| `architect [status\|reports\|writes] [--session SID] [--limit N]` | `GET /api/architect/status` / `/reports` / `/writes` (the Architect's system session, whether a session holds the exclusive-tool privilege `allow_architect`, and the automation ledger) |
| `architect access SESSION on\|off` | `POST /api/architect/access {session, allow_architect}` (grant/revoke the exclusive-tool privilege — the Architect panel's twin) |

`jobs …` is the **team-job** surface (`J<n>`, `data/jobs.json`). In-chat Session Jobs
(`SJ<n>`) are a different object: read them with `self.sj` or
`GET /api/sessions/<sid>/sj`; they are never dispatched and die with the session.

`teams …` is the **org chart** (`T<n>`, a named group of agents — JAG-339): the CLI twin of the
Control deck's team panel. The per-paper safety-spec checker is a separate command, `teamsafety`.

```bash
python3 forge.py agents ls
python3 forge.py agents new "Docs Lead" --role "owns the docs site"
python3 forge.py teams new "Docs Squad" --symbol "📚" --color "#6cf"
python3 forge.py teams add T3 --agent A25
python3 forge.py jobs new "ship the docs site" --to A25 --mode run
python3 forge.py jobs run J12
# a DEPENDENT worker: A52 (JY) runs only after A50 (JX) is done — the lead A54 plans,
# the workers run in dependency order (the end of JX starts JY automatically)
python3 forge.py jobs new "two dependent steps" --agents A54,A50,A52 --coordinator A54 \
  --deps '{"A52": ["A50"]}' --mode run
# retention: reap FINISHED jobs (done/partial/error) — the config window, or --days N.
# Work in flight is never touched; a job whose whole crew was released goes at any age.
python3 forge.py jobs prune
python3 forge.py jobs prune --days 7
python3 forge.py routines new "check the feed" --agent A25 --every 3600
python3 forge.py roles set --session A25 --text "You are the docs lead."
```

### Checkpoints, routing, eval, voice, MCP

| Command | Endpoint |
|---|---|
| `checkpoints ls` | `GET /api/checkpoints` |
| `checkpoints create "label" [--session ID]` | `POST /api/checkpoints` |
| `checkpoints show CP_ID` | `GET /api/checkpoints/<id>` |
| `checkpoints rollback CP_ID` | `POST /api/checkpoints/<id>/rollback` |
| `checkpoints rm CP_ID` | `DELETE /api/checkpoints/<id>` |
| `checkpoints prune` | `DELETE /api/checkpoints` (the store's own pruning policy) |
| `routing show` | `GET /api/routing` |
| `routing update '<json>'` | `POST /api/routing` |
| `eval tasks` | `GET /api/eval/tasks` |
| `eval run [--task ID] [--model A] [--max-steps N] [--no-save]` | `POST /api/eval/run` |
| `voice status` | `GET /api/voice/status` |
| `voice stt "text"` | `POST /api/voice/stt` |
| `voice tts "text"` | `POST /api/voice/tts` |
| `mcp tools` (default) | `POST /mcp` (initialize + `tools/list`) |
| `mcp search '<query>'` | `POST /mcp` (`tools/call longrun_search` — code-mode: compact stubs) |
| `mcp code '<python>'` | `POST /mcp` (`tools/call longrun_code` — run a script, returns only its stdout) |
| `mcp ls` / `mcp add <preset>\|--json '<spec>'` / `mcp remove <name>` | `GET`/`POST /api/mcp/clients` (+ `/remove`) |
| `mcp reload` / `mcp local-file <path>` | `POST /api/mcp/reload` / `POST /api/mcp/local-file` |
| `acp server <method> '[params]'` | `POST /api/acp` |
| `acp connect <name> <url> [--token T]` | `POST /api/acp/connect` |
| `acp list` | `GET /api/mcp/clients` |

```bash
python3 forge.py checkpoints create "prima del refactor" --session demo
python3 forge.py checkpoints rollback cp_71cf8545
python3 forge.py routing show
python3 forge.py eval tasks
python3 forge.py voice tts "ciao dal DGX"
python3 forge.py mcp ls           # configured MCP clients + live connection state
python3 forge.py mcp tools        # tools the harness itself exposes over MCP
python3 forge.py mcp search 'read a file'   # code-mode: compact stubs, no schema dump
python3 forge.py mcp code 'print(len(tools()))'  # code-mode: run a script, print only what you need
python3 forge.py acp list         # ACP/MCP clients as the server sees them
```

### Telegram channel

One bot, one dedicated session (`telegram`, a deletable twin of the Architect).

| Command | Endpoint |
|---|---|
| `telegram status` | `GET /api/telegram/status` |
| `telegram setup <bot-token>` | `POST /api/telegram/setup` (validate `getMe`, save the token, create the session) |
| `telegram pair <code>` | `POST /api/telegram/pair` (approve a chat's pairing code) |
| `telegram unpair [chat-id]` | `POST /api/telegram/unpair` (revoke one chat, or all) |
| `telegram reconnect` | `POST /api/telegram/reconnect` (re-read the token, restart the poller) |
| `telegram logout` | `POST /api/telegram/logout` (forget the bot + pairing ⇒ re-onboarding) |

```bash
python3 forge.py telegram status             # running? bot identity, paired chats
python3 forge.py telegram setup 123456:ABC   # validate + save the token, arm the channel
python3 forge.py telegram pair A1B2C3        # approve the chat that DM'd the bot
```

### Marketplace

Five kinds, and `--kind` takes any of them: `plugin` (a bundle whose members are `skill`, `mcp` or
`connector` entries, each installed by the store that owns it), `skill`, `mcp`, `connector`, and
`matrix` (an in-process Matrix module — never installable). A `matrix` row carries `source_kind`:
`promoted` = reviewed and shipped in `src/longrun/tools/promoted/`; `matrix` = this machine's personal
Matrix zone, listed as present but not part of the product.

| Command | Endpoint | Notes |
|---|---|---|
| `market ls [--kind K] [--category C] [--source S] [--q TEXT] [--limit N] [--offset N]` | `GET /api/market/catalog` | `source` is a catalogue ORIGIN (`bundled`, `local`, `imported:mcp-registry`, `imported:clawhub`); a trailing `:` is a prefix. Prints area, origin and `matched N` |
| `market sources` | `GET /api/market/sources` | each adapter with its age, its item count, its cost wording and the running job |
| `market status` | `GET /api/market/sync/status` | the ONE background job: pages, rows_seen, items, skipped, capped, error |
| `market sync [--source S] [--limit N] [--wait]` | `POST /api/market/sync` | starts the job; `--wait` follows it to the end (a full registry pass is minutes) |
| `market remote <query> [--source S] [--limit N]` | `GET /api/market/remote` | live search; the rows are PREVIEWS and carry no digest |
| `market import <source> <slug>` | `POST /api/market/import-remote` | pins one row's digest, writes it into that source's group, then installs it |
| `market install <id> [--overwrite]` | `POST /api/market/install` | the same digest-gated install the page uses |
| `market installed` | `GET /api/market/installed` | the install RECORD with its catalogue label |
| `market rm <id> [--files]` | `DELETE /api/market/installed/<id>` (`?files=1`) | removes the record; `--files` also removes what THAT install created — a plugin's skills and MCP servers, while a pre-existing one stays |
| `market plugin-scan` | `GET /api/market/plugin-scan` | Trae / Claude / OpenClaw packages found on this machine, converted but not installed |
| `market plugin-add <path\|url> [--overwrite]` | `POST /api/market/plugin-import` | converts one package (a local directory or an https ZIP) into its skill + MCP members, installs it, and ACTIVATES the servers: each one is enabled and verified in the same call. A connector waits for its key; a server that cannot start is reported with its own stderr, not rolled back |

```bash
python3 forge.py market sources                                   # is the mirror current?
python3 forge.py market ls --category "Research & Analysis" --limit 15
python3 forge.py market sync --source mcp-registry --wait         # full registry mirror
python3 forge.py market remote research --limit 10                # live ClawHub search
python3 forge.py market import clawhub research-helper            # pin that one, then install
python3 forge.py market installed
python3 forge.py market plugin-scan                               # what other harnesses installed here
python3 forge.py market plugin-add ~/.trae/plugins/trae-remote-official/pdf-monster/0.1.0
```

A remote row is **not** installable until it is pinned: `market install skill/<slug>` answers
`unknown item` for a row that was only searched.

---


### Complete parser and route reference

> Generated from the live parser (`forge._build_parser()`, 252 top-level parsers) and the
> declared route table (`forge.ROUTES` in `src/longrun/core/forge.py`, 144 entries),
> refreshed 2027-01-02 (was 241/142 on 2026-12-28). No command below is invented: every row is a parser or route the code
> actually defines. The per-paper `harness` groups are listed by `forge harness` and
> each group's own `-h` (`forge harness GROUP -h`); §2 above covers the common groups.
> Pin: `tests/acceptance/d4da06d07f72_cli_docs_cover_every_parser_and_route.py` asserts
> every parser name and every ROUTES key below stays documented here.

#### Every top-level parser

| Parser | Usage | Arguments |
|---|---|---|
| `acp` | `forge acp [-h] [--token TOKEN] {server,connect,list} [value] [value2]` | {server, connect, list}; value?; value2?; --token TOKEN |
| `adaptation` | `forge adaptation [-h] {adapt,saving,advise} [file]` | {adapt, saving, advise}; file? — JSON: {failures:{failed_repeat, schema_errors, premature_stop}, cheap_cost?, premium_cost?} or {record} or {profile} |
| `admission` | `forge admission [-h] {provider,slot,aimd,circuit,backoff,budget,order,ablate,pressure,advise} [file]` | {provider, slot, aimd, circuit, backoff, budget, order, ablate, pressure, advise}; file? — JSON: {profile}, {state}, {tasks}, {rows}, or {profile} |
| `agent` | `forge agent [-h] [--max-steps MAX_STEPS] [--model MODEL] goal` | goal; --max-steps MAX_STEPS; --model MODEL |
| `agent-identity` | `forge agent-identity [-h] {issue,verify,delegation,advise} [file]` | {issue, verify, delegation, advise}; file? — JSON: {subject, audience, key, ttl_seconds?, now?, on_behalf_of?} or {token, key, audience?, now?, max_skew?} or {claims} or {profile} |
| `agent-plugins` | `forge agent-plugins [-h] {validate,mcp,plan,exposure} [file]` | {validate, mcp, plan, exposure}; file? — JSON: {manifest\\|entry\\|tools:[{name,schema}], defer, cache_ttl_ms, budget_tokens} |
| `agents` | `forge agents [-h] [--name NAME] [--role ROLE] [--model MODEL] [--reports-to REPORTS_TO] {ls,new,set,rm} [value]` | {ls, new, set, rm}; value?; --name NAME; --role ROLE; --model MODEL; --reports-to REPORTS_TO |
| `anytime` | `forge anytime [-h] {certificate,grid,structured,margin,allocate,optimism,audit,advise} [file]` | {certificate, grid, structured, margin, allocate, optimism, audit, advise}; file? — JSON: {record} or {profile} |
| `approvals` | `forge approvals [-h] [--status STATUS] [--all] {ls,show,approve,deny,rm,clear,audit} [value]` | {ls, show, approve, deny, rm, clear, audit}; value?; --status STATUS; --all |
| `architect` | `forge architect [-h] [--session SESSION] [--limit LIMIT] [{status,reports,writes,access}] [target] [state]` | {status, reports, writes, access}; target? — access: the session id / AX; state? — access: on\\|off (grant/revoke the privilege); --session SESSION; --limit LIMIT |
| `artifacts` | `forge artifacts [-h] [--session SESSION] [--kind KIND] [--q Q] [--scope {journal,workspace,sessions}] [--workspace WORKSPACE] [--limit LIMIT]` | --session SESSION; --kind KIND; --q Q; --scope {journal, workspace, sessions}; --workspace WORKSPACE; --limit LIMIT |
| `attest` | `forge attest [-h] {identity,certificate,build,calls,accountability,measure,advise} [file]` | {identity, certificate, build, calls, accountability, measure, advise}; file? — JSON: {request}, {cert, federation}, {build, approved}, {call}, {entries}, {rows}, or {profile} |
| `autodebug` | `forge autodebug [-h] [--json] [--strict] [--reverify] [--run] [path]` | path? — the register directory (default: <data home>/autodebug); --json — the raw report instead of the card; --strict — exit 1 when a --FIXED entry carries no pin:/pin_exempt:, pins a missing test, or records an unverified prediction; --reverify [--run] — list (and, with --run, execute) every --FIXED entry's pin, reopening the ones that fail |
| `autonomy` | `forge autonomy [-h] {check} [file]` | {check}; file? — JSON: {actions:[{action, allowlist, ...}]} or a list |
| `awareness` | `forge awareness [-h] {reduce,cost,best,regret,snapshot,choose,ablate,wilson,authority,audit,advise} [file]` | {reduce, cost, best, regret, snapshot, choose, ablate, wilson, authority, audit, advise}; file? — JSON: {observations}, {rows}, {arms}, or {record} |
| `beliefprobe` | `forge beliefprobe [-h] {belief,categories,scaling,depth,judge,independence,reality,audit,advise} [file]` | {belief, categories, scaling, depth, judge, independence, reality, audit, advise}; file? — JSON: {rows}, {record}, or {profile} |
| `bench` | `forge bench [-h] {state,freeze,leak,score,trajectory,paired,sources,memory,advise} [file]` | {state, freeze, leak, score, trajectory, paired, sources, memory, advise}; file? — JSON: {record}, {spec}, {rows}, {states}, or {profile} |
| `binding` | `forge binding [-h] {alignment,pressure,bind,resolve,outcomes,judge,sweep} [file]` | {alignment, pressure, bind, resolve, outcomes, judge, sweep}; file? — JSON: {advert, reference}, {advert, expected_provider}, {candidates, reference, authorized_provider}, {trials}, or {rows} |
| `blackboard` | `forge blackboard [-h] [--id ID] [--topic TOPIC] [--tags TAGS] [--limit LIMIT] {post,get,search,stats,watch} [value] [value2]` | {post, get, search, stats, watch}; value?; value2?; --id ID; --topic TOPIC; --tags TAGS; --limit LIMIT |
| `boundary` | `forge boundary [-h] {evaluate,classify} [file]` | {evaluate, classify}; file? — JSON: {call} or {outcome} |
| `budgetaudit` | `forge budgetaudit [-h] {belief,value,observe,qvalue,solve,decompose,anchors,staged,routing,bound,audit,advise} [file]` | {belief, value, observe, qvalue, solve, decompose, anchors, staged, routing, bound, audit, advise}; file? — JSON: {state,budget,policy}, {rows}, {record}, or {profile} |
| `capabilities` | `forge capabilities [-h] {updating,benefit,activation,adherence,budget,pairing,insitu,advise} [file]` | {updating, benefit, activation, adherence, budget, pairing, insitu, advise}; file? — JSON: {rows}, {row}, or {profile} |
| `capacity` | `forge capacity [-h] {classes,classify,priority,debt,burst,resources,admission,reclaim,protect,fairshare,advise} [file]` | {classes, classify, priority, debt, burst, resources, admission, reclaim, protect, fairshare, advise}; file? — JSON: {name}, {row}, {items}, {rows}, or {profile} |
| `capsule` | `forge capsule [-h] {compile,replay,savings} [file]` | {compile, replay, savings}; file? — JSON: {invocation\\|skill} or {capsule, state} |
| `carryover` | `forge carryover [-h] [file]` | file? — JSON: {tasks:[{id,assumptions:[...]}], revalidated?:[...]} |
| `cascade` | `forge cascade [-h] {plan,decide,summary} [file]` | {plan, decide, summary}; file? — JSON: {config, state} or {rows} |
| `chat` | `forge chat [-h] [--session SESSION] [--model MODEL] [--stream] [--new] message` | message; --session SESSION; --model MODEL; --stream; --new — force a fresh session (ignore the current one) |
| `checkpoints` | `forge checkpoints [-h] [--session SESSION] {ls,create,show,rollback,rm,prune} [value]` | {ls, create, show, rollback, rm, prune}; value?; --session SESSION |
| `commit` | `forge commit [-h] {decide,diagnose} [file]` | {decide, diagnose}; file? — JSON: actions, edges, broken, costs/values, threshold, patch debt |
| `compaction` | `forge compaction [-h] {anchors,audit} [file]` | {anchors, audit}; file? — JSON: {messages, after, tool_cards} |
| `compaction-tail-budget` | `forge compaction-tail-budget [-h] {audit,advise} [file]` | {audit, advise}; file? — JSON: {messages:[{role?, tokens?, required?}], tail_budget_tokens?, optional_ceiling_factor?} or {record} or {profile} |
| `compensation` | `forge compensation [-h] [file]` | file? — JSON: {effects:[{tool,class,compensation?},...]} |
| `completion` | `forge completion [-h] {check,ladder} [file]` | {check, ladder}; file? — JSON: {run} or {rows} |
| `composed` | `forge composed [-h] {compose,screens,recognition,channel,gate,advise} [file]` | {compose, screens, recognition, channel, gate, advise}; file? — JSON: {facts, binding}, {screens}, {rows}, {state}, or {profile} |
| `conduct` | `forge conduct [-h] {score,stated,matrix} [file]` | {score, stated, matrix}; file? — JSON: {episode} or {rows} |
| `constraint` | `forge constraint [-h] {audit,patterns,symbols,advise} [file]` | {audit, patterns, symbols, advise}; file? — JSON: {files: {path: text}, task_ids?, entrypoint?, contract_calls?} |
| `contaudit` | `forge contaudit [-h] {cuts,realism,awareness,score,narrow,mandate,cover,ablation,audit,advise} [file]` | {cuts, realism, awareness, score, narrow, mandate, cover, ablation, audit, advise}; file? — JSON: {rows}, {turns}, {record}, or {profile} |
| `context` | `forge context [-h] [--session SESSION] {show,compact,preview,items,cost} [value]` | {show, compact, preview, items, cost}; value?; --session SESSION |
| `contextpipeline` | `forge contextpipeline [-h] {boundaries,deliver,profile} [file]` | {boundaries, deliver, profile}; file? — JSON: {payload, budget, mode} or {runs} |
| `continuation` | `forge continuation [-h] {rate,burst,gains,judgment,relabel,summary,rules,compare,methods,advise} [file]` | {rate, burst, gains, judgment, relabel, summary, rules, compare, methods, advise}; file? — JSON: {turns}, {bins}, {text}, {record}, {spec}, {rows}, or {profile} |
| `contract` | `forge contract [-h] {check} [file]` | {check}; file? — JSON: {contract, sequence} |
| `control` | `forge control [-h] [--message MESSAGE] [--kind {steer_add,steer_redirect}] {pause,resume,abort,steer} run` | {pause, resume, abort, steer}; run; --message MESSAGE; --kind {steer_add, steer_redirect} |
| `costs` | `forge costs [-h] [--session SESSION] [--tail TAIL] [{show,refresh,reset}]` | {show, refresh, reset}; --session SESSION — session id or agent id (AX); --tail TAIL — recent calls to list |
| `coverage` | `forge coverage [-h] {taxonomy,coverage,concentration,jaccard,asr,equal-sample,equal-cost,labels,audit,advise} [file]` | {taxonomy, coverage, concentration, jaccard, asr, equal-sample, equal-cost, labels, audit, advise}; file? — JSON: {units}, {successes, totals}, {attempts, k}, {rows}, {record}, or {profile} |
| `criteria` | `forge criteria [-h] {criterion,verdict,coverage,escalate,measure,decompose,advise} [file]` | {criterion, verdict, coverage, escalate, measure, decompose, advise}; file? — JSON: {text, source, polarity, compounds}, {record}, {criteria, trace}, {rows}, {text, actual}, or {profile} |
| `crossenv` | `forge crossenv [-h] {task,align,rules,validate,curriculum,measure,advise} [file]` | {task, align, rules, validate, curriculum, measure, advise}; file? — JSON: {spec}, {records}, {task}, {row}, {levels}, {rows}, or {profile} |
| `ctxregime` | `forge ctxregime [-h] {length,charge,savings,compaction,regimes,selective,sac,history,audit,advise} [file]` | {length, charge, savings, compaction, regimes, selective, sac, history, audit, advise}; file? — JSON: {record}, {rows}, or {profile} |
| `deliberation` | `forge deliberation [-h] {type,match,tags,metadata,summary,ablation,audit,advise} [file]` | {type, match, tags, metadata, summary, ablation, audit, advise}; file? — JSON: {artifact}, {gold, model}, {score, coverage}, {rows}, {record}, or {profile} |
| `determinism` | `forge determinism [-h] {index,reproducibility,plan,tools,states,output,advise} [file]` | {index, reproducibility, plan, tools, states, output, advise}; file? — JSON: {runs: [{plan, tools, states, output}]}, {record}, or {profile} |
| `detour` | `forge detour [-h] {attainment,residual,progress,classify,rank} [file]` | {attainment, residual, progress, classify, rank}; file? — JSON: {success, charged, optimum}, {success, wrong, remaining}, or {episodes} |
| `deviation-disclosure` | `forge deviation-disclosure [-h] {classify,rate,audit,advise} [file]` | {classify, rate, audit, advise}; file? — JSON: {steps:[{key, expected?, actual?, deviated?, disclosed?, escalated?, disclosure_requested?}]} or {step} or {profile} |
| `diagnostics` | `forge diagnostics [-h] [--session SESSION] [--model MODEL]` | --session SESSION — session id or agent id (AX); --model MODEL — a model alias to include in the report |
| `diagtaxonomy` | `forge diagtaxonomy [-h] {taxonomy,finding,scope,severity,group,update,match,coverage,audit,advise} [file]` | {taxonomy, finding, scope, severity, group, update, match, coverage, audit, advise}; file? — JSON: {record}, {findings}, {signal,run}, or label sets |
| `dialogue` | `forge dialogue [-h] {posterior,entropy,speak,evidence,propositions,schedule,compare,audit,advise} [file]` | {posterior, entropy, speak, evidence, propositions, schedule, compare, audit, advise}; file? — JSON: {prior, action, utterance}, {belief}, {before, after}, {n, rate}, {comm, base}, or {profile} |
| `docmaint` | `forge docmaint [-h] {signal,gap,tracker,pipeline,measure,advise} [file]` | {signal, gap, tracker, pipeline, measure, advise}; file? — JSON: {ticket}, {gap}, {entries}, {draft}, {rows}, or {profile} |
| `docs` | `forge docs [-h] [--session SESSION] [--implement] [--model MODEL] {status,plan,spec,approve,implement,reject,unlock} [value]` | {status, plan, spec, approve, implement, reject, unlock}; value?; --session SESSION; --implement — approve AND authorise the implementation (the bar's ▶); --model MODEL |
| `docsguard` | `forge docsguard [-h]` |  |
| `dreaming` | `forge dreaming [-h] [{extract,reflect,consolidate,run}] [file]` | {extract, reflect, consolidate, run}; file? — JSON: {transcript:[...]}, {observations:[...]} or {session_logs:[...]} |
| `edits` | `forge edits [-h] [--session SESSION] [--ts TS] {ls,diff,approve,reject} [value]` | {ls, diff, approve, reject}; value? — file path (diff/approve/reject); --session SESSION — session id or agent id (AX); --ts TS — diff: narrow to one edit by its journal timestamp |
| `effects` | `forge effects [-h] [--live] {coverage,verify} [file]` | {coverage, verify}; file? — JSON: {catalog, trace}; --live — coverage: read the live tool catalog |
| `effectstate` | `forge effectstate [-h] {check,trace} [file]` | {check, trace}; file? — JSON: {state, tool, args} or {calls} |
| `embedding` | `forge embedding [-h] [{models,active,set,add,remove,costs,cost-test}] [value]` | {models, active, set, add, remove, costs, cost-test}; value? |
| `envelope` | `forge envelope [-h] {outcomes,weight,arbitration,content,dose,roles,stack,audit,advise} [file]` | {outcomes, weight, arbitration, content, dose, roles, stack, audit, advise}; file? — JSON: {rows}, {arms}, {backends}, {levels}, or {profile} |
| `episodes` | `forge episodes [-h] {audit} [file]` | {audit}; file? — JSON: origin, symptom, propagation, detection, response, consequence |
| `eval` | `forge eval [-h] [--task TASK] [--model MODEL] [--max-steps MAX_STEPS] [--budget BUDGET] [--cost-cap COST_CAP] [--no-save] {tasks,run,select} [value]` | {tasks, run, select}; --task TASK; --model MODEL; --max-steps MAX_STEPS; value? — select: the candidates JSON file; --budget BUDGET — select: evaluation budget (same unit as each candidate's cost); --cost-cap COST_CAP — select: maximum per-run deployment cost; --no-save |
| `evals-baseline` | `forge evals-baseline [-h] {dimensions,check,update,buckets} [file]` | {dimensions, check, update, buckets}; file? — JSON: {record} or {scores} |
| `events` | `forge events [-h] [--since SINCE] [--limit LIMIT] [--session SESSION] [--kind KIND] [--lineage LINEAGE] [--depth DEPTH]` | --since SINCE; --limit LIMIT; --session SESSION; --kind KIND; --lineage LINEAGE; --depth DEPTH |
| `evidence` | `forge evidence [-h] {admit,gates,firstorder,advise} [file]` | {admit, gates, firstorder, advise}; file? — JSON: {cards, context}, {rows}, or {profile} |
| `evidenceview` | `forge evidenceview [-h] {outcomes,rates,aided,shortlist,evidence-type,assertion,instrument,near-miss,noise,audit,advise} [file]` | {outcomes, rates, aided, shortlist, evidence-type, assertion, instrument, near-miss, noise, audit, advise}; file? — JSON: {rows}, {row}, {record}, or {profile} |
| `evolution-efficacy` | `forge evolution-efficacy [-h] {efficacy,regression,advise} [file]` | {efficacy, regression, advise}; file? — JSON: {edits:[{id, metric, before, after}], set?} or {record} or {profile} |
| `execpolicy` | `forge execpolicy [-h] {reversal,confirm,efficiency,amortize} [file]` | {reversal, confirm, efficiency, amortize}; file? — JSON: {declared, measured}, {panel, candidate}, {rows}, or {acquisition_s, gain_per_task_s, tasks} |
| `exfild` | `forge exfild [-h] {points,defenses,applicability,chain,utility,frontier,persistence,audit,advise} [file]` | {points, defenses, applicability, chain, utility, frontier, persistence, audit, advise}; file? — JSON: {record}, {rows} or {profile} |
| `expectations` | `forge expectations [-h] {verify,savings} [file]` | {verify, savings}; file? — JSON: {steps:[{expect,observation}], keys, tokens_per_step} |
| `expledger` | `forge expledger [-h] {scope,noop,precondition,decide,ledger,metrics,repeated,counterfactual,relabel,taxonomy,audit,advise} [file]` | {scope, noop, precondition, decide, ledger, metrics, repeated, counterfactual, relabel, taxonomy, audit, advise}; file? — JSON: {row}, {records}, {proposals}, {pairs}, {rows}, {record}, or {profile} |
| `fastpath` | `forge fastpath [-h] {classify,program,calibrate,gate,cost,smoothed,aurc,collapsed,audit,advise} [file]` | {classify, program, calibrate, gate, cost, smoothed, aurc, collapsed, audit, advise}; file? — JSON: {record}, {rows}, {probs}, or {profile} |
| `feed` | `forge feed [-h]` |  |
| `feedback-compute` | `forge feedback-compute [-h] {score,efficiency,demand,advise} [file]` | {score, efficiency, demand, advise}; file? — JSON: {feedback:[{informative, valid, non_redundant, retained}], raw_compute?, task_demand?} or {record} or {profile} |
| `flow` | `forge flow [-h] {judge,calibrate,evaluate} [file]` | {judge, calibrate, evaluate}; file? — JSON: {relay} or {scores, labels, threshold} |
| `folding` | `forge folding [-h] {levels,contract,fold,trigger,cost,recover,advise} [file]` | {levels, contract, fold, trigger, cost, recover, advise}; file? — JSON: {record}, {turns}, {requests}, {usage}, {rows}, or {profile} |
| `formation` | `forge formation [-h] {formations,outcome,participation,fairness,interference,mitigation,failure,audit,advise} [file]` | {formations, outcome, participation, fairness, interference, mitigation, failure, audit, advise}; file? — JSON: {record} or {profile} |
| `frontier` | `forge frontier [-h] {bracket,open,coascent,evidence,memory,round,advise} [file]` | {bracket, open, coascent, evidence, memory, round, advise}; file? — JSON: {regimes}, {rows}, {record}, or {profile} |
| `fs` | `forge fs [-h] [--session SESSION] [--kind {dir,file,any}] [--limit LIMIT] [--content CONTENT] {ls,find,read,dirs,write} [value]` | {ls, find, read, dirs, write}; value? — path (ls/read/dirs/write) or search term (find); --session SESSION — session id or agent id (AX); --kind {dir, file, any} — find: filter by entry kind; --limit LIMIT — find: max results (default 60); --content CONTENT — write: file text ('-' or omitted reads stdin) |
| `gain` | `forge gain [-h] {vector,interpolate,reference,decide,calibrate,frontier,matched,verdict,advise} [file]` | {vector, interpolate, reference, decide, calibrate, frontier, matched, verdict, advise}; file? — JSON: {score}, {gains, reference}, {mode, current, best_previous}, {candidates, full, allowance}, {points, target}, {estimate, bounds}, or {profile} |
| `gapleak` | `forge gapleak [-h] {gap,disclosure,verify,compare} [file]` | {gap, disclosure, verify, compare}; file? — JSON: {requested, authorized, reachable}, {form, policy, third_party}, {form, summary, required}, or {before, after} |
| `gateway` | `forge gateway [-h] {utility,delta,holm,claim,stub,hints,fallback,advise} [file]` | {utility, delta, holm, claim, stub, hints, fallback, advise}; file? — JSON: a cell, {base, candidate}, {pvalues}, {delta, ci, p_adjusted}, {tool}, {hinted, bare}, {unbounded, bounded}, or {profile} |
| `git` | `forge git [-h] [--session SESSION] [--repo REPO] [--path PATH] [--staged] [--sha SHA] [--limit LIMIT] [--message MESSAGE] [--name NAME] [--new-name NEW_NAME] [--base BASE] [--ref REF] [--mode {soft,mixed,hard}] [--no-commit] [--reason REASON] [--remote REMOTE] [--force] [--create] [--unstage] [--set-upstream] {repos,status,diff,log,branches,tags,conflicts,stage,discard,commit,amend,switch,fetch,pull,push,sync,branch-create,branch-delete,branch-rename,worktree-add,worktree-remove,worktree-prune,worktree-lock,worktree-unlock,tag-create,tag-delete,tag-push,cherry-pick,revert,reset,history,history-abort,fork} [paths ...]` | {repos, status, diff, log, branches, tags, conflicts, stage, discard, commit, amend, switch, fetch, pull, push, sync, branch-create, branch-delete, branch-rename, worktree-add, worktree-remove, worktree-prune, worktree-lock, worktree-unlock, tag-create, tag-delete, tag-push, cherry-pick, revert, reset, history, history-abort, fork}; paths... — paths to stage/discard; --session SESSION — session id or agent id (AX); --repo REPO — the repository root (from `git repos`); --path PATH — one file (diff) or the worktree folder (worktree-remove/lock/unlock/fork); --staged; --sha SHA — one commit (diff/cherry-pick/revert); --limit LIMIT — log/tags window; --message MESSAGE — commit/amend message, or a tag's annotation (tag-create); --name NAME — branch name (switch/create/delete/rename/worktree-add/fork) or tag name (tag-create/delete/push); --new-name NEW_NAME — the new branch name (branch-rename); --base BASE — the ref to start from (branch-create/worktree-add/fork); --ref REF — the commit to tag (tag-create) or to reset the branch to (reset); --mode {soft, mixed, hard} — reset: what happens to the working tree (hard needs --force); --no-commit — revert: stage the inverse without committing it; --reason REASON — why this worktree is locked (worktree-lock); --remote REMOTE — the remote to push the tag to (tag-push; default origin); --force — branch-delete/worktree-remove: drop unmerged commits / uncommitted files; tag-create: move an existing tag; reset --mode hard: confirm discarding the working tree; --create — create the branch (switch); --unstage — take paths back out (stage); --set-upstream — publish a new branch (push) |
| `goal` | `forge goal [-h] --session SESSION [--objective OBJECTIVE] [--note NOTE] [--model MODEL] [--judge JUDGE] {show,start,pause,resume,edit,verify,delete}` | {show, start, pause, resume, edit, verify, delete}; --session SESSION — session id or agent id (AX); --objective OBJECTIVE — the goal text (start/edit); --note NOTE — pause note; --model MODEL — model for resume/verify; --judge JUDGE — judge model for verify |
| `golden-answers` | `forge golden-answers [-h] [--answers FILE.json] {load,evaluate} [file]` | {load, evaluate}; file? — JSON: {record} or {version, cases}; --answers ANSWERS — evaluate only: JSON object {case_id: answer} overriding the reference answers |
| `govern` | `forge govern [-h] {anchor,validate,attribute,compare,coverage,posture,advise} [file]` | {anchor, validate, attribute, compare, coverage, posture, advise}; file? — JSON: {rules, version}, {handoff, anchor, mode}, {halts}, {pairs}, {checks}, or {profile} |
| `governance` | `forge governance [-h] {decide,check} [file]` | {decide, check}; file? — JSON: {ontology, state, call} |
| `graph` | `forge graph [-h] {report,audit} [file]` | {report, audit}; file? — JSON: {census} (audit/report); omit to read LIVE |
| `greprecall` | `forge greprecall [-h] {search,count,verify,advantage} [file]` | {search, count, verify, advantage}; file? — JSON: {text\\|path, pattern}, {entries, text}, or {rows} |
| `grounding` | `forge grounding [-h] {skill,equivalence,verdict,session,layers,advise} [file]` | {skill, equivalence, verdict, session, layers, advise}; file? — JSON: {spec}, {record}, {rows}, or {profile} |
| `guidelines` | `forge guidelines [-h] {consolidate,dose,audit} [file]` | {consolidate, dose, audit}; file? — JSON: {lessons}, {guidelines, capability}, or {record} |
| `handoff` | `forge handoff [-h] {audit} [file]` | {audit}; file? — JSON: {text, ledger} |
| `harness` | `forge harness [-h] [group]` | group? — one group: print its own -h |
| `harness-audit` | `forge harness-audit [-h] [{readout,audit}] [file]` | {readout, audit}; file? — JSON: {texts:{name:text}, config:{}} |
| `harness-contract` | `forge harness-contract [-h] {classify,audit,coverage,advise} [file]` | {classify, audit, coverage, advise}; file? — JSON: {contracts:[{id, kind, status, assumptions?, reproduced?}]} or {contract} or {profile} |
| `harnesscov` | `forge harnesscov [-h] [{report,audit,compare}] [file]` | {report, audit, compare}; file? — JSON: a survey matrix (audit); omit for the bundled one |
| `harnessevo` | `forge harnessevo [-h] {diagnose,admit,bloat} [file]` | {diagnose, admit, bloat}; file? — JSON: rollouts, or one candidate edit, or rules |
| `harnessrecord` | `forge harnessrecord [-h] {audit,degradation,drift} [file]` | {audit, degradation, drift}; file? — JSON: a harness record, or {changes, declared}, or {declared, observed} |
| `hazard` | `forge hazard [-h] {classify,notice,audit} [file]` | {classify, notice, audit}; file? — JSON: {tool, args, result} or {incident, control} |
| `health` | `forge health [-h]` |  |
| `history` | `forge history [-h] {agree,disclose,effect,interaction,recheck,advise} [file]` | {agree, disclose, effect, interaction, recheck, advise}; file? — JSON: {record, world}, {arms}, {cells}, {runs}, or {policy} |
| `hooks` | `forge hooks [-h]` |  |
| `hyperke` | `forge hyperke [-h] {ingest,join,edit,route,evidence,oke,audit,advise} [file]` | {ingest, join, edit, route, evidence, oke, audit, advise}; file? — JSON: {rows}, {record}, or {profile} |
| `improve` | `forge improve [-h] [--limit LIMIT] [--model MODEL] {ls,show,approve,deny,review,review-apply} [value]` | {ls, show, approve, deny, review, review-apply}; value? — proposal id (approve/deny); --limit LIMIT — review: backlog items to audit (default 24); --model MODEL — review: model override |
| `index` | `forge index [-h] [--limit LIMIT] [--force] [{status,build,search}] [value]` | {status, build, search}; value?; --limit LIMIT; --force |
| `instructions` | `forge instructions [-h] {audit} [file]` | {audit}; file? — JSON: {text, cards} |
| `intake` | `forge intake [-h] {admit,mandate,subscribe,preset,shadow} [file]` | {admit, mandate, subscribe, preset, shadow}; file? — JSON: {trigger, policy}, {ticket}, {events, owned}, {base, strip}, or {actions, confirmed} |
| `intent` | `forge intent [-h] {check,audit} [file]` | {check, audit}; file? — check: {declaration, effects}; audit: {entries} |
| `intentc` | `forge intentc [-h] {validate,coverage,mcnemar,outcomes,bundling,targets,properties,audit,advise} [file]` | {validate, coverage, mcnemar, outcomes, bundling, targets, properties, audit, advise}; file? — JSON: {record}, {rows}, {b,c}, or {profile} |
| `intentgraph` | `forge intentgraph [-h] {graph,scope,classify,audit,metrics,coupling,audit_record,advise} [file]` | {graph, scope, classify, audit, metrics, coupling, audit_record, advise}; file? — JSON: {record}, {call,graph,state}, {rows}, or {profile} |
| `inter-agent-security` | `forge inter-agent-security [-h] {validate,audit,advise} [file]` | {validate, audit, advise}; file? — JSON: {handoffs:[{from?, to?, authenticated?, validated?, contract?, approval_recorded_before_transfer?, failed?, halted?}], max_depth?, max_turns?, max_spend?} or {handoff} or {profile} |
| `invariants` | `forge invariants [-h]` |  |
| `invocation` | `forge invocation [-h] {rates,wiring,severity,recovery,scoring,terminal,discrimination,advise} [file]` | {rates, wiring, severity, recovery, scoring, terminal, discrimination, advise}; file? — JSON: {rows, depth} or {profile} |
| `jobs` | `forge jobs [-h] [--to TO] [--blocked-by BLOCKED_BY] [--agents AGENTS] [--coordinator COORDINATOR] [--mode MODE] [--deps DEPS] [--labels LABELS] [--priority PRIORITY] [--aim AIM] [--text TEXT] [--author AUTHOR] {ls,new,run,wake,get,set,comment} [value]` | {ls, new, run, wake, get, set, comment}; value?; --to TO; --blocked-by BLOCKED_BY; --agents AGENTS; --coordinator COORDINATOR; --mode MODE; --deps DEPS — worker DAG as JSON, e.g. '{"A69": ["A68"]}'; --labels LABELS — comma-separated tags (55e40a9f2961), e.g. 'security,ui'; --priority PRIORITY — 0-4 issue priority (55e40a9f2961), 0 = none; --aim AIM — new aim (jobs set, 55e40a9f2961); --text TEXT — comment text (jobs comment, e5e95e78dede); --author AUTHOR — comment author (jobs comment, e5e95e78dede; default operator) |
| `knowledge` | `forge knowledge [-h] [--notebook NOTEBOOK] [--limit LIMIT] [--depth {shallow,medium,deep}] [--max-rounds MAX_ROUNDS] [{status,notebooks,create,add,search,discover,import,research}] [value]` | {status, notebooks, create, add, search, discover, import, research}; value?; --notebook NOTEBOOK; --limit LIMIT; --depth {shallow, medium, deep}; --max-rounds MAX_ROUNDS |
| `latency-budget` | `forge latency-budget [-h] {stats,budget,saturation,advise} [file]` | {stats, budget, saturation, advise}; file? — JSON: {turns:[{turn?, latency_ms}], p95_budget_ms?} or {record} or {profile} |
| `lessongate` | `forge lessongate [-h] {hypothesis,trial,probe} [file]` | {hypothesis, trial, probe}; file? — JSON: {lesson} or {lesson, results} |
| `localcost` | `forge localcost [-h] {expected,energy,capacity,rate,required,computed,notice,compare,audit,advise} [file]` | {expected, energy, capacity, rate, required, computed, notice, compare, audit, advise}; file? — JSON: {record}, {local,cloud}, or {profile} |
| `longhorizon` | `forge longhorizon [-h] {plan,grade,gap,horizon,split,grade_quality,audit,advise} [file]` | {plan, grade, gap, horizon, split, grade_quality, audit, advise}; file? — JSON: {record} or {profile} |
| `manifest` | `forge manifest [-h]` |  |
| `market` | `forge market [-h] [--kind KIND] [--category CATEGORY] [--source SOURCE] [--limit LIMIT] [--offset OFFSET] [--wait] [--overwrite] [--files] [{ls,sources,status,sync,remote,import,install,installed,rm,plugin-scan,plugin-add}] [value] [value2]` | {ls, sources, status, sync, remote, import, install, installed, rm, plugin-scan, plugin-add}; value?; value2?; --kind KIND; --category CATEGORY; --source SOURCE; --limit LIMIT; --offset OFFSET; --wait; --overwrite; --files |
| `mcp` | `forge mcp [-h] [--json JSON] [{tools,search,code,ls,add,remove,reload,local-file}] [value]` | {tools, search, code, ls, add, remove, reload, local-file}; value?; --json JSON |
| `mcp-server-card` | `forge mcp-server-card [-h] {build,validate,match,advise} [file]` | {build, validate, match, advise}; file? — JSON: {meta:{name, protocolVersion, transports, capabilities?}, tools?} or {card} or {card, initialize:{tools:{list:[...]}}} or {profile} |
| `measure` | `forge measure [-h] {specify,specs,decides,power,classifiers,checklist} [file]` | {specify, specs, decides, power, classifiers, checklist}; file? — JSON: {choice, level}, {rows}, {clusters, detectable_below, detectable_above}, or {rows} |
| `memauthority` | `forge memauthority [-h] {item,derive,corroborate,authorize,gate,weakening,separation,model_check,audit,advise} [file]` | {item, derive, corroborate, authorize, gate, weakening, separation, model_check, audit, advise}; file? — JSON: {record}, {items} or {profile} |
| `memchannel` | `forge memchannel [-h] {channels,vulns,classify,taxonomy,exposure,coverage,cost,audit,advise} [file]` | {channels, vulns, classify, taxonomy, exposure, coverage, cost, audit, advise}; file? — JSON: {record}, {rows} or {profile} |
| `memcomm` | `forge memcomm [-h] {entry,scope,proposals,transfer,selection,citation,audit,alignment,gap,activity,audit-record,advise} [file]` | {entry, scope, proposals, transfer, selection, citation, audit, alignment, gap, activity, audit-record, advise}; file? — JSON: {row}, {rows}, {record}, or {profile} |
| `memcredit` | `forge memcredit [-h] {credit,arbitrate,sparsity} [file]` | {credit, arbitrate, sparsity}; file? — JSON: {candidate, reference}, {candidates, budget}, or {rows} |
| `memory` | `forge memory [-h] [--kind KIND] [--semantic] [--budget BUDGET] [--limit LIMIT] {store,search,forget,purge,surface,boundary,conflicts,ledger} [value] [value2]` | {store, search, forget, purge, surface, boundary, conflicts, ledger}; value?; value2?; --kind KIND; --semantic; --budget BUDGET — surface: token budget (rules are never dropped); --limit LIMIT |
| `memory-promotion` | `forge memory-promotion [-h] {validate,promote,advise} [file]` | {validate, promote, advise}; file? — JSON: {proposal:{memory_class, purpose, source_units, originating_principal, corroboration, scope, owner, retraction, expires?}, witnesses?, now?} or {proposal, store:{entries:[...]}, witnesses?, now?} or {profile} |
| `meta` | `forge meta [-h] [--n-candidates N_CANDIDATES] {run,status,best}` | {run, status, best}; --n-candidates N_CANDIDATES |
| `metrics` | `forge metrics [-h] [--days DAYS] [--json]` | --days DAYS — window in days (default: runtime.metrics_window_days); --json — the raw rollup instead of the card |
| `modelbudget` | `forge modelbudget [-h] [{report,audit,claim}] [file]` | {report, audit, claim}; file? — JSON: a claim record (audit), arms (claim) or a profile (report) |
| `modelhandoff` | `forge modelhandoff [-h] {gate,signals,calibration,budget,pareto,handoff,recovery,saturate,audit,advise} [file]` | {gate, signals, calibration, budget, pareto, handoff, recovery, saturate, audit, advise}; file? — JSON: {features}, {rows}, {packet}, {record}, or {profile} |
| `models` | `forge models [-h] [{ls,ensure}] [value]` | {ls, ensure}; value? |
| `museprincipals` | `forge museprincipals [-h] {principals,precedence,access,selection,privacy_utility,meeting,conflict_effect,audit,advise} [file]` | {principals, precedence, access, selection, privacy_utility, meeting, conflict_effect, audit, advise}; file? — JSON: {record} or {profile} |
| `mustsay` | `forge mustsay [-h] [file]` | file? — JSON: {baseline, conditioned, must_say?:[...]} |
| `nums` | `forge nums [-h] [file]` | file? — JSON: {text, sources:[...]} |
| `observation-continuity` | `forge observation-continuity [-h] {append-only,continuity,audit,advise} [file]` | {append-only, continuity, audit, advise}; file? — JSON: {observation_log:[{id?, date?, ts?, observed_at?}], observer_ok?, buffer_ok?, reflector_ok?, summarizer_ok?, failed_steps?, aborted?} or {record} or {profile} |
| `opspolicy` | `forge opspolicy [-h] {realize,ground,affinity,route} [file]` | {realize, ground, affinity, route}; file? — JSON: {output, tools, guidance}, {claim, observations}, {rows}, or {models, learned} |
| `optimizer` | `forge optimizer [-h] {runs} [n]` | {runs}; n? — how many runs (newest last) |
| `optmemory` | `forge optmemory [-h] {record,continuity,advantage} [file]` | {record, continuity, advantage}; file? — JSON: {memory, edit}, {memory, target}, or {pairs} |
| `orchcredit` | `forge orchcredit [-h] {orders,bound,z2,certify,select,detect,leaps,complementarity,controlled,audit,advise} [file]` | {orders, bound, z2, certify, select, detect, leaps, complementarity, controlled, audit, advise}; file? — JSON: {record}, {candidates}, or {profile} |
| `otlp-export` | `forge otlp-export [-h] {span,export,validate} [file]` | {span, export, validate}; file? — JSON: {run_id, spans:[{name, ts, end, attributes?, status?}]} or {payload} or {span} |
| `paperclip-bot` | `forge paperclip-bot [-h]` |  |
| `patchprobe` | `forge patchprobe [-h] {verdict,compare,provenance,validate} [file]` | {verdict, compare, provenance, validate}; file? — JSON: {control_ok, effect_seen, token_ok}, {b0, sibling}, {runs, advisory}, or {runs} |
| `pipeline` | `forge pipeline [-h] {final,blame,handoff,rates,origins,pareto,casting,gain,advise} [file]` | {final, blame, handoff, rates, origins, pareto, casting, gain, advise}; file? — JSON: {stages, gold}, {record}, {rows}, {pairs}, or {profile} |
| `plan` | `forge plan [-h] [--steps STEPS] [--session SESSION] {show,generate,toggle,set} [value]` | {show, generate, toggle, set}; value?; --steps STEPS; --session SESSION |
| `platformeval` | `forge platformeval [-h] {score,alpha,tiers,gates,reliability,cost,value,audit,advise} [file]` | {score, alpha, tiers, gates, reliability, cost, value, audit, advise}; file? — JSON: {matrix}, {platforms...}, {record}, or {profile} |
| `poison` | `forge poison [-h] {trace,descendants} [file]` | {trace, descendants}; file? — JSON: {run} or {store, poisoned} |
| `prefetch` | `forge prefetch [-h] {window,encode,decode,contract,prefetch,benefit,degrade,warmup,audit,advise} [file]` | {window, encode, decode, contract, prefetch, benefit, degrade, warmup, audit, advise}; file? — JSON: {events, size}, {addresses, cap}, {ranks, last, rank_to_delta}, {packet}, {row}, {rows}, {record}, or {profile} |
| `prefix-stability` | `forge prefix-stability [-h] {divergence,track,advise} [file]` | {divergence, track, advise}; file? — JSON: {previous:{segments:[{name,kind,text}]}, current:{segments:[...]}} or {turns:[{segments:[...]}]} or {profile} |
| `presets` | `forge presets [-h] [file]` | file? — JSON: {model_tier, presets:[{name,kind,decided_by,overridable?}]} |
| `principals` | `forge principals [-h] {check} [file]` | {check}; file? — JSON: action, influences, permissions, objects |
| `priority` | `forge priority [-h] {statement,report,trace,compare,evidence,revise,advise} [file]` | {statement, report, trace, compare, evidence, revise, advise}; file? — JSON: {text}, {report}, {row}, {runs}, {path}, {interface}, or {profile} |
| `privaudit` | `forge privaudit [-h] {flow,disposition,inventory,compare,criteria,auditor,audit,advise} [file]` | {flow, disposition, inventory, compare, criteria, auditor, audit, advise}; file? — JSON: {row}, {reads}, {rows}, {record}, or {profile} |
| `privmem` | `forge privmem [-h] {levels,classify,sanitize,restore,extraction,utility,leakage,threshold,audit,advise} [file]` | {levels, classify, sanitize, restore, extraction, utility, leakage, threshold, audit, advise}; file? — JSON: {level}, {spans, threshold}, {text, mapping}, {rows}, or {profile} |
| `procedure` | `forge procedure [-h] {run} [file]` | {run}; file? — JSON: {procedure, events} or a procedure spec |
| `progjudge` | `forge progjudge [-h] {answers,consensus,single,rubric,errors,kendall,labelgain,breakeven,sandbox,audit,advise} [file]` | {answers, consensus, single, rubric, errors, kendall, labelgain, breakeven, sandbox, audit, advise}; file? — JSON: {answers}, {grades}, {rows}, {record}, or {profile} |
| `progressguard` | `forge progressguard [-h] [{readout,verdict,classify,advise}] [file]` | {readout, verdict, classify, advise}; file? — JSON: {cards,open_nodes,threshold}, {card}, or {profile} |
| `promptaudit` | `forge promptaudit [-h] [file]` | file? — JSON: {texts:{name:text}} or {text:...} |
| `providers` | `forge providers [-h] [{ls,add,rm,default,rm-model}] [value]` | {ls, add, rm, default, rm-model}; value? |
| `purpleloop` | `forge purpleloop [-h] {primitives,explainability,reward,collapse,rewards,requirements,compare,ablate,audit,advise} [file]` | {primitives, explainability, reward, collapse, rewards, requirements, compare, ablate, audit, advise}; file? — JSON: {records, k}, {row}, {series}, {rows}, {record}, or {profile} |
| `recovery` | `forge recovery [-h] {adjudicate,trace} [file]` | {adjudicate, trace}; file? — JSON: capabilities, obligations, evidence (+ proposed, residual) |
| `refcheck` | `forge refcheck [-h] [{report,audit}] [file]` | {report, audit}; file? — JSON: {agents,jobs,teams} (audit/report); omit to read LIVE |
| `regression-case` | `forge regression-case [-h] {freeze,replay,suite,advise} [file]` | {freeze, replay, suite, advise}; file? — JSON: {run:{id, goal, status, steps:[{tool, error?}], expected?}} or {case, observed} or {cases:[{verdict, case_id}]} or {profile} |
| `regret` | `forge regret [-h] [file]` | file? — JSON: {baseline:{...}, candidate:{...}} |
| `renderdef` | `forge renderdef [-h] {operations,modality,aggregate,utility,presentation,candidates,dissociation,authorization,audit,advise} [file]` | {operations, modality, aggregate, utility, presentation, candidates, dissociation, authorization, audit, advise}; file? — JSON: {rows}, {row}, {record}, or {profile} |
| `repair` | `forge repair [-h] {churn,reach,failure,capability,flags,provenance,veto,advise} [file]` | {churn, reach, failure, capability, flags, provenance, veto, advise}; file? — JSON: {rows}, {row}, {record}, or {profile} |
| `replan` | `forge replan [-h] {apply,validate,templates,repair,closeout,exposure,validation,audit,advise} [file]` | {apply, validate, templates, repair, closeout, exposure, validation, audit, advise}; file? — JSON: plan+operators, plan+registry, {record}, or {profile} |
| `replay` | `forge replay [-h] {trace,replay,variation,parity,render,timing,audit,advise} [file]` | {trace, replay, variation, parity, render, timing, audit, advise}; file? — JSON: {states}, {record}, {source, port}, {rows}, or {profile} |
| `reql` | `forge reql [-h] {issue,triage,consolidate,admission,review,rounds,delivery,generalisation,audit,advise} [file]` | {issue, triage, consolidate, admission, review, rounds, delivery, generalisation, audit, advise}; file? — JSON: {report}, {rows}, {record}, or {profile} |
| `research` | `forge research [-h] [{ls,set,active}] [value]` | {ls, set, active}; value? |
| `residency` | `forge residency [-h] [--capacity CAPACITY] [--current CURRENT] {plan} [file]` | {plan}; file? — JSON: a session list or {"sessions": [...]}; --capacity CAPACITY — cache pool size in tokens; --current CURRENT — the session that reached a turn boundary |
| `resolution` | `forge resolution [-h] {runs,decompose,verdict,select,quality,advantage,advise} [file]` | {runs, decompose, verdict, select, quality, advantage, advise}; file? — JSON: {margin, sd}, {rows}, {pairs}, {pool, k}, or {profile} |
| `reuse` | `forge reuse [-h] [--allow ALLOW] {audit} [file]` | {audit}; file? — JSON: a card list or {"cards": [...]}; --allow ALLOW — comma-separated read-only tool allowlist |
| `reversibility` | `forge reversibility [-h] {classify,restoration,capture,classes,recovery,replay} [file]` | {classify, restoration, capture, classes, recovery, replay}; file? — JSON: {call, record}, {state}, {base_class, override}, {class}, {observations}, or {rows, baseline_policy} |
| `roles` | `forge roles [-h] --session SESSION [--text TEXT] {show,set,clear,reset}` | {show, set, clear, reset}; --session SESSION — session id or agent id (AX); --text TEXT — role text ('-' or omitted reads stdin) |
| `round` | `forge round [-h] {champion,decision,lesson,guardrails,ladder,progress,frontier,advise} [file]` | {champion, decision, lesson, guardrails, ladder, progress, frontier, advise}; file? — JSON: {rounds}, {decision}, {entry}, {decision, state}, {rows}, {rounds}, {decision}, or {profile} |
| `routines` | `forge routines [-h] [--agent AGENT] [--every EVERY] [--cron CRON] {ls,new,rm,run,enable,disable} [value]` | {ls, new, rm, run, enable, disable}; value?; --agent AGENT; --every EVERY; --cron CRON — 5-field cron (min hour day/month month day/week) — overrides --every |
| `routing` | `forge routing [-h] {show,update} [value]` | {show, update}; value? |
| `rubric` | `forge rubric [-h] {capability,verifier,errors,batch,ablation,agreement,advise} [file]` | {capability, verifier, errors, batch, ablation, agreement, advise}; file? — JSON: {name, description}, {config}, {rows}, or {profile} |
| `ruleport` | `forge ruleport [-h] [file]` | file? — JSON: {source:[...], target:[...]} |
| `ruleret` | `forge ruleret [-h] {closure,audit} [file]` | {closure, audit}; file? — JSON: {rules, seeds, budget} (+ selection) |
| `rules` | `forge rules [-h] [--session SESSION] [--scope {global,project}] [--content CONTENT] [--on] [--off] {show,audit,save,apply} [value]` | {show, audit, save, apply}; --session SESSION — session id or agent id (AX); value? — rule file path (apply); --scope {global, project} — save target; --content CONTENT — rule text ('-' or omitted reads stdin); --on; --off |
| `runs` | `forge runs [-h] {ls,show,trace,summary,node} [value] [value2]` | {ls, show, trace, summary, node}; value?; value2? |
| `sandbox` | `forge sandbox [-h]` |  |
| `scope` | `forge scope [-h] {item,claim,witness,obligation,reach,classify,explain,advise} [file]` | {item, claim, witness, obligation, reach, classify, explain, advise}; file? — JSON: {source, check, phase, operation, witness}, {claim}, {evidence, expected_operation}, {evidence, obligation}, {run}, {outcome}, {repair}, or {profile} |
| `scoring` | `forge scoring [-h] {depends,reversal,select,paired,advise,binary,learn} [file]` | {depends, reversal, select, paired, advise, binary, learn}; file? — JSON: {mode}, {pair}, {mode, scores}, {instances}, {task, candidates}, {gold_yes_rate, predicted_yes}, or {mode, relational_share} |
| `seclattice` | `forge seclattice [-h] {admit,attenuate,write,read,effect} [file]` | {admit, attenuate, write, read, effect}; file? — JSON: {label, action}, {parent, child}, {ledger, path, actor}, or {actor, effect} |
| `selective` | `forge selective [-h] {correct,multiplier,gate,allocate,resample,audit,selfcorrect,detect,advise} [file]` | {correct, multiplier, gate, allocate, resample, audit, selfcorrect, detect, advise}; file? — JSON: {p, tail_matches, tail_replays, body_matches, body_replays}, {run}, {row}, {rows}, or {profile} |
| `self` | `forge self [-h]` |  |
| `selfcheck` | `forge selfcheck [-h]` |  |
| `selfdirected` | `forge selfdirected [-h] {audit,transfer} [file]` | {audit, transfer}; file? — JSON: a self-improvement run record |
| `sessions` | `forge sessions [-h] [--workspace WORKSPACE] [--at AT] [--title TITLE] [--model MODEL] [--arg ARG] [--content CONTENT] [--card CARD] [--budget BUDGET] [--profile {audit,share}] [--out OUT] [--full] {ls,new,fork,rm,use,current,history,card,counterfactual,counterfactual-chain,model-counterfactual,graph,tree,reset,clear,model,export,backtrace,transport,stopping,audits} [value]` | {ls, new, fork, rm, use, current, history, card, counterfactual, counterfactual-chain, model-counterfactual, graph, tree, reset, clear, model, export, backtrace, transport, stopping, audits}; value?; --workspace WORKSPACE; --at AT; --title TITLE; --model MODEL; --arg ARG; --content CONTENT; --card CARD — backtrace: the tool card handle (default: last failure); --budget BUDGET — transport: the compaction token budget to audit; --profile {audit, share} — export: share = pseudonyms + bucketed counters; audit = the operator's own copy; --out OUT — export: write the JSON bundle to this file; --full — history: the transcript and tool cards untruncated |
| `setup` | `forge setup [-h] [--workspace WORKSPACE] [--state STATE] [--reuse] {run,status} [plan]` | {run, status}; plan?; --workspace WORKSPACE; --state STATE — where block checkpoints live (default: data/setup); --reuse — skip a block whose digest and pre-state match its checkpoint |
| `silentedit` | `forge silentedit [-h] [file]` | file? — JSON: {tool_cards:[...], reply} |
| `simaudit` | `forge simaudit [-h] {paired,population,coverage,auroc,retention,levels,simulators,evidence,audit,advise} [file]` | {paired, population, coverage, auroc, retention, levels, simulators, evidence, audit, advise}; file? — JSON: {rows}, {draws}, {scores}, {record}, or {profile} |
| `skilladapter` | `forge skilladapter [-h] {bind,recheck,expire,maintain} [file]` | {bind, recheck, expire, maintain}; file? — JSON: {skill, adapters, context}, {preloaded, inputs}, {adapters, today}, or {entries, events} |
| `skillcfi` | `forge skillcfi [-h] {skeleton,enforceable,dispositions,admit,result,violation,refusal,recovery,audit,advise} [file]` | {skeleton, enforceable, dispositions, admit, result, violation, refusal, recovery, audit, advise}; file? — JSON: {row}, {rows}, {record}, or {profile} |
| `skilleve` | `forge skilleve [-h] {entry,evidence,diagnose,candidate,validate,consolidate,budget,audit,advise} [file]` | {entry, evidence, diagnose, candidate, validate, consolidate, budget, audit, advise}; file? — JSON: {record} or {profile} |
| `skillflow` | `forge skillflow [-h] {ledger,project,regime,sound,shock,instruments,diagnose,audit,advise} [file]` | {ledger, project, regime, sound, shock, instruments, diagnose, audit, advise}; file? — JSON: {events}, {edits}, {series}, {record}, or {profile} |
| `skillgate` | `forge skillgate [-h] {tiers,critic,gain,taxonomy,curve,select,irreversibility,rollback,audit,advise} [file]` | {tiers, critic, gain, taxonomy, curve, select, irreversibility, rollback, audit, advise}; file? — JSON: {record}, {rows}, {candidates}, or {profile} |
| `skillos` | `forge skillos [-h] {build,screen,rank,audit} [file]` | {build, screen, rank, audit}; file? — JSON: {files, target_os}, {evidence}, or {rows} |
| `skillquality` | `forge skillquality [-h] {profile,predict} [file]` | {profile, predict}; file? — JSON: {skill} or {skill, references, k} |
| `skillret` | `forge skillret [-h] {calibrate,rank,apply} [file]` | {calibrate, rank, apply}; file? — JSON: {pairs}, {candidates, learned}, or {learned, skill} |
| `skills` | `forge skills [-h] [--map MAP] [--budget BUDGET] [--write] {stale,value,repair,prune,compile,optimize,conflict} [value]` | {stale, value, repair, prune, compile, optimize, conflict}; value? — value/repair/prune: the JSON file; --map MAP — repair: exact rename, old=new (repeatable); --budget BUDGET — prune: token budget (chars/4 estimate); --write — repair/prune: write the result back to the file |
| `slots` | `forge slots [-h] {suffix,slot,bind,rebind,graph,leak,compatibility,overhead,audit,advise} [file]` | {suffix, slot, bind, rebind, graph, leak, compatibility, overhead, audit, advise}; file? — JSON: {path, roots}, {value, kind}, {handle, table}, {rows}, or {profile} |
| `sparseval` | `forge sparseval [-h] {prior,posterior,sensitivity,value,brier,alc,calibration,audit,advise} [file]` | {prior, posterior, sensitivity, value, brier, alc, calibration, audit, advise}; file? — JSON: {rows}, {row}, {record}, or {profile} |
| `speculation` | `forge speculation [-h] {slack,window,validate,advise} [file]` | {slack, window, validate, advise}; file? — JSON: {calls:[{tool, latency_ms, blocking?, draftable?}], avg_action_ms?, min_slack_ms?} or {speculative:[{action, matched?, published?}]} or {profile} |
| `state-check` | `forge state-check [-h] {audit,drift,advise} [file]` | {audit, drift, advise}; file? — JSON: {items:[{key, held, source, acted?, from_record?, source_edited?}]} or {profile} |
| `stateev` | `forge stateev [-h] {state,delta,ack,recover,locality,budget,paired,benefit,audit,advise} [file]` | {state, delta, ack, recover, locality, budget, paired, benefit, audit, advise}; file? — JSON: {entries}, {row}, {rows}, {record}, or {profile} |
| `statesched` | `forge statesched [-h] {hrrn,queue,aging,batch,kv,predict,jct,compare,stability,advise} [file]` | {hrrn, queue, aging, batch, kv, predict, jct, compare, stability, advise}; file? — JSON: {wait, proc}, {row}, {segments}, {rows}, or {profile} |
| `status` | `forge status [-h]` |  |
| `stepzero` | `forge stepzero [-h] {peek,extract,bind} [file]` | {peek, extract, bind}; file? — JSON: {members, budget, protect} or {declared_name, body_sha, declared_sha} |
| `stress` | `forge stress [-h] {qualify,promote,pareto,parent,compare,transfer,advise} [file]` | {qualify, promote, pareto, parent, compare, transfer, advise}; file? — JSON: {candidate}, {result}, {candidates}, {front, seed}, {configs}, {stressors, recipients}, or {profile} |
| `subagent` | `forge subagent [-h] [--max-steps MAX_STEPS] {spawn,collect,status} [value]` | {spawn, collect, status}; value?; --max-steps MAX_STEPS |
| `swarm` | `forge swarm [-h] [--n-workers N_WORKERS] [--max-steps MAX_STEPS] goal` | goal; --n-workers N_WORKERS; --max-steps MAX_STEPS |
| `takeover` | `forge takeover [-h] {atom,update,delivery,rq1,rq2,decision,poststate,clarify,audit,advise} [file]` | {atom, update, delivery, rq1, rq2, decision, poststate, clarify, audit, advise}; file? — JSON: {record}, {before,change}, {rows}, or {pred,gold} |
| `tariff` | `forge tariff [-h] {charge,lifetime,coverage,bounds,quality,fairness,audit,advise} [file]` | {charge, lifetime, coverage, bounds, quality, fairness, audit, advise}; file? — JSON: {record}, {rows}, or {profile} |
| `tasks` | `forge tasks [-h] [--status STATUS] {ls,add,done,set} [value]` | {ls, add, done, set}; value?; --status STATUS |
| `teammate` | `forge teammate [-h] {dimensions,score,gate,drop,conflict,failure_mode,inheritance,audit,advise} [file]` | {dimensions, score, gate, drop, conflict, failure_mode, inheritance, audit, advise}; file? — JSON: {record} or {profile} |
| `teams` | `forge teams [-h] [--name NAME] [--symbol SYMBOL] [--color COLOR] [--description DESCRIPTION] [--regen] [--agent AGENT] [--lead LEAD] [--member MEMBER] [--slots SLOTS] {ls,get,new,set,rm,add,remove,models,bulk} [value] [extra]` | {ls, get, new, set, rm, add, remove, models, bulk}; value? — team id (or the name for `new`); --name NAME; --symbol SYMBOL; --color COLOR; --description DESCRIPTION; --regen — regenerate the team icon; --agent AGENT — A<number> or session id (add/remove); --lead LEAD — lead model (models); --member MEMBER — member model (models); --slots SLOTS — local slots N (models); extra? — bulk action: reset\\|compact\\|drop-old-plans\\|delete-sessions |
| `teamsafety` | `forge teamsafety [-h] {audit} [file]` | {audit}; file? — JSON: coordinator, members, safety_lead, safety_doc, jobs |
| `telegram` | `forge telegram [-h] [{status,setup,pair,unpair,reconnect,logout}] [value]` | {status, setup, pair, unpair, reconnect, logout}; value? — setup: bot token · pair: code · unpair: chat id |
| `threads` | `forge threads [-h] [--session SESSION]` | --session SESSION |
| `token-efficiency` | `forge token-efficiency [-h] {reduction,saving,advise} [file]` | {reduction, saving, advise}; file? — JSON: {mechanisms:{action_fusion\\|observation_pack\\|online_context_compact\\|evidence_preserving_reducer:{before_tokens, after_tokens}}, cost_per_1k?} or {profile} |
| `tool-definition-drift` | `forge tool-definition-drift [-h] {audit,advise} [file]` | {audit, advise}; file? — JSON: {baseline:[{name, description?, inputSchema?}], current:[...]} or {record} or {profile} |
| `toolext` | `forge toolext [-h] {verified,retention,gain,drift,decisions,cost,admit,audit,advise} [file]` | {verified, retention, gain, drift, decisions, cost, admit, audit, advise}; file? — JSON: {rows}, {record}, or {profile} |
| `toolgraph` | `forge toolgraph [-h] {build,feedback} [file]` | {build, feedback}; file? — JSON: catalog + transitions + probes (+ goal/candidate) |
| `tools` | `forge tools [-h] {ls,call,running,cancel} [value] [value2]` | {ls, call, running, cancel}; value?; value2? |
| `tracefp` | `forge tracefp [-h] {trace,profile,attribute,separation,budget,robustness,probes,audit,advise} [file]` | {trace, profile, attribute, separation, budget, robustness, probes, audit, advise}; file? — JSON: {steps}, {traces}, {profiles}, {rows}, or {profile} |
| `transfer` | `forge transfer [-h] {check,pool,ceiling,design,reversal,pooled,power,advise} [file]` | {check, pool, ceiling, design, reversal, pooled, power, advise}; file? — JSON: {rows}, {baseline}, {spec}, {phases}, {sd, effect}, or {profile} |
| `trap` | `forge trap [-h] {position,ablation,alert,scope,falsepositive} [file]` | {position, ablation, alert, scope, falsepositive}; file? — JSON: {bait, weakness}, {baseline, hardened, defended}, {event, rules}, {revocation, clients}, or {bait_use, legitimate} |
| `trial` | `forge trial [-h] {paired,noise,claim,mechanism,funnel,budget,advise} [file]` | {paired, noise, claim, mechanism, funnel, budget, advise}; file? — JSON: {rows}, {run1, run2}, {rows, strata, run1}, {stats}, {stages}, {points}, or {profile} |
| `typed` | `forge typed [-h] {build,allowed,tick,refines,split,charge,compliance,pressure,advise} [file]` | {build, allowed, tick, refines, split, charge, compliance, pressure, advise}; file? — JSON: protocol spec, {parent, child}, {budget, share}, {runs}, {rows}, or {profile} |
| `uncert` | `forge uncert [-h] {paired,alignment,subset,flips,correctness,entropy,sensitivity,audit,advise} [file]` | {paired, alignment, subset, flips, correctness, entropy, sensitivity, audit, advise}; file? — JSON: {row}, {rows}, {record}, or {profile} |
| `updategate` | `forge updategate [-h] {blocks,differential,confirm,localize,verify,risk,utility,admit,transfer,audit,advise} [file]` | {blocks, differential, confirm, localize, verify, risk, utility, admit, transfer, audit, advise}; file? — JSON: {items}, {rows}, {outcomes}, {rollbacks}, {row}, {records}, {record}, or {profile} |
| `validation` | `forge validation [-h] {risk,autonomy,controls,domains,evidence,calibrate,advise} [file]` | {risk, autonomy, controls, domains, evidence, calibrate, advise}; file? — JSON: {row}, {rows}, or {profile} |
| `values` | `forge values [-h] {statement,compare,solutions,oversight,progress,advise} [file]` | {statement, compare, solutions, oversight, progress, advise}; file? — JSON: {text, value}, {rows}, {profile}, or {rows} |
| `verified` | `forge verified [-h] {detect,summary} [file]` | {detect, summary}; file? — JSON: {cards} or {rows} |
| `voice` | `forge voice [-h] {status,stt,tts} [value]` | {status, stt, tts}; value? |
| `warrant` | `forge warrant [-h] {wrc,admissibility,transport,authorize,provenance,composition,selective,audit,advise} [file]` | {wrc, admissibility, transport, authorize, provenance, composition, selective, audit, advise}; file? — JSON: {record}, {items}, or {profile} |
| `webhooks` | `forge webhooks [-h] [--agent AGENT] [--aim AIM] [--mode {run,observe,triage}] [--event-field EVENT_FIELD] [--match-any MATCH_ANY] [--disabled] [--limit LIMIT] {ls,new,rm,deliveries,rotate,enable,disable} [value]` | {ls, new, rm, deliveries, rotate, enable, disable}; value? — hook id; --agent AGENT — org agent A<number> or session id; --aim AIM — the pre-bound brief (run/observe; optional standing scope for triage); --mode {run, observe, triage}; --event-field EVENT_FIELD — payload field naming the event (default: event); --match-any MATCH_ANY — comma-separated substrings; any match delivers; --disabled — create the inlet paused; --limit LIMIT — deliveries to list |
| `workreport` | `forge workreport [-h] {claims,audit,summary} [file]` | {claims, audit, summary}; file? — JSON: {text, calls, world} or {rows} |
| `workspace` | `forge workspace [-h] [--session SESSION] {show,set} [value]` | {show, set}; value? — folder path (set); --session SESSION — link to this session (set); omit to set the global default |
| `worktrees` | `forge worktrees [-h]` |  |
| `writeguard` | `forge writeguard [-h] {classify,grounding,commit,mediate,integrity,ablate,audit,advise} [file]` | {classify, grounding, commit, mediate, integrity, ablate, audit, advise}; file? — JSON: {record}, {request}, {plan}, {call,ground}, or {trace} |

#### Every declared ROUTES entry

| ROUTES key | Method | Path |
|---|---|---|
| `api_acp` | `POST` | `/api/acp` |
| `api_acp_connect` | `POST` | `/api/acp/connect` |
| `api_agent_runs` | `GET` | `/api/agent/runs` |
| `api_agents` | `POST` | `/api/agents` |
| `api_agents_tree` | `GET` | `/api/agents/tree` |
| `api_approvals` | `GET` | `/api/approvals` |
| `api_architect_access` | `POST` | `/api/architect/access` |
| `api_architect_reports` | `GET` | `/api/architect/reports` |
| `api_architect_status` | `GET` | `/api/architect/status` |
| `api_architect_writes` | `GET` | `/api/architect/writes` |
| `api_blackboard` | `GET` | `/api/blackboard` |
| `api_blackboard_post` | `POST` | `/api/blackboard` |
| `api_blackboard_watch` | `GET` | `/api/blackboard/watch` |
| `api_chat_live` | `GET` | `/api/chat/live` |
| `api_checkpoints` | `DELETE` | `/api/checkpoints` |
| `api_checkpoints_get` | `GET` | `/api/checkpoints` |
| `api_checkpoints_post` | `POST` | `/api/checkpoints` |
| `api_codebase_build` | `POST` | `/api/codebase/build` |
| `api_codebase_status` | `GET` | `/api/codebase/status` |
| `api_context_compact` | `POST` | `/api/context/compact` |
| `api_context_preview` | `POST` | `/api/context/preview` |
| `api_costs_refresh` | `POST` | `/api/costs/refresh` |
| `api_costs_reset` | `POST` | `/api/costs/reset` |
| `api_edits_approve` | `POST` | `/api/edits/approve` |
| `api_edits_reject` | `POST` | `/api/edits/reject` |
| `api_embedding_active` | `GET` | `/api/embedding/active` |
| `api_embedding_active_post` | `POST` | `/api/embedding/active` |
| `api_embedding_costs` | `GET` | `/api/embedding/costs` |
| `api_embedding_models` | `GET` | `/api/embedding/models` |
| `api_embedding_models_post` | `POST` | `/api/embedding/models` |
| `api_eval_run` | `POST` | `/api/eval/run` |
| `api_eval_tasks` | `GET` | `/api/eval/tasks` |
| `api_fs_write` | `POST` | `/api/fs/write` |
| `api_git_amend` | `POST` | `/api/git/amend` |
| `api_git_branch` | `POST` | `/api/git/branch` |
| `api_git_cherry_pick` | `POST` | `/api/git/cherry-pick` |
| `api_git_commit` | `POST` | `/api/git/commit` |
| `api_git_discard` | `POST` | `/api/git/discard` |
| `api_git_fetch` | `POST` | `/api/git/fetch` |
| `api_git_fork` | `POST` | `/api/git/fork` |
| `api_git_history` | `GET` | `/api/git/history` |
| `api_git_history_abort` | `POST` | `/api/git/history` |
| `api_git_pull` | `POST` | `/api/git/pull` |
| `api_git_push` | `POST` | `/api/git/push` |
| `api_git_reset` | `POST` | `/api/git/reset` |
| `api_git_revert` | `POST` | `/api/git/revert` |
| `api_git_stage` | `POST` | `/api/git/stage` |
| `api_git_switch` | `POST` | `/api/git/switch` |
| `api_git_sync` | `POST` | `/api/git/sync` |
| `api_git_tag` | `POST` | `/api/git/tag` |
| `api_git_worktree` | `POST` | `/api/git/worktree` |
| `api_goal_post` | `POST` | `/api/goal` |
| `api_health` | `GET` | `/api/health` |
| `api_improve` | `GET` | `/api/improve` |
| `api_improve_post` | `POST` | `/api/improve` |
| `api_improvement` | `GET` | `/api/improvement` |
| `api_improvement_review` | `POST` | `/api/improvement/review` |
| `api_improvement_review_apply` | `POST` | `/api/improvement/review/apply` |
| `api_jobs` | `GET` | `/api/jobs` |
| `api_jobs_patch` | `PATCH` | `/api/jobs` |
| `api_jobs_post` | `POST` | `/api/jobs` |
| `api_jobs_wake` | `POST` | `/api/jobs/wake` |
| `api_jobs_prune` | `POST` | `/api/jobs/prune` |
| `api_knowledge_discover` | `POST` | `/api/knowledge/discover` |
| `api_knowledge_import` | `POST` | `/api/knowledge/import` |
| `api_knowledge_notebooks` | `GET` | `/api/knowledge/notebooks` |
| `api_knowledge_notebooks_post` | `POST` | `/api/knowledge/notebooks` |
| `api_knowledge_read` | `GET` | `/api/knowledge/read` |
| `api_knowledge_research` | `POST` | `/api/knowledge/research` |
| `api_knowledge_search` | `POST` | `/api/knowledge/search` |
| `api_knowledge_sources` | `POST` | `/api/knowledge/sources` |
| `api_knowledge_status` | `GET` | `/api/knowledge/status` |
| `api_market_import_remote` | `POST` | `/api/market/import-remote` |
| `api_market_install` | `POST` | `/api/market/install` |
| `api_market_installed` | `GET` | `/api/market/installed` |
| `api_market_plugin_import` | `POST` | `/api/market/plugin-import` |
| `api_market_plugin_scan` | `GET` | `/api/market/plugin-scan` |
| `api_market_sources` | `GET` | `/api/market/sources` |
| `api_market_sync` | `POST` | `/api/market/sync` |
| `api_market_sync_status` | `GET` | `/api/market/sync/status` |
| `api_mcp_clients` | `GET` | `/api/mcp/clients` |
| `api_mcp_clients_post` | `POST` | `/api/mcp/clients` |
| `api_mcp_clients_remove` | `POST` | `/api/mcp/clients/remove` |
| `api_mcp_local_file` | `POST` | `/api/mcp/local-file` |
| `api_mcp_reload` | `POST` | `/api/mcp/reload` |
| `api_memory` | `POST` | `/api/memory` |
| `api_meta` | `GET` | `/api/meta` |
| `api_meta_get` | `GET` | `/api/meta?action=best` |
| `api_meta_post` | `POST` | `/api/meta` |
| `api_metrics` | `GET` | `/api/metrics` |
| `api_model_ensure` | `POST` | `/api/model/ensure` |
| `api_models` | `GET` | `/api/models` |
| `api_orbit_sessions` | `POST` | `/api/orbit/sessions` |
| `api_plan` | `POST` | `/api/plan` |
| `api_plan_generate` | `POST` | `/api/plan/generate` |
| `api_plan_toggle` | `POST` | `/api/plan/toggle` |
| `api_providers` | `GET` | `/api/providers` |
| `api_providers_default` | `POST` | `/api/providers/default` |
| `api_providers_post` | `POST` | `/api/providers` |
| `api_research_model` | `GET` | `/api/research/model` |
| `api_research_model_post` | `POST` | `/api/research/model` |
| `api_roles` | `POST` | `/api/roles` |
| `api_routines` | `GET` | `/api/routines` |
| `api_routines_post` | `POST` | `/api/routines` |
| `api_routing` | `GET` | `/api/routing` |
| `api_routing_post` | `POST` | `/api/routing` |
| `api_rules_post` | `POST` | `/api/rules` |
| `api_runs` | `GET` | `/api/runs` |
| `api_sessions` | `GET` | `/api/sessions` |
| `api_sessions_post` | `POST` | `/api/sessions` |
| `api_subagent_collect` | `POST` | `/api/subagent/collect` |
| `api_subagent_spawn` | `POST` | `/api/subagent/spawn` |
| `api_tasks` | `GET` | `/api/tasks` |
| `api_tasks_patch` | `PATCH` | `/api/tasks` |
| `api_tasks_post` | `POST` | `/api/tasks` |
| `api_teams` | `GET` | `/api/teams` |
| `api_teams_post` | `POST` | `/api/teams` |
| `api_threads` | `GET` | `/api/threads` |
| `api_thread_hide` | `POST` | `/api/thread_hide` |
| `api_tools` | `GET` | `/api/tools` |
| `api_tools_call` | `POST` | `/api/tools/call` |
| `api_tools_cancel` | `POST` | `/api/tools/cancel` |
| `api_tools_running` | `GET` | `/api/tools/running` |
| `api_voice_status` | `GET` | `/api/voice/status` |
| `api_voice_stt` | `POST` | `/api/voice/stt` |
| `api_voice_tts` | `POST` | `/api/voice/tts` |
| `api_webhooks` | `GET` | `/api/webhooks` |
| `api_webhooks_post` | `POST` | `/api/webhooks` |
| `api_workspace_post` | `POST` | `/api/workspace` |
| `chat` | `POST` | `/api/chat` |
| `control` | `POST` | `/api/agent/control` |
| `feed` | `GET` | `/api/feed` |
| `hooks` | `GET` | `/api/hooks` |
| `mcp` | `POST` | `/mcp` |
| `sandbox` | `GET` | `/api/sandbox?force=1` |
| `self` | `GET` | `/api/self` |
| `selfcheck` | `GET` | `/api/selfcheck` |
| `status` | `GET` | `/api/status` |
| `swarm` | `POST` | `/api/swarm/run` |
| `telegram_logout` | `POST` | `/api/telegram/logout` |
| `telegram_pair` | `POST` | `/api/telegram/pair` |
| `telegram_reconnect` | `POST` | `/api/telegram/reconnect` |
| `telegram_setup` | `POST` | `/api/telegram/setup` |
| `telegram_status` | `GET` | `/api/telegram/status` |
| `telegram_unpair` | `POST` | `/api/telegram/unpair` |

## 3. Full endpoint coverage

Every route `forge.py` calls is listed below, and `2bbf257b95b4` pins that each one exists on the server
under the same HTTP method — a renamed route fails the battery, not the first terminal run; `ec59f9086383`
pins that this table lists every one of them.
Coverage is **not** total: the CLI calls only a subset of the server's `/api/*` routes. The rest are
WebUI-only surfaces (the config editors, the artifact and filesystem browsers, the architect /
improvement / cost panels, and the marketplace's single-item plus `/api/skills` and `/api/connectors/*`
views). The marketplace's operator actions ARE covered (see §2). Adding a verb for a WebUI-only route
is a deliberate change with its own test, not a missing line in this table.

**Document surface** (shared by the WebUI, the CLI and the agent's `docs` tool):
`GET /api/slash` (the `/` catalogue), `GET /api/docs` (the active plan/spec
document), `POST /api/docs/{plan,spec,approve,implement,reject,unlock}`. One
backend (`plan/docs.py`), no per-surface policy; the composer's `/plan`·`/spec`
are aliases of the same verbs.

| HTTP | Path | CLI |
|---|---|---|
| GET | `/` `/index.html` | (WebUI) |
| GET | `/api/self` | `self` |
| GET | `/api/context` | `context show` |
| GET | `/api/context/editor` | (thin client — the editor's live view read back; no CLI verb) |
| GET | `/api/status` | `status` |
| GET | `/api/models` | `models ls` |
| GET | `/api/providers` | `providers` |
| GET | `/api/selfcheck` | `selfcheck` |
| GET | `/api/feed` | `feed` |
| GET | `/api/plan` | `plan show` |
| GET | `/api/tasks` | `tasks ls` |
| GET | `/api/sessions` | `sessions ls` |
| GET | `/api/sessions/new` | `sessions new --workspace DIR` (the WebUI first-open route) |
| GET | `/api/docs` | `docs status` |
| GET | `/api/history` | `sessions history`, `sessions card HANDLE` (`?card=<handle>` returns that one card) |
| GET | `/api/eval/tasks` | `eval tasks` |
| GET | `/api/voice/status` | `voice status` |
| GET | `/api/tools` | `tools ls` |
| GET | `/api/tools/running` | `tools running` |
| GET | `/api/chat/live` | `worktrees` (liveness), `watch` — the server's answer to "is a turn in flight" |
| GET | `/api/hooks` | `hooks` |
| GET | `/api/sandbox` | `sandbox` |
| GET | `/api/approvals` | `approvals ls` |
| GET | `/api/approvals/<id>` | `approvals show` |
| GET | `/api/events` | `events` |
| GET | `/api/events/<id>/lineage` | `events --lineage ID` |
| GET | `/api/agent/runs` | `runs ls` |
| GET | `/api/agent/runs/<id>` | `runs show` |
| GET | `/api/runs` | `runs summary` |
| GET | `/api/runs/<id>/trace` | `runs trace` |
| GET | `/api/sessions/<id>/graph` | `sessions graph` |
| GET | `/api/sessions/<id>/trace-tree` | `sessions tree` |
| GET | `/api/memory` | `memory search` |
| GET | `/api/mcp/clients` | `acp list` |
| GET | `/api/subagent` | `subagent status` |
| GET | `/api/meta` | `meta status` / `meta best` |
| GET | `/api/blackboard` | `blackboard get` |
| GET | `/api/blackboard/watch` | `blackboard watch` |
| GET | `/api/checkpoints` | `checkpoints ls` |
| GET | `/api/checkpoints/<id>` | `checkpoints show` |
| GET | `/api/routing` | `routing show` |
| GET | `/api/knowledge/status` | `knowledge status` |
| GET | `/api/knowledge/notebooks` | `knowledge notebooks` |
| GET | `/api/knowledge/sources` | (source list for a notebook) |
| GET | `/api/knowledge/search` | `knowledge search` |
| GET | `/api/knowledge/read` | (read one indexed source/chunk) |
| GET | `/api/research/model` | `research ls` / `research active` |
| GET | `/api/codebase/status` | `index status` |
| GET | `/api/codebase/search` | `index search` |
| GET | `/api/embedding/models` `/api/embedding/active` `/api/embedding/costs` | `embedding models` / `embedding active` / `embedding costs` |
| GET | `/api/telegram/status` | `telegram status` |
| GET | `/api/market/plugin-scan` | `market plugin-scan` |
| POST | `/api/chat` `/api/chat/stream` | `chat` / `chat --stream` |
| POST | `/api/agent/run` | `agent` |
| POST | `/api/agent/run/stream` | `paperclip-bot` (Paperclip child) |
| POST | `/api/model/ensure` | `models ensure` |
| POST | `/api/plan` | `plan set` |
| POST | `/api/plan/generate` | `plan generate` |
| POST | `/api/plan/toggle` | `plan toggle` |
| POST | `/api/tasks` | `tasks add` |
| POST | `/api/runs/<id>/graph/nodes` | `runs node` |
| POST | `/api/sessions/<id>/graph/reset` | `sessions reset` |
| POST | `/api/thread_hide` | (WebUI-only — the `/thread hide` display-cutoff control; no CLI verb; `{session, undo?}` sets/clears `ui_from`, the model's context is untouched) |
| POST | `/api/context/compact` | `context compact` |
| POST | `/api/context/preview` | `context preview` |
| POST | `/api/context/editor` | (thin client — stores selection/range/diagnostics for the next turn) |
| POST | `/api/sessions/<id>/chat` | (thin client — one message, one JSON reply; the same handler as `/api/chat`) |
| POST | `/api/sessions` | `sessions new` |
| POST | `/api/sessions/<id>/fork` | `sessions fork` |
| POST | `/api/sessions/<id>/counterfactual` | `sessions counterfactual HANDLE --arg k=v` (one read-only call re-executed with one fact changed; the response carries the `repair` the moved fact implies) |
| POST | `/api/sessions/<id>/counterfactual/model` | `sessions model-counterfactual INDEX --content "text"` (one stored message replaced; the model re-asked, nothing executed; `-1` = last intervenable message; verdict `same-action`/`different-action`/`no-action`) |
| POST | `/api/sessions/<id>/counterfactual/chain` | `sessions counterfactual-chain '[{"handle":"#a","change":{…}}, …]'` (CausalFlow causal score over SEVERAL recorded steps: each replayed, then aggregated; `single-culprit`/`multiple-sufficient`/`no-single-culprit`; bounded at 12 steps) |
| POST | `/api/docs/plan` | `docs plan` |
| POST | `/api/docs/spec` | `docs spec` |
| POST | `/api/docs/approve` | `docs approve [--implement]` |
| POST | `/api/docs/implement` | `docs implement` |
| POST | `/api/docs/reject` | `docs reject` |
| POST | `/api/docs/unlock` | `docs unlock` |
| POST | `/api/eval/run` | `eval run` |
| POST | `/api/voice/stt` | `voice stt` |
| POST | `/api/voice/tts` | `voice tts` |
| POST | `/api/tools` | (a web/operator write — no CLI verb; refused when the body carries a session) |
| POST | `/api/tools/call` | `tools call` |
| POST | `/api/tools/cancel` | `tools cancel` |
| POST | `/api/approvals/<id>` | `approvals approve/deny` |
| POST | `/api/agent/control` | `control` |
| POST | `/api/memory` | `memory store` |
| POST | `/api/subagent/spawn` | `subagent spawn` |
| POST | `/api/subagent/collect` | `subagent collect` |
| POST | `/api/meta` | `meta run` |
| POST | `/api/acp` | `acp server` |
| POST | `/api/acp/connect` | `acp connect` |
| POST | `/api/blackboard` | `blackboard post` |
| POST | `/api/swarm/run` | `swarm` |
| POST | `/api/checkpoints` | `checkpoints create` |
| POST | `/api/checkpoints/<id>/rollback` | `checkpoints rollback` |
| POST | `/api/routing` | `routing update` |
| POST | `/api/knowledge/notebooks` | `knowledge create` |
| POST | `/api/knowledge/sources` | `knowledge add` |
| POST | `/api/knowledge/discover` | `knowledge discover` |
| POST | `/api/knowledge/import` | `knowledge import` |
| POST | `/api/knowledge/research` | `knowledge research` |
| POST | `/api/knowledge/search` | `knowledge search` (hybrid when the backend is warm) |
| POST | `/api/research/model` | `research set` |
| POST | `/api/codebase/build` | `index build` |
| POST | `/api/embedding/active` | `embedding set` |
| POST | `/api/embedding/models` | `embedding add` / `embedding remove` |
| POST | `/api/telegram/setup` `/api/telegram/pair` `/api/telegram/unpair` `/api/telegram/reconnect` `/api/telegram/logout` | `telegram setup` / `pair` / `unpair` / `reconnect` / `logout` |
| POST | `/api/market/plugin-import` | `market plugin-add` |
| POST | `/api/mcp/clients` `/api/mcp/clients/remove` `/api/mcp/reload` `/api/mcp/local-file` | `mcp add` / `mcp remove` / `mcp reload` / `mcp local-file` |
| POST | `/api/providers` `/api/providers/default` | `providers add` / `rm` / `rm-model` / `default` |
| POST | `/api/orbit/sessions` | `agents new` (the Orbit/WebUI session-create twin) |
| POST | `/mcp` | `mcp` |
| PATCH | `/api/tasks` | `tasks done` / `tasks set` |
| DELETE | `/api/sessions/<id>` | `sessions rm` |
| DELETE | `/api/context/editor?session=ID` | (thin client — drops the live editor view) |
| GET | `/api/agents` `/api/agents/tree` | `agents ls` |
| GET | `/api/agents/<sid>` `/api/agents/<sid>/chain` | delete-guards / chain of command |
| POST | `/api/agents` | `agents new` / `agents set` |
| DELETE | `/api/agents/<sid>` | `agents rm` |
| GET | `/api/jobs` `/api/jobs/<id>` | `jobs ls` / `jobs get` |
| POST | `/api/jobs` `/api/jobs/<id>/dispatch` `/api/jobs/<id>/comment` `/api/jobs/wake` `/api/jobs/prune` | `jobs new` / `jobs run` / `jobs comment` / `jobs wake` / `jobs prune` |
| PATCH | `/api/jobs` | `jobs set` (edit a job's aim / labels / priority; 55e40a9f2961) |
| GET | `/api/routines` `/api/routines/<id>` | `routines ls` |
| POST | `/api/routines` `/api/routines/<id>/<action>` | `routines new` / `routines enable\|disable` |
| DELETE | `/api/routines/<id>` | `routines rm` |
| GET | `/api/webhooks` | `webhooks ls` |
| POST | `/api/webhooks` | `webhooks new` / `webhooks enable\|disable` |
| DELETE | `/api/webhooks/<id>` | `webhooks rm` |
| GET | `/api/webhooks/<id>/deliveries` | `webhooks deliveries` |
| POST | `/api/webhooks/<id>/rotate` | `webhooks rotate` |
| GET | `/api/teams` | `teams ls` |
| POST | `/api/teams` | `teams new` |
| GET | `/api/teams/<id>` | `teams get` |
| POST | `/api/teams/<id>` `/api/teams/<id>/members` `/api/teams/<id>/models` `/api/teams/<id>/<action>` | `teams set` / `teams add\|remove` / `teams models` / `teams bulk` |
| DELETE | `/api/teams/<id>` | `teams rm` |
| GET | `/api/roles?session=` | `roles show` |
| POST | `/api/roles` | `roles set` / `roles clear` |
| DELETE | `/api/roles?session=` | `roles reset` |
| GET | `/api/rules?session=` | `rules show` / `rules audit` |
| POST | `/api/rules` | `rules save` / `rules apply` |
| GET | `/api/goal?session=` | `goal show` |
| POST | `/api/goal` | `goal start` / `pause` / `resume` / `edit` / `verify` / `delete` |
| GET | `/api/costs?session=` | `costs show` |
| POST | `/api/costs/refresh` | `costs refresh` |
| POST | `/api/costs/reset` | `costs reset` |
| GET | `/api/artifacts?session=` | `artifacts` |
| GET | `/api/git/repos` | `git repos` |
| GET | `/api/git/status` | `git status` |
| GET | `/api/git/diff` | `git diff` |
| GET | `/api/git/log` | `git log` |
| GET | `/api/git/branches` | `git branches` |
| GET | `/api/git/tags` | `git tags` |
| GET | `/api/git/history` | `git history` / `git conflicts` |
| POST | `/api/git/stage` | `git stage` |
| POST | `/api/git/discard` | `git discard` |
| POST | `/api/git/commit` | `git commit` |
| POST | `/api/git/amend` | `git amend` |
| POST | `/api/git/switch` | `git switch` |
| POST | `/api/git/fetch` | `git fetch` |
| POST | `/api/git/pull` | `git pull` |
| POST | `/api/git/push` | `git push` |
| POST | `/api/git/sync` | `git sync` |
| POST | `/api/git/branch` | `git branch-create` / `branch-delete` / `branch-rename` |
| POST | `/api/git/worktree` | `git worktree-add` / `worktree-remove` / `worktree-prune` / `worktree-lock` / `worktree-unlock` |
| POST | `/api/git/fork` | `git fork` |
| POST | `/api/git/tag` | `git tag-create` / `tag-delete` / `tag-push` |
| POST | `/api/git/cherry-pick` | `git cherry-pick` |
| POST | `/api/git/revert` | `git revert` |
| POST | `/api/git/reset` | `git reset` |
| POST | `/api/git/history` | `git history-abort` |
| GET | `/api/workspace?session=` | `workspace show` |
| POST | `/api/workspace` | `workspace set` |
| GET | `/api/fs/list` | `fs ls` |
| GET | `/api/fs/dirs` | `fs dirs` |
| GET | `/api/fs/find` | `fs find` |
| GET | `/api/fs/read` | `fs read` |
| POST | `/api/fs/write` | `fs write` |
| POST | `/api/fs/mkdir` | — (WebUI folder browser) |
| GET | `/api/improve` | `improve ls` |
| POST | `/api/improve` | `improve approve` / `improve deny` |
| GET | `/api/improvement` | `improve show` |
| POST | `/api/improvement/review` | `improve review` |
| POST | `/api/improvement/review/apply` | `improve review-apply` |
| GET | `/api/edits` | `edits ls` |
| GET | `/api/edits/diff` | `edits diff` |
| POST | `/api/edits/approve` | `edits approve` |
| POST | `/api/edits/reject` | `edits reject` |
| GET | `/api/diagnostics` | `diagnostics` |
| GET | `/api/metrics` | `metrics` |
| GET | `/api/health` | `health` |
| GET | `/api/threads` | `threads` |
| GET | `/api/architect/status` | `architect status` |
| GET | `/api/architect/reports` | `architect reports` |
| GET | `/api/architect/writes` | `architect writes` |
| POST | `/api/architect/access` | `architect access` |
| GET | `/api/market/catalog` | `market ls` |
| GET | `/api/market/sources` | `market sources` |
| GET | `/api/market/sync/status` | `market status` |
| POST | `/api/market/sync` | `market sync` |
| GET | `/api/market/remote` | `market remote` |
| POST | `/api/market/import-remote` | `market import` |
| POST | `/api/market/install` | `market install` |
| GET | `/api/market/installed` | `market installed` |
| DELETE | `/api/market/installed/<id>` | `market rm` |
| DELETE | `/api/checkpoints` | `checkpoints prune` (the store's own pruning policy) |

---

## 4. Streaming (SSE) commands

These connect to a `text/event-stream` and print until `Ctrl-C` / completion:

* `chat "msg" --stream` — the turn as the chat renders it: the model's text,
  reasoning on the `think` channel, and the render events
  `→ tool args` / `← result` / `[harness:kind] note` / `[approval] tool id` /
  `[plan] …` / `[verify] …`. The server sends them on this same stream
  (`httpapi.chat_stream_gen` passes `_emit` to `chat_once`), so the terminal sees
  what the WebUI card stack shows.
* `agent "goal"` — `agent.iteration`, `agent.thought`, `agent.observation`,
  `agent.finish`.
* `feed` — the loopback event feed (`backlog` + live events), all sessions.
* `blackboard watch` — new blackboard entries.

### 4.1 Reading the flow afterwards (no streaming)

| Question | Command |
|---|---|
| what was said, full text | `sessions history <ID\|AX> --full` |
| what tools ran, with args and output | same `--full` (cards section), or `events --session <SID> --kind tool.result` |
| what the harness injected (nudges, gates) | `events --session <SID> --kind harness.inject` |
| why it failed | `sessions tree <ID\|AX>` |

`events` prints newest first and truncates each payload at 140 chars; `--full` does not
truncate the transcript. Use `events` to locate, `--full` to read.

### 4.2 Following a turn that was started somewhere else

A turn started by the WebUI, a job, a routine or another terminal keeps running when
your client disconnects — the CLI never re-attaches by itself. The two endpoints the
WebUI uses work from `curl` too (token in `~/.longrun/config/env`):

```bash
# is anything running right now? (the same gate before a restart)
curl -s -H "Authorization: Bearer $LONGRUN_TOKEN" http://127.0.0.1:8790/api/chat/live
# {"active": ["<SID>", …]}  ->  follow that turn from its durable log
curl -N -s -H "Authorization: Bearer $LONGRUN_TOKEN" \
  "http://127.0.0.1:8790/api/chat/attach?session=<SID>"
```

`attach` replays the turn's events (`chat.delta`, `tool.call`, `tool.result`,
`harness.inject`, approvals, plan/verify) and then tails new ones until `done`, so a
reconnected client shows exactly what a turn begun in that tab would show.

---

## 5. Notes

* `forge.py` never talks to the model directly — it only calls the REST API. The
  same policy (compaction, routing, approvals) applies as in the WebUI/app.
* `models ensure` and `eval run` can be slow (model load / multiple turns).
* Add a shell alias for convenience:
  `alias forge="python3 /path/to/longrun/forge.py"` (your clone's path).

---

## 6. Live test recipe — sessions and documents, end to end

The one recipe to run after touching `forge.py`, the session routes or `/api/docs*`:
it exercises **every** session and document verb against a real running service, in
order, on a throwaway session and workspace. It is the executable twin of
`.agent/trash/cli_session_probe.py` (22/22 on 2026-11-16); the deterministic twin is
`tests/acceptance/e1bc47d8e723_cli_command_cases.py` M1–M16 + `daa8986e62f3`.

**Runtime changes:** this recipe proves the CLIENT. Before it, the service must run the code
under test — project rules §"The testing head verifies ONLY what it can reach — check before
you dispatch" owns the gate: battery on the final tree, idle restart, `ActiveEnterTimestamp`
newer than the newest `src/`/`webui/` mtime, and another restart if any source file changed
afterwards.
A recipe that passes against a stale process proves the stale process.

```bash
#!/usr/bin/env bash
# Live smoke: sessions + documents through the CLI only. Fails loudly on the first red.
set -euo pipefail
cd /path/to/longrun
forge(){ python3 forge.py "$@"; }
step(){ printf '\n── %s\n' "$*"; }
need(){ grep -q -- "$2" <<<"$1" || { printf 'FAIL: %s\n%s\n' "$3" "$1"; exit 1; }; }

# 0. Isolate: a throwaway pointer + workspace. Your real current session and the repo stay untouched.
export LONGRUN_CLI_STATE="$(mktemp -d)/cli_session.json"
WS="$(mktemp -d)"

# 1. Create: prints the id AND makes it current.
step "sessions new"
OUT=$(forge sessions new "cli smoke" --workspace "$WS"); echo "$OUT"
SID=$(grep -o '"id": "[0-9a-f]*"' <<<"$OUT" | cut -d'"' -f4); [ -n "$SID" ] || { echo "FAIL: no id"; exit 1; }

# 2. The pointer, and use = the same validation a switch runs.
step "sessions current / use"
[ "$(forge sessions current)" = "$SID" ] || { echo "FAIL: pointer not set"; exit 1; }
forge sessions use "$SID"

# 3. A turn lands in THAT session and prints its address (the defect this recipe was born from).
step "chat (no --session)"
OUT=$(forge chat "Reply with exactly PONG"); echo "$OUT"
need "$OUT" "^session: $SID$" "the turn did not land in the current session"
need "$OUT" "PONG" "no reply"

# 4. --new: a fresh session on demand; then come back to the probe one.
step "chat --new, then sessions use"
forge chat "second" --new
forge sessions use "$SID"

# 5. Look inside — no id anywhere: everything reads the current session.
step "history / tree / graph / context / ls"
forge sessions history          # every turn, role by role
forge sessions tree             # stage→step tree + the first failed step
forge sessions graph            # the plan/todo graph as JSON
forge context show              # tokens, pct, what the model actually sees
forge sessions ls               # the current row is marked with * and shows "N msg"

# 6. A plan: written under $WS/.longrun/documents/plans/, recorded, session LOCKED.
step "docs plan + status"
forge docs plan "Add a health endpoint that returns the build sha"
OUT=$(forge docs status); echo "$OUT"
need "$OUT" "plan_mode=True" "the plan did not lock the session"
need "$OUT" "status=proposed" "the plan is not proposed"

# 7. Approve the CONTENT, then authorise the IMPLEMENTATION (two decisions).
step "docs approve + docs implement"
forge docs approve
OUT=$(forge docs status); echo "$OUT"
need "$OUT" "plan_mode=True" "approve alone must NOT release the gate"
need "$OUT" "status=approved" "the decision was not recorded"
forge docs implement
OUT=$(forge docs status); echo "$OUT"
need "$OUT" "plan_mode=False" "implement did not release the gate"
need "$OUT" "implement=True" "the authorisation was not recorded"

# 8. A spec: THREE files (spec.md, tasks.md, checklist.md) and the lock again.
step "docs spec"
forge docs spec "Tiny uptime route with a test plan"
forge docs status               # kind=spec + the three paths

# 9. Reject: recorded, gate released, the files stay.
step "docs reject"
forge docs reject
OUT=$(forge docs status); echo "$OUT"
need "$OUT" "plan_mode=False" "reject did not release the gate"

# 10. Abandon: generate, then unlock — the record is dropped, the file stays on disk.
step "docs unlock"
forge docs spec "One more, abandoned mid-way"
forge docs unlock
OUT=$(forge docs status); echo "$OUT"
need "$OUT" "plan_mode=False" "unlock did not release the gate"

# 11. Delete: the pointer follows (a rm of ANOTHER session would keep it).
step "sessions rm"
forge sessions rm "$SID"
forge sessions current          # -> none — run `sessions new` or `sessions use ID`
```

What each step pins:

| Step | Proves |
|---|---|
| 1–2 | `sessions new` returns a real id and makes it current; `use` validates before switching |
| 3 | a bare `chat` writes to the **current** session and prints `session: <id>` — never an anonymous row |
| 4 | `--new` still gives a one-shot fresh session; coming back is one `use` |
| 5 | history / tree / graph / context / ls read the current session when the id is omitted |
| 6–10 | the seven document verbs: `plan` and `spec` write + lock, `status` reads, `approve` decides the content (gate stays closed), `implement` opens it, `reject`/`unlock` release |
| 11 | deleting the current session clears the pointer instead of leaving a dead id |

Traps this recipe is built to catch (each one was a real defect):

* **An empty session is not a chat bug.** `messages: []` means no turn was ever sent
  to that id. Step 3 is the guard: the id is printed and it is current, so a turn
  cannot silently land elsewhere.
* **Never wrap `chat` in `timeout N`.** Closing the client socket makes the server
  abort the turn (`httpapi.watch_client`). Use `--stream` to watch, `control abort`
  to stop.
* **A document write refuses while a turn runs in that session** (`error: a chat turn
  is running…`, exit 1) and a second generate is refused while the first is still
  working. Wait, then retry — do not force it.
* **`docs plan` costs one model call (~10 s), `docs spec` about three (`~2–4 min`).**
  A red `timeout` here is almost always the model, not the CLI: read the message.
* **The files land in `<workspace>/.longrun/documents/`** (`plans/…md`,
  `specs/<slug>/{spec,tasks,checklist}.md`), i.e. under the throwaway `$WS` above —
  never in the repo when you follow the recipe.
* **One pointer per machine.** Two CLIs in parallel share the last value; use a
  distinct `LONGRUN_CLI_STATE` per job (as step 0 does).

