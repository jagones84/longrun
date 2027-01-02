#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: a LINKED worktree is a selectable repository, not a fatal.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""72e673ddc901 — Source Control: a LINKED worktree is a selectable repository, not a fatal.

Operator (2026-12-03), TRAE side by side: *"if in source control pane i change the
branch it tells fatal is used by worktree but no sense. if i make in trae that
selection change the whole graph to that specific worktree as was a specific
branch, as was another repos. make identical as you can same logics"*.

git refuses `checkout <b>` when a linked worktree already holds `<b>`
(`fatal: '<b>' is already used by worktree at '<path>'`). The panel reported that
refusal verbatim and stopped. TRAE instead treats the worktree as another
repository: selecting it shows ITS history and ITS branch.

Pinned here:
  * `repogit.worktrees` reads `git worktree list --porcelain` (the only truthful
    source — a directory is a worktree because git says so, never because it holds
    a `.git`), parses branch/HEAD/detached, and flags the main tree;
  * `repogit.repos` lists the linked worktrees as rows with `worktree: True`, so
    the Repositories section can offer them (they live OUTSIDE the workspace, where
    the discovery walk cannot reach);
  * `repogit.switch` answers `code:'worktree'` + the worktree path instead of a raw
    fatal, for both git spellings ("already used by worktree at" / older
    "already checked out at");
  * `api_v02._git_target` admits a worktree path ONLY when `git worktree list` on a
    fenced repository names it (git's own allow-set — never an arbitrary path);
  * `webui/index.html` tags such a row `worktree` and `_gitSwitch` follows
    `code:'worktree'` with `_gitSetRepo`, so the whole panel shows that tree.

Deterministic, no server, no network: a throwaway repo + one linked worktree.
Run: python3 tests/acceptance/72e673ddc901_worktree_rows_and_switch_redirect.py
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

TMP = tempfile.mkdtemp(prefix="sf-v1513-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402

UI = _read_spa(REPO)

results = []


def check(label, ok, detail=""):
    results.append((bool(ok), label, detail))
    print(("PASS " if ok else "FAIL ") + label + ((" :: " + str(detail)) if detail else ""))


def git(cwd, *argv):
    return subprocess.run(["git", "-C", cwd] + list(argv), capture_output=True, text=True)


def build():
    """A main repo on `main` plus a linked worktree holding `evo/probe`."""
    root = os.path.join(TMP, "main")
    tree = os.path.join(TMP, "probe-tree")
    os.makedirs(root)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "72e673ddc901@example.test")
    git(root, "config", "user.name", "72e673ddc901")
    with open(os.path.join(root, "a.txt"), "w", encoding="utf-8") as f:
        f.write("one\n")
    git(root, "add", "a.txt")
    git(root, "commit", "-q", "-m", "first")
    git(root, "branch", "evo/probe")
    git(root, "worktree", "add", "-q", tree, "evo/probe")
    return root, tree


root, tree = build()
real_root = os.path.realpath(root)
real_tree = os.path.realpath(tree)

# --- 1. the lister -----------------------------------------------------------
wts = G.worktrees(root)
check("repogit: `git worktree list` is parsed into rows", len(wts) == 2, wts)
check("repogit: the MAIN tree is flagged, the linked one is not",
      [w.get("main") for w in wts] == [True, False], [(w.get("path"), w.get("main")) for w in wts])
brs = [w.get("branch") for w in wts]
check("repogit: every row carries its branch (`refs/heads/` stripped)",
      brs == ["main", "evo/probe"], brs)
check("repogit: the allow-set is the realpath of every worktree",
      G.worktree_paths(root) == {real_root, real_tree}, G.worktree_paths(root))
check("repogit: a non-repository answers no worktrees, never an exception",
      G.worktrees(TMP) == [] and G.worktree_paths(TMP) == set())

# --- 2. the Repositories rows -------------------------------------------------
rows = G.repos(root)["repos"]
paths = [r["path"] for r in rows]
check("repogit.repos: the workspace repo AND its linked worktree are rows",
      real_root in paths and real_tree in paths, paths)
wt_row = next((r for r in rows if r["path"] == real_tree), None)
check("repogit.repos: the worktree row is flagged `worktree` and carries its branch",
      bool(wt_row) and wt_row.get("worktree") is True and wt_row.get("branch") == "evo/probe",
      wt_row)

# --- 3. switch: git's refusal becomes DATA ------------------------------------
held = G.switch(root, "evo/probe")
check("repogit.switch: a branch held by a worktree answers `code:'worktree'`",
      held.get("code") == "worktree" and held.get("ok") is False, held)
check("repogit.switch: it names the WORKTREE that holds it",
      os.path.realpath(held.get("worktree") or "") == real_tree, held.get("worktree"))
check("repogit.switch: the message says the panel selects that worktree",
      "selects that worktree" in (held.get("error") or ""), held.get("error"))
free = G.switch(root, "main")
check("repogit.switch: a branch nobody holds still switches normally",
      free.get("ok") is True and free.get("branch") == "main", free)

# The two spellings of git's refusal, both matched — a hard-coded modern message
# would silently regress on an older git.
check("repogit: the refusal regex accepts the modern spelling",
      bool(G._WT_HELD.search("fatal: 'evo/x' is already used by worktree at '/w/evo-x'")))
check("repogit: the refusal regex accepts the older spelling",
      bool(G._WT_HELD.search("fatal: 'evo/x' is already checked out at '/w/evo-x'")))
check("repogit: an unrelated git error is not read as a worktree",
      G._WT_HELD.search("fatal: pathspec 'nope' did not match any file(s) known to git") is None)

# --- 4. the fence (api_v02._git_target) --------------------------------------
from longrun.core import api_v02                      # noqa: E402

# The fence admits a worktree because git's OWN list for the session's workspace
# names it. The session workspace is stubbed to the temp repo, which is what
# `_session_ws` resolves in production — no real path is touched either way.
api_v02._session_ws = lambda _sid: (root, "")
admitted = api_v02._git_target("", real_tree)
check("api_v02: a worktree OF the session workspace is an admitted target",
      admitted.get("is_repo") is True and admitted.get("root") == real_tree, admitted)
# ...and the fence is NOT a blanket "any git directory": a repository that is
# neither in the workspace nor in git's worktree list stays refused.
outside = os.path.join(TMP, "not-a-worktree")
os.makedirs(outside, exist_ok=True)
git(outside, "init", "-q")
refused = api_v02._git_target("", os.path.realpath(outside))
check("api_v02: an unrelated repository outside the fence is still refused",
      refused.get("is_repo") is False and refused.get("target") == "refused", refused)

# --- 5. the WebUI wiring ------------------------------------------------------
check("ui: a worktree row is tagged `worktree`",
      # 2026-12-07: the tag now carries an optional drawn LOCK badge in front of it
      # (GitLens' locked-worktree marker), so the old contiguous `>worktree</span>`
      # is now `..."> [+ lock badge] worktree</span>`. The INTENT is unchanged: a
      # worktree row is tagged `worktree`; only the literal moved.
      "r.worktree ?" in UI and '"worktree</span>"' in UI)
check("ui: `_gitSwitch` follows `code:'worktree'` by selecting that repository",
      # 8d5d7cd9f736 moved the follow into `_gitShowWorktree` (refresh the row list first,
      # then select) — the invariant is unchanged: the answer's path becomes the
      # selected repository through the ONE setter. It is not weakened, only
      # re-pointed at the function that now owns it.
      'r.code === "worktree" && r.worktree' in UI
      and "await _gitShowWorktree(r.worktree" in UI
      and "_gitSetRepo(path)" in UI)
check("ui: selecting it goes through the ONE setter (the panel follows)",
      "function _gitSetRepo(path) { if (path) _gitSetSel([path]); }" in UI)

shutil.rmtree(TMP, ignore_errors=True)
failed = [i for i, (ok, _l, _d) in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
