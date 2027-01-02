#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control graph: GitLens' Working Changes rows, and every live branch.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""73b6906a33b0 — Source Control graph: GitLens' Working Changes rows, and every live branch.

The operator (2026-12-07): the panel's GRAPH and GitLens' Commit Graph are
*"profondamente diversi"* and *"mancano i working changes"* — seven live
worktrees held uncommitted work and the graph showed none of it, and the
unmerged `evo/*` / `lot/*` lanes were invisible because the log read only HEAD.

Pinned here:
  * `repogit.log(refs=True)` widens the window to `--branches --remotes`, so the
    graph draws every LIVE branch tip like GitLens' "All" — tag-only history
    (the backup/archive tags) stays out of the lanes;
  * `repogit.workchanges()` answers one row per worktree with uncommitted files
    (clean checkouts add NONE), anchored to its 7-char tip sha, `main` marking
    the primary checkout;
  * `api_v02.git_log` passes `refs=True` and carries `workchanges`;
  * the UI draws a Working Changes row right ABOVE its tip commit — a dotted
    circle on the tip's column, the "Working Changes" label, the changed-file
    count and the branch chip — and clicking it selects that checkout and opens
    its Changes (`data-git-wc`); the commit-row wiring ignores sha-less rows.

Deterministic, no server, no network.
Run: python3 tests/acceptance/73b6906a33b0_gitgraph_working_changes_and_all_refs.py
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


TMP = tempfile.mkdtemp(prefix="sf-v1698-")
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


# --- 1. the backend: all live branches, and the Working Changes payload -------
_api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
            encoding="utf-8").read()
check("api: `/api/git/log` widens the MAIN checkout to every branch/remote tip",
      "is_main = (not ws) or os.path.realpath(target[\"root\"]) == os.path.realpath(ws)" in _api
      and "refs=is_main" in _api
      and 'out["workchanges"] = repogit.workchanges(target["root"], wip=ww)' in _api)
# 2026-12-07 (operator: *"se seleziono tree specifico no mi cambia il GRAPH"*): a linked
# worktree shares the object DB, so `--branches` gave every checkout the SAME window.
# A selected worktree now reads ITS OWN HEAD history (refs=False), so the graph changes.
check("api: a selected WORKTREE shows its own HEAD history, not the main all-branch window",
      "refs=is_main" in _api and "is_main =" in _api)
check("repogit: `log(refs=)` adds `--branches --remotes` (tag-only history stays out)",
      "def log(repo, limit=MAX_LOG, skip=0, refs=False):" in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read()
      and 'argv += ["--branches", "--remotes"]' in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read()
      and '"--all"' not in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read())
check("repogit: `workchanges()` counts ONLY dirty worktrees, anchored to the tip",
      "def workchanges(repo, wip=None):" in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read())
# 2026-12-07 (operator: *"non c'è il WIP su evo-editor-type-scale che invece c'è in
# GitLens"*): GitLens draws a WIP node for EVERY worktree, clean ones included.
check("api: the log carries `worktree_wip` — one WIP node per worktree (clean included)",
      'ww = repogit.worktree_wip(target["root"], deadline=_gl_deadline)' in _api
      and 'out["worktree_wip"] = ww' in _api)
check("repogit: `worktree_wip` lists every worktree; `workchanges` is the dirty-only view",
      # 2026-12-07 (coordination): `worktree_wip(repo, alive_sids=None)` now also carries
      # each tree's OWNER + `alive` (the worktree owner registry), so the graph can name
      # which agent is on which open branch. The `(repo` prefix keeps this pin honest
      # without freezing the optional second argument.
      "def worktree_wip(repo" in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read()
      and 'return [w for w in rows if w.get("dirty")]' in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read()
      and "wip if wip is not None else worktree_wip(repo)" in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read())

# --- 2. EXECUTED on a throwaway repository with a live side branch ------------
root = os.path.join(TMP, "repo")
os.makedirs(root)
sh("init", "-q", "-b", "main", cwd=root)
sh("config", "user.email", "73b6906a33b0@example.com", cwd=root)
sh("config", "user.name", "73b6906a33b0", cwd=root)
sh("config", "commit.gpgsign", "false", cwd=root)
for i in range(3):
    with open(os.path.join(root, "f.txt"), "w", encoding="utf-8") as f:
        f.write("line %d\n" % i)
    sh("add", "f.txt", cwd=root)
    sh("commit", "-q", "-m", "c%d" % i, "--no-gpg-sign", cwd=root)
# A live branch one commit ahead of main — GitLens shows its lane, HEAD's does not.
sh("branch", "feat/x", cwd=root)
sh("checkout", "-q", "feat/x", cwd=root)
with open(os.path.join(root, "g.txt"), "w", encoding="utf-8") as f:
    f.write("side\n")
sh("add", "g.txt", cwd=root)
sh("commit", "-q", "-m", "side", "--no-gpg-sign", cwd=root)
side_tip = sh("rev-parse", "--short", "HEAD", cwd=root)[1]
sh("checkout", "-q", "main", cwd=root)

head_only = G.log(root, limit=60)
all_refs = G.log(root, limit=60, refs=True)
check("log: HEAD's window hides the unmerged branch tip",
      all(c["subject"] != "side" for c in head_only.get("commits") or []))
check("log: `refs=True` draws the live branch lane (GitLens' All)",
      any(c["subject"] == "side" for c in all_refs.get("commits") or []),
      str([c["subject"] for c in all_refs.get("commits") or []])[:160])

# A dirty LINKED worktree of that branch: one Working Changes row, anchored.
wt = os.path.join(TMP, "wt-feat")
sh("worktree", "add", "-q", wt, "feat/x", cwd=root)
with open(os.path.join(wt, "dirty.txt"), "w", encoding="utf-8") as f:
    f.write("uncommitted\n")
wcs = G.workchanges(root)
check("workchanges: the dirty worktree is ONE row, anchored to its tip, not main",
      len(wcs) == 1 and wcs[0].get("branch") == "feat/x"
      and wcs[0].get("head") == side_tip[:7] and wcs[0].get("files") == 1
      and wcs[0].get("main") is False, str(wcs)[:200])
sh("add", "dirty.txt", cwd=wt)
sh("commit", "-q", "-m", "clean", "--no-gpg-sign", cwd=wt)
check("workchanges: a clean checkout adds NO row (the graph never lies)",
      G.workchanges(root) == [])
# ...but `worktree_wip` STILL lists it (GitLens' per-worktree WIP node), count 0.
_wip_all = G.worktree_wip(root)
check("worktree_wip: the clean worktree is still listed (files 0, dirty False)",
      any(w.get("branch") == "feat/x" and w.get("files") == 0
          and w.get("dirty") is False for w in _wip_all), str(_wip_all)[:240])

# --- 3. the UI: the dotted node above the tip, wired to the Changes -----------
_graph = UI[UI.index("function _gitGraphWcRow"):UI.index("function _gitGraphHtml")]
# 2026-12-07 (operator: *"c'è una linea rosa senza senso"*): a WIP row sits directly
# ABOVE its tip, so it paints ONLY the lanes that exist at the tip row's TOP (up, its
# own lane, incoming) — NEVER `down`/`curves`, which are born at the tip's DOT below.
check("ui: `_gitGraphWcRow` paints only the tip row's TOP lanes (no phantom lane)",
      "function _gitGraphWcRow(wc, tip, width)" in _graph
      and '<circle class="gl gwc gl-\' + col(tip.lane)' in _graph
      and "const full = once((tip.up || []).concat([tip.lane], tip.incoming || []));" in _graph
      and "tip.curves" not in _graph and "tip.down" not in _graph
      and 'y1="0"' in _graph)
# 2026-12-07 (operator: *"quello WIP dell'altro non può stare diretto ma di lato che
# spezza la linea"*): the frame wraps ONLY the text (`.gitwcbox`) so a worktree's
# card sits BESIDE the lanes; the lanes (svg) ride OUTSIDE it, continuous on the left.
check("ui: the WIP frame wraps ONLY the text (.gitwcbox) — lanes stay outside (di lato)",
      '<span class="gitwcbox">' in _graph
      # the svg (the lanes) must CLOSE before the box opens, or the frame would sit on them
      and _graph.index("</svg>") < _graph.index('<span class="gitwcbox">')
      and ".gitsc .gitwcbox {" in UI)
check("ui: the row names the changes and their branch chip, and counts the files",
      'class="gitgrow gitwc' in _graph
      and ">WIP</span>" in _graph
      and " brc br-' + col(tip.lane)" in _graph
      and 'const sub = clean ? "no changes" : (n + " changed");' in _graph
      and "_attr(label) + '\">' + esc(label)" in _graph)
check("ui: `_gitGraphHtml` anchors each row ABOVE its tip commit",
      "wcByHead[String(row.c.short || row.c.sha || \"\").slice(0, 7)]" in UI
      and "_gitGraphWcRow(wc, row, lanes.width)" in UI)
# 2026-12-07 (operator: *"the WIP is not visible"*): GitLens draws the WIP node
# ABOVE the first commit, before the day grouping — the uncommitted tip precedes
# everything. Deep tips (paging) keep their node right above their own commit.
check("ui: the WIP node renders ABOVE the first commit (before the day header)",
      "if (ri === 0) { wcs.forEach(wc => { html += _gitGraphWcRow(wc, row, lanes.width); });" in UI
      and "if (ri !== 0) { wcs.forEach(wc => { html += _gitGraphWcRow(wc, row, lanes.width); });" in UI)
# 2026-12-07 (operator: *"linea tagliata WIP blu … linea continua"*): when a WIP card or
# a day header sits above a commit that opens a new column, the commit repaints its own
# lane from the row top so the lane reaches its dot — no broken line under a header.
check("ui: a commit under a header bridges its own lane to the dot (no cut line)",
      "let headerAbove = false;" in UI
      and "if (headerAbove && (row.up || []).indexOf(row.lane) < 0) {" in UI
      and "Object.assign({}, row, { up: (row.up || []).concat([row.lane]) })" in UI)
check("ui: clicking the row selects that checkout and opens its Changes",
      'on("[data-git-wc]", b => {' in UI
      and 'GIT_STATE.open["changes"] = true;' in UI
      and "_gitSetRepo(path);" in UI)
check("ui: the commit-row wiring ignores sha-less rows (no commit to expand)",
      'p.querySelectorAll(".gitgrow[data-sha]")' in UI)
# 2026-12-31: the label is also FIXED-width now (`flex: 0 0 auto`) — it carries the
# elastic subject class, and outside the phone block it was squeezed to 0 width.
check("css: the dotted node is OPAQUE (line never shows through) and the WIP label is styled",
      ".gitsc .gitgnode .gwc { stroke-dasharray: 2.5 2.5; }" in UI
      and ".gitsc .gitgnode .gl.gwc { fill: var(--bg);" in UI
      and ".gitsc .gitgrow.gitwc .gitwc-label { flex: 0 0 auto; font-style: normal;" in UI
      and "font-weight: 800;" in UI)
# 2026-12-07 (operator: the panel and GitLens "non mi sembrano uguali"): GitLens'
# anatomy — a MERGE is a hollow ring, its message indented; the checkout's own commit
# carries a grey HEAD chip. Same data, only the row's shape changes.
_row = UI[UI.index("function _gitGraphRow"):UI.index("function _gitGraphHtml")]
check("ui: a merge commit is a HOLLOW ring, indented, and marked as a merge row",
      "const isMerge = (c.parents || []).length > 1;" in _row
      and "'<circle class=\"gdm gl-' + dotCol + ' gd-' + dotCol + '\"'" in _row
      and '(isMerge ? " gitgmerge" : "")' in _row)
check("ui: the checkout's own commit carries a HEAD chip (never only the branch)",
      "const isHead = (c.refs || []).some(r => /^HEAD( ->|$)/.test(String(r)));" in _row
      and 'class="githead"' in _row)
check("ui: the HEAD row carries its own tint class (GitLens marks the branch you are on)",
      '(isHead ? " githeadrow" : "")' in _row
      and ".gitsc .gitgrow.githeadrow { background: color-mix(in srgb, var(--ok) 13%, transparent); }" in UI)
check("css: the merge ring, the indent and the HEAD chip are styled",
      ".gitsc .gitgnode .gdm { fill: none; stroke-width: 2.6; }" in UI
      and ".gitsc .gitgrow.gitgmerge .gitgb { padding-left: 10px; }" in UI
      and ".gitsc .githead {" in UI)
# 2026-12-31 (operator, dark theme: the graph's commit nodes read as BLACK dots on the
# near-black panel while the lanes stayed coloured): the node layer is its own svg
# `.gitgnode`, so every hue/fill rule pinned to the lane svg `.gitg` missed the dots and
# the circles fell back to the SVG default `fill: black`. Node fill/stroke must be authored
# against the real element and take the SAME `--brN` theme tokens as the lanes — dot fill
# (`gd-*`, bg ring via `gd`), hollow merge ring (`gdm`) and the WIP node (`gl.gwc`).
check("css: the graph node fill/stroke follow the theme (scoped to the node layer, not the lane svg)",
      ".gitsc .gitgnode .gd { stroke: var(--bg); stroke-width: 2; }" in UI
      and ".gitsc .gd-0 { fill: var(--br0); }" in UI
      and ".gitsc .gd-11 { fill: var(--br11); }" in UI
      and ".gitsc .gitgnode .gdm { fill: none; stroke-width: 2.6; }" in UI
      and ".gitsc .gitgnode .gl.gwc { fill: var(--bg); stroke-width: 2.2; }" in UI
      and ".gitsc .gl-0 { stroke: var(--br0); }" in UI
      and ".gitsc .gitg .gd-0" not in UI
      and ".gitsc .gitg .gdm" not in UI)
# 2026-12-07 (operator: *"deve essere identico"*): GitLens' two-line row and its
# day grouping — avatar (or merge glyph) beside the subject; chips · sha · author ·
# relative time below; a "Today"/"Yesterday"/date header that does not cut the rails.
check("ui: the row is TWO lines (avatar/merge glyph + subject / chips + sha + author + time)",
      '<span class="gitgb">' in _row and '<span class="gitgl1">' in _row
      and '<span class="gitgl2">' in _row and "_gitAvatar(c.author)" in _row
      and '_gitMergeGlyph()' in _row and "_gitAgo(c.date)" in _row)
# 2026-12-07 (operator: *"l'icona non è quella del mio profilo GitHub — ogni committer
# ha la sua"*): the REAL GitHub picture per author, over the local identicon fallback,
# removed on error (never a broken image).
check("ui: the author avatar is the REAL GitHub picture (identicon fallback, onerror drop)",
      "function _gitAvatar(name)" in UI and "function _gitIdenticon(name)" in UI
      and "function _gitHash(s)" in UI and "_gitAvatar(c.author)" in _row
      and 'https://github.com/" + encodeURIComponent(login) + ".png' in UI
      and 'class="gitav-img"' in UI and 'onerror="this.remove()"' in UI)
check("css: the real avatar rides over the identicon; a graph row carries the lane floor",
      ".gitsc .gitgav.gitidicon" in UI and ".gitsc .gitav-img {" in UI
      and ".gitsc .git-graph > .gitgrow.gitg2 { height: auto; min-height: 44px; }" in UI)
check("ui: the day header repaints ONLY the lanes at the row's TOP (no phantom lane)",
      "const lanes2 = (row.up || []).concat([row.lane], row.incoming || [])" in UI
      and "row.down || [], row.curves" not in UI)
# 2026-12-07 (operator: *"WIP va dentro un text box … di lato che spezza la linea"*):
# the WIP label is a framed CARD wrapping only the text, carrying the lane FLOOR (44px)
# so its line reaches the commit below; the lanes themselves never sit under the frame.
check("css: the WIP card frames the TEXT only, on the lane floor (connected)",
      ".gitsc .git-graph > .gitgrow.gitwc { height: auto; min-height: 44px; }" in UI
      and ".gitsc .gitwcbox {" in UI
      and "border: 1px solid color-mix(in srgb, var(--ok) 45%, var(--line-2));" in UI)
# 2026-12-07 (operator: *"alcuni WIP non si vedono proprio … mostra i WIP di tutti"*):
# a dirty worktree whose tip is OUTSIDE this window still gets a card, at the top.
check("ui: a WIP whose tip is off-window still renders (never an invisible WIP)",
      "const wcByHead = {}, wcLeft = [];" in UI and "wcLeft.forEach(wc => { html += _gitGraphWcRow(wc, topTip, lanes.width); });" in UI)
check("ui: the graph reads `worktree_wip` (every worktree) and marks clean ones muted",
      "(g.log || GIT_STATE.log) || {}).worktree_wip" in UI
      and 'gitwc-clean' in UI and ".gitsc .git-graph > .gitgrow.gitwc.gitwc-clean .gitwcbox {" in UI)
# 2026-12-07 (operator: *"ce un alieno staccato che non si vede che cosa"* — the refs
# container tooltip joined the CHIP HTML, so hovering printed `<span class=…>` as text).
check("ui: the refs tooltip names the refs, never the chip markup",
      "_attr(refNames.join(\" · \"))" in _row and "refList.map" not in _row)
check("ui: the graph is grouped by DAY, the header repainting the rails",
      "function _gitDayLabel(iso)" in UI and "function _gitGraphDayRow(label, row, width)" in UI
      and "if (d && d !== day) { day = d; html += _gitGraphDayRow(d, row, lanes.width); headerAbove = true; }" in UI)
check("css: the two-line anatomy is laid out (block, lines, avatar, day header)",
      ".gitsc .gitgb { display: flex; flex-direction: column;" in UI
      and ".gitsc .gitgav {" in UI and ".gitsc .gitgday {" in UI)

# --- 3b. GitLens' "Open All Changes" — one diff, collapsible per file ----------
# 2026-12-07 (operator: *"un pulsante … che apre tutti i changes … nel diff panel …
# menu a tendina per collassare il file"*).
check("ui: the Changes head carries an 'open all changes' control, wired",
      'data-git-openall="1"' in UI
      and 'wire("[data-git-openall]", repo => gitOpenAllChanges(repo));' in UI)
check("ui: 'open all changes' opens ONE diff with a collapsible section per file",
      "async function gitOpenAllChanges(repo)" in UI
      and "const secs = o.sections;" in UI
      and '<details class="diffsec" open>' in UI)
check("css: each multi-file diff section collapses with its own stats",
      ".diffsec > summary.diffsec-h {" in UI
      and ".diffsec[open] > summary.diffsec-h::before" in UI)

# --- 4. the row builder, EXECUTED (geometry + labels) -------------------------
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
const _GIT_ROW_H = 44, _GIT_LANE_W = 22, _GIT_COLORS = 6;
// 2026-12-07 (GitLens parity): the dot radius is its own constant and the lane hue
// comes from `_gitLaneHue`, so the probe must load both or `_gitGraphWcRow` throws.
const _GIT_DOT_R = 4;
const esc = s => String(s), _attr = s => String(s);
eval(grab("_gitHue"));
eval(grab("_gitLaneHue"));
// 2026-12-09: the card also calls `_gitLifecycleChip` (the branch-life chip), so the
// probe must load it or `_gitGraphWcRow` throws. It is self-contained; `wc.lifecycle`
// is absent here, so it returns "" and the geometry below is unchanged.
eval(grab("_gitLifecycleChip"));
// 2026-12-26: `_gitGraphWcRow` now also calls `_gitLcWhoDup` (the owner/lifecycle
// de-dup verdict) — grab it too, the 2026-12-09 precedent below for the chip.
eval(grab("_gitLcWhoDup"));
eval(grab("_gitGraphWcRow"));
// EVERY lane kind a real tip can carry: `up` and the converging `incoming` exist at
// the TOP of the tip row (full height, continuous across the boundary); `down` and
// `curves` only START at its dot (y=mid), so they must NOT be painted above it.
const tip = { lane: 2, up: [0, 1], down: [3], curves: [4], incoming: [5] };
const html = _gitGraphWcRow(
  { path: "/wt/x", branch: "feat/x", head: "abcdef1", files: 3 }, tip, 6);
console.log(JSON.stringify({
  html: html,
  lines: (html.match(/<line /g) || []).length,
  circles: (html.match(/<circle /g) || []).length,
}));
"""
    jsfile = os.path.join(TMP, "wc.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, _spa_tmp(REPO)],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    H = str(J.get("html") or "")
    check("js: the row is a dotted node with the branch chip and the file count",
          bool(J) and 'class="gitgrow gitwc" data-git-wc="/wt/x"' in H
          and ">WIP</span>" in H
          and "3 changed</span>" in H
          and '<span class="gitref brc br-2" title="feat/x">feat/x</span>' in H
          and '<circle class="gl gwc gl-2"' in H, (p.stderr or H)[:200])
    check("js: the tip row paints ONLY its top lanes (no phantom lane above the dot)",
          # full height: up 0,1 + lane 2 + incoming 5 = 4; plus the connector to the
          # offset node = 5 lines, one circle. `down`/`curves` are BORN at the tip's DOT
          # (one row below), so they are NEVER painted here — the operator's phantom pink
          # line ("una linea rosa senza senso") was exactly this.
          J.get("lines") == 5 and J.get("circles") == 1
          and H.count('y1="0"') == 4 and H.count('y2="44"') == 4
          and H.count('y1="22"') == 1, str(J)[:160])   # the sole y=mid line is the connector
    # 2026-12-07 (operator: *"la rosa deve stare a destra non lungo la linea rosa"*):
    # the node is OFFSET to the right of its own lane (with a connector), never centred
    # on the line. The coordinates are DERIVED from the pitch the probe declared
    # (`cx(j) = 8 + j * _GIT_LANE_W`, node = lane + OFF) so a geometry change moves the
    # check with the renderer: width=4, lane=2 → lane x=8+2*22=52, node x=52+12=64.
    _LX = 8 + 2 * 22          # lane 2 at the probe's pitch (`_GIT_LANE_W`)
    _NX = _LX + 12            # OFF, the horizontal connector `_gitGraphWcRow` draws
    check("js: the WIP node sits to the RIGHT of its lane line (a destra, not on it)",
          ('x1="%d" y1="0" x2="%d" y2="44"' % (_LX, _LX)) in H   # the branch lane, clean & full height
          and ('x1="%d" y1="22" x2="%d" y2="22"' % (_LX, _NX)) in H  # short connector to the node
          and ('<circle class="gl gwc gl-2" cx="%d"' % _NX) in H, (p.stderr or H)[:200])
else:
    print("SKIP js: node is not installed (the row check cannot run here)")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
