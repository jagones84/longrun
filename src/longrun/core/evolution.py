#!/usr/bin/env python3
"""Self-evolution controller — the harness rewrites itself in isolated git worktrees.

Real recursive self-improvement, safe by construction (operator decision
2026-12-03). The harness's own code is the immutable Nucleous INSIDE the main
checkout: it can only be changed from an experiment tree, never in place. An
experiment is a real git worktree on branch `evo/<name>` created off a recorded
base commit, and the base commit is tagged BEFORE anything is written. A merge
back into the integration branch tears a restore point first, so the previous
configuration is always one `git reset` away.

Trigger: the operator's `approvals.allow_nucleous_write` checkbox IS the
self-evolution switch. Off ⇒ every SELF write action refuses. On ⇒ the agent may
build the evolutionary tree. The agent perceives the switch through
`prompt_section_text` (prompt section `self-evolve`).

ONE tool, `evolve`, with two TARGETS: `self:true` is the harness ITSELF (the shape
above, gated by the operator switch); the DEFAULT (self:false) is the ACTIVE
WORKSPACE — any codebase the agent is working in, ungated, on that repo's own
current branch. The git flow (worktree, tagged base, review, merge, harmonising a
conflict in the worktree with `rebase{resolve:true}` + `continue{name}`) is the
same for both; only the repo, the branch, the worktrees root and the gate differ.

Shape (validated by `2609.37834` *Mixture of Self-Improving Branches* and
`2607.13683` *Self-Evolving Agent Harnesses via Gated Semantic
Quality-Diversity* — search organised into separate branches, gated admission):

  integration branch  Experimental-Refactor   (the agent merges here, may push)
  experiment branch   evo/<name>              (one per experiment, its own tree)
  base tag            evo/base-<name>         (the restore point of the base)
  restore tag         evo/restore-<ts>        (pre-merge / manual save point)
  backup branch       master                  (OPERATOR ONLY, never the agent)

Git is the only dependency and every call returns a dict; no network unless the
caller asks to push. `review` runs ONE `reviewer`-role AI pass (skippable with
`ai=False`, which the merge gate uses) — every other call is model-free, so the
controller runs headless (batch) and inside a chat turn alike.
"""
import contextlib
import errno
import functools
import inspect
import json
import os
import re
import subprocess
import sys
import threading
import time

from longrun.util import paths
from longrun.util.paths import REPO_ROOT as REPO

EVO_PREFIX = "evo/"
TAG_PREFIX = "evo/"
#: Branch names the agent may NEVER move: the operator alone fast-forwards master.
PROTECTED_BRANCHES = ("master", "main")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
_DEFAULT_MERGE_BRANCH = "Experimental-Refactor"
#: A meta-value not present because it is the flag the whole module turns on.
_FLAG = "approvals.allow_nucleous_write"


def _defaults():
    return {
        "worktrees_root": os.environ.get("LONGRUN_EVO_ROOT")
        or os.path.join(os.path.expanduser("~"), ".config", "superpowers",
                        "worktrees", "longrun"),
        "base_branch": os.environ.get("LONGRUN_EVO_BASE") or _DEFAULT_MERGE_BRANCH,
        "merge_branch": os.environ.get("LONGRUN_EVO_MERGE") or _DEFAULT_MERGE_BRANCH,
        # No push remote by DEFAULT: this repository is cloned by anyone, so `origin`
        # is the SHARED upstream — pushing there is wrong. Experiments stay LOCAL; a
        # user who wants to publish merges into THEIR OWN fork and sets this to it.
        "remote": os.environ.get("LONGRUN_EVO_REMOTE") or "",
    }


def _cfg_self():
    """The SELF target's config: the `evo:` block of `config/tools.yaml` over the
    defaults (fail-open).

    The `LONGRUN_EVO_*` env vars WIN over the file, so the battery / a CI run can
    point the whole controller at a fixture repository and a throwaway worktrees
    root without touching the shipped config.
    """
    out = _defaults()
    try:
        from longrun.tools import registry
        got = registry.section_config("evo", out)
        if isinstance(got, dict):
            out = got
    except Exception:  # noqa: BLE001 — a missing config is just the defaults
        pass
    for env, key in (("LONGRUN_EVO_ROOT", "worktrees_root"),
                     ("LONGRUN_EVO_BASE", "base_branch"),
                     ("LONGRUN_EVO_MERGE", "merge_branch"),
                     ("LONGRUN_EVO_REMOTE", "remote")):
        v = os.environ.get(env)
        if v:
            out[key] = v
    # The shipped `evo.worktrees_root` is written with a `~`; expand it here so a
    # config value (which wins over the default) is never a literal `~` directory.
    root = out.get("worktrees_root")
    if isinstance(root, str) and root:
        out["worktrees_root"] = os.path.expanduser(root)
    return out


def _cfg():
    """The config the CALL evolves: the active TARGET's, else the harness (SELF) one."""
    t = _active()
    if t is not None:
        return {"worktrees_root": t.get("worktrees_root"),
                "base_branch": t.get("base_branch"),
                "merge_branch": t.get("merge_branch"),
                "remote": t.get("remote") or ""}
    return _cfg_self()


def _enabled_self():
    """True only when the operator flipped the self-evolution switch (SELF target).

    Read dynamically from the live config (like `allow_matrix_promote`) so the
    Settings checkbox applies without a restart. Anything unreadable ⇒ OFF.
    `LONGRUN_EVO_ENABLED` is a test/CI seam (same idiom as `LONGRUN_OPTIMIZER`):
    when set it decides, so the deterministic battery never touches live config.
    """
    env = os.environ.get("LONGRUN_EVO_ENABLED")
    if env is not None and str(env).strip() != "":
        return str(env).strip().lower() not in ("0", "false", "no", "off")
    try:
        from longrun.tools import registry
        ap = (registry.load_config() or {}).get("approvals") or {}
        return bool(ap.get("allow_nucleous_write", False))
    except Exception:  # noqa: BLE001
        return False


def enabled():
    """True when THIS call may write: the active target decides, else the SELF switch.

    A SELF target (the harness rewriting itself) is gated by the operator's
    `allow_nucleous_write` switch, which the agent can never enable. A GENERIC target
    evolves the operator's OWN active workspace repo: it is a normal, ungated write —
    the git discipline, not a switch, is what keeps it safe.
    """
    t = _active()
    if t is not None:
        return bool(t.get("enabled"))
    return _enabled_self()


# --------------------------------------------------------------- the TARGET ---
# A call evolves ONE repository: the harness ITSELF (SELF — gated by the operator
# switch) or the ACTIVE WORKSPACE (GENERIC — any codebase the agent is working in).
# The choice is resolved ONCE per call into a thread-local target that the module's
# helpers (`repo_root`/`_cfg`/`enabled`/`_worktree_path`) read, so the git flow is
# IDENTICAL for both and nothing below branches on it.
_TGT = threading.local()


def _active():
    return getattr(_TGT, "tgt", None)


def _sess_of():
    """The session id the CURRENT call carried, or "" — the target's own field.

    `_targeted` POPS `sess` out of the kwargs and resolves it into the target, so this
    is the ONE place a verb reads it (autodebug 20270101-0534).
    """
    return str((_active() or {}).get("session") or "").strip()


def self_target():
    """True when THIS call evolves the harness itself (the SELF target).

    2026-12-30 (autodebug 20261230-1225): the test was the `self` FLAG only, so an
    evolve call from the longrun workspace that omitted `self:true` resolved to the
    SAME repo + branch but counted as a generic target — and `merge` then skipped
    `_run_badge_sync`/`_run_arch_sync`. Six merges landed a stale README badge
    that way. The target's REPO is what makes it the harness, not the spelling of
    the call: a resolved repo equal to REPO is SELF.
    """
    tgt = _active() or {}
    if tgt.get("self"):
        return True
    repo = str(tgt.get("repo") or "")
    if repo:
        try:
            if os.path.realpath(repo) == os.path.realpath(REPO):
                return True
        except Exception:  # noqa: BLE001 — a path compare must never raise
            pass
    return False


def _slug(path):
    import hashlib
    return hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:12]


def _git_toplevel(path):
    """The git top-level of `path`, or '' when it is missing / not a repo."""
    if not path or not os.path.isdir(path):
        return ""
    r = _git(["rev-parse", "--show-toplevel"], cwd=path)
    return (r["out"] or "").strip() if r["ok"] else ""


def _workspace_dir(sess=None):
    """The workspace folder for a call: a session dict OR a session ID, else the default.

    A tool handler receives `run_id` = the CALLING SESSION's id, so `evolve` can target the
    folder that session actually works in — not only the configured default workspace.
    """
    try:
        from longrun.memory import rules
        if isinstance(sess, str) and sess:
            try:
                from longrun.memory import stores
                sess = stores.load_session(sess)
            except Exception:  # noqa: BLE001 — no store is just "no session workspace"
                sess = None
        return rules.resolve_workspace(sess if isinstance(sess, dict) else None)
    except Exception:  # noqa: BLE001 — a broken resolver is not a crash here
        return ""


def resolve_target(self_flag=True, sess=None, repo=""):
    """The repo + config a call evolves.

    self_flag=True  -> the harness ITSELF (longrun): the operator switch gates every
                       write; the merge/base branch and remote come from `config/tools.yaml`.
    self_flag=False -> the ACTIVE WORKSPACE repo (any codebase): an explicit `repo` wins,
                       else the session workspace (else the configured one). Not
                       switch-gated — it evolves the operator's OWN project.
    """
    if self_flag:
        cfg = _cfg_self()
        return {"self": True,
                "repo": os.environ.get("LONGRUN_EVO_REPO") or REPO,
                "worktrees_root": cfg.get("worktrees_root"),
                "base_branch": cfg.get("base_branch"),
                "merge_branch": cfg.get("merge_branch"),
                "remote": cfg.get("remote") or "",
                # WHO asked for the experiment: `create` records it in the worktree
                # owner registry, so `git.worktrees` can answer `alive`/`orphan` for
                # a tree whose PATH carries the project and not the session.
                "session": str(sess or ""),
                "enabled": _enabled_self()}
    root = _git_toplevel(repo) or _git_toplevel(_workspace_dir(sess))
    if not root:
        return {"self": False, "repo": "", "enabled": False,
                "error": ("no git repository in the active workspace — pass `repo:<path>` "
                          "or point the session workspace at a git checkout")}
    branch = _current_branch(root) or "HEAD"
    return {"self": False, "repo": root,
            "worktrees_root": os.path.join(paths.DATA_DIR, "evo-worktrees", _slug(root)),
            "base_branch": branch, "merge_branch": branch, "remote": "",
            "session": str(sess or ""),
            "enabled": True}


@contextlib.contextmanager
def _target_ctx(self_flag=True, sess=None, repo=""):
    prev = getattr(_TGT, "tgt", None)
    try:
        _TGT.tgt = resolve_target(self_flag, sess, repo)
        yield _TGT.tgt
    finally:
        _TGT.tgt = prev


def _targeted(fn):
    """Resolve the call's target once (a nested call keeps the already-active one)."""
    @functools.wraps(fn)
    def _w(*args, **kw):
        if _active() is not None and not ({"self_flag", "sess", "repo"} & set(kw)):
            return fn(*args, **kw)          # nested: keep the active target
        sf = bool(kw.pop("self_flag", True))
        sess = kw.pop("sess", None)
        rp = kw.pop("repo", "")
        with _target_ctx(sf, sess, rp):
            return fn(*args, **kw)
    return _w


def repo_root():
    # The active target's repo; else `LONGRUN_EVO_REPO` (the test/CI seam), else the
    # harness checkout — the SELF default when no target was resolved.
    t = _active()
    if t is not None and t.get("repo"):
        return t["repo"]
    return os.environ.get("LONGRUN_EVO_REPO") or REPO


# ------------------------------------------------------------------- git core

#: Both author and committer are pinned in code — never inherited: the toolhost
#: injects its own identity unless the caller overrides per-command, and history
#: showed the operator's name with a capital ``A`` while the rule is ``jagones84``.
_GIT_IDENTITY_ENV = {
    "GIT_AUTHOR_NAME": "jagones84",
    "GIT_AUTHOR_EMAIL": "alabard84@hotmail.com",
    "GIT_COMMITTER_NAME": "jagones84",
    "GIT_COMMITTER_EMAIL": "alabard84@hotmail.com",
}


def _git_env():
    """The process env with the pinned git identity, for every git invocation."""
    return dict(os.environ, **_GIT_IDENTITY_ENV)


def _git(args, cwd=None, timeout=60):
    """One git command. Returns `{ok, code, out, err}` — never raises."""
    import subprocess
    try:
        p = subprocess.run(["git", "-C", cwd or repo_root()] + list(args),
                           capture_output=True, text=True, timeout=timeout,
                           env=_git_env())
    except Exception as e:  # noqa: BLE001 — a broken git is data, not a crash
        return {"ok": False, "code": 1, "out": "", "err": "git failed: %s" % e}
    return {"ok": p.returncode == 0, "code": p.returncode,
            "out": p.stdout or "", "err": (p.stderr or "").strip()}


# ----------------------------------------------------- concurrency (RSI 2026-12-03)
# MANY sessions / team leads / subagents may run self-evolution AT ONCE — each in
# its OWN worktree. Even so they all share ONE `.git`: concurrent `worktree add`,
# `merge`, `stash create` (prepare) or `reset --hard` mutate the same refs and the
# same index, and two writers on one index is exactly how a merge corrupts. This is
# a CROSS-PROCESS mutex (a `flock` on the shared git dir) around the MUTATING verbs
# ONLY — reads (`status`/`list`/`diff`/`review`) never take it. Re-entrant within a
# thread (a verb that calls another verb, e.g. `merge` → `prepare`), and it degrades
# to a no-op when `fcntl` or the lock file is unavailable, so an exotic filesystem
# can never make evolution hang or fail.
_LOCK_STATE = threading.local()


#: The ONE lock file name. The repo-wide mutex lives in the COMMON git dir; a
#: worktree's own writer mutex lives in that worktree's PRIVATE git dir
#: (`.git/worktrees/<n>/`), so one name never collides between the two scopes.
_LOCK_NAME = "longrun-evo.lock"

#: How long a second writer waits for a worktree, and the age after which an
#: ownerless `index.lock` is declared STALE and removed (see `_stale_index_lock`).
_WT_WAIT_SECONDS = 20.0
_WT_STALE_SECONDS = 60.0

#: Stable, testable prefix of the refusal — never git's own `index.lock` text.
WORKTREE_WRITER_BUSY = "WORKTREE_WRITER_BUSY"


class WorktreeWriterBusy(RuntimeError):
    """Another writer holds the worktree's git-write lock — refuse, never collide."""


def _abs_git_dir(cwd):
    r = _git(["rev-parse", "--absolute-git-dir"], cwd)
    return (r["out"] or "").strip() if r["ok"] else ""


def _lock_path(cwd=None):
    """The lock file for the CHECKOUT at `cwd` — else for the WHOLE repository.

    `cwd=None` -> the shared COMMON git dir (the repo-wide mutex `evo_lock()`).
    `cwd=<worktree>` -> that worktree's PRIVATE git dir, the ONE-WRITER-PER-
    CHECKOUT mutex `worktree_write_lock()`. git's `index.lock` is per worktree,
    so that is the exact scope where two agents collide (2026-12-31).
    """
    if cwd:
        d = _abs_git_dir(cwd)
    else:
        d = (_git(["rev-parse", "--git-common-dir"])["out"] or "").strip()
        if d and not os.path.isabs(d):
            d = os.path.join(repo_root(), d)
    return os.path.join(d, _LOCK_NAME) if d else None


def _flock_exclusive(path, timeout, deadline=None):
    """Exclusive flock on `path` until `deadline` (or at most `timeout`s).

    `deadline` lets the caller share ONE budget with the rest of its work — a
    lock plus a later wait must not total twice the timeout (evolve.review r3).
    `(None, False)` means the lock could not even be OPENED (no `fcntl` or an
    exotic filesystem): callers degrade to a no-op, as they always have.
    """
    try:
        import fcntl
    except ImportError:
        return None, False
    fh = None
    if path:
        try:
            fh = open(path, "a+")
        except OSError:
            fh = None
    if fh is None:
        return None, False
    if deadline is None:
        deadline = time.time() + max(0.0, float(timeout))
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh, True
        except OSError as exc:
            # ONLY real contention is worth waiting for: another process holds
            # the lock (EACCES/EAGAIN) or a signal interrupted the call (EINTR).
            # Retrying on ANY OSError spun a whole timeout on EBADF/EINVAL and
            # masked a broken descriptor as "busy" (evolve.review round 2).
            if exc.errno == errno.EINTR:
                # a signal storm must not spin past the deadline (round 3)
                if time.time() >= deadline:
                    return fh, False
                continue
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                try:
                    fh.close()
                except OSError:
                    pass
                return None, False
            if time.time() >= deadline:
                return fh, False
            time.sleep(0.1)


def _flock_release(fh, got):
    if fh is None:
        return
    if got:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
    try:
        fh.close()
    except OSError:
        pass


@contextlib.contextmanager
def evo_lock(timeout=40.0):
    """Serialize the MUTATING self-evolution verbs across threads and processes."""
    depth = getattr(_LOCK_STATE, "depth", 0)
    if depth > 0:                      # re-entrant: already held by THIS thread
        _LOCK_STATE.depth = depth + 1
        try:
            yield
        finally:
            _LOCK_STATE.depth -= 1
        return
    fh, got = _flock_exclusive(_lock_path(), timeout)
    _LOCK_STATE.depth = 1
    try:
        yield
    finally:
        _LOCK_STATE.depth = 0
        _flock_release(fh, got)


def _proc_available():
    """True when this OS exposes `/proc` enough to judge a lock's OWNER."""
    return os.path.isdir("/proc") and os.path.exists("/proc/self/comm")


def _proc_writer_scan(path=None, gitdir=None):
    """ONE pass over /proc -> (live WRITER pids, scan_complete).

    A pid is a WRITER when it works on THIS worktree and either
      * IS git (`comm` = git*) — its cwd may be inside the tree, or an explicit
        path option names the tree/git dir; or
      * names the tree's GIT DIR / worktree through an EXPLICIT git path option
        (`-C <p>`, `-C<p>`, `--git-dir=<p>`, `--git-dir <p>`, `--work-tree=`,
        `GIT_DIR=` / `GIT_WORK_TREE=`) — ANY program, not only git: a wrapper, an
        IDE or a libgit2 host writes the same `index.lock` (evolve.review r2).
    A mere MENTION of the path as a plain argument (an editor's file, a grep, an
    agent shell) is NOT a writer: counting those blocked reclamation for ever.
    Paths are compared WHOLE, never as substrings, so a sibling `evo-1` can
    neither be matched by, nor match, `evo-10`.

    THIS process is never a writer of its own lock (threads share the pid).

    `scan_complete` is False when the scan cannot rule out a WRITER: any
    `/proc/<pid>` whose identity (comm) could not be read, or a GIT process
    whose cwd/cmdline/environ could not be read, for a reason other than the
    pid exiting (hidepid, another uid). Then the scan proves NOTHING and no lock
    may be deleted. An unreadable NON-git process (a root daemon) is not
    evidence about this worktree — counting it would disable reclamation on
    every machine with root services (1031 such entries measured here).
    """
    writers = []
    if not _proc_available():
        return writers, False
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return writers, False
    real = os.path.realpath(path) if path else ""
    want = path.rstrip(os.sep) if path else ""
    gdir = gitdir if gitdir is not None else (_abs_git_dir(path) if path else "")
    gdir_real = os.path.realpath(gdir) if gdir else ""
    me = os.getpid()          # THIS process (threads share it) is never a writer
    complete = True
    for pid in pids:
        try:
            with open("/proc/%s/comm" % pid, encoding="utf-8", errors="replace") as f:
                comm = f.read().strip()
        except FileNotFoundError:
            continue          # the pid exited mid-scan: no evidence either way
        except OSError:
            complete = False  # EACCES / hidepid: that owner is UNKNOWN
            continue
        if not path or int(pid) == me:
            continue
        is_git = comm.startswith("git")
        try:
            cwd = os.path.realpath(os.readlink("/proc/%s/cwd" % pid))
        except FileNotFoundError:
            continue
        except OSError:
            # An unreadable entry only UNPROVES the scan when this process could
            # BE a writer: it is git, or its identity (comm) is unknown. A
            # root-owned daemon we cannot inspect is not evidence about this
            # worktree, and treating every one as a suspect would disable
            # reclamation on any machine with root services (measured here:
            # 1031 unreadable /proc entries, all non-git).
            if is_git:
                complete = False
            cwd = ""
        if is_git and cwd and (cwd == real or cwd.startswith(real + os.sep)):
            writers.append(int(pid))
            continue
        cands = []
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                argv = f.read().decode("utf-8", "replace").split("\0")
        except FileNotFoundError:
            continue
        except OSError:
            if is_git:            # same rule as cwd: only a possible writer unproves it
                complete = False
            argv = []
        for i, a in enumerate(argv):
            if not a:
                continue
            if (a in ("-C", "--git-dir", "--work-tree") and i + 1 < len(argv)
                    and not argv[i + 1].startswith("-")):
                # a following TOKEN that is itself a flag is not a path: the s6
                # init daemon runs `-C -B`, and reading `-B` as a relative git
                # path marked the whole scan unproven on this host (2026-12-31)
                cands.append(argv[i + 1])
            elif a.startswith("-C") and len(a) > 2:
                cands.append(a[2:])
            elif a.startswith("--git-dir=") or a.startswith("--work-tree="):
                cands.append(a.split("=", 1)[1])
        try:
            with open("/proc/%s/environ" % pid, "rb") as f:
                env = f.read().decode("utf-8", "replace").split("\0")
            for e in env:
                if e.startswith("GIT_DIR=") or e.startswith("GIT_WORK_TREE="):
                    cands.append(e.split("=", 1)[1])
        except FileNotFoundError:
            pass
        except OSError:
            if is_git:            # same rule as cwd: only a possible writer unproves it
                complete = False
        for cand in cands:
            if not cand:
                continue
            if os.path.isabs(cand):
                p = cand
            elif cwd:
                p = os.path.join(cwd, cand)     # relative to THAT process's cwd
            else:
                # cwd UNKNOWN: a relative candidate cannot be resolved, and
                # realpath() would resolve it against the SCANNER's cwd — a
                # false match or a miss. Fail SAFE: unprove the scan instead of
                # letting a stale lock be declared dead (evolve.review r3).
                complete = False
                continue
            if (os.path.realpath(p) == real or p.rstrip(os.sep) == want
                    or (gdir_real and os.path.realpath(p) == gdir_real)):
                writers.append(int(pid))
                break
    return writers, complete


def _proc_scan_complete():
    """True when EVERY pid's `/proc` entry can be READ — else nothing is proven."""
    return _proc_writer_scan(None)[1]


def _live_git_writers(path):
    """PIDs of live GIT processes working on `path` (Linux /proc; [] elsewhere)."""
    return _proc_writer_scan(path)[0]


def _lock_identity(st):
    """What makes an `index.lock` THE SAME file — inode, size, mtime AND ctime.

    Inode + coarse mtime alone was not enough: a lock RECREATED in the window can
    reuse the inode and land in the same second, and was deleted while live
    (evolve.review round 2). Size and ctime_ns move with any recreation.
    """
    return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _stale_index_lock(path, cap=None, gitdir=None, seen=None):
    """Remove a DEAD writer's `index.lock` in `path`; return the lock path, else "".

    Honest decision, no guessing: git's `index.lock` carries neither a pid nor any
    text, so staleness rests on TWO observable facts — AGE (younger than `cap`
    seconds means a live writer: never touched) and the OS (a live `git` process
    working in this worktree means a live writer, whatever its age). Only an
    OLD, PROCESS-LESS `index.lock` is declared STALE and removed, so a crashed
    git can never block evolution for ever.

    FAIL SAFE: deletion needs POSITIVE proof of death. With no `/proc` to ask,
    nothing is ever deleted — a long-but-live git is never robbed of its index;
    the wait still ends, and the caller gets the named refusal instead.
    """
    if not path:
        return ""
    gitdir = gitdir if gitdir is not None else _abs_git_dir(path)
    if not gitdir:                      # unresolved git dir: never guess a path
        return ""
    lock = os.path.join(gitdir, "index.lock")
    if not os.path.exists(lock):
        return ""
    cap = _WT_STALE_SECONDS if cap is None else float(cap)
    try:
        first = os.stat(lock)
    except OSError:
        return ""
    if time.time() - first.st_mtime < cap:
        return ""
    writers, complete = seen if seen is not None else _proc_writer_scan(path, gitdir)
    if writers or not complete:          # a writer is live, or death is UNPROVEN
        return ""
    try:                                # re-check the SAME file just before unlink
        again = os.stat(lock)
    except OSError:
        return ""
    if _lock_identity(again) != _lock_identity(first):
        return ""
    try:
        os.remove(lock)
    except OSError:
        return ""
    return lock


def _wt_wait_seconds():
    """How long a second writer waits for a worktree (env seam for the test pin)."""
    raw = str(os.environ.get("LONGRUN_EVO_WT_WAIT", "") or "").strip()
    if not raw:
        return _WT_WAIT_SECONDS
    try:
        val = float(raw)
    except ValueError:
        return _WT_WAIT_SECONDS
    if val != val or val in (float("inf"), float("-inf")):   # nan / inf: not bounded
        return _WT_WAIT_SECONDS
    return max(0.0, val)


def _wt_busy_message(path, lock, waited):
    return ("%s: another writer is active on worktree %s (lock %s) — waited %.0fs "
            "and nothing was written; retry once that writer finishes"
            % (WORKTREE_WRITER_BUSY, path, lock, waited))


def _explain_index_lock(err, path):
    """git's raw `index.lock` text -> the SAME named refusal, never the raw error.

    Safety net for a filesystem where `flock` is unavailable: the caller still
    learns WHICH worktree is busy and that another writer holds it.
    """
    e = str(err or "")
    # git's OWN phrasing only (the same rule as `classify_merge_failure`): a bare
    # `index.lock` mention in an unrelated error must not be relabelled a lock
    # collision, losing the real message (evolve.review round 3).
    if "index.lock" not in e or "Unable to create" not in e:
        return ""
    gitdir = _abs_git_dir(path) if path else ""
    lock = os.path.join(gitdir, "index.lock") if gitdir else "index.lock"
    return ("%s: another writer is active on worktree %s (%s already exists) — "
            "nothing was written; retry once that writer finishes"
            % (WORKTREE_WRITER_BUSY, path, lock))


def _wt_name_from_call(args, kw, fn=None):
    """The experiment name a decorated verb was called with, WHEREVER it came from.

    Callers pass it positionally OR by keyword (`name=`, `experiment=`), and the
    old lookup read only `args[0]`/`kw['name']`: any other convention produced an
    EMPTY path, so `worktree_write_lock` silently no-oped and the one-writer
    guarantee was bypassed (evolve.review round 2).
    """
    for key in ("name", "experiment", "n"):
        if kw.get(key):                  # a FALSY keyword never shadows a later one
            return kw[key]
    slots = []
    if fn is not None:
        try:
            slots = list(inspect.signature(fn).parameters)
        except (TypeError, ValueError):
            slots = []
    for i, pname in enumerate(slots):
        if pname in ("name", "experiment", "n") and i < len(args) and args[i]:
            return args[i]               # the SIGNATURE says which slot is the name
    if args and args[0]:
        return args[0]
    return None


#: Stable, testable marker of a verb that could not resolve its worktree and so
#: refused instead of running unprotected.
WORKTREE_LOCK_UNRESOLVED = "WORKTREE_LOCK_UNRESOLVED"


def _wt_serialised(fn):
    """Run a worktree git-write verb under that worktree's ONE-WRITER lock.

    A verb that writes a worktree's index/refs (`commit`, `rebase`,
    `continue_op`, `abort_op`, `abandon`) takes it; contention becomes a clean
    `ok:False` refusal naming the worktree, never git's raw `index.lock` text.
    An UNRESOLVABLE name FAILS CLOSED: no lock can be taken, so nothing runs.
    """
    @functools.wraps(fn)
    def _w(*args, **kw):
        raw = _wt_name_from_call(args, kw, fn)
        n = _valid_name(raw)
        path = _worktree_path(n) if n else ""
        # The SAME resolution the verb itself performs. When the NAME does not
        # resolve (invalid, or no worktree on disk) the verb must answer with its
        # OWN error ('invalid experiment name' / 'unknown experiment') — it then
        # cannot write anything, so nothing is masked and nothing is unprotected
        # (evolve.review round 3).
        if not n or not os.path.isdir(path):
            return fn(*args, **kw)
        # The name AND the tree resolved but no lock path can be derived from it:
        # this is the ONLY case that fails closed, because here the write WOULD
        # happen with the one-writer guarantee silently gone.
        if not _lock_path(path):
            return {"ok": False, "busy": False, "name": n, "worktree": path,
                    "error": ("%s: refusing to run evolve.%s on experiment %r — the "
                              "worktree %s has no derivable lock path, so the "
                              "single-writer lock cannot be taken and nothing was "
                              "done" % (WORKTREE_LOCK_UNRESOLVED, fn.__name__, n,
                                        path))}
        try:
            with worktree_write_lock(path):
                res = fn(*args, **kw)
        except WorktreeWriterBusy as exc:
            return _wt_busy_result(exc, n, path)
        # ONE refusal shape for EVERY decorated verb: when `flock` is unavailable
        # the verb's own git error may still carry git's raw `index.lock` text —
        # map it here, so rebase/continue/abort/abandon answer the SAME way commit
        # does (evolve.review 2026-12-31).
        if isinstance(res, dict) and res.get("ok") is False:
            named = _explain_index_lock(res.get("error"), path)
            if named:
                res = _wt_busy_result(named, n, path)
        return res
    return _w


@contextlib.contextmanager
def worktree_write_lock(worktree=None, timeout=None):
    """ONE WRITER PER CHECKOUT, enforced on an evolve worktree.

    Takes the worktree's OWN flock (`_lock_path(worktree)`) and then waits bounded
    for git's own `index.lock`, clearing it only when it is provably STALE. On
    contention it raises `WorktreeWriterBusy` naming the worktree — so a second
    writer is REFUSED cleanly instead of losing its commit to git's raw
    `index.lock` text (autodebug 2026-12-31). Re-entrant; a no-op without a tree.
    """
    if not worktree or not os.path.isdir(worktree):
        yield
        return
    lock = _lock_path(worktree)
    held = _held_locks()
    if lock and lock in held:                 # re-entrant: this thread owns it
        held[lock] += 1
        try:
            yield
        finally:
            held[lock] -= 1
            if held[lock] <= 0:
                # a 0-count entry left behind LOOKED like ownership for ever,
                # so the next acquire skipped flock entirely (evolve.review r2)
                held.pop(lock, None)
        return
    timeout = _wt_wait_seconds() if timeout is None else float(timeout)
    # ONE deadline for the WHOLE call: the flock wait and the index.lock wait
    # share ONE budget, and the refusal reports the REAL elapsed wait — the old
    # code started a fresh deadline for the second wait (up to 2x timeout) while
    # claiming it had waited only `timeout` (evolve.review round 3).
    started = time.time()
    deadline = started + timeout
    fh, got = _flock_exclusive(lock, timeout, deadline=deadline)
    if fh is not None and not got:
        _flock_release(fh, got)
        raise WorktreeWriterBusy(_wt_busy_message(worktree, lock,
                                                  time.time() - started))
    # `fh is None` = no fcntl / unopenable lock file: no cross-process mutex is
    # available here, so the git index.lock wait below PLUS `_explain_index_lock`
    # on the verb's own git error stay the (weaker) safety net. A single writer
    # is never blocked by that degradation.
    if lock:
        held[lock] = 1
    gitdir = _abs_git_dir(worktree)     # resolved ONCE, outside the wait loop
    index_lock = os.path.join(gitdir, "index.lock") if gitdir else ""
    attempt = 0
    try:
        while index_lock and os.path.exists(index_lock):
            # ONE /proc pass per attempt (it used to spawn git and walk /proc
            # twice every 0.25-4s) with the git dir already resolved above.
            seen = _proc_writer_scan(worktree, gitdir)
            if _stale_index_lock(worktree, gitdir=gitdir, seen=seen):
                break
            if time.time() >= deadline:
                raise WorktreeWriterBusy(_wt_busy_message(worktree, index_lock,
                                                         time.time() - started))
            # back OFF: a full /proc scan every 0.25s starves the writer waited for
            time.sleep(min(4.0, 0.25 * (2 ** attempt)))
            attempt += 1
        yield
    finally:
        if lock:
            held.pop(lock, None)
        _flock_release(fh, got)


def _wt_busy_result(err, n, path):
    """The ONE refusal dict every decorated verb returns on contention."""
    out = {"ok": False, "error": str(err), "name": n,
           "worktree": path, "busy": True}
    if n:
        out["next"] = ("retry evolve once the other writer on %r has finished" % n)
    return out


def _held_locks():
    h = getattr(_LOCK_STATE, "held", None)
    if h is None:
        h = {}
        _LOCK_STATE.held = h
    return h


def _serialised(fn):
    """Run a MUTATING verb under the self-evolution lock (see `evo_lock`)."""
    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        with evo_lock():
            return fn(*args, **kwargs)
    return _wrapped



def _head_sha(cwd=None):
    r = _git(["rev-parse", "HEAD"], cwd)
    return (r["out"] or "").strip() if r["ok"] else ""


def verify_merge_result(sha, target_branch, branch, pre_merge_head):
    """Prove a merge actually landed before any caller may report `ok`.

    Autodebug 2026-12-30: `evolve.merge` returned ok=true with a
    `merge_commit` that `git cat-file -e` could not resolve, the trunk
    unmoved and no restore tag created — a success surface that lies.
    This is the read-back: the claimed commit must exist, be an ancestor
    of the target branch, the branch tip must be integrated into the
    target, and (when the branch was not already integrated) the target
    must have moved from its pre-merge HEAD. Fail closed with the reason.
    """
    sha = str(sha or "").strip()
    if not sha:
        return {"ok": False, "error": "merge verification failed: no merge commit sha reported"}
    if not _git(["cat-file", "-e", "%s^{commit}" % sha])["ok"]:
        return {"ok": False, "error": ("merge verification failed: reported merge commit %s "
                                       "does not resolve (`git cat-file -e` failed) — refusing "
                                       "to report a merge that did not land" % sha[:12])}
    if not _git(["merge-base", "--is-ancestor", sha, target_branch])["ok"]:
        return {"ok": False, "error": ("merge verification failed: reported merge commit %s is "
                                       "not an ancestor of %r" % (sha[:12], target_branch))}
    if branch and not _git(["merge-base", "--is-ancestor", branch, target_branch])["ok"]:
        return {"ok": False, "error": ("merge verification failed: branch %r tip is not an "
                                       "ancestor of %r — the branch was not integrated"
                                       % (branch, target_branch))}
    if pre_merge_head:
        # State must have moved unless the branch was already integrated
        # before this call (a truthful no-op re-merge: tip already ancestor
        # of the pre-merge HEAD).
        already = _git(["merge-base", "--is-ancestor", branch, pre_merge_head])["ok"] if branch else False
        if not already and _head_sha() == pre_merge_head:
            return {"ok": False, "error": ("merge verification failed: %r did not move from its "
                                           "pre-merge HEAD %s" % (target_branch, pre_merge_head[:12]))}
    return {"ok": True}


def _current_branch(cwd=None):
    r = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    b = (r["out"] or "").strip() if r["ok"] else ""
    return "" if b in ("", "HEAD") else b


def _is_clean(cwd=None):
    """True when the tracked working tree has no uncommitted change."""
    r = _git(["status", "--porcelain", "--untracked-files=no"], cwd)
    return r["ok"] and not (r["out"] or "").strip()


def _branch_exists(name, cwd=None):
    return _git(["rev-parse", "--verify", "--quiet",
                 "refs/heads/%s" % name], cwd)["ok"]


#: Porcelain XY codes for paths git could not merge cleanly.
_UNMERGED_XY = ("UU", "AA", "DD", "AU", "UA", "DU", "UD")


def _paused_merge_rows(rows):
    """True only when every porcelain row is the merge's own STAGED content.

    A paused merge (MERGE_HEAD, zero unmerged paths) has already staged its
    result in the index, so each row must be index-status only: first column
    non-space, second column space. Any unstaged (second column non-space),
    unmerged, or untracked (`??`) row means the dirty set is not exactly that
    staged merge content — committing MERGE_HEAD would sweep unrelated work
    into the merge commit, so the caller must refuse as DIRTY instead.
    """
    rows = [ln for ln in rows if ln.strip()]
    if not rows:
        return False
    for ln in rows:
        if len(ln) < 2:
            return False
        xy = ln[:2]
        if xy in _UNMERGED_XY or xy == "??":
            return False
        if xy[0] == " " or xy[1] != " ":
            return False
    return True


def _tag_exists(name, cwd=None):
    return _git(["rev-parse", "--verify", "--quiet",
                 "refs/tags/%s" % name], cwd)["ok"]


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S", time.localtime())


def _free_restore_tag(base, cwd=None):
    """First of `<base>`, `<base>-2`, `<base>-3`, … not already taken by a tag.

    `_stamp()` has ONE-SECOND resolution, so two `prepare()` calls landing in the
    same second want the same name. Tagging with `-f` would then MOVE the earlier
    save point onto the newer commit and silently lose the state it recorded — the
    exact opposite of the recoverability promise. A save point is therefore given
    a free name, and an existing tag is never rewritten.
    """
    tag = str(base)
    n = 1
    while _tag_exists(tag, cwd):
        n += 1
        tag = "%s-%d" % (base, n)
    return tag


def _valid_name(name):
    n = str(name or "").strip()
    if (not n or not _NAME_RE.match(n) or ".." in n
            or n.startswith(EVO_PREFIX) or n.endswith(".lock")):
        return ""
    return n


def _worktree_path(name):
    """Where experiment `name`'s worktree LIVES: the registered path wins.

    Config decides where NEW worktrees go; git's own registration
    (`git worktree list --porcelain` — the source `list_experiments` reports)
    decides where an EXISTING one is. 2026-12-14: a worktree created under a
    different effective root (the SELF default vs the active target's
    DATA_DIR/evo-worktrees/<slug>) left every `os.path.isdir` refusal site
    answering "unknown experiment (no worktree)" for an experiment `status`
    reported live:true. The fallback heals commit/rebase/continue/abort and
    the merge hints; when NEITHER path exists the caller's refusal stands —
    a registration-less branch never conjures a worktree.
    """
    root = str(_cfg().get("worktrees_root") or _defaults()["worktrees_root"])
    path = os.path.join(root, EVO_PREFIX.rstrip("/") + "-" + name)
    if os.path.isdir(path):
        return path
    registered = _worktree_map().get(EVO_PREFIX + name, "")
    if registered and os.path.isdir(registered):
        return registered
    return path


# ------------------------------------------------------------- restore points

@_targeted
def restore_points(limit=20):
    """The newest `evo/restore-*` tags (a restorable save point per line)."""
    r = _git(["for-each-ref", "--sort=-creatordate",
              "--format=%(refname:short)\t%(objectname:short)\t%(creatordate:iso)",
              "refs/tags/%s" % TAG_PREFIX])
    out = []
    if r["ok"]:
        for line in (r["out"] or "").splitlines():
            bits = line.split("\t")
            if len(bits) >= 2 and "/restore-" in bits[0]:
                out.append({"tag": bits[0], "sha": bits[1] if len(bits) > 1 else "",
                            "date": bits[2] if len(bits) > 2 else ""})
    return out[:max(1, int(limit or 20))]


@_targeted
@_serialised
def prepare(label="", cwd=None):
    """Tear a restore tag for the CURRENT tree without touching the working tree.

    Dirty state is captured with `git stash create` (a dangling commit, the tree
    is NOT modified) and tagged `evo/restore-<ts>` (with a `-2`, `-3`, … suffix when
    that name is taken, so a same-second call never overwrites a save point); a
    clean tree tags HEAD. This
    is the deterministic "a restorable commit exists before the harness changes"
    guarantee — enforced here, never left to the agent's discretion.
    """
    root = cwd or repo_root()
    tag = _free_restore_tag("%srestore-%s" % (TAG_PREFIX, _stamp()), root)
    dirty = not _is_clean(root)
    sha = ""
    method = "head"
    if dirty:
        r = _git(["stash", "create"], root)
        sha = (r["out"] or "").strip()
        method = "stash"
    if not sha:
        sha = _head_sha(root)
        method = "head"
    if not sha:
        return {"ok": False, "error": "no commit to point a restore tag at"}
    t = _git(["tag", tag, sha], root)
    if not t["ok"]:
        return {"ok": False, "error": t["err"] or "git tag failed"}
    return {"ok": True, "tag": tag, "sha": sha, "method": method,
            "label": str(label or ""), "dirty": dirty}


# ------------------------------------------------------------- the tree verbs

@_targeted
def status():
    """The whole self-evolution state in one deterministic read."""
    flag = enabled()
    t = _active() or {}
    cfg = _cfg()
    # 2026-12-18 (operator): `evolve{status}` reported the switch OFF while it was ON, and
    # printed the literal string "None" for every branch/root, so the read contradicted the
    # `merge` that refused. Say WHY the target is disabled — a GENERIC workspace with no git
    # repo is NOT the operator's switch — and never stringify a missing value
    # (`str(None)` == "None"). `resolve_target` stays the ONE decider of both facts.
    reason = "" if flag else (str(t.get("error") or "")
                              or ("the operator's `%s` switch is OFF" % _FLAG))
    # 2026-12-28 (operator): `status` must NAME git problems a green summary hid —
    # unmerged worktrees, branches ahead, dirty trees, worktree warnings. Reuses the
    # ONE ownership table and unmerged-branch read; NEVER a second computation.
    git = git_problems()
    line = ("self-evolution %s (branch %s, %d experiment(s))"
            % ("ON" if flag else "OFF", _current_branch(), len(_experiments_raw())))
    if git.get("problems"):
        line += " — git: " + "; ".join(git["problems"])
    return {
        "ok": True,
        "enabled": flag,
        "switch": _FLAG,
        "reason": reason,
        "self": bool(t.get("self", True)),
        "repo": repo_root(),
        "branch": _current_branch(),
        "head": _head_sha(),
        "clean": _is_clean(),
        "merge_branch": str(cfg.get("merge_branch") or ""),
        "base_branch": str(cfg.get("base_branch") or ""),
        "worktrees_root": str(cfg.get("worktrees_root") or ""),
        "experiments": list_experiments(),
        "overlaps": overlaps(),
        "restore_points": restore_points(10),
        "git": git,
        "stdout": line,
    }


def _experiments_raw():
    r = _git(["for-each-ref", "--format=%(refname:short)", "refs/heads/%s" % EVO_PREFIX])
    return [x.strip() for x in (r["out"] or "").splitlines() if x.strip()]


def _worktree_map():
    """`{branch: path}` parsed from `git worktree list --porcelain`."""
    out = {}
    r = _git(["worktree", "list", "--porcelain"])
    if not r["ok"]:
        return out
    path = ""
    for line in (r["out"] or "").splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):].strip()
        elif line.startswith("branch refs/heads/"):
            out[line[len("branch refs/heads/"):].strip()] = path
    return out


def same_tree(a, b):
    """True when two revisions carry the SAME tree (a change with no net effect).

    The ONE reader of that fact: `merge` uses it to allow an EMPTY change (a pure
    revert needs no test), and `self_repair._settle` uses it to recognise a repair
    that already restores the known-good tree.
    """
    return bool(_git(["diff", "--quiet", str(a), str(b)])["ok"])


def is_ancestor(rev, of="HEAD"):
    """True when `rev` is already contained in `of` — its commits are in history."""
    return bool(_git(["merge-base", "--is-ancestor", str(rev), str(of)])["ok"])


def commits_ahead(target, branch):
    """How many commits `branch` carries that `target` does not (None if unreadable).

    The ONE reader of "this branch has NOTHING to integrate": `merge` refuses a
    0-ahead branch whose worktree still holds uncommitted work (autodebug
    20261231-2330 — a merge of NOTHING that read as delivered, while the round's
    only deliverable sat untracked in a worktree one prune from deletion).
    """
    r = _git(["rev-list", "--count", "%s..%s" % (target, branch)])
    if not r["ok"]:
        return None   # unreadable: the caller must NOT read this as 0 (see merge)
    try:
        return int((r["out"] or "").strip())
    except ValueError:
        return None


def worktree_dirty_paths(branch, name=""):
    """Where `branch`'s worktree is, and the uncommitted paths inside it.

    Returns `{path, dirty, error}`: `dirty` is the list of porcelain paths, [] when
    the worktree is clean **or does not exist** (nothing to lose), and **None when
    git could not read it** — the caller must fail CLOSED there instead of reading
    an unreadable tree as clean. `--untracked-files=all` so the answer names the
    FILE and not the parent directory git collapses it into (measured: `?? tests/`
    instead of the 126-line pin the operator had to be shown).
    """
    path = _worktree_map().get(str(branch or ""), "")
    if not path or not os.path.isdir(path):
        path = _worktree_path(name or str(branch or "").replace(EVO_PREFIX, ""))
    if not os.path.isdir(path):
        return {"path": path, "dirty": [], "error": ""}
    r = _git(["status", "--porcelain", "--untracked-files=all"], path)
    if not r["ok"]:
        return {"path": path, "dirty": None,
                "error": (r["err"] or "git status failed")[:200]}
    return {"path": path,
            "dirty": [ln[3:].strip() for ln in (r["out"] or "").splitlines()
                      if ln.strip()],
            "error": ""}


def _unmerged(cwd=None):
    """The files git left UNMERGED (a conflict), in the given tree."""
    r = _git(["diff", "--name-only", "--diff-filter=U"], cwd)
    return [x.strip() for x in (r["out"] or "").splitlines() if x.strip()]


def _in_progress(cwd=None):
    """'rebase' | 'merge' | '' — the git operation currently stopping the tree."""
    gd = _git(["rev-parse", "--git-dir"], cwd)
    d = (gd["out"] or "").strip()
    if not d:
        return ""
    if not os.path.isabs(d):
        d = os.path.join(cwd or repo_root(), d)
    if (os.path.isdir(os.path.join(d, "rebase-merge"))
            or os.path.isdir(os.path.join(d, "rebase-apply"))):
        return "rebase"
    if os.path.isfile(os.path.join(d, "MERGE_HEAD")):
        return "merge"
    return ""


def _conflict_markers(cwd=None):
    """Tracked files still carrying conflict markers — a NOT-yet-harmonised merge."""
    r = _git(["grep", "--no-color", "-l", "-e", "^<<<<<<< ", "-e", "^>>>>>>> "], cwd)
    return [x.strip() for x in (r["out"] or "").splitlines() if x.strip()]


def _pending(name, path, files):
    """The conflict is LEFT OPEN in the worktree for the agent to harmonise."""
    return {"ok": False, "name": name, "pending": True, "worktree": path,
            "conflicts": files,
            "error": ("conflict LEFT OPEN in the worktree (not aborted). Harmonise each "
                      "file there: keep BOTH sides' intent, use the common ancestor and "
                      "the surrounding code, never discard a whole side. Then "
                      "evolve{action:'continue', name:'%s'} (verifies no markers remain) or "
                      "evolve{action:'abort', name:'%s'} to give up." % (name, name)),
            "hint": "run the tests INSIDE %s after the resolve, then review and merge" % path}


def _own_range(branch, cwd=None):
    """`<merge-base(branch, HEAD)>..<branch>` — what the branch adds ON TOP of HEAD.

    Using the base TAG would count OTHER experiments' already-merged work that a
    `rebase` pulled into the branch (measured 72e673ddc901: a rebased branch looked like it
    touched a peer's files). The merge-base is where the branch left HEAD, so the range
    holds ONLY the branch's own commits — exactly the set that would be merged. An
    empty string means the branch has nothing pending (already merged / no commit).
    """
    mb = _git(["merge-base", str(branch), "HEAD"], cwd)
    base = (mb["out"] or "").strip()
    return ("%s..%s" % (base, branch)) if base else ""


def _branch_files(branch, base_ref, cwd=None):
    """The files a branch would MERGE into HEAD (its own change; empty if nothing)."""
    rng = _own_range(branch, cwd)
    if not rng:
        return []
    r = _git(["diff", "--name-only", rng], cwd)
    return [x.strip() for x in (r["out"] or "").splitlines() if x.strip()]


def _change_size(name):
    """Lines added+removed the experiment would merge (a blast-radius proxy)."""
    n = _valid_name(name)
    if not n:
        return 10 ** 9
    rng = _own_range(EVO_PREFIX + n)
    if not rng:
        return 0
    ab = _git(["diff", "--numstat", "--no-renames", rng])
    total = 0
    for line in (ab["out"] or "").splitlines():
        bits = line.split("\t")
        if len(bits) >= 2:
            try:
                total += int(bits[0]) + int(bits[1])
            except ValueError:
                continue
    return total


@_targeted
def overlaps():
    """Which OPEN experiments touch the SAME files — the anti-collision read.

    Deterministic, no model, no writes (like `review`). For every `evo/<name>`
    branch it takes the file set changed versus its OWN `evo/base-<name>` tag, then
    reports `shared` (every pair whose sets intersect, with the common files) and
    `behind_head` (commits HEAD has that the branch does not, i.e. what must be
    rebased before a merge). `disjoint: true` means the experiments touch no common
    file and may merge in ANY order. This is the ONE place that fact is computed:
    `plan` builds on it, `status` shows it.
    """
    exps = list_experiments()
    files, behind = {}, {}
    for e in exps:
        br = e.get("branch") or ""
        base_tag = e.get("base_tag") or ""
        if not (br and base_tag and _tag_exists(base_tag)):
            continue
        fl = _branch_files(br, base_tag)
        # A branch with NOTHING pending (already merged, or no commit) is not part of
        # the merge plan: only what WOULD be merged can overlap.
        if fl:
            files[e["name"]] = fl
    names = sorted(files)
    shared = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            common = sorted(set(files[a]) & set(files[b]))
            if common:
                shared.append({"a": a, "b": b, "files": common})
    head = _head_sha()
    for name in files:
        br = EVO_PREFIX + name
        r = _git(["rev-list", "--count", "%s..%s" % (br, head)])
        try:
            behind[name] = int((r["out"] or "0").strip() or 0)
        except ValueError:
            behind[name] = 0
    return {"ok": True, "files": files, "shared": shared, "behind_head": behind,
            "disjoint": not shared,
            "stdout": ("%d open experiment(s): %d overlapping pair(s)"
                       % (len(files), len(shared)))}


@_targeted
def plan():
    """A deterministic integration ORDER for the OPEN experiments.

    Disjoint experiments (sharing a file with none) may merge in ANY order and come
    first, smallest diff first. Overlapping experiments are grouped into CHAINS over
    the shared-file graph: inside a chain only the FIRST (smallest blast radius) can
    merge as-is; the others are `needs-rebase` — after the first lands, `rebase`
    re-attaches them to the moved HEAD, then they merge. Reads `overlaps()` and
    `list_experiments()`; no model, no writes.
    """
    ov = overlaps()
    parent = {n: n for n in ov["files"]}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for s in ov["shared"]:
        if s["a"] in parent and s["b"] in parent:
            ra, rb = find(s["a"]), find(s["b"])
            if ra != rb:
                parent[ra] = rb
    groups = {}
    for n in ov["files"]:
        groups.setdefault(find(n), []).append(n)
    order, chains = [], []
    for members in groups.values():
        if len(members) == 1:
            order.append({"name": members[0], "order": "any", "reason": "disjoint"})
            continue
        sized = sorted(members, key=_change_size)
        chains.append({"shared_with": sorted(members), "sequence": [
            {"name": n, "order": idx,
             "reason": ("merge first" if idx == 0
                        else "needs-rebase after the first lands")}
            for idx, n in enumerate(sized)]})
    order.sort(key=lambda r: r["name"])
    chains.sort(key=lambda c: c["sequence"][0]["name"])
    return {"ok": True, "disjoint": ov["disjoint"], "order": order, "chains": chains,
            "behind_head": ov["behind_head"],
            "stdout": ("%d disjoint, %d overlapping chain(s)"
                       % (len(order), len(chains)))}


@_targeted
def list_experiments():
    """Every `evo/<name>` branch with its base tag, path, and divergence."""
    wt = _worktree_map()
    rows = []
    for branch in _experiments_raw():
        name = branch[len(EVO_PREFIX):]
        _stem = "%sbase-%s" % (TAG_PREFIX, name)
        # `create()` never force-moves a base tag: a recreated name used a
        # `-2`/`-3` suffix, and THE base of this branch is the NEWEST one.
        base_tag = _stem
        _n = 1
        while _tag_exists("%s-%d" % (_stem, _n + 1)):
            _n += 1
            base_tag = "%s-%d" % (_stem, _n)
        base_sha = ""
        if _tag_exists(base_tag):
            base_sha = _git(["rev-parse", "--short", base_tag])["out"].strip()
        ahead = behind = 0
        if base_sha:
            ab = _git(["rev-list", "--left-right", "--count",
                       "%s...%s" % (base_tag, branch)])
            if ab["ok"]:
                parts = (ab["out"] or "").split()
                if len(parts) == 2:
                    behind, ahead = int(parts[0]), int(parts[1])
        rows.append({"name": name, "branch": branch, "base_tag": base_tag,
                     "base": base_sha, "ahead": ahead, "behind": behind,
                     "path": wt.get(branch, ""), "live": bool(wt.get(branch))})
    rows.sort(key=lambda x: x["name"])
    return rows


def git_problems(repo=None):
    """Unmerged worktrees, branches ahead, dirty trees and git warnings — one read.

    Operator 2026-12-28: `evolve{status}` described the evolution machinery but said
    nothing about work git was carrying that the integration line did not have, so an
    agent read a green status and never learned a worktree was dirty, a branch was
    ahead, or a merge had left a problem. This REUSES the ONE ownership table
    (`repogit.worktrees_report`) and the ONE unmerged-branch read
    (`repogit.unmerged_branches`) — `ahead`/`dirty` are never computed a second time,
    and the key names match those tables. Never raises (a git read must not break
    `status`); an empty/absent repo reports `ok:false` with empty lists.
    """
    root = str(repo or repo_root() or "")
    out = {"ok": True, "repo": root, "target": "", "dirty": [], "ahead": [],
           "orphan": [], "warnings": [], "unmerged_branches": [],
           "problems": [], "clean": True}
    if not root or not os.path.isdir(root):
        out["ok"] = False
        return out
    try:
        from longrun.core import repogit
        wr = repogit.worktrees_report(root)
    except Exception:  # noqa: BLE001 — a git read never breaks status
        out["ok"] = False
        return out
    out["target"] = str(wr.get("target") or "")
    try:
        for row in (wr.get("worktrees") or []):
            if row.get("main"):
                continue
            br, path = str(row.get("branch") or ""), str(row.get("path") or "")
            if int(row.get("dirty") or 0) > 0:
                out["dirty"].append({"branch": br, "path": path,
                                     "files": int(row.get("dirty") or 0)})
            if int(row.get("ahead") or 0) > 0:
                out["ahead"].append({"branch": br, "path": path,
                                     "commits": int(row.get("ahead") or 0)})
            if row.get("orphan") is True:
                out["orphan"].append({"branch": br, "path": path})
        out["warnings"] = [str(w.get("summary") or "")
                           for w in (wr.get("warnings") or []) if w.get("summary")]
        ub = repogit.unmerged_branches(root, primary=wr.get("target") or None)
        for d in (ub.get("detail") or []):
            miss = d.get("missing")
            # A branch with `missing == 0` is already landed (superseded); only real
            # pending work (unknown or non-zero) is worth naming here.
            if miss is None or int(miss) > 0:
                out["unmerged_branches"].append(
                    {"branch": d.get("name"), "missing": miss, "note": d.get("note") or ""})
    except Exception:  # noqa: BLE001
        out["ok"] = False
    out["clean"] = not (out["dirty"] or out["ahead"] or out["orphan"]
                        or out["warnings"] or out["unmerged_branches"])
    if out["dirty"]:
        out["problems"].append("%d dirty worktree(s)" % len(out["dirty"]))
    if out["ahead"]:
        out["problems"].append("%d worktree(s) ahead of %s"
                               % (len(out["ahead"]), out["target"] or "HEAD"))
    if out["orphan"]:
        out["problems"].append("%d orphaned worktree(s)" % len(out["orphan"]))
    if out["warnings"]:
        out["problems"].append("%d worktree warning(s)" % len(out["warnings"]))
    if out["unmerged_branches"]:
        out["problems"].append("%d unmerged branch(es)" % len(out["unmerged_branches"]))
    return out


@_targeted
@_serialised
def create(name, base=None):
    """Create one experiment worktree + branch off a recorded base commit.

    Deterministic guarantee: the base commit is tagged `evo/base-<name>` BEFORE
    the worktree exists, so the experiment always has a named restore point.
    Refuses when the switch is off or the name is unsafe. An already-existing
    branch is REUSED idempotently (ok=True, reused=True) — a hard refusal
    there looped callers into fact-free spins (2026-12-29).
    """
    if not enabled():
        return _refused("create")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r (letters, digits, ._-)" % name}
    branch = EVO_PREFIX + n
    path = _worktree_path(n)
    if _branch_exists(branch):
        # 2026-12-29 (operator): re-creating an existing experiment is an
        # idempotent REUSE, never a hard refusal. A refused mint looped a
        # delegating session into a fact-free spin (identical "already
        # exists" failures -> no_progress stop) — the caller already holds
        # the tree; hand it back with reused=True instead.
        #
        # autodebug 20270101-0534: the reuse path hands back the SAME tree, so it
        # registers the owner too — it must not be the one branch of create() that
        # leaves a tree the harness opened reading `unregistered worktree`. A row
        # that is ALREADY there is the tree's real owner: never downgrade it to
        # whatever this later caller derives.
        from longrun.core import repogit as _repogit
        if os.path.realpath(path) not in _repogit.owners_load():
            _repogit.owner_register(path, _repogit.creator_session(_sess_of()),
                                    created=True)
        return {"ok": True, "name": n, "branch": branch, "path": path,
                "reused": True,
                "stdout": ("experiment %r already exists at %s (branch %s) — "
                           "reused as-is; edit inside that tree" % (n, path, branch))}
    if os.path.exists(path):
        return {"ok": False, "error": "worktree path already exists: %s" % path}
    base_ref = str(base or "").strip() or str(_cfg().get("base_branch"))
    rb = _git(["rev-parse", "--verify", "--quiet", base_ref])
    if not rb["ok"]:
        return {"ok": False, "error": "base %r is not a valid ref" % base_ref}
    base_sha = _git(["rev-parse", base_ref])["out"].strip()
    # Non-force, like `prepare()`: a base tag is a restore point — never move it.
    # A reused name takes the next free `-2`/`-3` suffix instead (see
    # `_free_restore_tag`); `list_experiments()` resolves the same way.
    base_tag = _free_restore_tag("%sbase-%s" % (TAG_PREFIX, n))
    tg = _git(["tag", base_tag, base_sha])
    if not tg["ok"]:
        return {"ok": False, "error": tg["err"] or "could not tag the base commit"}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError as e:
        _git(["tag", "-d", base_tag])
        return {"ok": False, "error": "cannot create worktrees root: %s" % e}
    w = _git(["worktree", "add", "-b", branch, path, base_sha])
    if not w["ok"]:
        _git(["tag", "-d", base_tag])
        return {"ok": False, "error": w["err"] or "git worktree add failed"}
    # The experiment belongs to the session that created it: a fact git cannot keep,
    # because the worktree path names the project only. Recorded in DATA_DIR (never
    # inside the tree — a file there would read as `dirty`).
    #
    # autodebug 20270101-0534: the session the caller CARRIES is not always the one
    # that created it (`_targeted` popped `sess`; a dispatcher may pass nothing), so
    # the creator is DERIVED (`creator_session`) and, when it cannot be known, the row
    # is still written as CREATOR_UNRESOLVED. A created tree must NEVER read
    # `unregistered worktree` — that is the false alarm that invited salvaging work a
    # live owner was writing.
    from longrun.core import repogit as _repogit
    _sess = _repogit.creator_session(_sess_of())
    _repogit.owner_register(path, _sess, created=True)
    # 2026-12-31 (tool-efficiency): the experiment is the creating session's ACTIVE
    # worktree, so its RELATIVE paths (fs/shell/grep/glob) resolve inside THIS tree
    # without a `cd <worktree> &&` prefix. A lazy import keeps the session store off
    # this module's load path; recording never fails a worktree that was created.
    try:
        from longrun.memory import stores as _stw
        _stw.set_session_worktree(_sess, path)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "name": n, "branch": branch, "path": path,
            "base_tag": base_tag, "base": base_sha[:12],
            "stdout": ("experiment %r at %s (branch %s, base %s tagged %s) — edit the "
                       "harness inside that tree; the main checkout stays protected"
                       % (n, path, branch, base_sha[:12], base_tag))}


@_targeted
def diff(name, limit=400):
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    branch = EVO_PREFIX + n
    base_tag = "%sbase-%s" % (TAG_PREFIX, n)
    if not (_branch_exists(branch) and _tag_exists(base_tag)):
        return {"ok": False, "error": "unknown experiment %r" % n}
    r = _git(["diff", "--stat", "%s..%s" % (base_tag, branch)])
    d = _git(["diff", "%s..%s" % (base_tag, branch)])
    lines = (d["out"] or "").splitlines()
    cap = max(1, int(limit or 400))
    truncated = len(lines) > cap
    out = {"ok": True, "name": n, "branch": branch, "stat": (r["out"] or "").strip(),
           "diff": "\n".join(lines[:cap]), "truncated": truncated}
    if truncated:
        # Never clip silently (the codebase rule: a truncated reply says so and how
        # to continue). A 400-line cap used to hide how much of the experiment was
        # dropped, so the agent could merge believing it had seen the whole diff.
        out["hint"] = ("the diff was clipped at %d line(s) of %d — read the worktree "
                       "directly at %s for the rest"
                       % (cap, len(lines), _worktree_path(n)))
    return out


@_targeted
@_serialised
@_wt_serialised
def commit(name, summary, changes=None, why="", agent=""):
    """Record the experiment's change with a RECOGNISABLE, structured message.

    The ONE way a self-evolution commit is written: the subject is
    `evo(<name>): <summary>`, then a `Changes:` list, then `Why:` and an
    `Experiment:`/`Base:` trailer. `merge` REQUIRES the branch tip to carry this
    subject, so every change that reaches the harness is identifiable as a
    self-evolution and says what it does and why. Built here, never hand-written.
    """
    if not enabled():
        return _refused("commit")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    subj = " ".join(str(summary or "").split())[:120]
    if not subj:
        return {"ok": False, "error": "commit needs a one-line `summary`"}
    path = _worktree_path(n)
    if not os.path.isdir(path):
        return {"ok": False, "error": "unknown experiment %r (no worktree)" % n}
    branch = EVO_PREFIX + n
    base_tag = "%sbase-%s" % (TAG_PREFIX, n)
    base_sha = ""
    if _tag_exists(base_tag):
        base_sha = _git(["rev-parse", "--short", base_tag])["out"].strip()
    # 2026-12-06: `changes` may arrive as ONE string (a model passing prose).
    # Iterating it produced one bullet per CHARACTER — measured live in commit
    # f8f9bb3d, whose message read "- c / - o / - n / - f…". A string is one bullet.
    if isinstance(changes, str):
        changes = [changes]
    bullets = [str(c).strip() for c in (changes or []) if str(c).strip()]
    lines = ["evo(%s): %s" % (n, subj), ""]
    if bullets:
        lines.append("Changes:")
        lines.extend("- " + b for b in bullets)
        lines.append("")
    lines.append("Why: %s" % (" ".join(str(why or "").split()) if why else "(not stated)"))
    lines.extend(["", "Experiment: %s" % branch,
                  "Base: %s%s" % (base_tag, (" (%s)" % base_sha) if base_sha else "")])
    ag = " ".join(str(agent or "").split())[:80]
    if ag:
        # WHO made the change (the agent/session/worktree), so the history is
        # unambiguous about which autonomous worker produced it.
        # 2026-12-31 (operator: *"that green code in src panel what is? The commit
        # code or the agent code? Agent code shall be used, the brief A# code"*): the
        # default here is the calling run id — the SOURCE CONTROL panel printed that
        # raw 12-char id on every row. Resolve it to `A<n> · session` through the ONE
        # helper the repogit writer uses, so both commit doors stamp the same shape.
        try:
            from longrun.core import repogit as _rg
            ag = _rg.session_label(ag)
        except Exception:  # noqa: BLE001 — a trailer is never worth a failed commit
            pass
        lines.append("Agent: %s" % ag)
    msg = "\n".join(lines).rstrip() + "\n"
    # 2027-01-01 (operator mandate, Case 2 — "committed three re-rendered pages
    # without ever looking at the result, and my only proof was a schema gate"): a
    # VISUAL artifact needs a visual look before it can be committed. The gate is
    # checked BEFORE staging so a refusal leaves the index untouched. It fails OPEN
    # on its own error only (an infrastructure fault is not a silent bypass: it is
    # a crash, and the rule lives in `harness/visual_gate.py`).
    try:
        from longrun.harness import visual_gate as _vg
        _porcelain = _git(["status", "--porcelain"], path)["out"] or ""
        _changed = []
        for _ln in _porcelain.splitlines():
            _p = _ln[3:].strip() if len(_ln) > 3 else ""
            if " -> " in _p:            # a rename: the DESTINATION is what changed
                _p = _p.split(" -> ", 1)[1]
            _p = _p.strip().strip('"')
            if _p:
                _changed.append(_p)
        _visual = _vg.visual_artifacts(_changed)
        if _visual:
            _ok, _why, _art = _vg.gate(_changed)
            if not _ok:
                return {"ok": False, "error": _why, "visual_artifacts": _art}
    except Exception:  # noqa: BLE001 — the gate must never break the commit machinery
        pass
    _git(["add", "-A"], path)
    # Guard (2026-12-17): a gitignored path must never reach the index via
    # `add -A` — that is how trash/, reports/, .patch_*.py and .agent-*.py
    # got tracked by accident (8542c960, c28f143f, 88f774c). `add -A`
    # respects .gitignore for NEW files, but a path already in the index
    # keeps staging its edits even when ignored. Refuse and unstage it.
    _staged = _git(["diff", "--cached", "--name-only"], path)
    _staged_files = [ln.strip() for ln in (_staged["out"] or "").splitlines()
                     if ln.strip()]
    if _staged_files:
        _ign = _git(["ls-files", "-i", "--exclude-standard", "-c"], path)
        _ignored = set((_ign["out"] or "").splitlines())
        _bad = [f for f in _staged_files if f in _ignored]
        if not _bad:
            for f in _staged_files:
                if _git(["check-ignore", "-q", "--", f], path)["ok"]:
                    _bad.append(f)
        if _bad:
            _git(["restore", "--staged", "--"] + _bad, path)
            return {"ok": False,
                    "error": ("refusing to commit gitignored path(s) "
                              "(unstaged, still on disk): %s" % ", ".join(_bad))}
    st = _git(["status", "--porcelain"], path)
    if st["ok"] and not (st["out"] or "").strip():
        head = _git(["rev-parse", "--short", "HEAD"], path)["out"].strip()
        # 2026-12-25 (session architect, 12:54): a BARE noop receipt drove a
        # fatal loop — it said "no staged change" and nothing else, so the
        # model re-issued `evolve.commit` verbatim 4 times (announcing
        # `evolve.merge` in prose) until the repeat guard stopped the turn.
        # A no-op/already-done result must MIRROR THE STATE and name the
        # NEXT HANDLE: what is already committed, whether it already
        # landed, and the exact call that continues the flow.
        mb = str(_cfg().get("merge_branch") or "")
        merged = bool(mb) and _git(
            ["merge-base", "--is-ancestor", branch, mb], path)["ok"]
        if merged:
            nxt = ("nothing — %s is already merged into %s" % (branch, mb))
            out = ("no staged change — experiment %r is already committed at "
                   "%s on %s and already merged into %s; nothing left to do"
                   % (n, head, branch, mb))
        else:
            nxt = "evolve.merge {name: %s}" % n
            out = ("no staged change — experiment %r is already committed at "
                   "%s on %s, NOT yet merged into %s; next step: %s"
                   % (n, head, branch, mb or "(unconfigured)", nxt))
        return {"ok": True, "name": n, "commit": head, "noop": True,
                "branch": branch, "merged_into": mb if merged else None,
                "next": nxt,
                "subject": "evo(%s): %s" % (n, subj), "stdout": out}
    p = _git(["commit", "-m", msg], path)
    if not p["ok"]:
        named = _explain_index_lock(p["err"], path)
        if named:
            return _wt_busy_result(named, n, path)
        return {"ok": False, "error": p["err"] or "git commit failed"}
    head = _git(["rev-parse", "--short", "HEAD"], path)["out"].strip()
    return {"ok": True, "name": n, "commit": head, "subject": "evo(%s): %s" % (n, subj),
            "branch": branch, "next": "evolve.merge {name: %s}" % n,
            "message": msg, "stdout": "committed %s (%s)" % (head, "evo(%s)" % n)}


#: Added lines handed to the AI reviewer (bounded prompt, same cap as the
#: Source panel's AI review — `repogit.AI_REVIEW_MAX_LINES`).
_AI_REVIEW_MAX_LINES = 1600

_EVO_REVIEW_SYSTEM = (
    "You are a senior code reviewer. You read a git DIFF — the ADDED lines "
    "are shown, each numbered, plus a summary of the REMOVED lines — and "
    "report what is wrong with it.\n"
    "Review the FULL spectrum, not security alone: correctness and logic, "
    "security, architecture and harmony with the existing codebase, test "
    "quality and coverage, documentation accuracy and truthfulness, "
    "performance, maintainability, and dead code.\n"
    "Answer ONLY with a JSON object, no prose and no markdown code fences:\n"
    '{"overview": "<2-4 sentences: what the change does and its main risks>",'
    ' "focus_areas": [{"name": "<short area, e.g. Auth / Migration / Tests>",'
    ' "findings": [{"severity": "critical|warning|suggestion",'
    ' "path": "<file path exactly as shown>", "line": <added-line number>,'
    ' "message": "<one line: what is wrong and why>",'
    ' "suggestion": "<one line: the fix>",'
    ' "snippet": "<the offending line, short>"}]}]}\n'
    "Rules: judge the added lines; use the removed-lines summary as context — "
    "a removal can itself be a finding (a deleted validation, guard or test). "
    "Prefer CORRECTNESS, SECURITY and BUGS over style. severity: critical = "
    "corrupts/breaks/leaks; warning = a real bug or risk; suggestion = an "
    "improvement. Use the real path and the added-line number shown. Never "
    "invent a file. If the diff is clean, answer "
    '{"overview": "<what it does>", "focus_areas": []}.'
)


def _evo_diff_lines(rng):
    """`(added, removed, truncated)` over `rng`, ONE git diff (-U0, no renames).

    Each row is `(path, line, text)`. A header is recognised ONLY outside a hunk:
    an added line whose content starts with `++` renders as `+++…` and would
    otherwise be dropped as a file header. The parse stops at the cap and says so
    (never a silently clipped diff).
    """
    r = _git(["-c", "core.quotepath=false", "diff", "--no-color", "-U0",
              "--no-renames", rng])
    if not r["ok"]:
        # A failed diff is NOT an empty diff: the caller declares it as ai_error.
        raise RuntimeError("git diff failed: %s" % (r.get("err") or "unknown")[:160])
    added, removed, truncated = [], [], False
    path, old_path, newno, oldno, in_hunk = "", "", 0, 0, False
    for line in (r["out"] or "").splitlines():
        if not in_hunk:
            if line.startswith("diff --git "):
                path, old_path = "", ""
                continue
            if line.startswith("--- "):
                p = line[4:].strip()
                old_path = "" if p == "/dev/null" else (p[2:] if p[:2] in ("a/", "b/") else p)
                continue
            if line.startswith("+++ "):
                p = line[4:].strip()
                # A DELETED file says `+++ /dev/null`: keep the path the `---`
                # header named, or a deletion-only change looks empty.
                if p == "/dev/null":
                    path = old_path
                else:
                    path = p[2:] if p[:2] in ("a/", "b/") else p
                continue
            if line.startswith("@@"):
                in_hunk = True
                m = re.search(r"\+(\d+)", line)
                newno = int(m.group(1)) if m else 0
                m = re.search(r"-(\d+)", line)
                oldno = int(m.group(1)) if m else 0
                continue
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            newno = int(m.group(1)) if m else 0
            m = re.search(r"-(\d+)", line)
            oldno = int(m.group(1)) if m else 0
            continue
        if line.startswith("\\"):
            continue
        if not line.startswith("diff --git "):
            if path and line.startswith("+"):
                added.append((path, newno, line[1:]))
                newno += 1
            elif path and line.startswith("-"):
                removed.append((path, oldno, line[1:]))
                oldno += 1
            if len(added) + len(removed) >= _AI_REVIEW_MAX_LINES:
                truncated = True
                break
            continue
        in_hunk = False
        path, old_path = "", ""
    return added, removed, truncated


def _evo_review_prompt(rng, commits, files, added, removed, signals, truncated=False,
                       instructions=None):
    """The user message: range, commits, files, numbered added lines, a summary
    of the removed lines, and the deterministic signals as context. 2026-12-19:
    the operator's free `instructions`/`messages` are appended last, under the
    SAME header the Source panel's Review Diff uses, so an evolve.review can
    be specialised exactly like a panel review."""
    lines = ["Review this change.", "", "Range: " + rng, "", "Commits:"]
    for c in (commits or [])[:60]:
        lines.append("- %s %s" % (str(c.get("sha", ""))[:8], c.get("subject", "")))
    if len(commits or []) > 60:
        lines.append("- … (%d more commits not shown)" % (len(commits) - 60))
    lines += ["", "Files:"]
    for f in (files or [])[:200]:
        lines.append("- %s (+%d/-%d)" % (f.get("path", ""), f.get("add", 0), f.get("del", 0)))
    if len(files or []) > 200:
        lines.append("- … (%d more files not shown)" % (len(files) - 200))
    lines += ["", "Added lines (path:line<TAB>text):"]
    for path, line, text in (added or [])[:_AI_REVIEW_MAX_LINES]:
        lines.append("%s:%d\t%s" % (path, line, text))
    if removed:
        counts = {}
        for path, _ln, _tx in removed:
            counts[path] = counts.get(path, 0) + 1
        lines += ["", "Removed lines (per-file counts):"]
        for path in sorted(counts):
            lines.append("- %s: %d removed" % (path, counts[path]))
        lines += ["", "Removed lines sample (path:line<TAB>text):"]
        for path, line, text in removed[:200]:
            lines.append("%s:%d\t%s" % (path, line, text))
    if truncated:
        lines += ["", "NOTE: the diff was TRUNCATED at %d added/removed lines — "
                  "review what is shown and say so in the overview." % _AI_REVIEW_MAX_LINES]
    if signals:
        lines += ["", "Deterministic risk signals (context — do not repeat them as findings):"]
        for s in signals:
            lines.append("- " + str(s))
    if instructions:
        from longrun.core.git_analysis import messages_block
        lines += messages_block(
            instructions,
            "Extra instructions from the operator — apply EVERY one of these:")
    return "\n".join(lines)


#: Severity gate (2027-01-01, operator order — cut the bureaucracy): every
#: work item used to receive the SAME machinery (branch, battery, AI review,
#: merge) whatever its gravity — three merges in a day for one UI chip's
#: width, while a token-burning livelock queued beside them. The docs:
#: `files/severity-gate-design.md` in the goal workspace; the literature is
#: triage (arXiv:2511.08607) + selective verification (arXiv:2610.30284).
#: ONE classifier, computed from the diff review() already builds; any
#: doubt classifies UP, never down.
_SEVERE_PREFIXES = ("src/longrun/core/", "src/longrun/orchestrate/",
                    "src/longrun/model/", "src/longrun/harness/", "config/")
_SEVERE_WORDS = ("token", "secret", "credential", "passwd", "password",
                ".pem", ".key")
#: Presentation suffixes that are NOT visual artifacts. The visual ones
#: (.html/.svg/.png/…) have ONE home — `harness/visual_gate.VISUAL_EXTS`,
#: the same list the commit doors consult (pin 36b97d4180f2) — and are
#: read from there at call time, never re-spelled here.
_TRIVIAL_TEXT_SUFFIXES = (".css", ".md", ".ico")


def classify_severity(files, signals):
    """(severity, reasons) for a branch diff — pure, deterministic.

    `files` is review()'s list ({path, add, del, binary?}); `signals` its
    deterministic risk signals. severe: a machinery-critical path, a
    credential-shaped path, a deleted acceptance test, a binary touch,
    >12 files, or any signal already firing. trivial: EVERY path is
    presentation/docs, the diff is <=120 lines, no signal. Anything else —
    and any unreadable input — is standard or severe, never trivial.
    """
    reasons = []
    try:
        paths = [str(f.get("path") or "") for f in (files or [])]
        total = sum(int(f.get("add") or 0) + int(f.get("del") or 0)
                    for f in (files or []))
    except Exception:  # noqa: BLE001 — an unreadable diff is severe, declared
        return "severe", ["the diff could not be read — classified severe"]
    if not paths:
        return "severe", ["no files in the diff — classified severe"]
    for p in paths:
        low = p.lower()
        if p.startswith(_SEVERE_PREFIXES):
            reasons.append("machinery-critical path: %s" % p)
        if any(w in low for w in _SEVERE_WORDS):
            reasons.append("credential-shaped path: %s" % p)
        if p.startswith("tests/acceptance/") and p.endswith(".py"):
            for f in files:
                if str(f.get("path")) == p and int(f.get("add") or 0) == 0 \
                        and int(f.get("del") or 0) > 0:
                    reasons.append("an acceptance test is deleted or emptied: %s" % p)
        if any(f.get("binary") for f in files if str(f.get("path")) == p):
            reasons.append("binary file touched: %s" % p)
    if len(paths) > 12:
        reasons.append("large surface: %d files" % len(paths))
    if signals:
        reasons.append("deterministic review signal(s) already firing")
    if reasons:
        return "severe", reasons
    try:
        from longrun.harness import visual_gate as _vg
        _suffixes = _TRIVIAL_TEXT_SUFFIXES + tuple(_vg.VISUAL_EXTS)
    except Exception:  # noqa: BLE001 — no visual list: .html & co. classify UP
        _suffixes = _TRIVIAL_TEXT_SUFFIXES
    if total <= 120 and all(p.startswith(("webui/", "docs/"))
                            or p.endswith(_suffixes) for p in paths):
        return "trivial", ["presentation/docs only, %d lines" % total]
    return "standard", ["ordinary diff: %d file(s), %d lines"
                        % (len(paths), total)]


@_targeted
def review(name, limit=200, branch_override=None, ai=True, model=None, timeout=180,
           instructions=None):
    """A GitLens-level review of ONE experiment branch, with an AI pass.

    Over `evo/base-<name>..evo/<name>`: the commit history, the per-file add/del,
    the net size, and the RISK SIGNALS a reviewer must see BEFORE a merge — a
    source change with NO test change, a net deletion, a large diff, a binary
    touch. `verdict` is `attention` when any signal fires, else `ok`. This does not
    replace reading the diff — it is the checklist the operator asks for before a
    merge, the same discipline `merge` now enforces on the tip.

    With `ai=True` (the default) the review ALSO runs ONE `reviewer`-role call
    through the existing `git_analysis.ask_reviewer` seam — the model the
    operator selected in the WebUI (Settings > Models, `roles.reviewer` in
    `config/routing.local.yaml`) — and returns `overview`, `focus_areas` and
    `findings` (each `source="ai"`, carrying its `focus` area) plus the `model`
    that ran. A model failure is DATA: `ok` stays True, `ai_error` is set, and
    the deterministic signals still answer. `ai=False` makes NO model call —
    the internal merge gate uses it so the gate stays deterministic and cheap.

    `branch_override` (2026-12-15, operator order — a foreign branch merges
    like an experiment): review the given existing branch over its merge-base
    with the integration branch, without requiring `evo/<name>` + `evo/base-<name>`.
    """
    n = _valid_name(name)
    if branch_override and _branch_exists(branch_override):
        branch = branch_override
        mb = _git(["merge-base", str(_cfg().get("merge_branch") or ""), branch])["out"].strip()
        if not mb:
            return {"ok": False, "error": "unknown experiment %r" % name}
        rng = "%s..%s" % (mb, branch)
        base_ref = mb
    else:
        if not n:
            return {"ok": False, "error": "invalid experiment name %r" % name}
        branch = EVO_PREFIX + n
        base_tag = "%sbase-%s" % (TAG_PREFIX, n)
        if not (_branch_exists(branch) and _tag_exists(base_tag)):
            return {"ok": False, "error": "unknown experiment %r" % n}
        rng = "%s..%s" % (base_tag, branch)
        base_ref = base_tag
    ns = _git(["diff", "--numstat", "--no-renames", rng])
    files, add_t, del_t, binary = [], 0, 0, []
    for line in (ns["out"] or "").splitlines():
        bits = line.split("\t")
        if len(bits) < 3:
            continue
        a, d, path = bits[0], bits[1], bits[2]
        if a == "-" or d == "-":
            binary.append(path)
            files.append({"path": path, "add": 0, "del": 0, "binary": True})
            continue
        try:
            add_i, del_i = int(a), int(d)
        except ValueError:
            continue
        add_t += add_i
        del_t += del_i
        files.append({"path": path, "add": add_i, "del": del_i})
    lg = _git(["log", "--format=%h\x1f%an\x1f%aI\x1f%s", rng])
    commits = []
    for line in (lg["out"] or "").splitlines():
        bits = line.split("\x1f")
        if len(bits) >= 4:
            commits.append({"sha": bits[0], "author": bits[1], "date": bits[2], "subject": bits[3]})
    tip = commits[0]["subject"] if commits else ""
    touched_src = any(f["path"].startswith("src/longrun/") for f in files)
    touched_tests = any(f["path"].startswith("tests/") for f in files)
    touched_prompt = any(("prompt" in f["path"]) or f["path"].endswith("AGENTS.md") for f in files)
    signals = []
    if touched_src and not touched_tests:
        signals.append("source changed with NO test change — add one or say why it needs none")
    if files and add_t + del_t == 0:
        signals.append("no textual change (binary/rename only)")
    if del_t > add_t:
        signals.append("net deletion (%d removed vs %d added)" % (del_t, add_t))
    if add_t + del_t > 600:
        signals.append("large diff (%d lines) — review it in slices" % (add_t + del_t))
    if binary:
        signals.append("binary file(s) touched: " + ", ".join(binary[:3]))
    if touched_prompt:
        signals.append("touches a prompt-bearing file — a persistent instruction change")
    # History context (GitLens blame): the last commit that touched each changed
    # file BEFORE the experiment, so a reviewer sees what the change is built on.
    blame = []
    for f in files[:8]:
        lg1 = _git(["log", "-1", "--format=%h\x1f%an\x1f%aI\x1f%s", base_ref, "--", f["path"]])
        bits = (lg1["out"] or "").strip().split("\x1f")
        if len(bits) >= 4:
            blame.append({"path": f["path"], "sha": bits[0], "author": bits[1],
                          "date": bits[2], "subject": bits[3]})
    # Impact (a HINT, not a proof): a bounded grep for each changed source module's
    # base name — who else might consume it. Honest limit: substring match.
    impact = []
    for f in files:
        pth = f["path"]
        if not (pth.startswith("src/longrun/") and pth.endswith(".py")):
            continue
        base_mod = pth[:-3].rsplit("/", 1)[-1]
        g = _git(["grep", "-l", "-w", base_mod, "--", "src", "webui"])
        consumers = [x for x in (g.get("out") or "").splitlines() if x and x != pth]
        if consumers:
            impact.append({"module": pth, "consumers": consumers[:12], "n": len(consumers)})
        if len(impact) >= 8:
            break
    regression = ("run the battery INSIDE the worktree before merging (e.g. "
                  "`bash tests/battery.sh` or the touched family); merge REFUSES a source "
                  "change that carries NO test change.")
    # `limit` caps ONLY the returned `files` list — never the signals, the blame,
    # the impact, or the AI pass. A bad value must never crash the review or
    # silently throw work away: it is validated, clamped, and the value used
    # plus every cut is DECLARED (2026-12-16, operator order).
    try:
        shown = int(limit) if limit is not None else 200
    except (TypeError, ValueError, OverflowError):
        shown = 200
    shown = max(1, shown)
    out = {"ok": True, "name": n, "branch": branch, "base": base_ref,
           "commits": commits[:20], "files": files[:shown], "files_total": len(files),
           "limit_used": shown, "files_truncated": len(files) > shown,
           "add": add_t, "del": del_t, "signals": signals, "blame": blame,
           "impact": impact, "regression": regression,
           "verdict": "attention" if signals else "ok",
           "stdout": "%d file(s), +%d/-%d, %d signal(s)" % (len(files), add_t, del_t, len(signals))}
    _sev, _sev_reasons = classify_severity(files, signals)
    out["severity"] = _sev
    out["severity_reasons"] = _sev_reasons
    if not ai:
        return out
    if _sev == "trivial":
        # The gate's teeth: a cosmetic diff gets the deterministic review
        # only — no reviewer-model call, no findings rounds. Declared on
        # the verdict, never silent.
        out["ai_skipped"] = ("trivial diff — the deterministic review "
                             "suffices (severity gate)")
        return out
    # The AI pass: ONE `reviewer`-role call (the WebUI-selected model) over the
    # same range. A model miss is DATA (`ai_error`), never a failed review —
    # the deterministic half above already answered.
    # ANY failure of the AI pass is DATA (`ai_error`), never a failed review: the
    # operator requires the tool to DECLARE an error, and the deterministic half
    # above already answered.
    # Declared cut flags, initialised BEFORE the try so the exception path can
    # still report a cap already hit (the prompt's commit/file caps included).
    truncated = bool(len(commits or []) > 60 or len(files or []) > 200)
    try:
        from longrun.core import git_analysis as _ga  # lazy: the gate never imports the model
        added, removed, _diff_cut = _evo_diff_lines(rng)
        truncated = bool(truncated or _diff_cut)
        if not added and not removed:
            # A no-op is NOT a failure: `ai_skipped` says why no model ran, and
            # `ai_error` stays empty so callers can tell the two apart.
            return dict(out, mode="ai", model="", overview="", focus_areas=[],
                        findings=[], dropped_findings=0, ai_truncated=False,
                        ai_error="",
                        ai_skipped="the change has no text lines to review")
        _obj, used, ai_error = _ga.ask_reviewer(
            _EVO_REVIEW_SYSTEM,
            _evo_review_prompt(rng, commits, files, added, removed, signals,
                               truncated=truncated, instructions=instructions),
            model=model, timeout=timeout)
        overview, areas, dropped = _ga.findings_from_json(_obj, with_dropped=True)
        if areas is None:
            overview, areas = "", []
        findings = []
        for a_i, area in enumerate(areas or []):
            for k, f in enumerate((area or {}).get("findings") or []):
                if not isinstance(f, dict):
                    continue
                row = dict(f, id="ai:%d:%d" % (a_i, k), rule="ai", source="ai")
                # A malformed row must not sink the whole pass: coerce the two
                # fields the sort reads and drop one with no usable severity.
                sev = str(row.get("severity") or "").strip().lower()
                if sev not in _ga.SEVERITIES:
                    continue
                row["severity"] = sev
                try:
                    row["line"] = int(row.get("line") or 0)
                except (TypeError, ValueError):
                    row["line"] = 0
                findings.append(row)
        _rank = {s: i for i, s in enumerate(_ga.SEVERITIES)}
        findings.sort(key=lambda x: (_rank.get(x["severity"], 9), x.get("path") or "",
                                     x.get("line") or 0))
    except Exception as exc:  # noqa: BLE001 — a model miss must not hide the signals
        return dict(out, mode="ai", model="", overview="", focus_areas=[],
                    findings=[], dropped_findings=0,
                    ai_truncated=bool(truncated),
                    ai_error="%s: %s" % (type(exc).__name__, str(exc)[:200]))
    out.update({"mode": "ai", "model": used, "overview": overview,
                "focus_areas": areas, "findings": findings, "ai_error": ai_error,
                # The LLM's work is never silently discarded: every cap around
                # the AI pass is declared here.
                "dropped_findings": dropped,
                "ai_truncated": bool(truncated)})
    return out


@_targeted
def review_selection(shas, instructions=None, model=None, timeout=180, ai=True,
                     mode="review"):
    """Review a commit SELECTION — WebUI Review Diff parity for `evolve.review`.

    2026-12-19 (operator): the Source panel lets the operator ctrl/shift-click
    SEVERAL commits, press Review Diff, and attach a free-form message; the
    tool surface could not — `evolve.review` only named ONE experiment. This
    is the SAME path the panel calls (`repogit.review_ai` over the selection:
    the range the shas span when linear, the per-commit union when not), on
    the call's resolved target repo. `instructions` is the operator's message
    (a string or a list of messages) and reaches the reviewer prompt through
    `repogit`'s own prompt builder — no second review logic lives here.
    `ai=False` answers the deterministic rule review only; `mode="orient"`
    answers the reading plan.
    """
    from longrun.core import repogit
    raw = shas if isinstance(shas, list) else str(shas or "").split(",")
    sel = [str(s).strip() for s in raw if str(s).strip()]
    if not sel:
        return {"ok": False,
                "error": "review needs `shas` (a commit selection) or `name` "
                         "(an experiment)"}
    m = str(mode or "review").strip().lower()
    if m == "orient":
        return repogit.review_orient(repo_root(), sel, instructions=instructions,
                                     model=model, timeout=timeout)
    if not ai:
        return repogit.review(repo_root(), sel)
    return repogit.review_ai(repo_root(), sel, instructions=instructions,
                             model=model, timeout=timeout)


@_targeted
@_serialised
@_wt_serialised
def abandon(name):
    """Remove an experiment's worktree and branch; its tags stay as a record.

    A tree mutation like `create`/`merge`, so it is gated by the same switch.
    """
    if not enabled():
        return _refused("abandon")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    branch = EVO_PREFIX + n
    if not _branch_exists(branch):
        return {"ok": False, "error": "unknown experiment %r" % n}
    # Fail-closed (janitor review): judge unmerged commits BEFORE removing
    # anything; any git failure or a detached HEAD refuses the abandon.
    _mb_r = _git(["rev-parse", "--abbrev-ref", "HEAD"])
    _mb = (_mb_r.get("out") or "").strip()
    if not _mb_r.get("ok") or not _mb or _mb == "HEAD":
        return {"ok": False, "error": "abandon refused: cannot determine the current branch to judge unmerged commits (fail-closed)"}
    _cnt_r = _git(["rev-list", "--count", "%s..%s" % (_mb, branch)])
    _unmerged = (_cnt_r.get("out") or "").strip()
    if not _cnt_r.get("ok") or not _unmerged.isdigit():
        return {"ok": False, "error": "abandon refused: rev-list %s..%s failed (fail-closed)" % (_mb, branch)}
    if int(_unmerged) > 0:
        return {"ok": False, "error": "abandon refused: branch %r has %s unmerged commit(s) not reachable from %s" % (branch, _unmerged, _mb)}
    path = _worktree_path(n)
    wt = _worktree_map()
    if wt.get(branch):
        _git(["worktree", "remove", "--force", wt[branch]])
        from longrun.core import repogit as _repogit
        _repogit.owner_forget(wt[branch])    # the tree is gone: drop its owner row
    db = _git(["branch", "-D", branch])
    if not db["ok"]:
        return {"ok": False, "error": db["err"] or "could not delete the branch"}
    return {"ok": True, "name": n, "removed": bool(wt.get(branch)),
            "path": wt.get(branch, path),
            "stdout": "abandoned experiment %r (base tag kept as a record)" % n}


def classify_merge_failure(out, err):
    """Which of the TWO distinct merge failures this git output is — and its files.

    2026-12-11: `merge()` used to collapse both into ONE boolean, so a trunk with
    uncommitted changes (`git merge` answering `would be overwritten by merge`) was
    reported as `merge conflict integrating '<name>'`. There was no content clash at
    all, the index had nothing unmerged, and the caller spent turns hunting a conflict
    that did not exist. The two modes are now named separately, once, here — pure, so
    it is testable without a repository:

      * ``("conflict", [files])`` — git reported ``CONFLICT``: a REAL content clash;
        the files come from the output (``CONFLICT (content): Merge conflict in X``)
        and are refined by the caller's ``_unmerged()``.
      * ``("overwrite", [files])`` — the checkout holds uncommitted changes to paths
        the merge would rewrite. NEVER called a conflict.
      * ``("busy", [])`` — git could not even take its own `index.lock`: another
        process is writing this checkout. Never called a conflict, never relayed
        as git's raw text.
      * ``("error", [])`` — anything else; the caller relays git's own message.
    """
    blob = "%s\n%s" % (out or "", err or "")
    if "index.lock" in blob and "Unable to create" in blob:
        return "busy", []
    if "CONFLICT" in blob:
        files = []
        for ln in blob.splitlines():
            ln = ln.strip()
            if "CONFLICT" in ln and " in " in ln:
                cand = ln.split(" in ", 1)[1].strip()
                if cand and cand not in files:
                    files.append(cand)
        return "conflict", files
    if "would be overwritten" in blob:
        files = []
        for ln in blob.splitlines():
            # Indentation must be read BEFORE stripping: git lists the offending
            # paths on indented lines below the error, and a stripped line loses the
            # only signal that it is a path (measured: the stripped version returned
            # an empty list for a real `would be overwritten` output).
            if not ln[:1].isspace():
                continue
            cand = ln.strip()
            if not cand or cand.lower().startswith("error:") or cand == "Please":
                continue
            if cand not in files:
                files.append(cand)
        return "overwrite", files[:20]
    return "error", []


def _name_status(base, ref):
    """Path statuses of `base..ref` as ({deleted}, {added_or_modified})."""
    r = _git(["diff", "--name-status", base, ref])
    deleted, touched = set(), set()
    for line in (r["out"] or "").splitlines():
        bits = line.split("\t")
        if len(bits) < 2:
            continue
        st = bits[0][:1]
        path = bits[-1]
        (deleted if st == "D" else touched).add(path)
    return deleted, touched


def _removed_lines(base, ref, path):
    """Stripped non-trivial lines REMOVED by `ref` vs `base` in one path."""
    r = _git(["diff", "--no-color", "-U0", base, ref, "--", path])
    out = set()
    for line in (r["out"] or "").splitlines():
        if line.startswith("---") or not line.startswith("-"):
            continue
        text = line[1:].strip()
        if len(text) >= 4:
            out.add(text)
    return out


def _added_defs(base, ref, path):
    """Definition lines ADDED by `ref` vs `base` in one path."""
    r = _git(["diff", "--no-color", "-U0", base, ref, "--", path])
    out = set()
    for line in (r["out"] or "").splitlines():
        if line.startswith("+++") or not line.startswith("+"):
            continue
        text = line[1:].strip()
        if text.startswith(("def ", "async def ", "class ", "function ", "const ", "let ", "var ")):
            out.add(text)
    return out


def merge_loss_risk(merge_branch, branch):
    """Paths where a CLEAN merge would silently drop one side's edit.

    Two suspects, both invisible to git: (a) one side DELETES a path the other
    side MODIFIES; (b) both sides change the same path and both REMOVE the
    same original line — e.g. the trunk FIXES a line the branch DELETES.
    Git merges that clean. The caller must ACK each path in the tip commit
    body as `ACK-DELETE: <path> (reason)` before `merge` proceeds.
    """
    mb = _git(["merge-base", merge_branch, branch])["out"].strip()
    if not mb:
        return {"ok": False, "base": "", "suspect": [], "detail": {}}
    del_b, mod_b = _name_status(mb, branch)
    del_t, mod_t = _name_status(mb, merge_branch)
    suspect = set()
    suspect |= (del_b & mod_t)
    suspect |= (del_t & mod_b)
    detail = {}
    for path in sorted((mod_b & mod_t) - suspect):
        shared = _removed_lines(mb, branch, path) & _removed_lines(mb, merge_branch, path)
        if shared:
            suspect.add(path)
            detail[path] = sorted(shared)[:3]
            continue
        dup = _added_defs(mb, branch, path) & _added_defs(mb, merge_branch, path)
        if dup:
            # Both sides ADD the same definition (e.g. a test with the same
            # name): git keeps both copies, Python keeps the last — silent.
            suspect.add(path)
            detail[path] = sorted(dup)[:3]
    return {"ok": True, "base": mb, "suspect": sorted(suspect), "detail": detail,
            "deleted_by_branch": sorted(del_b)}


def _ruff_bin():
    """The repo's ruff, or the PATH one. Empty string when neither exists."""
    local = os.path.join(repo_root(), ".venv", "bin", "ruff")
    if os.path.isfile(local) and os.access(local, os.X_OK):
        return local
    for d in (os.environ.get("PATH") or "").split(os.pathsep):
        cand = os.path.join(d, "ruff")
        if d and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def undefined_names(base_ref, ref):
    """Undefined names (ruff F821) a branch ADDS in the Python files it touches.

    2026-12-18: a signature refactor dropped `chat_id` from `_send_upload`'s
    parameters while the body kept writing `_field("chat_id", chat_id)`. Every
    Telegram voice note died with `name 'chat_id' is not defined`, swallowed by a
    best-effort except, and the merge landed: `review` read the method and reported
    many findings but not the undefined name, and no static check ran on the
    branch. An undefined name is the one defect a machine can settle in a second —
    so the merge gate settles it before the restore point is torn.

    ONLY what the branch introduces counts: the finding is keyed by the NAME, never
    by its line number, so a branch that merely shifts lines in a file already
    carrying a pre-existing F821 never blocks an unrelated merge. When ruff is not
    installed the gate reports a declared `skipped` — never a silent pass — and
    every failure path (git error, ruff crash, unparseable output) is DECLARED in
    the returned dict instead of being folded into `ok: True`.
    """
    ruff = _ruff_bin()
    if not ruff:
        return {"ok": True, "skipped": "ruff not installed", "files": 0,
                "checked": 0, "added": [], "error": ""}
    r = _git(["diff", "--name-only", base_ref, ref])
    if not r["ok"]:
        return {"ok": True, "skipped": "git diff failed: %s" % (r["err"] or "")[:160],
                "files": 0, "checked": 0, "added": [], "error": r["err"] or ""}
    files = [p.strip() for p in (r["out"] or "").splitlines()
             if p.strip().endswith(".py")]

    def _names(rev, path):
        """The set of UNDEFINED NAMES in `rev:path`. `(set, error)` — an unreadable
        file or a ruff failure is an ERROR, never an empty set."""
        blob = _git(["show", "%s:%s" % (rev, path)])
        if blob["ok"]:
            text = blob["out"] or ""
        elif rev == base_ref:
            return set(), ""     # the branch ADDED the file: nothing before it
        else:
            return set(), "git show %s:%s failed: %s" % (rev, path,
                                                          (blob["err"] or "")[:120])
        try:
            p = subprocess.run(
                [ruff, "check", "--select", "F821", "--output-format=json",
                 "--stdin-filename", path, "-"],
                input=text, capture_output=True, text=True, timeout=120)
        except Exception as exc:  # noqa: BLE001 — reported, never a silent skip
            return set(), "ruff failed to run: %s" % str(exc)[:120]
        if p.returncode not in (0, 1):
            return set(), "ruff exit %d: %s" % (p.returncode, (p.stderr or "")[:120])
        try:
            rows = json.loads(p.stdout or "[]")
        except ValueError:
            return set(), "ruff output not JSON: %s" % (p.stdout or "")[:120]
        if not isinstance(rows, list):
            return set(), "ruff output not a list"
        out = set()
        for row in rows:
            if not isinstance(row, dict) or row.get("code") != "F821":
                continue
            msg = str(row.get("message") or "")
            m = re.search(r"`([^`]+)`", msg)
            if m:
                out.add(m.group(1))
        return out, ""

    added, checked, errors = [], 0, []
    for path in files[:40]:
        now, e_now = _names(ref, path)
        if e_now:
            errors.append(e_now)
            continue
        before, e_before = _names(base_ref, path)
        if e_before:
            errors.append(e_before)
            continue
        checked += 1
        fresh = sorted(now - before)
        if fresh:
            added.append({"path": path, "names": fresh[:10]})
    return {"ok": not added, "skipped": "", "files": len(files), "checked": checked,
            "truncated": len(files) > 40, "added": added,
            "error": "; ".join(errors)[:300]}


def _badge_files_tracked():
    """True when README.md + tests/badge_sync.py are BOTH in the index.

    The index, not the disk: an UNTRACKED badge_sync.py must never be executed
    by a merge, and an untracked README must never be staged into one. After
    `merge --no-commit` the index IS the merged tree, so the branch's own new
    acceptance tests are already tracked there and badge_sync's `git ls-files`
    count includes them BEFORE the merge commit exists.
    """
    r = _git(["ls-files", "--", "README.md", "tests/badge_sync.py"])
    return {"README.md", "tests/badge_sync.py"} <= set(
        (r["out"] or "").splitlines())


def _arch_files_tracked():
    """True when the SELF repo ships BOTH the arch generator and its doc.

    The arch inventory is a DERIVED artifact of the whole tree (files +
    symbols), so a merge that adds a checker or a test file makes it stale by
    construction (measured 2026-12-28: two red pins after two such merges —
    d7138ea39e81, db8293674e3d). Same guard shape as the badge: the
    generator is only run when it is TRACKED, so a generic target never
    executes a same-named file.
    """
    r = _git(["ls-files", "--", "docs/ARCHITECTURE.md", "scripts/arch_inventory.py"])
    return {"docs/ARCHITECTURE.md", "scripts/arch_inventory.py"} <= set(
        (r["out"] or "").splitlines())


#: Fallback of the derived doc set the arch generator writes. The ONE list is
#: the generator's own — `config/docs.yaml` (`arch_staleness.files`, read by
#: `scripts/arch_inventory.py::_stamped_files`) — and `_arch_generated_paths()`
#: returns it; this tuple is used only when that file is absent or unreadable.
_ARCH_DERIVED_FALLBACK = (
    "docs/ARCHITECTURE.md",
    "docs/diagrams/architecture.svg",
    "docs/diagrams/longrun-architecture.html",
    "docs/diagrams/longrun-architecture-detail.html",
    "docs/diagrams/longrun-turn-workflow.html",
    "docs/diagrams/longrun-architecture-inventory.html",
)


def _arch_generated_paths():
    """The derived doc set: what the generator HEALS, rewrites, and the merge stages.

    Read from `config/docs.yaml` (`arch_staleness.files`) — the generator's OWN
    list (`scripts/arch_inventory.py::_stamped_files`), never a second copy here:
    the merge preview may tolerate a conflict only in a path the generator really
    heals. Unreadable config falls back to the shipped tuple, so an unparsable
    file never widens OR silently empties what the merge regenerates.
    """
    try:
        import yaml
        with open(os.path.join(repo_root(), "config", "docs.yaml"),
                  encoding="utf-8") as f:
            cfg = (yaml.safe_load(f) or {}).get("arch_staleness") or {}
    except Exception:  # noqa: BLE001 — no readable config = the shipped set
        return _ARCH_DERIVED_FALLBACK
    files = cfg.get("files")
    if not isinstance(files, (list, tuple)):
        return _ARCH_DERIVED_FALLBACK
    # An EXPLICIT list is honoured as given, even empty: the operator/config owns
    # the set, so an empty one tolerates nothing and regenerates nothing.
    out = []
    for p in files:
        if not isinstance(p, str):
            continue
        p = p.strip()
        if p.startswith("./"):
            p = p[2:]
        if not p or p.startswith("/") or ".." in p.split("/"):
            continue
        out.append(p)
    return tuple(out)


def _arch_conflict_regenerable(paths, gen):
    """True when a conflicted path set is CONFINED to what the generator rewrites.

    ONE predicate for both gates (the dry-run preview and the real merge that
    follows it): the SELF target must ship the generator+doc pair, and every
    conflicted path must be in the generator's own list. A generic target never
    runs its same-named script, so it can never heal anything.
    """
    return bool(self_target() and _arch_files_tracked() and gen and paths
                and all(p in gen for p in paths))


def _run_arch_sync():
    """Regenerate the arch inventory on the staged merge; stage what changed.

    Mirror of `_run_badge_sync`: the merge is staged (`--no-commit`) so the
    generator reads the MERGED tree, and only the derived files it rewrote are
    staged into the same merge commit. A failure aborts the merge, so a broken
    generator can never land a half-regenerated doc set.

    Note: the generator stamps with the CURRENT HEAD, which is still the
    pre-merge tip here; the content (file/symbol inventory) is what the pins
    check. `merge` re-runs this once at the MERGE commit and lands that refresh
    as a follow-up commit (`merge`'s "re-stamp" step), so the stamp names the
    commit it describes instead of lagging one behind.
    """
    import subprocess
    try:
        p = subprocess.run(
            [sys.executable, os.path.join("scripts", "arch_inventory.py")],
            cwd=repo_root(), capture_output=True, text=True, timeout=180,
            env=dict(os.environ, LONGRUN_OFFLINE="1"))
    except Exception as e:  # noqa: BLE001 — a hung/missing script is a red sync, not a crash
        return False, "arch_inventory could not run: %s" % e
    if p.returncode != 0:
        detail = ((p.stderr or "") + (p.stdout or "")).strip()
        return False, detail[-500:] or "arch_inventory exited %d" % p.returncode
    staged = []
    for rel in _arch_generated_paths():
        d = _git(["diff", "--quiet", "--", rel])
        if d["code"] == 1:
            a = _git(["add", "--", rel])
            if not a["ok"]:
                return False, "staging %s failed: %s" % (rel, a["err"] or a["out"])
            staged.append(rel)
        elif not d["ok"]:
            return False, "checking %s failed: %s" % (rel, d["err"] or d["out"])
    return True, ((p.stdout or "").strip()[-400:] or "no change") + (
        " | staged: " + ", ".join(staged) if staged else "")


def _arch_staged_now():
    """The derived paths the INDEX really holds, read from git — never from text.

    `_run_arch_sync` stages what the generator rewrote, so the staged set is a
    git fact (`diff --cached --name-only`), not something to parse back out of a
    human-readable detail string (evolve.review 2026-12-31: a comma or an extra
    space in that string would silently corrupt the re-stamp decision).
    """
    gen = set(_arch_generated_paths())
    if not gen:
        return []
    r = _git(["diff", "--cached", "--name-only", "--"] + sorted(gen))
    return [ln.strip() for ln in (r["out"] or "").splitlines()
            if ln.strip() in gen]


def _drop_arch_refresh(paths=None):
    """Undo a re-stamp that will NOT be committed, leaving the checkout CLEAN.

    `git checkout --` alone leaves the refresh STAGED (index vs HEAD dirty), so
    a refused follow-up would still hand back a dirty shared checkout — the exact
    defect this change removes. Handled ONE path at a time: a generated file the
    merge's HEAD does not track (a generator that ADDS a doc) would fail a whole
    combined pathspec and leave every other path dirty; it is deleted instead.

    `paths` SCOPES the drop to the validated set. Without it every generated doc
    is restored, which would clobber a staged or unstaged change on a path the
    caller never classified (evolve.review 2027-01-02, critical).
    """
    for rel in (list(paths) if paths is not None else _arch_generated_paths()):
        if _git(["cat-file", "-e", "HEAD:%s" % rel])["ok"]:
            if not _git(["restore", "--staged", "--worktree", "--", rel])["ok"]:
                _git(["checkout", "--", rel])
                _git(["reset", "-q", "HEAD", "--", rel])
        else:
            try:
                os.remove(os.path.join(repo_root(), rel))
            except OSError:
                pass


#: A stamp-only re-stamp — the regenerated docs differ from HEAD ONLY in the
#: arch-stamp lines (the commit name and date inside them) — mints no
#: follow-up commit while the stamp's lag stays under this cap. The docs
#: config already declares the doctrine (config/docs.yaml: the set "is
#: refreshed after SUBSTANTIAL changes, not every merge", threshold_commits
#: 20); the cap is half that threshold, so a skipped stamp can never make
#: the staleness checker fire. 2027-01-01 (operator order, bureaucracy cut):
#: 102 of that day's 413 commits were stamp-only re-stamps — content
#: identical, only the commit name inside the docs changed.
_ARCH_RESTAMP_LAG_CAP = 10

_STAMP_TOKEN_RES = (
    re.compile(r"(arch-stamp:\s*commit=)[0-9a-f]{7,40}"),
    re.compile(r"(stamp commit=)[0-9a-f]{7,40}"),
    re.compile(r"(arch-stamp:[^\n>]*?date=)[0-9]{4}-[0-9]{2}-[0-9]{2}"),
)


def _stamp_normalised(text):
    """A generated doc with its volatile arch-stamp tokens masked out."""
    for rx in _STAMP_TOKEN_RES:
        text = rx.sub(r"\1@", text)
    return text


def _arch_staged_stamp_only():
    """True when every staged generated doc differs from HEAD only in stamps.

    Both sides are read from git (HEAD blob vs index blob), never from the
    working tree, and compared with the stamp tokens normalised: a content
    change hiding behind a stamp change still counts as content. Any read
    failure answers False — the doubt always lands the follow-up commit.
    """
    staged = _arch_staged_now()
    if not staged:
        return False
    for rel in staged:
        head = _git(["show", "HEAD:%s" % rel])
        idx = _git(["show", ":%s" % rel])
        if not (head["ok"] and idx["ok"]):
            return False
        if _stamp_normalised(head["out"] or "") != _stamp_normalised(idx["out"] or ""):
            return False
    return True


def _arch_stamp_only_worktree(rel, ref="HEAD", index_ref=None):
    """True when the WORKING copy of `rel` differs from `ref:rel` only in stamps.

    2027-01-02 (autodebug 20270102-0455, repeat of 20261231-1705): the stamp-only
    gate read ONLY the index (`_arch_staged_now` / `_arch_staged_stamp_only`), so
    a generator run that rewrote a generated doc in the WORKING TREE without
    staging it was invisible — the merge commit landed, the process was
    preempted mid re-stamp, and the shared checkout stayed DIRTY with a
    stamp-only delta nothing could drop (`restore_trunk` refused it as UNIQUE
    edits because it compared bytes, not stamp-normalised text).
    """
    if rel not in set(_arch_generated_paths()):
        return False
    # The INDEX must still equal `index_ref` (default `ref`) for the path: a
    # STAGED content change whose working copy happens to match `ref` is unique
    # work, never a stamp-only leftover — dropping it would lose the change.
    # `restore_trunk` passes index_ref="HEAD" because it restores to HEAD while
    # comparing the working copy against the integration branch.
    if not _git(["diff", "--cached", "--quiet", index_ref or ref, "--", rel])["ok"]:
        return False
    r = _git(["show", "%s:%s" % (ref, rel)])
    if not r["ok"]:
        return False
    try:
        with open(os.path.join(repo_root(), rel), encoding="utf-8",
                  errors="replace") as fh:
            cur = fh.read()
    except OSError:
        return False
    return _stamp_normalised(r["out"] or "") == _stamp_normalised(cur)


def _arch_stamp_lag():
    """Commits HEAD has advanced past the committed arch-stamp, or None.

    None when no generated doc carries a readable stamp or the stamped
    commit is not an ancestor of HEAD — the caller treats an unknown lag as
    an unbounded one and lands the re-stamp.
    """
    for rel in _arch_generated_paths():
        r = _git(["show", "HEAD:%s" % rel])
        if not r["ok"]:
            continue
        m = re.search(r"arch-stamp:\s*commit=([0-9a-f]{7,40})", r["out"] or "")
        if not m:
            continue
        n = _git(["rev-list", "--count", "%s..HEAD" % m.group(1)])
        if not n["ok"]:
            return None
        try:
            return int((n["out"] or "").strip())
        except ValueError:
            return None
    return None


def _run_badge_sync():
    """Run tests/badge_sync.py on the staged merge; stage README if it changed.

    Returns `(ok, detail)`. The caller aborts the merge on `ok=False`, so a
    broken badge script can never land a half-synced README or a merge commit
    whose badge is stale by construction.
    """
    import subprocess
    try:
        p = subprocess.run(
            [sys.executable, os.path.join("tests", "badge_sync.py")],
            cwd=repo_root(), capture_output=True, text=True, timeout=60,
            env=dict(os.environ, LONGRUN_OFFLINE="1"))
    except Exception as e:  # noqa: BLE001 — a hung/missing script is a red badge, not a crash
        return False, "badge_sync could not run: %s" % e
    if p.returncode != 0:
        detail = ((p.stderr or "") + (p.stdout or "")).strip()
        return False, detail[-500:] or "badge_sync exited %d" % p.returncode
    # Stage README only when the sync actually rewrote it (worktree vs index):
    # a merge whose badge was already true must not gain a spurious README hunk.
    d = _git(["diff", "--quiet", "--", "README.md"])
    if d["code"] == 1:
        a = _git(["add", "--", "README.md"])
        if not a["ok"]:
            return False, "staging the synced README failed: %s" % (a["err"] or a["out"])
    elif not d["ok"]:
        return False, "checking the synced README failed: %s" % (d["err"] or d["out"])
    return True, (p.stdout or "").strip()


@_targeted
@_serialised
def merge(name, push=False):
    """Merge a proven experiment into the integration branch, Tearing a restore point.

    Deterministic guarantee: `prepare()` runs first, so the exact pre-merge state
    is a tagged commit before anything changes. Refuses when the switch is off, on
    a protected branch (`master`), or off the configured merge branch. A conflict
    is aborted and reported — the tree is left untouched. SELF merges also sync
    the DERIVED artifacts INTO the merge commit: README's test badge and, when
    the repo ships the pair, the architecture inventory (`_run_badge_sync`,
    `_run_arch_sync`); either sync failing aborts exactly like a conflict.
    """
    if not enabled():
        return _refused("merge")
    # 2026-12-15 (operator order): a branch need not be `evo/<name>` to merge.
    # The `evo(<name>):` tip format is the evolve-commit contract, not git's
    # law — a FOREIGN branch (fix/*, auto/*, any existing ref) merges under the
    # SAME gates (dirty trunk, dry-run, loss-risk, restore tag, test oracle);
    # only the prefix requirement is dropped. `name` resolves as the literal
    # branch when it exists, else as `evo/<name>`.
    raw = str(name or "").strip()
    if (not raw or ".." in raw or raw.startswith("-") or " " in raw
            or raw.endswith("/") or raw.startswith("/")):
        return {"ok": False, "error": "invalid experiment name %r" % name}
    if _branch_exists(raw):
        n = raw.replace("/", "-")
        branch = raw
    else:
        n = _valid_name(raw)
        if not n:
            return {"ok": False, "error": "invalid experiment name %r" % name}
        branch = EVO_PREFIX + n
        if not _branch_exists(branch):
            return {"ok": False, "error": "unknown experiment %r" % n}
    cur = _current_branch()
    merge_branch = str(_cfg().get("merge_branch"))
    # `master`/`main` are OPERATOR-ONLY only for the SELF target (the harness backup
    # branch). A GENERIC target evolves the operator's OWN project, where the branch it
    # captured IS the integration branch the agent is asked to land on.
    if self_target() and cur in PROTECTED_BRANCHES:
        return {"ok": False, "error": ("%r is operator-only — the agent never fast-forwards "
                                       "or merges into it" % cur), "branch": cur}
    if cur != merge_branch:
        return {"ok": False, "error": ("merge lands on %r; the checkout is on %r — switch "
                                       "first" % (merge_branch, cur or "(detached)")),
                "branch": cur}
    # Recognisability is ENFORCED, not asked: the merge commit itself records
    # the integration (Experiment/Create/Change lines), so a foreign tip is
    # identified by the merge, not by its prefix (operator order 2026-12-15:
    # only the `evo(<name>):` prefix requirement is dropped, every other gate
    # stays — dry-run, loss-risk, restore tag, test oracle).
    tip = _git(["log", "-1", "--format=%s", branch])["out"].strip()
    # Automated-verification proxy (deterministic + cheap), SELF target only: a harness
    # SOURCE change must carry a TEST change, or the merge is refused — the operator's
    # "pass automated verification" rule made concrete without spawning a heavy run. An
    # EMPTY change (a pure revert that restores the integration branch's own tree) has
    # nothing new to verify and needs no test.
    _sig = (review(n, branch_override=branch, ai=False).get("signals") or [])
    if (self_target() and not same_tree(merge_branch, branch)
            and any("NO test change" in s for s in _sig)):
        return {"ok": False, "name": n, "branch": branch, "signals": _sig,
                "error": ("merge refused: this experiment changes `src/longrun/` with NO test "
                          "change. Add a test that pins it (or explain why none is needed), then "
                          "re-run evolve{action:'review'} and merge.")}
    # 2026-12-11: a DIRTY integration checkout is refused BEFORE anything is attempted.
    # Measured: `git merge --no-ff` against one fails with `would be overwritten by
    # merge`, and the classifier below used to fold that into a FALSE "conflict", so the
    # caller was told `merge conflict integrating '<name>' — aborted` and hunted a
    # content conflict that did not exist. A dirty tree is not a conflict: it is
    # UNCOMMITTED WORK on the trunk, and it is named as such. Nothing is merged, no
    # restore point is torn, and no `git merge` process is ever started.
    st = _git(["status", "--porcelain", "--untracked-files=no"])
    dirty = [ln[3:].strip() for ln in (st["out"] or "").splitlines() if ln.strip()]
    # 2026-12-29 (measured: a service restart mid-merge left a PAUSED merge in the
    # integration checkout — MERGE_HEAD present, 0 unmerged paths, the 10 staged
    # files ARE the merge's own content). The gate below refused it as DIRTY, and
    # every other door was guarded too (evolve.continue looks in the worktree,
    # restore_trunk refuses UNIQUE edits, git commit is blocked on the shared
    # checkout), so the merge could never be finished. When a merge is PAUSED with
    # zero unmerged paths it is a RESUMABLE merge, not uncommitted work: fall
    # through to the staged-MERGE_HEAD commit path below.
    # The dirty set must be EXACTLY the merge's own staged content: every
    # porcelain row index-status only (first column non-space, second column
    # space), zero unmerged paths, no untracked. Anything unstaged/untracked
    # makes _paused_merge False so the DIRTY refusal below names the files —
    # otherwise unrelated work would be swept into the merge commit.
    _merge_head = _git(["rev-parse", "--verify", "--quiet", "MERGE_HEAD"])["ok"]
    # `st` above uses --untracked-files=no, so ?? rows are invisible there.
    # A paused merge may resume ONLY on its exact staged content: any
    # untracked file on top disqualifies it (measured by the real-repo pin
    # paused_merge_resume_real_repo.py case (c) — the ?? row was silently
    # ignored and the merge was treated as staged-only clean).
    _st_u = _git(["status", "--porcelain"])
    _untracked = [ln[3:].strip() for ln in (_st_u["out"] or "").splitlines()
                  if ln.startswith("??")]
    _paused_merge = (bool(dirty)
                     and _merge_head
                     and not _untracked
                     and _paused_merge_rows((st["out"] or "").splitlines()))
    # 2027-01-02 (autodebug 20270102-0455): a generator run that rewrote a
    # generated doc in the WORKING TREE without staging it (a merge preempted
    # between the re-stamp generator write and its staging) left the shared
    # checkout DIRTY with a delta that is ONLY the arch-stamp — and every door
    # refused it: this gate as DIRTY, `restore_trunk` as UNIQUE edits. Drop it
    # here, so the next merge self-heals instead of deadlocking the round.
    _wt_stamp_dropped = []
    if dirty and not _merge_head:
        if all(_arch_stamp_only_worktree(p, "HEAD") for p in dirty):
            _wt_stamp_dropped = list(dirty)
            # SCOPED to the validated paths: never restore a generated doc the
            # caller did not classify (a staged change there is unique work).
            _drop_arch_refresh(_wt_stamp_dropped)
            dirty = []
    if (dirty and not _paused_merge) or (_merge_head and _untracked):
        dirty = dirty + [u for u in _untracked if u not in dirty] if _merge_head else dirty
        return {"ok": False, "name": n, "branch": merge_branch, "dirty": dirty,
                "error": ("the integration checkout %r is DIRTY (%d file(s): %s) — commit "
                          "inside a worktree or run evolve{action:'restore_trunk'} to drop "
                          "byte-identical leftovers, then merge again"
                          % (merge_branch, len(dirty), ", ".join(dirty[:5])))}
    # 2026-12-31 (autodebug 20261231-2330 — the hole that LOST a round's
    # deliverable): a branch with NOTHING to integrate (0 commits ahead of the
    # target) whose worktree is still DIRTY is neither 'merged' nor 'open'
    # experiment — the merge of nothing reported `integrated … restore point`
    # and returned ok, the shared checkout stayed clean, no unmerged branch
    # existed, and the round's ONLY work (an untracked RED pin) sat in a
    # worktree one prune away from deletion. A merge that lands NOTHING must
    # never read as delivered: refuse by name, before the restore point.
    # A CLEAN 0-ahead branch keeps the old behaviour (a truthful no-op), and a
    # branch with real commits is untouched by this gate.
    _ahead = commits_ahead(merge_branch, branch)
    if _ahead == 0:
        _wt_d = worktree_dirty_paths(branch, n)
        # FAIL CLOSED: an unreadable worktree is NOT a clean one — the gate that
        # exists to stop a merge of nothing must not be bypassed by a git error.
        if _wt_d.get("dirty") is None:
            return {"ok": False, "name": n, "branch": merge_branch,
                    "nothing_to_integrate": True, "ahead": 0,
                    "worktree": _wt_d.get("path") or "",
                    "error": ("merge refused: branch %r has 0 commits ahead of %r and "
                              "the state of its worktree (%s) could not be read (%s) — "
                              "refusing rather than merging nothing over unread "
                              "uncommitted work"
                              % (branch, merge_branch, _wt_d.get("path") or "?",
                                 _wt_d.get("error") or "git status failed"))}
        _wt_dirty = _wt_d.get("dirty") or []
        if _wt_dirty:
            _wt_p = _wt_d.get("path") or _worktree_path(n)
            return {"ok": False, "name": n, "branch": merge_branch,
                    "nothing_to_integrate": True, "ahead": 0,
                    "worktree_dirty": _wt_dirty,
                    "worktree": _wt_p,
                    "hint": ("commit the work inside %s with evolve{action:'commit'} "
                             "(the branch carries 0 commits of its own), then merge "
                             "again; or drop it deliberately if it is not wanted"
                             % _wt_p),
                    "error": ("merge refused: branch %r has 0 commits ahead of %r — "
                              "nothing to integrate — while its worktree still holds "
                              "%d uncommitted path(s) that the merge would NOT carry: "
                              "%s. Nothing merged, no restore point torn. Commit that "
                              "work inside the worktree (evolve{action:'commit'}) and "
                              "merge again"
                              % (branch, merge_branch, len(_wt_dirty),
                                 ", ".join(_wt_dirty[:10])))}
    # 2026-12-13: PRE-MERGE GATES — a clean merge is NOT proof the intent
    # survived (same-line edits conflict loudly; different-line edits and
    # delete-vs-fix merge CLEAN and drop work silently). Both gates run
    # BEFORE the restore point is torn, so a refusal changes NOTHING.
    _wt = _worktree_path(n)
    _hint = (
        "DEFAULT: bring the branch up to date by MERGING the target INTO it — "
        "`git -C %s merge %s` — harmonise the conflicts, commit inside the "
        "worktree, re-run the battery, then merge again. REBASE is the "
        "EXCEPTION (a private branch, clearly simpler): "
        "evolve{action:'rebase', name:'%s', resolve:true} → harmonise → "
        "evolve{action:'continue', name:'%s'}, then review and merge."
        % (_wt, merge_branch, n, n))
    # Gate 1 — dry-run: `merge-tree` performs a REAL merge (rename detection
    # included) in the object db only. Exit 1 = predicted conflict, named
    # in the output before the blank line. No index, no worktree touched.
    # 2026-12-31 (autodebug 20261231-1235, a REGRESSION of the FIXED 20261229-2050):
    # the generated arch docs conflict on EVERY merge that moves the trunk — their
    # only difference is the `arch-stamp` line and the inventory body — while the
    # marker-healing fix could only run AFTER a merge, so this preview refused
    # first and every merge cost an extra agent turn (`git merge` + regenerate).
    # A conflict confined to the generator's OWN file list is therefore not fatal:
    # the merge proceeds and the generator heals + rewrites those paths BEFORE the
    # merge commit. ANY other conflicted path still refuses, same message as ever.
    _preview = ""
    _gen = set(_arch_generated_paths())
    _gen_conflict = []
    _mt = _git(["merge-tree", "--write-tree", "--name-only", merge_branch, branch])
    if _mt["code"] == 1:
        _lines = (_mt["out"] or "").splitlines()
        _paths = []
        for _ln in _lines[1:]:
            if not _ln.strip():
                break
            _paths.append(_ln.strip())
        if not _arch_conflict_regenerable(_paths, _gen):
            return {"ok": False, "name": n, "branch": merge_branch,
                    "conflicts": _paths, "hint": _hint,
                    "error": ("merge preview (merge-tree dry-run) predicts a "
                              "conflict in: %s — nothing attempted, tree untouched"
                              % (", ".join(_paths) or "(see merge-tree output)"))}
        _gen_conflict = list(_paths)
        _preview = (_lines[0][:12] if _lines else "")
    elif _mt["ok"]:
        _preview = (_mt["out"] or "").splitlines()[0][:12] if (_mt["out"] or "").splitlines() else ""
    # else: ancient git without --write-tree — fall through to the real
    # merge, which still aborts on conflict as before.
    # Gate 2 — deletion ledger: delete-vs-modify, or both sides removing the
    # same original line (fix vs delete). Each suspect path needs an
    # `ACK-DELETE: <path>` line in the tip commit body, else refusal.
    _risk = merge_loss_risk(merge_branch, branch)
    _acked = set()
    if _risk["suspect"]:
        _body = _git(["log", "-1", "--format=%B", branch])["out"] or ""
        _acked = {p for p in _risk["suspect"] if ("ACK-DELETE: " + p) in _body}
        _unacked = [p for p in _risk["suspect"]
                    if p not in _acked
                    # a CONFLICTED generated doc is rewritten by the generator
                    # below, so nothing the loss gate saw there survives it
                    and not (p in _gen_conflict and p in _gen)]
        if _unacked:
            return {"ok": False, "name": n, "branch": merge_branch,
                    "loss_suspect": _unacked, "detail": _risk["detail"],
                    "hint": ("read both diffs; if the deletion is INTENDED, add a "
                             "Changes bullet `ACK-DELETE: <path> (reason)` via "
                             "evolve{action:'commit'} and record it with "
                             "git.note_add; if not, harmonise in the worktree first"),
                    "error": ("merge refused: clean-merge loss suspect in %s — one "
                              "side deletes what the other side edited (detail: %s). "
                              "No ack, no merge."
                              % (", ".join(_unacked),
                                 _risk["detail"] or "delete-vs-modify"))}
    # Gate 2b — undefined names (ruff F821) the branch INTRODUCES. A rename that
    # drops a parameter while the body still writes it merges clean, reviews clean
    # and dies at runtime inside a swallowed except (2026-12-18: `chat_id`). The
    # machine can settle this in a second, so it does — before the restore point.
    _undef = undefined_names(_risk.get("base") or merge_branch, branch)
    if _undef.get("ok") is False:
        return {"ok": False, "name": n, "branch": merge_branch,
                "undefined_names": _undef["added"],
                "hint": ("run the static check in the worktree: `ruff check "
                         "--select F821 <path>`; fix the name (or import it) and "
                         "commit again"),
                "error": ("merge refused: the branch introduces undefined name(s) "
                          "%s — Python would raise NameError at runtime; nothing "
                          "merged, tree untouched"
                          % ", ".join("%s in %s" % ("/".join(x["names"]), x["path"])
                                     for x in _undef["added"][:5]))}
    _healed = []
    _pre_merge_head = _head_sha()
    rp = prepare("pre-merge-%s" % n)
    if not rp.get("ok"):
        return {"ok": False, "error": "could not tear a restore point: %s" % rp.get("error")}
    msg = ("merge(evo): integrate %s into %s\n\nExperiment: %s\nChange: %s\nRestore: %s"
           % (n, merge_branch, branch, tip, rp.get("tag")))
    # 2026-12-15 badge-into-merge: README's test count is DERIVED (tracked
    # acceptance pins minus battery exclusions, tests/badge_sync.py), so every
    # merge that adds a pin landed a stale badge and reddened the count pin
    # until a follow-up worktree edited two numbers (measured again this day:
    # trunk badge 1675, measured count 1676). The merge itself now syncs it:
    # stage the merge with --no-commit, run badge_sync against the merged
    # INDEX (the branch's new tests are already tracked there, so the count is
    # the merged count), stage README if it changed, then commit with the SAME
    # merge message — one merge commit, badge true by construction. SELF
    # target only AND only when both files are tracked: badge_sync.py is this
    # repo's own script, so a generic target must never execute a same-named
    # file, and a repo without the pair keeps the exact old one-command merge.
    _badge = self_target() and _badge_files_tracked()
    _arch = self_target() and _arch_files_tracked()
    # 2026-12-29: a PAUSED merge (MERGE_HEAD, 0 unmerged paths) is already staged —
    # running `git merge` again would fail with 'You have not concluded your
    # merge'. Skip straight to the staged-MERGE_HEAD commit path below.
    if _paused_merge:
        m = {"ok": True, "out": "", "err": "", "code": 0}
    elif _badge or _arch:
        m = _git(["merge", "--no-ff", "--no-commit", branch])
    else:
        m = _git(["merge", "--no-ff", "-m", msg, branch])
    if not m["ok"]:
        kind, files = classify_merge_failure(m["out"], m["err"])
        if kind == "overwrite":
            # NOT a conflict: the trunk holds UNCOMMITTED changes to files this merge
            # touches. There is no unmerged index, so `merge --abort` has nothing to
            # undo and the word "conflict" would send the caller hunting a clash that
            # does not exist (measured 2026-12-11: agents thrashed exactly there).
            return {"ok": False, "name": n, "branch": merge_branch,
                    "overwrites": files, "restore": rp.get("tag"),
                    "error": ("the integration checkout has uncommitted changes to %s "
                              "that the merge would overwrite — this is NOT a content "
                              "clash: commit those files, or run "
                              "evolve{action:'restore_trunk'} to drop byte-identical "
                              "leftovers, then merge again"
                              % (", ".join(files) or "(see git output)"))}
        if kind == "busy":
            return {"ok": False, "name": n, "branch": n, "busy": True,
                    "restore": rp.get("tag"),
                    "error": ("%s: another writer is active on the integration "
                              "checkout %s (%s already exists) — nothing was "
                              "merged; retry once that writer finishes"
                              % (WORKTREE_WRITER_BUSY, repo_root(),
                                 os.path.join(_abs_git_dir(repo_root()) or ".git",
                                              "index.lock")))}
        if kind == "conflict":
            files = _unmerged() or files
        # 2026-12-31: a conflict the dry-run already vetted as GENERATED-ONLY is
        # not aborted — the generator heals it right below (the very recovery the
        # caller used to do by hand in its worktree: merge the target in, then
        # regenerate), and the merge commit then carries the regenerated docs.
        _healable = (bool(_gen_conflict) and kind == "conflict"
                     and _arch_conflict_regenerable(files, _gen))
        if not _healable:
            _git(["merge", "--abort"])
            out = {"ok": False, "name": n, "branch": n,
                   "error": ("merge conflict integrating %r — aborted, tree "
                             "unchanged" % n) if kind == "conflict" else (m["err"] or "merge failed"),
                   "restore": rp.get("tag")}
            if files:
                out["conflicts"] = files
                _wt = _worktree_path(n)
                out["hint"] = (
                    "the experiment is behind the moved integration branch. DEFAULT: bring it "
                    "up to date by MERGING the target INTO it — `git -C %s merge %s` — harmonise "
                    "the conflicts, commit inside the worktree, re-run the battery, then merge "
                    "again. REBASE is the EXCEPTION (a private branch, clearly simpler): "
                    "evolve{action:'rebase', name:'%s', resolve:true} → harmonise → "
                    "evolve{action:'continue', name:'%s'}, then review and merge."
                    % (_wt, merge_branch, n, n))
            return out
        _healed = list(files)
    _badge_out = ""
    _arch_out = ""
    if (_badge or _arch or _paused_merge) and _git(["rev-parse", "--verify", "--quiet", "MERGE_HEAD"])["ok"]:
        # A real merge is staged. No MERGE_HEAD = "already up to date": nothing
        # was merged, so no derived sync and NO commit may be minted here.
        if _badge and _badge_files_tracked():
            # Re-checked on the merged index: a branch that DELETES README or
            # badge_sync.py merges without a sync instead of failing on a
            # script that is no longer there.
            _bok, _bdetail = _run_badge_sync()
            if not _bok:
                _git(["merge", "--abort"])
                return {"ok": False, "name": n, "branch": merge_branch,
                        "restore": rp.get("tag"),
                        "error": ("badge sync failed integrating %r — merge "
                                  "aborted, tree unchanged: %s" % (n, _bdetail))}
            _badge_out = _bdetail
        if _arch and _arch_files_tracked():
            # Same re-check: a branch that DELETES the generator or its doc
            # merges without a sync instead of failing on a script gone.
            _aok, _adetail = _run_arch_sync()
            if not _aok:
                _git(["merge", "--abort"])
                return {"ok": False, "name": n, "branch": merge_branch,
                        "restore": rp.get("tag"),
                        "error": ("arch sync failed integrating %r — merge "
                                  "aborted, tree unchanged: %s" % (n, _adetail))}
            _arch_out = _adetail
        if _healed:
            # an unmerged index entry would make `git commit` refuse the merge it
            # is meant to conclude: stage every healed generated doc
            for _rel in _unmerged():
                if _rel in _healed:
                    _git(["add", "--", _rel])
        c = _git(["commit", "-m", msg])
        if not c["ok"]:
            # e.g. a pre-commit hook refused the merge commit (the old
            # one-command merge never ran pre-commit): abort so the checkout
            # is left exactly as before, MERGE_HEAD and all.
            _git(["merge", "--abort"])
            return {"ok": False, "name": n, "branch": merge_branch,
                    "restore": rp.get("tag"),
                    "error": ("merge commit failed integrating %r — merge "
                              "aborted, tree unchanged: %s"
                              % (n, (c["err"] or c["out"]
                                     or "git commit failed").strip()[-500:]))}
    sha = _head_sha()
    _verified = verify_merge_result(sha, merge_branch, branch, _pre_merge_head)
    if not _verified.get("ok"):
        return {"ok": False, "name": n, "branch": merge_branch,
                "merge_commit": sha[:12] if sha else "",
                "restore": rp.get("tag"), "preview_tree": _preview,
                "verified": False, "error": _verified.get("error")}
    out = {"ok": True, "name": n, "branch": merge_branch, "merge_commit": sha[:12],
           "restore": rp.get("tag"), "preview_tree": _preview,
           "stdout": "integrated %r into %s @ %s (restore point %s)"
                     % (n, merge_branch, sha[:12], rp.get("tag"))}
    # 2026-12-31 (autodebug 20261231-1705): the arch sync above stamps with the
    # PRE-merge tip — HEAD is still that tip while the merge is staged — so the
    # merge commit's docs named a commit BEHIND them, and the only way to refresh
    # the stamp was regenerating by hand in the shared checkout, which left it
    # DIRTY (6 modified generated files, `1.3.4+<sha>.dirty`). The merge now lands
    # that refresh itself: regenerate at HEAD (now the merge commit) and COMMIT it
    # as a follow-up on the target branch — the same shape the branch re-stamp
    # commits use — so the checkout ends CLEAN and `docs/ARCHITECTURE.md` names the
    # merge commit.
    # Runs on EVERY landed merge, even when the first sync staged nothing: in that
    # case the committed doc still carries the PRE-merge stamp, and only a run AT
    # the merge commit names it. A run that stages nothing costs one generator call
    # and mints no commit. The follow-up itself names the merge commit, so the
    # stamp lags THAT commit by one — the tolerated lag (config/docs.yaml
    # threshold 20) moves one commit forward; what it removes is the DIRTY
    # shared checkout.
    # 2027-01-01 (operator order): a refresh whose ONLY delta is the stamp
    # itself no longer mints a commit — that was 102 of the day's 413 commits
    # with zero content change. `_arch_staged_stamp_only` + `_arch_stamp_lag`
    # gate the follow-up: stamp-only and lag under the cap (10, half the
    # tolerated 20) → drop the refresh, declare `arch_restamp_skipped`; any
    # content delta, an unknown lag, or the cap reached → the follow-up
    # lands exactly as before.
    if _arch and _arch_files_tracked() and sha and sha != _pre_merge_head:
        _rs_msg = ("merge(evo): re-stamp the generated arch docs at the merge commit %s"
                   "\n\nExperiment: %s\nChange: arch inventory regenerated at %s (its"
                   " arch-stamp names the commit it describes)\nRestore: %s"
                   % (sha[:8], branch, sha[:8], rp.get("tag") or "none"))
        _rs_ok, _rs_detail = _run_arch_sync()
        _rs_staged = _arch_staged_now() if _rs_ok else []
        if not _rs_ok:
            # a failing re-stamp must not leave the tree dirty or hide the merge
            _drop_arch_refresh()
            out["arch_restamp_error"] = _rs_detail
        elif _rs_staged:
            _lag = _arch_stamp_lag()
            if (_lag is not None and _lag < _ARCH_RESTAMP_LAG_CAP
                    and _arch_staged_stamp_only()):
                # STAMP-ONLY refresh, lag inside tolerance: no follow-up
                # commit. The refresh is dropped (checkout stays clean) and
                # the skip is declared on the result; the next content
                # change — or the lag reaching the cap — lands the stamp.
                _drop_arch_refresh()
                out["arch_restamp_skipped"] = (
                    "stamp-only refresh dropped (no content change); the "
                    "arch-stamp lags %d commit(s), cap %d of the tolerated 20"
                    % (_lag, _ARCH_RESTAMP_LAG_CAP))
            else:
                # an explicit pathspec: the follow-up commits the re-stamped docs and
                # NEVER sweeps something else a caller happened to have staged.
                _rs = _git(["commit", "-m", _rs_msg, "--"] + _rs_staged)
                if _rs["ok"]:
                    out["arch_commit"] = _head_sha()[:12]
                else:
                    # a refused follow-up must never leave the docs dirty: drop the
                    # refresh and keep the merge's own (lagging) stamp, saying why
                    _drop_arch_refresh()
                    out["arch_restamp_error"] = ((_rs["err"] or _rs["out"]
                                                  or "git commit failed").strip()[-300:])
    if _wt_stamp_dropped:
        out["arch_worktree_stamp_dropped"] = (
            "stamp-only working-tree delta of generated doc(s) dropped before "
            "the merge (no content change): %s" % ", ".join(_wt_stamp_dropped))
    if _acked:
        out["deletion_ack"] = sorted(_acked)
    if _badge_out:
        out["badge_sync"] = _badge_out
    if _arch_out:
        out["arch_sync"] = _arch_out
    if _healed:
        out["healed_conflicts"] = _healed
    # The static gate's outcome is DECLARED, never assumed: a skip (ruff absent,
    # git diff failed) and a truncated file list both ride the merge result, so a
    # permanently missing ruff cannot silently disable the check unnoticed.
    out["undefined_names"] = {"checked": _undef.get("checked", 0),
                              "files": _undef.get("files", 0),
                              "skipped": _undef.get("skipped", ""),
                              "error": _undef.get("error", ""),
                              "truncated": bool(_undef.get("truncated"))}
    # Gate 3 — post-merge claim check (file level): every path the branch
    # ADDED/MODIFIED must exist in the merged HEAD. A missing one means the
    # merge swallowed it (e.g. rename/delete) — the merge STANDS but the
    # verdict is RED with the restore tag, so the operator can roll back.
    _mbsha = _risk.get("base") or ""
    if _mbsha:
        _del_b, _mod_b = _name_status(_mbsha, branch)
        _head_paths = set((_git(["ls-tree", "-r", "--name-only", "HEAD"])["out"] or "").splitlines())
        _missing = sorted(p for p in (_mod_b - _del_b) if p not in _head_paths)
        if _missing:
            out["ok"] = False
            out["loss_suspect"] = _missing
            out["error"] = ("merge landed but branch paths missing in HEAD: %s — "
                            "loss suspect; restore point %s, roll back with "
                            "`git reset --hard %s` and harmonise first"
                            % (", ".join(_missing), rp.get("tag"), rp.get("tag")))
    # Gate 4 — test oracle on the MERGED tree (SAM-lite, arXiv 2310.02395):
    # a semantic conflict across DIFFERENT files (one side changes a
    # signature, the other adds a caller) merges clean and only fails at
    # runtime. The acceptance pins changed by EITHER side since the base are
    # the partial specifications: run them here, on HEAD as merged, and a
    # red pin is the conflict git cannot see. Verdict RED with the restore
    # tag — the merge STANDS, the caller decides whether to roll back.
    _tests = []
    if _mbsha:
        for _side in (branch, merge_branch):
            _r = _git(["diff", "--name-only", _mbsha, _side, "--", "tests/acceptance"])
            for _p in (_r["out"] or "").splitlines():
                _p = _p.strip()
                if _p.endswith(".py") and _p in _head_paths and _p not in _tests:
                    _tests.append(_p)
    if _tests:
        import subprocess as _sp
        _env = dict(os.environ, LONGRUN_OFFLINE="1")
        _oracle_failed = []
        for _t in _tests[:10]:
            try:
                _p = _sp.run([sys.executable, _t], cwd=repo_root(), env=_env,
                             capture_output=True, text=True, timeout=120)
                if _p.returncode != 0:
                    _oracle_failed.append(_t)
            except Exception:  # noqa: BLE001 — a hung test is a red oracle, not a crash
                _oracle_failed.append(_t)
        out["test_oracle"] = {"tests": _tests[:10], "failed": _oracle_failed,
                              "truncated": len(_tests) > 10}
        if _oracle_failed:
            out["ok"] = False
            out["error"] = ("merge landed but the test oracle is RED on the merged "
                            "tree: %s — semantic conflict across files; restore "
                            "point %s, roll back with `git reset --hard %s` and "
                            "harmonise first"
                            % (", ".join(_oracle_failed), rp.get("tag"), rp.get("tag")))
    else:
        out["test_oracle"] = "no acceptance test changed on either side — no oracle"
    # JAG-666: the ONE place a merge succeeds, so ONE event says the Source Control
    # panel's durable view just changed. Without it the panel kept a stale
    # "1 unmerged branch" on screen until a manual reload (measured 2026-12-08:
    # `evolve.merge` of evo/seed-branch-generic, git already said 0). The panel
    # subscribes to this kind on the existing /api/feed and refreshes itself.
    try:
        from longrun.core import events as _ev
        _ev.publish("evolve.merge", name=n, branch=merge_branch,
                    merge_commit=sha[:12])
    except Exception:  # noqa: BLE001 — a UI event must never fail the merge
        pass
    # Post-merge gate (2026-12-27): a SELF source merge owes a restart+
    # diagnose read-back. Record it durably; diagnostics surfaces it as
    # service.stale until a post-merge process clears it (see post_merge).
    if self_target() and out.get("ok"):
        try:
            from longrun.core import post_merge as _pm
            _pm.record_pending(n, sha[:12])
            out["post_merge"] = {"pending": "restart+diagnose",
                                 "experiment": n, "merge_commit": sha[:12]}
        except Exception:  # noqa: BLE001 — bookkeeping must never fail a merge
            pass
    if push:
        rem = str(_cfg().get("remote") or "").strip()
        if not rem:
            # The cloneable-repo rule: never assume the shared `origin` is ours. The
            # merge itself stands (local), the push is refused WITH the reason.
            out["pushed"] = False
            out["push_error"] = ("no push remote configured: this repository is cloned by "
                                 "anyone, so experiments stay LOCAL. Fork the repository and "
                                 "set `evo.remote` (or LONGRUN_EVO_REMOTE) to YOUR fork "
                                 "before pushing.")
        else:
            pu = _git(["push", rem, merge_branch], timeout=120)
            out["pushed"] = bool(pu["ok"])
            if not pu["ok"]:
                out["push_error"] = pu["err"] or "push failed"
    return out


def _tag_merged(name, sha):
    """Best-effort provenance tag `merged/<name>` at `sha`.

    A REBASE linearises a branch (and a later fast-forward makes its tip a mere
    ancestor), so the graph stops drawing the branch — provenance vanishes. This tag
    names WHERE it landed, so the branch stays findable after a rebase/ff: when the
    branch is later merged/ff'd into the trunk the tag travels with the commit and is
    drawn there. It NEVER fails the operation: a tag error (a namespace clash) is
    ignored and the rebase result still stands.
    """
    if not sha:
        return
    # Non-force, like `prepare()`: provenance is never moved either — a reused
    # name takes the next free `-2`/`-3` suffix instead.
    _git(["tag", _free_restore_tag("merged/" + str(name)), sha])


@_targeted
@_serialised
@_wt_serialised
def rebase(name, resolve=False):
    """Re-attach an experiment onto the moved integration HEAD — no dead conflict.

    After another experiment merged, an open experiment is BEHIND the integration
    branch and a plain merge conflicts. `rebase` rewrites the experiment's commits on
    top of the CURRENT HEAD so it can be reviewed and merged cleanly. On conflict it
    ABORTS (the tree is left exactly as it was) and reports the CONFLICTing files, so
    the caller resolves them inside the worktree. Requires the switch ON and a clean
    worktree. The base tag is untouched: history is rewritten, the record is not lost.
    """
    if not enabled():
        return _refused("rebase")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    branch = EVO_PREFIX + n
    if not _branch_exists(branch):
        return {"ok": False, "error": "unknown experiment %r" % n}
    path = _worktree_path(n)
    if not os.path.isdir(path):
        return {"ok": False, "error": "unknown experiment %r (no worktree)" % n}
    if _current_branch(path) in PROTECTED_BRANCHES:
        return {"ok": False, "error": "%r is operator-only" % _current_branch(path)}
    if not _is_clean(path):
        return {"ok": False, "error": "the experiment worktree is dirty — commit inside it "
                                      "with evolve{action:'commit'} before a rebase"}
    head = _head_sha()
    before = _head_sha(path)
    if before == head:
        _tag_merged(n, before)
        return {"ok": True, "name": n, "up_to_date": True,
                "stdout": "experiment %r is already on HEAD" % n}
    r = _git(["rebase", head], path)
    if not r["ok"]:
        files = _unmerged(path) or _conflict_markers(path)
        if resolve:
            return _pending(n, path, files)
        _git(["rebase", "--abort"], path)
        return {"ok": False, "name": n, "conflicts": files,
                "error": ("rebase of %r hit a conflict — aborted; resolve these files "
                          "in %s then retry, or re-run rebase with resolve:true to "
                          "harmonise them in the worktree" % (n, path)) if files
                         else (r["err"] or "rebase failed")}
    after = _head_sha(path)
    _tag_merged(n, after)
    return {"ok": True, "name": n, "branch": branch, "base": before[:12],
            "head": after[:12], "onto": head[:12],
            "stdout": ("rebased %r onto %s; re-run the battery INSIDE the worktree, then "
                       "evolve{action:'review'} and merge" % (n, head[:12]))}


@_targeted
@_serialised
@_wt_serialised
def continue_op(name):
    """Finish the rebase/merge LEFT OPEN in the worktree after harmonising the files.

    Refuses while conflict markers or unmerged paths remain (prove the resolve first),
    then stages the resolved files and runs `git rebase --continue` / `git merge
    --continue` with a NON-interactive editor. A NEW conflict STOPS again and reports the
    files; a clean finish returns the new head. This is the ONE place a conflict is
    completed in the worktree — never by hand in a shared checkout.
    """
    if not enabled():
        return _refused("continue")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    path = _worktree_path(n)
    if not os.path.isdir(path):
        return {"ok": False, "error": "unknown experiment %r (no worktree)" % n}
    op = _in_progress(path)
    if not op:
        return {"ok": False, "name": n, "error": ("no rebase or merge in progress in the "
                                                  "worktree — nothing to continue")}
    markers = _conflict_markers(path)
    if markers:
        # Gate on the MARKER, not on the index: a file the agent just reconciled still
        # shows as unmerged until `git add` stages it, so an unmerged-but-markerless file
        # is a resolved one and `add -A` below is what clears it.
        return _pending(n, path, sorted(set(markers) | set(_unmerged(path))))
    _git(["add", "-A"], path)
    r = _git(["-c", "core.editor=true"] + [op, "--continue"], path)
    if not r["ok"]:
        files = _unmerged(path) or _conflict_markers(path)
        if files or "CONFLICT" in (r["out"] + r["err"]):
            return _pending(n, path, files)
        return {"ok": False, "name": n, "error": r["err"] or ("%s --continue failed" % op)}
    head = _head_sha(path)
    if op == "rebase":
        _tag_merged(n, head)
    return {"ok": True, "name": n, "branch": EVO_PREFIX + n, "head": head[:12],
            "stdout": ("%s continued and finished (head %s) — re-run the battery INSIDE the "
                       "worktree, then evolve{action:'review'} and merge" % (op, head[:12]))}


@_targeted
@_serialised
@_wt_serialised
def abort_op(name):
    """Give up the rebase/merge LEFT OPEN in the worktree, back to its pre-op state."""
    if not enabled():
        return _refused("abort")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    # Verify the named experiment FIRST: an unknown name must never reach the
    # shared-checkout paused-merge path below (it could otherwise abort a
    # merge that has nothing to do with the requested experiment).
    if not _branch_exists(EVO_PREFIX + n):
        return {"ok": False, "error": "unknown experiment %r (no branch)" % n}
    path = _worktree_path(n)
    op = _in_progress(path) if os.path.isdir(path) else ""
    if not op:
        # Sanctioned exit from a PAUSED integration merge on the shared
        # checkout (evolve.merge can leave MERGE_HEAD there when a later
        # gate refuses): abort it ONLY when its MERGE_HEAD is already an
        # ancestor of evo/<name> — the experiment's work already landed /
        # was superseded, so nothing unique is lost. Any other paused
        # merge is refused untouched, for a human to harmonise.
        root = repo_root()
        if _in_progress(root) == "merge":
            mh = (_git(["rev-parse", "--verify", "--quiet", "MERGE_HEAD"], root).get("out") or "").strip()
            branch = EVO_PREFIX + n
            if mh and is_ancestor(mh, branch):
                r = _git(["merge", "--abort"], root)
                if not r["ok"]:
                    return {"ok": False, "name": n, "error": r["err"] or "merge --abort failed"}
                return {"ok": True, "name": n, "aborted": "merge", "head": _head_sha(root)[:12],
                        "stdout": ("aborted the paused integration merge in the shared checkout; "
                                   "MERGE_HEAD %s is an ancestor of %s, so it is back to its "
                                   "pre-merge state" % (mh[:12], branch))}
            return {"ok": False, "name": n, "error": ("paused integration merge on the shared "
                    "checkout refused: MERGE_HEAD %s is not an ancestor of %s — left untouched "
                    "for a human to harmonise" % ((mh[:12] or "?"), branch))}
        if not os.path.isdir(path):
            return {"ok": False, "error": "unknown experiment %r (no worktree)" % n}
        return {"ok": False, "name": n, "error": ("no rebase or merge in progress in the "
                                                  "worktree")}
    r = _git([op, "--abort"], path)
    if not r["ok"]:
        return {"ok": False, "name": n, "error": r["err"] or ("%s --abort failed" % op)}
    return {"ok": True, "name": n, "aborted": op, "head": _head_sha(path)[:12],
            "stdout": "aborted the open %s in the worktree; it is back to its pre-op state" % op}


@_targeted
@_serialised
def restore_trunk(branch=None):
    """Drop the UNCOMMITTED changes of the INTEGRATION checkout — never unique work.

    2026-12-11: `salvage_worktree()` refuses the main checkout (it is not a linked
    worktree) and `guard_git.py` blocks `checkout`/`restore`/`stash` there, so an agent
    that dirtied the trunk had NO sanctioned way to clean it — and `merge()` then failed
    with `would be overwritten by merge`, which the caller was told was a CONFLICT. This
    is the missing recovery path, and it is deliberately conservative:

      * a dirty path is restored ONLY when its content is byte-identical to that
        path in `branch` (default: the current integration branch) — proven with
        `git diff --quiet <branch> -- <path>` for the working copy, or, for a
        staged-only entry, `git diff --cached --quiet <branch> -- <path>` with
        the working copy equal to the index; the restore lands on HEAD (index
        AND working copy), so a path preserved on another branch does not stay
        staged against HEAD (autodebug 20261220-0036);
      * a path with UNIQUE edits differs from the branch, so it is REFUSED and reported
        with the files named — the operator/agent must commit it, never lose it;
      * untracked files are not touched at all (no `status` row without `--untracked`),
        because an untracked file is nobody's leftover to guess about.

    Returns `{ok, branch, restored:[…], refused:[…], dirty:[…]}`; `ok` is True ONLY
    when nothing was refused, so a partial recovery always reads as a problem.
    """
    cur = _current_branch()
    base = str(branch or cur or _cfg().get("merge_branch") or "").strip()
    if not base:
        return {"ok": False, "error": "no integration branch to compare against"}
    if not _branch_exists(base):
        return {"ok": False, "branch": base,
                "error": "unknown branch %r — name the branch the trunk must match" % base}
    st = _git(["status", "--porcelain", "--untracked-files=no"])
    dirty = [ln[3:].strip() for ln in (st["out"] or "").splitlines() if ln.strip()]
    if not dirty:
        return {"ok": True, "branch": base, "restored": [], "refused": [], "dirty": [],
                "stdout": "nothing to restore: the integration checkout is clean"}
    restored, refused = [], []
    for p in dirty:
        # Preserved on the NAMED branch? Either diff answers: the working
        # copy (`diff --quiet`) or the INDEX (`diff --cached --quiet`)
        # byte-identical to `base` means the content survives on that
        # branch, so dropping the local copy loses nothing. 2026-12-21
        # (autodebug 20261220-0036): the old code only looked at the working
        # copy and restored FROM `base` — for a staged entry restored from
        # another branch, the index kept that branch's blob staged against
        # HEAD, the checkout stayed DIRTY and evolve.merge deadlocked.
        # Restoring from HEAD resets index AND working copy, so the
        # checkout is really clean afterwards; preservation was already
        # proven against `base` before anything is dropped.
        same = _git(["diff", "--quiet", base, "--", p])["ok"]
        if not same:
            # Staged-only shape: the INDEX blob equals `base` AND the working
            # copy equals the index (nothing unstaged on top). Both halves are
            # required — index==base alone is true of every unstaged file,
            # whose unique WORKING edits must still be refused.
            same = (_git(["diff", "--cached", "--quiet", base, "--", p])["ok"]
                    and _git(["diff", "--quiet", "--", p])["ok"])
        if not same:
            # 2027-01-02 (autodebug 20270102-0455): a generated doc whose ONLY
            # delta is the arch-stamp is the SAME content — the merge gate
            # already classifies it that way with `_stamp_normalised`, so
            # restore_trunk must not call it UNIQUE edits and deadlock the
            # round. A real content change is still refused below.
            same = _arch_stamp_only_worktree(p, base, index_ref="HEAD")
        if not same:
            refused.append(p)
            continue
        r = _git(["checkout", "HEAD", "--", p])
        (restored if r["ok"] else refused).append(p)
    out = {"ok": not refused, "branch": base, "restored": restored,
           "refused": refused, "dirty": dirty}
    if refused:
        out["error"] = ("%d file(s) carry UNIQUE edits and were NOT touched: %s — commit "
                        "them inside a worktree (or salvage them) instead of restoring"
                        % (len(refused), ", ".join(refused[:5])))
    else:
        out["stdout"] = ("restored %d file(s) of the integration checkout from %r: %s"
                         % (len(restored), base, ", ".join(restored[:5])))
    return out


@_targeted
@_serialised
def rollback(name):
    """Undo the LAST merge of an experiment by REVERTING it — no history rewrite.

    The counterpart of `merge`, and the operator's "restore the old configuration"
    made deterministic: it finds the newest `merge(evo): integrate <name> …` commit
    on the INTEGRATION branch and runs `git revert -m 1 --no-edit <sha>`, so the
    previous configuration returns as a NEW commit (the merge stays in history, so
    the record is intact). Requires the switch ON, the integration branch checked
    out, and a clean tree; `master` is refused. A conflict is aborted and reported.
    """
    if not enabled():
        return _refused("rollback")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    cur = _current_branch()
    merge_branch = str(_cfg().get("merge_branch"))
    if self_target() and cur in PROTECTED_BRANCHES:
        return {"ok": False, "error": ("%r is operator-only — a rollback there is the "
                                       "operator's act" % cur), "branch": cur}
    if cur != merge_branch:
        return {"ok": False, "error": ("rollback acts on %r; the checkout is on %r"
                                       % (merge_branch, cur or "(detached)")), "branch": cur}
    if not _is_clean():
        return {"ok": False, "error": "the working tree is dirty — commit or stash before a rollback"}
    r = _git(["log", "--merges", "-n", "40", "--format=%H\x1f%s"])
    sha = ""
    for line in (r["out"] or "").splitlines():
        bits = line.split("\x1f")
        if len(bits) >= 2 and ("integrate %s into" % n) in bits[1]:
            sha = bits[0]
            break
    if not sha:
        return {"ok": False, "error": "no merge of %r found on %s" % (n, merge_branch)}
    rv = _git(["revert", "-m", "1", "--no-edit", sha])
    if not rv["ok"]:
        conflict = "conflict" in ((rv.get("out") or "") + (rv.get("err") or "")).lower()
        _git(["revert", "--abort"])
        return {"ok": False, "error": ("rollback conflict reverting %r — aborted, tree "
                                       "unchanged" % n) if conflict else (rv.get("err") or "git revert failed"),
                "reverted": sha[:12]}
    new_sha = _head_sha()
    return {"ok": True, "name": n, "reverted": sha[:12], "commit": new_sha[:12],
            "stdout": "rolled back %r (reverted %s as %s; history preserved)"
                      % (n, sha[:12], new_sha[:12])}


def _refused(action):
    t = _active() or {}
    # 2026-12-18 (operator): the refusal ALWAYS spoke of the self switch, so a GENERIC
    # target that resolved NO repository — the default workspace is not a git checkout —
    # was blamed on a switch the operator had already turned ON; the agent then chased the
    # wrong control. A generic target carrying its own `resolve_target` error names that
    # REAL cause; only a SELF target (or a generic one with no error of its own) speaks of
    # the operator switch. Same truth as `status`: `resolve_target` is the ONE decider.
    if not t.get("self", True) and t.get("error"):
        return {"ok": False, "error": str(t.get("error")), "enabled": False}
    return {
        "ok": False,
        "error": ("SELF_EVOLUTION_OFF: %s needs the operator's self-evolution switch "
                  "(`%s`) in Settings > Tools & approvals. The agent cannot enable it." % (action, _FLAG)),
        "enabled": False,
        "switch": _FLAG,
    }


# ----------------------------------------------- boot-failure record (RSI.md §5)

def state_dir():
    """The watchdog's state directory — its ONE env seam (`LONGRUN_WD_STATE`)."""
    return os.environ.get("LONGRUN_WD_STATE") or os.path.join(
        os.path.expanduser("~"), ".longrun", "data", "evo")


def boot_failure():
    """The last failed self-evolution boot, as the watchdog recorded it.

    RSI.md §5: a broken evolution that cannot boot is rolled back, but the FAILED
    commit is preserved as `evo/watchdog-failed-<ts>` — and the restored harness
    must be told WHICH error that commit produced. The watchdog writes ONE record
    (`<state>/failed.json`, see `src/longrun/watchdog.py`); this is its only
    reader, so the cause has a single truth.
    """
    import json
    try:
        with open(os.path.join(state_dir(), "failed.json"), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("tag") else None


def ack_boot_failure():
    """Clear the boot-failure record once the agent has taken the repair."""
    p = os.path.join(state_dir(), "failed.json")
    try:
        os.remove(p)
        return {"ok": True, "cleared": p}
    except OSError:
        return {"ok": True, "cleared": None}


def boot_failure_block(limit=1600):
    """The per-turn block that hands the failure to the agent (empty when none).

    It rides the CURRENT user turn (never the system prompt) for the same
    prefix-cache reason as the other volatile blocks, and it names the preserved
    tag so the agent can `git show` the exact broken commit. It also names EVERY
    reference that actually works for the agent: the record dir is outside its read
    fence by design (hard-deny), so the record is read through `evolve` action
    `failure`, the diff through the tag, and the deep logs are the operator's.
    """
    d = boot_failure()
    if not d:
        return ""
    err = str(d.get("error") or "").strip()
    if len(err) > limit:
        err = "…" + err[-limit:]
    short = lambda v: str(v or "")[:12]  # noqa: E731 — one trivial formatter
    state = state_dir()
    unit = str(d.get("unit") or "longrun")
    when = str(d.get("ts") or "")
    tag = d.get("tag")
    wt = str(d.get("worktree") or "")
    br = str(d.get("branch") or "")
    wt_line = (("The broken worktree is `%s` (branch `%s`) — fix it THERE, in\n"
                "that worktree, not in a new branch.\n" % (wt, br)) if wt else "")
    return (
        "## A self-evolution FAILED to boot — fix it\n"
        "The previous evolution commit `%s` did not start (unit `%s`%s). The\n"
        "watchdog rolled the checkout back to `%s` and PRESERVED the failed commit\n"
        "as tag `%s` (nothing was deleted). The unit's own boot error:\n```\n%s\n```\n"
        "References that work for you:\n"
        "- `evolve` action `failure` — this record in full. The state directory\n"
        "  (`%s`) is OUTSIDE your read fence on purpose: use the tool, never a path.\n"
        "- `git show %s` — the exact broken diff; `git show %s:<file>` — that file as\n"
        "  the failed commit left it.\n"
        "- Deeper logs are the OPERATOR's: `%s` and\n"
        "  `journalctl --user -u %s -n 200`.\n"
        "%s"
        "Inspect the failed commit (`git show %s`), fix the ROOT CAUSE there\n"
        "(`%s`), restart to prove it boots, then clear this record with\n"
        "`evolve` action `ack-failure`."
        % (short(d.get("head")), unit, (" on " + when) if when else "",
           short(d.get("last_good")), tag,
           err or "(the unit produced no output)", state, tag, tag,
           os.path.join(state, "watchdog.log"), unit, wt_line, tag, wt or br
           or "the evolution branch")
    ) + _operator_note()


def _operator_note():
    """The escalation line when automatic self-repair is exhausted ('' otherwise).

    RSI.md §5: the HARNESS repairs itself, bounded; at the cap the operator must
    know that no further automatic attempt will happen — otherwise the record looks
    like a pending job forever.
    """
    try:
        from longrun.core import self_repair as _sr
        note = _sr.operator_note()
    except Exception:  # noqa: BLE001 — the report must never break on the note
        return ""
    return ("\n\n" + note) if note else ""


# ------------------------------------------------------------- prompt section

def prompt_section_text(sess=None, ws=None):
    """The `self-evolve` prompt block: the ONE `evolve` tool + the operator switch.

    The GENERIC half is stated ALWAYS — `evolve` improves the ACTIVE WORKSPACE (any
    codebase) in an isolated worktree, harmonising conflicts. The PERSONAL half is the
    harness rewriting ITSELF (`evolve{self:true}`), gated by the operator switch, which
    the agent must be able to READ: therefore MODE: ON/OFF is explicit here.
    """
    flag = _enabled_self()
    head = ("## Evolution — isolated git worktrees (`evolve`)\n"
            "Change code in an isolated worktree, prove it, harmonise conflicts, then "
            "merge — never edit a shared checkout in place. The FULL procedure is the "
            "`gitevolve` skill below: ONE source, follow it.\n")
    generic = [
        "- ONE tool, `evolve`: `status` -> `create{name}` -> edit+test INSIDE worktree -> `commit{name, summary, changes, why}` -> `review` BEFORE merge -> `merge` (or `abandon`). Target = workspace repo (or `repo:<path>`); `self:true` = harness. SELF source change with NO test change is refused. **Integrate ONE branch at a time** with `evolve{action:'merge'}` — it lands `git merge --no-ff`; **REBASE is the EXCEPTION** (private branch only, tags `merged/<name>`).",
        "- CONFLICTS ARE HARMONISED in the worktree (`rebase{name, resolve:true}` leaves it OPEN) — reconcile both intents via the common ancestor, then `continue{name}` or `abort{name}`; the full flow is the `gitevolve` skill below.",
        "- COMMITTED work only: `merge` takes nothing else, and a turn owning a worktree must not END DIRTY (commit, or `git.note_add` the remainder). WEBUI: keep the active page; visual proof via Chrome DevTools MCP or `not verified`.",
    ]
    if flag:
        personal = [
            "- **MODE: ON (self-evolution).** `evolve{self:true}` may rewrite the harness "
            "ITSELF (`src/longrun/**`, `webui/**`) — ONLY in an isolated worktree, "
            "never in place. The switch being ON IS the operator's authorization: when a "
            "needed change lives there, START the `evolve` loop YOURSELF — never ask to "
            "be unblocked, never report it as blocked. (`src/Matrix/` stays additive.)",
            "- `self:true` merges onto `%s` (`push:true` only to the operator's "
            "OWN fork — NEVER shared upstream); `master` is OPERATOR-ONLY. After a merge "
            "the code is OLD until `harness{action:'restart'}`. SELF worktrees "
            "root = `%s`."
            % (str(_cfg_self().get("merge_branch")), str(_cfg_self().get("worktrees_root"))),
        ]
    else:
        personal = [
            "- **MODE: OFF (self-evolution).** `evolve{self:true}` is LOCKED — only "
            "`src/Matrix/` and the Matrix runtime dir. The operator "
            "alone owns the switch (`%s`, Settings > Tools & approvals); do not enable it, "
            "ask them if a change needs `src/longrun/**` or `webui/**`." % _FLAG,
        ]
    lines = [head] + generic + personal
    try:
        exps = list_experiments()
        if exps:
            # Capped and name-only: this line is volatile (it grows with every open
            # worktree) and must never bloat the composed prompt (3d4a2551f1fe G1).
            more = "" if len(exps) <= 5 else " (+%d more)" % (len(exps) - 5)
            lines.append("- Open experiments: "
                         + ", ".join(e["name"] for e in exps[:5]) + more)
    except Exception:  # noqa: BLE001 — the prompt must never break on a read
        pass
    return "\n".join(lines)
