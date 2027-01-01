"""Central filesystem anchors for the Longrun package (JAG-181, JAG-533).

Every module imports its paths from here instead of deriving them from its own
``__file__``, so moving a module inside the package never changes which repo
directory (config, skills, webui) it reads.

JAG-533 — USER DATA NEVER LIVES IN THE CHECKOUT
------------------------------------------------
The repository is a checkout: it is replaced by the next ``git pull``, it may be
read-only, and it is world-readable in a container. Mutable user state (sessions,
events, indexes, costs, the self-evolution checkout) therefore lives under ONE
root, ``HOME_DIR``, outside the repo, resolved in this order:

  1. ``LONGRUN_DATA_HOME``  — explicit env override (highest).
  2. ``data_home`` in ``<config>/config.json`` — what the Settings panel writes.
  3. the PLATFORM default:
       Windows  %LOCALAPPDATA%\\Longrun
       macOS    ~/.longrun
       Linux    ~/.longrun

The bootstrap ``config.json`` and the other tiny preference files
(``Global_rules.md``, ``AGENTS.md``, ``prompt.d/``) live in the DEFAULT home's
``config/`` subfolder — ``~/.longrun/config`` — so everything the harness owns
sits under ONE ``.longrun`` root with ``config/``, ``data/``, ``matrix/`` and
``workspaces/`` beside each other. It stays at the DEFAULT location even when
``data_home`` points elsewhere, because it is what records that choice.
``LONGRUN_CONFIG_DIR`` overrides it (tests).

``LONGRUN_DATA_DIR`` still overrides the DATA DIR alone (tests point it at a temp
directory); it does not move the self-evolution root.

LEGACY: a checkout that still carries ``<repo>/data`` keeps being served from
there UNTIL the operator moves it, instead of silently starting empty — a
migration that loses the chat history is worse than the violation itself. The
UI flags that state and offers the move (``core/homemove.py``).
"""
import hashlib
import json
import os
import shutil
import sys

# src/longrun/util/paths.py -> src/longrun/util -> src/longrun -> src -> <repo root>
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
WEBUI_DIR = os.path.join(REPO_ROOT, "webui")

# The IMMUTABLE self-evolution nucleous: code, tracked by the repo.
MATRIX_SRC_DIR = os.environ.get("LONGRUN_MATRIX_SRC") or os.path.join(REPO_ROOT, "src", "Matrix")


def config_overlay_path(repo_config_dir, name):
    """Where a gitignored `<name>.local.yaml` overlay of a SHIPPED config lives.

    2026-12-30 (operator: *"the compaction settings are not synced in real-time with
    the WebUI; I changed my local config from the UI compaction settings to 50, 20
    instead of 72, 55, but after commits and restart, it reset to defaults"*).

    The shipped `config/<file>.yaml` is a tracked READ-ONLY base; the operator's
    values live in a sibling `config/<file>.local.yaml` (`config/*.local.yaml` is
    gitignored). Those sibling paths were `os.path.join(REPO_ROOT, "config", ...)`
    at IMPORT time — so `LONGRUN_CONFIG_DIR` (what the battery's `_isolated_py` sets
    for every test) could NOT move them: any acceptance test that saved a config
    section wrote the operator's LIVE overlay, and the NEXT battery run replaced the
    values the operator had just chosen from the UI with the test's fixture numbers
    (measured: `config/compaction.local.yaml` carried 72/55 — the fixture of
    `416571b2c63a_routine_ops_approval.py:97` — while the operator had saved
    50/20).

    `LONGRUN_CONFIG_OVERLAY_DIR` (set by the battery beside every other knob)
    relocates EVERY overlay into the test's own temp dir while the shipped base
    stays where it is. Unset (a live install) = the historical sibling path, so
    nothing changes for the operator. `LONGRUN_ROUTING_LOCAL/_OVERLAY`,
    `LONGRUN_PROVIDERS_LOCAL`, `LONGRUN_HOOKS_OVERLAY`, `LONGRUN_DECISIONS_OVERLAY`
    and `LONGRUN_TRACE_POLICY_OVERLAY` keep their own, older spelling.
    """
    env = os.environ.get("LONGRUN_CONFIG_OVERLAY_DIR")
    if env and env.strip():
        return os.path.join(os.path.abspath(os.path.expanduser(env.strip())), name)
    return os.path.join(repo_config_dir, name)


def config_dir():
    """The bootstrap preference dir (tiny files only, never databases).

    ``<default home>/config`` — ``~/.longrun/config`` on Linux/macOS. It stays
    at the DEFAULT location even when ``data_home`` points elsewhere: it is what
    records where the data home is, so it cannot depend on it.
    """
    env = os.environ.get("LONGRUN_CONFIG_DIR")
    if env and env.strip():
        return os.path.abspath(os.path.expanduser(env.strip()))
    return os.path.join(platform_home(), "config")


def _legacy_config_dir():
    """The pre-JAG-534 location (``~/.config/longrun``) — read-only rescue."""
    return os.path.join(os.path.expanduser("~"), ".config", "longrun")


def _adopt_legacy_config():
    """One-time copies from older layouts. Never destructive, never overriding."""
    new = config_dir()
    if not os.environ.get("LONGRUN_CONFIG_DIR"):
        legacy = _legacy_config_dir()
        if (os.path.abspath(legacy) != os.path.abspath(new)
                and os.path.isdir(legacy)
                and not os.path.isfile(os.path.join(new, "config.json"))):
            try:
                os.makedirs(new, exist_ok=True)
                for name in os.listdir(legacy):
                    src, dst = os.path.join(legacy, name), os.path.join(new, name)
                    if os.path.isfile(src) and not os.path.exists(dst):
                        shutil.copy2(src, dst)
            except OSError:
                pass
    # The global rules file was renamed RULES.md -> Global_rules.md; an install
    # that predates the rename must not silently lose its rules.
    old_rules = os.path.join(new, "RULES.md")
    new_rules = os.path.join(new, "Global_rules.md")
    if os.path.isfile(old_rules) and not os.path.exists(new_rules):
        try:
            shutil.copy2(old_rules, new_rules)
        except OSError:
            pass


def config_file():
    return os.path.join(config_dir(), "config.json")


def read_config():
    """The bootstrap config.json dict ({} on any error — never raises)."""
    try:
        with open(config_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001 — a bad config must not break startup
        return {}


def platform_home():
    """The OS-conventional per-user root for everything Longrun owns."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or \
            os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "Longrun")
    # macOS and Linux: one dotted folder, so config/, data/, matrix/ and
    # workspaces/ sit together instead of being scattered across XDG dirs.
    return os.path.join(os.path.expanduser("~"), ".longrun")


def configured_home():
    """The `data_home` saved by the Settings panel, or "" when unset/invalid."""
    v = read_config().get("data_home")
    v = str(v).strip() if v else ""
    if not v:
        return ""
    return os.path.abspath(os.path.expanduser(v))


def resolve_home():
    """(path, source) for the data home; source is env|config|platform."""
    env = os.environ.get("LONGRUN_DATA_HOME")
    if env and env.strip():
        return os.path.abspath(os.path.expanduser(env.strip())), "env"
    cfg = configured_home()
    if cfg:
        return cfg, "config"
    return platform_home(), "platform"


# JAG-534: adopt the pre-JAG-534 preferences (~/.config/longrun) BEFORE reading
# them, so the first import after an upgrade does not start with an empty config
# (which would silently fall back to the platform home and look like data loss).
_adopt_legacy_config()

HOME_DIR, HOME_SOURCE = resolve_home()


def _legacy_home_data():
    """The DATA dir of the pre-JAG-534 platform home, or "" when impossible.

    Cycle 19 kept real data in `$XDG_DATA_HOME/longrun` (Linux) /
    `~/Library/Application Support/Longrun` (macOS). An install upgraded from
    there must keep being served until the operator moves it: the alternative is
    a silent empty start, which reads exactly like data loss.
    """
    if os.name == "nt":
        return ""              # the Windows default never changed
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Longrun/data")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "longrun", "data")


def _pick_data_dir():
    """The data dir + whether it is the LEGACY in-repo one."""
    env = os.environ.get("LONGRUN_DATA_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env)), False
    home_data = os.path.join(HOME_DIR, "data")
    if os.path.isdir(home_data):
        return home_data, False
    old_home = _legacy_home_data()
    if old_home and os.path.isdir(old_home):
        return old_home, False
    legacy = os.path.join(REPO_ROOT, "data")
    if os.path.isdir(legacy):
        return legacy, True
    return home_data, False


_LEGACY_HOME_DATA = _legacy_home_data()
DATA_DIR, LEGACY_DATA_IN_REPO = _pick_data_dir()
# Non-empty ONLY while a cycle-19 (XDG/macOS) home is still being served.
LEGACY_HOME_DATA = (DATA_DIR if _LEGACY_HOME_DATA
                    and os.path.realpath(DATA_DIR) == os.path.realpath(_LEGACY_HOME_DATA)
                    else "")
# Where the operator WANTS the data (what a move targets; differs from DATA_DIR
# while a legacy checkout is still being served).
TARGET_DATA_DIR = os.path.join(HOME_DIR, "data")


def registry_file(env_name, filename):
    """J64.1: ONE home for registry-file defaults (agents/teams/jobs/routines).

    Explicit env wins. Otherwise, when a sibling registry file is
    redirected OUTSIDE the live data dir (the acceptance-test isolation),
    unset siblings co-locate in that directory instead of falling back to
    the LIVE data dir — so a direct test run that forgets
    LONGRUN_TEAMS_FILE cannot leak into live teams.json. A redirected file
    INSIDE the live data dir does not trigger co-location, so genuine
    split-home deployments are never silently relocated. Production (no
    env) resolves to DATA_DIR/<filename>, unchanged.

    Resolved at import time: the env must be set BEFORE importing longrun
    (tests set it before any longrun import, as the pins do).
    """
    explicit = os.environ.get(env_name)
    if explicit:
        return explicit
    _live = os.path.abspath(DATA_DIR)
    for _sibling in ("LONGRUN_AGENTS_FILE", "LONGRUN_TEAMS_FILE",
                     "LONGRUN_JOBS_FILE", "LONGRUN_ROUTINES_FILE"):
        _v = os.environ.get(_sibling)
        if _v:
            _dir = os.path.dirname(os.path.abspath(_v))
            if _dir != _live:
                return os.path.join(_dir, filename)
    return os.path.join(DATA_DIR, filename)

# Session store. Overridable so tests/CI can run against a scratch directory
# (`LONGRUN_SESSIONS_DIR`) without touching the live transcripts.
SESSIONS_DIR = os.environ.get("LONGRUN_SESSIONS_DIR") or os.path.join(DATA_DIR, "sessions")
# JAG-316: persisted high-water mark for the retired per-session `J<n>` numbering
# (not a Session Job — SJ ids live in data/session_jobs/).
JOBSEQ_FILE = os.path.join(SESSIONS_DIR, ".jobseq")
# JAG-400: two SEPARATE index stores, kept OUTSIDE the user's project in the app
# data dir (the VS Code/Cursor `workspaceStorage`/`globalStorage` convention).
#  - CODEBASE index: ONE DB PER WORKSPACE PATH (like project rules) — not global.
#  - KNOWLEDGE base: GLOBAL (notebooks of sources). Different file, different life.
# Both are overridable so tests run against a scratch dir.
CODEBASE_DIR = os.environ.get("LONGRUN_CODEBASE_DIR") or os.path.join(DATA_DIR, "codebase")
KNOWLEDGE_DIR = os.environ.get("LONGRUN_KNOWLEDGE_DIR") or os.path.join(DATA_DIR, "knowledge")

# Store dirs the persistence matrix intentionally does NOT guard: each
# with the reason its content is not matrix state. This dict is the
# SINGLE home for that classification (2027-01-01, ratchet de-coupling):
# it used to live inside the store-coverage pin, so adding a directory
# reddened the pin until a human re-typed the list. A new *_DIR now
# surfaces in the pin as UNCLASSIFIED until it is either matrix-guarded
# or declared open HERE with a reason.
STORE_OPEN = {
    "HOME_DIR": "the container home; its record children are guarded individually",
    "DATA_DIR": "the container data home; its record children are guarded individually",
    "TARGET_DATA_DIR": "the resolved data home (same as DATA_DIR)",
    "WORKSPACES_DIR": "the agent's own workspaces (its legitimate output)",
    "MATRIX_SRC_DIR": "the Matrix zone (agent-owned by design, its own repo)",
    "MATRIX_DOT_DIR": "the Matrix runtime dir (agent-owned by design)",
    "MEMORY_DIR": "the agent's own memory content (its screen is report-only)",
    "MESSAGES_DIR": "the inbox idempotency map (no authority record)",
    "PROJECTS_DIR": "the rules-state MIRROR (the prompt reads the workspace copy)",
    "CODEBASE_DIR": "the regenerable per-workspace code index",
    "EMBEDDING_DIR": "holds only costs.db, which is denied (5318167158cb)",
    "ROLES_DIR": "the per-session role prompt (app-written in-process)",
    # 2027-01-01: the REMAINS-loop round counter (plan/remains_loop.py:177
    # writes <sid>.json; stores.py:290 declares it in the store table). A
    # per-session COUNTER, no authority record and no prompt text — the loop
    # reads it to bound re-entering the goal; an agent writing it can only
    # shorten its own loop, never widen an authority.
    "REMAINS_DIR": "the REMAINS-loop round counter (per-session integer)",
}
# JAG-403: per-batch embedding cost log (separate small DB, append-only).
EMBEDDING_DIR = os.environ.get("LONGRUN_EMBEDDING_DIR") or os.path.join(DATA_DIR, "embedding")
# JAG-431j: the per-session THREAD ledger (durable chat outline, compaction-proof).
# Overridable so tests never write it into the live data/ (68128c9d291e).
# It is a SIBLING of SESSIONS_DIR: `threads/<sid>.json` sits beside
# `sessions/<sid>.json`, so a scratch run that points LONGRUN_SESSIONS_DIR at a
# temp dir isolates the thread ledger too (both are keyed by the SAME session id).
# With SESSIONS_DIR unset this resolves to DATA_DIR/threads — the production path
# is byte-for-byte unchanged; an explicit LONGRUN_THREADS_DIR still wins.
THREADS_DIR = os.environ.get("LONGRUN_THREADS_DIR") or \
    os.path.join(os.path.dirname(SESSIONS_DIR), "threads")
# CO-2 (2026-11-14): the cross-session memory store (facts, lessons, anchors, core).
# The last file-backed layer that had no switch; without one a run cannot be
# measured WITH and WITHOUT memory (`benchmarks/ablation.py` refuses a layer it
# cannot remove, and a no-op arm is the failure it exists to avoid).
MEMORY_DIR = os.environ.get("LONGRUN_MEMORY_DIR") or os.path.join(DATA_DIR, "memory")
# I-3: agent-to-agent SEND bookkeeping — the per-sender idempotency map that lets
# a retried `sessions.send` return the original message_id instead of delivering
# the text twice. Overridable so tests never write it into the live data/.
MESSAGES_DIR = os.environ.get("LONGRUN_MESSAGES_DIR") or os.path.join(DATA_DIR, "messages")
# Round 13: the IMPROVEMENT record — one folder per candidate (proposal.json,
# skill.json, check.py). It is the harness's own evidence for what it promoted,
# so it is a store the agent may not rewrite (matrix_guard + tools.yaml deny).
# Overridable so tests never touch the live proposals.
PROPOSALS_DIR = (os.environ.get("LONGRUN_PROPOSALS_DIR")
                 or os.path.join(DATA_DIR, "proposals"))
# Round 14: the improvement RECORD as a whole — the hash-chained audit ledger
# (`ledger.jsonl` + `ledger.head.json`) and the LLM review reports. The chain is
# what makes "what the harness changed on its own" provable after the fact, so the
# folder is a store the agent may not rewrite (matrix_guard + tools.yaml deny).
# Overridable so tests never touch the live record.
IMPROVEMENT_DIR = (os.environ.get("LONGRUN_IMPROVEMENT_DIR")
                   or os.path.join(DATA_DIR, "improvement"))
# JAG-533: the self-evolution RUNTIME checkout (a git clone + rules + skills +
# checkpoints, rewritten at runtime) — mutable state, so it lives under HOME, not
# in the repository.
MATRIX_DOT_DIR = os.environ.get("LONGRUN_MATRIX_DOT") or os.path.join(HOME_DIR, "matrix")
# The default root for new workspaces (user PROJECTS, not app data).
WORKSPACES_DIR = os.environ.get("LONGRUN_WORKSPACES_ROOT") or \
    os.path.join(HOME_DIR, "workspaces")
# JAG-534: per-workspace runtime state (prompt.d/ and rules_state.json).
# Project instruction files themselves live in <workspace>/.longrun/rules/.
PROJECTS_DIR = os.environ.get("LONGRUN_PROJECTS_DIR") or os.path.join(DATA_DIR, "projects")
# 2d08bad6d39f: two more per-session stores that used to derive their OWN path (a second
# truth for "where it lives"). Both are keyed by a session id: the goal record
# (`plan/goal.py`) and the per-session ROLE.md (`orchestrate/roles.py`). Anchored
# here so `stores.sweep_session_files` can list them by ONE name.
GOALS_DIR = os.environ.get("LONGRUN_GOALS_DIR") or os.path.join(DATA_DIR, "goals")
ROLES_DIR = os.environ.get("LONGRUN_ROLES_DIR") or os.path.join(DATA_DIR, "roles")
# Per-session REMAINS-loop chain state (`plan/turn_verify.py`): the round counter
# for the optional iterative-error-minimization loop, one JSON file per session.
REMAINS_DIR = os.environ.get("LONGRUN_REMAINS_DIR") or os.path.join(DATA_DIR, "remains")

# 3d28a73d975b: the ceiling used when the operator does not set `LONGRUN_ATTACH_MAX`.
ATTACH_MAX_DEFAULT = 32 * 1024 * 1024


def attach_max_bytes():
    """The ONE upload/attach ceiling (3d28a73d975b).

    `LONGRUN_ATTACH_MAX` was read in three places and one of them (the inline
    preview guard) used a bare `32 * 1024 * 1024`, so raising the variable let a
    bigger attachment in and then refused to PREVIEW it — the same limit with two
    answers. One reader, one default.

    Read at CALL time (never cached at import) so an existing process picks up
    the value it was started with and a test can change it per case. A missing,
    blank, non-numeric or non-positive value means "use the default".
    """
    raw = (os.environ.get("LONGRUN_ATTACH_MAX") or "").strip()
    if not raw:
        return ATTACH_MAX_DEFAULT
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return ATTACH_MAX_DEFAULT
    return val if val > 0 else ATTACH_MAX_DEFAULT


def workspace_state_dir(ws):
    """Per-workspace runtime state, outside the workspace itself.

    Project instructions are intentionally NOT harness state: `<ws>/.longrun/rules/`
    is operator-owned and stays in the workspace, and it is the ONLY project
    instruction source (`AGENTS.md` is the GLOBAL harness default in the repo, never a
    workspace file). The root `Project_rules.md` is left untouched as legacy data.
    `<ws>/.longrun/scratch/` is the agent's workspace-local scratch root (throwaway
    scripts, probes and new tests, gitignored) and is left in place too. Other legacy
    `.longrun/` entries are adopted here.
    """
    root = os.path.abspath(os.path.expanduser(str(ws or os.getcwd())))
    name = os.path.basename(root.rstrip(os.sep)) or "workspace"
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)[:40]
    dest = os.path.join(PROJECTS_DIR, "%s-%s" % (
        safe or "workspace", hashlib.sha1(root.encode("utf-8")).hexdigest()[:8]))
    legacy = os.path.join(root, ".longrun")
    if os.path.isdir(legacy):
        # `documents/` is deliverable output and `rules/` is the one allowed
        # project-instruction source; neither is external harness state. Other
        # entries are adopted one at a time, so a second call retries failures.
        try:
            os.makedirs(PROJECTS_DIR, exist_ok=True)
            os.makedirs(dest, exist_ok=True)
            for entry in os.listdir(legacy):
                if entry in ("documents", "rules", "scratch", "Project_rules.md"):
                    continue
                src = os.path.join(legacy, entry)
                dst = os.path.join(dest, entry)
                if os.path.exists(dst):
                    continue          # never clobber state already adopted
                try:
                    os.replace(src, dst)
                except OSError:
                    continue
            try:
                os.rmdir(legacy)      # succeeds only when preserved entries are absent
            except OSError:
                pass
        except OSError:
            pass
    return dest


def backup_dir():
    """Where the 15-minute data snapshot lands (config `backup_dir` or the default).

    2026-12-13 incident: the data home was recreated empty and NO copy existed
    after 2026-10-23 — so the copy lives OUTSIDE the data home (a wipe of the
    home must not take the backup with it) and its folder is operator-chosen in
    the Settings panel (persisted here, read by the backup script + timer).
    """
    v = read_config().get("backup_dir")
    v = str(v).strip() if v else ""
    if v:
        return os.path.abspath(os.path.expanduser(v))
    return os.path.join(os.path.expanduser("~"), "backups")


def backup_file():
    """The single rotating snapshot file inside `backup_dir()`."""
    return os.path.join(backup_dir(), "longrun-15min-latest.tar.gz")


def backup_manifest_file():
    """Tiny sidecar next to the snapshot naming its top-level members.

    Written by the backup script (`scripts/backup-data-15min.sh`) at snapshot
    time, so a reader answers "what is inside?" in O(1) instead of decompressing
    the whole ~500 MB gzip.
    """
    return backup_file() + ".manifest.json"


_BACKUP_ENTRIES_MEMO: dict = {"stamp": None, "entries": []}


def _backup_entries_write_manifest(stamp, entries):
    """Best-effort persist of the (stamp, entries) cache beside the snapshot.

    Never raises: a read-only backup folder or a race with the rotating script
    must not break the caller — the cache is an optimisation, not truth.
    """
    import json
    try:
        tmp = backup_manifest_file() + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"mtime_ns": int(stamp[0]), "size": int(stamp[1]),
                       "entries": list(entries)}, fh)
        os.replace(tmp, backup_manifest_file())
    except Exception:  # noqa: BLE001 — the sidecar is an optimisation only
        pass


def _backup_entries_from_manifest(stamp, limit):
    """The sidecar's entries when it matches the live snapshot, else None."""
    import json
    try:
        with open(backup_manifest_file(), "r", encoding="utf-8") as fh:
            man = json.load(fh)
        if (int(man.get("mtime_ns", -1)), int(man.get("size", -1))) != (int(stamp[0]), int(stamp[1])):
            return None
        seen = []
        for name in man.get("entries") or []:
            top = str(name).split("/", 1)[0].strip()
            if top and top not in (".", "..") and top not in seen:
                seen.append(top)
        return sorted(seen)[:limit] or None
    except Exception:  # noqa: BLE001 — a missing/bad sidecar falls back to the tar
        return None


def backup_entries(limit=40):
    """Top-level names inside the last snapshot (what a restore would bring).

    The snapshot is the WHOLE data folder, so this is the operator's proof
    that the backup is complete-correct — never raises, [] when there is no
    (or an unreadable) snapshot. The file is replaced atomically, so a read
    never sees a half-written tar.

    Memoised on the file's (mtime, size) stamp, and the snapshot is left with a
    tiny `.manifest.json` sidecar: the tar orders `data` before `config` and
    `config/config.json` is the LAST member, so ANY listing decompresses the
    whole ~500 MB gzip. On a boot that saturates the disk that read starved
    /api/diagnostics for 137 s (measured 2026-12-28). The sidecar answers in
    O(1); it is validated against the stamp so a stale one is ignored and the
    tar is read (and the sidecar rewritten) as the fallback.
    """
    try:
        _st = os.stat(backup_file())
        _stamp = (_st.st_mtime_ns, _st.st_size)
    except OSError:
        return []
    if _BACKUP_ENTRIES_MEMO["stamp"] == _stamp:
        return list(_BACKUP_ENTRIES_MEMO["entries"][:limit])
    entries = _backup_entries_from_manifest(_stamp, limit)
    if entries is None:
        import tarfile
        try:
            with tarfile.open(backup_file(), "r:gz") as tf:
                seen = []
                for m in tf:
                    top = m.name.split("/", 1)[0].strip()
                    if not top or top in (".", ".."):
                        continue
                    if top not in seen:
                        seen.append(top)
                        if len(seen) >= limit:
                            break
                entries = sorted(seen)
        except Exception:  # noqa: BLE001 — a missing/corrupt snapshot is [], never an error
            return []
        _backup_entries_write_manifest(_stamp, entries)
    _BACKUP_ENTRIES_MEMO["stamp"] = _stamp
    _BACKUP_ENTRIES_MEMO["entries"] = entries
    return list(entries[:limit])


def home_status():
    """Everything the Settings panel needs to describe the data home."""
    _bf = backup_file()
    try:
        _bst = os.stat(_bf)
        backup_last = {"size": _bst.st_size, "mtime": _bst.st_mtime}
    except OSError:
        backup_last = {}
    return {
        "home": HOME_DIR,
        "source": HOME_SOURCE,
        "default": platform_home(),
        "config_dir": config_dir(),
        "data_dir": DATA_DIR,
        "target_data_dir": TARGET_DATA_DIR,
        "legacy_in_repo": LEGACY_DATA_IN_REPO,
        "legacy_home_dir": LEGACY_HOME_DATA,
        "repo_data_dir": os.path.join(REPO_ROOT, "data"),
        "matrix_dir": MATRIX_DOT_DIR,
        "workspaces_dir": WORKSPACES_DIR,
        "projects_dir": PROJECTS_DIR,
        "backup_dir": backup_dir(),
        "backup_file": _bf,
        "backup_last": backup_last,
        "backup_entries": backup_entries(),
    }
