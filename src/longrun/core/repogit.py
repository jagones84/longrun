"""The workspace git reader/writer behind the WebUI Source Control panel.

One module owns every `git` subprocess the panel uses, so the WebUI never talks to
git itself and no second reader grows beside `changelog_payload`. It is the
operator-facing twin of the agent's `git` tool (`tools/tools.py:_git`): same argv
discipline (a list, never a shell string), a tighter timeout, and a returned dict
for every call — a missing repository is DATA, never an exception.

The panel asks three read questions (status, one file's diff, the history window)
and makes three writes (stage/unstage, discard, commit). Nothing here pushes,
pulls, switches branches or rewrites history.

Paths coming from the browser are untrusted: `_safe_paths` is the one gate every
write passes (relative, inside the repository, never inside `.git`).
"""
import os
import re
import shutil
import subprocess

#: One git call. `status` on a very large repo is the slowest thing the panel
#: asks for; past this the answer is "timed out", never a hung HTTP request.
_HARD_TIMEOUT = 8
#: The graph window. Bounded on purpose: the panel draws this many commits and
#: says so, instead of claiming to render the whole DAG.
MAX_LOG = 60
#: A diff larger than this is answered with `truncated` and no rows.
_MAX_TEXT = 2 * 1024 * 1024

#: porcelain XY → the one glyph the panel shows. `?` is an untracked file, `U`
#: an unresolved merge; both read as U/! instead of being hidden in the raw code.
_CODES = {"M": "M", "A": "A", "D": "D", "R": "R", "C": "C", "T": "T",
          "U": "!", "?": "U", "!": "I"}


def _int(value, default=0):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _run(repo, argv, stdin=None):
    """Run one git command in `repo`. Returns `{ok, exit, out, err}` — never raises."""
    if not shutil.which("git"):
        return {"ok": False, "exit": 127, "out": "", "err": "git is not installed"}
    try:
        p = subprocess.run(["git", "-C", repo] + list(argv), input=stdin,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=_HARD_TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"ok": False, "exit": 124, "out": "",
                "err": "git timed out after %ds" % _HARD_TIMEOUT}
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
    return {"ok": True, "is_repo": True, "root": repo, "branch": branch,
            "detached": detached, "upstream": upstream, "ahead": ahead, "behind": behind,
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

def _blob(repo, spec):
    """The text of `HEAD:path` / `:path` / `<sha>:path`, or None when absent."""
    r = _run(repo, ["show", spec])
    return r["out"] if r["ok"] else None


def _read(repo, path):
    full = os.path.join(repo, path)
    try:
        if os.path.getsize(full) > _MAX_TEXT:
            return None
        with open(full, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _counts(rows):
    add = sum(1 for r in rows if r["t"] == "add" or (r["t"] == "chg" and r["r"]))
    dele = sum(1 for r in rows if r["t"] == "del" or (r["t"] == "chg" and r["l"]))
    return add, dele


def diff(repo, path=None, staged=False, sha=None):
    """Side-by-side rows for one file, in the shape `#diffView` already renders.

    `sha` answers "what did this commit change": with a `path` the rows compare
    the commit against its first parent; without one the answer is the commit's
    `files` list only (bounded — the reader picks a file).
    """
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
    rows = _align(old, new)
    add, dele = _counts(rows)
    return {"ok": True, "path": path, "staged": staged, "sha": sha,
            "rows": rows, "add": add, "del": dele}


def _align(old, new):
    """Aligned `{t,l,r}` rows — the ONE renderer contract the diff window reads.

    `longrun.tools.edits` owns the same aligner for the edit journal; the panel
    and the journal must not drift, so this imports that function instead of
    growing a second one.
    """
    from longrun.tools.edits import rows as journal_rows
    return journal_rows(old, new)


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


# ------------------------------------------------------------------------ log

def log(repo, limit=MAX_LOG):
    """The last `limit` commits with their parents (enough to draw a graph)."""
    n = max(1, min(_int(limit, MAX_LOG) or MAX_LOG, MAX_LOG))
    r = _run(repo, ["log", "-n", str(n), "--date-order",
                    "--pretty=format:%H%x1f%h%x1f%P%x1f%an%x1f%aI%x1f%s%x1f%D"])
    if not r["ok"]:
        text = (r["err"] or "") + (r["out"] or "")
        if "does not have any commits" in text or "unknown revision" in text:
            return {"ok": True, "commits": [], "empty": True}
        return {"ok": False, "commits": [], "error": r["err"] or "git log failed"}
    commits = []
    for line in (r["out"] or "").splitlines():
        bits = line.split("\x1f")
        if len(bits) != 7:
            continue
        sha, short, parents, author, date, subject, refs = bits
        commits.append({
            "sha": sha, "short": short,
            "parents": [p[:7] for p in parents.split() if p],
            "author": author, "date": date, "subject": subject,
            "refs": [t.strip() for t in refs.split(",") if t.strip()],
        })
    return {"ok": True, "commits": commits}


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


def commit(repo, message):
    """Commit the index. The message goes in on STDIN — never through a shell."""
    msg = str(message or "").strip()
    if not msg:
        return {"ok": False, "error": "empty commit message"}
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
