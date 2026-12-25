# HARNESS_PATH — external harnesses installed on this machine

Metaharness "paperclip": a Longrun session can be **pointed at an entire
already installed HARNESS** (not an LLM). The session carries one field,
`harness_path` — the filesystem path of that harness — and `sessions ls`
renders a `HARNESS:` label distinct from the LLM `model` label.

```
Longrun session  ── harness_path: /home/jagones/.local/bin/claude   (the HARNESS)
                 └─ model:        openrouter:deepseek/deepseek-v4.1-flash  (the LLM)
```

## How a session gets wired today (investigation)

* **Session creation**: `POST /api/sessions` (or `GET /api/sessions/new?...`)
  → `memory/stores.get_or_create_session` → one JSON file per session under
  the data home (`~/.longrun/data/sessions/<sid>.json`). A session IS an agent
  (`ensure_agent` allocates `A<n>` on creation).
* **Model wiring**: per-session `model` field, written only by
  `memory/stores.set_session_model` (the single writer, JAG-309). Model choice
  resolves at turn time via `model/routing.turn_model` (explicit → session pin
  → harness default). Tool dispatch is unchanged by this slice.
* **This slice**: `harness_path` is a second, independent per-session field,
  written only by `memory/stores.set_session_harness`, probed by
  `core/harness_attach.probe_harness`, exposed via
  `POST /api/sessions/<id>/harness` + `forge.py harness-path …`.

## Installed harnesses on this DGX (probed 2026-12-14)

| # | Harness | Path | Type | Probe command | Status |
|---|---|---|---|---|---|
| 1 | OpenClaw | `/home/jagones/.local/bin/openclaw` → `../node/lib/node_modules/openclaw/openclaw.mjs` | node CLI binary | `openclaw --version` | **working** — `OpenClaw 2026.12.5 (7dea2a3)` |
| 2 | Claude Code | `/home/jagones/.local/bin/claude` → `~/.local/share/claude/versions/2.1.345` | native binary | `claude --version` | **working** — `2.1.345 (Claude Code)` |
| 3 | Codex CLI | `/home/jagones/.local/bin/codex` → `~/.local/node/bin/codex` | node CLI binary | `codex --version` | **working** — `codex-cli 0.174.0` |
| 4 | Hermes Agent | `/home/jagones/.local/bin/hermes` → `~/.hermes/venvs/hermes-dev/bin/hermes` (checkout `~/Repositories/third-parties/hermes-agent`) | python CLI (venv) | `hermes --version` | **working** — `Hermes Agent v0.23.6 (2026.9.24)` |
| 5 | Trae | `/usr/bin/trae` | native binary | `trae --version` | **working** — `1.107.1` |
| 6 | Longrun itself | this checkout (`forge.py` at repo root; service `:8790` active) | python stdlib harness | `python3 forge.py --help` / `GET /api/status` | **working** (token-protected) |

All six are healthy; no provider was dead enough to need a fallback. Any of
them attaches with the binary name or the full path:

```bash
python3 forge.py harness-path probe claude
python3 forge.py harness-path attach <SID> openclaw
python3 forge.py sessions ls        # the row says [harness: /home/.../openclaw]
```

## Where secrets live (names and paths only — values never printed)

* Longrun API token + provider keys: `~/.longrun/config/env` and this
  checkout's `.env` (template `.env.template`). Never in the repo.
* Hermes: `~/.hermes/.env`.
* OpenClaw: `~/.openclaw/`.
* Claude Code: `~/.local/share/claude/` (versioned install dir above).

## Executing a turn ON the external harness

The session can delegate a whole chat turn to the attached binary, not just
label the row. The seam is `harness/execution/external.py` (a gated executor —
one process spawn, spends tokens) reached from `agent.chat_once`; the reply is
the binary's stdout, rendered in the transcript with the exit code, duration
and any error, then scrubbed like any other answer.

* **Driver table** — `config/harness.yaml` (+ a gitignored `harness.local.yaml`
  overlay). Each driver matches a binary basename and holds its headless argv,
  model/permission/add-dir flag names and how the prompt is fed. Shipped
  drivers: `claude` (`-p --permission-prompts none`, `--output-format text`,
  `--model`, `--permission-mode acceptEdits`) and `codex` (`exec
  --skip-git-repo-check --color never -c 'approval_policy="never"'`,
  `--model`). A `"*"` driver is the catch-all, matched last.
* **Gate** — delegation runs only when the driver table sets `delegate: true`
  (default `false`). `harness-path run <SID> "<prompt>"` sets it for one call;
  the chat seam reads the config per call. The external binary spawns under the
  session workspace with a bounded timeout (`run_timeout_s`) and output cap
  (`max_output_chars`).
* **CLI** — `harness-path drivers` (print the effective table) and
  `harness-path run <SID> "<prompt>"` (one turn, streamed). API:
  `POST /api/sessions/<id>/harness/run`.
* **WebUI** — the rail row carries a `HARNESS:<binary>` chip next to the model
  pin, so a delegated session is visible at a glance.

## Deferred wiring (explicit open items)

1. ~~Execute a turn on the external harness~~ — **done** (§Executing a turn ON
   the external harness).
2. ~~WebUI rendering~~ — **done**: the rail `HARNESS:` chip.
3. **Token health** — `probe_harness` runs `--version`/`--help`, which does
   not authenticate. A `token-missing` status needs a per-harness auth probe
   (each harness's own `auth status` equivalent). Until then a delegated turn
   on an unauthenticated binary fails closed (the error is captured in the
   reply metadata, not raised).
