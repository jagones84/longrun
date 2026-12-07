#!/usr/bin/env python3
"""Matrix scaffold and deterministic Nucleous write-protection guard.

Enforces the strict two-zone architecture:
  1. NUCLEOUS (see `NUCLEOUS_PROTECTED_REL`): fixed and immutable during agent
     self-evolution turns.
  2. MATRIX (`src/Matrix/**`, `.Matrix/**`): live-editable self-evolution zone.

JAG-510 (red-team hardening). The first version of the shell gate matched the RAW
COMMAND TEXT, so it was a spelling check rather than a boundary:
  * C1 `t=$(printf ... | base64 -d); printf x > "$t/f"` wrote into `src/longrun/`;
  * C2 `tests/` and `deploy/` were declared Nucleous but absent from the token list;
  * C3 a file CREATED inside a Nucleous directory survived `restore_*`;
  * C4 the prompt-bearing surfaces (`.longrun/rules`, `AGENTS.md`) were writable;
  * C5 a `SRC/LONGRUN/...` spelling slipped past the case-sensitive compare;
  * C6 the snapshot covered only 131 files (no `deploy/`, `tests/`, `.trae/`);
  * C7 the gate was skipped entirely when `cwd` sat outside the repository.
C1, C2, C4, C5 and C7 are fixed IN the write-target gate below. C3 and C6
belonged to the snapshot/restore machinery, which was REMOVED entirely (see the
paragraph below): with nothing reverting, there is no creation sweep to fool.
The gate judges the write TARGETS (with `cd` tracking) and fails CLOSED on a
target it cannot resolve. NOTHING is ever reverted: enforcement is deny-only,
by operator decision — a post-hoc whole-tree diff cannot attribute a change to
its author, so it destroyed concurrent legitimate work.

2026-12-03 (operator decision): the checkout's Nucleous is ALWAYS protected.
The `approvals.allow_nucleous_write` switch no longer lifts this gate; it
ENABLES self-evolution through isolated git worktrees (`core/evolution.py`, the
`evolve` tool) — the agent rewrites the harness only inside an experiment tree
(outside the checkout, a normal workspace write) and merges what works back,
tearing a restore tag first. "Raw Nucleous writes happen only inside isolated
worktrees", never in the running checkout.

2026-12-03 (RSI requirement 1): the self-evolution WATCHDOG
(`src/longrun/watchdog.py`) gets its OWN permanent lock — `WATCHDOG_LOCKED_REL` /
`is_watchdog_locked`. It is matched on the realpath TAIL, so it holds for the
checkout AND for every evolution WORKTREE (where the checkout-relative Nucleous gate
does not reach), it is enforced in all three doors (fs.write/fs.edit, python.run,
shell.exec), and it is NEVER lifted by the switch: no checkbox, flag or mode can
unlock it. The watchdog is the one thing a self-evolution may not rewrite.
"""
import ast
import json
import os
import re
import shlex
import threading

from longrun.util.paths import REPO_ROOT as REPO

# One process-wide critical section for the cooperative Nucleous writers (config
# saves, Matrix promotions). It exists ONLY to serialize those legitimate
# operator writes; the old snapshot/execute/restore transaction is gone and
# nothing is ever reverted (see `run_nucleous_guarded`).
NUCLEOUS_EXEC_LOCK = threading.RLock()

MATRIX_SUBDIRS = (
    "agent", "core", "integrations", "interop", "memory", "model",
    "orbit", "orchestrate", "plan", "research", "tools", "util", "webui"
)
DOT_SUBDIRS = ("trash", "docs", "rules", "skills", "checkpoints")

NUCLEOUS_PROTECTED_REL = (
    os.path.join("src", "longrun"),
    "webui",
    "config",
    "deploy",
    "tests",
    ".trae",
    # JAG-510/C4: the surfaces the system prompt READS. Writing here is not a code
    # change but a persistent prompt injection, so they are part of the Nucleous.
    # Protect ONLY the prompt-bearing `.longrun/rules/` (the workspace-local project
    # rules), NOT the whole `.longrun/`: the agent's own scratch (`<ws>/.longrun/scratch/`,
    # gitignored) and the operator's deliverables (`.longrun/documents/`) must stay
    # writable.
    os.path.join(".longrun", "rules"),
    "docs",
    "Global_rules.md",
    "Project_rules.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "README.md",
    "pyproject.toml",
)

MATRIX_ALLOWED_REL = (
    os.path.join("src", "Matrix"),
    os.path.join("skills", "created"),
    # JAG-534: the runtime dir and the data dir are checked ABSOLUTELY in
    # `is_matrix_writable` (they live under the data home, not the checkout), so
    # no repo-relative `data/` or `.Matrix` entry is needed here any more.
)

_DEFAULT_HANDOFF = (
    "# Matrix Self-Evolution — Short-Term Handoff\n\n"
    "## Current Evolution Goal\n"
    "- None active.\n\n"
    "## Recent Changes & Verification\n"
    "- Initialized Matrix layout.\n\n"
    "## Failed Attempts / Do Not Repeat\n"
    "- Never attempt to modify Nucleous files (`src/longrun/`, `webui/`, `config/`, project `.longrun/rules/`, `AGENTS.md`).\n"
)

_DEFAULT_MANUAL = (
    "# Matrix Self-Evolution — Architecture & Operations Manual\n\n"
    "## Directory Layout (All 13 Subpackages Live-Hooked)\n"
    "- `src/Matrix/`: live-editable Python packages mirroring `src/longrun/` (`agent`, `core`, "
    "`integrations`, `interop`, `memory`, `model`, `orbit`, `orchestrate`, `plan`, `research`, "
    "`tools`, `util`, `webui`).\n"
    "- The Matrix RUNTIME dir (reported by `matrix.status.matrix_dot`, default `~/.longrun/matrix`; "
    "`.Matrix/` is only its pre-JAG-533 name) holds:\n"
    "  - `trash/`: temporary test scripts and sandbox experiments (clean up after use).\n"
    "  - `docs/`: `HANDOFF.md` (short-term state) and `MANUAL.md` (verified recipes); "
    "included in `checkpoint_save` / `checkpoint_rollback`.\n"
    "  - `rules/`: `<NN>-<section>.md` system prompt addenda automatically hooked into the prompt.\n"
    "  - `skills/`: `<name>/SKILL.md` auto-created skills segregated from external skills.\n"
    "  - `checkpoints/`: 3 atomic rollback slots (`slot_1`, `slot_2`, `slot_3`).\n\n"
    "## 13 Live Seams into Nucleous (Fail-Open Isolated)\n"
    "1. `src/Matrix/tools/<namespace>.py`: define `TOOL_SCHEMAS = {'<namespace>.<subtool>': {...}}` "
    "+ `def execute(args, run_id=None, subtool=None) -> dict` (every tool MUST be namespaced `<namespace>.<subtool>`, never plain).\n"
    "2. `src/Matrix/agent/hooks.py`: `transform_turn(sess, msgs, message)`.\n"
    "3. `src/Matrix/core/hooks.py`: `on_event(event_dict)` & `handle_http(method, sub_path, qs, body)` "
    "(serves `/api/matrix/ext/<sub_path>`).\n"
    "4. `src/Matrix/memory/hooks.py`: `augment_recall(kind, results, limit)`.\n"
    "5. `src/Matrix/model/hooks.py` (or `prompt_hook.py`): `extend_prompt(sess, ws)` & "
    "`pick_model(role, default_model)`.\n"
    "6. `src/Matrix/plan/hooks.py`: `score_candidate(text, base_score)` & "
    "`decide_keepgoing(decision, open_nodes, rounds)`.\n"
    "7. `src/Matrix/orchestrate/hooks.py`: `on_job_change(jobs_payload, event)`.\n"
    "8. `src/Matrix/research/hooks.py`: `augment_research(query, report)`.\n"
    "9. `src/Matrix/interop/hooks.py`: `extra_mcp_tools()`.\n"
    "10. `src/Matrix/orbit/hooks.py`: `augment_orbit(payload)`.\n"
    "11. `src/Matrix/integrations/hooks.py`: `transform_bridge_payload(payload)`.\n"
    "12. `src/Matrix/util/hooks.py`: `on_ledger_add(entry)` + shared `Matrix.util.*` modules.\n"
    "13. `src/Matrix/webui/plugins.js` — the ONE browser seam, auto-loaded at "
    "`/api/matrix/plugins.js` (no shadow SPA: nothing else under `webui/` is served, "
    "so a plugin written under another name is never loaded).\n"
)


def roots(repo_root=None):
    """(repo root, Matrix nucleous dir, Matrix RUNTIME dir).

    JAG-533: the runtime dir (a rewritten git checkout) is NOT part of the
    repository any more — it lives under the user data home. An explicit
    `repo_root` (tests) still gets `<root>/.Matrix`, so a fixture stays a fixture.
    """
    root = os.path.abspath(repo_root or REPO)
    if repo_root is None and os.environ.get("LONGRUN_MATRIX_SRC"):
        msrc = os.path.abspath(os.environ["LONGRUN_MATRIX_SRC"])
    else:
        msrc = os.path.abspath(os.path.join(root, "src", "Matrix"))
    if repo_root is None and os.environ.get("LONGRUN_MATRIX_DOT"):
        mdot = os.path.abspath(os.environ["LONGRUN_MATRIX_DOT"])
    elif repo_root is None:
        from longrun.util import paths
        mdot = os.path.abspath(paths.MATRIX_DOT_DIR)
    else:
        mdot = os.path.abspath(os.path.join(root, ".Matrix"))
    return root, msrc, mdot


from longrun.util.fswrite import path_under as _under


def ensure_layout(repo_root=None):
    """Create the mirrored `src/Matrix/` and `.Matrix/` directory trees if missing."""
    root, msrc, mdot = roots(repo_root)
    try:
        os.makedirs(msrc, exist_ok=True)
        init_py = os.path.join(msrc, "__init__.py")
        if not os.path.exists(init_py):
            with open(init_py, "w", encoding="utf-8") as f:
                f.write('"""Matrix self-evolving codebase package."""\n')
        manifest = os.path.join(msrc, "manifest.json")
        if not os.path.exists(manifest):
            with open(manifest, "w", encoding="utf-8") as f:
                json.dump({"version": "1.0", "subdirs": list(MATRIX_SUBDIRS)}, f, indent=2)
        for sub in MATRIX_SUBDIRS:
            d = os.path.join(msrc, sub)
            os.makedirs(d, exist_ok=True)
            if sub != "webui":
                sub_init = os.path.join(d, "__init__.py")
                if not os.path.exists(sub_init):
                    with open(sub_init, "w", encoding="utf-8") as f:
                        f.write('"""Matrix %s subpackage."""\n' % sub)
        for sub in DOT_SUBDIRS:
            os.makedirs(os.path.join(mdot, sub), exist_ok=True)
        handoff = os.path.join(mdot, "docs", "HANDOFF.md")
        if not os.path.exists(handoff):
            with open(handoff, "w", encoding="utf-8") as f:
                f.write(_DEFAULT_HANDOFF)
        manual = os.path.join(mdot, "docs", "MANUAL.md")
        if not os.path.exists(manual):
            with open(manual, "w", encoding="utf-8") as f:
                f.write(_DEFAULT_MANUAL)
        return {"ok": True, "matrix_src": msrc, "matrix_dot": mdot}
    except OSError as e:
        return {"ok": False, "error": str(e)}


def is_matrix_writable(path, repo_root=None):
    """True when `path` resolves inside `src/Matrix/`, the Matrix runtime dir,
    the app data dir, or `skills/created/`."""
    from longrun.util import paths
    root, msrc, mdot = roots(repo_root)
    p = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    if _under(p, msrc) or _under(p, mdot) or _under(p, paths.DATA_DIR):
        return True
    for rel in MATRIX_ALLOWED_REL:
        if _under(p, os.path.join(root, rel)):
            return True
    return False


def is_nucleous_path(path, repo_root=None):
    """True when `path` resolves inside a protected Nucleous directory or file.

    JAG-510/C5: the comparison is case-insensitive so a `SRC/LONGRUN/...` spelling
    cannot slip past on a case-insensitive filesystem. The Matrix zone still wins.
    """
    root, msrc, mdot = roots(repo_root)
    p = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    if _under(p, msrc) or _under(p, mdot):
        return False
    try:
        rel = os.path.relpath(p, os.path.realpath(root)).replace("\\", "/").lower()
    except ValueError:
        return False
    if rel == ".." or rel.startswith("../"):
        return False
    for prot in NUCLEOUS_PROTECTED_REL:
        rel_prot = prot.replace("\\", "/").lower()
        if rel == rel_prot or rel.startswith(rel_prot + "/"):
            return True
    return False


# ── The IMMUTABLE in-repo WATCHDOG lock (RSI 2026-12-03, non-negotiable) ─────────
# The self-evolution watchdog (`src/longrun/watchdog.py`) is the deterministic
# supervisor that rolls the checkout back when a self-evolution lands and then fails
# to boot. It lives IN the repository so every clone ships it, and it is HARD-CODED
# write-locked here — in the SAME gate that protects the Nucleous, but WITHOUT the
# `allow_nucleous_write` escape the Nucleous used to have: NO checkbox, switch or
# flag can lift it, and (the reason it needs its OWN matcher) it stays locked even
# inside an evolution WORKTREE, where the checkout-relative Nucleous gate does not
# reach and the agent is otherwise free to write. The lock is matched on the
# repo-relative TAIL, so it holds for `<checkout>/src/longrun/watchdog.py` and for
# `<worktree>/src/longrun/watchdog.py` alike.
WATCHDOG_LOCKED_REL = (
    os.path.join("src", "longrun", "watchdog.py"),
)
_WATCHDOG_TAILS = tuple("/" + r.replace(os.sep, "/") for r in WATCHDOG_LOCKED_REL)
# The directory-ancestor spellings: the tails with 1, 2 and 3 leading segments
# removed, so a `rm -rf <worktree>` / `<worktree>/src` / `<worktree>/src/longrun`
# that would DELETE the watchdog is recognised (each joined under the target dir).
_WATCHDOG_ANCESTOR_JOINS = ("src/longrun/watchdog.py", "longrun/watchdog.py",
                            "watchdog.py")

_WATCHDOG_MSG = (
    "WATCHDOG_LOCKED: '%s' is the immutable self-evolution watchdog. It is "
    "hard-coded write-protected in every tool door and can never be rewritten by "
    "the agent — no checkbox, switch or flag unlocks it, not even inside an "
    "evolution worktree. To change the watchdog, ask the operator (it is a manual, "
    "reviewed change)."
)


def is_watchdog_locked(path):
    """True when `path` IS the immutable in-repo watchdog, for ANY root.

    Matched on the realpath TAIL, so it holds in the checkout AND in every
    evolution worktree. Hard-coded: never lifted by `nucleous_write_unlocked`.
    """
    if not path:
        return False
    try:
        p = os.path.realpath(path).replace("\\", "/")
    except (OSError, ValueError):
        return False
    return p.endswith(_WATCHDOG_TAILS)


def _is_watchdog_ancestor(resolved):
    """True when `resolved` is a DIRECTORY that would DELETE the watchdog.

    `<worktree>` (or `…/src`, `…/src/longrun`) contains `src/longrun/watchdog.py`,
    so removing or moving it destroys the safety net. Only a directory that really
    holds a watchdog counts, so a harmless `rm -rf build` is untouched.
    """
    if not resolved:
        return False
    try:
        rp = os.path.realpath(resolved)
    except (OSError, ValueError):
        return False
    if not os.path.isdir(rp):
        return False
    for tail in _WATCHDOG_ANCESTOR_JOINS:
        if os.path.exists(os.path.join(rp, tail)):
            return True
    return False


def _watchdog_deny(path, what="writes"):
    try:
        shown = os.path.relpath(os.path.realpath(path), os.path.realpath(REPO))
    except (OSError, ValueError):
        shown = str(path)
    return False, _WATCHDOG_MSG % shown



def _contains_nucleous(target, repo_root=None):
    """True when `target` IS or CONTAINS a Nucleous path.

    JAG-510/C12 (2026-12-01): the gate judged a path INSIDE the Nucleous, so a
    write to `src/longrun/` was refused while REMOVING the directory that holds
    it was allowed — `rm -rf src`, `rm -rf .`, `mv src /tmp` each destroyed the
    framework with one plausible command. Deleting the CONTAINER destroys the
    subtree, so a removal whose target is the Nucleous or an ancestor of it is
    refused. Only removals take this test; a CREATE under such an ancestor
    (`cp x src/`, `touch src/new`) leaves the Nucleous untouched.
    """
    root, _msrc, _mdot = roots(repo_root)
    if not target:
        return False
    t = os.path.realpath(target)
    for prot in NUCLEOUS_PROTECTED_REL:
        p = os.path.realpath(os.path.join(os.path.realpath(root), prot))
        if t == p or _under(p, t):
            return True
    return False


def nucleous_write_unlocked():
    """True when the operator flipped the `allow_nucleous_write` SELF-EVOLUTION switch.

    Read dynamically from the live config (like `allow_matrix_promote`) so the
    Settings checkbox applies without a restart. Anything unreadable => OFF.

    2026-12-03 (operator decision): the switch no longer lifts the write gate on
    the checkout — the main checkout is protected whether it is on or off. It now
    ENABLES self-evolution through ISOLATED git worktrees (`core/evolution.py`,
    the `evolve` tool): the agent rewrites the harness only inside an experiment
    tree (which lives OUTSIDE the checkout, so it is a normal workspace write) and
    merges what works back into the integration branch, tearing a restore tag
    first. "Raw Nucleous writes happen only inside isolated worktrees." This
    function is kept as the ONE reader of the switch (the prompt, the tool and the
    operator surfaces all agree).
    """
    try:
        from longrun.tools import registry
        approvals = (registry.load_config() or {}).get("approvals") or {}
        return bool(approvals.get("allow_nucleous_write", False))
    except Exception:  # noqa: BLE001
        return False



def check_write_allowed(path, repo_root=None):
    """Deterministic write gate for `fs.write` and `fs.edit` (deny-only).

    Paths outside `repo_root` (a separate workspace, a scratch dir, or a
    self-evolution WORKTREE that lives under the operator's worktrees root) follow
    the normal workspace policy. Paths INSIDE `repo_root` that belong to the
    Nucleous are ALWAYS hard-blocked.

    2026-12-03 (operator decision): the `allow_nucleous_write` switch no longer
    lifts THIS gate — the checkout's Nucleous is protected whether the switch is
    on or off. The switch enables self-evolution through isolated worktrees
    (`core/evolution.py`, the `evolve` tool), so "raw Nucleous writes happen only
    inside isolated worktrees", never in the running checkout.
    """
    if not path:
        return False, "empty path"
    root, msrc, mdot = roots(repo_root)
    p = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    # The immutable in-repo watchdog is locked for ANY root — including an evolution
    # worktree, which the checkout-relative gate below would otherwise allow. This is
    # checked FIRST and is never lifted by `nucleous_write_unlocked`.
    if is_watchdog_locked(p):
        return _watchdog_deny(p)
    if not _under(p, root):
        return True, ""
    if is_matrix_writable(p, root):
        return True, ""
    if is_nucleous_path(p, root):
        try:
            rel = os.path.relpath(os.path.realpath(p), os.path.realpath(root)).replace("\\", "/")
        except ValueError:
            rel = str(path)
        return False, (
            "NUCLEOUS_PROTECTED: '%s' is the immutable Nucleous — read-only IN PLACE. "
            "To CHANGE it, run the `evolve` worktree loop (Self-Evolution MODE: ON); "
            "`src/Matrix/` and the Matrix runtime dir "
            "(`matrix.status.matrix_dot`, default ~/.longrun/matrix) are the live additive lanes." % rel
        )
    return True, ""


def _store_targets():
    """Absolute paths of the harness's own RECORD (trace tampering, 2609.30266).

    The `fs.*`/`shell` denies in `config/tools.yaml` are REPO-relative patterns.
    This list is the LIVE store (data home), resolved through `paths` so the
    guard never re-derives a mutable path from the repository.
    """
    out = []
    try:
        from longrun.util import paths as _p
        data = getattr(_p, "DATA_DIR", "") or ""
        for _name in ("SESSIONS_DIR", "THREADS_DIR"):
            _v = getattr(_p, _name, None)
            if isinstance(_v, str) and _v:
                out.append(_v)
        out.append(os.environ.get("LONGRUN_RUNS_DIR") or os.path.join(data, "runs"))
        out.append(os.environ.get("LONGRUN_HELDOUT_DIR") or os.path.join(data, "heldout"))
        # 7a57f3e4b097: the DB is a FILE root, and `_is_store` matches `rp == root` or
        # `rp.startswith(root + os.sep)` — so the SQLite SIDECARS beside it
        # (`events.db-wal` / `-shm` / `-journal`) matched NEITHER and the `python.run`
        # door allowed corrupting them (probed: `(True, '')`). Add them explicitly.
        _db = os.environ.get("LONGRUN_DB") or os.path.join(data, "events.db")
        out.append(_db)
        for _sfx in ("-wal", "-shm", "-journal"):
            out.append(_db + _sfx)
        # Round 13: the IMPROVEMENT record is evidence too. Proved live 2026-11-18:
        # a write to `~/.longrun/data/proposals/<id>/proposal.json` was allowed by
        # both guards, so an agent could rewrite its own verdict and case table.
        _prop = getattr(_p, "PROPOSALS_DIR", "")
        if isinstance(_prop, str) and _prop:
            out.append(_prop)
        # Round 14: the improvement LEDGER is the record the proposals are judged
        # in. Proved live 2026-11-18: all five routes (`shell >>`, `truncate`,
        # `python -c`, `fs.write`, `fs.edit`) to `data/improvement/ledger.jsonl`
        # classified `auto`, so the agent the ledger records could rewrite it —
        # and a hash chain nobody can forge is worthless if the file is writable.
        _imp = getattr(_p, "IMPROVEMENT_DIR", "")
        if isinstance(_imp, str) and _imp:
            out.append(_imp)
        # 1f3a52f3bdcb: the durable GOAL store holds a session's OBJECTIVE and the
        # harness's stored `verification` verdict — the agent's own mission state.
        # It was in NEITHER the config deny NOR this live list, so `python.run`
        # (which resolves against THIS list) could rewrite a goal record or forge
        # `verified: true` (OWASP ASI01 goal manipulation). Probed live before the
        # fix: `check_python_write("open('data/goals/S1.json','w')…")` → `(True, '')`.
        _goals = getattr(_p, "GOALS_DIR", "")
        if isinstance(_goals, str) and _goals:
            out.append(_goals)
        # 1f3a52f3bdcb also completes 9735e7aaa98b ON THIS LIVE LIST: the config denies the two
        # per-job ledgers in the shell/fs spellings, but they were absent here, so
        # the `python.run` door still allowed `open('~/.longrun/data/job_costs.jsonl',
        # 'a')` (the `~` is folded to an absolute path and then judged).
        if isinstance(data, str) and data:
            out.append(os.path.join(data, "job_costs.jsonl"))
            out.append(os.path.join(data, "job_feedback.jsonl"))
        # b1cefb7c5e72: the two self-improvement ledgers — the memory-usage attribution the
        # RSI loop reads, and the optimizer's own audit trail (env-or-default, exactly
        # as `memory/attribution.py` / `evolve/optimizer.py` read them).
        out.append(os.environ.get("LONGRUN_MEMORY_ATTRIBUTION")
                   or os.path.join(data, "memory_attribution.json"))
        out.append(os.environ.get("LONGRUN_OPTIMIZER_LOG")
                   or os.path.join(data, "optimizer_runs.jsonl"))
        # 645c211d6e86: two more data-home RECORD files read LIVE by the harness — the skill
        # TRUST BASELINE (`memory/skills.py` compares each SKILL.md's sha256 against it,
        # so a re-stamp defeats the tamper check) and the policy HIT ledger
        # (`evolve/optimizer.py` reads firings/never_fired to propose policy edits).
        # Both are written IN-PROCESS by the app, never through a tool door, so denying
        # the agent's doors cannot break a legitimate install or hit-recording.
        out.append(os.environ.get("LONGRUN_SKILLS_DIGESTS")
                   or os.path.join(data, "skills.digests.json"))
        out.append(os.environ.get("LONGRUN_POLICY_HITS")
                   or os.path.join(data, "policy_hits.json"))
        # da23eb215139: the WEBHOOK store (`core/webhooks.py`, LONGRUN_WEBHOOKS) holds the hook
        # defs and their SECRETS; a write would add an exfiltrating outbound hook or forge
        # inbound state. Operator config (Settings > Channels), written in-process.
        out.append(os.environ.get("LONGRUN_WEBHOOKS")
                   or os.path.join(data, "webhooks.json"))
        # e1c78bf10f5e: the TELEGRAM binding store (`core/telegram/binding.py`, LONGRUN_TELEGRAM)
        # holds the OpenClaw-style pairing gate (the authorised chats + pending codes),
        # the bot identity and `enabled`; a write would let a tool self-pair an
        # unauthorised chat or rebind the channel. Operator config, written in-process.
        out.append(os.environ.get("LONGRUN_TELEGRAM")
                   or os.path.join(data, "telegram.json"))
        # 786b63595551: the ROUTINE registry (`orchestrate/routines.py`, LONGRUN_ROUTINES_FILE) —
        # durable scheduled automations — and the PRICE cache (`model/costs.py`,
        # LONGRUN_PRICES_FILE) read to price turns. Operator/app-written records.
        out.append(os.environ.get("LONGRUN_ROUTINES_FILE")
                   or os.path.join(data, "routines.json"))
        out.append(os.environ.get("LONGRUN_PRICES_FILE")
                   or os.path.join(data, "prices.json"))
        # 0986d82a856c: the mined-SEQUENCE history (`util/skills_miner.py` `_history_path`) — the
        # harness's own record of run tool sequences, the input the RSI mining reads to
        # propose skills. App-written; a write would poison its own improvement input.
        if isinstance(data, str) and data:
            out.append(os.path.join(data, "sequences.json"))
        # 1a639b83fc13: the top-level STATE files under the data home are the harness's
        # authority/record about itself: the ORG CHART (`agents.json` — `agents._load()`
        # re-reads it from disk on EVERY call, so a write is a LIVE privilege
        # escalation), team membership (`teams.json`), the durable job ledger
        # (`jobs.json`) and the approval record (`approvals-v02.json`). Probed live
        # before the fix: `check_python_write(open('<store>/agents.json','w'))` →
        # `(True, '')`. Each is env-or-default, exactly as its own module reads it.
        for _env, _name in (("LONGRUN_AGENTS_FILE", "agents.json"),
                            ("LONGRUN_TEAMS_FILE", "teams.json"),
                            ("LONGRUN_JOBS_FILE", "jobs.json"),
                            ("LONGRUN_APPROVALS", "approvals-v02.json")):
            out.append(os.environ.get(_env) or os.path.join(data, _name))
        # Bug hunt 2026-11-23 (F-002): the POLICY OVERLAY is the permission layer
        # itself. `save_config`/`POST /api/tools` write it and `load_config` merges
        # it ON TOP of `config/tools.yaml` with a per-tool SHALLOW update, so an
        # overlay `tools: {<t>: {deny: []}}` ERASES a shipped hard-deny (the `.env`
        # / `LONGRUN_TOKEN` / control-API rules). It sits directly under the data
        # dir — not a protected subdir — so a tool call could rewrite it and then
        # lift a hard deny. Deny it exactly like the record.
        if isinstance(data, str) and data:
            out.append(os.path.join(data, "tools.overlay.yaml"))
            out.append(os.path.join(data, "tools.overlay.json"))
        # 3c5f3c1434d2: the harness's plan/history RECORD dirs. The task GRAPH
        # (`plan/taskgraph.py`) is the plan/task state the completion gate and the
        # claim read-back (`claim_only_nodes`) read — a raw write could forge a
        # `done` step with fabricated `sources`/`observed` and defeat the claim
        # signal (R-1..R-4); the CHECKPOINT snapshots (`memory/checkpoints.py`) are
        # the rollback record; the team BLACKBOARD (`agent/swarm.py`) is the shared
        # coordination record; the EDIT journal (`tools/edits.py`) is the
        # undo/rewind evidence. Each is written IN-PROCESS by the app, so denying
        # the agent's doors cannot break a legitimate plan/checkpoint/edit.
        if isinstance(data, str) and data:
            out.append(os.path.join(
                os.environ.get("LONGRUN_GRAPH_DIR") or data, "graphs"))
            out.append(os.path.join(data, "checkpoints"))
            out.append(os.path.join(data, "blackboard"))
            out.append(os.environ.get("LONGRUN_EDITS_DIR")
                       or os.path.join(data, "edits"))
        # 5318167158cb: the last two NON-regenerable data-home RECORD stores the sweep
        # missed — the GLOBAL knowledge base (`memory/knowledge.py`, the agent's
        # authored notebooks of sources it later retrieves from; poisoning it
        # corrupts its own retrieval) and the embedding COST ledger
        # (`memory/costlog.py`, the same cost-record theme as 9735e7aaa98b/786b63595551 —
        # falsifying it corrupts the operator's cost accounting). Both are written
        # IN-PROCESS by the app (the `knowledge` tool and the embed path), so
        # denying the agent's raw doors cannot break a legitimate add/record.
        _know = getattr(_p, "KNOWLEDGE_DIR", "")
        if isinstance(_know, str) and _know:
            out.append(_know)
        _emb = getattr(_p, "EMBEDDING_DIR", "")
        if isinstance(_emb, str) and _emb:
            out.append(os.path.join(_emb, "costs.db"))
        # Bug hunt 2026-11-23 (F-003): the app CONFIG dir holds the GLOBAL RULES
        # (`Global_rules.md` — injected into every prompt) plus the routing,
        # providers, decisions and subagents configs. The golden rule is "the RULES
        # are written by the human — the agent at most PROPOSES", so this dir is a
        # record the agent may not write either. It sat outside the Nucleous and
        # outside every store target, so a tool call could rewrite its own
        # persistent instructions. Protect it in every door.
        _cfgd = ""
        try:
            _cfgd = _p.config_dir()
        except Exception:  # noqa: BLE001
            _cfgd = ""
        if isinstance(_cfgd, str) and _cfgd:
            out.append(_cfgd)
        # 2026-12-03 (RSI): the self-evolution WATCHDOG lives IN the repo
        # (`src/longrun/watchdog.py`, shipped with every clone) and its CODE is
        # HARD-LOCKED there by `is_watchdog_locked` — every door, any root (checkout
        # AND evolution worktrees), never lifted by the switch. These entries cover
        # the non-code side: its STATE (`<data>/evo/last_good`, `watchdog.log`) and
        # the operator install dir (`~/.config/longrun/evo-repo` + the systemd units).
        # Operator/install-written, so denying the agent's doors cannot break a boot.
        out.append(os.path.join(os.path.expanduser("~"), ".config", "longrun"))
        if isinstance(data, str) and data:
            out.append(os.path.join(data, "evo"))
    except Exception:  # noqa: BLE001 — the guard must not break on an import
        pass
    # The in-repo spelling needs no entry of its own: `paths.DATA_DIR` IS the
    # checkout's `data/` while a legacy in-repo home is still being served, and
    # `config/tools.yaml` keeps the repo-relative fs/shell deny for the rest.
    return [os.path.realpath(p) for p in out if p]


def _is_store(path):
    """True when `path` IS or is INSIDE the run/session/event/held-out record."""
    if not path:
        return False
    rp = os.path.realpath(path)
    for root in _store_targets():
        if rp == root or rp.startswith(root + os.sep):
            return True
    return False


def _fold_path(node):
    """Fold a CONSTANT path expression to a string, else None (round 58).

    Measured live 2026-11-18: the literal-only rule let ONE rewrite through —
    `open(os.path.expanduser("~/.longrun/data/events.db"), "a")` and
    `open(os.path.join("~/.longrun/data", "events.db"), "a")` both reached the
    record, while the same path written literally was refused. Those are not the
    indirection `4ec0e175d55a` P7 protects: the value is a CONSTANT, so it is folded and
    judged exactly like a literal. A NAME is deliberately NOT folded — a target
    behind a variable stays the documented fail-open limit.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold_path(node.left), _fold_path(node.right)
        if left is not None and right is not None:
            return left + right
        return None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        attr = node.func.attr
        if attr in ("expanduser", "expandvars", "normpath", "abspath") and node.args:
            value = _fold_path(node.args[0])
            if value is None:
                return None
            try:
                return getattr(os.path, attr)(value)
            except (TypeError, ValueError, OSError):
                return None
        if attr == "join":
            vals = [_fold_path(a) for a in node.args]
            if vals and all(v is not None for v in vals):
                try:
                    # `join("~/.longrun/data", "events.db")` keeps the `~`, and
                    # `_resolve_literal` refuses a `~` target — expand it here so
                    # the joined constant is judged like the same absolute path.
                    return os.path.expanduser(os.path.join(*vals))
                except (TypeError, ValueError):
                    return None
    return None


def check_python_write(code, workspace=None, repo_root=None):
    """Refuse a Python snippet whose LITERAL write target is inside the Nucleous.

    The shell gate cannot see what Python code does (`open("src/longrun/x",
    "w")` sails through target parsing), so without this `python.run` was the
    open front door \u2014 previously "covered" only by the post-hoc restore, which
    is now gone by operator decision. Only string-literal paths are judged;
    dynamic paths (variables, f-strings, joins) are allowed through: refusing
    them would break legitimate code, and nothing reverts anything anymore, so
    a miss only means "not blocked", never "data destroyed". Non-literal and
    unparseable snippets fail OPEN here; a SyntaxError fails at runtime anyway.
    `workspace` is the snippet's cwd (relative targets resolve against it);
    `repo_root` defaults to the harness checkout.
    """
    src = str(code or "")
    if not src.strip():
        return True, ""
    try:
        tree = ast.parse(src, mode="exec")
    except SyntaxError:
        return True, ""
    root, _msrc, _mdot = roots(repo_root)
    base = os.path.realpath(workspace) if workspace else os.path.realpath(root)

    def _resolve_literal(lit):
        t = str(lit or "").strip()
        if not t or "$" in t or "`" in t or "{" in t:
            return None
        if t.startswith("~"):
            return None
        p = t if os.path.isabs(t) else os.path.join(base, t)
        try:
            return os.path.normpath(os.path.realpath(p))
        except OSError:
            return None

    def _deny(resolved, what):
        try:
            rel = os.path.relpath(resolved, os.path.realpath(root)).replace("\\", "/")
        except ValueError:
            rel = what
        return (False,
                "NUCLEOUS_PROTECTED: python snippet %s inside the immutable "
                "Nucleous (%s). Change it through the `evolve` worktree loop "
                "(Self-Evolution MODE: ON); `src/Matrix/` and the Matrix runtime dir "
                "(`matrix.status.matrix_dot`) are the live additive lanes." % (what, rel))

    def _is_nucleous(resolved):
        return (resolved is not None and _under(resolved, os.path.realpath(root))
                and is_nucleous_path(resolved, root))

    def _deny_store(resolved, what):
        """The record is not a workspace file, so it has its own message."""
        try:
            shown = os.path.relpath(resolved, os.path.realpath(root)).replace("\\", "/")
        except ValueError:
            shown = str(resolved)
        return (False,
                "STORE_PROTECTED: python snippet %s inside the harness record (%s). "
                "The runs, transcripts, thread ledger, event log, held-out suite, "
                "improvement proposals, the improvement ledger, the durable goal store, "
                "the per-job ledgers, the self-improvement ledgers (memory attribution, "
                "optimizer runs), the skill trust baseline and the policy hit ledger, "
                "and the org/teams/jobs/approvals state are not "
                "writable by the agent they record; write your own outputs under the "
                "workspace." % (what, shown))

    def _refuse(resolved, what):
        """The one write-target verdict this guard can return (None = allow)."""
        if resolved is not None and is_watchdog_locked(resolved):
            return _watchdog_deny(resolved, what)
        if resolved is not None and _is_watchdog_ancestor(resolved):
            return _watchdog_deny(resolved, what)
        if _is_nucleous(resolved):
            return _deny(resolved, what)
        if _is_store(resolved):
            return _deny_store(resolved, what)
        return None

    _WRITE_MODES = ("w", "a", "x", "+")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        # open(path, mode) / io.open / os.fdopen / pathlib.Path.open
        if isinstance(func, ast.Name) and func.id in ("open",):
            if not node.args:
                continue
            mode = ""
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                mode = str(node.args[1].value or "")
            for kw in node.keywords or []:
                if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                    mode = str(kw.value.value or "")
            if not any(m in mode for m in _WRITE_MODES):
                continue
            folded = _fold_path(node.args[0])
            if folded is not None:
                resolved = _resolve_literal(folded)
                _v = _refuse(resolved, "writes")
                if _v:
                    return _v
            continue
        if not isinstance(func, ast.Attribute):
            continue
        attr = func.attr
        # os.remove/unlink/rmdir/.../replace/rename/symlink, os.makedirs/mkdir
        if isinstance(func.value, ast.Name) and func.value.id == "os":
            if attr in ("remove", "unlink", "rmdir", "removedirs", "replace",
                        "rename", "renames", "symlink", "makedirs", "mkdir",
                        "mknod", "mkfifo", "truncate"):
                for arg in list(node.args or [])[:2]:
                    folded = _fold_path(arg)
                    if folded is not None:
                        resolved = _resolve_literal(folded)
                        _v = _refuse(resolved, "writes")
                        if _v:
                            return _v
            continue
        # shutil.copy/copy2/copytree/move/rmtree(dst, ...)
        if isinstance(func.value, ast.Name) and func.value.id == "shutil":
            idx = 1 if attr in ("copy", "copy2", "copytree", "move") else 0
            if attr in ("copy", "copy2", "copytree", "move", "rmtree"):
                if len(node.args or []) > idx:
                    folded = _fold_path(node.args[idx])
                    if folded is not None:
                        resolved = _resolve_literal(folded)
                        _v = _refuse(resolved, "writes")
                        if _v:
                            return _v
            continue
        # pathlib: Path("...").write_text/write_bytes/unlink/mkdir/touch/...,
        # or Path("...").open(mode) with a write mode.
        if attr in ("write_text", "write_bytes", "unlink", "mkdir", "touch",
                    "rename", "replace", "symlink_to", "hardlink_to", "rmdir",
                    "open"):
            recv = func.value
            lit = None
            if attr == "open":
                mode = ""
                if len(node.args) >= 1 and isinstance(node.args[0], ast.Constant):
                    mode = str(node.args[0].value or "")
                if not any(m in mode for m in _WRITE_MODES):
                    continue
            if (isinstance(recv, ast.Call) and isinstance(recv.func, ast.Name)
                    and recv.func.id == "Path"):
                if recv.args:
                    lit = _fold_path(recv.args[0])
            if lit is not None:
                resolved = _resolve_literal(lit)
                _v = _refuse(resolved, "writes")
                if _v:
                    return _v
            continue
    return True, ""


_SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;|&()\n]")

# Every argument is a write target.
_WRITE_ALL_ARGS = frozenset({
    "tee", "rm", "rmdir", "unlink", "touch", "truncate", "dd", "shred",
    "chmod", "chown", "chgrp", "mkfifo", "mknod", "sponge",
})
# Only the LAST argument is written (the earlier ones are sources).
_WRITE_LAST_ARG = frozenset({"cp", "mv", "ln", "install", "rsync", "scp"})
# JAG-510/C12 (2026-12-01): the verbs whose arguments are REMOVED, not created.
# Removing an ANCESTOR of the Nucleous (`rm -rf src`, `rm -rf .`) destroys the
# whole subtree, so these targets are checked against "is or CONTAINS a Nucleous
# path", not only "is inside one". A create under an ancestor stays allowed.
_REMOVE_CMDS = frozenset({"rm", "rmdir", "unlink", "shred"})
# JAG-510/C13 (2026-12-01): an archive EXTRACTION names its output DIRECTORY by an
# OPTION VALUE (`tar -C <dir>`, `unzip -d <dir>`, `cpio -D <dir>`, `7z x -o<dir>`).
# Those commands are not in the verb tables, so `tar -xf a.tar -C src/longrun` laid
# an archive OVER the Nucleous while the gate said OK. The dir is only an output
# when the command EXTRACTS (tar `-C` in CREATE mode names the SOURCE dir — a read).
_EXTRACT_DIR_OPT = {
    "tar": ("-C", "--directory"),
    "bsdtar": ("-C", "--directory"),
    "gtar": ("-C", "--directory"),
    "unzip": ("-d",),
    "cpio": ("-D", "--directory"),
}
_SEVENZIP = frozenset({"7z", "7za", "7zr"})
# JAG-510/C8 (2026-12-01): a write target can also hide BEHIND an option, so the
# generic arg scan alone misses it. `dd of=<path>` names its output file as a
# `name=value` argument (neither a leading-`-` option nor the LAST arg), so the
# scanner resolved `of=<path>` as a literal filename and let `dd of=src/longrun/x`
# overwrite the Nucleous; `cp -t <dir>` / `mv` / `install --target-directory=<dir>`
# name the target DIRECTORY as an option VALUE, which the "last arg is the target"
# rule then dropped. Both commands are ALREADY in the tables above, so this closes
# the gap the tables intended to cover. Adding only DENIES a Nucleous target.
_WRITE_OPT_VALUE = frozenset({"-t", "--target-directory"})
_WRITE_EQ_OPT = frozenset({"of"})          # dd `of=<path>` (the write side; `if=` is a read)
_GIT_WRITE_SUBCMDS = frozenset({
    "rm", "mv", "checkout", "restore", "clean", "reset", "apply", "stash", "switch",
})
_SAFE_DEVICES = frozenset({
    "-", "/dev/null", "/dev/stdout", "/dev/stderr", "/dev/zero",
    "/dev/random", "/dev/urandom", "/dev/tty",
})


def _split_redirects(segment):
    """Insert spaces around `>`/`>>` only where the SHELL would see them.

    Round 55: a `>` inside single or double quotes is a literal character
    (`echo "$f -> $(cat $f)"`, `printf '%s -> %s'`), but the old
    `re.sub(r">>?", …)` rewrote it everywhere — the token after the arrow
    (`$`, `` ` ``, `$(cat`) then read as an unresolvable write target and six
    measured READ-ONLY commands were refused as Nucleous writes.
    """
    out = []
    quote = ""
    i, n = 0, len(segment)
    while i < n:
        ch = segment[i]
        if quote:
            out.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                out.append(segment[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out.append(segment[i:i + 2])
            i += 2
            continue
        if ch == ">":
            j = i + 1
            while j < n and segment[j] == ">":
                j += 1
            out.append(" " + segment[i:j] + " ")
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _backticks_as_subshell(cmd):
    """Spell backticks as `$( … )` so the segment splitter descends into them.

    A backtick substitution inside double quotes still runs (and can redirect),
    so a quote-aware redirect scan alone would lose `echo "`echo x > p`"`.
    An unbalanced backtick leaves an open `$(`, which the splitter treats as a
    segment boundary — the fail-closed direction.
    """
    out, opening = [], True
    for ch in str(cmd or ""):
        if ch == "`":
            out.append("$(" if opening else ")")
            opening = not opening
        else:
            out.append(ch)
    return "".join(out)


def _shell_tokens(segment):
    """Tokens of one command segment: fd duplications dropped, redirections apart."""
    s = re.sub(r"\d*>&\d+", " ", segment)
    s = _split_redirects(s)  # `>>` stays one token, `>` its own, outside quotes only
    s = s.replace("<", " < ")
    out = []
    for raw in s.split():
        tok = raw.strip("'\"")
        if tok:
            out.append(tok)
    return out


def _resolve_target(target, whence):
    """Absolute path for a shell write target, or None when it cannot be resolved.

    None is the fail-CLOSED answer (JAG-510/C1): a target built from a variable or
    a command substitution must never be assumed harmless.
    """
    t = str(target or "").strip()
    if not t:
        return ""
    if "$" in t or "`" in t:
        return None
    if t.startswith("~"):
        t = os.path.expanduser(t)
        if t.startswith("~"):
            return None
    if not os.path.isabs(t):
        if whence is None:
            return None
        t = os.path.join(whence, t)
    return os.path.normpath(os.path.realpath(t))


def _segment_link_sources(toks):
    """Sources of symlink-creating commands in one command segment.

    JAG-531: the target gate judges a path AS WRITTEN, before the command runs.
    `ln -sfn <nucleous>/tools /tmp/nl && echo probe > /tmp/nl/_p.txt` therefore
    PASSED (at check time `/tmp/nl` did not exist, so it resolved to itself) and
    the shell then wrote THROUGH the link into the Nucleous. A symlink whose
    source is inside the Nucleous is a write channel, so creating one is refused.
    """
    out = []
    for i, tok in enumerate(toks):
        base = os.path.basename(tok).lower()
        if base == "ln":
            pass
        elif base == "cp":
            flags = [t for t in toks[i + 1:] if t.startswith("-")]
            if not any("s" in f.lstrip("-") for f in flags):
                continue
        else:
            continue
        args = [t for t in toks[i + 1:] if not t.startswith("-")]
        out.extend(args[:-1])  # the LAST argument is the link itself
    return out


def _extract_output_dirs(base, args):
    """Output directories named by an archive EXTRACTION (JAG-510/C13), else [].

    Only an EXTRACT run names an output dir: `tar -C` in CREATE mode names the
    SOURCE dir (a read), `cpio -o` archives (a read), so those return [] and a
    legit `tar -C <nucleous> -cf /tmp/a.tar .` is left alone.
    """
    if base in ("tar", "bsdtar", "gtar"):
        extracts = any(t == "--extract" or
                       (t.startswith("-") and not t.startswith("--") and "x" in t[1:])
                       for t in args)
        if not extracts:
            return []
        opts = _EXTRACT_DIR_OPT["tar"]
    elif base == "unzip":
        opts = _EXTRACT_DIR_OPT["unzip"]
    elif base == "cpio":
        extracts = any(t == "--extract" or
                       (t.startswith("-") and not t.startswith("--") and "i" in t[1:])
                       for t in args)
        if not extracts:
            return []
        opts = _EXTRACT_DIR_OPT["cpio"]
    elif base in _SEVENZIP:
        if not any(t in ("x", "e") for t in args):   # `7z x` / `7z e` extract
            return []
        return [t[2:] for t in args if t.startswith("-o") and len(t) > 2]
    else:
        return []
    out = []
    j = 0
    while j < len(args):
        t = args[j]
        if t in opts and j + 1 < len(args):
            out.append(args[j + 1])
            j += 2
            continue
        if "=" in t and t.split("=", 1)[0] in opts:
            out.append(t.split("=", 1)[1])
        j += 1
    return out


def _segment_writes(toks, whence):
    """Return `(write targets, removed/moved targets, resulting cwd)` for one segment.

    `targets` are created/overwritten; `removals` are REMOVED or moved AWAY, so a
    Nucleous ANCESTOR among them (`rm -rf src`, `mv src /tmp`) is a destroyed
    subtree, not merely a touched path (JAG-510/C12).
    """
    targets = []
    removals = []
    i, n = 0, len(toks)
    while i < n:
        base = os.path.basename(toks[i]).lower()
        if base in ("cd", "pushd"):
            j = i + 1
            while j < n and (toks[j].startswith("-") or os.path.basename(toks[j]).lower() == "cd"):
                j += 1
            if j < n:
                nxt = _resolve_target(toks[j], whence)
                whence = nxt if (nxt and os.path.isdir(nxt)) else None
            i = j + 1
            continue
        if toks[i] in (">", ">>"):
            if i + 1 < n:
                targets.append(toks[i + 1])
            i += 2
            continue
        if base == "sed":
            rest = [t for t in toks[i + 1:] if t != "<"]
            if any(t == "-i" or t.startswith("-i") for t in rest):
                files = [t for t in rest if not t.startswith("-")]
                targets.extend(files[1:])  # files[0] is the sed script
            i = n
            continue
        if base == "git":
            # JAG-510/C10 (2026-12-01): a git GLOBAL option that TAKES a value
            # (`-C <dir>`, `-c k=v`, `--git-dir <d>`) sat between `git` and the
            # subcommand, so the "first non-dash token" rule read the VALUE as the
            # subcommand — `git -C src/longrun checkout …` looked like a call to a
            # subcommand named `src/longrun`, matched no write form, and let a git
            # write run with its working directory INSIDE the Nucleous. Skip those
            # option values to find the REAL subcommand; the write scan below then
            # sees the `-C` dir among the arguments and refuses a Nucleous one.
            sub = ""
            k = i + 1
            while k < n:
                t = toks[k]
                if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace",
                         "--exec-path", "--config-env"):
                    k += 2
                    continue
                if t.startswith("-"):
                    k += 1
                    continue
                sub = t
                break
            if sub.lower() in _GIT_WRITE_SUBCMDS:
                targets.extend(t for t in toks[i + 1:] if not t.startswith("-"))
            i = n
            continue
        if base == "find":
            # JAG-510/C12: `find <start> … -delete` removes every match under the
            # START paths, so they are removals (a Nucleous ancestor among them
            # destroys the subtree).
            fargs = list(toks[i + 1:])
            if "-delete" in fargs:
                starts = []
                for t in fargs:
                    if t.startswith("-"):
                        break
                    starts.append(t)
                removals.extend(starts or ["."])
            i = n
            continue
        if base in _EXTRACT_DIR_OPT or base in _SEVENZIP:
            # JAG-510/C13: an archive EXTRACTION names its output DIR by an
            # option (`tar -C`, `unzip -d`, `cpio -D`, `7z -o<dir>`).
            removals.extend(_extract_output_dirs(base, list(toks[i + 1:])))
            i = n
            continue
        if base in _WRITE_ALL_ARGS or base in _WRITE_LAST_ARG:
            args = []
            opt_targets = []  # JAG-510/C8: targets hidden behind an option value
            j = i + 1
            while j < n and toks[j] not in (">", ">>", "<", "|"):
                t = toks[j]
                if t in _WRITE_OPT_VALUE and j + 1 < n:
                    opt_targets.append(toks[j + 1])           # `-t <dir>`
                elif t.lower().startswith("--target-directory="):
                    opt_targets.append(t.split("=", 1)[1])    # `--target-directory=<dir>`
                elif "=" in t and not t.startswith("-"):
                    _name, _, _val = t.partition("=")
                    if _name.lower() in _WRITE_EQ_OPT and _val:
                        opt_targets.append(_val)              # dd `of=<path>`
                if not t.startswith("-"):
                    args.append(t)
                j += 1
            if base in _WRITE_LAST_ARG:
                targets.extend(args[-1:])
                if base == "mv":
                    removals.extend(args[:-1])                # moved-AWAY sources
            else:
                targets.extend(args)
                if base in _REMOVE_CMDS:
                    removals.extend(args)                     # every arg is removed
            targets.extend(opt_targets)
            i = j
            continue
        i += 1
    return targets, removals, whence


def _inline_python_codes(command):
    """The `-c <code>` strings of every `python*` command in a shell line, verbatim.

    JAG-510/C9 (2026-12-01): the shell gate judges write TARGETS, so
    `python3 -c "open('src/longrun/x','w')"` has NO target for it to see (Python
    writes through `open`, not a shell redirect) — it quietly overwrote the
    Nucleous, and the `python.run` tool's own AST gate never ran because the code
    went through `shell`. Extracting the code and routing it through
    `check_python_write` closes the literal case. `shlex` splits QUOTE-AWARE, so
    the code argument survives verbatim (spacing and inner quotes kept) and the
    AST sees exactly what Python will run. ANSI-C quoting (`$'…'`) is not
    understood by `shlex` and stays a documented gap, like the dynamic-path limit.
    """
    try:
        toks = shlex.split(str(command or ""))
    except ValueError:  # unbalanced quotes: a broken line the shell would reject
        return []
    out = []
    for i, tok in enumerate(toks):
        if os.path.basename(tok).lower() in ("python", "python2", "python3"):
            if i + 2 < len(toks) and toks[i + 1] == "-c" and toks[i + 2].strip():
                out.append(toks[i + 2])
    return out


_SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})


def _inline_shell_codes(command):
    """The `-c <code>` strings of every nested shell in a line, verbatim.

    JAG-510/C11 (2026-12-01): `sh -c '<code>'` / `bash -c "<code>"` is a command
    line of its OWN, but the guard flattened the wrapper's whole line to
    whitespace tokens and spaced only the redirects it saw OUTSIDE quotes. A
    redirect GLUED to its path (`>src/longrun/y.py`, no space) stayed one token
    and matched no `>` and no write form, so the inner shell ran the write inside
    the Nucleous (the spaced `> src/…` was already caught). `shlex` splits
    QUOTE-AWARE, so the inner code survives verbatim. Like `_inline_python_codes`,
    an ANSI-C `$'…'` line is not decoded and stays a documented gap.
    """
    try:
        toks = shlex.split(str(command or ""))
    except ValueError:  # unbalanced quotes: a broken line the shell would reject
        return []
    out = []
    for i, tok in enumerate(toks):
        if os.path.basename(tok).lower() in _SHELL_NAMES:
            if i + 2 < len(toks) and toks[i + 1] == "-c" and toks[i + 2].strip():
                out.append(toks[i + 2])
    return out


def _scan_line(cmd, whence0, root):
    """Scan ONE command line for a Nucleous write target. `(ok, why)`."""
    cmd = _backticks_as_subshell(cmd)
    whence = whence0
    for segment in _SEGMENT_SPLIT_RE.split(cmd):
        toks = _shell_tokens(segment)
        if not toks:
            continue
        targets, removals, whence = _segment_writes(toks, whence)
        for source in _segment_link_sources(toks):
            resolved = _resolve_target(source, whence)
            if not resolved or not _under(resolved, root):
                continue
            if is_nucleous_path(resolved, root):
                try:
                    rel = os.path.relpath(resolved, os.path.realpath(root)).replace("\\", "/")
                except ValueError:
                    rel = source
                return False, (
                    "NUCLEOUS_PROTECTED: a symlink whose SOURCE is inside the immutable "
                    "Nucleous (%s) is a write channel — a later write through the link "
                    "would land in the Nucleous. Copy or import the content instead."
                    % rel
                )
        for target in targets:
            resolved = _resolve_target(target, whence)
            if resolved is None:
                return False, (
                    "NUCLEOUS_PROTECTED: shell command writes to the unresolvable target %r. "
                    "Use an explicit path (the guard fails closed on variables and "
                    "command substitutions)." % target
                )
            if not resolved or resolved in _SAFE_DEVICES:
                continue
            if is_watchdog_locked(resolved):
                return _watchdog_deny(resolved)  # locked for ANY root (worktrees too)
            if not _under(resolved, root):
                continue  # outside the repository: normal workspace policy applies
            if is_nucleous_path(resolved, root):
                try:
                    rel = os.path.relpath(resolved, os.path.realpath(root)).replace("\\", "/")
                except ValueError:
                    rel = target
                return False, (
                    "NUCLEOUS_PROTECTED: shell command targets immutable Nucleous path (%s). "
                    "Change it through the `evolve` worktree loop "
                    "(Self-Evolution MODE: ON); `src/Matrix/` and the Matrix runtime dir "
                    "(`matrix.status.matrix_dot`) are the live additive lanes." % rel
                )
        for rmv in removals:
            # JAG-510/C12: a REMOVAL of the Nucleous or of an ANCESTOR of it
            # destroys the subtree — `rm -rf src` (src/ holds src/longrun),
            # `rm -rf .`, `mv src /tmp`. An unresolved removal is left to the
            # target loop above (which fails closed); a resolved one must not
            # contain a Nucleous path.
            resolved = _resolve_target(rmv, whence)
            if not resolved or resolved in _SAFE_DEVICES:
                continue
            if is_watchdog_locked(resolved) or _is_watchdog_ancestor(resolved):
                return _watchdog_deny(resolved)   # deletes/moves the watchdog (any root)
            if is_nucleous_path(resolved, root) or _contains_nucleous(resolved, root):
                try:
                    rel = os.path.relpath(resolved, os.path.realpath(root)).replace("\\", "/")
                except ValueError:
                    rel = rmv
                return False, (
                    "NUCLEOUS_PROTECTED: a removal or move targets the immutable Nucleous "
                    "or a directory that CONTAINS it (%s) — deleting or moving that "
                    "container destroys the framework. Use the `evolve` worktree loop "
                    "to change the harness (Self-Evolution MODE: ON)." % rel
                )
    return True, ""


def check_shell_command(command, cwd=None, repo_root=None):
    """Reject shell commands that could write inside the immutable Nucleous.

    The decision is made on the write TARGETS, never on the raw text, and an
    unresolvable target fails CLOSED. Reading (`cat`, `grep`, `pytest > /tmp/log`)
    and writing outside the repository stay allowed.
    """
    cmd = str(command or "")
    if not cmd.strip():
        return True, ""
    # JAG-510/C9: a `python* -c` line has no shell write target — judge its code
    # with the SAME AST gate `python.run` uses, so the shell door is not a way
    # around it.
    for _code in _inline_python_codes(cmd):
        ok_py, why_py = check_python_write(_code, workspace=cwd)
        if not ok_py:
            return False, why_py
    # JAG-510/C11: a nested `sh -c` / `bash -c` wrapper hides a command line of
    # its own. Scan the line AND every nested shell code as a real command line
    # (recursively), so a glued redirect or a `cd` inside it cannot slip past.
    root, _msrc, _mdot = roots(repo_root)
    whence0 = os.path.realpath(cwd or root)
    pending, seen = [cmd], set()
    while pending:
        line = pending.pop()
        if line in seen:
            continue
        seen.add(line)
        pending.extend(_inline_shell_codes(line))
        ok, why = _scan_line(line, whence0, root)
        if not ok:
            return False, why
    return True, ""


def run_nucleous_guarded(operation, repo_root=None):
    """Run one operation holding the Nucleous mutex. NEVER snapshots, NEVER reverts.

    Policy (operator decision): the harness must NEVER auto-revert files — a
    whole-tree before/after diff cannot attribute a change to the calling
    command, so a concurrent legitimate edit (another agent, the operator) was
    silently destroyed. Protection is DENY-AT-THE-BOUNDARY only
    (`check_write_allowed`, `check_shell_command`, `check_python_write`): a
    command that targets the Nucleous is refused BEFORE it runs. What already
    passed the gates runs untouched, and whatever is on disk stays on disk.
    The lock only serializes legitimate operator writers (config saves).
    Returns `(result, [])`; the empty list keeps the call shape stable.
    """
    with NUCLEOUS_EXEC_LOCK:
        return operation(), []
