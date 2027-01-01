"""Config limits — every budget and knob the code used to hardcode (2026-11-05).

Operator rule: *"all in config files ... no hardcoding"*. Before this module each
value was a literal in the module that used it (`agent.py` 6000/200000/1500/600/
4000/1200, `prompt.py` 2600/1200/120, `rules.py` 32 KB, `term.py` 200000/8/3600/
2000, `tools.py` 65536, `sandbox.py` 2 MB, `acceptance.py` 20/200, `rllm.py`
retries/backoff/timeouts/max-tokens/repeat guard, `context_engine.py` budget,
`server.py` body/feed/stream, `sse.py` think flush, `events.py` retention,
`skills.py`/`threads.py`/`stores.py`/`memory.py`/`taskgraph.py`/`jobs.py`/
`teams.py`/`heldout.py`), or an env var with a literal default.

Three config blocks in `config/tools.yaml` are the source of truth and this module
is the ONLY reader:

    `context:`  how much harness text reaches the model
    `limits:`   router/LLM I/O, model context, repeat guard, HTTP/SSE, retention,
                stores, skills, jobs/teams, graph — the values that used to be
                `int(os.environ.get(..., <literal>))`
    `shell:`    the persistent-terminal pool

Resolution order, identical to `runtime` (JAG-483):

    explicit override  ->  LONGRUN_* env var  ->  the config block
    (+ data/tools.overlay.yaml)  ->  the DEFAULTS below

`DEFAULTS`/`LIMITS_DEFAULTS`/`SHELL_DEFAULTS` are FALLBACKS for a missing or
broken config file, never a second source: `d9ec5b4753bb` fails if a DEFAULTS key has no
config row.

Consumers bind the value once at import (module constants) because a turn reads it
thousands of times. A Settings save would then be stale until a restart, so
`refresh()` re-binds every such constant; `configfiles.refresh()` calls it right
after a `tools.yaml` write. Saving a Turn-budgets / Prompt-caps card is therefore
ACTIVE on the next turn — no restart.
"""
import os

#: Fallback only. Every key here MUST also exist in `config/tools.yaml` `context:`.
DEFAULTS = {
    # 2026-12-06 (operator: "almeno 16k"): the shipped default matches
    # `config/tools.yaml` `context.tool_obs_limit` (one truth; a broken config
    # must not silently fall back to a tighter budget than the product ships).
    "tool_obs_limit": 16000,
    "render_max": 200000,
    "offload_head": 1500,
    "offload_tail": 600,
    # 2026-12-11: the lossless history log's per-entry cap was a literal in
    # `memory/stores.py` (200000) — the operator's rule is that EVERY number is a
    # config default, settable live from the WebUI. `stores.HISTORY_LOG_ENTRY_MAX`
    # reads this; `agent.offload_observation` gates its grep hint on it.
    "history_log_max": 200000,
    # 2026-12-11 (operator: "i dont like tight limits"): the off-load read-back
    # window bounds were literals (20/400) in `agent.py`. Now config values; the
    # max ships generous because the window already fits `tool_obs_limit` by density.
    "offload_window_min": 20,
    "offload_window_max": 2000,
    "reference_max_chars": 4000,
    "reference_role_max_chars": 1200,
    "skills_prompt_max_chars": 2600,
    "memory_prompt_max_chars": 1200,
    "memory_item_chars": 120,
    "memory_lessons_cap": 4,
    # 2026-12-14 (evo/research-upgrade): Freehand meter + EvoHint block caps.
    # Read live via get() (never import-bound), so a Settings save applies next turn.
    "meter_hint_max_chars": 1200,
    "meter_hint_lessons_cap": 4,
    "rules_prompt_max_bytes": 131072,
    "shell_capture_max": 200000,
    "fs_read_max_bytes": 65536,
    "sandbox_max_output_bytes": 2 * 1024 * 1024,
    "acceptance_max_predicates": 20,
    "acceptance_max_predicate_len": 200,
    "acceptance_missing_items": 6,
    "acceptance_missing_chars": 300,
    "chat_tool_steps": 32,
    "chat_tool_iters": 616,
    "chat_close_actions": 3,
    # 2026-12-07 (session `Git_merger`): how many times the harness re-arms the
    # closing WORK allowance when the verifier has judged the turn INCOMPLETE and
    # the model is STILL working. Without it the turn was cut mid-fix (the verifier
    # bounced once, the model spent its closing rounds on the real fix, and the
    # chat read "⏸ Stopped while still working … Ask me to continue" for work the
    # harness KNEW was unfinished). 0 restores the old cut.
    "chat_midwork_rearms": 3,
    "plan_tool_steps": 3,
    # After this many real tool calls in one turn, a turn with NO task list gets
    # ONE harness-granted round to write it (2026-12-05). Measured live: a
    # research/audit turn spent its whole 12-step budget with zero todos, so
    # keepgoing had no open step and closed `goal_reached` on a half answer.
    "plan_first_steps": 3,
    # 2026-12-05: the two WIDTHS of the fan-out/continuation text — how many independent
    # steps the FAN-OUT directive names, and how many open steps the continuation brief
    # lists. They were literals (`limit=6`, `limit=10`); the operator's rule is that a cap
    # lives in the config and is settable from the WebUI.
    "fanout_max_steps": 12,
    "open_todo_brief_limit": 10,
    "subagent_wait_secs": 144000,
    # 2026-12-15 (evo/diagnostics-auto-triggers): the failure auto-trigger knobs
    # (`core/diagnostics.py` `_auto_cfg` reads them via get()). Config-first like
    # every number; `diagnostics_auto_enabled` is in _ZERO_OK (0 = off).
    "diagnostics_auto_enabled": 1,
    "diagnostics_auto_cooldown_secs": 300,
    "diagnostics_auto_repeat_threshold": 3,
    "diagnostics_auto_max_notes_per_turn": 3,
}

#: Env overrides kept for tests / one-off runs. A name absent here has no env
#: override: a limit that only exists to protect the context is not something a
#: shell variable should silently change.
ENV = {
    "tool_obs_limit": "LONGRUN_TOOL_OBS_LIMIT",
    "render_max": "LONGRUN_OFFLOAD_MAX",
    "history_log_max": "LONGRUN_HISTORY_LOG_MAX",
    "offload_window_min": "LONGRUN_OFFLOAD_WINDOW_MIN",
    "offload_window_max": "LONGRUN_OFFLOAD_WINDOW_MAX",
    "rules_prompt_max_bytes": "LONGRUN_RULES_MAX",
    "shell_capture_max": "LONGRUN_SHELL_CAPTURE_MAX",
    "fs_read_max_bytes": "LONGRUN_FS_READ_MAX",
    "sandbox_max_output_bytes": "LONGRUN_SANDBOX_MAX_OUTPUT",
    "chat_tool_steps": "LONGRUN_CHAT_TOOL_STEPS",
    "chat_tool_iters": "LONGRUN_CHAT_TOOL_ITERS",
    "chat_close_actions": "LONGRUN_CHAT_CLOSE_ACTIONS",
    "chat_midwork_rearms": "LONGRUN_CHAT_MIDWORK_REARMS",
    "plan_tool_steps": "LONGRUN_PLAN_TOOL_STEPS",
    "plan_first_steps": "LONGRUN_PLAN_FIRST_STEPS",
    "fanout_max_steps": "LONGRUN_FANOUT_MAX_STEPS",
    "open_todo_brief_limit": "LONGRUN_OPEN_TODO_BRIEF_LIMIT",
    "meter_hint_max_chars": "LONGRUN_METER_HINT_MAX",
    "meter_hint_lessons_cap": "LONGRUN_METER_HINT_LESSONS",
    "subagent_wait_secs": "LONGRUN_SUBAGENT_WAIT",
}

#: Keys where 0 is a meaningful value ("show none" / "disabled"); everything else
#: floors at 1 so a typo in the YAML cannot switch a budget off and flood context.
_ZERO_OK = frozenset({"acceptance_missing_items", "acceptance_missing_chars",
                      "think_live_cap", "job_retries", "team_local_slots",
                      "max_tokens", "chat_midwork_rearms",
                      "chat_close_actions",   # 0 = omit the cap and let the router decide
                      "diagnostics_auto_enabled",  # 0 = auto-trigger notes off
                      "handoff_max_hops",         # 0 = no hop cap
                      "session_inbox_max_events"})  # 0 = unbounded ledger

#: The persistent-terminal pool (`config/tools.yaml` -> `shell:`). It is NOT a
#: context budget, but it follows the same contract (config-first, no literal in
#: `tools/term.py`) and it is resolved by this ONE chain instead of a second copy.
SHELL_DEFAULTS = {
    "max_shells": 8,             # oldest idle shell is reaped beyond this
    "idle_timeout_secs": 3600,   # a shell idle this long is reaped
    "backlog": 2000,             # events kept per shell (cursor catch-up)
    # Round 66: credentials a child shell KEEPS (empty = none). `osutil.scrubbed_env`
    # drops every credential-shaped variable; this is the operator's escape hatch.
    "env_passthrough": [],
}
SHELL_ENV = {
    "max_shells": "LONGRUN_SHELL_MAX",
    "idle_timeout_secs": "LONGRUN_SHELL_IDLE_SECS",
    "backlog": "LONGRUN_SHELL_BACKLOG",
}

#: `config/tools.yaml` -> `webhooks:` (2026-11-06). Same chain, one reader:
#: `core/webhooks.py` never holds a number of its own.
WEBHOOKS_DEFAULTS = {
    "max_hooks": 20,
    "max_body_kb": 256,
    "deliveries_keep": 50,
    "dedupe_window_secs": 600,
    "max_per_minute": 6,
    "payload_chars": 6000,
}
WEBHOOKS_ENV = {
    "max_body_kb": "LONGRUN_WEBHOOK_MAX_BODY_KB",
    "max_per_minute": "LONGRUN_WEBHOOK_MAX_PER_MINUTE",
}

#: `config/tools.yaml` -> `telegram:` (2026-11-28). Same chain, one reader:
#: `core/telegram/*` holds no number of its own. The bot TOKEN is a secret and
#: lives in `.env` (`TELEGRAM_BOT_TOKEN`), never in this block.
TELEGRAM_DEFAULTS = {
    "poll_timeout_secs": 30,
    "edit_throttle_ms": 800,
    "max_message_chars": 4000,
    "pair_code_ttl_secs": 900,
    "typing_heartbeat_secs": 4,
    "think_preview_chars": 1200,
    "verbose_preview_chars": 600,
    "models_page_size": 8,
    "skills_page_size": 8,
    "allowed_updates": ["message", "callback_query"],
}
TELEGRAM_ENV = {
    "poll_timeout_secs": "LONGRUN_TELEGRAM_POLL_TIMEOUT",
    "edit_throttle_ms": "LONGRUN_TELEGRAM_EDIT_THROTTLE_MS",
}

#: `config/tools.yaml` -> `limits:`. Every value that used to be
#: `int(os.environ.get("LONGRUN_…", <literal>))` somewhere in `src/`.
#: Fallback only: `d9ec5b4753bb` fails if a key here has no config row.
LIMITS_DEFAULTS = {
    # --- router / LLM I/O (`model/rllm.py`) ---
    "router_retries": 5,
    "router_backoff": 0.75,
    "router_backoff_max": 8.0,
    # 2b44a3ebd23d: the retry wait is spread by ±this fraction so concurrent requests
    # that failed together do NOT retry in lockstep (thundering herd). 0 disables.
    "router_backoff_jitter": 0.5,
    "model_load_timeout_secs": 900,
    "router_idle_timeout_secs": 120.0,
    "connect_timeout_secs": 3.0,
    # --- model context + answer budget (`model/rllm.py`, `model/context_engine.py`) ---
    "max_tokens": 16384,
    "context_reserve": 4096,
    "compact_force_ratio": 0.5,
    "summarizer_max_chars": 60000,
    "context_budget": 262144,
    "context_keep_recent": 8,
    "context_retrieval_k": 3,
    # --- repetition guard (`model/rllm.py`) ---
    "repeat_guard_enabled": True,
    "repeat_min_period": 20,
    "repeat_max_period": 240,
    "repeat_limit": 4,
    # --- HTTP server + SSE (`core/server.py`, `core/sse.py`) ---
    "http_max_body_bytes": 8 * 1024 * 1024,
    "feed_replay_max": 300,
    "chat_stream_idle_secs": 900.0,
    "turn_stale_secs": 900.0,
    "think_flush_secs": 0.08,
    "think_live_cap": 0,
    # --- retention / stores (`core/events.py`, `memory/stores.py`, `memory/threads.py`) ---
    "events_keep": 200000,
    # 2027-01-01 (evo/lifecycle-caps-20270101): the two lifecycle caps the CODE
    # already reads — `evolve/optimizer.py` trims the optimizer log to
    # `optimizer_log_keep` rows and `memory/attribution.py` keeps the newest
    # `attribution_keep` records. Without them here `unknown_keys()` named both as
    # UNKNOWN KEYS and the diagnostics told the operator they were ignored.
    "optimizer_log_keep": 2000,
    "attribution_keep": 5000,
    "events_prune_secs": 900.0,
    "cost_retention_days": 30,
    "feed_events_max": 800,
    "prune_batch": 50000,
    "tool_event_max": 2000,
    "thread_digest_max": 1500,
    "thread_line_max": 240,
    "thread_groups_max": 2000,
    "memory_core_max": 4000,
    "memory_max_records": 300,
    "offload_keep_files": 200,
    "offload_keep_days": 30.0,
    # 2026-12-28: the run journal (`util/runjournal.py`) keeps ONE line per
    # runtime event; above this many chars the line keeps its head and a marker,
    # so a single giant payload cannot bloat the durable reconstruction file.
    "journal_max_chars": 20000,
    # --- editing (`tools/tools.py`) ---
    "fs_edit_max_edits": 50,
    "fs_edit_stale_guard": True,
    # 2026-12-31 (tool-efficiency): serve an UNAMBIGUOUS single read-only `shell`
    # command (`cat F`, `ls [D]`, `grep [-n] [-r] PAT TARGET`, `find [D]`) with the
    # native tool instead of spawning bash — no process, same cwd, and the reply
    # names the tool (`rewritten_to`). Default OFF = today's behavior byte-for-byte;
    # ANY ambiguity keeps the real shell. Read live per `shell` call.
    "shell_rewrite_reads": False,
    # --- My Artifacts page (`tools/edits.py` + the WebUI) ---
    # Rows one artifacts view may list. Was a 500 literal in the WebUI and a 2000
    # clamp in `edits.py`; one config value now bounds every request.
    "artifacts_list_limit": 5000,
    # --- skills / graph / jobs / teams / held-out gate ---
    "skill_max_zip_bytes": 20 * 1024 * 1024,
    "skill_max_unzip_bytes": 60 * 1024 * 1024,
    "skill_max_files": 500,
    "graph_orphan_days": 14.0,
    "job_retries": 1,
    # 20261230-1851: how long a failed attempt may read `resuming` while its
    # worker's session has a turn in flight. A step-budget escalation resumes AT
    # ONCE, so a genuinely resuming attempt is seconds old; past this window a
    # session busy on other work must not keep an old failure `resuming`.
    "job_resuming_window_secs": 3600.0,
    # --- handoff policy / session inbox (operator: no hardcoded limits) ---
    # Default hop cap when a caller passes no max_hops (0 = no cap). The live
    # handoff path declares its cap in jobs.handoff.max_hops; this is only the
    # pure-function fallback, never a second live default.
    "handoff_max_hops": 0,
    # Per-session SessionInbox ledger cap (oldest consumed trimmed first).
    # 0 = unbounded. Read live in util/session_inbox._trim, so a Settings save
    # applies to the next append with no restart.
    "session_inbox_max_events": 500,
    "team_local_slots": 1,
    "require_heldout": True,
    "tls_enabled": True,
}
# e3bbbe48db0b: the tunables sections and their canonical KEY SETS. A live `tools.yaml`
# section matches these EXACTLY (verified 2026-12-01: context 22/22, shell 4/4,
# webhooks 6/6, telegram 10/10, limits 44/44), so the DEFAULTS dict IS the schema:
# a key present in a section but ABSENT here is a typo the operator cannot see —
# the setting is silently ignored. `unknown_keys` names it (arXiv:2603.20847: 36.9%
# of real coding-tool bugs stem from configuration/API/integration errors).
SECTION_DEFAULTS = {
    "context": DEFAULTS,
    "shell": SHELL_DEFAULTS,
    "webhooks": WEBHOOKS_DEFAULTS,
    "telegram": TELEGRAM_DEFAULTS,
    "limits": LIMITS_DEFAULTS,
}


def unknown_keys(sections=None):
    """Keys present in a tunables section but NOT in its DEFAULTS — a silent typo.

    `sections` overrides the source (a test); by default each section is read
    through the SAME `_section` chain the accessors use (tools.yaml + overlay), so a
    typo in either is caught. A close known key is named as a hint. Returns
    `{ok, unknown: [{section, key, near}]}` and never raises.
    """
    import difflib
    src = sections if isinstance(sections, dict) else None
    out = []
    for section, defaults in SECTION_DEFAULTS.items():
        try:
            got = (src.get(section) if src is not None else _section(section, {})) or {}
        except Exception:  # noqa: BLE001 — a config read must never break a caller
            continue
        if not isinstance(got, dict):
            continue
        for key in sorted(got):
            if key in defaults:
                continue
            near = difflib.get_close_matches(str(key), list(defaults), n=1, cutoff=0.8)
            out.append({"section": section, "key": str(key),
                        "near": str(near[0]) if near else ""})
    return {"ok": True, "unknown": out}


LIMITS_ENV = {
    "router_retries": "LONGRUN_ROUTER_RETRIES",
    "router_backoff": "LONGRUN_ROUTER_BACKOFF",
    "router_backoff_max": "LONGRUN_ROUTER_BACKOFF_MAX",
    "router_backoff_jitter": "LONGRUN_ROUTER_BACKOFF_JITTER",
    "model_load_timeout_secs": "LONGRUN_MODEL_LOAD_TIMEOUT",
    "router_idle_timeout_secs": "LONGRUN_ROUTER_IDLE_TIMEOUT",
    "connect_timeout_secs": "LONGRUN_CONNECT_TIMEOUT",
    "max_tokens": "LONGRUN_MAX_TOKENS",
    "context_reserve": "LONGRUN_CONTEXT_RESERVE",
    "compact_force_ratio": "LONGRUN_COMPACT_FORCE_RATIO",
    "summarizer_max_chars": "LONGRUN_SUMMARIZER_MAX_CHARS",
    "context_budget": "LONGRUN_CONTEXT_BUDGET",
    "context_keep_recent": "LONGRUN_CONTEXT_KEEP_RECENT",
    "context_retrieval_k": "LONGRUN_CONTEXT_RETRIEVAL_K",
    "repeat_guard_enabled": "LONGRUN_REPEAT_GUARD",
    "repeat_min_period": "LONGRUN_REPEAT_MIN_PERIOD",
    "repeat_max_period": "LONGRUN_REPEAT_MAX_PERIOD",
    "repeat_limit": "LONGRUN_REPEAT_LIMIT",
    "http_max_body_bytes": "LONGRUN_MAX_BODY",
    "feed_replay_max": "LONGRUN_FEED_REPLAY",
    "chat_stream_idle_secs": "LONGRUN_CHAT_STREAM_IDLE",
    "turn_stale_secs": "LONGRUN_TURN_STALE_SECS",
    "think_flush_secs": "LONGRUN_THINK_FLUSH_S",
    "think_live_cap": "LONGRUN_THINK_LIVE_CAP",
    "events_keep": "LONGRUN_EVENTS_KEEP",
    "events_prune_secs": "LONGRUN_EVENTS_PRUNE_S",
    "tool_event_max": "LONGRUN_TOOL_EVENT_MAX",
    "thread_digest_max": "LONGRUN_THREAD_DIGEST",
    "thread_groups_max": "LONGRUN_THREAD_GROUPS",
    "memory_core_max": "LONGRUN_CORE_MAX",
    "memory_max_records": "LONGRUN_MEMORY_MAX_RECORDS",
    "offload_keep_files": "LONGRUN_OFFLOAD_KEEP_FILES",
    "offload_keep_days": "LONGRUN_OFFLOAD_KEEP_DAYS",
    "skill_max_zip_bytes": "LONGRUN_SKILL_MAX_ZIP",
    "skill_max_unzip_bytes": "LONGRUN_SKILL_MAX_UNZIP",
    "skill_max_files": "LONGRUN_SKILL_MAX_FILES",
    "graph_orphan_days": "LONGRUN_GRAPH_ORPHAN_DAYS",
    "job_retries": "LONGRUN_JOB_RETRIES",
    "job_resuming_window_secs": "LONGRUN_JOB_RESUMING_WINDOW",
    "handoff_max_hops": "LONGRUN_HANDOFF_MAX_HOPS",
    "session_inbox_max_events": "LONGRUN_SESSION_INBOX_MAX_EVENTS",
    "team_local_slots": "LONGRUN_TEAM_LOCAL_SLOTS",
    "require_heldout": "LONGRUN_REQUIRE_HELDOUT",
    "tls_enabled": "LONGRUN_TLS",
    "fs_edit_max_edits": "LONGRUN_FS_EDIT_MAX_EDITS",
    "fs_edit_stale_guard": "LONGRUN_FS_EDIT_STALE",
    "shell_rewrite_reads": "LONGRUN_SHELL_REWRITE_READS",
    "artifacts_list_limit": "LONGRUN_ARTIFACTS_LIST_LIMIT",
}


def cfg(override=None):
    """The effective `context:` block: DEFAULTS <- tools.yaml -> `override`."""
    return _section("context", DEFAULTS, override)


def shell_cfg(override=None):
    """The effective `shell:` block: SHELL_DEFAULTS <- tools.yaml -> `override`."""
    return _section("shell", SHELL_DEFAULTS, override)


def limits_cfg(override=None):
    """The effective `limits:` block: LIMITS_DEFAULTS <- tools.yaml -> `override`."""
    return _section("limits", LIMITS_DEFAULTS, override)


def get(name, override=None):
    """One `context:` limit as an int (config-first, floor 1 unless 0 is allowed)."""
    return _as_int(_raw("context", DEFAULTS, ENV, name, override), DEFAULTS, name)


#: Spec D 10b (2026-12-19): PER-TOOL observation budgets live in their OWN
#: top-level block of config/tools.yaml (`tool_obs_limits:`), NOT in
#: `context:` — that block is int-only by contract (d9ec5b4753bb A5/A5b: every
#: DEFAULTS key resolves through `get()` to an int). Same precedent as
#: `verifier:` (plan/verify.py): a separate section with its own reader.
TOOL_OBS_LIMITS_DEFAULTS: dict = {}


def tool_obs_limits(override=None):
    """The `tool_obs_limits:` map: tool name -> observation budget (chars)."""
    if isinstance(override, dict) and isinstance(override.get("tool_obs_limits"), dict):
        return override["tool_obs_limits"]
    got = _section("tool_obs_limits", TOOL_OBS_LIMITS_DEFAULTS)
    return got if isinstance(got, dict) else {}


def tool_obs_limit_for(tool, override=None):
    """The observation budget for ONE tool (spec D 10b, 2026-12-19).

    A per-tool entry in the `tool_obs_limits:` block wins; anything else
    (unknown tool, garbage value) falls back to the global
    `context.tool_obs_limit`, resolved through the same chain as every other
    limit. Read live per call (never import-bound).
    """
    raw = tool_obs_limits(override).get(str(tool or ""))
    if raw is not None:
        try:
            num = int(raw)
        except (TypeError, ValueError):
            num = 0
        if num >= 1:
            return num
    return get("tool_obs_limit", override)


def shell(name, override=None):
    """One `shell:` limit as an int (`max_shells`/`idle_timeout_secs`/`backlog`)."""
    return _as_int(_raw("shell", SHELL_DEFAULTS, SHELL_ENV, name, override),
                   SHELL_DEFAULTS, name)


def shell_list(name, override=None):
    """One `shell:` value as a list of trimmed strings (a comma string is accepted).

    Round 66: `shell.env_passthrough` is the operator's allowlist of credentials a
    child shell keeps; `_as_int` cannot read it, and every spawner (the terminal,
    host execution in a run, a background job) must read the SAME list.
    """
    got = _section("shell", SHELL_DEFAULTS, override).get(name)
    if isinstance(got, str):
        return [p.strip() for p in got.split(",") if p.strip()]
    return [str(p).strip() for p in (got or ()) if str(p).strip()]


def limit(name, override=None):
    """One `limits:` value as an int (see `LIMITS_DEFAULTS`)."""
    return _as_int(_raw("limits", LIMITS_DEFAULTS, LIMITS_ENV, name, override),
                   LIMITS_DEFAULTS, name)


def webhook(name, override=None):
    """One `webhooks:` value as an int (see `WEBHOOKS_DEFAULTS`)."""
    return _as_int(_raw("webhooks", WEBHOOKS_DEFAULTS, WEBHOOKS_ENV, name, override),
                   WEBHOOKS_DEFAULTS, name)


def telegram(name, override=None):
    """One `telegram:` value as an int (see `TELEGRAM_DEFAULTS`)."""
    return _as_int(_raw("telegram", TELEGRAM_DEFAULTS, TELEGRAM_ENV, name, override),
                   TELEGRAM_DEFAULTS, name)


def telegram_list(name, override=None):
    """One `telegram:` value as a list of trimmed strings (`allowed_updates`)."""
    got = _section("telegram", TELEGRAM_DEFAULTS, override).get(name)
    if isinstance(got, str):
        return [p.strip() for p in got.split(",") if p.strip()]
    return [str(p).strip() for p in (got or ()) if str(p).strip()]


def limitf(name, override=None):
    """One `limits:` value as a float (timeouts, ratios, backoff)."""
    raw = _raw("limits", LIMITS_DEFAULTS, LIMITS_ENV, name, override)
    try:
        num = float(raw)
    except (TypeError, ValueError):
        num = float(LIMITS_DEFAULTS[name])
    if name not in _ZERO_OK and num <= 0:
        num = float(LIMITS_DEFAULTS[name])
    return num


def limitb(name, override=None):
    """One `limits:` value as a bool (`true/false/1/0/yes/no/on/off`)."""
    raw = _raw("limits", LIMITS_DEFAULTS, LIMITS_ENV, name, override)
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("0", "false", "no", "off", ""):
        return False
    if text in ("1", "true", "yes", "on"):
        return True
    return bool(LIMITS_DEFAULTS[name])


def limit_set(name, override=None):
    """True when `limits: name` resolves to something OTHER than the shipped default.

    Used where the config value must act as an explicit override of a computed
    value (`context_budget`: a flat budget wins over the model's real window),
    so the module never reads the env var itself — one chain, one reader.
    """
    return limit(name, override) != int(LIMITS_DEFAULTS[name])


#: Every import-time binding of a `context:` limit: (module, attribute, reader, key).
#: A module binds once at import (a budget must be cheap to read); after a Settings
#: save the binding is stale unless it is re-read, which is exactly what `refresh()`
#: does. Only the keys a Settings card exposes are listed — nothing else claims to be
#: hot. `core/server.py` re-exports six of the agent's constants BY VALUE, so it is
#: listed too: the facade must not show an old budget after a save.
_BOUND = (
    ("longrun.agent.agent", "CHAT_TOOL_MAX_STEPS", get, "chat_tool_steps"),
    ("longrun.agent.agent", "CHAT_TOOL_MAX_ITERS", get, "chat_tool_iters"),
    ("longrun.agent.agent", "PLAN_FIRST_STEPS", get, "plan_first_steps"),
    ("longrun.agent.agent", "PLAN_ONLY_MAX_STEPS", get, "plan_tool_steps"),
    ("longrun.agent.agent", "CHAT_CLOSE_ACTIONS", get, "chat_close_actions"),
    ("longrun.agent.agent", "CHAT_MIDWORK_REARMS", get, "chat_midwork_rearms"),
    ("longrun.agent.agent", "FANOUT_MAX_STEPS", get, "fanout_max_steps"),
    ("longrun.agent.agent", "OPEN_TODO_BRIEF_LIMIT", get, "open_todo_brief_limit"),
    ("longrun.agent.agent", "SUBAGENT_WAIT", get, "subagent_wait_secs"),
    ("longrun.agent.agent", "CHAT_TOOL_OBS_LIMIT", get, "tool_obs_limit"),
    ("longrun.agent.agent", "CHAT_OBS_FULL", get, "render_max"),
    ("longrun.agent.agent", "_OFFLOAD_HEAD", get, "offload_head"),
    ("longrun.agent.agent", "_OFFLOAD_TAIL", get, "offload_tail"),
    ("longrun.memory.stores", "HISTORY_LOG_ENTRY_MAX", get, "history_log_max"),
    ("longrun.agent.agent", "_OFFLOAD_WIN_MIN", get, "offload_window_min"),
    ("longrun.agent.agent", "_OFFLOAD_WIN_MAX", get, "offload_window_max"),
    ("longrun.core.server", "CHAT_TOOL_MAX_STEPS", get, "chat_tool_steps"),
    ("longrun.core.server", "CHAT_TOOL_MAX_ITERS", get, "chat_tool_iters"),
    ("longrun.core.server", "PLAN_ONLY_MAX_STEPS", get, "plan_tool_steps"),
    ("longrun.core.server", "CHAT_TOOL_OBS_LIMIT", get, "tool_obs_limit"),
    ("longrun.core.server", "SUBAGENT_WAIT", get, "subagent_wait_secs"),
    ("longrun.core.server", "CHAT_OBS_FULL", get, "render_max"),
    ("longrun.model.prompt", "_MEM_PROMPT_MAX", get, "memory_prompt_max_chars"),
    ("longrun.model.prompt", "_MEM_ITEM_CHARS", get, "memory_item_chars"),
    ("longrun.memory.rules", "MAX_BYTES", get, "rules_prompt_max_bytes"),
    ("longrun.tools.term", "CAPTURE_MAX", get, "shell_capture_max"),
    ("longrun.tools.sandbox", "MAX_OUTPUT_BYTES", get, "sandbox_max_output_bytes"),
    ("longrun.agent.acceptance", "MAX_PREDICATES", get, "acceptance_max_predicates"),
    ("longrun.agent.acceptance", "MAX_PREDICATE_LEN", get, "acceptance_max_predicate_len"),
    # 2026-12-18 (operator: "no hardcode … synced in real time with config files"):
    # an audit found these modules ALSO froze a tools.yaml limit at import but were
    # NOT listed — a Settings save left them stale until a restart. Listing them is
    # the whole fix; the reader names mirror each module's own binding.
    ("longrun.model.rllm", "ROUTER_RETRIES", limit, "router_retries"),
    ("longrun.model.rllm", "ROUTER_BACKOFF", limitf, "router_backoff"),
    ("longrun.model.rllm", "ROUTER_BACKOFF_MAX", limitf, "router_backoff_max"),
    ("longrun.model.rllm", "ROUTER_BACKOFF_JITTER", limitf, "router_backoff_jitter"),
    ("longrun.model.rllm", "MODEL_LOAD_TIMEOUT", limit, "model_load_timeout_secs"),
    ("longrun.model.rllm", "ROUTER_IDLE_TIMEOUT", limitf, "router_idle_timeout_secs"),
    ("longrun.model.context_engine", "DEFAULT_BUDGET", limit, "context_budget"),
    ("longrun.model.context_engine", "DEFAULT_KEEP_RECENT", limit, "context_keep_recent"),
    ("longrun.model.context_engine", "RETRIEVAL_TOP_K", limit, "context_retrieval_k"),
    ("longrun.memory.memory", "CORE_MAX", limit, "memory_core_max"),
    ("longrun.plan.taskgraph", "GRAPH_ORPHAN_DAYS", limitf, "graph_orphan_days"),
)


def refresh():
    """Re-bind every import-time constant that cached a config limit.

    Called by `configfiles.refresh()` immediately after a `tools.yaml` write (a
    Settings save, the raw editor, or the file watcher), so the new value is used by
    the NEXT turn instead of after a service restart. Never raises: a module that
    fails to import is skipped — a reload must never undo a save that succeeded.

    Returns the list of `module.attribute` names updated, for the caller to log.
    Only modules ALREADY imported are touched: one that is not loaded yet will read
    the fresh value when it is imported, and importing the whole agent/server stack
    to re-bind a constant would be a side effect a settings save must not have.
    """
    import sys
    done = []
    for modname, attr, reader, key in _BOUND:
        mod = sys.modules.get(modname)
        if mod is None:
            continue
        try:
            setattr(mod, attr, reader(key))
        except Exception:  # noqa: BLE001 — a reload must never break a save
            continue
        done.append(modname + "." + attr)
    return done


def _section(section, defaults, override=None):
    from longrun.tools.registry import section_config
    try:
        return section_config(section, defaults, override)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        return dict(defaults)


def _raw(section, defaults, envmap, name, override=None):
    """The ONE resolution chain: explicit override -> env -> config -> default."""
    if name not in defaults:
        raise KeyError("unknown %s limit: %r" % (section, name))
    over = (override or {}).get(name)
    if over is not None:
        return over
    env = envmap.get(name)
    if env:
        got_env = os.environ.get(env)
        if got_env not in (None, ""):
            return got_env
    try:
        got = (_section(section, defaults) or {}).get(name)
    except Exception:  # noqa: BLE001
        got = None
    return defaults[name] if got is None else got


def _as_int(value, defaults, name):
    """A positive int (or >= 0 for the `_ZERO_OK` keys); bad input -> the default."""
    try:
        num = int(value)
    except (TypeError, ValueError):
        num = int(defaults[name])
    if name not in _ZERO_OK and num < 1:
        num = 1
    return num
