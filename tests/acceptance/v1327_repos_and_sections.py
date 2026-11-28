#!/usr/bin/env python3
"""v1327 — the Source Control panel's Repositories list (many checkouts, one panel).

Operator: *"anche repositories va aperto ci possono essere piu repositories nel
workspace, magari annidate … se cambio repository al click tutto il resto dei changes
si aggiorna a quel repository … nel caso di nested, se sono in parallelo possiamo
avere changes multipli … la commit history … deve essere menu collassabile … se
clicco su un commit deve aprirmi i file modificati e se clicco sui file nell'history
devo vedere il diff panel"*.

Pins:
  * `repogit.repos` discovers the workspace repo AND its nested ones (bounded depth,
    skipped folders), each row carrying a cheap outline (branch / ahead / changes);
  * `_git_target(session, repo)` accepts a discovered root and REFUSES anything
    outside the session workspace;
  * every git route forwards `repo`; the WebUI sends it on every call;
  * the panel is three collapsible sections and the Graph is ALWAYS rendered;
  * a commit row opens its files nested under it; a file row opens the diff;
  * the commit-box ✨ has a real target (30px / 20px glyph).

Deterministic, no server, no network.
Run: python3 tests/acceptance/v1327_repos_and_sections.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1327-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.core import api_v02 as A          # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def sh(*argv, cwd):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


def mkrepo(path, commit=True):
    os.makedirs(path, exist_ok=True)
    sh("init", "-q", "-b", "main", cwd=path)
    sh("config", "user.email", "v1327@example.com", cwd=path)
    sh("config", "user.name", "v1327", cwd=path)
    sh("config", "commit.gpgsign", "false", cwd=path)
    if commit:
        with open(os.path.join(path, "a.txt"), "w", encoding="utf-8") as f:
            f.write("one\n")
        sh("add", "-A", cwd=path)
        sh("commit", "-qm", "first", cwd=path)
    return path


WS = os.path.join(TMP, "ws")
main = mkrepo(WS)
nested = mkrepo(os.path.join(WS, "src", "Matrix"))
deep_ok = mkrepo(os.path.join(WS, "tools", "inner"))          # depth 2 → found
deep_skip = mkrepo(os.path.join(WS, "a", "b", "c", "deep"))    # depth 4 → pruned
venv = mkrepo(os.path.join(WS, ".venv", "lib"))                # skipped folder
outside = mkrepo(os.path.join(TMP, "outside-repo"))
with open(os.path.join(nested, "work.txt"), "w", encoding="utf-8") as f:
    f.write("dirty\n")
with open(os.path.join(main, "main.txt"), "w", encoding="utf-8") as f:
    f.write("dirty\n")

# --- 1. discovery -------------------------------------------------------------
found = G.repos(WS)
paths = [r["path"] for r in found["repos"]]
real = {os.path.realpath(p) for p in paths}
check("repos: the workspace repository comes first",
      os.path.realpath(paths[0]) == os.path.realpath(main), paths[0])
check("repos: a NESTED repository is discovered (and flagged nested)",
      os.path.realpath(nested) in real
      and any(os.path.realpath(r["path"]) == os.path.realpath(nested) and r["nested"]
              for r in found["repos"]), str(paths))
check("repos: depth 2 is still inside the scan", os.path.realpath(deep_ok) in real)
check("repos: depth 4 is OUTSIDE the scan (bounded)", os.path.realpath(deep_skip) not in real)
check("repos: a repo inside .venv is not listed", os.path.realpath(venv) not in real)
check("repos: a repository OUTSIDE the workspace is never listed",
      os.path.realpath(outside) not in real)
row_main = next(r for r in found["repos"] if os.path.realpath(r["path"]) == os.path.realpath(main))
row_nested = next(r for r in found["repos"] if os.path.realpath(r["path"]) == os.path.realpath(nested))
check("repos: each row carries branch + change count (the list is readable before a click)",
      row_main["branch"] == "main" and row_main["changes"] >= 1
      and row_nested["branch"] == "main" and row_nested["changes"] == 1,
      "%s/%s" % (row_main.get("changes"), row_nested.get("changes")))
check("repos: the scan is capped", len(found["repos"]) <= G._REPO_LIMIT)

# --- 2. outline ----------------------------------------------------------------
out = G.outline(nested)
check("outline: one status answers branch + counts + the change total",
      out["ok"] and out["branch"] == "main" and out["counts"]["untracked"] == 1
      and out["changes"] == 1, str(out)[:200])
check("outline: a folder that is not a repo answers ok=False",
      G.outline(TMP).get("ok") is False)

# --- 3. the repo selector is fenced -------------------------------------------
A._session_ws = lambda sid: (WS, None)
t_main = A._git_target("s")
t_nested = A._git_target("s", nested)
check("target: no repo resolves like before (the workspace repo)",
      t_main.get("is_repo") is True and t_main.get("target") == "workspace",
      str(t_main)[:160])
check("target: a discovered root is accepted and named `selected`",
      t_nested.get("is_repo") is True and t_nested.get("target") == "selected"
      and os.path.realpath(t_nested["root"]) == os.path.realpath(nested),
      str(t_nested)[:200])
refused = A._git_target("s", outside)
check("target: a repository OUTSIDE the session workspace is refused",
      refused.get("is_repo") is False and refused.get("target") == "refused"
      and "outside" in (refused.get("error") or ""), str(refused)[:200])
check("target: a plain folder is refused (not a repo)",
      A._git_target("s", TMP).get("is_repo") is False)

# --- 4. handlers honour `repo` -------------------------------------------------
st_nested = A.git_status({"session": "s", "repo": nested})
check("handler status: reads the SELECTED repository",
      st_nested.get("ok") is True
      and os.path.realpath(st_nested.get("root") or "") == os.path.realpath(nested)
      and st_nested.get("target") == "selected", str(st_nested.get("root")))
check("handler log: the selected repo's history",
      A.git_log({"session": "s", "repo": nested, "limit": 5}).get("ok") is True)
check("handler branches: the selected repo's branches",
      any(b["current"] for b in (A.git_branches({"session": "s", "repo": nested})
                                 .get("branches") or [])))
rp = A.git_repos({"session": "s"})
check("handler repos: the list answers the same rows",
      rp.get("ok") and any(os.path.realpath(r["path"]) == os.path.realpath(nested)
                           for r in rp.get("repos") or []), str(rp)[:160])
check("handler repos: refusing an outside repo never opens it",
      A.git_status({"session": "s", "repo": outside}).get("ok") is False)

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("api: the repos route exists", '"/api/git/repos"' in api_src)
check("api: every git handler passes the selected repo",
      api_src.count('_git_target(b.get("session"), b.get("repo"))') >= 9
      and api_src.count('_git_target(q.get("session"), q.get("repo"))') >= 5)

# --- 5. the WebUI: sections, repo switch, commit -> files -> diff --------------
ui = open(os.path.join(REPO, "webui", "index.html"), encoding="utf-8").read()
pins = [
    ("the section renderer", "function _gitSecHtml(key, title, count, body)"),
    ("the Repositories section", '"repos", "Repositories"'),
    ("the Changes section", '_gitSecHtml("changes"'),
    ("the Graph section", '"graph", "Graph"'),
    ("the section state is persisted", 'localStorage.setItem("sf_git_sec"'),
    ("the repo switch", "function _gitSetRepo(path)"),
    ("the multi-repo picker", "function _gitToggleRepo(path, on)"),
    ("a repository checkbox", 'data-git-pick="'),
    ("a repo row is clickable", 'data-git-repo="' + "' + _attr(r.path)"),
    ("the repo row handler", 'p.querySelectorAll("[data-git-repo]")'),
    ("one Changes group per ticked repository", "function _gitGroupHtml(g, multi)"),
    ("every POST names the repo", "function _gitBody(extra, repo)"),
    ("every GET names the repo", "function _gitQFor(sid, repo)"),
    ("the graph is ALWAYS rendered (no wide-only gate)",
     'p.classList.contains("wide")'),
    ("the graph is not hidden outside the wide window",
     ".gitsc .git-graph { display: none; }"),
    ("a commit expands its files UNDER the row",
     "row.c.sha === GIT_STATE.sha ? h + _gitCommitFilesHtml(repo) : h"),
    ("the files block is nested", 'class="gitcfiles"'),
    ("a file row opens the diff", "data-git-cfile="),
    ("a commit row is keyboard reachable", 'row.onkeydown = ev =>'),
    ("the sparkle has a 30px target", ".gitsc .gen-bar .gen-spark { width: 30px"),
    ("the sparkle glyph is 20px", ".gitsc .gen-bar .gen-spark svg { width: 20px; height: 20px; }"),
    ("the split commit button", "function gitCommitMenu(anchor, repo)"),
    ("the commit menu offers amend / push / sync",
     '"Commit (Amend)"' ),
]
for label, needle in pins:
    present = needle in ui
    if label.startswith("the graph is ALWAYS") or label.startswith("the graph is not hidden"):
        present = not present          # the WIDE-ONLY gate must be GONE
    check("ui: " + label, present, needle)

# The git slice must never build a query/body without the repo.
_slice = ui[ui.index("const GIT_STATE"):ui.index("async function approveDiff")]
check("ui: no query is built with a bare `session=` (only the per-repo builder does)",
      _slice.count('"session=" + encodeURIComponent(_gitSession())') == 0
      and '"session=" + sid' in _slice)
check("ui: _gitQFor is the ONE query builder (every GET goes through it)",
      _slice.count("_gitQFor(") >= 6 and _slice.count("function _gitQFor(sid, repo)") == 1,
      "count=%d" % _slice.count("_gitQFor("))
check("ui: _gitBody is used by every write of the panel", _slice.count("_gitBody(") >= 8,
      "count=%d" % _slice.count("_gitBody("))
# Trae's order inside a group: the verb ICONS sit in the head row, then the commit
# box, then the nested collapsible "Changes" that holds the files.
_group = ui[ui.index("function _gitGroupHtml"):ui.index("function _gitRender")]
check("ui: the verb icons precede the commit box (Trae's head row)",
      _group.index('data-git-fetch="1"') < _group.index('class="gitspark"'))
check("ui: the nested Changes disclosure follows the commit box",
      _group.index('class="gitspark"') < _group.index("_gitFilesHtml(repo, lists, n)"))
check("ui: the files live in a COLLAPSIBLE disclosure, not loose in the group",
      "function _gitFilesHtml(repo, lists, n)" in ui and 'class="gfld"' in ui
      and 'data-git-sec="' + "' + _attr(key) + '" in ui)
check("ui: the verbs are ICONS, not text buttons",
      "'>Fetch</button>'" not in ui and "'>Pull</button>'" not in ui
      and "function _gitIcon(name)" in ui and 'class="ghost gita git-ic"' in ui)
check("ui: exactly ONE chevron — no second span, the inspector marker is the one",
      ".gsec-chev" not in ui
      and "#inspector details > summary::before" in ui      # the rail's single marker
      and ".gitsc.wide details > summary::before" in ui)     # the window draws the same
# The lane layout keys BOTH sides by the short sha: a full-sha key never matched a
# parent, so a linear history drew four parallel lines (operator's screenshot).
_lanes = ui[ui.index("function _gitLanes(commits, maxLanes)"):ui.index("function _gitGraphRow")]
check("ui: the graph lanes compare short shas on BOTH sides",
      'const sk = p => String(p || "").slice(0, 7);' in _lanes
      and "const parents = (c.parents || []).map(sk);" in _lanes
      and "lanes.indexOf(k)" in _lanes and "lanes.indexOf(c.sha)" not in _lanes)
# Multi-repository: ONE expandable Graph per ticked checkout, each with its own log.
check("ui: one nested Graph block per repository",
      "function _gitDisclosure(key, title, count, body)" in ui
      and '_gitDisclosure("graph|" + g.path' in ui
      and '_gitSecHtml("graph", "Graph"' in ui
      and "graphBody" in ui)
check("ui: each repository fetches ITS OWN history",
      '_gitQFor(sid, g.path) + "&limit=40"' in ui
      and '_gitQFor(sid, g.path))) || { tags: [] }' in ui)
# The row carries Trae's overflow commands, and the verb icons cannot be crushed
# into empty boxes by `#inspector button.ghost`'s padding.
check("ui: the repository overflow menu exists (stage all / discard all / copy / open)",
      'data-git-menu="1"' in ui and "function gitRepoMenu(anchor, repo)" in ui
      and '"Stage all changes"' in ui and '"Discard all changes"' in ui)
check("ui: the icon buttons keep a 24px box and a 15px glyph inside the inspector",
      "#inspector .gitsc .gita.git-ic { width: 24px; height: 24px;" in ui
      and ".gitsc .git-ic svg { width: 15px; height: 15px; flex: 0 0 auto; }" in ui)
# ONE Changes header: the lists inside carry no second "changes · N" caption.
check("ui: no duplicate `changes · N` caption inside a group",
      'git-cap">changes · ' not in _group)
# Trae's section order: Changes (the act) on top, then Repositories, then Graph.
_render = ui[ui.index("function _gitRender"):ui.index("function _gitLanes")]
check("ui: Changes is the FIRST section (Trae's order)",
      _render.index('_gitSecHtml("changes"') < _render.index('_gitSecHtml("repos"')
      < _render.index('_gitSecHtml("graph"'))
check("ui: several ticked repos render one group each",
      "groups.map(g => _gitGroupHtml(g, multi))" in _render)
# The ✨ must describe what Commit will contain, not "nothing is staged".
gen_src = open(os.path.join(REPO, "src", "longrun", "gen", "generate.py"),
               encoding="utf-8").read()
check("gen: the commit-message surface reads `commit_scope` (the working tree too)",
      "repogit.commit_scope(target[\"root\"])" in gen_src
      and "nothing is staged — the operator will stage" not in gen_src)
check("gen: a named repo is fenced before it is read",
      "repository outside the session workspace" in gen_src)
# `commit_scope` answers what the panel's Commit will contain (the ✨'s reading).
cs = G.commit_scope(nested)
check("repogit: commit_scope describes the working tree when nothing is staged",
      cs.get("scope") == "working"
      and any(f["path"] == "work.txt" for f in cs.get("files") or []),
      str(cs)[:200])
check("ui: the signed-inline script PARSES (the freeze was a quote typo)",
      "node_parse" in open(os.path.join(REPO, "tests", "acceptance",
                                        "v504_webui_script_balance.py"),
                           encoding="utf-8").read())

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
