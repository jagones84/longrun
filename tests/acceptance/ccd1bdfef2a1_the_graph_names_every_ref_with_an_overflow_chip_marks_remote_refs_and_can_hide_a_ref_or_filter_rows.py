#!/usr/bin/env python3
"""ccd1bdfef2a1 — the Graph names EVERY ref, marks a remote one, and can hide a ref or
filter the rows.

WHY (2026-12-18, operator, his panel beside a GitLens screenshot: *"i don't see origins
maybe … do you find improvements to that GRAPH longrun to be made?"* — GitLens' own row
carried a `+1` chip and a `Hide` action, Longrun's row capped the refs at two with no
sign the rest existed):

  * a row named only the FIRST TWO refs (`slice(0, 2)`), so a commit carrying a local
    branch + its remote twin + a tag hid the tail silently. It now draws `_GIT_REF_MAX`
    chips and collapses the tail into ONE `+N` chip whose tooltip names them, while the
    container tooltip always carries the FULL list;
  * a remote-tracking ref looked exactly like a local one. A chip now keeps its
    `origin/` prefix, reads dashed/dimmer, and a lane whose branch exists ONLY as a
    remote tip (no local branch carries that name) is drawn DIFFERENTLY (`gl-remote`,
    dashed) — a remote TWIN still shares its local branch's line, never a second one;
  * there was NO way to quiet a busy graph. One hide mechanism (`sf_git_hidden:<session>`,
    per repository) is written by three doors — the `×` on a ref chip, the "hide remotes"
    shortcut, and the "N hidden · show" reset — and a row FILTER narrows the window.

Both view transforms are applied to the commit list BEFORE `_gitLanes`, so the lanes are
recomputed on the visible set and no line is left dangling.

Deterministic: read the shipped sources, plus the lane transform EXECUTED in node.
Run: python3 tests/acceptance/ccd1bdfef2a1_the_graph_names_every_ref_with_an_overflow_chip_marks_remote_refs_and_can_hide_a_ref_or_filter_rows.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GIT = os.path.join(REPO, "webui", "assets", "app", "20-git.js")
CSS = os.path.join(REPO, "webui", "assets", "app.css")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


src = _read(GIT)
css = _read(CSS)
_graph = src[src.index("function _gitGraphRow"):src.index("function _gitCommitRow")]
_lanes = src[src.index("function _gitLanes"):src.index("function _gitGraphRow")]

# --- 1. every ref is named, the tail is one `+N` chip ------------------------
check("js: the chip cap is a named constant, not a hard `slice(0, 2)`",
      "const _GIT_REF_MAX = 3;" in src
      and "refNames.slice(0, _GIT_REF_MAX)" in _graph
      and ".slice(0, 2).map(r => String(r)" not in src)
check("js: the tail collapses into ONE `+N` chip naming the rest in its tooltip",
      "gitref-more" in _graph and "restRefs.length" in _graph
      and "restRefs.join(\" · \")" in _graph)
check("js: the refs container tooltip always carries the FULL list",
      "refNames.join(\" · \")" in _graph and "const refNames = (c.refs || []).map(_gitRefLabel);" in _graph)

# --- 2. a remote ref is TOLD APART, the twin is not a second line ------------
check("js: `_gitRefLabel` keeps the `origin/` prefix, `_gitRefRemote` names remote refs",
      "function _gitRefLabel(r)" in src and "function _gitRefRemote(r)" in src
      and "!/^tag: /.test(n) && /^(?:origin|upstream)\\//.test(n)" in src)
check("js: a remote chip reads dashed (a class, not a second colour)",
      '(_gitRefRemote(name) ? " gitref-remote" : "")' in _graph
      and ".gitref.gitref-remote" in css and "border-style: dashed;" in css)
check("js: `_gitLanes` flags a REMOTE-ONLY lane (no local branch carries the name)",
      "localOf[_gitRefName(r)] = 1" in _lanes
      and "const lanes = [], names = [], hues = [], rems = [], rows = [];" in _lanes
      and "rems[lane] = remFlag(refOf[k])" in _lanes
      and "rems: rsnap," in _lanes)
check("js: the row draws that lane dashed (`gl-remote`), the twin keeps its line",
      "const rem = j => !!((row.rems || [])[j]);" in _graph
      and 'const laneCls = j => "gl-" + col(j) + (rem(j) ? " gl-remote" : "");' in _graph
      and ".gitsc .gitg .gl-remote { stroke-dasharray: 4 3;" in css)

# --- 3. ONE hide mechanism, three doors + the row filter ---------------------
check("js: the hidden set is ONE store, per session AND per repository",
      'function _gitGraphKey() { return "sf_git_hidden:" + (sessionId || "default"); }' in src
      and "function _gitHidden(repo)" in src and "function _gitSetHidden(repo, list)" in src)
check("js: the three doors write that SAME set",
      "function _gitHideRef(repo, name)" in src and "_gitSetHidden(repo, cur)" in src
      and "function _gitHideRemotes(repo)" in src and "function _gitUnhide(repo)" in src)
check("js: the doors are wired through the panel's one `wire` helper",
      'wire("[data-git-hide-ref]", (repo, b) => _gitHideRef(repo, b.dataset.gitHideRef));' in src
      and 'wire("[data-git-hide-remotes]", repo => _gitHideRemotes(repo));' in src
      and 'wire("[data-git-unhide]", repo => _gitUnhide(repo));' in src)
check("js: the toolbar carries the filter, the hidden count and the reset",
      'data-git-filter="1"' in src and 'data-git-hide-remotes="1"' in src
      and 'data-git-unhide="1"' in src and "hidden · show" in src
      and ".gitsc .gitgbar {" in css and ".gitsc .gitgfilter {" in css)
check("js: the filter is a state + a debounced re-render that keeps the caret",
      "GIT_STATE.gfilter" in src and "GIT_STATE.gfocus" in src
      and "const _gfWant = !!GIT_STATE.gfocus;" in src
      and "setTimeout(() => _gitRender(), 180)" in src
      and "let _gitFilterTimer = 0;" in src)
check("js: BOTH transforms run BEFORE `_gitLanes` (no dangling lane)",
      "function _gitGraphCommits(commits, repo)" in src
      and "hidden.indexOf(_gitRefLabel(r)) < 0" in src
      and "const commits = _gitGraphCommits(allCommits, repo);" in src
      and "_gitLanes(commits, _GIT_MAX_LANES, primary)" in src)
check("js: the row stays SPANS ONLY — the Hide lives on the hover card, not the row",
      "<button" not in _graph
      and 'class="gittip-refhide" data-git-hide-ref="' in src
      and "hide this ref from the graph" in src
      and ".gittip .gittip-refhide {" in css
      and 'ev.target.closest("[data-git-hide-ref]")' in src)

# --- 4. the lane flag, EXECUTED on a merge (a remote-only branch opens a lane) --
if not __import__("shutil").which("node"):
    print("SKIP js: node is not installed (the lane-flag check cannot run here)")
else:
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
const _GIT_COLORS = 12;
eval(grab("_gitRefName"));
eval(grab("_gitRefLabel"));
eval(grab("_gitRefRemote"));
eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitRefBranch"));
eval(grab("_gitLanes"));
const sha = ch => ch.repeat(40);
const mk = (s, parents, refs) => ({ sha: s, short: s.slice(0, 7),
  parents: parents.map(p => p.slice(0, 7)), refs: refs || [], subject: "s", date: "" });
// M merges P1 (trunk) and P2 (a branch only the REMOTE carries).
const g = _gitLanes([
  mk(sha("a"), [sha("b"), sha("c")], ["HEAD -> main"]),
  mk(sha("b"), [sha("d")], []),
  mk(sha("c"), [sha("d")], ["origin/topic"]),
  mk(sha("d"), [], []),
], 16, "main");
const rowA = g.rows[0];
// The SAME branch, with a LOCAL twin too: the flag must go back to 0.
const g2 = _gitLanes([
  mk(sha("a"), [sha("b"), sha("c")], ["HEAD -> main"]),
  mk(sha("b"), [sha("d")], []),
  mk(sha("c"), [sha("d")], ["topic", "origin/topic"]),
  mk(sha("d"), [], []),
], 16, "main");
console.log(JSON.stringify({
  label: _gitRefLabel("HEAD -> origin/x"),
  remote: [_gitRefRemote("origin/x"), _gitRefRemote("upstream/y"),
           _gitRefRemote("local/z"), _gitRefRemote("tag: v1"), _gitRefRemote("HEAD -> m")],
  remoteOnly: [_gitRefRemoteOnly("origin/topic", {}), _gitRefRemoteOnly("origin/topic", { topic: 1 })],
  rems: rowA.rems,
  remsWithLocalTwin: g2.rows[0].rems,
}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="sf-ccd1-"), "lanes.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, GIT], capture_output=True, text=True, timeout=60)
    try:
        J = json.loads((p.stdout or "").strip() or "{}")
    except ValueError:
        J = {}
    check("js: the label drops `HEAD ->` and KEEPS the remote prefix",
          J.get("label") == "origin/x", str(J.get("label")))
    check("js: only a remote-tracking ref reads as remote",
          J.get("remote") == [True, True, False, False, False], str(J.get("remote")))
    check("js: a name a local branch also carries is NOT remote-only",
          J.get("remoteOnly") == [True, False], str(J.get("remoteOnly")))
    check("js: a remote-only lane is flagged, its local twin is not",
          bool(J) and 1 in (J.get("rems") or []) and (J.get("rems") or [])[0] == 0
          and 1 not in (J.get("remsWithLocalTwin") or []),
          "rems=%s twin=%s" % (J.get("rems"), J.get("remsWithLocalTwin")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
