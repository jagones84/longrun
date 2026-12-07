#!/usr/bin/env python3
"""71407fa7792e — the unmerged branch count is measured against the checkout's own branch, not the newest commit's ref

WHY: the Source Control panel read "8 unmerged branches" when Git had three. The
base of `git branch --no-merged` was inferred from the refs of the FIRST commit in
the graph payload: as soon as a commit landed on `evo/graph-exclusive-origin`, that
branch became the comparison point and every OTHER branch — the checked-out trunk
`Experimental-Refactor` included — read as "unmerged". The base is the checkout's OWN
branch, the line the graph is drawn from.

Contract:
  A  the API takes the base from `repogit.tip(...)` (the checkout's branch), never
     from a commit's refs, so no branch becomes "primary" just by owning the newest
     commit
  B  EXECUTED: in a repo where a side branch owns the NEWEST commit, comparing
     against the trunk reports the SIDE branch as unmerged and never the trunk;
     inferring the base from the newest commit (the old behaviour) reports the
     TRUNK as unmerged instead — the defect this pins

Deterministic, offline. Needs git (skipped, not failed, without it).
Run: python3 tests/acceptance/71407fa7792e_the_unmerged_branch_count_is_measured_against_the_checkout_s_own_branch_not_the_newest_commit_s_ref.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
API = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- A. the base is the checkout's branch, never a commit's refs ----------------
_AREA = API[API.index('out["unmerged"] = repogit.unmerged_branches(') - 700:
            API.index('out["unmerged"] = repogit.unmerged_branches(') + 80]
check("A1 the unmerged base comes from the checkout's branch (`repogit.tip`)",
      'base = repogit.tip(target["root"])["branch"]' in API, _AREA[-240:])
check("A2 the base is NOT inferred from the newest commit's refs",
      'prim = ((out.get("commits") or [{}])[0].get("refs") or [])' not in API)
check("A3 the MAIN graph still carries `unmerged` (a worktree graph does not)",
      'out["unmerged"] = repogit.unmerged_branches(' in API and "if is_main:" in API)

# --- B. EXECUTED: a side branch owning the NEWEST commit does not steal the base --
if shutil.which("git"):
    tmp = tempfile.mkdtemp(prefix="v-unmerged-base-")
    try:
        def g(*a):
            return subprocess.run(["git"] + list(a), cwd=tmp, capture_output=True, text=True)

        g("init", "-q", "-b", "main")
        g("config", "user.email", "t@e.com")
        g("config", "user.name", "t")
        g("config", "commit.gpgsign", "false")
        with open(os.path.join(tmp, "f"), "w") as fh:
            fh.write("x\n")
        g("add", "f")
        g("commit", "-qm", "c0", "--no-gpg-sign")
        # `evo/side` forks from the ROOT and is NOT a descendant of `main`, so the two
        # are mutually unmerged — the real shape of `evo/graph-exclusive-origin` vs trunk.
        g("branch", "evo/side")
        with open(os.path.join(tmp, "f"), "w") as fh:
            fh.write("x\ntrunk\n")
        g("add", "f")
        g("commit", "-qm", "trunk", "--no-gpg-sign")
        g("checkout", "-q", "evo/side")
        with open(os.path.join(tmp, "s"), "w") as fh:
            fh.write("y\n")
        g("add", "s")
        g("commit", "-qm", "side newest", "--no-gpg-sign")
        # `evo/side` owns the NEWEST commit; the trunk is a sibling, not its ancestor.
        g("checkout", "-q", "main")
        newest_refs = g("log", "-1", "--format=%D", "evo/side").stdout.strip()

        sys.path.insert(0, os.path.join(REPO, "src"))
        from longrun.core import repogit

        correct = repogit.unmerged_branches(tmp, "main").get("branches") or []
        from_newest = repogit.unmerged_branches(
            tmp, next((r.strip() for r in newest_refs.split(",") if r.strip()), "")).get("branches") or []
        check("B1 comparing against the trunk reports the SIDE branch as unmerged",
              "evo/side" in correct, str(correct))
        check("B2 comparing against the trunk never reports the trunk itself",
              "main" not in correct, str(correct))
        check("B3 inferring the base from the NEWEST commit's branch reports the TRUNK "
              "as unmerged — the defect this pins",
              "main" in from_newest and "evo/side" not in from_newest, str(from_newest))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    print("SKIP git: not installed (the unmerged-base check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
