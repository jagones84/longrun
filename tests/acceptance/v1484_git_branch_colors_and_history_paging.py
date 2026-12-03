#!/usr/bin/env python3
"""v1484 — Source Control: a branch has its OWN colour, and the history is pageable.

Two operator questions (2026-12-02): *"why the branch in the source control doesn't
have different colours? depending on which branch maybe? high contrast colours"* and
*"why the history is limited to a maximum? and if the user wants to load more in the
webui?"*.

Pinned here:
  * `_gitHue` derives a STABLE hue from the branch NAME (so `master` and
    `Experimental-Refactor` never trade colours between two renders) out of the six
    semantic tokens every theme defines — no invented colour;
  * `_gitRefName` makes a remote twin (`origin/main`) hash like its local branch and
    `_gitRefBranch` ignores tags (`tag: v1.0` is a release, not a branch);
  * the ref chips, the commit dot and the branch picker all carry `br-<hue>`;
  * `repogit.log(skip=)` walks older commits and answers an EXACT `more`;
  * `api_v02.git_log` passes `skip`; the panel draws `_GIT_PAGE` rows and offers the
    next page through `gitLoadMore` / `[data-git-more]`.

Deterministic, no server, no network.
Run: python3 tests/acceptance/v1484_git_branch_colors_and_history_paging.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1484-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402

UI = open(os.path.join(REPO, "webui", "index.html"), encoding="utf-8").read()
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
# The palette is the SIX semantic tokens every theme defines — no new colour, so the
# nine themes hold (sand/celestial are light: invented hues would fail AA there).
check("css: the six branch hues are the theme's own semantic tokens",
      all((".br-%d { --brc: var(--%s); }" % (i, tok)) in UI
          for i, tok in enumerate(("acc", "acc2", "ok", "info", "warn", "err"))))
check("css: a ref chip and the branch picker READ `--brc`",
      ".gitsc .gitref.brc, #gitTip .gitref.brc { color: var(--brc);" in UI
      and ".gitsc .git-branch.brc" in UI)
check("css: the tag keeps the panel accent (no `brc` class on a tag)",
      '/^tag: /.test(name) ? ""\n        : " brc br-"' in UI
      or '/^tag: /.test(name) ? ""' in UI)
# 2026-12-02 (operator, live graph: *"i colori dei rami non sono uniformi, sul ramo
# non partono dal pallino dello stesso colore"*): TRAE's rule — a dot takes the
# colour of the LINE it sits on, always. The old code let a dot take its own ref's
# hue (`dotOwn`) while the lane above it carried a DIFFERENT branch's hue, which is
# precisely the dot/line mismatch the operator reported.
_graph = UI[UI.index("function _gitGraphRow"):UI.index("function _gitCommitRow")]
check("ui: the dot takes the colour of its own lane (never a second `dotOwn` hue)",
      "const dotCol = laneHue(row.lane) >= 0 ? laneHue(row.lane) : col(row.lane);" in _graph
      and "dotOwn" not in _graph
      and 'gd gd-\' + dotCol' in _graph)
# A live column keeps ONE branch name for its whole length: an ancestor's ref must
# not repaint a line mid-way (`parents[0] && !names[lane]`).
check("ui: an ancestor ref does not rename a live column",
      "if (parents[0] && !names[lane]) names[lane] = refOf[parents[0]] || null;"
      in UI[UI.index("function _gitLanes"):UI.index("function _gitGraphRow")])
# The lane LINES carry the branch hue too; a lane with no branch keeps its column's
# slot (`laneCls`), so an anonymous ancestor line is still drawn and distinguishable.
check("ui: the lane lines are coloured by the branch they carry",
      "const laneHue = j => {" in _graph
      and "return n ? _gitHue(_gitRefName(n)) : -1;" in _graph
      and '"gl-" + (hue >= 0 ? hue : col(j))' in _graph
      and "gl ' + laneCls(j)" in _graph)
check("ui: every ref chip carries `brc br-<hue>`",
      '" brc br-" + _gitHue(_gitRefName(name))' in _graph
      and '_gitHue(_gitRefName(name))' in UI)

# --- 2. the page is bounded, the HISTORY is not -------------------------------
check("ui: one page constant, used by the first fetch AND the next page",
      "const _GIT_PAGE = 40;" in UI
      and '"&limit=" + _GIT_PAGE' in UI
      and '"&limit=" + _GIT_PAGE + "&skip=" + drawn' in UI)
check("ui: `gitLoadMore` appends, re-reads `more`, and never assumes it",
      "async function gitLoadMore(repo)" in UI
      and "(g.log.commits || []).concat(page)" in UI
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
sh("config", "user.email", "v1484@example.com", cwd=root)
sh("config", "user.name", "v1484", cwd=root)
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
    p = subprocess.run(["node", jsfile, os.path.join(REPO, "webui", "index.html")],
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
