#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the GitLens-shaped REVIEW VIEW (per-commit checklist + Orient plan).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""edb5dddecbaa — the GitLens-shaped REVIEW VIEW (per-commit checklist + Orient plan).

Operator (2026-12-06, GitLens screenshot): *"you did the review similar to gitlens?
see image of gitlens, has also orientaion button in review … can you implement in
longrun? also see as before on web what does it actually do … before implement a
similar view in the rh panel and the backend to do that accurately."*

Research (GitLens docs, Nov 2026): "Reviewing Comparison" is a review SESSION over a
range — files checked off as viewed, grouped under their commits, with the diff's
reading controls ("Reading 2 of 4", Previous / Mark Viewed & Next / Next), a
"Review complete" card, and a Findings pane. "Orient" is NOT a layout toggle: it is
ONE model call that plans a READING ORDER (2-6 groups, one note per file) and the
checklist follows that plan until "Dismiss Plan".

Pinned here:

  * `review()` groups the checklist by COMMIT: each commit carries its own
    `files[]` (path/status/add/del) and finding count, computed from TWO `git log`
    calls on a linear range (not 2 per commit), plus the commit message BODY;
  * a finding is attributed to the NEWEST commit that touched its file (the range
    keeps every finding);
  * `review_orient()` is one `reviewer` call; its tolerant parser keeps only REAL
    paths, drops duplicates/inventions, and reports every unplaced path;
  * a model miss is DATA (`ai_error`), never a 500, and the review stays valid;
  * `POST /api/git/review {mode:"orient"}` dispatches to `review_orient` and keeps
    the same workspace fence;
  * the panel switches to a REVIEW MODE (`Reviewing Comparison`) with the range
    header, progress, reading controls, per-commit checklist, viewed/excluded
    marks, the findings pane and the instructions row (Review Diff / Orient /
    Review in Repo), plus a phone layout.

Deterministic, no server, no network (the model seam is stubbed).
Run: python3 tests/acceptance/edb5dddecbaa_review_gitlens_view.py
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

TMP = tempfile.mkdtemp(prefix="sf-v1675-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.core import git_analysis as GA  # split 2026-12-08: moved helpers
from longrun.core import api_v02 as A          # noqa: E402
from longrun.util import improve as IMP        # noqa: E402

UI = _read_spa(REPO)
API_SRC = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def sh(*argv, cwd):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


def write(root, name, text):
    full = os.path.join(root, name)
    os.makedirs(os.path.dirname(full) or root, exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


WS = os.path.join(TMP, "ws")
os.makedirs(WS)
sh("init", "-q", "-b", "main", cwd=WS)
sh("config", "user.email", "edb5dddecbaa@example.com", cwd=WS)
sh("config", "user.name", "edb5dddecbaa", cwd=WS)
sh("config", "commit.gpgsign", "false", cwd=WS)
write(WS, "a.py", "X = 1\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "base", cwd=WS)

# c1 — the credential (a.py)
write(WS, "a.py", 'X = 1\nAPI_KEY = "sk-live-abcdefghijklmnop"\n')
sh("commit", "-aqm", "add config\n\nBody line for the commit.", cwd=WS)
c1 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()

# c2 — a NEW file (b.py)
write(WS, "b.py", "print(1)\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "add script", cwd=WS)
c2 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()

# c3 — the SAME file changed again (a.py): this commit OWNS the finding
write(WS, "a.py", 'X = 1\nAPI_KEY = "sk-live-abcdefghijklmnop"\nconsole.log("x")\n')
sh("commit", "-aqm", "add debug print", cwd=WS)
c3 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()

# --- 1. the per-commit checklist -------------------------------------------
r = G.review(WS, [c1, c2, c3])
check("review: the selection still answers ok", r.get("ok") is True, str(r)[:200])
check("review: every commit carries its OWN files[] with counts and status",
      r["commits"] and all(isinstance(c.get("files"), list) for c in r["commits"])
      and all(f.get("path") and "add" in f and "del" in f and f.get("status")
              for c in r["commits"] for f in c["files"]),
      str([(c["short"], len(c["files"])) for c in r["commits"]]))
by_sub = {c["subject"]: c for c in r["commits"]}
check("review: a new file belongs to the commit that added it",
      [f["path"] for f in by_sub["add script"]["files"]] == ["b.py"],
      str([f["path"] for f in by_sub["add script"]["files"]]))
check("review: the commit MESSAGE BODY travels for the description line",
      "Body line" in (by_sub["add config"].get("body") or ""),
      repr(by_sub["add config"].get("body")))
check("review: the file changed twice appears under BOTH commits, with its own counts",
      [f["path"] for f in by_sub["add config"]["files"]] == ["a.py"]
      and [f["path"] for f in by_sub["add debug print"]["files"]] == ["a.py"]
      and by_sub["add debug print"]["files"][0]["add"] == 1,
      str([(c["subject"], c["files"]) for c in r["commits"]]))
check("review: the finding belongs to the NEWEST commit that touched the file",
      by_sub["add debug print"].get("findings", 0) >= 1
      and by_sub["add config"].get("findings", 0) == 0,
      str([(c["subject"], c.get("findings")) for c in r["commits"]]))
check("review: the range-level files still count every finding",
      any(f["path"] == "a.py" and f.get("findings", 0) >= 1 for f in r["files"]),
      str([(f["path"], f.get("findings")) for f in r["files"]]))
check("review: the newest commit is FIRST (the checklist reads newest → oldest)",
      r["commits"][0]["sha"] == c3, str(r["commits"][0]["sha"])[:12])

# --- 2. Orient: the reading plan -------------------------------------------
CALLS = {"n": 0}
PLAN = {
    "overview": "Start with the credential, then the new script.",
    "groups": [
        {"name": "Config", "summary": "Read this first.",
         "files": [{"path": "a.py", "note": "the key"}, {"path": "ghost.py", "note": "invented"}]},
        {"name": "Script", "summary": "Then the new file.",
         "files": [{"path": "b.py", "note": "the script"}, {"path": "a.py", "note": "duplicate"}]},
    ],
}
MODEL = "stub:reviewer"


def _stub(*a, **k):
    CALLS["n"] += 1
    return json.dumps(PLAN), MODEL


IMP.single_shot = _stub
d = G.review_orient(WS, [c1, c2, c3])
check("orient: the answer is ok, in `orient` mode, with the model that ran",
      d.get("ok") is True and d.get("mode") == "orient" and d.get("model") == MODEL,
      str(d)[:200])
check("orient: the plan keeps the model's GROUP order",
      [g["name"] for g in (d.get("groups") or [])] == ["Config", "Script"],
      str([g["name"] for g in (d.get("groups") or [])]))
check("orient: an INVENTED path is dropped, a duplicate never repeats",
      [f["path"] for g in d["groups"] for f in g["files"]] == ["a.py", "b.py"],
      str([f["path"] for g in d["groups"] for f in g["files"]]))
check("orient: every path the plan did not place is reported",
      d.get("unplaced") == [], str(d.get("unplaced")))
check("orient: each file keeps its one-line note",
      any(f.get("note") == "the key" for g in d["groups"] for f in g["files"]))
check("orient: the review data travels WITH the plan (files/findings/scope)",
      (d.get("scope") or {}).get("tip") == c3 and d.get("files")
      and d.get("findings") is not None and d.get("summary"))
check("orient: ONE model call answers the plan", CALLS["n"] == 1, str(CALLS))


def _boom(*a, **k):
    raise RuntimeError("no api key")


IMP.single_shot = _boom
f = G.review_orient(WS, [c1, c2, c3])
check("orient: a model EXCEPTION is DATA (ok True, ai_error, no groups)",
      f.get("ok") is True and f.get("ai_error") and f.get("groups") == [],
      str(f.get("ai_error"))[:120])
check("orient: on a miss every file is still reported as unplaced",
      sorted(f.get("unplaced") or []) == ["a.py", "b.py"], str(f.get("unplaced")))

IMP.single_shot = lambda *a, **k: ("not json at all", "m")
j = G.review_orient(WS, [c1, c2, c3])
check("orient: an unparseable answer is DATA, never an exception",
      j.get("ok") is True and j.get("groups") == [] and j.get("ai_error"))
check("orient: the parser accepts a code fence and prose around the JSON",
      GA.parse_ai_orient('```json\n' + json.dumps(
          {"overview": "o", "groups": [{"name": "G", "files": [{"path": "a.py", "note": "n"}]}]})
          + '\n```', ["a.py", "b.py"])[1][0]["files"][0]["path"] == "a.py")

# --- 3. the API dispatch + fence -------------------------------------------
IMP.single_shot = _stub
A._session_ws = lambda sid: (WS, None)
api = A.git_review_ai({"session": "s", "repo": WS, "shas": [c1, c2, c3], "mode": "orient"})
check("api: POST /api/git/review with mode=orient answers a plan",
      api.get("ok") is True and api.get("mode") == "orient", str(api)[:200])
check("api: the orient branch lives in git_review_ai (one route, two readers)",
      'b.get("mode")' in API_SRC and "repogit.review_orient(" in API_SRC)
other = os.path.join(TMP, "other")
os.makedirs(other)
sh("init", "-q", cwd=other)
sh("config", "user.email", "edb5dddecbaa@example.com", cwd=other)
sh("config", "user.name", "edb5dddecbaa", cwd=other)
write(other, "z.txt", "z\n")
sh("add", "-A", cwd=other)
sh("commit", "-qm", "z", cwd=other)
zc = sh("rev-parse", "HEAD", cwd=other).stdout.strip()
check("api: orient passes the SAME workspace fence",
      A.git_review_ai({"session": "s", "repo": other, "shas": [zc],
                       "mode": "orient"}).get("ok") is False)

# --- 4. the review VIEW, now an ADDITIVE collapsible section ----------------
# 2026-12-08 (operator): the review is NO LONGER a takeover that hides Graph/Changes —
# it is ONE more collapsible section (`_gitSecHtml("review"`), the rich reader is its
# body, and its ✕ resets it. The old `Reviewing Comparison` title + back-arrow are gone
# (the section header + the ✕ replace them), so the live `Reviewing…` title is no
# longer asserted here.
check("ui: the review is an ADDITIVE collapsible section (no takeover)",
      "GIT_STATE.reviewView && rv0 && rv0.ok" not in UI
      and '_gitSecHtml("review"' in UI and "function _gitReviewViewHtml(rv)" in UI)
check("ui: the reader header carries base..tip + progress + a reset ✕",
      'class="gitrv-head"' in UI and 'id="gitvProg"' in UI and 'id="gitvOpen"' in UI
      and 'data-git-review-clear="1"' in UI)
check("ui: the reading controls name the position and step the review",
      ">Reading " in UI and 'data-gitv-nav="-1"' in UI
      and 'data-gitv-nav="viewnext"' in UI and "Mark Viewed &amp; Next" in UI)
check("ui: the checklist is grouped BY COMMIT, with subject, body and its files",
      '"gitrv-commit"' in UI and '"gitrv-subj"' in UI and '"gitrv-body"' in UI
      and '"gitrv-files"' in UI)
check("ui: each file has a viewed checkbox, an exclusion and a finding badge",
      'data-gitv-view="' in UI and 'data-gitv-exclude="' in UI
      and '"gitrv-fn"' in UI and "function _gitReviewToggleView(" in UI
      and "function _gitReviewToggleExclude(" in UI)
check("ui: viewed marks persist per repo+range",
      '"sf_git_rev:"' in UI and "function _gitReviewRestore(" in UI
      and "function _gitReviewPersist(" in UI)
check("ui: per-commit 'mark all' + global 'mark all as viewed' exist",
      'data-gitv-group-view="' in UI and 'data-gitv-all="1"' in UI
      and "Mark all as viewed" in UI and "Mark all as not viewed" in UI)
check("ui: 'Review complete' shows Copy Summary and Address Remaining with Agent",
      "Review complete" in UI and "Copy Summary" in UI
      and "Address Remaining with Agent" in UI)
check("ui: the findings pane keeps address/copy/save/reopen",
      "Address Findings with Agent" in UI and 'data-git-review-copy="1"' in UI
      and 'data-git-review-save="1"' in UI and 'data-git-review-reopen="1"' in UI)
check("ui: the instructions row has Review Diff, Orient and Review in Repo",
      'data-git-review-ai="1"' in UI and 'data-git-review-orient="1"' in UI
      and 'data-git-review-repo="1"' in UI and " Review Diff</button>" in UI
      and " Orient</button>" in UI and "Review in Repo" in UI)
check("ui: Orient POSTs mode=orient over the SAME selection",
      'mode: "orient"' in UI and "function gitReviewOrient(" in UI
      and '"/api/git/review"' in UI)
check("ui: the Orient plan renders ordered groups, notes, unplaced and Dismiss Plan",
      "function _gitReviewPlanHtml(" in UI and "Reading plan" in UI
      and '"gitrv-note"' in UI and "Not in the plan" in UI
      and 'data-gitv-plan-dismiss="1"' in UI and "Dismiss Plan" in UI)
check("ui: the plan becomes the reading ORDER (one row per path)",
      "function _gitReviewOrder(" in UI and "plan.groups" in UI
      and "plan.unplaced" in UI)
check("ui: a file row opens the range diff (linear) or the commit diff",
      "function _gitReviewOpen(" in UI and "gitShowDiff(path, false" in UI
      and "s.base, s.tip" in UI)
check("ui: Review in Repo hands a brief to the composer (never auto-sends)",
      "function gitReviewInRepo()" in UI and 'const inp = $("inp")' in UI
      and "inp.focus();" in UI)
check("ui: a phone layout exists for the review view",
      "@media (max-width: 640px)" in UI and ".gitsc .gitrv-head {" in UI
      and ".gitsc .gitrv-dir {" in UI)
check("ui: the review view is a CLOSED box (no row paints past the panel)",
      ".gitsc .gitrv-f {" in UI and "box-sizing: border-box" in UI)

# --- 5. the inline script still parses --------------------------------------
if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const parts = [];
let i = 0;
while (true) {
  const s = src.indexOf("<script", i);
  if (s < 0) break;
  const e = src.indexOf(">", s);
  if (e < 0) break;
  const c = src.indexOf("</script>", e);
  if (c < 0) break;
  if (src.slice(s, e + 1).indexOf("src=") < 0) parts.push(src.slice(e + 1, c));
  i = c + 9;
}
if (!parts.length) { console.log("no inline script"); process.exit(1); }
parts.forEach(p => new Function(p.replace(/^import[^\n]*$/gm, "").replace(/^export\s*\{[^}]*\};?\s*$/gm, "")));
console.log("parsed");
"""
    jf = os.path.join(TMP, "parse.js")
    write(TMP, "parse.js", js)
    p = subprocess.run(["node", jf, _spa_tmp(REPO)],
                       capture_output=True, text=True, timeout=60)
    check("js: the inline script parses", p.stdout.strip() == "parsed",
          (p.stderr or p.stdout)[:200])
else:
    print("SKIP js: node is not installed")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
