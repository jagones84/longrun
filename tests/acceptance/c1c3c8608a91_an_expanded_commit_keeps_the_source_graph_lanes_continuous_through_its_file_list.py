#!/usr/bin/env python3
"""c1c3c8608a91 — an expanded commit keeps the source graph lanes continuous through its file list

WHY (measured 2026-12-09, live Source panel): clicking a commit inserts
`_gitCommitFilesHtml` BETWEEN that row and the next graph row. The block carried
no lane, so every line the commit continues (down + second-parent curves) broke
for the block's whole height (measured 200 px), even though the default graph's
row boundaries were continuous.

Run: python3 tests/acceptance/c1c3c8608a91_an_expanded_commit_keeps_the_source_graph_lanes_continuous_through_its_file_list.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GIT_JS = os.path.join(REPO, "webui", "assets", "app", "20-git.js")
UI = os.path.join(REPO, "webui", "assets", "app.css")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(GIT_JS, encoding="utf-8") as f:
    SRC = f.read()
with open(UI, encoding="utf-8") as f:
    CSS = f.read()

if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let depth = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") depth++;
    else if (src[k] === "}" && --depth === 0) return src.slice(i, k + 1);
  }
  throw new Error("unterminated " + name);
}
const _GIT_ROW_H = 44, _GIT_LANE_W = 22;
const GIT_STATE = {sha: "abc", files: [{path: "src/a.py", add: 1, del: 2}],
                   bySha: {abc: {short: "abc", date: "", author: "me"}}};
const _gitAbs = () => "", _gitRel = () => "", _gitRepo = () => "/repo";
const _attr = x => String(x || ""), esc = _attr;
const _gitLaneHue = (row, j) => row.hues[j];
const render = eval(grab("_gitCommitFilesHtml") + "\n;_gitCommitFilesHtml");
const row = {down: [0], curves: [1], hues: [0, 1], lane: 0};
console.log(JSON.stringify({html: render("/repo", row, 2),
                            noRow: render("/repo")}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="git-cf-"), "probe.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    proc = subprocess.run(["node", jsfile, GIT_JS], capture_output=True,
                          text=True, timeout=30)
    try:
        result = json.loads(proc.stdout.strip() or "{}")
    except ValueError:
        result = {}
    html = result.get("html") or ""
    check("A1 the file block renders a lane gutter",
          'class="gitg gitcflanes"' in html and 'class="gitcfgut"' in html, html[:200])
    check("A2 it paints the lane the commit continues (down)",
          'class="gl gl-0" x1="8" y1="0" x2="8" y2="44"' in html, html)
    check("A3 it paints the second-parent curve lane too",
          'class="gl gl-1" x1="30" y1="0" x2="30" y2="44"' in html, html)
    check("A4 the gutter spans the whole block",
          'height="100%"' in html and 'preserveAspectRatio="none"' in html, html[:200])
    check("A5 the files keep their own column",
          'class="gitcfin"' in html and "src/a.py" in html, html[:200])
    check("A6 a commit outside the window (no row) gets no phantom gutter",
          result.get("noRow") and "gitcflanes" not in result.get("noRow", ""),
          result.get("noRow", "")[:120])
else:
    print("SKIP js: node is not installed (the executed renderer check cannot run here)")

check("B1 the call site passes the row and the lane width",
      "_gitCommitFilesHtml(repo, row, lanes.width)" in SRC)
check("B2 the file block is a flex gutter, not an indented plain block",
      ".gitsc .gitcfiles { margin: 0 0 4px 0;" in CSS
      and ".gitsc .gitcfin {" in CSS and ".gitsc .gitcflanes {" in CSS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
