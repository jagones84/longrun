#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (Source Control: the WORKING CHANGES are reviewable like a commit.) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""20e1bad5502d — Source Control: the WORKING CHANGES are reviewable like a commit.

Operator (2026-12-07): *"anche gli WIP changes devono essere reviewabili e avere tutte
le funzioni che hanno i commit veri … quelle funzioni sono chiamabili da TOOLS … con
inputs i commit che si vuole verificare"*.

GitLens makes the uncommitted working changes reviewable with the SAME checklist,
findings, Orient and Review Diff the commits get. Pinned here:

  * `repogit.review_working(repo)` returns the SAME shape as `review()` with ONE
    synthetic commit ("WIP" / "Uncommitted working changes") so the whole panel —
    viewed marks, filter, review bar, Orient — works unchanged;
  * it reads the UNCOMMITTED files (staged + unstaged + untracked + conflicted) and
    the ADDED lines of the working tree, then runs the SAME deterministic rule engine;
  * an untracked file is reviewed (its lines counted as additions), never invisible;
  * `review_ai(..., working=True)` / `review_orient(..., working=True)` build on the
    working review (base = review_working, added = the working tree's additions);
  * `GET /api/git/review?scope=working` and `POST {scope:"working"}` route to it;
  * the `git.review` TOOL exposes `scope` ("commits"|"working") and dispatches to
    `review_working` — the agent reviews uncommitted changes with the same call;
  * the panel has a Review-changes trigger on the Changes head, wired to a
    `gitReviewWorking` that opens the SAME review view.

Deterministic, no server, no network (the model seam is never reached here).
Run: python3 tests/acceptance/20e1bad5502d_review_working_changes.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-v1705-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402

UI = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
          encoding="utf-8").read()
API = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
           encoding="utf-8").read()
TOOLS = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"),
             encoding="utf-8").read()
REG = open(os.path.join(REPO, "src", "longrun", "tools", "registry.py"),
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
sh("config", "user.email", "20e1bad5502d@example.com", cwd=WS)
sh("config", "user.name", "20e1bad5502d", cwd=WS)
sh("config", "commit.gpgsign", "false", cwd=WS)
write(WS, "app.py", "X = 1\n")
sh("add", "-A", cwd=WS)
sh("commit", "-qm", "base", cwd=WS)

# --- uncommitted changes: a modified tracked file + an untracked new file -----
write(WS, "app.py", 'X = 1\nAPI_KEY = "sk-live-abcdefghijklmnop"\n# TODO rotate\n')
write(WS, "new.js", "console.log('debug')\n")

# --- 1. review_working: same shape as review(), one synthetic WIP commit -------
r = G.review_working(WS)
check("working: review_working answers ok and flags working=True",
      r.get("ok") is True and r.get("working") is True, str(r)[:200])
check("working: the scope names the working tree",
      (r.get("scope") or {}).get("range") == "working tree"
      and (r.get("scope") or {}).get("tip") == "WORKING", str(r.get("scope")))
check("working: ONE synthetic commit carries the uncommitted files",
      len(r.get("commits") or []) == 1
      and r["commits"][0]["short"] == "WIP"
      and r["commits"][0]["subject"] == "Uncommitted working changes",
      str(r.get("commits"))[:200])
paths = {f["path"] for f in r.get("files") or []}
check("working: the modified tracked file is reviewed", "app.py" in paths, str(paths))
check("working: the UNTRACKED file is reviewed too (never invisible)",
      "new.js" in paths, str(paths))
rules = {f["rule"] for f in r.get("findings") or []}
check("working: a hard-coded credential in an UNCOMMITTED line is CRITICAL",
      "secret-assign" in rules
      and any(f["rule"] == "secret-assign" and f["severity"] == "critical"
              for f in r["findings"]))
check("working: a console.log in an UNTRACKED file is a WARNING",
      any(f["rule"] == "debug-print" for f in r["findings"]), str(sorted(rules)))
check("working: the checks list is present (every rule that ran)",
      isinstance(r.get("checks"), list) and len(r["checks"]) > 0)
check("working: the summary counts the files",
      (r.get("summary") or {}).get("files", 0) >= 2, str(r.get("summary")))

# --- 2. an EMPTY working tree is a clean, valid answer ------------------------
WS2 = os.path.join(TMP, "ws2")
os.makedirs(WS2)
sh("init", "-q", "-b", "main", cwd=WS2)
sh("config", "user.email", "20e1bad5502d@example.com", cwd=WS2)
sh("config", "user.name", "20e1bad5502d", cwd=WS2)
sh("config", "commit.gpgsign", "false", cwd=WS2)
write(WS2, "a.py", "y = 2\n")
sh("add", "-A", cwd=WS2)
sh("commit", "-qm", "base", cwd=WS2)
empty = G.review_working(WS2)
check("working: a clean tree answers ok with no files and no findings",
      empty.get("ok") is True and (empty.get("files") or []) == []
      and (empty.get("findings") or []) == [], str(empty)[:200])

# --- 3. review_ai / review_orient accept working= (base = working review) -----
import inspect  # noqa: E402
check("working: review_ai and review_orient take a `working` switch",
      "working=False" in str(inspect.signature(G.review_ai))
      and "working=False" in str(inspect.signature(G.review_orient)))
check("working: review_ai builds on review_working when working=True",
      "review_working(repo) if working else review(repo, shas)" in
      open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
           encoding="utf-8").read())

# --- 4. the API routes scope=working -----------------------------------------
check("api: GET /api/git/review honours scope=working",
      'q.get("scope") or "").strip().lower() == "working"' in API
      and "return repogit.review_working(target[\"root\"])" in API)
check("api: POST /api/git/review honours scope=working",
      'b.get("scope") or "").strip().lower() == "working"' in API
      and "working=working" in API)

# --- 5. the TOOL exposes + dispatches scope --------------------------------
check("tool: the git schema advertises a `scope` enum (commits|working)",
      '"scope": {"type": "string", "enum": ["commits", "working"]' in REG)
check("tool: the review handler dispatches to review_working for scope=working",
      'str(args.get("scope") or "").strip().lower() == "working"' in TOOLS
      and "return repogit.review_working(root)" in TOOLS)
check("tool: a review with neither shas nor scope:working is refused with a reason",
      'review needs `shas` (commits) or `scope:' in TOOLS)

# --- 6. the panel: a Review-changes trigger on the Changes head --------------
check("ui: the Changes head carries a Review-changes trigger, wired",
      'data-git-review-wip="1"' in UI
      and 'wire("[data-git-review-wip]", repo => gitReviewWorking(repo))' in UI)
check("ui: gitReviewWorking opens the SAME review view for the working changes",
      "async function gitReviewWorking(repo)" in UI
      and "&scope=working" in UI and "GIT_STATE.reviewView = true;" in UI)
check("ui: Review Diff over a working review POSTs scope:working (no shas)",
      'if (working) body.scope = "working"; else body.shas = shas;' in UI
      and "const working = !!(GIT_STATE.review && GIT_STATE.review.working);" in UI)

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
