"""v1697 — no acceptance file invents a round number nobody can read.

2026-12-06: `v13527_explicit_model_beats_cascade.py` was a typo (the round was
1691). Its name reads as round 13527 and it made the README test count, the
badge and `v1680` disagree. The suite legitimately carries legacy names from
before the 4-digit convention (`v140_`, `v431r5_`, `v1365_shell_attached_C_path`),
so THIS test pins the invariants that are true today and catch the real defect:

  * no numeric prefix has more than FOUR digits (13527 had five);
  * no two files share the same round number.
"""
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NAME = re.compile(r"^v(\d+)_")

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (" :: " + str(detail) if detail else ""))


files = sorted(glob.glob(os.path.join(REPO, "tests", "acceptance", "v*.py")))
long_names = []
seen = {}
dupes = []
for p in files:
    base = os.path.basename(p)
    m = NAME.match(base)
    if not m:
        continue
    digits = m.group(1)
    if len(digits) > 4:
        long_names.append(base)
        continue
    n = int(digits)
    if n in seen:
        dupes.append("%d: %s + %s" % (n, seen[n], base))
    seen[n] = base

check("no acceptance file carries a 5+ digit round number", not long_names, long_names[:6])
check("no two files share one round number", not dupes, dupes[:6])
check("the suite is non-trivial (>1000 files so the count means something)",
      len(files) > 1000, len(files))

print("\n---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
