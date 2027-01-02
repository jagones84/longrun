#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: a commit SELECTION reviewed into findings (GitLens' Review).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""11d0df93d949 — Source Control: a commit SELECTION reviewed into findings (GitLens' Review).

Operator (2026-12-04): *"con ctrl+click invece di espandere il commit selezioni più
commit uno per uno … anche con più click che li prende tutti dal primo al selezionato
… e poi rimangono selezionate. Ci sarà un tasto REVIEW … che fa la review dei commit
contenuti dentro la selezione, trovando i FINDINGS … possibilità di addressarli
all'agente"*.

Pinned here:
  * `repogit.review(repo, shas)` reviews the RANGE a selection spans (its newest
    commit's tip, its oldest commit's parent as base) and answers deterministic
    findings — conflict markers, a hard-coded credential, a private key, an AWS key,
    a debug breakpoint / console.log, a TODO, a secret-looking file, "no test
    touched", "large change";
  * findings are SORTED critical → warning → suggestion and carry file:line plus a
    snippet, so the panel can draw them and hand one to an agent;
  * a non-hex SHA is dropped, an empty selection is refused with a reason;
  * `GET /api/git/review` is routed and passes the same workspace fence;
  * the panel ctrl/cmd-clicks to toggle ONE commit and shift-clicks to select the
    RANGE from the anchor, keeps the selection (Esc clears it), shows a selection
    toolbar with a Review action, and renders the findings in a Review section with
    an "address with agent" action on every finding.

Deterministic, no server, no network.
Run: python3 tests/acceptance/11d0df93d949_git_commit_review.py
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

TMP = tempfile.mkdtemp(prefix="sf-v1524-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.core import api_v02 as A          # noqa: E402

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
sh("config", "user.email", "11d0df93d949@example.com", cwd=WS)
sh("config", "user.name", "11d0df93d949", cwd=WS)
sh("config", "commit.gpgsign", "false", cwd=WS)
write(WS, "app.py", "X = 1\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "base", cwd=WS)

# c1 — a hard-coded credential + a TODO
write(WS, "app.py", 'X = 1\nAPI_KEY = "sk-live-abcdefghijklmnop"\n# TODO rotate\n')
sh("commit", "-aqm", "add config", cwd=WS)
c1 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()

# c2 — a committed conflict marker + a console.log
write(WS, "web.js", "<<<<<<< HEAD\nconsole.log('debug')\n=======\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "oops conflict", cwd=WS)
c2 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()

# c3 — a debug breakpoint (and nothing else)
write(WS, "app.py", 'X = 1\nAPI_KEY = "sk-live-abcdefghijklmnop"\n# TODO rotate\nbreakpoint()\n')
sh("commit", "-aqm", "add breakpoint", cwd=WS)
c3 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()

# --- 1. the range review ----------------------------------------------------
r = G.review(WS, [c1, c2, c3])
check("review: a three-commit selection answers ok", r.get("ok") is True, str(r)[:200])
check("review: the selection is linear on one history (one range diff)",
      r.get("linear") is True, str(r.get("linear")))
check("review: the scope names the range and counts the commits",
      r["scope"]["tip"] == c3 and len(r.get("commits") or []) == 3,
      str(r.get("scope")))
check("review: the files of the range are listed with counts",
      (r.get("summary") or {}).get("files", 0) >= 2, str(r.get("summary")))
rules = {f["rule"] for f in r.get("findings") or []}
check("review: a hard-coded credential is CRITICAL",
      "secret-assign" in rules
      and any(f["rule"] == "secret-assign" and f["severity"] == "critical"
              for f in r["findings"]))
check("review: a committed conflict marker is CRITICAL",
      any(f["rule"] == "conflict-marker" and f["severity"] == "critical"
          for f in r["findings"]))
check("review: a debug breakpoint and a console.log are WARNINGS",
      "debug-breakpoint" in rules and "debug-print" in rules
      and all(f["severity"] == "warning" for f in r["findings"]
              if f["rule"] in ("debug-breakpoint", "debug-print")))
check("review: a TODO is a SUGGESTION", "todo-fixme" in rules)
check("review: a source change with no test touched says so",
      "no-test-touch" in rules)
check("review: every finding carries a severity, a path/line and a message",
      all(f.get("severity") in ("critical", "warning", "suggestion")
          and "path" in f and isinstance(f.get("line"), int) and f.get("message")
          for f in r["findings"]))
check("review: findings are sorted critical → warning → suggestion",
      [f["severity"] for f in r["findings"]]
      == sorted([f["severity"] for f in r["findings"]],
                key={"critical": 0, "warning": 1, "suggestion": 2}.get))
check("review: the findings point at the file and line of the added code",
      any(f["rule"] == "debug-breakpoint" and f["path"] == "app.py" and f["line"] >= 1
          for f in r["findings"]))
# 2026-12-04 (operator: "perché c'è review? a che serve? solo AI review fa davvero
# qualcosa"): a clean review printed "no findings" and nothing else, so it read as a
# dead button. The answer now carries the CHECKLIST it ran, with each check's hits.
checks = r.get("checks") or []
by_id = {c.get("id"): c for c in checks}
check("review: the answer lists EVERY check that ran (a clean pass is evidence)",
      {"conflict-marker", "private-key", "aws-access-key", "secret-assign",
       "debug-breakpoint", "debug-print", "todo-fixme", "secret-file",
       "no-test-touch", "large-change"} <= set(by_id),
      str(sorted(by_id)))
check("review: each check carries a human label and its hit count",
      all(c.get("label") and isinstance(c.get("hits"), int) for c in checks)
      and by_id["debug-breakpoint"]["hits"] >= 1 and by_id["private-key"]["hits"] == 0,
      str([(c.get("id"), c.get("hits")) for c in checks]))

# --- 2. one commit, and the refusals ----------------------------------------
one = G.review(WS, [c1])
check("review: a SINGLE commit reviews only its own change",
      one.get("ok") is True
      and {f["rule"] for f in one["findings"]} >= {"secret-assign"}
      and "conflict-marker" not in {f["rule"] for f in one["findings"]},
      str(sorted(f["rule"] for f in one.get("findings") or [])))
check("review: an empty selection is refused with a reason",
      G.review(WS, []).get("ok") is False
      and "select" in (G.review(WS, []).get("error") or "").lower())
check("review: a non-hex / option-looking sha never reaches git",
      G.review(WS, ["--upload-pack=x"]).get("ok") is False)
check("review: a folder that is not a repository is refused",
      G.review(os.path.join(TMP, "nope"), [c1]).get("ok") is False)

# --- 3. the API handler and the fence ---------------------------------------
A._session_ws = lambda sid: (WS, None)
api_ok = A.git_review({"session": "s", "repo": WS, "shas": ",".join([c1, c2, c3])})
check("api: the review handler answers the selection", api_ok.get("ok") is True,
      str(api_ok)[:200])
other = os.path.join(TMP, "other")
os.makedirs(other)
sh("init", "-q", cwd=other)
sh("config", "user.email", "11d0df93d949@example.com", cwd=other)
sh("config", "user.name", "11d0df93d949", cwd=other)
write(other, "z.txt", "z\n")
sh("add", "-A", cwd=other)
sh("commit", "-qm", "z", cwd=other)
zc = sh("rev-parse", "HEAD", cwd=other).stdout.strip()
check("api: a repository OUTSIDE the workspace is refused by the fence",
      A.git_review({"session": "s", "repo": other, "shas": zc}).get("ok") is False)
check("api: /api/git/review is routed",
      '"/api/git/review"' in API_SRC and "def git_review(" in API_SRC
      and 'shas = [s.strip() for s in (q.get("shas") or "").split(",")' in API_SRC)

# --- 4. the panel: multi-select, the Review section, address with agent ------
check("ui: ctrl/cmd-click TOGGLES one commit, shift-click selects the RANGE",
      "function _gitSelClick(sha, repo, ev)" in UI
      and "ev.ctrlKey || ev.metaKey" in UI
      and "ev.shiftKey" in UI
      and "GIT_STATE.msel = order.slice(lo, hi + 1)" in UI)
check("ui: the selection is a highlight on the commit row",
      '.gitgrow.msel' in UI and "gitgselmark" in UI
      and "(msel ? \" msel\" : \"\")" in UI)
check("ui: the selection toolbar carries the Review action",
      "data-git-review=\"1\"" in UI and "function gitReviewSelection(repo)" in UI
      and '"/api/git/review?session="' in UI)
check("ui: the review row is ALWAYS visible — empty it teaches the gesture",
      # 2026-12-04 (operator: "non vedo nessuna interfaccia … per fare review"): the
      # surface used to exist only AFTER a hidden gesture, so it looked absent.
      # 2026-12-05 (baf8c8485dcc): the sentence is now ONE PER DEVICE — a phone was being
      # taught `ctrl-click`, a gesture it cannot perform. Both texts must exist, and
      # the pointer one must keep the exact desktop keys.
      "gitmsel-hint" in UI and ".gitmsel-hint" in UI
      and "hint-pointer" in UI and "hint-touch" in UI
      and "select commits to review — " in UI
      and "ctrl-click one by one, shift-click for a range" in UI
      and "tap a commit to review it" in UI)
check("ui: the review can SAVE the findings to a Markdown file",
      'data-git-review-save="1"' in UI and "function _gitReviewSave()" in UI
      and "code-review-" in UI and "URL.createObjectURL" in UI
      and "if (withAsk !== false)" in UI)
check("ui: Esc clears the selection", "window._gitEscBound" in UI
      and 'ev.key !== "Escape"' in UI)
check("ui: a Review section lists the findings by severity",
      # 2026-12-08 (operator): the review is ONE collapsible section whose body is the
      # RICH reader (`_gitReviewViewHtml`); the old summary renderer was folded into it
      # (one renderer, no duplicate) and the takeover mode was removed.
      '_gitSecHtml("review"' in UI and "function _gitReviewViewHtml(rv)" in UI
      and "sev-critical" in UI and "sev-warning" in UI and "sev-suggestion" in UI)
check("ui: the section STATES the rule checklist (a clean pass is not a blank pane)",
      "function _gitReviewChecksHtml(rv)" in UI and "_gitReviewChecksHtml(rv)" in UI
      and "rule checks ran · all clean" in UI and "gitrev-chk" in UI)
check("ui: a clean rule review offers the AI pass in place (one click, same selection)",
      # 2026-12-08 (operator): the review is one collapsible section whose reader row
      # ALWAYS carries the AI pass on the SAME selection, so a clean rule review is one
      # click away — the old one-off `gitrev-next` block was folded into that row.
      'data-git-review-ai="1"' in UI and 'data-gitrev-instr="1"' in UI
      and "Review Diff</button>" in UI)
check("ui: the two buttons STATE their difference (free rules vs one model call)",
      "free, offline rule checks" in UI and "one model call" in UI)
check("ui: every finding can be ADDRESSED to the agent, copied, dismissed",
      "function _gitAddressFindings(rv, findings)" in UI
      and 'data-git-rf-address="' in UI and 'data-git-rf-copy="' in UI
      and 'data-git-rf-dismiss="' in UI and 'data-git-review-address="1"' in UI)
check("ui: 'address' hands the brief to the agent COMPOSER (never sends by itself)",
      'const inp = $("inp")' in UI and "inp.value = " in UI and "inp.focus()" in UI)
check("ui: a commit row opens the selection menu on right-click",
      'row.addEventListener("contextmenu"' in UI and "Review \" + n + \" commit" in UI)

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
