#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the graph's palette is ORDERED (primary = blue, left), and each) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""0bc27291499c — the graph's palette is ORDERED (primary = blue, left), and each
open branch names the agent working it.

Operator (2026-12-07, live graph): *"di nuovo ha cambiato fisionomia … c'è un ordine
nei colori, vedi Trae … il ramo principale deve essere sempre blu e stare a sinistra
(quello principale o selezionato dal checkbox)"*, and for coordinating simultaneous
agents: *"i rami aperti in WIP con che agente li sta facendo … sono info fondamentali
per la coordinazione"*.

The old palette hashed the branch NAME (`_gitHue`) into one of six slots, so
neighbouring branches landed on arbitrary, often similar colours — the "multicolore"
the operator saw — and the checked-out trunk could be any hue. This pins the fix:

  A  `_gitLanes` colours by an ORDERED allocator, not the name hash: the PRIMARY
     branch (`arguments[2]`, the checkout the graph belongs to) is ALWAYS slot 0
     (`--br0`, blue); every other branch takes the next slot in the order it first
     appears (top→bottom). No `_gitHue` in the birth path.
  B  EXECUTED: with primary `main`, `main` ⇒ slot 0, the first-seen side branch ⇒ 1,
     the next ⇒ 2; the per-row hues are STABLE (one lane, one colour, no flicker).
  C  the WIP card names the OWNER: `worktree_wip` rows carry owner/session/alive
     (the worktree owner registry), the main graph shows EVERY worktree's card
     anchored to its own branch, and the row renders a live/idle owner badge.
  D  `repogit.unmerged_branches` answers the honest "what is not merged" and the
     main graph's log carries it, so a vanished branch reads as "0 unmerged", not
     as lost work.

Deterministic, no server, no network. Needs node for the palette checks (skipped,
not failed, without it).
Run: python3 tests/acceptance/0bc27291499c_git_graph_ordered_palette_and_primary_blue_with_worktree_owner.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GIT_JS = os.path.join(REPO, "webui", "assets", "app", "20-git.js")
SRC = open(GIT_JS, encoding="utf-8").read()
API = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
REPOGIT = open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"), encoding="utf-8").read()
CSS = open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8").read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read_spa(_root):
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    for _rel in _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html):
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _parts.append("<%s>\n%s</%s>" % ("script" if _rel.endswith(".js") else "style",
                                                 _f.read(), "script" if _rel.endswith(".js") else "style"))
    return "\n".join(_parts)


UI = _read_spa(REPO)

# --- A. the allocator is ORDERED, primary pinned to slot 0, no name hash ---------
_lanes = SRC[SRC.index("function _gitLanes(commits, maxLanes)"):SRC.index("function _gitGraphRow")]
check("A1 the hue comes from an ORDERED allocator, not the name hash `_gitHue`",
      "const order = {};" in _lanes and "const hueFor = b =>" in _lanes
      and "_gitHue(b) % _GIT_COLORS" not in _lanes, "birthHue still hashes the name")
check("A2 the PRIMARY branch is always slot 0 (blue) — reserved, never stolen",
      "if (prim && nm === prim) return (order[nm] = 0);" in _lanes
      and "const span = prim ? (_GIT_COLORS - 1) : _GIT_COLORS;" in _lanes)
check("A3 the primary is read without freezing the pinned `(commits, maxLanes)` signature",
      "function _gitLanes(commits, maxLanes) {" in SRC
      and "arguments.length > 2 ? arguments[2]" in _lanes)
check("A4 the graph passes the checkout's branch as the primary",
      "(g.st && g.st.branch)" in UI and "_gitLanes(commits, _GIT_MAX_LANES, primary)" in UI)

# --- B. EXECUTED: primary blue, the rest ordered by first appearance, stable -----
if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++; else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const _GIT_COLORS = 6;
// 2026-12-18: `_gitLanes` gained the remote-only lane flag (`rems[]`) — it scans the
// refs through `_gitRefRemote` (-> `_gitRefLabel`) and flags each lane through
// `_gitRefRemoteOnly`. Load all three or eval throws ReferenceError and the probe
// prints nothing (the checks then read an empty object).
eval(grab("_gitHue")); eval(grab("_gitRefName")); eval(grab("_gitRefBranch"));
eval(grab("_gitRefLabel")); eval(grab("_gitRefRemote")); eval(grab("_gitRefRemoteOnly"));
eval(grab("_gitLanes")); eval(grab("_gitLaneHue"));
const S = ch => ch.repeat(40);
const mk = (sha, parents, refs) => ({ sha: S(sha), short: sha.repeat(7),
  parents: parents.map(p => p.repeat(7)), refs: refs || [], subject: "s", date: "" });
const rows = _gitLanes([
  mk("a", ["b", "c", "e"], ["HEAD -> main"]),
  mk("b", ["d"], []),
  mk("c", ["d"], ["evo/first"]),
  mk("e", ["d"], ["evo/second"]),
  mk("d", [], []),
], 6, "main").rows;
// lane that carries each branch, and its frozen hue at that lane
const hueAt = (r, name) => { const j = (r.names || []).indexOf(name); return j < 0 ? null : _gitLaneHue(r, j); };
const r0 = rows[0];
console.log(JSON.stringify({
  mainHue: hueAt(r0, "main"),
  firstHue: hueAt(r0, "evo/first"),
  secondHue: hueAt(r0, "evo/second"),
  mainLane: rows[0].lane,
  stable: rows.every(r => _gitLaneHue(r, 0) === 0),          // the trunk never changes hue
  distinct: new Set([hueAt(r0, "main"), hueAt(r0, "evo/first"), hueAt(r0, "evo/second")]).size,
}));
"""
    jsfile = os.path.join(tempfile.mkdtemp(prefix="v-palette-"), "p.js")
    with open(jsfile, "w", encoding="utf-8") as f:
        f.write(js)
    p = subprocess.run(["node", jsfile, GIT_JS], capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("B1 the PRIMARY branch is slot 0 — blue, and it sits on the left column",
          bool(J) and J.get("mainHue") == 0 and J.get("mainLane") == 0,
          str(J)[:200] or (p.stderr or "")[:200])
    check("B2 other branches take the NEXT slots in first-appearance order (1, then 2)",
          bool(J) and J.get("firstHue") == 1 and J.get("secondHue") == 2, str(J)[:200])
    check("B3 the trunk keeps ONE hue for its whole life (no mid-line flicker)",
          bool(J) and J.get("stable") is True and J.get("distinct") == 3, str(J)[:160])
else:
    print("SKIP js: node is not installed (the palette check cannot run here)")

# --- C. the WIP card names the OWNER (agent coordination) -----------------------
check("C1 `worktree_wip` carries owner/session/alive from the worktree owner registry",
      "def worktree_wip(repo, alive_sids=None, deadline=None):" in REPOGIT
      and '"owner": own["kind"], "session": own["session"], "alive": alive' in REPOGIT
      and "own = _owner_of(path, owners, recovered)" in REPOGIT)
check("C2 the MAIN graph shows EVERY worktree's card (anchored to its own branch)",
      "return isMainGraph ? true : p === repo;" in UI
      and "wcByHead[String(row.c.short" in UI)
_wc = UI[UI.index("function _gitGraphWcRow"):UI.index("function _gitGraphHtml")]
# 2026-12-08: the live/idle text moved into the server label (`repogit._owner_label`)
# — the row renders `wc.owner_label` and keeps the live dot; the state still comes
# from `alive === true`, so the badge says "working" only for a turn in flight.
check("C3 the WIP row renders the OWNER badge from the server label (live dot kept)",
      "gitwc-owner" in _wc and "gitwc-dot" in _wc
      and "esc(ownerLab)" in _wc
      and 'wc.alive === true ? " live"' in _wc
      and "· working" in REPOGIT)
check("C4 css: the owner badge, its live dot and the main marker are styled",
      ".gitsc .gitwc-owner {" in CSS and ".gitsc .gitwc-dot.live {" in CSS
      and ".gitsc .gitwc-owner-main {" in CSS)

# --- D. unmerged branches are ANSWERED, never silently missing -------------------
check("D1 `repogit.unmerged_branches` runs `git branch --no-merged <primary>`",
      "def unmerged_branches(repo, primary=None):" in REPOGIT
      and '["branch", "--no-merged", base, "--format=%(refname:short)"]' in REPOGIT)
check("D2 the MAIN graph's log carries `unmerged` (a worktree graph does not)",
      'out["unmerged"] = repogit.unmerged_branches(' in API
      and "if is_main:" in API)
check("D3 the graph shows an `N unmerged` line naming the branches",
      "git-unmerged" in UI and "unmerged branch" in UI
      and ".gitsc .git-unmerged {" in CSS)

# --- D4. EXECUTED: a real unmerged branch is reported --------------------------
if shutil.which("git"):
    import subprocess as _sp
    tmp = tempfile.mkdtemp(prefix="v-unmerged-")
    try:
        def g(*a):
            return _sp.run(["git"] + list(a), cwd=tmp, capture_output=True, text=True)
        g("init", "-q", "-b", "main")
        g("config", "user.email", "t@e.com")
        g("config", "user.name", "t")
        g("config", "commit.gpgsign", "false")
        with open(os.path.join(tmp, "f"), "w") as fh:
            fh.write("x\n")
        g("add", "f")
        g("commit", "-qm", "c0", "--no-gpg-sign")
        g("branch", "merged-ok")
        g("checkout", "-q", "-b", "open/x")
        with open(os.path.join(tmp, "h"), "w") as fh:
            fh.write("y\n")
        g("add", "h")
        g("commit", "-qm", "side", "--no-gpg-sign")
        sys.path.insert(0, os.path.join(REPO, "src"))
        from longrun.core import repogit
        rep = repogit.unmerged_branches(tmp, "main")
        check("D4 EXECUTED: an open branch is reported unmerged; a merged one is not",
              "open/x" in (rep.get("branches") or []) and "merged-ok" not in (rep.get("branches") or []),
              str(rep)[:200])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    print("SKIP git: not installed (the unmerged check cannot run here)")

# --- E. agent NOTES reach the graph and open on hover (Excel's comment balloon) ---
# 2026-12-08 (operator: *"le note le devo poter vedere dal grafico passando sopra col
# mouse … come i commenti su excel, i balloon piccoli"*): the note must travel WITH the
# graph payload, mark the commit, and open in the row's own hover card.
check("E1 the graph payload carries the notes and stamps each commit's own",
      'out["notes"] = {str(r.get("sha") or ""): (r.get("note") or "")' in API
      and '_c["note"] = _n' in API)
check("E2 the row renders the balloon marker only when the commit has a note",
      "function _gitNoteMark(c) {" in SRC and "_gitNoteMark(c)" in SRC
      and 'class="gitnote"' in SRC)
check("E3 the hover card opens the note",
      'const note = (c && c.note) || "";' in SRC
      and 'class="gittip-note"' in SRC and "gittip-note-h" in SRC)
check("E4 the marker and the card block are styled",
      ".gitsc .gitnote {" in CSS and "#gitTip .gittip-note {" in CSS
      and "#gitTip .gittip-note-h {" in CSS)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
