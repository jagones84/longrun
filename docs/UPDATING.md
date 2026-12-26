# Updating Longrun — pull to live, proven

The one canonical procedure for taking a checkout from pulled code to code
provably serving. The steps were previously scattered across `README.md`,
`docs/CLI.md`, `docs/OPERATIONS.md`, the gitevolve skill and
`restart_verify.py`; this file sequences them. Restart safety itself lives
once in `docs/OPERATIONS.md` (rules 1–9) — this file does not restate it,
it calls it.

## 1. Pull the working branch

```bash
git fetch origin
git checkout Experimental-Refactor
git pull --ff-only origin Experimental-Refactor
```

`Experimental-Refactor` is the working/integration branch; `master` is the
operator-only backup and is normally behind it (`CONTRIBUTING.md` §"Branches
and releases"). Never pull `master` to update a running checkout.

## 2. Decide whether a restart is needed

| Changed path | Takes effect after |
|---|---|
| `src/**` | service restart (imported at boot) |
| `config/**` | service restart (read at boot) |
| `webui/**` | an agent CALLS `harness.reload` (`webui.reload`), or hard reload in the browser — files are disk-served |
| tests / docs only | nothing |

Correction to the old README wording: `webui/**` is served from disk on
reload, **yet it still counts as runtime code** — a `webui/**` change since
the process started makes `code_loaded` fail until a restart
(`src/longrun/harness/checks/restart_verify.py`, check 3; `docs/CLI.md`
§0.4). "Reload is enough to see it" and "the running process has loaded
HEAD" are different claims; only the restart proves the second.

## 3. Prove idleness — both gates, one at a time

Per `docs/OPERATIONS.md` rule 1: `GET /api/chat/live` must answer
`{"active": []}` **and** `GET /api/tools/running` must answer
`{"running": []}`. Check them one at a time, parse the JSON, never chain
with `&&`. If anything is active, wait and re-check.

## 4. Restart

- Agents: `harness.restart` (durable ticket; defers while another
  session's turn is live — never kills it).
- Operator: `systemctl --user restart longrun.service` (never
  `sudo systemctl`, never `kill`/`pkill`/`systemctl stop`).

Skip this step only when §2 says nothing under `src/**`/`config/**`
changed **and** you do not need `code_loaded` green.

## 5. Prove the new code is live

All three, and quote their output — a green claim without them is
unproven:

```bash
python3 src/longrun/harness/checks/restart_verify.py   # 4/4 PASS
python3 forge.py status                                # exit 0
systemctl --user show longrun -p ActiveEnterTimestamp  # newer than newest src/webui mtime
```

`restart_verify.py` checks `unit_active`, `http_root` (GET / 200),
`code_loaded`, and `watchdog_armed`. Any edit after the restart voids
`code_loaded` — restart again. Then read the recovery record
(`service.resume`, OPERATIONS rule 5) and take one real turn on the live
surface before calling the update done.
