# PIN-LANE: quarantine (enumeration-ratchet) — meta-pin: enumerates hand-named acceptance files outside the <12hex>_<slug> convention (run 2027-01-01_030636Z)
"""fad65c1201cc — every acceptance test id is a CONTENT hash, and ids are unique.

2026-12-06: `v13527_explicit_model_beats_cascade.py` was a typo (the round was
1691). Its name read as round 13527 and it made the README test count, the badge
and `85d1f310d7b0` disagree.

2026-12-07 (operator: "why are you still creating acceptance tests with an old
name ID? have you renumbered all of them?"): the whole suite moved OFF sequential
round numbers — a `vNNNN` is allocated by READING the directory, so two agents in
two worktrees collide on the same number (measured: two `v1713`). The id is now a
12-hex content hash minted by `scripts/new_test.py` (`<12hex>_<slug>.py`), which
two writers cannot collide on.

This test pins the invariants that are true now and catch the class of defect
`v13527` represented:

  * every acceptance module is `<12hex>_<slug>.py` (the NON_TESTS fixtures aside);
  * no two files share one id.
"""
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The battery's own NON_TESTS (tests/battery.sh): shared modules, not tests.
NON_TESTS = {"perf_multiagent_fixture", "conftest", "_prompt_source"}
ID = re.compile(r"^([0-9a-f]{12})_[a-z0-9_]+\.py$")

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (" :: " + str(detail) if detail else ""))


files = sorted(glob.glob(os.path.join(REPO, "tests", "acceptance", "*.py")))
tests = [os.path.basename(p) for p in files if os.path.basename(p)[:-3] not in NON_TESTS]
not_hashed = [b for b in tests if not ID.match(b)]
seen = {}
dupes = []
for base in tests:
    m = ID.match(base)
    if not m:
        continue
    if m.group(1) in seen:
        dupes.append("%s: %s + %s" % (m.group(1), seen[m.group(1)], base))
    seen[m.group(1)] = base

check("every acceptance module is named `<12hex>_<slug>.py`", not not_hashed, not_hashed[:6])
check("no two files share one id", not dupes, dupes[:6])
check("the suite is non-trivial (>1000 files so the count means something)",
      len(tests) > 1000, len(tests))

print("\n---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
