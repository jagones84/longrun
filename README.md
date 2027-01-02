<div align="center">

<img src="assets/banner.svg" alt="Longrun — the agent harness built to DRIVE the LLM" width="100%">

# Longrun

### The agent harness built to DRIVE the LLM.

[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg?logo=python&logoColor=white)](https://www.python.org/)
[![deps](https://img.shields.io/badge/deps-stdlib%20%2B%20PyYAML-brightgreen.svg)](#quick-start-windows)

[![tests](https://img.shields.io/badge/battery-2200%2F2200%20tests-blue.svg)](#tests)


**Longrun is the self-hosted AI agent harness that drives the LLM — teams of
agents, real tools, and verification, on your own machine.** One Python process
serves a browser UI, an HTTP/SSE API, and a CLI. The runtime is stdlib-only
plus PyYAML: no framework to learn, no lock-in to any provider.

</div>

| | |
|---|---|
| **Self-hosted AI agent harness, provider-neutral** | Runs on your machine; OpenRouter, DeepSeek, OpenAI, Anthropic, Gemini, Ollama, llama.cpp, LM Studio, vLLM — switch with the model picker, no code changes. Everything the harness owns lives outside the checkout in one data home, so a `git pull` can never eat your sessions, costs, or rules. |
| **Teams of agents** | Dispatch work to teammates' own sessions — in parallel — or run coordinated jobs with dependency waves; subagents take ordered subtasks with their outputs wired in as input. |
| **Real tools, gated** | Shell, filesystem, git, web, browser, skills, memory, knowledge — every world-changing call passes an approval gate (auto / approve / deny), with sandboxed execution for the shell. |
| **Self-evolution** | The Matrix zone lets the harness extend itself live (tools, hooks, skills, rules); proven artifacts graduate into the protected Nucleous through verification gates. |
| **Memory that lasts** | Session memory, a per-workspace codebase index, a shared Knowledge Base, and one compaction policy for manual and automatic summarization. |
| **Honest costs** | Per-session model costs as exact provider charges, token-rate estimates, or explicitly unpriced calls — cached input included, attempts included. |
| **Instruction discipline** | Every closing report is one of three shapes — **RESULT** with the inputs actually opened, **BLOCKED** naming the missing input, or **DECISION** with one recommendation when the request asks to choose — and the harness checks the mechanical part (a cited path that does not exist is reported back). Measured on GAIA level 1 — 12 attachment-free questions, one model for both arms, official scorer, two identical runs — it answered **15/24** against **10/24** for openclaw; the gap was answer format, not reasoning. |
| **Deterministic quality** | Every behavior above is pinned by an isolated acceptance test (see the badge); the battery runs them all in seconds. |

<p align="center">
  <img src="assets/webui-screenshot.png" alt="The Longrun WebUI: the sessions rail, a live chat with per-tool cards, and the inspector's git graph" width="100%">
</p>

<p align="center"><em>One self-hosted process: sessions and teams on the left, the live agent chat in the middle, the inspector's git graph on the right.</em></p>

---

## Table of Contents

- [Quick start: Windows](#quick-start-windows)
- [What Longrun does](#what-longrun-does)
- [Architecture at a glance](#architecture-at-a-glance)
- [Self-evolution: Nucleous vs. Matrix](#self-evolution-nucleous-vs-matrix)
- [Quick start: Linux (x86_64 and ARM64)](#quick-start-linux-x86_64-and-arm64)
- [Model setup](#model-setup)
- [CLI](#cli)
- [API & integration](#api--integration)
- [Data and search](#data-and-search)
- [Tests](#tests)
- [Documentation](#documentation)
- [License](#license)

## Quick start: Windows

1. Install [Git](https://git-scm.com/download/win) and
   [Python 3.10+](https://www.python.org/downloads/windows/). In the Python installer,
   enable **Add python.exe to PATH**.
2. Clone Longrun and start it from PowerShell:

   ```powershell
   git clone https://github.com/jagones84/longrun
   cd longrun
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run.ps1
   ```

3. When the WebUI opens at `http://127.0.0.1:8790/`, set a Longrun token in the
   first-run panel.
4. Configure a provider using [Model setup](#model-setup). Add required credentials
   in [Secrets and local settings](#secrets-and-local-settings).
5. Choose an available model in the chat model picker and send a message.

The launcher installs PyYAML if needed. Leave its terminal open; press **Ctrl+C**
there to stop Longrun. `LONGRUN_TOKEN` protects Longrun; provider keys authorize
model calls. Both are entered in the WebUI and saved to the gitignored `.env`.

Optional setup: [MCP servers and skills](#optional-mcp-servers-and-skills),
[remote access](#remote-access), [document extraction](#optional-document-extraction),
and [sandbox](#sandbox).

---

## What Longrun does

- Runs chat and tool-using agent sessions through a browser UI and HTTP/SSE API.
- Tracks agent tasks with a persistent graph; team jobs can assign work across sessions.
- Uses bounded context, tool-output offload, and configurable verification gates.
- Provides session memory, a per-workspace codebase index, and a server-wide Knowledge Base.
- Shares one automatic/manual compaction policy in **Settings → Knowledge → Compaction**.
- Lets agents message peer sessions asynchronously, inspect their live transcript, and wait for a job-specific reply.
- Reorders teams and sessions by dragging their names; visual order syncs across clients connected to the same server.
- Reports per-session model cost as exact provider charges, token-rate estimates, or unpriced calls, including cached input usage.
- Connects to local or hosted model providers; supports a CLI and MCP integrations.

See [Architecture](docs/ARCHITECTURE.md) for system behavior and
[CLI reference](docs/CLI.md) for commands and API routes.

---

## Architecture at a glance

<p align="center">
  <img src="docs/diagrams/architecture.svg" alt="Longrun architecture: clients reach the HTTP/SSE gateway, which drives the agent loop through harness control, the tool registry, the executor and its sandbox; prompt assembly and the LLM router sit above, state and self-evolution below, and orchestration, research and generated surfaces underneath." width="100%">
</p>

Every arrow carries the thing that actually moves across it. The request path is
one row — **Client → Gateway → Agent Loop → Control → Registry → Executor →
Sandbox** — with prompt assembly and the router above it, state and
self-evolution below, and orchestration, research and generated surfaces at the
bottom. The three dashed gates (`hooks gate`, `approval & policy gate`,
`sandbox isolation`) are the points where a call can be stopped.

The picture is a closed graph: every block is entered and leaves a trace, and it
is rendered from a checked spec — the same file scales to a wall, and the spec is
regenerated from the code (see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) §Diagrams).

---

## Self-evolution: Nucleous vs. Matrix

Longrun can extend *itself* without a fork and without a restart. It splits into
two zones:

- **Nucleous** — `src/longrun/`: the protected core (15 subpackages). Stable, reviewed, and hard to break.
  The Matrix tools that ship with the product live here too, under
  `src/longrun/tools/promoted/`: they were promoted out of the personal zone and load through the
  same namespaced contract (`discover_promoted_tools`).
- **Matrix** — `src/Matrix/`: this machine's own, agent-editable zone, kept **out of the Longrun
  repository**. It is a standalone local Git repository (its own `.git`) and the checkout ignores
  `src/Matrix/` entirely, so your IDE lists it as a separate repository and its history never mixes
  with Longrun's. The runtime directory stays under the
  [data home](#where-your-data-lives-not-in-the-repository) (`matrix/`; `matrix.status.matrix_dot`
  reports it, and the in-repo `.Matrix/` is only the legacy name).
  Drop a file and it takes effect on the next call — no rebuild.

Eleven Nucleous seams expose a **fail-open** hook point: `agent`, `core`, `integrations`, `interop`,
`memory`, `model`, `orbit`, `orchestrate`, `plan`, `research`, `util`.
Matrix code is loaded in an isolated `try/except`; a broken Matrix file is reported and skipped
rather than crashing the harness.

### Write once, run live

```python
# src/Matrix/tools/live_probe.py — every tool is namespaced <namespace>.<subtool>
TOOL_SCHEMAS = {"live_probe.ping": {"description": "probe", "type": "object", "properties": {}}}
def execute(args, run_id=None, subtool=None): return {"ok": True, "stdout": "hello from Matrix"}
```

```python
# src/Matrix/plan/hooks.py — nudges the planner, no restart required
def score_candidate(candidate, score, **kwargs): return min(1.0, score + 0.05)
```

Enable or disable the whole Matrix zone **live** — from the WebUI
(*Settings ▸ Tools & approvals ▸ Enable live Matrix zone*) or from the agent:

```jsonc
{"tool": "matrix.disable", "args": {}}   // only the Nucleous stays active
{"tool": "matrix.enable", "args": {}}    // Matrix hooks come back
{"tool": "matrix.status", "args": {}}    // {"enabled": true, "hooks": {...}, "tools": [...]}
```

### Promote to Nucleous, deterministically

When a Matrix artifact has proven itself, move it into the protected core with
`promote_to_nucleous`. It is universal — any kind under `src/Matrix`/`.Matrix`:

```jsonc
{"tool": "matrix.verify_target", "args": {"kind": "tool", "name": "live_probe"}}
{"tool": "matrix.promote_to_nucleous", "args": {"kind": "tool", "name": "live_probe"}}
```

`kind` ∈ `tool`, `hook`, `module`, `skill`, `rule`, `webui`. Promotion runs four gates:
a **verified test** must pass first (an unverified target is refused), a dedicated
**checkbox** in *Settings ▸ Tools & approvals* must be on (even `full` approval mode does
not authorize it), the workspace is **auto-checkpointed and auto-committed**, and only then
is the artifact moved into the Nucleous and deleted from Matrix. Broken code returns the exact
`file:line` and offending source line for fast debugging.

### Save and back up

Once a test is green, `matrix.git_commit` saves the zone in its **own** repository
(`src/Matrix/.git`, capped at 20 commits) — never the Longrun repo. `matrix.git_push` sends
that history to the configured `origin` (a backup, e.g. a private GitHub repo) and is the
only act that leaves the machine: it needs approval, and a remote that resolves to the
Longrun checkout is refused. Nothing is pushed automatically.

---

## Quick start: Linux (x86_64 and ARM64)

### DGX Spark (ARM64 / aarch64)

Confirm the architecture, then install Git, Python 3.10+, and
[PyYAML](https://packages.ubuntu.com/noble/python3-yaml):

```bash
uname -m
sudo apt update
sudo apt install -y git python3 python3-yaml
git clone https://github.com/jagones84/longrun
cd longrun
./run.sh
```

`uname -m` should print `aarch64`. These same package and launch steps work on
Ubuntu x86_64; there, `uname -m` prints `x86_64`.

Open `http://127.0.0.1:8790/`. Set a token in the first-run panel. Configure a
provider with [Model setup](#model-setup), then choose it in the model picker.
Keep the terminal open; press **Ctrl+C** to stop Longrun. For other Linux
distributions, install equivalent Git, Python, and PyYAML packages.

Next: [Secrets and local settings](#secrets-and-local-settings),
[MCP servers and skills](#optional-mcp-servers-and-skills),
[remote access](#remote-access), [Linux service](#optional-linux-service),
[document extraction](#optional-document-extraction), and [sandbox](#sandbox).

## Model setup

### OpenRouter

Create an account at [OpenRouter](https://openrouter.ai/) and an API key at
[OpenRouter API Keys](https://openrouter.ai/settings/keys). Enter it in
**Settings → Keys** as `OPENROUTER_API_KEY`, then choose
`openrouter:deepseek/deepseek-v4.1-flash` in the model picker — the shipped list is in
`config/providers.yaml` (`models:`), and any OpenRouter id you have access to can
be added there. See the
[model page](https://openrouter.ai/deepseek/deepseek-v4.1-flash) for current availability
and pricing.

### Local models

1. Run `ollama list` and copy an installed chat model ID.
2. In **Settings → Models → Add/edit provider**, enter:
   - ID: `ollama`
   - Name: `Ollama`
   - Kind: `openai-compatible`
   - Base URL: `http://127.0.0.1:11434/v1`
   - Models: the exact ID copied from `ollama list`
   - API key environment variable: leave blank
   - **local (no key):** enabled
3. Save, then select `ollama:<model-id>` in the chat model picker.

This URL assumes Ollama and Longrun run on the same machine. The provider URL is
accessed by the Longrun server, not the browser. Use the model server's reachable
address when they run on different machines.

For llama.cpp, open **Settings → Models → Add/edit provider** and set ID
`llamacpp-local`, name `llama.cpp local`, kind `llama.cpp`, base URL
`http://127.0.0.1:8080/v1`, and the exact model ID reported by `/v1/models`.
Leave the key variable blank and enable **local (no key)**. After saving, choose
`llamacpp-local:<model-id>` in the picker.

For LM Studio, use ID and name `lmstudio` / `LM Studio`, base URL
`http://127.0.0.1:1234/v1`, kind `openai-compatible`, its exact model ID, and
enable **local (no key)**.
Official references:
[Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility) and
[LM Studio OpenAI-compatible endpoints](https://lmstudio.ai/docs/developer/openai-compat).

If a local endpoint requires a key, enter its environment-variable name in the
provider form and set the value in **Settings → Keys**.

### Secrets and local settings

**You never edit a config file by hand — the WebUI writes what it needs.** The
shipped `config/*.yaml` are defaults you normally leave alone; your own files
(`.env`, `config/*.local.yaml`) hold your secrets and endpoints and are **created
for you** on the first save. The file-by-file map is
[`config/README.md`](config/README.md).

**To get a first chat working, set three things — nothing else is required:**

1. a **token** (`LONGRUN_TOKEN`) — protects the API; the first-run panel offers to set it;
2. one **provider key** (e.g. `OPENROUTER_API_KEY`) — Settings ▸ Keys;
3. a **model** in the chat picker — click ★ to make it the default for new sessions.

Enter secrets in **Settings → Keys**. Longrun writes them to the gitignored
`<repository>/.env` (created on first save — you do not have to make the file);
`.env.template` is the template to copy it from by hand (`cp .env.template .env`).
Provider **endpoints and models** you add or override live in the gitignored
`config/providers.local.yaml` — Settings ▸ Models writes that file (also created on
first save), and `config/examples/providers.local.example.yaml` is the annotated
template. Editing either file by hand is picked up on the next read; only a change
to `.env` made OUTSIDE the app needs a service restart.

| Key | Used for |
|---|---|
| `OPENROUTER_API_KEY` | OpenRouter model calls |
| `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` | The matching direct provider |
| `TAVILY_API_KEY`, `BRAVE_API_KEY`, `PERPLEXITY_API_KEY` | Optional search/research providers |
| `GITHUB_TOKEN` | GitHub tool or MCP server |
| `COHERE_API_KEY`, `VOYAGE_API_KEY`, `JINA_API_KEY` | Optional embedding providers |
| `VLLM_API_KEY` | vLLM, when its endpoint requires authentication |
| `LONGRUN_TOKEN` | Protects Longrun API routes |

Other variables used by configured MCP servers can also be added in **Settings → Keys**.

| Data | Default path |
|---|---|
| Keys and server token | `<repository>/.env` (template: `.env.template`) |
| User provider settings | `config/providers.local.yaml` (template: `config/examples/providers.local.example.yaml`) |
| Sessions, events, indexes, and other app data | the **data home** (see below) |
| Project instructions | `<workspace>/.longrun/rules/*.md` |
| Global instructions | `<repo>/AGENTS.md` (harness default) + optional `Global_rules.md` |
| User MCP definitions | `config/mcp_clients.local.json` (examples: `config/mcp_clients.yaml`) |
| User-installed skills | `skills/local/` |

### Where your data lives (not in the repository)

Runtime data lives under ONE root, `~/.longrun` (`%LOCALAPPDATA%\Longrun` on Windows),
never inside the checkout: a `git pull`, a fresh clone or a container image must not
replace or expose sessions, the event log, indexes, costs, or the self-evolution
runtime. Project instructions are the explicit workspace-local exception.

```
~/.longrun/
  config/       config.json, Global_rules.md (optional), prompt.d/   (tiny, human-editable)
  data/         sessions, events.db, knowledge/, codebase/, costs/, projects/ ...
  matrix/       the self-evolution runtime (ex .Matrix)
  workspaces/   default root for new projects
```

The data root can be moved: `LONGRUN_DATA_HOME` (explicit override) →
`data_home` in `~/.longrun/config/config.json` (what **Settings → Info → Data home**
writes) → the platform default above. `config/` always stays at the DEFAULT
location, because it is the file that records where the data root is.

Per-workspace runtime state such as `prompt.d/` and the always-apply settings stays
under `<data>/projects/<slug>-<sha8>/`. Project instructions are sourced ONLY from
`<workspace>/.longrun/rules/*.md`; global ones are the harness default `<repo>/AGENTS.md`
plus the user's `Global_rules.md` when it exists (optional, absent by default).
`.trae/rules`, a workspace-root `AGENTS.md`, and rule files outside that folder are
not loaded. The `.longrun/` folder is gitignored; root `AGENTS.md` is the versioned
harness-default instruction file. The state resolver leaves `.longrun/rules/` in the
workspace while adopting unrelated runtime files.

**Settings → Info → Data home** shows the current location and can MOVE it: the
old tree is copied, the copy is verified file by file, and only then is the source
removed — with a progress bar, then a restart. A repository that still has a
legacy `<repository>/data` keeps being served from there (nothing is lost) and the
panel flags it as "still inside the repository" until you move it.

These paths are gitignored. Knowledge Base is shared across sessions within one
Longrun instance; the codebase index is separate for each workspace.

### Optional: MCP servers and skills

Neither is required for chat.

#### MCP servers

1. Install [Node.js](https://nodejs.org/) on the machine running Longrun if the
   server uses `npx` (stdio). Streamable HTTP servers do not need `npx`.
   A per-user install (`~/.local/bin/npx`) is found even when the service's own
   PATH does not carry that directory — Longrun adds the per-user bin dirs to the
   PATH it launches a server with (`osutil.launcher_path`), and the **runtime**
   row in this panel probes with that same PATH, so what the panel marks as
   available is what the launch will really use.
2. Open **Settings → MCP**. Use **Catalog · add in one click** for a preset, or
   **MCP JSON** to paste one server's `mcpServers` snippet and confirm it.
   **Edit mcp.json** opens the local server definitions for direct editing.
3. Complete any required values before saving:
   - **Filesystem:** replace the placeholder with an absolute allowed directory.
     Choose a narrow folder; do not expose the whole home directory.
   - **GitHub:** set `GITHUB_TOKEN` in **Settings → Keys**.
   - **Other servers:** use `command` and `args` for stdio, or `url` and optional
     `headers` for Streamable HTTP. For HTTP auth headers, store the key in
     **Settings → Keys** and reference it as `${VARIABLE_NAME}`.
4. Click **reload** in Settings → MCP. Check that each enabled server is connected
   and reports the expected tools.

Longrun is also an MCP **server** (stdio `mcp_server.py`, or `POST /mcp`): besides
the named `longrun_*` tools it offers a Cloudflare-style **Code Mode** facade —
`longrun_search` (compact ranked stubs) and `longrun_code` (run one script against
a typed SDK bound to the live API, returning only its stdout) — so a pilot ingests
~2 schemas instead of ~20. `LONGRUN_MCP_CODEMODE` = `on` (default) | `only` | `off`.
See `docs/CLI.md` (`forge.py mcp tools|search|code`).

User server definitions are saved in the gitignored
`config/mcp_clients.local.json`; the shipped `config/mcp_clients.yaml` contains
generic examples only.

#### Skills

Open **Settings → Skills → Install from zip**, choose a trusted skill `.zip`, and
click **install**. User-installed skills go under `skills/local/`.

### Optional: Telegram

Talk to Longrun from Telegram. The bot drives a dedicated session `telegram` — a
twin of the Architect (same tools and authorisations, its own transcript) — so
every reply, tool card and approval is the same as in the WebUI.

1. Create a bot: in Telegram chat with [@BotFather](https://t.me/BotFather), send
   `/newbot`, follow the prompts and copy the **token**.
2. Give Longrun the token — either add `TELEGRAM_BOT_TOKEN=123456:ABC…` to `.env`
   (next to the other keys), or paste it in **Settings → Keys**, or open
   **Settings → Channels**, paste it and click **connect** (validates it with
   `getMe`, saves it and creates the session).
3. If you edited `.env` by hand, reload it: `systemctl --user restart longrun`
   (or **Settings → Channels → reconnect**). A token on a fresh install arms the
   channel by itself — no separate onboarding step.
4. Pair your chat: send any DM to the bot; it replies with a short **pairing
   code**. Approve it in **Settings → Channels** (paste the code → **approve**), or
   from the CLI: `python3 forge.py telegram pair <CODE>`.
5. Done. Message the bot as if you were inside the session; type `/` for the
   commands (`/goal`, `/plan`, `/spec`, `/status`, `/compact`, `/context`,
   `/reset`, `/unlock`, `/restart`, `/models`). The agent's approval prompts
   arrive as a message with ✅/❌ buttons.

`/models` opens a **provider ▸ model** keyboard (with ‹ › pages and a « providers
button) and sets the same per-session model as the WebUI picker — one backend,
two surfaces. Four toggles exist **only in Telegram** and never change the Longrun
session: `/think on|off` shows the model's live thinking, `/reason on|off` appends
the chain-of-thought to the final answer, `/verbose on|off` relays tool calls,
results and harness messages in real time, and `/stop` aborts the running turn.
Replies are HTML-formatted with the bot name as a header and the model as a
footer, and the "typing…" indicator stays alive for the whole turn.

The transport is **long polling** — no public URL, no TLS, no open port. The
channel is standard-library only (no extra dependency). Status and control live in
**Settings → Channels**, `GET /api/telegram/status`, and
`python3 forge.py telegram status`.

### Remote access

1. Start Longrun on localhost. Set and save a token in the first-run panel.
2. Stop Longrun, then restart it bound to the network:
   - Linux: `./run.sh --host 0.0.0.0`
   - Windows: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run.ps1 --host 0.0.0.0`
3. On the other device, open `http://<server-address>:8790/`. Use the server's
   current LAN or VPN address; `127.0.0.1` only works on the server itself.

Do not expose an unauthenticated Longrun server to a network. Plain HTTP does not
encrypt traffic; use a trusted network or a secured HTTPS proxy.

### Optional Linux service

The repository ships a user-level systemd unit as a TEMPLATE. Install it with the
script, which fills in THIS clone's absolute path — a checkout in any folder works:

```bash
bash deploy/install-service.sh            # writes the unit + enables/starts it
systemctl --user status longrun.service
```

First run Longrun locally, set and verify `LONGRUN_TOKEN` in the WebUI, then stop it
before installing. Re-run the script after moving the checkout. It binds `0.0.0.0:8790`.

Once the service is installed, these are the three commands you need day to day.
**A backend Python change (anything under `src/`) only takes effect after a
restart**; static WebUI files are served from disk and only need a hard page
reload to see — yet `webui/**` still counts as runtime code for
`code_loaded`, so only a restart proves HEAD is serving. The full
pull → restart → prove-live sequence is canonical in
[`docs/UPDATING.md`](docs/UPDATING.md).

```bash
systemctl --user restart longrun.service   # apply Python changes
systemctl --user stop longrun.service      # stop the app
systemctl --user start longrun.service     # start it again
journalctl --user -u longrun.service -n 100 --no-pager   # recent logs
```

Before restarting, check that no turn is running — a restart kills an in-flight
turn. With a token configured:

```bash
curl -s -H "Authorization: Bearer $LONGRUN_TOKEN" \
  http://127.0.0.1:8790/api/chat/live     # proceed only when "active" is []
curl -s -H "Authorization: Bearer $LONGRUN_TOKEN" \
  http://127.0.0.1:8790/api/tools/running  # AND "running" is [] — both gates, one at a time
```

Use `systemctl --user`, never `sudo systemctl`: the unit runs in your user session
and a system-level restart starts it under the wrong account.

### Optional document extraction

**The core needs only Python 3.10+ and PyYAML.** `./run.sh` (Linux) and `run.ps1`
(Windows) check both and print the exact install command if either is missing, so a
bare machine gets a message instead of an ImportError. Everything else in
`requirements.txt` is an OPTIONAL extra:

```bash
python3 -m pip install -r requirements.txt   # docling, markitdown, numpy, sentence-transformers
```

`docling` and `markitdown` add knowledge-base document extraction (PDF/DOCX/PPTX/
XLSX → text/Markdown); `sentence-transformers` + `numpy` add the optional SEMANTIC
(vector) half of memory and skills search. **None of them is needed for chat:**
without them a PDF falls back to the system `pdftotext`/`libreoffice` tools and
search stays lexical — same answer shape, narrower recall. Install them into the
SAME Python environment Longrun uses.

### Sandbox

Shell tools run on the host unless a sandbox backend is installed and enabled in
**Settings → Tools & approvals**.

---

## CLI

`forge.py` commands the harness from the terminal — the same REST API the
WebUI uses, stdlib only, no install. Full reference: [CLI reference](docs/CLI.md).

```bash
cd longrun                                     # the folder you cloned into
python3 forge.py status             # server, router, versions
python3 forge.py sessions ls        # your sessions (the current one is marked with *)
python3 forge.py sessions new "probe"            # prints the id and makes it CURRENT
python3 forge.py chat "ping"                     # no --session: the current session, id printed
python3 forge.py sessions history                # look inside it: every turn, role by role
python3 forge.py sessions tree                   # stage→step tree + the first failed step
python3 forge.py docs plan "add a /health route" # write a reviewed plan and lock the session
python3 forge.py docs status ; python3 forge.py docs unlock
python3 forge.py tools ls           # tools, approvals, sandbox backend
python3 forge.py agents ls          # team org chart
python3 forge.py jobs ls            # coordinated jobs
python3 forge.py --help             # every command (240 subcommands)
```

**The current session.** The CLI remembers one session per machine, so a session you
create is the one your next `chat` writes to — and every chat prints `session: <id>`
as its first line, so a transcript can never land in an anonymous row. An empty
session is not a bug: it means no turn was sent to that id. `sessions use ID` switches,
`chat --new` forces a fresh one, and `LONGRUN_CLI_STATE` overrides the pointer file.

**Testing it live.** One copy-paste recipe exercises every session and document verb
against a running service on a throwaway pointer and workspace, asserting at each step:
[CLI reference §6 "Live test recipe"](docs/CLI.md#6-live-test-recipe--sessions-and-documents-end-to-end).

Data commands print JSON (or aligned tables for `ls`); streaming commands
(`chat --stream`, `agent`, `feed`, `blackboard watch`) print live until
`Ctrl-C`. Exit `0` on success, `1` on `{"error": ...}`, `2` on malformed JSON
args. No token export is needed: the bearer token saved in the WebUI first-run
panel is read from the gitignored `.env`; set `LONGRUN_TOKEN` in the environment
only to override it.

---

## API & integration

Longrun exposes an HTTP/JSON API and SSE event stream, a CLI (`forge.py`), and MCP
integrations. API calls require a bearer token when `LONGRUN_TOKEN` is set.
See [CLI reference](docs/CLI.md) for commands and endpoints, and
[Architecture](docs/ARCHITECTURE.md) for component details.

Orchestration has three native shapes — pick the cheapest that fits:

```jsonc
// one teammate, one turn in its own session
{"action": "dispatch", "agent": "A48", "goal": "read the first line of README.md"}
// many teammates at once (different teammates run concurrently)
{"action": "batch", "calls": [
  {"action": "dispatch", "agent": "A48", "goal": "read README.md"},
  {"action": "dispatch", "agent": "A49", "goal": "read docs/CLI.md"} ]}
// a durable job with dependency waves, observable via /api/jobs
{"tool": "job.dispatch", "args": {"job": "J22"}}
// in-chat ordered subagents (Session Job SJ<n>; never dispatched, dies with the chat)
{"action": "batch", "calls": [
  {"action": "subagent", "label": "data", "goal": "collect the numbers"},
  {"action": "subagent", "label": "report", "goal": "write the summary", "deps": ["data"]} ]}
```

---

## Data and search

Application data lives in the **data home** (`~/.longrun`, `%LOCALAPPDATA%\Longrun`
on Windows) — never inside the checkout; see
[Where your data lives](#where-your-data-lives-not-in-the-repository). `LONGRUN_DATA_DIR`
can move the data root for tests and custom setups.

| Store | Scope | Default location |
|---|---|---|
| Session transcripts | Per session | `data/sessions/` |
| Knowledge Base | Shared by sessions in one server instance | `data/knowledge/knowledge.db` |
| Codebase index | Separate for each workspace | `data/codebase/<workspace-hash>.db` |

Manage notebooks and sources in **Settings → Knowledge**. Build or search the active
workspace index in the right-rail **Codebase** panel. Both stores support keyword
search; vector search is optional. A **re-ranker** then reorders what retrieval found:
a cross-encoder scores each `(query, passage)` pair together and keeps the best few, so
the passages that answer the question rise to the top. It is declared exactly like a
chat model — `rerank: true` in `config/providers.yaml`, never selectable as a chat
model — and configured in **Settings → Models** (`config/rerank.yaml`). It ships on
with `voyageai/rerank-2.5-lite`, the cheapest model measured on OpenRouter, and it
**fails open**: a model error, a timeout or an empty answer leaves the fused order
untouched. See [CLI reference](docs/CLI.md) for commands.

The Compaction form owns the global policy and summarizer settings. Manual and
automatic compaction use the same policy; large transcripts are summarized in parts.
For agent collaboration, `sessions.send` returns immediately with a `message_id`;
`sessions.read` inspects the peer while it works, and `sessions.wait` returns the
matching job's final reply or failure.

---

## Tests

The acceptance battery runs tests in isolated temporary directories. A fix is
proven on its own tests first: on a development checkout that is a per-fix
launcher (`tests/battery_tmp.sh`, gitignored and never shipped); every checkout

scopes the tracked battery with `LONGRUN_BATTERY_TESTS`. The suite is 2200/2200 tests

— every acceptance file under `tests/acceptance/` that the battery actually runs is
counted (the shared fixture, the conftest, `_prompt_source` and the six heavy
indexing/document-ingestion tests are excluded by name in `tests/battery.sh`, the ONE
place that list lives), and the badge above is the same number (one truth, pinned by
`85d1f310d7b0`). The fast run skips those six; the full suite runs on request.

```bash
LONGRUN_BATTERY_TESTS="c686a8cdf7b6_stop_kills_work" bash tests/battery.sh   # the fix in flight (targeted)
bash tests/battery.sh
LONGRUN_BATTERY_FULL=1 bash tests/battery.sh
LONGRUN_BATTERY_JOBS=1 bash tests/battery.sh
```

See [Testing Playbook](docs/TESTING-PLAYBOOK.md) for live WebUI checks.

---

## Documentation

| Doc | What |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | architecture and data flow |
| [docs/CLI.md](docs/CLI.md) | CLI commands and API endpoints |
| [docs/CONFORMANCE-AGENTIC-MAP.md](docs/CONFORMANCE-AGENTIC-MAP.md) | which agentic-AI concepts Longrun implements, where, and what is honestly missing |
| [docs/TESTING-PLAYBOOK.md](docs/TESTING-PLAYBOOK.md) | live WebUI verification |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | runbooks: restarts, the turn gate, troubleshooting |
| [docs/UPDATING.md](docs/UPDATING.md) | canonical update procedure: pull, restart decision, idle proof, prove live |
| [docs/REPORTING.md](docs/REPORTING.md) | the report format for the operator |
| [docs/RESEARCH-frontier-harnesses-2026.md](docs/RESEARCH-frontier-harnesses-2026.md) | the research base and where Longrun sits |
| [docs/RESEARCH-frontier-harnesses-2026-12-11.md](docs/RESEARCH-frontier-harnesses-2026-12-11.md) | the Dec-2026 frontier survey behind the harness-update work |
| [docs/RESEARCH-frontier-harnesses-2026-12-15.md](docs/RESEARCH-frontier-harnesses-2026-12-15.md) | the 2026-12-15 frontier survey (handoff, A2A, sandboxing, observability) |
| [docs/RESEARCH-frontier-harnesses-2026-12-16.md](docs/RESEARCH-frontier-harnesses-2026-12-16.md) | the 2026-12-16 frontier survey (GenAI semconv, tool clearing, approval review, agent plugins) |
| [docs/RESEARCH-frontier-harnesses-2026-12-29.md](docs/RESEARCH-frontier-harnesses-2026-12-29.md) | the 2026-12-29 frontier survey |
| [docs/RESEARCH-frontier-harnesses-2027-01-01.md](docs/RESEARCH-frontier-harnesses-2027-01-01.md) | the 2027-01-01 frontier survey (governed memory writes, prefix-cache stability) |
| [docs/RESEARCH-frontier-harnesses-2027-01-02.md](docs/RESEARCH-frontier-harnesses-2027-01-02.md) | the 2027-01-02 frontier survey (harness capability verdicts) |
| [docs/ORCHESTRATION-PARITY-2026-12-05.md](docs/ORCHESTRATION-PARITY-2026-12-05.md) | plan-first, parallel fan-out and the honest close (spec + evidence) |
| [docs/ONE-ENTITY-ONE-STATE-AUDIT-2027-01-01.md](docs/ONE-ENTITY-ONE-STATE-AUDIT-2027-01-01.md) | the class audit behind the one-entity-one-truth state-machine invariant |
| [GLOSSARY.md](GLOSSARY.md) | the domain vocabulary — the shared names |
| [CODING_STANDARDS.md](CODING_STANDARDS.md) | the judgement-call standards the reviewer enforces |
| [docs/adr/](docs/adr/) | the decisions that are hard to reverse, with the alternative rejected |
| [docs/agents/](docs/agents/) | how the engineering flow reads this repo (issue tracker, domain docs) |
| [AGENTS.md](AGENTS.md) | orientation for an AI agent landing in the repo |
| [CONTRIBUTING.md](CONTRIBUTING.md) | how to contribute |
| [CHANGELOG.md](CHANGELOG.md) | release notes |

---

## License

© 2025–2026 **jagones84** ([@jagones84](https://github.com/jagones84) ·
[alabard84@hotmail.com](mailto:alabard84@hotmail.com)).
Licensed under **AGPL-3.0** — see [LICENSE](LICENSE).

If Longrun is useful to you, ⭐ star the repo — it helps others find it.
