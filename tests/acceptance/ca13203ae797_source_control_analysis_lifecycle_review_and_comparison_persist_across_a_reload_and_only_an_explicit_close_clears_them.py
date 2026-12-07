#!/usr/bin/env python3
"""ca13203ae797 — Source Control: the ANALYSIS lifecycle (review + comparison survive a reload).

Operator (2026-12-08): *"se faccio refresh o restart si perde NO si deve perdere…
avevo fatto fior fior di analisi e persa per un refresh pagina… si deve aprire il
pannello analysis… sempre attivo collassabile così lo ritroviamo… credo che abbia la X
per chiudere in alto a destra gitlens"*.

In GitLens a review session and its Search & Compare results are PINNED state that
survives a webview reload; here `GIT_STATE` lived only in memory, so a page refresh
started empty and every analysis vanished. This pins the lifecycle that fixes it:

  * `_gitLiveSave()` writes the WHOLE analysis blob (review, comparison, stacked AI
    runs, Orient plan, reading position, viewed/excluded, both instruction texts) to
    `localStorage`, keyed per SESSION, and is invoked from `_gitRender` so it is
    always in sync with what is on screen;
  * it NEVER wipes a stored analysis when memory is momentarily empty (early return);
  * `_gitLiveRestore()` brings review + comparison + reading position + viewed marks
    back, and `loadGit` calls it only when memory is empty (a background graph refresh
    must not clobber live state);
  * the back arrow (`_gitReviewExit`) LEAVES the reader but KEEPS the review — it is
    no longer deleted on a mis-click, so it lives on as a collapsible section;
  * only the explicit ✕ (review / compare) calls `_gitLiveClear`, which removes the
    stored copy — close is the ONE deliberate drop;
  * the comparison's message box round-trips through `GIT_STATE.cmpInstr`.

Deterministic, no server, no network, no model.
Run: python3 tests/acceptance/ca13203ae797_source_control_analysis_lifecycle_review_and_comparison_persist_across_a_reload_and_only_an_explicit_close_clears_them.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (ordered app/*.js)."""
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


JS = _read_spa(REPO)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _fn(src, name):
    """The body text of `function name(` up to the next top-level `function `."""
    i = src.find("function %s(" % name)
    if i < 0:
        return ""
    j = src.find("\nfunction ", i + 1)
    return src[i:j if j > 0 else len(src)]


# --- 1. the persistence primitives exist and are wired ----------------------
save = _fn(JS, "_gitLiveSave")
restore = _fn(JS, "_gitLiveRestore")
clear = _fn(JS, "_gitLiveClear")
render = _fn(JS, "_gitRender")
loadgit = _fn(JS, "loadGit")

check("_gitLiveKey keys the analysis per SESSION", 'function _gitLiveKey()' in JS
      and 'sf_git_live:' in JS and '(sessionId || "default")' in JS)
check("save writes the WHOLE analysis blob (review+compare+plan+viewed+instr)",
      all(k in save for k in ('review:', 'compare:', 'reviewRuns', 'plan:',
                              'readPath', 'reviewView', 'viewed:', 'excluded:',
                              'instr:', 'cmpInstr')))
check("save NEVER wipes a stored analysis when memory is empty (early return)",
      'if (!rv && !cmp) return' in save)
check("restore brings review + comparison + reading state back",
      'GIT_STATE.review = o.review' in restore and 'GIT_STATE.compare = o.compare' in restore
      and 'GIT_STATE.reviewView =' in restore and 'GIT_STATE.plan = o.plan' in restore
      and 'GIT_STATE.viewed = o.viewed' in restore and 'GIT_STATE.cmpInstr = o.cmpInstr' in restore)
check("clear removes the stored copy only when BOTH parts are gone",
      'localStorage.removeItem(_gitLiveKey())' in clear and 'o.review = null' in clear
      and 'o.compare = null' in clear)
check("_gitRender persists on every render (always in sync with the screen)",
      '_gitLiveSave();' in render)
check("loadGit RESTORES the analysis, but only when memory is empty",
      'if (!GIT_STATE.review && !GIT_STATE.compare) _gitLiveRestore();' in loadgit)

# --- 2. the back arrow keeps the review; only the X clears -------------------
exit_fn = _fn(JS, "_gitReviewExit")
check("the back arrow LEAVES the reader but KEEPS the review (no more lost analysis)",
      'GIT_STATE.reviewView = false;' in exit_fn
      and 'GIT_STATE.review = null' not in exit_fn)
check("the review ✕ is the ONE deliberate close (clears the persisted copy)",
      '_gitLiveClear("review")' in JS and 'on("[data-git-review-clear]"' in JS)
check("the compare ✕ clears the persisted comparison too",
      '_gitLiveClear("compare")' in JS and 'data-git-cmp-clear' in JS)

# --- 3. the analysis is a COLLAPSIBLE section beside Graph/Changes ----------
check("the review renders as its own collapsible section (like Graph/Changes)",
      '_gitSecHtml("review"' in JS and '_gitSecHtml("compare"' in JS)

# --- 4. the comparison's message box round-trips ----------------------------
check("the compare instructions box is prefilled from the persisted cmpInstr",
      'esc(GIT_STATE.cmpInstr' in JS and '.gitcmp-instr' in JS)
check("typing in the compare box is persisted",
      'GIT_STATE.cmpInstr = ta.value; _gitLiveSave();' in JS)
check("typing in the review box is persisted",
      'GIT_STATE.revInstr = inp.value; _gitLiveSave();' in JS)

# --- 5. the inline script still parses --------------------------------------
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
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
    tmp = tempfile.mkdtemp()
    jf = os.path.join(tmp, "parse.js")
    with open(jf, "w", encoding="utf-8") as f:
        f.write(js)
    sf = os.path.join(tmp, "spa.html")
    with open(sf, "w", encoding="utf-8") as f:
        f.write(JS)
    p = subprocess.run(["node", jf, sf], capture_output=True, text=True, timeout=60)
    check("js: the inline script parses", p.stdout.strip() == "parsed",
          (p.stderr or p.stdout)[:200])
else:
    print("SKIP js: node is not installed")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
