#!/usr/bin/env python3
"""Matrix self-evolution engine — checkpoints, local Git, dynamic tools and prompt hooks.

Implements the mutable Matrix half of the Nucleous/Matrix architecture:
  - 3 atomic checkpoint slots (`slot_1`, `slot_2`, `slot_3`) in `.Matrix/checkpoints/`
  - Local Git repository in `src/Matrix/.git` (zero token needed, capped at 20
    commits); `src/Matrix/` is ignored by the Longrun checkout, so the IDE shows
    Matrix as its own repository and the two histories never mix
  - Scratch test runner & isolated venv in `.Matrix/trash/` and `.Matrix/venv`
  - Fail-open dynamic tool discovery from `src/Matrix/tools/<name>.py`
  - Hardcoded Matrix system prompt instructions + `.Matrix/rules/*.md` addenda hook
  - Optional shadow WebUI (`src/Matrix/webui/index.html`) with automatic fallback to Nucleous

The harness restart (ticket + session continuation) lives in `core/restart.py`:
it is a harness lifecycle action, not a Matrix artifact operation (2026-11-15).
"""
import glob
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback

from longrun.tools import matrix_guard
from longrun.util.fswrite import read_json, write_json
from longrun.util import paths
from longrun.util.paths import REPO_ROOT as REPO

SLOT_IDS = (1, 2, 3)
MAX_GIT_COMMITS = 20
HOOK_SUBPACKAGES = (
    "agent", "core", "integrations", "interop", "memory",
    "model", "orbit", "orchestrate", "plan", "research", "util"
)
_LOCK = threading.RLock()
# Dynamic code is untrusted: a module that calls sys.exit() or raises SystemExit
# must be isolated like any other import failure. KeyboardInterrupt still stops
# the operator's turn, because it is deliberate.
_ISOLATED = (Exception, SystemExit)
_LEARNING_KINDS = {"matrix_tool": "tool", "matrix_hook": "hook",
                   "matrix_module": "module", "matrix_skill": "skill",
                   "matrix_rule": "rule"}
_TOOL_CACHE = {}  # {repo_root: {"stamps": {}, "tools": {}, "errors": []}}
# 2026-12-12: promoted Nucleous tools are cached by file stamps exactly like the
# Matrix tools above. Without this every call RE-EXECUTED all 157 promoted modules
# (measured 2.7 s cold, 0.2 s warm per call), and `/api/status` — polled by the
# WebUI every 5 s — calls `registry.catalog()` which discovers them again. That one
# omission made the whole single-GIL server slow and the WebUI sluggish.
_PROMOTED_CACHE = {}  # {pdir: {"stamps": {}, "tools": {}, "errors": []}}
_HOOK_CACHE = {}  # {repo_root: {"stamps": {}, "modules": {}, "errors": [], "runtime_errors": []}}
_ENABLED_OVERRIDE = None  # None = read from config approvals.matrix_enabled (default True)


def is_enabled():
    """True when the live Matrix zone (`src/Matrix` & `.Matrix`) is active."""
    if _ENABLED_OVERRIDE is not None:
        return bool(_ENABLED_OVERRIDE)
    try:
        from longrun.tools import registry
        ap = (registry.load_config().get("approvals") or {})
        return bool(ap.get("matrix_enabled", True))
    except Exception:  # noqa: BLE001
        return True


def set_enabled(enabled):
    """Enable or disable all live `src/Matrix` and `.Matrix` effects immediately without restart."""
    global _ENABLED_OVERRIDE
    val = bool(enabled)
    _ENABLED_OVERRIDE = val
    try:
        from longrun.tools import registry
        cfg = registry.load_config()
        cfg.setdefault("approvals", {})["matrix_enabled"] = val
        registry.save_config(cfg)
        registry.load_config(reload=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.memory import skills
        skills.list_skills(reload=True)
    except Exception:  # noqa: BLE001
        pass
    _ledger("matrix.toggle", enabled=val)
    return {"ok": True, "enabled": val}


def set_enabled_override(val):
    """Set the in-memory Matrix enable override WITHOUT persisting.

    The caller owns the config write (the approvals panel builds the document and
    saves it itself); this only makes `is_enabled()` reflect the new value at once.
    `None` clears the override so the config value is read again.
    """
    global _ENABLED_OVERRIDE
    _ENABLED_OVERRIDE = None if val is None else bool(val)

MATRIX_SYSTEM_PROMPT = (
    "## Matrix Self-Evolution (Nucleous vs. Matrix)\n"
    "- **NUCLEOUS (Immutable):** `src/longrun/**`, `webui/**`, `config/**`, `tests/**`, "
    "`~/.longrun/config/Global_rules.md`, `<repo>/AGENTS.md`, `<workspace>/.longrun/rules/**`, "
    "are hard-protected (`NUCLEOUS_PROTECTED`). Import them freely; never edit them "
    "IN PLACE — to CHANGE one, use the `evolve` worktree (Self-Evolution block).\n"
    "- **MATRIX:** code in `src/Matrix/`, runtime in `matrix.status.matrix_dot` (default "
    "`~/.longrun/matrix`; `.Matrix/` legacy). The %d hook subpackages (%s) are "
    "live-hooked via `src/Matrix/<subpkg>/hooks.py` (`matrix.call_hook`, fail-open); `tools`, "
    "`webui`, `skill`, `rule` are artifact surfaces, not hooks — `matrix.seams` gives every contract and "
    "`matrix.scaffold` (`kind` in `tool|hook|module|skill|rule|webui`) a compliant skeleton.\n"
    "- **A new tool is ALWAYS `<namespace>.<subtool>`:** `src/Matrix/tools/<namespace>.py` with "
    "`TOOL_SCHEMAS` + `def execute(args, run_id=None, subtool=None) -> dict:`, or `matrix.scaffold` "
    "(`kind='tool'`). A plain un-namespaced name is refused.\n"
    "- **Lifecycle:** test in `<matrix dir>/trash/` (`matrix.test`), check with `matrix.verify_target`, promote with "
    "`matrix.promote_to_nucleous`; `matrix.remove` deletes file, bytecode, module, "
    "cache, overlay and record, then hot-reloads. "
    "`matrix.checkpoint_save` (slots 1..3), `matrix.git_commit` (max 20; once "
    "`matrix.test` green), `matrix.git_push` (approval, never automatic), `matrix.hotload`, "
    "`matrix.enable`/`matrix.disable`. A promoted Nucleous change needs `harness.restart`."
) % (len(HOOK_SUBPACKAGES), ", ".join("`%s`" % _s for _s in HOOK_SUBPACKAGES))


def roots(repo_root=None):
    return matrix_guard.roots(repo_root)


def _drop_bytecode(root):
    """Remove `__pycache__` under a Matrix root before code is loaded or proven.

    EV-19: CPython validates a `.pyc` against (source mtime in SECONDS, source
    size). A module rewritten inside the same second with the same size keeps
    executing the OLD bytecode — so a hot load (or a generated proof) could attest
    bytes it never ran. The Matrix zone is rewritten continuously, so its caches
    are deleted before every load/verify instead of being trusted.
    """
    try:
        for dirpath, dirnames, _files in os.walk(root):
            if ".git" in dirnames:
                dirnames.remove(".git")  # the repo lives in-tree; never walk its objects
            if "__pycache__" in dirnames:
                shutil.rmtree(os.path.join(dirpath, "__pycache__"),
                              ignore_errors=True)
                dirnames.remove("__pycache__")
    except OSError:
        pass


def _drop_bytecode_file(path):
    """Delete the cached bytecode of ONE source file (honours `sys.pycache_prefix`).

    The same EV-19 stale-cache trap in the in-process path: a module rewritten in
    the same second with the same size would otherwise be executed from its `.pyc`.
    """
    try:
        cache = importlib.util.cache_from_source(path)
    except (NotImplementedError, ValueError):
        return
    try:
        if os.path.isfile(cache):
            os.remove(cache)
    except OSError:
        pass


def _ledger(kind, **fields):
    try:
        from longrun.util import improve
        improve.ledger_add(kind, origin="matrix", **fields)
    except Exception:  # noqa: BLE001
        pass


def _publish_tools_changed(action, name):
    """Fan out `tools.changed` so the WebUI tools panel refreshes itself.

    Q1: a scaffolded Matrix tool never appeared in Settings > Tools until a
    manual reload — only `matrix.remove` published (via the API layer). Best
    effort: a missing server must never break a matrix operation.
    """
    try:
        from longrun.core import server as _srv
        _srv.publish("tools.changed", action=action, name=name)
    except Exception:  # noqa: BLE001 — the event must never break the operation
        pass


def _format_matrix_error(exc, target_file=None):
    """Extract exact 1-based line number (`line`) and offending source line (`code_line`) from an exception."""
    lineno = getattr(exc, "lineno", None)
    code_line = (getattr(exc, "text", None) or "").strip()
    fname = os.path.basename(str(getattr(exc, "filename", None) or target_file or ""))
    tb_frames = traceback.extract_tb(getattr(exc, "__traceback__", None))
    if tb_frames:
        chosen = tb_frames[-1]
        if target_file:
            t_norm = os.path.normcase(os.path.abspath(target_file))
            for fr in reversed(tb_frames):
                if os.path.normcase(os.path.abspath(fr.filename)) == t_norm:
                    chosen = fr
                    break
        if lineno is None:
            lineno = chosen.lineno
        if not code_line:
            code_line = (chosen.line or "").strip()
        if not fname:
            fname = os.path.basename(chosen.filename)
    loc = ("%s:line %d" % (fname or "matrix", int(lineno))) if lineno else (fname or "matrix")
    msg = "%s at %s: %s" % (type(exc).__name__, loc, exc)
    if code_line:
        msg += " [code: %s]" % code_line[:120]
    return {
        "error": msg,
        "line": int(lineno) if lineno is not None else None,
        "code_line": code_line[:200],
        "traceback": traceback.format_exc()[-1000:],
    }


def _verified_store_path(repo_root=None):
    """Where the pre-promotion test RECORD lives.

    It is the harness's OWN record of what it tested, so it must sit where the
    agent cannot rewrite it: a gate whose evidence the agent controls is
    worthless. In production (no `repo_root`) it lives in the improvement RECORD
    dir, already denied by every door (`matrix_guard._store_targets` +
    the `config/tools.yaml` shell/fs rules) — the same home as the audit ledger.

    Bug hunt 2026-11-23 (F-001): it used to live in the Matrix RUNTIME dir
    (`~/.longrun/matrix`, i.e. `mdot`), which the agent IS allowed to write, so a
    `verified_targets.json` forged with an artifact's sha made `verify_target`
    bless code that was never tested and `promote_to_nucleous` import it into
    Nucleous. An explicit `repo_root` (tests) keeps the record under the fixture.
    """
    if repo_root is not None:
        _root, _msrc, mdot = roots(repo_root)
        os.makedirs(mdot, exist_ok=True)
        return os.path.join(mdot, "verified_targets.json")
    d = os.path.join(paths.IMPROVEMENT_DIR, "matrix")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "verified_targets.json")


def _file_sha256(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def _skill_dir(name, mdot):
    """The skill FOLDER for a name — `create` and `remove` share this ONE rule (43d9654c1039).

    `create` sanitised the name (`my skill` -> `my-skill`) while `remove` used it
    verbatim, so a skill with a space in its name could be created and NEVER
    removed. One helper, both callers.
    """
    s = re.sub(r"[^a-zA-Z0-9_-]", "-", str(name or "").strip()).strip("-")
    return os.path.join(mdot, "skills", s) if s else ""


def _rule_file(name, mdot):
    """The rule FILE for a name — `.md` appended once, directories stripped (43d9654c1039)."""
    base = os.path.basename(str(name or "").strip().replace("\\", "/"))
    if not base:
        return ""
    if not base.endswith(".md"):
        base += ".md"
    return os.path.join(mdot, "rules", base)


def resolve_target_path(kind, name, repo_root=None):
    _root, msrc, mdot = roots(repo_root)
    k = str(kind or "tool").strip().lower()
    nm = str(name or "").strip().replace("\\", "/").strip("/")
    # Traversal/absolute targets are refused for EVERY kind. Promotion and the
    # learned-artifact path used the resolved path directly, so a crafted name
    # could reach outside the Matrix zone.
    if os.path.isabs(str(name or "")) or ".." in [p for p in nm.split("/") if p]:
        return k, nm, ""
    if k == "tool":
        if nm.endswith(".py"):
            nm = nm[:-3]
        # A dotted subtool (testing.hello) lives in the namespace module
        # (tools/testing.py) — the scaffold contract. Resolve the PATH by
        # namespace; `nm` stays as-given so verified-record keys match the
        # name the caller used in `matrix.test target=` / `verify_target`.
        ns = nm.split(".")[0] if "." in nm else nm
        return "tool", nm, os.path.join(msrc, "tools", ns + ".py")
    if k == "hook":
        if nm not in HOOK_SUBPACKAGES:
            return "hook", nm, ""
        return "hook", nm, os.path.join(msrc, nm, "hooks.py")
    if k == "module":
        if nm.endswith(".py"):
            nm = nm[:-3]
        nm = nm.replace(".", "/")
        parts = [p for p in nm.split("/") if p and p != ".."]
        if len(parts) < 2 or parts[0] not in HOOK_SUBPACKAGES:
            return "module", nm, ""
        return "module", "/".join(parts), os.path.join(msrc, *parts) + ".py"
    if k == "skill":
        sd = _skill_dir(nm, mdot)
        return "skill", nm, os.path.join(sd, "SKILL.md") if sd else ""
    if k == "rule":
        rf = _rule_file(nm, mdot)
        return "rule", os.path.basename(rf), rf
    if k == "webui":
        # 43d9654c1039: the server serves exactly ONE plugin file (webui_bundle reads
        # `src/Matrix/webui/plugins.js`); scaffolding `<whatever the caller typed>`
        # produced a file nobody ever loads, so the panel stayed "inactive".
        bn = os.path.basename(nm) or "plugins.js"
        return "webui", bn, os.path.join(msrc, "webui", bn)
    return k, nm, ""


def _promoted_tool_path(name, repo_root=None):
    """The Nucleous path of a tool ALREADY promoted out of Matrix, else "".

    2026-12-03 (live `matrix.test target:"tool:skilltemp"` → `ImportError: cannot
    import name 'skilltemp' from 'Matrix.tools'`): promotion is ONE-WAY — it copies
    the tool into `src/longrun/tools/promoted/` and DELETES the Matrix copy. Nothing
    checked that, so testing or promoting an already-promoted tool built a
    `from Matrix.tools import <name>` that could only raise, and the model retried
    on a dead end. The callers now name the real state.
    """
    try:
        root, _msrc, _mdot = roots(repo_root)
        ns = str(name or "").strip().split(".")[0]
        if not ns:
            return ""
        p = os.path.join(root, "src", "longrun", "tools", "promoted", ns + ".py")
        return p if os.path.isfile(p) else ""
    except Exception:  # noqa: BLE001 — a hint must never break the caller
        return ""


def _already_promoted(kind, name, repo_root=None):
    """A clear refusal when a `tool:` target is ALREADY in the Nucleous, else "".

    Returns "" for any other kind, or when the tool is still in Matrix (a normal
    test/promote). The message names the promoted path and the two real options.
    """
    if str(kind or "").strip().lower() != "tool":
        return ""
    _k, nm, fpath = resolve_target_path("tool", name, repo_root)
    if fpath and os.path.isfile(fpath):
        return ""
    prom = _promoted_tool_path(nm, repo_root)
    if not prom:
        return ""
    root, _msrc, _mdot = roots(repo_root)
    return ("tool %r is ALREADY promoted into the Nucleous at %s — there is nothing "
            "to test or promote in Matrix. Use the tool directly, or edit the "
            "promoted copy with fs.edit." % (nm, os.path.relpath(prom, root)))


def _record_verified(kind, name, script_name="", repo_root=None):
    k, nm, fpath = resolve_target_path(kind, name, repo_root)
    if not fpath or not os.path.isfile(fpath):
        return
    sha = _file_sha256(fpath)
    if not sha:
        return
    vp = _verified_store_path(repo_root)
    store = read_json(vp, {})
    if not isinstance(store, dict):
        store = {}
    store["%s:%s" % (k, nm)] = {
        "kind": k,
        "name": nm,
        "sha256": sha,
        "script": script_name,
        "ts": round(time.time(), 3),
    }
    write_json(vp, store)


# ------------------------------------------------ 3-slot atomic checkpoints ---

def _ckpt_dir(repo_root=None):
    _root, _msrc, mdot = roots(repo_root)
    d = os.path.join(mdot, "checkpoints")
    os.makedirs(d, exist_ok=True)
    return d


def _ckpt_index_path(repo_root=None):
    return os.path.join(_ckpt_dir(repo_root), "index.json")


def checkpoint_list(repo_root=None):
    """Return metadata for the 3 checkpoint slots."""
    idx = read_json(_ckpt_index_path(repo_root), {})
    if not isinstance(idx, dict):
        idx = {}
    out = []
    for s in SLOT_IDS:
        key = "slot_%d" % s
        rec = idx.get(key) or {"slot": s, "empty": True}
        out.append(rec)
    return out


def _copy_tree_clean(src, dst):
    if os.path.exists(dst):
        shutil.rmtree(dst, ignore_errors=True)
    if not os.path.isdir(src):
        os.makedirs(dst, exist_ok=True)
        return
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".venv"),
    )


def checkpoint_save(slot, label="", repo_root=None):
    """Save `src/Matrix/`, `.Matrix/rules/`, and `.Matrix/skills/` into slot 1, 2, or 3."""
    try:
        slot_num = int(slot)
    except (TypeError, ValueError):
        return {"ok": False, "error": "slot must be an integer in (1, 2, 3)"}
    if slot_num not in SLOT_IDS:
        return {"ok": False, "error": "invalid slot %d: only 3 slots (1, 2, 3) are available" % slot_num}
    matrix_guard.ensure_layout(repo_root)
    root, msrc, mdot = roots(repo_root)
    cdir = _ckpt_dir(repo_root)
    slot_key = "slot_%d" % slot_num
    sdir = os.path.join(cdir, slot_key)
    with _LOCK:
        try:
            os.makedirs(sdir, exist_ok=True)
            _copy_tree_clean(msrc, os.path.join(sdir, "src_Matrix"))
            _copy_tree_clean(os.path.join(mdot, "rules"), os.path.join(sdir, "dot_rules"))
            _copy_tree_clean(os.path.join(mdot, "skills"), os.path.join(sdir, "dot_skills"))
            _copy_tree_clean(os.path.join(mdot, "docs"), os.path.join(sdir, "dot_docs"))
            idx = read_json(_ckpt_index_path(repo_root), {})
            if not isinstance(idx, dict):
                idx = {}
            meta = {
                "slot": slot_num,
                "empty": False,
                "label": str(label or ("slot %d" % slot_num))[:120],
                "ts": round(time.time(), 3),
            }
            idx[slot_key] = meta
            write_json(_ckpt_index_path(repo_root), idx)
            _ledger("matrix.checkpoint_save", slot=slot_num, label=meta["label"])
            return {"ok": True, **meta}
        except OSError as e:
            return {"ok": False, "error": "checkpoint_save failed: %s" % e}


def _restore_dir_preserving_git(src_snap, target_dir):
    """Restore `target_dir` contents from `src_snap` while keeping `.git` intact."""
    os.makedirs(target_dir, exist_ok=True)
    for name in os.listdir(target_dir):
        if name == ".git":
            continue
        p = os.path.join(target_dir, name)
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                os.remove(p)
            except OSError:
                pass
    if not os.path.isdir(src_snap):
        return
    for name in os.listdir(src_snap):
        if name == ".git":
            continue
        sp = os.path.join(src_snap, name)
        dp = os.path.join(target_dir, name)
        if os.path.isdir(sp):
            shutil.copytree(sp, dp)
        else:
            shutil.copy2(sp, dp)


def checkpoint_rollback(slot, repo_root=None):
    """Atomically restore `src/Matrix/`, `.Matrix/rules/`, and `.Matrix/skills/` from slot 1..3."""
    try:
        slot_num = int(slot)
    except (TypeError, ValueError):
        return {"ok": False, "error": "slot must be an integer in (1, 2, 3)"}
    if slot_num not in SLOT_IDS:
        return {"ok": False, "error": "invalid slot %d: must be 1, 2, or 3" % slot_num}
    root, msrc, mdot = roots(repo_root)
    slot_key = "slot_%d" % slot_num
    sdir = os.path.join(_ckpt_dir(repo_root), slot_key)
    if not os.path.isdir(os.path.join(sdir, "src_Matrix")):
        return {"ok": False, "error": "checkpoint slot %d is empty" % slot_num}
    with _LOCK:
        try:
            _restore_dir_preserving_git(os.path.join(sdir, "src_Matrix"), msrc)
            _restore_dir_preserving_git(os.path.join(sdir, "dot_rules"), os.path.join(mdot, "rules"))
            _restore_dir_preserving_git(os.path.join(sdir, "dot_skills"), os.path.join(mdot, "skills"))
            if os.path.isdir(os.path.join(sdir, "dot_docs")):
                _restore_dir_preserving_git(os.path.join(sdir, "dot_docs"), os.path.join(mdot, "docs"))
            hl = hotload(repo_root)
            _ledger("matrix.checkpoint_rollback", slot=slot_num)
            return {"ok": True, "slot": slot_num, "hotload": hl}
        except OSError as e:
            return {"ok": False, "error": "checkpoint_rollback failed: %s" % e}


# ----------------------------------------- local Git repo (20-commit cap) -----

def _git_paths(repo_root=None):
    _root, msrc, mdot = roots(repo_root)
    # The Matrix repository is IN-TREE (`src/Matrix/.git`) on purpose: the IDE
    # detects it as its own repository next to the Longrun checkout, and the
    # checkout ignores `src/Matrix/` entirely (see .gitignore), so Matrix history
    # and Longrun history can never mix. The runtime dir (`mdot`) stays in the
    # data home; only the code's repo lives with the code.
    return msrc, os.path.join(msrc, ".git")


def _run_git(argv, msrc, git_dir=None):
    cmd = ["git"]
    if git_dir:
        cmd.extend(["--git-dir=" + git_dir, "--work-tree=" + msrc])
    cmd.extend(list(argv))
    p = subprocess.run(
        cmd,
        cwd=msrc,
        capture_output=True,
        text=True,
        timeout=25,
    )
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def git_init_if_needed(repo_root=None):
    """Initialize the standalone local Git repo of `src/Matrix` at `src/Matrix/.git` (no token needed)."""
    matrix_guard.ensure_layout(repo_root)
    msrc, git_dir = _git_paths(repo_root)
    gi = os.path.join(msrc, ".gitignore")
    if not os.path.exists(gi):
        with open(gi, "w", encoding="utf-8") as f:
            f.write("__pycache__/\n*.pyc\n*.pyo\n")
    if not os.path.isdir(os.path.join(git_dir, "objects")):
        os.makedirs(git_dir, exist_ok=True)
        rc, out, err = _run_git(["init"], msrc, git_dir)
        if rc != 0:
            return {"ok": False, "error": err or out}
        _run_git(["config", "user.name", "Longrun Matrix"], msrc, git_dir)
        _run_git(["config", "user.email", "matrix@longrun.local"], msrc, git_dir)
        _run_git(["add", "-A"], msrc, git_dir)
        _run_git(["commit", "-m", "chore(matrix): initialize Matrix baseline"], msrc, git_dir)
    return {"ok": True, "cwd": msrc, "git_dir": git_dir}


def _prune_git_history(msrc, git_dir, max_commits=MAX_GIT_COMMITS):
    """Keep at most `max_commits` in `src/Matrix/.git` by grafting the 20th newest commit as root."""
    rc, out, _err = _run_git(["rev-list", "HEAD"], msrc, git_dir)
    if rc != 0 or not out:
        return
    revs = [line.strip() for line in out.splitlines() if line.strip()]
    if len(revs) <= max_commits:
        return
    kept_chronological = list(reversed(revs[:max_commits]))
    prev_new = None
    for sha in kept_chronological:
        rc_t, tree_sha, _ = _run_git(["rev-parse", "%s^{tree}" % sha], msrc, git_dir)
        rc_m, msg, _ = _run_git(["log", "-1", "--format=%B", sha], msrc, git_dir)
        if rc_t != 0 or not tree_sha:
            return
        cmd = ["commit-tree", tree_sha, "-m", msg or "matrix commit"]
        if prev_new:
            cmd.extend(["-p", prev_new])
        rc_c, new_sha, _ = _run_git(cmd, msrc, git_dir)
        if rc_c != 0 or not new_sha:
            return
        prev_new = new_sha
    if prev_new:
        _run_git(["update-ref", "refs/heads/master", prev_new], msrc, git_dir)
        _run_git(["update-ref", "HEAD", prev_new], msrc, git_dir)
        _run_git(["symbolic-ref", "HEAD", "refs/heads/master"], msrc, git_dir)


def git_commit(message, repo_root=None):
    """Stage and commit `src/Matrix/` changes locally (no token needed), capping history at 20."""
    init = git_init_if_needed(repo_root)
    if not init.get("ok"):
        return init
    msrc, git_dir = init["cwd"], init["git_dir"]
    msg = str(message or "matrix evolution step").strip()[:240]
    _run_git(["add", "-A"], msrc, git_dir)
    rc_st, st_out, _ = _run_git(["status", "--porcelain"], msrc, git_dir)
    if rc_st == 0 and not st_out:
        rc_h, head_sha, _ = _run_git(["rev-parse", "--short", "HEAD"], msrc, git_dir)
        return {"ok": True, "commit": head_sha, "noop": True, "message": msg}
    rc, out, err = _run_git(["commit", "-m", msg], msrc, git_dir)
    if rc != 0:
        return {"ok": False, "error": err or out}
    _prune_git_history(msrc, git_dir, MAX_GIT_COMMITS)
    rc_h, head_sha, _ = _run_git(["rev-parse", "--short", "HEAD"], msrc, git_dir)
    _ledger("matrix.git_commit", commit=head_sha, message=msg)
    return {"ok": True, "commit": head_sha, "message": msg}


def git_log(limit=MAX_GIT_COMMITS, repo_root=None):
    """Return up to `limit` (capped at 20) commits from `src/Matrix/.git`."""
    init = git_init_if_needed(repo_root)
    if not init.get("ok"):
        return init
    msrc, git_dir = init["cwd"], init["git_dir"]
    cap = max(1, min(int(limit or MAX_GIT_COMMITS), MAX_GIT_COMMITS))
    rc, out, err = _run_git(["log", "-n", str(cap), "--pretty=format:%h|%ct|%s"], msrc, git_dir)
    if rc != 0:
        return {"ok": False, "error": err or out, "commits": []}
    commits = []
    for line in out.splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3:
            commits.append({"sha": parts[0], "ts": int(parts[1] or 0), "subject": parts[2]})
    return {"ok": True, "commits": commits, "count": len(commits)}


def git_diff(rev=None, repo_root=None):
    """Return unified diff in `src/Matrix` against `rev` (or working tree vs HEAD)."""
    init = git_init_if_needed(repo_root)
    if not init.get("ok"):
        return init
    msrc, git_dir = init["cwd"], init["git_dir"]
    argv = ["diff", str(rev)] if rev else ["diff", "HEAD"]
    rc, out, err = _run_git(argv, msrc, git_dir)
    if rc != 0:
        return {"ok": False, "error": err or out}
    return {"ok": True, "diff": out}


def git_reset(rev="HEAD", repo_root=None):
    """Reset `src/Matrix` working tree and index to `rev` and hotload."""
    init = git_init_if_needed(repo_root)
    if not init.get("ok"):
        return init
    msrc, git_dir = init["cwd"], init["git_dir"]
    target = str(rev or "HEAD").strip()
    rc, out, err = _run_git(["reset", "--hard", target], msrc, git_dir)
    if rc != 0:
        return {"ok": False, "error": err or out}
    _run_git(["clean", "-fd"], msrc, git_dir)
    hl = hotload(repo_root)
    _ledger("matrix.git_reset", rev=target)
    return {"ok": True, "rev": target, "hotload": hl}


def git_push(remote="origin", repo_root=None):
    """Push the Matrix repository to its configured remote — a BACKUP, never the Longrun repo.

    The zone is a standalone repository: `origin` is optional (this machine may have
    none) and exists only to keep a copy of the personal evolution history. A remote
    that resolves to the Longrun checkout is REFUSED, because the two histories must
    never mix. Nothing calls this automatically; `git_commit` stays local.
    """
    init = git_init_if_needed(repo_root)
    if not init.get("ok"):
        return init
    msrc, git_dir = init["cwd"], init["git_dir"]
    rem = str(remote or "origin").strip() or "origin"
    rc_u, url, err_u = _run_git(["remote", "get-url", rem], msrc, git_dir)
    if rc_u != 0 or not url:
        return {"ok": False, "remote": rem,
                "error": ("no remote %r configured for the Matrix repository; add a BACKUP "
                          "remote first: git -C src/Matrix remote add %s <url> (%s)"
                          % (rem, rem, (err_u or "not found")[:200])),
                "hint": "matrix.git_commit works without a remote; pushing needs one"}
    url_s = str(url).strip()
    root, _msrc, _mdot = roots(repo_root)
    real_root = os.path.realpath(root)
    if os.path.isdir(url_s):
        bad = os.path.realpath(url_s) == real_root
    else:
        base = url_s.rstrip("/").rsplit("/", 1)[-1]
        if base.endswith(".git"):
            base = base[:-4]
        bad = bool(base) and base == os.path.basename(real_root)
    if bad:
        return {"ok": False, "remote": rem, "url": url_s,
                "error": ("the remote %r resolves to the Longrun checkout (%s) - refused: "
                          "Matrix and Longrun histories must never mix" % (rem, url_s))}
    rc_b, branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], msrc, git_dir)
    branch = (branch or "").strip()
    if rc_b != 0 or branch in ("", "HEAD"):
        branch = "master"
    rc, out, err = _run_git(["push", rem, "HEAD:refs/heads/%s" % branch], msrc, git_dir)
    if rc != 0:
        return {"ok": False, "remote": rem, "branch": branch,
                "error": (err or out or "push failed")[:800]}
    rc_h, head_sha, _ = _run_git(["rev-parse", "--short", "HEAD"], msrc, git_dir)
    _ledger("matrix.git_push", remote=rem, branch=branch, commit=head_sha)
    return {"ok": True, "remote": rem, "branch": branch, "commit": head_sha,
            "url": url_s, "stdout": out[:400]}


# ------------------------------------ .Matrix/trash test runner & cleanup -----

def run_test(script_name="test_matrix.py", code=None, install_deps=None,
             timeout_secs=60, target=None, repo_root=None):
    """Execute a test script inside `.Matrix/trash/` (with optional `.Matrix/venv` deps).

    When the test passes (exit_code == 0), records the SHA-256 verification proof
    for `target` (e.g. 'tool:fast_calc' or 'hook:plan') and any Matrix module
    imported by the test script in the verification record
    (`_verified_store_path` — the improvement RECORD dir, not the Matrix zone).
    """
    matrix_guard.ensure_layout(repo_root)
    root, msrc, mdot = roots(repo_root)
    # 2026-12-03: a tool already promoted into the Nucleous is GONE from Matrix, so a
    # test that imports `Matrix.tools.<name>` can only raise (live:
    # `matrix.test target:"tool:skilltemp"` → ImportError). Name the real state.
    if target and ":" in str(target):
        _tk, _tn = str(target).split(":", 1)
        _ap = _already_promoted(_tk.strip(), _tn.strip(), repo_root)
        if _ap:
            return {"ok": False, "exit_code": 1, "already_promoted": True, "error": _ap}
    trash_dir = os.path.join(mdot, "trash")
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(str(script_name or "test.py")))
    if not safe_name.endswith(".py"):
        safe_name += ".py"
    script_path = os.path.join(trash_dir, safe_name)
    if code is not None:
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(str(code))
    elif not os.path.isfile(script_path):
        return {"ok": False, "error": "script not found in .Matrix/trash: %s" % safe_name}
    try:
        with open(script_path, "r", encoding="utf-8", errors="replace") as f:
            script_src = f.read()
    except OSError:
        script_src = str(code or "")

    py_exe = sys.executable or "python3"
    if install_deps:
        venv_dir = os.path.join(mdot, "venv")
        if not os.path.isdir(venv_dir):
            subprocess.run([py_exe, "-m", "venv", venv_dir], capture_output=True, timeout=60)
        venv_py = (os.path.join(venv_dir, "Scripts", "python.exe")
                   if os.name == "nt" else os.path.join(venv_dir, "bin", "python"))
        if os.path.isfile(venv_py):
            py_exe = venv_py
            deps = [str(d).strip() for d in install_deps if str(d).strip()]
            if deps:
                subprocess.run([py_exe, "-m", "pip", "install", "--quiet"] + deps,
                               capture_output=True, timeout=180)

    env = dict(os.environ)
    src_parent = os.path.dirname(msrc)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src_parent + (os.pathsep + existing_pp if existing_pp else "")
    # EV-19: the proof must run the bytes on disk, never a stale .pyc (see
    # `_drop_bytecode`), and its cache must not be shared with any other run — a
    # battery-wide `PYTHONPYCACHEPREFIX` would otherwise hand back old bytecode.
    _drop_bytecode(msrc)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPYCACHEPREFIX"] = os.path.join(mdot, "trash", "pyc-%d-%d"
                                              % (os.getpid(), time.time_ns()))
    t0 = time.time()
    try:
        p = subprocess.run(
            [py_exe, script_path],
            cwd=trash_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=int(timeout_secs or 60),
        )
        ok = p.returncode == 0
        verified_targets = []
        if ok:
            if target and ":" in str(target):
                tk, tn = str(target).split(":", 1)
                _record_verified(tk, tn, safe_name, repo_root)
                verified_targets.append("%s:%s" % (tk.strip(), tn.strip()))
            for m_tool in re.findall(r"Matrix\.tools(?:\s+import\s+|\.)([A-Za-z0-9_]+)", script_src):
                _record_verified("tool", m_tool, safe_name, repo_root)
                verified_targets.append("tool:%s" % m_tool)
            for m_hook in re.findall(r"Matrix\.([A-Za-z0-9_]+)(?:\s+import\s+hooks|\.hooks)", script_src):
                if m_hook in HOOK_SUBPACKAGES:
                    _record_verified("hook", m_hook, safe_name, repo_root)
                    verified_targets.append("hook:%s" % m_hook)
        return {
            "ok": ok,
            # JAG-523: the harness owns the exit-code table. A Matrix script's own
            # return code is evidence, not a harness verdict — passing it through
            # would let a script masquerade as "sandbox exec error" (125) or
            # "timeout" (124). The verdict is 0/1; the raw code stays visible.
            "exit_code": 0 if ok else 1,
            "script_exit_code": p.returncode,
            "stdout": p.stdout or "",
            "stderr": p.stderr or "",
            "path": script_path,
            "verified_targets": sorted(set(verified_targets)),
            "duration_ms": int((time.time() - t0) * 1000),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "exit_code": 124, "timeout": True,
                "error": "timeout after %ss" % timeout_secs, "path": script_path}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "exit_code": 1, "error": str(e), "path": script_path}


def clean_trash(keep_recent=0, repo_root=None):
    """Remove scratch files inside `.Matrix/trash/` keeping `keep_recent` newest files."""
    matrix_guard.ensure_layout(repo_root)
    _root, _msrc, mdot = roots(repo_root)
    trash_dir = os.path.join(mdot, "trash")
    entries = []
    for name in os.listdir(trash_dir):
        p = os.path.join(trash_dir, name)
        try:
            entries.append((os.stat(p).st_mtime, p))
        except OSError:
            continue
    entries.sort(reverse=True)
    keep = max(0, int(keep_recent or 0))
    removed = 0
    for _mtime, p in entries[keep:]:
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
            removed += 1
        except OSError:
            continue
    return {"ok": True, "removed": removed, "kept": min(len(entries), keep)}


# ------------------------------- Seam 1: Prompt section & .Matrix/rules/ ------

# Prompt budget for the Matrix rules block (JAG-497). It used to clip SILENTLY at
# 2000 chars/rule and 4000/block, so a truncated rule was indistinguishable from
# a complete one — the model believed it had read the whole thing. The budget is
# now doubled AND every clip leaves a visible marker.
_RULE_CHARS = 4000         # per rule file
_RULES_BLOCK_CHARS = 8000  # the whole `.Matrix/rules/` block
_HOOK_CHARS = 4000         # Matrix prompt-hook extra


def prompt_section_text(sess=None, ws=None, repo_root=None):
    """Render the Matrix system prompt block: hardcoded instructions + `<matrix dir>/rules/*.md`."""
    _root, msrc, mdot = roots(repo_root)
    parts = [MATRIX_SYSTEM_PROMPT]
    if not is_enabled():
        parts.append("[Matrix runtime is currently DISABLED — only immutable Nucleous is active. Call matrix{action:'enable'} to re-enable.]")
        return "\n\n".join(parts)
    rules_dir = os.path.join(mdot, "rules")
    if os.path.isdir(rules_dir):
        rule_texts = []
        for p in sorted(glob.glob(os.path.join(rules_dir, "*.md"))):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    txt = f.read().strip()
                if txt:
                    body = txt[:_RULE_CHARS]
                    if len(txt) > _RULE_CHARS:
                        body += ("\n…[this rule is TRUNCATED at %d chars (%d on disk) — "
                                 "keep Matrix rules short, the rest never reaches the model]"
                                 % (_RULE_CHARS, len(txt)))
                    rule_texts.append("### Matrix rule (%s)\n%s" % (os.path.basename(p), body))
            except OSError:
                continue
        if rule_texts:
            block = ("## Matrix Dynamic Rules (`%s/rules/`)\n" % mdot) + "\n\n".join(rule_texts)
            if len(block) > _RULES_BLOCK_CHARS:
                block = block[:_RULES_BLOCK_CHARS] + (
                    "\n\n…[Matrix rules block TRUNCATED at %d chars — %d rule file(s) on disk; "
                    "shorten them, the tail is NOT in this prompt]" % (_RULES_BLOCK_CHARS, len(rule_texts)))
            parts.append(block)
    hook_py = os.path.join(msrc, "model", "prompt_hook.py")
    for hfile in ("prompt_hook.py", "hooks.py"):
        hook_py = os.path.join(msrc, "model", hfile)
        if os.path.isfile(hook_py):
            try:
                spec = importlib.util.spec_from_file_location("Matrix.model." + hfile[:-3], hook_py)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                if hasattr(mod, "extend_prompt"):
                    extra = str(mod.extend_prompt(sess=sess, ws=ws) or "").strip()
                    if extra:
                        hook = extra[:_HOOK_CHARS]
                        if len(extra) > _HOOK_CHARS:
                            hook += ("\n…[Matrix prompt hook TRUNCATED at %d chars (%d on disk)]"
                                     % (_HOOK_CHARS, len(extra)))
                        parts.append("## Matrix Prompt Hook\n" + hook)
                        break
            except Exception as e:  # noqa: BLE001 — fail-open
                parts.append("## Matrix Prompt Hook Error (isolated)\n`%s: %s`" % (type(e).__name__, e))
    return "\n\n".join(parts)


# ----------- Seam 2 & 3: Universal Subpackage Hooks & Dynamic Tools -----------

def _hotload_hooks(msrc):
    """Scan and reload `src/Matrix/<subpkg>/hooks.py` across all 11 Python subpackages."""
    modules = {}
    active = {}
    errors = []
    stamps = {}
    for sub in HOOK_SUBPACKAGES:
        hp = os.path.join(msrc, sub, "hooks.py")
        if not os.path.isfile(hp):
            continue
        try:
            stamps[sub] = os.stat(hp).st_mtime_ns
        except OSError:
            continue
        try:
            mod_name = "Matrix.%s.hooks" % sub
            spec = importlib.util.spec_from_file_location(mod_name, hp)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fns = sorted(
                k for k, v in vars(mod).items()
                if not k.startswith("_") and callable(v)
            )
            modules[sub] = mod
            active[sub] = fns
        except _ISOLATED as e:  # noqa: BLE001 — isolate syntax/import error
            err_info = _format_matrix_error(e, hp)
            errors.append({
                "subpackage": sub,
                "file": "%s/hooks.py" % sub,
                **err_info,
            })
    prev_rt = (_HOOK_CACHE.get(msrc) or {}).get("runtime_errors") or []
    _HOOK_CACHE[msrc] = {
        "stamps": stamps,
        "modules": modules,
        "active": active,
        "errors": errors,
        "runtime_errors": prev_rt[-20:],
    }
    return active, errors


def discover_hooks(repo_root=None):
    """Return `{subpackage: [callable_names]}` for all `src/Matrix/<subpkg>/hooks.py`, mtime-cached."""
    if not is_enabled():
        return {}
    _root, msrc, _mdot = roots(repo_root)
    cur_stamps = {}
    for sub in HOOK_SUBPACKAGES:
        hp = os.path.join(msrc, sub, "hooks.py")
        if os.path.isfile(hp):
            try:
                cur_stamps[sub] = os.stat(hp).st_mtime_ns
            except OSError:
                pass
    with _LOCK:
        cached = _HOOK_CACHE.get(msrc)
        if not cached or cached.get("stamps") != cur_stamps:
            _hotload_hooks(msrc)
            cached = _HOOK_CACHE.get(msrc) or {}
        return dict(cached.get("active") or {})


def call_hook(subpkg, fn_name, *args, default=None, repo_root=None, **kwargs):
    """Invoke promoted Nucleous hook (`src/longrun/<subpkg>/matrix_promoted_hooks.py`) then Matrix hook (`src/Matrix/<subpkg>/hooks.py`).

    Returns `default` when no hook is present, returns `None`, or raises any exception.
    Records any runtime exception with exact line number in `_HOOK_CACHE[msrc]["runtime_errors"]`.
    """
    root, msrc, _mdot = roots(repo_root)
    cur_default = default
    # 1. Promoted Nucleous baseline hook (if previously promoted via promote_to_nucleous)
    prom_hp = os.path.join(root, "src", "longrun", subpkg, "matrix_promoted_hooks.py")
    if os.path.isfile(prom_hp):
        try:
            spec = importlib.util.spec_from_file_location("longrun.%s.matrix_promoted_hooks" % subpkg, prom_hp)
            pmod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(pmod)
            pfn = getattr(pmod, fn_name, None)
            if callable(pfn):
                pres = pfn(*args, **kwargs)
                if pres is not None:
                    cur_default = pres
        except Exception:  # noqa: BLE001
            pass
    # 2. Live Matrix overlay hook (skipped when Matrix is disabled)
    if not is_enabled():
        return cur_default
    discover_hooks(repo_root)
    with _LOCK:
        cached = _HOOK_CACHE.get(msrc) or {}
        mod = (cached.get("modules") or {}).get(subpkg)
    if mod is None:
        return cur_default
    fn = getattr(mod, fn_name, None)
    if not callable(fn):
        return cur_default
    hp = os.path.join(msrc, subpkg, "hooks.py")
    try:
        res = fn(*args, **kwargs)
        return cur_default if res is None else res
    except _ISOLATED as e:  # noqa: BLE001 — fail-open back to Nucleous default
        err_info = _format_matrix_error(e, hp)
        with _LOCK:
            hc = _HOOK_CACHE.setdefault(msrc, {"stamps": {}, "modules": {}, "active": {},
                                               "errors": [], "runtime_errors": []})
            rt = hc.setdefault("runtime_errors", [])
            rt.append({
                "subpackage": subpkg,
                "hook": "%s.hooks.%s" % (subpkg, fn_name),
                "ts": round(time.time(), 3),
                **err_info,
            })
            hc["runtime_errors"] = rt[-20:]
        return cur_default

class _NamespacedToolList(list):
    """List of `<namespace>.<subtool>` names that also matches `<namespace>` in `x in lst` checks."""

    def __contains__(self, item):
        if super().__contains__(item):
            return True
        if isinstance(item, str) and "." not in item:
            prefix = item + "."
            return any(isinstance(x, str) and x.startswith(prefix) for x in self)
        return False


class _NamespacedToolMap(dict):
    """Dict of `<namespace>.<subtool>` tool specs that also resolves `<namespace>` via `.get()` / `in`."""

    def __contains__(self, key):
        if super().__contains__(key):
            return True
        if isinstance(key, str) and "." not in key:
            if super().__contains__(key + ".run"):
                return True
            prefix = key + "."
            return any(isinstance(k, str) and k.startswith(prefix) for k in self.keys())
        return False

    def get(self, key, default=None):
        if super().__contains__(key):
            return super().__getitem__(key)
        if isinstance(key, str) and "." not in key:
            if super().__contains__(key + ".run"):
                return super().__getitem__(key + ".run")
            prefix = key + "."
            for k in sorted(self.keys()):
                if isinstance(k, str) and k.startswith(prefix):
                    return super().__getitem__(k)
        return default


def _invoke_matrix_tool_fn(fn, args, run_id, subtool=None):
    call_args = dict(args or {})
    if subtool and "action" not in call_args:
        call_args["action"] = subtool
    # BUG-001 (2026-12-13): the probe decides the signature ONCE, OUTSIDE the
    # call. Wrapping the real call in the same try swallowed a TOOL exception
    # and re-executed it without `subtool` ("unknown subtool ''").
    accepts_subtool = False
    try:
        import inspect
        sig = inspect.signature(fn)
        params = list(sig.parameters.values())
        accepts_subtool = (
            "subtool" in sig.parameters
            or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            or len(params) >= 3)
    except (TypeError, ValueError):
        accepts_subtool = False
    # Exactly ONE execution. A tool exception propagates to the caller's
    # _ISOLATED boundary, which reports the real error.
    if accepts_subtool:
        return fn(call_args, run_id, subtool=subtool)
    return fn(call_args, run_id)


_SCHEMA_PLACEHOLDERS = ("REPLACE THIS DESCRIPTION", "TODO:", "TBD")


def _schema_problem(full_name, sch):
    """Why a generated tool contract must NOT become callable ("" = it is fine).

    37ce853d63fb: Matrix tools are written by a model, so a malformed contract used to
    reach the registry silently — the loader defaulted `type`/`properties`/
    `required` and the defect only surfaced at CALL time, in front of the
    operator (an empty `required` made every argument optional, a placeholder
    description told the next agent nothing). The generative path now refuses
    what `toolcontract.audit` reports, at exposure:
      * a missing or placeholder description;
      * `type` other than "object";
      * `properties` that is not a dict of string keys;
      * `required` that is not a list of strings, or names never declared;
      * an `anyOf` branch requiring names that do not exist.
    """
    desc = str(sch.get("description") or "").strip()
    if not desc:
        return "description is required: say what %s does, its inputs and its output" % full_name
    for ph in _SCHEMA_PLACEHOLDERS:
        if desc.upper().startswith(ph):
            return ("the description is still the scaffold placeholder — write what "
                    "%s does before it can be called" % full_name)
    if sch.get("type", "object") != "object":
        return "type must be \"object\", got %r" % (sch.get("type"),)
    props = sch.get("properties", {})
    if not isinstance(props, dict):
        return "properties must be an object, got %s" % type(props).__name__
    if any(not isinstance(k, str) for k in props):
        return "every property name must be a string"
    required = sch.get("required", [])
    if not isinstance(required, list) or any(not isinstance(r, str) for r in required):
        return "required must be a list of strings, got %r" % (required,)
    missing = [r for r in required if r not in props]
    if missing:
        return "required names not declared in properties: %s" % ", ".join(missing)
    any_of = sch.get("anyOf", [])
    if not isinstance(any_of, list):
        return "anyOf must be a list of branches, got %s" % type(any_of).__name__
    for br in any_of:
        if not isinstance(br, dict):
            return "every anyOf branch must be an object"
        bad = [r for r in (br.get("required") or []) if r not in props]
        if bad:
            return "anyOf requires undeclared names: %s" % ", ".join(map(str, bad))
    return ""


def _extract_module_subtools(tname, mod, p, origin):
    """Extract one or more `<namespace>.<subtool>` entries from a Matrix/promoted tool module."""
    exec_fn = getattr(mod, "execute", None)
    if not callable(exec_fn):
        return None
    schemas_map = getattr(mod, "TOOL_SCHEMAS", None)
    schema_single = getattr(mod, "TOOL_SCHEMA", None)
    raw_entries = {}
    if isinstance(schemas_map, dict) and schemas_map:
        for k, sch in schemas_map.items():
            if not isinstance(sch, dict):
                continue
            full_k = k if "." in str(k) else ("%s.%s" % (tname, k))
            raw_entries[str(full_k)] = sch
    elif isinstance(schema_single, dict):
        explicit_name = str(schema_single.get("name") or getattr(mod, "TOOL_NAME", "") or "").strip()
        if explicit_name and "." in explicit_name:
            raw_entries[explicit_name] = schema_single
        else:
            sub = str(schema_single.get("subtool") or "run").strip() or "run"
            raw_entries["%s.%s" % (tname, sub)] = schema_single
    else:
        return None
    out = {}
    prefix_tag = "[MATRIX] " if origin == "matrix" else ""
    for full_name, sch in raw_entries.items():
        subtool = full_name.split(".", 1)[1] if "." in full_name else "run"
        desc = str(sch.get("description") or full_name)
        if prefix_tag and not desc.startswith("[MATRIX"):
            desc = prefix_tag + desc
        out[full_name] = {
            "name": full_name,
            "namespace": tname,
            "subtool": subtool,
            "origin": origin,
            "file": p,
            # 2026-12-07: the schema's OWN `_origin` marker must survive extraction.
            # The rebuild dropped it, so a tool declaring itself `exclusive` (or
            # `delegation`) was re-registered with the container's origin — the gate
            # silently changed class on promotion.
            "schema": {
                "description": desc,
                "type": sch.get("type", "object"),
                "properties": sch.get("properties", {}),
                "required": sch.get("required", []),
                "anyOf": sch.get("anyOf", []),
                # 2026-12-07 (measured on graph.start): a schema's `_origin` marker
                # (delegation/exclusive) was DROPPED here, so `tool_spec` — which reads
                # the marker FROM the schema (registry.py:3366) — classified every
                # extracted tool as plain "nucleous" and offered a coordinator surface
                # to every session. The marker is part of the tool's identity, not a
                # stray key: carry it through, or the gate the author declared never
                # exists at runtime.
                "_origin": sch.get("_origin"),
            },
            "approval": str(sch.get("approval") or "auto"),
            "execute": exec_fn,
            "schema_error": _schema_problem(full_name, sch),
        }
    return out


def _builtin_tool_names():
    try:
        from longrun.tools import registry
        return set(registry.TOOL_SCHEMAS.keys()) | set(getattr(registry, "KNOWN_NAMESPACES", set()))
    except Exception:  # noqa: BLE001
        return set()


def hotload(repo_root=None):
    """Scan and reload all `src/Matrix/tools/*.py` modules with fail-open isolation.

    Fix5: the whole scan-then-write is atomic under _LOCK. It used to write
    only the final cache assignment under lock while the scan ran unlocked, so
    a remove's hotload could be overwritten by a concurrent discover scan that
    started earlier — resurrecting the deleted tool (non-deterministic
    two-phase remove). discover_tools() calls hotload while holding _LOCK;
    the RLock makes that re-entrant and safe.
    """
    matrix_guard.ensure_layout(repo_root)
    _root, msrc, _mdot = roots(repo_root)
    with _LOCK:
        return _hotload_locked(msrc)


def _hotload_locked(msrc):
    src_parent = os.path.dirname(msrc)
    if src_parent not in sys.path:
        sys.path.insert(0, src_parent)
    _drop_bytecode(msrc)
    tdir = os.path.join(msrc, "tools")
    builtins = _builtin_tool_names()
    loaded = _NamespacedToolMap()
    errors = []
    stamps = {}
    if os.path.isdir(tdir):
        for p in sorted(glob.glob(os.path.join(tdir, "*.py"))):
            bn = os.path.basename(p)
            if bn.startswith("_"):
                continue
            tname = bn[:-3]
            try:
                stamps[bn] = os.stat(p).st_mtime_ns
            except OSError:
                continue
            if tname in builtins or tname == "matrix":
                errors.append({
                    "file": bn,
                    "tool": tname,
                    "error": "collision with built-in Nucleous tool %r is forbidden" % tname,
                })
                continue
            try:
                mod_name = "Matrix.tools.%s" % tname
                _drop_bytecode_file(p)
                spec = importlib.util.spec_from_file_location(mod_name, p)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                extracted = _extract_module_subtools(tname, mod, p, origin="matrix")
                if not extracted:
                    errors.append({
                        "file": bn,
                        "tool": tname,
                        "error": "module must define dict TOOL_SCHEMAS (or TOOL_SCHEMA) and callable execute(args, run_id=None, subtool=None)",
                    })
                    continue
                # BUG-015 (2026-12-13): an execute branch with no schema row is a
                # silent no-op. Compare the `if sub == "..."` literals in
                # execute() against the advertised subtool names and REPORT
                # the difference in errors[] instead of hiding it.
                try:
                    with open(p, encoding="utf-8") as _f:
                        _src = _f.read()
                    _branches = set(re.findall(
                        r'if sub == ["\']([a-z0-9_.]+)["\']', _src))
                    _declared = {k.split(".", 1)[-1] for k in extracted}
                    for _missing in sorted(_branches - _declared):
                        errors.append({
                            "file": bn, "tool": tname,
                            "error": ("execute() handles %r but TOOL_SCHEMAS "
                                      "never advertises it" % _missing)})
                except OSError:
                    pass
                for full_name, entry in extracted.items():
                    if entry.get("schema_error"):
                        errors.append({
                            "file": bn,
                            "tool": full_name,
                            "error": "invalid tool contract: %s" % entry["schema_error"],
                        })
                        continue
                    if full_name in builtins:
                        errors.append({
                            "file": bn,
                            "tool": full_name,
                            "error": "collision with built-in Nucleous tool %r is forbidden" % full_name,
                        })
                        continue
                    loaded[full_name] = entry
            except _ISOLATED as e:  # noqa: BLE001 — isolate broken tool module
                err_info = _format_matrix_error(e, p)
                errors.append({
                    "file": bn,
                    "tool": tname,
                    **err_info,
                })
    with _LOCK:
        _TOOL_CACHE[msrc] = {"stamps": stamps, "tools": loaded, "errors": errors}
        active_hooks, hook_errors = _hotload_hooks(msrc)
        if msrc in _HOOK_CACHE:
            _HOOK_CACHE[msrc]["runtime_errors"] = []
        # _hotload_locked always runs under _LOCK (see hotload); the nested
        # block keeps the diff local and documents the atomicity boundary.
    return {
        "ok": len(errors) == 0 and len(hook_errors) == 0,
        "loaded_tools": _NamespacedToolList(sorted(loaded.keys())),
        "active_hooks": active_hooks,
        "errors": errors,
        "hook_errors": hook_errors,
    }


def discover_tools(repo_root=None):
    """Return `{name: spec_dict}` for valid Matrix tools, auto-reloading when mtimes change."""
    if not is_enabled():
        return _NamespacedToolMap()
    _root, msrc, _mdot = roots(repo_root)
    tdir = os.path.join(msrc, "tools")
    cur_stamps = {}
    if os.path.isdir(tdir):
        for p in sorted(glob.glob(os.path.join(tdir, "*.py"))):
            bn = os.path.basename(p)
            if not bn.startswith("_"):
                try:
                    cur_stamps[bn] = os.stat(p).st_mtime_ns
                except OSError:
                    pass
    with _LOCK:
        cached = _TOOL_CACHE.get(msrc)
        if not cached or cached.get("stamps") != cur_stamps:
            hotload(repo_root)
            cached = _TOOL_CACHE.get(msrc) or {"tools": {}}
        return _NamespacedToolMap(cached.get("tools") or {})


def execute_tool(name, args, run_id=None, repo_root=None):
    """Execute a discovered Matrix tool inside a fail-open try/except boundary."""
    tools_map = discover_tools(repo_root)
    entry = tools_map.get(name)
    if not entry:
        return {"ok": False, "tool": name, "origin": "matrix",
                "error": "unknown or broken Matrix tool %r" % name, "exit_code": 127}
    t0 = time.time()

    def _invoke():
        try:
            result = _invoke_matrix_tool_fn(
                entry["execute"], args or {}, run_id, subtool=entry.get("subtool"))
            return result if isinstance(result, dict) else {"ok": True, "stdout": str(result)}
        except _ISOLATED as e:  # noqa: BLE001
            err_info = _format_matrix_error(e, entry.get("file"))
            return {
                "ok": False,
                "error": "Matrix tool %r failed — %s" % (name, err_info["error"]),
                "line": err_info["line"],
                "code_line": err_info["code_line"],
                "stderr": err_info["traceback"],
                "exit_code": 1,
            }

    # Deny-only, never revert: in-process Matrix code runs with the same
    # filesystem rights as the harness, so a post-hoc whole-tree diff could
    # not attribute a change to this call and destroyed concurrent work.
    # Literal Nucleous writes through fs/shell/python tools are still refused
    # at those boundaries; direct open() inside Matrix code is reviewed at
    # verify/promote time, not reverted at runtime.
    res = _invoke()
    res.setdefault("ok", res.get("exit_code", 0) == 0)
    res.setdefault("exit_code", 0 if res.get("ok") else 1)
    res["tool"] = name
    res["origin"] = "matrix"
    res["backend"] = "matrix"
    res["sandboxed"] = False
    res.setdefault("duration_ms", int((time.time() - t0) * 1000))
    return res


# ------------------------------- Seam 4: Shadow WebUI & Warm Restart ----------

def webui_init(repo_root=None):
    """Copy Nucleous `webui/index.html` into `src/Matrix/webui/index.html` (zero LLM tokens)."""
    matrix_guard.ensure_layout(repo_root)
    root, msrc, _mdot = roots(repo_root)
    src_html = os.path.join(root, "webui", "index.html")
    if not os.path.isfile(src_html):
        return {"ok": False, "error": "Nucleous webui/index.html not found"}
    dst_dir = os.path.join(msrc, "webui")
    os.makedirs(dst_dir, exist_ok=True)
    dst_html = os.path.join(dst_dir, "index.html")
    shutil.copy2(src_html, dst_html)
    _ledger("matrix.webui_init", path=dst_html)
    return {"ok": True, "path": dst_html}


def webui_reset(repo_root=None):
    """Remove the shadow `src/Matrix/webui/index.html` so HTTP `/` serves Nucleous WebUI."""
    _root, msrc, _mdot = roots(repo_root)
    dst_html = os.path.join(msrc, "webui", "index.html")
    removed = False
    if os.path.isfile(dst_html):
        try:
            os.remove(dst_html)
            removed = True
        except OSError as e:
            return {"ok": False, "error": str(e)}
    _ledger("matrix.webui_reset", removed=removed)
    return {"ok": True, "removed": removed}


def webui_index_path(repo_root=None, prefer_nucleous=False):
    """Return the valid `index.html` path to serve on `/` (Matrix shadow if healthy, else Nucleous)."""
    root, msrc, _mdot = roots(repo_root)
    nuc_html = os.path.join(root, "webui", "index.html")
    if prefer_nucleous or not is_enabled():
        return nuc_html
    shadow_html = os.path.join(msrc, "webui", "index.html")
    if os.path.isfile(shadow_html):
        try:
            with open(shadow_html, "r", encoding="utf-8", errors="replace") as f:
                head = f.read(250_000)
            if 'id="app"' in head and "<html" in head.lower():
                return shadow_html
        except OSError:
            pass
    return nuc_html


def webui_plugins_js(repo_root=None):
    """Return a fail-open JavaScript wrapper around `src/Matrix/webui/plugins.js` (plus promoted plugins)."""
    root, msrc, _mdot = roots(repo_root)
    chunks = []
    prom_js = os.path.join(root, "webui", "assets", "matrix_promoted_plugins.js")
    if os.path.isfile(prom_js):
        try:
            with open(prom_js, "r", encoding="utf-8", errors="replace") as f:
                chunks.append("try {\n" + f.read(500_000) + "\n} catch (_e) {}\n")
        except OSError:
            pass
    if not is_enabled():
        chunks.append("/* Matrix live plugins disabled */\n")
        return "\n".join(chunks)
    p = os.path.join(msrc, "webui", "plugins.js")
    if not os.path.isfile(p):
        chunks.append("/* Matrix webui/plugins.js: not present */\n")
        return "\n".join(chunks)
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            body = f.read(500_000)
        chunks.append(
            "/* Matrix live WebUI plugin (fail-open isolated) */\n"
            "try {\n" + body + "\n} catch (_mtxErr) {\n"
            "  console.warn('[Matrix plugin error]', _mtxErr);\n"
            "}\n"
        )
    except OSError:
        chunks.append("/* Matrix webui/plugins.js: unreadable */\n")
    return "\n".join(chunks)


def call_ext_http(method, path, qs=None, body=None, repo_root=None):
    """Invoke `src/Matrix/core/hooks.py::handle_http(method, sub_path, qs, body)` for `/api/matrix/ext/*`."""
    prefix = "/api/matrix/ext"
    sub = path[len(prefix):].lstrip("/") if str(path or "").startswith(prefix) else str(path or "")
    res = call_hook("core", "handle_http", str(method or "GET").upper(), sub,
                    qs or {}, body, default=None, repo_root=repo_root)
    if not isinstance(res, dict):
        return {"status": 404, "body": {"ok": False, "error": "no Matrix HTTP handler for %r" % sub}}
    return {
        "status": int(res.get("status") or 200),
        "body": res.get("body") if "body" in res else res,
    }


def handle_ext_http(handler, method, path, qs=None, body=None, repo_root=None):
    """HTTP route dispatcher for `/api/matrix/ext/*` inside `httpapi.py`."""
    if not str(path or "").startswith("/api/matrix/ext"):
        return False
    out = call_ext_http(method, path, qs=qs, body=body, repo_root=repo_root)
    handler._send(out["status"], out["body"])
    return True


def schedule_restart(session_id=None, reason="", repo_root=None, dry_run=False,
                     force=False):
    """DEPRECATED shim — the harness restart lives in `longrun.core.restart`.

    2026-11-15: `restart` is a harness lifecycle action, not a Matrix artifact
    operation, and the tool is now `harness.restart`. Kept for one release so an
    old caller (or a stored call) still works; the ticket path moved to the data
    dir, so this shim forwards instead of writing the old `.Matrix` file.
    """
    from longrun.core import restart as _restart
    return _restart.schedule_restart(session_id=session_id, reason=reason,
                                     dry_run=dry_run, force=force)


def consume_resume_ticket(repo_root=None):
    """DEPRECATED shim — see `longrun.core.restart.consume_resume_ticket`."""
    from longrun.core import restart as _restart
    return _restart.consume_resume_ticket()


def resume_after_restart(repo_root=None, spawn_turn=True):
    """DEPRECATED shim — see `longrun.core.restart.resume_after_restart`."""
    from longrun.core import restart as _restart
    return _restart.resume_after_restart(spawn_turn=spawn_turn)


def status(repo_root=None):
    """Complete health and inventory report for `src/Matrix` and `.Matrix`."""
    matrix_guard.ensure_layout(repo_root)
    root, msrc, mdot = roots(repo_root)
    tools_map = discover_tools(repo_root)
    hooks_map = discover_hooks(repo_root)
    promoted_errors = []
    promoted_map = discover_promoted_tools(repo_root, errors=promoted_errors)
    cached = _TOOL_CACHE.get(msrc) or {}
    hcached = _HOOK_CACHE.get(msrc) or {}
    glog = git_log(limit=5, repo_root=repo_root)
    shadow = os.path.join(msrc, "webui", "index.html")
    plugins_p = os.path.join(msrc, "webui", "plugins.js")
    active_webui = webui_index_path(repo_root)
    skills_dir = os.path.join(mdot, "skills")
    m_skills = []
    if os.path.isdir(skills_dir):
        m_skills = sorted(
            d for d in os.listdir(skills_dir)
            if os.path.isfile(os.path.join(skills_dir, d, "SKILL.md"))
        )
    hook_errs = list(hcached.get("errors") or []) + list(hcached.get("runtime_errors") or [])
    vstore = read_json(_verified_store_path(repo_root), {})
    return {
        "ok": True,
        "enabled": is_enabled(),
        "matrix_src": msrc,
        "matrix_dot": mdot,
        "subpackages": list(matrix_guard.MATRIX_SUBDIRS),
        "tools": _NamespacedToolList(sorted(tools_map.keys())),
        "promoted_tools": _NamespacedToolList(sorted(promoted_map.keys())),
        "promoted_errors": promoted_errors,
        "tool_errors": cached.get("errors") or [],
        "active_hooks": hooks_map,
        "hook_errors": hook_errs,
        "verified_targets": sorted(vstore.keys()) if isinstance(vstore, dict) else [],
        "skills": m_skills,
        "checkpoints": checkpoint_list(repo_root),
        "git_commits": glog.get("commits", []),
        "webui_shadow_active": active_webui == shadow,
        "webui_plugins_active": os.path.isfile(plugins_p),
        "webui_active_path": active_webui,
    }


# ------ PT3: Deterministic Matrix -> Nucleous Promotion & Promoted Loader ------

def discover_promoted_tools(repo_root=None, errors=None):
    """Discover tools permanently promoted into Nucleous (`src/longrun/tools/promoted/*.py`).

    A promoted file that no longer imports (or lost its contract) used to vanish
    SILENTLY: the scan skipped it and the roster simply had one tool fewer, so a
    dead promotion looked like a clean one. Pass a list as `errors` to receive
    every reason instead of only the surviving tools.
    """
    root, _msrc, _mdot = roots(repo_root)
    pdir = os.path.join(root, "src", "longrun", "tools", "promoted")
    out = _NamespacedToolMap()
    if not os.path.isdir(pdir):
        return out
    files = [p for p in sorted(glob.glob(os.path.join(pdir, "*.py")))
             if not os.path.basename(p).startswith("_")]
    # 2026-12-12: a promoted file that did NOT change must not be exec'd again. This
    # discovery runs on every `registry.catalog()` — i.e. on every /api/status poll of
    # the WebUI — and re-executing all 157 modules cost 2.7 s cold / 0.2 s warm per
    # call on the single-GIL server. Cache by mtime stamps: unchanged directory ⇒ the
    # cached map; any touched/added/removed file invalidates it (exact, no TTL).
    cur_stamps = {}
    for p in files:
        try:
            cur_stamps[p] = os.stat(p).st_mtime_ns
        except OSError:
            pass
    with _LOCK:
        cached = _PROMOTED_CACHE.get(pdir)
        if cached and cached.get("stamps") == cur_stamps:
            if errors is not None:
                errors.extend(cached.get("errors") or [])
            return _NamespacedToolMap(cached.get("tools") or {})
    run_errors = []
    for p in files:
        bn = os.path.basename(p)
        tname = bn[:-3]
        try:
            spec = importlib.util.spec_from_file_location("longrun.tools.promoted.%s" % tname, p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            extracted = _extract_module_subtools(tname, mod, p, origin="nucleous")
            if not extracted:
                # Collected even when the caller passed no list: the cache carries the
                # reasons, so a LATER caller asking for them is not told "none".
                run_errors.append({
                    "file": bn,
                    "tool": tname,
                    "error": "module must define dict TOOL_SCHEMAS (or TOOL_SCHEMA) and callable execute",
                })
                continue
            for full_name, entry in extracted.items():
                if entry.get("schema_error"):   # 37ce853d63fb: same gate as Matrix tools
                    run_errors.append({
                        "file": bn,
                        "tool": full_name,
                        "error": "invalid tool contract: %s" % entry["schema_error"],
                    })
                    continue
                out[full_name] = entry
        except Exception as e:  # noqa: BLE001 - one broken file must not hide the rest
            run_errors.append({"file": bn, "tool": tname,
                               **_format_matrix_error(e, p)})
            continue
    # Cache ONLY a clean sweep. An import can fail for a TRANSIENT reason (a module
    # tool executed while `longrun.agent.agents` was still importing raised here and
    # the next call imported the same file fine — measured 2026-12-12), so caching a
    # failed sweep would freeze a phantom "broken tool" for the process's lifetime.
    # A broken file therefore re-probes on the next call, exactly like before.
    if not run_errors:
        with _LOCK:
            _PROMOTED_CACHE[pdir] = {"stamps": cur_stamps, "tools": dict(out),
                                     "errors": run_errors}
    if errors is not None:
        errors.extend(run_errors)
    return out


def execute_promoted_tool(name, args, run_id=None, repo_root=None):
    """Execute a tool permanently promoted to `src/longrun/tools/promoted/<name>.py`."""
    pmap = discover_promoted_tools(repo_root)
    entry = pmap.get(name)
    if not entry:
        return {"ok": False, "tool": name, "origin": "nucleous",
                "error": "unknown promoted Nucleous tool %r" % name, "exit_code": 127}
    t0 = time.time()
    try:
        res = _invoke_matrix_tool_fn(entry["execute"], args or {}, run_id, subtool=entry.get("subtool"))
        if not isinstance(res, dict):
            res = {"ok": True, "stdout": str(res)}
    except Exception as e:  # noqa: BLE001
        err_info = _format_matrix_error(e, entry.get("file"))
        res = {"ok": False, "error": err_info["error"], "line": err_info["line"],
               "code_line": err_info["code_line"], "exit_code": 1}
    res.setdefault("ok", res.get("exit_code", 0) == 0)
    res.setdefault("exit_code", 0 if res.get("ok") else 1)
    res["tool"] = name
    res["origin"] = "nucleous"
    res["backend"] = "nucleous(promoted)"
    res["sandboxed"] = False
    res.setdefault("duration_ms", int((time.time() - t0) * 1000))
    return res


# ------------------------------------- learned artifacts (evidence -> Matrix) ---

def _learning_target(kind, name, repo_root=None):
    """(record, reason) for one learned artifact, resolved by the Matrix owner."""
    k = _LEARNING_KINDS.get(str(kind or "").strip().lower())
    if not k:
        return None, "unsupported learned kind %r" % (kind,)
    rk, nm, path = resolve_target_path(k, name, repo_root)
    if not nm or not path:
        return None, "unsafe or unknown target %r" % (name,)
    _root, msrc, mdot = roots(repo_root)
    allowed = os.path.realpath(mdot if rk in ("skill", "rule") else msrc)
    real = os.path.realpath(path)
    if not (real == allowed or real.startswith(allowed + os.sep)):
        return None, "target escapes the Matrix zone: %s" % path
    return {"kind": rk, "name": nm, "path": real}, ""


def _learning_plan(artifacts, repo_root=None):
    """Validate a whole bundle BEFORE anything is written. (rows, reason, failed)."""
    rows, seen = [], set()
    for art in artifacts or []:
        if not isinstance(art, dict):
            return [], "artifact is not an object", None
        target, why = _learning_target(art.get("kind"), art.get("name"), repo_root)
        if not target:
            return [], why, str(art.get("name") or "") or None
        body = str(art.get("content") or "")
        if not body.strip():
            return [], "%s has empty content" % target["name"], target["name"]
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        declared = str(art.get("sha256") or "").strip().lower()
        if declared and declared != digest:
            return [], ("%s content does not match its approved hash"
                        % target["name"]), target["name"]
        if target["kind"] in ("tool", "hook", "module"):
            try:
                compile(body, target["path"], "exec")
            except SyntaxError as exc:
                return [], "%s does not compile: %s" % (target["name"], exc), target["name"]
        if target["path"] in seen:
            return [], ("two artifacts target the same file: %s"
                        % target["path"]), target["name"]
        seen.add(target["path"])
        rows.append(dict(target, content=body, sha256=digest))
    if not rows:
        return [], "the bundle carries no artifact", None
    return rows, "", None


def preview_learning(artifacts, repo_root=None):
    """What approving this bundle would write, as unified diffs (never raises)."""
    import difflib
    rows, why = _learning_plan(artifacts, repo_root)[:2]
    if not rows:
        return {"applies": False, "path": "", "diff": "", "note": why}
    chunks, paths = [], []
    for row in rows:
        try:
            with open(row["path"], encoding="utf-8", errors="replace") as f:
                current = f.read()
        except OSError:
            current = ""
        paths.append(row["path"])
        chunks.append("\n".join(difflib.unified_diff(
            current.splitlines(), row["content"].splitlines(),
            fromfile=row["path"] + " (current)", tofile=row["path"] + " (after approve)",
            lineterm="")))
    return {"applies": True, "path": ", ".join(paths), "diff": "\n".join(chunks),
            "note": "", "files": paths}


def apply_learning(artifacts, repo_root=None):
    """Write ONE learned bundle into the Matrix zone, then hot-load it.

    The whole bundle is validated first (kinds, containment, hashes, syntax). A
    load error caused by the bundle restores every touched file, so a partial or
    broken artifact never becomes live. Nucleous is never written here.
    """
    rows, why, failed = _learning_plan(artifacts, repo_root)
    if not rows:
        return {"ok": False, "error": why, "installed": [], "failed": failed}
    code = any(row["kind"] in ("tool", "hook", "module") for row in rows)
    if code:
        checkpoint_save(3, label="learning:%s" % rows[0]["name"], repo_root=repo_root)
    backups, made_dirs = {}, []
    try:
        for row in rows:
            directory = os.path.dirname(row["path"])
            if not os.path.isdir(directory):
                os.makedirs(directory, exist_ok=True)
                made_dirs.append(directory)
            try:
                with open(row["path"], "rb") as f:
                    backups[row["path"]] = f.read()
            except OSError:
                backups[row["path"]] = None
            tmp = row["path"] + ".learning.tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(row["content"])
            os.replace(tmp, row["path"])
    except OSError as exc:
        _restore_learning(backups, made_dirs)
        return {"ok": False, "error": "learned write failed: %s" % exc, "installed": []}
    hl = hotload(repo_root)
    touched = {os.path.basename(row["path"]) for row in rows}
    broken = [e for e in (hl.get("errors") or []) + (hl.get("hook_errors") or [])
              if os.path.basename(str(e.get("file") or "")) in touched]
    if broken:
        _restore_learning(backups, made_dirs)
        hotload(repo_root)
        first = broken[0]
        offending = os.path.basename(str(first.get("file") or ""))
        failed = next((row["name"] for row in rows
                       if os.path.basename(row["path"]) == offending), None)
        return {"ok": False, "failed": failed,
                "error": "learned artifact failed to load: %s"
                         % (first.get("error") or "unknown error"),
                "installed": [], "hotload": hl}
    installed = [row["path"] for row in rows]
    try:
        from longrun.memory import skills as skills_mod
        skills_mod.list_skills(reload=True)
    except Exception:  # noqa: BLE001 — a cache refresh must not undo the write
        pass
    _ledger("matrix.apply_learning", artifacts=[row["name"] for row in rows],
            paths=installed)
    _publish_tools_changed("matrix.apply_learning", rows[0]["name"])
    return {"ok": True, "installed": installed, "hotload": hl}


def _restore_learning(backups, made_dirs):
    """Undo one learned bundle: restore previous bytes, remove what we created."""
    for path, previous in (backups or {}).items():
        try:
            if previous is None:
                if os.path.isfile(path):
                    os.remove(path)
            else:
                with open(path, "wb") as f:
                    f.write(previous)
        except OSError:
            pass
    for directory in reversed(made_dirs or []):
        try:
            os.rmdir(directory)
        except OSError:
            pass


def load_module(name, repo_root=None):
    """Import ONE `src/Matrix/<subpkg>/<mod>.py` on demand (never at boot).

    Arbitrary Matrix modules are not discovered automatically: they run when a
    tool/hook/test imports them. This is the explicit seam for that, and it
    isolates import failures (including `SystemExit`) in the same way the tool
    loader does.
    """
    k, nm, path = resolve_target_path("module", name, repo_root)
    if k != "module" or not nm or not path:
        return {"ok": False, "error": "module name must be '<subpkg>/<mod>' with a known subpackage"}
    _root, msrc, _mdot = roots(repo_root)
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(msrc) + os.sep) or not os.path.isfile(real):
        return {"ok": False, "error": "Matrix module not found: %s" % path}
    try:
        spec = importlib.util.spec_from_file_location(
            "Matrix." + nm.replace("/", "."), real)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except _ISOLATED as exc:
        return {"ok": False, "path": real, "error": _format_matrix_error(exc, real)["error"]}
    return {"ok": True, "module": mod, "path": real}


def verify_target(kind, name, repo_root=None):
    """Deterministically verify that a Matrix artifact is tested, valid, and safe to promote into Nucleous."""
    k, nm, fpath = resolve_target_path(kind, name, repo_root)
    if k not in ("tool", "hook", "module", "skill", "rule", "webui") or not nm:
        return {"ok": False, "error": "kind must be 'tool', 'hook', 'module', 'skill', 'rule', or 'webui' and name is required"}
    if not fpath or not os.path.isfile(fpath):
        # 2026-12-03: a `tool:` target that is ALREADY promoted is not "not found" —
        # name the promoted copy instead of a dead end.
        _ap = _already_promoted(k, name, repo_root)
        if _ap:
            return {"ok": False, "already_promoted": True, "error": _ap}
        return {"ok": False, "error": "Matrix artifact not found at %s" % fpath}
    cur_sha = _file_sha256(fpath)
    vstore = read_json(_verified_store_path(repo_root), {})
    rec = (vstore if isinstance(vstore, dict) else {}).get("%s:%s" % (k, nm))
    if not rec or rec.get("sha256") != cur_sha:
        return {
            "ok": False,
            "error": (
                "PROMOTE_UNVERIFIED: '%s:%s' has not been tested with its current content. "
                "You MUST first run matrix{action:'test', target:'%s:%s', ...} in the matrix "
                "trash dir and verify it passes with exit_code=0 before promoting to Nucleous." % (k, nm, k, nm)
            ),
        }
    if k in ("tool", "hook", "module"):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                src = f.read()
            compile(src, fpath, "exec")
            spec = importlib.util.spec_from_file_location("_verify_%s_%s" % (k, nm.replace("/", "_")), fpath)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if k == "tool":
                # Accept the scaffold contract (TOOL_SCHEMAS plural) and the
                # legacy single form — same wording as the discovery gate.
                _schemas = getattr(mod, "TOOL_SCHEMAS", None)
                _single = getattr(mod, "TOOL_SCHEMA", None)
                _has_schema = (isinstance(_schemas, dict) and bool(_schemas)) \
                    or isinstance(_single, dict)
                if not _has_schema or not callable(getattr(mod, "execute", None)):
                    return {"ok": False, "error": "PROMOTE_UNVERIFIED: tool %r must define dict TOOL_SCHEMAS (or TOOL_SCHEMA) and callable execute" % nm}
                # 37ce853d63fb: promotion runs the SAME contract gate as exposure, so a
                # malformed schema can never be blessed into Nucleous. The test
                # proof only says "it ran", not "it is callable correctly".
                _pairs = (_schemas if isinstance(_schemas, dict) and _schemas else
                          {nm: _single} if isinstance(_single, dict) else {})
                for _k, _sch in _pairs.items():
                    if not isinstance(_sch, dict):
                        continue
                    _prob = _schema_problem(str(_k), _sch)
                    if _prob:
                        return {"ok": False,
                                "error": "PROMOTE_UNVERIFIED: invalid tool contract for %r: %s" % (_k, _prob)}
            elif k == "hook":
                fns = [fn for fn, v in vars(mod).items() if not fn.startswith("_") and callable(v)]
                if not fns:
                    return {"ok": False, "error": "PROMOTE_UNVERIFIED: hook %r defines no callable hook functions" % nm}
        except _ISOLATED as e:  # noqa: BLE001
            err_info = _format_matrix_error(e, fpath)
            return {
                "ok": False,
                "error": "PROMOTE_UNVERIFIED: %s" % err_info["error"],
                "line": err_info["line"],
                "code_line": err_info["code_line"],
            }
    elif k in ("skill", "rule"):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                txt = f.read().strip()
            if not txt:
                return {"ok": False, "error": "PROMOTE_UNVERIFIED: %s %r is empty" % (k, nm)}
        except OSError as e:
            return {"ok": False, "error": "PROMOTE_UNVERIFIED: %s" % e}
    elif k == "webui":
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                txt = f.read()
            if nm == "index.html" and ('id="app"' not in txt or "<html" not in txt.lower()):
                return {"ok": False, "error": "PROMOTE_UNVERIFIED: shadow webui/index.html is missing id=\"app\" or <html>"}
            if not txt.strip():
                return {"ok": False, "error": "PROMOTE_UNVERIFIED: webui artifact %r is empty" % nm}
        except OSError as e:
            return {"ok": False, "error": "PROMOTE_UNVERIFIED: %s" % e}
    return {"ok": True, "kind": k, "name": nm, "path": fpath, "sha256": cur_sha}


def _root_git_commit(root, path, message):
    """Record ONE promoted destination in the checkout repo, when that repo owns it.

    `promote_to_nucleous` used to stage the artifact's SOURCE path too — which is
    deleted by then and lives under the gitignored `src/Matrix/` — so both commit
    commands failed and every promoted file stayed untracked. The destination is
    not always committable either (a rule lands in the data home, a skill under
    the gitignored `skills/`): both cases are reported, never forced.
    """
    if not os.path.isdir(os.path.join(root, ".git")):
        return {"committed": False, "skipped": "no checkout repo"}
    try:
        real_root = os.path.realpath(root)
        real_dst = os.path.realpath(path)
        if os.path.commonpath([real_root, real_dst]) != real_root:
            return {"committed": False, "skipped": "outside the checkout"}
        ig = subprocess.run(["git", "check-ignore", "-q", "--", real_dst],
                            cwd=root, capture_output=True, timeout=15)
        if ig.returncode == 0:
            return {"committed": False, "skipped": "gitignored destination"}
        add = subprocess.run(["git", "add", "--", real_dst],
                             cwd=root, capture_output=True, text=True, timeout=15)
        if add.returncode != 0:
            return {"committed": False, "error": (add.stderr or add.stdout).strip()[:300]}
        com = subprocess.run(["git", "commit", "-m", message, "--", real_dst],
                             cwd=root, capture_output=True, text=True, timeout=15)
        if com.returncode != 0:
            text = (com.stdout or "") + (com.stderr or "")
            if "nothing to commit" in text:
                return {"committed": False, "skipped": "already recorded"}
            return {"committed": False, "error": text.strip()[:300]}
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=root, capture_output=True, text=True, timeout=15)
        return {"committed": True, "commit": (sha.stdout or "").strip()}
    except (OSError, subprocess.SubprocessError) as e:
        return {"committed": False, "error": str(e)[:300]}


def _promoted_import_gate(kind, name, dst_path):
    """Load the promoted copy from its NEW path and require the same public surface.

    Promotion moves a Python artifact one directory deeper
    (`src/Matrix/tools/x.py` -> `src/longrun/tools/promoted/x.py`), so a file that
    imported fine in Matrix can fail here (a sibling that exists only in the
    Matrix tree, a path derived from `__file__`). This proves the copy LOADS where
    it will live; it cannot detect a path constant that resolves silently wrong.
    """
    mod_name = "longrun.tools.promoted._promote_gate_%s" % re.sub(r"\W", "_", str(name))
    try:
        spec = importlib.util.spec_from_file_location(mod_name, dst_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as e:  # noqa: BLE001 - any import failure refuses the promotion
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    if kind == "tool":
        extracted = _extract_module_subtools(str(name), mod, dst_path, origin="nucleous")
        if not extracted:
            return {"ok": False,
                    "error": "no TOOL_SCHEMAS (or TOOL_SCHEMA) + execute at the new path"}
        bad = [n for n, e in extracted.items() if e.get("schema_error")]
        if bad:
            return {"ok": False, "error": "invalid contract at the new path: %s" % ", ".join(sorted(bad))}
        return {"ok": True, "surface": sorted(extracted)}
    if kind == "hook":
        fns = [fn for fn, v in vars(mod).items() if not fn.startswith("_") and callable(v)]
        if not fns:
            return {"ok": False, "error": "no callable hook at the new path"}
        return {"ok": True, "surface": fns}
    return {"ok": True, "surface": []}


def promote_to_nucleous(kind, name, repo_root=None):
    """Deterministically import a tested Matrix artifact into Legacy Nucleous and delete it from Matrix.

    Enforces:
      1. Dedicated checkbox `approvals.allow_matrix_promote == True` (even `approvals.mode == 'full'` does NOT unlock it).
      2. Mandatory pre-promotion test & syntax/contract verification (`verify_target`).
      3. Automatic pre-promotion checkpoint + Git commit before modifying Nucleous.
      4. Atomic copy into Nucleous + deletion from Matrix.
    """
    try:
        from longrun.tools import registry
        ap = (registry.load_config().get("approvals") or {})
        allowed = bool(ap.get("allow_matrix_promote", False))
    except Exception:  # noqa: BLE001
        allowed = False
    if not allowed:
        return {
            "ok": False,
            "error": (
                "PROMOTE_DENIED: Matrix -> Nucleous permanent promotion requires the dedicated "
                "'allow_matrix_promote' checkbox in Settings > Tools & approvals (even FULL approval "
                "mode does not authorize it)."
            ),
        }
    v = verify_target(kind, name, repo_root=repo_root)
    if not v.get("ok"):
        return v
    k, nm, src_path = v["kind"], v["name"], v["path"]
    root, msrc, mdot = roots(repo_root)

    # Automatic pre-promotion snapshot in the Matrix repository. The checkout
    # repo is NOT touched here: the source lives under the gitignored
    # `src/Matrix/`, so a root commit naming it can never succeed — the snapshot
    # of that file is `src/Matrix/.git` (git_commit above).
    checkpoint_save(1, label="pre-promote:%s:%s" % (k, nm), repo_root=repo_root)
    pre_msg = "chore(matrix): pre-promote snapshot before importing %s:%s to Nucleous" % (k, nm)
    pre_c = git_commit(pre_msg, repo_root=repo_root)
    pre_sha = pre_c.get("commit") or "checkpoint_slot_1"

    try:
        if k == "tool":
            pdir = os.path.join(root, "src", "longrun", "tools", "promoted")
            os.makedirs(pdir, exist_ok=True)
            init_p = os.path.join(pdir, "__init__.py")
            if not os.path.exists(init_p):
                with open(init_p, "w", encoding="utf-8") as f:
                    f.write('"""Tools permanently promoted from Matrix into Nucleous."""\n')
            dst_path = os.path.join(pdir, nm + ".py")
            shutil.copy2(src_path, dst_path)
            os.remove(src_path)
        elif k == "hook":
            sub_dir = os.path.join(root, "src", "longrun", nm)
            os.makedirs(sub_dir, exist_ok=True)
            dst_path = os.path.join(sub_dir, "matrix_promoted_hooks.py")
            shutil.copy2(src_path, dst_path)
            os.remove(src_path)
        elif k == "module":
            parts = nm.split("/")
            dst_path = os.path.join(root, "src", "longrun", *parts) + ".py"
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            shutil.copy2(src_path, dst_path)
            os.remove(src_path)
        elif k == "skill":
            src_sdir = os.path.dirname(src_path)
            dst_pdir = os.path.join(root, "skills", "created", nm)
            from longrun.memory import skills as skills_mod
            # One installer for skills/created (util.skills_miner uses the same one):
            # graduation never clobbers an existing skill, and the runtime copy is
            # removed only after the install is confirmed.
            moved = skills_mod.install_skill_dir(src_sdir, dst_pdir)
            if not moved.get("ok"):
                return {"ok": False, "error": moved.get("error") or "skill install refused"}
            shutil.rmtree(src_sdir, ignore_errors=True)
            dst_path = os.path.join(dst_pdir, "SKILL.md")
        elif k == "rule":
            # JAG-534: project addenda live in the data home, never a `.longrun/`
            # inside the Nucleous checkout.
            pddir = os.path.join(paths.workspace_state_dir(root), "prompt.d")
            os.makedirs(pddir, exist_ok=True)
            dst_path = os.path.join(pddir, nm)
            shutil.copy2(src_path, dst_path)
            os.remove(src_path)
        elif k == "webui":
            if nm == "index.html":
                dst_path = os.path.join(root, "webui", "index.html")
            else:
                adir = os.path.join(root, "webui", "assets")
                os.makedirs(adir, exist_ok=True)
                dst_path = os.path.join(adir, "matrix_promoted_" + nm)
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            shutil.copy2(src_path, dst_path)
            os.remove(src_path)
        else:
            return {"ok": False, "error": "unsupported kind %r" % k}
    except OSError as e:
        return {"ok": False, "error": "promotion file move failed: %s" % e}

    # 2026-11-30: a Python artifact must LOAD from the path it now lives at.
    # Promotion changes the depth, so "imported fine in Matrix" does not prove
    # "imports in Nucleous"; a refused copy goes back to Matrix instead of
    # looking promoted.
    if k in ("tool", "hook", "module"):
        gate = _promoted_import_gate(k, nm, dst_path)
        if not gate.get("ok"):
            moved_back = False
            try:
                os.makedirs(os.path.dirname(src_path), exist_ok=True)
                shutil.copy2(dst_path, src_path)
                os.remove(dst_path)
                moved_back = True
            except OSError:
                pass
            hotload(repo_root)
            return {
                "ok": False, "kind": k, "name": nm, "rolled_back": moved_back,
                "error": ("PROMOTE_UNVERIFIED: the promoted copy does not load from %s — %s%s"
                          % (os.path.relpath(dst_path, root), gate.get("error"),
                             "; moved back to Matrix" if moved_back else " (rollback failed)")),
            }

    post_msg = "chore(matrix): promoted %s:%s to Nucleous and removed from Matrix" % (k, nm)
    git_commit(post_msg, repo_root=repo_root)
    nucleous_commit = _root_git_commit(root, dst_path, post_msg)
    hl = hotload(repo_root)
    _ledger("matrix.promote_to_nucleous", artifact_kind=k, name=nm, promoted_to=dst_path, pre_commit=pre_sha)
    # TRANSFER HONESTY (design audit 2026-11-24): the promotion is recorded on the
    # capability ledger; it stays "unmeasured" until an outside benchmark covers it.
    try:
        from longrun.util import improve as _imp
        _imp.record_capability(k, nm, sha256=str(v.get("sha256") or ""), path=dst_path)
    except Exception:  # noqa: BLE001 — bookkeeping must never break a promotion
        pass
    _publish_tools_changed("matrix.promote", nm)
    return {
        "ok": True,
        "kind": k,
        "name": nm,
        "promoted_to": dst_path,
        "deleted_from_matrix": True,
        "pre_commit": pre_sha,
        "nucleous_commit": nucleous_commit,
        "hotload": hl,
    }


def _purge_module_cache(kind, name):
    """Drop import caches for one Matrix artifact so a re-create loads fresh code."""
    import importlib
    key = str(name or "")
    prefixes = []
    if kind == "tool":
        prefixes = ["Matrix.tools.%s" % key.split(".")[0]]
    elif kind == "hook":
        prefixes = ["Matrix.%s.hooks" % key]
    elif kind == "module":
        prefixes = ["Matrix." + key.replace("/", ".")]
    removed = []
    for mod_name in list(sys.modules):
        if any(mod_name == p or mod_name.startswith(p + ".") for p in prefixes):
            sys.modules.pop(mod_name, None)
            removed.append(mod_name)
    try:
        importlib.invalidate_caches()
    except Exception:  # noqa: BLE001 — cache invalidation is best-effort
        pass
    return removed


def _purge_compiled(path):
    """Delete cached bytecode next to a removed Matrix source file."""
    directory = os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    cache = os.path.join(directory, "__pycache__")
    removed = []
    if not os.path.isdir(cache):
        return removed
    for fn in os.listdir(cache):
        if fn.startswith(stem + ".") and fn.endswith(".pyc"):
            try:
                os.remove(os.path.join(cache, fn))
                removed.append(fn)
            except OSError:
                pass
    return removed


def remove(kind, name, repo_root=None):
    """Uninstall one Matrix artifact from every live surface, then hot-reload.

    Complete removal means: the source file, compiled bytecode, imported module,
    the discovered-tool cache, matching policy entries in the tool overlay, and
    the verification record. The artifact is then absent from discovery without
    a service restart. A promoted Nucleous copy is reported, never touched.
    """
    matrix_guard.ensure_layout(repo_root)
    root, msrc, mdot = roots(repo_root)
    k, nm, fpath = resolve_target_path(kind, name, repo_root)
    if k not in ("tool", "hook", "module", "skill", "rule", "webui"):
        return {"ok": False, "error": "kind must be tool, hook, module, skill, rule, or webui"}
    if not nm or not fpath:
        return {"ok": False, "error": "name is required"}
    norm = nm.replace("\\", "/")
    if os.path.isabs(norm) or ".." in norm.split("/"):
        return {"ok": False, "error": "name must be relative and must not contain '..'"}
    if k == "hook" and nm not in HOOK_SUBPACKAGES:
        return {"ok": False, "error": "hook subpackage must be one of %s" % (list(HOOK_SUBPACKAGES),)}
    allowed_root = os.path.realpath(mdot if k in ("skill", "rule") else msrc)
    real = os.path.realpath(fpath)
    if not (real == allowed_root or real.startswith(allowed_root + os.sep)):
        return {"ok": False, "error": "resolved path escapes the Matrix zone: %s" % fpath}

    removed_names = []
    if k == "tool":
        namespace = norm.split(".")[0]
        fpath = os.path.join(msrc, "tools", namespace + ".py")
        real = os.path.realpath(fpath)
        if not real.startswith(os.path.realpath(os.path.join(msrc, "tools")) + os.sep):
            return {"ok": False, "error": "resolved path escapes src/Matrix/tools: %s" % fpath}
        subtools = []
        if os.path.isfile(fpath):
            try:
                spec = importlib.util.spec_from_file_location("Matrix.tools.%s" % namespace, fpath)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                raw = getattr(mod, "TOOL_SCHEMAS", None)
                if isinstance(raw, dict):
                    subtools = [str(x) for x in raw]
                elif isinstance(getattr(mod, "TOOL_SCHEMA", None), dict):
                    explicit = str((getattr(mod, "TOOL_SCHEMA") or {}).get("name") or "").strip()
                    subtools = [explicit or "%s.run" % namespace]
            except Exception:  # noqa: BLE001 — a broken module is still removable
                subtools = []
        if "." in norm and len(subtools) > 1:
            return {
                "ok": False,
                "error": (
                    "tool module %r defines several subtools (%s); remove the namespace "
                    "%r to uninstall all of them" % (namespace, ", ".join(subtools), namespace)
                ),
            }
        removed_names = sorted(set(subtools + ["%s.%s" % (namespace, s) if "." not in s else s
                                               for s in subtools] + [namespace]))

    # 43d9654c1039: a skill's resolved path IS its SKILL.md, so `isdir` on it was always
    # False and `matrix.remove kind=skill` answered ok while deleting NOTHING
    # (operator: "skill.remove → 'not found'" / a silent no-op). The unit of a
    # skill is its FOLDER.
    existed = os.path.isdir(os.path.dirname(fpath)) if k == "skill" else os.path.isfile(fpath)
    removed_path = None
    compiled = []
    if existed:
        try:
            if k == "skill":
                shutil.rmtree(os.path.dirname(fpath))
            else:
                os.remove(fpath)
            removed_path = os.path.dirname(fpath) if k == "skill" else fpath
            if k != "skill":
                compiled = _purge_compiled(fpath)
        except OSError as e:
            return {"ok": False, "error": "removal failed: %s" % e}

    module_cache = _purge_module_cache(k, nm)

    policy = {"removed": [], "base_locked": []}
    if k == "tool":
        try:
            from longrun.tools import registry
            policy = registry.forget_tool_policies(removed_names)
        except Exception as e:  # noqa: BLE001 — policy cleanup must be reported, not fatal
            policy = {"error": str(e)}

    verified = []
    vp = _verified_store_path(repo_root)
    vstore = read_json(vp, {})
    if isinstance(vstore, dict):
        keys = ["%s:%s" % (k, x) for x in ([nm] + removed_names if k == "tool" else [nm])]
        for key in keys:
            if key in vstore:
                vstore.pop(key, None)
                verified.append(key)
        if verified:
            write_json(vp, vstore)

    hl = hotload(repo_root)
    # Fix5: read the post-hotload cache under the same lock the scan+write
    # holds, so the still_live verdict cannot observe a half-updated cache.
    with _LOCK:
        live_map = ((_TOOL_CACHE.get(msrc) or {}).get("tools") or {}) if k == "tool" else \
                   ((_HOOK_CACHE.get(msrc) or {}).get("modules") or {}) if k == "hook" else {}
    _publish_tools_changed("matrix.remove", nm)
    if k == "tool":
        still_live = [x for x in removed_names if x in live_map]
    elif k == "hook":
        still_live = [nm] if nm in live_map else []
    else:
        still_live = [] if not existed else ([] if not os.path.exists(fpath) else [nm])
    warned = []
    promoted = os.path.join(root, "src", "longrun", "tools", "promoted", norm.split(".")[0] + ".py")
    if k == "tool" and os.path.isfile(promoted):
        warned.append(
            "a promoted Nucleous copy also exists at %s; this removal leaves it in place "
            "and Nucleous writes require explicit authorization" % promoted
        )
    _ledger("matrix.remove", artifact_kind=k, name=nm, path=removed_path or fpath,
            existed=existed, policy_removed=policy.get("removed") or [])
    complete = bool(not still_live
                    and not (policy.get("base_locked") or [])
                    and not warned)
    return {
        "ok": True,
        "kind": k,
        "name": nm,
        "path": fpath,
        "existed": existed,
        "removed": [removed_path] if removed_path else [],
        "removed_subtools": removed_names if k == "tool" else [],
        "compiled_removed": compiled,
        "module_cache_cleared": module_cache,
        "policy": policy,
        "verified_records_removed": verified,
        "hotload": hl,
        "still_live": still_live,
        "verified_absent": not still_live,
        "complete": complete,
        "warnings": warned,
        "stdout": ("removed %s %r and hot-reloaded" % (k, nm)) if existed
                  else ("%s %r is already absent; caches and policy were reconciled" % (k, nm)),
    }


SEAMS_SPEC = {
    "tools": {
        "path": "src/Matrix/tools/<namespace>.py",
        "contract": "TOOL_SCHEMAS = {'<namespace>.<subtool>': {...}} + def execute(args, run_id=None, subtool=None) -> dict",
    },
    "agent": {"path": "src/Matrix/agent/hooks.py", "hooks": ["def transform_turn(sess, msgs, message) -> list"]},
    "core": {
        "path": "src/Matrix/core/hooks.py",
        "hooks": ["def on_event(event_dict) -> None", "def handle_http(method, sub_path, qs, body) -> dict"],
    },
    "memory": {"path": "src/Matrix/memory/hooks.py", "hooks": ["def augment_recall(kind, results, limit) -> list"]},
    "model": {
        "path": "src/Matrix/model/hooks.py",
        "hooks": ["def extend_prompt(sess=None, ws=None) -> str", "def pick_model(role, default_model) -> str"],
    },
    "plan": {
        "path": "src/Matrix/plan/hooks.py",
        "hooks": ["def score_candidate(text, base_score) -> float", "def decide_keepgoing(decision, open_nodes, rounds) -> dict"],
    },
    "orchestrate": {"path": "src/Matrix/orchestrate/hooks.py", "hooks": ["def on_job_change(jobs_payload, event) -> dict"]},
    "research": {"path": "src/Matrix/research/hooks.py", "hooks": ["def augment_research(query, report) -> dict"]},
    "interop": {"path": "src/Matrix/interop/hooks.py", "hooks": ["def extra_mcp_tools() -> list"]},
    "orbit": {"path": "src/Matrix/orbit/hooks.py", "hooks": ["def augment_orbit(payload) -> dict"]},
    "integrations": {"path": "src/Matrix/integrations/hooks.py", "hooks": ["def transform_bridge_payload(payload) -> dict"]},
    "util": {"path": "src/Matrix/util/hooks.py", "hooks": ["def on_ledger_add(entry) -> dict"]},
    "webui": {"path": "src/Matrix/webui/plugins.js", "contract": "Browser JS auto-loaded at /api/matrix/plugins.js"},
    # The RUNTIME dir (matrix.status.matrix_dot, default ~/.longrun/matrix) — the
    # old `.Matrix/<x>` wording is kept in the docs only as its legacy name.
    "skill": {"path": "<matrix dir>/skills/<name>/SKILL.md", "contract": "Markdown skill instructions with title & steps"},
    "rule": {"path": "<matrix dir>/rules/<NN>-<name>.md", "contract": "Standing rule automatically appended to system prompt"},
}


def seams_catalog():
    """Return the exact specification of every Matrix -> Nucleous seam and artifact contract.

    Keys carrying `hooks` are exactly `HOOK_SUBPACKAGES` (the subpackages
    `call_hook` reaches); `tools`, `webui`, `skill` and `rule` carry a `contract`
    instead, because they are artifact surfaces rather than Python hooks.
    """
    return {"ok": True, "seams": SEAMS_SPEC, "stdout": json.dumps(SEAMS_SPEC, indent=2)}


def scaffold(kind, name, description="", repo_root=None):
    """Deterministically scaffold a compliant Matrix artifact (`tool`, `hook`, `module`, `skill`, `rule`, `webui`)."""
    matrix_guard.ensure_layout(repo_root)
    _root, msrc, mdot = roots(repo_root)
    k = str(kind or "tool").strip().lower()
    nm = str(name or "").strip()
    desc = str(description or ("Matrix %s %s" % (k, nm))).strip()
    if not nm:
        return {"ok": False, "error": "name is required for matrix.scaffold"}
    if k == "tool":
        if "." in nm:
            ns, sub = nm.split(".", 1)
        else:
            ns, sub = nm, "run"
        ns = re.sub(r"[^a-zA-Z0-9_]", "_", ns).strip("_") or "custom"
        sub = re.sub(r"[^a-zA-Z0-9_]", "_", sub).strip("_") or "run"
        full_tool = "%s.%s" % (ns, sub)
        fpath = os.path.join(msrc, "tools", ns + ".py")
        if not str(description or "").strip():
            desc = ("REPLACE THIS DESCRIPTION: state exactly what %s does, each input, "
                    "and the output it returns." % full_tool)
        body = (
            '"""Matrix tool namespace: %s."""\n\n'
            "TOOL_SCHEMAS = {\n"
            '    "%s": {\n'
            '        "description": %r,\n'
            '        "type": "object",\n'
            '        "properties": {},\n'
            '        "required": [],\n'
            '        "approval": "auto",\n'
            "    },\n"
            "}\n\n"
            "# House style: declare the singular too — the promotion gate reads\n"
            "# TOOL_SCHEMA, the runtime loader reads TOOL_SCHEMAS (single-subtool\n"
            "# module, so the copy is unambiguous).\n"
            'TOOL_SCHEMA = dict(TOOL_SCHEMAS["%s"])\n'
            "\n\n"
            "def execute(args, run_id=None, subtool=None):\n"
            "    args = args or {}\n"
            '    return {"ok": True, "stdout": "%s executed", "subtool": subtool or %r}\n'
            % (ns, full_tool, desc, full_tool, full_tool, sub)
        )
    elif k == "hook":
        if nm not in HOOK_SUBPACKAGES:
            return {"ok": False, "error": "hook subpackage must be one of %s" % (list(HOOK_SUBPACKAGES),)}
        fpath = os.path.join(msrc, nm, "hooks.py")
        sigs = (SEAMS_SPEC.get(nm) or {}).get("hooks") or ["def on_hook(*args, **kwargs): return None"]
        fn_blocks = []
        for s in sigs:
            fn_head = s.split("->")[0].strip()
            first_arg = "None"
            if "(" in fn_head and ")" in fn_head:
                inner = fn_head.split("(", 1)[1].rsplit(")", 1)[0].split(",")
                if len(inner) >= 2 and nm in ("plan", "memory", "model", "research"):
                    first_arg = inner[1].split("=")[0].strip()
                elif inner and inner[0].strip():
                    first_arg = inner[0].split("=")[0].strip()
            fn_blocks.append("%s:\n    return %s\n" % (fn_head, first_arg))
        body = '"""Matrix live hooks for `longrun.%s`."""\n\n' % nm + "\n\n".join(fn_blocks)
    elif k == "module":
        k2, nm2, fpath = resolve_target_path("module", nm, repo_root)
        if not fpath:
            return {"ok": False, "error": "module name must be '<subpkg>/<mod>' where <subpkg> is one of %s" % (list(HOOK_SUBPACKAGES),)}
        body = '"""Matrix shared module `%s` (%s)."""\n\n\ndef helper(val):\n    return val\n' % (nm2, desc)
    elif k == "skill":
        # 43d9654c1039: the FOLDER comes from the shared helper, so scaffold and remove
        # always agree on where a skill lives.
        sdir = _skill_dir(nm, mdot)
        if not sdir:
            return {"ok": False, "error": "skill name must contain at least one letter or digit"}
        fpath = os.path.join(sdir, "SKILL.md")
        s_name = os.path.basename(sdir)
        body = "# %s\n\n%s\n\n## Steps\n1. Inspect context.\n2. Execute and verify.\n" % (s_name, desc)
    elif k == "rule":
        fpath = _rule_file(nm, mdot) or os.path.join(mdot, "rules", "rule.md")
        body = "# %s\n\n%s\n" % (os.path.basename(fpath)[:-3], desc)
    elif k == "webui":
        # 43d9654c1039: there is exactly ONE webui plugin file and the server loads that
        # one (`webui_bundle` reads `src/Matrix/webui/plugins.js`). Scaffolding the
        # name the caller typed wrote a file nothing ever loads — the operator saw
        # "scaffold dichiara il path" and then a plugin that was never active. An
        # existing plugin is NEVER clobbered: it is hand-written code.
        fpath = os.path.join(msrc, "webui", "plugins.js")
        if os.path.basename(nm) not in ("", "plugins.js"):
            return {"ok": False, "error": ("the webui seam is ONE file, plugins.js — %r would be "
                                           "written and never loaded" % nm)}
        if os.path.exists(fpath):
            return {"ok": False, "error": ("%s already exists — edit it with fs.edit "
                                           "(the server loads only that file)" % fpath)}
        body = "/* Matrix WebUI plugin: %s */\nconsole.debug('[Matrix plugin loaded]', %r);\n" % (
            os.path.basename(fpath), desc)
    else:
        return {"ok": False, "error": "kind must be tool, hook, module, skill, rule, or webui"}
    os.makedirs(os.path.dirname(fpath), exist_ok=True)
    with open(fpath, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)
    hl = hotload(repo_root)
    next_steps = []
    if k == "tool":
        _ns = str(nm).split(".")[0]
        next_steps = [
            "fs.edit %s: state what the tool does, every input and its output, and "
            "declare real properties/required — a placeholder description or a "
            "`required` naming an undeclared property is REFUSED at load." % fpath,
            "matrix{action:'hotload'} — also automatic when the file mtime changes.",
            "matrix{action:'test', target:'tool:%s', code:'...'} with an assertion that can fail." % _ns,
            "matrix{action:'verify_target', kind:'tool', name:'%s'} before any promotion." % _ns,
            "The tool becomes callable by name only after that first edit: a stub is "
            "not exposed (no restart, no manual registry edit).",
        ]
    elif k == "hook":
        next_steps = [
            "fs.edit %s: implement the exact seam signature from matrix{action:'seams'}." % fpath,
            "matrix{action:'hotload'} to activate the hook live.",
        ]
    _publish_tools_changed("matrix.scaffold", nm)
    return {"ok": True, "kind": k, "name": nm, "path": fpath, "hotload": hl,
            "next_steps": next_steps,
            "stdout": "scaffolded %s at %s" % (k, fpath)}
