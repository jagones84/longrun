#!/usr/bin/env python3
"""5f8a7b0e99f8 — the Source panel's GitLens-level reads are agent tools (`git.<verb>`).

2026-12-06 (operator: *"all that can be done with GitLens identical — no codebase
duplication — shall be in the dedicated tool runnable by the agent"*): the WebUI
Source panel reads (`core/repogit.py`) were API-only — the agent could not select
commits and run the review/orient the panel offers. The `git` namespace now carries
the structured verbs (`status`, `log`, `diff`, `compare`, `branches`, `tags`,
`worktrees`, `review`) over the SAME backend, fenced to the namespace roots or the
session workspace like the panel's `_git_target`. `git.run` keeps the raw CLI with
its pattern policy; writes (stage/commit/push) are NOT duplicated.

Pinned:
  A) the canonical schemas advertise the verbs with their field contracts, a bare
     `git` + action canonicalises, and `git.review` requires `shas`;
  B) policy: the structured reads are `auto` (shipped rows), the raw `git.run`
     pattern policy is unchanged (read-only auto, push asks);
  C) dispatch: the verbs answer over the real checkout (status/log/diff/compare/
     branches/tags/worktrees/review) and the fence refuses a repo outside the
     roots/workspace.

Deterministic: temp data dir, the checkout's own git history, no server/network.
Run: python3 tests/acceptance/5f8a7b0e99f8_git_structured_tool.py
"""

import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1677-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402
from longrun.tools import tools as TOOLS  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A) the canonical schemas advertise the structured verbs ----------------
_VERBS = {
    "git.status": ["repo"],
    "git.log": ["repo", "limit", "skip"],
    "git.diff": ["repo", "path", "staged", "sha", "a", "b"],
    # 2026-12-08: `refs`/`base` add the MULTI-ref compare (each ref vs the line +
    # every pair) and `instructions`/`messages`/`mode`/`model` add the reviewer over
    # the comparison — the operator's "specie di compare multirami" with a message.
    "git.compare": ["a", "b", "aref", "bref", "refs", "base", "mode", "instructions",
                    "messages", "model"],
    "git.branches": ["repo"],
    "git.tags": ["repo", "limit"],
    # 2026-12-08: `dirty` narrows worktrees to the trees holding uncommitted files
    # (this expectation was ALREADY stale at the base commit `4ce06d2b`, where
    # `worktrees` already carried `dirty`).
    "git.worktrees": ["repo", "dirty"],
    "git.review": ["repo", "shas", "scope", "mode", "instructions", "messages", "model"],
}
for name, fields in _VERBS.items():
    sch = REG.TOOL_SCHEMAS.get(name)
    check("A1 %s is advertised" % name, sch is not None)
    check("A2 %s carries exactly its contract" % name,
          sch is not None and sorted((sch.get("properties") or {}).keys()) == sorted(fields),
          sorted((sch or {}).get("properties") or {}))
check("A3 git.review requires nothing at schema level (shas OR scope:working, enforced by the handler)",
      (REG.TOOL_SCHEMAS.get("git.review") or {}).get("required") == [])
check("A4 a bare `git` + action canonicalises",
      REG.canonical_name("git", {"action": "review"}) == "git.review")
check("A5 a bare `git` with no action stays the raw runner",
      REG.canonical_name("git", {"args": "status"}) == "git.run")

# ---- B) policy: structured reads are auto, the raw policy is unchanged ------
_cfg = REG.load_config(reload=True)
_cfg.setdefault("approvals", {})["mode"] = "normal"
with REG.scoped_config(_cfg):
    for verb in _VERBS:
        d, r = REG.classify(verb, {"repo": REPO, "shas": ["abc"]})
        check("B1 %s is auto-approved" % verb, d == "auto", "%s :: %s" % (d, r))
    d, r = REG.classify("git.run", {"args": "status"})
    check("B2 raw `git status` still rides the read-only patterns", d == "auto", "%s :: %s" % (d, r))
    d, r = REG.classify("git.run", {"args": "push origin main"})
    check("B3 raw `git push` still asks a human", d == "required", "%s :: %s" % (d, r))

# ---- C) dispatch over the real checkout, and the fence ----------------------
with REG.scoped_config(_cfg):
    st = TOOLS.execute("git.status", {}, "5f8a7b0e99f8")
    check("C1 git.status reads the checkout", st.get("ok") is True and st.get("is_repo") is True
          and bool(st.get("branch")), st)
    lg = TOOLS.execute("git.log", {"limit": 3}, "5f8a7b0e99f8")
    check("C2 git.log returns the history window",
          lg.get("ok") is True and len(lg.get("commits") or []) >= 1, lg)
    sha = (lg.get("commits") or [{}])[0].get("sha") or ""
    rv = TOOLS.execute("git.review", {"shas": [sha]}, "5f8a7b0e99f8")
    check("C3 git.review (deterministic) reads the selection",
          rv.get("ok") is True and bool((rv.get("commits") or [])), rv)
    rv0 = TOOLS.execute("git.review", {"shas": []}, "5f8a7b0e99f8")
    check("C4 git.review without a selection says so", rv0.get("ok") is False, rv0)
    df = TOOLS.execute("git.diff", {"sha": sha, "path": "README.md"}, "5f8a7b0e99f8")
    check("C5 git.diff reads one commit's file", df.get("ok") is True, df)
    br = TOOLS.execute("git.branches", {}, "5f8a7b0e99f8")
    check("C6 git.branches lists branches", br.get("ok") is True and bool(br.get("branches")), br)
    tg = TOOLS.execute("git.tags", {}, "5f8a7b0e99f8")
    check("C7 git.tags answers", tg.get("ok") is True, tg)
    wt = TOOLS.execute("git.worktrees", {}, "5f8a7b0e99f8")
    check("C8 git.worktrees lists the checkouts",
          wt.get("ok") is True and bool(wt.get("worktrees")), wt)
    cp = TOOLS.execute("git.compare", {"a": REPO, "b": REPO,
                                       "aref": "HEAD~1", "bref": "HEAD"}, "5f8a7b0e99f8")
    check("C9 git.compare reads branch to branch", cp.get("ok") is True, cp)
    # The fence: a checkout outside the roots AND the session workspace is refused.
    outside = tempfile.mkdtemp(prefix="sf-v1677-out-")
    import subprocess
    subprocess.run(["git", "init", "-q", outside], check=True)
    no = TOOLS.execute("git.status", {"repo": outside}, "5f8a7b0e99f8")
    check("C10 a repo outside the fence is refused",
          no.get("ok") is False and "outside" in str(no.get("error") or ""), no)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
