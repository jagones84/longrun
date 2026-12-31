#!/usr/bin/env python3
"""Longrun subagent delegation — v0.3

Pattern (deepagents / hierarchical agents): the main agent loop can spawn child
agent runs (subagents) with an isolated context, let them execute, and collect
their result. This enables:

  - Parallel subtask execution
  - Delegation of specialized goals to a different model
  - Recursive decomposition of complex goals

Subagent runs share the same harness infrastructure (tools, sandbox, approvals)
but get their own plan/tasks context and a fresh transcript. The parent receives
a summary / trace when the child finishes.

Usage (from agent loop):
    {"action": "subagent", "aim": "...", "role": "...", "model": "..."}
    {"action": "subagent_result", "id": "..."}

`max_steps` is optional and resolved from `config/subagents.yaml` when omitted.
"""

import copy
import json
import os
import threading
import time
import uuid

from longrun.core import api_v02  # for the RunState / agent_run_v2 machinery
from longrun.model import structured as _structured  # M1: output contract
from longrun.agent import acceptance as _acceptance  # M8b1: acceptance predicates
from longrun.tools import approvals
from longrun.tools import registry
from longrun.tools import sandbox
from longrun.util import paths
from longrun.util.fswrite import write_text  # b973c5e3d4ca: atomic config write
from longrun.plan import taskgraph  # per-run task graph (child gets its own todo list)
from longrun.tools import tools as toolmod

def _report_subagents(ok, error=""):
    """Tell the health board how the subagent runner is doing (2026-11-06)."""
    try:
        from longrun.core import health
        health.BOARD.report("subagents", ok, error)
    except Exception:  # noqa: BLE001 — health is additive, never fatal
        pass


# JAG-451: subagents are configured — NOT hardcoded. `config/subagents.yaml` holds
# the parallel cap + the named role briefs; the model lives in config/routing.yaml
# (roles.subagent). Both are surfaced/edited by Settings ▸ Subagents.
CFG_PATH = os.environ.get("LONGRUN_SUBAGENTS_CFG") or os.path.join(
    registry.REPO, "config", "subagents.yaml")


def overlay_path():
    """Public accessor for the operator's subagent overlay path (`_overlay_path`).

    The diagnostics door (`api_v02`) reads this seam instead of the private
    function, so the overlay location has one home.
    """
    return _overlay_path()


def _overlay_path():
    """The operator's subagent delta (gitignored) — the ONLY file a save writes.

    Same split as routing/decisions/hooks/cascade/rerank/index/tools: the
    shipped file keeps its documentation and the overlay wins key-by-key, so a
    WebUI edit survives restarts, pulls and worktree merges instead of
    dirtying the tracked file (2026-12-11: `save_cfg` rewrote
    ``config/subagents.yaml`` itself, so the next git op could wipe it).
    """
    env = os.environ.get("LONGRUN_SUBAGENTS_OVERLAY")
    if env and env.strip():
        return os.path.abspath(os.path.expanduser(env.strip()))
    return os.path.join(paths.DATA_DIR, "subagents.overlay.yaml")


# FALLBACK ONLY — `config/subagents.yaml` is the source of truth; this dict is
# what a broken or absent file leaves behind (`load_cfg` merges
# DEFAULT_CFG <- shipped file <- operator overlay).
#
# INVARIANT: every key here MUST stay in step with the shipped file — same
# scalars AND the same role shape (a dict `{brief, trigger}`, never a bare
# string, and no `tools` key where the file has none). Drift is not cosmetic:
# a bare-string role made `role_trigger()` return "" for every role, so the
# `subagents` prompt router showed callers no WHEN-TO-CALL line at all, and a
# role missing here did not exist on a machine without the file.
# `tests/acceptance/c7ad83796ee2_subagent_default_cfg_parity_with_shipped_subagents_yaml.py`
# enforces the parity — if that test is red, fix this dict, not the test.
DEFAULT_CFG = {
    "version": "1",
    "max_parallel": 8,
    # M8: per-run spawn budget (DeerFlow `max_total_per_run`, default 6).
    # A parent doing spawn->collect->spawn in a loop could otherwise create
    # unbounded serial subagents (each a paid model run) while staying under
    # the parallel cap and the depth bound. 0 = no cap.
    # 2026-12-14 (operator: "Max per run 24 no! more!"): 24 -> 200, in step with the
    # shipped `config/subagents.yaml` row (the c7ad83796ee2 parity pin requires the
    # two to agree). It bounds LIVE children per parent run (a slot frees on child
    # end), so raising it does not raise concurrency — `max_parallel` does.
    "max_per_run": 200,
    # Step cap for a child run; `config/subagents.yaml` ships the same row and is
    # the source of truth (this dict is only the broken/missing-file fallback).
    # 2026-12-14 (operator: "max turns 64 far too small, I want 1000"): raised to
    # 1000 in step with the file — the c7ad83796ee2 parity test pins the two, so
    # raise this dict and the shipped row in the SAME commit or the test is red.
    "max_steps": 10000,
    # Same SHAPE as the file: each role is a dict with `brief` + `trigger`, never
    # a bare string. A string entry lost the trigger, so `role_trigger()`
    # answered "" and the prompt's delegation router was blank for every role.
    # No `tools` key on any of these four — the shipped file carries none either,
    # so no role is narrowed by default. A `tools` key IS an ACL: the operator
    # sets it per role from Settings ▸ Subagents (the `read-only` preset). This
    # dict is only the broken/missing-file fallback, kept in step with the file.
    "roles": {
        "researcher": {
            "brief": (
                "Investigate a question against primary sources. Return a compact, "
                "cited summary (max ~400 words) with inline [title](url) citations "
                "on every claim plus a link-only Sources section. Do NOT modify "
                "files. Stop when the evidence answers the question; if a step makes "
                "no progress, stop and say so instead of retrying. Never re-read the "
                "same file twice."),
            "trigger": (
                "Use proactively for web/source research, fact-finding questions and "
                "literature lookups that need cited answers."),
        },
        "coder": {
            "brief": (
                "Implement a small, self-contained code change. Reply with the exact "
                "files touched (path:line), the commands you ran, and how you "
                "verified the result. Do NOT touch unrelated files. Stop when the "
                "change is done AND verified; if blocked, report the blocker instead "
                "of trying workarounds."),
            "trigger": (
                "Use for a small, self-contained implementation task with a clear "
                "deliverable (one fix, one feature, one rename)."),
        },
        "reviewer": {
            "brief": (
                "Audit the given code or output for correctness and risks. Return a "
                "short, prioritised findings list with file/line references. Do NOT "
                "modify files. Reply one finding per line: severity, file:line, "
                "issue, fix. Stop when the evidence is clear; for a large diff, "
                "report the top findings and say what you did not cover."),
            "trigger": (
                "Use proactively for code audits, diff reviews and correctness/risk "
                "checks before a change is called done."),
        },
        # RH-24: the shipped file carries `editor` too — a machine without the
        # file must not lose the prose role (2026-12-12 parity fix).
        "editor": {
            "brief": (
                "Draft or revise prose documents — READMEs, changelogs, "
                "announcements, documentation. Preserve the author's meaning while "
                "tightening structure, tone, and clarity for the stated audience. "
                "Return the full revised text plus a brief note on what changed. Do "
                "NOT touch code files. Stop when the text is complete; never restate "
                "the original document."),
            "trigger": (
                "Use for drafting or revising prose documents (READMEs, changelogs, "
                "announcements) without touching code."),
        },
    },
}


def _read_doc(path):
    """One mapping from `path` ({} when absent/broken — never raises)."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return {}
    try:
        import yaml
        data = yaml.safe_load(text)
    except Exception:  # noqa: BLE001 — a broken overlay must not break subagents
        try:
            data = json.loads(text)
        except Exception:  # noqa: BLE001
            return {}
    return data if isinstance(data, dict) else {}


def _deep_merge(base, override):
    """Recursive mapping merge (lists/scalars replaced) — the overlay wins."""
    out = dict(base or {})
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _diff_overlay(cfg, base_data):
    """Only the keys of `cfg` that differ from the base file (same merge).

    An empty value where the base has NOTHING (None/"") is not a difference —
    storing it would freeze an empty shadow over a default the ship may add
    later (same rule as `routing._diff_overlay`, measured 2026-12-11).
    """
    out = {}
    for k, v in (cfg or {}).items():
        b = (base_data or {}).get(k)
        if isinstance(v, dict) and isinstance(b, dict):
            d = _diff_overlay(v, b)
            if d:
                out[k] = d
        elif b != v and not (b in (None, "") and v in (None, "")):
            out[k] = v
    return out


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def load_cfg(reload=False):
    """The subagents config (DEFAULT <- shipped file <- gitignored overlay).

    2026-12-11: the shipped ``config/subagents.yaml`` is read, never written —
    a save lands only in the overlay, so the operator's caps and role briefs
    survive restarts, pulls and worktree merges. Never raises.
    """
    try:
        if reload or not hasattr(load_cfg, "_cache"):
            base_path = os.environ.get("LONGRUN_SUBAGENTS_CFG") or CFG_PATH
            base = _read_doc(base_path)
            base_error = None
            if not base:
                # 2026-12-13 (pin b30b1e2cf5d1 D7): a missing, empty or
                # unparseable BASE file must not silently become the
                # unrestricted DEFAULT_CFG for authorization readers — that is
                # fail-open (an operator who broke the file would lose every
                # role scope without a word). Record it, so the strict scope
                # path (`_load_cfg_for_scope`) fails closed, while the
                # non-security readers below keep working off the defaults.
                # A missing OVERLAY stays silent: having no delta is normal.
                try:
                    with open(base_path, encoding="utf-8") as _fh:
                        _text = _fh.read()
                    base_error = "unparseable subagents config: %s" % base_path
                except OSError as _exc:
                    base_error = "unreadable subagents config %s: %s" % (
                        base_path, str(_exc)[:120])
                base = dict(DEFAULT_CFG)
            overlay = _read_doc(_overlay_path())
            load_cfg._cache = _deep_merge(_deep_merge(dict(DEFAULT_CFG), base),
                                          overlay)
            load_cfg._cache_mtime = (_mtime(os.environ.get("LONGRUN_SUBAGENTS_CFG")
                                            or CFG_PATH),
                                     _mtime(_overlay_path()))
            load_cfg._load_error = base_error
        else:
            mt = (_mtime(os.environ.get("LONGRUN_SUBAGENTS_CFG") or CFG_PATH),
                  _mtime(_overlay_path()))
            if mt != getattr(load_cfg, "_cache_mtime", None):
                return load_cfg(reload=True)
    except Exception as exc:  # noqa: BLE001 — non-security readers still get defaults
        load_cfg._load_error = exc
        load_cfg._cache = dict(DEFAULT_CFG)
    return copy.deepcopy(load_cfg._cache)


def _load_cfg_for_scope():
    """Load role policy without converting a config failure into no restrictions."""
    cfg = load_cfg()
    error = getattr(load_cfg, "_load_error", None)
    if error is not None:
        raise ValueError("subagents config unavailable: %s" % str(error)[:200])
    return cfg


def save_cfg(cfg):
    """Persist ONLY the delta vs the shipped file into the gitignored overlay.

    The shipped ``config/subagents.yaml`` is never rewritten: the overlay the
    loader merges on top holds just what the operator changed, so a WebUI save
    can never dirty the tracked file (and the next git op can never wipe it).
    Delete the overlay to revert. Returns the overlay path.
    """
    try:
        import yaml
        dump = lambda doc: yaml.safe_dump(doc, sort_keys=False,
                                          allow_unicode=True)
    except Exception:  # noqa: BLE001
        dump = lambda doc: json.dumps(doc, indent=2)  # noqa: E731
    base = _read_doc(os.environ.get("LONGRUN_SUBAGENTS_CFG") or CFG_PATH)
    overlay = _diff_overlay(cfg or {}, base)
    opath = _overlay_path()
    if overlay:
        os.makedirs(os.path.dirname(opath), exist_ok=True)
        # b973c5e3d4ca: write ATOMICALLY — a truncated overlay silently RESETS the
        # operator's subagent settings to the defaults on the next load.
        write_text(opath, dump(overlay))
    else:
        # Nothing differs from the ship: no overlay file at all (same steady
        # state as `routing.save_config`, self-heals clutter written before).
        try:
            if os.path.isfile(opath):
                os.unlink(opath)
        except OSError:
            pass
    load_cfg._cache = _deep_merge(_deep_merge(dict(DEFAULT_CFG), base), overlay)
    load_cfg._cache_mtime = (_mtime(os.environ.get("LONGRUN_SUBAGENTS_CFG")
                                    or CFG_PATH),
                             _mtime(opath))
    load_cfg._load_error = None
    return opath


def default_steps():
    """The configured step cap for one child run (`max_steps` in subagents.yaml).

    ONE reader: every call path that used to default to a literal `4` (the model's
    `subagent` action, the run-loop action, a Session Job subjob, the MCP tool, the
    HTTP endpoints, the swarm workers and the schema repair) resolves through here,
    so raising the budget is a config edit and cannot drift between entry points.
    """
    try:
        n = int(load_cfg().get("max_steps") or DEFAULT_CFG["max_steps"])
    except (TypeError, ValueError):
        n = int(DEFAULT_CFG["max_steps"])
    return max(1, n)


def _role_spec(role, strict=False):
    """The raw entry for a role: a bare brief (legacy) or `{brief, tools}` (I-1)."""
    cfg = _load_cfg_for_scope() if strict else load_cfg()
    roles = cfg.get("roles")
    if roles is None:
        roles = {}
    if not isinstance(roles, dict):
        if strict:
            raise ValueError("subagents roles must be an object")
        return None
    return roles.get(role or "")


def role_brief(role):
    """The standing instruction for a named subagent role ("" when unknown)."""
    spec = _role_spec(role)
    if isinstance(spec, dict):
        return str(spec.get("brief") or spec.get("text") or "").strip()
    return str(spec or "").strip()


def role_trigger(role):
    """The WHEN-TO-CALL line of a role ("" when none).

    One sentence naming the scenarios a caller should delegate to this role
    (Claude Code's `description` is the delegation router — same job here).
    The `subagents` prompt section lists it to every potential caller; a role
    without one falls back to the head of its brief.
    """
    spec = _role_spec(role)
    if isinstance(spec, dict):
        return str(spec.get("trigger") or "").strip()
    return ""


def role_tools(role):
    """The tools a role may call, or None when the role is unrestricted (I-1).

    `roles.<name>.tools` lists exact tool names ("fs.read") or whole namespaces
    ("fs", which admits every `fs.*` tool). An ABSENT key means no restriction —
    today's behaviour — so adding the key is the only thing that changes it.
    Raises when role policy cannot be resolved; callers making authorization
    decisions must not treat a broken config as an unrestricted role.
    """
    spec = _role_spec(role, strict=True)
    if not isinstance(spec, dict) or "tools" not in spec:
        return None
    raw = spec.get("tools")
    if isinstance(raw, str):
        raw = [raw]
    out = [str(x).strip() for x in (raw or []) if str(x).strip()]
    return out or None


def _expand_allow(allow, names=None):
    """Expand a role `tools` list into the concrete tool names it admits.

    A pattern is either an exact name ("fs.read") or a whole namespace ("fs",
    which admits every "fs.*"). An unknown pattern is kept literally: an
    external/plugin tool may not be in this registry yet, and dropping it would
    silently narrow a parent's authority (round 106, after arXiv:2611.18999).
    """
    if allow is None:
        return None
    if names is None:
        try:
            names = list(registry.tool_names())
        except Exception:  # noqa: BLE001 — the catalog is optional here
            names = []
    name_set = set(names)
    out = []
    for raw in allow:
        pat = str(raw or "").strip()
        if not pat:
            continue
        if pat in name_set:
            out.append(pat)
            continue
        prefix = pat + "."
        kids = [n for n in names if n.startswith(prefix)]
        if kids:
            out.extend(kids)
        else:
            out.append(pat)
    # Stable order, no duplicates: the child's tool_allow is compared by tests.
    seen = set()
    uniq = []
    for n in out:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq


def bind_authority(parent_allow, role_allow, names=None):
    """The child's effective tool scope, bound along the delegation chain.

    Agent-ZTA (arXiv:2611.18999): an agent's *path-specific delegated authority*
    is the intersection of what the chain grants and what the trusted policy
    permits — never the role's static grant alone. `None` means "no list"
    (unrestricted); an empty list means "no tools".

    Returns `(effective, evidence)` where `evidence` names the decision, the
    parent's grant and the tools the role asked for but the parent did not have.
    """
    parent = _expand_allow(parent_allow, names)
    role = _expand_allow(role_allow, names)
    evidence = {"decision": "unrestricted-parent",
                "parent": parent, "role": role, "clamped": []}
    if parent is None:
        # The parent is a top-level, unscoped run: the role definition is the
        # only bound. Nothing to intersect with.
        return role, evidence
    if role is None:
        # A role with no `tools` key is unrestricted by definition. Under a
        # restricted parent it is bound to the PARENT's grant, not the catalog:
        # otherwise a read-only agent could delegate writing to a child.
        evidence["decision"] = "bound-to-parent"
        return parent, evidence
    allowed = set(parent)
    effective = [t for t in role if t in allowed]
    clamped = [t for t in role if t not in allowed]
    evidence["clamped"] = clamped
    evidence["decision"] = "intersection"
    if clamped:
        evidence["decision"] = "intersection-clamped"
    return effective, evidence


def merge_roles(current, incoming):
    """Assign the roles map WITHOUT destroying a role's tool scope (I-1).

    The writers (POST /api/subagents, the architect settings tool) used to
    coerce every value with `str()`, which flattened `{brief, tools}` into
    "{'brief': …}" and silently dropped the scope. One implementation, used by
    both writers, so a panel edit can never delete what it does not render.
    """
    out = {}
    for name, value in (incoming or {}).items():
        name = str(name)
        old = (current or {}).get(name)
        if isinstance(value, dict):
            out[name] = {str(k): v for k, v in value.items()}
        elif isinstance(old, dict):
            out[name] = dict(old, brief=str(value or ""))
        else:
            out[name] = str(value or "")
    return out


def running_count():
    with _lock:
        return len(_running)


_lock = threading.RLock()
_running = {}     # subagent_id -> {state, parent_run_id, goal, result}
# 2026-12-31: ids a restart-survival resume is CURRENTLY re-entering — the
# claim that stops the boot sweep and a parent's collect() from spawning the
# same child twice. Held only for the attempt; the durable record spawn()
# overwrites (status "running") plus the live `_running` entry are the
# long-term guards.
_RESUME_CLAIMED: set[str] = set()
_DEPTH = {}       # run_id -> depth of nesting (matrioska); 0 = top level
# M8: successful spawns per parent run (the per-run budget). In-memory like
# `_running`; cleared by `purge_parent`. A `None` parent is never counted.
_SPAWN_COUNT = {}  # parent_run_id -> int
_SPAWN_COUNT_MAX_PARENTS = 4096
# Round 106 (Agent-ZTA, arXiv:2611.18999): the tool grant each run was given, so
# a grandchild's authority can be bound to its parent's without re-reading the
# config. In-memory (the live process owns it); `purge_parent` clears it.
_AUTH = {}        # run_id -> list[str] | None (None = unrestricted)
_AUTH_MAX_RUNS = 4096
_PARENT_ALLOW_UNSET = object()

# JAG-533/SJ: a finished subagent used to live ONLY in the in-memory `_running`
# dict, so a harness restart lost every result — the parent's `collect()` then
# answered "not found" for work that had actually completed, and the session's
# Session Job (SJ) ledger could reference a result nobody could read any more.
# Every spawn writes a small durable record here; `collect`/`status` fall back
# to it. Deleted with the parent session (see `purge_parent`).
SUBAGENT_DIR = os.environ.get("LONGRUN_SUBAGENT_DIR") or os.path.join(
    paths.DATA_DIR, "subagents")
_MAX_SUMMARY = 8000
# Operator (2026-12-17): a chat subagent must be RECALLABLE — you re-call it by
# its `subagent_id` and it keeps the thread it had. That needs its conversation
# to outlive the run, so the child's message history is persisted with the
# record and replayed as the seed of the next call. Bounded per message and in
# total, so a long thread stays a manageable record instead of a dump.
_MAX_HISTORY = 40
_MAX_HIST_MSG = 4000
_MAX_HISTORY_CHARS = 48000


def _safe(ident):
    """A subagent/session id safe to use as a file name."""
    return "".join(c for c in str(ident or "") if c.isalnum() or c in "-_.")[:120]


def rec_path(subagent_id):
    return os.path.join(SUBAGENT_DIR, _safe(subagent_id) + ".json")


def _persist(rec):
    """Atomically write one durable subagent record (never raises)."""
    try:
        from longrun.util.fswrite import write_json
        os.makedirs(SUBAGENT_DIR, exist_ok=True)
        write_json(rec_path(rec.get("id")), rec)
    except Exception:  # noqa: BLE001 — persistence must never break a spawn
        pass


def load_record(subagent_id):
    """The durable record of one subagent, or None (survives a restart)."""
    try:
        from longrun.util.fswrite import read_json
        return read_json(rec_path(subagent_id), None)
    except Exception:  # noqa: BLE001
        return None


def exists(subagent_id):
    """True when the id names a live or durable subagent (M3a R1).

    The single existence check: in-memory `_running` first, durable
    record fallback (post-restart) second. Never raises.
    """
    sid = _safe(subagent_id)
    if not sid:
        return False
    try:
        with _lock:
            if sid in _running:
                return True
    except Exception:  # noqa: BLE001
        pass
    return load_record(sid) is not None


def reconcile_orphans(before=None):
    """Boot sweep (C, 2026-12-14): flip records orphaned by a dead process.

    A harness restart drops the in-memory `_running` — a child that was still
    stepping when the process died can never finish, so its durable record
    would stay "running" forever and every later `collect` would serve a
    phantom in-flight answer. At BOOT no live run exists yet, so any record
    still "running" is by definition orphaned: it is flipped to "interrupted"
    with the reason named, and `collect` then reports the interruption
    honestly (D). `before` bounds the sweep to records created before that
    timestamp, so a run started by THIS boot is never touched. Never raises.
    """
    try:
        if not os.path.isdir(SUBAGENT_DIR):
            return {"swept": 0, "interrupted": []}
        cut = None
        try:
            cut = float(before) if before is not None else None
        except (TypeError, ValueError):
            cut = None
        flipped = []
        for fn in os.listdir(SUBAGENT_DIR):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(SUBAGENT_DIR, fn)
            try:
                from longrun.util.fswrite import read_json
                rec = read_json(p, None)
            except Exception:  # noqa: BLE001 — unreadable is not ours to flip
                continue
            if not isinstance(rec, dict) or rec.get("status") != "running":
                continue
            if cut is not None:
                try:
                    if float(rec.get("created") or 0) >= cut:
                        continue
                except (TypeError, ValueError):
                    pass
            rec["status"] = "interrupted"
            rec["error"] = "harness restart: the child's process died mid-run"
            try:
                _persist(rec)
                flipped.append(str(rec.get("id") or fn[:-len(".json")]))
            except Exception:  # noqa: BLE001
                continue
        return {"swept": len(flipped), "interrupted": flipped}
    except Exception:  # noqa: BLE001 — a sweep must never stop the boot
        return {"swept": 0, "interrupted": []}


def purge_parent(parent_run_id):
    """Delete every durable subagent record whose parent is `parent_run_id`.

    Called from the session-delete cascade so a session's subagents do not leak
    as orphans — like the transcript, its graph and its runs. Returns the names
    of the records removed.
    """
    if not parent_run_id:
        return []
    removed = []
    try:
        if not os.path.isdir(SUBAGENT_DIR):
            return []
        for fn in os.listdir(SUBAGENT_DIR):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(SUBAGENT_DIR, fn)
            try:
                from longrun.util.fswrite import read_json
                rec = read_json(p, None) or {}
            except Exception:  # noqa: BLE001
                continue
            if rec.get("parent") == parent_run_id:
                try:
                    os.remove(p)
                    removed.append("subagent:" + fn[:-len(".json")])
                except OSError:
                    pass
    except Exception:  # noqa: BLE001 — cleanup must not break the delete
        pass
    # M8: the per-run spawn budget dies with the parent run.
    with _lock:
        _SPAWN_COUNT.pop(parent_run_id, None)
        # Round 106: so does the authority entry of every child this parent owned.
        for key in [k for k, v in list(_AUTH.items())
                    if k == parent_run_id
                    or (isinstance(v, dict) and v.get("parent") == parent_run_id)]:
            _AUTH.pop(key, None)
        _DEPTH.pop(parent_run_id, None)
    return removed


def _dirty_worktree_note(worktree):
    """A bounded note naming uncommitted work in the child's worktree, or "".

    A `no_progress` cut whose work sits uncommitted in a worktree looked to the
    parent like FAILED work; the parent had to open the tree to find 7 edited
    files and a green pin (autodebug 20261229-1510). Name the state so the
    parent knows the work is there. Fail-open: any error -> "".
    """
    path = str(worktree or "").strip()
    if not path:
        return ""
    try:
        import subprocess as _sub
        _r = _sub.run(["git", "-C", path, "status", "--porcelain"],
                      capture_output=True, text=True, timeout=5)
        if _r.returncode != 0:
            return ""
        _lines = [ln for ln in (_r.stdout or "").splitlines() if ln.strip()]
        if not _lines:
            return "; worktree %s is CLEAN (nothing uncommitted there)" % path
        return ("; worktree %s holds %d UNCOMMITTED change(s) — the work is NOT "
                "lost: inspect/commit them before re-delegating"
                % (path, len(_lines)))
    except Exception:  # noqa: BLE001 — a note must never break the verdict
        return ""


def _verdict(result, worktree=None):
    """The ONE success verdict for a child run, plus why it failed (3e8386539bc2).

    `status == "done"` is NOT enough: a run stopped by the step budget, aborted,
    or cut by the anti-spin guard also ends "done" while delivering only a
    sentinel. `ok` means the child produced a USABLE result, so every termination
    other than ""/"completed" is a failure — the same rule session_jobs applies to
    a dependency input. One reader, so the in-memory result, the persisted record
    and the from-disk replay can never disagree. Returns (ok, error_text).
    """
    result = result or {}
    status = result.get("status")
    term = str(result.get("termination") or "")
    ok = status == "done" and term in ("", "completed")
    err = ""
    if status == "done" and term not in ("", "completed"):
        if term == "parked":
            # 2026-12-14: a shutdown park is a RESTART interruption, not a
            # truncation — the child ended cleanly but delivered no result.
            # 2026-12-29: nothing re-enters a parked run after boot, so the
            # message must say the work is NOT lost and how to continue it.
            return False, ("subagent interrupted by harness restart (parked) — "
                           "its record keeps the history; continue it with "
                           "subagent.resume")
        err = "subagent truncated: termination=%s" % term
        if term == "no_progress":
            _wt = worktree or result.get("worktree") or result.get("worktree_path")
            _dn = _dirty_worktree_note(_wt)
            if _dn:
                err += _dn
            _ls = result.get("last_state") if isinstance(result.get("last_state"), dict) else {}
            _le = str(result.get("last_error") or _ls.get("last_observation") or _ls.get("last_note") or "")
            if _le:
                err += "; last state: %s" % _le[:300]
            if _ls.get("last_action"):
                err += "; last action: %r" % (_ls.get("last_action"),)
        # 8606f9f5ef99: a child truncated at the step cap usually SAID where
        # it stopped — its last note. Surface a bounded excerpt so the
        # delegating parent sees the state without opening the graph trace.
        if term == "max_steps":
            _last = ""
            for _e in reversed(result.get("trace") or []):
                if isinstance(_e, dict) and isinstance(_e.get("detail"), str) \
                        and _e["detail"].strip():
                    _last = _e["detail"].strip()
                    break
            if _last:
                err += "; last note: %s" % _last[:200]
    # JAG-661: the running harness REQUIRES every agent to state its verdict in the
    # FIRST line ("Say DONE or NOT DONE explicitly in the first line"), and a child
    # honours it — so a summary that opens with NOT DONE is the child's own report
    # that the work is unfinished, whatever the run's status/termination say. Live
    # case (sub_b340179983.json, 2026-12-08): status=done, termination=completed,
    # ok=True, summary 'NOT DONE — step budget exhausted with only the first
    # (preparatory) change landed' — the delegation was reported a SUCCESS while the
    # child said it had not finished. Trust the declaration, not the exit code.
    if ok:
        _first = ""
        for _line in str(result.get("summary") or "").splitlines():
            _line = _line.strip().lstrip("*#\u2022 \t").strip()
            if _line:
                _first = _line.upper()
                break
        if _first.startswith("NOT DONE"):
            ok = False
            err = "subagent reported NOT DONE: %s" % _first[:200]
    return ok, err


def _trace_slice(trace, limit=None):
    """The persisted slice of a child run's transcript (2026-12-12, Trae parity).

    The WebUI rebuilds a finished subagent card from the durable record — after a
    restart the live `RUNS` entry is gone, so without this the card showed only
    the brief (INPUT) and a flat digest. Each step keeps what the replay needs
    and nothing else: thought (capped), action/tool/args (args bounded), one
    observation (capped), finish summary, and the per-step verdict (`ok`,
    derived once from the tool meta so the replay never re-interprets it).
    Bounded per field, so a budget-length run stays a manageable record, not a dump.

    2026-12-14: the slice bound FOLLOWS the step budget (`default_steps()`), not a
    literal 64 — a child raised past 64 steps would otherwise persist a trace whose
    later steps the WebUI replay silently dropped. `limit` stays overridable for a
    caller that needs a different cap.
    """
    out = []
    try:
        from longrun.memory.stores import bounded_json as _bj
    except Exception:  # noqa: BLE001 — never break persistence
        _bj = None
    if limit is None:
        try:
            limit = default_steps()
        except Exception:  # noqa: BLE001 — never break persistence
            limit = int(DEFAULT_CFG["max_steps"])
    for e in (trace or [])[:max(1, int(limit))]:
        if not isinstance(e, dict):
            continue
        action = str(e.get("action") or ("tool" if e.get("tool") else ""))
        step = {"action": action}
        if e.get("i") is not None:
            try:
                step["i"] = int(e.get("i"))
            except (TypeError, ValueError):
                pass
        _th = str(e.get("thought") or "")
        if _th:
            step["thought"] = _th[:500]
        if action == "tool" or e.get("tool"):
            step["tool"] = str(e.get("tool") or "")
            if _bj is not None:
                try:
                    step["args"] = _bj(e.get("args") or {}, 1500)
                except Exception:  # noqa: BLE001 — never break persistence
                    step["args"] = "{}"
            else:
                step["args"] = "{}"
            _meta = e.get("tool_result") if isinstance(
                e.get("tool_result"), dict) else {}
            step["ok"] = not (_meta.get("blocked")
                              or _meta.get("ok") is False)
            # 2026-12-13 (subagent diff parity): the replay must paint the SAME
            # +A −D stat and open the SAME diff as a top-level card. The journal
            # ref lives in the run-loop meta (`tool_action` carries
            # `data.edit` since the same date); keep its honest slice so the
            # frontend never has to guess the ts from the parent session.
            _er = None
            _md = _meta.get("data") if isinstance(_meta.get("data"), dict) else None
            if isinstance(_md, dict) and isinstance(_md.get("edit"), dict):
                _er = _md.get("edit")
            elif isinstance(_meta.get("edit"), dict):
                _er = _meta.get("edit")
            # The RESOLVED path the journal keyed the entry by (ABSOLUTE for a
            # worktree edit): replay it too so the child card opens THAT entry,
            # never a tail match on the model's relative args.path (2026-12-13).
            if isinstance(_md, dict) and isinstance(_md.get("path"), str) and _md.get("path"):
                step["path"] = _md["path"]
            if isinstance(_er, dict) and _er.get("ts") is not None:
                try:
                    step["edit"] = {"ts": _er.get("ts"),
                                    "add": int(_er.get("add") or 0),
                                    "del": int(_er.get("del") or 0),
                                    "action": str(_er.get("action") or "")}
                except (TypeError, ValueError):
                    pass
        if action == "batch":
            # 2026-12-13 (subagent diff parity): batched edits carry their own
            # journal refs in `results[i].data.edit` (see `batch_action`); zip
            # them back onto the calls so the replay paints each batched edit.
            _res_list = e.get("results") or []
            _calls = []
            for _ci, c in enumerate((e.get("calls") or [])[:16]):
                if not isinstance(c, dict):
                    continue
                _raw = c.get("args")
                if not isinstance(_raw, dict):
                    _raw = {"input": str(
                        _raw or c.get("aim") or c.get("goal") or "")}
                if _bj is not None:
                    try:
                        _raw = json.loads(_bj(_raw, 500))
                    except Exception:  # noqa: BLE001 — keep the call, drop args
                        _raw = {}
                _centry = {
                    "tool": str(c.get("tool") or c.get("action") or ""),
                    "args": _raw if isinstance(_raw, dict) else {},
                }
                try:
                    _rr = _res_list[_ci] if _ci < len(_res_list) else None
                    _rd = (_rr or {}).get("data") if isinstance(_rr, dict) else None
                    _re = (_rd or {}).get("edit") if isinstance(_rd, dict) else None
                    if (isinstance(_rd, dict) and isinstance(_rd.get("path"), str)
                            and _rd.get("path")):
                        _centry["path"] = _rd["path"]
                    if isinstance(_re, dict) and _re.get("ts") is not None:
                        _centry["edit"] = {"ts": _re.get("ts"),
                                           "add": int(_re.get("add") or 0),
                                           "del": int(_re.get("del") or 0),
                                           "action": str(_re.get("action") or "")}
                except (TypeError, ValueError, IndexError):
                    pass
                _calls.append(_centry)
            step["calls"] = _calls
        _obs = str(e.get("observation") or "")
        if _obs:
            step["observation"] = _obs[:700]
        _sum = str(e.get("summary") or "")
        if _sum and action in ("finish", "abort"):
            step["summary"] = _sum[:1400]
        out.append(step)
    return out


def _history_slice(hist):
    """The persisted child conversation, bounded — the seed of a later recall.

    Keeps the LAST messages (the recent turns matter most for continuing a
    thread), caps each message and the running total, so the durable record
    never grows without bound. Pure and never raises.
    """
    out = []
    total = 0
    try:
        msgs = [m for m in (hist or []) if isinstance(m, dict)][-_MAX_HISTORY:]
        for m in msgs:
            role = str(m.get("role") or "user")
            content = str(m.get("content") or "")[:_MAX_HIST_MSG]
            if total + len(content) > _MAX_HISTORY_CHARS:
                # Keep the tail of the offending message, then stop.
                room = max(0, _MAX_HISTORY_CHARS - total)
                if room:
                    out.append({"role": role, "content": content[:room]})
                break
            out.append({"role": role, "content": content})
            total += len(content)
    except Exception:  # noqa: BLE001 — persistence must never break a spawn
        return []
    return out


def goal_mode_flag(v):
    """STRICT parse of the `goal_mode` opt-in (one helper, every path).

    2026-12-31 (review): `bool(v)` turned the STRING "false"/"0" — which a model
    can send as tool input — into True, silently ENABLING the goal loop. Only the
    real boolean True, the integer 1 and the strings "true"/"1" count as set.
    """
    if v is True:
        return True
    if v is False or v is None:
        return False
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1")
    if isinstance(v, int):
        return v == 1
    return False


def _goal_verdict(run_id):
    """The durable goal VERDICT of one child run (None when it has none).

    2026-12-30: the parent reads this on collect — no polling, no second store.
    `verified` is the harness's own check; otherwise the open steps / missing
    evidence are named. Every coercion lives INSIDE the try: a malformed progress
    read must never break collect.
    """
    def _as_int(v):
        # 2026-12-31 (review): each numeric field is coerced INDEPENDENTLY — one
        # malformed field degrades that field only, never the whole verdict.
        # bool is NOT a number here (int(True) == 1 would fabricate a count).
        if isinstance(v, bool):
            return 0
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0
    try:
        from longrun.plan import goal as _goal_mod
        st = _goal_mod.status(run_id) or {}
    except Exception:  # noqa: BLE001 — a verdict read never breaks a collect
        return None
    if not isinstance(st, dict) or not st.get("goal"):
        return None
    _g = st.get("goal") if isinstance(st.get("goal"), dict) else {}
    ver = st.get("verification") if isinstance(st.get("verification"), dict) else {}
    pr = st.get("progress") if isinstance(st.get("progress"), dict) else {}
    try:
        _miss = ver.get("missing") or []
        if not isinstance(_miss, list):
            _miss = []
        return {"verified": bool(ver.get("verified")),
                "status": (st.get("effective_status") or _g.get("status")),
                "objective": str(_g.get("objective") or "")[:400],
                "missing": [str(m)[:300] for m in _miss[:8]],
                "steps": _as_int(pr.get("steps")),
                "open": _as_int(pr.get("open")),
                "done": _as_int(pr.get("done"))}
    except Exception:  # noqa: BLE001 — a verdict read never breaks a collect
        return None


def _goal_loop(result, run_id, goal, max_steps, model=None, on_event=None,
               fallbacks=None, session=None, token_budget=None,
               worktree=None, seed_history=None):
    """Verify a goal_mode child and continue it while the budget allows.

    SAME backend as `/goal`: `plan/goal.py` verify + `continue_after_verification`.
    The loop is bounded by the child's configured `max_steps` (the run used it),
    and a verdict that never passes is recorded INCOMPLETE — never `completed`,
    never a success.
    """
    try:
        from longrun.plan import goal as _goal_mod
    except Exception:  # noqa: BLE001
        return result
    try:
        budget = max(1, int(max_steps or 0) or default_steps())
    except (TypeError, ValueError):
        budget = default_steps()
    spent_steps = len((result or {}).get("trace") or [])
    rounds = 0
    # `latest` carries the MOST RECENT result across the continuation rounds so a
    # raise inside the body returns THAT (never the pre-loop original, which threw
    # away every continuation's summary/trace).
    latest = [result]
    # The WHOLE loop body is guarded: verify_config(), verify(),
    # continue_after_verification(), complete() and save() can each raise, and a
    # raise here used to escape the CHILD RUN. Degrade the way _goal_verdict does
    # — return the last result with the error recorded on it.
    try:
        return _goal_loop_body(_goal_mod, result, run_id, goal, budget,
                               spent_steps, rounds, model, on_event, fallbacks,
                               session, token_budget, worktree, seed_history,
                               latest)
    except Exception as _le:  # noqa: BLE001 — a goal hiccup never kills the child
        result = latest[0] if latest and latest[0] is not None else result
        if isinstance(result, dict):
            result = dict(result)
            result["goal_loop_error"] = str(_le)[:300]
        try:
            if on_event is not None:
                on_event("goal.loop", run=run_id, status="stopped",
                         reason="goal loop error: %s" % str(_le)[:200])
        except Exception:  # noqa: BLE001
            pass
        return result


def _trace_steps(trace):
    """Steps the run's trace records: the monotonic step index when the run
    provides one, else the entry count (explicit — never an element comparison)."""
    best = 0
    for e in (trace or []):
        if isinstance(e, dict) and isinstance(e.get("i"), int) \
                and not isinstance(e.get("i"), bool):
            best = max(best, int(e["i"]))
    return best or len(trace or [])


def _goal_loop_body(_goal_mod, result, run_id, goal, budget, spent_steps, rounds,
                    model, on_event, fallbacks, session, token_budget,
                    worktree, seed_history, latest=None):
    """The verify → continue loop; every raise is caught by `_goal_loop`."""
    # 2026-12-31 (review): the token allowance is tracked as the MAX-SEEN spend
    # (cumulative runs read the same number twice) and an exhausted allowance
    # BREAKS the loop instead of calling agent_run_v2 with token_budget=0.
    _tb_used = 0
    _tb_left = token_budget
    # The trace a continuation returns for the SAME run id is normally the SAME
    # list EXTENDED (cumulative). Prefix equality — not first-entry equality — is
    # the signal: a fresh, non-cumulative trace that merely shares its first step
    # with the previous one is still counted in FULL.
    _prev_trace = list((result or {}).get("trace") or [])
    while True:
        verdict = _goal_mod.verify(run_id)
        if verdict.get("verified"):
            _goal_mod.complete(run_id,
                               "verified: plan complete + independent check passed")
            break
        rec = _goal_mod.load(run_id)
        if not rec:
            # The record is GONE (deleted or corrupt): writing a note-only record
            # would RESURRECT it. Stop the loop and say so.
            if on_event is not None:
                try:
                    on_event("goal.loop", run=run_id, status="stopped",
                             reason="the goal record no longer exists")
                except Exception:  # noqa: BLE001 — an event must not break the loop
                    pass
            break
        rec["note"] = ("unverified: " + "; ".join(
            str(m) for m in (verdict.get("missing") or [])[:3]))[:400]
        _goal_mod.save(rec)
        # A child has nobody to resume it: the step budget is the ceiling.
        if spent_steps >= budget:
            break
        # 2026-12-31 (review): an EXPLICIT 0 switches auto-rounds OFF — only a
        # MISSING value takes the default. (`or 10` made 0 unusable.)
        try:
            _raw_cap = (_goal_mod.verify_config() or {}).get("max_auto_rounds", 10)
            _cap = 10 if _raw_cap is None else max(0, int(_raw_cap))
        except (TypeError, ValueError):
            _cap = 10
        if _cap <= 0:
            break
        decision = _goal_mod.continue_after_verification(
            run_id, max_rounds=_cap, reason="goal_verification_incomplete")
        if not decision.get("continue"):
            break
        rounds += 1
        _miss = [str(m) for m in (verdict.get("missing") or [])][:6]
        more = (("%s\n\nThe harness goal verifier still needs evidence:\n- %s"
                 % (str(goal), "\n- ".join(_miss))) if _miss else str(goal))
        # 2026-12-31 (review): pass the REMAINING token budget, tracked as the
        # MAX-SEEN cumulative spend; an exhausted allowance breaks the loop rather
        # than launching a continuation with token_budget=0.
        if token_budget is not None:
            try:
                _spent_now = int((result or {}).get("tokens_spent") or 0)
            except (TypeError, ValueError):
                _spent_now = 0
            _tb_used = max(_tb_used, max(0, _spent_now))
            _tb_left = max(0, int(token_budget) - _tb_used)
            if _tb_left <= 0:
                break
        result = api_v02.agent_run_v2(
            more, max(1, budget - spent_steps), model, on_event=on_event,
            run_id=run_id, fallbacks=fallbacks, session=session,
            worktree=worktree, seed_history=seed_history,
            token_budget=_tb_left) or result
        if latest is not None:
            latest[0] = result
        # 2026-12-31 (review): CUMULATIVE detection by PREFIX equality — the whole
        # previous trace must be the new trace's head. A non-cumulative trace is
        # counted in full even when its first step repeats the previous first step
        # (first-entry equality alone under-counted and let a child exceed
        # max_steps). Cumulative: high-water of the monotonic step index.
        _new_trace = list((result or {}).get("trace") or [])
        _cumulative = (bool(_prev_trace)
                       and len(_new_trace) >= len(_prev_trace)
                       and _new_trace[:len(_prev_trace)] == _prev_trace)
        if _cumulative:
            spent_steps = max(spent_steps, _trace_steps(_new_trace))
        else:
            spent_steps += len(_new_trace)
        _prev_trace = _new_trace
        # Bound by the CONFIGURED cap (never a literal): `_cap` is goal_verify's
        # max_auto_rounds — the same number the chat goal loop obeys.
        if rounds >= _cap:
            break
    return result


def _shrink(result):
    """The persisted slice of a run result: status/summary kept, trace counted."""
    result = result or {}
    _ok, _err = _verdict(result)
    return {
        "ok": _ok,
        "status": result.get("status"),
        # The termination is what tells a consumer WHY the run ended: "no_progress"
        # (the anti-spin guard) means there is no usable output, so a Session Job
        # must not treat the disk record as a satisfied dependency (SJ, 2026-10-22).
        "termination": result.get("termination"),
        # 20261229-1510: a no_progress cut's verdict names the dirty worktree,
        # so the field must SURVIVE into the persisted slice.
        "worktree": result.get("worktree"),
        "last_state": result.get("last_state") if isinstance(result.get("last_state"), dict) else None,
        "last_error": str(result.get("last_error") or ((result.get("last_state") or {}).get("last_observation") if isinstance(result.get("last_state"), dict) else "") or "")[:500] or None,
        "error": str(result.get("error") or _err)[:500],
        # 2026-12-31 (review): a goal-store failure inside the loop degrades to
        # this field — it must SURVIVE onto the durable record, not only memory.
        "goal_loop_error": (str(result.get("goal_loop_error"))[:300]
                            if result.get("goal_loop_error") else None),
        "summary": str(result.get("summary") or "")[:_MAX_SUMMARY],
        "steps": len(result.get("trace") or []),
        # 2026-12-12 (Trae parity): the card replay needs the transcript, not
        # just its length — capped per step by `_trace_slice`, so a restart
        # no longer reduces the child to its brief.
        "trace": _trace_slice(result.get("trace")),
        # Operator (2026-12-17): the child's conversation, bounded — replayed as
        # the seed of a `resume` (recall), so a re-called child keeps its thread.
        "history": _history_slice(result.get("history")),
    }


def new_id():
    """A fresh subagent id. The chat path creates it BEFORE the spawn so the parent's
    `tool.call` card can name the child it is about to start (the WebUI nests the
    child's activity under that card)."""
    return "sub_%s" % uuid.uuid4().hex[:10]


def depth_of(run_id):
    """Depth of a run: 0 for top-level, +1 for each delegated level."""
    return _DEPTH.get(run_id, 0)


def depth_allowed(depth, max_depth=None):
    """True when one more nesting level (matrioska) fits under `depth` levels."""
    from longrun.plan import keepgoing
    md = int(keepgoing.cfg()["subagent_max_depth"])
    if max_depth is not None:
        md = int(max_depth)
    return int(depth) < md


def spawn(goal, parent_run_id=None, max_steps=None, model=None, on_event=None, depth=0,
          role=None, output_schema=None, acceptance_criteria=None, session=None,
          parent_allow=_PARENT_ALLOW_UNSET, chain=None, subagent_id=None,
          worktree=None, seed_history=None, goal_mode=False,
          goal_superseded=None):
    """Spawn a subagent run and return its id.

    The subagent runs asynchronously in a background thread. Call
    `collect(subagent_id)` to get the result (blocks until done).

    JAG-451: `role` attaches a named brief (config/subagents.yaml) as the
    subagent's standing instruction. The subagent has its OWN isolated context —
    it sees ONLY this goal (+ the role brief), never the parent's transcript.

    M1: `output_schema` (a JSON Schema dict or JSON string) is coerced BEFORE
    anything is spawned — a malformed schema is rejected with an error dict and
    no thread/run is created. A valid schema appends the OUTPUT CONTRACT to the
    child goal; `collect` validates the result and runs exactly one repair turn.

    M8b1: `acceptance_criteria` (a list of predicate strings, see
    `agent/acceptance.py`) is normalized here and evaluated in `collect`
    against the child's trace. The verdict is attached, never fatal.

    goal_mode (operator 2026-12-30): `True` makes this child a DURABLE GOAL
    (plan/goal.py) keyed on its OWN run id — the aim is the OBJECTIVE, the run
    is verified by the same goal verifier `/goal` uses, and the verdict rides on
    the collected result and the durable record. Default False: a plain brief,
    byte-for-byte the pre-existing behaviour.

    Worktree duty (dispatch.md): a code-editing child (role `coder` /
    `editor`) must work in its OWN linked worktree on its own branch so the
    parent can merge from a commit it names. `worktree` is the hint naming
    that worktree; absent, the spawn refuses loudly (fail-closed, same
    refusal shape) instead of letting the child edit the shared tree
    silently. Read-only roles (`researcher` / `reviewer`) need no hint.

    Returns a dict with subagent_id (caller should store it).
    """
    # `max_steps=None` means "the configured child budget" (`max_steps` in
    # config/subagents.yaml), never a literal here: the call paths that forgot the
    # argument all inherited 4 and a research child stopped before its answer.
    if max_steps is None:
        max_steps = default_steps()
    else:
        try:
            max_steps = max(1, int(max_steps))
        except (TypeError, ValueError):
            max_steps = default_steps()
    # M1: reject a malformed contract before the run exists.
    schema, schema_error = None, None
    if output_schema is not None:
        schema, schema_error = _structured.coerce_schema(output_schema)
        if schema_error:
            return {"subagent_id": None, "run_id": None, "goal": goal,
                    "error": "output_schema invalid: %s" % schema_error}
        goal = "%s\n\n%s" % (goal, _structured.contract_block(schema))
    # M8b1: normalize the acceptance predicates (cap + truncate, pure).
    criteria = _acceptance.normalize(acceptance_criteria)
    # JAG-451: prepend the role brief so the subagent's instruction is self-contained.
    _brief = role_brief(role) if role else ""
    if _brief:
        goal = "[role: %s] %s\n\n%s" % (role, _brief, goal)
    fallbacks = []
    if not model:
        # JAG-259: honour an explicitly pinned "subagent" role model (Settings ->
        # Models) before the role pattern, so the WebUI setting actually applies.
        try:
            from longrun.model import routing
            model = routing.role_model("subagent") or routing.pick("subagent")
            # JAG-448: a real failover chain for cloud subagent models (literal
            # provider:model refs from config, never hardcoded).
            fallbacks = routing.model_chain("subagent")[1:]
        except Exception:  # noqa: BLE001 — routing must never block a spawn
            model = None
    if not depth_allowed(depth):
        # BUG-034 (2026-12-14): the refusal now names the cap value — a
        # depth refusal with no number cannot be acted on.
        try:
            from longrun.plan import keepgoing as _kg
            _cap = int(_kg.cfg()["subagent_max_depth"])
        except Exception:  # noqa: BLE001 — the error must never fail
            _cap = 0
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": "max subagent depth reached (cap %d)" % _cap}
    # JAG-451: enforce the configured parallel cap (0 = no cap).
    try:
        _cap = int(load_cfg().get("max_parallel") or 0)
    except (TypeError, ValueError):
        _cap = 0
    if _cap and running_count() >= _cap:
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": "max parallel subagents reached (%d)" % _cap}
    # M8: enforce the per-run spawn budget (0 = no cap). A None parent is
    # never counted. The count increments only on a spawn that passes every
    # gate below, so refusals never consume the budget. F1: the count is LIVE
    # (freed when the child ends in _run below), so the budget bounds
    # CONCURRENT children per parent session — not total spawns ever. A
    # looping parent is still caught by the no-progress + frequency guards.
    try:
        _run_cap = int(load_cfg().get("max_per_run", 200) or 0)
    except (TypeError, ValueError):
        _run_cap = 0
    if _run_cap and parent_run_id:
        with _lock:
            if _SPAWN_COUNT.get(parent_run_id, 0) >= _run_cap:
                return {"subagent_id": None, "run_id": None, "goal": goal,
                        "error": "max subagents per run reached (%d)" % _run_cap}
    # Round 106 (Agent-ZTA, arXiv:2611.18999): bind the child's authority to the
    # CHAIN, not to the role's static grant. A read-only parent could otherwise
    # delegate to a `coder` role and regain write tools two levels down.
    # Fail-safe: a parent that is itself a subagent and whose grant is unknown
    # refuses to spawn, instead of silently inheriting the full catalog.
    _parent_depth = _DEPTH.get(parent_run_id) if parent_run_id else None
    _parent_scope_name = None
    # BUG-032: None is a RESOLVED grant meaning "unrestricted" (ARCHITECTURE.md:
    # `None` = unrestricted, `[]` = none), not "unknown". Track resolution
    # separately with `_parent_allow_resolved` so a legitimately unrestricted
    # nested child (its RunState.tool_allow / _AUTH entry is None) can delegate
    # onward to the depth cap, while a parent whose grant could not be resolved
    # at all still fails closed below.
    _parent_allow_resolved = parent_allow is not _PARENT_ALLOW_UNSET
    if parent_allow is _PARENT_ALLOW_UNSET:
        parent_allow = None
        if parent_run_id:
            try:
                _pst = api_v02.run_get(parent_run_id)
            except Exception as exc:  # noqa: BLE001 — authority lookup must fail closed
                return {"subagent_id": None, "run_id": None, "goal": goal,
                        "error": "delegation authority unavailable: %s"
                                 % str(exc)[:200]}
            if _pst is not None and hasattr(_pst, "tool_allow"):
                parent_allow = getattr(_pst, "tool_allow", None)
                _parent_scope_name = getattr(_pst, "role", None)
                _parent_allow_resolved = True
            elif parent_run_id in _AUTH:
                _auth = _AUTH[parent_run_id]
                parent_allow = (_auth.get("allow") if isinstance(_auth, dict)
                                else _auth)
                _parent_allow_resolved = True
            else:
                try:
                    parent_allow, _parent_scope_name = api_v02.session_scope(
                        parent_run_id)
                except Exception as exc:  # noqa: BLE001 — no scope means no delegation
                    return {"subagent_id": None, "run_id": None, "goal": goal,
                            "error": "delegation authority unavailable: %s"
                                     % str(exc)[:200]}
                # session_scope's (None, None) is a resolved "unrestricted"
                # only for a top-level session/run. A parent recorded at
                # depth > 0 with no live run/_AUTH record is an orphan whose
                # grant is genuinely unknown — leave it unresolved so the
                # fail-closed gate below still refuses it.
                _parent_allow_resolved = not (
                    _parent_depth is not None and int(_parent_depth) > 0)
    if not _parent_allow_resolved and parent_run_id \
            and _parent_depth is not None and int(_parent_depth) > 0:
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": "delegation authority unavailable (fail-closed)"}
    if not registry.in_scope("subagent", parent_allow):
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": ("role_scope:%s — this role may not call 'subagent' "
                          "(allowed: %s)"
                          % (_parent_scope_name or "?",
                             ", ".join(parent_allow or ()) or "none"))}
    try:
        role_allow = role_tools(role) if role else None
    except Exception as exc:  # noqa: BLE001 — an unknown child grant cannot widen authority
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": "role scope unavailable: %s" % str(exc)[:200]}
    effective, authority = bind_authority(parent_allow, role_allow)
    # Code-editing children need their own worktree (see the docstring):
    # refusing here keeps the child from silently editing the shared tree.
    # Policy/authority refusals above keep priority (role ACL unchanged).
    worktree = str(worktree or "").strip()
    if str(role or "").strip() in ("coder", "editor") and not worktree:
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": ("role '%s' requires a worktree hint — the child "
                          "needs its own linked worktree on its own branch "
                          "so the parent can merge from a named commit; "
                          "pass worktree=... (refusing to edit the shared "
                          "tree silently)" % str(role or "").strip())}
    _path = list(chain or [])
    if parent_run_id and parent_run_id not in _path:
        _path.append(parent_run_id)
    # G2 (review C2, 2026-12-26): child_run_budget returns a REAL 0 for a SPENT
    # parent, and 0 is the OFF sentinel of _effective_budget — passing it on
    # would start the child UNCAPPED. Refuse the spawn (the authority-refusal
    # shape above): no room, no child.
    child_budget = api_v02.child_run_budget(parent_run_id)
    if child_budget == 0:
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": ("parent run %s has no token budget remaining - "
                          "refusing to spawn an uncapped child"
                          % parent_run_id)}
    sid = str(subagent_id or "").strip() or new_id()
    st = api_v02.new_run("%s (subagent %s)" % (goal[:80], sid), model, max_steps)
    st.parent_run_id = parent_run_id
    # I-1: the role's tool scope rides on the RUN, so every call path (single,
    # batch, retry, subjob) reads the same value instead of re-reading config.
    st.role = role
    st.tool_allow = effective
    st.delegation = dict(authority, chain=_path + [sid])
    with _lock:
        _AUTH[st.id] = {"allow": effective, "parent": parent_run_id}
        if len(_AUTH) > _AUTH_MAX_RUNS:
            _AUTH.clear()
            _AUTH[st.id] = {"allow": effective, "parent": parent_run_id}
    _publish_event(parent_run_id, "delegation.authority",
                   subagent_id=sid, decision=authority["decision"],
                   parent_tools=authority.get("parent"),
                   role_tools=authority.get("role"),
                   clamped=authority.get("clamped") or [],
                   chain=_path + [sid])
    _DEPTH[st.id] = int(depth)
    # BUG-004 (2026-12-13): the session-jobs dispatcher passes the SESSION id
    # as parent_run_id, so depth_of(session) never matched the run key and the
    # depth gate never fired on that path (authority failed closed instead).
    # Record the session too, so the gate is reachable from both keyings.
    #
    # BUG-028 (2026-12-14, live CRITICAL): BUG-004 wrote the CHILD's depth here.
    # Both the `batch` tool (agent.py) and the SJ dispatcher (session_jobs.py)
    # compute the next child's depth as `depth_of(session) + 1`, so writing
    # `int(depth)` made the session read one level deeper on EVERY spawn:
    # depth grew 1,2,3… and the fail-closed gate above (`parent_allow is None
    # and _parent_depth > 0`) refused the 2nd spawn on. A plain session has no
    # org role, so `api_v02.session_scope` returns (None, None) → the gate fired
    # from the second spawn onward: ONE subagent per session, forever.
    # The session's OWN depth is what belongs here: `setdefault` keeps it 0 for
    # a top-level session (gate stays out of its way) and still records a
    # genuinely nested session, so BUG-004's "reachable from both keyings" holds.
    if session:
        _DEPTH.setdefault(str(session), depth_of(str(session)))
    taskgraph.ensure(st.id, session_id=st.id, goal=goal)
    # 2026-12-30: goal_mode makes the child a DURABLE GOAL (plan/goal.py) keyed
    # on its OWN run id — the SAME store and the SAME goal verifier `/goal`
    # uses, never a second mechanism. Off by default: a plain brief is unchanged.
    goal_start_error = ""
    if goal_mode:
        try:
            from longrun.plan import goal as _goal_mod
            _goal_mod.start(st.id, goal)
        except Exception as _ge:  # noqa: BLE001 — a goal hiccup never blocks the spawn
            # NEVER a silent downgrade: the caller asked for a durable goal, so a
            # start failure is recorded and surfaces on the collected result / the
            # durable child record — the parent must see that it got a plain brief.
            goal_mode = False
            goal_start_error = ("goal_mode failed: could not start the durable "
                                "goal — %s" % str(_ge)[:300])

    # G2 (2026-12-26): a child inherits the parent RUN's REMAINING token room, so
    # a nearly spent parent cannot hand a straight full budget to a child and
    # overshoot the tree cap (the tree gate only fires at the PARENT's next step,
    # after the child already blew it). `None` — no parent ceiling, or a SESSION
    # parent (the chat / job-dispatcher paths pass the SESSION id) — leaves the
    # child's own config budget untouched, i.e. the pre-G2 behaviour.
    # (child_budget itself was resolved — and a spent parent refused — BEFORE
    # the run was created, next to the other spawn refusals below.)

    entry = {
        "id": sid,
        "state": st,
        "goal": goal,
        "goal_mode": bool(goal_mode),
        "goal_mode_requested": bool(goal_mode or goal_start_error),
        "goal_mode_failed": goal_start_error or None,
        "goal_superseded": goal_superseded or None,
        "max_steps": max_steps,
        "model": model,
        "role": role,
        "worktree": worktree,
        "parent_run_id": parent_run_id,
        "session": session,
        "output_schema": schema,
        "acceptance_criteria": criteria,
        "schema_retries": 0,
        "created": time.time(),
        "result": None,
        "done": threading.Event(),
    }

    with _lock:
        _running[sid] = entry
        # M8: count the successful spawn against the parent's budget.
        if parent_run_id and _run_cap:
            _SPAWN_COUNT[parent_run_id] = _SPAWN_COUNT.get(parent_run_id, 0) + 1
            if len(_SPAWN_COUNT) > _SPAWN_COUNT_MAX_PARENTS:
                _SPAWN_COUNT.clear()
                _SPAWN_COUNT[parent_run_id] = 1
    # JAG-533/SJ: the durable twin of `_running[sid]`, so the result survives the
    # process. Rewritten on completion with the terminal status + summary.
    _persist({
        "id": sid, "run_id": st.id, "goal": goal, "max_steps": max_steps,
        "model": model, "role": role, "worktree": worktree,
        "parent": parent_run_id, "session": session,
        "output_schema": schema,
        "acceptance_criteria": criteria,
        "status": "running", "created": round(entry["created"], 3),
        "authority": authority["decision"], "chain": st.delegation["chain"],
        # Operator (2026-12-17): a recall reuses the child's id, so carry forward
        # the thread it already had — a restart before the new run ends still
        # finds the context to continue from.
        "history": _history_slice(seed_history) if seed_history else [],
    })

    # 2026-12-06 (operator: *"in chat sessions the agents behave like that … nested
    # collapsible menus delivering information on what the subagent is doing"*):
    # EVERY child frame is tagged with the child id (and the parent run), and the
    # chat path hands `spawn` the PARENT's emitter so the frames also carry
    # `session`/`turn_id` and reach the live transcript. Without this the child
    # emitted `tool.call`/`agent.thought` with only `run=<child>` and the WebUI
    # dropped every one (it only paints frames with a session).
    def _tagged(kind, **data):
        data.setdefault("subagent_id", sid)
        if parent_run_id:
            data.setdefault("parent_run_id", parent_run_id)
        # 2026-12-12 (measured: 114 bridged tool frames in events.db carried NO
        # session, and the WebUI drops any frame whose `session` is not the open
        # chat's): when the parent's session is known, EVERY child frame carries it,
        # so the transcript can nest the child's work under its card even when the
        # frame travels the bare `publish` path (no parent emitter attached).
        if session:
            data.setdefault("session", session)
        try:
            if on_event is not None:
                on_event(kind, **data)
            else:
                from longrun.core.server import publish as _publish
                _publish(kind, **data)
        except Exception:  # noqa: BLE001 — event fan-out is best-effort; the child run is the outcome
            pass

    def _run():
        _tagged("subagent.start", parent=parent_run_id, run_id=st.id,
                goal=goal, max_steps=max_steps, model=model, role=role,
                token_budget=child_budget)
        # JAG-431r4b: a crash in the child run used to kill this thread SILENTLY —
        # `done` was never set, the parent blocked for the full SUBAGENT_WAIT and
        # reported a bogus "subagent timeout". Always complete the handshake.
        try:
            result = api_v02.agent_run_v2(
                goal, max_steps, model, on_event=_tagged, run_id=st.id,
                fallbacks=fallbacks, session=session, seed_history=seed_history,
                token_budget=child_budget)
            if goal_mode:
                result = _goal_loop(result, st.id, goal, max_steps, model,
                                    on_event=_tagged, fallbacks=fallbacks,
                                    session=session, token_budget=child_budget,
                                    worktree=worktree, seed_history=seed_history)
            entry["result"] = result
            status_txt = result.get("status")
            steps_n = len(result.get("trace", []))
            _report_subagents(True)
        except Exception as e:  # noqa: BLE001 — the parent must see the failure
            entry["result"] = {"ok": False, "status": "error", "error": str(e),
                               "summary": "subagent crashed: %s" % e, "trace": []}
            status_txt, steps_n = "error", 0
            _report_subagents(False, "subagent %s: %s" % (sid, e))
        finally:
            # F1: the per-run budget counts LIVE subagents, not total spawns —
            # free the slot when the child ends even if nobody collects it.
            # Decrement BEFORE signalling done, so a woken collector (or a new
            # spawn right after) always sees the freed budget. Floor at zero:
            # purge_parent may have cleared the dict meanwhile.
            if parent_run_id and _run_cap:
                with _lock:
                    _left = _SPAWN_COUNT.get(parent_run_id, 1) - 1
                    if _left <= 0:
                        _SPAWN_COUNT.pop(parent_run_id, None)
                    else:
                        _SPAWN_COUNT[parent_run_id] = _left
            # 3e8386539bc2: the durable record must be HONEST the instant a collector
            # wakes. `_persist` is a full-document OVERWRITE, so the spawn-time
            # output contract must be carried here too — otherwise `output_schema`
            # and `acceptance_criteria` vanish the moment the child finishes and
            # the from-disk replay can no longer validate the result (verified live
            # on sub_5a7b03906a.json: both fields absent from the completed record).
            # Writing it BEFORE `done.set()` closes the race a woken collector would
            # otherwise read the spawn-time record (no ok/termination) instead.
            _persist({
                "id": sid, "run_id": st.id, "goal": goal, "max_steps": max_steps,
                "model": model, "role": role, "worktree": worktree,
                "parent": parent_run_id, "session": session,
                "output_schema": schema,
                "acceptance_criteria": criteria,
                "goal_mode": bool(goal_mode),
                "goal_mode_requested": bool(entry.get("goal_mode_requested")),
                "goal_mode_failed": goal_start_error or None,
                "goal_superseded": entry.get("goal_superseded") or None,
                "status": status_txt or "error", "created": round(entry["created"], 3),
                "ended": round(time.time(), 3), **_shrink(entry.get("result")),
                # `goal` above stays the child's BRIEF (children_of reads it); the
                # VERDICT is its own field.
                "goal_verdict": _goal_verdict(st.id) if goal_mode else None,
                "authority": authority["decision"], "chain": st.delegation["chain"],
            })
            # W5 (point 5): a parent that never COLLECTS must still learn the child
            # finished — the completion becomes a typed `handoff` in the PARENT
            # RUN's inbox (the parent drains it at its next step boundary as an
            # OBSERVATION). Best-effort: a gone/live-less parent is not an error.
            try:
                _pst = api_v02.run_get(parent_run_id) if parent_run_id else None
                if _pst is not None:
                    from longrun.util import session_inbox as _sib
                    _ok, _err = _verdict(entry.get("result"), entry.get("worktree"))
                    _sib.append(
                        api_v02.run_inbox_id(_pst), "handoff",
                        text="[subagent %s] %s — %s" % (
                            sid, str(goal)[:120],
                            "done" if _ok else ("failed: %s" % _err)),
                        sender={"type": "subagent", "id": str(sid)},
                        payload={"subagent": str(sid), "run_id": st.id})
            except Exception:  # noqa: BLE001 — a handoff must never fail the child
                pass
            entry["done"].set()
        # 2026-12-14 (operator: a batch child cut by the anti-spin guard showed the
        # chip `FAILED: … ERROR`, not the real cause): the done frame carried only the
        # raw run `status` — "done" even for a `no_progress`/`max_steps` cut — and the
        # WebUI read that as success. Emit the SAME `_verdict` the collector uses (the
        # one honest `ok` + reason), so the chip names WHY the child ended.
        _v_ok, _v_err = _verdict(entry.get("result"), entry.get("worktree"))
        _tagged("subagent.done", parent=parent_run_id, run_id=st.id, goal=goal,
                status=status_txt, steps=steps_n, ok=_v_ok, error=_v_err)

    threading.Thread(target=_run, daemon=True, name="subagent-%s" % sid).start()
    _publish_event(parent_run_id, "subagent.spawned",
                   subagent_id=sid, goal=goal, max_steps=max_steps, model=model)
    return {"subagent_id": sid, "run_id": st.id, "goal": goal,
            "goal_mode": bool(goal_mode), "worktree": worktree}


def resume(subagent_id, goal, parent_run_id=None, max_steps=None, model=None,
           on_event=None, depth=0, role=None, session=None, worktree=None,
           goal_mode=None):
    """Re-call an EXISTING child so it continues WITH ITS OWN CONTEXT (recall).

    Operator (2026-12-17): a chat subagent used to be one-shot — after it
    answered, a second `subagent` call always created a FRESH child with no
    memory of the first. This is the other half: given a live or durable
    `subagent_id`, the SAME child is called again, seeded with the conversation
    it already had, so it keeps the thread (what it learned, what it was asked)
    instead of starting from zero.

    The child keeps its id (and its durable record), so it stays recallable
    across turns until its lifecycle ends — the parent session is reset or
    deleted, which purges the record (`purge_parent`). Missing role/model/
    worktree/session/max_steps are inherited from the record, so a recall does
    not have to repeat them. An unknown id is refused with the reason, never
    silently turned into a new child.
    """
    sid = _safe(subagent_id)
    rec = load_record(sid) if sid else None
    if not rec:
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": "unknown subagent id: %s" % subagent_id}
    if parent_run_id is None:
        parent_run_id = rec.get("parent")
    if session is None:
        session = rec.get("session")
    if not model:
        model = rec.get("model")
    if role is None:
        role = rec.get("role")
    if not worktree:
        worktree = rec.get("worktree")
    if max_steps is None:
        try:
            max_steps = int(rec.get("max_steps") or 0) or None
        except (TypeError, ValueError):
            max_steps = None
    if goal_mode is None:
        # The REQUESTED goal_mode survives a failed start: without it a resume
        # would derive goal_mode=False and silently drop `goal_mode_failed`.
        goal_mode = bool(rec.get("goal_mode") or rec.get("goal_mode_requested"))
    # 2026-12-31 (autodebug 20261231-1212): a resume starts a NEW run id, so the
    # PREVIOUS attempt's durable goal must not stay `active` for ever — an orphan
    # nobody pursues. Close it honestly (completed when its own check passed,
    # else paused) and carry that fact onto the resumed child's result.
    _superseded = None
    if goal_mode:
        _old_run = str(rec.get("run_id") or "").strip()
        if _old_run:
            try:
                from longrun.plan import goal as _goal_mod
                _old_goal = _goal_mod.load(_old_run)
                if _old_goal and str(_old_goal.get("status") or "") == "active":
                    _was_verified = bool(
                        (_old_goal.get("verification") or {}).get("verified"))
                    if _was_verified:
                        _goal_mod.complete(
                            _old_run, "superseded by the resumed run (verified)")
                    else:
                        _goal_mod.pause(
                            _old_run,
                            "superseded by the resumed run of child %s" % sid)
                    _superseded = {"run_id": _old_run,
                                   "status": "completed" if _was_verified else "paused"}
            except Exception:  # noqa: BLE001 — closing an orphan never blocks a resume
                _superseded = None
    return spawn(goal, parent_run_id=parent_run_id, max_steps=max_steps,
                 model=model, on_event=on_event, depth=depth, role=role,
                 session=session, subagent_id=sid, worktree=worktree,
                 seed_history=rec.get("history") or [], goal_mode=goal_mode,
                 goal_superseded=_superseded)


def _resumable(rec, running=False):
    """True when a durable record is a restart victim worth re-entering.

    A graceful drain parks a child (``termination="parked"``); a hard kill
    (SIGKILL, crash, deadline exit) leaves it ``running`` or flipped to
    ``interrupted`` by ``reconcile_orphans``. Both shapes describe the same
    thing — a child a restart stopped mid-work whose record keeps its goal
    and history — so survival treats them alike, exactly as a normal session
    turn resumes from its checkpoint after either kind of stop.

    A still-``running`` record counts only when ``running=True`` (the
    collect() door, where no live entry exists): a live child's record also
    reads ``running``, and the boot sweep must never re-enter it — at boot
    ``reconcile_orphans`` has already flipped true orphans to
    ``interrupted`` before the sweep runs.
    """
    if not isinstance(rec, dict):
        return False
    if rec.get("termination") == "parked":
        return True
    if rec.get("status") == "interrupted":
        return True
    return bool(running) and rec.get("status") == "running"


def _resume_record(rec, timeout_s=None):
    """Re-enter ONE restart-stopped child through the ``resume()`` door.

    The ONE survival door (2026-12-31): the boot sweep and a parent's
    ``collect()`` both come here, so a child is re-entered identically no
    matter which notices first — claim-once (``_RESUME_CLAIMED``) plus the
    live ``_running`` entry stop a duplicate spawn. Returns the resume()
    result dict (``run_id`` set on success), or None when the child is
    already live / claimed / has no goal. Never raises.
    """
    sid = str((rec or {}).get("id") or "").strip()
    goal = str((rec or {}).get("goal") or "").strip()
    if not sid or not goal:
        return None
    with _lock:
        if sid in _running or sid in _RESUME_CLAIMED:
            return None
        _RESUME_CLAIMED.add(sid)
    _keep_claim = False
    try:
        _box = {}

        def _do_resume():
            try:
                _box["res"] = resume(
                    sid, goal, parent_run_id=rec.get("parent"),
                    max_steps=rec.get("max_steps"), model=rec.get("model"),
                    role=rec.get("role"), session=rec.get("session"),
                    worktree=rec.get("worktree"))
            except Exception as e:  # noqa: BLE001
                _box["err"] = e

        _th = threading.Thread(target=_do_resume, daemon=True)
        _th.start()
        # None = wait forever; 0 = do not wait at all (review 2026-12-31:
        # collect(timeout=0) must time out, not hang on the resume).
        try:
            _join_s = None if timeout_s is None else max(0.0, float(timeout_s))
        except (TypeError, ValueError):
            _join_s = None
        _th.join(_join_s)
        if _th.is_alive():
            # Keep the claim until the thread actually finishes: releasing
            # it now would let a second sweep/collect spawn the same child
            # while this resume is still in flight (review 2026-12-31).
            def _release_when_done():
                _th.join()
                with _lock:
                    _RESUME_CLAIMED.discard(sid)

            threading.Thread(target=_release_when_done, daemon=True).start()
            _keep_claim = True
            return {"subagent_id": None, "run_id": None, "goal": goal,
                    "error": "resume timeout"}
        if "err" in _box:
            return {"subagent_id": None, "run_id": None, "goal": goal,
                    "error": str(_box["err"])[:200]}
        return _box.get("res")
    except Exception as e:  # noqa: BLE001 — survival must never break a caller
        return {"subagent_id": None, "run_id": None, "goal": goal,
                "error": str(e)[:200]}
    finally:
        if not _keep_claim:
            with _lock:
                _RESUME_CLAIMED.discard(sid)


def resume_parked(before=None, max_n=3, background=False, on_done=None, timeout_s=10):
    """Resume the subagent runs a harness restart PARKED (2026-12-29).

    A shutdown park ends a run `done` with `termination="parked"` and the record
    keeps its history — but nothing re-entered it after boot, so the parent was
    told the child was interrupted and the work was dropped (measured: three
    children of one session died this way). This sweep is the missing half: at
    BOOT it re-enters each parked child through the SAME `resume()` door a caller
    uses, with the record's own goal (the brief it was given), its parent, model,
    role and worktree. Bounded (`max_n`) and fail-open — a resume that cannot
    start is reported, never raised.

    `before` bounds the sweep to records created before that timestamp so a run
    parked by THIS boot is never re-entered. Returns {resumed, skipped}.
    """
    # Finding 2/3: explicit None (not `or`) so a configured 0 disables the
    # sweep; background=True runs off the boot path in a daemon thread.
    try:
        _max = 3 if max_n is None else int(max_n)
    except (TypeError, ValueError):
        _max = 0
    if _max <= 0:
        return {"resumed": [], "skipped": []}
    if background:
        def _sweep_bg():
            try:
                _r = resume_parked(before=before, max_n=_max, background=False,
                                   timeout_s=timeout_s)
            except Exception as e:  # noqa: BLE001
                _r = {"resumed": [], "skipped": [{"id": "", "why": str(e)[:200]}]}
            if on_done is not None:
                try:
                    on_done(_r)
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=_sweep_bg, daemon=True,
                         name="resume-parked-sweep").start()
        return {"resumed": [], "skipped": [], "background": True}
    out = {"resumed": [], "skipped": []}
    try:
        if not os.path.isdir(SUBAGENT_DIR):
            return out
        cut = None
        try:
            cut = float(before) if before is not None else None
        except (TypeError, ValueError):
            cut = None
        for fn in sorted(os.listdir(SUBAGENT_DIR)):
            if len(out["resumed"]) >= _max:
                break
            if not fn.endswith(".json"):
                continue
            try:
                from longrun.util.fswrite import read_json
                rec = read_json(os.path.join(SUBAGENT_DIR, fn), None)
            except Exception:  # noqa: BLE001 — unreadable is not ours to resume
                continue
            if not _resumable(rec):
                continue
            if cut is not None:
                try:
                    if float(rec.get("created") or 0) >= cut:
                        continue
                except (TypeError, ValueError):
                    pass
            sid = str(rec.get("id") or "").strip()
            goal = str(rec.get("goal") or "").strip()
            if not sid or not goal:
                out["skipped"].append({"id": sid, "why": "no id/goal in the record"})
                continue
            # 2026-12-31: the ONE survival door — same claim-once re-entry a
            # parent's collect() uses, so sweep and collect can never spawn
            # the same child twice.
            res = _resume_record(rec, timeout_s=timeout_s)
            if res is None:
                continue
            if isinstance(res, dict) and res.get("run_id"):
                out["resumed"].append({"id": sid, "run_id": res.get("run_id")})
            else:
                out["skipped"].append({"id": sid,
                                       "why": str((res or {}).get("error") or "resume refused")[:200]})
    except Exception:  # noqa: BLE001 — boot must never fail on a sweep
        pass
    return out


def _repair_once(entry, errors, timeout):
    """One sibling repair run for a schema-violating result (M1).

    The repair is a NEW sibling run (same parent, same depth — not a child) whose
    goal is the retry message plus the original task; it carries NO schema, so it
    can never repair-recurse. Returns the repair's collect dict, or None when the
    repair itself could not complete (the original invalid result then stands —
    a run never fails for schema).
    """
    try:
        rep_goal = (_structured.retry_message(errors)
                    + "\n\nOriginal task (the OUTPUT CONTRACT above still applies):\n"
                    + str(entry.get("goal") or ""))
        st = entry.get("state")
        rep = spawn(rep_goal, parent_run_id=entry.get("parent_run_id"),
                    max_steps=entry.get("max_steps") or default_steps(),
                    model=entry.get("model"),
                    depth=_DEPTH.get(st.id, 0) if st is not None else 0,
                    role=entry.get("role"),
                    worktree=entry.get("worktree"))
        if not rep.get("subagent_id"):
            return None
        got = collect(rep.get("subagent_id"), timeout=timeout)
        return got if got and got.get("ok") else None
    except Exception:  # noqa: BLE001 — repair is best-effort
        return None


def collect(subagent_id, timeout=None, parent_session_id=None):
    """Wait for a subagent to finish and return the result.

    If timeout is None, blocks indefinitely (the main agent loop has a
    max_steps counter, so this is bounded in practice).

    `parent_session_id` (b37ecbf39d16): when the chat caller passes its
    session id, the wait is STEER-AWARE — it polls in slices and, on a
    pending steer for that session, returns
    {"ok": False, "steer_pending": True, ...} WITHOUT popping `_running`,
    so the child keeps running and stays collectable while the parent acts
    on the steer. Without it, the wait/timeout behaviour is unchanged.

    Returns: {"ok": bool, "result": ..., "trace": [...], "summary": str}
    """
    with _lock:
        entry = _running.get(subagent_id)
    if entry is None:
        # JAG-533/SJ: the run may have finished in a PREVIOUS process (a restart
        # dropped `_running`). Serve the durable record instead of "not found",
        # so a Session Job's dependency can still read its input after a restart.
        rec = load_record(subagent_id)
        # 2026-12-14 (D): serve EVERY durable record with a status — including
        # one still "running" (its entry is gone from `_running`, so the
        # child's process died mid-run: a restart took it) and one already
        # flipped to "interrupted" by the boot sweep. The parent gets a
        # structured failure naming the interruption — never "not found" for
        # work that actually started (the JAG-533 phantom-absence shape).
        if rec and rec.get("status") is not None:
            # 2026-12-31 (operator: subagents shall survive restarts like
            # normal agents): a restart-stopped child (parked by a drain, or
            # hard-killed and flipped to "interrupted"/left "running") is
            # RE-ENTERED here through the same door the boot sweep uses —
            # the sweep runs in the background AFTER parent turns resume, so
            # without this a parent collecting first read the stale parked
            # record and reported FAILED for work that was resumable. A
            # refused/claimed resume falls through to the honest disk answer
            # below. Never "not found" for work that started.
            if _resumable(rec, running=True):
                # Bound the re-entry by collect's own timeout (review
                # 2026-12-31): a hung resume must not hang the collector.
                _rt = None
                if timeout is not None:
                    try:
                        _rt = max(0.0, float(timeout))
                    except (TypeError, ValueError):
                        _rt = None
                _res = _resume_record(rec, timeout_s=_rt)
                if isinstance(_res, dict) and _res.get("run_id"):
                    with _lock:
                        entry = _running.get(subagent_id)
                    if entry is not None:
                        # Re-enter collect(): the live entry now exists, so
                        # it waits on the resumed child and returns its real
                        # result, exactly as if no restart had happened.
                        return collect(subagent_id, timeout=timeout,
                                       parent_session_id=parent_session_id)
                    else:
                        # Spawned but not yet registered (or a stub): serve
                        # the fresh durable record it just wrote.
                        rec = load_record(subagent_id) or rec
                # else: refused/claimed — the disk answer below stands.
            _fschema = rec.get("output_schema")
            _fvalid, _ferrs = None, []
            if _fschema is not None:
                _, _ferrs = _structured.validate_text(
                    str(rec.get("summary") or ""), _fschema)
                _fvalid = not _ferrs
            # M8b1: from-disk now carries the capped transcript (`trace` in the
            # record since 2026-12-12), so execution-anchored predicates read
            # it instead of evaluating against nothing. Same shape.
            _ftrace = rec.get("trace") or []
            _facc = _acceptance.check_predicates(
                rec.get("acceptance_criteria") or [], _ftrace)
            # 3e8386539bc2: replay the SAME honest verdict as the live path, so a child
            # recovered from disk after a restart is never called ok when it was
            # truncated (its `status` is "done" but its `termination` is not).
            _fok, _ferr = _verdict(rec, rec.get("worktree"))
            if rec.get("status") in ("running", "interrupted"):
                # D: the child never delivered — name the restart honestly
                # instead of a bare verdict with an empty reason.
                _fok = False
                _ferr = str(rec.get("error") or _ferr
                            or "subagent interrupted: harness restart killed "
                               "the child mid-run")
            return {"ok": _fok, "status": rec.get("status"),
                    "error": str(rec.get("error") or _ferr)[:500],
                    "result": dict(rec), "trace": _ftrace,
                    # 2026-12-30: the same goal VERDICT a live collect returns, so
                    # a parent replaying a finished goal_mode child from disk after
                    # a restart reads the same shape (no polling, one store).
                    "goal": rec.get("goal_verdict"),
                    "summary": str(rec.get("summary") or ""),
                    "steps": rec.get("steps") or 0,
                    "subagent_id": subagent_id, "from_disk": True,
                    "schema_valid": _fvalid, "schema_errors": _ferrs,
                    "schema_retries": 0,
                    "acceptance": _facc,
                    "acceptance_ok": _acceptance.all_hold(_facc)}
        return {"ok": False, "error": "subagent %r not found" % subagent_id,
                "schema_valid": None, "schema_errors": [], "schema_retries": 0}
    # b37ecbf39d16 (autodebug 20261229-1830): steer-aware wait. The chat loop
    # drains steers only at a step boundary, so one unbounded wait made a
    # typed steer invisible until the child finished (measured 49 s late).
    # Wait in slices; on a pending steer for the PARENT session return
    # steer_pending WITHOUT popping `_running` — the child keeps running and
    # stays collectable, and the caller acts on the steer now. No parent
    # session (swarm/api/repair callers) -> timeout semantics unchanged.
    _deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
    while True:
        if entry["done"].is_set():
            break
        if parent_session_id:
            try:
                from longrun.util import steering as _steering
                _pending = _steering.has_steer(parent_session_id)
            except Exception:  # noqa: BLE001 — a steer check must never break the wait
                _pending = False
            if _pending:
                return {"ok": False, "steer_pending": True, "subagent_id": subagent_id,
                        "error": "steer pending — child still running",
                        "schema_valid": None, "schema_errors": [], "schema_retries": 0}
        _slice = 0.5
        if _deadline is not None:
            _remain = _deadline - time.monotonic()
            if _remain <= 0:
                return {"ok": False, "error": "subagent timeout", "subagent_id": subagent_id,
                        "schema_valid": None, "schema_errors": [], "schema_retries": 0}
            _slice = min(_slice, _remain)
        entry["done"].wait(timeout=_slice)
    # JAG-431r4b: pop the finished entry — _running/_DEPTH kept every completed
    # subagent forever (status() listed dead runs; both dicts grew unboundedly).
    with _lock:
        done_entry = _running.pop(subagent_id, None)
        if done_entry is not None:
            st = done_entry.get("state")
            if st is not None:
                _DEPTH.pop(st.id, None)
    result = entry["result"] or {}
    summary = result.get("summary", "")
    # M1: validate a schema-bound result; exactly one sibling repair turn.
    # No schema -> untouched shape plus null markers. A run never fails
    # for schema: the raw text stands with schema_valid False.
    schema = entry.get("output_schema")
    schema_valid, schema_errors, schema_retries = None, [], 0
    if schema is not None:
        _, schema_errors = _structured.validate_text(str(summary or ""), schema)
        schema_valid = not schema_errors
        if not schema_valid and not entry.get("schema_retries"):
            entry["schema_retries"] = 1
            schema_retries = 1
            rep = _repair_once(entry, schema_errors, timeout)
            if rep is not None:
                result = rep.get("result") or result
                summary = rep.get("summary", summary)
                _, schema_errors = _structured.validate_text(
                    str(summary or ""), schema)
                schema_valid = not schema_errors
    parent_run_id = entry.get("parent_run_id")
    # M8b1: acceptance verdict — evaluated in code against the child's trace,
    # attached like M1's schema verdict. Never fatal: a violated claim marks
    # the result UNVERIFIED, it never fails the run.
    criteria = entry.get("acceptance_criteria") or []
    acceptance = _acceptance.check_predicates(criteria, result.get("trace") or [])
    acceptance_ok = _acceptance.all_hold(acceptance)
    if parent_run_id and summary:
        try:
            graph = taskgraph.load(parent_run_id)
            child_run_id = entry.get("state").id if entry.get("state") else None
            if graph and child_run_id:
                for n in graph.get("nodes", []):
                    if n.get("child_run_id") == child_run_id:
                        taskgraph.update_node(
                            graph, n["id"],
                            evidence="[subagent] " + str(summary)[:400])
                        break
        except Exception:  # noqa: BLE001 — evidence annotation is advisory; the verdict returned below is the outcome
            pass
    # 3e8386539bc2: the LIVE verdict too — `status == "done"` alone called a child cut by
    # its step budget (or aborted) a success, and the caller then closed the
    # delegated step on a truncation (verified live on sub_5a7b03906a.json).
    _ok, _err = _verdict(result)
    # 2026-12-30 (review): the goal VERDICT read and the ok override belong to a
    # goal_mode child ONLY. A plain-brief child whose goal record was set later
    # (via the `goal` action) must collect EXACTLY as before — the flag's promise
    # is that WITHOUT it the behaviour is unchanged.
    _gmf = entry.get("goal_mode_failed")
    _gv = None
    if entry.get("goal_mode") or _gmf:
        if _gmf:
            # NEVER a silent downgrade: the parent learns the durable goal was
            # asked for and could NOT be started.
            _ok = False
            _err = _gmf
        # 2026-12-31 (review): resolve the run id from the durable record first and
        # only then from the state — GUARDED for both an object and a dict (a
        # disk-replayed state is a dict; a bare `.id` raised AttributeError).
        _grun = None
        try:
            _grun = ((load_record(subagent_id) or {}).get("run_id")
                     or entry.get("run_id"))
        except Exception:  # noqa: BLE001 — a record read never breaks collect
            _grun = None
        if not _grun:
            _st = entry.get("state")
            _grun = (_st.get("id") if isinstance(_st, dict)
                     else getattr(_st, "id", None))
        _gv = _goal_verdict(_grun)
        if _gv is None and not _gmf:
            # 2026-12-31 (review): a goal_mode child whose verdict cannot be read
            # is NOT a success — `None` used to read as "no goal" and returned
            # ok=True, a silent success on an unverified goal.
            _ok = False
            _err = ((_err + "; ") if _err else "") + \
                   "goal verdict unreadable for this goal_mode child"
        if _gv and not _gv.get("verified"):
            # An unverified goal is NOT a delivered success, whatever it ended on.
            _ok = False
            _gm = _gv.get("missing")
            _gm = ([str(m) for m in _gm[:6]] if isinstance(_gm, list)
                   else ([str(_gm)] if _gm else []))
            _err = _err or ("goal not verified: " + "; ".join(_gm)[:300])
    return {
        "ok": _ok, "goal": _gv,
        "goal_mode": bool(entry.get("goal_mode")),
        "goal_mode_requested": bool(entry.get("goal_mode_requested")),
        "goal_mode_failed": _gmf or None,
        # 2026-12-31: the PREVIOUS attempt's goal was closed by this resume —
        # named on the result so the parent sees no orphan is left active.
        "goal_superseded": entry.get("goal_superseded") or None,
        "status": result.get("status"),
        "error": str(result.get("error") or _err)[:500],
        "result": result,
        "trace": result.get("trace", []),
        "summary": summary,
        "steps": len(result.get("trace", [])),
        "subagent_id": subagent_id,
        "schema_valid": schema_valid,
        "schema_errors": schema_errors,
        "schema_retries": schema_retries,
        "acceptance": acceptance,
        "acceptance_ok": acceptance_ok,
    }


def control(subagent_id, action):
    """Pause, resume or abort ONE live subagent run, by its subagent id.

    The run engine already owns pause/resume/abort (`api_v02.run_control`) and
    honours them at every step; this is the missing ADDRESS: a subagent id is
    not a run id, so the record is what maps one to the other. A subagent that
    already finished is NOT an error to retry — the caller is told the run is
    gone, because a dead run cannot be paused.
    """
    act = str(action or "").strip().lower()
    if act not in ("pause", "resume", "abort"):
        return {"ok": False, "subagent_id": subagent_id,
                "error": "action must be pause|resume|abort"}
    rec = load_record(subagent_id) or {}
    rid = rec.get("run_id")
    if not rid:
        return {"ok": False, "subagent_id": subagent_id,
                "error": "unknown subagent id"}
    from longrun.core import api_v02 as _api
    st = _api.run_control(rid, act)
    if st is None:
        return {"ok": False, "subagent_id": subagent_id, "run_id": rid,
                "error": "run not live (finished or gone): %s" % act}
    return {"ok": True, "subagent_id": subagent_id, "run_id": rid,
            "action": act, "status": st.status}


def steer(subagent_id, text):
    """Redirect ONE live subagent at its next step — via the RUN's inbox.

    W5 (orchestrator protocol, point 5): the steer is addressed to the child's
    RUN, not to a bound session, so a session-LESS subagent IS steerable (the
    pre-W5 version refused such a child). The run drains its inbox at every step
    boundary (`api_v02._drain_run_inbox`).
    """
    rec = load_record(subagent_id) or {}
    rid = rec.get("run_id")
    if not rid:
        return {"ok": False, "subagent_id": subagent_id,
                "error": "unknown subagent id"}
    from longrun.core import api_v02 as _api
    res = _api.run_steer(rid, str(text or ""))
    out = dict(res or {})
    out["subagent_id"] = subagent_id
    return out


def authority_parent(run_id):
    """The run/session a subagent RUN id answers to, or "" when it is not a child.

    2026-12-11 (measured live, job J179): a child's tool calls are gated with the
    CHILD's `run_id` — which is `run_<hex>` (the RunState id), not the `sub_…`
    record id — so a resolver keyed on `sub_` alone still let the parent's
    authority be erased (`delegate.status` → exit 126). This is the ONE lookup
    every gate uses: the live `_AUTH`/`_running` maps first (the child is
    running NOW and its record may lag), then the durable record.
    """
    rid = str(run_id or "").strip()
    if not rid:
        return ""
    with _lock:
        a = _AUTH.get(rid)
        if isinstance(a, dict) and a.get("parent"):
            return str(a["parent"])
        for e in list(_running.values()):
            st = (e or {}).get("state")
            if st is not None and str(getattr(st, "id", "") or "") == rid:
                return str(e.get("parent_run_id") or "")
    if not rid.startswith(("run_", "sub_")):
        return ""
    if rid.startswith("sub_"):
        rec = load_record(rid) or {}
        return str(rec.get("parent") or "")
    # a run id has no record of its own: find the child whose record names it.
    try:
        for fn in os.listdir(SUBAGENT_DIR):
            if not fn.endswith(".json"):
                continue
            rec = load_record(fn[:-5]) or {}
            if str(rec.get("run_id") or "") == rid:
                return str(rec.get("parent") or "")
    except OSError:
        pass
    return ""


def children_of(parent_run_id):
    """The durable children of one parent session, newest first — for the prompt.

    Each entry names the `subagent_id` a caller passes to RECALL the child
    (keeping its thread) — the parent cannot remember an id it was never shown.
    Bounded, never raises, and empty for an unknown parent.
    """
    out = []
    try:
        if not parent_run_id or not os.path.isdir(SUBAGENT_DIR):
            return out
        from longrun.util.fswrite import read_json
        for fn in os.listdir(SUBAGENT_DIR):
            if not fn.endswith(".json"):
                continue
            try:
                rec = read_json(os.path.join(SUBAGENT_DIR, fn), None) or {}
            except Exception:  # noqa: BLE001 — one unreadable record is not fatal
                continue
            if rec.get("parent") != parent_run_id:
                continue
            out.append({"id": rec.get("id"),
                        "goal": str(rec.get("goal") or "")[:120],
                        "status": rec.get("status"),
                        "created": rec.get("created") or 0})
        out.sort(key=lambda x: x.get("created") or 0, reverse=True)
    except Exception:  # noqa: BLE001 — a prompt nicety must never break a turn
        return []
    return out


def status(subagent_id=None):
    """List running / recent subagents, or one by id."""
    with _lock:
        if subagent_id:
            e = _running.get(subagent_id)
            if not e:
                # JAG-533/SJ: fall back to the durable record (post-restart).
                rec = load_record(subagent_id)
                if not rec:
                    return None
                return {
                    "id": rec.get("id"),
                    # 2026-12-13 (subagent diff parity): the replay needs the journal
                    # scope — child edits are journaled under the CHILD run id, not
                    # the parent session. The card already knows it live
                    # (`args.run_id`); expose it here so a reload resolves the SAME
                    # diff without guessing.
                    "run_id": rec.get("run_id"),
                    # 2026-12-09 (operator: the subagent surface shows neither the
                    # aim nor the reply): the durable record HAS both — `goal` is
                    # the brief the child was given and `summary` is what it
                    # answered. The reader used to cut the aim at 120 chars and
                    # drop the reply entirely, so a panel fed from here could show
                    # neither. `steps` is an INT in the record (not a list), so it
                    # is coerced here, once, instead of at every renderer.
                    "goal": str(rec.get("goal") or ""),
                    "summary": str(rec.get("summary") or ""),
                    "steps": int(rec.get("steps") or 0),
                    "termination": rec.get("termination"),
                    "state": rec.get("status") or "unknown",
                    "done": rec.get("status") not in (None, "running"),
                    "created": rec.get("created"),
                    "from_disk": True,
                    # 2026-12-12 (Trae parity): the card replay reads the
                    # transcript here when the live run is gone (restart).
                    "trace": rec.get("trace") or [],
                }
            # 2026-12-09: same fields as the from-disk branch — the aim in full
            # and the reply when the child has one, so the panel shows the SAME
            # thing live and after a restart. The live entry keeps them under
            # `result` (the durable record flattens them), so read BOTH shapes.
            _res = e.get("result") or {}
            _st = e.get("state")
            return {
                "id": e["id"],
                "run_id": getattr(_st, "id", None),
                "goal": str(e.get("goal") or ""),
                "summary": str(_res.get("summary") or ""),
                "steps": int(_res.get("steps") or len(_res.get("trace") or [])),
                "termination": _res.get("termination"),
                "state": e["state"].status if e["state"] else "unknown",
                "done": e["done"].is_set(),
                "created": e["created"],
                # 2026-12-12 (Trae parity): same transcript as the from-disk
                # branch, so the panel shows the SAME thing live and later.
                "trace": _trace_slice(_res.get("trace")),
            }
        return [{
            "id": e["id"],
            "goal": e["goal"][:80],
            "state": e["state"].status if e["state"] else "unknown",
            "done": e["done"].is_set(),
            "created": e["created"],
        } for e in sorted(_running.values(), key=lambda x: x["created"], reverse=True)]


def _publish_event(run_id, kind, **data):
    try:
        from longrun.core.server import publish
        publish(kind, run_id=run_id, **data)
    except Exception:  # noqa: BLE001 — publish is best-effort; the run result travels via state/return
        pass


def observation_formatter(result, max_chars=1200):
    """Format a subagent result as an agent observation string."""
    if result.get("ok"):
        return ("[subagent] status=%s summary=%s steps=%d trace_bytes=%d"
                % (result.get("status"), result.get("summary", "")[:160],
                   result.get("steps"), len(json.dumps(result.get("trace", [])))))
    return "[subagent] ERROR: %s" % result.get("error", "unknown")
