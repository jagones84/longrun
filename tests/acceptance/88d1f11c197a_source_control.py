#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control panel backend: `core/repogit.py`.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""88d1f11c197a — Source Control panel backend: `core/repogit.py`.

The panel's whole backend, exercised against a throwaway repository under a temp
dir: status (staged/unstaged/untracked/conflicts + branch), one file's
side-by-side diff, the history window with parents, stage/unstage, discard and
commit. Plus the two guards that must never regress: a browser path cannot leave
the repository, and an agent's shell cannot reach `/api/git/*` around the tool
gate.

Deterministic, no server, no network. Run: python3 tests/acceptance/88d1f11c197a_source_control.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

TMP = tempfile.mkdtemp(prefix="sf-v1325-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.tools import registry             # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def sh(*argv, cwd):
    p = subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def write(root, name, text):
    full = os.path.join(root, name)
    parent = os.path.dirname(full)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


def read(root, name):
    with open(os.path.join(root, name), encoding="utf-8") as f:
        return f.read()


root = os.path.join(TMP, "repo")
os.makedirs(root)
sh("init", "-q", cwd=root)
sh("config", "user.email", "88d1f11c197a@example.com", cwd=root)
sh("config", "user.name", "88d1f11c197a", cwd=root)
sh("config", "commit.gpgsign", "false", cwd=root)

# --- 1. an empty repository answers instead of raising -----------------------
st = G.status(root)
check("status: a fresh repo answers ok", st.get("ok") is True, str(st)[:200])
check("status: a fresh repo has no rows",
      not st["staged"] and not st["unstaged"] and not st["untracked"], str(st.get("counts")))
lg = G.log(root)
check("log: a repo with no commits is an empty list, not an error",
      lg.get("ok") is True and lg.get("commits") == [], str(lg)[:160])

# --- 2. stage + commit through the module -----------------------------------
write(root, "a.txt", "one\n")
s1 = G.stage(root, ["a.txt"])
check("stage: a new file reaches the index",
      s1.get("ok") is True and [r["path"] for r in s1["status"]["staged"]] == ["a.txt"],
      str(s1.get("status", {}).get("counts")))
c1 = G.commit(root, "first")
check("commit: returns the new sha", c1.get("ok") is True and len(c1.get("sha") or "") == 40,
      str(c1)[:200])
lg = G.log(root)
check("log: one commit, no parents",
      len(lg["commits"]) == 1 and lg["commits"][0]["parents"] == [],
      str(lg["commits"])[:200])
check("status: clean after the commit",
      G.status(root)["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0,
                                   "conflicted": 0})
check("status: the branch is named, not guessed",
      bool(G.status(root)["branch"]) and G.status(root)["branch"] != "HEAD",
      G.status(root)["branch"])

# --- 3. modify + untracked, with counts -------------------------------------
write(root, "a.txt", "one\ntwo\n")
write(root, "b.txt", "new file\n")
st = G.status(root)
mod = [r for r in st["unstaged"] if r["path"] == "a.txt"]
check("status: a modified file is unstaged with its counts",
      len(mod) == 1 and mod[0]["add"] == 1 and mod[0]["del"] == 0, str(mod))
check("status: a new file is untracked",
      [r["path"] for r in st["untracked"]] == ["b.txt"], str(st["untracked"]))

# --- 4. diff rows follow the ONE {t,l,r} contract ---------------------------
d = G.diff(root, "a.txt")
add_rows = [r for r in d["rows"] if r["t"] == "add"]
check("diff: the added line is an `add` row",
      any(r["r"] == "two" for r in add_rows) and d["add"] == 1, str(d.get("rows"))[:200])
check("diff: every row carries the renderer's three keys",
      all(set(r) == {"t", "l", "r"} for r in d["rows"]), str(d["rows"][:1]))

# --- 5. stage / unstage round trip -----------------------------------------
up = G.stage(root, ["a.txt"])
check("stage: the row moves to staged",
      [r["path"] for r in up["status"]["staged"]] == ["a.txt"]
      and not up["status"]["unstaged"], str(up["status"]["counts"]))
d2 = G.diff(root, "a.txt", staged=True)
check("diff --staged: the same change against HEAD",
      any(r["t"] == "add" and r["r"] == "two" for r in d2["rows"]), str(d2["rows"])[:200])
down = G.stage(root, ["a.txt"], unstage=True)
check("unstage: the row leaves the index",
      not down["status"]["staged"]
      and [r["path"] for r in down["status"]["unstaged"]] == ["a.txt"],
      str(down["status"]["counts"]))

# --- 6. discard restores a tracked file and deletes an untracked one --------
res = G.discard(root, ["a.txt", "b.txt"])
check("discard: ok", res.get("ok") is True, str(res)[:200])
check("discard: the tracked file is back at HEAD", read(root, "a.txt") == "one\n",
      repr(read(root, "a.txt")))
check("discard: the untracked file is gone", not os.path.exists(os.path.join(root, "b.txt")))
check("discard: the tree is clean again",
      G.status(root)["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0,
                                   "conflicted": 0})

# --- 7. the path guard refuses everything outside the repository -----------
for bad in (["../escape.txt"], ["/etc/passwd"], [".git/config"], [], ["src/../../x"]):
    out = G.stage(root, bad)
    check("guard: stage refuses %r" % (bad,), out.get("ok") is False, str(out)[:140])
for bad in (["../escape.txt"], ["/etc/passwd"], [".git/config"]):
    out = G.discard(root, bad)
    check("guard: discard refuses %r" % (bad,), out.get("ok") is False, str(out)[:140])
check("guard: nothing was staged by a refused call",
      G.status(root)["counts"]["staged"] == 0)

# --- 8. an empty message commits nothing -----------------------------------
n_before = len(G.log(root)["commits"])
write(root, "a.txt", "one\nthree\n")
G.stage(root, ["a.txt"])
empty = G.commit(root, "   \n  ")
check("commit: an empty message is refused", empty.get("ok") is False, str(empty)[:140])
check("commit: nothing was created", len(G.log(root)["commits"]) == n_before)

# --- 9. a merge commit reports two parents ---------------------------------
base = G.status(root)["branch"]
G.commit(root, "second")
sh("checkout", "-q", "-b", "feat", cwd=root)
write(root, "f.txt", "feature\n")
G.stage(root, ["f.txt"])
G.commit(root, "feature work")
sh("checkout", "-q", base, cwd=root)
write(root, "g.txt", "base\n")
G.stage(root, ["g.txt"])
G.commit(root, "base work")
sh("merge", "-q", "--no-ff", "feat", "-m", "merge feat", cwd=root)
lg = G.log(root)
check("log: the merge commit reports two parents",
      len(lg["commits"][0]["parents"]) == 2, str(lg["commits"][0]["parents"]))
check("log: the graph window carries author/date/subject/refs",
      all(k in lg["commits"][0] for k in ("short", "author", "date", "subject", "refs")),
      str(sorted(lg["commits"][0])))

# --- 10. a commit diff answers files, and one file with rows ---------------
head = G.log(root)["commits"][0]["sha"]
cd = G.diff(root, sha=head)
check("diff --sha: the commit lists its files",
      {f["path"] for f in cd["files"]} >= {"f.txt"} or
      {f["path"] for f in cd["files"]} >= {"g.txt"}, str(cd["files"]))
cd1 = G.diff(root, path="f.txt", sha=head)
check("diff --sha --path: rows for that file",
      bool(cd1["rows"]) and any(r["t"] == "add" and r["r"] == "feature" for r in cd1["rows"]),
      str(cd1.get("rows"))[:160])

# --- 11. repository resolution: workspace first, then the fallback ---------
plain = os.path.join(TMP, "plain")
os.makedirs(plain)
r1 = G.resolve(plain, root)
check("resolve: a non-repo workspace falls back to the harness repo",
      r1.get("is_repo") is True and r1.get("target") == "fallback"
      and os.path.realpath(r1["root"]) == os.path.realpath(root), str(r1))
r2 = G.resolve(root, root)
check("resolve: a repo workspace wins", r2.get("target") == "workspace", str(r2))
r3 = G.resolve(plain, plain)
check("resolve: two non-repos answer is_repo False",
      r3.get("is_repo") is False and r3.get("ok") is False, str(r3))
check("toplevel: a missing folder is None", G.toplevel(os.path.join(TMP, "nope")) is None)

# --- 12. the agent's shell cannot reach /api/git around the tool gate ------
for cmd in ("curl -s http://127.0.0.1:8790/api/git/commit -d '{}'",
            "wget -qO- http://127.0.0.1:8790/api/git/stage"):
    decision, why = registry.classify("shell.exec", {"command": cmd})
    check("deny: shell cannot %s" % cmd.split()[0] + " the git control API",
          decision == "denied", "%s :: %s" % (decision, why))
decision, why = registry.classify("shell.exec", {"command": "git status"})
check("deny: a plain git status is still allowed to reach the tool gate",
      decision != "denied", "%s :: %s" % (decision, why))

# --- 13. the HTTP handlers wire the module to the session's repository ------
from longrun.core import api_v02 as A        # noqa: E402

A._session_ws = lambda sid: (root, None)     # the resolver is checked above (12)
st_view = A.git_status({"session": "s1"})
check("handler status: names the repo it read",
      st_view.get("ok") is True and st_view.get("target") == "workspace"
      and {"staged", "unstaged", "branch", "counts"} <= set(st_view),
      str(st_view.get("target")))
check("handler log: returns the commits",
      A.git_log({"session": "s1", "limit": 5}).get("ok") is True
      and len(A.git_log({"session": "s1", "limit": 5})["commits"]) <= 5)
write(root, "a.txt", "one\nthree\nfour\n")
check("handler diff: rows for the file",
      any(r["t"] == "add" for r in A.git_diff({"session": "s1", "path": "a.txt"})["rows"]))
check("handler diff: a bogus commit id is refused before git",
      A.git_diff({"session": "s1", "sha": "--help"}).get("ok") is False
      and "bad commit id" in A.git_diff({"session": "s1", "sha": "--help"})["error"])
check("handler stage: stages the file",
      [r["path"] for r in A.git_stage({"session": "s1", "paths": ["a.txt"]})["status"]["staged"]]
      == ["a.txt"])
check("handler commit: commits and returns a sha",
      A.git_commit({"session": "s1", "message": "via the handler"}).get("ok") is True)
check("handler discard: refuses an escaping path",
      A.git_discard({"session": "s1", "paths": ["../x"]}).get("ok") is False)

# --- 15. long unchanged runs collapse into ONE `skip` row -------------------
# Operator defect: *"the diff is wrong, I see all the diff instead of specific
# diffs"*. `edits.rows` emits EVERY line, so a two-line change in a 40-line file
# painted the whole file. `collapse_rows` folds a long unchanged run into one marker;
# these are pure-function checks so the fold is pinned exactly.
def _row(t, l, r):
    return {"t": t, "l": l, "r": r}


_long = [_row("ctx", str(i), str(i)) for i in range(20)]
col = G.collapse_rows(_long + [_row("add", "", "X")] + _long, context=3)
check("collapse: each long unchanged run becomes exactly ONE skip row",
      len([r for r in col if r["t"] == "skip"]) == 2, str([r["t"] for r in col]))
check("collapse: the changed line is untouched",
      any(r["t"] == "add" and r["r"] == "X" for r in col))
check("collapse: a skip row carries how many lines it hides (20 - 2*3)",
      col[3]["t"] == "skip" and col[3]["n"] == 20 - 2 * 3, str(col[3]))
check("collapse: a skip row keeps the renderer's keys plus `n`",
      set(col[3]) == {"l", "r", "t", "n"}, str(sorted(col[3])))
_short = [_row("ctx", "a", "a"), _row("add", "", "b"), _row("ctx", "c", "c")]
check("collapse: a short run is left EXACTLY as it was (small files unchanged)",
      G.collapse_rows(_short, context=3) == _short)
check("collapse: no skip row appears when every gap is small",
      not any(r["t"] == "skip" for r in G.collapse_rows(_short, context=3)))

# --- 16. the same fold reaches the panel through `diff` ---------------------
write(root, "big.txt", "".join("line %d\n" % i for i in range(1, 41)))
G.stage(root, ["big.txt"])
G.commit(root, "add big")
_lines = [("line %d" % i) for i in range(1, 41)]
_lines[19] = "line 20 CHANGED"
write(root, "big.txt", "".join(l + "\n" for l in _lines))
d = G.diff(root, "big.txt")
check("diff: a one-line change in a 40-line file folds into skip rows",
      any(r["t"] == "skip" for r in d["rows"]), str(len(d["rows"])))
check("diff: the changed line survives the fold",
      any("CHANGED" in (r.get("r") or "") for r in d["rows"]), str(d["rows"])[-200:])
check("diff: only a little context survives around the change (<= 2*2*3 ctx rows)",
      len([r for r in d["rows"] if r["t"] == "ctx"]) <= 2 * 2 * 3,
      str(len([r for r in d["rows"] if r["t"] == "ctx"])))
check("diff: the change is still counted in add/del",
      d["add"] + d["del"] >= 1, "%d/%d" % (d["add"], d["del"]))
G.discard(root, ["big.txt"])   # drop the unstaged edit so later sections see a clean tree

# --- 17. `staged_stats` feeds the AI writer the STAGED change ---------------
write(root, "s.txt", "alpha\nbeta\n")
G.stage(root, ["s.txt"])
ss = G.staged_stats(root)
check("staged_stats: names the branch and lists the staged file",
      bool(ss["branch"]) and [f["path"] for f in ss["files"]] == ["s.txt"],
      str(ss.get("files")))
check("staged_stats: the body is the staged hunk (`git diff --cached`)",
      "s.txt" in ss["diff"] and "+beta" in ss["diff"], ss["diff"][:160])
G.commit(root, "stage s")
ss2 = G.staged_stats(root)
check("staged_stats: nothing staged reads empty (no error, no stale file)",
      ss2["files"] == [] and ss2["diff"] == "" and ss2["truncated"] is False, str(ss2)[:160])

# --- 18. amend: fold the index into HEAD (the one history rewrite) ----------
write(root, "am.txt", "first\n")
G.stage(root, ["am.txt"])
G.commit(root, "amend target")
n_am = len(G.log(root)["commits"])
head_before = G.log(root)["commits"][0]["sha"]
write(root, "am.txt", "first\nsecond\n")
G.stage(root, ["am.txt"])
am = G.amend(root)
check("amend: rewrites HEAD and reports the new sha (staged change folded in)",
      am.get("ok") is True and am.get("amended") is True and am["sha"] != head_before,
      str(am)[:160])
check("amend: the commit COUNT does not grow", len(G.log(root)["commits"]) == n_am)
check("amend: the tree is clean afterwards",
      G.status(root)["counts"] == {"staged": 0, "unstaged": 0, "untracked": 0,
                                   "conflicted": 0})
check("amend: with nothing staged and no message keeps the message (git allows a no-op rewrite)",
      G.amend(root).get("subject") == "amend target", str(G.amend(root))[:140])
am3 = G.amend(root, "a rewritten subject")
check("amend: a message alone rewrites the last commit's subject",
      am3.get("ok") is True and am3["subject"] == "a rewritten subject", str(am3)[:160])

# --- 19. branches: list, create, switch (the picker's backend) --------------
rb = os.path.join(TMP, "repo2")
os.makedirs(rb)
sh("init", "-q", "-b", "main", cwd=rb)
sh("config", "user.email", "88d1f11c197a@example.com", cwd=rb)
sh("config", "user.name", "88d1f11c197a", cwd=rb)
sh("config", "commit.gpgsign", "false", cwd=rb)
write(rb, "one.txt", "one\n")
G.stage(rb, ["one.txt"])
G.commit(rb, "first")
brs = G.branches(rb)
check("branches: the current branch is first and marked current",
      brs["ok"] and brs["branches"] and brs["branches"][0]["current"] is True
      and brs["branches"][0]["name"] == "main", str(brs.get("branches")))
check("branches: a branch row carries name/upstream/ahead/behind/sha/subject",
      all(k in brs["branches"][0] for k in
          ("name", "current", "upstream", "ahead", "behind", "sha", "subject")),
      str(sorted(brs["branches"][0])))
sw = G.switch(rb, "feature/x", create=True)
check("switch: creates and checks out a new branch",
      sw.get("ok") is True and sw.get("created") is True
      and G.status(rb)["branch"] == "feature/x", str(sw)[:160])
check("switch: switching back to an existing branch works",
      G.switch(rb, "main").get("ok") is True and G.status(rb)["branch"] == "main")
check("branches: two local branches are now listed",
      {b["name"] for b in G.branches(rb)["branches"]} >= {"main", "feature/x"})
for bad in ("-D", "bad name", "a..b", "x.lock", "foo//bar", "end/", "..", ""):
    out = G.switch(rb, bad)
    check("switch: refuses the branch name %r" % (bad,), out.get("ok") is False,
          str(out)[:120])
check("_safe_branch: accepts a normal name, rejects `..`",
      G._safe_branch("feature/good_1") == "feature/good_1"
      and G._safe_branch("bad..name") is None)

# --- 20. fetch / pull / push against a real local remote ---------------------
remote = os.path.join(TMP, "remote.git")
os.makedirs(remote)
sh("init", "-q", "-b", "main", "--bare", cwd=remote)
sh("remote", "add", "origin", remote, cwd=rb)
pu = G.push(rb)
check("push: an upstream-less branch is PUBLISHED (`-u origin`)",
      pu.get("ok") is True and pu.get("published") is True and pu.get("branch") == "main",
      str(pu)[:200])
check("push: the upstream is set afterwards", G.status(rb)["upstream"] == "origin/main",
      G.status(rb)["upstream"])
check("fetch: refreshes without error", G.fetch(rb).get("ok") is True)
clone = os.path.join(TMP, "clone")
sh("clone", "-q", remote, clone, cwd=TMP)
sh("config", "user.email", "88d1f11c197a@example.com", cwd=clone)
sh("config", "user.name", "88d1f11c197a", cwd=clone)
sh("config", "commit.gpgsign", "false", cwd=clone)
write(clone, "two.txt", "two\n")
G.stage(clone, ["two.txt"])
G.commit(clone, "from the clone")
G.push(clone)
pl = G.pull(rb)
check("pull: fast-forwards from the upstream", pl.get("ok") is True, str(pl)[:200])
check("pull: the upstream's new file arrived", os.path.exists(os.path.join(rb, "two.txt")))
# now diverge: a local commit in rb and another pushed from the clone
write(rb, "local.txt", "local\n")
G.stage(rb, ["local.txt"])
G.commit(rb, "local work")
write(clone, "remote.txt", "remote\n")
G.stage(clone, ["remote.txt"])
G.commit(clone, "remote work")
G.push(clone)
G.fetch(rb)
dv = G.pull(rb)
check("pull: a diverged branch is refused, flagged `diverged`, never merged",
      dv.get("ok") is False and dv.get("diverged") is True, str(dv)[:220])
check("pull: the local commit is untouched by the refused pull",
      any(c["subject"] == "local work" for c in G.log(rb)["commits"]))

# --- 21. tags: newest first, name + sha + subject ---------------------------
tg0 = G.tags(rb)
check("tags: an untagged repo answers an empty list", tg0["ok"] is True and tg0["tags"] == [])
sh("tag", "v1.0.0", cwd=rb)
tg = G.tags(rb)
check("tags: returns the tag with its target sha and subject",
      tg["ok"] and any(t["name"] == "v1.0.0" and t["sha"] for t in tg["tags"]),
      str(tg.get("tags")))
check("tags: `limit` bounds the list", len(G.tags(rb, limit=1)["tags"]) == 1)

# --- 22. the AI commit-message surface is registered and gathers the staged diff
from longrun.gen import surfaces as SF          # noqa: E402
from longrun.gen import generate as GEN         # noqa: E402
from longrun.memory import stores               # noqa: E402

gcs = SF.resolve("git.commit_message")
check("gen: the commit-message surface is registered (one registry)",
      gcs is not None and gcs.id == "git.commit_message" and gcs.kind == SF.GENERATE
      and gcs.session_scoped is False and gcs.apply == "replace", str(gcs))
check("gen: its prompt describes the change the commit will contain",
      "commit MESSAGE" in gcs.system and "this commit will contain" in gcs.system)
sess = stores.get_or_create_session(None, title="git-ctx", workspace=rb)
write(rb, "staged_for_ai.txt", "hello\n")
G.stage(rb, ["staged_for_ai.txt"])
ctx = GEN.context_for(SF.resolve("git.commit_message"), {"session": sess["id"]})
check("gen ctx: gathers the STAGED change of the session's repo",
      bool(ctx.get("branch"))
      and [f["path"] for f in (ctx.get("files") or [])] == ["staged_for_ai.txt"]
      and ctx.get("scope") == "staged"
      and "staged_for_ai.txt" in (ctx.get("diff") or ""), str(ctx)[:220])
G.stage(rb, ["staged_for_ai.txt"], unstage=True)   # untracked again, index empty
ctx2 = GEN.context_for(SF.resolve("git.commit_message"), {"session": sess["id"]})
check("gen ctx: nothing staged still describes the working tree Commit will commit",
      [f["path"] for f in (ctx2.get("files") or [])] == ["staged_for_ai.txt"]
      and ctx2.get("scope") == "working"
      and "Commit stages and commits" in (ctx2.get("note") or ""), str(ctx2)[:240])
G.discard(rb, ["staged_for_ai.txt"])               # clean tree
ctx3 = GEN.context_for(SF.resolve("git.commit_message"), {"session": sess["id"]})
check("gen ctx: a CLEAN tree says so instead of an empty diff",
      ctx3.get("files") == [] and "clean" in (ctx3.get("note") or ""), str(ctx3)[:200])

# --- 23. Sync Changes: outgoing/incoming rows + the one-act sync -------------
# Operator defect: *"i see 5 changes to sync in longrun but into the longrun panel
# source control i cant see any of them traced and no sync button"*. The working
# tree was clean, so the panel painted "working tree clean" while five commits
# waited to be pushed, and there was no single sync act at all.
rs = os.path.join(TMP, "sync_repo")
os.makedirs(rs)
sh("init", "-q", "-b", "main", cwd=rs)
sh("config", "user.email", "88d1f11c197a@example.com", cwd=rs)
sh("config", "user.name", "88d1f11c197a", cwd=rs)
sh("config", "commit.gpgsign", "false", cwd=rs)
write(rs, "a.txt", "a\n")
G.stage(rs, ["a.txt"])
G.commit(rs, "one")
st0 = G.status(rs)
check("status: a branch with commits and no upstream is flagged `unpublished` (Publish)",
      st0["unpublished"] is True and st0["outgoing"] == [], str(st0.get("unpublished")))
remote2 = os.path.join(TMP, "sync_remote.git")
os.makedirs(remote2)
sh("init", "-q", "-b", "main", "--bare", cwd=remote2)
sh("remote", "add", "origin", remote2, cwd=rs)
G.push(rs)
write(rs, "b.txt", "b\n")
G.stage(rs, ["b.txt"])
G.commit(rs, "two")
st1 = G.status(rs)
check("status: an ahead branch lists the OUTGOING commit by short sha + subject",
      st1["ahead"] == 1 and len(st1["outgoing"]) == 1
      and st1["outgoing"][0]["subject"] == "two" and st1["outgoing"][0]["short"],
      str(st1.get("outgoing")))
for _i in range(60):
    write(rs, "bulk.txt", "bulk %d\n" % _i)
    G.stage(rs, ["bulk.txt"])
    G.commit(rs, "bulk %d" % _i)
st1big = G.status(rs)
check("status: the OUTGOING list covers the whole ahead range (61 rows for 61 ahead, no silent cap)",
      st1big["ahead"] == 61 and len(st1big["outgoing"]) == 61,
      "ahead=%s rows=%s" % (st1big.get("ahead"), len(st1big.get("outgoing") or [])))
sy = G.sync(rs)
check("sync: pushes the outgoing commit and names the steps that ran",
      sy.get("ok") is True and sy.get("pushed") is True
      and [s["verb"] for s in sy.get("steps", [])] == ["fetch", "push"], str(sy)[:220])
st1b = G.status(rs)
check("sync: the branch is level with its upstream afterwards (nothing left to sync)",
      st1b["ahead"] == 0 and st1b["outgoing"] == [], str(st1b.get("outgoing")))
cl2 = os.path.join(TMP, "sync_clone")
sh("clone", "-q", remote2, cl2, cwd=TMP)
sh("config", "user.email", "88d1f11c197a@example.com", cwd=cl2)
sh("config", "user.name", "88d1f11c197a", cwd=cl2)
sh("config", "commit.gpgsign", "false", cwd=cl2)
write(cl2, "c.txt", "c\n")
G.stage(cl2, ["c.txt"])
G.commit(cl2, "three")
G.push(cl2)
G.fetch(rs)
st2 = G.status(rs)
check("status: a behind branch lists the INCOMING commit",
      st2["behind"] == 1 and len(st2["incoming"]) == 1
      and st2["incoming"][0]["subject"] == "three", str(st2.get("incoming")))
sy2 = G.sync(rs)
check("sync: fast-forwards when behind and takes the upstream's file",
      sy2.get("ok") is True and sy2.get("pulled") is True
      and os.path.exists(os.path.join(rs, "c.txt")), str(sy2)[:220])
write(rs, "d.txt", "d\n")
G.stage(rs, ["d.txt"])
G.commit(rs, "local d")
write(cl2, "e.txt", "e\n")
G.stage(cl2, ["e.txt"])
G.commit(cl2, "remote e")
G.push(cl2)
G.fetch(rs)
sy3 = G.sync(rs)
check("sync: a diverged branch stops with `diverged` AFTER the pull and pushes nothing",
      sy3.get("ok") is False and sy3.get("diverged") is True
      and [s["verb"] for s in sy3.get("steps", [])] == ["fetch", "pull"], str(sy3)[:260])
check("sync: the diverged branch kept its local commit (never merged)",
      any(c["subject"] == "local d" for c in G.log(rs)["commits"]))
check("sync: an empty argument answers instead of raising",
      G.sync(os.path.join(TMP, "not-a-repo")).get("ok") is False)

# --- 23b. the FULL commit message (the hover card reads it) ------------------
# Operator: *"passando il mouse sul commit deve vedere tutto il testo del commit"*.
# `%b` is multi-line, so the log is split on a RECORD separator (`\x1e`), never line
# by line — one commit with a body must not become extra rows.
mr = os.path.join(TMP, "msg_repo")
os.makedirs(mr)
sh("init", "-q", "-b", "main", cwd=mr)
sh("config", "user.email", "88d1f11c197a@example.com", cwd=mr)
sh("config", "user.name", "88d1f11c197a", cwd=mr)
sh("config", "commit.gpgsign", "false", cwd=mr)
write(mr, "m.txt", "m\n")
G.stage(mr, ["m.txt"])
G.commit(mr, "feat: a subject line\n\n* first bullet\n* second bullet\n")
mlog = G.log(mr)
mtop = mlog["commits"][0]
check("log: a multi-line commit keeps its BODY (record separator, not line parsing)",
      mtop["subject"] == "feat: a subject line"
      and "* first bullet" in mtop["body"] and "* second bullet" in mtop["body"],
      str(mtop)[:240])
check("log: the multi-line body does not split the commit into extra rows",
      len(mlog["commits"]) == 1, str(len(mlog["commits"])))
write(mr, "n.txt", "n\n")
G.stage(mr, ["n.txt"])
one = G.commit(mr, "one line")
check("log: a one-line commit answers an empty body (the card hides that block)",
      one.get("ok") is True and G.log(mr)["commits"][0]["body"] == "",
      str(G.log(mr)["commits"][0])[:160])

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("route: POST /api/git/sync is declared in the handler",
      '"/api/git/sync"' in api_src and "def git_sync(body)" in api_src)
check("handler sync: a repo with no remote answers ok=False instead of raising",
      A.git_sync({"session": "s1"}).get("ok") is False)

# --- 14. the WebUI wiring points exist (nothing auto-discovers a new pane) --
ui = _read_spa(REPO)
pins = [
    ('the pane is a section', 'data-insp="git"'),
    ("the rail icon", "  git: '<circle"),
    ("the inspector loader branch", 'else if (key === "git") { loadGit(); }'),
    ("the window's saved geometry", '["#gitView", ":scope > div:first-child", "sf_win_git"]'),
    ("the command palette row", '["git", "Source Control"]'),
    ("the one-node/two-mount rule", "function _gitMount(where)"),
    # 2026-12-04: the SAME window also shows one file between two checkouts (a/b).
    ("the diff reuses the journal renderer", "async function gitShowDiff(path, staged, sha, repo, a, b)"),
    ("Ctrl+Enter commits", "ev.ctrlKey || ev.metaKey"),
    # P0 — the diff folds unchanged runs (the operator saw "all the diff")
    ("the skip-row renderer", 'r.t === "skip"'),
    ("the skip-row CSS", ".diffrow.r-skip"),
    # P1 — the ✨ AI commit message (surface `git.commit_message`)
    ("the commit-message ✨ host", 'class="gitspark"'),
    ('the ✨ mounts the commit-message surface',
     'mountSparkle(host, "git.commit_message"'),
    # P2 — the sync toolbar (fetch / pull / publish)
    ("the fetch control", 'data-git-fetch="1"'),
    ("the pull control", 'data-git-pull="1"'),
    ("the push/publish control", 'data-git-push="1"'),
    ("the sync function", "async function gitSync(verb, repo)"),
    ("the publish label follows the upstream", 'st.upstream ? "Push" : "Publish"'),
    # P3 — the branch picker (VS Code / GitLens anatomy)
    ("the branch picker control", 'data-git-branch="1"'),
    ("the branch menu", "async function gitBranchMenu(anchor, repo)"),
    ("the branch switch", "async function _gitSwitch(name, create, repo)"),
    ("the create-branch flow", "async function _gitNewBranch(repo)"),
    # P4 — amend + tags
    ("the amend control", 'data-git-amend="1"'),
    ("the amend function", "async function gitAmend(repo)"),
    ("the tags loader", '"/api/git/tags?" + _gitQFor(sid, g.path)'),
    ("the tags section", '"git-tag"'),
    # P5 — Sync Changes + the outgoing/incoming commit list
    ("the Sync Changes control", 'data-git-sync="1"'),
    ("the sync function", "async function gitSyncChanges(repo)"),
    ("the one-act sync route", '"/api/git/sync"'),
    ("the outgoing/incoming list", "function _gitToSyncHtml(st, repo)"),
    ("a commit row opens its files", "function _gitCommitRow(c, glyph, repo)"),
    ("the to-sync section is rendered", "_gitToSyncHtml(st, repo)"),
    # The commit hover card: the WHOLE message, styled, pointer-transparent.
    ("the hover card renderer", "function _gitTipShow(ev, row)"),
    ("the hover card is bound on mouseenter", 'row.addEventListener("mouseenter"'),
    ("the hover card shows the subject + body", "gittip-body"),
    ("the hover card floats above the panel", "#gitTip { position: fixed"),
    ("the hover card never takes the pointer", "pointer-events: none; }"),
    # Trae-shaped card: relative age + absolute stamp, author avatar, sha footer.
    ("the relative-age helper", "function _gitRel(iso)"),
    ("the relative age reads like Trae", '" minutes ago"'),
    ("the absolute stamp helper", "function _gitAbs(iso)"),
    ("the header carries the author + when", "gittip-head"),
    ("the short sha sits in the footer", "gittip-foot"),
    # Positioned in LAYOUT px against the app's CSS zoom → never off-screen.
    ("the card divides the viewport by the UI zoom", "const vw = window.innerWidth / z, vh = window.innerHeight / z;"),
    ("the card clamps inside the viewport", "left = Math.max(8, Math.min(left, vw - w - 8));"),
    # Typography: the rail row is NOT the largest text (chat is 12.5px).
    ("the session row font is 12px", "white-space: nowrap; font-size: 12px; font-weight: 500; }"),
    ("the rail counts unpushed commits", '(ahead ? " · ↑" + ahead : "")'),
    ("the sync button carries the count", '"git-sync-n"'),
]
for label, needle in pins:
    check("ui: " + label, needle in ui, needle)

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)