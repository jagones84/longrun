#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control: the LLM-GUIDED review (GitLens' "Review Diff").) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""31a158b16a41 — Source Control: the LLM-GUIDED review (GitLens' "Review Diff").

Operator (2026-12-04): *"Tutta la parte dei review e findings LLM guided di GitLens
dove sta scusa non la vedo … Puoi fixare senza chiedere nulla e procedendo fino al goal?
… sempre LLM economici di default"*.

`11d0df93d949` pinned the DETERMINISTIC review (the rule engine, free and instant). This pins
the second reader: `repogit.review_ai(repo, shas)` runs the rule engine first, then ONE
call on the cheap `reviewer` role (never the model that produced the change — E-1/`74cf68917061`)
that adds an OVERVIEW and findings grouped into FOCUS AREAS. Pinned here:

  * the merged result: rule findings (`source="rule"`) PLUS the model's (`source="ai"`,
    each carrying its `focus` area), all sorted critical → warning → suggestion;
  * the model answer is parsed TOLERANTLY (a code fence, prose around the JSON) and a
    malformed answer / invalid severity / empty message is dropped, never a crash;
  * a capped number of findings (a model that over-reports is bounded);
  * a MODEL FAILURE is DATA: `ai_error` is set, `ok` stays True and the rule findings
    still answer — the panel never comes back empty on a model hiccup;
  * an UNPARSEABLE answer (an empty reasoning-only reply, or one cut off mid-JSON) is
    retried ONCE with a stricter nudge, and a SECOND miss stops with `ai_error` (no
    runaway retry);
  * the reviewer call is given the router's FULL output ceiling (16000 tokens): the
    `reviewer` tier is a reasoning model, and a smaller cap let it spend the whole
    budget on reasoning and emit no JSON at all (measured 3/4 calls on a large
    selection, 2026-12-04) — so the AI half silently vanished;
  * the JSON rule is `{"overview", "focus_areas":[{"name","findings":[...]}]}`;
  * `POST /api/git/review` is routed to `git_review_ai` and passes the SAME workspace
    fence; a `sha` is filtered to hex before git runs;
  * the panel has an "AI Review" trigger beside the rule "Review", shows a model chip,
    the overview, the focus-area groups, a per-finding source badge and an instructions
    box, with an in-flight ring while the model reads.

Deterministic, no server, no network (the model seam is stubbed).
Run: python3 tests/acceptance/31a158b16a41_git_ai_review.py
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

TMP = tempfile.mkdtemp(prefix="sf-v1525-")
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
sh("config", "user.email", "31a158b16a41@example.com", cwd=WS)
sh("config", "user.name", "31a158b16a41", cwd=WS)
sh("config", "commit.gpgsign", "false", cwd=WS)
write(WS, "app.py", "X = 1\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "base", cwd=WS)
write(WS, "app.py", 'X = 1\nAPI_KEY = "sk-live-abcdefghijklmnop"\n# TODO rotate\nbreakpoint()\n')
sh("commit", "-aqm", "add config", cwd=WS)
c1 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()
write(WS, "web.js", "console.log('debug')\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "add script", cwd=WS)
c2 = sh("rev-parse", "HEAD", cwd=WS).stdout.strip()

MODEL = "openrouter:z-ai/glm-5.3-flash"
FAKE = {
    "overview": "The change adds a config loader. Risk: the API key is committed.",
    "focus_areas": [
        {"name": "Security", "findings": [
            {"severity": "critical", "path": "app.py", "line": 2,
             "message": "the key is committed in source", "suggestion": "read it from env",
             "snippet": 'API_KEY = "sk-live-..."'},
        ]},
        {"name": "Robustness", "findings": [
            {"severity": "warning", "path": "app.py", "line": 4,
             "message": "a breakpoint ships to production", "suggestion": "remove it",
             "snippet": "breakpoint()"},
            {"severity": "bogus", "path": "x", "line": 1,
             "message": "bad severity — must be dropped"},
            {"severity": "warning", "path": "", "line": 0, "message": ""},
        ]},
    ],
}
_orig = IMP.single_shot
IMP.single_shot = lambda *a, **k: (json.dumps(FAKE), MODEL)

# --- 1. the merged review ---------------------------------------------------
ai = G.review_ai(WS, [c1, c2])
check("review_ai: the selection answers ok, in `ai` mode",
      ai.get("ok") is True and ai.get("mode") == "ai", str(ai)[:200])
check("review_ai: the model that ran is reported",
      ai.get("model") == MODEL, str(ai.get("model")))
check("review_ai: the model's OVERVIEW is carried",
      "config loader" in (ai.get("overview") or ""), str(ai.get("overview"))[:120])
check("review_ai: the focus areas are carried, in the model's order",
      [a["name"] for a in (ai.get("focus_areas") or [])] == ["Security", "Robustness"],
      str([a["name"] for a in (ai.get("focus_areas") or [])]))
finds = ai.get("findings") or []
ai_f = [f for f in finds if f.get("source") == "ai"]
rule_f = [f for f in finds if f.get("source") == "rule"]
check("review_ai: the rule findings are kept, tagged `rule`",
      rule_f and all(f.get("rule") for f in rule_f), str(len(rule_f)))
check("review_ai: the model's findings are tagged `ai` with their FOCUS area",
      ai_f and all(f.get("focus") in ("Security", "Robustness") for f in ai_f),
      str([(f.get("focus"), f.get("severity")) for f in ai_f]))
check("review_ai: an AI finding carries its suggested fix",
      any(f.get("suggestion") == "read it from env" for f in ai_f))
check("review_ai: a bad severity and an empty message are DROPPED",
      all(f.get("severity") in ("critical", "warning", "suggestion") for f in finds)
      and not any(f.get("severity") == "bogus" for f in finds)
      and all(f.get("message") for f in finds))
check("review_ai: the merged findings are sorted critical → warning → suggestion",
      [f["severity"] for f in finds]
      == sorted([f["severity"] for f in finds],
                key={"critical": 0, "warning": 1, "suggestion": 2}.get))
sm = ai.get("summary") or {}
check("review_ai: the summary counts the MERGED findings",
      sm.get("critical", 0) >= 1 and sm.get("warning", 0) >= 1,
      str(sm))

# --- 2. the tolerant parser -------------------------------------------------
check("parse: a JSON code fence is unwrapped",
      GA.parse_ai_review('```json\n{"overview":"x","focus_areas":[]}\n```') == ("x", []))
check("parse: prose around the JSON is ignored",
      GA.parse_ai_review('here you go: {"overview":"y","focus_areas":[]} — done')
      == ("y", []))
check("parse: a malformed answer is DATA (None), never an exception",
      GA.parse_ai_review("not json at all") == (None, None)
      and GA.parse_ai_review("") == (None, None)
      and GA.parse_ai_review("[1,2,3]") == (None, None))
check("parse: the finding count is CAPPED (a model that over-reports is bounded)",
      GA.AI_REVIEW_MAX_FINDINGS > 0)
big = {"overview": "o", "focus_areas": [{"name": "A", "findings": [
    {"severity": "warning", "path": "p", "line": 1, "message": "m%d" % i}
    for i in range(GA.AI_REVIEW_MAX_FINDINGS + 25)]}]}
_ov, areas = GA.parse_ai_review(json.dumps(big))
check("parse: no more than the cap survives",
      sum(len(a["findings"]) for a in areas) == GA.AI_REVIEW_MAX_FINDINGS,
      str(sum(len(a["findings"]) for a in areas)))

# --- 3. a model failure is DATA, the rules still answer ---------------------
def _boom(*a, **k):
    raise RuntimeError("no api key")
IMP.single_shot = _boom
fail = G.review_ai(WS, [c1, c2])
check("review_ai: a model EXCEPTION sets ai_error and keeps ok True",
      fail.get("ok") is True and fail.get("ai_error"), str(fail.get("ai_error"))[:120])
check("review_ai: on a model failure the rule findings still answer",
      [f for f in (fail.get("findings") or []) if f.get("source") == "rule"]
      and not [f for f in (fail.get("findings") or []) if f.get("source") == "ai"])
IMP.single_shot = lambda *a, **k: ("not json", MODEL)
bad = G.review_ai(WS, [c1, c2])
check("review_ai: an unparseable answer sets ai_error",
      bad.get("ok") is True and bad.get("ai_error")
      and "parseable" in (bad.get("ai_error") or ""), str(bad.get("ai_error"))[:120])

# --- 3b. an unparseable answer is retried ONCE with a nudge -----------------
_calls = {"n": 0}


def _flaky(*a, **k):
    _calls["n"] += 1
    if _calls["n"] == 1:
        return ("{not valid json", MODEL)          # first answer stopped mid-JSON
    return (json.dumps(FAKE), MODEL)               # the nudge recovers it


IMP.single_shot = _flaky
retry = G.review_ai(WS, [c1, c2])
check("review_ai: an unparseable first answer is RETRIED once and recovered",
      _calls["n"] == 2 and retry.get("ai_error") == ""
      and any(f.get("source") == "ai" for f in (retry.get("findings") or [])),
      "calls=%d ai_error=%r" % (_calls["n"], retry.get("ai_error")))

_calls2 = {"n": 0}


def _always_bad(*a, **k):
    _calls2["n"] += 1
    return ("prose, still no json", MODEL)


IMP.single_shot = _always_bad
dbl = G.review_ai(WS, [c1, c2])
check("review_ai: a SECOND unparseable answer STOPS with ai_error (no runaway retry)",
      _calls2["n"] == 2 and dbl.get("ai_error")
      and "parseable" in (dbl.get("ai_error") or ""), "calls=%d" % _calls2["n"])

# --- 3c. the reviewer call gets full output HEADROOM ------------------------
# A reasoning reviewer (glm-5.3-flash) spends its OUTPUT budget on reasoning; a
# 6000 cap starved the JSON (measured 3/4 calls reasoning-only on a large
# selection, 2026-12-04, so the AI half silently vanished). The call must be
# given the router's full ceiling (16000) or the operator sees no AI findings.
_seen = {}


def _capture(*a, **k):
    _seen.update(k)
    return (json.dumps(FAKE), MODEL)


IMP.single_shot = _capture
G.review_ai(WS, [c1, c2])
check("review_ai: the reviewer call gets full output HEADROOM (>=16000 tokens)",
      int(_seen.get("max_tokens") or 0) >= 16000, "max_tokens=%s" % _seen.get("max_tokens"))

# --- 4. the API handler and the fence ---------------------------------------
IMP.single_shot = lambda *a, **k: (json.dumps(FAKE), MODEL)
A._session_ws = lambda sid: (WS, None)
api_ok = A.git_review_ai({"session": "s", "repo": WS, "shas": ",".join([c1, c2])})
check("api: git_review_ai answers the AI review of the selection",
      api_ok.get("ok") is True and api_ok.get("mode") == "ai", str(api_ok)[:200])
other = os.path.join(TMP, "other")
os.makedirs(other)
sh("init", "-q", cwd=other)
sh("config", "user.email", "31a158b16a41@example.com", cwd=other)
sh("config", "user.name", "31a158b16a41", cwd=other)
write(other, "z.txt", "z\n")
sh("add", "-A", cwd=other)
sh("commit", "-qm", "z", cwd=other)
zc = sh("rev-parse", "HEAD", cwd=other).stdout.strip()
check("api: a repository OUTSIDE the workspace is refused by the fence",
      A.git_review_ai({"session": "s", "repo": other, "shas": zc}).get("ok") is False)
check("api: a non-hex sha never reaches git",
      A.git_review_ai({"session": "s", "repo": WS, "shas": "--upload-pack=x"}).get("ok") is False)
check("api: /api/git/review POST is routed to git_review_ai",
      'if path == "/api/git/review":' in API_SRC and 'git_review_ai(body)' in API_SRC
      and "def git_review_ai(body)" in API_SRC)
IMP.single_shot = _orig

# --- 5. the panel: the AI trigger, the overview, the focus areas ------------
check("ui: an 'AI Review' trigger rides beside the rule 'Review'",
      'data-git-review-ai="1"' in UI and "function gitReviewAI(repo)" in UI
      and "AI Review</button>" in UI)
check("ui: the AI review POSTs to /api/git/review with the selection + instructions",
      'api("POST", "/api/git/review"' in UI and "messages: msgs" in UI
      and "shas: shas" in UI)
check("ui: the result shows the model chip, the overview and the instructions box",
      # 2026-12-08 (operator): the rich review section shows the AI run(s) OPEN with the
      # model + overview, and the instructions box that re-runs on the same selection.
      "gitrev-model" in UI and "run.overview" in UI and "gitrv-airun-o" in UI
      and "gitrev-instr" in UI and 'data-git-review-ai="1"' in UI)
check("ui: the findings are GROUPED by focus area (GitLens' focus areas)",
      "function _gitReviewGroups(rv, vis)" in UI and "gitfoc" in UI
      and "rv.focus_areas" in UI)
check("ui: every finding shows a rule/AI source badge + an anatomy shared by both",
      "function _gitFindingHtml(f)" in UI and "gitfind-src" in UI
      and 'data-git-rf-address="' in UI and 'data-git-rf-dismiss="' in UI)
check("ui: the AI suggestion is shown when present",
      "gitfind-sug" in UI and "f.suggestion" in UI)
check("ui: the reviewer in flight shows a ring in place, not a changed label",
      "GIT_STATE.revBusy" in UI and "gitbusyring" in UI and "sfspin" in UI)
check("ui: a model miss is reported, never a silent empty panel",
      "ai_error" in UI and "revBusy = false" in UI)
check("ui: the review section still renders under the same header",
      # 2026-12-08: the section body is the RICH reader now (one renderer, folded in).
      '_gitSecHtml("review"' in UI and "function _gitReviewViewHtml(rv)" in UI)

# --- 6. the inline script still parses --------------------------------------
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
