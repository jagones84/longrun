"""The workspace git reader/writer behind the WebUI Source Control panel.

One module owns every `git` subprocess the panel uses, so the WebUI never talks to
git itself and no second reader grows beside `changelog_payload`. It is the
operator-facing twin of the agent's `git` tool (`tools/tools.py:_git`): same argv
discipline (a list, never a shell string), a tighter timeout, and a returned dict
for every call — a missing repository is DATA, never an exception.

The panel asks four read questions (status, one file's diff, the history window,
the branch list) and makes the writes the operator drives from it: stage/unstage,
discard, commit, amend, switch/create a branch, and the three network verbs
fetch, pull and push. History rewriting beyond `commit --amend` is deliberately
absent: the panel stages, commits and publishes, it never rebases.

Paths coming from the browser are untrusted: `_safe_paths` is the one gate every
write passes (relative, inside the repository, never inside `.git`).
"""
import contextlib
import json
import os
import re
import shutil
import subprocess
from longrun.core.git_analysis import (SEVERITIES, findings_from_json, messages_block, ask_reviewer, orient_from_json, compare_prompt)
# 2026-12-08: `_alive_for` joins this to the session file, and it ran with the name
# UNDEFINED (the only imports were local to two OTHER functions, so the liveness probe
# raised NameError whenever it could not reach the runtime). ONE import at the top.
from longrun.util.paths import SESSIONS_DIR

#: One git call. `status` on a very large repo is the slowest thing the panel
#: asks for; past this the answer is "timed out", never a hung HTTP request.
_HARD_TIMEOUT = 8
#: The network verbs (`fetch`/`pull`/`push`) legitimately take longer than a local
#: read: a push to a slow remote must not read as "timed out" after 8 seconds.
_NET_TIMEOUT = 60
#: git's refusal to check out a branch a LINKED worktree already holds. Both
#: spellings are matched: git >= 2.40 says "is already used by worktree at '<path>'",
#: older releases say "is already checked out at '<path>'". The captured path is the
#: worktree the panel should SELECT instead of failing.
_WT_HELD = re.compile(r"already (?:used by worktree|checked out) at '([^']+)'")
#: The graph window. Bounded on purpose: the panel draws this many commits and
#: says so, instead of claiming to render the whole DAG.
MAX_LOG = 60
#: A worktree comparison lists at most this many files; past it the answer says
#: `truncated` instead of shipping an unbounded payload to the panel.
MAX_COMPARE_FILES = 500
#: A diff larger than this is answered with `truncated` and no rows.
_MAX_TEXT = 2 * 1024 * 1024
#: A worktree owner counts as ALIVE until its session file has been quiet this long
#: (seconds). Past it, with no in-flight turn, the owner is ADOPTABLE — an agent may
#: commit its delta and integrate. 15 min sits above a normal model round-trip and
#: below "the agent is clearly gone".
_WT_ALIVE_TTL = 900
#: Context lines kept around a hunk when an unchanged run is collapsed. A run
#: longer than `2*_HUNK_CONTEXT+1` folds into one `{t:"skip",n:k}` row, so the
#: panel shows the CHANGES with a little breathing room — never the whole file.
_HUNK_CONTEXT = 3

#: porcelain XY → the one glyph the panel shows. `?` is an untracked file, `U`
#: an unresolved merge; both read as U/! instead of being hidden in the raw code.
_CODES = {"M": "M", "A": "A", "D": "D", "R": "R", "C": "C", "T": "T",
          "U": "!", "?": "U", "!": "I"}


def _int(value, default=0):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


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


def _run(repo, argv, stdin=None, timeout=_HARD_TIMEOUT):
    """Run one git command in `repo`. Returns `{ok, exit, out, err}` — never raises."""
    if not shutil.which("git"):
        return {"ok": False, "exit": 127, "out": "", "err": "git is not installed"}
    try:
        p = subprocess.run(["git", "-C", repo] + list(argv), input=stdin,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=_git_env())
    except subprocess.TimeoutExpired:
        return {"ok": False, "exit": 124, "out": "",
                "err": "git timed out after %ds" % timeout}
    except Exception as e:  # noqa: BLE001 — a broken git is data, not a crash
        return {"ok": False, "exit": 1, "out": "", "err": "git failed: %s" % e}
    return {"ok": p.returncode == 0, "exit": p.returncode,
            "out": p.stdout or "", "err": (p.stderr or "").strip()}


# ------------------------------------------------------------------ discovery

def toplevel(path):
    """The repository root containing `path`, or None (missing dir, no repo, no git)."""
    if not path or not os.path.isdir(str(path)):
        return None
    r = _run(str(path), ["rev-parse", "--show-toplevel"])
    root = (r["out"] or "").strip() if r["ok"] else ""
    return root if root and os.path.isdir(root) else None


def resolve(workspace, fallback_root=None):
    """Which repository the panel inspects.

    The session's workspace wins when it is inside a git repository; otherwise the
    harness checkout is the fallback (the operator's own `longrun` commits). The
    answer names the winner so an empty change list is never mistaken for
    "no changes in the repo I meant".
    """
    root = toplevel(workspace)
    if root:
        return {"ok": True, "is_repo": True, "root": root, "target": "workspace",
                "workspace": str(workspace or "")}
    fb = toplevel(fallback_root) if fallback_root else None
    if fb:
        return {"ok": True, "is_repo": True, "root": fb, "target": "fallback",
                "workspace": str(workspace or ""), "fallback": str(fallback_root)}
    return {"ok": False, "is_repo": False, "target": "none",
            "root": str(fallback_root or workspace or ""),
            "workspace": str(workspace or ""),
            "error": "not a git repository: %s" % (workspace or fallback_root or "(no folder)")}


# -------------------------------------------------------------------- discovery

#: How deep the workspace scan looks for nested repositories (Trae's
#: `git.repositoryScanMaxDepth` equivalent: `src/Matrix` is depth 2).
_REPO_SCAN_MAX_DEPTH = 3
#: Folders a repository scan never enters (VCS internals, dependency trees, build
#: output, caches, the harness's own working memory). A repo nested in one of these
#: is not a repository the operator is working on.
_REPO_SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv",
                   "venv", ".mypy_cache", ".pytest_cache", "build", "dist",
                   "target", ".next", ".cache", ".idea", ".agent", "data"}
#: The panel lists at most this many repositories (a bounded answer, always).
_REPO_LIMIT = 12


def outline(repo):
    """One cheap `git status`: branch, upstream, ahead/behind and the change count.

    The Repositories list needs a number per repository; a full `status()` (two
    `--numstat` runs) per row would be a scan. This is ONE subprocess, no counts
    per file.
    """
    r = _run(repo, ["status", "--porcelain=v1", "-z", "--untracked-files=normal", "--branch"])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git status failed"}
    branch, upstream, ahead, behind, detached = "", "", 0, 0, False
    staged = unstaged = untracked = conflicted = 0
    parts = (r["out"] or "").split("\0")
    for entry in parts:
        if not entry:
            continue
        if entry.startswith("## "):
            branch, upstream, ahead, behind, detached = _parse_branch(entry[3:])
            continue
        xy = entry[:2]
        if xy == "??":
            untracked += 1
        elif xy == "!!":
            continue
        elif "U" in xy or xy in ("AA", "DD"):
            conflicted += 1
        else:
            if xy[0] != " ":
                staged += 1
            if xy[1] != " ":
                unstaged += 1
    return {"ok": True, "branch": branch, "upstream": upstream, "ahead": ahead,
            "behind": behind, "detached": detached,
            "counts": {"staged": staged, "unstaged": unstaged, "untracked": untracked,
                       "conflicted": conflicted},
            "changes": staged + unstaged + untracked + conflicted}


def worktrees(repo):
    """Every LINKED worktree of `repo` — `git worktree list --porcelain`, main first.

    2026-12-03 (operator, TRAE as the reference): a branch held by a worktree cannot
    be checked out in the main tree (`fatal: '<b>' is already used by worktree at
    '<path>'`), so the panel must OFFER that worktree as a place to look instead of
    reporting git's refusal. The list is the only truthful source of those paths: a
    directory is a worktree because git says so, never because it holds a `.git`.
    """
    r = _run(repo, ["worktree", "list", "--porcelain"])
    if not r["ok"]:
        return []
    out, cur = [], {}
    for line in (r["out"] or "").splitlines():
        line = line.rstrip()
        if not line:
            if cur.get("path"):
                out.append(cur)
            cur = {}
            continue
        key, _sep, val = line.partition(" ")
        if key == "worktree":
            cur["path"] = val
        elif key == "HEAD":
            cur["head"] = val
        elif key == "branch":
            cur["branch"] = re.sub(r"^refs/heads/", "", val)
        elif key in ("detached", "bare", "locked", "prunable"):
            cur[key] = True
    if cur.get("path"):
        out.append(cur)
    main = os.path.realpath(repo)
    for w in out:
        w["main"] = bool(os.path.realpath(w.get("path") or "") == main)
    return out


def worktree_paths(repo):
    """The realpaths of every linked worktree of `repo` — the fence's allow-set.

    Deliberately LIGHT: this runs on every fenced git request, so it must stay a
    single `git worktree list`. The heavy per-worktree probe is `worktrees_report`.
    """
    return {os.path.realpath(w["path"]) for w in worktrees(repo) if w.get("path")}


#: The OWNER REGISTRY: `realpath -> session id`, written when a worktree is created.
#: It lives in DATA_DIR and never inside the worktree: a file in the tree would show
#: up as `dirty` and turn a fresh experiment into a false orphan. The creating SESSION
#: is the one fact a PATH cannot carry — `~/.config/superpowers/worktrees/<project>/
#: <branch>` names the project, never who opened it — so without this record an
#: `agent` worktree could only answer "someone outside the session ledger" and its
#: `alive`/`orphan` stayed `null`, undecidable (operator, 2026-12-07).
OWNERS_FILE = "worktree_owners.json"
#: The row value for a tree the harness API CREATED but could not attribute to a
#: session: the creator existed, its id was not reachable at creation time. Written
#: as a real row instead of nothing, because `""`/`None` are what `_owners_read`
#: DISCARDS — a silent skip left the tree reading `unregistered worktree`, the false
#: alarm that invited any passing agent to salvage work a live owner was writing
#: (autodebug 20270101-0534). Never a session id, so it claims no live turn.
CREATOR_UNRESOLVED = "(creator)"


def _owners_file():
    """The registry path inside the CURRENT data dir (resolved per call: tests swap it)."""
    from longrun.util.paths import DATA_DIR
    return os.path.join(DATA_DIR, OWNERS_FILE)


@contextlib.contextmanager
def _owners_lock():
    """Serialize the read-modify-write across processes; a no-op where flock is absent.

    Two sessions creating a worktree at the same moment must not lose one another's
    row, and a filesystem without `fcntl` (or an unwritable lock file) must degrade to
    an unlocked write instead of failing the creation.
    """
    fh = None
    try:
        p = _owners_file() + ".lock"
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        fh = open(p, "a+")
    except OSError:
        fh = None
    try:
        if fh is not None:
            try:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            except Exception:  # noqa: BLE001 — no flock is still a correct write
                pass
        yield
    finally:
        if fh is not None:
            try:
                fh.close()      # closing the handle releases the lock
            except OSError:
                pass


def _owners_read():
    """The registry as `{realpath: session}`, tolerating a MISSING or CORRUPT file.

    A truncated or hand-edited file must never break the ownership table: the answer
    falls back to the path regex, which is worse but never wrong about `main`/`agent`.
    """
    try:
        with open(_owners_file(), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        sid = str(v or "").strip()
        if isinstance(k, str) and k and sid:
            out[os.path.realpath(k)] = sid
    return out


def _owners_write(data):
    """Atomic replace (tmp + rename): a reader never sees a half-written registry."""
    p = _owners_file()
    tmp = "%s.%d.tmp" % (p, os.getpid())
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, p)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def owners_load():
    """The `realpath -> session` registry, read ONCE per ownership report."""
    return _owners_read()


#: The RECOVERY cache. A worktree created OUTSIDE the harness ledger has no registry
#: row, but its owner is still in the DURABLE turn records, and reading them is ~0.5s
#: — so the answer is cached per process for a short TTL (the Source panel refreshes
#: often; the worktree set does not change between two refreshes).
_RECOVER_TTL = 60.0
_RECOVER_CACHE = {"ts": 0.0, "fp": None, "map": {}}


def _mentions(blob, real):
    """Does `blob` name the worktree at `real`? Component-exact, never a prefix.

    `evo-wip-card-mobile` is a PREFIX of `evo-wip-card-mobile-2`, so a plain
    substring test attributed the second tree's sessions to the first. The path must
    end at a component boundary (`/`, a quote, a space, a newline, end of text) — and
    a bare `<path>-2` must NOT match. The path is quoted in JSON and bare in tool
    output, so the boundary is "any char that cannot continue a path component".
    """
    return re.search(re.escape(real) + r"(?![-A-Za-z0-9_])", blob) is not None


def _events_index(paths):
    """`realpath -> [(ts, session)]` for worktrees a session's TOOL CALL acted on.

    The harness publishes every tool call WITH the `session` that made it, so a call
    whose ARGS name a worktree proves that session worked there — the record a raw
    `git worktree add` never wrote. The match is on the ARGS, never the whole row: a
    `git worktree list` prints EVERY path in its OUTPUT, and matching that attributed
    every tree to every session that ever listed them.
    """
    out = {}
    try:
        from longrun.core import events as _ev
        db = getattr(_ev, "DB_PATH", "") or ""
    except Exception:  # noqa: BLE001 — no event log means nothing to recover
        return out
    if not db or not os.path.isfile(db):
        return out
    import sqlite3
    # The SQL filter IS the paths under recovery (escaped): a hard-coded
    # `%/worktrees/%` missed every worktree at any other path (`/tmp/x`), and the
    # candidate set is tiny, so one LIKE per path keeps the scan cheap and exact.
    pats = ["%" + p.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            for p in paths]
    where = " or ".join(["data like ? escape '\\'"] * len(pats))
    con = None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
        for ts, data in con.execute(
                "select ts, data from events where kind='tool.call' and (%s) "
                "order by ts asc" % where, pats):
            try:
                d = json.loads(str(data or ""))
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(d, dict):
                continue
            sid = str(d.get("session") or "").strip()
            if not sid:
                continue
            args = json.dumps(d.get("args") or {}, ensure_ascii=False)
            for real in paths:
                if _mentions(args, real):
                    out.setdefault(real, []).append((float(ts or 0), sid))
    except Exception:  # noqa: BLE001 — a locked or corrupt DB never breaks the table
        return out
    finally:
        try:
            if con is not None:
                con.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def _edits_index(paths):
    """`realpath -> [(ts, session)]` from the EDIT JOURNAL (`data/edits/<key>.json`).

    One row per file the harness changed, keyed by the session that changed it, with
    the file's own `path` — so a path INSIDE a worktree names its worker. The second
    durable source: the event log is capped, the journal keeps the older history.
    """
    out = {}
    try:
        from longrun.tools import edits as _edits
        d = _edits._dir()
    except Exception:  # noqa: BLE001
        return out
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for name in names:
        if not name.endswith(".json"):
            continue
        sid = name[:-5]
        try:
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                rows = json.load(fh)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            p = str(r.get("path") or "")
            for real in paths:
                if p == real or p.startswith(real + os.sep):
                    out.setdefault(real, []).append((float(r.get("ts") or 0), sid))
    return out


def _recover_owners(paths):
    """Recover WHO owned a worktree the registry never saw — from the DURABLE records.

    2026-12-09 (operator: *"non è vero, external superpowers è un wt isolato ma non
    c'è il nome dell'agente longrun che se n'è occupato … nella codebase deve apparire
    il nome dell'agente"*): a worktree created OUTSIDE the harness (`git worktree add`
    run by hand, or by an editor skill) carried no registry row, so the panel said
    `trae · worktree` while a REAL Longrun session had worked in it. The turn is not
    lost — the harness records it twice (the event log and the edit journal) — so the
    owner is read from DATA, never guessed from a branch name.

    Returns `{realpath: [session, ...]}` ordered by first activity (the creator
    first); every session that ACTED in the tree is kept, so the tooltip can name all
    of them. An unknown tree keeps its honest fallback label.
    """
    reals = [os.path.realpath(p) for p in (paths or []) if str(p or "").strip()]
    if not reals:
        return {}
    import time
    fp = tuple(sorted(set(reals)))
    now = time.time()
    if _RECOVER_CACHE["fp"] == fp and (now - _RECOVER_CACHE["ts"]) < _RECOVER_TTL:
        return _RECOVER_CACHE["map"]
    merged = _events_index(fp)
    for real, rows in _edits_index(fp).items():
        merged.setdefault(real, []).extend(rows)
    out = {}
    for real, rows in merged.items():
        seen, order = set(), []
        for _ts, sid in sorted(rows, key=lambda x: x[0]):
            if sid and sid not in seen:
                seen.add(sid)
                order.append(sid)
        if order:
            out[real] = order
    _RECOVER_CACHE.update({"ts": now, "fp": fp, "map": out})
    return out


def owner_register(path, session, created=False):
    """Record `path -> session` for a worktree just created. Never fatal, never raises.

    `created=True` is the harness API's promise that THIS call created the tree: with no
    session to record it still writes `CREATOR_UNRESOLVED`, so a created tree can never
    read `unregistered worktree` (autodebug 20270101-0534). Without it an empty session
    records NOTHING — that is what keeps a `git worktree add` nobody opened through the
    API flaggable as `unowned-wip`.

    `False` means "not recorded" (an empty path, no session without `created`, or
    DATA_DIR unwritable) — the table then falls back to the path.
    """
    text = str(path or "").strip()
    if not text:
        return False           # an EMPTY path is not the current directory: never register it
    real = os.path.realpath(os.path.expanduser(text))
    sid = str(session or "").strip() or (CREATOR_UNRESOLVED if created else "")
    if not sid:
        return False
    with _owners_lock():
        data = _owners_read()
        data[real] = sid
        # Prune rows whose folder is gone: a registry that only grows keeps claiming
        # owners for worktrees the operator removed by hand.
        data = {k: v for k, v in data.items() if os.path.isdir(k)}
        return _owners_write(data)


def creator_session(fallback=""):
    """WHO is creating a worktree right now — an honest derivation, never a guess.

    autodebug 20270101-0534: a creation call that arrives without a session (a tool
    dispatcher with no `run_id`, a script, a scheduled routine) registered NOTHING and
    the fresh tree then read `unregistered worktree`, inviting any passing agent to
    salvage work a live owner was writing. The creator is already KNOWN to the harness
    in four places; this reads them in the order of certainty and stops at the first
    answer:
      1. the explicit session the caller carried;
      2. the turn RUNNING on this thread (`events.turn_event_session`) — the calling
         turn's own id, exact by construction;
      3. the ONE turn in flight in THIS process (`inflight_templates`/snapshot, own pid
         only): a single live turn IS the caller;
      4. the CLI's current-session pointer (`<data>/cli_session.json`), the same record
         `forge.py` commands read.
    An AMBIGUOUS in-flight set (two turns of this process) is NOT guessed from: it falls
    through to the CLI pointer, else "" — and the caller then records CREATOR_UNRESOLVED,
    which is a real row and never a fabricated session id.
    """
    sid = str(fallback or "").strip()
    if sid:
        return sid
    try:
        from longrun.core import events as _ev
        sid = str(_ev.turn_event_session() or "").strip()
        if sid:
            return sid
    except Exception:  # noqa: BLE001 — an unreadable turn context is not a crash
        pass
    try:
        from longrun.core import inflight as _if
        me = os.getpid()
        live = [str(s) for s, rec in (_if.snapshot() or {}).items()
                if str((rec or {}).get("pid") or "") == str(me)
                and not str(s).startswith("run:")]
        if len(live) == 1:
            return live[0]
    except Exception:  # noqa: BLE001 — a liveness read must never break a creation
        pass
    try:
        from longrun.util import paths as _p
        with open(os.path.join(_p.DATA_DIR, "cli_session.json"), encoding="utf-8") as f:
            rec = json.load(f) or {}
        # A STALE pointer is not a creator: an old CLI session would otherwise claim
        # every later worktree. `forge.py` stamps `ts` on every write; a pointer
        # older than a day (or with no stamp at all) falls through to "".
        import time as _t
        age = _t.time() - float(rec.get("ts") or 0)
        sid = str(rec.get("session") or "").strip() if 0 <= age <= 86400 else ""
    except (OSError, ValueError, TypeError):
        sid = ""
    return sid


def owner_forget(path):
    """Drop `path` from the registry (a worktree that no longer exists)."""
    text = str(path or "").strip()
    if not text:
        return False           # an EMPTY path is not the current directory
    real = os.path.realpath(os.path.expanduser(text))
    with _owners_lock():
        data = _owners_read()
        if real not in data:
            return False
        data.pop(real, None)
        return _owners_write(data)


def _owner_of(path, owners=None, recovered=None):
    """Who owns a worktree: the REGISTRY, then the DURABLE RECORDS, then its PATH.

    Harness experiments live in `.longrun/data/evo-worktrees/<session-id>/<branch>`,
    agent ones in `~/.config/superpowers/worktrees/<project>/<branch>`; anything else
    is an EXTERNAL linked tree — only the PRIMARY checkout is `main` (the caller
    corrects that with the row's own `main` flag: a `/tmp` worktree is not the
    operator's checkout, and reading it as `main` left it with no owner at all).

    The registry (`owners_load`) is the ONE source that names the session of an
    `agent` worktree: its path carries the project, not the opener. A tree the registry
    never saw is then recovered from the DURABLE turn records (`recovered`, see
    `_recover_owners`) — the session that actually WORKED in it — and only if THAT is
    empty does the regex / the superpowers root answer. `source` says WHERE the answer
    came from (`registry` / `recovered` / `path` / `none`), so an agent can tell a
    recorded owner from a recovered one from a path guess.
    """
    real = os.path.realpath(str(path or ""))
    sid = str((owners or {}).get(real) or "").strip()
    if sid == CREATOR_UNRESOLVED:
        # Created THROUGH the harness API, its creator unreachable: a different fact
        # from "nobody ever recorded this tree", and the one that must NOT read as
        # `unregistered worktree` (autodebug 20270101-0534).
        return {"kind": "created", "session": "", "source": "registry"}
    if sid:
        return {"kind": "session", "session": sid, "source": "registry"}
    rec = [s for s in ((recovered or {}).get(real) or []) if s]
    if rec:
        # A tree the ledger never saw, but the durable turn records DID: the session
        # that acted in it is its owner; the others ride along for the tooltip (the
        # operator asked for EVERY agent that worked there).
        return {"kind": "session", "session": rec[0], "source": "recovered",
                "also": rec[1:]}
    m = re.search(r"evo-worktrees/([0-9a-fA-F]+)/", str(path or ""))
    if m:
        return {"kind": "session", "session": m.group(1), "source": "path"}
    if "/superpowers/worktrees/" in str(path or ""):
        return {"kind": "agent", "session": "", "source": "path"}
    return {"kind": "main", "session": "", "source": "none"}


def _owner_label(kind, session, agent_id, alive, branch, path):
    """The ONE short owner chip both the panel and the agent tools display.

    2026-12-08 (operator: *"agent unknown … totally broken everything in that chart —
    can you do professionally"*): the card said `agent · unknown` for any tree the
    registry never saw, and a `/tmp` worktree (mis-read as `main`) carried NO chip at
    all. `unknown` is not a label: every row now states WHO (A<n> · session, the
    operator, a superpowers IDE worktree, or a detached scratch tree) and, for a
    session, whether its turn is in flight. Built here, once, so the graph and
    `git.worktrees` cannot disagree.

    2026-12-09 (operator: *"what does it mean that shitty `main`, `external ·
    superpowers`? who are they? … the agent name shall be clear … is it trae (you)?"*):
    the two bare chips NAMED NOTHING. `main` collided with a BRANCH name (the row's
    branch chip already shows `Experimental-Refactor`), and `external` read as a third
    party when it is the agent's OWN isolation root (a tree with no `evo/base-*` tag,
    i.e. a raw `git worktree add` the harness ledger never saw). Every chip now answers
    WHO in plain words: `main checkout` (the primary worktree = the operator's own tree,
    never an agent), `trae · worktree` (an `agent` tree under the superpowers root — the
    Trae agent's isolation area), `unregistered worktree` (any other linked tree with no
    recorded session).
    """
    if kind == "created":
        # A created tree is nobody's unknown: the harness opened it, the session id was
        # not reachable at that instant. Never the "unregistered" alarm, never a guess.
        return "created by the harness · creator not recorded"
    if kind == "session":
        who = (str(agent_id or "") + " · " if agent_id else "") + str(session or "")[:8]
        if alive is True:
            return who + " · working"
        if alive is False:
            return who + " · idle"
        return who or "session"
    if kind == "main":
        return "main checkout"
    if not str(branch or "").strip():
        return "scratch (detached)"
    if "/superpowers/worktrees/" in str(path or ""):
        return "trae · worktree"
    return "unregistered worktree"


def _owner_others(also, sid2aid):
    """`A91 · 9afc469e · A1 · architec` for the OTHER workers — the tooltip's list.

    2026-12-09 (operator: *"se più hanno lavorato, tracciali tutti"*): when more than
    one session worked in a recovered tree, the chip names the creator and this string
    names the rest, built with the SAME agent-id map the chip uses.
    """
    out = []
    for sid in (also or []):
        aid = str((sid2aid or {}).get(str(sid)) or "")
        out.append((aid + " · " if aid else "") + str(sid)[:8])
    return " · ".join(out)


# --------------------------------------------------------------------- lifecycle

def _branch_added_commits(repo, target, branch, cap=80, merged_sha=""):
    """The commits `branch` CONTRIBUTED, oldest first, each with its `actor`.

    Three cases, in order: an unmerged branch is `target..branch`; an already-MERGED
    branch contributes nothing to `target..branch` (it is an ancestor), so its commits
    come from the merge itself (`<merge>^1..<merge>^2` — exactly what the merge
    brought in); with neither, there is nothing to report.
    """
    rng = ""
    if target:
        probe = _run(repo, ["rev-list", "--count", "%s..%s" % (target, branch)])
        if probe["ok"] and (probe["out"] or "").strip() not in ("", "0"):
            rng = "%s..%s" % (target, branch)
    if not rng and merged_sha:
        rng = "%s^1..%s^2" % (merged_sha, merged_sha)
    out = []
    if not rng:
        return out
    sid2aid = _session_agent_ids()
    r = _run(repo, ["log", "--reverse", "-n", str(int(cap)),
                    "--format=%H%x1f%ct%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%s%x1f%b%x1e", rng])
    if not r["ok"]:
        return out
    for rec in (r["out"] or "").split("\x1e"):
        bits = rec.strip("\n").split("\x1f")
        if len(bits) < 7:
            continue
        sha, ts, an, ae, cn, ce, subj = bits[:7]
        body = bits[7] if len(bits) > 7 else ""
        out.append({"sha": sha[:9], "ts": float(ts or 0), "subject": subj,
                    "actor": _actor_of(an, ae, cn, ce, body, sid2aid=sid2aid)})
    return out


def _target_branch(ws):
    """The branch of the PRIMARY checkout (`ws[0]`) — the merge target of a report."""
    for w in (ws or []):
        if w.get("main") and w.get("branch"):
            return str(w["branch"])
    return ""


def _merges_of(repo, target, cap=400):
    """The merges on `target`, newest first, each with its `actor` — ONE scan per report.

    `merge(evo): integrate <name> into …` (ours) and git's own `Merge branch '<name>'`
    both name the branch in the MESSAGE, so a whole report pays this scan once and
    matches every branch against it instead of walking the ancestry graph per branch.
    """
    out = []
    if not target:
        return out
    sid2aid = _session_agent_ids()
    r = _run(repo, ["log", target, "-n", str(int(cap)), "--merges",
                    "--format=%H%x1f%ct%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%s%x1f%b%x1e"])
    if not r["ok"]:
        return out
    for rec in (r["out"] or "").split("\x1e"):
        bits = rec.strip("\n").split("\x1f")
        if len(bits) < 7:
            continue
        sha, ts, an, ae, cn, ce, subj = bits[:7]
        body = bits[7] if len(bits) > 7 else ""
        out.append({"sha": sha[:9], "ts": float(ts or 0), "subject": subj,
                    "actor": _actor_of(an, ae, cn, ce, body, sid2aid=sid2aid)})
    return out


def _merge_in(merges, name):
    """The merge that integrated a branch called `name`, or None.

    Component-exact, never a prefix (`_mentions`' rule): `wip-card-mobile` must NOT
    claim the merge of `wip-card-mobile-2`, which a plain substring test did — the
    graph then marked the wrong branch "merged" with another branch's merge commit.
    """
    if not name:
        return None
    pat = re.compile(r"(?<![-A-Za-z0-9_/])" + re.escape(name) + r"(?![-A-Za-z0-9_])")
    for m in (merges or []):
        if pat.search(m.get("subject") or ""):
            return m
    return None


def _committed_by(commits):
    """`[{label, kind, count, last_ts}]` — the distinct workers of a commit list."""
    agg = {}
    for c in commits:
        a = c.get("actor") or {}
        key = (str(a.get("label") or ""), str(a.get("kind") or "unknown"))
        row = agg.setdefault(key, {"label": key[0], "kind": key[1], "count": 0,
                                   "last_ts": 0.0})
        row["count"] += 1
        row["last_ts"] = max(row["last_ts"], float(c.get("ts") or 0))
    return sorted(agg.values(), key=lambda r: -r["count"])


def branch_lifecycle(repo, branch, target=None, recovered=None, merges=None):
    """The LIFE of one branch — WHO created it, worked in it, committed, merged.

    2026-12-09 (operator: *"è una trackhistory … un ciclo di vita da gestire che vive
    insieme agli agenti … chi fa un worktree, chi lo ha creato e committato, quali
    agenti ci hanno lavorato"*): one answer, built from the durable records only —
    the branch's OWN commits (each with its `actor`: trailer / git identity, also for a
    branch that is ALREADY merged, read from the merge), the merge that integrated it,
    and the recovered sessions that actually worked in its worktree. Nothing is
    guessed; a layer with no record contributes nothing rather than a name.

    `recovered` is the map `worktree_wip`/`worktrees_report` already computed, so a
    report pays the durable scan ONCE instead of once per branch. `events` is the
    timeline the panel renders, oldest first.

    The primary checkout is never given a `worked`/`created` history: it is the
    operator's trunk, not a branch an agent opened.
    """
    b = str(branch or "").strip()
    if not b:
        return {"ok": False, "error": "no branch"}
    tg = str(target or "").strip()
    ws = worktrees(repo)
    if not tg:
        for w in ws:
            if w.get("main") and w.get("branch"):
                tg = w["branch"]
                break
    sid2aid = _session_agent_ids()
    name = b.split("/", 1)[-1] if "/" in b else b
    merged = _merge_in(merges if isinstance(merges, list) else _merges_of(repo, tg), name)
    own_path, own_main = "", False
    for w in ws:
        if str(w.get("branch") or "") == b and w.get("path"):
            own_path, own_main = w["path"], bool(w.get("main"))
            break
    commits = ([] if (own_main or b == tg)
               else _branch_added_commits(repo, tg, b,
                                          merged_sha=(merged or {}).get("sha", "")))
    worked = []
    if own_path and not own_main:
        rec = recovered if isinstance(recovered, dict) else _recover_owners([own_path])
        for sid in (rec or {}).get(os.path.realpath(own_path), []):
            # A real timestamp when we have one (the session file's mtime is its last
            # activity), else 0 — a worked event carries WHO, and a fake order is worse
            # than an honest zero.
            sf = os.path.join(SESSIONS_DIR, str(sid) + ".json")
            ts = os.path.getmtime(sf) if os.path.exists(sf) else 0.0
            worked.append({"session": sid, "ts": ts,
                           "label": _owner_others([sid], sid2aid) or str(sid)[:8]})
    created = None
    if commits:
        c0 = commits[0]
        created = {"ts": c0["ts"], "sha": c0["sha"], "subject": c0["subject"],
                   "actor": c0["actor"]}
    committed = _committed_by(commits)
    events = []
    if created:
        events.append({"ts": created["ts"], "kind": "created",
                       "label": (created["actor"] or {}).get("label", ""),
                       "who_kind": (created["actor"] or {}).get("kind", "unknown"),
                       "detail": created["subject"]})
    for m in committed:
        events.append({"ts": m["last_ts"], "kind": "committed", "label": m["label"],
                       "who_kind": m["kind"], "detail": "%d commit(s)" % m["count"]})
    for wk in worked:
        events.append({"ts": wk.get("ts") or 0.0, "kind": "worked", "label": wk["label"],
                       "who_kind": "agent", "detail": "session " + wk["session"]})
    if merged:
        events.append({"ts": merged["ts"], "kind": "merged",
                       "label": (merged["actor"] or {}).get("label", ""),
                       "who_kind": (merged["actor"] or {}).get("kind", "unknown"),
                       "detail": merged["subject"]})
    events.sort(key=lambda e: float(e.get("ts") or 0))
    return {"ok": True, "branch": b, "target": tg, "commits": len(commits),
            "created": created, "worked": worked, "committed": committed,
            "merged": merged, "events": events}


def _alive_for(sid, alive_sids, now, saw_runtime):
    """Liveness of ONE session-owner: the runtime first, the file only without it.

    2026-12-08 (operator: "perche dice che stai lavorando tu ma non sei in run?"):
    `alive_sids` is what `events.active_sessions()` (the in-flight turns) says, and it
    is AUTHORITATIVE even when it is EMPTY — nobody working means nobody working. The
    old code let the session-file mtime override a runtime answer, but the turn that
    READS the table keeps its own file warm: the probe created the evidence it
    measured, so a session (worst case A1, which orchestrates and is always warm)
    could never observe itself as idle and every WIP card it owned read "working".
    `saw_runtime=False` (the caller could not reach `events`) falls back to the file
    so the table still answers with the service down.
    """
    if saw_runtime:
        return sid in (alive_sids or set())
    sf = os.path.join(SESSIONS_DIR, str(sid or "") + ".json")
    return bool(os.path.exists(sf) and (now - os.path.getmtime(sf)) < _WT_ALIVE_TTL)


def _session_agent_ids():
    """session id -> agent id (`A<n>`) from the agent registry — ONE read per call.

    2026-12-08 (operator: *"se un WIP è in run da un agente va messo l'agente"*): the
    WIP badge and the `git.worktrees` table must name the SAME stable id, so the map is
    built here once (never per row) and a registry miss degrades to "" — the session id
    alone, never a blank badge.
    """
    try:
        from longrun.agent import agents as _agents_reg
        m = {str(a.get("session") or ""): str(a.get("id") or "")
             for a in (_agents_reg.REGISTRY.list().get("agents") or [])}
        m.pop("", None)
        return m
    except Exception:  # noqa: BLE001 — a registry read never breaks the table
        return {}


def wip_warnings(rows):
    """VISIBLE warnings over worktree rows — the ONE list the panel and the harness relay.

    2026-12-08 (operator: *"anche questo tool deve causare warning visibili nel source
    panel e all'harness che manda messaggio, così come i merging errors/conflicts"*): a
    DIRTY worktree nobody will finish is a hazard exactly like a paused merge, and it
    must SPEAK instead of waiting to be discovered:
      * `scratch-tree` — dirty DETACHED tree (no branch): a verification/throwaway
        tree, NOT a branch's WIP — remove it, never "salvage" it as someone's work;
      * `orphan-wip`   — uncommitted files and the session owner is NOT alive;
      * `unowned-wip`  — uncommitted files in a branched tree with NO session owner.
    The operator's own MAIN checkout is never a warning (that dirt is theirs).
    """
    out = []
    for r in rows or []:
        if r.get("main") or not r.get("dirty"):
            continue
        n = int(r.get("dirty") or 0)
        branch = str(r.get("branch") or "").strip()
        if not branch:
            # 2026-12-08 (operator: *"verify-45eaec6b è un albero di verifica detached
            # con un README modificato: non è WIP da salvare, è spazzatura"*): a
            # detached tree has NO branch to merge into, so it can never be somebody's
            # pending work — it is a scratch tree whose message must say so.
            name = os.path.basename(str(r.get("path") or "").rstrip("/")) or "(detached)"
            out.append({"kind": "scratch-tree", "path": r.get("path") or "",
                        "branch": "", "dirty": n, "owner": r.get("session") or "",
                        "summary": "%s: %d uncommitted file(s) on NO branch (detached) — a "
                                   "scratch/verification tree, not a branch's WIP: remove it "
                                   "(`git.worktree_remove`) if nothing here is worth keeping"
                                   % (name, n)})
            continue
        who = branch
        if r.get("owner") == "session" and r.get("alive") is False:
            out.append({"kind": "orphan-wip", "path": r.get("path") or "",
                        "branch": branch, "dirty": n,
                        "owner": r.get("session") or "",
                        "summary": "%s: %d uncommitted file(s) and NO live owner — "
                                   "salvage or review before anyone prunes it" % (who, n)})
        elif r.get("owner") not in ("session", "created") and r.get("alive") is None:
            out.append({"kind": "unowned-wip", "path": r.get("path") or "",
                        "branch": branch, "dirty": n, "owner": "",
                        "summary": "%s: %d uncommitted file(s) with NO registered owner — "
                                   "inspect before touching it" % (who, n)})
    return out


def wip_warning_notice(warnings):
    """The harness notice for a turn that OPENS on worktree warnings — ONE text per KIND.

    2026-12-13 (live: the phantom folder `evo-jobthread-worker-link` sat in the worktree
    root, and EVERY session read a SELF-CONTRADICTING notice): the harness built ONE
    generic sentence naming `git.salvage`/`git.worktree_remove`, while the `phantom-dir`
    summary folded into the same message says those tools CANNOT take it ("remove or move
    it by hand"). A folder git does not list is not a linked worktree, so the two halves
    of one injection disagreed and the model was told to run a tool that must fail.

    So the remedy is chosen per KIND: a real WIP (`orphan-wip`/`unowned-wip`/`scratch-tree`)
    keeps its tool remedy; a `phantom-dir` gets a hygiene sentence naming the only act that
    works (a plain move/remove by hand). Pure: warnings in, one string out. This is the ONE
    home of the relayed text, beside `wip_warnings` whose summaries it embeds.
    """
    rows = [w for w in (warnings or []) if isinstance(w, dict)]
    wip = [w for w in rows if w.get("kind") != "phantom-dir"]
    phantom = [w for w in rows if w.get("kind") == "phantom-dir"]
    say = []
    if wip:
        say.append("Uncommitted work needs a decision: %s. A BRANCH tree holds files no "
                   "live owner will commit — salvage it (`git.salvage`) or review the diff "
                   "before touching it; a DETACHED scratch tree is removed "
                   "(`git.worktree_remove`), never salvaged as someone's work. Never prune "
                   "a dirty branch tree."
                   % " · ".join(str(w.get("summary") or "") for w in wip[:4]))
    if phantom:
        say.append("Worktree-root hygiene — %s. A phantom is NOT a linked worktree, so "
                   "`git.salvage`/`git.worktree_remove` CANNOT take it — remove or move it "
                   "BY HAND with a plain `shell.exec`/`fs` act."
                   % " · ".join(str(w.get("summary") or "") for w in phantom[:4]))
    return " ".join(say)


def _phantom_dirs(repo, known_paths):
    """Folders in the worktree root git does NOT know — the invisible residue.

    2026-12-10 (a dead `evo-compaction-sota` folder sat in the worktree root: not a
    valid repo, so `git worktree list` never named it, and no warning spoke): the
    agent worktree root (`worktree_root(repo)`) is a DEDICATED folder — every subfolder
    in it should be a linked worktree of `repo`. One that git does not list is either
    a failed/removed worktree's leftover or something stored in the wrong place, and
    it is invisible to every other tool. This scan names it; it never deletes: removal
    is the operator's call (a phantom is not a worktree, so `worktree remove` cannot
    take it).
    """
    try:
        root = worktree_root(repo)
    except Exception:  # noqa: BLE001 — no root means nothing to scan
        return []
    if not root or not os.path.isdir(root):
        return []
    try:
        known = {os.path.realpath(p) for p in (known_paths or []) if str(p or "").strip()}
    except Exception:  # noqa: BLE001
        known = set()
    try:
        names = os.listdir(root)
    except OSError:
        return []
    out = []
    for n in sorted(names):
        if not n or n.startswith("."):
            continue
        p = os.path.join(root, n)
        try:
            if not os.path.isdir(p):
                continue
        except OSError:
            continue
        try:
            rp = os.path.realpath(p)
        except OSError:
            continue
        if rp in known:
            continue
        out.append({"path": rp,
                    "summary": "%s: a folder in the worktree root git does not list "
                               "— a dead worktree's leftover or a misplaced folder: "
                               "inspect it, then remove or move it by hand "
                               "(sweep cannot take it: it is not a linked worktree)"
                               % n})
    return out


def worktrees_report(repo, target=None, alive_sids=None):
    """Every worktree with owner, liveness, dirtiness and drift — the OWNERSHIP table.

    2026-12-07 (operator: *"gli agenti come fanno a sapere se un altro sta lavorando
    o no su un WT… magari è morto"*): a plain `worktrees()` says where a tree is, never
    whether it is SAFE to touch. This is the ONE source for both the agent tool
    (`git.worktrees`) and the CLI (`forge.py worktrees`), so an agent sees, per tree:
    OWNER (session/agent/main), ALIVE (an in-flight turn for that session, else a
    session file touched in the last `_WT_ALIVE_TTL`), dirty file count, AHEAD/BEHIND
    against `target`, and the tip's age. `alive_sids` is passed by the caller that can
    see the runtime (the tool reads `events.active_sessions()`); `None` falls back to
    the session-file mtime so the answer still works with the service down.
    """
    import time
    ws = worktrees(repo)
    tg = str(target or "").strip()
    if not tg:
        for w in ws:
            if w.get("main") and w.get("branch"):
                tg = w["branch"]
                break
    # 2026-12-08 (operator: "perche dice che stai lavorando tu ma non sei in run?"):
    # `alive_sids` is the RUNTIME answer and is AUTHORITATIVE even when it is EMPTY —
    # nobody working means nobody working. The flag starts TRUE: only a runtime read
    # that actually FAILED turns it off (then the file mtime is the best answer). Reading
    # it after the default, or leaving it False on a successful read, let the warm
    # session file resurrect a liveness the runtime had just denied.
    _saw_runtime = True
    if alive_sids is None:
        try:
            from longrun.core import events
            alive_sids = events.active_sessions()
        except Exception:  # noqa: BLE001 — a liveness probe never breaks the table
            alive_sids = set()
            _saw_runtime = False   # runtime unreachable: the file is the best answer
    alive_sids = {str(s) for s in (alive_sids or set())}
    now = time.time()
    owners = owners_load()          # one read per report, never one per row
    sid2aid = _session_agent_ids()  # one registry read per report, never per row
    # Worktrees the registry never saw (a raw `git worktree add`): recover their owner
    # from the durable turn records, ONCE for the whole report. The PRIMARY CHECKOUT is
    # excluded (it is the FIRST entry of `git worktree list`, the same rule the git
    # rules state) — `main` is never an agent's, and its path appears in nearly every
    # session's events, so recovering it would list the whole fleet.
    recovered = _recover_owners(
        [w.get("path") for i, w in enumerate(ws)
         if i and w.get("path") and os.path.realpath(w.get("path")) not in owners])
    # ONE merge scan for the whole report: every branch's `merged` event is matched
    # against it, so a report pays it once instead of once per branch.
    _merges = _merges_of(repo, tg)
    rows = []
    for w in ws:
        path = w.get("path") or ""
        if not path:
            continue
        own = _owner_of(path, owners, recovered)
        # Only the PRIMARY checkout is `main`; any other unattributed linked tree is an
        # EXTERNAL agent tree (a `/tmp` worktree is not the operator's checkout).
        if own["kind"] == "main" and not w.get("main"):
            own = {"kind": "agent", "session": "", "source": "none"}
        row = {"path": path, "branch": w.get("branch") or "", "head": str(w.get("head") or "")[:7],
               "main": bool(w.get("main")), "owner": own["kind"], "session": own["session"],
               "agent_id": (sid2aid.get(str(own["session"] or "")) or ""),
               "owner_source": own.get("source") or "none",
               "owner_others": _owner_others(own.get("also"), sid2aid),
               "alive": None, "orphan": None, "dirty": 0, "ahead": 0, "behind": 0, "age_min": None}
        if own["kind"] == "session":
            sid = own["session"]
            alive = _alive_for(sid, alive_sids, now, saw_runtime=_saw_runtime)
            row["alive"] = alive
        row["owner_label"] = _owner_label(own["kind"], own["session"], row["agent_id"],
                                          row["alive"], row["branch"], path)
        # The branch's LIFE (created / worked / committed / merged) — the SAME answer
        # the Source panel's WIP card shows, so the graph and `git.worktrees` agree.
        if not row["main"] and row["branch"] and row["branch"] != tg:
            row["lifecycle"] = branch_lifecycle(repo, row["branch"], target=tg,
                                                recovered=recovered, merges=_merges)
        r = _run(path, ["status", "--porcelain", "--untracked-files=all"])
        if r["ok"]:
            row["dirty"] = sum(1 for ln in (r["out"] or "").splitlines() if ln.strip())
        if tg and w.get("branch"):
            ab = _run(path, ["rev-list", "--left-right", "--count",
                             "%s...%s" % (tg, w["branch"])])
            if ab["ok"]:
                parts = (ab["out"] or "").strip().split()
                if len(parts) == 2:
                    row["behind"], row["ahead"] = int(parts[0]), int(parts[1])
        ct = _run(path, ["log", "-1", "--format=%ct"])
        if ct["ok"] and (ct["out"] or "").strip().isdigit():
            row["age_min"] = int((now - int(ct["out"].strip())) // 60)
        # ORPHAN: work nobody will finish on its own. A session owner that is NOT
        # alive and left something (uncommitted files or unmerged commits) cannot
        # complete itself — the next agent must decide to adopt or escalate. A live
        # owner is never orphan (the work is in progress); an untracked tree (agent
        # outside the harness) is `None` — undeterminable, judged case by case.
        if own["kind"] == "session":
            row["orphan"] = bool((row["dirty"] or row["ahead"]) and row["alive"] is not True)
        rows.append(row)
    # The SAME list the panel shows and the harness relays: one computation, attached to
    # each row (so the WIP card can mark itself) and returned whole (so the caller speaks).
    warns = wip_warnings(rows)
    by_path = {w["path"]: w for w in warns}
    for r in rows:
        r["warn"] = by_path.get(r["path"], {}).get("summary", "")
    # Folders in the worktree root git never listed (a failed `worktree add`'s leftover,
    # something stored in the wrong place): invisible to `worktree list`, so they are
    # named here instead of rotting silently. Advisory only — sweep never deletes them.
    phantoms = _phantom_dirs(repo, [w.get("path") for w in ws])
    for ph in phantoms:
        warns.append({"kind": "phantom-dir", "path": ph["path"],
                      "branch": "", "dirty": 0, "owner": "",
                      "summary": ph["summary"]})
    return {"ok": True, "target": tg, "worktrees": rows, "warnings": warns,
            "warning": bool(warns), "phantom_dirs": [p["path"] for p in phantoms]}


def worktree_wip(repo, alive_sids=None, deadline=None):
    """Every worktree of `repo` with its uncommitted-file count (`0` = clean).

    GitLens' Commit Graph draws a "Working Changes" (WIP) node for EACH worktree, so
    the checked-out branch of every tree is visible at its tip even when it is clean
    (`files: 0`) — the operator (2026-12-07: *"non c'è il WIP su evo-editor-type-scale
    che invece c'è in GitLens"*) saw exactly that: one card per worktree. `head` is
    the 7-char tip the graph anchors the node to; `main` marks the primary checkout;
    `dirty` says whether `files > 0`.

    2026-12-07 (operator: coordination across simultaneous agents — *"i rami aperti
    in WIP con che agente li sta facendo … info fondamentali per la coordinazione"*):
    each row now also names WHO owns the tree — `owner` (session/agent/main), the
    `session` id, and `alive` (a session whose turn is in flight, else a session file
    touched in the last `_WT_ALIVE_TTL`). It is the SAME ownership the agent tool
    `git.worktrees` reports (`_owner_of`/`owners_load`), so the graph and the tool
    never disagree. `alive_sids` lets a caller that can see the runtime pass the live
    set; `None` degrades to the session-file mtime so the answer works with the
    service down.
    """
    import time
    owners = owners_load()
    # The stable agent id comes from the ONE resolver `worktrees_report` also uses, so
    # the WIP badge and the agent tool can never disagree on WHO owns a tree.
    _sid2aid = _session_agent_ids()
    # Same rule as `worktrees_report` (see `_alive_for`): the flag starts TRUE and only
    # a FAILED runtime read turns it off — a successful EMPTY answer is authoritative.
    _saw_runtime = True
    if alive_sids is None:
        try:
            from longrun.core import events
            alive_sids = events.active_sessions()
        except Exception:  # noqa: BLE001 — a liveness probe never breaks the WIP list
            alive_sids = set()
            _saw_runtime = False
    alive_sids = {str(s) for s in (alive_sids or set())}
    now = time.time()
    ws = worktrees(repo)
    # The SAME recovery `worktrees_report` runs (one scan, cached): a tree the registry
    # never saw is attributed to the session that actually worked in it. The primary
    # checkout (index 0) is excluded — `main` is never an agent's.
    recovered = _recover_owners(
        [w.get("path") for i, w in enumerate(ws)
         if i and w.get("path") and os.path.realpath(w.get("path")) not in owners])
    out = []
    _tg = _target_branch(ws)
    # ONE merge scan for the whole report: every branch's `merged` event is matched
    # against it, so a report pays it once instead of once per branch.
    _merges = _merges_of(repo, _tg)
    for i, w in enumerate(ws):
        # A caller on a hot path (the git-log route) passes a monotonic `deadline`:
        # each row costs a `git status` subprocess, so a repo with dozens of
        # worktrees is stopped here rather than blowing the caller's budget. The
        # rows already built are returned — a partial WIP list, never a hang.
        if deadline is not None and time.monotonic() > deadline:
            break
        path = w.get("path") or ""
        if not path or not os.path.isdir(path):
            continue
        r = _run(path, ["status", "--porcelain=v1", "--untracked-files=all"])
        n = len([ln for ln in (r.get("out") or "").splitlines() if ln.strip()]) if r["ok"] else 0
        own = _owner_of(path, owners, recovered)
        if own["kind"] == "main" and i != 0:
            own = {"kind": "agent", "session": "", "source": "none"}
        alive = None
        if own["kind"] == "session" and own["session"]:
            alive = _alive_for(own["session"], alive_sids, now,
                               saw_runtime=_saw_runtime)
        row = {"path": path, "branch": w.get("branch") or "",
               "head": str(w.get("head") or "")[:7],
               "files": n, "dirty": n > 0, "main": i == 0,
               "owner": own["kind"], "session": own["session"], "alive": alive,
               "agent_id": (_sid2aid.get(str(own["session"] or "")) or ""),
               "owner_others": _owner_others(own.get("also"), _sid2aid)}
        row["owner_source"] = own.get("source") or "none"
        row["owner_label"] = _owner_label(own["kind"], own["session"], row["agent_id"],
                                          alive, row["branch"], path)
        # The LIFE of the branch (who created it / worked in it / committed / merged):
        # the compact chip the card shows and the full timeline its tooltip opens. Only
        # for a REAL branch — the operator's trunk has no lifecycle of its own.
        if i and row["branch"] and row["branch"] != _tg:
            row["lifecycle"] = branch_lifecycle(repo, row["branch"], target=_tg,
                                                recovered=recovered, merges=_merges)
        # The card marks ITSELF with the SAME warning list the panel header and the
        # harness use (`wip_warnings`), so a WIP nobody will finish is visible here.
        row["warn"] = (wip_warnings([row]) or [{}])[0].get("summary", "")
        out.append(row)
    return out


def workchanges(repo, wip=None):
    """GitLens' "Working Changes" rows — DIRTY-only: every worktree holding uncommitted
    files, anchored to its tip (`head`, 7 chars). A clean checkout adds NO row here
    (this is the honest dirty list); the graph's per-worktree WIP nodes come from
    `worktree_wip`, which also lists clean trees. `main` marks the primary checkout.

    `wip` may be a list already returned by `worktree_wip()`: the git-log route scans
    the worktrees ONCE and passes it here, so the per-worktree `git status` subprocess
    is paid once instead of twice (2026-12-26). `None` (the default) scans here.
    """
    rows = wip if wip is not None else worktree_wip(repo)
    return [w for w in rows if w.get("dirty")]


def branch_content_report(repo, base, branch):
    """How many lines `branch` adds since the merge base the base ALREADY has.

    A REBASE or a CHERRY-PICK lands the SAME change under NEW commits, so the origin
    branch stays "unmerged" by ANCESTRY while its content is already in the trunk.
    Measured 2026-12-08: two goal-supervisor branches read "unmerged" while 765/774 and
    781/783 of their added lines were in the trunk; the rest were OLDER variants of a
    hunk the trunk had improved. A BINARY "already there?" answer would hide that, so
    this returns the counts — `added` (lines the branch introduces) and `missing` (how
    many the base does NOT have) — and the caller reads `missing == 0` as superseded.

    `None` is the honest "undeterminable" (no common ancestor, or a git read failed) —
    never a guess. The test is LINE membership in `base`, not patch-id: patch-id is per
    COMMIT, and a rebase changes the commit while the line is what actually matters.
    """
    mb = _run(repo, ["merge-base", base, branch])
    m = (mb.get("out") or "").strip() if mb.get("ok") else ""
    if not m:
        return None
    files = _run(repo, ["diff", "--name-only", m, branch])
    if not files.get("ok"):
        return None
    names = [f for f in (files.get("out") or "").splitlines() if f.strip()]
    added = missing = 0
    for f in names:
        d = _run(repo, ["diff", "-U0", m, branch, "--", f])
        if not d.get("ok"):
            return None
        rows = [ln[1:] for ln in (d.get("out") or "").splitlines()
                if ln.startswith("+") and not ln.startswith("+++")]
        rows = [ln for ln in rows if ln.strip()]
        blob = _run(repo, ["show", "%s:%s" % (base, f)])
        have = set((blob.get("out") or "").splitlines()) if blob.get("ok") else set()
        added += len(rows)
        missing += sum(1 for ln in rows if ln not in have)
    return {"added": added, "missing": missing}


def unmerged_branches(repo, primary=None):
    """Local branches whose tip is NOT reachable from `primary` (the checkout's branch).

    2026-12-07 (operator: *"vedevo rami non mergiati prima che ora non appaiono più nel
    grafico, che fine hanno fatto?"*): after a fast-forward integration the branches
    ARE merged, so there is legitimately nothing to show — but the graph gave no way to
    TELL that apart from "a branch was lost". This is the honest answer: the branches
    that still carry work not in the primary line. `base` is what was compared against,
    so the panel can say "N unmerged vs <branch>" instead of staying silent.

    2026-12-08 (operator: the panel read "8 unmerged branches" while Git had three): the
    base DEFAULTS to the checkout's OWN branch — the line the graph is drawn from. It is
    NEVER inferred from a commit's refs: whichever branch owned the NEWEST commit used to
    become the comparison point, so every other branch, the trunk included, read as
    unmerged. ONE rule here means the Source panel and the `git.unmerged` tool agree by
    construction (the caller passes nothing and still gets the checkout's branch).

    2026-12-08 (operator: *"possibile che tutti quei commit unmerged siano già nel
    Experimental-Refactor? non ci credo"*): "unmerged" is ANCESTRY, so each branch also
    carries `added`/`missing` (`branch_content_report`) — `missing == 0` means a
    rebase/cherry-pick already landed EVERY line, so there is NOTHING to merge, and
    `present` lists those. A non-zero `missing` is exactly how many lines the base does
    not carry, so "superseded" and "real work" are never confused.
    """
    base = str(primary or "").strip() or str((tip(repo) or {}).get("branch") or "")
    if not base:
        base = _head(repo)[0] or "HEAD"
    r = _run(repo, ["branch", "--no-merged", base, "--format=%(refname:short)"])
    names = [ln.strip() for ln in (r.get("out") or "").splitlines() if ln.strip()] if r["ok"] else []
    detail = []
    for nm in names:
        rep = branch_content_report(repo, base, nm)
        row = {"name": nm, "added": None, "missing": None, "content_present": None,
               # 2026-12-08 (operator: *"perché non sono stati etichettati con NOTE?"*):
               # the REASON a branch stays unmerged travels WITH the branch in this same
               # answer — the note under `refs/notes/longrun` on its tip. One read, so the
               # panel/tool say WHY without a second call (gitevolve: an unmerged branch
               # without a note is a defect).
               "note": ""}
        if rep is not None:
            row.update(rep)
            row["content_present"] = rep["missing"] == 0
        row["note"] = (notes(repo, nm).get("note") or "").strip()
        if not row["note"]:
            # 2026-12-29 (operator, diagnostics etiology): a declaration note
            # attached to an ANCESTOR commit of the branch tip must still
            # declare the branch — notes are tip-only, so a declared branch
            # went silent again the moment it advanced one commit (measured:
            # prompt-halve-a1 note on the salvage commit, tip moved past it,
            # diagnostics flagged it again). Walk tip..base history for the
            # newest noted ancestor and carry its text.
            _hist = _run(repo, ["log", "--format=%H", nm])
            if _hist.get("ok"):
                for _sha in (_hist.get("out") or "").splitlines():
                    _sha = _sha.strip()
                    if not _sha:
                        continue
                    _nt = notes(repo, _sha).get("note") or ""
                    if _nt.strip():
                        row["note"] = _nt.strip()
                        row["note_sha"] = _sha
                        break
        detail.append(row)
    return {"ok": r["ok"], "base": base, "branches": names, "detail": detail,
            "present": [d["name"] for d in detail if d["content_present"] is True]}


# ------------------------------------------------------------- notes (agents)
# 2026-12-08 (operator: *"serve un tool che aggiunge una NOTA su un commit o su un
# ramo intero … una nota leggibile dagli altri agenti, esempio i tre branches con
# commento perché possono stare non mergiati"*): a decision about a branch is
# KNOWLEDGE another agent must not re-derive. `git notes` is the right home — it
# attaches to an OBJECT, travels with the object database (every worktree of this
# repo sees it), does NOT change any commit, and `git log --notes=longrun` shows it.
# A branch note is written on the branch's TIP commit: that is the object a branch
# resolves to, so it is exactly what an agent sees when it asks about the branch.
NOTE_REF = "longrun"


def note_add(repo, target, text, replace=False):
    """Attach a readable note to `target` (a commit, branch, tag or sha).

    Writes under `refs/notes/<NOTE_REF>`, so no commit is rewritten. An EXISTING note
    is never overwritten silently: the answer carries it and asks for `replace`.
    """
    sha = _rev(repo, target)
    if not sha:
        return {"ok": False, "error": "unknown commit, branch or tag: %s" % (target,)}
    body = str(text or "").strip()
    if not body:
        return {"ok": False, "sha": sha, "error": "an empty note is not written"}
    ref = "refs/notes/" + NOTE_REF
    cur = _run(repo, ["notes", "--ref=" + NOTE_REF, "show", sha])
    current = (cur.get("out") or "").strip() if cur.get("ok") else ""
    if current and not replace:
        return {"ok": False, "exists": True, "sha": sha, "ref": ref, "note": current,
                "error": "a note already exists on %s; pass replace:true to rewrite it"
                         % sha[:7]}
    r = _run(repo, ["notes", "--ref=" + NOTE_REF, "add", "-f", "-m", body, sha])
    if not r.get("ok"):
        return {"ok": False, "sha": sha, "error": (r.get("err") or "git notes failed")}
    return {"ok": True, "sha": sha, "ref": ref, "note": body}


def _locked_worktrees(repo):
    """The realpaths of worktrees git reports as LOCKED (a lock means "keep me")."""
    r = _run(repo, ["worktree", "list", "--porcelain"])
    if not r.get("ok"):
        return set()
    locked, cur = set(), None
    for ln in (r.get("out") or "").splitlines():
        if ln.startswith("worktree "):
            cur = ln[len("worktree "):].strip()
        elif ln.strip() == "locked" and cur:
            locked.add(os.path.realpath(cur))
    return locked


def sweep_worktrees(repo, dry_run=False):
    """HOUSEKEEPING — prune the CLEAN worktrees whose branch is already MERGED.

    The gitevolve skill's `clean+merged -> git worktree remove + git branch -d`, as ONE
    tool ANY agent can run at the end of a task (housekeeping is every agent's duty, not
    the Architect's alone). Safety is BY CONSTRUCTION — it never touches the MAIN checkout,
    a DIRTY tree, a LOCKED tree, a branch whose tip is not an ancestor of
    the checkout's own branch, or a DETACHED tree with a live owner. `dry_run` previews
    (nothing is removed).

    2026-12-10 (`alive` is the SESSION, not the TREE): `alive` answers whether the owner
    session has a turn in flight ANYWHERE — including the very session that is running
    this sweep. A clean tree whose branch tip is already merged holds nothing to lose
    (`branch -d` refuses an unmerged tip, `worktree remove` refuses dirt/a lock at
    remove time), so it is pruned even with a live owner; the removal records
    `was_alive` for transparency. Only a DETACHED tree (no branch to judge merged) or
    an UNMERGED branch stays protected by a live owner.
    """
    rep = worktrees_report(repo)
    main = os.path.realpath(repo)
    main_branch = ""
    for w in worktrees(repo):
        if w.get("main") and w.get("branch"):
            main_branch = w["branch"]
            break
    locked = _locked_worktrees(repo)
    removed, kept = [], []
    for row in rep.get("worktrees") or []:
        p = row.get("path") or ""
        b = row.get("branch") or ""
        tag = b or "(detached)"
        if not p:
            continue
        if os.path.realpath(p) == main:
            kept.append({"branch": tag, "why": "main checkout"})
            continue
        if os.path.realpath(p) in locked:
            kept.append({"branch": tag, "why": "locked"})
            continue
        if int(row.get("dirty") or 0) > 0:
            kept.append({"branch": tag, "why": "dirty %d" % int(row.get("dirty") or 0)})
            continue
        merged_ok = True
        if b and main_branch:
            merged_ok = bool(_run(
                repo, ["merge-base", "--is-ancestor", b, main_branch]).get("ok"))
            if not merged_ok:
                kept.append({"branch": tag, "why": "unmerged"})
                continue
        if row.get("alive") is True and (not b or not merged_ok):
            kept.append({"branch": tag, "why": "alive"})
            continue
        if dry_run:
            entry = {"branch": tag, "path": p, "dry_run": True}
            if row.get("alive") is True:
                entry["was_alive"] = True
            removed.append(entry)
            continue
        r = _run(repo, ["worktree", "remove", p])
        if not r.get("ok"):
            kept.append({"branch": tag, "why": "remove failed: %s"
                         % (r.get("err") or "").strip()[:80]})
            continue
        note = ""
        if b:
            rb = _run(repo, ["branch", "-d", b])
            note = "branch -d ok" if rb.get("ok") else "branch kept"
        entry = {"branch": tag, "path": p, "result": note}
        if row.get("alive") is True:
            entry["was_alive"] = True
        removed.append(entry)
    return {"ok": True, "main_branch": main_branch, "dry_run": bool(dry_run),
            "removed": removed, "kept": kept,
            "stdout": "swept %d, kept %d%s" % (len(removed), len(kept),
                                               " (dry run)" if dry_run else "")}


def merged_open_worktrees(repo, target=None):
    """READ-ONLY: the CLEAN, non-main worktrees whose branch is ALREADY MERGED.

    2026-12-31 (operator: the "close-on-merge" rule was only WRITTEN, so five
    worktrees sat open on branches already merged into the integration branch
    because NOTHING observed the rule). This is the DERIVED, authoritative answer
    the diagnostics warning and the sweep preview both read — never a guess: a
    worktree qualifies when it is NOT the main checkout, holds a real branch
    different from the checkout's own, is CLEAN (no uncommitted files), has NO
    live owner, and its branch tip is an ANCESTOR of the target branch. The
    ancestry test (`merge-base --is-ancestor`) is the authority; `ahead == 0` is a
    cheap prefilter (an ancestor always rides `ahead 0`), never the verdict. A
    dirty, detached, live-owned, main or not-yet-merged tree is NEVER returned.
    Read-only; returns the `worktrees_report` rows so callers share one shape.
    """
    rep = worktrees_report(repo, target=target)
    if not rep.get("ok"):
        return []
    tg = str(rep.get("target") or "").strip()
    if not tg:
        return []
    out = []
    for row in rep.get("worktrees") or []:
        if row.get("main"):
            continue
        b = str(row.get("branch") or "").strip()
        if not b or b == tg:
            continue
        if int(row.get("dirty") or 0) != 0:
            continue
        if row.get("alive") is True:
            continue
        ahead = row.get("ahead")
        if isinstance(ahead, int) and ahead > 0:
            continue
        if bool(_run(repo, ["merge-base", "--is-ancestor", b, tg]).get("ok")):
            out.append(row)
    return out


def salvage_worktree(repo, path, reason=None, include_untracked=True):
    """Recover the UNCOMMITTED work left in a NON-RUNNING session's worktree.

    A dead/stopped agent can leave a worktree DIRTY: work no ref shows, invisible to
    every branch, and LOST by pruning. The RETRIEVING agent commits it on the tree's OWN
    branch with a recognisable RECOVERY message and attaches a NOTE (`reason`) so a
    DIFFERENT agent REVIEWS before merge — never a silent merge of unread WIP.

    Refuses a CLEAN tree (nothing to recover) and a `path` that is not a LINKED worktree
    of `repo` (the main checkout is never salvaged — isolate first). `include_untracked`
    (default true) also stages untracked files so nothing is left behind. The commit uses
    a fixed recovery identity, so it works even when the worktree has no git user set.
    """
    real = _linked_worktree(repo, path)
    if not real:
        return {"ok": False,
                "error": "not a linked worktree of this repository: %s" % (path,)}
    porc = _run(real, ["status", "--porcelain"])
    if not porc.get("ok"):
        return {"ok": False, "error": porc.get("err") or "git status failed"}
    rows = [ln for ln in (porc.get("out") or "").splitlines() if ln.strip()]
    if not rows:
        return {"ok": True, "recovered": False, "clean": True, "path": real,
                "stdout": "nothing to recover: the worktree is clean"}
    head = (_run(real, ["rev-parse", "--abbrev-ref", "HEAD"]).get("out") or "").strip()
    branch = head or "detached"
    add = _run(real, ["add", "-A"] if include_untracked else ["add", "-u"])
    if not add.get("ok"):
        return {"ok": False, "path": real, "error": add.get("err") or "git add failed"}
    msg = ("recover(%s): uncommitted WIP of a NON-RUNNING session — needs review before merge"
           % branch)
    c = _run(real, ["-c", "user.name=longrun-recovery", "-c", "user.email=recovery@longrun",
                    "commit", "-m", msg])
    if not c.get("ok"):
        return {"ok": False, "path": real, "error": c.get("err") or "git commit failed"}
    sha = (_run(real, ["rev-parse", "HEAD"]).get("out") or "").strip()
    note = (str(reason or "").strip()
            or ("Recovered UNCOMMITTED WIP from a non-running session: the owner did not "
                "commit its work (it may have died before completion). A DIFFERENT agent "
                "must REVIEW this commit before merge."))
    nres = note_add(repo, sha, note)
    return {"ok": True, "recovered": True, "path": real, "branch": branch,
            "commit": sha[:12], "sha": sha, "files": len(rows),
            "note_written": bool(nres.get("ok")),
            "note": note, "note_error": None if nres.get("ok") else nres.get("error")}


def notes(repo, target=None):
    """Read the agent notes: ONE target (a commit/branch) or EVERY note in the repo.

    With no target it lists every note with the BRANCHES that point at the annotated
    commit, so an agent discovers a reason it was never told about ("why does this
    branch stay unmerged?") without knowing a sha in advance.
    """
    ref = "refs/notes/" + NOTE_REF
    if str(target or "").strip():
        sha = _rev(repo, target)
        if not sha:
            return {"ok": False, "ref": ref, "sha": "",
                    "error": "unknown commit, branch or tag: %s" % (target,)}
        show = _run(repo, ["notes", "--ref=" + NOTE_REF, "show", sha])
        txt = (show.get("out") or "").strip() if show.get("ok") else ""
        return {"ok": True, "ref": ref, "sha": sha, "note": txt,
                "notes": ([{"sha": sha, "branches": _branches_at(repo, sha), "note": txt}]
                          if txt else [])}
    lst = _run(repo, ["notes", "--ref=" + NOTE_REF, "list"])
    rows = []
    for ln in (lst.get("out") or "").splitlines():
        parts = ln.split()
        if len(parts) < 2:
            continue
        sha = parts[1]
        show = _run(repo, ["notes", "--ref=" + NOTE_REF, "show", sha])
        txt = (show.get("out") or "").strip() if show.get("ok") else ""
        if txt:
            rows.append({"sha": sha, "branches": _branches_at(repo, sha), "note": txt})
    return {"ok": True, "ref": ref, "notes": rows}


def _branches_at(repo, sha):
    """The local branches whose tip is `sha` — the names a note is reachable by."""
    r = _run(repo, ["for-each-ref", "--points-at", sha, "--format=%(refname:short)",
                    "refs/heads"])
    return [x.strip() for x in (r.get("out") or "").splitlines() if x.strip()]










# ------------------------------------------------------ comparing two checkouts
# GitLens' "Select for Compare" → "Compare with Selected", applied to WORKTREES:
# two checkouts of one repository share a single object database, so the diff is a
# plain `git diff <tipA> <tipB>`. Two unrelated repositories cannot be compared —
# they have different databases — and that answer is data, never a guess.

def _rev(repo, rev):
    """The commit a revision names, or None — option-looking input never runs."""
    s = str(rev or "").strip()
    if not s or s.startswith("-") or len(s) > 200:
        return None
    r = _run(repo, ["rev-parse", "--verify", "--quiet", s + "^{commit}"])
    out = (r["out"] or "").strip()
    return out if r["ok"] and out else None


def git_common_dir(repo):
    """The `.git` every checkout of one repository shares (worktrees included)."""
    r = _run(repo, ["rev-parse", "--git-common-dir"])
    p = (r["out"] or "").strip()
    if not r["ok"] or not p:
        return None
    return os.path.realpath(os.path.join(repo, p))


def git_dir(repo):
    """The `.git` dir of THIS checkout (a linked worktree has its own)."""
    r = _run(repo, ["rev-parse", "--git-dir"])
    p = (r["out"] or "").strip()
    if not r["ok"] or not p:
        return None
    return os.path.realpath(os.path.join(repo, p))


def tip(repo):
    """The current branch and commit of a checkout — the labels a compare shows."""
    r = _run(repo, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    branch = (r["out"] or "").strip() if r["ok"] else ""
    return {"branch": branch, "sha": _rev(repo, "HEAD") or ""}


def _compare_side(repo, ref):
    """`{branch, sha}` for one compare side — the named REF, or the checkout's HEAD.

    None when the ref is unknown (`_rev` already refuses option-looking input) or
    the checkout has no commit yet: the caller turns that into a reason, never an
    exception.
    """
    ref = str(ref or "").strip()
    if ref:
        sha = _rev(repo, ref)
        return {"branch": ref, "sha": sha} if sha else None
    t = tip(repo)
    return t if t["sha"] else None


def _diff_files(repo, sha_a, sha_b, limit=MAX_COMPARE_FILES):
    """The files that differ between two commits — `(files, truncated)`.

    ONE reader for every comparison Longrun draws (two checkouts, two refs, N refs
    pairwise): numstat for the counts, name-status for the letter, both
    `--no-renames` so a moved file reads as its real add/del rather than a rename
    pair. `(None, False)` when git cannot answer — the caller turns that into a
    reason, never an exception.
    """
    counts = _run(repo, ["-c", "core.quotepath=false", "diff", "--numstat",
                         "--no-renames", sha_a, sha_b])
    if not counts.get("ok"):
        return None, False
    status = _run(repo, ["-c", "core.quotepath=false", "diff", "--name-status",
                         "--no-renames", sha_a, sha_b])
    letters = {}
    if status.get("ok"):
        for line in status["out"].splitlines():
            bits = line.split("\t")
            if len(bits) >= 2:
                letters[bits[-1]] = (bits[0] or "M")[:1]
    files, truncated = [], False
    for line in counts["out"].splitlines():
        bits = line.split("\t")
        if len(bits) < 3:
            continue
        add, dele, path = bits[0], bits[1], bits[2]
        files.append({"path": path, "status": letters.get(path, "M"),
                      "add": _int(add, 0), "del": _int(dele, 0),
                      "binary": add == "-" or dele == "-"})
        if len(files) >= limit:
            truncated = True
            break
    return files, truncated


def _ahead_behind(repo, base, ref):
    """`(ahead, behind)` of `ref` relative to `base`, or `(None, None)`.

    `git rev-list --left-right --count base...ref` prints "<left>\\t<right>": left
    is the commits reachable from `base` only, right the ones from `ref` only. So
    `ref` is AHEAD of `base` by right and BEHIND it by left. `None` is the honest
    "undeterminable" (git could not answer), never a guess at zero.
    """
    r = _run(repo, ["rev-list", "--left-right", "--count", base + "..." + ref])
    if not r.get("ok"):
        return None, None
    bits = (r["out"] or "").split()
    if len(bits) < 2:
        return None, None
    return _int(bits[1], 0), _int(bits[0], 0)


def compare(repo_a, repo_b, ref_a=None, ref_b=None, limit=MAX_COMPARE_FILES):
    """Two CHECKOUTS — or two BRANCHES of one repository — diffed tip to tip.

    The answer names both sides (`branch`, `sha`, `root`, `name`) and the files
    that differ (`path`, `status`, `add`, `del`, `binary`), so the panel can draw
    the list and ask for one file's rows through `diff(..., a=, b=)`. Identical
    tips answer an empty list — the two sides agree.

    2026-12-04 (operator: *"tutto deve poter confrontare"*): a side may name a REF
    (`ref_a`/`ref_b` — a local branch) instead of the checkout's HEAD, so a branch
    compares against the working tree OR against another branch of the same git
    dir. The two sides must still share ONE object database; two unrelated
    repositories are refused with the reason.
    """
    a, b = os.path.realpath(str(repo_a or "")), os.path.realpath(str(repo_b or ""))
    if not repo_a or not repo_b:
        return {"ok": False, "error": "two checkouts are required"}
    ra, rb = str(ref_a or "").strip(), str(ref_b or "").strip()
    if a == b and ra == rb:
        return {"ok": False, "error": "pick two DIFFERENT checkouts or branches"}
    da, db = git_common_dir(a), git_common_dir(b)
    if not da or not db or da != db:
        return {"ok": False,
                "error": "not the same repository — comparing needs two worktrees "
                         "of one git dir (or a worktree and its main checkout)"}
    ta, tb = _compare_side(a, ra), _compare_side(b, rb)
    if ta is None:
        return {"ok": False, "error": ("unknown branch: %s" % ra) if ra
                else "a checkout has no commit yet"}
    if tb is None:
        return {"ok": False, "error": ("unknown branch: %s" % rb) if rb
                else "a checkout has no commit yet"}
    out = {"ok": True,
           "a": dict(ta, root=a, name=os.path.basename(a.rstrip(os.sep))),
           "b": dict(tb, root=b, name=os.path.basename(b.rstrip(os.sep))),
           "files": [], "truncated": False}
    if ta["sha"] == tb["sha"]:
        return out
    files, truncated = _diff_files(a, ta["sha"], tb["sha"], limit)
    if files is None:
        return {"ok": False, "error": "git diff failed"}
    out["files"] = files
    out["truncated"] = truncated
    return out


def compare_refs(repo, refs, base=None, limit=MAX_COMPARE_FILES):
    """Compare MORE THAN TWO refs of ONE repository (GitLens' Search & Compare, N-up).

    GitLens compares two references at a time ("Select for Compare" → "Compare with
    Selected"); the operator asked for the whole SET at once — the open branches and
    the checkout's own line, so "who is ahead of whom, and which files differ" is ONE
    answer instead of N(N-1)/2 separate clicks. This answers BOTH shapes:
      · `refs` — each ref, with `ahead`/`behind` vs `base` (default: the checkout's own
        branch, the line the graph draws — the SAME rule `unmerged_branches` uses, so
        the two can never disagree);
      · `pairs` — EVERY unordered pair, `ahead`/`behind` and the differing files, so a
        two-to-two reading is still available.
    A ref git cannot resolve lands in `unknown`, never dropped silently. Two refs on
    the same commit answer an empty file list (`same: true`) — they ARE equal.
    """
    real = os.path.realpath(str(repo or ""))
    if not real or not os.path.isdir(real) or not toplevel(real):
        return {"ok": False, "error": "not a git repository"}
    seen, names = set(), []
    for r in (refs or []):
        n = str(r or "").strip()
        if n and n not in seen:
            seen.add(n)
            names.append(n)
    if len(names) < 2:
        return {"ok": False, "error": "pick at least two refs to compare"}
    b = str(base or "").strip() or str((tip(real) or {}).get("branch") or "")
    base_sha = _rev(real, b) if b else None
    sides, unknown = [], []
    for n in names:
        sha = _rev(real, n)
        if not sha:
            unknown.append(n)
            continue
        ahead = behind = None
        if base_sha:
            ahead, behind = _ahead_behind(real, base_sha, sha)
        sides.append({"ref": n, "sha": sha, "short": sha[:7],
                      "ahead": ahead, "behind": behind})
    if len(sides) < 2:
        return {"ok": False, "base": b, "unknown": unknown,
                "error": "fewer than two refs could be resolved"}
    pairs = []
    for i in range(len(sides)):
        for j in range(i + 1, len(sides)):
            x, y = sides[i], sides[j]
            if x["sha"] == y["sha"]:
                pairs.append({"a": x["ref"], "b": y["ref"], "same": True,
                              "ahead": 0, "behind": 0, "files": [], "truncated": False})
                continue
            ahead, behind = _ahead_behind(real, x["sha"], y["sha"])
            files, truncated = _diff_files(real, x["sha"], y["sha"], limit)
            if files is None:
                return {"ok": False, "error": "git diff failed"}
            pairs.append({"a": x["ref"], "b": y["ref"], "same": False,
                          "ahead": ahead, "behind": behind,
                          "files": files, "truncated": truncated})
    return {"ok": True, "repo": real, "base": b, "refs": sides,
            "pairs": pairs, "unknown": unknown}


# ------------------------------------------------------------- commit review
# GitLens' "Review Changes", over a commit SELECTION: the operator ctrl/shift-clicks
# commits in the graph, the panel reviews the RANGE they span and lists findings,
# and any finding can be handed to a coding agent ("Address with agent").
# This engine is DETERMINISTIC — no model, no network: it reads the diff of the
# range and applies a small, explicit rule set, so a review costs nothing, always
# answers the same, and can be pinned by a test. Findings are DATA (severity, file,
# line, message, snippet); drawing them and addressing them is the panel's job.

MAX_REVIEW_LINES = 4000  # a diff larger than this is reviewed up to the cap

# (id, severity, compiled pattern, message) — matched against ADDED lines.
_RULES = (
    ("conflict-marker", "critical", re.compile(r"^(<{7}|={7}|>{7})( |$)"),
     "a merge conflict marker was committed"),
    ("private-key", "critical",
     re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"),
     "a private key block was added"),
    ("aws-access-key", "critical", re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
     "an AWS access key id was added"),
    ("secret-assign", "critical",
     re.compile(r"""(?i)\b(?:api[_-]?key|secret|token|passwd|password|access[_-]?key)\b\s*[:=]\s*['"][^'"\s]{12,}['"]"""),
     "a hard-coded credential was added"),
    ("debug-breakpoint", "warning",
     re.compile(r"(?<![.\w])(?:pdb\.set_trace\(|breakpoint\(\)|debugger;)"),
     "a debug breakpoint was left in"),
    ("debug-print", "warning", re.compile(r"(?<![\w.])console\.log\("),
     "a console.log debug statement was added"),
    ("todo-fixme", "suggestion", re.compile(r"(?i)\b(?:TODO|FIXME|XXX|HACK)\b"),
     "an unresolved TODO/FIXME marker was added"),
)
# A committed file that usually holds secrets.
_SECRET_PATHS = re.compile(r"(?i)(^|/)(\.env(\..*)?|id_rsa|id_dsa|id_ecdsa|id_ed25519)$"
                           r"|\.(pem|key|p12|pfx)$")
# A test file — a source change with no test touched gets a scope-level finding.
# A documentation file is NOT source for that rule: a docs-only change
# (markdown/rST, a docs/ tree, a README/CHANGELOG-style file) must not draw it.
_DOC_HINT = re.compile(r"(?i)(^|/)docs?/|(^|/)(readme|changelog|contributing|"
                       r"license|notice)(\.[^/]*)?$|\.(md|markdown|rst|adoc)$")
_TEST_HINT = re.compile(r"(?i)(^|/)(tests?|spec|__tests__)/"
                        r"|(^|/)test_[^/]+\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$")
# 2026-12-04 (operator: *"perché c'è review? a che serve? solo AI review fa davvero
# qualcosa"*): a CLEAN rule review used to answer "no findings", which is
# indistinguishable from "nothing ran". Every rule therefore carries the short name
# the panel prints, and `review()` returns the full checklist with its hit count —
# so "10 of 10 checks clean" is evidence, never silence.
_RULE_LABELS = {
    "conflict-marker": "merge conflict markers",
    "private-key": "private key blocks",
    "aws-access-key": "AWS access key ids",
    "secret-assign": "hard-coded credentials",
    "debug-breakpoint": "debug breakpoints",
    "debug-print": "console.log statements",
    "todo-fixme": "TODO/FIXME markers",
    "secret-file": "secret-holding files",
    "no-test-touch": "source change without a test",
    "large-change": "change size",
}


def _commit_meta(repo, sha):
    # 2026-12-06 (GitLens parity: its review groups the checklist under each commit
    # with the commit's own description). `%b` is the message body; it is carried as
    # prose so the panel can print it under the subject, bounded so a huge message
    # cannot bloat the answer.
    r = _run(repo, ["show", "-s", "--format=%H%x1f%h%x1f%ct%x1f%an%x1f%s%x1f%b", sha])
    if not r["ok"] or not (r["out"] or "").strip():
        return None
    parts = (r["out"].strip().split("\x1f") + [""] * 6)[:6]
    return {"sha": parts[0], "short": parts[1], "ct": _int(parts[2], 0),
            "author": parts[3], "subject": parts[4], "body": parts[5].strip()[:600]}


def _parents(repo, sha):
    r = _run(repo, ["rev-list", "--parents", "-n", "1", sha])
    bits = (r["out"] or "").split() if r["ok"] else []
    return bits[1:]


def _added_lines(repo, base, tip):
    """`[(path, line, text)]` — the lines a range ADDS (unified diff, zero context)."""
    if base:
        r = _run(repo, ["-c", "core.quotepath=false", "diff", "--no-color", "-U0",
                        "--no-renames", base, tip])
    else:
        r = _run(repo, ["-c", "core.quotepath=false", "show", "--no-color", "-U0",
                        "--format=", "--no-renames", tip])
    if not r["ok"]:
        return []
    out, path, newno = [], "", 0
    for line in (r["out"] or "").splitlines():
        if line.startswith("+++ "):
            p = line[4:].strip()
            path = "" if p == "/dev/null" else (p[2:] if p[:2] in ("a/", "b/") else p)
            continue
        if line.startswith("--- "):
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            newno = _int(m.group(1), 0) if m else 0
            continue
        if path and line.startswith("+") and not line.startswith("+++"):
            out.append((path, newno, line[1:]))
            newno += 1
            if len(out) >= MAX_REVIEW_LINES:
                break
    return out


def _removed_lines(repo, base, tip):
    """`[(path, line, text)]` — the lines a range REMOVES (unified diff, zero context).

    The deterministic rules run on ADDED lines only; removed lines exist so the
    AI reviewer can SEE deletions (a dropped validation, guard or test), via
    the summary `_review_prompt` builds from this list.
    """
    if base:
        r = _run(repo, ["-c", "core.quotepath=false", "diff", "--no-color", "-U0",
                        "--no-renames", base, tip])
    else:
        r = _run(repo, ["-c", "core.quotepath=false", "show", "--no-color", "-U0",
                        "--format=", "--no-renames", tip])
    if not r["ok"]:
        return []
    out, path, oldno = [], "", 0
    for line in (r["out"] or "").splitlines():
        if line.startswith("--- "):
            p = line[4:].strip()
            path = "" if p == "/dev/null" else (p[2:] if p[:2] in ("a/", "b/") else p)
            continue
        if line.startswith("+++ "):
            continue
        if line.startswith("@@"):
            m = re.search(r"\-(\d+)", line)
            oldno = _int(m.group(1), 0) if m else 0
            continue
        if path and line.startswith("-") and not line.startswith("---"):
            out.append((path, oldno, line[1:]))
            oldno += 1
            if len(out) >= MAX_REVIEW_LINES:
                break
    return out


def _working_removed(repo):
    """`[(path, line, text)]` the UNCOMMITTED working tree REMOVES vs HEAD."""
    out = []
    r = _run(repo, ["-c", "core.quotepath=false", "diff", "HEAD", "--no-color", "-U0",
                    "--no-renames"])
    path, oldno = "", 0
    if r["ok"]:
        for line in (r["out"] or "").splitlines():
            if line.startswith("--- "):
                p = line[4:].strip()
                path = "" if p == "/dev/null" else (p[2:] if p[:2] in ("a/", "b/") else p)
                continue
            if line.startswith("+++ "):
                continue
            if line.startswith("@@"):
                m = re.search(r"\-(\d+)", line)
                oldno = _int(m.group(1), 0) if m else 0
                continue
            if path and line.startswith("-") and not line.startswith("---"):
                out.append((path, oldno, line[1:]))
                oldno += 1
                if len(out) >= MAX_REVIEW_LINES:
                    break
    return out


def _norm_finding(message):
    """Normalised finding message for rule/AI dedupe: lowercase, punctuation
    and whitespace collapsed — `An unresolved TODO marker was added!` and
    `an unresolved todo marker was added` are the same finding."""
    return re.sub(r"[^a-z0-9]+", " ", str(message or "").lower()).strip()


def _range_files(repo, base, tip):
    """The files a range changes, with numstat + status letters (or `show` at root)."""
    def run(kind, extra):
        if base:
            return _run(repo, ["-c", "core.quotepath=false", "diff", kind,
                               "--no-renames"] + extra + [base, tip])
        return _run(repo, ["-c", "core.quotepath=false", "show", kind, "--no-renames",
                           "--format="] + extra + [tip])

    counts, status = run("--numstat", []), run("--name-status", [])
    letters = {}
    if status["ok"]:
        for line in status["out"].splitlines():
            bits = line.split("\t")
            if len(bits) >= 2:
                letters[bits[-1]] = (bits[0] or "M")[:1]
    files = []
    if counts["ok"]:
        for line in counts["out"].splitlines():
            bits = line.split("\t")
            if len(bits) < 3:
                continue
            add, dele, path = bits[0], bits[1], bits[2]
            files.append({"path": path, "status": letters.get(path, "M"),
                          "add": _int(add, 0), "del": _int(dele, 0),
                          "binary": add == "-" or dele == "-"})
    return files


def _files_by_commit(repo, base, tip):
    """`{sha: [{path, status, add, del, binary}]}` for a LINEAR range.

    GitLens' review groups the checklist under each commit, each with its own file
    list and counts. Native per-commit `diff` calls would cost two subprocesses per
    commit (140 for a 70-commit range); `git log --numstat` and `--name-status`
    answer every commit in ONE call each, so the grouping stays cheap.
    A merge commit carries no entries (git shows no diff for a merge without `-m`);
    its changes belong to the commits it brought in, which is what the reader wants.
    """
    def log(kind):
        r = _run(repo, ["-c", "core.quotepath=false", "log", "--no-renames",
                        "--format=%x1e%H", kind, base + ".." + tip])
        return (r["out"] or "") if r["ok"] else ""

    # `split("\n")`, never `splitlines()`: Python's `splitlines()` ALSO splits on
    # `\x1e` (it is a Unicode line boundary), which would eat the record separator
    # and leave every commit with no files.
    counts, cur = {}, None
    for line in log("--numstat").split("\n"):
        if line.startswith("\x1e"):
            cur = line[1:].strip()
            counts[cur] = {}
            continue
        bits = line.split("\t")
        if cur and len(bits) >= 3:
            add, dele, path = bits[0], bits[1], bits[2]
            counts[cur][path] = {"add": _int(add, 0), "del": _int(dele, 0),
                                 "binary": add == "-" or dele == "-"}
    letters, cur = {}, None
    for line in log("--name-status").split("\n"):
        if line.startswith("\x1e"):
            cur = line[1:].strip()
            continue
        bits = line.split("\t")
        if cur and len(bits) >= 2:
            letters.setdefault(cur, {})[bits[-1]] = (bits[0] or "M")[:1]
    out = {}
    for sha, paths in counts.items():
        out[sha] = [dict(path=p, status=letters.get(sha, {}).get(p, "M"), **v)
                    for p, v in sorted(paths.items())]
    return out


def _rule_engine(added, files):
    """The deterministic findings for a change (added lines + file list).

    Shared by the commit review (`review`) and the WORKING-TREE review
    (`review_working`): one rule set, one anatomy — a rule finding is plain data
    (severity/path/line/message/snippet) the panel and an agent both read.
    """
    findings, seen = [], set()
    for path, line, text in added:
        for rid, sev, pat, msg in _RULES:
            if not pat.search(text) or (rid, path, line) in seen:
                continue
            seen.add((rid, path, line))
            findings.append({"id": "%s:%s:%d" % (rid, path, line), "rule": rid,
                             "severity": sev, "path": path, "line": line,
                             "message": msg, "snippet": text.strip()[:200]})
    for f in files:
        if f.get("status") != "D" and _SECRET_PATHS.search(f["path"]):
            findings.append({"id": "secret-file:" + f["path"], "rule": "secret-file",
                             "severity": "critical", "path": f["path"], "line": 0,
                             "message": "a file that usually holds secrets was added "
                                        "or changed", "snippet": f["path"]})
    src = [f for f in files if not f.get("is_test") and not f["path"].startswith(".")
           and not _DOC_HINT.search(f["path"])]
    if src and not any(f.get("is_test") for f in files):
        findings.append({"id": "no-test-touch", "rule": "no-test-touch",
                         "severity": "suggestion", "path": "", "line": 0,
                         "message": "source changed but no test file was touched",
                         "snippet": "%d source file(s)" % len(src)})
    total_add = sum(f.get("add", 0) for f in files)
    total_del = sum(f.get("del", 0) for f in files)
    if len(files) > 40 or (total_add + total_del) > 1500:
        findings.append({"id": "large-change", "rule": "large-change",
                         "severity": "suggestion", "path": "", "line": 0,
                         "message": "this is a large change — review it in focused "
                                    "batches",
                         "snippet": "%d files, +%d/−%d" % (len(files), total_add, total_del)})
    rank = {"critical": 0, "warning": 1, "suggestion": 2}
    findings.sort(key=lambda x: (rank.get(x["severity"], 9), x["path"], x["line"]))
    return findings


def _working_added(repo):
    """`[(path, line, text)]` the UNCOMMITTED working tree ADDS (tracked + untracked)."""
    out = []
    r = _run(repo, ["-c", "core.quotepath=false", "diff", "HEAD", "--no-color", "-U0",
                    "--no-renames"])
    path, newno = "", 0
    if r["ok"]:
        for line in (r["out"] or "").splitlines():
            if line.startswith("+++ "):
                p = line[4:].strip()
                path = "" if p == "/dev/null" else (p[2:] if p[:2] in ("a/", "b/") else p)
                continue
            if line.startswith("--- "):
                continue
            if line.startswith("@@"):
                m = re.search(r"\+(\d+)", line)
                newno = _int(m.group(1), 0) if m else 0
                continue
            if path and line.startswith("+") and not line.startswith("+++"):
                out.append((path, newno, line[1:]))
                newno += 1
                if len(out) >= MAX_REVIEW_LINES:
                    break
    # Untracked files never appear in `diff HEAD`: every line is "added".
    st = status(repo)
    for row in (st.get("untracked") if st.get("ok") else None) or []:
        p = row.get("path") or ""
        if not p:
            continue
        try:
            with open(os.path.join(repo, p), "r", encoding="utf-8", errors="replace") as fh:
                for i, ln in enumerate(fh, 1):
                    out.append((p, i, ln.rstrip("\n")))
                    if len(out) >= MAX_REVIEW_LINES:
                        return out
        except OSError:
            continue
    return out


def _working_files(repo):
    """The uncommitted files (staged+unstaged+untracked+conflicted), deduped."""
    st = status(repo)
    if not st.get("ok"):
        return []
    files, by_path = [], {}
    for key in ("staged", "unstaged", "untracked", "conflicted"):
        for row in st.get(key) or []:
            p = row.get("path") or ""
            if not p:
                continue
            cur = by_path.get(p)
            if cur:
                cur["add"] = max(cur.get("add", 0), row.get("add", 0) or 0)
                cur["del"] = max(cur.get("del", 0), row.get("del", 0) or 0)
                continue
            cur = {"path": p, "status": row.get("status") or "M",
                   "add": row.get("add", 0) or 0, "del": row.get("del", 0) or 0}
            by_path[p] = cur
            files.append(cur)
    # Untracked: count the lines as additions (never 0) so the summary is honest.
    for row in st.get("untracked") or []:
        p = row.get("path") or ""
        f = by_path.get(p)
        if f is not None and not f["add"]:
            try:
                with open(os.path.join(repo, p), "r", encoding="utf-8",
                          errors="replace") as fh:
                    f["add"] = sum(1 for _ in fh)
            except OSError:
                pass
    for f in files:
        f["is_test"] = bool(_TEST_HINT.search(f["path"]))
    files.sort(key=lambda f: f["path"])
    return files


def review_working(repo):
    """Review the UNCOMMITTED working changes exactly like a commit selection.

    GitLens makes the working changes reviewable with the same checklist, findings
    and Orient the commits get. This returns the SAME shape as `review()` with one
    synthetic commit ("WIP" / "Uncommitted working changes") so the whole panel —
    viewed marks, filter, review bar, Orient, Review Diff — works unchanged.
    """
    real = os.path.realpath(str(repo or ""))
    if not real or not os.path.isdir(real) or not toplevel(real):
        return {"ok": False, "error": "not a git repository"}
    files = _working_files(real)
    if not files:
        return {"ok": True, "repo": real, "working": True, "linear": True,
                "scope": {"base": "", "tip": "WORKING", "range": "working tree"},
                "commits": [], "files": [], "findings": [], "checks": [],
                "summary": {"critical": 0, "warning": 0, "suggestion": 0,
                            "files": 0, "commits": 0, "add": 0, "del": 0}}
    added = _working_added(real)
    findings = _rule_engine(added, files)
    by_finding_path = {}
    for f in findings:
        p = f.get("path") or ""
        if p:
            by_finding_path[p] = by_finding_path.get(p, 0) + 1
    for f in files:
        f["findings"] = by_finding_path.get(f["path"], 0)
    hits = {}
    for f in findings:
        rid = f.get("rule") or ""
        hits[rid] = hits.get(rid, 0) + 1
    checks = [{"id": rid, "label": _RULE_LABELS.get(rid, rid), "hits": hits.get(rid, 0)}
              for rid in _RULE_LABELS]
    total_add = sum(f.get("add", 0) for f in files)
    total_del = sum(f.get("del", 0) for f in files)
    wip = {"sha": "", "short": "WIP", "ct": 0, "author": "",
           "subject": "Uncommitted working changes", "body": "",
           "files": files, "findings": sum(f.get("findings", 0) for f in files)}
    return {"ok": True, "repo": real, "working": True, "linear": True,
            "scope": {"base": "", "tip": "WORKING", "range": "working tree"},
            "commits": [wip], "files": files, "findings": findings, "checks": checks,
            "summary": {"critical": sum(1 for f in findings if f["severity"] == "critical"),
                        "warning": sum(1 for f in findings if f["severity"] == "warning"),
                        "suggestion": sum(1 for f in findings if f["severity"] == "suggestion"),
                        "files": len(files), "commits": 1,
                        "add": total_add, "del": total_del}}


def review(repo, shas):
    """Review a commit SELECTION and answer findings (deterministic).

    The selection spans a RANGE: its newest commit is the tip, its OLDEST commit's
    first parent is the base. When the selection is linear on one history that
    range is reviewed as one diff; when it spans a merge, each commit is reviewed
    on its own and the findings are the union — never a silent truncation.

    The answer carries `scope`, `commits`, `files`, `findings` and a `summary`, so
    the panel draws a checklist plus a findings pane; every finding is plain data
    (`severity`, `path`, `line`, `message`, `snippet`) that can be handed to an
    agent. Nothing is written and no model is called.
    """
    real = os.path.realpath(str(repo or ""))
    if not real or not os.path.isdir(real) or not toplevel(real):
        return {"ok": False, "error": "not a git repository"}
    shas = [s.strip() for s in (shas or [])
            if s and re.fullmatch(r"[0-9a-fA-F]{4,64}", s.strip())]
    if not shas:
        return {"ok": False, "error": "select at least one commit to review"}
    metas = [m for m in (_commit_meta(real, s) for s in shas) if m]
    if not metas:
        return {"ok": False, "error": "no commit could be read from the selection"}
    # Order the selection by ANCESTRY, never by timestamp: several commits made in
    # the same second share a committer time, so a timestamp sort picked the wrong
    # "oldest" and silently turned a linear range into a per-commit union (11d0df93d949).
    # `rev-list --topo-order` lists the selection's reachable history children-first;
    # filtering to the selection gives newest → oldest regardless of clock ties.
    sel = {m["sha"] for m in metas}
    rv = _run(real, ["rev-list", "--topo-order"] + [m["sha"] for m in metas])
    topo = [s for s in (rv["out"] or "").split() if s in sel] if rv["ok"] else []
    by_sha = {m["sha"]: m for m in metas}
    metas = [by_sha[s] for s in (topo or [m["sha"] for m in metas]) if s in by_sha]
    tip = metas[0]["sha"]
    parents = _parents(real, metas[-1]["sha"])
    base = parents[0] if parents else None
    linear = False
    if base:
        rg = _run(real, ["rev-list", "--topo-order", base + ".." + tip])
        linear = bool(rg["ok"]) and sel.issubset(set((rg["out"] or "").split()))
        if not linear:
            base = None
    per_commit = {}
    if linear:
        # `-z` separates commits with NUL: the message BODY is prose and may hold
        # newlines, so a line-oriented parse would invent empty commits.
        r = _run(real, ["-c", "core.quotepath=false", "log", "--no-color", "-z",
                        "--format=%H%x1f%h%x1f%ct%x1f%an%x1f%s%x1f%b", base + ".." + tip])
        commits = []
        for block in (r["out"] or "").split("\x00"):
            block = block.strip("\n")
            if not block:
                continue
            parts = (block.split("\x1f") + [""] * 6)[:6]
            commits.append({"sha": parts[0], "short": parts[1],
                            "ct": _int(parts[2], 0), "author": parts[3],
                            "subject": parts[4], "body": parts[5].strip()[:600]})
        commits = commits or list(metas)
        added = _added_lines(real, base, tip)
        files = _range_files(real, base, tip)
        per_commit = _files_by_commit(real, base, tip)
    else:
        commits = list(metas)
        added, files, by_path = [], [], {}
        for m in metas:
            ps = _parents(real, m["sha"])
            b0 = ps[0] if ps else None
            added.extend(_added_lines(real, b0, m["sha"]))
            cfiles = _range_files(real, b0, m["sha"])
            per_commit[m["sha"]] = cfiles
            for f in cfiles:
                cur = by_path.get(f["path"])
                if cur:
                    cur["add"] += f["add"]
                    cur["del"] += f["del"]
                else:
                    f = dict(f)
                    by_path[f["path"]] = f
                    files.append(f)
    for f in files:
        f["is_test"] = bool(_TEST_HINT.search(f["path"]))
    findings = _rule_engine(added, files)
    # The summary totals travel with the review (the panel prints "+N/−M").
    total_add = sum(f.get("add", 0) for f in files)
    total_del = sum(f.get("del", 0) for f in files)
    # ── the GitLens checklist: a finding belongs to a FILE and each commit carries
    # its own file list, so the panel groups by commit and prints a count per file.
    # A path changed by several commits belongs to the NEWEST one (the review reads
    # newest → oldest); the range-level list still keeps every finding.
    by_finding_path = {}
    for f in findings:
        p = f.get("path") or ""
        if p:
            by_finding_path[p] = by_finding_path.get(p, 0) + 1
    owners = {}
    for c in commits:
        for f in per_commit.get(c.get("sha")) or []:
            owners.setdefault(f["path"], c.get("sha"))
    for c in commits:
        cfiles = per_commit.get(c.get("sha")) or []
        for f in cfiles:
            f["findings"] = (by_finding_path.get(f["path"], 0)
                             if owners.get(f["path"]) == c.get("sha") else 0)
        c["files"] = cfiles
        c["findings"] = sum(f.get("findings", 0) for f in cfiles)
    for f in files:
        f["findings"] = by_finding_path.get(f["path"], 0)
    # The checklist the panel prints: every check that RAN, with how many findings it
    # produced (0 = it looked and found nothing). A clean review is therefore stated
    # as a result, never as an empty pane.
    hits = {}
    for f in findings:
        rid = f.get("rule") or ""
        hits[rid] = hits.get(rid, 0) + 1
    checks = [{"id": rid, "label": _RULE_LABELS.get(rid, rid), "hits": hits.get(rid, 0)}
              for rid in _RULE_LABELS]
    return {"ok": True, "repo": real, "linear": linear,
            "scope": {"base": base or "", "tip": tip,
                      "range": ((base[:7] + ".." if base else "") + tip[:7])},
            "commits": commits, "files": files, "findings": findings,
            "checks": checks,
            "summary": {"critical": sum(1 for f in findings if f["severity"] == "critical"),
                        "warning": sum(1 for f in findings if f["severity"] == "warning"),
                        "suggestion": sum(1 for f in findings if f["severity"] == "suggestion"),
                        "files": len(files), "commits": len(commits),
                        "add": total_add, "del": total_del}}


# ── The LLM-guided review — GitLens' "Review Diff" (2026-12-04) ──────────────
# `review()` above is deterministic and free; it catches the mechanical slips (a
# leaked key, a committed conflict marker). A second reader that REASONS about
# the diff is a different tool, and Longrun already owns the seam for it — the
# `reviewer` role in `config/routing.yaml` behind `util.improve.single_shot`, so
# the reviewer is never the model that produced the change (E-1, `74cf68917061`) and it
# runs on the cheap GLM tier the operator pinned. One call, one JSON answer: an
# OVERVIEW and findings grouped into FOCUS AREAS, every finding a row of the SAME
# shape as a rule finding (severity/path/line/message/snippet), plus a
# `suggestion` — so the panel draws rule and AI findings with one anatomy and can
# hand either to an agent.
AI_REVIEW_MAX_LINES = 1600      # added lines handed to the model (bounded prompt)

_REVIEW_SYSTEM = (
    "You are a senior code reviewer. You read a git DIFF — the ADDED lines "
    "are shown, each numbered, plus a summary of the REMOVED lines — and "
    "report what is wrong with it.\n"
    "Review the FULL spectrum, not security alone: correctness and logic, "
    "security, architecture and harmony with the existing codebase, test "
    "quality and coverage, documentation accuracy and truthfulness, "
    "performance, maintainability, and dead code.\n"
    "Also judge persistence semantics: when a change writes a merged or "
    "effective config back to disk, check whether the first save snapshots "
    "shipped/example/default values into the live file (freezing them against "
    "future shipped updates), whether a partial save can truncate keys the "
    "caller did not render, and whether the write merges with the live file "
    "or overwrites it verbatim.\n"
    "Also judge string-derivation fragility in UI code: when display text is "
    "derived by splitting, truncating or re-punctuating strings, check for "
    "breakage on abbreviations, missing delimiters, or text that already ends "
    "with the delimiter; prefer a dedicated short field or a safer split.\n"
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
    "Prefer CORRECTNESS, SECURITY and BUGS "
    "over style. severity: critical = corrupts/breaks/leaks; warning = a real bug "
    "or risk; suggestion = an improvement. Use the real path and the added-line "
    "number shown. Never invent a file. If the diff is clean, answer "
    '{"overview": "<what it does>", "focus_areas": []}.'
)



def _review_diff_union(real, commits):
    """The added lines over a NON-linear selection: reviewed per commit, unioned."""
    out = []
    for m in commits or []:
        ps = _parents(real, m["sha"])
        out.extend(_added_lines(real, ps[0] if ps else None, m["sha"]))
    return out






def _review_prompt(base, added, instructions, removed=None):
    """The user message: scope, commits, files, the numbered added lines, a
    summary of the REMOVED lines, and any operator instructions. Text only —
    the model never gets a path it can run. The deterministic rules run on
    ADDED lines only; removed lines are shown so the AI reviewer can judge
    deletions (a dropped validation, guard or test) itself."""
    s = base.get("scope") or {}
    lines = ["Review this change.", "", "Range: " + (s.get("range") or ""), "", "Commits:"]
    for c in (base.get("commits") or [])[:60]:
        lines.append("- %s %s" % (c.get("short", "")[:8], c.get("subject", "")))
    lines += ["", "Files:"]
    for f in (base.get("files") or [])[:200]:
        lines.append("- [%s] %s (+%d/-%d)" % (f.get("status", "M"), f.get("path", ""),
                                              f.get("add", 0), f.get("del", 0)))
    lines += ["", "Added lines (path:line<TAB>text):"]
    for path, line, text in (added or [])[:AI_REVIEW_MAX_LINES]:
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
    lines += messages_block(
        instructions,
        "Extra instructions from the operator — apply EVERY one of these:")
    return "\n".join(lines)










def review_ai(repo, shas, instructions=None, model=None, timeout=180, working=False):
    """Review a selection with the LLM reviewer, ON TOP of the rule engine.

    Runs `review()` first (free, instant, deterministic) and then one
    `single_shot` call on the `reviewer` role. The answer is the rule findings
    merged with the model's, every row tagged `source` (`rule`|`ai`) and, for an
    AI row, its `focus` area — plus the model's `overview` and the `focus_areas`
    tree the panel groups by. `model` overrides the role pin (the panel shows the
    one used). A model failure is never fatal: the rule findings still answer,
    with `ai_error` explaining the miss. The call is given the router's full
    output ceiling so a reasoning reviewer cannot starve its own JSON, and an
    unparseable answer is retried ONCE with a stricter nudge — so neither an
    empty nor a transient formatting miss reads as "no AI findings".
    """
    base = review_working(repo) if working else review(repo, shas)
    if not base.get("ok"):
        return base
    real = base["repo"]
    scope = base.get("scope") or {}
    linear = bool(base.get("linear"))
    base_sha = (scope.get("base") or None) or None
    if working:
        added = _working_added(real)
        removed = _working_removed(real)
    elif linear:
        added = _added_lines(real, base_sha, scope.get("tip"))
        removed = _removed_lines(real, base_sha, scope.get("tip"))
    else:
        added = _review_diff_union(real, base.get("commits"))
        removed = []
        for _m in base.get("commits") or []:
            _ps = _parents(real, _m["sha"])
            removed.extend(_removed_lines(real, _ps[0] if _ps else None, _m["sha"]))
    # ONE reviewer call (the headroom + retry rules live in `ask_reviewer`). The
    # `reviewer` tier is a reasoning model: a low output cap made 3/4 calls
    # reasoning-only and the AI half of the review silently vanished (measured
    # 2026-12-04 on the real 1376-line selection), so the full ceiling is used.
    _obj, used, ai_error = ask_reviewer(
        _REVIEW_SYSTEM, _review_prompt(base, added, instructions, removed),
        model=model, timeout=timeout)
    overview, areas = findings_from_json(_obj)
    if areas is None:
        overview, areas = "", []
    findings = [dict(f, source="rule") for f in (base.get("findings") or [])]
    # Dedupe: an AI finding that duplicates a RULE finding (same path, same
    # message after normalisation) is dropped — the rule finding stays.
    _rule_keys = {(f.get("path") or "", _norm_finding(f.get("message")))
                  for f in findings}
    for ai, a in enumerate(areas):
        for k, f in enumerate(a["findings"]):
            if (f.get("path") or "", _norm_finding(f.get("message"))) in _rule_keys:
                continue
            findings.append(dict(f, id="ai:%d:%d" % (ai, k), rule="ai", source="ai"))
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(key=lambda x: (rank.get(x["severity"], 9), x.get("path") or "",
                                 x.get("line") or 0))
    return {"ok": True, "mode": "ai", "model": used, "overview": overview,
            "focus_areas": areas, "ai_error": ai_error, "repo": real, "linear": linear,
            "working": bool(working),
            "scope": base.get("scope"), "commits": base.get("commits"),
            "files": base.get("files"), "findings": findings,
            # The rule checklist travels with the AI answer too: it ran first, so the
            # panel can state both readers ("rule checks" + "AI"), never one alone.
            "checks": base.get("checks") or [],
            "summary": {"critical": sum(1 for f in findings if f["severity"] == "critical"),
                        "warning": sum(1 for f in findings if f["severity"] == "warning"),
                        "suggestion": sum(1 for f in findings if f["severity"] == "suggestion"),
                        "files": len(base.get("files") or []),
                        "commits": len(base.get("commits") or []),
                        "add": (base.get("summary") or {}).get("add", 0),
                        "del": (base.get("summary") or {}).get("del", 0)}}


# ── GitLens' "Orient": a READING PLAN for the review (2026-12-06) ─────────────
# The operator's screenshot shows an Orient button beside Review Diff and asked for
# it. It is NOT a layout toggle: GitLens asks the reviewer model for an order to
# read the files in — groups by concern, each with a summary and a one-line note
# per file — and the checklist follows that order until "Dismiss Plan". The plan
# only reorders the SAME files; viewed marks, exclusions and findings are untouched.
ORIENT_MAX_FILES = 300

_ORIENT_SYSTEM = (
    "You plan the READING ORDER of a code review. You are given the commits and "
    "the files of a change; you do not see the code.\n"
    "Answer ONLY with a JSON object, no prose and no code fences:\n"
    '{"overview": "<2-3 sentences: what the change does and how to approach it>",'
    ' "groups": [{"name": "<short concern>", "summary": "<one line: what this group '
    'changes and why it is read here>", "files": [{"path": "<exact path>", '
    '"note": "<one line: what to look for in this file>"}]}]}\n'
    "Rules: use ONLY the paths given. Put every file in exactly ONE group — no "
    "duplicates and no invented paths. Order the groups in reading order "
    "(foundations and dependencies first; tests next to the code they cover). "
    "2-6 groups. A file that does not fit may be left out; it is reported as not "
    "in the plan. Never invent a file."
)


def _orient_prompt(base, instructions):
    """The user message: scope, commits, files with their counts, instructions."""
    s = base.get("scope") or {}
    lines = ["Plan a reading order for this change.", "",
             "Range: " + (s.get("range") or ""), "", "Commits:"]
    for c in (base.get("commits") or [])[:60]:
        lines.append("- %s %s" % (c.get("short", "")[:8], c.get("subject", "")))
    lines += ["", "Files (path [status] +add/-del):"]
    for f in (base.get("files") or [])[:ORIENT_MAX_FILES]:
        lines.append("- [%s] %s (+%d/-%d)" % (f.get("status", "M"), f.get("path", ""),
                                              f.get("add", 0), f.get("del", 0)))
    lines += messages_block(
        instructions,
        "Extra instructions from the operator — apply EVERY one of these:")
    return "\n".join(lines)






def review_orient(repo, shas, instructions=None, model=None, timeout=180, working=False):
    """GitLens' "Orient": ONE model call that turns the file list into a reading plan.

    Runs `review()` first (so the plan is built from the SAME commits, files and
    rule findings the checklist shows), then asks the `reviewer` role for an
    overview and 2-6 ordered groups. The plan is DATA: a model miss sets
    `ai_error` and leaves `groups` empty, while the review itself stays valid.
    `working=True` plans the UNCOMMITTED working changes instead of a commit range.
    """
    base = review_working(repo) if working else review(repo, shas)
    if not base.get("ok"):
        return base
    files = base.get("files") or []
    if not files:
        return {"ok": True, "mode": "orient", "model": "", "overview": "",
                "groups": [], "unplaced": [],
                "ai_error": "this change touches no files to plan",
                "repo": base["repo"], "linear": base["linear"],
                "scope": base.get("scope"), "commits": base.get("commits"),
                "files": files, "findings": base.get("findings") or [],
                "checks": base.get("checks") or [], "summary": base.get("summary")}
    paths = [f["path"] for f in files]
    _obj, used, ai_error = ask_reviewer(
        _ORIENT_SYSTEM, _orient_prompt(base, instructions), model=model, timeout=timeout)
    overview, groups, unplaced = orient_from_json(_obj, paths)
    if groups is None:
        overview, groups, unplaced = "", [], paths
        if not ai_error:
            ai_error = "the planner did not return a usable reading plan"
    elif not groups:
        ai_error = "the planner did not place any file"
        unplaced = paths
    return {"ok": True, "mode": "orient", "model": used, "overview": overview or "",
            "groups": groups, "unplaced": unplaced, "ai_error": ai_error,
            "repo": base["repo"], "linear": base["linear"],
            "scope": base.get("scope"), "commits": base.get("commits"),
            "files": files, "findings": base.get("findings") or [],
            "checks": base.get("checks") or [], "summary": base.get("summary")}


# ── the operator's MESSAGE over a comparison (GitLens' instructions on Compare) ──
# GitLens lets an instructions box refine a Review Diff; the operator asked for the
# SAME over a comparison (*"il compare ha messaggio utente simile all user quindi può
# dare messaggio per raffinare analisi"*). This runs the DETERMINISTIC comparison
# first (free) and then ONE `reviewer` call that READS it — the ahead/behind of every
# ref and the files of every pair — with the operator's messages applied. The answer
# carries `overview` + `focus_areas` + `findings` in the SAME shape the review uses,
# so one anatomy draws both and either can be handed to a coding agent.
_COMPARE_SYSTEM = (
    "You compare git branches. You do NOT see the code — you are given, for a set of "
    "refs, how far each is ahead/behind a base branch, and for every PAIR the files "
    "that differ with their change counts.\n"
    "Answer ONLY with a JSON object, no prose and no code fences:\n"
    '{"overview": "<2-4 sentences: how the refs relate, what diverges, what looks '
    'risky to merge>",'
    ' "focus_areas": [{"name": "<short area, e.g. Overlap / Divergence / Risk>",'
    ' "findings": [{"severity": "critical|warning|suggestion",'
    ' "path": "<a file path exactly as shown, or empty>", "line": 0,'
    ' "message": "<one line: what to watch and why>",'
    ' "suggestion": "<one line: what to do>"}]}]}\n'
    "Rules: base every claim on the given numbers and file paths. A ref whose ahead "
    "and behind are both 0 relative to another is ALREADY integrated — say so, never "
    "call it pending work. Two refs editing the SAME file are a merge-overlap risk; a "
    "file only one side touches is safe. Never invent a file. If nothing stands out, "
    'answer {"overview": "<the relation>", "focus_areas": []}.'
)




def compare_ai(repo, refs=None, ref_a=None, ref_b=None, repo_b=None,
               instructions=None, model=None, timeout=180):
    """A comparison PLUS the operator's message (GitLens' instructions over Compare).

    Runs the DETERMINISTIC comparison first — `compare_refs` for 2+ named refs, or
    `compare` for two branches/checkouts — then ONE `reviewer` call that reads the
    ahead/behind and the pairwise file lists with the operator's messages applied.
    The answer is the comparison PLUS `overview`, `focus_areas` and `findings`, every
    row of the SAME shape a review finding uses. A model miss is DATA (`ai_error`); the
    comparison itself always answers.
    """
    repo = os.path.realpath(str(repo or ""))
    if not repo or not os.path.isdir(repo) or not toplevel(repo):
        return {"ok": False, "error": "not a git repository"}
    cmp = (compare_refs(repo, refs) if refs
           else compare(repo, repo_b or repo, ref_a=ref_a, ref_b=ref_b))
    if not cmp.get("ok"):
        return cmp
    _obj, used, ai_error = ask_reviewer(
        _COMPARE_SYSTEM, compare_prompt(cmp, instructions), model=model, timeout=timeout)
    overview, areas = findings_from_json(_obj)
    if areas is None:
        overview, areas = "", []
    findings = []
    for ai, ar in enumerate(areas):
        for k, f in enumerate(ar["findings"]):
            findings.append(dict(f, id="ai:%d:%d" % (ai, k), rule="ai", source="ai"))
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(key=lambda x: (rank.get(x["severity"], 9), x.get("path") or "",
                                 x.get("line") or 0))
    out = dict(cmp)
    out.update({"mode": "ai", "model": used, "overview": overview,
                "focus_areas": areas, "ai_error": ai_error, "findings": findings,
                "summary": {"critical": sum(1 for f in findings if f["severity"] == "critical"),
                            "warning": sum(1 for f in findings if f["severity"] == "warning"),
                            "suggestion": sum(1 for f in findings if f["severity"] == "suggestion"),
                            "findings": len(findings)}})
    return out


def branch_worktrees(repo):
    """`{branch: path}` for the LINKED worktrees only — the main tree is not an answer.

    git forbids one local branch in two working trees, so a branch named here can
    never be checked out in `repo`: the panel SHOWS that worktree instead. The
    map comes from git's own list (`worktrees`), never from a folder name.
    """
    main = os.path.realpath(repo)
    out = {}
    for w in worktrees(repo):
        p = w.get("path") or ""
        b = w.get("branch") or ""
        if not p or not b or os.path.realpath(p) == main:
            continue
        out[b] = os.path.realpath(p)
    return out


def worktree_root(repo):
    """Where a NEW worktree is created for `repo`.

    `$LONGRUN_GIT_WORKTREES_ROOT` wins (tests and another deployment set it);
    otherwise the per-user superpowers root, `~/.config/superpowers/worktrees/<repo>`
    — the same place the evolution controller already uses for this checkout, so a
    worktree created from the panel and one created by the agent sit together.
    """
    env = os.environ.get("LONGRUN_GIT_WORKTREES_ROOT")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    name = os.path.basename(os.path.realpath(repo).rstrip(os.sep)) or "repo"
    return os.path.join(os.path.expanduser("~"), ".config", "superpowers",
                        "worktrees", name)


def _slug(text):
    """A folder name derived from a branch: path-safe, never empty."""
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text or "")).strip("-.")
    return s or "worktree"


def worktree_add(repo, branch, path=None, create=None, base=None, session=""):
    """Create a LINKED worktree — TRAE's Repositories → Worktrees → Create Worktree.

    `branch` is the branch the new tree checks out. `create` is tri-state: `True`
    creates the branch from `base` (default HEAD), `False` requires an existing
    branch, `None` creates it only when it does not exist yet (one prompt for the
    operator, no second question). A branch another worktree already holds is NOT
    an error: the answer names that worktree (`code:'worktree'`), exactly like
    `switch`, so the panel selects it instead of showing a dead end.
    """
    n = _safe_branch(branch)
    if not n:
        return {"ok": False, "error": "invalid branch name: %s" % (branch,)}
    held = branch_worktrees(repo)
    if n in held:
        return {"ok": False, "code": "worktree", "worktree": held[n], "branch": n,
                "error": "branch %s is checked out in the worktree %s — the panel "
                         "selects that worktree instead" % (n, held[n])}
    if path:
        raw = str(path).strip()
        if not os.path.isabs(os.path.expanduser(raw)):
            return {"ok": False, "error": "the worktree path must be absolute: %s" % raw}
        dest = os.path.abspath(os.path.expanduser(raw))
    else:
        dest = os.path.join(worktree_root(repo), _slug(n))
    real = os.path.realpath(dest)
    for w in worktrees(repo):
        if os.path.realpath(w.get("path") or "") == real:
            return {"ok": False, "code": "worktree", "worktree": real, "branch": n,
                    "error": "the worktree %s already exists — the panel selects it" % real}
    if os.path.exists(dest) and not os.path.isdir(dest):
        return {"ok": False, "error": "that path exists and is not a folder: %s" % dest}
    if os.path.isdir(dest) and os.listdir(dest):
        return {"ok": False, "error": "that folder already exists and is not empty: %s" % dest}
    exists = _run(repo, ["rev-parse", "--verify", "--quiet", "refs/heads/" + n])["ok"]
    if create is True and exists:
        # 2026-12-29: branch already exists -> reuse it (add worktree on it
        # below via the `made` path), never a hard refusal spin.
        pass
    if create is False and not exists:
        return {"ok": False, "error": "branch %s does not exist" % n}
    made = not exists
    argv = ["worktree", "add", "-b", n, dest, _safe_branch(base) or "HEAD"] if made \
        else ["worktree", "add", dest, n]
    try:
        os.makedirs(os.path.dirname(dest) or dest, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": "cannot create the worktree folder: %s" % e}
    r = _run(repo, argv)
    if not r["ok"]:
        # A race with another caller: between the read and the add, the branch got
        # a worktree. git names it — the same answer as the branch-held check.
        m = _WT_HELD.search(r["err"] or "")
        if m:
            return {"ok": False, "code": "worktree", "worktree": m.group(1).strip(),
                    "branch": n,
                    "error": "branch %s is checked out in the worktree %s — the panel "
                             "selects that worktree instead" % (n, m.group(1).strip())}
        return {"ok": False, "error": r["err"] or "git worktree add failed"}
    # WHO opened this tree is data a path cannot carry: record it now, so the
    # ownership table answers owner + alive + orphan for an `agent` worktree too.
    owner_register(real, session)
    # 2026-12-31 (tool-efficiency): record the creating session's ACTIVE worktree, so
    # its RELATIVE paths resolve inside THIS tree (no `cd <worktree> &&` prefix).
    # A lazy import keeps the session store off this module's load path; an empty
    # session is a no-op, and recording never fails a worktree that was created.
    try:
        from longrun.memory import stores as _st
        _st.set_session_worktree(session, real)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "worktree": real, "branch": n, "created": made, "root": real}


def _linked_worktree(repo, path):
    """The realpath of a LINKED worktree of `repo` matching `path`, else "".

    The ONE resolver behind remove/lock/unlock: the main checkout is never an answer
    (it is not a worktree), and a path is admitted only when git's OWN `worktree list`
    names it — never a folder the browser supplied.
    """
    if not str(path or "").strip():
        return ""
    real = os.path.realpath(os.path.expanduser(str(path).strip()))
    if real == os.path.realpath(repo):
        return ""
    for w in worktrees(repo):
        if os.path.realpath(w.get("path") or "") == real:
            return real
    return ""


def worktree_remove(repo, path, force=False):
    """Remove a LINKED worktree folder — TRAE's Repositories → Worktrees → Remove.

    The main checkout is refused (it is not a worktree). A tree with uncommitted
    work is refused too unless `force=True`, and the answer says `dirty` so the
    panel asks BEFORE losing anything — git's own `remove` guard is the source.
    """
    real = _linked_worktree(repo, path)
    if not real:
        return {"ok": False, "error": "not a worktree of this repository: %s" % (path,)}
    r = _run(repo, ["worktree", "remove", "--force", real] if force
             else ["worktree", "remove", real])
    if not r["ok"]:
        err = (r["err"] or "").strip()
        low = err.lower()
        if not force and ("contains modified or untracked files" in low
                          or "is dirty" in low or "use --force" in low):
            return {"ok": False, "dirty": True,
                    "error": "the worktree %s has uncommitted changes — removing it "
                             "loses them (confirm to force)" % real}
        if "locked" in low:
            return {"ok": False, "locked": True,
                    "error": "the worktree %s is LOCKED — unlock it before removing" % real}
        return {"ok": False, "error": err or "git worktree remove failed"}
    owner_forget(real)              # the tree is gone: stop claiming an owner for it
    return _result(repo, {"ok": True, "worktree": real, "forced": bool(force)})


def worktree_lock(repo, path, reason=None):
    """Lock a LINKED worktree (GitLens' "Lock Worktree").

    A locked worktree is protected: `git worktree prune` and `remove` refuse it, so a
    tree another tool or a long-running agent drives survives a stray cleanup.
    """
    real = _linked_worktree(repo, path)
    if not real:
        return {"ok": False, "error": "not a worktree of this repository: %s" % (path,)}
    argv = ["worktree", "lock"]
    if reason:
        argv += ["--reason", str(reason)]
    argv.append(real)
    r = _run(repo, argv)
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git worktree lock failed"}
    return _result(repo, {"ok": True, "worktree": real, "locked": True,
                          "reason": str(reason or "")})


def worktree_unlock(repo, path):
    """Unlock a LINKED worktree (GitLens' "Unlock Worktree")."""
    real = _linked_worktree(repo, path)
    if not real:
        return {"ok": False, "error": "not a worktree of this repository: %s" % (path,)}
    r = _run(repo, ["worktree", "unlock", real])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git worktree unlock failed"}
    return _result(repo, {"ok": True, "worktree": real, "locked": False})


def worktree_prune(repo):
    """`git worktree prune` — drop the admin records of worktrees whose folder is gone.

    The mirror of GitLens' "Prune Worktrees": a deleted folder leaves a stale entry
    in `git worktree list`, and a branch it "held" stays falsely unavailable.
    """
    r = _run(repo, ["worktree", "prune", "--verbose"])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git worktree prune failed"}
    text = ((r["out"] or "") + (r["err"] or "")).strip()
    return _result(repo, {"ok": True, "pruned": [ln for ln in text.splitlines() if ln.strip()],
                          "out": text})


def fork(repo, base=None, branch=None, path=None, session=""):
    """FORK: a NEW branch off `base`, checked out in a NEW linked worktree.

    GitLens has no single "fork" verb; the operator asked for one (*"fare fork"*):
    take a point (a branch, tag or commit — default the current HEAD) and open an
    isolated copy of it under its own branch and folder, ready to edit, exactly like
    a self-evolution worktree. It IS `worktree_add(create=True, base=base)` with the
    new branch name and folder derived from `base` when they are not given.
    """
    ref = _safe_branch(base) or "HEAD"
    if not branch:
        stem = _slug(ref if ref != "HEAD" else (_head(repo)[0] or "head"))
        branch = "fork/" + stem
    return worktree_add(repo, branch, path=path, create=True, base=ref,
                        session=session)


def repos(workspace, max_depth=_REPO_SCAN_MAX_DEPTH, limit=_REPO_LIMIT):
    """Every repository the panel can show for this workspace, the main one first.

    Trae's Source Control lists a Repositories section because one workspace can
    hold several checkouts: the one the workspace lives in and the NESTED ones
    (`src/Matrix` has its own `.git`). Discovery is bounded (depth, skipped folders,
    a row cap) and every row carries the cheap `outline`, so the list says which
    repo has changes before the operator clicks.

    2026-12-04 (operator: *"if the workspace is set to a place only repositories of
    that place (and nested) can be showed, not the default longrun"*): the harness
    checkout is NOT a fallback row any more. The list is nothing but the workspace's
    own checkout, the repositories under it, and the linked worktrees of those — a
    workspace with no checkout answers an EMPTY list, and the panel says so. Listing
    an unrelated tree here showed another workspace's branch inside this one.
    """
    ws = os.path.realpath(str(workspace)) if workspace else ""
    found, seen = [], set()

    def add(path):
        root = toplevel(path)
        if not root:
            return
        real = os.path.realpath(root)
        if real in seen:
            return
        seen.add(real)
        found.append(real)

    # The checkout the workspace LIVES IN (the workspace itself or its enclosing
    # repository — opening a subfolder of a repo shows that repo, as TRAE does).
    add(ws)
    if ws and os.path.isdir(ws) and len(found) < limit:
        for dirpath, dirnames, _files in os.walk(ws):
            rel = os.path.relpath(dirpath, ws)
            depth = 0 if rel == "." else rel.count(os.sep) + 1
            dirnames[:] = sorted(d for d in dirnames if d not in _REPO_SKIP_DIRS)
            if dirpath != ws and os.path.isdir(os.path.join(dirpath, ".git")):
                add(dirpath)
                dirnames[:] = []       # a nested repo's own subtrees belong to it
            if depth + 1 >= max_depth:
                dirnames[:] = []
            if len(found) >= limit:
                break
    # 2026-12-03 (operator: *"if in source control pane i change the branch it tells
    # fatal is used by worktree … in trae that selection changes the whole graph"*):
    # the LINKED worktrees are rows too, exactly like TRAE's list. They live outside
    # the workspace (the evolution root), which the discovery scan above can never
    # reach, so they are read from `git worktree list` on each repository already in
    # the fence — and only from there, which is what keeps this an allow-set rather
    # than an arbitrary path the browser may name.
    wt_rows = []
    for root in list(found[:limit]):
        for w in worktrees(root):
            p = w.get("path") or ""
            real = os.path.realpath(p) if p else ""
            if not real or real in seen or w.get("bare") or w.get("prunable"):
                continue
            seen.add(real)
            # The main checkout this worktree belongs to: the panel draws the
            # worktree UNDER that repository (2026-12-04, operator: *"longrun repos
            # dovrebbe avere al disotto di lui i worktree afferenti a quella REPO"*).
            # `root` is the repo already in the list, so the row is never a path the
            # browser invented — the allow-set stays git's own `worktree list`.
            wt_rows.append({"path": real, "branch": w.get("branch") or "",
                            "head": w.get("head") or "", "parent": root,
                            "locked": bool(w.get("locked"))})
    rows = []
    for root in found[:limit]:
        info = outline(root)
        rows.append({"path": root, "name": os.path.basename(root.rstrip(os.sep)) or root,
                     "nested": bool(os.path.realpath(root) != os.path.realpath(ws)),
                     "workspace": ws, "branch": info.get("branch", ""),
                     "upstream": info.get("upstream", ""),
                     "ahead": info.get("ahead", 0), "behind": info.get("behind", 0),
                     "counts": info.get("counts", {}),
                     "changes": info.get("changes", 0),
                     "error": info.get("error") if not info.get("ok") else None})
    for w in wt_rows:
        info = outline(w["path"])
        rows.append({"path": w["path"],
                     "name": os.path.basename(w["path"].rstrip(os.sep)) or w["path"],
                     "nested": True, "worktree": True, "parent": w["parent"],
                     "locked": bool(w.get("locked")),
                     "branch": info.get("branch") or w["branch"],
                     "upstream": info.get("upstream", ""),
                     "ahead": info.get("ahead", 0), "behind": info.get("behind", 0),
                     "counts": info.get("counts", {}),
                     "changes": info.get("changes", 0),
                     "workspace": ws,
                     "error": info.get("error") if not info.get("ok") else None})
    return {"ok": True, "workspace": ws, "repos": rows}


# ---------------------------------------------------------------------- guard

def _safe_paths(root, paths):
    """`(relative_paths, error)` — the ONE gate every write passes.

    Refuses: no paths at all, absolute paths, any `..` segment, anything that
    resolves outside the repository (symlinks included) and anything inside
    `.git`. A single bad path refuses the whole call so a discard can never be
    half-applied.
    """
    if isinstance(paths, str):
        paths = [paths]
    if not isinstance(paths, (list, tuple)) or not paths:
        return None, "no paths given"
    real_root = os.path.realpath(root)
    out, seen = [], set()
    for raw in paths:
        p = str(raw or "").strip().replace("\\", "/")
        if not p:
            return None, "empty path"
        if p.startswith("/") or re.match(r"^[A-Za-z]:/", p):
            return None, "absolute path refused: %s" % p
        parts = [x for x in p.split("/") if x not in ("", ".")]
        if any(x == ".." for x in parts):
            return None, "path escapes the repository: %s" % p
        if any(x == ".git" for x in parts):
            return None, "the .git directory is not editable: %s" % p
        rel = "/".join(parts)
        if not rel:
            return None, "empty path"
        full = os.path.realpath(os.path.join(real_root, rel))
        if full != real_root and not full.startswith(real_root + os.sep):
            return None, "path escapes the repository: %s" % p
        if rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out, None


# --------------------------------------------------------------------- status

def _parse_branch(header):
    """`## main...origin/main [ahead 1, behind 2]` → branch/upstream/ahead/behind."""
    info = (header or "").strip()
    ahead = behind = 0
    m = re.search(r"\[(.+?)\]\s*$", info)
    if m:
        for bit in m.group(1).split(","):
            bit = bit.strip()
            if bit.startswith("ahead "):
                ahead = _int(bit[6:])
            elif bit.startswith("behind "):
                behind = _int(bit[7:])
        info = info[:m.start()].strip()
    detached = "no branch" in info or info == "HEAD"
    upstream = ""
    branch = info
    if not detached:
        if "..." in info:
            branch, upstream = info.split("...", 1)
        for prefix in ("No commits yet on ", "Initial commit on "):
            if branch.startswith(prefix):
                branch = branch[len(prefix):]
    else:
        branch = "HEAD"
    return branch.strip() or "HEAD", upstream.strip(), ahead, behind, detached


def _circle(repo, rng):
    """The commits inside one revision range (`@{u}..HEAD`), newest first.

    The panel lists the OUTGOING commits as rows, not just a count: a count says
    five things are unsynced and names none of them (the operator could not see
    what was waiting to be pushed). The list covers the WHOLE range: its length
    always reconciles with the ahead/behind count beside it. A capped list that
    silently disagrees with its own count is a defect (operator screenshot,
    2027-01-01: the header said 61 to sync, the list stopped at 50).
    """
    r = _run(repo, ["log", "--pretty=format:%H%x1f%h%x1f%s%x1f%an%x1f%aI", rng])
    if not r["ok"]:
        return []
    out = []
    for line in (r["out"] or "").splitlines():
        bits = line.split("\x1f")
        if len(bits) < 5:
            continue
        out.append({"sha": bits[0], "short": bits[1], "subject": bits[2],
                    "author": bits[3], "date": bits[4]})
    return out


def _numstat(repo, cached=False):
    """`{path: (add, del)}` for the working tree or the index."""
    argv = ["-c", "core.quotepath=false", "diff", "--numstat", "--no-renames"]
    if cached:
        argv.append("--cached")
    r = _run(repo, argv + ["--"])
    out = {}
    if not r["ok"]:
        return out
    for line in r["out"].splitlines():
        bits = line.split("\t")
        if len(bits) < 3:
            continue
        add, dele, path = bits[0], bits[1], bits[2]
        out[path] = (0 if add == "-" else _int(add), 0 if dele == "-" else _int(dele))
    return out


def status(repo):
    """Staged / unstaged / untracked / conflicted rows plus the branch header."""
    r = _run(repo, ["status", "--porcelain=v1", "-z", "--untracked-files=all",
                    "--branch"])
    if not r["ok"]:
        return {"ok": False, "is_repo": False, "root": repo,
                "error": r["err"] or "git status failed"}
    branch, upstream, ahead, behind, detached = "", "", 0, 0, False
    staged, unstaged, untracked, conflicted = [], [], [], []
    parts = (r["out"] or "").split("\0")
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if not entry:
            continue
        if entry.startswith("## "):
            branch, upstream, ahead, behind, detached = _parse_branch(entry[3:])
            continue
        xy = entry[:2].ljust(2)
        path = entry[3:] if len(entry) > 3 else ""
        if not path:
            continue
        x, y = xy[0], xy[1]
        row = {"path": path, "status": _CODES.get(y if x == " " else x, "M")}
        if x in ("R", "C") and i < len(parts):
            row["from"] = parts[i]
            i += 1
        if xy == "??":
            row["status"] = "U"
            untracked.append(row)
        elif xy == "!!":
            continue
        elif x == "U" or y == "U" or xy in ("AA", "DD"):
            row["status"] = "!"
            conflicted.append(row)
        else:
            if x != " ":
                staged.append(dict(row, status=_CODES.get(x, "M")))
            if y != " ":
                unstaged.append(dict(row, status=_CODES.get(y, "M")))
    _merge_counts(staged, _numstat(repo, cached=True))
    _merge_counts(unstaged, _numstat(repo))
    for rows in (staged, unstaged, untracked, conflicted):
        rows.sort(key=lambda row: row["path"])
        for row in rows:
            row.setdefault("add", 0)
            row.setdefault("del", 0)
    # The commits the remote does not have (and the ones it has that we do not):
    # the panel draws them as rows so "N to sync" is readable, never a bare count.
    outgoing, incoming, unpublished = [], [], False
    if not detached:
        if upstream:
            outgoing = _circle(repo, "@{u}..HEAD")
            incoming = _circle(repo, "HEAD..@{u}")
        else:
            head = _run(repo, ["rev-parse", "--verify", "--quiet", "HEAD"])
            unpublished = bool(head["ok"] and (head["out"] or "").strip())
    return {"ok": True, "is_repo": True, "root": repo, "branch": branch,
            "detached": detached, "upstream": upstream, "ahead": ahead, "behind": behind,
            "outgoing": outgoing, "incoming": incoming, "unpublished": unpublished,
            "staged": staged, "unstaged": unstaged, "untracked": untracked,
            "conflicted": conflicted,
            "counts": {"staged": len(staged), "unstaged": len(unstaged),
                       "untracked": len(untracked), "conflicted": len(conflicted)}}


def _merge_counts(rows, counts):
    for row in rows:
        hit = counts.get(row["path"]) or counts.get(row.get("from") or "")
        if hit:
            row["add"], row["del"] = hit


# ----------------------------------------------------------------------- diff

def _run_raw(repo, argv):
    """One git command, decoded WITHOUT newline translation. None when it fails.

    `_run` uses `text=True`, which folds `\\r\\n` into `\\n` — so a CRLF file and
    its LF twin read identical and an EOL-only change diffed as NOTHING (the
    operator clicked nine different files and saw the same unchanged line while
    `git diff --numstat` reported +1 −1). The diff path keeps every byte.
    """
    try:
        p = subprocess.run(["git", "-C", repo] + list(argv), capture_output=True,
                           timeout=_HARD_TIMEOUT, env=_git_env())
    except Exception:  # noqa: BLE001 — a broken git is data, not a crash
        return None
    if p.returncode != 0:
        return None
    return (p.stdout or b"").decode("utf-8", "replace")


def _blob(repo, spec):
    """The text of `HEAD:path` / `:path` / `<sha>:path`, or None when absent."""
    return _run_raw(repo, ["show", spec])


def _read(repo, path):
    full = os.path.join(repo, path)
    try:
        if os.path.getsize(full) > _MAX_TEXT:
            return None
        # newline="" keeps `\\r\\n` as it is on disk — see `_run_raw`.
        with open(full, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except OSError:
        return None


def _counts(rows):
    add = sum(1 for r in rows if r["t"] == "add" or (r["t"] == "chg" and r["r"]))
    dele = sum(1 for r in rows if r["t"] == "del" or (r["t"] == "chg" and r["l"]))
    return add, dele


def collapse_rows(rows, context=_HUNK_CONTEXT):
    """Fold long runs of unchanged lines into one `{t:"skip",n:k}` row.

    `edits.rows` emits EVERY line of the file, so a diff showed the whole file
    around a two-line change (operator: *"I see all the diff instead of specific
    diffs"*). A run of unchanged lines longer than `2*context+1` keeps its first
    and last `context` rows; the middle becomes ONE marker carrying how many
    lines it hides. Short runs are left untouched, so a small file reads exactly
    as before and the renderer contract (`{t,l,r}`) is unchanged — only an extra
    row kind (`skip`) appears. Public because the edit journal (`tools/edits.py`)
    folds the SAME way for the transcript's per-edit diff: one collapser.
    """
    out, i, n = [], 0, len(rows)
    while i < n:
        if rows[i]["t"] != "ctx":
            out.append(rows[i])
            i += 1
            continue
        j = i
        while j < n and rows[j]["t"] == "ctx":
            j += 1
        run = j - i
        if run > 2 * context + 1:
            out.extend(rows[i:i + context])
            out.append({"l": "", "r": "", "t": "skip", "n": run - 2 * context})
            out.extend(rows[j - context:j])
        else:
            out.extend(rows[i:j])
        i = j
    return out


def diff(repo, path=None, staged=False, sha=None, a=None, b=None):
    """Side-by-side rows for one file, in the shape `#diffView` already renders.

    `sha` answers "what did this commit change": with a `path` the rows compare
    the commit against its first parent; without one the answer is the commit's
    `files` list only (bounded — the reader picks a file).

    `a`/`b` answer "what differs between these two checkouts" (see `compare`):
    both are resolved to commits first, so no option-looking string reaches git.
    """
    if a or b:
        if not path:
            return {"ok": False, "error": "path required"}
        ra, rb = _rev(repo, a), _rev(repo, b)
        if not ra or not rb:
            return {"ok": False, "error": "bad revision: %s" % (a if not ra else b)}
        old = _blob(repo, "%s:%s" % (ra, path))
        new = _blob(repo, "%s:%s" % (rb, path))
        return _diff_payload(path, old, new)

    if sha:
        # The id arrives in a query string: reject anything that is not a commit
        # id BEFORE it reaches `git show` (an option-looking value would be
        # parsed as a flag even without a shell).
        if not re.fullmatch(r"[0-9a-fA-F]{4,40}", str(sha)):
            return {"ok": False, "error": "bad commit id: %s" % sha}
        files = _commit_files(repo, sha)
        if not path:
            return {"ok": True, "path": "", "staged": False, "sha": sha,
                    "files": files, "rows": [], "add": 0, "del": 0}
        old = _blob(repo, "%s^:%s" % (sha, path))
        new = _blob(repo, "%s:%s" % (sha, path))
        return _diff_payload(path, old, new, staged=False, sha=sha)

    if not path:
        return {"ok": False, "error": "path required"}
    if staged:
        old = _blob(repo, "HEAD:%s" % path)
        new = _blob(repo, ":%s" % path)
    else:
        old = _blob(repo, ":%s" % path)
        if old is None:
            old = _blob(repo, "HEAD:%s" % path)
        new = _read(repo, path)
    return _diff_payload(path, old, new, staged=bool(staged))


def _diff_payload(path, old, new, staged=False, sha=None):
    old = "" if old is None else old
    new = "" if new is None else new
    if "\x00" in old or "\x00" in new:
        return {"ok": True, "path": path, "staged": staged, "sha": sha,
                "binary": True, "rows": [], "add": 0, "del": 0}
    if len(old) > _MAX_TEXT or len(new) > _MAX_TEXT:
        return {"ok": True, "path": path, "staged": staged, "sha": sha,
                "truncated": True, "rows": [], "add": 0, "del": 0}
    # COUNT on the WHOLE alignment, render a window of it. `edits.rows` stops at
    # MAX_ROWS, so counting its capped output reported `+0 -0` for any change past
    # line 6000 of a large module — the commit card said `+22 -8` while this panel
    # said `+0 -0` (operator, 2026-12-05: *"nei Commit il deep Panel sbaglia"*).
    full = _align(old, new)
    add, dele = _counts(full)
    from longrun.tools.edits import MAX_ROWS as _max_rows
    rows = collapse_rows(full)
    if len(rows) > _max_rows:
        rows = rows[:_max_rows] + [{"l": "…", "r": "…", "t": "ctx"}]
    return {"ok": True, "path": path, "staged": staged, "sha": sha,
            "rows": rows, "add": add, "del": dele}


def _align(old, new, cap=None):
    """Aligned `{t,l,r}` rows — the ONE renderer contract the diff window reads.

    `longrun.tools.edits` owns the same aligner for the edit journal; the panel
    and the journal must not drift, so this imports that function instead of
    growing a second one. Changed rows also carry `has_l`/`has_r` for blank lines.
    """
    from longrun.tools.edits import rows as journal_rows
    return journal_rows(old, new, cap=cap)


def _commit_files(repo, sha):
    """The files a commit touched, with their counts."""
    r = _run(repo, ["-c", "core.quotepath=false", "show", "--numstat",
                    "--format=", "--no-renames", sha])
    files = []
    if not r["ok"]:
        return files
    for line in r["out"].splitlines():
        bits = line.split("\t")
        if len(bits) < 3:
            continue
        add, dele, path = bits[0], bits[1], bits[2]
        files.append({"path": path,
                      "add": 0 if add == "-" else _int(add),
                      "del": 0 if dele == "-" else _int(dele)})
    files.sort(key=lambda f: f["path"])
    return files


def staged_stats(repo):
    """The STAGED change as `{branch, files, diff, truncated}`.

    Feeds the AI commit-message surface: the model must describe what is ABOUT to
    be committed, never the whole working tree. `diff` is `git diff --cached`
    (unified, 3 context lines) clipped to one file of text.
    """
    branch, _up, _detached = _head(repo)
    files = []
    r = _run(repo, ["-c", "core.quotepath=false", "diff", "--cached", "--numstat",
                    "--no-renames"])
    if r["ok"]:
        for line in (r["out"] or "").splitlines():
            bits = line.split("\t")
            if len(bits) < 3:
                continue
            add, dele, path = bits[0], bits[1], bits[2]
            files.append({"path": path, "add": 0 if add == "-" else _int(add),
                          "del": 0 if dele == "-" else _int(dele)})
    d = _run(repo, ["-c", "core.quotepath=false", "diff", "--cached",
                    "--unified=3", "--no-renames"])
    diff = d["out"] if d["ok"] else ""
    truncated = len(diff) > _MAX_TEXT
    return {"branch": branch, "files": files, "diff": diff[:_MAX_TEXT],
            "truncated": truncated}


def commit_scope(repo):
    """What the panel's Commit button commits — the index, or the WHOLE working tree.

    `staged_stats` answers "what is staged"; the panel's Commit stages every change
    before it commits, so with an empty index the ✨ used to say "nothing is staged
    yet" while nine files were about to be committed. Same shape plus `scope`
    (`staged` | `working`), so the writer describes the real act.
    """
    st = staged_stats(repo)
    if st.get("files"):
        return dict(st, scope="staged")
    files = []
    r = _run(repo, ["-c", "core.quotepath=false", "diff", "HEAD", "--numstat",
                    "--no-renames"])
    if r["ok"]:
        for line in (r["out"] or "").splitlines():
            bits = line.split("\t")
            if len(bits) < 3:
                continue
            add, dele, path = bits[0], bits[1], bits[2]
            files.append({"path": path, "add": 0 if add == "-" else _int(add),
                          "del": 0 if dele == "-" else _int(dele)})
    others = _run(repo, ["-c", "core.quotepath=false", "ls-files", "--others",
                         "--exclude-standard"])
    untracked = [p for p in (others["out"] or "").splitlines() if p] if others["ok"] else []
    d = _run(repo, ["-c", "core.quotepath=false", "diff", "HEAD", "--unified=3",
                    "--no-renames"])
    diff = d["out"] if d["ok"] else ""
    for path in untracked[:40]:
        body = _read(repo, path) or ""
        files.append({"path": path,
                      "add": body.count("\n") + (1 if body and not body.endswith("\n") else 0),
                      "del": 0})
        diff += "\n+++ b/%s (new file)\n%s" % (path, body[:4000])
    truncated = len(diff) > _MAX_TEXT
    return {"branch": st.get("branch"), "files": files, "diff": diff[:_MAX_TEXT],
            "truncated": truncated, "scope": "working"}


# ------------------------------------------------------------------------ log

#: The ONE table that NAMES a worker git cannot: a fragment of the committing identity
#: (`name <email>`, lowercased) -> (label, kind, github login). Longrun's own agents are
#: named by the `Agent:` TRAILER; this table is for the OUTSIDE apps and the operator,
#: whose only signature is the git identity they committed under. Measured 2026-12-09:
#: `trae-solo-agent <solo-agent@trae.ai>` (COMMITTER) = Trae, `Crush Engineer <crush@…>`
#: = Crush, `Pi Research Lead <pi@sparkforge.local>`, `longrun <agent@longrun.local>`.
#:
#: Overridable from `data/actors.json` (a list of `["fragment","label","kind","github"]`
#: rows), so a NEW outside app is a DATA edit and never a code change.
_ACTOR_TABLE = (
    ("solo-agent@trae.ai", "Trae", "app", ""),
    ("trae-solo-agent", "Trae", "app", ""),
    ("crush@", "Crush", "app", ""),
    ("pi@sparkforge.local", "Pi Research Lead", "agent", ""),
    ("agent@longrun.local", "Longrun", "harness", ""),
    ("longrun@local", "Longrun", "harness", ""),
    ("jagones84", "jagones84", "person", "jagones84"),
    ("alabard84@hotmail.com", "jagones84", "person", "jagones84"),
    ("alabar84@hotmail.com", "jagones84", "person", "jagones84"),
)

#: `<id>+<login>@users.noreply.github.com` — the ONLY author email GitHub maps back to
#: an account (a private/unknown address renders no profile), so it is read FIRST.
_NOREPLY = re.compile(r"(?:\d+\+)?([A-Za-z0-9][A-Za-z0-9-]*)@users\.noreply\.github\.com",
                      re.I)

#: The trailers a worker SIGNS its work with (the RFC-822 footer `git
#: interpret-trailers` parses). `Agent:` is Longrun's own; the other three are the
#: convention the industry converged on — `Co-authored-by:` is GitHub's (it renders the
#: avatar), `Generated-by:`/`Assisted-by:` name the TOOL. Most specific first.
_TRAILER_KEYS = ("agent", "generated-by", "assisted-by", "co-authored-by")

#: `A25` or `A25 · 0f3d55228d16` — the shape `_session_label` writes.
_AGENT_TRAILER_RE = re.compile(r"^A(\d+)\s*(?:·\s*(\S+))?$")


def _actor_rows():
    """The identity table — `data/actors.json` prepended to the shipped default."""
    rows = list(_ACTOR_TABLE)
    try:
        from longrun.util.paths import DATA_DIR
        with open(os.path.join(DATA_DIR, "actors.json"), encoding="utf-8") as fh:
            extra = json.load(fh)
        for r in (extra or []):
            if isinstance(r, list) and len(r) >= 3:
                rows.insert(0, tuple(str(x) for x in r[:4]))
    except Exception:  # noqa: BLE001 — a bad/absent override never breaks the graph
        pass
    return rows


def _trailers(body):
    """`{key: value}` from a commit message, `git interpret-trailers` style.

    Only `Key: value` lines with a SHORT key count (a bullet `* foo: bar` or a URL is
    not a trailer), and a following indented line folds into the previous value.
    """
    out, cur = {}, None
    for raw in (body or "").splitlines():
        line = raw.rstrip()
        m = re.match(r"^([A-Za-z][A-Za-z0-9-]{1,24}):\s*(\S.*)$", line)
        if m:
            cur = m.group(1).lower()
            out[cur] = m.group(2).strip()
        elif cur and line[:1] in (" ", "\t") and line.strip():
            out[cur] = (out[cur] + " " + line.strip()).strip()
        elif line:
            cur = None
    return out


def session_label(sid, sid2aid=None):
    """`A<n> · <sid8>` for a session id — the ONE shape an `Agent:` trailer carries.

    2026-12-31 (operator: *"that green code in src panel what is? The commit code or
    the agent code? Agent code shall be used, the brief A# code"*): `evolve.commit`
    stamped the raw calling run id, so the graph repeated `0f3d55228d16`. The
    registry already maps that session to its A<n>, so ONE helper names the worker
    both writers use (`_commit_actor` and the evolve tool) and the trailer is
    readable in git history, not only in the panel.
    """
    sid = str(sid or "").strip()
    if not sid:
        return ""
    m = _AGENT_TRAILER_RE.match(sid)
    if m:                                   # already `A<n> · session` — never doubled
        return sid
    aid = str((sid2aid if sid2aid is not None else _session_agent_ids()).get(sid) or "")
    # No registry row: the string is passed through UNTOUCHED — it may be an explicit
    # name ("A36 Web UI Engineer"), never a session id to clip.
    return (aid + " · " + sid) if aid else sid


def _actor_label(val, sid2aid=None):
    """The name the chip SHOWS: the A<n> agent code, never a raw 12-char session id.

    Returns `(label, session)`: `session` is filled only when the trailer named a
    session the registry knows, so the tooltip keeps the provenance the label drops.
    """
    raw = " ".join(str(val or "").split())
    if not raw:
        return raw, ""
    m = _AGENT_TRAILER_RE.match(raw)
    if m:
        return "A" + m.group(1), (m.group(2) or "")
    aid = str(((sid2aid if sid2aid is not None else _session_agent_ids())
               or {}).get(raw) or "")
    if aid:
        return aid, raw
    # A BARE hex id the registry has NO row for keeps its documented short 8-char form
    # (it is an opaque run id, not a name); anything else is an explicit NAME and is
    # shown whole, never clipped.
    return (raw[:8] if re.match(r"^[0-9a-f]{8,}$", raw) else raw), ""


def _actor_of(author, author_email, committer, committer_email, body, sid2aid=None):
    """WHO wrote this commit — an explicit trailer, else the committing identity.

    Returns `{label, kind, app, github, source, trailer, session}`; `kind` is
    `agent`/`app`/`person`/`harness`/`unknown` and `source` says WHICH layer answered
    (`trailer` = the worker signed itself, `identity` = the git identity table,
    `none` = no trace, so the caller shows nothing rather than a guess). `sid2aid`
    is the session -> A<n> map, read ONCE per caller (never per row).
    """
    tr = _trailers(body)
    for key in _TRAILER_KEYS:
        val = " ".join(str(tr.get(key) or "").split())
        if not val:
            continue
        kind = "agent" if key == "agent" else "app"
        label, sess = _actor_label(val, sid2aid) if kind == "agent" else (val[:60], "")
        return {"label": label, "kind": kind,
                "app": (val if kind == "app" else "")[:40],
                "github": "", "source": "trailer", "trailer": key,
                "session": sess}
    for who, email in ((committer, committer_email), (author, author_email)):
        m = _NOREPLY.search(str(email or ""))
        if m:
            return {"label": m.group(1), "kind": "person", "app": "", "github": m.group(1),
                    "source": "identity", "trailer": ""}
        ident = ("%s <%s>" % (who or "", email or "")).strip().lower()
        if not ident:
            continue
        for row in _actor_rows():
            frag = str(row[0] or "").lower()
            if frag and frag in ident:
                label = str(row[1] or who or "")
                kind = str(row[2] or "person")
                gh = str(row[3]) if len(row) > 3 and row[3] else label
                return {"label": label, "kind": kind,
                        "app": (label if kind == "app" else ""), "github": gh,
                        "source": "identity", "trailer": ""}
    who = " ".join(str(author or "").split())[:60]
    return {"label": who, "kind": "unknown", "app": "", "github": who,
            "source": "none", "trailer": ""}


def log(repo, limit=MAX_LOG, skip=0, refs=False):
    """The last `limit` commits after `skip`, with their parents and FULL message.

    `body` is the rest of the message after the subject (`%b`): the panel's hover
    card shows what a commit actually says, not only its first line. A record ends
    with `\\x1e` because a multi-line body cannot be parsed line by line.

    2026-12-02 (operator: "why the history is limited to a maximum? … if the user
    wants to load more"): the page stays bounded (`MAX_LOG`), but it is no longer a
    dead end — `skip` walks older commits and `more` says whether another page
    exists. `n + 1` is read and the extra row dropped, so `more` is EXACT (a page
    that happens to end on the last commit does not offer an empty next page).

    2026-12-07 (operator: the graph and GitLens' were "profondamente diversi"):
    `refs` widens the window from HEAD's first-parent line to every local branch
    and remote tip (`--branches --remotes`), so the panel's graph shows the LIVE
    branches — the unmerged `evo/*` and `lot/*` lanes — like GitLens' "All".
    Tag-only history (the backup/archive tags) stays OUT: those commits are
    reachable from the Tags disclosure, they must not flood the lanes.

    2026-12-18 (operator: the panel's graph beside Trae's is *"logically
    different"*): the window is read in `--topo-order` — Trae's and GitLens'
    own ordering — so a landing merge and the branch commits it integrates sit
    TOGETHER, and two live branches are never interleaved commit by commit.
    `--date-order` (the previous flag) walked strictly by commit date, which
    split each branch's commits around the other lanes'; the SAME set of
    commits then drew a different, harder-to-read graph. Column order follows
    the row order, so one flag fixes both.
    """
    n = max(1, min(_int(limit, MAX_LOG) or MAX_LOG, MAX_LOG))
    s = max(0, _int(skip, 0))
    argv = ["log", "-n", str(n + 1), "--topo-order"]
    if refs:
        argv += ["--branches", "--remotes"]
    if s:
        argv += ["--skip", str(s)]
    argv.append("--pretty=format:%H%x1f%h%x1f%P%x1f%an%x1f%ae%x1f%cn%x1f%ce"
                "%x1f%aI%x1f%s%x1f%D%x1f%b%x1e")
    r = _run(repo, argv)
    if not r["ok"]:
        text = (r["err"] or "") + (r["out"] or "")
        if "does not have any commits" in text or "unknown revision" in text:
            return {"ok": True, "commits": [], "empty": True, "skip": s, "more": False}
        return {"ok": False, "commits": [], "error": r["err"] or "git log failed"}
    commits = []
    sid2aid = _session_agent_ids()   # ONE registry read, never one per row
    for rec in (r["out"] or "").split("\x1e"):
        bits = rec.strip("\n").split("\x1f")
        if len(bits) < 10:
            continue
        sha, short, parents, author, author_em, committer, committer_em, date, \
            subject, refs = bits[:10]
        body = (bits[10] if len(bits) > 10 else "").strip("\n")
        commits.append({
            "sha": sha, "short": short,
            "parents": [p[:7] for p in parents.split() if p],
            "author": author, "date": date, "subject": subject,
            "refs": [t.strip() for t in refs.split(",") if t.strip()],
            "body": body[:2000],
            # WHO made it: the `Agent:` trailer, the git identity table, or nothing —
            # the SAME resolver the agent tool `git.log` returns, so the graph and the
            # tool cannot disagree (2026-12-09: the operator asked for the worker's
            # code/APP name beside every commit, not only the human's git name).
            "actor": _actor_of(author, author_em, committer, committer_em, body,
                               sid2aid=sid2aid),
        })
    more = len(commits) > n
    return {"ok": True, "commits": commits[:n], "skip": s, "more": more}


# --------------------------------------------------------------------- writes

def _result(repo, payload, **extra):
    """A write answer carries the fresh status: one round trip, no stale list."""
    out = dict(payload)
    out.update(extra)
    if out.get("ok"):
        out["status"] = status(repo)
    return out


def stage(repo, paths, unstage=False):
    """Stage rows (`git add`) or take them back out of the index."""
    safe, err = _safe_paths(repo, paths)
    if err:
        return {"ok": False, "error": err}
    if unstage:
        r = _run(repo, ["restore", "--staged", "--"] + safe)
        if not r["ok"] and "HEAD" in (r["err"] or ""):
            # an initial commit has no HEAD to restore against
            r = _run(repo, ["rm", "--cached", "-r", "--ignore-unmatch", "--"] + safe)
    else:
        r = _run(repo, ["add", "--"] + safe)
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git failed", "paths": safe}
    return _result(repo, {"ok": True, "paths": safe, "unstage": bool(unstage)})


def discard(repo, paths):
    """Throw the working-tree change away: unstage, then restore or delete.

    Untracked files are DELETED (there is no pre-image to restore), which is why
    the panel asks first. Every path has already passed `_safe_paths`.
    """
    safe, err = _safe_paths(repo, paths)
    if err:
        return {"ok": False, "error": err}
    restored, removed, errors = [], [], []
    for p in safe:
        _run(repo, ["reset", "-q", "--", p])
        tracked = _run(repo, ["ls-files", "--error-unmatch", "--", p])["ok"]
        if tracked:
            r = _run(repo, ["restore", "--worktree", "--", p])
            if r["ok"]:
                restored.append(p)
            else:
                errors.append("%s: %s" % (p, r["err"] or "git restore failed"))
            continue
        full = os.path.join(repo, p)
        try:
            if os.path.isdir(full) and not os.path.islink(full):
                shutil.rmtree(full)
            elif os.path.exists(full) or os.path.islink(full):
                os.remove(full)
            removed.append(p)
        except OSError as e:
            errors.append("%s: %s" % (p, e))
    if errors:
        return _result(repo, {"ok": False, "error": "; ".join(errors),
                              "restored": restored, "removed": removed})
    return _result(repo, {"ok": True, "restored": restored, "removed": removed})


def _commit_actor(repo):
    """WHO is committing — the owner of THIS worktree, read from DATA.

    The registry first (a row recorded when the worktree was created), then the durable
    recovery (`_recover_owners`: the session that last worked in it). This is how a
    commit made by an agent gets its `Agent:` trailer even when the agent never named
    itself — and the operator's own checkout resolves to "" (it has no owner), so a
    human commit is never stamped with an agent.
    """
    real = os.path.realpath(str(repo or ""))
    sid = str(_owners_read().get(real) or "").strip()
    if not sid:
        sids = (_recover_owners([repo]) or {}).get(real) or []
        sid = sids[-1] if sids else ""        # the LATEST worker is the one committing
    if not sid:
        return ""
    return session_label(sid)


def commit(repo, message):
    """Commit the index. The message goes in on STDIN — never through a shell.

    2026-12-09 (operator: *"voglio sapere quale agente longrun o che app esterna ha
    fatto il lavoro"*): the message gains an `Agent:` TRAILER naming the worker, taken
    from the OWNER of this worktree. One rule, one place — the panel can then say WHO
    made every commit without trusting a model to remember to write it. An explicit
    `Agent:` in the caller's message always wins, and a worktree with no owner (the
    operator's checkout) adds nothing.
    """
    msg = str(message or "").strip()
    if not msg:
        return {"ok": False, "error": "empty commit message"}
    # 2027-01-01 (operator mandate, Case 2): the source-control door is the OTHER
    # lane that commits a visual artifact, so it obeys the SAME rule — one home
    # (`harness/visual_gate.gate`), never a second copy. A staged render
    # with no recorded look is refused BEFORE git is invoked, with the reason.
    try:
        from longrun.harness import visual_gate as _vg
        _cached = _run(repo, ["diff", "--cached", "--name-only"])
        _names = [ln.strip().strip('"')
                  for ln in (_cached.get("out") or "").splitlines() if ln.strip()]
        _ok, _why, _art = _vg.gate(_names)
        if not _ok:
            return {"ok": False, "error": _why, "visual_artifacts": _art}
    except Exception:  # noqa: BLE001 — the gate must never break the commit door
        pass
    if not _trailers(msg).get("agent"):
        who = _commit_actor(repo)
        if who:
            msg = msg.rstrip() + "\n\nAgent: " + who
    r = _run(repo, ["commit", "-F", "-"], stdin=msg + "\n")
    text = (r["err"] or "") + "\n" + (r["out"] or "")
    if not r["ok"]:
        if "nothing to commit" in text or "no changes added to commit" in text:
            return {"ok": False, "nothing": True,
                    "error": "nothing staged to commit — stage a change first"}
        return {"ok": False, "error": r["err"] or r["out"] or "git commit failed"}
    head = _run(repo, ["log", "-1", "--pretty=format:%H%x1f%h%x1f%s"])
    bits = (head["out"] or "").split("\x1f")
    sha = bits[0] if len(bits) == 3 else ""
    return _result(repo, {"ok": True, "sha": sha,
                          "short": bits[1] if len(bits) == 3 else "",
                          "subject": bits[2] if len(bits) == 3 else msg.splitlines()[0]})


def amend(repo, message=None):
    """Rewrite the last commit (`commit --amend`), optionally with a new message.

    The one history rewrite the panel allows: fold the staged changes (or a fixed
    message) into HEAD. `message` empty ⇒ keep the existing message (`--no-edit`).
    """
    msg = str(message or "").strip()
    if msg:
        r = _run(repo, ["commit", "--amend", "-F", "-"], stdin=msg + "\n")
    else:
        r = _run(repo, ["commit", "--amend", "--no-edit"])
    text = (r["err"] or "") + "\n" + (r["out"] or "")
    if not r["ok"]:
        if "nothing to commit" in text or "no changes added to commit" in text:
            return {"ok": False, "nothing": True,
                    "error": "nothing staged to amend with — stage a change first"}
        return {"ok": False, "error": r["err"] or r["out"] or "git commit --amend failed"}
    head = _run(repo, ["log", "-1", "--pretty=format:%H%x1f%h%x1f%s"])
    bits = (head["out"] or "").split("\x1f")
    return _result(repo, {"ok": True, "amended": True,
                          "sha": bits[0] if len(bits) == 3 else "",
                          "short": bits[1] if len(bits) == 3 else "",
                          "subject": bits[2] if len(bits) == 3 else ""})


# ------------------------------------------------------------------- branches

#: A branch name arriving from the browser is untrusted: this is the ONE filter.
#: git's own rules (no space, no `..`, no leading `-`, no `@{`, no control/glob
#: chars) plus a length cap; a rejected name is DATA, never a flag.
_BRANCH_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,199}$")


def _safe_branch(name):
    n = str(name or "").strip()
    if not n or not _BRANCH_OK.match(n):
        return None
    if ".." in n or n.endswith(".lock") or "@{" in n or "//" in n or n.endswith("/"):
        return None
    return n


def _head(repo):
    """`(branch, upstream, detached)` for the current HEAD."""
    r = _run(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = (r["out"] or "").strip() if r["ok"] else ""
    detached = branch in ("", "HEAD")
    up = ""
    if not detached:
        u = _run(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
        if u["ok"]:
            up = (u["out"] or "").strip()
    return branch, up, detached


def branches(repo):
    """Every local branch: name, current flag, upstream, ahead/behind, tip subject."""
    r = _run(repo, ["for-each-ref",
                    "--format=%(refname:short)%1f%(upstream:short)%1f%(HEAD)%1f"
                    "%(upstream:track,nobracket)%1f%(objectname:short)%1f%(contents:subject)",
                    "refs/heads"])
    if not r["ok"]:
        return {"ok": False, "branches": [], "error": r["err"] or "git branch failed"}
    # A branch a linked worktree holds cannot be checked out here (git: "already
    # used by worktree"). The picker must KNOW that before it tries: the row names
    # the worktree and the panel selects it, so no checkout is attempted at all.
    held = branch_worktrees(repo)
    out = []
    for line in (r["out"] or "").splitlines():
        bits = line.split("\x1f")
        if len(bits) < 6:
            continue
        name, upstream, head, track, sha, subject = bits[:6]
        ahead = behind = 0
        for bit in (track or "").split(","):
            bit = bit.strip()
            if bit.startswith("ahead "):
                ahead = _int(bit[6:])
            elif bit.startswith("behind "):
                behind = _int(bit[7:])
        out.append({"name": name, "current": head.strip() == "*", "upstream": upstream,
                    "ahead": ahead, "behind": behind, "sha": sha, "subject": subject,
                    "worktree": held.get(name)})
    out.sort(key=lambda b: (not b["current"], b["name"]))
    return {"ok": True, "branches": out}


def _branch_exists(repo, name):
    """True when `refs/heads/<name>` resolves — the ONE existence probe."""
    return _run(repo, ["rev-parse", "--verify", "--quiet", "refs/heads/" + name])["ok"]


def branch_create(repo, name, base=None):
    """Create a local branch `name` at `base` (default HEAD) WITHOUT checking it out.

    GitLens' "Create Branch…" makes a branch you can then open in a worktree or
    switch to; `switch(create=True)` also does it but moves HEAD, so a caller that
    only wants the ref (a fork target, a worktree base) uses this instead.
    """
    n = _safe_branch(name)
    if not n:
        return {"ok": False, "error": "invalid branch name: %s" % (name,)}
    if _branch_exists(repo, n):
        # 2026-12-29: idempotent reuse, same class as evolve.create — a
        # hard refusal here loops callers into fact-free spins.
        return _result(repo, {"ok": True, "branch": n, "reused": True})
    ref = _safe_branch(base) or "HEAD"
    r = _run(repo, ["branch", n, ref])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git branch failed"}
    return _result(repo, {"ok": True, "branch": n, "base": ref})


def branch_delete(repo, name, force=False):
    """Delete a local branch. Never the branch checked out here, never one a
    worktree holds (git would refuse anyway — the answer names that worktree so the
    panel can select it). `-d` by default; `force=True` is `-D`, and the answer says
    `unmerged` when a plain delete was refused for losing commits, so the panel asks.
    """
    n = _safe_branch(name)
    if not n:
        return {"ok": False, "error": "invalid branch name: %s" % (name,)}
    cur, _up, detached = _head(repo)
    if not detached and cur == n:
        return {"ok": False,
                "error": "cannot delete %s — it is the branch checked out here; "
                         "switch away first" % n}
    held = branch_worktrees(repo)
    if n in held:
        return {"ok": False, "code": "worktree", "worktree": held[n], "branch": n,
                "error": "branch %s is checked out in the worktree %s — remove that "
                         "worktree first" % (n, held[n])}
    if not _branch_exists(repo, n):
        return {"ok": False, "error": "branch %s does not exist" % n}
    r = _run(repo, ["branch", "-D" if force else "-d", n])
    if not r["ok"]:
        err = (r["err"] or "").strip()
        if not force and "not fully merged" in err.lower():
            return {"ok": False, "unmerged": True,
                    "error": "branch %s is not fully merged — deleting it drops its "
                             "commits (confirm to force)" % n}
        return {"ok": False, "error": err or "git branch delete failed"}
    return _result(repo, {"ok": True, "branch": n, "forced": bool(force)})


def branch_rename(repo, old, new, force=False):
    """Rename a local branch `old` → `new` (`-m`, or `-M` to overwrite `new`)."""
    o, n = _safe_branch(old), _safe_branch(new)
    if not o or not n:
        return {"ok": False, "error": "invalid branch name"}
    if not _branch_exists(repo, o):
        return {"ok": False, "error": "branch %s does not exist" % o}
    if o == n:
        return {"ok": True, "from": o, "to": n, "renamed": False}
    if _branch_exists(repo, n):
        return {"ok": False, "error": "branch %s already exists — pick another name" % n}
    r = _run(repo, ["branch", "-M" if force else "-m", o, n])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git branch rename failed"}
    return _result(repo, {"ok": True, "from": o, "to": n, "renamed": True})


def switch(repo, name, create=False):
    """Check out `name` — creating it from HEAD when `create=True`.

    A checkout that would overwrite local changes fails loudly and changes
    nothing: the panel never stashes behind the operator's back.
    """
    n = _safe_branch(name)
    if not n:
        return {"ok": False, "error": "invalid branch name: %s" % (name,)}
    r = _run(repo, ["checkout", "-b", n] if create else ["checkout", n])
    if not r["ok"]:
        err = r["err"] or "git checkout failed"
        # 2026-12-03 (operator): git REFUSES to check out a branch another worktree
        # holds (`fatal: '<b>' is already used by worktree at '<path>'`, older git:
        # "already checked out at"). That is not a dead end — the panel selects that
        # worktree instead, so `switch` answers WHICH one and the browser follows it.
        m = _WT_HELD.search(err)
        if m:
            return {"ok": False, "worktree": m.group(1).strip(), "branch": n,
                    "code": "worktree",
                    "error": "branch %s is checked out in the worktree %s — the panel "
                             "selects that worktree instead" % (n, m.group(1).strip())}
        return {"ok": False, "error": err}
    return _result(repo, {"ok": True, "branch": n, "created": bool(create)})


# -------------------------------------------------------------------- network

def fetch(repo):
    """`git fetch --prune` — refresh the remote-tracking refs, nothing else."""
    r = _run(repo, ["fetch", "--prune"], timeout=_NET_TIMEOUT)
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git fetch failed"}
    return _result(repo, {"ok": True, "verb": "fetch",
                          "out": ((r["out"] or "") + "\n" + (r["err"] or "")).strip()})


def pull(repo):
    """`git pull --ff-only` — fast-forward only; a diverged branch is refused.

    The panel never merges or rebases on the operator's behalf: a branch that has
    moved on both sides is reported so the operator decides.
    """
    _branch, up, detached = _head(repo)
    if detached:
        return {"ok": False, "error": "detached HEAD — check out a branch to pull"}
    if not up:
        return {"ok": False, "error": "no upstream to pull from — publish the branch first"}
    r = _run(repo, ["pull", "--ff-only"], timeout=_NET_TIMEOUT)
    if not r["ok"]:
        # git's own wording is capitalised ("Diverging branches…", "fatal: Not
        # possible to fast-forward"): match case-insensitively so the refusal is
        # reported as a DIVERGENCE the operator must resolve, never as a bare error.
        text = ((r["err"] or "") + (r["out"] or "")).lower()
        if "diverged" in text or "diverging" in text \
                or "not possible to fast-forward" in text or "would be overwritten" in text:
            return {"ok": False, "diverged": True,
                    "error": "the branch diverged from %s — the panel will not merge; "
                             "resolve it by hand" % up}
        return {"ok": False, "error": r["err"] or "git pull failed"}
    return _result(repo, {"ok": True, "verb": "pull",
                          "out": ((r["out"] or "") + "\n" + (r["err"] or "")).strip()})


def push(repo, set_upstream=False, remote="origin"):
    """`git push` the current branch; with no upstream it PUBLISHES (`-u origin`)."""
    branch, up, detached = _head(repo)
    if detached:
        return {"ok": False, "error": "detached HEAD — check out a branch to push"}
    publish = bool(set_upstream or not up)
    argv = ["push", "-u", remote, branch] if publish else ["push"]
    r = _run(repo, argv, timeout=_NET_TIMEOUT)
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git push failed"}
    return _result(repo, {"ok": True, "verb": "push", "published": publish, "branch": branch,
                          "out": ((r["err"] or "") + "\n" + (r["out"] or "")).strip()})


def sync(repo):
    """Sync Changes: fetch, fast-forward when behind, push what is ahead.

    One operator act, still never a merge: a diverged branch stops the sync with
    `diverged` and the push is skipped, so a branch is never left half-synced.
    `steps` names what actually ran, for the toast and for the record.
    """
    steps = []
    f = fetch(repo)
    steps.append({"verb": "fetch", "ok": bool(f.get("ok")), "detail": f.get("error") or ""})
    if not f.get("ok"):
        return {"ok": False, "verb": "sync", "steps": steps,
                "error": f.get("error") or "fetch failed"}
    st = status(repo)
    if not st.get("is_repo"):
        return {"ok": False, "verb": "sync", "steps": steps, "error": "not a git repository"}
    if st.get("detached"):
        return {"ok": False, "verb": "sync", "steps": steps,
                "error": "detached HEAD — check out a branch to sync"}
    if st.get("behind"):
        p = pull(repo)
        steps.append({"verb": "pull", "ok": bool(p.get("ok")),
                      "diverged": bool(p.get("diverged")), "detail": p.get("error") or ""})
        if not p.get("ok"):
            return {"ok": False, "verb": "sync", "diverged": bool(p.get("diverged")),
                    "steps": steps, "error": p.get("error") or "pull failed"}
        st = status(repo)
    if st.get("ahead") or st.get("unpublished"):
        pu = push(repo)
        steps.append({"verb": "push", "ok": bool(pu.get("ok")),
                      "published": bool(pu.get("published")), "detail": pu.get("error") or ""})
        if not pu.get("ok"):
            return {"ok": False, "verb": "sync", "steps": steps,
                    "error": pu.get("error") or "push failed"}
    out = _result(repo, {"ok": True, "verb": "sync", "steps": steps})
    out["pulled"] = any(s["verb"] == "pull" for s in steps)
    out["pushed"] = any(s["verb"] == "push" for s in steps)
    return out


# ----------------------------------------------------------------------- tags

def tags(repo, limit=MAX_LOG):
    """The most recent tags, newest first (name, target short sha, subject)."""
    n = max(1, min(_int(limit, MAX_LOG) or MAX_LOG, MAX_LOG))
    r = _run(repo, ["for-each-ref", "--sort=-creatordate",
                    "--format=%(refname:short)%1f%(objectname:short)%1f%(contents:subject)",
                    "refs/tags"])
    if not r["ok"]:
        return {"ok": False, "tags": [], "error": r["err"] or "git tag failed"}
    out = []
    for line in (r["out"] or "").splitlines():
        bits = line.split("\x1f")
        if len(bits) < 2:
            continue
        out.append({"name": bits[0], "sha": bits[1],
                    "subject": bits[2] if len(bits) > 2 else ""})
        if len(out) >= n:
            break
    return {"ok": True, "tags": out}


def _safe_tag(name):
    """A tag name git accepts — no leading dash, no `..`/`@{`/`//`, no `.lock`."""
    n = str(name or "").strip()
    if not n or n.startswith("-") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", n):
        return None
    if ".." in n or "@{" in n or "//" in n or n.endswith((".", "/", ".lock")):
        return None
    return n


def _tag_exists(repo, name):
    return _run(repo, ["rev-parse", "--verify", "--quiet", "refs/tags/" + name])["ok"]


def tag_create(repo, name, ref=None, message=None, force=False):
    """Create a tag `name` at `ref` (default HEAD) — GitLens' "Create Tag".

    `message` makes it an ANNOTATED tag; without one it is lightweight. `force` moves
    an existing tag (`-f`), refused otherwise so a released tag is never silently
    retargeted — the answer says `exists` so the panel can ask first.
    """
    n = _safe_tag(name)
    if not n:
        return {"ok": False, "error": "invalid tag name: %s" % (name,)}
    if force and (n == "evo" or n.startswith("evo/")):
        # Shared self-evolution records (`evo/base-*`, `evo/restore-*`,
        # `evo/merged/*` — see TAG_PREFIX in core/evolution.py) are minted once
        # and never moved: a forced retarget silently rewrites shared history.
        return {"ok": False, "error": ("tag %s is a shared self-evolution record — "
                                       "it is never moved by force" % n)}
    target = str(ref or "").strip() or "HEAD"
    if target != "HEAD" and not _run(repo, ["rev-parse", "--verify", "--quiet",
                                            target + "^{commit}"])["ok"]:
        return {"ok": False, "error": "no such commit to tag: %s" % target}
    argv = ["tag"]
    if force:
        argv.append("-f")
    if message:
        argv += ["-a", n, "-m", str(message), target]
    else:
        argv += [n, target]
    r = _run(repo, argv)
    if not r["ok"]:
        err = (r["err"] or "").strip()
        if not force and "already exists" in err.lower():
            return {"ok": False, "exists": True,
                    "error": "tag %s already exists — moving it retargets a released "
                             "tag (confirm to force)" % n}
        return {"ok": False, "error": err or "git tag failed"}
    return _result(repo, {"ok": True, "tag": n, "ref": target,
                          "annotated": bool(message), "forced": bool(force)})


def tag_delete(repo, name):
    """Delete a local tag `name` (never a remote one — that is `tag_push`'s opposite)."""
    n = _safe_tag(name)
    if not n:
        return {"ok": False, "error": "invalid tag name: %s" % (name,)}
    if not _tag_exists(repo, n):
        return {"ok": False, "error": "tag %s does not exist" % n}
    r = _run(repo, ["tag", "-d", n])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git tag delete failed"}
    return _result(repo, {"ok": True, "tag": n})


def tag_push(repo, name=None, remote="origin"):
    """Push tag(s) to `remote` — ONE tag by `name`, or every tag when omitted."""
    argv = ["push", remote]
    if name:
        n = _safe_tag(name)
        if not n:
            return {"ok": False, "error": "invalid tag name: %s" % (name,)}
        argv.append("refs/tags/" + n)
    else:
        argv.append("--tags")
    r = _run(repo, argv, timeout=_NET_TIMEOUT)
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git push tag failed"}
    return _result(repo, {"ok": True, "verb": "tag-push", "tag": name or "",
                          "out": ((r["err"] or "") + "\n" + (r["out"] or "")).strip()})


# --------------------------------------------------- history actions (a commit)

def _head_of(repo):
    return (_run(repo, ["rev-parse", "--verify", "--quiet", "HEAD"])["out"] or "").strip()


def _valid_commit(repo, ref):
    return bool(ref) and _run(repo, ["rev-parse", "--verify", "--quiet",
                                     str(ref) + "^{commit}"])["ok"]


def cherry_pick(repo, sha, mainline=None):
    """Apply ONE commit on top of the current branch — GitLens' "Cherry Pick".

    The change lands as a NEW commit here; the source commit is untouched. A conflict
    is DATA (`conflict`) with the tree left mid-pick, so the panel can say so and offer
    the abort — never a silently half-applied checkout. A MERGE commit needs
    `mainline` (1 = first parent, the usual main line); without it git refuses,
    so the failure names the parents and the re-call instead of raw stderr.
    """
    ref = str(sha or "").strip()
    if not _valid_commit(repo, ref):
        return {"ok": False, "error": "no such commit to cherry-pick: %s" % (ref or "?")}
    ml = None
    if mainline is not None and str(mainline).strip() != "":
        try:
            ml = int(str(mainline).strip())
        except (TypeError, ValueError):
            return {"ok": False, "error": "cherry-pick `mainline` must be 1, 2, … (got %r)" % (mainline,)}
        if ml < 1:
            return {"ok": False, "error": "cherry-pick `mainline` must be 1, 2, … (got %r)" % (mainline,)}
    argv = ["cherry-pick"]
    if ml is not None:
        argv += ["-m", str(ml)]
    argv.append(ref)
    r = _run(repo, argv)
    if not r["ok"]:
        err = (r["err"] or "").strip()
        low = err.lower()
        if "conflict" in low or "could not apply" in low or "after resolving" in low:
            return {"ok": False, "conflict": True,
                    "error": "cherry-picking %s hit conflicts — resolve, or abort" % ref[:9]}
        if "is a merge but no -m option was given" in low and ml is None:
            pr = _run(repo, ["rev-list", "--parents", "-n", "1", ref])
            parents = ((pr["out"] or "").strip().split()[1:] if pr["ok"] else [])
            if len(parents) >= 2:
                return {"ok": False, "error":
                        "commit %s is a MERGE (%d parents) — git needs to know which side is the main line. "
                        "Re-call git.cherry_pick with the same sha plus mainline:1 "
                        "(first parent, the usual main line; parents: %s). "
                        "Use git.log/diff on the sha first when unsure which side to keep."
                        % (ref[:9], len(parents), ", ".join(p[:9] for p in parents))}
        return {"ok": False, "error": err or "git cherry-pick failed"}
    return _result(repo, {"ok": True, "verb": "cherry-pick", "sha": ref,
                          "head": _head_of(repo)})


def revert(repo, sha, no_commit=False):
    """Undo ONE commit by applying its INVERSE as a NEW commit — GitLens' "Revert Commit".

    History is not rewritten: `git revert` adds a commit that undoes the named one. A
    conflict is DATA (`conflict`) with the tree left mid-revert.
    """
    ref = str(sha or "").strip()
    if not _valid_commit(repo, ref):
        return {"ok": False, "error": "no such commit to revert: %s" % (ref or "?")}
    argv = ["revert", "--no-edit"]
    if no_commit:
        argv.append("--no-commit")
    argv.append(ref)
    r = _run(repo, argv)
    if not r["ok"]:
        err = (r["err"] or "").strip()
        low = err.lower()
        if "conflict" in low or "could not revert" in low or "after resolving" in low:
            return {"ok": False, "conflict": True,
                    "error": "reverting %s hit conflicts — resolve, or abort" % ref[:9]}
        return {"ok": False, "error": err or "git revert failed"}
    return _result(repo, {"ok": True, "verb": "revert", "sha": ref, "head": _head_of(repo)})


def reset(repo, ref="HEAD~1", mode="mixed", force=False):
    """Move the current branch's tip to `ref` — GitLens' "Reset Current Branch to Here".

    `mode` is `soft` (keep the changes staged), `mixed` (keep them unstaged, the git
    default) or `hard` (DISCARD the working tree + index). A `hard` reset is refused
    without `force`: it deletes uncommitted work, and no git guard stands between a stray
    click and that loss.
    """
    m = str(mode or "mixed").strip().lower()
    if m not in ("soft", "mixed", "hard"):
        return {"ok": False, "error": "unknown reset mode: %s" % (mode,)}
    target = str(ref or "").strip() or "HEAD~1"
    if not _valid_commit(repo, target):
        return {"ok": False, "error": "no such commit to reset to: %s" % target}
    if m == "hard" and not force:
        return {"ok": False, "hard": True,
                "error": "a HARD reset discards every uncommitted change here — "
                         "confirm to force"}
    r = _run(repo, ["reset", "--" + m, target])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or "git reset failed"}
    return _result(repo, {"ok": True, "verb": "reset", "mode": m, "ref": target,
                          "head": _head_of(repo)})


def history_state(repo):
    """What history operation, if any, git left in progress — the abort affordance's input.

    Read-only. `op` is `cherry-pick`, `revert`, `merge`, `rebase` or `""`. 2026-12-08
    (operator: GitLens' *"Conflicts Detected"*): the SAME read now answers the whole
    paused state — `in_progress`, the `unmerged` files, `count` and a one-line
    `summary` — so the Source panel, the `git.conflicts` tool and the harness notice
    all relay ONE detection instead of each re-deriving it. `--git-path` resolves the
    marker inside a linked worktree too, so a conflicted worktree answers for itself.
    """
    op = ""
    for name, marker in (("cherry-pick", "CHERRY_PICK_HEAD"),
                         ("revert", "REVERT_HEAD"),
                         ("merge", "MERGE_HEAD"),
                         ("rebase", "rebase-merge"),
                         ("rebase", "rebase-apply")):
        p = (_run(repo, ["rev-parse", "--git-path", marker])["out"] or "").strip()
        if p and os.path.exists(p if os.path.isabs(p) else os.path.join(repo, p)):
            op = name
            break
    un = (_run(repo, ["diff", "--name-only", "--diff-filter=U"]).get("out") or "")
    files = sorted({ln.strip() for ln in un.splitlines() if ln.strip()})
    branch = (_run(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).get("out") or "").strip()
    head = (_run(repo, ["rev-parse", "HEAD"]).get("out") or "").strip()[:12]
    in_progress = bool(op) or bool(files)
    if not in_progress:
        summary = "no conflict in progress"
    else:
        shown = ", ".join(files[:8]) + ("…" if len(files) > 8 else "")
        summary = "%s in progress on %s — %d unmerged file(s): %s" % (
            op or "conflict", branch or "HEAD", len(files), shown or "(files already staged)")
    return {"ok": True, "op": op, "in_progress": in_progress, "unmerged": files,
            "count": len(files), "branch": branch, "head": head, "summary": summary}


def history_abort(repo):
    """Abort the in-progress cherry-pick / revert / merge / rebase — the exit from a conflict."""
    op = history_state(repo).get("op") or ""
    if not op:
        return {"ok": False, "error": "no operation to abort here"}
    r = _run(repo, [op, "--abort"])
    if not r["ok"]:
        return {"ok": False, "error": r["err"] or ("git %s --abort failed" % op)}
    return _result(repo, {"ok": True, "verb": op + "-abort"})
