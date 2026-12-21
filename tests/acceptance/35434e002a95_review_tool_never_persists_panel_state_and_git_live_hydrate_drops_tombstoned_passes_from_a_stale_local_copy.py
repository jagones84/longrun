#!/usr/bin/env python3
"""35434e002a95 — review tool never persists panel state and git live hydrate drops tombstoned passes from a stale local copy

WHY: 2026-12-21 (operator): the 16 Dec AI review pass (5c7038f..a4b9b65,
12 findings) was deleted server-side in the morning, yet the phone panel
showed it again at 22:26 — "sono sempre a dodici finding, sembra sempre la
stessa". Measured that night, two coupled facts:
  * the review TOOL (tools.py git verb `review`; evolution.review_selection)
    computes through the ONE engine (repogit.review_ai) and returns the
    result to its caller — it must NEVER write the Git panel's persisted
    analysis (git_live). That state is the WebUI's own: the only writer is
    the httpapi layer behind POST /api/git/live, driven by the panel.
  * the panel's restore (`_gitLiveHydrate`) picks the NEWER of the
    localStorage copy and the server copy but never applied the server's
    `deletedRuns` tombstones to the picked copy, so a stale local stack
    re-rendered (and on the next save re-pushed) a pass the server had
    already deleted. The server half of the same contract is pinned by
    cef6eac277ec (live_save tombstone filter) and ca13203ae797 (the WebUI
    analysis lifecycle: a panel-launched review persists across a reload).

Pinned here:
  (a) source + behaviour: the tool paths carry no panel-state write, and
      running the git `review` verb (deterministic rule mode) against a
      scratch repo never calls a git_live writer and leaves no state file;
  (b) behaviour (node, the real functions extracted from the shipped
      20-git.js): hydrate with a NEWER stale local copy whose head pass is
      tombstoned server-side drops that pass (review + its run) and keeps
      the live ones; a tombstone on an OLDER run drops only that run; no
      tombstones -> the pick rides through unchanged;
  (c) source: `_gitLiveHydrate` routes the pick through the tombstone
      filter before applying it and writing it back to localStorage.
  (d) behaviour (the store itself): `live_clear` must NOT delete the state
      file — that erases the `deletedRuns` tombstones with the state, and a
      stale surface hydrating against an EMPTY store has nothing to filter
      against and resurrects the cleared passes (the door that actually
      fired on 2026-12-21: the morning clear deleted the file, the phone
      re-pushed its stale blob). Clear leaves a tombstone-only blob:
      review null, runs empty, compare null, every ever-held `when` in
      `deletedRuns`, a fresh `saved_at` — and a stale re-save of the
      cleared passes against it resurrects nothing.

  (e) behaviour (the REAL load path): the analysis block is extracted
      out of loadGit itself and run end to end - the operator's real
      stale blob as the local copy, the real server blob behind the
      api stub. Sections (b)/(c) drilled _gitLiveHydrate directly and
      passed while the call site vetoed it (the restored review made
      the hydrate condition false), so only this section pins the
      sequence the panel actually executes.
Run: python3 tests/acceptance/35434e002a95_review_tool_never_persists_panel_state_and_git_live_hydrate_drops_tombstoned_passes_from_a_stale_local_copy.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
APP = os.path.join(REPO, "webui", "assets", "app")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read_src(rel):
    with open(os.path.join(SRC, rel), encoding="utf-8") as fh:
        return fh.read()


def read_app(n):
    with open(os.path.join(APP, n), encoding="utf-8") as fh:
        return fh.read()


def fn_body(src, sig, maxlen=12000):
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, min(len(src), j + maxlen)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    return src[i:i + maxlen]


def fn_py(src, sig):
    """A top-level Python def, sliced to the next top-level def/class."""
    i = src.find(sig)
    if i < 0:
        return ""
    ends = [j for j in (src.find("\ndef ", i + 1), src.find("\nclass ", i + 1),
                        src.find("\n@", i + 1)) if j > 0]
    return src[i:min(ends)] if ends else src[i:]


# ---------------------------------------------------------------- (a) source
TOOLS = read_src(os.path.join("longrun", "tools", "tools.py"))
STRUCTURED = fn_py(TOOLS, "def _git_structured(verb, args, run_id):")
check("a1 the git tool dispatcher is found", bool(STRUCTURED))
check("a2 the tool review verb computes through the one engine (repogit)",
      "repogit.review_ai" in STRUCTURED and "repogit.review_orient" in STRUCTURED)
for token in ("live_save", "live_clear", "live_delete_run", "live_load",
              "git_live", "/api/git/live"):
    check("a3 tool dispatcher carries no panel-state write (%s)" % token,
          token not in STRUCTURED)

EVO = read_src(os.path.join("longrun", "core", "evolution.py"))
EVO_REVIEW = fn_py(EVO, "def review_selection(shas")
check("a4 evolve review_selection is found", bool(EVO_REVIEW))
check("a5 evolve review_selection computes via repogit and never persists",
      "repogit.review_ai" in EVO_REVIEW
      and "live_save" not in EVO_REVIEW and "git_live" not in EVO_REVIEW)

REPOGIT = read_src(os.path.join("longrun", "core", "repogit.py"))
check("a6 the review engine itself never writes the panel state",
      "live_save" not in REPOGIT and "live_clear" not in REPOGIT)

# The ONLY modules that may name the git_live writers: the store itself and
# the httpapi layer (the WebUI's route). Anything else is a second door.
offenders = []
for root, _dirs, files in os.walk(SRC):
    for f in files:
        if not f.endswith(".py"):
            continue
        p = os.path.join(root, f)
        rel = os.path.relpath(p, SRC)
        if rel in (os.path.join("longrun", "core", "git_analysis.py"),
                   os.path.join("longrun", "core", "api_v02.py")):
            continue
        with open(p, encoding="utf-8") as fh:
            if "live_save" in fh.read():
                offenders.append(rel)
check("a7 live_save is named only by git_analysis and the httpapi layer",
      not offenders, offenders)

# ------------------------------------------------------------ (a) behaviour
TMP = tempfile.mkdtemp(prefix="sf-review-detach-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR",
           "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, SRC)

GIT_CALLS = []
try:
    from longrun.core import git_analysis as GA
    for _fn in ("live_save", "live_clear", "live_delete_run",
                "live_clear_failed_runs"):
        _orig = getattr(GA, _fn)

        def _spy(*a, _fn=_fn, _orig=_orig, **kw):
            GIT_CALLS.append(_fn)
            return _orig(*a, **kw)

        setattr(GA, _fn, _spy)

    SCRATCH = os.path.join(TMP, "repo")
    os.makedirs(SCRATCH)

    def _git(*argv):
        subprocess.run(["git", "-C", SCRATCH] + list(argv), check=True,
                       capture_output=True, text=True,
                       env=dict(os.environ, GIT_AUTHOR_NAME="Pin",
                                GIT_AUTHOR_EMAIL="pin@example.invalid",
                                GIT_COMMITTER_NAME="Pin",
                                GIT_COMMITTER_EMAIL="pin@example.invalid"))

    _git("init", "-q")
    with open(os.path.join(SCRATCH, "a.txt"), "w", encoding="utf-8") as fh:
        fh.write("hello\n")
    _git("add", "a.txt")
    _git("commit", "-q", "-m", "one")
    _sha = subprocess.run(["git", "-C", SCRATCH, "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()

    from longrun.tools import tools as TOOLS_MOD
    res = TOOLS_MOD._git_structured(
        "review", {"repo": SCRATCH, "workspace": SCRATCH, "shas": [_sha]},
        "pin-run")
    check("a8 the tool review verb answers its caller", isinstance(res, dict)
          and "ok" in res, res if not isinstance(res, dict) else res.get("error"))
    check("a9 the tool review verb called no git_live writer",
          GIT_CALLS == [], GIT_CALLS)
    live_dir = os.path.join(TMP, "DATA_DIR", "git_live")
    leftovers = os.listdir(live_dir) if os.path.isdir(live_dir) else []
    check("a10 no panel state file exists for the reviewed repo",
          leftovers == [], leftovers)
except Exception as e:  # an import/run failure is a FAIL, never a silent pass
    check("a8-a10 tool behaviour harness runs", False, "%s: %s" % (type(e).__name__, e))

# ---------------------------------------------------------------- (c) source
GITJS = read_app("20-git.js")
FILTER = fn_body(GITJS, "function _gitLiveFilterDeleted(o, srv)")
WHEN = fn_body(GITJS, "function _gitRunWhen(r)")
KEYFN = fn_body(GITJS, "function _gitLiveKey()")
HYDRATE = fn_body(GITJS, "async function _gitLiveHydrate(repo)")
APPLY = fn_body(GITJS, "function _gitLiveApply(o)")
check("c1 _gitLiveFilterDeleted exists in 20-git.js", bool(FILTER))
check("c2 _gitRunWhen exists in 20-git.js", bool(WHEN))
check("c3 hydrate routes the pick through the tombstone filter",
      "_gitLiveFilterDeleted(pick, srv)" in HYDRATE, HYDRATE[:400])
check("c4 hydrate applies and writes back the FILTERED state",
      "_gitLiveApply(live)" in HYDRATE
      and "JSON.stringify(live)" in HYDRATE, HYDRATE[:600])
check("c5 the filter reads the server tombstones (deletedRuns)",
      "deletedRuns" in FILTER)
check("c6 the filter drops the head pass's full review with its run",
      "out.review = null" in FILTER or "review = null" in FILTER, FILTER[:600])

# ------------------------------------------------------------- (b) behaviour
HARNESS = r"""
const store = {};
global.localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
let sessionId = "s1";
let GIT_STATE = null;
function freshState() {
  return { open: {}, review: null, compare: null, reviewRuns: [], plan: null,
    readPath: "", reviewView: false, viewed: {}, excluded: {},
    revInstr: "", cmpInstr: "", revModel: "" };
}
let SRV = null;
async function api(method, url) { return { ok: true, blob: SRV }; }
function _gitSession() { return sessionId || ""; }
function _gitRepo() { return "r"; }
let _gitLivePrev = "";
__KEYFN__
__WHEN__
__FILTER__
__APPLY__
__HYDRATE__
function blob(runs, review, saved_at, extra) {
  const o = { review: review, compare: null, reviewRuns: runs, plan: null,
    readPath: "", reviewView: !!review, viewed: {}, excluded: {},
    instr: "", cmpInstr: "", revModel: "", saved_at: saved_at };
  return Object.assign(o, extra || {});
}
(async () => {
  const out = {};
  out.whenNum = _gitRunWhen({ when: 1797420847807 });
  out.whenStr = _gitRunWhen({ when: "123" });
  out.whenBad = _gitRunWhen({});
  out.whenFrac = _gitRunWhen({ when: 12.9 });

  // 1. stale local copy is NEWER; its head pass (when 111) is tombstoned.
  store["sf_git_live:s1"] = JSON.stringify(blob(
    [{ when: 111, overview: "dead" }, { when: 222, overview: "live" }],
    { ok: true, repo: "r", findings: [1, 2, 3] }, 200,
    { plan: { x: 1 }, readPath: "a.py", viewed: { "a.py": 1 } }));
  SRV = blob([{ when: 222, overview: "live" }], null, 100,
             { deletedRuns: [111] });
  GIT_STATE = freshState();
  await _gitLiveHydrate("r");
  const s1 = JSON.parse(store["sf_git_live:s1"] || "null") || {};
  out.s1runs = (s1.reviewRuns || []).map(r => r.when);
  out.s1review = s1.review;
  out.s1plan = s1.plan;
  out.s1stateReview = GIT_STATE.review;
  out.s1stateRuns = (GIT_STATE.reviewRuns || []).map(r => r.when);

  // 2. tombstone on an OLDER run only: head pass survives whole.
  store["sf_git_live:s1"] = JSON.stringify(blob(
    [{ when: 222, overview: "live" }, { when: 111, overview: "dead" }],
    { ok: true, repo: "r", findings: [1] }, 200));
  SRV = blob([{ when: 222, overview: "live" }], null, 100,
             { deletedRuns: [111] });
  GIT_STATE = freshState();
  await _gitLiveHydrate("r");
  const s2 = JSON.parse(store["sf_git_live:s1"] || "null") || {};
  out.s2runs = (s2.reviewRuns || []).map(r => r.when);
  out.s2reviewKept = !!(s2.review && s2.review.ok);

  // 3. no tombstones anywhere: the pick rides through unchanged.
  store["sf_git_live:s1"] = JSON.stringify(blob(
    [{ when: 111, overview: "x" }], { ok: true, repo: "r" }, 200));
  SRV = blob([{ when: 111, overview: "x" }], { ok: true, repo: "r" }, 100);
  GIT_STATE = freshState();
  await _gitLiveHydrate("r");
  const s3 = JSON.parse(store["sf_git_live:s1"] || "null") || {};
  out.s3runs = (s3.reviewRuns || []).map(r => r.when);
  out.s3reviewKept = !!(s3.review && s3.review.ok);

  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ harnessError: String(e) })); });
"""
js = (HARNESS.replace("__KEYFN__", KEYFN).replace("__WHEN__", WHEN)
      .replace("__FILTER__", FILTER)
      .replace("__APPLY__", APPLY).replace("__HYDRATE__", HYDRATE))
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
    fh.write(js)
    jspath = fh.name
try:
    proc = subprocess.run(["node", jspath], capture_output=True, text=True, timeout=30)
    out = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
except Exception as e:  # node missing/failing is a FAIL, never a silent pass
    out = {}
    check("b0 node harness runs", False, str(e))
check("b0 node harness produced output", bool(out) and "harnessError" not in out, out)
check("b1 _gitRunWhen mirrors the server key (int, -2 when unusable)",
      out.get("whenNum") == 1797420847807 and out.get("whenStr") == 123
      and out.get("whenBad") == -2 and out.get("whenFrac") == 12, out)
check("b2 tombstoned head pass: its run is dropped, live runs stay",
      out.get("s1runs") == [222], out)
check("b3 tombstoned head pass: the full review is dropped with it",
      out.get("s1review") is None and out.get("s1stateReview") is None, out)
check("b4 tombstoned head pass: its reader state (plan) is dropped too",
      out.get("s1plan") is None, out)
check("b5 applied state matches the filtered write-back",
      out.get("s1stateRuns") == [222], out)
check("b6 tombstone on an older run drops only that run, review kept",
      out.get("s2runs") == [222] and out.get("s2reviewKept") is True, out)
check("b7 no tombstones: pick rides through unchanged",
      out.get("s3runs") == [111] and out.get("s3reviewKept") is True, out)

# ------------------------------------------------- (d) live_clear tombstones
try:
    from longrun.core import git_analysis as GA2
    DREPO = os.path.join(TMP, "drepo")
    os.makedirs(DREPO, exist_ok=True)
    DA = {"when": 111, "overview": "dead-a"}
    DB = {"when": 222, "overview": "dead-b"}

    def dblob(runs, review, saved_at):
        return {"review": review, "compare": None, "reviewRuns": runs,
                "plan": None, "readPath": "", "reviewView": bool(review),
                "viewed": {}, "excluded": {}, "instr": "", "cmpInstr": "",
                "revModel": "", "saved_at": saved_at}

    FULL = {"ok": True, "repo": DREPO, "findings": [1, 2, 3]}
    GA2.live_save(DREPO, dblob([dict(DA), dict(DB)], FULL, 100))
    GA2.live_delete_run(DREPO, 222)  # one pass deleted first: a tombstone pre-exists
    r = GA2.live_clear(DREPO)
    check("d1 live_clear answers ok and reports the removal",
          r.get("ok") is True and r.get("removed") is True, r)
    dpath = GA2._live_file(DREPO)
    check("d2 the state file SURVIVES the clear (tombstone-only blob)",
          os.path.exists(dpath), dpath)
    after = GA2.live_load(DREPO).get("blob") or {}
    check("d3 cleared blob reads fully cleared (review null, runs empty, compare null)",
          after.get("review") is None and after.get("reviewRuns") == []
          and after.get("compare") is None, after)
    check("d4 tombstones cover EVERY run the blob ever held (deleted + cleared)",
          set(after.get("deletedRuns") or []) >= {111, 222},
          after.get("deletedRuns"))
    check("d5 the tombstone blob carries a FRESH saved_at",
          (after.get("saved_at") or 0) > 100, after.get("saved_at"))

    # Resurrection drill: the stale surface re-saves its full pre-clear blob.
    GA2.live_save(DREPO, dblob([dict(DA), dict(DB)], FULL, 5000))
    stored = GA2.live_load(DREPO).get("blob") or {}
    check("d6 stale re-save after clear resurrects NO run",
          stored.get("reviewRuns") == [], stored.get("reviewRuns"))
    check("d6b the tombstoned head pass loses its full review result too",
          stored.get("review") is None, stored.get("review"))
    check("d7 tombstones survive the stale re-save",
          set(stored.get("deletedRuns") or []) >= {111, 222},
          stored.get("deletedRuns"))

    # The clear-signature detection in live_save still works against a
    # tombstone-only stored blob: a NEW pass lands, a clear save tombstones it.
    DC = {"when": 333, "overview": "new"}
    GA2.live_save(DREPO, dblob([dict(DC)], FULL, 6000))
    w = [x.get("when") for x in
         (GA2.live_load(DREPO).get("blob") or {}).get("reviewRuns") or []]
    check("d8 a fresh pass still lands on a tombstone-only store", w == [333], w)
    GA2.live_save(DREPO, dblob([], None, 7000))
    stored = GA2.live_load(DREPO).get("blob") or {}
    check("d9 explicit clear save tombstones the fresh pass too",
          stored.get("reviewRuns") == []
          and 333 in (stored.get("deletedRuns") or []), stored)

    # A tombstone on an OLDER run only: the live head pass keeps its review
    # (the server mirror of client case b6).
    GA2.live_save(DREPO, dblob([{"when": 444, "overview": "live-head"},
                                dict(DA)], FULL, 8000))
    stored = GA2.live_load(DREPO).get("blob") or {}
    check("d11 live head pass keeps its review, tombstoned older run dropped",
          [x.get("when") for x in stored.get("reviewRuns") or []] == [444]
          and stored.get("review") is not None, stored.get("reviewRuns"))

    # Clear with nothing stored: honest no-op, no file conjured.
    EREPO = os.path.join(TMP, "erepo")
    os.makedirs(EREPO, exist_ok=True)
    r = GA2.live_clear(EREPO)
    check("d10 clear on an untouched repo is a no-op (no file, removed False)",
          r.get("ok") is True and r.get("removed") is False
          and not os.path.exists(GA2._live_file(EREPO)), r)
except Exception as e:  # a harness failure is a FAIL, never a silent pass
    check("d0 live_clear tombstone harness runs", False,
          "%s: %s" % (type(e).__name__, e))

# ------------------------------------------- (e) the REAL load path (loadGit)
# 2026-12-21, late: sections (b)/(c) drilled _gitLiveHydrate DIRECTLY and
# passed while the operator's panel STILL showed the deleted pass - the
# drills never exercised the call site. In loadGit the analysis block ran
# `_gitLiveRestore()` and then `if (!GIT_STATE.review && !GIT_STATE.compare)
# await _gitLiveHydrate(...)`: a restored (stale) review made the condition
# false, hydrate NEVER ran, the server blob was never fetched and the
# tombstone filter never applied - on EVERY panel open. This section
# extracts the ACTUAL analysis block out of loadGit and runs it end to end,
# so the pin goes red if the conditional veto ever returns.
LOADGIT = fn_body(GITJS, "async function loadGit()")


def _analysis_block(fn):
    i = fn.find("if (!GIT_STATE.review && !GIT_STATE.compare) {")
    if i < 0:
        return ""
    j = fn.find("{", i)
    depth = 0
    for k in range(j, len(fn)):
        if fn[k] == "{":
            depth += 1
        elif fn[k] == "}":
            depth -= 1
            if depth == 0:
                return fn[i:k + 1]
    return ""


BLOCK = _analysis_block(LOADGIT)
RESTORE = fn_body(GITJS, "function _gitLiveRestore()")
check("e1 the loadGit analysis block is extracted from the shipped file",
      bool(BLOCK) and "_gitLiveRestore();" in BLOCK and "_gitLiveHydrate" in BLOCK,
      BLOCK[:300])
check("e2 the restored state cannot veto the hydrate (no conditional guard)",
      "if (!GIT_STATE.review && !GIT_STATE.compare) await _gitLiveHydrate" not in BLOCK
      and "await _gitLiveHydrate(GIT_STATE.repo);" in BLOCK, BLOCK)

# Fixtures: the operator's REAL stale blob (backup of 2026-12-21, trimmed to
# the fields the load path reads: head run when 1797420847807, review ok with
# its 12 findings, saved_at NEWER than the server's - the pick-local branch
# his phone was on) and the REAL current server blob (review null, runs
# empty, that same when tombstoned in deletedRuns).
STALE_FIX = {
    "review": {"ok": True, "mode": "ai", "model": "openrouter:meta/muse-ember",
               "overview": "The change consolidates routing to one gitignored live file",
               "repo": "/home/jagones/Repositories/MyRepos/longrun",
               "scope": {"range": "5c7038f..a4b9b65"},
               "findings": [{"n": i} for i in range(1, 13)]},
    "compare": None,
    "reviewRuns": [{"when": 1797420847807,
                    "overview": "The change consolidates routing to one gitignored live file",
                    "model": "openrouter:meta/muse-ember"}],
    "plan": None, "readPath": ".gitignore", "reviewView": True,
    "viewed": {}, "excluded": {}, "instr": "is harmonized in codebase?",
    "cmpInstr": "", "revModel": "openrouter:meta/muse-ember",
    "saved_at": 1797891915845,
}
SERVER_FIX = {
    "review": None, "compare": None, "reviewRuns": [], "plan": None,
    "readPath": "", "reviewView": False, "viewed": {}, "excluded": {},
    "instr": "", "cmpInstr": "", "revModel": "",
    "deletedRuns": [1797420847807], "saved_at": 1797891815845,
}

E_HARNESS = r"""
const store = {};
global.localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
let sessionId = "s1";
let GIT_STATE = null;
function freshState() {
  return { repo: "r", open: {}, review: null, compare: null, reviewRuns: [],
    plan: null, readPath: "", reviewView: false, viewed: {}, excluded: {},
    revInstr: "", cmpInstr: "", revModel: "" };
}
let SRV = null;
async function api(method, url) { return { ok: true, blob: SRV }; }
function _gitSession() { return sessionId || ""; }
function _gitRepo() { return "r"; }
let _gitLivePrev = "";
__KEYFN__
__WHEN__
__FILTER__
__APPLY__
__RESTORE__
__HYDRATE__
const STALE = __STALE__;
const SERVER = __SERVER__;
(async () => {
  const out = {};
  const key = "sf_git_live:s1";
  // 1. the operator's stale blob as the local copy, the real server blob
  //    behind the api stub: the REAL loadGit analysis block must end with
  //    the tombstoned pass GONE from the applied state.
  store[key] = JSON.stringify(STALE);
  SRV = SERVER;
  GIT_STATE = freshState();
__BLOCK__
  out.e3review = GIT_STATE.review;
  out.e3runs = (GIT_STATE.reviewRuns || []).map(r => r.when);
  const stored1 = JSON.parse(store[key] || "null") || {};
  out.e3storedReview = stored1.review;
  out.e3storedRuns = (stored1.reviewRuns || []).map(r => r.when);
  // 2. passthrough: a NON-tombstoned, newer local review survives the
  //    very same path (hydrate must not eat live state).
  const live = JSON.parse(JSON.stringify(STALE));
  live.reviewRuns[0].when = 1797420847807 + 555;
  live.saved_at = SERVER.saved_at + 200000;
  store[key] = JSON.stringify(live);
  SRV = SERVER;
  GIT_STATE = freshState();
__BLOCK__
  out.e4reviewOk = !!(GIT_STATE.review && GIT_STATE.review.ok);
  out.e4runs = (GIT_STATE.reviewRuns || []).map(r => r.when);
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ harnessError: String(e) })); });
"""
ejs = (E_HARNESS.replace("__KEYFN__", KEYFN).replace("__WHEN__", WHEN)
       .replace("__FILTER__", FILTER).replace("__APPLY__", APPLY)
       .replace("__RESTORE__", RESTORE).replace("__HYDRATE__", HYDRATE)
       .replace("__BLOCK__", BLOCK)
       .replace("__STALE__", json.dumps(STALE_FIX))
       .replace("__SERVER__", json.dumps(SERVER_FIX)))
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
    fh.write(ejs)
    ejspath = fh.name
try:
    eproc = subprocess.run(["node", ejspath], capture_output=True, text=True, timeout=30)
    eout = json.loads(eproc.stdout.strip().splitlines()[-1]) if eproc.stdout.strip() else {}
except Exception as e:  # node missing/failing is a FAIL, never a silent pass
    eout = {}
    check("e0 load-path node harness runs", False, str(e))
check("e0 load-path node harness produced output",
      bool(eout) and "harnessError" not in eout, eout)
check("e3 load path: tombstoned pass gone from the APPLIED state",
      eout.get("e3review") is None and eout.get("e3runs") == [], eout)
check("e4 load path: the filtered state is written back to localStorage",
      eout.get("e3storedReview") is None and eout.get("e3storedRuns") == [], eout)
check("e5 load path: a live (non-tombstoned) local review survives",
      eout.get("e4reviewOk") is True and eout.get("e4runs") == [1797420847807 + 555],
      eout)


print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
