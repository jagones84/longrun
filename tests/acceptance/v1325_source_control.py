#!/usr/bin/env python3
"""v1325 — Source Control panel backend: `core/repogit.py`.

The panel's whole backend, exercised against a throwaway repository under a temp
dir: status (staged/unstaged/untracked/conflicts + branch), one file's
side-by-side diff, the history window with parents, stage/unstage, discard and
commit. Plus the two guards that must never regress: a browser path cannot leave
the repository, and an agent's shell cannot reach `/api/git/*` around the tool
gate.

Deterministic, no server, no network. Run: python3 tests/acceptance/v1325_source_control.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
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
sh("config", "user.email", "v1325@example.com", cwd=root)
sh("config", "user.name", "v1325", cwd=root)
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

# --- 14. the WebUI wiring points exist (nothing auto-discovers a new pane) --
ui = open(os.path.join(REPO, "webui", "index.html"), encoding="utf-8").read()
pins = [
    ('the pane is a section', 'data-insp="git"'),
    ("the rail icon", "  git: '<circle"),
    ("the inspector loader branch", 'else if (key === "git") { loadGit(); }'),
    ("the window's saved geometry", '["#gitView", ":scope > div:first-child", "sf_win_git"]'),
    ("the command palette row", '["git", "Source Control"]'),
    ("the one-node/two-mount rule", "function _gitMount(where)"),
    ("the diff reuses the journal renderer", "function gitShowDiff(path, staged, sha)"),
    ("Ctrl+Enter commits", "ev.ctrlKey || ev.metaKey"),
]
for label, needle in pins:
    check("ui: " + label, needle in ui, needle)

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)