#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: distinct lane colours, and the history is pageable.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""91bb21f53c1b — Source Control: distinct lane colours, and the history is pageable.

Two operator questions (2026-12-02): *"why the branch in the source control doesn't
have different colours? depending on which branch maybe? high contrast colours"* and
*"why the history is limited to a maximum? and if the user wants to load more in the
webui?"*. Then (2026-12-04, live graph): *"sono colori troppo simili! se non uguali
proprio"* — colouring a lane by its BRANCH NAME painted the whole main history one
hue and repeated it on anonymous merge lanes; a lane now takes its COLUMN's slot.

Pinned here:
  * `_gitHue` derives a STABLE hue from the branch NAME (the branch picker's dot)
    out of the six dedicated `--br0..5` tokens every theme defines (`--br0..5` are
    vivid on the dark themes, deepened on the light ones — 2026-12-04, operator
    asked for Trae-like contrast);
  * `_gitRefName` makes a remote twin (`origin/main`) hash like its local branch and
    `_gitRefBranch` ignores tags (`tag: v1.0` is a release, not a branch);
  * the graph lanes, the commit dot and its ref chips all carry the LANE's slot
    (`br-<column>`), and the palette has as many hues as lanes, so two lines drawn
    at the same time never share a colour;
  * `repogit.log(skip=)` walks older commits and answers an EXACT `more`;
  * `api_v02.git_log` passes `skip`; the panel draws `_GIT_PAGE` rows and offers the
    next page through `gitLoadMore` / `[data-git-more]`.

Deterministic, no server, no network.
Run: python3 tests/acceptance/91bb21f53c1b_git_branch_colors_and_history_paging.py
"""
import json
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

TMP = tempfile.mkdtemp(prefix="sf-v1484-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402

UI = _read_spa(REPO)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def sh(*argv, cwd):
    p = subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


# --- 1. the UI owns ONE hue function, fed by the branch NAME -------------------
check("ui: `_gitHue` exists and hashes the NAME (stable, never the column)",
      "function _gitHue(name)" in UI
      and "return h % _GIT_COLORS;" in UI
      and "Math.imul(h, 16777619)" in UI)
check("ui: `_gitRefName` strips `HEAD ->` and the remote prefix",
      "function _gitRefName(r)" in UI
      and '.replace(/^HEAD -> /, "").replace(/^(?:origin|upstream)\\//, "")' in UI)
check("ui: `_gitRefBranch` refuses tags (`tag: v1` is not a branch)",
      "function _gitRefBranch(refs)" in UI and '!/^tag: /.test(n)' in UI)
# 2026-12-04 (operator: "colori migliori con più contrasto? vedi Trae"): the six hues
# are a DEDICATED palette (`--br0..5`), not the muted semantic tokens — the old
# `--acc/--acc2/--ok/--info/--warn/--err` lanes read washed out on the dark themes.
# The three light themes re-point the same six hues in ONE rule so AA still holds.
check("css: the six branch hues are the dedicated `--br0..5` palette",
      all((".br-%d { --brc: var(--br%d); }" % (i, i)) in UI for i in range(6))
      and all((".gl-%d { stroke: var(--br%d); }" % (i, i)) in UI for i in range(6))
      and all((".gd-%d { fill: var(--br%d); }" % (i, i)) in UI for i in range(6)))
check("css: the default palette lives on `:root`",
      all(("--br%d: #" % i) in UI for i in range(6)))
check("css: the three light themes re-point all six hues in ONE rule",
      # 2026-12-11: `kinpaku` joined as the fourth light theme, so the rule names
      # four themes — same intent (one rule re-points every light hue for AA).
      'html[data-theme="sand"], html[data-theme="celestial"], html[data-theme="sakura"], html[data-theme="kinpaku"] {'
      in UI
      and all(("--br%d: #" % i) in UI[UI.index("celestial\"]") :]
              for i in range(6)))
check("css: a ref chip and the branch picker READ `--brc`",
      ".gitsc .gitref.brc, #gitTip .gitref.brc { color: var(--brc);" in UI
      and ".gitsc .git-branch.brc" in UI)
check("css: the tag keeps the panel accent (no `brc` class on a tag)",
      '/^tag: /.test(name) ? ""\n        : " brc br-"' in UI
      or '/^tag: /.test(name) ? ""' in UI)
# 2026-12-02 (operator, live graph: *"i colori dei rami non sono uniformi, sul ramo
# non partono dal pallino dello stesso colore"*): TRAE's rule — a dot takes the
# colour of the LINE it sits on, always. 2026-12-04 (operator: *"sono colori troppo
# simili! se non uguali proprio"*): the lane is coloured by its COLUMN, not by the
# BRANCH NAME — the name rule painted the whole main history one hue and repeated it
# on anonymous merge lanes. Columns are handed out in order, max lanes == palette
# size, so two lanes on screen can never share a colour.
_graph = UI[UI.index("function _gitGraphRow"):UI.index("function _gitCommitRow")]
check("ui: the dot takes the colour of its own lane (never a second `dotOwn` hue)",
      "const dotCol = col(row.lane);" in _graph
      and "dotOwn" not in _graph
      and 'gd gd-\' + dotCol' in _graph)
# A live column keeps ONE branch name for its whole length: an ancestor's ref must
# not repaint a line mid-way (`parents[0] && !names[lane]`).
check("ui: an ancestor ref does not rename a live column",
      "if (parents[0] && !names[lane]) names[lane] = refOf[parents[0]] || null;"
      in UI[UI.index("function _gitLanes"):UI.index("function _gitGraphRow")])
# 2026-12-07 (operator, his panel beside GitLens': *"differenze concettuali
# (gravissimo)"*): the hue comes from the BRANCH a lane carries, never from the column
# index. With `col(j) = j` the SAME branch changed colour the moment git reused a
# column for it, and two branches could share a hue — GitLens gives a ref ONE colour
# for its whole life. The slot is `_gitLaneHue(row, j)`: the branch-name hash, and for
# an anonymous merge lane the first slot no named lane of that row already owns.
# 2026-12-11 (operator, graph beside GitLens': lanes past 6 overlapped the last
# column): the old `min(maxLanes, seen + 1)` cap IS the defect — it stacked every
# extra lane onto one x — so the width is now the history's own need (`seen + 1`,
# twelve hues, no clamp) and this pin locks THAT instead of the cap.
check("ui: the lane lines take their hue from the BRANCH, never from the column",
      'const laneCls = j => "gl-" + col(j) + (rem(j) ? " gl-remote" : "");' in _graph
      and "gl ' + laneCls(j)" in _graph
      and "const col = j => _gitLaneHue(row, j);" in _graph
      and "function _gitLaneHue(row, j)" in UI
      and "Math.max(1, seen + 1)" in UI[UI.index("function _gitLanes"):UI.index("function _gitGraphRow")]
      and "Math.min(maxLanes, seen + 1)" not in UI[UI.index("function _gitLanes"):UI.index("function _gitGraphRow")])
# The three renderers (commit row, day header, WIP card) must call the SAME helper,
# otherwise the hue jumps at a header seam or on the WIP node above its tip.
check("ui: header and WIP node share the commit row's hue helper",
      "const h = 22, col = j => _gitLaneHue(row, j);" in UI
      and "const col = j => _gitLaneHue(tip, j);" in UI)
check("ui: a ref chip takes ITS row's lane hue (`brc br-<lane>`)",
      '" brc br-" + col(row.lane)' in _graph
      and '_gitHue(_gitRefName(name))' not in _graph)

# --- 2. the page is bounded, the HISTORY is not -------------------------------
check("ui: one page constant, used by the first fetch AND the next page",
      "const _GIT_PAGE = 40;" in UI
      and '"&limit=" + _GIT_PAGE' in UI
      and '"&limit=" + _GIT_PAGE + "&skip=" + drawn' in UI)
check("ui: `gitLoadMore` appends, re-reads `more`, and never assumes it",
      "async function gitLoadMore(repo)" in UI
      # 2026-12-08 (operator: "load more doesnt work"): HEAD advances between pages, so
      # `skip=drawn` can land inside drawn commits — the append DEDUPES by sha, never a
      # plain concat that repeats rows and drops others.
      and "(g.log.commits || []).concat(fresh)" in UI
      and "seen.has(c.sha)" in UI
      and "g.log.more = !!(d && d.more);" in UI)
check("ui: the footer button exists and is wired",
      'class="git-more" data-git-more="' in UI
      and 'wire("[data-git-more]", repo => gitLoadMore(repo));' in UI
      and ".gitsc .git-more {" in UI)
check("api: `/api/git/log` forwards `skip`",
      'skip=_int(q.get("skip"), 0)' in open(
          os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
          encoding="utf-8").read())

# --- 3. the backend paging, EXECUTED on a throwaway repository ----------------
root = os.path.join(TMP, "repo")
os.makedirs(root)
sh("init", "-q", cwd=root)
sh("config", "user.email", "91bb21f53c1b@example.com", cwd=root)
sh("config", "user.name", "91bb21f53c1b", cwd=root)
sh("config", "commit.gpgsign", "false", cwd=root)
for i in range(5):
    with open(os.path.join(root, "f.txt"), "w", encoding="utf-8") as f:
        f.write("line %d\n" % i)
    sh("add", "f.txt", cwd=root)
    sh("commit", "-q", "-m", "c%d" % i, "--no-gpg-sign", cwd=root)

p1 = G.log(root, limit=2, skip=0)
p2 = G.log(root, limit=2, skip=2)
p3 = G.log(root, limit=2, skip=4)
check("log: the first page is 2 commits and says more exist",
      len(p1.get("commits") or []) == 2 and p1.get("more") is True
      and [c["subject"] for c in p1["commits"]] == ["c4", "c3"], str(p1)[:160])
check("log: `skip` walks the next page without repeating a commit",
      [c["subject"] for c in (p2.get("commits") or [])] == ["c2", "c1"]
      and p2.get("more") is True, str(p2)[:160])
check("log: the last page is exact — `more` is False, never an empty next page",
      [c["subject"] for c in (p3.get("commits") or [])] == ["c0"]
      and p3.get("more") is False, str(p3)[:160])
check("log: a page larger than the history is answered whole",
      len(G.log(root, limit=60).get("commits") or []) == 5
      and G.log(root, limit=60).get("more") is False)
check("log: the page stays clamped to MAX_LOG (a caller cannot ask for 10 000)",
      len(G.log(root, limit=10000).get("commits") or []) == 5
      and "min(_int(limit, MAX_LOG) or MAX_LOG, MAX_LOG)" in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read())

# --- 4. the hue function, EXECUTED (a name is one colour, forever) ------------
if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const _GIT_COLORS = 6;
eval(grab("_gitHue"));
eval(grab("_gitRefName"));
eval(grab("_gitRefLabel"));
eval(grab("_gitRefRemote"));
eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitRefBranch"));
eval(grab("_gitLanes"));
const A = "a".repeat(40), B = "b".repeat(40), C = "c".repeat(40);
const mk = (sha, parents, refs) => ({ sha: sha, short: sha.slice(0, 7),
  parents: parents.map(p => p.slice(0, 7)), refs: refs || [], subject: "s", date: "" });
const named = _gitLanes([mk(A, [B], ["HEAD -> main"]), mk(B, [C], ["tag: v1.0"]),
                         mk(C, [], [])], 6);
console.log(JSON.stringify({
  stable: _gitHue("Experimental-Refactor") === _gitHue("Experimental-Refactor"),
  inRange: ["a", "master", "Experimental-Refactor", "feature/x", ""]
    .every(n => _gitHue(n) >= 0 && _gitHue(n) < 6),
  twins: _gitHue(_gitRefName("origin/master")) === _gitHue(_gitRefName("HEAD -> master")),
  spread: new Set(["master", "Experimental-Refactor", "haze", "sand", "forest"]
    .map(_gitHue)).size >= 2,
  name: _gitRefName("origin/feat/x"),
  branch: _gitRefBranch(["tag: v1.0", "HEAD -> haze", "origin/haze"]),
  tagOnly: _gitRefBranch(["tag: v1.0"]),
  laneNames: named.rows.map(r => r.names[0]),
}));
"""
    jsfile = os.path.join(TMP, "hue.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, _spa_tmp(REPO)],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("js: the hue is stable and inside the six-slot palette",
          bool(J) and J.get("stable") is True and J.get("inRange") is True,
          (p.stderr or p.stdout)[:200])
    check("js: a remote twin shares its local branch's colour",
          J.get("twins") is True, str(J)[:160])
    check("js: different names can get different colours",
          J.get("spread") is True, str(J)[:160])
    check("js: the ref name drops the remote prefix",
          J.get("name") == "feat/x", str(J.get("name")))
    check("js: a lane carries its branch down the line (a tag names no lane)",
          J.get("laneNames") == ["main", "main", "main"], str(J.get("laneNames")))
    check("js: a ref list names its branch and ignores the tag",
          J.get("branch") == "haze" and J.get("tagOnly") == "", str(J)[:160])
else:
    print("SKIP js: node is not installed (the hue check cannot run here)")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
