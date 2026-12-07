# Orchestration parity — plan first, fan out, verify the close

Status: implemented on `evo/parity-orchestration` (base `c2b0be0b`)
Date: 2026-12-05
Owner: operator request ("all the points, it is very severe")

## 1. Context and evidence

The operator ran the same prompt in TRAE and in Longrun:

> `https://youtu.be/RwSXwlyuIpI…` Look at the link attached. And do you see, think
> that the longer run is complaint with those rules? Everywhere. Are there papers
> on arXiv, for example, or on the web that explain better how to achieve those goals?

TRAE answered it with a todo list and an audit step that opened **three parallel
subagent cards**. Longrun (session `5950278a8155`, workspace this repo) behaved
differently, measured from the run ledger and the event log:

| metric | value |
|---|---|
| duration | 79.6 s |
| model | `deepseek:deepseek-flash` |
| real tool steps | **12 of 12** (`chat_tool_steps`) |
| tool calls | 16 (shell, fs.read, web.fetch/search) |
| `subagent` calls | **0** |
| todo nodes | **0** |
| stop reason | `goal_reached` |
| final answer (own text) | “NON ANCORA DIMOSTRATO — … manca la parte decisiva” |

So the harness recorded *goal reached* for a turn whose own answer declared the
work unfinished, and the turn never decomposed the audit.

## 2. Root causes

1. **A round was too small for the shape of the task.** `chat_tool_steps: 12`
   (`config/tools.yaml`) had to cover transcribe → measure 386 files → read the
   output → research → compose. The turn spent all 12 and stopped.
2. **The cheapest model drove orchestration.** `roles.chat` / `roles.agent` were
   `deepseek:deepseek-flash`. The model cascade was inert (“tiers identical”),
   and `_role_refs` resolved the *small* tier from `roles.subagent`, so an
   enabled cascade would have overridden the session model with the child model.
3. **Decomposition was optional and contradicted.** The prompt said “do not
   delegate the whole task” and “work ONE step at a time”, but never “independent
   steps run together”; the batch/subagent contract existed (`api_v02.tool_context`)
   with no decision rule attached to it.
4. **`keepgoing` decides on the task list.** With zero nodes it returns
   `goal_reached` regardless of the work done (`plan/keepgoing.py`). The model
   skipped `todo.write`, so no continuation round was ever possible. The
   independent verifier (`plan/turn_verify.py`) ran only on the *normal* close;
   the **forced close** path skipped it, which is exactly the path this turn took.
5. **The transcription skill was not discoverable.** `yt-whisper-skill` existed
   outside the skills store, so the model hand-rolled `yt-dlp`, hit YouTube 429
   and scraped a third-party transcript.

## 3. Design

### 3.1 Budget (fix 1)

- `context.chat_tool_steps`: 12 → **32**
- `context.chat_tool_iters`: 144 → **360** (must stay ≥ steps × `keepgoing_max`;
  2026-12-06 raised `keepgoing_max` 8 → 16, so the row moved 360 → **616**, i.e.
  32 × 16 = 512, plus bookkeeping)
- new `context.plan_first_steps`: **3** — the threshold used by 3.4
- `model/context_limits.py` DEFAULTS + ENV (`LONGRUN_PLAN_FIRST_STEPS`),
  `config/tools.yaml`, and the `BOUND` map in `d9ec5b4753bb` updated together.

No literal budget is introduced: every value resolves through the one config
chain, and `9041ac882082` still holds `iters ≥ steps × keepgoing_max`.

### 3.2 Routing (fix 2)

- `roles.chat` and `roles.agent` → `openrouter:z-ai/glm-5.3-flashx`
  (fallback `deepseek:deepseek-flash`).
- `roles.subagent` stays `deepseek:deepseek-flash`: children are narrow, bounded
  tasks; parallel fan-out must not multiply the most expensive tier by four.
- `harness/model_cascade.py::_role_refs` now resolves **(small = `roles.chat`,
  large = `roles.agent`)**, not `roles.subagent`. With the shipped config the two
  tiers are the same model, so the cascade reports “tiers identical” and never
  overrides the session model; if the operator later separates the tiers, the
  cascade activates with the intended semantics.
- `74cf68917061`'s rule (reviewer must differ from the producing roles) still holds:
  `reviewer` remains `glm-5.3-flash`, distinct from `glm-5.3-flashx`.

**Assumption to validate in production:** `glm-5.3-flashx` is the stronger
orchestration tier already used for `team_lead`. If it is unavailable at the
provider, the per-role fallback lands on `deepseek-flash` and behaviour degrades
to today's — no hard failure.

### 3.3 Fan-out (fix 3)

Three layers, one wording:

1. **Standing rule** in `TASK_POLICY` and `CHAT_TOOL_PROMPT`: open steps with no
   `deps` between them run together in ONE `batch`, one `subagent` per step,
   each `aim` self-contained; the batch is concurrent (`max_parallel`).
2. **Deterministic test of independence**: `agent._independent_open_nodes(nodes)`
   returns the open nodes whose `deps` do not point at another open node and
   whose `parent` (if any) is not open. A chain returns one node; a fan returns
   all; a synthesis step is held back by its dependencies.
3. **Moment-specific push**: `agent._fanout_text(nodes)` is appended to the
   existing injection at two moments — right after `todo.write` persists the plan,
   and on a keepgoing round refill — once per turn (`_fanout_used`). No extra
   model call is added by the push.

The batch path already exists: subagent items of a `batch` become one Session Job
whose ready-queue scheduler starts independent children together under
`max_parallel` (`agent.py` `_apply_chat_batch`, `session_jobs.run`). The change
makes the model *choose* it, deterministically, when the plan allows it.

### 3.4 Plan-first round (fix 4a)

At the point where the tool budget is spent and `keepgoing` is about to stop:

- if the current plan has **zero nodes**, the turn is interactive, not
  plan-only/autonomous, and `_total_work_steps >= PLAN_FIRST_STEPS`,
- the harness grants **ONE** round (its own one-shot flag, charged to the
  keepgoing budget) that injects `_plan_first_text()`: write the plan now,
  marking already-finished work done with evidence, then continue.

After that the task list exists, so the next budget stop sees open nodes and the
normal continuation loop applies (up to `keepgoing_max` rounds). The grant is
bounded: exactly once per turn.

### 3.5 Honest close (fix 4b)

The forced close (loop out of tool steps without a prose answer) now asks the
same independent verifier as the normal close:

- `_turn_verify_verdict()` is the single reader (shared by
  `_turn_verify_bounce` and the forced path; fail-open, never raises).
- On `{"ok": false}` and budget left (`turn_verify.max_rounds`, 2), the harness
  injects `_turn_verify_text(missing)` and grants a real work round; a tool call
  in that round is executed by the existing closing-round path.
- When the rounds are spent and the last verdict is still incomplete, the stop is
  recorded as **`incomplete`**: the last `plan.stopped` event, the persisted
  `stop_reason`, and the run ledger all say `incomplete`; `webui` maps it to
  “⚠ incomplete (verifier)”. `goal_reached` is never recorded for that turn.

The verifier is skipped for autonomous/plan-only/goal turns and when the turn did
no real work, so a job or a one-line answer pays nothing extra.

## 4. Invariants and non-goals

- **No unbounded parallelism**: the plan must exist, `max_parallel` and
  `max_per_run` still cap the children (`4`/`6` at the time of this design;
  2026-12-06 raised to `8`/`24`), and the per-run subagent budget is
  unchanged.
- **A chain stays serial**: `_independent_open_nodes` returns one head for a
  dependency chain; a synthesis step waits for its deps.
- **Advisory turns are unaffected**: the verifier keeps its ACTIONABLE/ADVISORY
  classification; an advice question is not bounced for missing artefacts.
- **No auto-fan-out without a plan**: if the model never writes a task list, the
  only harness action is the one plan-first round; then the turn closes honestly
  as `incomplete` if the verifier says so.
- **Config-first**: no new literal knob; `plan_first_steps` lives in
  `config/tools.yaml` with a DEFAULTS/ENV fallback and a `d9ec5b4753bb` consumer binding.

## 5. Verification

All commands run inside the worktree.

- `python3 tests/acceptance/12fc162e7964_orchestration_parity.py` — **26/26 PASS**:
  budget coherence; routing (chat ≠ subagent, cascade never starts on the child
  tier); prompt rule; deterministic chain/fan/mixed/child cases; a full scripted
  turn proving the plan-first round and the FAN-OUT directive; a full scripted
  turn proving the forced-close verifier and `stop_reason=incomplete`; a
  symlinked skill discovered and ranked first.
- `bash scripts/check.sh` — **PASS** (syntax OK; lint 413 vs baseline 414; types
  88 vs baseline 88).
- Targeted regression suite (all PASS): `d9ec5b4753bb`, `9041ac882082`, `e0537d43d519`, `82a13e125b00`, `74cf68917061`,
  `18ae59bf2ac0`, `ed0fc41bb5d0`, `414424d23509`, `d6c5f4fc8eac`, `ee49a1c6ebb0`, `9bcaf9b91ab2`, `ee252cba0047`, `f039781bf882`, `3e8386539bc2`,
  `4872b8b231d7`, `4f9fe2c20d79`.
- `bash tests/battery.sh` — **1248/1260**, with every failure reproduced on the
  untouched main checkout or caused by the parallel writers:
  - reproduced on `main` at comparison time: `d2a6c9a5cacc`, `ee456415f4c3`, `06799a9a0ea2`,
    `f3736681579c`, `bc130fb8d932`, `d2c9ae1948e9`, `2286b5279c16`, `e040bdd8274a`, `c26205a074db`, `1518b5dbfb7f` (the system-prompt
    budget is already over 45000 on `main`: 45,561 chars);
  - `1bbf6450598b` / `4a4fc2f8bddc` fail only in the worktree because the base commit still
    carries the older pins while the main checkout has in-flight, uncommitted
    changes from another writer (its `1bbf6450598b` cap is `10400` instead of `7000`)
    and the Matrix rules directory is mid-migration.

## 6. Rollout

1. Let the parallel writers commit first; then merge `evo/parity-orchestration`
   into `Experimental-Refactor` (deterministic restore point first).
2. Restart the service **idle-safe** (`core/restart.py`): never kill a running
   turn; both `/api/chat/live` and `/api/tools/running` must be empty.
3. `context_limits` bind at import → the budget row needs the restart.
   `routing.yaml` is read when a session model is chosen → **new** sessions take
   the orchestration tier; an existing session keeps its stored model (change it
   in Settings ▸ Models if desired).
4. The skill registration is environment-local (`skills/` is gitignored):
   `ln -sfn ../../../yt-whisper-skill skills/media/yt-whisper-skill` in the live
   checkout. The loader picks it up by mtime signature; verify with
   `skills.search "transcribe youtube video"`.

## 7. Rollback

- Revert the merge commit; the branch is self-contained.
- Each fix is independently revertible: config rows (`chat_tool_steps`,
  `chat_tool_iters`, `plan_first_steps`, `roles.chat/agent`), prompt text,
  `model_cascade._role_refs`, the plan-first branch, the forced-close verifier,
  and the `STOP_LABEL` entry.
- Removing the skills symlink restores the previous catalog with no restart.

## 8. Open follow-ups (not required for parity)

- A live re-run of the identical prompt on the merged branch, to compare the
  event stream (expect: a todo plan, a `batch` with ≥2 subagent items, and either
  a completed answer or `stop_reason=incomplete`).
- Re-baseline `1518b5dbfb7f`'s prompt budget after the parallel writers settle; the
  current overage predates this change.
