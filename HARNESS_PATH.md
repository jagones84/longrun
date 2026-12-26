# HARNESS_PATH — external harnesses installed on this machine

Metaharness "paperclip": a Longrun session can run on an **entire already
installed HARNESS** (not an LLM). The harness is offered as a PROVIDER with
`kind: harness` in `config/providers.yaml` — pick it as the session's model
(WebUI model menu, or `sessions fork … --model claude-code`) and every turn of
that session runs on the binary instead of the in-process LLM. The binary
carries its OWN account/login, so no Longrun provider key is needed.

```
Longrun session ── model: claude-code      (kind: harness → the HARNESS owns the turn)
                 └─ harness_session: <id>  (the harness's OWN conversation id, resumed)
```

There is no second stored field: the MODEL **is** the wiring. The `HARNESS:<name>`
rail chip is derived from the model (`memory/stores._session_harness`), so the
label and the model cannot drift apart.

## How a session gets wired today

* **Session creation**: `POST /api/sessions` (or `GET /api/sessions/new?...`)
  → `memory/stores.get_or_create_session` → one JSON file per session under
  the data home (`~/.longrun/data/sessions/<sid>.json`). A session IS an agent
  (`ensure_agent` allocates `A<n>` on creation).
* **Model wiring**: per-session `model` field, written only by
  `memory/stores.set_session_model` (the single writer). Model choice
  resolves at turn time via `model/routing.turn_model`. Tool dispatch is
  unchanged by this slice.
* **This slice**: `config/providers.yaml` offers `kind: harness` providers
  (`claude-code` → binary `claude`, `codex` → binary `codex`; the `harness:`
  field names the binary, resolved on PATH — never a path or a secret). The
  turn seam in `agent.chat_once` delegates to
  `harness/execution/external.delegate_turn`, and the harness's own session id
  is kept per session by `memory/stores.set_session_harness_session`, then
  passed back as `--resume`/`resume` on the next turn.

## Installed harnesses on this DGX (probed 2026-12-14)

| # | Harness | Path | Type | Probe command | Status |
|---|---|---|---|---|---|
| 1 | OpenClaw | `/home/jagones/.local/bin/openclaw` → `../node/lib/node_modules/openclaw/openclaw.mjs` | node CLI binary | `openclaw --version` | **working** — `OpenClaw 2026.12.5 (7dea2a3)` |
| 2 | Claude Code | `/home/jagones/.local/bin/claude` → `~/.local/share/claude/versions/2.1.345` | native binary | `claude --version` | **working** — `2.1.345 (Claude Code)` |
| 3 | Codex CLI | `/home/jagones/.local/bin/codex` → `~/.local/node/bin/codex` | node CLI binary | `codex --version` | **working** — `codex-cli 0.174.0` |
| 4 | Hermes Agent | `/home/jagones/.local/bin/hermes` → `~/.hermes/venvs/hermes-dev/bin/hermes` (checkout `~/Repositories/third-parties/hermes-agent`) | python CLI (venv) | `hermes --version` | **working** — `Hermes Agent v0.23.6 (2026.9.24)` |
| 5 | Trae | `/usr/bin/trae` | native binary | `trae --version` | **working** — `1.107.1` |
| 6 | Longrun itself | this checkout (`forge.py` at repo root; service `:8790` active) | python stdlib harness | `python3 forge.py --help` / `GET /api/status` | **working** (token-protected) |

All six are healthy. A harness becomes selectable when its binary is on PATH:
`python3 forge.py sessions fork <SID> --model claude-code` points that session
at it (or pick it in the WebUI model menu).

## Where secrets live (names and paths only — values never printed)

* Longrun API token + provider keys: `~/.longrun/config/env` and this
  checkout's `.env` (template `.env.template`). Never in the repo.
* Hermes: `~/.hermes/.env`.
* OpenClaw: `~/.openclaw/`.
* Claude Code / Codex: their OWN login (`claude` / `codex` auth state) — a
  harness provider spends that account, never a Longrun key.

## Executing a turn ON the external harness

The seam is `harness/execution/external.py` (a gated executor — one process
spawn, spends tokens) reached from `agent.chat_once` when the session's model is
a `kind: harness` provider; the reply is the binary's stdout, rendered in the
transcript with the exit code, duration and any error, then scrubbed like any
other answer.

* **Driver table** — `config/harness.yaml` (+ a gitignored `harness.local.yaml`
  overlay). Each driver matches a binary basename and holds its headless argv,
  its flags, how the prompt is fed and its RESUME shape: `resume_flag` for an
  inline id (Claude Code `--resume <id>`) or `resume_subcommand` for a
  sub-command (Codex `exec resume <id>`), plus `session_id_key`/`reply_key`
  when the child prints JSON. A `"*"` driver is the catch-all, matched last.
* **No OFF gate** — the provider pick **IS** the switch: only a session whose
  model is `kind: harness` delegates. Any other model never touches this path.
* **Fail closed, never fall back** — a harness that is not installed, not
  logged in, or exits non-zero FAILS the turn: the reply leads with the reason
  (`external harness <name> failed: <why>`). It NEVER silently drops to the
  in-process model loop — only a model that is not a harness provider reaches
  that path (operator order 2026-12-26).
* **WebUI** — the rail row carries a `HARNESS:<name>` chip next to the model
  pin, and the model menu lists the harness providers alongside the LLMs
  (`14-models-approvals.js`; a harness with its binary missing shows
  `harness (not installed)`).

## Deferred wiring (explicit open items)

1. **Token health** — `probe_harness` runs `--version`/`--help`, which does
   not authenticate. A `token-missing` status needs a per-harness auth probe
   (each harness's own `auth status` equivalent). Until then a delegated turn
   on an unauthenticated binary fails closed (the error is captured in the
   reply metadata, not raised).
