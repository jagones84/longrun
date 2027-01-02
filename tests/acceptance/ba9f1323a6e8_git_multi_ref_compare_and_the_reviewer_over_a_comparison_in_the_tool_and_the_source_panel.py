#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: the MULTI-ref compare + the reviewer over a comparison.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ba9f1323a6e8 — Source Control: the MULTI-ref compare + the reviewer over a comparison.

Operator (2026-12-08): *"non c'è un tool compare … una specie di compare multirami? …
tra i tre rami e l'ultimo corrente? … implementalo anche come tool git … con input i
commit da comparare … il compare ha messaggio utente simile all user quindi può dare
messaggio per raffinare analisi … la parte di tool git e di webui source panel con tutto
ciò che fa gitlens copiato al minimo dettaglio"*.

GitLens' "Search & Compare" compares TWO refs at a time ("Select for Compare" → "Compare
with Selected"). This pins Longrun's N-up answer, the `compare` tool and the Source panel:

  * `repogit.compare_refs(repo, refs)` — 2+ refs of ONE repository: every ref with its
    `ahead`/`behind` vs the checkout's own line (the SAME base `unmerged_branches` uses),
    every unordered PAIR with its ahead/behind and the files that differ; an unresolvable
    ref is reported in `unknown`, never dropped; fewer than two resolved refs is refused;
    two refs on one commit answer `same:true` with no files;
  * `repogit.compare_ai(repo, refs, instructions)` — the DETERMINISTIC comparison, then
    ONE `reviewer` call that reads it with the operator's MESSAGES applied, in the SAME
    findings shape the review uses; a model miss is DATA (`ai_error`), never a crash;
  * `_extract_json` / `_ask_reviewer` are the ONE parse + ONE model seam the review and
    the comparison share (the review's own behaviour is pinned by 31a158b16a41);
  * the `git.compare` tool: `refs` routes to `compare_refs`, `instructions`/`messages`
    (or `mode:"ai"`) to `compare_ai`, plain `a`/`b` unchanged;
  * `GET /api/git/compare?refs=` and `POST /api/git/compare` are routed to the SAME
    handlers behind the ONE workspace fence;
  * the Source panel: a "compare several refs…" picker with ticks, the refs/pairs body,
    the operator's instructions box and the ✨ reviewer trigger.

Deterministic, no server, no network (the model seam is stubbed).
Run: python3 tests/acceptance/ba9f1323a6e8_git_multi_ref_compare_and_the_reviewer_over_a_comparison_in_the_tool_and_the_source_panel.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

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


TMP = tempfile.mkdtemp(prefix="sf-vcmp-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.core import git_analysis as GA  # split 2026-12-08: moved helpers
from longrun.core import api_v02 as A          # noqa: E402
from longrun.tools import tools as T           # noqa: E402
from longrun.util import improve as IMP        # noqa: E402

SPA = _read_spa(REPO)
API_SRC = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
TOOLS_SRC = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"),
                 encoding="utf-8").read()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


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
sh("config", "user.email", "ba9f1323a6e8@example.com", cwd=WS)
sh("config", "user.name", "ba9f1323a6e8", cwd=WS)
sh("config", "commit.gpgsign", "false", cwd=WS)
write(WS, "app.py", "X = 1\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "base", cwd=WS)
# feat-a: a brand new file
sh("checkout", "-q", "-b", "feat-a", cwd=WS)
write(WS, "feat_a.py", "A = 1\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "add feature a", cwd=WS)
# feat-b: edits the same shared file
sh("checkout", "-q", "main", cwd=WS)
sh("checkout", "-q", "-b", "feat-b", cwd=WS)
write(WS, "app.py", "X = 2\n")
sh("commit", "-aqm", "bump X", cwd=WS)
# dup: same commit as main (an identical pair)
sh("checkout", "-q", "main", cwd=WS)
sh("branch", "dup", cwd=WS)

# --- 1. compare_refs: the N-up comparison -----------------------------------
cmp = G.compare_refs(WS, ["main", "feat-a", "feat-b", "dup"])
check("compare_refs: the set answers ok with every ref and its base",
      cmp.get("ok") is True and cmp.get("base") == "main"
      and [r["ref"] for r in cmp["refs"]] == ["main", "feat-a", "feat-b", "dup"],
      str(cmp)[:200])
byref = {r["ref"]: r for r in cmp["refs"]}
check("compare_refs: main is 0/0 vs its own line",
      byref["main"]["ahead"] == 0 and byref["main"]["behind"] == 0, str(byref["main"]))
check("compare_refs: every other ref reports its ahead vs the base (a real int)",
      byref["feat-a"]["ahead"] == 1 and byref["feat-b"]["ahead"] == 1,
      "%s %s" % (byref["feat-a"], byref["feat-b"]))
check("compare_refs: one PAIR per unordered couple (n*(n-1)/2)",
      len(cmp["pairs"]) == 6, len(cmp["pairs"]))
pairs = {(p["a"], p["b"]): p for p in cmp["pairs"]}
check("compare_refs: an identical pair is `same` with no files",
      pairs[("main", "dup")]["same"] is True and pairs[("main", "dup")]["files"] == [],
      str(pairs[("main", "dup")]))
check("compare_refs: a differing pair carries its ahead/behind and its files",
      pairs[("feat-a", "feat-b")]["same"] is False
      and pairs[("feat-a", "feat-b")]["ahead"] is not None
      and {f["path"] for f in pairs[("feat-a", "feat-b")]["files"]} == {"app.py", "feat_a.py"},
      str(pairs[("feat-a", "feat-b")]["files"]))
check("compare_refs: an unresolvable ref is REPORTED, never dropped",
      G.compare_refs(WS, ["main", "nope", "feat-a"])["unknown"] == ["nope"],
      str(G.compare_refs(WS, ["main", "nope", "feat-a"]).get("unknown")))
check("compare_refs: fewer than two refs is refused",
      G.compare_refs(WS, ["main"]).get("ok") is False,
      str(G.compare_refs(WS, ["main"])))
check("compare_refs: not a git repository is refused",
      G.compare_refs(os.path.join(TMP, "none"), ["a", "b"]).get("ok") is False)

# --- 2. compare_ai: the operator's MESSAGE over the comparison --------------
MODEL = "openrouter:z-ai/glm-5.3-flash"
FAKE = {
    "overview": "feat-a adds a file; feat-b edits a shared file — no overlap.",
    "focus_areas": [
        {"name": "Overlap", "findings": [
            {"severity": "warning", "path": "app.py", "line": 1,
             "message": "feat-b edits app.py on its own line", "suggestion": "merge is safe"},
        ]},
    ],
}
_orig = IMP.single_shot
_seen = {}


def _stub(msgs, model=None, **k):
    _seen["msgs"] = msgs
    _seen["model"] = model
    return json.dumps(FAKE), MODEL


IMP.single_shot = _stub
ai = G.compare_ai(WS, refs=["main", "feat-a", "feat-b"],
                  instructions="focus on merge risk\nignore formatting")
check("compare_ai: the comparison answers in `ai` mode with the model that ran",
      ai.get("ok") is True and ai.get("mode") == "ai" and ai.get("model") == MODEL,
      str(ai)[:200])
check("compare_ai: the comparison data travels WITH the analysis (refs/pairs/base)",
      ai.get("base") == "main" and len(ai.get("refs") or []) == 3 and ai.get("pairs"),
      str({k: ai.get(k) for k in ("base", "pairs")})[:120])
check("compare_ai: the reviewer's OVERVIEW is carried",
      "feat-a" in (ai.get("overview") or ""), str(ai.get("overview"))[:120])
check("compare_ai: the findings are tagged `ai` with their focus area",
      [f for f in ai.get("findings") or [] if f.get("source") == "ai"]
      and all(f.get("focus") for f in ai["findings"] if f.get("source") == "ai"),
      str(ai.get("findings")))
check("compare_ai: the operator's MESSAGES reach the reviewer prompt (both lines)",
      "focus on merge risk" in json.dumps(_seen.get("msgs") or [])
      and "ignore formatting" in json.dumps(_seen.get("msgs") or []))
check("compare_ai: the reviewer was given the refs it must compare",
      "feat-a" in json.dumps(_seen.get("msgs") or [])
      and "feat-b" in json.dumps(_seen.get("msgs") or []))

# a model failure is DATA; the comparison still answers
IMP.single_shot = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no api key"))
fail = G.compare_ai(WS, refs=["main", "feat-a"])
check("compare_ai: a model EXCEPTION sets ai_error, keeps ok True and the comparison",
      fail.get("ok") is True and fail.get("ai_error") and fail.get("refs"),
      str(fail.get("ai_error"))[:120])
IMP.single_shot = lambda *a, **k: ("not json at all", "m")
bad = G.compare_ai(WS, refs=["main", "feat-a"])
check("compare_ai: an unparseable answer is DATA (ai_error), never a crash",
      bad.get("ok") is True and "parseable" in (bad.get("ai_error") or ""),
      str(bad.get("ai_error"))[:120])

# --- 3. the shared parse + model seam ---------------------------------------
check("seam: _extract_json is the ONE tolerant parser (fence + prose accepted)",
      GA.extract_json('```json\n{"overview":"x","focus_areas":[]}\n```') == {"overview": "x", "focus_areas": []}
      and GA.extract_json("prose {not json} more") is None
      and GA.extract_json("[1,2,3]") is None)
check("seam: _parse_ai_review still reads as before (the review is unchanged)",
      GA.parse_ai_review('{"overview":"y","focus_areas":[]}') == ("y", []))
check("seam: _ask_reviewer is the ONE reviewer call", callable(GA.ask_reviewer))
IMP.single_shot = _orig

# --- 4. the git.compare TOOL dispatch ---------------------------------------
tool_cmp = T._git({"action": "compare", "workspace": WS, "repo": WS,
                   "refs": ["main", "feat-a", "feat-b"]}, "s")
check("tool: `refs` routes git.compare to compare_refs (multi-ref)",
      tool_cmp.get("ok") is True and tool_cmp.get("pairs") is not None
      and tool_cmp.get("refs"), str(tool_cmp)[:160])
IMP.single_shot = _stub
tool_ai = T._git({"action": "compare", "workspace": WS, "repo": WS,
                  "refs": ["main", "feat-a"], "instructions": "check overlaps"}, "s")
check("tool: `instructions` routes git.compare to the reviewer over the comparison",
      tool_ai.get("ok") is True and tool_ai.get("mode") == "ai"
      and tool_ai.get("overview"), str(tool_ai)[:160])
IMP.single_shot = _orig
tool_pair = T._git({"action": "compare", "workspace": WS, "a": WS, "b": WS,
                    "aref": "main", "bref": "feat-a"}, "s")
check("tool: the plain two-side compare is unchanged (a/b + aref/bref)",
      tool_pair.get("ok") is True and tool_pair.get("a") and tool_pair.get("b")
      and tool_pair.get("files"), str(tool_pair)[:160])

# --- 5. the API handlers + routes + fence -----------------------------------
A._session_ws = lambda sid: (WS, None)
api_refs = A.git_compare({"session": "s", "repo": WS, "refs": "main,feat-a,feat-b"})
check("api: GET /api/git/compare?refs= answers the multi-ref comparison",
      api_refs.get("ok") is True and len(api_refs.get("refs") or []) == 3, str(api_refs)[:160])
IMP.single_shot = _stub
api_ai = A.git_compare_ai({"session": "s", "repo": WS, "refs": ["main", "feat-a"],
                           "instructions": "focus on tests"})
check("api: POST /api/git/compare answers the reviewer over the comparison",
      api_ai.get("ok") is True and api_ai.get("mode") == "ai", str(api_ai)[:160])
IMP.single_shot = _orig
other = os.path.join(TMP, "other")
os.makedirs(other)
sh("init", "-q", cwd=other)
sh("config", "user.email", "ba9f1323a6e8@example.com", cwd=other)
sh("config", "user.name", "ba9f1323a6e8", cwd=other)
write(other, "z.txt", "z\n")
sh("add", "-A", cwd=other)
sh("commit", "-qm", "z", cwd=other)
sh("branch", "z2", cwd=other)
check("api: a repository OUTSIDE the workspace is refused by the fence",
      A.git_compare({"session": "s", "repo": other, "refs": "master,z2"}).get("ok") is False)
check("api: the compare routes are wired (GET + POST to the same handlers)",
      'if path == "/api/git/compare":' in API_SRC
      and "git_compare_ai(body)" in API_SRC and "def git_compare_ai(body)" in API_SRC)
check("api: the tool dispatch is the multi-ref + reviewer seam",
      "repogit.compare_refs(" in TOOLS_SRC and "repogit.compare_ai(" in TOOLS_SRC)

# --- 6. the Source panel: the picker, the body, the instructions, the ✨ ----
check("ui: a 'compare several refs…' door rides in the branch compare menu",
      "function gitRepoMultiCompareMenu(anchor, repo)" in SPA
      and "compare several refs…" in SPA)
check("ui: the picker TICKS refs and compares the SET",
      "function gitCompareRefs(repo, refs)" in SPA
      and "_gitCmpRefHas(b.name) ?" in SPA and "/api/git/compare?session=" in SPA)
check("ui: the multi-ref body renders the refs vs base and every PAIR",
      "function _gitCompareRefsHtml(cmp)" in SPA
      and "gitcmp-refs" in SPA and "gitcmp-pair" in SPA and "data-git-cmp-pdiff" in SPA)
check("ui: the operator's instructions box + the ✨ reviewer ride on the comparison",
      "gitcmp-instr" in SPA and 'data-git-cmp-run="1"' in SPA
      and "function gitCompareAI(repo, refs)" in SPA and 'api("POST", "/api/git/compare"' in SPA)
check("ui: a model miss is surfaced, never a silent empty panel",
      "gitrev-err" in SPA and "cmp.ai_error" in SPA and "GIT_STATE.cmpBusy = false" in SPA)
check("ui: the in-flight reviewer shows a ring in place",
      "GIT_STATE.cmpBusy" in SPA and "gitbusyring" in SPA)
check("css: the multi-ref comparison styles exist",
      ".gitcmp-refs" in SPA and ".gitcmp-pair" in SPA and ".gitcmp-instr" in SPA)

# --- 7. the inline script still parses --------------------------------------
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
    _fd, _sf = tempfile.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _x:
        _x.write(SPA)
    p = subprocess.run(["node", jf, _sf], capture_output=True, text=True, timeout=60)
    check("js: the inline script parses", p.stdout.strip() == "parsed",
          (p.stderr or p.stdout)[:200])
else:
    print("SKIP js: node is not installed")

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
