#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: create a worktree, and a held branch is never a dead end.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""8d5d7cd9f736 — Source Control: create a worktree, and a held branch is never a dead end.

Operator (2026-12-03), TRAE side by side: *"in repositories if i click on longrun i
can click ctrl + adding worktree and it changes the Changes menu with multiple
worktree … and also the graph changes … can you dig online as this SHOW display
mechanism is actually working and implement in longrun?"*

VS Code 1.103+ (the mechanism TRAE mirrors) documents it: each linked worktree is a
SEPARATE repository in the Source Control Repositories view, a worktree is created
from the repository's actions (Worktrees → Create Worktree), and the view then
shows that tree's own changes and history. git itself forbids one branch in two
working trees, so the panel must SHOW the holding worktree instead of attempting a
checkout that fails with "already in use" / "would be overwritten".

Pinned here:
  * `repogit.branch_worktrees` maps a branch to the linked worktree that holds it;
  * `repogit.branches` marks each such branch, so the picker never attempts it;
  * `repogit.worktree_add` creates a linked worktree (existing OR new branch, one
    prompt), refuses the impossible cases as DATA (`code:'worktree'` + path);
  * `api_v02.git_worktree` is routed at `POST /api/git/worktree` and answers the
    refreshed repository rows;
  * `webui/index.html` adds the named "create a worktree" control on a repository
    row, follows a held branch to its worktree, and shows that tree.

Deterministic, no server, no network: throwaway repo + a temp worktrees root.
Run: python3 tests/acceptance/8d5d7cd9f736_git_worktree_panel.py
"""
import os
import shutil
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

TMP = tempfile.mkdtemp(prefix="sf-v1515-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
# The panel never hard-codes where a new tree lands: the root is an env seam.
WT_ROOT = os.path.join(TMP, "worktrees")
os.environ["LONGRUN_GIT_WORKTREES_ROOT"] = WT_ROOT
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.core import api_v02               # noqa: E402

API_SRC = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
UI = _read_spa(REPO)

results = []


def check(label, ok, detail=""):
    results.append((bool(ok), label, detail))
    print(("PASS " if ok else "FAIL ") + label + ((" :: " + str(detail)) if detail else ""))


def git(cwd, *argv):
    return subprocess.run(["git", "-C", cwd] + list(argv), capture_output=True, text=True)


def build():
    root = os.path.join(TMP, "main")
    os.makedirs(root)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "8d5d7cd9f736@example.test")
    git(root, "config", "user.name", "8d5d7cd9f736")
    with open(os.path.join(root, "a.txt"), "w", encoding="utf-8") as f:
        f.write("one\n")
    git(root, "add", "a.txt")
    git(root, "commit", "-q", "-m", "first")
    return root


root = build()
real_root = os.path.realpath(root)

# --- 1. create a worktree on a NEW branch (one prompt, auto-create) ----------
made = G.worktree_add(root, "wt/feature")
new_path = os.path.realpath(os.path.join(WT_ROOT, "wt-feature"))
check("worktree_add: a missing branch is created from HEAD and checked out in the new tree",
      made.get("ok") is True and made.get("created") is True
      and os.path.realpath(made.get("worktree") or "") == new_path,
      made)
check("worktree_add: the folder really exists and carries the branch",
      os.path.isfile(os.path.join(new_path, "a.txt"))
      and git(new_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "wt/feature",
      new_path)
listed = {os.path.realpath(w["path"]): w.get("branch") for w in G.worktrees(root)}
check("worktree_add: git's own list now names the new tree (the panel's source of truth)",
      listed.get(new_path) == "wt/feature", listed)

# --- 2. the branch map + the picker's marks ----------------------------------
held_map = G.branch_worktrees(root)
check("branch_worktrees: the held branch maps to its worktree, the MAIN tree is not an answer",
      held_map.get("wt/feature") == new_path and "main" not in held_map, held_map)
brs = {b["name"]: b for b in G.branches(root)["branches"]}
check("branches: the held branch names its worktree (the picker needs no failed checkout)",
      brs.get("wt/feature", {}).get("worktree") == new_path, brs.get("wt/feature"))
check("branches: a free branch carries no worktree", brs.get("main", {}).get("worktree") is None,
      brs.get("main"))

# --- 3. every impossible add is DATA, never a dead end -----------------------
again = G.worktree_add(root, "wt/feature")
check("worktree_add: a branch another worktree holds answers `code:'worktree'` + the path",
      again.get("ok") is False and again.get("code") == "worktree"
      and os.path.realpath(again.get("worktree") or "") == new_path, again)
git(root, "branch", "wt/second")
existing = G.worktree_add(root, "wt/second")
check("worktree_add: an existing branch is checked out without creating one (created=False)",
      existing.get("ok") is True and existing.get("created") is False, existing)
collide = G.worktree_add(root, "wt/third", path=os.path.join(WT_ROOT, "wt-second"))
check("worktree_add: a path already held by a worktree is answered as that worktree",
      collide.get("ok") is False and collide.get("code") == "worktree", collide)
no_branch = G.worktree_add(root, "wt/nope", create=False)
check("worktree_add: `create:False` on a missing branch is refused, nothing is created",
      no_branch.get("ok") is False and no_branch.get("code") != "worktree"
      and not os.path.exists(os.path.join(WT_ROOT, "wt-nope")), no_branch)
spin = G.worktree_add(root, "wt/feature", create=True)
check("worktree_add: `create:True` on an existing branch is refused", spin.get("ok") is False, spin)
rel = G.worktree_add(root, "wt/rel", path="relative/dir")
check("worktree_add: a relative path is refused (never resolved against the server's cwd)",
      rel.get("ok") is False and "absolute" in (rel.get("error") or ""), rel)
dirty = os.path.join(WT_ROOT, "occupied")
os.makedirs(dirty, exist_ok=True)
with open(os.path.join(dirty, "keep.txt"), "w", encoding="utf-8") as f:
    f.write("x\n")
occupied = G.worktree_add(root, "wt/occupied", path=dirty)
check("worktree_add: a non-empty folder is refused, its files untouched",
      occupied.get("ok") is False and os.path.isfile(os.path.join(dirty, "keep.txt")), occupied)

# --- 4. the Repositories rows ------------------------------------------------
rows = G.repos(root)["repos"]
paths = {r["path"]: r for r in rows}
check("repos: the created worktree is a row flagged `worktree` with its own branch",
      bool(paths.get(new_path)) and paths[new_path].get("worktree") is True
      and paths[new_path].get("branch") == "wt/feature", paths.get(new_path))
check("repos: the main checkout is still the first row and is not a worktree",
      rows[0]["path"] == real_root and not rows[0].get("worktree"), rows[0].get("path"))

# --- 5. the route + handler --------------------------------------------------
check("api: POST /api/git/worktree is routed to git_worktree",
      '"/api/git/worktree"' in API_SRC and "git_worktree(body)" in API_SRC)
api_v02._session_ws = lambda _sid: (root, "")
created = api_v02.git_worktree({"session": "", "repo": root, "branch": "wt/api"})
check("api.git_worktree: creates the tree and answers the refreshed repository rows",
      created.get("ok") is True and any(r.get("worktree") and r.get("path")
          == os.path.realpath(created.get("worktree") or "")
          for r in created.get("repos") or []), created.get("worktree"))
redirect = api_v02.git_worktree({"session": "", "repo": root, "branch": "wt/api"})
check("api.git_worktree: asking again for the same branch selects the existing tree",
      redirect.get("ok") is False and redirect.get("code") == "worktree"
      and redirect.get("worktree"), redirect)

# --- 6. the WebUI wiring -----------------------------------------------------
check("ui: a repository row carries the NAMED create-worktree control",
      'data-git-worktree-add="1"' in UI
      and 'aria-label="\' + _attr("create a worktree from " + r.name)' in UI)
check("ui: no CREATE-worktree control on a worktree row (it holds the branch already)",
      # 2026-12-07: a worktree row now carries the lifecycle "⋯" (fork / remove), never
      # the "create a worktree from here" control — the ternary proves which one.
      '(r.worktree ? _gitWorktreeMenuHtml(r) : _gitRepoAddHtml(r))' in UI)
check("ui: the control acts on the row's repository and calls the ONE API",
      'wire("[data-git-worktree-add]", repo => gitCreateWorktree(repo))' in UI
      and 'api("POST", "/api/git/worktree"' in UI)
check("ui: a held branch in the picker FOLLOWS that worktree instead of a checkout",
      'if (b.worktree) { _gitShowWorktree(b.worktree, b.name); return; }' in UI
      and "async function _gitShowWorktree(" in UI)
check("ui: `_gitSwitch` and the create flow share that one follow path",
      UI.count("_gitShowWorktree(") >= 4)
_add_fn = UI[UI.index("function _gitRepoAddHtml("):]
_add_fn = _add_fn[:_add_fn.index("\n}\n") + 3]
check("ui: the create control is a NAMED sibling — its builder holds no `role=\"button\"`",
      "<button" in _add_fn and 'role="button"' not in _add_fn)
check("ui: the repository row BUILDER still appends it outside its own role=button div",
      '<span class="gitrepo-acts">' in UI
      and '(r.worktree ? _gitWorktreeMenuHtml(r) : _gitRepoAddHtml(r))' in UI)
check("ui: one repository still always stays selected (the panel never empties)",
      'if (!cur.length) { toast("at least one repository stays selected — tick another first");'
      in UI)

shutil.rmtree(TMP, ignore_errors=True)
failed = [i for i, (ok, _l, _d) in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
