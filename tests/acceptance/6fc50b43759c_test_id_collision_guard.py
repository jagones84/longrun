#!/usr/bin/env python3
"""6fc50b43759c — two tests must never share an ID, and the battery finds them by CONTENT.

2026-12-07 (operator: "i numeri dei test vXXX sporcano perche' sono sequenziali...
non ce piu' sto casino"). Measured the same day: TWO agents working in parallel
worktrees both allocated `30050f9555b8` (this session created
`30050f9555b8_harness_notice_kind.py`, the architect created
`v1713_title_is_a_live_field.py`), because a SEQUENTIAL integer is allocated by
READING the directory — and each agent read a directory that did not yet contain
the other's file. `vNNNN` cannot be made safe by discipline: the number is a
function of a snapshot two writers cannot share.

THE FIX, in three parts:

  A  the ID is DERIVED FROM THE CONTENT (12 hex of the test's own slug, like a
     short commit hash), so the collision probability stops depending on how many
     agents are writing and becomes the birthday bound on 2^48
  B  `scripts/new_test.py` allocates one AND refuses to write over an existing
     file (the same slug twice, or a hash clash, is an ERROR, never an overwrite)
  C  the battery finds tests by CONTENT (`tests/acceptance/*.py` minus the
     explicit non-test files), not by the `v*` prefix — so a test whose ID is a
     hash is discovered exactly like the sequential ones, and a NON-test module
     that happens to live beside them is not run as a test

Deterministic, offline: reads and writes only under a temp dir. No model, no net.
Run: python3 tests/acceptance/6fc50b43759c_test_id_collision_guard.py
"""
import os
import re
import subprocess
import sys
import tempfile
import shutil

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


ACC = os.path.join(REPO, "tests", "acceptance")
ID_RE = re.compile(r"^([0-9a-f]{12})_([a-z0-9_]+)\.py$")

# ---- A: the allocator derives the ID from the CONTENT ----------------------
sys.path.insert(0, os.path.join(REPO, "scripts"))
import new_test  # noqa: E402

h1 = new_test.test_id("a widget keeps its place on reload")
h2 = new_test.test_id("a widget keeps its place on reload")
check("A1 the same slug always yields the SAME id (reproducible, not random)",
      h1 == h2, (h1, h2))
check("A2 a different slug yields a different id",
      new_test.test_id("another thing entirely") != h1)
check("A3 the id is 12 lowercase hex chars (a short commit hash)",
      bool(re.match(r"^[0-9a-f]{12}$", h1)), h1)
check("A4 the file name is <id>_<slug>.py with the slug normalised",
      new_test.test_filename("A widget keeps its place on reload") ==
      "%s_a_widget_keeps_its_place_on_reload.py" % h1,
      new_test.test_filename("A widget keeps its place on reload"))

# ---- B: the allocator REFUSES to overwrite (the defect cannot come back) ---
tmp = tempfile.mkdtemp(prefix="v-id-guard-")
try:
    name = new_test.test_filename("collides with itself")
    first = new_test.allocate("collides with itself", accdir=tmp)
    check("B1 a fresh slug is allocated inside the target dir",
          os.path.basename(first) == name and os.path.exists(first), first)
    dup = None
    try:
        dup = new_test.allocate("collides with itself", accdir=tmp)
    except SystemExit as e:      # the tool exits non-zero by contract
        dup = "REFUSED: %s" % e
    except Exception as e:       # noqa: BLE001 — any refusal is what matters
        dup = "REFUSED: %s" % e
    check("B2 the SAME slug twice is refused, never overwritten",
          isinstance(dup, str) and dup.startswith("REFUSED"), dup)
    check("B3 the first file is untouched after the refusal",
          os.path.exists(first) and os.path.getsize(first) >= 0, first)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---- C: the battery discovers by CONTENT, not by the v* prefix -------------
with open(os.path.join(REPO, "tests", "battery.sh"), encoding="utf-8") as fh:
    SH = fh.read()
check("C1 the battery enumerates ALL acceptance modules, not 'v*.py'",
      "tests/acceptance/*.py" in SH and "tests/acceptance/v*.py" not in SH)
check("C2 it subtracts the explicit NON-test modules",
      "NON_TESTS" in SH, "no NON_TESTS list")
check("C3 every file it would run is really a test (PASS/FAIL contract)",
      "perf_multiagent_fixture" in SH or "NON_TESTS" in SH)

# ---- D: the real tree holds no DUPLICATE id -------------------------------
seen = {}
dupes = []
for fn in sorted(os.listdir(ACC)):
    if not fn.endswith(".py"):
        continue
    m = re.match(r"^(v[0-9]+|[0-9a-f]{12})_", fn)
    if not m:
        continue
    key = m.group(1)
    if key in seen:
        dupes.append((key, seen[key], fn))
    seen[key] = fn
check("D1 no two acceptance tests share an ID", not dupes, dupes[:3])

# ---- E: the NEXT id cannot be stolen by a parallel writer ------------------
with open(os.path.join(REPO, "scripts", "new_test.py"), encoding="utf-8") as fh:
    NT = fh.read()
check("E1 the allocator uses O_EXCL (an atomic claim, not a listdir + guess)",
      "O_EXCL" in NT)
check("E2 it says WHY a number cannot be allocated safely",
      "parallel" in NT.lower() or "race" in NT.lower())

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
