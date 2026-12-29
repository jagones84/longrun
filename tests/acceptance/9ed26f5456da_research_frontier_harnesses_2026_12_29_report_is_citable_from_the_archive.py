#!/usr/bin/env python3
"""9ed26f5456da — research archive: 2026-12-29 frontier-harness report exists and is citable.

WHY: the automatic time-scheduled session on 2026-12-29 surveyed frontier
harness capabilities and landed four pure modules in an isolated worktree; the
survey must be a stored, citable artifact whose axes and WT/NO-MERGE provenance
cannot silently drift.

Locked:
  * docs/RESEARCH-frontier-harnesses-2026-12-29.md exists;
  * carries the automatic-session WT marker + NO-MERGE line;
  * names this branch;
  * cites >= 20 dated sources (§8);
  * covers all six axes (orchestration, protocols, approval, sandbox,
    observability, context);
  * the four modules the report claims to have added/edited exist on disk.

Run: python3 tests/acceptance/9ed26f5456da_research_frontier_harnesses_2026_12_29_report_is_citable_from_the_archive.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATH = os.path.join(REPO, "docs", "RESEARCH-frontier-harnesses-2026-12-29.md")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def main():
    check("report exists", os.path.exists(PATH), PATH)
    if not os.path.exists(PATH):
        print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
        return 1
    with open(PATH, encoding="utf-8") as f:
        text = f.read()
    check("automatic time-scheduled session marker", "automatic time-scheduled session" in text)
    check("NO MERGE provenance", "NO MERGE" in text)
    check("names this branch", "evo/auto-scheduled-session-2026-12-29-harness-update" in text)
    n = text.count("https://")
    check("cites >= 20 dated sources", n >= 20, n)
    low = text.lower()
    for axis in ("orchestration", "protocols", "approval", "sandbox",
                 "observability", "context"):
        check("axis present: " + axis, axis in low)
    for mod in ("src/longrun/interop/mcp_server_card.py",
                "src/longrun/interop/agent_identity.py",
                "src/longrun/harness/checks/regression_case.py",
                "src/longrun/harness/checks/speculation.py"):
        check("module on disk: " + mod, os.path.exists(os.path.join(REPO, mod)), mod)
    failed = RESULTS.count(False)
    print("\n%d/%d PASS" % (len(RESULTS) - failed, len(RESULTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
