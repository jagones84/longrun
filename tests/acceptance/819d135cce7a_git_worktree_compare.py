#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: compare two worktrees (GitLens' two-step compare).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""819d135cce7a — Source Control: compare two worktrees (GitLens' two-step compare).

Operator (2026-12-04): *"perché doppia checkbox nei nomi repositories worktree? no
ne basta una? perché non c'è la possibilità di fare compare tra diversi worktree?
vedi come le altre harness IDE GitLens lo implementano nel dettaglio e fixa in
worktree"*.

Pinned here:
  * `repogit.compare(a, b)` diffs the TIPS of two checkouts of ONE git dir
    (worktrees share their object database); two unrelated repositories are
    refused with the reason, and identical tips answer an empty list;
  * `repogit.diff(..., a=, b=)` answers ONE file between the two commits, and a
    revision that looks like an option is refused before git runs;
  * `GET /api/git/compare` and `GET /api/git/diff?a=&b=` exist; both paths pass
    the SAME workspace fence as every other panel read;
  * the repository row paints ONE state (the checkbox) — the second ▣/▢ glyph is
    gone — and carries the compare control (`data-git-cmp`, the ⇄ glyph);
  * the panel renders a `Compare` section (two tips, one row per file, ✕ to
    close), and a row opens the diff through the `a`/`b` reading;
  * the Repositories list is a TREE: a worktree row carries its main checkout's
    path (`parent`) and is drawn INDENTED under that repository, never as a flat
    sibling — and the markup is balanced (a stray `</div>` used to close the
    section one row early);
  * a compare SIDE may be a BRANCH, not only a checkout (`ref_a`/`ref_b`, applied
    through `/api/git/compare?aref=&bref=`), so a branch compares against the
    working tree or another branch; the picker checkbox is never silently
    `disabled` — a refused untick says why instead of doing nothing.

Deterministic, no server, no network.
Run: python3 tests/acceptance/819d135cce7a_git_worktree_compare.py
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

TMP = tempfile.mkdtemp(prefix="sf-v1523-")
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


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def mkrepo(path):
    os.makedirs(path, exist_ok=True)
    sh("init", "-q", "-b", "main", cwd=path)
    sh("config", "user.email", "819d135cce7a@example.com", cwd=path)
    sh("config", "user.name", "819d135cce7a", cwd=path)
    sh("config", "commit.gpgsign", "false", cwd=path)
    write(os.path.join(path, "a.txt"), "one\n")
    sh("add", "-A", cwd=path)
    sh("commit", "-qm", "base", cwd=path)
    return path


# --- 1. two worktrees of ONE repository, each on its own branch ---------------
WS = mkrepo(os.path.join(TMP, "ws"))
wt1 = os.path.join(TMP, "wt1")
wt2 = os.path.join(TMP, "wt2")
sh("worktree", "add", "-q", "-b", "feature1", wt1, cwd=WS)
sh("worktree", "add", "-q", "-b", "feature2", wt2, cwd=WS)
write(os.path.join(wt1, "a.txt"), "one\nfeature\n")
write(os.path.join(wt1, "b.txt"), "new\n")
sh("add", "-A", cwd=wt1)
sh("commit", "-qm", "feature one", cwd=wt1)
write(os.path.join(wt2, "a.txt"), "one\ntwo\n")
sh("add", "-A", cwd=wt2)
sh("commit", "-qm", "feature two", cwd=wt2)

cmp_ = G.compare(wt1, wt2)
files = {f["path"]: f for f in (cmp_.get("files") or [])}
check("compare: the two worktrees answer ok with both tips named",
      cmp_.get("ok") is True
      and (cmp_.get("a") or {}).get("branch") == "feature1"
      and (cmp_.get("b") or {}).get("branch") == "feature2",
      str(cmp_)[:200])
check("compare: both tips carry a full commit id",
      len((cmp_.get("a") or {}).get("sha") or "") == 40
      and len((cmp_.get("b") or {}).get("sha") or "") == 40)
check("compare: the changed file is listed with its status and counts",
      files.get("a.txt", {}).get("status") == "M"
      and files.get("a.txt", {}).get("add") == 1
      and files.get("a.txt", {}).get("del") == 1, str(files.get("a.txt")))
check("compare: a file only the FIRST tip has reads as a deletion A→B",
      files.get("b.txt", {}).get("status") == "D"
      and files.get("b.txt", {}).get("del") == 1, str(files.get("b.txt")))
# A third worktree born from the SAME commit as the main checkout: identical tips
# answer an empty list with ok True — "the two checkouts agree", not an error.
wt3 = os.path.join(TMP, "wt3")
sh("worktree", "add", "-q", "-b", "same-tip", wt3, cwd=WS)
same = G.compare(WS, wt3)
check("compare: identical tips answer an empty list, never an error",
      same.get("ok") is True and same.get("files") == [], str(same)[:200])
check("compare: the file list is bounded (`truncated` is part of the answer)",
      "truncated" in G.compare(WS, wt1))

# The main checkout is a checkout of the SAME git dir: it compares too.
main_cmp = G.compare(WS, wt1)
check("compare: the main checkout compares with its worktree",
      main_cmp.get("ok") is True
      and "b.txt" in {f["path"] for f in (main_cmp.get("files") or [])}, str(main_cmp)[:200])

# Two UNRELATED repositories cannot be compared — a clear refusal, not a guess.
other = mkrepo(os.path.join(TMP, "other"))
bad = G.compare(wt1, other)
check("compare: two unrelated repositories are refused with the reason",
      bad.get("ok") is False and "same repository" in (bad.get("error") or ""),
      str(bad)[:200])
check("compare: the SAME path twice is refused",
      G.compare(wt1, wt1).get("ok") is False)

# --- 2. one file between the two tips ----------------------------------------
ta, tb = G.tip(wt1), G.tip(wt2)
one = G.diff(wt1, "a.txt", a=ta["sha"], b=tb["sha"])
check("diff a/b: the file's rows compare tipA with tipB",
      one.get("ok") is True
      and any(r.get("l") == "feature" and r.get("r") == "two" for r in one.get("rows") or []),
      str(one)[:200])
check("diff a/b: an option-looking revision never reaches git",
      G.diff(wt1, "a.txt", a="--upload-pack=x", b=tb["sha"]).get("ok") is False)
check("diff a/b: a missing path is an error, not an empty diff",
      G.diff(wt1, None, a=ta["sha"], b=tb["sha"]).get("ok") is False)
check("tip: names the branch and the commit of a checkout",
      ta["branch"] == "feature1" and len(ta["sha"]) == 40, str(ta))

# --- 3. the API handlers and the fence ---------------------------------------
A._session_ws = lambda sid: (WS, None)
ok_api = A.git_compare({"session": "s", "a": wt1, "b": wt2})
check("api: the compare handler answers the two worktrees",
      ok_api.get("ok") is True, str(ok_api)[:200])
check("api: a path OUTSIDE the workspace is refused by the same fence",
      A.git_compare({"session": "s", "a": wt1, "b": other}).get("ok") is False)
check("api: /api/git/compare is routed, and /api/git/diff carries a/b",
      '"/api/git/compare"' in API_SRC
      and "a=(q.get(\"a\") or \"\").strip() or None" in API_SRC
      and "b=(q.get(\"b\") or \"\").strip() or None" in API_SRC)

# --- 3b. compare with a BRANCH (a ref), not only two checkouts ----------------
# 2026-12-04 (operator: *"tutto deve poter confrontare"*): a side may name a ref,
# so a branch compares with the working tree, or two branches with each other.
br = G.compare(WS, WS, ref_a="feature1", ref_b="feature2")
check("compare: two BRANCHES of one repo compare tip to tip",
      br.get("ok") is True
      and (br.get("a") or {}).get("branch") == "feature1"
      and (br.get("b") or {}).get("branch") == "feature2", str(br)[:200])
check("compare: a branch compares against the working tree (one ref empty)",
      G.compare(WS, WS, ref_a="feature1").get("ok") is True)
check("compare: the SAME branch twice is refused",
      G.compare(WS, WS, ref_a="feature1", ref_b="feature1").get("ok") is False)
check("compare: an unknown branch is refused with the reason",
      (lambda r: r.get("ok") is False and "unknown branch" in (r.get("error") or ""))(
          G.compare(WS, WS, ref_a="no-such-branch")))
check("compare: an option-looking ref never reaches git",
      G.compare(WS, WS, ref_a="--upload-pack=x").get("ok") is False)
_ref_api = A.git_compare({"session": "s", "a": WS, "b": WS,
                          "aref": "feature1", "bref": "feature2"})
check("api: /api/git/compare carries aref/bref through to repogit.compare",
      _ref_api.get("ok") is True and 'ref_a=q.get("aref")' in API_SRC
      and 'ref_b=q.get("bref")' in API_SRC, str(_ref_api)[:160])

# --- 4. the panel: ONE state per row, and the compare controls ---------------
check("ui: the duplicate ▣/▢ state glyph is gone from the row",
      "gitrepo-ic" not in UI and ">▣<" not in UI and ">▢<" not in UI)
check("ui: every row carries the compare control (`data-git-cmp`, ⇄)",
      "function _gitRepoCmpHtml(r)" in UI
      and 'data-git-cmp="' in UI and ">⇄</button>" in UI)
check("ui: the compare is GitLens' two-step pick, then the second click fetches",
      "async function gitPickCompare(root, ref)" in UI
      and '"/api/git/compare?session="' in UI
      and "GIT_STATE.cmp = t;" in UI)
check("ui: the Compare section names both tips and lists the files",
      '_gitSecHtml("compare"' in UI
      and "function _gitCompareHtml(cmp)" in UI
      and 'data-git-cdiff="' in UI
      and 'data-git-cmp-clear="1"' in UI)
check("ui: a compare row opens the diff through the a/b reading",
      "gitShowDiff(row.dataset.gitCdiff, false, undefined," in UI
      and 'cmp.a.sha, cmp.b.sha' in UI
      and '+ (a && b ? "&a=" + encodeURIComponent(a)' in UI)

# --- 5. the Repositories list is a TREE: worktrees under their repo ----------
# 2026-12-04 (operator: *"longrun repos dovrebbe avere al disotto di lui i
# worktree afferenti a quella REPO"*): the row carries WHO its main checkout is.
rr = G.repos(WS)
main_real = os.path.realpath(WS)
wrows = [r for r in rr["repos"] if r.get("worktree")]
check("repos: a linked worktree is a row the list returns",
      len(wrows) >= 2, str([r.get("path") for r in rr["repos"]]))
check("repos: every worktree row names its main checkout (`parent`)",
      bool(wrows) and all(r.get("parent") == main_real for r in wrows),
      str([(r.get("name"), r.get("parent")) for r in wrows]))
# A worktree is attached to ITS repository — never to another one's row.
other_wt = os.path.join(TMP, "other-wt")
sh("worktree", "add", "-q", "-b", "other-branch", other_wt, cwd=other)
ow = [r for r in G.repos(other)["repos"] if r.get("worktree")]
check("repos: a worktree is attached to its OWN repo, never another",
      bool(ow) and all(r.get("parent") == os.path.realpath(other)
                       and r.get("parent") != main_real for r in ow),
      str([(r.get("name"), r.get("parent")) for r in ow]))
check("ui: a worktree is drawn indented under its repository (nested, not flat)",
      "function _gitRepoRowHtml(r, child)" in UI
      and "gitrepo-kids" in UI
      and '(r.parent || "") === m.path' in UI)
_seg = UI.split("function _gitRepoRowHtml", 1)[1].split("/* One repository's commit area", 1)[0]
check("ui: the Repositories markup is balanced (a stray </div> closed the section "
      "one row early)",
      _seg.count("<div") == _seg.count("</div>") and _seg.count("<div") >= 4,
      "div=%d /div=%d" % (_seg.count("<div"), _seg.count("</div>")))
check("ui: a compare side may be a BRANCH (the ONE control's menu, same two-step pick)",
      "async function gitRepoCompareMenu(anchor, repo)" in UI
      and "function _gitCmpTarget(root, ref)" in UI
      and 'gitPickCompare(repo, b.name)' in UI
      and '"&aref=" + encodeURIComponent(first.ref)' in UI
      and '"&bref=" + encodeURIComponent(t.ref)' in UI)
check("ui: the picker checkbox is never silently `disabled` — a click always acts",
      "disabled" not in _seg
      and "at least one repository stays selected" in UI)

# --- 6. the inline script still parses (one JS syntax error freezes the panel) --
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
    write(jf, js)
    p = subprocess.run(["node", jf, _spa_tmp(REPO)],
                       capture_output=True, text=True, timeout=60)
    check("js: the inline script parses", p.stdout.strip() == "parsed",
          (p.stderr or p.stdout)[:200])
else:
    print("SKIP js: node is not installed")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
