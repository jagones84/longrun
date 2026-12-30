#!/usr/bin/env python3
"""e93d4b71c8a5 — self_target() is true when the resolved repo IS the harness.

WHY (autodebug 20261230-1225): six evolve.merge calls from the longrun workspace
omitted `self:true`; they resolved to the SAME repo + branch but `self_target()`
tested only the FLAG, so `_badge = self_target() and _badge_files_tracked()` was
False and `_run_badge_sync`/`_run_arch_sync` never ran — every merge landed a
stale README badge (check.sh [9/9] FAIL) and needed a follow-up worktree.

Pin: a resolved target whose repo realpath == REPO is SELF; a DIFFERENT repo is
not; and the flag still wins.

Run: python3 tests/acceptance/e93d4b71c8a5_self_target_is_true_when_the_resolved_repo_is_the_harness_even_without_the_flag.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
_tmp = tempfile.mkdtemp(prefix="sf-st-")
os.environ["LONGRUN_DATA_DIR"] = _tmp

from longrun.core import evolution as E  # noqa: E402

RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


class _T:
    def __init__(self, tgt):
        self.tgt = tgt


# 1) no flag, but the resolved repo IS the harness repo -> SELF
E._TGT.tgt = {"self": False, "repo": REPO}
check("a resolved target on the harness repo is SELF even with self=False",
      E.self_target() is True)

# 2) an explicit self=True flag stays true
E._TGT.tgt = {"self": True, "repo": "/elsewhere"}
check("the flag still wins", E.self_target() is True)

# 3) a genuinely DIFFERENT repo is not SELF
E._TGT.tgt = {"self": False, "repo": _tmp}
check("a different repo is NOT SELF", E.self_target() is False)

# 4) a trailing-slash / relative spelling of the harness path is still SELF
E._TGT.tgt = {"self": False, "repo": os.path.join(REPO, ".")}
check("a differently spelled harness path is still SELF", E.self_target() is True)

# 5) no active target at all -> not SELF (fail-closed, no crash)
E._TGT.tgt = None
check("no active target does not crash and is not SELF", E.self_target() is False)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
