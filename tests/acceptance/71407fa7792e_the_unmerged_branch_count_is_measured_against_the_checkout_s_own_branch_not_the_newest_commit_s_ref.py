#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the unmerged branch count is measured against the checkout's own branch, not the newest commit's) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""71407fa7792e — the unmerged branch count is measured against the checkout's own branch, not the newest commit's ref

WHY: the Source Control panel read "8 unmerged branches" when Git had three. The
base of `git branch --no-merged` was inferred from the refs of the FIRST commit in
the graph payload: as soon as a commit landed on `evo/graph-exclusive-origin`, that
branch became the comparison point and every OTHER branch — the checked-out trunk
`Experimental-Refactor` included — read as "unmerged".

Contract (ONE rule, shared by the panel and the tool):
  A  `repogit.unmerged_branches` DEFAULTS its base to the checkout's own branch
     (`tip`), never to a commit's refs; the API and the `git.unmerged` tool pass
     nothing and reach the same answer (no second implementation)
  B  EXECUTED: in a repo where a side branch owns the NEWEST commit, the DEFAULT call
     reports the SIDE branch as unmerged and never the trunk; inferring the base from
     the newest commit (the old behaviour) reports the TRUNK instead — the defect
  C  the `git.unmerged` action is a real, read-only tool verb (enum + dispatch + effect)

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
REPOGIT = open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"), encoding="utf-8").read()
REGISTRY = open(os.path.join(REPO, "src", "longrun", "tools", "registry.py"), encoding="utf-8").read()
TOOLS = open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"), encoding="utf-8").read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- A. the base rule is ONE, in repogit, and defaults to the checkout's branch --
check("A1 `unmerged_branches` defaults the base to the checkout's own branch (tip)",
      'or str((tip(repo) or {}).get("branch") or "")' in REPOGIT)
check("A2 the API passes NO base, so the rule cannot be duplicated there",
      'out["unmerged"] = repogit.unmerged_branches(target["root"])' in API
      and 'prim = ((out.get("commits") or [{}])[0].get("refs") or [])' not in API)

# --- C. the tool verb exists (enum + dispatch + effect), the SAME source as the panel
# The git action ENUM, read as data: asserting a whole line broke when a sibling action
# was added, which is not what this contract is about. The git schema is the LAST
# `"action"` block before the git-only lifecycle values, so it is located, not assumed.
_ENUM_END = REGISTRY.index('"cherry_pick", "revert", "reset"')
_GIT_ENUM = REGISTRY[REGISTRY.rindex('"action": {"type": "string"', 0, _ENUM_END):_ENUM_END]
check("C1 `unmerged` is an action of the git tool",
      '"unmerged"' in _GIT_ENUM)
check("C2 the handler reads the SAME repogit source (never a second implementation)",
      'if verb == "unmerged":' in TOOLS
      and "return repogit.unmerged_branches(root, args.get(\"base\") or None)" in TOOLS)
check("C3 it is a READ (effect read, idempotent)",
      '"git.unmerged": {"effect": "read", "idempotent": True' in REGISTRY)
check("C4 each branch carries the `added`/`missing` counts and `present` names the "
      "superseded ones (a binary answer would hide the older variants)",
      "def branch_content_report(repo, base, branch):" in REPOGIT
      and 'row["content_present"] = rep["missing"] == 0' in REPOGIT
      and '"present": [d["name"] for d in detail if d["content_present"] is True]' in REPOGIT)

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

        default = repogit.unmerged_branches(tmp)
        from_newest = repogit.unmerged_branches(
            tmp, next((r.strip() for r in newest_refs.split(",") if r.strip()), ""))
        check("B1 the DEFAULT base is the checkout's branch, and it reports the SIDE branch",
              default.get("base") == "main" and "evo/side" in (default.get("branches") or []),
              str(default))
        check("B2 the default never reports the trunk itself",
              "main" not in (default.get("branches") or []), str(default))
        check("B3 inferring the base from the NEWEST commit's branch reports the TRUNK "
              "as unmerged — the defect this pins",
              "main" in (from_newest.get("branches") or [])
              and "evo/side" not in (from_newest.get("branches") or []), str(from_newest))

        # --- D. EXECUTED: a REBASE landing the SAME change reads "superseded", not "missing"
        # `evo/dup` and `main` carry the IDENTICAL file content under DIFFERENT commits —
        # exactly what a rebase leaves. `evo/side` owns a line the trunk lacks.
        g("checkout", "-q", "main")
        g("checkout", "-q", "-b", "evo/dup")
        with open(os.path.join(tmp, "f"), "w") as fh:
            fh.write("x\ntrunk\nsame-line\n")
        g("add", "f")
        g("commit", "-qm", "dup change", "--no-gpg-sign")
        g("checkout", "-q", "main")
        with open(os.path.join(tmp, "f"), "w") as fh:
            fh.write("x\ntrunk\nsame-line\n")
        g("add", "f")
        g("commit", "-qm", "rebased equivalent of dup change", "--no-gpg-sign")

        d = repogit.unmerged_branches(tmp)
        by_name = {r["name"]: r for r in d.get("detail") or []}
        check("D1 the rebase-equivalent branch (same lines, other commit) reads missing == 0",
              (by_name.get("evo/dup") or {}).get("missing") == 0
              and (by_name.get("evo/dup") or {}).get("content_present") is True,
              str(d.get("detail")))
        check("D2 `present` names it, so the panel says 'superseded'",
              "evo/dup" in (d.get("present") or []), str(d.get("present")))
        check("D3 a branch with a line the trunk LACKS reports the exact count",
              (by_name.get("evo/side") or {}).get("missing", 0) > 0
              and (by_name.get("evo/side") or {}).get("content_present") is False,
              str(d.get("detail")))

        # --- E. EXECUTED: the REASON a branch stays unmerged travels WITH it (the note)
        # 2026-12-08 (operator: *"perché non sono stati etichettati con NOTE?"*): an
        # unmerged branch must carry the note that says why, and the SAME read answers it.
        repogit.note_add(tmp, "evo/side",
                         "KEPT UNMERGED: its line is the ONLY copy; review before merge.")
        e = {r["name"]: r for r in (repogit.unmerged_branches(tmp).get("detail") or [])}
        check("E1 the unmerged detail carries the branch's NOTE (the reason)",
              "ONLY copy" in ((e.get("evo/side") or {}).get("note") or ""),
              str(e.get("evo/side")))
        check("E2 a branch with no note answers an empty note, never a crash",
              (e.get("evo/dup") or {}).get("note") == "", str(e.get("evo/dup")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    print("SKIP git: not installed (the unmerged-base check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
