#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: the ANALYSIS lifecycle (review + comparison survive a reload).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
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
  * the review is an ADDITIVE collapsible section (no takeover that hides the other
    sections), and only the explicit ✕ (review / compare) calls `_gitLiveClear`, which
    removes the stored copy — close is the ONE deliberate drop;
  * the comparison's message box round-trips through `GIT_STATE.cmpInstr`.

Deterministic, no server, no network, no model.
Run: python3 tests/acceptance/ca13203ae797_source_control_analysis_lifecycle_review_and_comparison_persist_across_a_reload_and_only_an_explicit_close_clears_them.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Isolated stores for the SERVER-side persistence check (set BEFORE importing longrun).
_TMPDATA = tempfile.mkdtemp(prefix="sf-live-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(_TMPDATA, _k)
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))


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
apply = _fn(JS, "_gitLiveApply")
hydrate = _fn(JS, "_gitLiveHydrate")
push = _fn(JS, "_gitLivePush")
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
      'GIT_STATE.review = o.review' in apply and 'GIT_STATE.compare = o.compare' in apply
      and 'GIT_STATE.reviewView =' in apply and 'GIT_STATE.plan = o.plan' in apply
      and 'GIT_STATE.viewed = o.viewed' in apply and 'GIT_STATE.cmpInstr = o.cmpInstr' in apply)
check("clear removes the stored copy only when BOTH parts are gone",
      'localStorage.removeItem(_gitLiveKey())' in clear and 'o.review = null' in clear
      and 'o.compare = null' in clear)
check("_gitRender persists on every render (always in sync with the screen)",
      '_gitLiveSave();' in render)
check("loadGit hydrates: LOCAL first, then the SERVER copy when this device never had it",
      '_gitLiveRestore();' in loadgit and '_gitLiveHydrate(GIT_STATE.repo)' in loadgit)
check("the blob is timestamped so the NEWER of local/server wins on load",
      'saved_at = Date.now()' in save and 'saved_at' in hydrate)
check("save pushes the analysis to the SERVER (cross-device), debounced",
      '_gitLivePush(' in save and 'setTimeout(' in push and '"/api/git/live"' in push)
check("the ✕ clears the SERVER copy too (not just localStorage)",
      '"clear: true"' in clear or 'clear: true' in clear)

# --- 2. the review is an ADDITIVE section; only the X clears ----------------
# 2026-12-08 (operator): the review is no longer a takeover that hides the other
# sections — it is one more collapsible section; the ✕ resets it to nominal.
check("the review is an ADDITIVE collapsible section (no takeover)",
      "GIT_STATE.reviewView && rv0 && rv0.ok" not in JS
      and '_gitSecHtml("review"' in JS)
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
      'GIT_STATE.revInstr = inp.value' in JS and '_gitLiveSave();' in JS)

# --- 4b. SERVER-side persistence: store, load, clear, cap, routes -----------
from longrun.core import repogit as G          # noqa: E402
from longrun.core import git_analysis as GA  # split 2026-12-08: moved helpers
from longrun.core import api_v02 as A          # noqa: E402

WS = os.path.join(_TMPDATA, "ws")
os.makedirs(WS, exist_ok=True)
subprocess.run(["git", "init", "-q", "-b", "main"], cwd=WS, capture_output=True, text=True)

blob = {"saved_at": 111, "review": {"ok": True, "repo": WS, "scope": {"range": "a..b"}},
        "compare": None, "reviewView": True, "viewed": {"x.py": True}}
sv = GA.live_save(WS, blob)
check("backend: live_save stores the analysis for the repository", sv.get("ok") is True,
      str(sv)[:120])
ld = GA.live_load(WS)
check("backend: live_load returns EXACTLY what was saved",
      ld.get("ok") is True and ld.get("blob") == blob, str(ld)[:160])
big = {"saved_at": 1, "blob": "x" * (GA.LIVE_MAX_BYTES + 10)}
over = GA.live_save(WS, big)
check("backend: an oversize analysis is REFUSED whole (never truncated)",
      over.get("ok") is False and over.get("too_large") is True, str(over)[:120])
check("backend: a non-object blob is refused", GA.live_save(WS, ["x"]).get("ok") is False)
cl = GA.live_clear(WS)
# Re-pointed 2026-12-21: live_clear no longer deletes the state file — a
# deletion must survive itself, so the clear leaves a tombstone-only blob
# (35434e002a95 (d)). The lifecycle invariant is unchanged and still fully
# asserted: after the ✕ the analysis is GONE (no review, no runs, no
# compare); what remains is only the guard record that it was cleared.
_clb = GA.live_load(WS).get("blob") or {}
check("backend: live_clear drops it (the server side of the ✕)",
      cl.get("ok") is True and cl.get("removed") is True
      and _clb.get("review") is None and _clb.get("reviewRuns") == []
      and _clb.get("compare") is None and _clb.get("deletedRuns") == [])

A._session_ws = lambda sid: (WS, None)
api_sv = A.git_live_save({"session": "s", "repo": WS, "blob": blob})
check("api: POST /api/git/live persists behind the workspace fence", api_sv.get("ok") is True,
      str(api_sv)[:120])
api_ld = A.git_live({"session": "s", "repo": WS})
check("api: GET /api/git/live reads it back", api_ld.get("ok") is True
      and api_ld.get("blob") == blob, str(api_ld)[:120])
api_cl = A.git_live_save({"session": "s", "repo": WS, "clear": True})
_clb = A.git_live({"session": "s", "repo": WS}).get("blob") or {}
check("api: POST clear drops it (tombstone-only blob remains)",
      api_cl.get("ok") is True
      and _clb.get("review") is None and _clb.get("reviewRuns") == []
      and _clb.get("compare") is None)
other = os.path.join(_TMPDATA, "outside")
os.makedirs(other, exist_ok=True)
subprocess.run(["git", "init", "-q"], cwd=other, capture_output=True, text=True)
check("api: a repository OUTSIDE the workspace is refused by the fence",
      A.git_live({"session": "s", "repo": other}).get("ok") is False)

API_SRC = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("api: the /api/git/live routes are wired (GET + POST, same handler family)",
      'if path == "/api/git/live":' in API_SRC and "git_live(qs)" in API_SRC
      and "git_live_save(body)" in API_SRC and "def git_live(" in API_SRC
      and "def git_live_save(" in API_SRC)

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
