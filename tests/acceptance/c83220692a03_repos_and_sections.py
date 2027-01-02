#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Source Control panel's Repositories list (many checkouts, one panel).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""c83220692a03 — the Source Control panel's Repositories list (many checkouts, one panel).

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
Run: python3 tests/acceptance/c83220692a03_repos_and_sections.py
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
    sh("config", "user.email", "c83220692a03@example.com", cwd=path)
    sh("config", "user.name", "c83220692a03", cwd=path)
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
ui = _read_spa(REPO)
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
    # 2026-12-09: the call also passes the row + lane width so the expanded block
    # paints the continuous lanes. The claim (files expand UNDER the row) stands.
    ("a commit expands its files UNDER the row",
     "_gitCommitFilesHtml(repo, row, lanes.width)"),
    # 2026-12-13: the block gained a lane-gutter variant (` gitcfiles-lanes`
    # appended when lanes are painted), so the literal `class="gitcfiles"` with
    # closing quote is gone — match the class stem instead.
    ("the files block is nested", 'class="gitcfiles'),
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
      "function _gitDisclosure(key, title, count, body, closed)" in ui
      and '_gitDisclosure("graph|" + g.path' in ui
      and '_gitSecHtml("graph", "Graph"' in ui
      and "graphBody" in ui)
# 2026-12-04 (operator: "what is this? … can it be collapsed?"): the tag list is a
# nested disclosure FOLDED by default — this checkout owns 48 self-evolution tags
# (`evo/base-*`, `evo/restore-*`, `evo/watchdog-failed-*`) and the open list buried
# the history. The count stays on the header, the open state is remembered per repo.
check("ui: the tag list is a folded nested disclosure (never a loose list)",
      # 2026-12-07: the Tags section became a CONTROL surface — a create/push bar
      # plus per-tag actions — so its disclosure body is now `tagBar + (rows | the
      # empty state)` instead of a bare `tags.map(...).join("")`. The INTENT is
      # unchanged (one folded `_gitDisclosure` keyed `tags|<repo>`, closed by
      # default), so the pin is re-pointed at the new body, not weakened.
      '_gitDisclosure("tags|" + repo, "Tags", tags.length' in ui
      and "no tags yet</div>'), true);" in ui
      and "const open = key in GIT_STATE.open ? GIT_STATE.open[key] : !closed;" in ui)
check("ui: each repository fetches ITS OWN history",
      '_gitQFor(sid, g.path) + "&limit=" + _GIT_PAGE' in ui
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
                                        "d4e47fcad01a_webui_script_balance.py"),
                           encoding="utf-8").read())

# --- 6. the lane layout, EXECUTED (a merge opens its column, a linear run stays 1) ---
# The operator: *"nel caso di merge di diversi branch successivi la grafica la voglio
# vedere così"* (GitLens). The algorithm is JS, so it is run for real: the two
# functions are lifted from `index.html` and fed a linear, a merge and a nested-merge
# history; a wrong lane (the old full-sha key) drew four parallel lines.
import json          # noqa: E402
import shutil        # noqa: E402

if shutil.which("node"):
    _js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0, j = src.indexOf("{", i);
  for (let k = j; k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const _GIT_ROW_H = 44, _GIT_LANE_W = 22, _GIT_COLORS = 6;
// 2026-12-07 (GitLens parity): the dot radius is its own constant (`r=4` + the 2px
// background stroke = GitLens' 10px dot). The probe declares it because it evaluates
// `_gitGraphRow` in isolation, outside the source's constant block.
const _GIT_DOT_R = 4;
const _GIT_DOT_JOIN = 4.5;
// 2026-12-18: `_gitGraphRow` caps the inline refs at `_GIT_REF_MAX`; the probe runs it
// in isolation, so declare the constant beside the other mirrored ones.
const _GIT_REF_MAX = 3;
const GIT_STATE = { sha: null };
function esc(s) { return String(s == null ? "" : s); }
function _attr(s) { return esc(s); }
// 2026-12-05: _gitGraphRow now reads the multi-select state (11d0df93d949's review
// selection); the lanes probe stubs it — the probe tests LANES, not selection.
// GIT_STATE is already declared above (`const GIT_STATE = { sha: null };`).
GIT_STATE.msel = GIT_STATE.msel || [];
function _gitMsel() { return GIT_STATE.msel; }
function _gitMselHas() { return false; }
function _gitRepo() { return "/r"; }
// 2026-12-07 (GitLens parity): _gitGraphRow now paints a two-line row with an
// avatar / merge glyph and a relative time. The probe tests LANES, not that
// decoration, so the helpers are stubbed — without them eval throws a
// ReferenceError and all six lane checks go red.
function _gitInitials(n) { return "AA"; }
function _gitIdenticon(n) { return '<span class="gitgav gitidicon"></span>'; }
function _gitAvatar(n) { return '<span class="gitgav gitidicon"></span>'; }
function _gitMergeGlyph() { return ""; }
function _gitAgo() { return ""; }
function _gitAbs() { return ""; }
// 2026-12-08: _gitGraphRow now also paints the git-note balloon (`_gitNoteMark`, the
// agent-notes feature 3437f395); the probe tests LANES, not notes, so stub it — without
// it every lane check died on a ReferenceError (`_gitNoteMark is not defined`).
function _gitNoteMark() { return ""; }
// 2026-12-09: the row now also paints the WORKER chip (`_gitActorChip`); the probe
// tests LANES, not attribution, so stub it — the same fix `_gitNoteMark` needed.
function _gitActorChip() { return ""; }
eval(grab("_gitHue"));
eval(grab("_gitRefName"));
eval(grab("_gitRefBranch"));
// 2026-12-18: `_gitLanes` gained the remote-only lane flag (`rems[]`) — it scans the
// refs through `_gitRefRemote` (-> `_gitRefLabel`) and flags each lane through
// `_gitRefRemoteOnly`. Load all three or eval throws ReferenceError and the probe
// prints nothing (the lane checks then read an empty object).
eval(grab("_gitRefLabel"));
eval(grab("_gitRefRemote"));
eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitLanes"));
// 2026-12-07 (GitLens parity): the row now takes its hue from the BRANCH name
// (`_gitLaneHue`), not from the column index, so the probe must load it or every
// lane check dies on a ReferenceError.
eval(grab("_gitLaneHue"));
eval(grab("_gitGraphRow"));
const A = "a".repeat(40), B = "b".repeat(40), C = "c".repeat(40),
      D = "d".repeat(40), M = "1".repeat(40), M2 = "2".repeat(40);
const mk = (sha, parents) => ({ sha: sha, short: sha.slice(0, 7),
  parents: parents.map(p => p.slice(0, 7)), subject: "s", date: "2026-11-28", refs: [] });
const cases = {
  linear: [mk(A, [B]), mk(B, [C]), mk(C, [])],
  merge: [mk(M, [A, B]), mk(A, [C]), mk(B, [C]), mk(C, [])],
  nested: [mk(M2, [M, D]), mk(M, [A, B]), mk(D, [C]), mk(A, [C]), mk(B, [C]), mk(C, [])],
};
const out = {};
for (const k in cases) {
  const l = _gitLanes(cases[k], 6);
  out[k] = { width: l.width, rows: l.rows.map(r => ({ lane: r.lane, curves: r.curves,
    incoming: r.incoming })) };
}
// 2026-12-26: the row is TWO svgs now — the stretched lane svg and the fixed
// node layer after it — so the probe keeps the WHOLE row; the checks below
// read the lane geometry from the first and the merge ring from the second.
out.svg = _gitGraphRow(_gitLanes(cases.merge, 6).rows[0], 2, "/r");
console.log(JSON.stringify(out));
"""
    _jsfile = os.path.join(TMP, "lanes.js")
    with open(_jsfile, "w", encoding="utf-8") as f:
        f.write(_js)
    _p = subprocess.run(["node", _jsfile, _spa_tmp(REPO)],
                        capture_output=True, text=True, timeout=60)
    try:
        L = json.loads(_p.stdout.strip() or "{}")
    except ValueError:
        L = {}
    check("lanes: the algorithm runs", bool(L), (_p.stderr or _p.stdout)[:200])
    check("lanes: a linear history is ONE column",
          L.get("linear", {}).get("width") == 1
          and all(r["lane"] == 0 and not r["curves"] for r in L["linear"]["rows"]),
          str(L.get("linear"))[:160])
    _m = L.get("merge", {})
    check("lanes: a merge opens a SECOND column at its dot",
          _m.get("width") == 2 and _m.get("rows", [{}])[0].get("curves") == [1],
          str(_m)[:200])
    check("lanes: the merged branch CONVERGES into the shared parent (no line under it)",
          _m.get("rows", [{}])[-1].get("incoming") == [1],
          str(_m.get("rows", [])[-1:]))
    check("lanes: successive merges open three columns and close both",
          L.get("nested", {}).get("width") == 3
          and L["nested"]["rows"][-1].get("incoming") == [1, 2],
          str(L.get("nested", {}).get("rows", [])[-1:]))
    _svg = L.get("svg", "")
    # 2026-12-07 (GitLens parity): the coordinates are DERIVED from `_GIT_LANE_W`
    # (`cx(j) = 8 + j * _GIT_LANE_W`), so a geometry change moves the probe with the
    # renderer instead of leaving a hard-coded pitch behind. The dot is a merge ring
    # (`gdm`) and takes the hue of the branch its lane carries.
    _PITCH = 22          # mirrors `_GIT_LANE_W` in the probe's constant block
    _x0 = 8
    _h = 44
    _mid = _h // 2
    _join = _mid             # 2026-12-26: the curve runs to the node CENTRE; the
    # fixed-geometry node layer paints over its end, so the join holds at any
    # row height (the old `_GIT_DOT_R + 0.5` edge stop drifted under stretch).
    check("lanes: the row paints the first parent down and runs the branch curve into the merge node centre",
          ('class="gl gl-0" x1="%d" y1="%d" x2="%d" y2="%d"' % (_x0, _mid, _x0, _h)) in _svg
          and ('class="gl gl-1" d="M%d %d' % (_x0, _join)) in _svg
          and 'gdm' in _svg, _svg[:220])
else:
    print("SKIP lanes: node is not installed (the JS check cannot run here)")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
