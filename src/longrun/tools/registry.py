#!/usr/bin/env python3
"""Longrun tool registry — declarative tools + allowlist + approval policy.

Loads `config/tools.yaml` (falling back to `config/tools.json`) and answers:
  * which tools exist and are enabled (allowlist)
  * the JSON schema of each tool (for the agent prompt and for MCP tools/list)
  * the approval decision for a concrete action (auto / required / denied / disabled)

Stdlib + PyYAML. No tool is executed here — see tools.py / sandbox.py.
"""

import contextlib
import contextvars
import copy
import fnmatch
import json
import os
import re
import threading
import time

from longrun.util.paths import REPO_ROOT as REPO, DATA_DIR as APP_DATA_DIR
# a8b144099f66: the ONE marker the carry-forward block emits when untrusted content was
# read before a compaction (arXiv:2611.32194). It is imported, never copied, so
# the gate below and `harness.compaction_brief` can never drift apart.
from longrun.harness.compaction_brief import UNTRUSTED_MARK as _COMPACTION_UNTRUSTED_MARK
CONFIG_YAML = os.path.join(REPO, "config", "tools.yaml")
CONFIG_JSON = os.path.join(REPO, "config", "tools.json")
# JAG-82: programmatic policy changes (POST /api/tools, the SETTINGS panel) are
# written to a sparse overlay, never back into the hand-edited tools.yaml.
# The overlay lives under the app data dir (LONGRUN_DATA_DIR-aware) so isolated
# test runs never write into the real checkout; it defaults to REPO/data.
OVERLAY_YAML = os.path.join(APP_DATA_DIR, "tools.overlay.yaml")
OVERLAY_JSON = os.path.join(APP_DATA_DIR, "tools.overlay.json")

_lock = threading.RLock()
_cfg = None

# RSI-H-2 (2026-11-10): an evaluation must SEE a candidate configuration without
# WRITING it. The old path saved the candidate into the live overlay and restored
# the old one in a `finally`, so a crash (or a kill) between the two left the
# candidate live and a concurrent turn ran under it. The override below is scoped
# to the CALLING context: `load_config()` answers from it and the cache/disk are
# never touched. A thread created inside the evaluation does not inherit it (it
# reads the live config), which is the safe direction.
_CFG_OVERRIDE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("longrun_cfg_override", default=None)


@contextlib.contextmanager
def scoped_config(cfg):
    """Run a block under `cfg` without writing the live configuration.

    `cfg` is a complete merged config (as returned by `load_config()`); while the
    block runs, every `load_config()` in THIS context answers that value. Exit
    restores the previous state by construction, including on an exception.
    """
    token = _CFG_OVERRIDE.set(copy.deepcopy(cfg) if isinstance(cfg, dict) else None)
    try:
        yield
    finally:
        _CFG_OVERRIDE.reset(token)

# --------------------------------------------------------------- defaults ----

DEFAULT_CONFIG = {
    "version": "0.2",
    "sandbox": {
        "backend": "auto", "image": "alpine:latest", "timeout_secs": 25,
        "network": False, "memory_mb": 256, "pids_limit": 128, "cpus": "1.0",
        "workspace": "sandbox",
    },
    "approvals": {"timeout_secs": 300, "max_records": 500},
    "runtime": {},
    "verifier": {},
    "goal_verify": {},
    # Post-turn completeness verifier (`plan/turn_verify.py`, Settings-editable):
    # an INDEPENDENT model checks the agent's own final message. Both read the
    # YAML section of the same name; an unlisted block is silently dropped.
    "turn_verify": {},
    "budget": {},
    "bestofn": {},
    "difficulty": {},
    "skills_miner": {},
    "reasoning": {},
    # 2026-12-03: the self-evolution worktree controller (`core/evolution.py`).
    # Same rule as the other blocks: it MUST be listed here AND in `_merge_into`,
    # or `load_config()` silently drops the `evo:` block of `config/tools.yaml`
    # and the controller falls back to its own defaults forever.
    "evo": {},
    # 2026-12-04: gated semantic answer cache (`model/answer_cache.py`). DEFAULT OFF.
    # Same rule as every other block: it MUST be listed here AND in `_merge_into`,
    # or `load_config()` silently drops the `answer_cache:` block of
    # `config/tools.yaml`. `enabled: false` means a zero-behaviour-change default.
    "answer_cache": {"enabled": False, "ttl_secs": 3600, "max_entries": 256},
    # 2026-12-05: the egress DESTINATION allowlist (`harness/effect_state.py`, the
    # live check in `agent/agent.py`). DEFAULT OFF (empty list = any host allowed).
    # Same rule as every other block: it MUST be listed here AND in `_merge_into`,
    # or `load_config()` silently drops the `egress:` block of `config/tools.yaml`.
    "egress": {"allow_hosts": []},
    # 2026-12-05: the OUTPUT LANGUAGE for generated labels (the 🏷 autoname and the
    # `chapters` tool; Settings ▸ Harness ▸ Output language). DEFAULT `auto` = follow
    # the user's own request language, per label. Same rule as every other block: it
    # MUST be listed here AND in `_merge_into`, or `load_config()` silently drops the
    # `language:` block of `config/tools.yaml`.
    "language": {"output": "auto"},
    # 2026-11-05: every context budget (`model/context_limits.py` reads it). It
    # MUST be listed here and in `_merge_into` below, or `load_config()` silently
    # drops the block and the resolver falls back to its DEFAULTS forever.
    "context": {},
    # 2026-11-05: the persistent-terminal pool (`tools/term.py`). Same rule.
    "shell": {},
    # 2026-11-05: router/model/HTTP/store limits (`model/context_limits.py`).
    # Same rule: an unlisted block is silently dropped by `_merge_into`.
    "limits": {},
    # 2026-11-06: webhook intake knobs (`core/webhooks.py`). Same rule again.
    "webhooks": {},
    # M5: sliding-window frequency guard for the v2 agent loop (warn/hard per
    # tool type over the last `window` calls; `per_tool` overrides one type).
    "loop_detection": {
        "enabled": True, "window": 50, "warn": 30, "hard": 50,
        "per_tool": {"shell": {"warn": 100, "hard": 200}},
    },
    # 2026-12-02: native tool calling (`model/rllm` + `agent/agent`). An unlisted
    # block is silently dropped by `_merge_into`, so this MUST be listed here AND
    # below. `native_tools` toggles the `tools=` request; `native_tools_max` caps
    # the schemas per request (0 = all enabled).
    "llm": {},
    "tools": {},
}

# JAG-513: one authoritative sentence for every `path` argument. The model was
# guessing between absolute/relative and (on a miss) retried with the repo root,
# so the contract is stated where the model actually reads it: the schema.
_P_PATH = ("file path. RELATIVE paths resolve against the session workspace "
           "(the repo when no workspace is open); ABSOLUTE paths are accepted "
           "only inside the tool's allowed roots. Prefer a relative path, e.g. "
           "'src/longrun/tools/registry.py'.")

# JSON-schema-ish descriptions exposed to the agent prompt and to MCP clients.
LEGACY_SCHEMAS = {
    "shell": {
        "description": ("Run a shell command. When the sandbox backend is 'none' the "
                        "command runs in THIS SESSION'S persistent terminal — the same "
                        "one the operator sees in the Terminal panel — so they can watch "
                        "it, its cwd/env carry over between calls, and you can read what "
                        "they typed. Under docker/bwrap/nsjail it runs isolated instead. "
                        "The host shell is bash when the machine has it (override with "
                        "LONGRUN_TERM_SHELL), so `set -o pipefail`, `[[ ]]` and `$'…'` "
                        "work there; an isolating backend runs the image's plain `sh`. "
                        "Returns exit code + captured stdout/stderr. "
                        "A LONG command (build, install, training, server) must be "
                        "started with background=true: the call returns a job id at "
                        "once and the turn is NOT blocked — poll it with "
                        "action='status' (job) and stop it with action='stop'. "
                        "action=read returns the last `lines` of the terminal session "
                        "(including the operator's own commands); action=reset kills it. "
                        "For anything longer than one line prefer a FILE over an inline "
                        "string: `fs.write` the script then run `python3 <file>`, or use "
                        "`python.run` (it stages the snippet itself). A multi-line "
                        "heredoc inside `command` is the most common source of "
                        "SyntaxError turns. "
                        # 2026-12-03: the tool-over-shell contract, mirrored from the
                        # system prompt — the model meets it at CALL time, the way the
                        # commercial harnesses state it ("ALWAYS use Grep … NEVER invoke
                        # `grep`/`rg` as a Bash command").
                        "Do NOT use this to READ, LIST, FIND or SEARCH files "
                        "(`cat`/`head`/`tail`/`ls`/`find`/`grep`/`rg`) or to WRITE or "
                        "EDIT them (`>`/`sed -i`): each has a dedicated, "
                        "permission-checked tool — `fs.read`, `glob.list`, "
                        "`grep.search`, `fs.write`, `fs.edit`. Reserve the shell for "
                        "what no tool covers: build, run, test, git, a pipeline."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["run", "read", "reset", "status", "stop"],
                       "default": "run",
                       "description": ("run (default) = execute `command`; read = the "
                                       "recent terminal session; reset = fresh shell; "
                                       "status/stop = a background job (with `job`)")},
            "command": {"type": "string",
                        "description": "shell command to execute (action=run)"},
            "background": {"type": "boolean",
                           "description": ("run: start the command DETACHED and return "
                                           "a job id immediately instead of waiting for "
                                           "it — use it for anything that may take "
                                           "minutes")},
            "job": {"type": "string",
                    "description": "status/stop: the job id returned when it started"},
            "lines": {"type": "integer",
                      "description": "action=read: how many trailing lines (default 80)"},
            # 7c0065b52175: the handler clamps 1..3600 in silence (`term.run_capture`).
            # The contract now says so, and the validator refuses a value that
            # would otherwise be silently rewritten.
            "timeout_secs": {"type": "integer", "minimum": 1, "maximum": 3600,
                             "description": "optional timeout override (1-3600 seconds)"},
            # JAG-386: the model naturally reaches for `cwd` (the `git` tool
            # documents it), but the shell only honoured an undocumented
            # `workspace` key — so an explicit working directory was silently
            # ignored and the command ran in the session workspace. `cwd` is now
            # the advertised name (mirrors `git`); a relative `cwd` resolves
            # against the server process cwd, like any shell.
            "cwd": {"type": "string",
                    "description": ("optional working directory (default: the "
                                    "session workspace); relative paths resolve "
                                    "against the session workspace, mirroring "
                                    "shell.rs implementation")},
            # JAG-1602: WHICH shell to act on. Omitted (the normal case) = this
            # session's own terminal, exactly as before. The operator can open
            # extra shells as Terminal-panel tabs with the "+" button; those are
            # keyed `t_<sessionId>_<n>` and this argument is how the agent runs
            # in one of them. Only that namespace is accepted — `/api/term/list`
            # shows every live shell in the process, so an unguarded name would
            # be a door into ANOTHER session's shell.
            "terminal": {"type": "string",
                         "description": ("which shell to act on: omit for this "
                                         "session's own terminal; pass one of the "
                                         "operator's extra tab keys "
                                         "('t_<session>_<n>', opened with the "
                                         "Terminal panel's '+') to run there")},
        },
        # JAG-530: `command` IS required for action=run (the default), so it stays
        # declared — that is what makes the model supply it and what lets the
        # validator name it when it is missing. The actions that execute nothing
        # (read/reset) waive it, declared below instead of hidden in code.
        "required": ["command"],
        "required_waived_by": {"action": ["read", "reset", "status", "stop"]},
        "subject": "command",
    },
    "fs.read": {
        "description": ("Read a text file from the harness filesystem (inside allowed "
                        "roots). Return the whole file, or ONE LINE RANGE with "
                        "start_line/end_line (1-based, inclusive) — use that to inspect "
                        "a slice of a large file instead of re-reading it truncated. "
                        "max_bytes caps the returned content. An IMAGE file is NOT "
                        "read as text: fs.read returns NO transcription of an image "
                        "(never OCR-as-the-read) and tells you to call the `image.view` "
                        "tool, which delivers the pixels to a vision-capable model "
                        "through the same path as a chat attachment (text-only models "
                        "get an explicit cannot-see note). Use fs.read for text and "
                        "documents (pdf/docx/…), `image.view` for pictures."),
        "type": "object",
        "properties": {"path": {"type": "string", "description": _P_PATH},
                       "start_line": {"type": "integer",
                                      "description": "first line to return (1-based; omit for the start of the file)"},
                       "end_line": {"type": "integer",
                                    "description": "last line to return (1-based, inclusive; omit for end of file)"},
                       "max_bytes": {"type": "integer",
                                     "description": ("cap on returned bytes (default: context.fs_read_max_bytes "
                                                     "in config/tools.yaml)")},
                       "start_byte": {"type": "integer",
                                      "description": ("0-based byte offset to start at — a BYTE window, not a line "
                                                      "range. The ONLY resume for a file with no line breaks "
                                                      "(start_line cannot move on one line).")}},
        "required": ["path"],
        "subject": "path",
    },
    "fs.write": {
        "description": "Write a text file (inside allowed roots; default: the sandbox workspace).",
        "type": "object",
        "properties": {"path": {"type": "string", "description": _P_PATH},
                       "content": {"type": "string",
                                   "description": "full text to write (the whole file, not a patch)"},
                       "append": {"type": "boolean", "default": False,
                                  "description": "append instead of overwriting (default: overwrite)"},
                       "force": {"type": "boolean", "default": False,
                                 "description": "overwrite even if the file changed since fs.read"}},
        "required": ["path", "content"],
        "subject": "path",
    },
    "fs.edit": {
        "description": ("Surgical file edit: replace EXACT text, never a fuzzy match.\n"
                        "One change: search + replace (replace_all=true for every "
                        "occurrence; without it a twice-matching search is refused).\n"
                        "Many changes: edits=[{search, replace, replace_all}] applied in "
                        "order, ALL-OR-NOTHING (nothing is written if one row does not "
                        "fit). Optional start_line/end_line restrict the match to that "
                        "1-based line window, so a huge file can be patched without "
                        "restating the whole text. A file that changed on disk after "
                        "your last fs.read is refused: re-read it, or pass force=true. "
                        "dry_run=true validates and reports the counts without writing. "
                        "The write is atomic and keeps the file mode."),
        "type": "object",
        "properties": {"path": {"type": "string", "description": _P_PATH},
                       "search": {"type": "string",
                                  "description": "exact text to find (single-change form)"},
                       "replace": {"type": "string", "description": "replacement text"},
                       "replace_all": {"type": "boolean", "default": False,
                                       "description": "replace every occurrence (default: only if unambiguous)"},
                       "edits": {"type": "array",
                                 "description": "batch form: [{search, replace, replace_all}] applied in order",
                                 "items": {"type": "object",
                                           "properties": {
                                               "search": {"type": "string"},
                                               "replace": {"type": "string"},
                                               "replace_all": {"type": "boolean",
                                                               "default": False}},
                                           "required": ["search", "replace"]}},
                       "start_line": {"type": "integer",
                                      "description": "first line (1-based) the search may match in"},
                       "end_line": {"type": "integer",
                                    "description": "last line the search may match in"},
                       "dry_run": {"type": "boolean", "default": False,
                                   "description": "validate and report, write nothing"},
                       "force": {"type": "boolean", "default": False,
                                 "description": "edit even if the file changed since fs.read"}},
        "required": ["path"],
        "anyOf": [{"required": ["search", "replace"]}, {"required": ["edits"]}],
        "subject": "path",
    },
    "git": {
        "description": ("The git/evolve WORKFLOW is the mandatory `gitevolve` SKILL, always in "
                        "your prompt — this schema names only the actions. Git, TWO shapes. "
                        "`run` (default) is the raw CLI — "
                        '{"tool":"git.run","args":{"args":"status --short"}} — where `args` is the '
                        "required field (one plain string). Read-only forms are "
                        "auto-approved, push follows the tool's approval policy. The STRUCTURED "
                        "actions are the Source panel's GitLens-level surface over the SAME "
                        "backend (core/repogit.py), no shell string needed: `status` (branch, "
                        "ahead/behind, change rows), `log` (the history window, each commit's "
                        "`actor` = who made it; `skip` walks "
                        "older), `diff` (one file: working tree, `staged`, one `sha`, or between "
                        "checkouts `a`/`b`), `compare` (two checkouts/branches tip to tip, or a "
                        "SET via `refs` — every ref vs the line plus every PAIR, the multi-branch "
                        "view — with an optional reviewer analysis driven by `instructions`), "
                        "`branches`, `tags`, `worktrees` (per tree: `owner`, `agent_id`, the "
                        "ONE `owner_label` the Source panel shows — `A82 \\u00b7 probe-ab \\u00b7 "
                        "working|idle`, `main checkout`, `trae \\u00b7 worktree`, `unregistered "
                        "worktree`, `scratch (detached)` — plus `owner_source` "
                        "(registry/recovered/path/none), `owner_others`, `alive`, "
                        "`orphan`, `dirty`, drift, and each branch's `lifecycle` = WHO "
                        "created it, worked in it, committed and merged it), `unmerged`, "
                        "`conflicts` (a PAUSED "
                        "merge/rebase/cherry-pick/revert: `in_progress`, files, `summary`), "
                        "`review` (a SELECTION of commits by "
                        "`shas` from `log`: default = deterministic findings, `mode`='ai' adds a "
                        "reviewer overview, 'orient' returns an ordered reading plan), and the "
                        "LIFECYCLE writes: `branch_create`/`branch_delete`/`branch_rename`/"
                        "`branch_switch`, `worktree_add`/`worktree_remove`/`worktree_prune`/"
                        "`worktree_lock`/`worktree_unlock`, `tag_create`/`tag_delete`/`tag_push`, "
                        "`cherry_pick`/`revert`/`reset`, "
                        "and `fork` (a new branch off `base` in a new linked worktree). `repo` "
                        "names the checkout (default: the session workspace) and is fenced to the "
                        "tool's roots or a linked worktree of one. `salvage` commits the "
                        "UNCOMMITTED work a NON-RUNNING session left in a worktree (on its own "
                        "branch) plus a note, so another agent reviews before merge. `sweep` "
                        "PRUNES the CLEAN worktrees whose branch is already MERGED (housekeeping "
                        "ANY agent may run at task end; `dry_run:true` previews). The "
                        "lifecycle writes ASK for approval — they change refs, tags or the "
                        "working tree."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["run", "status", "log", "diff", "compare",
                                "branches", "tags", "worktrees", "unmerged",
                                "conflicts",
                                "notes", "note_add", "review",
                                "branch_create", "branch_delete", "branch_rename",
                                "branch_switch", "worktree_add", "worktree_remove",
                                "worktree_prune", "worktree_lock", "worktree_unlock",
                                "salvage", "sweep",
                                "tag_create", "tag_delete", "tag_push", "fork",
                                "cherry_pick", "revert", "reset"],
                       "default": "run"},
            "args": {"type": "string", "description": "run: the git subcommand, e.g. 'status --short'"},
            "cwd": {"type": "string", "description": "run: optional repo path (default: longrun repo)"},
            "repo": {"type": "string",
                     "description": "structured actions: the checkout (default: the session workspace)"},
            "name": {"type": "string",
                     "description": "branch_create/delete/rename/switch/worktree_add: the branch name"},
            "new_name": {"type": "string",
                         "description": "branch_rename: the new branch name"},
            "base": {"type": "string",
                     "description": "branch_create/worktree_add/fork: the ref to start from "
                                    "(default HEAD); unmerged: the branch to compare against "
                                    "(default: the checkout's own branch)"},
            "path": {"type": "string",
                     "description": "diff: one file, repo-relative; worktree_add/fork/remove/salvage: "
                                    "the worktree folder (absolute; default: the managed worktrees root)"},
            "force": {"type": "boolean", "default": False,
                      "description": "branch_delete/worktree_remove: proceed even when it drops "
                                     "unmerged commits or uncommitted files (default false)"},
            "create": {"type": "boolean",
                       "description": "branch_switch/worktree_add: create the branch when it does "
                                      "not exist (worktree_add default: create when missing)"},
            "dirty": {"type": "boolean", "default": False,
                      "description": "worktrees: only the trees holding UNCOMMITTED files "
                                     "(work no ref shows — finish it before pruning)"},
            "target": {"type": "string",
                       "description": "notes: the commit/branch/tag to read (omit for ALL "
                                      "notes); note_add: the commit/branch/tag to annotate"},
            "text": {"type": "string",
                     "description": "note_add: the note — a decision another agent must not "
                                    "re-derive (why a branch stays unmerged, why a commit exists)"},
            "replace": {"type": "boolean", "default": False,
                        "description": "note_add: rewrite an existing note (default false "
                                       "returns the current one and refuses)"},
            "ref": {"type": "string",
                    "description": "tag_create: the commit/branch/tag to tag (default HEAD)"},
            "message": {"type": "string",
                        "description": "tag_create: the annotation — makes it an ANNOTATED tag"},
            "reason": {"type": "string",
                       "description": "worktree_lock: why the tree is locked (shown by git); "
                                      "salvage: the note's reason (why the WIP needs review)"},
            "include_untracked": {"type": "boolean",
                                  "description": "salvage: also stage UNTRACKED files so nothing "
                                                 "is left behind (default true)"},
            "dry_run": {"type": "boolean", "default": False,
                        "description": "sweep: PREVIEW what would be pruned (dry run) without "
                                       "removing anything"},
            "no_commit": {"type": "boolean", "default": False,
                          "description": "revert: stage the inverse without committing it"},
            "staged": {"type": "boolean", "default": False,
                       "description": "diff: the index instead of the working tree"},
            "sha": {"type": "string",
                    "description": "diff: what ONE commit changed; cherry_pick/revert: the commit "
                                   "to apply or undo"},
            "mainline": {"type": "integer", "default": 1,
                         "description": "cherry_pick: for a MERGE commit, which parent is the main line "
                                        "(1 = first parent, the usual main line). Omit for normal commits."},
            "a": {"type": "string", "description": "diff/compare: first checkout (or base path)"},
            "b": {"type": "string", "description": "diff/compare: second checkout"},
            "aref": {"type": "string", "description": "compare: branch/ref of side a (default HEAD)"},
            "bref": {"type": "string", "description": "compare: branch/ref of side b"},
            "refs": {"type": "array", "items": {"type": "string"},
                     "description": "compare: TWO OR MORE refs of ONE repository to compare "
                                    "together (each vs the checkout's own line, plus every "
                                    "pair) — the multi-branch view"},
            "shas": {"type": "array", "items": {"type": "string"},
                     "description": "review: the SELECTION — commit shas from `log` "
                                    "(the range they span is reviewed)"},
            "scope": {"type": "string", "enum": ["commits", "working"], "default": "commits",
                      "description": "review: `commits` (default, uses `shas`) or `working` "
                                     "(the UNCOMMITTED working changes — no shas needed)"},
            "mode": {"type": "string", "enum": ["review", "ai", "orient"], "default": "review",
                     "description": "review: deterministic findings (default), 'ai' adds a model "
                                    "overview, 'orient' returns an ordered reading plan; "
                                    "compare: 'ai' adds a reviewer analysis over the comparison; "
                                    "reset: soft | mixed (default) | hard (see git.reset)"},
            "instructions": {"type": "string",
                             "description": "review/compare (ai/orient): what to focus on — one "
                                            "message that refines the analysis"},
            "messages": {"type": "array", "items": {"type": "string"},
                         "description": "review/compare (ai/orient): ONE OR MORE instruction "
                                        "messages to specialize the analysis — every message is applied"},
            "model": {"type": "string",
                      "description": "review/compare (ai/orient): model override (default: the reviewer model)"},
            "limit": {"type": "integer", "default": 0,
                      "description": "log/tags: window size (default: the tool's cap)"},
            "skip": {"type": "integer", "default": 0,
                     "description": "log: walk OLDER commits"},
        },
        "required": [],
        "subject": "args",
    },
    "http": {
        "description": ("Fetch a URL from the LOCAL allowlist only (default: "
                        "127.0.0.1/localhost). For anything on the public internet "
                        "use the `web` tool instead. Host allowlist enforced."),
        "type": "object",
        "properties": {"url": {"type": "string", "description": "absolute http(s) URL to fetch"},
                       "method": {"type": "string", "default": "GET",
                                  "description": "HTTP method (default GET)"},
                       "max_bytes": {"type": "integer", "default": 32768,
                                     "description": "cap on returned body bytes (default 32768)"}},
        "required": ["url"],
        "subject": "url",
    },
    "browser": {
        "description": ("Fetch a page and extract readable text (lightweight; not a headless browser). "
                        "Public internet only, SSRF-guarded; use `http` for the local "
                        "allowlist."),
        "type": "object",
        "properties": {"url": {"type": "string", "description": "absolute http(s) URL to fetch"},
                       "max_bytes": {"type": "integer", "default": 32768,
                                     "description": "cap on returned text bytes (default 32768)"}},
        "required": ["url"],
        "subject": "url",
    },
    "self": {
        "description": ("Self-knowledge + native self-diagnosis (JAG-426). action=info "
                        "(default): where the harness is installed (repo, data, config "
                        "paths), how to install a skill/MCP server, the systemd service "
                        "state. action=diagnose: live health (cpu/mem/disk/gpu/service/"
                        "ports). action=logs: this session's event history. "
                        "action=context: how full this session's context window is. "
                        "action=tools: TOOL DISCOVERY — every enabled tool with its "
                        "one-line description; add `query` to filter by KEYWORDS, "
                        "or `tool` to get "
                        "that tool's FULL input schema (properties, types, defaults, "
                        "required). Add `semantic:true` for the HYBRID rank (keyword + "
                        "embeddings over name+description; auto only when the embed "
                        "backend is warm). `scope` widens the SAME search: scope=all answers "
                        "tools + MCP + skills + plugins in ONE ranked list, "
                        "scope=skills / scope=plugins narrow it to one library. "
                        "ALWAYS read the schema before the first use of a "
                        "tool you have not called in this session. "
                        "action=sj: this session's Session Jobs (SJ) — the "
                        "dependency-ordered subagents a `batch` action spawned, with "
                        "each subjob's deps, status and output. "
                        "action=diagnostics: the EXACT Settings diagnostics report "
                        "(same collector, no duplicate checks) with file/field/panel/"
                        "session/model isolation; filter with `code` or `source`. "
                        "action=trace: what the HARNESS did in a session — every gate it "
                        "fired with its count, the context it spent injecting them, and "
                        "the replies the model repeated (the loop signature). Use it to "
                        "find WASTED TURNS, which a transcript alone hides. "
                        "action=failures: the FAILURE REGISTER — failed tool calls "
                        "across the live sessions, grouped by tool and normalized "
                        "error class, labelled into families with a severity, the fix "
                        "and, when one exists, the check that proves it. Use it to see "
                        "what keeps breaking instead of debugging one turn at a time. "
                        "Read-only, always safe, no external dependency."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["info", "diagnose", "logs", "context", "tools",
                                "diagnostics", "failures", "sj", "trace", "timeline"],
                       "description": "what to report (default: info)"},
            "session": {"type": "string",
                        "description": "session id for action=logs|context|diagnostics|sj|trace|timeline (default: this run's session)"},
            "job": {"type": "string",
                    "description": "action=sj: one Session Job id (e.g. 'SJ1'); omit for every job of the session"},
            "limit": {"type": "integer", "description": "max rows for action=logs (default 100), action=diagnostics (default 50) or action=timeline (default 300)"},
            "kind": {"type": "string", "description": "event kind filter for action=logs or action=timeline"},
            # Round 60: `self.failures` reads `since` (the register's window); the
            # namespace did not declare it, so the canonical `self.failures` schema
            # advertised `limit` alone and every windowed read was answered with
            # "unknown argument 'since' — self.failures accepts: limit".
            "since": {"description": ("action=failures: only count failures at or "
                                      "after this window — an ISO date/time or an "
                                      "epoch; omit for all time")},
            "model": {"type": "string",
                      "description": "action=diagnostics: model ref to validate"},
            "code": {"type": "string",
                     "description": "action=diagnostics: exact issue code filter, e.g. 'provider.auth_rejected'"},
            "source": {"type": "string",
                       "description": "action=diagnostics: case-insensitive source filter, e.g. 'openrouter'"},
            "tool": {"type": "string",
                     "description": ("action=tools: exact tool name, e.g. 'fs.read' — "
                                     "returns its FULL input schema")},
            "query": {"type": "string",
                      "description": ("action=tools: substring filter over name + "
                                      "description, e.g. 'pdf' or 'read'")},
            "scope": {"type": "string",
                      "enum": ["tools", "skills", "plugins", "all"],
                      "description": ("action=tools: which library to search — "
                                      "'tools' (default: native + MCP), 'skills', "
                                      "'plugins', or 'all' for ONE ranked answer "
                                      "across every library")},
            "semantic": {"type": "boolean",
                         "description": ("action=tools: true adds the SEMANTIC half "
                                         "(cosine over each tool's name+description), "
                                         "blended with the keyword score — a HYBRID "
                                         "rank; omit for auto, used only when the "
                                         "embedding backend is already warm (a search "
                                         "never pays the model load); false is "
                                         "keyword-only")},
            # 2026-12-28: `self.timeline` reads `errors_only` (the warning/error/
            # tool-failure view of the run journal); the namespace must declare
            # every field the handler reads, or the canonical schema drops it and
            # the shape checker answers a real argument as unknown (round 60).
            "errors_only": {"type": "boolean",
                            "description": ("action=timeline: only the warning/error/"
                                            "tool-failure rows of the run journal "
                                            "(default false: the whole timeline)")},
        },
    },
    "reconcile": {
        "description": ("Recover a stalled/abandoned session: close any session "
                        "whose last turn is a `user` message with no reply (an "
                        "orphan left by a hard restart/crash) with an explicit "
                        "assistant notice, and release any todo left 'doing'. Safe "
                        "and idempotent. CALL IT WHEN a session looks stuck: its "
                        "last message is a user turn with no answer AND no turn is "
                        "running (check /api/chat/live — empty means nothing is "
                        "active). Pass `session` to fix just one session, or omit "
                        "it to sweep all."),
        "type": "object",
        "properties": {
            "session": {"type": "string",
                        "description": "optional: only this session id"},
        },
    },
    "skills": {
        "description": ("Agent skills registry: list available skills (from the "
                        "skills/ tree, SEARCH by keywords or hybrid (semantic:true "
                        "adds embeddings; auto when the backend is warm, so a search "
                        "never loads the model), read a full SKILL.md "
                        "to follow its instructions/entrypoint, INSTALL a new skill "
                        "(from a SKILL.md body or a .zip), audit the library, "
                        "or retire the machine-created skills that were never "
                        "opened — moved to skills/_retired/, never deleted, dry "
                        "run unless confirm=true. Prefer action=search (token-cheap) "
                        "over action=list, which returns the WHOLE library."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["list", "search", "read", "install", "audit", "retire"],
                       "default": "list"},
            "name": {"type": "string", "description": "skill name (action=read; folder name for action=install with content)"},
            "query": {"type": "string", "description": "keywords to find matching skills (action=search)"},
            "limit": {"type": "integer", "default": 10, "description": "max skills to return (action=search)"},
            "semantic": {"type": "boolean",
                         "description": ("action=search: true adds the semantic half "
                                         "(cosine over each skill's title+description), "
                                         "blended with the keyword score — a HYBRID "
                                         "rank; omit for auto — it is used only when "
                                         "the embedding backend is already warm, so a "
                                         "search never pays the model load; false is "
                                         "keyword-only")},
            "content": {"type": "string",
                        "description": "action=install: the full SKILL.md body (with content, `name` is required)"},
            "path": {"type": "string",
                     "description": "action=install: path to a .zip to install (alternative to content)"},
            "category": {"type": "string", "default": "created",
                         "description": "action=install: skills/<category>/<name> (default created)"},
            "overwrite": {"type": "boolean", "default": False,
                          "description": "action=install: replace an existing skill (zip form only)"},
            "confirm": {"type": "boolean", "default": False,
                        "description": ("action=retire: actually move the never-opened "
                                        "skills to skills/_retired/ (default: dry run, "
                                        "lists only)")},
            "days": {"type": "integer",
                     "description": ("action=retire: age threshold in days (default: "
                                     "skills_miner.retire_after_days, 14)")},
        },
    },
    "index": {
        "description": ("CODEBASE index for the CURRENT workspace (per path, like project "
                        "rules) — NOT global. action=search -> the top matching chunks as "
                        "path:line + a snippet, so you read the RIGHT code instead of scanning "
                        "the tree. action=reindex -> rebuild THIS workspace's index now. "
                        "action=status -> counts. Lexical (bm25) always; semantic when an "
                        "embedding model is set."),
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["search", "reindex", "status"],
                       "default": "search"},
            "query": {"type": "string", "description": "what to look for (action=search)"},
            "k": {"type": "integer", "default": 8, "description": "max results (action=search)"},
            "kind": {"type": "string", "enum": ["code", "doc"],
                     "description": "restrict to code or docs (action=search)"},
            "workspace": {"type": "string", "description": "workspace path (default: this session's workspace)"},
            "force": {"type": "boolean", "default": False, "description": "force a full rebuild (action=reindex)"},
        },
    },
    "knowledge": {
        "description": ("Knowledge has shared notebooks and a private notebook for this chat. "
                        "Binary documents attached through Chat > Attach files are auto-indexed "
                        "once into the session notebook. `list_notebooks` shows shared notebooks "
                        "and only this chat's session notebook. `search` returns full matching "
                        "chunks from the session first, then shared notebooks; use `read_source` "
                        "to read the full extracted document (bounded by `max_chars`). Do NOT "
                        "call `add_source` for an attached path again. Without an explicit "
                        "notebook, add_source/add_text/import target this session; name a "
                        "notebook explicitly to add shared content. "
                        "action=list_notebooks | create_notebook | add_source | add_text | "
                        "search | read_source | discover (web search -> candidate URLs) | "
                        "import (URLs -> a notebook) | status."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["search", "read_source", "list_notebooks", "create_notebook",
                                "add_source", "add_text", "discover", "import", "status"],
                       "default": "search"},
            "notebook": {"type": "string",
                         "description": "notebook ID or exact name from list_notebooks; omit to use this session"},
            "session": {"type": "string",
                        "description": "optional assertion only; must match the current chat session"},
            "name": {"type": "string", "description": "notebook name (action=create_notebook)"},
            "query": {"type": "string", "description": "search text / discovery query"},
            "ref": {"type": "string",
                    "description": "exact indexed source path or source id (action=read_source)"},
            "max_chars": {"type": "integer", "default": 20000,
                          "description": "maximum extracted source chars to return (action=read_source; capped at 50000)"},
            "refs": {"type": "string", "description": "one new URL/path per line; existing session paths are skipped"},
            "url": {"type": "string", "description": "one source URL (action=add_source)"},
            "title": {"type": "string", "description": "note title (action=add_text)"},
            "text": {"type": "string", "description": "pasted note body (action=add_text)"},
            "content": {"type": "string", "description": "alias for text (action=add_text)"},
            "urls": {"type": "array", "items": {"type": "string"}, "description": "URLs (action=import)"},
            "k": {"type": "integer", "default": 8, "description": "max results (action=search)"},
            "n": {"type": "integer", "default": 5, "description": "max web hits (action=discover)"},
        },
    },
    "docs": {
        "description": ("Write a REVIEWED plan or spec document for a session and lock it "
                        "until the OPERATOR approves it. action=plan -> one markdown plan "
                        "under .longrun/documents/plans/; action=spec -> spec.md + tasks.md "
                        "+ checklist.md under .longrun/documents/specs/<slug>/; "
                        "action=status -> the document attached to a session (path, "
                        "status, plan_mode). The planner is a separate model call with no "
                        "tools: pass `context` with what you already read. Omit `session` "
                        "for this chat; another session must be one of your direct "
                        "reports. Approval, rejection and unlock are the operator's acts "
                        "and are NOT available here."),
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["plan", "spec", "status"],
                       "default": "status"},
            "prompt": {"type": "string",
                       "description": "the request the document answers (required for plan/spec)"},
            "session": {"type": "string",
                        "description": ("target session id, A-id or name; omit for this "
                                        "session; another session must be a direct report")},
            "context": {"type": "string",
                        "description": ("notes from your own reading, passed to the "
                                        "planner (bounded, marked unverified)")},
        },
    },
    "sessions": {
        "description": ("Inspect OTHER sessions' chats to understand why a "
                        "teammate (e.g. 'coder 1') is failing, and help it. "
                        "action=list -> sessions with agent name, title, age, "
                        "running. action=read -> one session's FULL transcript: "
                        "messages, tool calls + results, harness "
                        "injections, in order. action=send -> asynchronously message "
                        "another session (session|to + message|text); it steers a "
                        "running peer or starts a turn for an idle peer, then returns "
                        "a message_id. Pass idempotency_key to make a retried send "
                        "return that same message_id (idempotent=true) instead of "
                        "delivering the text twice. Continue other work. action=wait with that id "
                        "waits for the peer turn to finish and returns its reply; "
                        "action=read can inspect the live transcript meanwhile. "
                        "action=goal -> give the target a DURABLE objective: it "
                        "delivers `/goal <objective>` into that session, so its next "
                        "turn runs the same evidence-backed goal loop the operator's "
                        "/goal command starts (objective|message|text + session|to). "
                        "action=stop -> HARD abort the target's LIVE run immediately "
                        "(its in-flight turn and any background run of that session): "
                        "a coordinator may stop any agent below it, any level down; "
                        "never upward-sideways. "
                        "action=compact / action=reset -> free a session's context. "
                        "action=card -> dereference ONE recorded tool call by the "
                        "#handle the compacted manifest prints. "
                        "action=counterfactual -> change ONE fact of that recorded "
                        "call, re-run it (both sides must be a pure read) and report "
                        "whether the observation moved: the causal answer to 'why did "
                        "this step fail', instead of a correlation. "
                        "action=model_counterfactual -> replace ONE message of the "
                        "STORED transcript (an observation or a nudge), re-ask the "
                        "model with the same transcript+system prompt and report "
                        "whether its NEXT action changed. Nothing executes — usable "
                        "even when the step under test was a write. "
                        "action=counterfactual_chain -> score a CHAIN of recorded "
                        "steps (a list of {handle, change}): each is replayed like a "
                        "single counterfactual and the ranking names the step that "
                        "alone flips the outcome, or says the trace has no single "
                        "cause. Bounded (max 12 steps). "
                        "Your OWN session is always readable (and compactable / "
                        "resettable); you cannot message yourself. ANY OTHER session "
                        "must be in your team or on your reporting line in either "
                        "direction (down to your subtree, up to your manager chain); "
                        "the Architect is reachable only by a team's top leader "
                        "(has >=1 direct report and no manager sharing its team; "
                        "an explicit allow_architect grant/revoke still wins). "
                        "Never sideways across teams. "
                        "compact shrinks the transcript (force=true bypasses the "
                        "threshold when the operator asked), reset wipes messages, "
                        "tool cards and injects and aborts a running turn."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["list", "read", "peek", "lifecycle", "send", "wait",
                                "goal", "stop", "compact", "reset", "reset_all",
                                "thread_hide",
                                "card", "counterfactual", "model_counterfactual",
                                "counterfactual_chain"],
                       "default": "list"},
            "session": {"type": "string",
                        "description": ("the target agent's NAME exactly as "
                                        "action=list writes it (e.g. 'coder 1'), its "
                                        "A-id (e.g. 'A48'), or the raw session id — all "
                                        "three work, for any session the description's "
                                        "rule allows")},
            "to": {"type": "string",
                   "description": "alias for session (action=send|compact|reset)"},
            "message": {"type": "string",
                        "description": "text delivered to the peer (action=send)"},
            "text": {"type": "string",
                     "description": "alias for message (action=send|goal)"},
            "objective": {"type": "string",
                          "description": ("action=goal: the durable objective text "
                                          "delivered as `/goal <objective>` to the "
                                          "target (alias for message)")},
            "force": {"type": "boolean", "default": False,
                      "description": ("action=compact only: compact even below the "
                                      "policy threshold. Use it when the operator "
                                      "explicitly asked to free context; it is "
                                      "destructive and irreversible.")},
            "idempotency_key": {
                "type": "string",
                "description": ("action=send only: retry-safe key. Sending again to the "
                                "SAME session with the same key returns the original "
                                "message_id with idempotent=true instead of delivering the "
                                "text twice."),
            },
            "job": {"type": "string",
                    "description": ("action=send only: the job whose subjob `subjob` names, "
                                    "when this hand-off IS a subjob dispatch. With `subjob`, "
                                    "a redelivery of an OPEN subjob is a no-op "
                                    "(job.subjob.duplicate) that never preempts its running "
                                    "turn — the sender waits on the original message_id.")},
            "subjob": {"type": "string",
                       "description": ("action=send only: the subjob id this message "
                                       "delivers. The unit (job, subjob, attempt) is the "
                                       "delivery idempotency key, independent of the text.")},
            "attempt": {"type": "integer",
                        "description": ("action=send only: attempt number of the subjob unit "
                                        "(default 1); a new attempt is a new unit.")},
            "message_id": {"type": "string",
                           "description": "message_id returned by action=send (action=wait)"},
            "handle": {"type": "string",
                       "description": ("action=card|counterfactual: the #handle of ONE "
                                       "recorded tool call (the manifest prints it, "
                                       "`sessions tree` lists the ids)")},
            "change": {"type": "object",
                       "description": ("action=counterfactual: the ONE argument to "
                                       "change, e.g. {\"path\": \"other.py\"} or "
                                       "{\"command\": \"cat other.py\"}. Both the "
                                       "recorded call and the change must be a pure "
                                       "read — a write is refused, not replayed")},
            "wait": {"type": "boolean", "default": True,
                     "description": "action=counterfactual: wait for the replay to finish"},
            "index": {"type": "integer",
                      "description": ("action=model_counterfactual: the 0-based "
                                      "position of the message to replace in the "
                                      "stored transcript, printed as `#N` by "
                                      "action=read (-1 = the last message). It "
                                      "must be a USER message (an observation/nudge) "
                                      "followed by an assistant action.")},
            "model": {"type": "string",
                      "description": ("action=model_counterfactual: model to re-ask; "
                                      "defaults to the session's own model, which is "
                                      "what makes the comparison meaningful")},
            "steps": {"type": "array",
                      "description": ("action=counterfactual_chain: the CHAIN to "
                                      "score — a list of {\"handle\": \"#h\", "
                                      "\"change\": {\"path\": \"x\"}} entries, one "
                                      "per recorded step. At most 12.")},
            "timeout_secs": {"type": "integer", "minimum": 0, "maximum": 900,
                             "default": 180,
                             "description": "maximum wait; 0 checks once, then retry with the same id"},
            "query": {"type": "string",
                      "description": "filter by agent name/title/id (action=list)"},
            "limit": {"type": "integer", "default": 30,
                      "description": "max transcript entries (action=read)"},
            "tail": {"type": "boolean", "default": False,
                     "description": "read the LAST <limit> entries (action=read)"},
        },
        "required": [],
        "subject": "session",
    },
    "workspace": {
        "description": ("Set the working FOLDER of an agent and, with scope=subtree, "
                        "of every agent BELOW it in the org chart — every level, so an "
                        "intermediate orchestrator's reports are re-rooted too. The "
                        "change lands on BOTH the agent record and its session, which "
                        "means the next turn and every tool really run in the new "
                        "folder. A caller may only re-root itself or a subordinate "
                        "(the harness supervisor may target anyone). Omit `agent` to "
                        "target the calling session."),
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["set"], "default": "set"},
            "agent": {"type": "string",
                      "description": ("target agent ID ('A3'), session ID, or agent "
                                      "name (default: this session)")},
            "workspace": {"type": "string",
                          "description": ("folder path (absolute, or ~-relative); "
                                          "created when missing")},
            "scope": {"type": "string", "enum": ["self", "subtree"], "default": "self",
                      "description": ("self = this agent only; subtree = the agent AND "
                                      "every report below it, at every level")},
            "create": {"type": "boolean", "default": True,
                       "description": ("create the folder when it does not exist "
                                       "(false = require an existing folder)")},
        },
        "required": ["workspace"],
        "subject": "workspace",
    },
    "chapters": {
        "description": ("THIS session's THREAD — every chat GROUP in order (task = a "
                        "todo node; turn = 'Turn.N' chat with no todo behind it). "
                        "list -> the ordered outline (ids, ranges, previews) WITH each "
                        "group's JUSTIFICATION (a todo's evidence / a turn group's "
                        "summary), so you can recall WHY even after many compactions; "
                        "untitled -> a compact batch of TURN groups missing a title "
                        "(IDs + short request/context previews; title these, then repeat "
                        "until it returns none; use this instead of list to name all groups); "
                        "an unnamed TURN group is flagged [UNTITLED] in the list so you "
                        "can find every one that still needs a name; "
                        "read id=<gN> -> a group's full record; title id=<gN> "
                        "title=\"…\" summary=\"…\" -> name a TURN group (it is a user "
                        "request + its answer, so title it with a 3-7 word SUMMARY of "
                        "the ask — a paraphrase in the configured OUTPUT LANGUAGE "
                        "(Settings ▸ Harness; `auto`, the default, follows the request's "
                        "own language, while a set name like English/Italian PINS every "
                        "label; a project rule that names a language wins), never a copy "
                        "of the request text, no \"request to\" prefix, and no copied "
                        "trailing confirmation — and give a one-line summary). "
                        "Read-only except title."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["list", "untitled", "read", "title"], "default": "list"},
            "id": {"type": "string", "description": "group id (gN) for read/title"},
            "title": {"type": "string", "description": "new title (action=title)"},
            "summary": {"type": "string",
                        "description": "one-line justification for a turn group (action=title)"},
            "limit": {"type": "integer", "default": 8,
                      "description": "max results for action=untitled (1-16)"},
            "session": {"type": "string",
                        "description": "session id (default: this run's session)"},
        },
        "required": [],
        "subject": "id",
    },
    "context": {
        "description": ("THIS session's context meter + compaction, and reversible "
                        "curation of its own tool results (ITER-01/R162, "
                        "arXiv:2610.10590). "
                        "action=status -> tokens/budget/pct + over_threshold flag, "
                        "plus the FULL context breakdown (the same data the WebUI "
                        "Context panel shows): per-category totals and per-item "
                        "entries {label, count, tokens, pct} for rules, files, "
                        "skills, web results and grouped tool output, every list "
                        "sorted by tokens descending — what is filling the context, "
                        "by type and by item. "
                        "action=compact -> compaction now (summarizer model, merges "
                        "old turns into one summary). It REFUSES below the policy "
                        "trigger; pass force=true only when the user explicitly asked "
                        "to compact early. The harness auto-compacts at the trigger %. "
                        "action=apply -> archive the payload of each named tool card "
                        "and replace its body with a short note IN PLACE (the batch is "
                        "validated whole: one unknown, duplicate or already-curated "
                        "target refuses every change). action=recover -> return an "
                        "archived payload as a NEW result without re-running the tool. "
                        "action=list -> what this session has curated. Only tool "
                        "results are selectable; user, system and assistant messages "
                        "are not. "
                        "action=grep -> regex recall over the session's append-only "
                        "plain-text history log (round 163, arXiv:2611.25123): matches "
                        "in chronological order with their original line numbers and "
                        "surrounding context, paginated; action=count returns only the "
                        "number of matching lines. This is how a detail that compaction "
                        "summarised away is recovered exactly, with no index. "
                        "`session` defaults to this run's session (always allowed). "
                        "Naming ANOTHER one requires it to be BELOW you in the "
                        "reporting line (any level, same team); compacting another "
                        "session is a team operation and is refused upward or sideways."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["status", "compact", "apply", "recover", "list",
                                "grep", "count"],
                       "default": "status"},
            "session": {"type": "string",
                        "description": "session id (default: this run's session)"},
            "force": {"type": "boolean", "default": False,
                      "description": "compact even below the policy trigger (only on "
                                     "an explicit user request)"},
            "targets": {"type": "array",
                        "description": ("action=apply: [{card, note}] — `card` is a "
                                        "tool-card handle, `note` the short replacement"),
                        "items": {"type": "object",
                                  "properties": {"card": {"type": "string"},
                                                 "note": {"type": "string"}},
                                  "required": ["card", "note"]}},
            "ref": {"type": "string",
                    "description": "action=recover: the card handle that was archived"},
            "pattern": {"type": "string",
                        "description": ("action=grep|count: a regular expression "
                                        "(case-insensitive by default) searched over "
                                        "the history log")},
            "context_lines": {"type": "integer", "default": 2,
                              "description": "action=grep: lines kept around each match"},
            "page": {"type": "integer", "default": 1,
                     "description": "action=grep: 1-based page of matches"},
            "page_size": {"type": "integer", "default": 20,
                          "description": "action=grep: matches per page (max 100)"},
            "max_matches": {"type": "integer", "default": 500,
                            "description": "action=grep|count: scan ceiling"},
            "ignore_case": {"type": "boolean", "default": True,
                            "description": "action=grep|count: case-insensitive regex"},
        },
        "required": [],
        "subject": "action",
    },
    "memory": {
        "description": ("Persistent memory across sessions. action=store saves a "
                        "durable fact/preference/decision (ttl_secs expires it; "
                        "source=provenance); action=recall searches; action=recent "
                        "lists newest; action=invalidate tombstones a wrong/outdated "
                        "memory (target=id|query) so recall stops surfacing it; "
                        "action=supersede invalidates AND links the replacement "
                        "(superseded_by=replacement id) so the correction chain is "
                        "visible; action=restore re-admits a tombstoned memory "
                        "(target=id — the full history is kept); "
                        "action=forget TRULY deletes it (target=id, or query as a "
                        "case-insensitive LITERAL substring; nothing else is "
                        "touched); "
                        "action=purge drops invalidated/expired records; "
                        "action=hygiene enforces the per-kind record budget on the "
                        "kinds the harness writes itself (the excess is superseded, "
                        "lowest value first — a dry run unless confirm=true); "
                        "action=health reports counts; action=integrity runs ONE pure "
                        "memory-integrity analyzer over a caller-supplied `payload` "
                        "(read-only — nothing is stored). "
                        "action=core reads / set_core "
                        "rewrites / clear_core clears the always-visible CORE block. Relevant memories are "
                        "also auto-injected each turn, so store what's worth keeping."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["store", "recall", "recent", "core", "set_core",
                                "clear_core", "invalidate", "supersede", "restore",
                                "forget", "purge", "health", "hygiene", "integrity"],
                       "default": "recall",
                       "description": "what to do (default: recall = search)"},
            "content": {"type": "string", "description": "text to save (action=store)"},
            "query": {"type": "string", "description": "what to look for (recall/invalidate/forget)"},
            "kind": {"type": "string", "description": "optional category filter"},
            "limit": {"type": "integer", "default": 5,
                      "description": "max records to return (default 5)"},
            "source": {"type": "string", "description": "provenance tag (store)"},
            "ttl_secs": {"type": "number", "description": "optional lifetime in seconds (store)"},
            "target": {"type": "string", "description": "memory id to retire or delete"},
            "superseded_by": {"type": "string",
                              "description": "id of the REPLACING record (action=supersede)"},
            "reason": {"type": "string", "description": "why it's retired (action=invalidate)"},
            "include_invalid": {"type": "boolean", "description": "also return expired/invalidated (action=recall)"},
            "confirm": {"type": "boolean", "default": False,
                        "description": "action=hygiene: actually retire the excess (default false = dry run)"},
            "semantic": {"type": "boolean", "default": False,
                         "description": "use semantic embedding search (action=recall; default false uses keyword search)"},
            "mode": {"type": "string",
                     "enum": ["ledger", "boundary", "conflicts", "surface"],
                     "default": "conflicts",
                     "description": "which analyzer (action=integrity): ledger|boundary|conflicts|surface"},
            "payload": {"type": "object",
                        "description": ("action=integrity: the corpus for the chosen mode — "
                                        "ledger{claims,forgets,queries}, boundary{reads,expected_epoch}, "
                                        "conflicts{claims,cap}, surface{hits,budget}")},
        },
        "required": [],
        "subject": "action",
    },
    "improve": {
        "description": ("Self-improvement. propose registers a rule/skill proposal; "
                        "mine/evolve/verify/promote drive the self-evolving skill "
                        "miner; abstract names the capability a mined sequence IS "
                        "before it becomes code; forge turns a mined sequence into a "
                        "tested Matrix tool; review audits THE WHOLE backlog "
                        "(proposals + distilled lessons) with an LLM against the "
                        "current codebase and reports keep/implemented/obsolete/"
                        "update/conflict for each artifact; scan proposes routines "
                        "from your own sessions (created disabled); ledger verifies "
                        "the hash chain of the improvement record itself (pass "
                        "repair=true to complete a trim a crash interrupted); "
                        "repairs turns the FAILURE REGISTER into one draft per "
                        "measured issue (evidence, remedy and the check that proves "
                        "it) — it drafts only and changes nothing; repair-fixed "
                        "records the commit that applied a drafted repair, so the "
                        "next read says resolved or still open; discard MOVES one "
                        "mined draft out of the store (never deletes it); capability reports "
                        "which promotions NO outside benchmark has measured yet; "
                        "measure attaches one external measurement to a promotion "
                        "(value = the number, reference = the published run)."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["propose", "mine", "evolve", "verify", "promote",
                                "forge", "abstract", "discard", "review", "review_apply", "scan", "ledger",
                                "repairs", "repair-fixed", "capability", "measure",
                                "backlog"],
                       "default": "propose"},
            "scope": {"type": "string",
                      "enum": ["skill", "project", "global", "mine", "review", "scan"],
                      "description": ("what the proposal targets: skill | project | "
                                      "global | mine (distilled lessons) | review | "
                                      "scan (propose routines from your own sessions)")},
            "content": {"type": "string",
                        "description": "the proposed rule/skill text (action=propose)"},
            "path": {"type": "string",
                     "description": ("draft folder: the proposal folder for "
                                     "verify/promote/forge, or the mined draft a "
                                     "skill proposal would install")},
            "name": {"type": "string",
                     "description": ("forge: the Matrix tool namespace to create "
                                     "(default: learned_<slug of the sequence>)")},
            "reason": {"type": "string",
                       "description": "why this proposal exists (action=propose)"},
            "supersede": {"type": "boolean",
                          "description": ("promote: replace an installed skill of the "
                                          "same name — the old one is retired to "
                                          "skills/_retired/ (never deleted) and the "
                                          "replacement is recorded. Default false: a "
                                          "promote that collides is refused")},
            "limit": {"type": "integer",
                      "description": "review: how many artifacts to audit (max 60)"},
            # Round 60 precedent (min_severity): a subtool may only carry a
            # field the namespace declares. review_apply reads min_confidence,
            # so the declaration is what was missing (3fd4232fc175 B6).
            "min_confidence": {"type": "number",
                               "description": "review_apply: only apply verdicts with confidence >= this (default 0.7)"},
            # Round 60: `repairs` and `failures` READ these two, and
            # `_SUBTOOL_FIELDS` already listed them — but the namespace declared
            # neither, so the canonical schema (`improve.repairs`,
            # `self.failures`) advertised `limit` alone and the shape checker
            # answered a REAL argument with "unknown argument 'min_severity' —
            # improve.repairs accepts: limit" (measured: 5 + 2 + 3 firings in the
            # unknown-argument ledger). A subtool may only carry a field the
            # namespace declares, so the declaration is what was missing.
            "min_severity": {"type": "string",
                             "enum": ["info", "warning", "error"],
                             "description": ("repairs: the lowest severity to draft "
                                             "for (default warning; info drafts "
                                             "everything)")},
            "since": {"description": ("repairs / failures: only count events at or "
                                      "after this window — an ISO date/time "
                                      "(2026-11-18, 2026-11-18T09:30) or an epoch; "
                                      "omit for all time")},
            "model": {"type": "string",
                      "description": "review: model ref (default: routing role "
                                     "'reviewer', then the general default)"},
            "agent": {"type": "string",
                      "description": ("scan: agent id that would own a proposed "
                                      "routine (default: the first designated agent)")},
            "repair": {"type": "boolean",
                       "description": ("ledger: complete a trim that a crash "
                                       "interrupted. Refused for any other "
                                       "inconsistency — that is evidence")},
            # Round 34: closing a repair draft. The commit is required, because a
            # record nobody can retrace is not a record.
            "issue": {"type": "string",
                      "description": ("repair-fixed: the drafted issue id, e.g. "
                                      "fail-shell-exec-timeout (the folder name "
                                      "`improve repairs` printed)")},
            "commit": {"type": "string",
                       "description": ("repair-fixed: the commit that applied the "
                                       "fix; the draft's class is counted only in "
                                       "sessions written after it")},
            "when": {"type": "string",
                     "description": ("repair-fixed: the moment the fix landed (ISO "
                                     "date/time or epoch) when it is not now — a "
                                     "commit from last week must not be recorded as "
                                     "today, or the window hides the evidence that "
                                     "followed it")},
            "note": {"type": "string",
                     "description": "repair-fixed: one line on what the fix was"},
            # verify: the INCUMBENT's per-case counts (`verify` run on the artifact
            # being replaced), which turn the promotion gate into a paired test.
            "baseline_counts": {"type": "object",
                                "description": ("verify: the incumbent's per-case "
                                                "{passes, runs} counts; promotion then "
                                                "needs a credible PAIRED win, not just "
                                                "a non-regression")},
            # measure: attach ONE external benchmark result to a promotion.
            "benchmark": {"type": "string",
                          "description": "measure: the benchmark/suite name"},
            "metric": {"type": "string",
                       "description": "measure: the metric the value is in (e.g. pass@1)"},
            "value": {"description": "measure: the measured number"},
            "reference": {"type": "string",
                          "description": ("measure: the published run the number comes "
                                          "from (URL or report path)")},
            "date": {"type": "string",
                     "description": ("measure: the measurement's date (ISO); the run's "
                                     "own date when it is not now")},
        },
        "required": ["action", "scope"],
    },
    "web": {
        "description": ("Public-internet access (JAG-83). action=search runs a web "
                        "search and returns hits with stable [wN] ids (Tavily or "
                        "Brave when a key is configured, else keyless DuckDuckGo, "
                        "then Bing). Pass `queries` (2–4) to run several queries in "
                        "parallel in ONE call for a broad question; optional `days`, "
                        "`include_domains`, `exclude_domains`, "
                        "`search_depth=advanced` (Tavily). action=fetch downloads a "
                        "URL (or `urls`, up to 5, in one call) and returns readable "
                        "text via r.jina.ai, else direct HTML->text. "
                        "action=deep_search is DEEP WEB RESEARCH for a broad question: "
                        "it plans several rounds, searches, reads the pages, and "
                        "returns the sources it read plus a cited summary (imported "
                        "into a knowledge notebook). Reach for it instead of running "
                        "search+fetch by hand when one question needs several pages. "
                        "Cite the sources you actually used."),
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["search", "fetch", "deep_search"],
                       "default": "search"},
            "query": {"type": "string", "description": "search query (action=search)"},
            "queries": {"type": "array", "items": {"type": "string"},
                        "description": ("2–4 search queries run in ONE call, in parallel "
                                        "(action=search)")},
            "url": {"type": "string", "description": "page URL (action=fetch)"},
            "urls": {"type": "array", "items": {"type": "string"},
                     "description": ("up to 5 page URLs fetched in ONE call "
                                     "(action=fetch)")},
            "max_results": {"type": "integer", "default": 5,
                            "description": "hits per query (action=search, 1–10, default 5)"},
            "max_total": {"type": "integer", "default": 15,
                          "description": ("cap on merged hits across queries "
                                          "(action=search, 1–30, default 15)")},
            "days": {"type": "integer",
                     "description": "only results from the last N days (action=search)"},
            "include_domains": {"type": "array", "items": {"type": "string"},
                                "description": "restrict to these domains (action=search)"},
            "exclude_domains": {"type": "array", "items": {"type": "string"},
                                "description": "drop these domains (action=search)"},
            "search_depth": {"type": "string", "enum": ["basic", "advanced"],
                             "description": ("Tavily depth; advanced is slower and "
                                             "costs more (action=search)")},
            "max_bytes": {"type": "integer", "default": 16384,
                          "description": ("cap on returned page text, per URL "
                                          "(action=fetch, default 16384)")},
            "depth": {"type": "string", "enum": ["shallow", "medium", "deep"],
                      "default": "medium",
                      "description": ("how hard to dig (action=deep_search): shallow=1 "
                                      "round, medium=2, deep=3 rounds of search+read")},
            "notebook": {"type": "string", "default": "default",
                         "description": ("knowledge notebook that receives the sources "
                                         "(action=deep_search, default 'default')")},
            "max_rounds": {"type": "integer", "default": 4,
                           "description": ("cap on search+read rounds "
                                           "(action=deep_search, default 4)")},
        },
        "required": [],
        "subject": "query",
    },
    "diff": {
        "description": ("Compare two files or two texts and return a unified diff "
                        "(stdlib difflib). action=files compares two paths (honouring "
                        "the read roots); action=text compares two strings. Read-only."),
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["files", "text"], "default": "files"},
            "a": {"type": "string", "description": "first file path (action=files)"},
            "b": {"type": "string", "description": "second file path (action=files)"},
            "text_a": {"type": "string", "description": "first text (action=text)"},
            "text_b": {"type": "string", "description": "second text (action=text)"},
            "context": {"type": "integer", "default": 3,
                        "description": "unified-diff context lines (default 3)"},
        },
        "required": [],
        "subject": "a",
    },
    # --- JAG-426: baseline tools every standard harness ships -----------------
    "python": {
        "description": ("Execute a Python snippet in the sandbox and return its "
                        "stdout/stderr + exit code (a REPL substitute; no host "
                        "filesystem beyond the sandbox workspace)."),
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "the Python source to run"},
            "timeout_secs": {"type": "integer", "minimum": 1, "maximum": 3600,
                             "description": "optional timeout override (1-3600 seconds)"},
        },
        "required": ["code"],
        "subject": "code",
    },
    "process": {
        "description": ("List running processes (pid, RSS, cmdline) or send SIGTERM "
                        "to one. action=list (optional `match` substring + `limit`); "
                        "action=kill requires `pid`. Never signals pid<=1 or the harness."),
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "kill"], "default": "list"},
            "match": {"type": "string", "description": "cmdline substring filter (action=list)"},
            "limit": {"type": "integer", "default": 40,
                      "description": "max rows to return (default 40)"},
            "pid": {"type": "integer", "description": "target pid (action=kill)"},
        },
        "required": [],
        "subject": "action",
    },
    "glob": {
        "description": ("List files matching a glob pattern under an allowed root "
                        "(read-only, capped). e.g. {\"pattern\": \"**/*.py\", \"root\": \".\"}."),
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "glob pattern (supports **)"},
            "root": {"type": "string", "description": "directory to search (default: the workspace/repo)"},
            "limit": {"type": "integer", "default": 200,
                      "description": "max paths to return (default 200)"},
        },
        "required": ["pattern"],
        "subject": "pattern",
    },
    "human": {
        "description": (
            "Ask the OPERATOR to decide, or FLAG a problem that needs the "
            "operator before you continue. This is the ONLY way a HUMAN IN THE "
            "LOOP card is raised: the harness never opens one on its own. Use "
            "it when the work genuinely cannot continue without a choice only "
            "the human can make (a blocked plan, a missing "
            "credential/instruction, two valid directions) — or to flag, "
            "instead of finishing silently, a problem only the operator can "
            "resolve before you continue: an instruction that conflicts with "
            "another, is unlawful, or cannot legitimately be completed, a "
            "risk you have noticed, or a blocker only the operator can clear. "
            "Phrase the flag as a question ending in '?'. The turn ends with "
            "the card; do not use it to report progress or to hand back work "
            "you can finish yourself."),
        "type": "object",
        "properties": {
            "question": {"type": "string",
                         "description": "the decision or flag you need answered, "
                                        "in one sentence ending in '?'"},
            "steps": {"type": "array", "items": {"type": "string"},
                      "description": "the steps awaiting that decision (id + label); "
                                     "defaults to the plan's open steps"},
            "options": {"type": "array", "items": {"type": "string"},
                        "description": "the choices the operator should see"},
        },
        "required": ["question"],
        "subject": "question",
    },
    "matrix": {
        "description": ("Self-evolving Matrix suite (code in src/Matrix, runtime in the matrix "
                        "dir from `matrix.status.matrix_dot`; `.Matrix` is its legacy name). "
                        "Full tool lifecycle: "
                        "scaffold -> edit the generated schema/description -> hotload -> "
                        "test -> verify_target -> promote_to_nucleous, or remove to uninstall. "
                        "Actions: status | seams | scaffold | remove | hotload | "
                        "enable/disable | checkpoint_save/checkpoint_rollback (slot 1..3) | "
                        "git_commit/git_log/git_diff/git_reset/git_push (the zone's own git "
                        "repo) | "
                        "test/clean_trash (matrix trash dir) | webui_init/webui_reset."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["status", "seams", "scaffold", "remove", "hotload", "enable", "disable",
                                "checkpoint_save", "checkpoint_rollback",
                                "git_commit", "git_log", "git_diff", "git_reset", "git_push",
                                "test", "clean_trash", "webui_init", "webui_reset",
                                "verify_target", "promote_to_nucleous", "load_module"],
                       "default": "status"},
            "description": {"type": "string", "description": "for matrix.scaffold: one sentence stating exactly what the artifact does"},
            "slot": {"type": "integer", "description": "checkpoint slot (1, 2, or 3)"},
            "label": {"type": "string", "description": "checkpoint label (action=checkpoint_save)"},
            "message": {"type": "string", "description": "commit message (action=git_commit)"},
            "rev": {"type": "string", "description": "git revision (action=git_diff|git_reset)"},
            "remote": {"type": "string", "description": "git remote to push to (action=git_push, default origin)"},
            "script": {"type": "string", "description": "script filename in the matrix trash dir (action=test)"},
            "code": {"type": "string", "description": "optional Python code to write & run in the matrix trash dir (action=test)"},
            "target": {"type": "string", "description": "target tested e.g. 'tool:foo' or 'hook:plan' (action=test)"},
            "kind": {"type": "string", "enum": ["tool", "hook", "module", "skill", "rule", "webui"],
                     "description": "artifact kind to remove, verify, or promote"},
            "name": {"type": "string", "description": "artifact name (tool namespace or <ns>.<subtool>); required for remove/verify/promote"},
            "install_deps": {"type": "array", "items": {"type": "string"},
                             "description": "pip packages to install in .Matrix/venv (action=test)"},
            "timeout_secs": {"type": "integer", "minimum": 1, "maximum": 3600,
                             "default": 60,
                             "description": "command timeout in seconds (1-3600, default 60)"},
            "limit": {"type": "integer", "default": 20,
                      "description": "maximum commits to return (action=git_log)"},
            "keep_recent": {"type": "integer", "default": 0,
                            "description": "keep only the N most recent artifacts (0 = keep all)"},
        },
        "required": [],
        "subject": "action",
    },
    # 2026-11-15: `restart` is a HARNESS lifecycle action, not a Matrix artifact
    # operation — it kills every running turn in every session. It lived in
    # `matrix` only because Matrix built it first for its evolution loop, so the
    # Tools panel showed the whole suite description on a plain process restart.
    "harness": {
        "description": ("Harness lifecycle. `status` reports everything about ONE session "
                        "in a single deterministic read (identity, model, context "
                        "saturation vs the max context, plan, approvals, teams). `restart` "
                        "restarts the Longrun process and continues the calling session: the "
                        "service manager restarts the unit and boot resumes the parked turn. "
                        "Running turns drain and resume — a restart never kills a live turn, "
                        "so use restart only for a change that hotload cannot apply (promoted "
                        "Nucleous code). `reload` asks every open WebUI page to reload itself "
                        "(the brand menu's 'reload interface'): use it after a merge/restart "
                        "or a tool change instead of asking the operator to press F5. `graph` "
                        "reads the system's graph TOPOLOGY — the ONE "
                        "census of the execution graphs the architect's tools leave (agents, "
                        "teams, jobs + subjobs) — as a bounded card with a capped frontier. "
                        "`docsguard` re-resolves every link and heading anchor of the tracked "
                        "docs (README, AGENTS.md, docs/, .github/) and returns the findings. "
                        "`health` is the harness's own read-only health: gate yield, the "
                        "cycle's readiness, the failure register, the draft/repair stores and "
                        "the audit ledger's verdict."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["restart", "reload", "status", "graph", "docsguard", "health"],
                       "default": "restart"},
            "note": {"type": "string",
                     "description": "reload: a short reason shown to the operator"},
            "session": {"type": "string",
                        "description": "the session to report (status) or to continue after the restart (restart; default: the calling turn's session)"},
            "reason": {"type": "string", "description": "why the restart is needed"},
            "dry_run": {"type": "boolean", "default": False,
                        "description": "return the ticket a real restart would write and do not exit"},
            "force": {"type": "boolean", "default": False,
                      "description": "restart even when the running process already serves the checkout (not a code load; the idle-safe wait still applies)"},
        },
        "required": [],
        "subject": "action",
    },
    # 2026-12-05: ONE evolution controller via isolated git worktrees. `evolve` acts on
    # the ACTIVE WORKSPACE repo by DEFAULT (any codebase the agent is working in);
    # `self:true` targets the harness ITSELF (longrun), gated in CODE by the operator
    # switch `approvals.allow_nucleous_write`. The agent edits INSIDE the returned
    # worktree, `commit`s a recognisable message, `review`s, then `merge`s onto the
    # target repo's own branch. A conflict is HARMONISED in the worktree — `rebase` with
    # `resolve:true` leaves it OPEN, `continue` finishes it once the agent reconciles the
    # files, `abort` gives up. `master`/`main` are operator-only.
    "evolve": {
        "description": ("Evolve a codebase in ISOLATED git worktrees — the ONE control for "
                        "the change loop (create -> edit -> commit -> review -> merge -> "
                        "abandon), conflict HARMONISATION and the branch audit. By default it "
                        "acts on the ACTIVE WORKSPACE repo; `self:true` targets the harness "
                        "ITSELF (gated by `approvals.allow_nucleous_write`). The COMPLETE "
                        "workflow, the discipline (who merges, commit-your-own-work, notes, "
                        "audited `--no-ff` vs rebase, ALIVE/STOPPED/DIRTY worktrees) and the "
                        "`git.*`/`evolve.*` tool map live in the mandatory `gitevolve` SKILL, "
                        "always in your prompt — follow it; this schema only names the "
                        "actions. Actions: status | prepare | create | list | diff | commit | "
                        "review | overlaps | plan | rebase | continue | abort | merge | "
                        "abandon | rollback | restore_trunk | failure | ack-failure | "
                        "webuifailure | ack-webuifailure."),
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["status", "prepare", "create", "list", "diff", "commit",
                                "review", "overlaps", "plan", "rebase", "continue", "abort",
                                "merge", "abandon", "rollback", "restore_trunk", "failure",
                                "ack-failure",
                                "webuifailure", "ack-webuifailure"],
                       "default": "status"},
            "self": {"type": "boolean", "default": False,
                     "description": ("target the harness ITSELF (longrun) instead of the active "
                                     "workspace; SELF writes need the operator switch "
                                     "approvals.allow_nucleous_write")},
            "repo": {"type": "string",
                     "description": ("the git checkout to evolve for the DEFAULT target: an "
                                     "explicit path (ANY workspace, even outside the current "
                                     "one); omit to use the calling session's workspace")},
            "name": {"type": "string",
                     "description": "experiment name (letters, digits, ._-; the branch is evo/<name>)"},
            "base": {"type": "string",
                     "description": "create: base ref (default: the target's base branch tip)"},
            "push": {"type": "boolean", "default": False,
                     "description": "merge: also push the target branch (to YOUR fork only)"},
            "resolve": {"type": "boolean", "default": False,
                        "description": ("rebase: on conflict, LEAVE it OPEN in the worktree for "
                                        "you to harmonise (then `continue`) instead of aborting")},
            "summary": {"type": "string",
                        "description": "commit: ONE line summarising the change (required)"},
            "changes": {"type": "array", "items": {"type": "string"},
                        "description": "commit: bullet points of WHAT changed (most specific first)"},
            "why": {"type": "string",
                    "description": "commit: WHY the change is needed (the operator cost it removes)"},
            "agent": {"type": "string",
                      "description": "commit: WHO made the change (agent/session/role); defaults to the calling run — recorded in the message"},
            "label": {"type": "string",
                      "description": "prepare: a human label for the restore point"},
            "limit": {"type": "integer", "default": 400,
                      "description": ("diff: maximum diff lines returned. review: maximum "
                                      "`files` rows returned — never the signals or the "
                                      "AI pass — and the cut is declared")},
            "ai": {"type": "boolean", "default": True,
                   "description": ("review: run the AI reviewer pass (the WebUI-selected "
                                   "`reviewer` role model); `false` skips the model call")},
            "model": {"type": "string",
                      "description": ("review: override the reviewer model (default: the "
                                      "WebUI-selected `reviewer` role pin)")},
            "timeout": {"type": "integer", "default": 180,
                        "description": "review: seconds for the AI reviewer call"},
            "shas": {"type": "array", "items": {"type": "string"},
                     "description": ("review: the commit SELECTION to review instead of a "
                                     "named experiment — the union/range the WebUI Review "
                                     "Diff reviews, through the same `repogit` path")},
            "instructions": {"type": "string",
                             "description": ("review: free-form focus text for the AI "
                                             "reviewer — reaches its prompt verbatim")},
            "messages": {"type": "array", "items": {"type": "string"},
                         "description": ("review: ONE OR MORE instruction messages for "
                                         "the AI reviewer (wins over `instructions`)")},
            "mode": {"type": "string", "enum": ["review", "ai", "orient"],
                     "default": "review",
                     "description": ("review (with `shas`): 'review'/'ai' = Review Diff, "
                                     "'orient' = the ordered reading plan")},
        },
        "required": [],
        "subject": "action",
    },
}

# Single-action plain tools mapped to their canonical `<namespace>.<subtool>` name.
_SINGLE_SUBTOOL_MAP = {
    "shell": "shell.exec",
    "http": "http.fetch",
    "browser": "browser.fetch",
    "reconcile": "reconcile.run",
    "python": "python.run",
    "glob": "glob.list",
    "human": "human.ask",
}

# Default subtool when a legacy plain tool name is referenced without an explicit action.
LEGACY_DEFAULT_SUBTOOL = {
    "shell": "shell.exec",
    "git": "git.run",
    "http": "http.fetch",
    "browser": "browser.fetch",
    "reconcile": "reconcile.run",
    "python": "python.run",
    "glob": "glob.list",
    "self": "self.info",
    "skills": "skills.list",
    "index": "index.search",
    "knowledge": "knowledge.search",
    "sessions": "sessions.list",
    "chapters": "chapters.list",
    "context": "context.status",
    "memory": "memory.recall",
    "improve": "improve.propose",
    "web": "web.search",
    "diff": "diff.files",
    "process": "process.list",
    "matrix": "matrix.status",
    "harness": "harness.restart",
    "evolve": "evolve.status",
    "human": "human.ask",
}

# Canonical schemas are per-subtool contracts, not copies of every property in
# a namespace-level compatibility schema.
_SUBTOOL_FIELDS = {
    "self": {
        "info": [], "diagnose": [], "logs": ["session", "limit", "kind"],
        # 2026-11-24: `scope` (one search across every library) and `semantic` (the
        # embedding half) are args the handler READS; a field missing from this row
        # is silently dropped from the canonical schema, and the dispatcher then
        # answers "unknown argument 'scope' … ignored" to a call the prompt taught.
        "context": ["session"], "tools": ["tool", "query", "scope", "limit", "semantic"],
        "diagnostics": ["session", "model", "code", "source", "limit"],
        "failures": ["limit", "since"],
        "sj": ["session", "job"], "trace": ["session"],
        # 2026-12-28: the run-reconstruction reader (`util/runjournal.py`); the
        # fields it reads must be declared by the namespace (round 60 / F1).
        "timeline": ["session", "limit", "errors_only", "kind"],
    },
    "skills": {
        "list": [], "search": ["query", "limit", "semantic"], "read": ["name"],
        "install": ["content", "path", "category", "name", "overwrite"],
        "audit": [], "retire": ["days", "confirm"],
    },
    # 2026-12-06: the structured `git.<verb>` reads — the Source panel's surface
    # over the SAME repogit backend. `run` keeps the raw shell string.
    "git": {
        "run": ["args", "cwd"],
        "status": ["repo"],
        "log": ["repo", "limit", "skip"],
        "diff": ["repo", "path", "staged", "sha", "a", "b"],
        "compare": ["a", "b", "aref", "bref", "refs", "base", "mode", "instructions",
                    "messages", "model"],
        "branches": ["repo"],
        "tags": ["repo", "limit"],
        "worktrees": ["repo", "dirty"],
        "unmerged": ["repo", "base"],
        "conflicts": ["repo"],
        "notes": ["repo", "target"],
        "note_add": ["repo", "target", "text", "replace"],
        "review": ["repo", "shas", "scope", "mode", "instructions", "messages", "model"],
        # 2026-12-07: the branch/worktree LIFECYCLE writes (the operator's "tutti i
        # comandi dai branch e worktree"). Each declares only the fields it reads.
        "branch_create": ["repo", "name", "base"],
        "branch_delete": ["repo", "name", "force"],
        "branch_rename": ["repo", "name", "new_name"],
        "branch_switch": ["repo", "name", "create"],
        "worktree_add": ["repo", "name", "path", "create", "base"],
        "worktree_remove": ["repo", "path", "force"],
        "worktree_prune": ["repo"],
        "worktree_lock": ["repo", "path", "reason"],
        "worktree_unlock": ["repo", "path"],
        "salvage": ["repo", "path", "reason", "include_untracked"],
        "sweep": ["repo", "dry_run"],
        "tag_create": ["repo", "name", "ref", "message", "force"],
        "tag_delete": ["repo", "name"],
        "tag_push": ["repo", "name"],
        "cherry_pick": ["repo", "sha", "mainline"],
        "revert": ["repo", "sha", "no_commit"],
        "reset": ["repo", "ref", "mode", "force"],
        "fork": ["repo", "base", "name", "path"],
    },
    "index": {
        "search": ["query", "k", "kind"], "reindex": ["workspace", "force"],
        "status": ["workspace"],
    },
    "knowledge": {
        "search": ["query", "notebook", "session", "k"],
        "read_source": ["ref", "notebook", "session", "max_chars"],
        "list_notebooks": [], "create_notebook": ["name"],
        "add_source": ["notebook", "session", "refs", "ref", "url", "query"],
        "add_text": ["notebook", "session", "title", "text", "content"],
        "discover": ["query", "n"], "import": ["notebook", "session", "urls", "refs"],
        "status": [],
    },
    "docs": {
        "plan": ["prompt", "session", "context"],
        "spec": ["prompt", "session", "context"],
        "status": ["session"],
    },
    "sessions": {
        "list": ["query", "limit"], "read": ["session", "limit", "tail"],
        # 2026-12-11: `peek` is the compact thread ledger a coordinator reads BEFORE
        # reusing an idle session (REUSE HYGIENE). It was implemented in tools.py
        # (`if action in ("peek", "summary", "outline", "thread")`) and documented in
        # _SUBTOOL_GUIDANCE, but never registered here and never in the action enum,
        # so `self.tools {tool:"sessions.peek"}` answered `unknown tool`.
        "peek": ["session"],
        # J16.1: the interview door — lifecycle status, goal verdict, todo counts and
        # the last turn's correct-end identifier, from the session object.
        "lifecycle": ["session"],
        "send": ["session", "to", "message", "text", "idempotency_key",
                 "job", "subjob", "attempt"],
        "goal": ["session", "to", "objective", "message", "text"],
        "stop": ["session", "to"],
        "wait": ["message_id", "timeout_secs"],
        "compact": ["session", "to", "force"],
        "reset": ["session", "to"],
        "reset_all": [],
        "thread_hide": ["session"],
        # Round 16: the handle round 10 started printing, and the causal step it
        # points at — the agent could SEE `#h` in the manifest but had no action to
        # read or intervene on it.
        "card": ["session", "handle"],
        "counterfactual": ["session", "handle", "change", "wait"],
        # Round 18: the model branch — one message of the stored transcript.
        "model_counterfactual": ["session", "index", "change", "model"],
        # HD-1 residual: the chain score over several recorded steps.
        "counterfactual_chain": ["session", "steps", "wait"],
    },
    "workspace": {"set": ["agent", "workspace", "scope", "create"]},
    "chapters": {
        "list": ["session"], "untitled": ["session", "limit"],
        "read": ["session", "id"], "title": ["session", "id", "title", "summary"],
    },
    "context": {"status": ["session"], "compact": ["session"],
                "apply": ["targets", "session"], "recover": ["ref", "session"],
                "list": ["session"],
                "grep": ["pattern", "session", "context_lines", "page", "page_size",
                         "max_matches", "ignore_case"],
                "count": ["pattern", "session", "max_matches", "ignore_case"]},
    "memory": {
        "store": ["content", "kind", "source", "ttl_secs"],
        "recall": ["query", "kind", "limit", "include_invalid", "semantic"],
        "recent": ["kind", "limit"], "core": [], "set_core": ["content"],
        "clear_core": [],
        "invalidate": ["target", "query", "kind", "reason"],
        "supersede": ["target", "superseded_by", "reason"],
        "restore": ["target", "reason"],
        "forget": ["target", "query", "kind"], "purge": [], "health": [],
        "hygiene": ["kind", "confirm"],
        "integrity": ["mode", "payload"],
    },
    "improve": {
        "propose": ["scope", "content", "reason", "path"],
        "mine": ["reason"], "evolve": [],
        "verify": ["path", "baseline_counts"], "promote": ["path", "supersede"],
        # `name` is the Matrix namespace and `content` states the tool's purpose —
        # both are real arguments of action=forge, so the canonical schema declares
        # them (a narrowed field list must never hide an argument the tool reads).
        "forge": ["path", "name", "content"],
        # EV-22: the abstraction step (name the capability a repeat IS).
        "abstract": ["path"],
        # 2026-12-10: the draft store's exit — moves it out, never deletes it.
        "discard": ["path"],
        "review": ["limit", "model"],
        # review_apply closes the stale-memory loop (memory-only, idempotent).
        "review_apply": ["min_confidence", "limit"],
        # E-5: scan reads the operator's sessions and proposes routines.
        "scan": ["limit", "model", "agent"],
        # Round 14: the integrity check of the improvement ledger itself, and the
        # one repair it accepts (completing a trim interrupted by a crash).
        "ledger": ["repair"],
        "capability": [],
        # 2026-12-30: the undecided-proposal backlog as ONE cheap read
        # ({pending, oldest_age_days, by_scope}) — derived from list_proposals.
        "backlog": [],
        "measure": ["name", "benchmark", "metric", "value", "reference", "date"],
        "repairs": ["limit", "min_severity", "since"],
        # Round 34: the closing act of a repair — record the commit that applied
        # it; the next `repairs` read says whether the class left the store.
        "repair-fixed": ["issue", "commit", "when", "note"],
    },
    "web": {
        "search": ["query", "queries", "max_results", "max_total", "days",
                   "include_domains", "exclude_domains", "search_depth"],
        "fetch": ["url", "urls", "max_bytes"],
        # 2026-12-03: deep web research reuses the `research` executor (plan →
        # rounds of search+read → cited summary); the sources land in a notebook.
        "deep_search": ["query", "queries", "depth", "notebook", "max_rounds",
                        "max_results", "max_total"],
    },
    "diff": {
        "files": ["a", "b", "context"],
        "text": ["text_a", "text_b", "context"],
    },
    "process": {
        "list": ["match", "limit"], "kill": ["pid"],
    },
    "matrix": {
        "status": [], "seams": [], "scaffold": ["kind", "name", "description"],
        "remove": ["kind", "name"],
        "hotload": [], "enable": [], "disable": [],
        "checkpoint_save": ["slot", "label"],
        "checkpoint_rollback": ["slot"],
        "git_commit": ["message"], "git_log": ["limit"],
        "git_diff": ["rev"], "git_reset": ["rev"], "git_push": ["remote"],
        "test": ["script", "code", "target", "install_deps", "timeout_secs"],
        "clean_trash": ["keep_recent"], "webui_init": [], "webui_reset": [],
        "verify_target": ["kind", "name"],
        "promote_to_nucleous": ["kind", "name"],
        "load_module": ["name"],
    },
    "harness": {
        "restart": ["session", "reason", "dry_run", "force"],
        # 2026-12-14: `harness.reload` — the lifecycle twin of `harness.restart`.
        "reload": ["note", "reason"],
        "status": ["session"],
        "graph": [],
        "docsguard": [],
        # 2026-12-10: the harness's own health — reads only, no arguments.
        "health": [],
    },
    # 2026-12-05: each subtool advertises exactly the fields its handler reads. `self` +
    # `repo` are on EVERY row — the target selectors the handler reads for all actions.
    "evolve": {
        "status": ["self", "repo"],
        "prepare": ["label", "self", "repo"],
        "create": ["name", "base", "self", "repo"],
        "list": ["self", "repo"],
        "diff": ["name", "limit", "self", "repo"],
        "commit": ["name", "summary", "changes", "why", "agent", "self", "repo"],
        "review": ["name", "limit", "ai", "model", "timeout", "shas",
                   "instructions", "messages", "mode", "self", "repo"],
        "overlaps": ["self", "repo"],
        "plan": ["self", "repo"],
        "rebase": ["name", "resolve", "self", "repo"],
        "continue": ["name", "self", "repo"],
        "abort": ["name", "self", "repo"],
        "merge": ["name", "push", "self", "repo"],
        "abandon": ["name", "self", "repo"],
        "rollback": ["name", "self", "repo"],
        # 2026-12-13 (pin 3fd4232fc175): the handler reads `name` or `branch`
        # (tools.py), but only `name` is a declared evolve property — the field
        # map lists DECLARED fields (73a3d1c9b1ef F1); `branch` stays a runtime alias.
        "restore_trunk": ["name", "self", "repo"],
        "failure": ["self", "repo"],
        "ack-failure": ["self", "repo"],
        "webuifailure": ["self", "repo"],
        "ack-webuifailure": ["self", "repo"],
    },
}

_SUBTOOL_REQUIRED = {
    # 2026-12-06: `git.run` keeps the legacy `args` contract; the structured reads
    # take no shell string, and `review` must name its SELECTION.
    "git.run": ["args"], "git.review": [],
    "git.status": [], "git.log": [], "git.diff": [], "git.compare": [],
    "git.branches": [], "git.tags": [], "git.worktrees": [], "git.unmerged": [],
    "git.conflicts": [],
    "git.notes": [], "git.note_add": ["target", "text"],
    # 2026-12-11: peek without a session is a usage error (tools.py returns
    # "session required for action=peek"), so the contract names it.
    "sessions.peek": ["session"],
    "sessions.lifecycle": ["session"],
    # 2026-12-07: the lifecycle writes name the branch they act on (fork/prune
    # default: fork = the current HEAD, prune = every stale entry).
    "git.branch_create": ["name"], "git.branch_delete": ["name"],
    "git.branch_rename": ["name", "new_name"], "git.branch_switch": ["name"],
    "git.worktree_add": ["name"], "git.worktree_remove": ["path"],
    "git.worktree_prune": [], "git.fork": [],
    # 2026-12-07: the tag lifecycle + worktree lock/unlock.
    "git.tag_create": ["name"], "git.tag_delete": ["name"], "git.tag_push": [],
    "git.worktree_lock": ["path"], "git.worktree_unlock": ["path"],
    "git.salvage": ["path"],
    # 2026-12-07: the history actions (apply / undo / move the tip with one commit).
    "git.cherry_pick": ["sha"], "git.revert": ["sha"], "git.reset": ["ref"],
    # The evolve write verbs act on ONE named experiment / restore point.
    "evolve.create": ["name"], "evolve.merge": ["name"],
    "evolve.diff": ["name"], "evolve.abandon": ["name"],
    "evolve.rollback": ["name"], "evolve.rebase": ["name"],
    "evolve.continue": ["name"], "evolve.abort": ["name"],
    # `commit` builds the recognisable message, so a summary is mandatory; `review`
    # names ONE experiment OR a commit selection (see _SUBTOOL_ANY_OF).
    "evolve.commit": ["name", "summary"],
    "skills.search": ["query"], "skills.read": ["name"],
    "index.search": ["query"],
    "knowledge.search": ["query"], "knowledge.read_source": ["ref"],
    "knowledge.create_notebook": ["name"], "knowledge.discover": ["query"],
    "docs.plan": ["prompt"], "docs.spec": ["prompt"],
    "sessions.read": ["session"],
    "sessions.wait": ["message_id"],
    "sessions.stop": ["session"],
    # Round 16: both act on ONE recorded call, so the handle is not optional.
    "sessions.card": ["session", "handle"],
    "sessions.counterfactual": ["session", "handle", "change"],
    "sessions.model_counterfactual": ["session", "index", "change"],
    # HD-1 residual: the chain needs the session and the list of steps.
    "sessions.counterfactual_chain": ["session", "steps"],
    "workspace.set": ["workspace"],
    "chapters.read": ["id"], "chapters.title": ["id", "title"],
    "memory.store": ["content"], "memory.recall": ["query"],
    "memory.set_core": ["content"],
    # C2: both handlers refuse a call without `target`; query matching is
    # forbidden on purpose (supersede/restore must name ONE record).
    "memory.supersede": ["target"], "memory.restore": ["target"],
    "improve.propose": ["scope", "content"],
    "improve.mine": [], "improve.evolve": [],
    "improve.verify": ["path"],
    # 0ffbc6d0a5b8: verify also ACCEPTS the incumbent's per-case counts (optional — the
    # paired gate runs only when they are supplied); measure needs the four fields
    # that carry the external number; capability reads nothing.
    "improve.capability": [],
    # 2026-12-30: the pending-backlog read takes NO argument. Without this entry
    # it inherited the namespace-level required ["action","scope"], so a caller
    # had to invent a scope for a verb that ignores it.
    "improve.backlog": [],
    "improve.measure": ["name", "benchmark", "metric", "value"],
    "improve.promote": ["path"],
    # EV-14: forge needs only the draft folder. Without this row the canonical
    # schema inherited the legacy `scope` requirement, so `{"action":"forge",
    # "path":…}` answered "missing scope" for an argument forge never reads.
    "improve.forge": ["path"],
    # EV-22: the abstraction step reads the same draft folder forge does.
    "improve.abstract": ["path"],
    # 2026-12-10: discard reads the draft folder, not `scope` (the same
    # fallback trap as `improve.repairs`).
    "improve.discard": ["path"],
    "improve.review": [],
    "improve.review_apply": [],
    # C3: scan does not read `scope`; inheriting improve's namespace requirement
    # advertised a meaningless argument.
    "improve.scan": [],
    # Round 14: the ledger check reads `repair` only. Without this row the call
    # inherited improve's namespace requirement and answered "missing scope" —
    # measured live 2026-11-18 through `POST /api/tools/call improve.ledger`.
    "improve.ledger": [],
    # Round 22: `repairs` reads the register, not `scope` — the same fallback
    # trap as the ledger row above (an absent row inherits improve's `scope`).
    "improve.repairs": [],
    # Round 34: the same fallback trap — and the two arguments a close needs are
    # named here so the call shape is checked before the handler runs.
    "improve.repair-fixed": ["issue", "commit"],
    "web.search": [], "web.fetch": [],
    "diff.files": ["a", "b"], "diff.text": ["text_a", "text_b"],
    "process.kill": ["pid"],
    "matrix.checkpoint_save": ["slot"],
    "matrix.checkpoint_rollback": ["slot"],
    "matrix.remove": ["name"],
    # C1: the handler refuses a scaffold without `name`.
    "matrix.scaffold": ["name"],
    "matrix.verify_target": ["name"],
    "matrix.promote_to_nucleous": ["name"],
    "matrix.load_module": ["name"],
}

_SUBTOOL_ANY_OF = {
    "knowledge.add_source": [
        {"required": ["refs"]}, {"required": ["ref"]},
        {"required": ["url"]}, {"required": ["query"]},
    ],
    # 2026-12-19: evolve.review names an experiment OR a commit selection —
    # either satisfies the contract, neither alone is mandatory.
    "evolve.review": [{"required": ["name"]}, {"required": ["shas"]}],
    "knowledge.add_text": [
        {"required": ["title", "text"]},
        {"required": ["title", "content"]},
    ],
    "knowledge.import": [{"required": ["urls"]}, {"required": ["refs"]}],
    "memory.invalidate": [{"required": ["target"]}, {"required": ["query"]}],
    "memory.forget": [{"required": ["target"]}, {"required": ["query"]}],
    "skills.install": [
        {"required": ["content", "name"]}, {"required": ["path"]},
    ],
    "sessions.send": [
        {"required": ["session", "message"]}, {"required": ["session", "text"]},
        {"required": ["to", "message"]}, {"required": ["to", "text"]},
    ],
    "sessions.goal": [
        {"required": ["session", "objective"]}, {"required": ["session", "message"]},
        {"required": ["session", "text"]},
        {"required": ["to", "objective"]}, {"required": ["to", "message"]},
        {"required": ["to", "text"]},
    ],
    # 2026-11-16: `query` and `queries` (and `url`/`urls`) are alternatives, not
    # both required — the canonical schema used to demand `query`, so a batched
    # search was refused before the handler ever saw it.
    "web.search": [{"required": ["query"]}, {"required": ["queries"]}],
    "web.fetch": [{"required": ["url"]}, {"required": ["urls"]}],
}

_SUBTOOL_GUIDANCE = {
    "context.apply": (
        "Archive the payload of tool results you have finished with and leave a short "
        "note in their place, so later turns carry the conclusion instead of the raw "
        "output. `targets` is [{card, note}]; `card` is a tool-card handle. The batch "
        "is validated whole — one unknown, duplicate or already-curated target changes "
        "nothing — and `context.recover` returns the archived payload exactly."
    ),
    "context.recover": (
        "Return an archived tool payload as a NEW result (the tool is not re-run). "
        "`ref` is the card handle that was curated."
    ),
    "context.list": "List the tool results this session has curated, with their notes.",
    "context.grep": (
        "Search the session's complete history log (every message, tool output and "
        "harness note, verbatim) with a regular expression after compaction has "
        "summarised old turns. Returns matches in chronological order with their "
        "original line numbers and surrounding context, paginated — the exact detail "
        "a summary dropped is recoverable here. No embeddings, no index."
    ),
    "context.count": (
        "Count the lines in the session's history log that match a regular "
        "expression, without returning their text."
    ),
    "workspace.set": (
        "Re-root an agent (scope=self, default) or its WHOLE org subtree "
        "(scope=subtree: the agent plus every report at every level). The agent "
        "record and the session's runtime folder are written together, so the "
        "next turn really runs in the new folder. Omit `agent` to target the "
        "calling session; a caller may only re-root itself or a subordinate."
    ),
    "self.tools": (
        "Discover enabled tools. Set `query` to filter names/descriptions, or "
        "`tool` to return one exact tool schema; provide one of those fields."
    ),
    # 2026-12-06: the Source panel's GitLens-level reads as agent tools (the SAME
    # repogit backend — never a second implementation). Reads only: the write
    # verbs stay with `git.run` and its approval policy.
    "git.run": (
        "Run a raw git subcommand (`args` is one plain string, the required field): "
        "call it as {\"args\":\"status --short\"}. Read-only forms "
        "(status/log/diff/show/branch/tag/remote list) are auto-approved; writes "
        "follow the tool's approval policy. Prefer the structured `git.<verb>` "
        "actions for reading — they return parsed rows, not raw text."
    ),
    "git.status": (
        "The panel's status read: branch, upstream ahead/behind and every change "
        "row of one checkout (`repo`, default: the session workspace)."
    ),
    "git.log": (
        "The history window the Source graph draws (`limit`, `skip` walks older; "
        "the answer carries `more`). The commit `shas` here are the SELECTION "
        "`git.review` and `git.diff` read."
    ),
    "git.diff": (
        "One file's diff (`path`): the working tree, the index (`staged`), one "
        "commit (`sha`), or between two checkouts of one repository (`a`/`b`)."
    ),
    "git.compare": (
        "Two checkouts of ONE repository tip to tip (`a`, `b`; `aref`/`bref` name "
        "a branch instead of HEAD): ahead/behind and the changed files."
    ),
    "git.branches": "Every branch of one checkout with its tip and upstream.",
    "git.tags": "Every tag of one checkout (`limit`).",
    "git.worktrees": (
        # 2026-12-13: ≤700 chars (3fd4232fc175 D4) AND documents `phantom-dir`
        # (37dd195addc2 E2) + the OWNER REGISTRY `worktree_owners.json` in the
        # data home, never the ambiguous `data/` form (52c4ff7c3492 F2/F3).
        "Every linked worktree with its OWNERSHIP row: `owner`, the stable `agent_id` "
        "(`A<n>`), `alive` (the owner SESSION has a turn in flight, else a session file "
        "touched <15 min; `null` = unknown), `orphan` (a dead owner left work), `dirty` "
        "count, `ahead`/`behind`, tip `age_min`, plus `warnings` for DIRTY trees with no "
        "live owner and `phantom-dir` folders git never listed (advisory; also in "
        "`phantom_dirs`). The owner comes from the OWNER REGISTRY (`worktree_owners.json` "
        "in the data home), falling back to the PATH. Read BEFORE touching a tree you did "
        "not create: `alive:true` with work = hands off; `orphan:true` = review the diff, "
        "ADOPT only if COMPLETE, else escalate."),
    "git.unmerged": (
        "The branches whose tip is NOT reachable from the checkout's own branch. `base` "
        "overrides the branch to compare against. Each `detail` row carries `added` and "
        "`missing`: `missing == 0` = a REBASE/cherry-pick already landed EVERY added line, "
        "so there is NOTHING to merge (superseded; `present` names those); a non-zero "
        "`missing` is how many added lines the base does NOT carry. Each row also carries "
        "`note` — the branch's note under `refs/notes/longrun` (WHY it stays unmerged). "
        "Read it BEFORE claiming \"nothing left to merge\" or re-merging a duplicate."),
    "git.conflicts": (
        "The GitLens \"Conflicts Detected\" read: is a merge / rebase / cherry-pick / "
        "revert PAUSED in this checkout (or a linked worktree — pass it as `repo`)? "
        "Returns `in_progress`, `op`, the `unmerged` files, `count`, `branch`/`head` and a "
        "one-line `summary`. Call it BEFORE working on a tree and when a branch/write "
        "looks odd; a paused operation must be finished (harmonise both sides) or "
        "aborted (`git.run` with `<op> --abort`), never left in silence."),
    "git.notes": (
        "The agent notes (ref `refs/notes/longrun`): with `target` (commit/branch/tag) the "
        "note on it; without it EVERY note with the branches that point at the annotated "
        "commit, so a reason is found without knowing a sha. Read the note BEFORE touching "
        "a branch or re-deriving why an object exists."),
    "git.note_add": (
        "Attach a note to `target` (commit/branch/tag/sha) — e.g. WHY a branch stays "
        "unmerged. It rewrites NO commit (it moves `refs/notes/longrun`, shared by every "
        "worktree and shown by `git log --notes=longrun`), is read by every agent, and an "
        "existing note is never overwritten silently (the answer carries it and asks for "
        "`replace:true`). Write one whenever you decide something another agent must not "
        "re-derive."),
    "git.review": (
        "GitLens' review of a SELECTION (`shas` from `git.log`): deterministic "
        "findings by default; `mode`='ai' adds ONE reviewer overview with focus "
        "areas, `mode`='orient' returns an ordered READING PLAN of the changed "
        "files instead. `instructions` steer the model modes."
    ),
    # 2026-12-07: the branch/worktree lifecycle as agent tools (the SAME repogit
    # backend the panel drives). These WRITE — they change refs or the working tree,
    # so each asks for approval; `force` is the destructive variant.
    "git.branch_create": (
        "Create a branch `name` at `base` (default HEAD) WITHOUT checking it out — "
        "the ref for a later worktree or switch."
    ),
    "git.branch_delete": "Delete the branch `name` (never the current one, never one a worktree holds); `force` drops unmerged commits.",
    "git.branch_rename": "Rename branch `name` to `new_name`.",
    "git.branch_switch": "Check out branch `name`; `create` makes it from HEAD first. A branch a worktree holds answers `code:'worktree'` + its path.",
    "git.worktree_add": (
        "Create a LINKED worktree: branch `name` (created from `base` when `create`), "
        "folder `path` (default: the managed worktrees root). TRAE's Create Worktree."
    ),
    "git.worktree_remove": "Remove the linked worktree at `path`; a tree with uncommitted files is refused unless `force` (answer says `dirty`).",
    "git.worktree_prune": "Prune the admin records of worktrees whose folder is gone (GitLens' Prune Worktrees).",
    "git.fork": (
        "Fork a point: a NEW branch off `base` (default HEAD) checked out in a NEW "
        "linked worktree (`name`/`path` optional) — an isolated copy, ready to edit."
    ),
    "git.worktree_lock": (
        "Lock a LINKED worktree (`path`): git then refuses to prune or remove it, so a "
        "tree another tool drives survives a cleanup (`reason` is shown by git)."
    ),
    "git.worktree_unlock": "Unlock a LINKED worktree (`path`).",
    "git.salvage": (
        "Recover the UNCOMMITTED work a NON-RUNNING session left in the LINKED worktree at "
        "`path`: commit it on that tree's OWN branch with a recovery message, then attach a "
        "note (`reason`) so a DIFFERENT agent REVIEWS before merge. `include_untracked` "
        "(default true) also stages untracked files. Refuses a clean tree."
    ),
    "git.sweep": (
        "Housekeeping ANY agent may run: PRUNE the CLEAN worktrees whose branch is already "
        "MERGED into the checkout's own branch (`worktree remove` + `branch -d`) — never the "
        "main checkout, a DIRTY tree, a LOCKED tree, an UNMERGED branch, or a DETACHED tree "
        "with a live owner. A clean MERGED tip is pruned even when its session still has a "
        "turn in flight elsewhere (`alive` names the session, not the tree; the removal "
        "records `was_alive`). `dry_run:true` previews. Run it at the START and END of a task."
    ),
    "git.tag_create": (
        "Create a tag `name` at `ref` (default HEAD); `message` makes it ANNOTATED. "
        "Moving an existing tag is refused unless `force` (the answer says `exists`)."
    ),
    "git.tag_delete": "Delete a LOCAL tag `name`.",
    "git.tag_push": "Push ONE tag (`name`) or every tag (omit `name`) to the remote.",
    "git.cherry_pick": (
        "Apply ONE commit `sha` (from `log`) on top of the current branch: its change lands as "
        "a NEW commit here, the source commit is untouched. A conflict is returned as "
        "`conflict:true` with the tree left mid-pick. A MERGE commit needs `mainline` "
        "(1 = first parent, the usual main line) — without it the call fails naming the parents."
    ),
    "git.revert": (
        "Undo ONE commit `sha`: git adds a NEW commit that reverses it (history is not "
        "rewritten). `no_commit` stages the inverse without committing. A conflict is "
        "returned as `conflict:true`."
    ),
    "git.reset": (
        "Move the CURRENT branch's tip to `ref` (a commit sha from `log`): `mode` soft keeps "
        "the work staged, mixed unstages (default), hard DISCARDS the working tree (needs "
        "force:true). Rewrites where the branch points."
    ),
    # 2026-12-05: the ONE evolution controller — one actionable line per action
    # (3fd4232fc175 D1). Default target = the active workspace; `self:true` = the harness.
    "evolve.status": (
        "Show the evolution state: the target repo/branch/HEAD, whether the SELF switch is "
        "ON, and every experiment with its divergence."
    ),
    "evolve.prepare": (
        "Tear a restore tag `evo/restore-*` for the CURRENT tree WITHOUT touching it "
        "(a `git stash create` when dirty, else HEAD). Use it before a risky manual step."
    ),
    "evolve.create": (
        "Start an experiment: a git worktree on branch `evo/<name>` off the base commit "
        "(tagged `evo/base-<name>` first). Edit ONLY inside that tree; a UNIQUE `name` lets "
        "parallel sessions and subagents never collide."
    ),
    "evolve.list": (
        "List every `evo/<name>` experiment with its base tag, path and how far ahead it is."
    ),
    "evolve.diff": "Show an experiment's change versus its base tag (`name`, optional `limit`).",
    "evolve.commit": (
        "Write the ONE legal commit inside the worktree: subject `evo(<name>): <summary>`, "
        "then a `Changes:` list, a `Why:` line and an `Agent:` line."
    ),
    "evolve.review": (
        "AI GitLens-level review of an experiment BEFORE merging: per-file diff, "
        "risk signals, history blame, a bounded impact grep and a regression note, "
        "PLUS one `reviewer`-role call (the WebUI-selected model) returning an "
        "overview and FINDINGS grouped into focus areas. A model failure is "
        "declared as `ai_error` — the deterministic half still answers. "
        "`ai:false` skips the model call. `limit` caps ONLY the returned `files` "
        "list (never the signals or the AI pass) and every cut is declared: "
        "`limit_used`, `files_truncated`, `ai_truncated`, `dropped_findings`. "
        "With `shas` instead of `name`: a commit SELECTION (WebUI Review Diff "
        "parity); `instructions`/`messages` reach the reviewer prompt on "
        "both paths."
    ),
    "evolve.overlaps": (
        "Model-free read of which OPEN experiments touch the SAME files (and how far each "
        "is behind HEAD). `disjoint: true` means they can merge in any order; a non-empty "
        "`shared` means order matters. Run it before merging several parallel branches."
    ),
    "evolve.plan": (
        "A deterministic merge ORDER for the open experiments: disjoint ones first (any "
        "order), overlapping ones grouped in chains where only the smallest-diff branch "
        "merges first and the rest are `needs-rebase`. Run it, then merge, rebasing what it "
        "marks `needs-rebase`."
    ),
    "evolve.rebase": (
        "Re-attach a `name`d experiment onto the current HEAD. On conflict it ABORTS and "
        "names the files by default; with `resolve:true` it LEAVES the conflict OPEN in the "
        "worktree for you to harmonise (then `continue`). Re-run the battery INSIDE the "
        "worktree before merging."
    ),
    "evolve.continue": (
        "Finish the rebase/merge LEFT OPEN in the worktree after you harmonised the files. "
        "Refuses while conflict markers or unmerged paths remain; stages the resolved files "
        "and completes the operation. A new conflict STOPS again and names the files."
    ),
    "evolve.abort": (
        "Give up the rebase/merge LEFT OPEN in the worktree, back to its pre-operation state."
    ),
    "evolve.merge": (
        "Merge a proven branch into the target branch, tearing a restore tag FIRST. "
        "Any existing branch merges by name (evo/* or foreign) under the same gates. "
        "For the SELF target it also refuses a `src/longrun/` change with no test "
        "change. `master`/`main` are operator-only."
    ),
    "evolve.rollback": (
        "Undo the newest landed merge of an experiment by REVERTING it (`git revert -m 1`) "
        "— the previous configuration returns without rewriting history."
    ),
    # 2026-12-13 (pin 3fd4232fc175): the action shipped with no guidance entry.
    "evolve.restore_trunk": (
        "Restore the integration checkout's UNCLEAN paths byte-identical to a NAMED "
        "branch (`name`, or `branch`); refuses anything with unique edits. The "
        "sanctioned way back after dirtying the shared tree."
    ),
    "evolve.abandon": (
        "Remove an experiment's worktree and branch; its tags stay as a record. A tree "
        "mutation, gated by the same operator switch for the SELF target."
    ),
    "evolve.failure": (
        "Read the last SELF boot FAILURE the watchdog rolled back: the failed commit, the "
        "preserved `evo/watchdog-failed-<ts>` tag and the unit's own error text. Empty when "
        "the last boot was healthy."
    ),
    "evolve.ack-failure": (
        "Clear the SELF boot-failure record once the root cause is fixed and the fix booted. "
        "Until then every turn carries the failure block."
    ),
    "evolve.webuifailure": (
        "Read the current WebUI-only failure: the unresolved ES import that leaves the "
        "page blank while the server stays healthy. Empty when the module graph resolves. "
        "Never rolls back — fix the import in place."
    ),
    "evolve.ack-webuifailure": (
        "Clear the WebUI-only failure notice once the import is fixed and the graph "
        "resolves (it also auto-clears on heal). Until then every turn carries it."
    ),
    "skills.search": (
        "Find skills by keyword. Use the returned exact skill name with "
        "`skills.read` before following that skill."
    ),
    "skills.read": "Read the complete SKILL.md for the exact `name` returned by skills.search.",
    "skills.install": (
        "Install a new skill: `content` carries the full SKILL.md body (then "
        "`name` is the folder name, `category` defaults to `created`), or `path` "
        "points at a .zip; `overwrite` replaces an existing skill (zip form "
        "only). Search first — never install a second skill for the same job."
    ),
    "knowledge.read_source": (
        "Read one indexed source. `ref` is its exact indexed path or source ID; "
        "when scoping with `notebook`, use its ID or exact name from "
        "`knowledge.list_notebooks`."
    ),
    "knowledge.list_notebooks": (
        "List shared notebooks and this chat's notebook. Use the returned `id` "
        "as `notebook` in other knowledge tools."
    ),
    "knowledge.search": (
        "Search indexed text. Omit `notebook` to search this chat and shared "
        "content; use an ID from knowledge.list_notebooks to select one notebook. "
        "Do NOT call add_source for an attached chat path; attachments are indexed automatically."
    ),
    "knowledge.add_source": (
        "Index new paths or URLs. Supply one or more newline-separated values "
        "in `refs` (or one `ref`, `url`, or `query`); do not add an attached "
        "chat path again."
    ),
    "knowledge.add_text": "Add a note by providing `title` and either `text` or `content`.",
    "knowledge.create_notebook": "Create a shared notebook with the requested `name`.",
    "docs.plan": (
        "Write a plan document for this session (or a direct report's idle session) and "
        "lock it until the operator approves. `prompt` is required; put what you read in "
        "`context` — the planner cannot use tools."
    ),
    "docs.spec": (
        "Write spec.md + tasks.md + checklist.md and lock the session. `prompt` is "
        "required; `context` carries your findings."
    ),
    "docs.status": (
        "Read the document attached to a session: path, status and plan_mode. Approval, "
        "rejection and unlock belong to the operator."
    ),
    "knowledge.discover": "Search the web for candidate sources; this does not index them.",
    "knowledge.import": "Index the supplied candidate URLs or refs into the selected notebook.",
    "memory.recall": (
        "Search persistent memory by required `query`. This uses keyword search "
        "by default; set `semantic=true` only to request embedding search."
    ),
    "memory.store": (
        "Remember a durable fact/preference/decision for later turns — `content` "
        "is required; optional `kind`, `source` (provenance) and `ttl_secs` "
        "(expiry). Find it again with memory.recall."
    ),
    "memory.recent": "List recent memory records, newest first; optional `kind` and `limit` filters.",
    "memory.invalidate": "Soft-retire a memory by `target` ID or search `query`; provide one.",
    "memory.set_core": (
        "Replace the always-visible CORE block. `content` must be non-empty; "
        "use memory.clear_core for intentional clearing. Requires approval unless "
        "the operator explicitly selects global approvals.mode=full."
    ),
    "memory.clear_core": (
        "Clear all always-visible CORE memory. This is an explicit destructive "
        "action with no recovery; requires approval unless the operator "
        "explicitly selects global approvals.mode=full."
    ),
    "memory.forget": (
        "Permanently delete the memory identified by `target`, or the records whose "
        "content contains `query` as a case-insensitive substring. Verify the target "
        "before use. Requires approval unless the operator explicitly selects global "
        "approvals.mode=full."
    ),
    "sessions.send": (
        "Asynchronously send `message` (or `text`) to `session` (or `to`). A running "
        "peer receives a steer; an idle peer gets a server-side chat turn. Returns a "
        "`message_id` at once so you can continue. On peer finish a typed "
        "handoff reaches YOUR session (no polling); `sessions.wait` still "
        "reads it inline. Use `sessions.read` for the live transcript. Pass `idempotency_key` to make a retry safe: the same key to the "
        "same peer returns the original `message_id` with `idempotent=true` and "
        "delivers nothing twice. A steer redirects at the next loop boundary, never "
        "aborts a turn (`sessions.stop` halts). Reuse: a NEW topic on an existing peer "
        "needs RESET BEFORE DELEGATE (Tools section)."
    ),
    "sessions.wait": (
        "Wait for a message sent by `sessions.send` to finish. Pass its exact "
        "`message_id`; returns the peer's last assistant reply when the turn ends. "
        "Default timeout is 180 seconds; if state is `running`, continue other work "
        "and retry with the same id. Use `sessions.read` to inspect the live chat."
    ),
    "memory.purge": (
        "Permanently remove all invalidated or expired memory records. This is "
        "bulk cleanup; use memory.forget to delete one known record. Requires approval "
        "unless the operator explicitly selects global approvals.mode=full."
    ),
    "improve.propose": (
        "Create ONE proposal. `scope` must be exactly `skill`, `project` or "
        "`global`; `content` must state WHAT the proposal accomplishes — the "
        "purpose, the steps and the observable outcome. A bare tool sequence "
        "is not a proposal: name what it does first. A `project` proposal "
        "appends to `<workspace>/.longrun/rules/Project_rules.md`, the only "
        "project rule file. For a skill, pass `path` "
        "with the mined draft folder so approval installs THAT draft."
    ),
    # 94d1bdc3d0b0: the miner writes drafts; the AGENT is the one who decides whether a
    # repeated sequence deserves a purpose. Say so where the model reads it.
    "improve.mine": (
        "Mine repeated tool patterns and write DRAFT skill proposals under "
        "data/proposals/skills/ (>= 3 distinct steps). A draft is material, "
        "not a proposal: read its SKILL.md, and only when you can state what "
        "the sequence accomplishes, call improve.propose (scope=skill) with "
        "that content."
    ),
    "improve.evolve": (
        "Full self-evolution cycle: mine patterns, synth + verify each draft in "
        "the sandbox, and archive only the ones that pass. Approval-gated: ask "
        "before running it."
    ),
    "improve.verify": (
        "Run the sandbox check of ONE draft returned by improve.mine — provide "
        "its exact `path`. Green = promotable, red = the reason. Optionally pass "
        "`baseline_counts` ({case: {passes, runs}}) measured on the INCUMBENT: the "
        "report then carries a paired sign test, and improve.promote will require "
        "that paired win instead of trusting the candidate alone."
    ),
    "improve.promote": (
        "Archive ONE verified draft (provide its `path`) into skills/created/. "
        "Refused unless the verify went green."
    ),
    "improve.forge": (
        "Turn ONE mined draft (`path`) into a REAL Matrix tool: the tool replays "
        "its sequence with the caller's per-step arguments, and it is kept only "
        "after matrix.test + matrix.verify_target pass (otherwise the file is "
        "removed). Approval-gated; `name` sets the tool namespace."
    ),
    "improve.abstract": (
        "Name the CAPABILITY a mined draft (`path`) is, before it becomes code: "
        "one model call returns compact/name/goal/why/confidence, records it on "
        "the draft, and a `compact: false` verdict means the repeat is a habit, "
        "not a capability — do not forge it."
    ),
    "improve.discard": (
        "Move ONE mined draft (`path`) OUT of the draft store into "
        "`<proposals>/_discarded/` — it is never deleted, and `list_drafts` stops "
        "counting it. Refused for an archived (installed) draft: retire the skill "
        "in the skills tree instead."
    ),
    "improve.backlog": (
        "List the PENDING self-improvement backlog — every open proposal, "
        "distilled lesson and repair awaiting a decision — newest first. A read: "
        "it takes no argument and changes nothing; use improve.review to audit the "
        "backlog with an LLM, or improve.propose to add to it."),
    "improve.review": (
        "LLM-audit the whole backlog (proposals + distilled lessons) against the "
        "current code: keep / implemented / obsolete / update / conflict. "
        "Nothing is decided by the review."
    ),
    "improve.review_apply": (
        "Apply the latest persisted review's verdicts to MEMORY only: "
        "implemented/obsolete -> invalidate, update -> store rewritten + "
        "supersede old. Only confidence >= min_confidence (default 0.7). "
        "Idempotent, proposals skipped. Call after evolve merge to close the loop."
    ),
    "improve.ledger": (
        "Check the improvement AUDIT LEDGER's hash chain: has any row been altered, "
        "deleted, reordered or truncated since it was written? Reads only. Pass "
        "repair=true to complete a trim that a crash interrupted — anything else is "
        "reported, never rewritten."
    ),
    "improve.repairs": (
        "Turn the failure register into one draft per measured issue (severity, "
        "evidence, remedy and the check that proves it). Drafts only: nothing runs, "
        "nothing is promoted. Optional `limit`, `min_severity` (error|warning|info) "
        "and `since` (ISO date/time or epoch — scope the evidence to what was written "
        "at or after it; the draft states its window). A draft that already carries a "
        "fix is reported with its outcome: `resolved` (none of its class after the "
        "fix) or `fixed-open` (N after it)."
    ),
    "improve.capability": (
        "Report the capability ledger: every promotion (skill, Matrix tool, rule, "
        "registry delta) recorded when it landed, and whether an external benchmark "
        "has measured it since. A promotion with no later improve.measure stays "
        "`unmeasured` — the honest list of changes whose transfer was never proven. "
        "Reads only."
    ),
    "improve.measure": (
        "Attach one benchmark result to a promotion by `name`; `benchmark`, `metric` "
        "and `value` are required, `reference` (published baseline/URL) and `date` "
        "(ISO; defaults to now) are optional. Only a measurement taken AFTER the "
        "promotion covers it in improve.capability; an older one does not."
    ),
    "improve.repair-fixed": (
        "Close the loop on one drafted repair: record the commit that applied it "
        "(`issue`, `commit`, optional `note`). Pass `when` (ISO date/time or epoch) "
        "when the fix landed before now — the moment is the window. The draft keeps "
        "`status: fixed` and the next read counts the failures of its tool/family "
        "written AFTER that moment — resolved, or still open with the number. "
        "Nothing runs; it is a record."
    ),
    "matrix.status": (
        "Report the live Matrix inventory: discovered tools and hooks, load errors, "
        "checkpoints, verified targets, skills, and the active WebUI shadow. "
        "Call this before and after creating or removing an artifact."
    ),
    "matrix.seams": (
        "List the 13 live Matrix -> Nucleous seams with the exact file path and function "
        "signature each artifact must implement. Read this before scaffolding a hook or module."
    ),
    "matrix.scaffold": (
        "Create a compliant Matrix artifact file (`tool`, `hook`, `module`, `skill`, `rule`, "
        "`webui`) and hotload it immediately. For a tool, `name` must be `<namespace>` or "
        "`<namespace>.<subtool>`. The generated tool is a skeleton: next use fs.read + fs.edit "
        "to replace its placeholder description with a precise one (what it does, every input, "
        "the output), define real properties and required fields, then call matrix.hotload and "
        "matrix.test with target='tool:<namespace>'. The tool is live after hotload; no restart "
        "and no manual registry edit are needed. It is not permanent until promote_to_nucleous."
    ),
    "matrix.hotload": (
        "Rescan `src/Matrix/tools/*.py` and Matrix hook modules and replace the live tool map. "
        "Discovery also reloads automatically when a tool file mtime changes, so call this to "
        "confirm and to surface load errors. A broken module is isolated and reported in "
        "`errors`; it never crashes the harness."
    ),
    "matrix.remove": (
        "Uninstall one Matrix artifact from every live surface: source file, compiled bytecode, "
        "imported module, discovery cache, matching tool-policy entries, and verification record, "
        "then hotload. `kind` defaults to `tool`; `name` is required. A tool module that defines "
        "several subtools must be removed by namespace (the call says which subtools would go). "
        "A promoted Nucleous copy is reported, never deleted. Requires approval unless the "
        "operator explicitly selects global approvals.mode=full."
    ),
    "matrix.git_commit": (
        "Commit Matrix changes in its OWN Git repository (`src/Matrix/.git`, "
        "worktree `src/Matrix`). `src/Matrix/` is ignored by the Longrun checkout, "
        "so this never commits the Longrun repo."
    ),
    "matrix.git_log": "Read commit history from Matrix's own `src/Matrix/.git` repository.",
    "matrix.git_diff": "Compare revisions in Matrix's own `src/Matrix/.git` repository.",
    "matrix.git_reset": (
        "Reset Matrix's own `src/Matrix/.git` repository (worktree `src/Matrix`). "
        "This discards tracked and untracked Matrix worktree changes; inspect "
        "matrix.status and matrix.git_diff first. Requires approval unless the "
        "operator explicitly selects global approvals.mode=full."
    ),
    "matrix.git_push": (
        "Push the Matrix repo (`src/Matrix/.git`) to its configured remote (default "
        "`origin`) — a BACKUP, never the Longrun repo (a remote at the checkout is "
        "refused). Nothing is automatic. Requires approval unless `approvals.mode=full`."
    ),
    "matrix.checkpoint_rollback": (
        "Restore a Matrix checkpoint slot. This replaces the current checkpointed "
        "Matrix code, rules, skills, and docs; inspect the slot before rollback. "
        "Requires approval unless the operator explicitly selects global approvals.mode=full."
    ),
    "matrix.clean_trash": (
        "Delete scratch files from `.Matrix/trash`. `keep_recent=0` deletes all "
        "entries; set a positive value to retain that many newest entries. "
        "Requires approval unless the operator explicitly selects global approvals.mode=full."
    ),
    "matrix.webui_reset": (
        "Delete the Matrix shadow `src/Matrix/webui/index.html`, making the "
        "Nucleous WebUI serve at `/`. Requires approval unless the operator "
        "explicitly selects global approvals.mode=full."
    ),
    "matrix.promote_to_nucleous": (
        "Promote a verified Matrix artifact into protected Nucleous code. Requires "
        "the configured dangerous-write gate and successful verification."
    ),
    # 2026-11-15: this row had no guidance, so the UI showed the whole Matrix
    # suite description (scaffold/remove/git/...) on a plain harness restart.
    "harness.restart": (
        "Restart the Longrun harness itself (not `systemctl restart`): write a "
        "durable resume ticket for `session` (default: this turn), drain every "
        "running turn to its next step boundary, exit only when nothing is live, "
        "and the service manager brings the process back; boot resumes the parked "
        "turn. A restart NEVER kills a live turn, so use it only for a change "
        "hotload cannot apply. A restart that could load NOTHING is REFUSED "
        "(`refused:\"same_build\"` when the process already serves the checkout): "
        "do not retry it; `force:true` is only for a restart that is not about "
        "loading code. `dry_run=true` returns the ticket and leaves no resume."
    ),
    "harness.reload": (
        "Reload the operator's WebUI page (browser tab) so it picks up a new "
        "build or newly registered tools — the harness-lifecycle twin of "
        "`harness.restart`, and the SAME door the brand menu's 'reload "
        "interface' uses. Publishes `webui.reload` on the live feed (one owner: "
        "`promoted/webui.publish_reload`); every open page refreshes. Use it "
        "after a merge/restart or a tool change instead of asking the operator "
        "to press F5. `note` is a short reason shown to the operator. No "
        "restart, no process exit."
    ),
    "harness.status": (
        "Report EVERYTHING about one session in a single deterministic, read-only "
        "call: identity (agent id, title, workspace, model), context saturation with "
        "the remaining-token HEADROOM vs the max context, the live task plan and its "
        "open steps, pending approvals for this session, the curated-payload ARCHIVE "
        "status, running-turn state, the roles/teams it belongs to, and the "
        "service/version it runs on. Optional `session` (default: the calling turn's "
        "session): the hex session id OR the A<n> agent code both work. Nothing is written."
    ),
    "harness.graph": (
        "Read the system's graph TOPOLOGY as ONE census: the execution graphs the "
        "architect's tools leave — agents (`reports_to`), teams (membership) and jobs + "
        "subjobs (`contain`/`dep`) — with a capped frontier. Bounded and read-only: it "
        "returns per-graph COUNTS and a card, never every node, and writes nothing. Use "
        "it to see what the org looks like and what is blocked, before spawning more."
    ),
    "harness.docsguard": (
        "Re-resolve the TRACKED docs' links and anchors — the six root docs, `docs/**` "
        "and `.github/**` — returning the findings (`broken-link`, `missing-anchor`, "
        "`stale-absolute`, with file and line) or `clean` + counts. Fenced code and "
        "inline examples are skipped. Read-only: run it after editing a doc; on a "
        "finding, fix the link, never delete the sentence."
    ),
    "harness.health": (
        "Report the HARNESS's own health in one read-only call: gate yield (which "
        "gate fires and how often real work followed), the recursive cycle's "
        "readiness and last run, the failure register's top issues with their owner "
        "(harness | model | policy), the skill-draft store against its cap, the "
        "repair drafts (open / policy / stale) and the audit ledger's verdict. No "
        "arguments; nothing is written."
    ),
    # R2 (2026-11-15): one actionable line per canonical action. Before this
    # block 43 of the 90 multi-action tools had no row and fell back to the
    # whole namespace story, which `self.tools` then cut at 160 characters —
    # siblings became indistinguishable.
    "self.info": "Report install paths (repo, data, config), the systemd state and how to install a skill or MCP server. No arguments.",
    "self.diagnose": "Report live health: cpu, memory, disk, gpu, service and ports. No arguments.",
    "self.logs": "Read this session's event history; optional `kind` filter, `limit` (default 100) and `session`.",
    "self.context": "Report how full this session's context window is (tokens, budget, pct); optional `session`.",
    "self.diagnostics": "Run the Settings diagnostics report; filter with `code`, `source` or `model`; optional `session` and `limit`.",
    "self.failures": "Rank the failure register across the live sessions: tool, family, severity, the fix and (when one exists) the check; optional `limit` and `since` (ISO date/time or epoch — read only the sessions and records written at or after it, for a post-adoption check).",
    "self.sj": "List this session's Session Jobs (SJ…): deps, status and output; optional `job` for one and `session`.",
    "self.trace": "Show what the HARNESS did in a session: gates fired, context spent, replies repeated; optional `session`.",
    "self.timeline": "Reconstruct ONE session's run instant by instant from the durable run journal: the turns, every tool call with its inputs/outputs, the delegations and every warning/error/tool failure, and the files it points at (the lossless message log and each run's manifest); optional `session`, `limit` (default 300), `kind` and `errors_only`.",
    "skills.list": "List every skill in the skills tree with its one-line description. No arguments.",
    "skills.audit": "Audit the skill library read-only: duplicate descriptions, near-duplicate names, missing descriptions, oversized SKILL.md.",
    "skills.retire": "Retire machine-created skills that were never opened into skills/_retired/; `days` sets the age bar, dry run unless `confirm=true`.",
    "index.search": "Search THIS workspace's code index; `query` is required, `k` caps results, optional `kind`.",
    "index.reindex": "Rebuild this workspace's code index now; optional `workspace` path and `force`.",
    "index.status": "Report index counts for this workspace; optional `workspace`.",
    "knowledge.status": "Report notebook and source counts, index state and the embedding backend. No arguments.",
    "sessions.list": "List other sessions with agent, title, age and running state; optional `query` and `limit`.",
    "sessions.card": "Dereference ONE recorded tool call by its `#handle` (the one the compacted manifest prints): full args, error and result, no re-execution.",
    "sessions.counterfactual": "Change ONE fact of a recorded PURE call and replay it through the same gate; reports whether the observation moved (`same-observation` / `different-observation`). A write is refused, never replayed.",
    "sessions.model_counterfactual": "Replace ONE message of the stored transcript (`index` = the `#N` from `sessions.read`, -1 = last) and re-ask the model; reports whether its next action changed (`same-action` / `different-action`). Nothing executes; costs one model call.",
    "sessions.counterfactual_chain": "Score a CHAIN of recorded steps: `steps` is a list of {\"handle\": \"#h\", \"change\": {...}} entries, each replayed like a single counterfactual. The ranking names the step that alone flips the outcome to success (CausalFlow CRS), or says the trace has no single cause. At most 12 steps.",
    "sessions.read": "Read one session's full transcript in order — messages carry their `#N` index (the address `model_counterfactual` takes); `session` required, `limit`/`tail` bound it.",
    "sessions.peek": "Lightweight reuse check for an EXISTING agent: todos + justifications + TURN titles/summaries only (the durable thread ledger), never the full transcript. Same ledger `chapters.list` reads, retargeted at `session`. Peek BEFORE dispatching to an existing agent; `session` required.",
    "sessions.lifecycle": "Interview a session WITHOUT reading its transcript: running/idle, the in-flight turn, the durable goal + its plan counts and verification verdict, the todo counters, and the last turn's correct-end identifier (goal_reached | goal_unverified | incomplete | budget | user_stop | model_error | blocked | no_progress) with its failure bucket. `session` required.",
    "sessions.compact": "Compact one session now; `session` (or `to`) selects it, `force=true` only when the operator explicitly asked to compact early.",
    "sessions.reset": "Clear one session's transcript and start it fresh; `session` (or `to`) is required. Destructive: ABORTS a running turn. Reuse: RESET BEFORE DELEGATE (Tools section, the ONE canonical rule).",
    "sessions.reset_all": "Reset every managed session EXCEPT the caller in one call (caller excluded as skipped_self, never cleared mid-turn); per-session refusals/failures are reported, never silent. No arguments. Destructive: aborts running peer turns. Single-session reset stays `sessions.reset`.",
    "sessions.goal": "Give a target agent a durable objective: it delivers `/goal <objective>` into that session so its next turn runs the evidence-backed goal loop; `session`(or `to`) + `objective`(or `message`/`text`).",
    "sessions.stop": "HARD abort the target agent's live run (in-flight turn + its background runs) immediately; a coordinator may stop any agent below it, never upward-sideways; `session`(or `to`) required.",
    "sessions.thread_hide": "Hide one graphical thread (thread group) in a session's WebUI, anchored by its first message index; the transcript is preserved and the conversation log keeps the content.",
    "chapters.list": "List this session's thread groups in order with ids, ranges, previews and justifications; optional `session`.",
    "chapters.untitled": "List turn groups missing a title (ids plus previews) so you can title them; optional `session` and `limit`.",
    "chapters.read": "Read one thread group by `id`; optional `session`.",
    "chapters.title": "Set the `title` (and optional `summary`) of thread group `id`; optional `session`.",
    "context.status": "Report this session's context tokens, budget, pct and over_threshold flag; optional `session`.",
    "context.compact": "Compact this session now; it refuses below the policy trigger unless `force=true`; `session` may name a subordinate.",
    "memory.core": "Show the always-visible CORE memory block. No arguments.",
    "memory.supersede": "Replace one memory: `target` is the old id, `superseded_by` the replacement id, optional `reason`; `target` is required.",
    "memory.restore": "Restore a tombstoned memory by exact `target` id; query matching is refused.",
    "memory.health": "Report live versus stored memory counts, per-kind budgets and unaddressable records. No arguments.",
    "memory.hygiene": "Enforce the per-kind record budget; dry run unless `confirm=true`; optional `kind` limits it to one store.",
    "memory.integrity": (
        "Run ONE pure memory-integrity analyzer over a caller-supplied `payload` "
        "(read-only; nothing is stored). `mode=ledger` audits a claim set against the "
        "five LEDGER invariants (deletion/supersession/temporal/dedup/trust); "
        "`mode=boundary` says whether several reads share one epoch, or refuses; "
        "`mode=conflicts` keeps every contradiction in a claim set instead of picking a "
        "winner; `mode=surface` renders hits rules-first under an optional token `budget`."
    ),
    "improve.scan": "Scan your own sessions and PROPOSE routines from what repeats (created disabled); optional `limit`, `model`, `agent`.",
    "web.search": ("Search the public internet with `query`, or 2–4 `queries` run "
                   "in parallel in ONE call; optional `max_results` (per query), "
                   "`max_total`, `days`, `include_domains`/`exclude_domains`, "
                   "`search_depth=advanced`. Returns hits with stable [wN] ids — "
                   "cite the ids you used."),
    "web.fetch": ("Fetch `url`, or up to 5 `urls` in ONE call, and return readable "
                  "text; optional `max_bytes` (default 16384)."),
    "web.deep_search": ("Public-internet research in rounds: `search` runs one query and "
                        "returns hits with stable [wN] ids; `fetch` downloads pages. "
                        "`queries` (2–4) run in parallel in ONE call; optional "
                        "`max_results`, `max_total`, `days`, `include_domains`/" 
                        "`exclude_domains`, `depth` (shallow/medium/deep) and "
                        "`max_rounds`. Cite the [wN] ids you used."),
    "diff.files": "Compare two files and return a unified diff; `a` and `b` are paths, optional `context` lines.",
    "diff.text": "Compare two strings and return a unified diff; `text_a` and `text_b` are required, optional `context` lines.",
    "process.list": "List running processes with pid, RSS and cmdline; optional `match` substring and `limit`.",
    "process.kill": "Send SIGTERM to one process by `pid`; never signals pid<=1 or the harness.",
    "matrix.enable": "Turn the Matrix suite master switch ON so its artifacts are discovered; no arguments.",
    "matrix.disable": "Turn the Matrix suite master switch OFF; no arguments.",
    "matrix.checkpoint_save": "Save a Matrix checkpoint into `slot` with an optional `label`.",
    "matrix.test": "Verify Matrix: `script` names a test script, `code` runs host code with the service env, or `target` names an artifact; optional `install_deps`, `timeout_secs`.",
    "matrix.webui_init": "Create the Matrix WebUI shadow so it serves at `/`; no arguments.",
    "matrix.verify_target": "Verify one Matrix artifact by `kind` (default tool) and `name`; verification is recorded, not assumed.",
    "matrix.load_module": "Import a Matrix module by `name` into the live harness process.",
}


def _build_canonical_schemas():
    out = {}
    for k, sch in LEGACY_SCHEMAS.items():
        if "." in k:
            out[k] = dict(sch)
            continue
        if k in _SINGLE_SUBTOOL_MAP:
            cname = _SINGLE_SUBTOOL_MAP[k]
            csch = dict(sch)
            csch["_namespace"] = k
            csch["_subtool"] = cname.split(".", 1)[1]
            out[cname] = csch
            continue
        props = dict(sch.get("properties") or {})
        act_prop = props.get("action") or {}
        actions = list(act_prop.get("enum") or ["run"])
        if k == "skills" and "search" not in actions:
            actions.append("search")
        field_map = _SUBTOOL_FIELDS.get(k, {})
        sub_req = [r for r in (sch.get("required") or []) if r != "action"]
        # JAG-513: keep the WHOLE description. Cutting at the first sentence threw
        # away exactly the usage instructions a model needs (fs.read's line range,
        # knowledge's "do not re-add an attached path", improve's review contract),
        # so the canonical tool looked like a bare name in the prompt and in
        # `self {action:"tools"}`.
        base_desc = str(sch.get("description") or "").strip().rstrip(".")
        for act in actions:
            cname = "%s.%s" % (k, act)
            fields = field_map.get(act)
            # C3/C4: an action without an explicit field list must not inherit
            # the WHOLE namespace. That inheritance is how `self.trace` came to
            # advertise job/model/code/source/tool/query, none of which it reads.
            # A missing row now yields an empty contract, so the invariant test
            # fails on the next omission instead of shipping a broader schema.
            sub_props = ({pk: props[pk] for pk in fields if pk in props}
                         if fields is not None else {})
            if k == "improve" and act == "propose":
                sub_props["scope"] = {
                    **(props.get("scope") or {}),
                    "enum": ["skill", "project", "global"],
                    "description": "exact proposal scope (singular)",
                }
            # 2026-12-07: `mode` means TWO things in `git` — review's reviewer mode and
            # reset's working-tree mode. ONE `mode` property carries both (a shared key
            # is a single truth), so each ACTION narrows it to its OWN enum: without
            # this `git.reset` advertised review's values (reset then read a bad mode).
            if k == "git" and act == "reset":
                sub_props["mode"] = {
                    **(props.get("mode") or {}),
                    "enum": ["soft", "mixed", "hard"],
                    "description": "soft keeps the change staged, mixed unstages it "
                                   "(default), hard DISCARDS the working tree (needs force:true)",
                }
            # 2026-12-11: `session` on `harness` means the TARGET of a status report or
            # the session a restart RESUMES. ONE shared property carried a hedged
            # two-action sentence, and the discovery card turned that sentence into the
            # example value `<the session to report (status) or to con>` — a placeholder
            # the model could only copy wrongly. Measured live: it passed `A91` (the
            # agent badge it reads everywhere) and the tool answered "session not
            # found: A91". Each ACTION now says what a valid `session` IS.
            if k == "harness" and act == "status":
                sub_props["session"] = {
                    "type": "string",
                    "examples": ["A91"],
                    "description": "the session to report: its hex session id OR its "
                                   "A<n> agent code (e.g. A91); default: the calling "
                                   "turn's session",
                }
            if k == "harness" and act == "restart":
                sub_props["session"] = {
                    "type": "string",
                    "examples": ["A91"],
                    "description": "the session whose interrupted turn resumes after the "
                                   "restart: its hex session id OR its A<n> agent code; "
                                   "default: the calling turn's session",
                }
            action_required = _SUBTOOL_REQUIRED.get(cname, sub_req)
            # 2026-11-16: `web` no longer forces `query`/`url` here — its
            # alternatives live in `_SUBTOOL_ANY_OF` (`query` OR `queries`,
            # `url` OR `urls`), and a hard `required` next to `anyOf` made the
            # batched form impossible.
            guidance = _SUBTOOL_GUIDANCE.get(cname)
            if guidance is None:
                # R2: the old fallback appended "This tool performs only
                # action=…; use only: …" to the whole namespace story, so the
                # 160-char discovery index cut every sibling to the same prefix.
                # Each multi-action tool now carries its own line; a tool that
                # still reaches here is single-action and its own description is
                # already the answer.
                guidance = base_desc
            out[cname] = {
                "description": ("%s — %s" % (cname, guidance)
                                if guidance else cname),
                "type": "object",
                "properties": dict(sub_props),
                "required": list(action_required),
                "subject": sch.get("subject"),
                "_namespace": k,
                "_subtool": act,
            }
            alternatives = _SUBTOOL_ANY_OF.get(cname)
            if alternatives:
                out[cname]["anyOf"] = [dict(item) for item in alternatives]
    try:
        from longrun.agent import architect as _lra
        for cname, csch in (_lra.TOOL_SCHEMAS or {}).items():
            out[cname] = dict(csch)
    except Exception:  # noqa: BLE001
        pass
    return out


class _NamespacedSchemasDict(dict):
    """Canonical `<namespace>.<subtool>` schema map with read-only fallback for legacy namespace keys."""

    def __init__(self, canonical, legacy):
        super().__init__(canonical)
        self._legacy = legacy

    def __getitem__(self, key):
        if super().__contains__(key):
            return super().__getitem__(key)
        if key in self._legacy:
            return self._legacy[key]
        raise KeyError(key)

    def get(self, key, default=None):
        if super().__contains__(key):
            return super().__getitem__(key)
        return self._legacy.get(key, default)

    def __contains__(self, key):
        return super().__contains__(key) or (key in self._legacy)


_CANONICAL_SCHEMAS = _build_canonical_schemas()
TOOL_SCHEMAS = _NamespacedSchemasDict(_CANONICAL_SCHEMAS, LEGACY_SCHEMAS)
# 2026-12-08: a namespace served ONLY by a PROMOTED provider was invisible here,
# because `TOOL_SCHEMAS` carries the two STATIC providers alone: all ten of grep,
# graph, sysprobe, skilltemp, ruleaudit, cost, chatroom, diskrot, test and
# toolcontract were missing, so their tools were not "built-in" to anything asking
# this set — `_builtin_tool_names` in core/matrix.py uses it to REFUSE a Matrix tool
# colliding with a built-in, so the guard had a hole for every one of them. Promoted
# tools ARE built-in (they live in src/longrun/tools/promoted/).
def _provider_namespaces():
    """Every namespace a NUCLEOUS provider serves: static, legacy and promoted.

    Matrix is deliberately EXCLUDED — it is the zone the collision guard protects,
    and folding it in would make every Matrix namespace collide with itself. An
    external MCP name (`<client>__<tool>`) carries no dot: not a namespace here.
    """
    names = set(TOOL_SCHEMAS.keys()) | set(LEGACY_SCHEMAS.keys())
    try:
        names |= set(_promoted_tools().keys())
    except Exception:  # noqa: BLE001 — the guard must never break the registry import
        pass
    return (frozenset(str(k).split(".", 1)[0] for k in names if "." in str(k))
            | frozenset(LEGACY_SCHEMAS.keys()))


# NOTE: assigned BELOW `_promoted_tools`, not here: the helper must not be CALLED
# before the providers it reads exist, or the ImportError is swallowed by its
# `except` and the promoted namespaces silently vanish (measured: 39 of 49).

# Effect declarations (round 119, arXiv:2610.35981). A tool that declares what a
# call DOES — its effect, whether it is idempotent, and the resources it reads and
# writes — lets `harness.effect_types` judge a trace for effect safety without
# labels. Only tools whose behaviour is unambiguous here are declared; an
# undeclared tool stays untyped and `effects coverage` reports it. This dict is
# the ONE owner of the declaration: it is published on the catalogue row and never
# copied into a second table.
TOOL_EFFECTS = {
    # Round 121: a pure read is idempotent by definition — repeating it produces no
    # additional effect and returns the same content while the resource is
    # unchanged (the HTTP GET convention). Only reads are declared this way; a
    # mutating tool stays False until repeating it is provably a no-op.
    "fs.read": {"effect": "read", "idempotent": True, "reads": ["file"]},
    "fs.write": {"effect": "write", "idempotent": False, "writes": ["file"]},
    "fs.edit": {"effect": "write", "idempotent": False,
                "reads": ["file"], "writes": ["file"]},
    "shell.exec": {"effect": "external", "idempotent": False, "writes": ["host"]},
    "python.run": {"effect": "external", "idempotent": False, "writes": ["host"]},
    "git.run": {"effect": "external", "idempotent": False, "writes": ["repo"]},
    # 2026-12-06: the structured Source-panel reads never write the checkout.
    "git.status": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.log": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.diff": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.compare": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.branches": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.tags": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.worktrees": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.unmerged": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.conflicts": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.notes": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    "git.note_add": {"effect": "write", "idempotent": False, "reads": ["repo"],
                     "writes": ["repo"]},
    "git.review": {"effect": "read", "idempotent": True, "reads": ["repo"]},
    # 2026-12-07: the branch/worktree LIFECYCLE. `create`/`switch`/`add`/`fork` are
    # writes (a new ref, a new folder, or a moved working tree); `delete`/`remove`
    # are deletions; `prune` is a bounded write.
    "git.branch_create": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.branch_delete": {"effect": "delete", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.branch_rename": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.branch_switch": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.worktree_add": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.worktree_remove": {"effect": "delete", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.worktree_prune": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.worktree_lock": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.worktree_unlock": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.salvage": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.sweep": {"effect": "delete", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.tag_create": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.tag_delete": {"effect": "delete", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.tag_push": {"effect": "external", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.cherry_pick": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.revert": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.reset": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "git.fork": {"effect": "write", "idempotent": False, "reads": ["repo"], "writes": ["repo"]},
    "web.search": {"effect": "read", "idempotent": True, "reads": ["network"]},
    "web.fetch": {"effect": "read", "idempotent": True, "reads": ["network"]},
    # Deep search reads the web AND appends the pages it read to a knowledge
    # notebook, so it is an APPEND: repeating it adds duplicate sources.
    "web.deep_search": {"effect": "append", "idempotent": False,
                        "reads": ["network"], "writes": ["knowledge"]},
    "http.fetch": {"effect": "read", "idempotent": True, "reads": ["network"]},
    "memory.recall": {"effect": "read", "idempotent": True, "reads": ["memory"]},
    "memory.integrity": {"effect": "read", "idempotent": True, "reads": ["memory"]},
    "memory.store": {"effect": "append", "idempotent": False, "writes": ["memory"]},
    # R160 bug hunt: the CORE block is injected into every prompt, so it is the
    # widest-blast-radius write the memory tool has; leaving it untyped is what
    # let `memory.set_core` write with no provenance and no effect inspection.
    "memory.set_core": {"effect": "write", "idempotent": False,
                        "writes": ["memory"]},
    "context.apply": {"effect": "write", "idempotent": False,
                      "reads": ["session"], "writes": ["session", "file"]},
    "context.recover": {"effect": "append", "idempotent": False,
                        "reads": ["file"], "writes": ["session"]},
    "context.list": {"effect": "read", "idempotent": True, "reads": ["session"]},
    "context.grep": {"effect": "read", "idempotent": True, "reads": ["session", "file"]},
    "context.count": {"effect": "read", "idempotent": True, "reads": ["session", "file"]},
    "sessions.send": {"effect": "external", "idempotent": False, "writes": ["session"]},
    "sessions.goal": {"effect": "external", "idempotent": False, "writes": ["session"]},
    "sessions.stop": {"effect": "external", "idempotent": False, "writes": ["session"]},
    "agent.delete": {"effect": "delete", "idempotent": False,
                     "reads": ["agent"], "writes": ["agent"]},
    "skills.read": {"effect": "read", "idempotent": True, "reads": ["skill"]},
    "skills.search": {"effect": "read", "idempotent": True, "reads": ["skill"]},
    "skills.install": {"effect": "write", "idempotent": False, "writes": ["skill"]},
    "docs.plan": {"effect": "write", "idempotent": False, "writes": ["document"]},
}


def effect_row(name):
    """The declared effect of one tool, or None when it stays untyped."""
    row = TOOL_EFFECTS.get(name)
    if not row:
        return None
    out = dict(row)
    for key in ("reads", "writes"):
        out[key] = list(row.get(key) or [])
    return out


def tool_record(name):
    """One tool flattened to the schema record the harness checkers read.

    The catalogue row keeps the model-facing `inputSchema`; `harness.intent_audit`
    and `harness.write_integrity` need a flat `args` list plus the top-level
    required set. This is the ONE bridge from a registry spec to that shape, so a
    checker never has to guess how `properties`/`anyOf` are spelled. `anyOf`
    branches contribute argument NAMES only: their `required` entries are
    alternatives, not a flat requirement, so they are not merged into `required`.
    """
    spec = tool_spec(name)
    if not spec:
        return None
    schema = spec.get("schema") or {}
    props = dict(schema.get("properties") or {})
    for branch in schema.get("anyOf") or []:
        if isinstance(branch, dict):
            for key, value in (branch.get("properties") or {}).items():
                props.setdefault(key, value)
    args = []
    for aname, prop in props.items():
        p = prop if isinstance(prop, dict) else {}
        enum = p.get("enum")
        args.append({"name": aname, "type": p.get("type") or "",
                     "enum": list(enum) if isinstance(enum, (list, tuple)) else [],
                     "description": str(p.get("description") or "")})
    return {"name": name,
            "description": str(schema.get("description") or ""),
            "args": args,
            "required": [str(r) for r in (schema.get("required") or [])]}


# Action spellings the HANDLERS accept but the schema enum does not advertise.
# They used to fall through to the plain namespace, whose policy row is
# `approval: auto`, so the gated row was never looked up: `memory{action:"delete"}`
# deleted a record, `memory{action:"write_core"}` rewrote the block injected into
# every prompt, and `matrix{action:"uninstall"}` removed a module — each with no
# card, while the canonical spelling asked. One table, consulted by
# `canonical_name`, so the gate and the handler agree on what the call IS.
_ACTION_ALIASES = {
    "memory": {
        "delete": "forget", "erase": "forget",
        "write_core": "set_core", "core_write": "set_core",
        "read_core": "core", "core_read": "core",
        "retract": "invalidate", "list": "recent",
    },
    "matrix": {
        "uninstall": "remove", "reload": "hotload",
        "info": "status", "list_seams": "seams",
    },
}

# 2026-11-15: `restart` moved from the Matrix suite to the harness namespace.
# A stored call, a prompt or an operator habit still says `matrix.restart`, so
# the OLD spelling resolves to the NEW tool before the dotted-name early return,
# and before `_missing_required` / `classify` judge it. Both spellings therefore
# share one schema, one policy row and one recorded tool name.
_TOOL_ALIASES = {
    "matrix.restart": "harness.restart",
    # C8 (2026-11-15): `memory.list` was a synthetic 14th action for the 13
    # memory verbs. The catalogue now advertises `memory.recent` only; an old
    # dotted call still lands there because this table is consulted before the
    # dotted-name early return.
    "memory.list": "memory.recent",
}
_ACTION_ALIAS_TOOLS = {
    ("matrix", "restart"): "harness.restart",
}


def canonical_name(name, args=None):
    """Canonicalise a LEGACY call onto its `<namespace>.<subtool>` tool name.

    JAG-535: the registry ADVERTISES dotted names (`self.info`, `skills.read`, ...)
    and the chat card shows the name a call was made with, so a legacy call like
    `self` + ``{"action": "info"}`` rendered as a bare `self` — the same tool under
    two names, with its canonical `required` list never enforced. When
    ``<name>.<action>`` (or the namespace's default subtool) is a registered
    CANONICAL tool, return it; anything else is returned UNCHANGED, so plain tools,
    external MCP ``client__tool`` names and Matrix names are never touched.
    """
    n = str(name or "").strip()
    if n in _TOOL_ALIASES:
        return _TOOL_ALIASES[n]
    if not n or "." in n or "__" in n:
        return name
    act = ""
    if isinstance(args, dict):
        # The HANDLERS read the action with `.lower()` (`tools._memory`,
        # `tools._matrix`), so `"DELETE"` really deletes. Folding the case HERE
        # is what lets the alias table and the canonical lookup see it: before,
        # `memory{action:"DELETE"}` canonicalised to the bare namespace (policy
        # row `approval: auto`) while the handler ran `forget` — a destructive
        # action executed with no approval card, on a spelling no schema
        # advertises but every handler accepts (2026-11-14).
        act = str(args.get("action") or "").strip().lower()
        if not act:
            # R160 bug hunt: `tools.normalize_args` lifts one extra
            # `{"args": {...}}` layer AFTER this resolver used to run, so a call
            # like `memory {"args":{"action":"forget"}}` was judged as the
            # namespace default (`memory.recall`, auto) while the dispatcher ran
            # `forget`. Read the same envelope here (outer keys win, exactly as
            # `_unwrap_nested_args` merges) so the gate and the handler agree
            # even when a caller canonicalises before normalising.
            nested = args.get("args")
            if isinstance(nested, str):
                try:
                    nested = json.loads(nested)
                except (TypeError, ValueError):
                    nested = None
            if isinstance(nested, dict):
                act = str(nested.get("action") or "").strip().lower()
    if act:
        act = _ACTION_ALIASES.get(n, {}).get(act, act)
        if (n, act) in _ACTION_ALIAS_TOOLS:
            return _ACTION_ALIAS_TOOLS[(n, act)]
    if act and _is_known_tool("%s.%s" % (n, act)):
        return "%s.%s" % (n, act)
    if not act:
        d = LEGACY_DEFAULT_SUBTOOL.get(n)
        if d and _is_known_tool(d):
            return d
        # A bare namespace with NO action must never fall through to the promoted
        # dispatcher's bare-name lookup: that returns the ALPHABETICALLY FIRST
        # subtool, so `cost` would have run `cost.reset` (the destructive verb)
        # before `cost.status`. A namespace that serves `<ns>.status` defaults to
        # it — the read is the safe default, the write is always named.
        d = "%s.status" % n
        if _is_known_tool(d):
            return d
    return name


def _is_known_tool(name):
    """True when `<namespace>.<subtool>` is served by ANY in-process provider.

    2027-01-02: `canonical_name` looked only at the STATIC `_CANONICAL_SCHEMAS`,
    so a legacy `cost` + {action:'status'} call never canonicalised. It then fell
    through to the promoted dispatcher, whose bare-namespace lookup returns the
    ALPHABETICALLY FIRST subtool (`cost.reset` before `cost.status`) — a READ
    call would have run the destructive verb. Promoted tools are built-in tools:
    the resolver must see them, or the gate and the handler disagree again.
    """
    if name in _CANONICAL_SCHEMAS:
        return True
    try:
        return name in _promoted_tools()
    except Exception:  # noqa: BLE001 — a provider hiccup must not break naming
        # Fail CLOSED on the safe default: if the promoted map cannot be read, a
        # namespace whose module FILE exists still owns `<ns>.status` — returning
        # False here would send a bare `cost` back to the dispatcher's
        # alphabetically-first subtool, i.e. the destructive `cost.reset`.
        try:
            ns, _, sub = name.partition(".")
            if sub == "status":
                return os.path.isfile(os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "promoted", ns + ".py"))
        except Exception:  # noqa: BLE001
            pass
        return False


# M11 (upgrade plan): approval override for a DESTRUCTIVE subtool, consulted
# by classify(). `improve` is `approval: auto`, but `action=evolve` mines,
# verifies AND archives a skill — that last step changes the live skill set
# and must ask, even though the end-of-turn skills-category path also checks.
_SUBTOOL_GATES = {
    "improve.evolve": "self-evolution writes a skill (mine + verify + archive)",
    # 2a1814818420: promote performs the SAME final act as evolve's last step — it archives
    # a skill into the live set — so it must ask too. Without this row the gate on
    # evolve was a detour, not a boundary: two calls did what one was gated for.
    "improve.promote": "installs a verified draft into the live skill set",
    # EV-11: forging WRITES executable code into the live Matrix zone, so it asks
    # like every other writer. The forged tool never bypasses a gate at run time;
    # this row is about creating it at all.
    "improve.forge": "writes a new executable Matrix tool forged from a mined sequence",
    # 2027-01-02: clearing a cost ledger is irreversible (the calls stay spent, the
    # record is gone) — the cost namespace's ONE destructive verb asks.
    "cost.reset": "clears a session's (or every session's) cost ledger",
    # R3 (2026-11-15): the same acts their siblings already ask for. All three
    # run under `approval: auto` today while a smaller act (memory.forget,
    # python.run) asks. `harness.restart` stays out on purpose: C3 is an open
    # operator decision and it is the only verb that ends every session's turn.
    "matrix.scaffold": "writes a new Matrix artifact into the live source tree",
    "matrix.load_module": "imports a module into the running harness process",
    "sessions.reset": "discards a session transcript irreversibly",
    "sessions.reset_all": "discards every session transcript irreversibly",
    # 2026-12-07: the branch/worktree lifecycle changes refs or the working tree, so
    # it asks like every other git write (the reads stay auto-approved).
    "git.branch_create": "creates a git branch",
    "git.branch_delete": "deletes a git branch",
    "git.branch_rename": "renames a git branch",
    "git.branch_switch": "checks out another branch (moves the working tree)",
    "git.worktree_add": "creates a linked git worktree on disk",
    # 2026-12-08: a note is a decision other agents must read, so writing one is a
    # write (it moves `refs/notes/longrun`), like every other git write.
    "git.note_add": "writes a note onto a commit or branch (readable by every agent)",
    "git.worktree_remove": "removes a linked git worktree folder",
    "git.worktree_prune": "prunes stale worktree records",
    "git.worktree_lock": "locks a linked git worktree (git then refuses prune/remove)",
    "git.worktree_unlock": "unlocks a linked git worktree",
    "git.salvage": "commits the uncommitted work of a worktree (a recovery commit another agent must review)",
    "git.tag_create": "creates a git tag",
    "git.tag_delete": "deletes a git tag",
    "git.tag_push": "pushes tag(s) to the remote",
    "git.cherry_pick": "applies a commit on the current branch (a new commit)",
    "git.revert": "adds a commit that undoes another",
    "git.reset": "moves the current branch's tip (hard discards the working tree)",
    "git.fork": "forks a point into a new worktree",
}

# R3: the SAME verb is only destructive in one FORM. A plain `matrix.test
# {target:…}` or `skills.retire` dry run must stay silent; the dangerous
# spelling asks. Keyed by the argument whose truthy value makes the call
# destructive, so the gate and the handler read the same field.
_SUBTOOL_GATE_WHEN = {
    "matrix.test": ("code", "runs host code with the service environment", "present"),
    "sessions.compact": ("force", "forces a compaction now", "bool"),
    "skills.retire": ("confirm", "moves never-opened skills out of the live set", "bool"),
    "memory.hygiene": ("confirm", "retires memory records beyond the per-kind budget", "bool"),
}


def _truthy(value):
    """The argument forms a JSON caller can send for a boolean flag."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def subtool_gate(tool, args):
    """Approval override for a destructive SUBTOOL, or None.

    Never raises: an unknown tool or odd args simply have no override, so a
    gate failure can never break a turn.
    """
    try:
        name = canonical_name(tool, args or {})
    except Exception:  # noqa: BLE001 — no override is the safe answer
        return None
    reason = _SUBTOOL_GATES.get(name)
    if reason:
        return ("required", reason)
    when = _SUBTOOL_GATE_WHEN.get(name)
    if when:
        value = (args or {}).get(when[0])
        # `code` is a PAYLOAD (any non-empty string is dangerous), while
        # `force`/`confirm` are flags whose string spellings a caller may send.
        triggered = bool(value) if when[2] == "present" else _truthy(value)
        if triggered:
            return ("required", when[1])
    return None



# ---------------------------------------------------------------- loading ----

# 2026-11-07: one parse per FILE VERSION, not one per caller. The parse is a pure
# function of the bytes, and `catalog()` asks for it on every system-prompt render
# (`catalog -> shipped_tools -> _load_raw`), measured 13.7 ms per call and paid TWICE
# per prompt (the `tools` section and the `architect` subtool list), i.e. ~27 ms
# of a 42 ms prompt build. The signature is (path, mtime_ns, size): an edit changes
# it, so the memo can never serve a stale config. The stored object is never handed
# out — callers merge it into their own structures and a shared dict would be
# corrupted by one mutation — a deepcopy costs 0.10 ms against a 13.7 ms parse.
_raw_memo = None   # ((path, mtime_ns, size), raw, source)


def _raw_signature():
    """Identity of the config file actually in use (YAML wins over JSON)."""
    for path in (CONFIG_YAML, CONFIG_JSON):
        try:
            st = os.stat(path)
        except OSError:
            continue
        return (path, st.st_mtime_ns, st.st_size)
    return None


def _load_raw():
    global _raw_memo
    sig = _raw_signature()
    if sig is not None and _raw_memo is not None and _raw_memo[0] == sig:
        return copy.deepcopy(_raw_memo[1]), _raw_memo[2]
    if os.path.exists(CONFIG_YAML):
        try:
            import yaml  # PyYAML
            with open(CONFIG_YAML, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            if isinstance(data, dict):
                if sig is not None:
                    _raw_memo = (sig, copy.deepcopy(data), "yaml")
                return data, "yaml"
        except ImportError:
            raise RuntimeError("PyYAML not installed but config/tools.yaml exists")
        except Exception as e:
            raise RuntimeError("cannot parse config/tools.yaml: %s" % e)
    if os.path.exists(CONFIG_JSON):
        with open(CONFIG_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        if sig is not None:
            _raw_memo = (sig, copy.deepcopy(data), "json")
        return data, "json"
    return {}, "defaults"


def _merge_into(cfg, data):
    """Deep-merge a raw config dict into `cfg` (tools merge per-tool, key by key).

    2026-12-12: this used to carry a HARDCODED whitelist of block names and
    `telegram` was missing from it, so a WebUI save landed in the overlay, read back
    correctly until the next reload, and then VANISHED — the exact "changed but not
    saved after restart" defect. The rule is now structural: every mapping block in
    the file merges into the matching mapping in `cfg`, so a new block can never be
    silently dropped again; `tools` keeps its per-tool merge.
    """
    if not isinstance(data, dict):
        return
    for key, val in data.items():
        if key == "tools":
            continue
        if isinstance(val, dict):
            cur = cfg.get(key)
            if isinstance(cur, dict):
                cur.update(val)
            else:
                cfg[key] = dict(val)
        else:
            cfg[key] = val
    for tname, tentry in (data.get("tools") or {}).items():
        if isinstance(tentry, dict):
            cur = cfg["tools"].get(tname)
            if isinstance(cur, dict):
                cur.update(tentry)
            else:
                cfg["tools"][tname] = dict(tentry)
        else:
            cfg["tools"][tname] = tentry


def _merged(base_data, overlay_data=None):
    """DEFAULT_CONFIG <- base file <- overlay (later layers win)."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    _merge_into(cfg, base_data)
    _merge_into(cfg, overlay_data or {})
    return cfg


def load_config(reload=False):
    """Return the merged config (cached). reload=True re-reads from disk.

    Inside `scoped_config(cfg)` the scoped value wins and nothing is cached or
    written (RSI-H-2: the evaluation path must not touch the live configuration).
    """
    global _cfg
    with _lock:
        override = _CFG_OVERRIDE.get()
        if override is not None:
            return copy.deepcopy(override)
        if _cfg is not None and not reload:
            return _cfg
        raw, _src = _load_raw()
        cfg = _merged(raw, _load_overlay())
        _cfg = cfg
        return _cfg


def section_config(section, defaults, override=None):
    """Effective config for one ``config/tools.yaml`` block (JAG-483).

    Every plan / self-evolution module carried its own copy of "DEFAULTS <- the
    YAML block -> the explicit override", and they had drifted apart (some let a
    ``None`` in the YAML clobber a real default, some did not). This is the one
    contract: the block is merged over ``defaults``, ``None`` values are ignored
    so a hand-edited file cannot blank a field, and the ``override`` (highest
    priority) wins last.
    """
    out = dict(defaults)
    try:
        got = load_config().get(section) or {}
        if isinstance(got, dict):
            out.update({k: v for k, v in got.items() if v is not None})
    except Exception:  # noqa: BLE001 — a missing config is just the defaults
        pass
    if isinstance(override, dict):
        out.update(override)
    return out


#: The DEFAULT output language for generated labels — `auto` = follow the user's
#: own request language, per label (operator, 2026-12-05: "switcha in automatico …
#: non voglio hardcodare lingue").
DEFAULT_OUTPUT_LANGUAGE = "auto"


def output_language():
    """The language the harness asks a model to WRITE IN for generated labels.

    Governs the text the harness generates on the operator's behalf — the Turn.*
    group titles/justifications named by the 🏷 button (`httpapi.autoname_untitled`)
    and the `chapters` tool. Read from `config/tools.yaml` `language.output`
    (Settings ▸ Harness). DEFAULT `auto`: follow the language of each item's own
    request. Any other value is a PINNED language name ("English", "Italian", …).
    A project rule that names a language wins on the AGENT path, because the agent
    reads the rules.
    """
    try:
        lang = section_config("language", {"output": DEFAULT_OUTPUT_LANGUAGE})
        return str(lang.get("output") or "").strip() or DEFAULT_OUTPUT_LANGUAGE
    except Exception:  # noqa: BLE001 — a config read must never break labelling
        return DEFAULT_OUTPUT_LANGUAGE


def is_auto_language(language):
    """True when the configured language means 'follow the request's own language'."""
    v = str(language or "").strip().lower()
    return v in ("", "auto", "same", "request")


_OVERLAY_HEADER = (
    "# Longrun policy overlay — written automatically by POST /api/tools\n"
    "# (the SETTINGS panel in the Longrun WebUI). Only the keys that DIFFER from\n"
    "# config/tools.yaml live here, so that file stays the hand-edited source\n"
    "# of truth and its comments are never rewritten. Delete this file to fall\n"
    "# back entirely to config/tools.yaml.\n\n"
)


#: The last time the live overlay had to be healed from its `.bak` copy
#: (empty string = never). Read by diagnostics; never raises.
_OVERLAY_RESTORED_AT = ""


def overlay_status():
    """How the live tools overlay was found: ``live|restored|absent|corrupt``.

    2026-12-13 incident: the data home was recreated empty (cause unknown) and
    every approved checkbox silently became the shipped default. The overlay
    now heals from `<file>.bak` on read instead of silently serving defaults.
    """
    live = os.path.isfile(OVERLAY_YAML) or os.path.isfile(OVERLAY_JSON)
    if live:
        return "restored" if _OVERLAY_RESTORED_AT else "live"
    if os.path.isfile(OVERLAY_YAML + ".bak") or os.path.isfile(OVERLAY_JSON + ".bak"):
        return "corrupt"          # a bak exists but no live file — loader heals it
    return "absent"               # fresh install: shipped file is the truth


def _parse_overlay_file(path):
    """Parse ONE overlay file; ``None`` = missing/corrupt (heal from `.bak`)."""
    if not os.path.isfile(path):
        return None
    try:
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    except Exception:  # noqa: BLE001 — fall through to the `.bak` copy
        pass
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _heal_overlay(path):
    """Restore ``path``; True when it parses after healing.

    Order: the bootstrap-config mirror (the LATEST good write) first, then the
    near `<file>.bak` (the previous version). A corrupt live file mostly means
    one save went bad — the near `.bak` is the version before it, while the
    mirror is the version of the last COMPLETED save.
    """
    global _OVERLAY_RESTORED_AT
    from longrun.util import fswrite
    try:
        from longrun.util import paths as _paths
        mirror = os.path.join(_paths.config_dir(), os.path.basename(path) + ".bak")
        if os.path.isfile(mirror):
            import shutil
            shutil.copy2(mirror, path)
            shutil.copy2(path, path + ".bak")   # re-seed the near `.bak`
            _OVERLAY_RESTORED_AT = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
            return True
    except OSError:
        pass
    if not fswrite.restore_bak(path):
        return False
    _OVERLAY_RESTORED_AT = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    return True


def _load_overlay():
    """The programmatic policy overlay (data/tools.overlay.yaml), or {}.

    A missing or corrupt live file is healed from the `.bak` copy the writer
    keeps (2026-12-13 incident) — never silently treated as "no overlay".
    """
    for path in (OVERLAY_YAML, OVERLAY_JSON):
        got = _parse_overlay_file(path)
        if isinstance(got, dict):
            return got
        if _heal_overlay(path):
            got = _parse_overlay_file(path)
            if isinstance(got, dict):
                return got
    return {}


def _diff_overlay(cfg, base_data):
    """Only the keys in `cfg` that differ from the base file's own state."""
    eff = _merged(base_data)  # what the config would be WITHOUT any overlay
    out = {}
    tools_diff = {}
    eff_tools = eff.get("tools") or {}
    for tname, tentry in (cfg.get("tools") or {}).items():
        if not isinstance(tentry, dict):
            continue
        e = eff_tools.get(tname)
        if not isinstance(e, dict) and "." in tname and "__" not in tname:
            # `config/tools.yaml` keys the NAMESPACE (`shell`, `git`); a sub-tool
            # (`shell.exec`) INHERITS it. Diffing a sub-tool against `{}` (the file
            # has no exact key) froze the whole inherited entry — its deny list
            # included — into the overlay, so a later change to the namespace never
            # reached the sub-tool (`05c3e4813cd1`: `grep .env` denied for `shell` but not
            # for `shell.exec`). The base for a sub-tool is its namespace entry, the
            # same precedence `tool_spec` / `shipped_tool` already use.
            e = eff_tools.get(tname.split(".", 1)[0])
        if not isinstance(e, dict):
            e = {}
        d = {k: v for k, v in tentry.items() if e.get(k) != v}
        if d:
            tools_diff[tname] = d
    if tools_diff:
        out["tools"] = tools_diff
    # 2026-12-08: EVERY top-level section is persisted, not a hand-kept whitelist.
    # The list used to stop at `language`, so a save of `context` (Turn budgets /
    # Prompt caps) or `answer_cache` was merged in memory and then DROPPED from the
    # overlay: it looked live until a restart, then the value was gone. A section is
    # any top-level mapping other than `tools` (which has its own namespace diff).
    for key, val in (cfg or {}).items():
        if key == "tools" or not isinstance(val, dict):
            continue
        e = eff.get(key) or {}
        if not isinstance(e, dict):
            e = {}
        d = {k: v for k, v in val.items() if e.get(k) != v}
        if d:
            out[key] = d
    return out


def shipped_tools():
    """The `tools:` block exactly as SHIPPED in `config/tools.yaml` (no overlay).

    D-12 (operator, 2026-11-05: *"i can delete hard blocks but never set them again
    to defaults! if i delete a line of the defaults it can be put again, not lost
    forever"*). The overlay only ever holds a DELTA vs this file, so the shipped
    value is what "default" means — this function is the ONE answer to it, used by
    the catalogue (so Settings can show a removed default) and by the reset in
    `POST /api/tools`.
    """
    try:
        raw, _src = _load_raw()
    except Exception:  # noqa: BLE001 — an unreadable file means "no defaults"
        return {}
    got = raw.get("tools") or {}
    return got if isinstance(got, dict) else {}


def shipped_tool(name, ship=None):
    """The SHIPPED entry for a tool name, resolved like `tool_spec` does.

    `config/tools.yaml` keys the namespace (`shell`, `git`) while the catalogue
    emits `shell.exec` / `git.run`, so the same precedence applies here: exact
    key, then the namespace prefix, then a case-insensitive match (an MCP client
    named `PMCP` must not be a stranger). Returns a dict or None.
    `ship` is a pre-read `shipped_tools()` map so a catalogue loop reads the file once.
    """
    ship = shipped_tools() if ship is None else ship
    nm = str(name or "")
    got = ship.get(nm)
    if isinstance(got, dict):
        return got
    if "." in nm and "__" not in nm:
        got = ship.get(nm.split(".", 1)[0])
        if isinstance(got, dict):
            return got
    low = nm.lower()
    for key, val in ship.items():
        if str(key).lower() == low and isinstance(val, dict):
            return val
    return None


def _mirror_overlay(path, body):
    """Mirror the just-written overlay into the bootstrap config dir (best effort).

    The mirror is the whole-data-home-wipe survivor: `<file>.bak` beside the
    live file dies with the data home; `~/.longrun/config/` does not.
    """
    try:
        from longrun.util import paths as _paths
        from longrun.util.fswrite import write_text as _wt
        _wt(os.path.join(_paths.config_dir(), os.path.basename(path) + ".bak"), body)
    except Exception:  # noqa: BLE001 — the mirror must never break the save
        pass


def _write_overlay(overlay):
    """Atomically write the sparse overlay (never touches config/tools.yaml)."""
    from longrun.util.fswrite import write_json, write_text
    try:
        import yaml
        body = _OVERLAY_HEADER + (
            yaml.safe_dump(overlay, sort_keys=False, allow_unicode=True,
                           default_flow_style=False) if overlay else "{}\n")
        # 2026-12-13 incident: keep the previous version at `<file>.bak` so a
        # lost/corrupt overlay heals instead of silently reverting to defaults.
        write_text(OVERLAY_YAML, body, bak=True)
        _mirror_overlay(OVERLAY_YAML, body)
    except ImportError:
        write_json(OVERLAY_JSON, overlay, bak=True)


def save_config(cfg):
    """Persist ONLY the delta vs config/tools.yaml into data/tools.overlay.yaml.

    JAG-82: the SETTINGS panel flips approval policy per tool. Rewriting
    config/tools.yaml mixed the app's changes with the hand-edited file and
    destroyed its documentation. Now that file is never touched: we diff the
    live config against it and store only the changed keys in a gitignored
    overlay that load_config() merges on top. Delete the overlay to revert.
    """
    global _cfg
    with _lock:
        base, _src = _load_raw()
        _write_overlay(_sanitize_policy_regexes(_diff_overlay(cfg, base)))
        _cfg = cfg
        return cfg


#: f448eee4680d: the policy fields whose entries are REGEXES. A non-compiling entry is
#: dropped from the persisted delta (a pattern that cannot compile can never
#: match) and recorded, so one typo can no longer fail CLOSED on everything.
#: Live 2026-11-29: a previously written overlay carried an unbalanced-paren
#: `.env` deny regex, so `match_patterns` denied EVERY `shell.exec` command for two days.
_POLICY_REGEX_FIELDS = ("deny", "always_ask", "auto_approve")


def _sanitize_policy_regexes(overlay):
    """Drop non-compiling regex entries from a policy delta before it is written."""
    tools = (overlay or {}).get("tools") or {}
    for row in tools.values():
        if not isinstance(row, dict):
            continue
        for field in _POLICY_REGEX_FIELDS:
            seq = row.get(field)
            if not isinstance(seq, list):
                continue
            kept, bad = [], []
            for entry in seq:
                pat = str(entry.get("pattern") if isinstance(entry, dict) else entry)
                try:
                    re.compile(pat)
                    kept.append(entry)
                except re.error:
                    bad.append(pat)
            if not bad:
                continue
            try:
                from longrun.core.server import publish as _publish
                # 5a88c131e389 fixes TWO defects here. (1) The payload used
                # `kind="written_deny_regex"`, but `events.publish(kind, **data)`
                # takes the EVENT kind as its positional FIRST argument — so the
                # duplicate keyword raised `TypeError: publish() got multiple
                # values for argument 'kind'`, which the `except` below swallowed:
                # the `policy.error` was NEVER published. The sub-detail now rides
                # `field`/`when` (no collision), so the event really fires.
                # (2) The label named the field "deny" even when the broken regex
                # was in `always_ask`/`auto_approve`, and only `bad[0]` was ever
                # named — the operator fixed one rule and re-saved into the next.
                for _bp in bad:
                    _publish("policy.error", field=field, when="write",
                             pattern=_bp, error="not persisted (invalid regex)")
            except Exception:  # noqa: BLE001 — a report must never break a write
                pass
            if kept:
                row[field] = kept
            else:
                # An all-bad replacement would otherwise override the shipped
                # list with an empty one and DELETE its rules — drop the key so
                # the base list applies.
                row.pop(field, None)
    return overlay


# S1 (2026-11-15): the ONE contract for a registry-row change the local optimizer
# (evolve/optimizer.py) may propose. A delta names a tool row (or its namespace),
# one editable field, and the new value; `improve.decide` applies it through
# `apply_delta`, which writes ONLY the sparse overlay — `config/tools.yaml` is
# never touched, so a rejected proposal leaves the registry byte-identical.
REGISTRY_FIELDS = ("enabled", "approval", "auto_approve", "roots", "deny",
                   "allow_hosts", "always_ask")
REGISTRY_LIST_FIELDS = ("auto_approve", "roots", "deny", "allow_hosts", "always_ask")
# 2026-12-18: the list fields split by POLARITY, which the impact line must know.
# `deny`/`always_ask` TIGHTEN — a longer list blocks MORE calls. `auto_approve`,
# `roots` (`resolve_path` allowed roots) and `allow_hosts` (egress destination
# allow-list) PERMIT — a longer list lets MORE calls through. `delta_impact` read
# every list as a block list, so an `auto_approve` ADD was reported as "adds 1
# rule(s) that block MORE calls … deny it" — the exact inverse of what it does.
ALLOW_LIST_FIELDS = ("auto_approve", "roots", "allow_hosts")
_APPROVAL_VALUES = ("auto", "required", "denied")


def effective_list(target, field):
    """The LIVE list a registry delta edits, resolved through its namespace.

    `shell.exec` inherits `deny`/`auto_approve` from the `shell` namespace, so
    reading `tools[target][field]` alone would see nothing and a delta would be
    validated against an empty list.
    """
    try:
        spec = tool_spec(target) or {}
        val = spec.get(field)
        if not isinstance(val, list):
            live = (load_config().get("tools") or {}).get(target) or {}
            val = live.get(field)
        return [str(x) for x in (val or []) if isinstance(x, str)]
    except Exception:  # noqa: BLE001 — the validator must answer, never crash
        return []


# 2026-12-06 (measured live, improvement imp:1796498151312-registry): a pure
# `deny` ADD whose rationale argues to LOOSEN an existing rule. A `deny` field
# TIGHTENS, and a "repair" (a false positive, friction, a rule that is too broad)
# frames an EXISTING rule as over-broad — which a pure ADD can never fix, since it
# can only block MORE. The two halves contradict, so the delta is refused.
#
# The check used to live in the optimizer and paired its allow-vocabulary with an
# `abuse` escape hatch (`allow and not abuse`). The live reason defeated it: while
# arguing to narrow the shell.exec `.env` rule it named the asset that rule
# protects ("stop credential disclosure"), so the word "credential" counted as
# abuse and silenced the refusal — the card reached the operator's inbox and
# stayed approvable. The REPAIR vocabulary is therefore decisive on its own: an
# abuse word inside a repair rationale names the EXISTING rule's asset, never the
# new add's purpose. The check now lives in the SHARED validator (`delta_error`),
# so a stored card is refused at apply time (`apply_delta`), marked stale
# (`improve._stale_reason`) and shown blocked in the inbox (`approvals`), instead
# of only being skipped at the moment it was first generated.
_INVERT_REPAIR = re.compile(
    r"false[-\s]?positive|\bfriction\b|\bbenign\b|over-?broad|\btoo (?:broad|wide)\b")
_INVERT_ALLOW = re.compile(
    r"auto[_\s-]?approv|\ballow\b|\bpermit\b|whitelist|read-?only|"
    r"side-?effect-?free|\bunblock\b|\blegitimate\b")
_INVERT_ABUSE = re.compile(
    r"abuse|malicious|danger|exfiltrat|destructiv|\binject|\bleak\b|"
    r"credential|bypass|attack|exploit")
# The SHAPE half of the same refusal: vocabulary that can only mean "relieve a
# restriction that is already live". A `deny` ADD cannot do any of these — it can
# only refuse MORE — so the delta is a no-op whatever the model meant. Deliberately
# EXCLUDES the bare word `block`, which a legitimate tightening uses ("add a rule to
# block the exfiltration"): only the forms that describe an EXISTING restriction
# being felt (friction, false positive, over-broad, unblock, relieve, denied,
# legitimate, benign) or an attempt to make an existing rule narrower count here.
_INVERT_RELIEF = re.compile(
    r"\bfriction\b|false[-\s]?positive|over-?broad|\btoo (?:broad|wide)\b|"
    r"\bunblock\b|\brelie(?:ve|f)\b|\bnarrow|\bdenied\b|\blegitimate\b|\bbenign\b")


def deny_add_inversion(delta):
    """A pure `deny` ADD that cannot do what it says (None = coherent).

    Pure (no I/O), so the optimizer's skip, `delta_error`, the inbox `blocked`
    note and `apply_delta` all read ONE predicate (2026-12-06).

    TWO halves, judged in this order:

    1. the RATIONALE argues to LOOSEN a rule (2026-12-06) — the model's wording;
    2. the SHAPE cannot relieve anything (2026-12-08) — the delta's own bytes.

    Half 2 exists because half 1 reads vocabulary, and a model that never says
    "friction" walks past it. Measured live (`imp:1796760794804-registry`): a
    `shell.exec.deny` delta with `add` of 3 rules and `remove: []`, whose reason
    records that "three prior narrowing attempts … were denied" and that it is
    adding "narrow positive-context rules" instead. `apply_delta` computes
    `live - remove + add`, so with no `remove` every rule that fired — including
    the bare `LONGRUN_TOKEN` rule the reason blames — stays live: the delta can
    only block MORE calls and cannot fix the input it cites. The prompt already
    tells the model this; a prompt sentence is not enforcement, so the shape is
    refused here, in the validator every caller shares.
    """
    if not isinstance(delta, dict) or str(delta.get("field") or "") != "deny":
        return None
    if [str(x) for x in (delta.get("remove") or []) if str(x).strip()]:
        return None                      # a remove+add REPLACEMENT is judged elsewhere
    if not ([str(x) for x in (delta.get("add") or []) if str(x).strip()]
            or delta.get("value")):
        return None
    reason = str(delta.get("reason") or "").lower()
    if not reason:
        return None
    repair = _INVERT_REPAIR.search(reason)
    allow = _INVERT_ALLOW.search(reason)
    if repair or (allow and not _INVERT_ABUSE.search(reason)):
        hit = repair or allow
        if hit is None:
            return None  # unreachable: the guard above proves one of them matched
        return ("the rationale argues to LOOSEN the call (%r) while the delta ADDS a "
                "`deny` rule — the direction is inverted, so approving it would refuse "
                "what the reason wants to permit" % hit.group(0))
    if _INVERT_RELIEF.search(reason):
        return ("a deny-only addition blocks more calls; it cannot relieve the "
                "friction it cites — with no `remove`, every rule that fired stays "
                "live, so the recorded input is still refused")
    return None


# 2026-12-18 (measured live): the MIRROR of `deny_add_inversion`, for the ALLOW
# fields. `classify` resolves a call in a FIXED order — the hard `deny` scan runs
# FIRST (see `_deny_match` before the `auto_approve` scan), and a `denied` verdict
# is returned there. An `auto_approve`/`roots`/`allow_hosts` ADD is therefore only
# reachable by a call that is currently `required`: it can NEVER relieve a refusal
# a hard-`deny` rule already produces. Six live cards
# (imp:1797487182908/487306775/487506967/496843712/497786-registry …) proposed an
# `auto_approve` ADD while their own reason recorded "the … deny rule is
# load-bearing … it also refused a read-only listing" — so the deny stays live and
# the add changes nothing the operator can feel. Named here, in the SHARED
# validator, so the optimizer skips it, the inbox shows it blocked and
# `apply_delta` refuses it.
_ALLOW_ADD_HARD_DENY = re.compile(r"hard[-\s]?deny|deny[- ](?:rule|pattern|list)")


def allow_add_hard_deny_cite(delta):
    """An ALLOW-list ADD whose reason cites a HARD-DENY refusal it cannot reach.

    Pure (no I/O), one predicate for the optimizer skip, the inbox `blocked` note
    and `apply_delta` — like `deny_add_inversion`. Deliberately narrow: it fires
    ONLY when the reason NAMES a deny rule (`hard-deny`, `deny rule|pattern|list`),
    never on a bare `denied`/`refused` — those also describe friction that an
    `allow_hosts`/`roots` add legitimately fixes ("host not in allow_hosts", "path
    outside allowed roots"), so the generic wording is NOT a no-op signal.
    """
    if not isinstance(delta, dict) or str(delta.get("field") or "") not in ALLOW_LIST_FIELDS:
        return None
    if [str(x) for x in (delta.get("remove") or []) if str(x).strip()]:
        return None                      # a remove+add changes the live list; judged on merits
    if not [str(x) for x in (delta.get("add") or []) if str(x).strip()]:
        return None
    hit = _ALLOW_ADD_HARD_DENY.search(str(delta.get("reason") or ""))
    if not hit:
        return None
    return ("the rationale cites a HARD-DENY rule (%r) while the delta only ADDS to "
            "`%s` — a hard-deny is resolved BEFORE the allow-list, so this add can "
            "never reach the call the reason names: the deny rule stays live and "
            "still refuses it. Narrow the deny rule (remove + add) or leave it alone"
            % (hit.group(0), delta.get("field")))


def delta_error(delta):
    """Why `delta` cannot be applied as a registry-row change ('' = valid).

    The single validator, shared by the optimizer (to skip an unusable proposal)
    and `apply_delta` (to refuse one at apply time) — so a proposal can never
    write a row the harness would not accept.

    2026-11-17: a LIST field is changed with `add`/`remove`, never with a
    whole-list `value`. Live evidence: the optimizer's model rewrote
    `shell.exec.deny` from memory and proposed a one-entry list, which would have
    deleted seven hard-deny rules (`LONGRUN_TOKEN`, `/proc/*/environ`, mkfs, dd…)
    in a single click. `add`/`remove` make the intent auditable and a rule can
    never disappear because the model forgot to copy it.
    """
    if not isinstance(delta, dict):
        return "delta is not a JSON object"
    if delta.get("skip"):
        return "model reported skip"
    target = str(delta.get("target") or "").strip()
    field = str(delta.get("field") or "").strip()
    if not target:
        return "delta has no target"
    if field not in REGISTRY_FIELDS:
        return "field %r is not an editable registry field" % field
    live = load_config().get("tools") or {}
    ship = shipped_tools() or {}
    ns = target.split(".", 1)[0]
    if not (target in live or target in ship or ns in live or ns in ship):
        return "target %r is not a known tool row" % target
    value = delta.get("value")
    if field == "enabled":
        if not isinstance(value, bool):
            return "`enabled` must be a boolean"
    elif field == "approval":
        if value not in _APPROVAL_VALUES:
            return "`approval` must be one of %s" % "|".join(_APPROVAL_VALUES)
    elif field in REGISTRY_LIST_FIELDS:
        add, rem = delta.get("add"), delta.get("remove")
        if value is not None and value != []:
            return ("a list field is changed with `add`/`remove`, not `value` — a whole-list "
                    "replacement can silently delete rules the proposal never named")
        if add is None and rem is None:
            return "a list change must carry `add` and/or `remove`"
        for key, seq in (("add", add), ("remove", rem)):
            if seq is not None and not (isinstance(seq, list)
                                        and all(isinstance(x, str) for x in seq)):
                return "`%s` must be a list of strings" % key
        current = effective_list(target, field)
        missing = [str(x) for x in (rem or []) if str(x) not in current]
        if missing:
            return ("`remove` names %d rule(s) that are not in the live `%s`: %s"
                    % (len(missing), field, ", ".join(missing[:3])))
    # 2026-12-06: a pure `deny` ADD argued as a LOOSENING is incoherent (see
    # `deny_add_inversion`). Judged here — the shared validator — so the same
    # refusal reaches the optimizer's skip, the inbox `blocked` note and
    # `apply_delta`, never only the moment of first generation.
    inv = deny_add_inversion(delta)
    if inv:
        return inv
    # 2026-12-18: the mirror — an ALLOW-list ADD citing a hard-deny is a no-op (the
    # deny resolves first). Same shared-validator placement, so creation, display
    # and apply all refuse it.
    allow_noop = allow_add_hard_deny_cite(delta)
    if allow_noop:
        return allow_noop
    return ""


def apply_delta(delta):
    """Apply ONE approved registry-row change. Overlay-only, reversible.

    Writes the change into the sparse overlay (`save_config`), which
    `load_config()` merges on top of `config/tools.yaml`. A list field is
    COMPUTED from the live value (`live - remove + add`), never taken as a
    replacement, so an approved addition cannot drop the rules it did not name.
    Returns {"ok": True, "target", "field", "value", "overlay"} or an error.
    """
    err = delta_error(delta)
    if err:
        return {"ok": False, "error": err}
    target = str(delta["target"]).strip()
    field = str(delta["field"]).strip()
    cfg = load_config()
    tools = cfg.setdefault("tools", {})
    row = tools.get(target)
    if not isinstance(row, dict):
        row = {}
    if field in REGISTRY_LIST_FIELDS:
        current = effective_list(target, field)
        rem = [str(x) for x in (delta.get("remove") or [])]
        new = [x for x in current if x not in rem]
        for x in (str(y) for y in (delta.get("add") or [])):
            if x not in new:
                new.append(x)
        row[field] = new
    else:
        row[field] = delta.get("value")
    tools[target] = row
    save_config(cfg)
    load_config(reload=True)
    return {"ok": True, "target": target, "field": field,
            "value": row.get(field), "overlay": OVERLAY_YAML}


def delta_impact(delta):
    """What approving `delta` would ACTUALLY change, in one actionable line.

    2026-12-08: the operator's card stated the delta and the reason and left the
    consequence to them — the screenshot read the change twice and a reason cut
    mid-word, with nothing saying whether the click would fix the friction or make
    it worse. The arithmetic is not the WebUI's to guess: it is `apply_delta`'s own
    `live - remove + add`, so it is computed HERE, once, and every reader (the
    inbox row, the chat card, the CLI) shows the same sentence.

    Returns a dict; `ok` is False when the validator refuses the delta, and
    `summary` then carries that refusal. Never raises.
    """
    out = {"ok": False, "error": "", "target": "", "field": "", "value": None,
           "add": [], "remove": [], "current": 0, "after": 0,
           "blocks_more": False, "unblocks": False, "summary": ""}
    if not isinstance(delta, dict):
        out["error"] = "delta is not a JSON object"
        out["summary"] = "this proposal carries no applicable change — deny it"
        return out
    out["target"] = str(delta.get("target") or "")
    out["field"] = str(delta.get("field") or "")
    out["value"] = delta.get("value")
    out["add"] = [str(x) for x in (delta.get("add") or []) if str(x).strip()]
    out["remove"] = [str(x) for x in (delta.get("remove") or []) if str(x).strip()]
    # Does the delta's own reason claim it RELIEVES a live restriction? That decides
    # the wording below: an add-only delta citing relief is the no-op the validator
    # refuses, while an add-only delta arguing a NEW threat is a legitimate
    # tightening and must NOT be told "deny it".
    out["relief"] = bool(_INVERT_RELIEF.search(
        str(delta.get("reason") or "").lower()))
    err = delta_error(delta)
    if err:
        out["error"] = err
        out["summary"] = "this proposal cannot be applied: %s — deny it" % err
        return out
    out["ok"] = True
    if out["field"] in REGISTRY_LIST_FIELDS:
        current = effective_list(out["target"], out["field"])
        new = [x for x in current if x not in out["remove"]]
        for x in out["add"]:
            if x not in new:
                new.append(x)
        out["current"], out["after"] = len(current), len(new)
        # POLARITY: for a BLOCK list a longer list blocks more; for an ALLOW list
        # (`auto_approve`/`roots`/`allow_hosts`) a longer list PERMITS more. Keeping
        # the names `blocks_more`/`unblocks` true to their meaning is what makes the
        # ONE line below correct for both field families.
        if out["field"] in ALLOW_LIST_FIELDS:
            out["blocks_more"] = out["after"] < out["current"]
            out["unblocks"] = out["after"] > out["current"]
        else:
            out["blocks_more"] = out["after"] > out["current"]
            out["unblocks"] = out["after"] < out["current"]
    out["summary"] = _impact_summary(out)
    return out


def _impact_summary(imp):
    """The ONE line the card shows: what the click changes, and what it does not."""
    field = imp["field"]
    if field not in REGISTRY_LIST_FIELDS:
        return "sets %s.%s to %s" % (imp["target"], field,
                                      json.dumps(imp.get("value")))
    n_add, n_rm = len(imp["add"]), len(imp["remove"])
    cur, after = imp["current"], imp["after"]
    if field in ALLOW_LIST_FIELDS:
        # A LONGER allow-list lets MORE calls through — the mirror of a deny ADD.
        # The relief-vocabulary reframing is deny-only: for an allow add, "it stopped
        # the friction" is the CORRECT rationale, not a reason to deny.
        if after > cur:
            return ("adds %d rule(s), permitting %d more call pattern(s) (%d → %d)"
                    % (n_add, after - cur, cur, after))
        if after < cur:
            return ("removes %d rule(s), permitting %d fewer call pattern(s) (%d → %d)"
                    % (n_rm, cur - after, cur, after))
        return ("changes %d rule(s) without changing how many calls are permitted "
                "(%d → %d)" % (n_add + n_rm, cur, after))
    if imp["blocks_more"] and not n_rm:
        if imp.get("relief"):
            return ("adds %d rule(s) that block MORE calls (%d → %d) and does NOT "
                    "fix the blocked input — deny it" % (n_add, cur, after))
        # An add-only delta NEVER unblocks — it is the one shape that cannot. Saying
        # so is the point of the line: the operator should not have to infer it from
        # the two counts.
        return ("adds %d rule(s) that block %d more call pattern(s) (%d → %d) and "
                "unblocks nothing" % (n_add, after - cur, cur, after))
    if imp["blocks_more"]:
        return ("replaces %d rule(s) with %d, net %d more blocked (%d → %d)"
                % (n_rm, n_add, after - cur, cur, after))
    if imp["unblocks"]:
        return ("removes %d rule(s), unblocking %d call pattern(s) (%d → %d)"
                % (n_rm, cur - after, cur, after))
    return ("changes %d rule(s) without changing how many calls are blocked "
            "(%d → %d)" % (n_add + n_rm, cur, after))


def forget_tool_policies(names):
    """Drop policy entries for uninstalled tools from the live config + overlay.

    A key that also exists in the hand-edited `config/tools.yaml` cannot be
    deleted through the overlay; it is reported as `base_locked` so the caller
    can tell the operator the truth instead of claiming a complete cleanup.
    """
    global _cfg
    wanted = [str(n) for n in (names or []) if str(n).strip()]
    with _lock:
        cfg = load_config()
        tools_cfg = cfg.get("tools") or {}
        removed = [n for n in wanted if n in tools_cfg]
        for n in removed:
            tools_cfg.pop(n, None)
        base, _src = _load_raw()
        base_tools = base.get("tools") or {}
        base_locked = [n for n in wanted if n in base_tools]
        if removed:
            save_config(cfg)
        return {"removed": removed, "base_locked": base_locked}


def workspace_dir():
    """The sandbox scratch root (JAG-533: USER DATA, so it lives under the data
    home). A relative `sandbox.workspace` is resolved against DATA_DIR; an
    absolute one is honoured. A leading "data/" is dropped so a config written
    before the move does not nest `<home>/data/data/sandbox`."""
    rel = str(load_config()["sandbox"].get("workspace") or "sandbox").strip()
    if os.path.isabs(rel):
        return rel
    if rel.startswith("data/"):
        rel = rel[5:]
    return os.path.join(APP_DATA_DIR, rel)


# ------------------------------------------------------------------ tools ----

def _external_tools():
    """External MCP tools (mcp_client), lazily; empty on any failure."""
    try:
        from longrun.interop import mcp_client
        if not mcp_client.get_manager().sessions:
            mcp_client.get_manager().start_all()
        return {t["name"]: t for t in mcp_client.list_tools()}
    except Exception:
        return {}


def _matrix_tools():
    """Dynamically discovered Matrix tools (`src/Matrix/tools/*.py`); empty on any error."""
    try:
        from longrun.core import matrix
        return matrix.discover_tools()
    except Exception:
        return {}


def _promoted_tools():
    """Tools permanently promoted from Matrix into Nucleous (`src/longrun/tools/promoted/*.py`)."""
    try:
        from longrun.core import matrix
        return matrix.discover_promoted_tools()
    except Exception:
        return {}


def promoted_tools():
    """Public seam for the Matrix-promoted tools.

    Other modules (the Architect exclusive-tool gate) must NOT reach
    `registry._promoted_tools`; this reads the private helper AT CALL TIME, so a test
    that stubs `_promoted_tools` still takes effect through here (encapsulation == 0).
    """
    return _promoted_tools()


# 2026-12-08: assigned HERE, after `_promoted_tools` exists — a module-level call
# above its providers silently lost every promoted namespace (39 of 49).
KNOWN_NAMESPACES = _provider_namespaces()


def static_known_tool(name):
    """True when `name` is a tool one of the IN-PROCESS providers declares.

    2026-12-08 (A79): the SAME root cause that shipped an empty prompt card for
    `grep.search` also lived in every reader that tested membership against
    `TOOL_SCHEMAS` — that dict holds only `_CANONICAL_SCHEMAS` + `LEGACY_SCHEMAS`,
    while a PROMOTED tool (`src/longrun/tools/promoted/*.py`) and a Matrix tool are
    declared in their own maps. Measured on the trunk: 28 of 28 promoted tools were
    UNKNOWN to `agent._known_tool_name`, so the bare-name template dialect
    (`<tool_call>grep.search<arg_key>args…`) bounced a REAL call as "not a valid
    action" and `_decode_wire_tool` refused to map `grep__search` back.

    `tool_spec` is deliberately NOT used here: it resolves the EXTERNAL (MCP)
    catalogue, which SPAWNS servers, and this predicate sits on the parse path of
    every model reply. Only the three providers that answer from memory are read.
    Their discovery is cached by `matrix.discover_*`, so the call is cheap.

    2026-12-08 harmonisation: A80 grew the SAME predicate under the name
    `known_tool_name` (== `bool(local_schema(name))`). This spelling is kept and
    DELEGATES, so the two branches land ONE truth instead of two name checks that
    could drift apart.
    """
    return known_tool_name(name)


def tool_names():
    """All known tools: canonical namespaced tools + promoted + Matrix + external MCP (+ legacy aliases)."""
    cfg_tools = set(load_config()["tools"])
    return sorted(cfg_tools | set(TOOL_SCHEMAS.keys()) | set(LEGACY_SCHEMAS.keys())
                  | set(_promoted_tools()) | set(_matrix_tools()) | set(_external_tools()))


def local_schema(name):
    """The schema for `name` from the three IN-PROCESS providers, or {}.

    2026-12-08: `TOOL_SCHEMAS` is assembled at import time from `_CANONICAL_SCHEMAS`
    + `LEGACY_SCHEMAS` alone (`TOOL_SCHEMAS = _NamespacedSchemasDict(...)` below), so
    the 28 PROMOTED tools (`src/longrun/tools/promoted/*.py`: `grep.search`,
    `graph.status`, `sysprobe.mem`, …) and every Matrix tool are ABSENT from it while
    `catalog()` and the validator (`tool_spec`) know them completely. Every reader
    that asked `TOOL_SCHEMAS` directly therefore saw a live tool as unknown: the
    prompt card shipped an EMPTY envelope for `grep.search` (fixed in 1747d282),
    `tool_subject` matched a policy against the wrong string, and the bare-name text
    dialect in `agent._known_tool_name` refused the call outright. Resolution must
    exist ONCE or the readers drift from the validator again.

    `tool_names()` is NOT usable on these paths: it calls `_external_tools()`, which
    STARTS every configured MCP client, so a name check on the parse path would spawn
    servers. This resolver unions the three in-process providers only (measured 1 ms
    warm, spawns nothing); the external MCP tier stays reachable through `tool_spec`
    and `catalog`, the paths that legitimately pay for it.
    """
    n = str(name or "").strip()
    if not n:
        return {}
    try:
        sch = TOOL_SCHEMAS.get(n)
        if sch is None:
            prom = _promoted_tools().get(n)
            if prom:
                sch = prom.get("schema")
        if sch is None:
            mtx = _matrix_tools().get(n)
            if mtx:
                sch = mtx.get("schema")
        return sch or {}
    except Exception:  # noqa: BLE001 — a name check must never break the answer path
        return {}


def known_tool_name(name):
    """True when any IN-PROCESS provider registers `name` (never spawns MCP)."""
    return bool(local_schema(name))


def orphan_policies():
    """Policy entries that name NO tool provider — the config's own dead weight.

    A `<client>__<tool>` key in `config/tools.yaml` or the overlay is a POLICY for
    an external MCP tool. When that client is absent (never configured, renamed,
    or an older spelling of a client that still exists) NOTHING errors:
    `catalog()` silently skips the row, `tool_names()` keeps returning the name,
    and the entry sits in the operator's config looking like a live capability.

    Measured 2026-11-14: `python_sandbox__run_python_code` was enabled with an
    auto-approve policy while a Global rule told EVERY session to call it, and the
    real tool path answered `unknown tool`; 26 `PMCP__gateway.*` entries duplicated
    the live lowercase ones; `sequential-thinking__sequentialthinking` was enabled
    with no such client. All three were invisible — this is the report that makes
    them visible instead of leaving "the module imports fine" as the only signal.

    Returns `{name: reason}`; a plain namespace key (no `__`) is policy
    INHERITANCE, not a tool, and is never reported.
    """
    try:
        cfg = set((load_config().get("tools") or {}))
        provided = (set(TOOL_SCHEMAS) | set(_promoted_tools()) | set(_matrix_tools())
                    | set(_external_tools()))
    except Exception:  # noqa: BLE001 — a report must never break the registry
        return {}
    lower = {}
    for n in provided:
        lower.setdefault(str(n).lower(), str(n))
    out = {}
    for name in sorted(cfg):
        if "__" not in name or name in provided:
            continue
        twin = lower.get(name.lower())
        if twin:
            out[name] = "duplicate spelling of the live tool %r" % twin
        else:
            out[name] = ("no provider registers this name (MCP client %r is not "
                         "connected)" % name.split("__", 1)[0])
    return out


def _access_class(name, origin=None):
    """The gate's own access class for a gated built-in tool (`architect.access_class`).

    Lazy import: `architect` imports this module inside its handlers, so a
    module-level import would close the cycle. A broken import must never hide a
    tool from the catalogue, so it degrades to None (the old, origin-only view).
    """
    try:
        from longrun.agent import architect as _arch
        return _arch.access_class(name, origin=origin)
    except Exception:  # noqa: BLE001 — the catalogue must survive a broken gate import
        return None


def resolved_schema(name, ext_snapshot=None, mtx_snapshot=None, external=True):
    """`(schema, promoted_row, matrix_row, external_row)` — the ONE provider chain.

    2026-12-08 (A78): `TOOL_SCHEMAS` is assembled at IMPORT time from
    `_CANONICAL_SCHEMAS` + `LEGACY_SCHEMAS` only, while a PROMOTED tool
    (`src/longrun/tools/promoted/*.py`) and a Matrix tool live in their OWN maps.
    Every reader that consulted the dict directly therefore knew LESS than the
    validator (which goes through this chain) about a tool it was asked about:
    measured on 587bca7d, 26 reachable tools are known to `tool_spec` and absent
    from `TOOL_SCHEMAS` — `agent._known_tool_name` rejected 26 of them and
    `_decode_wire_tool` could not decode 25, so a bare-name call to `grep.search`
    bounced while `fs.read` was accepted. Resolution must exist ONCE, or the next
    reader drifts from the validator again.

    `schema` is None when NO provider knows `name`: callers coerce with `or {}`.
    A caller that must distinguish "unknown" tests the three rows (all falsy).

    `external=False` SKIPS the MCP catalogue on purpose. Building it spawns the
    configured servers (`_external_tools` -> `mcp_client.start_all`), so a name
    check on the message-parsing path must never imply it; every other provider
    is a plain in-process lookup.
    """
    schema = TOOL_SCHEMAS.get(name)
    prom = None
    mtx = None
    ext = None
    if schema is None:
        pmap = _promoted_tools()
        prom = pmap.get(name) or (pmap.get(name + ".run") if "." not in name and "__" not in name else None)
        if prom:
            schema = prom.get("schema")
    if schema is None:
        m_map = mtx_snapshot if mtx_snapshot is not None else _matrix_tools()
        mtx = m_map.get(name) or (m_map.get(name + ".run") if "." not in name and "__" not in name else None)
        if mtx:
            schema = mtx.get("schema")
    if schema is None and external:
        ext = (ext_snapshot if ext_snapshot is not None else _external_tools()).get(name)
        if ext:
            ins = ext.get("inputSchema") or {}
            schema = {"description": ext.get("description", ""),
                      "type": ins.get("type", "object"),
                      "properties": ins.get("properties", {}),
                      "required": ins.get("required", []),
                      "anyOf": ins.get("anyOf", [])}
    return schema, prom, mtx, ext


def tool_spec(name, ext_snapshot=None, mtx_snapshot=None):
    """Merged {name, enabled, approval, ...policy, schema} or None if unknown.

    `ext_snapshot` (optional) is a pre-fetched `_external_tools()` map so callers
    that iterate many names use ONE consistent view (JAG-253).
    """
    schema, prom, mtx, ext = resolved_schema(name, ext_snapshot, mtx_snapshot)
    tools_cfg = load_config()["tools"] or {}
    ns_entry = None
    if "." in name and "__" not in name:
        ns_prefix = name.split(".", 1)[0]
        if isinstance(tools_cfg.get(ns_prefix), dict):
            ns_entry = dict(tools_cfg[ns_prefix])
    exact_entry = tools_cfg.get(name)
    if isinstance(exact_entry, dict) and isinstance(ns_entry, dict):
        # The namespace supplies the DEFAULTS; the exact (usually OVERLAY) entry is
        # the operator's DELTA and wins. Do NOT union `deny`/`always_ask` here: an
        # attempt to "protect" a namespace rule that way made a shipped rule
        # impossible to delete (the Permissions page's ↺ restore exists precisely
        # because the operator owns the delta — `93c4c3a79380`, from their own words: "i can
        # delete hard blocks but … if i delete a line of the defaults it can be put
        # again"). A sub-tool that narrowed its list is a CONFIG state, reported by
        # the catalogue's `deny_default`, not silently re-widened here.
        entry = {**ns_entry, **exact_entry}
    elif isinstance(exact_entry, dict):
        entry = dict(exact_entry)
    elif isinstance(ns_entry, dict):
        entry = ns_entry
    else:
        entry = exact_entry
    if entry is None and name in LEGACY_DEFAULT_SUBTOOL:
        c_entry = tools_cfg.get(LEGACY_DEFAULT_SUBTOOL[name])
        if isinstance(c_entry, dict):
            entry = dict(c_entry)
    # JAG-462: an external tool name is `<client>__<tool>`; the client key in the
    # user's mcp config may differ in CASE from the policy key in config/tools.yaml.
    # Fall back to a case-insensitive match for the namespaced form so a client named
    # `PMCP` is not silently DISABLED by an exact-match lookup.
    if entry is None and "__" in name:
        _low = name.lower()
        for _k, _v in tools_cfg.items():
            if str(_k).lower() == _low:
                entry = _v
                break
    is_mtx_family = bool(mtx or prom or name == "matrix" or name.startswith("matrix."))
    if entry is None and is_mtx_family:
        entry = {"enabled": True, "approval": (mtx or prom or {}).get("approval", "auto")}
    is_exclusive = bool((schema or {}).get("_origin") == "exclusive")
    is_delegation = bool((schema or {}).get("_origin") == "delegation")
    if is_exclusive or is_delegation:
        # 3fb3b361c31a (operator: "by default only the risky tools shall require approval").
        # `config/tools.yaml` ships NAMESPACE defaults (`agent: {approval: auto}`) so a
        # new verb is usable without editing the file — but a namespace default must not
        # declare `agent.delete` or `provider.remove` safe. The risk class of the TOOL
        # decides the default; only an entry written FOR THIS TOOL (file or overlay)
        # overrides it, and an explicit `approval: auto` there is still honoured.
        # 7597c6d8188c: a DELEGATION tool (`job.*`) follows the same risk class (job.delete
        # still asks first) — only its PERMISSION differs, and that lives in `classify`.
        _explicit = tools_cfg.get(name)
        _ap = (_explicit or {}).get("approval") if isinstance(_explicit, dict) else None
        if not _ap:
            try:
                from longrun.agent import architect as _arch
                _ap = _arch.exclusive_default_approval(name)
            except Exception:  # noqa: BLE001 — policy defaults must never break the registry
                _ap = "auto"
        # v898b: the risk class decides the APPROVAL default — never the ENABLED flag.
        # Forcing `enabled: True` here bypassed an operator's `enabled: false` on the
        # tool or on its namespace (`config/tools.yaml`): a global kill switch that did
        # not kill (4d496cc30e26 B5). A verb with NO entry at all is still usable by default.
        _base = entry if isinstance(entry, dict) else {}
        _base = {**_base, "approval": _ap}
        if "enabled" not in _base:
            _base["enabled"] = True
        entry = _base
    # JAG-254: a config entry for an external MCP tool (`<client>__<tool>`) whose
    # server is NOT connected has no schema — the tool does not exist. Return None
    # so a clone without pmcp never advertises (nor tries) a tool it lacks; the
    # entry only supplies policy for WHEN the tool is actually present.
    # JAG-254 / 2026-12-08: `resolved_schema` normalises an unknown name to an
    # EMPTY schema ({}), so the unknown test is the three provider rows — all
    # falsy means NOBODY knows `name` and it must not be advertised (nor gated
    # as a known-but-disabled tool) from a clone that lacks it.
    if not (schema or prom or mtx or ext) and ("__" in name or not entry):
        return None
    if entry is None and ext:
        entry = {}  # external MCP default policy below
    entry = entry or {}
    deny_patterns, deny_notes, deny_proofs = deny_parts(entry.get("deny"))
    # 4c67dcdaed0e: `always_ask` is normalised the same way, so an operator brake may also
    # carry a `proof` (a test that proves it) — else a never-fired `always_ask` rule
    # could never leave `never_fired_unproven` (the report read `deny_proof` only).
    ask_patterns, ask_notes, ask_proofs = deny_parts(entry.get("always_ask"))
    return {
        "name": name,
        "origin": ("delegation" if is_delegation else
                   "exclusive" if is_exclusive else
                   ("matrix" if mtx else ("mcp" if ext else "nucleous"))),
        # 5146ea684a88: WHO may call it, in operator terms (`everyone` / `coordinator` /
        # `architect`), computed by the gate itself — the Tools panel renders this
        # instead of guessing from `origin`. None = a non-gated tool.
        "access": (_access_class(name, (schema or {}).get("_origin"))
                   if (is_exclusive or is_delegation) else None),
        # JAG-80: external MCP tools (the pmcp gateway) are OPT-IN. Shipping 26
        # gateway tools (23 of them approval-gated) into the chat prompt made the
        # model call `pmcp__gateway.request_capability` instead of its own
        # tools/skills — and that call froze the turn on the approval gate. Only
        # tools explicitly enabled in config/tools.yaml are offered.
        "enabled": bool(entry.get("enabled", False)),
        "approval": entry.get("approval", "required"),
        "auto_approve": list(entry.get("auto_approve") or []),
        # Round 63: `deny` stays a plain pattern list (the panel, `match_patterns` and the
        # policy report read strings); the optional `why` of a rule travels beside
        # it, keyed by its own pattern, so a refusal can explain itself.
        # Round 68: `deny_proof` does the same for the test that proves the rule.
        "deny": deny_patterns,
        "deny_why": deny_notes,
        "deny_proof": deny_proofs,
        "always_ask": ask_patterns,
        "always_ask_why": ask_notes,
        "always_ask_proof": ask_proofs,
        "allow_hosts": list(entry.get("allow_hosts") or []),
        "roots": list(entry.get("roots") or ["."]),
        "rate_limit": entry.get("rate_limit"),
        "argument_filters": list(entry.get("argument_filters") or []),
        "workspace": entry.get("workspace"),
        "schema": schema,
    }


_RATE_BUCKETS = {}

# V-2 (466d3c88733b): how often each CONFIGURED policy rule actually fires. The Cursor
# talk keeps a "shims registry" — every deterministic guardrail logged on use, so
# one that has stopped firing can be found and retired. Longrun published nothing
# when a deny/always-ask rule matched, so an obsolete rule was indistinguishable
# from a load-bearing one. Counters are keyed `<tool>:<kind>:<pattern>` and are the
# only evidence that lets `policy_report()` name a rule that NEVER fired.
_HIT_LOCK = threading.Lock()
_HIT_PATH = os.environ.get("LONGRUN_POLICY_HITS",
                           os.path.join(APP_DATA_DIR, "policy_hits.json"))
_HITS = None

# Round 79 (2026-11-18): the ledger counted firings and kept nothing about WHICH
# call was blocked, so every post-session proposal could only say "x35" — a count
# is not evidence that a rule blocks legitimate work. Measured: 52 keys, 0 samples.
# The blocked subject is kept (bounded, redacted) so a friction claim can be judged
# against the real command. A secret must never reach the ledger or a prompt: an
# agent that ran `curl -H "Authorization: Bearer …"` would otherwise write its own
# token into `policy_hits.json`.
_SAMPLE_MAX = 160      # chars kept per blocked input
_SAMPLE_CONTEXT = 60   # chars of lead-in kept before the matching span
_SAMPLES_KEEP = 3      # distinct inputs remembered per rule
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
_SECRET_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")


def _sample_of(subject, pattern=None):
    """The blocked input, clipped AROUND the text that matched (round 79, tightened 2026-12-05).

    The sample used to be the FIRST `_SAMPLE_MAX` characters. Measured live on
    2026-12-05: a long chained command was clipped BEFORE the loopback URL that
    made the control-API rule fire, so the optimizer quoted a "repo inspection that
    never touches the API", invented a cause and proposed an `add` to a deny list —
    which can only block MORE. The window now starts `_SAMPLE_CONTEXT` characters
    before the match, so the proposer sees WHY the rule fired. A pattern that does
    not compile or does not match (the `unknown_arg` ledger passes a message, not a
    regex) keeps the old head.
    """
    s = " ".join(str(subject or "").split())
    if not s:
        return ""
    s = _BEARER_RE.sub("Bearer <redacted>", s)
    s = _SECRET_RE.sub("<key>", s)
    s = _HEX_RE.sub("<hex>", s)
    m = None
    if pattern:
        try:
            m = re.search(pattern, s)
        except re.error:
            m = None
    if not m:
        return s[:_SAMPLE_MAX]
    start = max(0, m.start() - _SAMPLE_CONTEXT)
    end = min(len(s), start + _SAMPLE_MAX)
    frag = s[start:end]
    if start > 0:
        frag = "\u2026" + frag[1:]      # the ellipsis REPLACES a char: bounded
    if end < len(s):
        frag = frag[:-1] + "\u2026"
    return frag


def _hits():
    global _HITS
    if _HITS is None:
        try:
            with open(_HIT_PATH, encoding="utf-8") as f:
                _HITS = json.load(f) or {}
        except Exception:  # noqa: BLE001 — a missing/corrupt ledger is just empty
            _HITS = {}
    return _HITS


def note_rule_hit(tool, kind, pattern, sample=None):
    """Count ONE firing of a configured `deny` / `always_ask` rule (V-2/466d3c88733b).

    `sample` (round 79) is the subject that was blocked. The last `_SAMPLES_KEEP`
    distinct inputs are kept beside the counter, redacted: the proposal that follows
    a session can then judge "this guard blocks legitimate work" against the command
    that was actually refused instead of against a count.
    """
    key = "%s:%s:%s" % (tool, kind, pattern)
    with _HIT_LOCK:
        rec: dict = _hits().get(key) or {"n": 0}
        ts = round(time.time(), 3)
        rec["n"] = int(rec.get("n") or 0) + 1
        rec["first_ts"] = rec.get("first_ts") or ts
        rec["last_ts"] = ts
        # 2026-12-05: a POLICY row passes its regex, so the sample can be clipped
        # around the match; `unknown_arg` carries an error message in `pattern`.
        s = _sample_of(sample,
                       pattern if kind in ("deny", "always_ask") else None) \
            if sample is not None else ""
        if s:
            keep = [x for x in (rec.get("samples") or []) if isinstance(x, str)]
            if s in keep:
                keep.remove(s)
            keep.append(s)
            rec["samples"] = keep[-_SAMPLES_KEEP:]
        _hits()[key] = rec
        snapshot = dict(_hits())
    try:
        from longrun.util.fswrite import write_json
        write_json(_HIT_PATH, snapshot)
    except Exception:  # noqa: BLE001 — accounting must never block a tool call
        pass
    return key


def _proof_resolves(proof):
    """True when a guardrail `proof:` id names a REAL acceptance test (a8bf7670167c).

    A `proof: <test id>` (round 68, `ea0f93cdcc63`) is the evidence that a never-fired rule
    is verified, so it must not be TRUSTED as a bare string: a typo
    (`v1378_control_api_host_alias`, one letter short) would otherwise mark an
    unexercised, unverified rule as PROVEN — the one state the proven/unproven split
    exists to prevent. An id resolves when some `tests/acceptance/<id>*.py` exists
    (the suite's `<id>_<slug>.py` convention, the same glob `ea0f93cdcc63` C2 uses). Pure,
    read-only; the acceptance dir is derived from `REPO` so a test that overrides it
    stays honest.
    """
    p = str(proof or "").strip()
    if not p:
        return False
    try:
        d = os.path.join(REPO, "tests", "acceptance")
        for fn in os.listdir(d):
            if fn.startswith(p) and fn.endswith(".py"):
                return True
    except OSError:
        return False
    return False


def policy_report():
    """Which configured guardrails FIRE, and which never have (V-2/466d3c88733b).

    `never_fired` is derived from the CONFIG, not from the absence of a counter, so
    a rule nobody has ever hit is NAMED rather than merely missing. Retire an
    obsolete rule instead of leaving a dead gate in the Permissions page.
    """
    hits = dict(_hits())
    # R4 (2026-11-15, staged): an undeclared argument still RUNS the call and
    # only warns, so a refusal cannot be counted yet. The same ledger records
    # the occurrence under kind `unknown_arg`; the week's count here is the
    # evidence that decides whether the refusal may ship.
    unknown = {k: v for k, v in hits.items() if ":unknown_arg:" in k}
    rules = {k: v for k, v in hits.items() if ":unknown_arg:" not in k}
    configured = []
    proofs = {}
    invalid = []
    shadowed = []
    # a8bf7670167c: `proof:` ids that name NO acceptance test — named, never counted proven.
    dangling = []
    dangling_seen = set()
    try:
        _ship_all = shipped_tools()
        # Key by the CANONICAL tool name — the same name `note_rule_hit` records —
        # so a rule inherited from a namespace entry (`shell:`) is matched against
        # the calls that actually enforce it (`shell.exec`). Iterating the RAW
        # config keys instead left every namespace rule in `never_fired` for ever
        # while its counter sat under a different key (found in independent review
        # 2026-11-05).
        for name in (t.get("name") for t in catalog()):
            spec = tool_spec(name)
            if not spec:
                continue
            for kind in ("deny", "always_ask"):
                for pat in (spec.get(kind) or []):
                    key = "%s:%s:%s" % (name, kind, pat)
                    if key not in configured:
                        configured.append(key)
                    # 4c67dcdaed0e: an `always_ask` brake may carry a proof too (the same
                    # mechanism as `deny`), so it can be a PROVEN guardrail.
                    proof = ((spec.get("deny_proof") if kind == "deny"
                              else spec.get("always_ask_proof")) or {}).get(pat)
                    if proof:
                        # a8bf7670167c: a proof counts only when its test RESOLVES; a dangling
                        # id is named instead, so a typo cannot mark a rule proven.
                        if _proof_resolves(proof):
                            proofs[key] = proof
                        elif key not in dangling_seen:
                            dangling_seen.add(key)
                            dangling.append("%s -> %s" % (key, proof))
            # 903880d4ab55: compile-check EVERY guardrail kind. A pattern that cannot
            # COMPILE can never match, and the failure is severe either way —
            # deny/always_ask fail CLOSED (the whole tool is blocked; the 2026-11-29
            # `shell.exec` outage) and auto_approve fails OPEN (every call auto-
            # approved). `auto_approve` is checked here but NOT added to `configured`
            # (its firings are not in the hit ledger, so listing it would leave every
            # auto-approve rule permanently `never_fired`). Naming the broken rule
            # lets the operator SEE it before it costs a day.
            for kind in ("deny", "always_ask", "auto_approve"):
                for pat in (spec.get(kind) or []):
                    try:
                        re.compile(str(pat))
                    except re.error:
                        label = "%s:%s:%s" % (name, kind, pat)
                        if label not in invalid:
                            invalid.append(label)
            # a391e8df4e3f: a SHIPPED guardrail the live policy no longer carries. A
            # per-tool/sub-tool `deny` in the overlay REPLACES the shipped namespace
            # list, so a stale snapshot silently drops every rule added since — live
            # 2026-12-01 the operator's 12-rule `shell.exec` snapshot shadowed the
            # shipped 17, removing the `/proc/*/environ` token guard. INFORMATIONAL:
            # the operator MAY have deleted a default on purpose (D-12), so this
            # names the delta for a decision, it never restores anything.
            ship = shipped_tool(name, _ship_all)
            if isinstance(ship, dict):
                for kind in ("deny", "always_ask"):
                    ship_pats = deny_parts(ship.get(kind))[0]
                    live_pats = {str(p) for p in (spec.get(kind) or [])}
                    for pat in ship_pats:
                        if str(pat) not in live_pats:
                            label = "%s:%s:%s" % (name, kind, pat)
                            if label not in shadowed:
                                shadowed.append(label)
    except Exception:  # noqa: BLE001
        pass
    # Round 67 (arXiv:2611.15223 guardscope — a control is checked, bypassed or
    # prevented): `fired_rules` used to count EVERY key the ledger holds, so the
    # report said 38 rules had fired while the policy had 23 — two numbers a
    # reader cannot reconcile. `fired_rules` now counts the CONFIGURED rules that
    # fired, so `fired + len(never_fired) == configured` holds, and the keys the
    # ledger still holds for a rule the policy no longer has are NAMED as retired
    # instead of inflating the count. Measured 2026-11-18: configured 23, fired 38,
    # never 2 — after the two `.env` reader rules were removed in round 65 their
    # history kept the count above the policy.
    # Round 68: a never-fired rule is only half the story — one proven by a test is
    # evidence-backed, one without a proof is the state the operator must audit.
    fired = [r for r in configured if r in rules]
    retired = sorted(r for r in rules if r not in configured)
    never = sorted(r for r in configured if r not in rules)
    return {"firings": rules, "unknown_args": unknown,
            "never_fired": never,
            "never_fired_unproven": [r for r in never if r not in proofs],
            "never_fired_proof": {r: proofs[r] for r in never if r in proofs},
            # a8bf7670167c: `rule -> proof id` for a `proof:` that names NO acceptance test,
            # so a typo cannot silently mark an unverified rule PROVEN.
            "proof_unresolved": sorted(dangling),
            "retired_rules": retired,
            # 903880d4ab55: `tool:kind:pattern` of every guardrail regex that does not
            # COMPILE (deny/always_ask fail closed, auto_approve fails open).
            "invalid_rules": sorted(invalid),
            # a391e8df4e3f: `tool:kind:pattern` of every SHIPPED deny/always_ask rule the
            # LIVE policy no longer carries (a stale overlay snapshot shadows it).
            # Informational — the operator may have removed a default on purpose.
            "shadowed_rules": sorted(shadowed),
            "configured_rules": len(configured), "fired_rules": len(fired)}


def footprint(days=30, now=None):
    """Enabled tools that never ran in the window, and what they cost (HA-5).

    Every enabled connector puts its tool names and descriptions in the
    model-facing index on EVERY turn, whether used or not — the talk behind lot H
    names "too many tools" as the most common failure. This joins the enabled list
    (this module) with the run history the harness already records
    (`util.skills_miner.history_rows`, one row per finished turn) and names the tools
    that were never called inside the window.

    Read-only advice: nothing is disabled. The window is explicit in the answer,
    because an unused tool after one day is not evidence.
    """
    import time as _time
    from longrun.util import skills_miner

    span = int(days)
    horizon = float(now if now is not None else _time.time()) - span * 86400
    used, runs = set(), 0
    for row in skills_miner.history_rows():
        try:
            ts = float(row.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        if ts < horizon:
            continue
        runs += 1
        for name in row.get("tools") or []:
            used.add(str(name))
    enabled = []
    for t in catalog():
        name = t.get("name")
        if name and t.get("enabled", True):
            enabled.append(name)
    never = sorted(n for n in enabled if n not in used)
    index_chars = 0
    for t in catalog():
        if not t.get("name") or not t.get("enabled", True):
            continue
        if t["name"] in never:
            index_chars += len(t["name"]) + len(str(t.get("description") or ""))
    return {
        "days": span,
        "runs": runs,
        "enabled": len(enabled),
        "used": sorted(n for n in enabled if n in used),
        "never_used": never,
        "never_used_index_chars": index_chars,
    }


def rate_consume(tool, max_calls, window_secs, now=None):
    """Paperclip-grade rate probe (P1/N3): "ok" or a "limited: ..." reason.

    Counts calls per tool in a sliding window anchored at the first call.
    `now` is injectable for deterministic tests (defaults to time.monotonic).
    Invalid config fails CLOSED (denies) like a malformed deny regex.
    """
    try:
        limit = int(max_calls)
        window = float(window_secs)
    except (TypeError, ValueError):
        return "limited: invalid rate_limit config for %r" % (tool,)
    if limit < 1 or window <= 0:
        return "limited: invalid rate_limit config for %r" % (tool,)
    ts = now if now is not None else time.monotonic()
    key = str(tool)
    with _lock:
        bucket = _RATE_BUCKETS.get(key)
        if bucket is None or ts - bucket[0] >= window:
            bucket = [float(ts), 0]
            _RATE_BUCKETS[key] = bucket
        bucket[1] += 1
        if bucket[1] > limit:
            return "limited: %r exceeded %d calls per %gs" % (tool, limit, window)
    return "ok"


def rate_reset(tool):
    """Drop the rate counter for `tool` (tests + operator reset)."""
    with _lock:
        _RATE_BUCKETS.pop(str(tool), None)


def _arg_matches(value, pattern):
    """One `match` pair: glob when the pattern carries a wildcard, else exact.

    A pattern with no glob metacharacter (`*`, `?`, `[`) keeps the original
    exact string comparison, so every filter already in a policy is unchanged
    (`/etc/passwd` never matches `/etc/passwdx`). A pattern that carries one is
    matched with `fnmatch.fnmatchcase` — case-sensitive, exactly like the exact
    compare it generalises. This is what lets a rule name a shell SHAPE
    (`git *`, `rm -rf *`, `* --force`) instead of one literal command, so a
    policy can gate a whole class of calls (OpenCode `glob bash rules`).
    """
    s = str(value)
    p = str(pattern)
    if any(ch in p for ch in "*?["):
        return fnmatch.fnmatchcase(s, p)
    return s == p


def argument_filter_hit(filters, args):
    """Paperclip `argumentFiltersMatch` (P1/N3): decision or None.

    Each filter is {match: {k: v, ...}, decision: required|denied}. ALL match
    pairs must match the call args for the decision to fire. A pair compares
    exactly, OR — when the expected value contains a glob metacharacter — as a
    shell-style glob (`_arg_matches`). Unknown decisions and malformed filters
    are ignored, never executed.
    """
    args = args or {}
    for f in filters or []:
        if not isinstance(f, dict):
            continue
        match = f.get("match") or {}
        decision = str(f.get("decision") or "").lower()
        if decision not in ("required", "denied"):
            continue
        if not isinstance(match, dict) or not match:
            continue
        hit = True
        for k, v in match.items():
            try:
                if not _arg_matches(args.get(k), v):
                    hit = False
                    break
            except Exception:  # noqa: BLE001 — probing never breaks the gate
                hit = False
                break
        if hit:
            return decision
    return None


# F4 (Cline plan-before-act direction): tools blocked while a session is
# locked in plan mode with an unapproved plan. Both the short alias and the
# canonical dotted name are listed (ALIASES maps shell->shell.exec, etc.).
# 2026-11-16: this list is NO LONGER the gate for built-ins (see
# PLAN_READ_ONLY_TOOLS) — it kept only the names somebody remembered, so
# `matrix.scaffold` created a file inside a locked turn while `fs.write` was
# refused. Kept for external (`server__tool`) names and for the pins.
PLAN_GATED_TOOLS = ("fs.write", "fs.edit", "shell", "shell.exec",
                    "git", "git.run", "python", "python.run")

# What a plan-locked session may still call — the EXPLORATION surface.
# Fail-closed: a built-in tool that is not here is denied while the session is
# locked, so a newly added write-capable tool cannot silently bypass plan mode.
# `docs.plan|spec|status` are here on purpose: writing the plan is the point.
# External MCP tools (`server__tool`) keep their own approval policy — plan mode
# is about the local substrate — unless a name is pinned in PLAN_GATED_TOOLS.
PLAN_READ_ONLY_TOOLS = frozenset({
    "agent.get", "agent.list", "agent.prompt_get",
    "browser.fetch",
    "chapters.list", "chapters.read",
    "context.status", "cost.status",
    "diff.files", "diff.text",
    "diskrot.scan", "diskrot.summary",
    "docs.plan", "docs.spec", "docs.status",
    "fs.read",
    "glob.list", "grep.search",
    "http.fetch", "human.ask",
    "improve.scan",
    "index.search", "index.status",
    "job.get", "job.list",
    "knowledge.list_notebooks", "knowledge.read_source",
    "knowledge.search", "knowledge.status",
    "matrix.git_diff", "matrix.git_log", "matrix.seams", "matrix.status",
    "memory.core", "memory.health", "memory.recent", "memory.recall",
    "memory.integrity",
    # reading ONE recorded call is exploration; `sessions.counterfactual` is NOT
    # here — it executes the replay, so a locked plan must not reach it.
    "sessions.card",
    "process.list",
    "routine.get", "routine.list",
    "ruleaudit.list", "ruleaudit.scan",
    "self.context", "self.diagnose", "self.diagnostics", "self.failures", "self.info",
    "self.logs",
    "self.sj", "self.timeline", "self.tools", "self.trace",
    "sessions.list", "sessions.read", "sessions.wait",
    "skills.audit", "skills.list", "skills.read", "skills.search",
    "sysprobe.cpu", "sysprobe.disk", "sysprobe.mem", "sysprobe.runtime",
    "team.get", "team.list",
    "toolcontract.audit",
    "web.fetch", "web.search", "webui.inspect",
})


def plan_denies(tool):
    """True when a plan-locked session must not call `tool` (fail-closed).

    One rule for both doors (`classify` for the decision, the execute path for the
    reason): built-ins are allowed only when they are in `PLAN_READ_ONLY_TOOLS`;
    external MCP tools are gated only when their name is pinned in
    `PLAN_GATED_TOOLS`. Idempotent for dotted names.
    """
    name = str(tool or "").strip()
    if not name:
        return False
    if "__" in name:
        return name in PLAN_GATED_TOOLS
    return name not in PLAN_READ_ONLY_TOOLS


def session_plan_locked(sid):
    """True when `sid` is locked in plan mode with no approved plan.

    Unknown/missing sessions are never locked (session-less one-shot calls
    are unaffected — same rule as the exclusive-tools check). Never raises.
    """
    try:
        from longrun.memory import stores as _st
        s = _st.load_session(sid) if sid else None
    except Exception:  # noqa: BLE001 — the gate must never break classify
        return False
    if not s or not s.get("plan_mode"):
        return False
    plan = s.get("plan") or {}
    if plan.get("status") != "approved":
        return True
    # 2026-11-17: approving the CONTENT is not authorising the implementation.
    # The gate opens only with `implement` (the bar's ▶, the auto-policy, or an
    # explicit `docs implement`).
    return not bool(plan.get("implement"))


#: Tools offered NATIVELY to a model (OpenAI `tools=`) — highest-frequency first, so a
#: cap keeps the ones an agent calls constantly. The long tail stays reachable on the
#: text path (`self.tools {query}` + the JSON envelope), which is why a cap is safe.
#: NOTE: `todo.write`/`todo.update`/`todo.replan` do NOT belong here — they are HARNESS
#: ACTIONS applied by the agent loop, not registry tools, so listing them here offered
#: nothing (they were filtered out) while mis-describing them; `diag.tools_report`
#: answers their real shape instead (2026-12-04).
_NATIVE_PRIORITY = (
    "fs.read", "fs.write", "fs.edit", "shell.exec", "python.run", "self.tools",
    "grep.search", "glob.list", "web.search", "web.fetch",
    "web.deep_search",
    "memory.recall", "memory.core", "skills.search", "skills.read",
    # 2026-12-23 (session `architect`, the A10 peek loop): `sessions.peek` and
    # `sessions.lifecycle` were advertised in `_SUBTOOL_GUIDANCE` and reachable
    # on the text path, but NOT offered natively — so a model that emits native
    # `tool_calls` (this one did: `"_native": true`) had no schema for the
    # surface its own prose kept naming ("Leggo la sessione A10 con peek …") and
    # fell back to `sessions.list`, which never carries todos. It repeated that
    # verbatim call 4 times, got the byte-identical list each time, and the
    # repeat-success cap killed the whole turn (8 steps, 1.08M tok, todos never
    # read). The fix has TWO arms: make the right surface reachable (here), and
    # make the cap steer instead of stopping (agent.py). Both are needed.
    "sessions.list", "sessions.read", "sessions.peek", "sessions.lifecycle",
    "sessions.send", "sessions.reset_all", "job.create", "job.get",
    # 2026-12-25 (session refactor-engineer): evolve.create/commit were
    # text-path only, so a native-calling model needing the worktree commit
    # reached for the salient native job.create instead, failed twice, and
    # died failed_repeat before committing. Advertised means reachable.
    "evolve.create", "evolve.commit",
    # 2026-12-25 (session architect, 12:54): the flow does not END at the
    # commit — `evolve.merge` is the step the commit exists for, and it was
    # left off this list (and cut by the cap). The model announced
    # "merging via evolve.merge" three times in prose while its native
    # emissions kept landing on `evolve.commit`, whose noop receipt it
    # re-issued verbatim until the repeat guard stopped the turn. A flow
    # family rides natively WHOLE: create -> commit -> review -> merge,
    # with `evolve.status` (the read that names the state) beside them.
    "evolve.review", "evolve.merge", "evolve.status",
    "agent.list", "agent.get", "human.ask",
)

#: wire name -> canonical tool name. OpenAI/DeepSeek REQUIRE `function.name` to
#: match `^[a-zA-Z0-9_-]+$`, which a DOTTED namespace (`fs.read`) does NOT — a live
#: DeepSeek call answered `400 Invalid 'tools[0].function.name'` (2026-12-02). So
#: the wire name replaces `.` with `__` and this map decodes it back before dispatch.
_TOOL_WIRE: dict[str, str] = {}


def _wire_tool_name(name):
    """The provider-safe wire name of a canonical tool (`fs.read` -> `fs__read`)."""
    return str(name).replace(".", "__")


def canonical_tool_name(wire):
    """Decode a provider tool name back to Longrun's canonical name.

    A name the catalogue never offered (a hallucination, or an MCP tool already
    spelled with `__`) is returned UNCHANGED — only names `openai_tools` actually
    emitted are mapped, so a `server__tool` name is never rewritten to `server.tool`.
    """
    return _TOOL_WIRE.get(str(wire), str(wire))


# 2026-12-11 (scheduled harness sweep): the DESCRIBE budget. Frontier MCP
# servers cut `toolset describe` context ~74% with an enforced resource
# taxonomy + length cap (Harness Shipped Nov 2026). Longrun trims every
# model-facing description to this many chars in BOTH card paths below, so the
# native `tools=` list and the catalogue/MCP `tools/list` cannot drift apart.
DESCRIBE_MAX_CHARS = 400


def trim_description(text, limit=DESCRIBE_MAX_CHARS):
    """Trim one model-facing tool description to the describe budget.

    Never raises: non-strings become the tool name fallback, and the cut is a
    plain slice (no word-boundary guessing, so two callers agree byte for byte).
    """
    try:
        budget = int(limit or DESCRIBE_MAX_CHARS)
    except (TypeError, ValueError):
        budget = DESCRIBE_MAX_CHARS
    if budget <= 0:
        budget = DESCRIBE_MAX_CHARS
    if not isinstance(text, str) or not text:
        return ""
    return text[:budget]


def openai_tools(limit=None, names=None):
    """The enabled tools as OpenAI function schemas (for NATIVE `tool_calls`).

    2026-12-02: the ROOT fix for "a tool call leaks into the chat" — the model calls a
    tool by NAME and the SERVER returns a structured `tool_calls`, so nothing is parsed
    out of prose. `names`/`limit` are the caller's policy; a capped list is SAFE because
    any tool not sent can still be reached on the text path.
    """
    try:
        rows = catalog()
    except Exception:  # noqa: BLE001 — a catalogue hiccup must never break a turn
        return []
    enabled = {t["name"] for t in rows if t.get("enabled", True)}
    # 2026-12-08: the schema is read from the CATALOGUE ROW, not from `TOOL_SCHEMAS`.
    # `TOOL_SCHEMAS` is assembled at import time from the legacy table alone, while the
    # catalogue resolves each name through `tool_spec` — which also falls back to the
    # Matrix-PROMOTED tools (`src/longrun/tools/promoted/*.py`). Reading the dict
    # directly therefore sent an EMPTY card for a promoted tool that the catalogue AND
    # the validator know completely: `grep.search` shipped `description="grep.search"`
    # (11 chars), `properties={}` and NO `required`, while validation enforced
    # `pattern` — so the model could not know the one field it had to send and every
    # first call failed exit=64. `description` sits on the ROW (the catalogue publishes
    # only the four schema keys inside `inputSchema`), so it is carried over too; one
    # resolver now feeds both sides and they cannot disagree again.
    if names is not None:
        order = [n for n in names if n in enabled]
    else:
        order = [n for n in _NATIVE_PRIORITY if n in enabled]
        order += sorted(n for n in enabled if n not in _NATIVE_PRIORITY)
    out = []
    # 2026-12-08 (A76): a PROMOTED tool (`src/longrun/tools/promoted/*.py`) has NO
    # entry in TOOL_SCHEMAS — `_build_canonical_schemas()` walks LEGACY_SCHEMAS only —
    # so this loop sent an EMPTY card (properties={}, no required) for 26 of the 28
    # promoted tools while the validator (`diag.tools_report`, which resolves the
    # promoted map) enforced their REAL contract. `grep.search` advertised nothing yet
    # required `pattern`: every first call failed exit=64. `tool_spec()` already
    # resolves the whole chain at :3379 (promoted, then Matrix); this card path must
    # use the SAME resolution, or the two views diverge again.
    _prom = _mtx = _ext = None
    _seen_wire: set[str] = set()
    for name in order:
        # 2026-12-08: resolve across EVERY provider (see `resolved_schema`) — reading
        # `TOOL_SCHEMAS` here shipped an EMPTY card for every promoted tool.
        sch = resolved_schema(name)[0] or {}
        props = {k: v for k, v in (sch.get("properties") or {}).items()
                 if not str(k).startswith("_")}
        params = {"type": "object", "properties": props}
        if sch.get("required"):
            params["required"] = list(sch["required"])
        if sch.get("anyOf"):
            params["anyOf"] = sch["anyOf"]
        wire = _wire_tool_name(name)
        # 2026-12-11: the wire spelling is the provider's uniqueness key, not the
        # catalogue spelling. A native `a.b` wires to `a__b`, which is lexically
        # identical to an MCP tool already named `a__b` — both survive `catalog()`
        # (different `name` keys) but the provider rejects the turn with
        # "Tool names must be unique" (measured on session 93f524b5cafe, job J172:
        # the turn failed deterministically and the job stuck retrying it). First
        # in priority order wins; a duplicate is skipped, never sent.
        if wire in _seen_wire:
            continue
        _seen_wire.add(wire)
        if wire not in _TOOL_WIRE:
            _TOOL_WIRE[wire] = name
        out.append({"type": "function", "function": {
            "name": wire,
            "description": trim_description(str(sch.get("description") or name)),
            "parameters": params}})
        if limit and len(out) >= int(limit):
            break
    return out


def catalog():
    """Public catalogue for GET /api/tools and MCP tools/list.

    Every entry in the public catalogue is strictly namespaced (`<namespace>.<subtool>`
    or `<server>__<tool>`). Plain namespace keys in `config/tools.yaml` or
    `data/tools.overlay.yaml` provide namespace-level policy inheritance and are never
    emitted as standalone plain rows.
    """
    ext = _external_tools()
    mtx = _matrix_tools()
    prom = _promoted_tools()
    ship = shipped_tools()   # D-12: what Settings needs to offer "restore default"
    cfg_names = {k for k in (load_config()["tools"] or {}) if ("." in k or "__" in k)}
    names = sorted(cfg_names | set(TOOL_SCHEMAS.keys()) | set(prom) | set(mtx) | set(ext))
    out = []
    for name in names:
        if "." not in name and "__" not in name:
            continue
        spec = tool_spec(name, ext)
        if not spec:
            continue
        row = {
            "name": name,
            "origin": spec.get("origin", "nucleous"),
            "access": spec.get("access"),
            "enabled": spec["enabled"],
            "approval": spec["approval"],
            "auto_approve": spec["auto_approve"],
            "deny": spec["deny"],
            "always_ask": spec["always_ask"],
            "allow_hosts": spec["allow_hosts"],
            "roots": spec["roots"],
            "description": trim_description((spec["schema"] or {}).get("description", "")),
            "inputSchema": {k: v for k, v in (spec["schema"] or {}).items()
                            if k in ("type", "properties", "required", "anyOf")},
        }
        # Round 119: publish the effect declaration. The model-facing inputSchema
        # above stays untouched — the declaration is harness metadata, not schema.
        _eff = effect_row(name)
        if _eff:
            row["effect"] = _eff.get("effect")
            row["idempotent"] = bool(_eff.get("idempotent"))
            row["reads"] = list(_eff.get("reads") or [])
            row["writes"] = list(_eff.get("writes") or [])
        # D-12: the shipped policy lists, so the Permissions page can show a rule
        # the operator removed and put it back. Only non-empty ones are sent.
        # Round 102c: a deny entry may be a mapping `{pattern, why[, proof]}` since
        # round 63, and `str(mapping)` published a Python repr as the "default
        # rule" — the page rendered `{'pattern': …}` and "restore default" would
        # have installed that repr as a regex (a silently disabled guardrail).
        # `deny_parts` is the ONE normalizer; the catalogue publishes patterns.
        _ship = shipped_tool(name, ship) or {}
        _dflt = {"deny": deny_parts(_ship.get("deny"))[0],
                 "always_ask": deny_parts(_ship.get("always_ask"))[0]}
        for _k in ("deny", "always_ask"):
            _vals = _dflt[_k]
            if _vals:
                row[_k + "_default"] = _vals
        out.append(row)
    return out


_ENV_ASSIGN_RE = re.compile(
    # ed019c2c3302: the value may NOT carry a command substitution. `A=$(dd if=… ) ls`
    # used to be stripped as the "assignment" `A=$(dd if=…` (the old `[^\s;&|]*`
    # stopped at the space INSIDE `$(…)`), leaving `… ) ls` as the subject — so the
    # hard-deny (which judges THIS subject) never saw `dd`/`rm`/`curl` and the
    # payload RAN. Single quotes never expand, so `'…'` is literal and safe to
    # strip; a double-quoted value must not contain `$`/backtick; an unquoted value
    # must not contain `$`, backtick or `(`/`)`. A value with any of those is left
    # in place, so the raw command reaches the deny list (and only costs a card).
    r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*=(?:"
    r"'[^']*'"
    r"|\"[^\"$`]*\""
    r"|[^\s;&|$()`]+"
    r")\s+)+")


def tool_subject(tool, args):
    """The string a policy regex is matched against for this action."""
    # 2026-12-08 (A78): `subject`/`_subtool` are DECLARED SCHEMA KEYS, so reading
    # them from `TOOL_SCHEMAS` alone meant a promoted/Matrix tool resolved NO key
    # and its policy was matched against the whole JSON args instead of the
    # intended field — a silent widening of what a `deny`/`allow` pattern sees.
    # `external=False`: resolving an MCP subject must not spawn the servers.
    spec = resolved_schema(tool, external=False)[0] or {}
    key = spec.get("subject")
    args = args or {}
    if tool in ("git", "git.run"):
        return str(args.get("args", ""))
    if tool.startswith("git."):
        # 2026-12-06: the structured reads carry no shell string — the subject of
        # record is the checkout they read (the roots fence lives in the handler).
        return str(args.get("repo", "") or args.get("a", "") or "")
    if tool in ("shell", "shell.exec"):
        # JAG-85: `TZ=Europe/Rome date '…'` is still a read-only `date`. Drop the
        # leading `VAR=value` assignments so the auto-approve patterns (and the
        # hard-deny list) match the REAL command. A pointless approval gate here
        # cost a 30s wait and made a simple "what day is it" turn look stuck.
        # 2026-11-05: the background actions (status/stop/read/reset) carry NO
        # command; their subject is the action itself, so the policy can approve
        # a poll and stop without a card on every check.
        _act = str(args.get("action") or "").strip().lower()
        if _act and _act != "run" and not args.get("command"):
            return _act
        return _ENV_ASSIGN_RE.sub("", str(args.get("command", "")))
    if key == "action" and not args.get("action") and spec.get("_subtool"):
        return str(spec.get("_subtool"))
    if key:
        return str(args.get(key, ""))
    return json.dumps(args, sort_keys=True)


_HEREDOC_OP = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _quote_open(text, idx):
    """True when `idx` sits inside a single/double-quoted run of `text`."""
    q = None
    i = 0
    while i < idx:
        ch = text[i]
        if q:
            if ch == q:
                q = None
        elif ch in ("'", '"'):
            q = ch
        elif ch == "\\":
            i += 1
        i += 1
    return q is not None


def _deny_text(text):
    """The command with EVERY heredoc body removed — used only to WORD a refusal.

    Round 100: the deny judges the raw command. This helper answers one question:
    is the matching text only inside a body the command writes? If so the reason
    names `fs.write`, which writes the same bytes without scanning them. It never
    decides a verdict (round 94–99 taught that any stripping rule opens a
    one-command execution route: twelve measured shapes, three executed live).
    """
    if not isinstance(text, str) or "<<" not in text:
        return text
    out, pending = [], []
    for line in text.split("\n"):
        if pending:
            delim, strip = pending[0]
            if line.strip() == delim:
                pending.pop(0)
                out.append(line)
            elif not strip:
                out.append(line)
            continue
        out.append(line)
        for m in _HEREDOC_OP.finditer(line):
            if _quote_open(line, m.start()):
                continue
            pending.append((m.group(2), True))
    return "\n".join(out)


def deny_subject(tool, args):
    """The ONE subject for the hard-deny match (classify + the heuristic door).

    Round 94: the four consumers of `tool_subject` do different jobs — ask/auto and
    the off-intent note want the WHOLE text, the deny wants the command with
    heredoc data removed. Both doors that judge a denial call this one, so a
    second opinion cannot drift (`test_acceptance/1d8328a0c22f`).
    """
    return _deny_text(tool_subject(tool, args))


#: 77fe49c53b0f: EVERY host-execution tool carries the secret / permission-layer guard,
#: not only `shell.exec`. `python.run` runs arbitrary code on the host and had NO
#: deny list, so `open(f"/proc/{os.getppid()}/environ").read()` read the SERVICE's
#: own environ — every credential (LONGRUN_TOKEN, OPENROUTER_API_KEY, GITHUB_TOKEN,
#: TELEGRAM_BOT_TOKEN, …) — under `approvals.mode=full`; the shell `/proc` rule
#: never applied to it. Applied by CODE (ONE source) so a new `<ns>.run` tool
#: cannot be born ungated. Honest limit: a pattern guard stops the DIRECT forms,
#: not a determined obfuscator — the deepest fix is to keep the secrets out of the
#: service's environ/argv (deploy).
#: 9f82f7615ae1: the pattern named `environ|mem` but NOT `cmdline` — and the systemd unit
#: passes the bearer on the command line (`server.py … --token <SECRET>`), so
#: `open(f"/proc/{os.getppid()}/cmdline")` read the SAME secret from the sibling
#: pseudo-file (confirmed live on the running service). `cmdline` joins the guard.
#: fab07ee124d0: the control-API arm named only `127.0.0.1` and omitted `git`, while the
#: shipped shell rules also cover `localhost` — so a `*.run` tool (which relies on
#: THIS code guard alone) could `curl http://localhost:8790/api/git/commit`. The arm
#: now names every loopback spelling and the same endpoint list as the config.
#: 422984f37876: the arm required a `curl|wget` client, so it was a spelling check — a
#: `python3 -c "urllib.request.urlopen('http://127.0.0.1:8790/api/tools')"`, a
#: `node -e require('http')...`, a `perl -MLWP::Simple get(...)` and `nc` all
#: reached the CONTROL API around the gate. The loopback URL to a control endpoint
#: is now denied WHEREVER it appears (any language, any client) — what the rule
#: always meant. A public URL, the router at `:8080` and a non-`/api/` path stay open.
_CRITICAL_DENY = (
    r"/proc/[^\s;|&<>'\"]*/(environ|mem|cmdline)\b",
    r"LONGRUN_TOKEN",
    r"(?:^|[\s'\"=:(/])\.env(?!\.template\b)(?:\.[^\s'\";|&<>()]*)?(?=$|[\s'\";|&<>()])",
    r"tools\.overlay\.(?:ya?ml|json)",
    r"(?:127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])[^\n]*/api/(jobs|agents|teams|architect|tools|settings|docs|fs|edits|git)",
    # 9d3c9f438c52: a `python.run` can destroy the host WITHOUT naming a shell command —
    # `shutil.rmtree('/')` / `os.remove('/')`. These name the ROOT between quotes,
    # so a real path (`rmtree('/tmp/x')`) is untouched.
    r"\brmtree\s*\(\s*['\"]/['\"]\s*\)",
    r"\bos\.(?:remove|unlink|rmdir)\s*\(\s*['\"]/['\"]\s*\)",
    # 2026-12-13 incident: the data home (`~/.longrun`) was recreated empty and
    # every session was lost; nothing — code, watchdog, journal — explains it,
    # so the door is closed: an AGENT may never delete the data home from a
    # shell command or a python snippet, in any spelling of the path. Reads go
    # through the fs.* tools (guarded separately); deletion has no legitimate
    # agent spelling. The operator's own terminal is not this gate's business.
    r"\brm\b[^|;)\n]*['\"]?(?:~|\$HOME|\/[^\s'\"]*\/)[^\s'\"]*/\.longrun(?:['\"/\s;]|$)",
    r"\brmtree\s*\(\s*(?:os\.path\.expanduser\s*\(\s*)?['\"](?:~|\$HOME|\/)[^\s'\"]*?\.longrun(?!\.)[^\s'\"]*['\"]",
)

#: 9aaea934e791: a READER tool (`fs.*`, `diff*`, `grep.search`, `glob.list`) names a PATH,
#: and the same `/proc/*/environ` + policy-overlay reads are reachable through it
#: (`fs.read {path:"/proc/<pid>/environ"}` returned the service token under
#: `mode=full`). Its subject is the path (or the args JSON), so only the two
#: PATH-shaped patterns apply — the `.env`/token literals would false-positive on a
#: legitimate `grep.search {pattern:".env"}`, and the fs namespace already carries
#: its own `.env` rule. 9f82f7615ae1: `cmdline` added — the service's bearer sits on the
#: command line, so the path-shaped guard covers it here too.
_PATH_DENY = (
    r"/proc/[^\s;|&<>'\"]*/(environ|mem|cmdline)\b",
    r"tools\.overlay\.(?:ya?ml|json)",
)


def _host_exec(tool):
    """A tool that runs code/commands on the host: `shell.exec` and any `*.run`."""
    t = str(tool or "")
    return t == "shell.exec" or t.endswith(".run")


def _path_reader(tool):
    """A tool whose subject is a filesystem path (or args carrying one)."""
    t = str(tool or "")
    return (t.startswith("fs.") or t == "diff" or t.startswith("diff.")
            or t in ("grep.search", "glob.list"))


def _deny_patterns(tool, spec):
    """The hard-deny list for `tool`: its own, plus the critical guard it needs."""
    deny = list((spec or {}).get("deny") or [])
    extra = _CRITICAL_DENY if _host_exec(tool) else (
        _PATH_DENY if _path_reader(tool) else ())
    for p in extra:
        if p not in deny:
            deny.append(p)
    if _host_exec(tool):
        # 9d3c9f438c52: a host-EXECUTION tool that is not the shell (`python.run`, any
        # `*.run`) runs arbitrary code and can shell out, so it obeys the SHELL's
        # hard-deny policy too — the destructive root/mkfs/dd/fork-bomb class AND
        # the run/transcript/store-tampering class, not only the secret guard.
        # ONE editable policy (the shell `deny` list), applied to every door onto
        # the host; for `shell.exec` this is the same list (deduped, a no-op).
        #
        # v1425: NOT for the shell's OWN tools (`shell`, `shell.exec`). Those
        # already RECEIVE that list from their namespace via `tool_spec`, so
        # re-adding it here made the operator's narrowing of the sub-tool
        # IMPOSSIBLE: the overlay `deny` on `shell.exec` REPLACES the namespace
        # list (05c3e4813cd1), and this union silently re-widened it back (93c4c3a79380
        # deletability — the operator's own words: "i can delete hard blocks").
        # Measured: `classify("shell.exec", "grep .env")` stayed `denied` after
        # the `.env` rule was deleted from `shell.exec`. The union is for the
        # OTHER host-exec tools, whose spec does not inherit the shell policy.
        _ns_prefix = str(tool).split(".", 1)[0]
        if _ns_prefix != "shell":
            try:
                _shell_deny = ((load_config().get("tools") or {}).get("shell")
                               or {}).get("deny") or []
                for entry in _shell_deny:
                    pat = entry.get("pattern") if isinstance(entry, dict) else entry
                    if pat and pat not in deny:
                        deny.append(pat)
            except Exception:  # noqa: BLE001 — a lookup must never open a hole
                pass
    return deny


def deny_hit(tool, args):
    """The hard-deny pattern `tool`+`args` matches, or "" — with NO side effects.

    2026-11-21: the operator's preview doors (`/api/fs/read`, `/api/fs/structured`,
    `/api/fs/sheet`, `/api/fs/raw`) are the same module's other entrance to the
    filesystem, and they served the repo `.env` while `fs.read` refused it: one
    rule, two answers (measured — the tool said "denied", the HTTP door returned
    the API bearer and every provider key). They now ask THIS judge. It shares the
    patterns with `classify` but skips the approval machinery and the
    `rule_firings` accounting, which would otherwise count an operator preview as
    a blocked tool call.
    """
    _cname = canonical_name(tool, args)
    spec = tool_spec(_cname) or {}
    return _deny_match(_cname, _deny_patterns(_cname, spec), deny_subject(tool, args)) or ""


def deny_parts(entries):
    """Split a configured deny list into (patterns, notes, proofs).

    Round 63: a deny entry may be a bare regex (the historical shape) or a
    mapping `{pattern, why}`. The WHY lives beside the rule that enforces it —
    one truth, no second table to drift — and `classify` appends it to the
    refusal. Measured 2026-11-18: 13 `shell.exec · permission` cards answered
    with nothing but the regex (`matches hard-deny pattern 'LONGRUN_TOKEN'`), so
    the model was told WHICH rule fired and never what to use instead; 4 of the
    14 never recovered. The message shape before the dash is unchanged, which is
    what the pins (`b3a1cebf6de5`, `27012381a7ad`, `fe32740e830a`) and `failure_family` read.

    Round 68: the same mapping may carry `proof: <test id>` — the test that makes
    the rule a PROVEN guardrail even when it has never fired. `policy_report`
    uses it for `never_fired`: a rule that has no firing and no proof is
    `never_fired_unproven`, which is the one state the operator must audit.
    """
    patterns, notes, proofs = [], {}, {}
    for entry in entries or ():
        if isinstance(entry, dict):
            pattern = str(entry.get("pattern") or "").strip()
            if not pattern:
                continue
            patterns.append(pattern)
            why = str(entry.get("why") or "").strip()
            if why:
                notes[pattern] = why
            proof = str(entry.get("proof") or "").strip()
            if proof:
                proofs[pattern] = proof
            continue
        text = str(entry or "")
        if text:
            patterns.append(text)
    return patterns, notes, proofs


def match_patterns(patterns, text, on_broken="restrict", field=None):
    """The first pattern matching `text`, else None.

    `on_broken` decides what a NON-COMPILING pattern means, because the caller's
    fail-safe direction differs:
      * "restrict" (deny, always_ask) — treat it as a match, so a misconfigured
        deny list still blocks (JAG-431r4b fail-closed).
      * "ignore" (auto_approve) — treat it as NO match, so a misconfigured
        auto-approve list can never AUTO-APPROVE (f448eee4680d: returning the broken
        pattern there made the safe default fail OPEN).
    Either way the breakage is recorded as a `policy.error`. `field` (5a88c131e389) names
    the real policy field the broken pattern came from (`deny`/`always_ask`/
    `auto_approve`), so the event stops calling every breakage a "deny" one.
    """
    for p in patterns:
        try:
            if re.search(p, text):
                return p
        except re.error as _exc:
            # JAG-431r4b: a malformed regex used to be silently skipped, leaving
            # the action unblocked (fail-open). Record it and answer per the
            # caller's safe direction (f448eee4680d).
            try:
                from longrun.core.server import publish as _publish
                # 5a88c131e389: `events.publish(kind, **data)` — the EVENT kind is the
                # positional FIRST arg, so a payload `kind=` keyword raised
                # `TypeError` here (swallowed below) and the `policy.error` NEVER
                # fired. The sub-detail now rides `field`/`when`: the real policy
                # field (`deny`/`always_ask`/`auto_approve`) and where it broke.
                _publish("policy.error", field=field, when="match",
                         pattern=p, error=str(_exc))
            except Exception:  # noqa: BLE001 — policy.error publish is best-effort; the fail-closed return below is the outcome
                pass
            if on_broken == "ignore":
                continue
            return p
    return None


#: 9d3c9f438c52: separators that hide a shell command inside an ARG LIST — flattened to
#: spaces so the string hard-deny patterns still see the command.
_LIST_SEP = re.compile(r"['\",\[\]()]")

#: 20270101-1945 (round 3): harmless redirects that must not pair a `>` with a
#: protected path in a later segment. The broad deny arms walk the whole line
#: (`[^\\n]*`), which is what makes them strong against `$(...)`/quote tricks;
#: stripping ONLY these tokens (fd-numbered or `&>` to /dev/null, fd-dup to a
#: digit/`-`) before matching removes the false positive without narrowing
#: the arm. A redirect INTO a protected path is never stripped: its target
#: is neither /dev/null nor a bare fd digit.
_HARMLESS_REDIRECT = re.compile(
    r"(?:\d+|&)?>>?\s*(?:/dev/null(?![\w/-])|&\d+|&-)")


def _neutralise_harmless_redirects(subject):
    """Strip harmless fd redirects (`2>/dev/null`, `2>&1`, `&>/dev/null`, …)
    from a shell subject before hard-deny matching. Round 3: fix the false
    positive in code so the broad `[^^\\n]*` arms stay broad."""
    return _HARMLESS_REDIRECT.sub(" ", subject)


def _deny_match(tool, patterns, subject):
    """The hard-deny pattern `subject` matches, or None.

    9d3c9f438c52: a host-execution tool that is not the shell runs CODE, and a destructive
    shell command can hide in an ARG LIST (`subprocess.run(['rm','-rf','/'])`) where
    the tokens are comma/quote separated and the string patterns (which need
    whitespace) never match. A flattened variant is tested too. The shell's own
    subject is already a command string, so it is judged as-is; `_host_exec` is the
    same ONE classifier the guard itself uses, so a new `*.run` tool inherits this.
    """
    if tool in ("shell", "shell.exec"):
        subject = _neutralise_harmless_redirects(subject)
    hit = match_patterns(patterns, subject, field="deny")
    if not hit and _host_exec(tool) and tool not in ("shell", "shell.exec"):
        flat = _LIST_SEP.sub(" ", subject)
        if flat != subject:
            hit = match_patterns(patterns, flat, field="deny")
    return hit


from longrun.util.fswrite import path_under as _under


# JAG-388: THE session workspace is the boundary for EVERY tool. Anything that
# reaches outside it needs approval — governed by approvals.mode ALONE (mode=full
# is the operator's explicit opt-out). These helpers decide, for a concrete
# action, whether it touches a path OUTSIDE the session workspace.
#
# System / scratch trees an ordinary command legitimately references without
# meaning to leave the workspace (`/usr/bin/python3`, `/tmp/...`, `/dev/null`).
# Deliberately NOT included: `/etc`, `/root`, `/home` (other users / other repos)
# — those still escalate.
_SYSTEM_ROOTS = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/dev", "/proc",
                 "/sys", "/run", "/tmp", "/opt", "/snap")
# a shell word (no quotes / operators); we then look for path-like words
_SHELL_WORD = re.compile(r"[^\s;|&()<>'\"]+")


def _is_system(path):
    return any(path == r or path.startswith(r + "/") for r in _SYSTEM_ROOTS)


# Per-session FULL APPROVAL (2026-12-31): the operator may mark ONE session
# (`stores.set_session_trust(sid, "full")`) so its fs tools reach the whole host
# WITHOUT changing the global `approvals.mode`. `approvals_full` sits on the fs
# HOT PATH (every fs.read/write/edit/glob/grep resolves a path), so a per-call
# session-file read would tax every call. This small in-process cache answers
# from a dict AFTER the FIRST read for a given session; `stores.set_session_trust`
# calls `invalidate_session_trust` so a change is seen at once. The global config
# still answers FIRST, so a global `full`/`auto`/`yolo` never touches a session.
_SESSION_TRUST_CACHE: dict[str, str] = {}


def invalidate_session_trust(sid):
    """Drop the cached trust of `sid` (called by `stores.set_session_trust`)."""
    try:
        _SESSION_TRUST_CACHE.pop(str(sid), None)
    except Exception:  # noqa: BLE001 — invalidation must never raise
        pass


def _session_full(session):
    """True when `session`'s stored trust is `full`. Cached — one read, then a
    dict lookup; an unreadable record degrades to `standard` (never `full`)."""
    if not session:
        return False
    sid = str(session)
    trust = _SESSION_TRUST_CACHE.get(sid)
    if trust is None:
        try:
            from longrun.memory import stores as _st
            trust = str((_st.load_session(sid) or {}).get("trust")
                        or "standard").strip().lower()
        except Exception:  # noqa: BLE001 — trust must never break a resolve
            trust = "standard"
        _SESSION_TRUST_CACHE[sid] = trust
    return trust == "full"


def approvals_full(session=None):
    """JAG-516: True when the operator chose `approvals.mode=full` (or the
    `auto`/`yolo` aliases) — the explicit "let the agent work" opt-out — OR when
    the named SESSION carries the per-session `full` trust (2026-12-31).

    In `full` the filesystem tools (fs.read / fs.write / fs.edit / diff / glob)
    are UNRESTRICTED, exactly like `shell.exec`, which never had a root
    allow-list. Any other mode keeps the per-tool roots from config/tools.yaml.

    The cheap global config is read FIRST: a global `full`/`auto`/`yolo` answers
    True without ever consulting the session, so the normal case adds no per-call
    session read (a dict lookup after the first, cached lookup).
    """
    global_full = False
    try:
        ap = load_config().get("approvals") or {}
        global_full = str(ap.get("mode", "normal")).lower() in ("full", "auto", "yolo")
    except Exception:  # noqa: BLE001
        global_full = False
    if global_full:
        return True
    return _session_full(session)


# 2026-12-31 (tool-efficiency): the session's ACTIVE worktree, once it created one.
# Same hot-path reason as the trust cache above: `resolve_path` runs on every fs
# call, so a per-call session read would tax it. One read, then a dict lookup;
# `stores.set_session_worktree` calls `invalidate_session_worktree` on a change.
_SESSION_WORKTREE_CACHE: dict[str, str] = {}


def invalidate_session_worktree(sid):
    """Drop `sid`'s cached ACTIVE worktree (called by `stores.set_session_worktree`)."""
    try:
        _SESSION_WORKTREE_CACHE.pop(str(sid), None)
    except Exception:  # noqa: BLE001 — invalidation must never raise
        pass


def _session_worktree(session):
    """The realpath of `session`'s stored ACTIVE worktree, else "" (cached).

    Empty for a session with no worktree, an unreadable record or no session at
    all — so a caller with no active worktree keeps its byte-identical behavior.
    """
    if not session:
        return ""
    sid = str(session)
    wt = _SESSION_WORKTREE_CACHE.get(sid)
    if wt is None:
        try:
            from longrun.memory import stores as _st
            wt = str((_st.load_session(sid) or {}).get("worktree") or "").strip()
        except Exception:  # noqa: BLE001 — a worktree must never break a resolve
            wt = ""
        _SESSION_WORKTREE_CACHE[sid] = wt
    return wt


def session_worktree(session=None):
    """Public read of `_session_worktree` for callers outside this module."""
    return _session_worktree(session)


def _resolve_any(raw, base):
    """Absolute-ize a path-like token: expand `~`, join a RELATIVE path against
    `base` (the session workspace), then realpath. None when unresolvable."""
    try:
        p = os.path.expanduser(str(raw).strip("'\""))
    except Exception:  # noqa: BLE001
        return None
    if not os.path.isabs(p):
        p = os.path.join(base or os.getcwd(), p)
    return os.path.realpath(p)


def _shell_paths(command):
    """Path-like words in a shell command: absolute, `~`, `./`/`../`, plus the
    argument of a directory-changing builtin/flag (`cd`/`pushd`/`-C`). Best-effort:
    it bounds the EXPLICIT intent, which is what an approval gate can review."""
    out = []
    prev = ""
    for w in _SHELL_WORD.findall(command or ""):
        cand = None
        if w.startswith(("/", "~", "./", "../")) or w == "..":
            cand = w
        elif "$" in w:
            # 2026-11-14: a shell VARIABLE hid the path from this scan, so
            # `cat $HOME/.ssh/id_rsa` matched the `^cat` auto-approve pattern and
            # read the key, while the same command spelled `~/.ssh/id_rsa` asked.
            # Expand what the shell would expand; an unknown name stays as-is.
            exp = os.path.expandvars(w)
            if exp != w and exp.startswith(("/", "~")):
                cand = exp
        elif w.startswith("--directory="):
            cand = w.split("=", 1)[1]
        elif w.startswith("-C") and len(w) > 2:
            # 54145d0be179: git/make/tar accept the ATTACHED form `-C<path>`
            # (`git -C/etc clean`). The SPACED form is handled by `prev` below;
            # without this branch the attached path was invisible to the workspace
            # boundary, so the command reached outside with no boundary reason.
            cand = w[2:]
        elif prev in ("cd", "pushd", "-C", "--directory"):
            cand = w
        prev = w
        if cand:
            out.append(cand)
    return out


def touches_outside(tool, args, workspace):
    """JAG-388: a reason string if `tool` reaches OUTSIDE the session workspace,
    else None. Applies to EVERY tool that names a filesystem path: fs.* / diff
    (`path`), git (`cwd`), and shell (its `cwd`, any `cd`/`-C`, and any absolute /
    `~` / `..` word). The agent's own sandbox scratch and the system/scratch trees
    are treated as inside. Only meaningful when a session `workspace` is set."""
    if not workspace:
        return None
    a = args or {}
    paths = []
    if tool in ("fs.read", "fs.write", "fs.edit", "diff", "diff.files", "diff.text"):
        if a.get("path"):
            paths.append(str(a["path"]))
    elif tool in ("grep.search", "glob.list"):
        # 2026-11-14 (bug hunt): a path-reading tool that names its target with a
        # DIFFERENT key (`grep.search.path`, `glob.list.root`) was invisible to this
        # boundary, and both are `approval: auto` — so on a path outside the session
        # workspace `grep.search` returned file CONTENTS with no card while `fs.read`
        # on the same path asked (measured: required vs auto in one classify call).
        if a.get("path") or a.get("root"):
            paths.append(str(a.get("path") or a.get("root")))
    elif tool in ("git", "git.run"):
        if a.get("cwd") or a.get("workspace"):
            paths.append(str(a.get("cwd") or a.get("workspace")))
    elif tool in ("shell", "shell.exec"):
        if a.get("cwd"):
            paths.append(str(a["cwd"]))
        # ad4b0a4bc99f: `workspace` is the shell's working directory too (`_shell` uses it
        # as `base` when `cwd` is absent). It was invisible to this scan, so a
        # command whose TEXT carries no path (`grep -r SECRET .`) reached any
        # directory by naming it as `workspace` and still auto-approved.
        if a.get("workspace"):
            paths.append(str(a["workspace"]))
        paths.extend(_shell_paths(str(a.get("command", ""))))
    else:
        return None
    for raw in paths:
        p = _resolve_any(raw, workspace)
        if p is None:
            continue
        if _under(p, workspace) or _under(p, workspace_dir()) or _is_system(p):
            continue
        return "path outside the session workspace: %s" % p
    return None


# I-4: the memory buckets the chat prompt actually emits (`model/prompt.py`,
# `_provider_memory`) are ingress channels — the memory store is written by the
# MODEL from whatever it read, so a poisoned fact/lesson/core note is derived,
# untrusted data (ClawMMU: label derived data, gate the action at runtime).
_TAINT_MARKERS = ("[harness] Observation", "Observation (step ",
                  "Relevant memories", "## Memory \u2014 user facts",
                  "## Memory \u2014 self-distilled lessons", "## Core memory",
                  # a8b144099f66: the carry-forward block a compaction appends when
                  # untrusted content was read earlier in the session. Without it
                  # a model-written summary launders the attribution and a standing
                  # auto-approval wrongly re-fires (arXiv:2611.32194).
                  _COMPACTION_UNTRUSTED_MARK)
_TAINT_REASON = ("untrusted content in proposing context - "
                 "standing auto-approval suspended")


def _standing_suspended(hist):
    """True when a standing auto-approval must not fire (M2a)."""
    return bool(hist) and context_has_untrusted(hist)


def readonly_action(tool, subject):
    """True when `tool`/`subject` PROVABLY only reads — it has no environment
    effect an injected instruction could hijack.

    Two sources, both fail-closed: the curated exploration allowlist
    (`PLAN_READ_ONLY_TOOLS`) for built-ins, and the shell purity gate
    (`harness.shellread.reads_only`: every segment on the read-only allowlist,
    no redirect / substitution / `-delete` / `-i`) for a shell command. An
    unknown tool or an unparsed command answers False.
    """
    if tool in PLAN_READ_ONLY_TOOLS:
        return True
    if tool in ("shell", "shell.exec"):
        try:
            from longrun.harness import shellread as _sh
            return bool(_sh.reads_only(subject)[0])
        except Exception:  # noqa: BLE001 — a broken gate stays fail-closed
            return False
    return False


def _policy_patterns_compile(pats):
    """True when every pattern in `pats` is a valid regex.

    f448eee4680d: a MALFORMED policy must stay conservative. The shell purity gate is an
    ADDITIONAL auto-approve source, so it must not fire when the operator's own
    `auto_approve` list is broken — `match_patterns` has already chosen to IGNORE
    a non-compiling pattern for that caller, and auto-approving on top of a policy
    nobody can read is the fail-open the pin protects against.
    """
    for p in (pats or []):
        try:
            re.compile(str(p))
        except re.error:
            return False
    return True


def _suspend(hist, tool, subject, autonomous):
    """Whether a standing auto-approval must be suspended to `required`.

    M2a: untrusted content in the proposing context suspends a standing
    auto-approval. 2026-12-06 (live J1): in an AUTONOMOUS turn — a job / routine
    worker runs with `autonomous=True`, no browser attached — there is NOBODY to
    answer the approval card, so suspending a PROVABLY read-only action left the
    worker unable to even list files: every `glob.list` / `self.tools` /
    `agent.list` call went to `required` and EXPIRED, and the job could not run.
    The rule exists to stop an injected instruction from triggering a harmful
    auto-approved EFFECT; a read-only action has no effect to hijack and the
    unattended turn cannot ask, so it is exempt. A mutating auto-approval
    (`memory.forget`, a write, …) stays suspended — the interactive chat path is
    unchanged (b8d97070114d).
    """
    if not _standing_suspended(hist):
        return False
    if autonomous and readonly_action(tool, subject):
        return False
    return True


def context_has_untrusted(messages):
    """Pure M2a probe (ClawMMU App. B): a standing permission applies only
    when no untrusted content entered the proposing context.

    Scans the passed context for the ingress markers that occur in Longrun
    histories: v2-loop observations ("Observation (step N/M):"), legacy
    harness observations ("[harness] Observation"), and retrieved memory
    blocks ("Relevant memories"). Memory injected at call time via a system
    role (context_engine.build) is NOT in the persisted transcript, so it is
    covered only when present in the passed messages. `None` (one-shot API
    calls with no proposing context) is clean by definition.
    """
    if not messages:
        return False
    for msg in messages:
        content = msg.get("content", "") if isinstance(msg, dict) else msg
        try:
            text = content if isinstance(content, str) else str(content)
        except Exception:  # noqa: BLE001 - probing must never break the gate
            continue
        for marker in _TAINT_MARKERS:
            if marker in text:
                return True
    return False


def in_scope(tool, allow):
    """True when `tool` is admitted by an allow-list (I-1).

    One entry may be an exact name ("fs.read") or a NAMESPACE ("fs"), which
    admits every `fs.*` tool. `"*"` admits everything; `None` means unrestricted.
    """
    if allow is None:
        return True
    name = str(tool or "")
    for entry in allow or ():
        e = str(entry or "").strip()
        if not e:
            continue
        if e == "*" or name == e or name.startswith(e + "."):
            return True
    return False


def classify(tool, args, workspace=None, hist=None, allow=None, scope_name=None,
             session=None, autonomous=False):
    """Approval decision for a concrete action.

    JAG-388: when a session `workspace` is given, ANY action — a file op, a git
    repo, or a shell command — that reaches a path OUTSIDE it is `required`,
    regardless of the per-tool policy. Only `approvals.mode=full` relaxes it.
    Returns (decision, reason) with decision in:
      disabled | denied | auto | required
    `hist` (M2a) is the proposing context: when it holds untrusted
    content, standing auto-approvals are suspended (the call needs
    approval). `None` (one-shot API calls) means no context: clean.
    `allow` (I-1) is a delegated role's tool scope: a tool outside it is
    `denied` BEFORE every other rule, including `approvals.mode=full`, because
    the scope is the delegation contract, not a convenience gate.
    `session` (v1051b) is the SESSION whose `plan_mode` applies. It must be
    passed explicitly by the two production doors: reading it out of `args` only
    ever worked for tests, so a locked chat could still write (live 2026-11-16).
    The args fallback stays for callers that carry `_session`/`run_id`.
    `autonomous` (2026-12-06) marks a turn that runs with NO operator attached
    (a job / routine worker): the M2a taint rule does not suspend a PROVABLY
    read-only action there, because nobody can answer the card it would raise.
    """
    # The call is judged under the SAME name the execute door runs it as, so an
    # action alias cannot reach a gated row through the plain namespace (see
    # `_ACTION_ALIASES`). `canonical_name` is idempotent for dotted names.
    tool = canonical_name(tool, args)
    spec = tool_spec(tool)
    if spec is None:
        return "denied", "unknown tool %r" % tool
    if not in_scope(tool, allow):
        return "denied", ("role_scope:%s — this role may not call %r (allowed: %s)"
                          % (scope_name or "?", tool, ", ".join(allow or ()) or "none"))
    if not spec["enabled"]:
        return "disabled", "tool %r is not in the allowlist (config/tools.yaml)" % tool
    subject = tool_subject(tool, args)
    # Round 100: the deny judges the RAW subject again — three adversarial sweeps
    # (A54 r94/r95-97/r98) found a new one-command execution route each time the
    # heredoc body was stripped. The friction it removed was one refusal; the
    # hole it opened was execution of the body with the secret in the result. A
    # body-borne match is still REFUSED, and the alternative is named: the body
    # only reaches a file, and `fs.write` writes it with no content scan.
    hit = _deny_match(tool, _deny_patterns(tool, spec), subject)
    if hit:
        note_rule_hit(tool, "deny", hit, subject)
        why = (spec.get("deny_why") or {}).get(hit)
        # Round 63: the rule may carry its own explanation (what it protects and
        # what to use instead). The shape before the dash is unchanged — the pins
        # and `failure_family` read it — and a rule without a note answers exactly
        # as it did before.
        reason = ("matches hard-deny pattern %r — denied because %s" % (hit, why)
                  if why else "matches hard-deny pattern %r" % hit)
        if tool in ("shell", "shell.exec") and \
                not match_patterns(_deny_patterns(tool, spec), _deny_text(subject), field="deny"):
            # Round 100: the only match is inside a heredoc BODY this command
            # writes to a file. Still refused (one-command execution routes kept
            # appearing), but the caller is told the act that IS allowed.
            reason += (" — the match is inside a heredoc BODY this command only writes "
                       "to a file; write that file with `fs.write` (its content is not "
                       "scanned) or leave the line out")
        return "denied", reason
    if spec["approval"] == "denied":
        return "denied", "tool policy is 'denied'"
    # JAG-535/538: exclusive tools enforce a dual-permission model — the tool must
    # be enabled here AND the calling session must be `architect` or have
    # `allow_architect: true`. Even `approvals.mode=full` never bypasses the
    # session privilege check when `run_id` / `session` is provided in `args`.
    # The marker is the schema's own `_origin`, not a name prefix: exclusive tools
    # are now named `namespace.tool` (`agent.prompt_set`), with no shared prefix.
    # 79bc40383511: ONE source of truth — the verdict AND the reason come from
    # `architect.check_dual_permission`, the same function the execute path
    # uses. A second inline copy of this message lived here and already drifted
    # once (different wording for the same denial).
    if (spec.get("schema") or {}).get("_origin") == "exclusive":
        sess_ref = (args or {}).get("_session") or (args or {}).get("run_id")
        if sess_ref is not None:
            from longrun.agent import architect as _lra
            _ok, _why = _lra.check_dual_permission(tool, sess_ref)
            if not _ok:
                return "denied", _why
    # 7597c6d8188c: a DELEGATION tool (`job.*`) is gated by ORG POSITION, not by a grant —
    # enabled + the caller is a coordinator (an agent with direct reports). Same
    # one-source rule: the verdict comes from the module that owns the tool.
    if (spec.get("schema") or {}).get("_origin") == "delegation":
        sess_ref = (args or {}).get("_session") or (args or {}).get("run_id")
        if sess_ref is not None:
            from longrun.agent import architect as _lra
            _ok, _why = _lra.check_delegation(tool, sess_ref)
            if not _ok:
                return "denied", _why
    # F4 (Cline plan-before-act direction): a session locked in plan mode may
    # only EXPLORE — every mutating built-in is denied until the operator approves
    # the proposed plan (`stores.approve_plan`). FAIL-CLOSED: the allowlist is
    # `PLAN_READ_ONLY_TOOLS`, so a tool nobody remembered cannot slip through (live
    # 2026-11-16: `matrix.scaffold` wrote a file inside a locked turn while
    # `fs.write` was refused). An explicit lock: even approvals.mode=full never
    # bypasses it (matrix-promote precedent).
    _sess = session or (args or {}).get("_session") or (args or {}).get("run_id")
    if session_plan_locked(_sess) and plan_denies(tool):
        # 2026-11-17: the reason must TRANSLATE the state into the OPERATOR's next
        # action, not describe it in jargon. Measured on session `architect`: 6
        # refusals read "is not exploration" and the agent re-proposed the plan
        # instead of telling the operator to click ▶ — the DOCUMENT block says this
        # correctly, the tool refusal did not.
        _pstate = {}
        try:
            from longrun.memory import stores as _stm
            _pstate = (_stm.load_session(_sess) or {}).get("plan") or {}
        except Exception:  # noqa: BLE001 — the reason must never break classify
            _pstate = {}
        _status = str(_pstate.get("status") or "none")
        if _status in ("", "none"):
            _state = "no plan has been proposed yet"
        elif _status == "proposed":
            _state = "a plan is PROPOSED and not decided yet"
        elif _status == "rejected":
            _state = "the proposed plan was REJECTED"
        else:  # approved, but the implementation was never authorised
            _state = ("the plan is APPROVED but the implementation was NOT "
                      "authorised")
        return "denied", (
            "plan mode: this session is locked and %s, so %r is blocked (only "
            "read-only tools run). This is NOT a mistake in your call — the "
            "OPERATOR must decide. Tell them, in plain words, exactly that: the "
            "fix is the ▶ on the plan bar, or `forge.py docs implement` (that "
            "command is the OPERATOR's — your own `docs` tool accepts only "
            "plan|spec|status). Propose with `docs` action=plan if there is "
            "nothing to decide yet, then STOP and wait."
            % (_state, tool))
    # PT3: `matrix.promote_to_nucleous` / `matrix{action:"promote_to_nucleous"}` is gated EXCLUSIVELY
    # by the dedicated `approvals.allow_matrix_promote` checkbox — even `approvals.mode=full` never unlocks it.
    if tool == "matrix.promote_to_nucleous" or (
        tool == "matrix" and str((args or {}).get("action") or "").strip().lower() == "promote_to_nucleous"
    ):
        ap_mtx = load_config().get("approvals") or {}
        if not bool(ap_mtx.get("allow_matrix_promote", False)):
            return "denied", (
                "promote_to_nucleous requires the dedicated allow_matrix_promote checkbox "
                "in Settings > Tools & approvals (even FULL mode does not authorize it)"
            )
        return "auto", "allow_matrix_promote checkbox is enabled"
    # 2026-11-05 (operator: "Git push in full does not ask for approval"): an
    # `always_ask` rule is a MATCHED subject that must reach a human even when the
    # global approvals.mode is FULL. It is checked before that fast path below, so
    # the operator can protect one action (git push) without giving up FULL for the
    # other 180 tools. It is NOT a hard deny: approving the card still runs it.
    hit_ask = match_patterns(spec["always_ask"], subject, field="always_ask")
    if hit_ask:
        note_rule_hit(tool, "always_ask", hit_ask, subject)
        return "required", "matches always-ask pattern %r (FULL does not skip it)" % hit_ask
    # JAG-127c/388: global approval switch, set from the Config panel (persisted
    # in the overlay). `full` = never ask for anything (hard-deny/disabled still
    # win). It is now the ONLY thing that relaxes the workspace boundary below.
    ap = load_config().get("approvals") or {}
    if str(ap.get("mode", "normal")).lower() in ("full", "auto", "yolo"):
        return "auto", "approvals.mode=full — never ask"
    # 2026-12-31: a per-session `full` trust relaxes the boundary exactly like the
    # global mode — but ONLY for its own session. Placed HERE, AFTER hard-deny,
    # disabled, role-scope, exclusive, delegation, plan-lock and always-ask (all
    # of which still win) and reusing the `_sess` resolved above. The hard-deny
    # list stays ABSOLUTE: a session-full never lifts it (same as global full).
    if _sess and _session_full(_sess):
        return "auto", "session trust=full — never ask"
    # M11: a destructive SUBTOOL overrides the per-tool policy. `improve` is
    # `approval: auto`, but `improve.evolve` archives a live skill — ask.
    # Checked AFTER the global mode (full/auto/yolo still bypasses) and BEFORE
    # the per-tool 'auto' fast path below.
    gate = subtool_gate(tool, args)
    if gate:
        return gate
    # P1 (Paperclip N3): rate_limit + argument_filters from the tool policy
    # (config/tools.yaml). Checked AFTER the global mode (full bypasses, like
    # the M11 gate) and BEFORE the per-tool 'auto' fast path. An invalid
    # rate config fails CLOSED; unknown filter decisions are ignored.
    rl = spec.get("rate_limit")
    if rl is not None:
        _rl = (rate_consume(tool, rl.get("max_calls"), rl.get("window_secs"))
               if isinstance(rl, dict)
               else "limited: invalid rate_limit config for %r" % (tool,))
        if _rl != "ok":
            return "denied", "rate_limit:%s %s" % (tool, _rl)
    _af = argument_filter_hit(spec.get("argument_filters"), args)
    if _af == "denied":
        return "denied", "argument_filter:%s matched denied args" % (tool,)
    if _af == "required":
        return "required", "argument_filter:%s matched approval-gated args" % (tool,)
    # JAG-388: ONE rule for EVERY tool — anything that reaches OUTSIDE the session
    # workspace needs approval, governed by approvals.mode ALONE. `mode=full` (the
    # explicit opt-out) already returned above, so here mode != full. Neither the
    # per-tool `approval: auto` nor the old `outside_workspace` toggle can defeat
    # it: they used to let `shell.approval: auto` run `cd /fuori && rm -rf x`
    # silently. Covers fs.* / diff, git, shell (cwd, `cd`/`-C`, path args) and the
    # auto-approved readers that name their target with another key (grep.search
    # `path`, glob.list `root` — see `touches_outside`).
    if workspace:
        _out = touches_outside(tool, args, workspace)
        if _out:
            return "required", _out
    if spec["approval"] == "auto":
        if _suspend(hist, tool, subject, autonomous):
            return "required", _TAINT_REASON
        return "auto", "tool policy is 'auto'"
    # 2026-12-06 (live J1): a COMPOUND read-only shell command
    # (`cd X && pwd && ls && echo … && find … | wc -l`) never matched the
    # anchored single-command `auto_approve` patterns below, so an ordinary
    # INSPECTION step — read-only, zero side effect — was escalated to
    # `required` and, on an UNATTENDED job worker, EXPIRED with nobody to
    # approve it: the worker could not even count the files it was asked for.
    # The purity gate already exists and is fail-closed
    # (`harness.shellread.reads_only`), so a PROVABLY pure command is
    # auto-approved exactly like its single-command spelling.
    if (tool in ("shell", "shell.exec") and _policy_patterns_compile(spec.get("auto_approve"))
            and readonly_action(tool, subject)):
        if _suspend(hist, tool, subject, autonomous):
            return "required", _TAINT_REASON
        return "auto", "read-only shell command (purity gate)"
    hit = match_patterns(spec["auto_approve"], subject, on_broken="ignore", field="auto_approve")
    if hit:
        if _suspend(hist, tool, subject, autonomous):
            return "required", _TAINT_REASON
        return "auto", "matches auto-approve pattern %r" % hit
    return "required", "mutating action requires approval"


def resolve_path(path, roots=None, base=None, session=None):
    """Resolve `path` against a base dir (default: the repo) + check allowed roots.

    JAG-191: when a session workspace is open, a RELATIVE path resolves against
    it — not the harness repo — so `fs.write {"path": "foo.txt"}` lands in the
    folder the user actually opened (mirrors the shell tool, which already uses
    the workspace as cwd).

    The WORKSPACE ITSELF is an allowed root (2026-12-07): a checkout can live in
    any folder, and the project a session opens is wherever the operator put it —
    on a machine with no `~/Repositories` the shipped roots covered nothing, so
    fs.read/fs.write/fs.edit/glob refused the user's own workspace. The shell
    tool already runs with that folder as its cwd, so this only makes the fs
    doors as capable as the shell; the configured roots still cover everything
    else and the `deny` patterns (`.env`, the data stores) still apply.

    `session` (2026-12-31): the session whose per-session `full` trust lifts the
    allow-list exactly like a global `approvals.mode=full` (see `approvals_full`).
    """
    if roots is None:
        roots = ["."]
    # JAG-207 (43e00a5b6626): a null byte makes os.path.realpath raise ValueError
    # ("embedded null byte"); reject it gracefully instead of crashing a tool.
    if "\x00" in str(path):
        return None, "path contains a null byte"
    explicit_base = os.path.realpath(base) if base else None
    # 2026-12-31 (tool-efficiency): with NO explicit base and a RELATIVE path, the
    # session's ACTIVE worktree (the tree it created) is the base, exactly like an
    # explicit `workspace` would be — the tree becomes an allowed root too. An
    # ABSOLUTE path is untouched (base_dir is unused) and an explicit `base` wins,
    # so the allow-list and the hard deny behave as before; no worktree = no change.
    if explicit_base is None and not os.path.isabs(path):
        _wt = _session_worktree(session)
        if _wt:
            explicit_base = os.path.realpath(_wt)
    base_dir = explicit_base or REPO
    p = path if os.path.isabs(path) else os.path.join(base_dir, path)
    p = os.path.realpath(p)
    # JAG-516: `approvals.mode=full` (or a session whose trust is `full`) is the
    # explicit opt-out; with it the fs tools see the WHOLE filesystem
    # (shell.exec already could), so the allow-list below is the boundary for
    # every OTHER mode.
    if approvals_full(session):
        return p, None
    allowed = [explicit_base] if explicit_base else []
    for r in roots:
        r = os.path.expanduser(str(r))
        allowed.append(os.path.realpath(r if os.path.isabs(r) else os.path.join(REPO, r)))
    for root in allowed:
        if p == root or p.startswith(root + os.sep):
            return p, None
    return None, "path %r outside allowed roots %s" % (path, roots)
