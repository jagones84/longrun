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
self-evolution switch. Off ⇒ every write action refuses. On ⇒ the agent may
build the evolutionary tree. The agent perceives the switch through
`prompt_section_text` (prompt section `self-evolve`).

Shape (validated by `2609.37834` *Mixture of Self-Improving Branches* and
`2607.13683` *Self-Evolving Agent Harnesses via Gated Semantic
Quality-Diversity* — search organised into separate branches, gated admission):

  integration branch  Experimental-Refactor   (the agent merges here, may push)
  experiment branch   evo/<name>              (one per experiment, its own tree)
  base tag            evo/base-<name>         (the restore point of the base)
  restore tag         evo/restore-<ts>        (pre-merge / manual save point)
  backup branch       master                  (OPERATOR ONLY, never the agent)

Git is the only dependency and every call returns a dict; no model call, no
network unless the caller asks to push, so the controller runs headless
(batch) and inside a chat turn alike.
"""
import contextlib
import functools
import os
import re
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


def _cfg():
    """The `evo:` block of `config/tools.yaml` over the defaults (fail-open).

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


def enabled():
    """True only when the operator flipped the self-evolution switch.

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


def _repo_root():
    # `LONGRUN_EVO_REPO` points the whole controller at a fixture repository so
    # the acceptance tests drive the real git flow without touching the checkout.
    return os.environ.get("LONGRUN_EVO_REPO") or REPO


# ------------------------------------------------------------------- git core

def _git(args, cwd=None, timeout=60):
    """One git command. Returns `{ok, code, out, err}` — never raises."""
    import subprocess
    try:
        p = subprocess.run(["git", "-C", cwd or _repo_root()] + list(args),
                           capture_output=True, text=True, timeout=timeout)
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


def _lock_path():
    r = _git(["rev-parse", "--git-common-dir"])
    d = (r["out"] or "").strip()
    if not d:
        return None
    if not os.path.isabs(d):
        d = os.path.join(_repo_root(), d)
    return os.path.join(d, "longrun-evo.lock")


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
    path = _lock_path()
    try:
        import fcntl
    except ImportError:
        fcntl = None
    fh = None
    if path and fcntl is not None:
        try:
            fh = open(path, "a+")
        except OSError:
            fh = None
    got = False
    if fh is not None:
        deadline = time.time() + timeout
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except OSError:
                if time.time() >= deadline:
                    break
                time.sleep(0.1)
    _LOCK_STATE.depth = 1
    try:
        yield
    finally:
        _LOCK_STATE.depth = 0
        if fh is not None:
            if got:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                fh.close()
            except OSError:
                pass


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
    root = str(_cfg().get("worktrees_root") or _defaults()["worktrees_root"])
    return os.path.join(root, EVO_PREFIX.rstrip("/") + "-" + name)


# ------------------------------------------------------------- restore points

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
    root = cwd or _repo_root()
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

def status():
    """The whole self-evolution state in one deterministic read."""
    flag = enabled()
    return {
        "ok": True,
        "enabled": flag,
        "switch": _FLAG,
        "repo": _repo_root(),
        "branch": _current_branch(),
        "head": _head_sha(),
        "clean": _is_clean(),
        "merge_branch": str(_cfg().get("merge_branch")),
        "base_branch": str(_cfg().get("base_branch")),
        "worktrees_root": str(_cfg().get("worktrees_root")),
        "experiments": list_experiments(),
        "overlaps": overlaps(),
        "restore_points": restore_points(10),
        "stdout": ("self-evolution %s (branch %s, %d experiment(s))"
                   % ("ON" if flag else "OFF", _current_branch(),
                      len(_experiments_raw()))),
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


def _unmerged(cwd=None):
    """The files git left UNMERGED (a conflict), in the given tree."""
    r = _git(["diff", "--name-only", "--diff-filter=U"], cwd)
    return [x.strip() for x in (r["out"] or "").splitlines() if x.strip()]


def _own_range(branch, cwd=None):
    """`<merge-base(branch, HEAD)>..<branch>` — what the branch adds ON TOP of HEAD.

    Using the base TAG would count OTHER experiments' already-merged work that a
    `rebase` pulled into the branch (measured v1513: a rebased branch looked like it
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


def list_experiments():
    """Every `evo/<name>` branch with its base tag, path, and divergence."""
    wt = _worktree_map()
    rows = []
    for branch in _experiments_raw():
        name = branch[len(EVO_PREFIX):]
        base_tag = "%sbase-%s" % (TAG_PREFIX, name)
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


@_serialised
def create(name, base=None):
    """Create one experiment worktree + branch off a recorded base commit.

    Deterministic guarantee: the base commit is tagged `evo/base-<name>` BEFORE
    the worktree exists, so the experiment always has a named restore point.
    Refuses when the switch is off, the name is unsafe, or the branch/worktree
    already exist.
    """
    if not enabled():
        return _refused("create")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r (letters, digits, ._-)" % name}
    branch = EVO_PREFIX + n
    if _branch_exists(branch):
        return {"ok": False, "error": "branch %r already exists" % branch, "branch": branch}
    path = _worktree_path(n)
    if os.path.exists(path):
        return {"ok": False, "error": "worktree path already exists: %s" % path}
    base_ref = str(base or "").strip() or str(_cfg().get("base_branch"))
    rb = _git(["rev-parse", "--verify", "--quiet", base_ref])
    if not rb["ok"]:
        return {"ok": False, "error": "base %r is not a valid ref" % base_ref}
    base_sha = _git(["rev-parse", base_ref])["out"].strip()
    base_tag = "%sbase-%s" % (TAG_PREFIX, n)
    tg = _git(["tag", "-f", base_tag, base_sha])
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
    return {"ok": True, "name": n, "branch": branch, "path": path,
            "base_tag": base_tag, "base": base_sha[:12],
            "stdout": ("experiment %r at %s (branch %s, base %s tagged %s) — edit the "
                       "harness inside that tree; the main checkout stays protected"
                       % (n, path, branch, base_sha[:12], base_tag))}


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


@_serialised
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
        lines.append("Agent: %s" % ag)
    msg = "\n".join(lines).rstrip() + "\n"
    _git(["add", "-A"], path)
    st = _git(["status", "--porcelain"], path)
    if st["ok"] and not (st["out"] or "").strip():
        head = _git(["rev-parse", "--short", "HEAD"], path)["out"].strip()
        return {"ok": True, "name": n, "commit": head, "noop": True,
                "subject": "evo(%s): %s" % (n, subj), "stdout": "no staged change"}
    p = _git(["commit", "-m", msg], path)
    if not p["ok"]:
        return {"ok": False, "error": p["err"] or "git commit failed"}
    head = _git(["rev-parse", "--short", "HEAD"], path)["out"].strip()
    return {"ok": True, "name": n, "commit": head, "subject": "evo(%s): %s" % (n, subj),
            "message": msg, "stdout": "committed %s (%s)" % (head, "evo(%s)" % n)}


def review(name, limit=200):
    """A GitLens-level review of ONE experiment branch. Deterministic, no model.

    Over `evo/base-<name>..evo/<name>`: the commit history, the per-file add/del,
    the net size, and the RISK SIGNALS a reviewer must see BEFORE a merge — a
    source change with NO test change, a net deletion, a large diff, a binary
    touch, and a branch tip that is not a recognisable `evo(...)` commit.
    `verdict` is `attention` when any signal fires, else `ok`. This does not
    replace reading the diff — it is the checklist the operator asks for before a
    merge, the same discipline `merge` now enforces on the tip.
    """
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    branch = EVO_PREFIX + n
    base_tag = "%sbase-%s" % (TAG_PREFIX, n)
    if not (_branch_exists(branch) and _tag_exists(base_tag)):
        return {"ok": False, "error": "unknown experiment %r" % n}
    rng = "%s..%s" % (base_tag, branch)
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
            ai, di = int(a), int(d)
        except ValueError:
            continue
        add_t += ai
        del_t += di
        files.append({"path": path, "add": ai, "del": di})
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
    if not str(tip).startswith("evo(%s):" % n):
        signals.append("branch tip is not a selfevolve commit — use selfevolve{action:'commit'}")
    # History context (GitLens blame): the last commit that touched each changed
    # file BEFORE the experiment, so a reviewer sees what the change is built on.
    blame = []
    for f in files[:8]:
        lg1 = _git(["log", "-1", "--format=%h\x1f%an\x1f%aI\x1f%s", base_tag, "--", f["path"]])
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
    shown = max(1, int(limit or 200))
    return {"ok": True, "name": n, "branch": branch, "base": base_tag,
            "commits": commits[:20], "files": files[:shown], "files_total": len(files),
            "add": add_t, "del": del_t, "signals": signals, "blame": blame,
            "impact": impact, "regression": regression,
            "verdict": "attention" if signals else "ok",
            "stdout": "%d file(s), +%d/-%d, %d signal(s)" % (len(files), add_t, del_t, len(signals))}


@_serialised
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
    path = _worktree_path(n)
    wt = _worktree_map()
    if wt.get(branch):
        _git(["worktree", "remove", "--force", wt[branch]])
    db = _git(["branch", "-D", branch])
    if not db["ok"]:
        return {"ok": False, "error": db["err"] or "could not delete the branch"}
    return {"ok": True, "name": n, "removed": bool(wt.get(branch)),
            "path": wt.get(branch, path),
            "stdout": "abandoned experiment %r (base tag kept as a record)" % n}


@_serialised
def merge(name, push=False):
    """Merge a proven experiment into the integration branch, Tearing a restore point.

    Deterministic guarantee: `prepare()` runs first, so the exact pre-merge state
    is a tagged commit before anything changes. Refuses when the switch is off, on
    a protected branch (`master`), or off the configured merge branch. A conflict
    is aborted and reported — the tree is left untouched.
    """
    if not enabled():
        return _refused("merge")
    n = _valid_name(name)
    if not n:
        return {"ok": False, "error": "invalid experiment name %r" % name}
    branch = EVO_PREFIX + n
    if not _branch_exists(branch):
        return {"ok": False, "error": "unknown experiment %r" % n}
    cur = _current_branch()
    merge_branch = str(_cfg().get("merge_branch"))
    if cur in PROTECTED_BRANCHES:
        return {"ok": False, "error": ("%r is operator-only — the agent never fast-forwards "
                                       "or merges into it" % cur), "branch": cur}
    if cur != merge_branch:
        return {"ok": False, "error": ("merge lands on %r; the checkout is on %r — switch "
                                       "first" % (merge_branch, cur or "(detached)")),
                "branch": cur}
    # Recognisability is ENFORCED, not asked: the change that reaches the harness
    # must be a `selfevolve{action:'commit'}` commit (`evo(<name>): …`), so the
    # history itself says it is a self-evolution and what it does. A branch whose
    # tip is anything else is refused, with the one call that fixes it.
    tip = _git(["log", "-1", "--format=%s", branch])["out"].strip()
    if not tip.startswith("evo(%s):" % n):
        return {"ok": False, "name": n, "branch": branch, "tip": tip[:120],
                "error": ("the experiment's newest commit is %r — a self-evolution commit "
                          "must be written with selfevolve{action:'commit'} (subject "
                          "`evo(%s): <summary>`) so it is identifiable and structured"
                          % (tip[:80], n))}
    # Automated-verification proxy (deterministic + cheap): a harness SOURCE change
    # must carry a TEST change, or the merge is refused — the operator's "pass
    # automated verification" rule made concrete without spawning a heavy run.
    # An EMPTY change (a pure revert that restores the integration branch's own
    # tree) has nothing new to verify and needs no test.
    _sig = (review(n).get("signals") or [])
    if not same_tree(merge_branch, branch) and any("NO test change" in s for s in _sig):
        return {"ok": False, "name": n, "branch": branch, "signals": _sig,
                "error": ("merge refused: this experiment changes `src/longrun/` with NO test "
                          "change. Add a test that pins it (or explain why none is needed), then "
                          "re-run selfevolve{action:'review'} and merge.")}
    rp = prepare("pre-merge-%s" % n)
    if not rp.get("ok"):
        return {"ok": False, "error": "could not tear a restore point: %s" % rp.get("error")}
    msg = ("merge(evo): integrate %s into %s\n\nExperiment: %s\nChange: %s\nRestore: %s"
           % (n, merge_branch, branch, tip, rp.get("tag")))
    m = _git(["merge", "--no-ff", "-m", msg, branch])
    if not m["ok"]:
        conflict = ("CONFLICT" in (m["out"] + m["err"])
                    or "would be overwritten" in (m["out"] + m["err"]))
        # Name the files BEFORE the abort wipes the index, so the conflict is not a
        # blind "it failed": the caller sees WHICH files clash and how to recover.
        files = _unmerged() if conflict else []
        _git(["merge", "--abort"])
        out = {"ok": False, "name": n, "branch": n,
               "error": ("merge conflict integrating %r — aborted, tree "
                         "unchanged" % n) if conflict else (m["err"] or "merge failed"),
               "restore": rp.get("tag")}
        if files:
            out["conflicts"] = files
            out["hint"] = ("the experiment is behind the moved integration branch — "
                           "run selfevolve{action:'rebase', name:'%s'} inside its "
                           "worktree, re-run the battery, then review and merge again"
                           % n)
        return out
    sha = _head_sha()
    out = {"ok": True, "name": n, "branch": merge_branch, "merge_commit": sha[:12],
           "restore": rp.get("tag"),
           "stdout": "integrated %r into %s @ %s (restore point %s)"
                     % (n, merge_branch, sha[:12], rp.get("tag"))}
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


@_serialised
def rebase(name):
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
                                      "with selfevolve{action:'commit'} before a rebase"}
    head = _head_sha()
    before = _head_sha(path)
    if before == head:
        return {"ok": True, "name": n, "up_to_date": True,
                "stdout": "experiment %r is already on HEAD" % n}
    r = _git(["rebase", head], path)
    if not r["ok"]:
        files = _unmerged(path)
        _git(["rebase", "--abort"], path)
        return {"ok": False, "name": n, "conflicts": files,
                "error": ("rebase of %r hit a conflict — aborted; resolve these files "
                          "in %s then retry" % (n, path)) if files
                         else (r["err"] or "rebase failed")}
    after = _head_sha(path)
    return {"ok": True, "name": n, "branch": branch, "base": before[:12],
            "head": after[:12], "onto": head[:12],
            "stdout": ("rebased %r onto %s; re-run the battery INSIDE the worktree, then "
                       "selfevolve{action:'review'} and merge" % (n, head[:12]))}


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
    if cur in PROTECTED_BRANCHES:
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
    return {
        "ok": False,
        "error": ("SELF_EVOLUTION_OFF: %s needs the operator's self-evolution switch "
                  "(`%s`) in Settings > Tools & approvals. The agent cannot enable it." % (action, _FLAG)),
        "enabled": False,
        "switch": _FLAG,
    }


# ----------------------------------------------- boot-failure record (RSI.md §5)

def _state_dir():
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
        with open(os.path.join(_state_dir(), "failed.json"), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("tag") else None


def ack_boot_failure():
    """Clear the boot-failure record once the agent has taken the repair."""
    p = os.path.join(_state_dir(), "failed.json")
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
    fence by design (hard-deny), so the record is read through `selfevolve` action
    `failure`, the diff through the tag, and the deep logs are the operator's.
    """
    d = boot_failure()
    if not d:
        return ""
    err = str(d.get("error") or "").strip()
    if len(err) > limit:
        err = "…" + err[-limit:]
    short = lambda v: str(v or "")[:12]  # noqa: E731 — one trivial formatter
    state = _state_dir()
    unit = str(d.get("unit") or "longrun")
    when = str(d.get("ts") or "")
    tag = d.get("tag")
    return (
        "## A self-evolution FAILED to boot — fix it\n"
        "The previous evolution commit `%s` did not start (unit `%s`%s). The\n"
        "watchdog rolled the checkout back to `%s` and PRESERVED the failed commit\n"
        "as tag `%s` (nothing was deleted). The unit's own boot error:\n```\n%s\n```\n"
        "References that work for you:\n"
        "- `selfevolve` action `failure` — this record in full. The state directory\n"
        "  (`%s`) is OUTSIDE your read fence on purpose: use the tool, never a path.\n"
        "- `git show %s` — the exact broken diff; `git show %s:<file>` — that file as\n"
        "  the failed commit left it.\n"
        "- Deeper logs are the OPERATOR's: `%s` and\n"
        "  `journalctl --user -u %s -n 200`.\n"
        "Inspect the failed commit (`git show %s`), fix the ROOT CAUSE in a new\n"
        "commit on the evolution branch, restart to prove it boots, then clear this\n"
        "record with `selfevolve` action `ack-failure`."
        % (short(d.get("head")), unit, (" on " + when) if when else "",
           short(d.get("last_good")), tag,
           err or "(the unit produced no output)", state, tag, tag,
           os.path.join(state, "watchdog.log"), unit, tag)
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
    """The `self-evolve` prompt block: the switch the agent must be able to read."""
    flag = enabled()
    head = "## Self-Evolution (isolated worktrees)\n"
    if not flag:
        return (head
                + "- **MODE: OFF.** You may self-evolve only inside `src/Matrix/` and the "
                "Matrix runtime dir. Rewriting the harness itself (`src/longrun/**`, "
                "`webui/**`) is LOCKED.\n"
                + "- The operator alone owns the switch (`%s`, Settings > Tools & "
                "approvals). Do not try to enable it; ask the operator if you need it.\n"
                % _FLAG)
    lines = [
        head + "- **MODE: ON.** You may evolve the harness ITSELF. Two lanes, your choice: "
        "(a) the Matrix zone (`src/Matrix/`, additive tools/rules — safe, live); or (b) a "
        "real self-rewrite of `src/longrun/**` / `webui/**` — ONLY inside an isolated git "
        "worktree, never in place. The switch being ON IS the operator's authorization: when "
        "a needed change lives in `src/longrun/**` or `webui/**`, START the `selfevolve` loop "
        "YOURSELF — never ask the operator to unblock you and never report such a change as "
        "blocked.",
        "- ONE tool, `selfevolve`. Loop: `status` → `create{name}` → edit the harness INSIDE "
        "the returned worktree path → run the tests there → `commit{name, summary, changes, "
        "why}` → `review{name}` → `merge{name}` (or `abandon{name}`). The main checkout stays "
        "protected and IS the fallback tree.",
        "- `commit` writes the ONE structured message (`evo(<name>): <summary>` + a "
        "`Changes:` list + `Why:` + an Experiment/Base trailer) and `merge` REFUSES any "
        "other tip — never hand-write it. `review` is a model-free GitLens-level read "
        "(history, per-file diff, risk signals): run it BEFORE you merge.",
        "- PARALLEL: you, any team member and any subagent may call `selfevolve` at the "
        "same time — use a UNIQUE `name` and each caller gets its OWN worktree. Before "
        "merging several, call `overlaps` (which open experiments touch the same files) "
        "and `plan` (a deterministic merge order); when an experiment is behind after a "
        "merge, `rebase{name}` re-attaches it before merging again.",
        "- STATE = the committed REFS + the WORKING TREES. `status` reports each experiment's "
        "`path`/`ahead`/`behind` (`clean` = the MAIN tree only), never a per-worktree "
        "uncommitted state: a branch with `ahead: 0` can still hold UNCOMMITTED edits that no "
        "ref shows — count the working trees, not the branch list. `merge` takes ONLY "
        "committed work (`commit` first).",
        "- DEAD BRANCHES DO NOT PILE UP: `merge` does NOT remove the experiment, so after a "
        "successful `merge{name}` call `abandon{name}` to delete the now-dead worktree and "
        "branch (its base tag stays as the record). Never abandon an UNMERGED experiment — "
        "the work would be lost. A branch list that only grows is a defect.",
        "- AN OPEN EXPERIMENT IS A LOOSE END — integrate it, or say why not. A prune removes only "
        "MERGED branches; the open ones must not be left to rot. `status` lists them — for each, "
        "bring it in ONLY when it is VALUABLE, ALIGNED (`rebase{name}` replays with NO conflict) "
        "and NOT SUPERSEDED (it does not replace a better change landed later — read the DIFF, not "
        "the subject): `rebase{name}` → run the battery INSIDE its worktree → `merge{name}`. "
        "Otherwise leave it and say why; never merge a discordant branch you cannot justify.",
        "- The strategy (small branches, one capability each, run the battery INSIDE the "
        "worktree, merge order, restart discipline) is the `self-evolve` skill — read it "
        "before a parallel cycle.",
        "- Guarantee (in code, not by you): the base is tagged `evo/base-<name>` at "
        "`create`; `merge` tears a restore tag `evo/restore-*` BEFORE changing anything; "
        "`rollback{name}` reverts a landed merge without rewriting history.",
        "- `merge` lands on `%s` (add `push:true` to publish to the operator's OWN fork — "
        "NEVER the shared upstream: this repository is cloneable, so experiments stay "
        "LOCAL); `master` is OPERATOR-ONLY. After a merge the running code is still OLD "
        "until a `harness{action:'restart'}` loads it. Worktrees root = `%s`."
        % (str(_cfg().get("merge_branch")), str(_cfg().get("worktrees_root"))),
    ]
    try:
        exps = list_experiments()
        if exps:
            # Capped and name-only: this line is volatile (it grows with every open
            # worktree) and must never bloat the composed prompt (v198 G1).
            more = "" if len(exps) <= 5 else " (+%d more)" % (len(exps) - 5)
            lines.append("- Open experiments: "
                         + ", ".join(e["name"] for e in exps[:5]) + more)
    except Exception:  # noqa: BLE001 — the prompt must never break on a read
        pass
    return "\n".join(lines)
