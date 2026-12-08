#!/usr/bin/env python3
"""5b26d47addcd — the job thread renders a job whose deps is a MAP.

Measured (CDP, unhandledrejection): clicking a job chip left the panel on
'loading J124...' and threw
  TypeError: (j.deps || []).join is not a function  (13-plan-goal.js:1110)
The record's `deps` is LEGITIMATELY an object — the API contract is {agent: [agents]}
worker dependencies (orchestrate/jobs.py:877 keeps it a dict). The renderer assumed a
list; the failure happens ONLY at click time, after the await, leaving the
'loading ...' placeholder on screen (the class: renderer assumes one shape, a real
record has another).

Measured shapes on the live registry (2026-12-08): deps dict, blocked_by list,
labels list.

The fix renders deps/blocked_by/labels through ONE local formatter `shape()` that
accepts array | object | scalar; the server payload is untouched. This pin asserts:
  A. _showJobThread no longer calls .join( directly on j.deps / j.blocked_by / j.labels;
  B. the shape() formatter exists in _showJobThread and handles the object case;
  C. the three rows read through shape().

Deterministic: source scan only. Run: python3 tests/acceptance/5b26d47addcd_...py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


P = os.path.join(REPO, "webui", "assets", "app", "13-plan-goal.js")
with open(P, encoding="utf-8") as fh:
    SRC = fh.read()

i = SRC.find("async function _showJobThread")
j = SRC.find("async function _showJobDetail", i)
check("A1 _showJobThread is locatable", i >= 0)
# The pin reads CODE, not prose: the JAG-669 comment QUOTES the old failing line
# (`TypeError: (j.deps || []).join ...`), so a text scan over the whole region would
# find it in the comment and fail forever. Comment lines are dropped first.
seg_raw = SRC[i:j if j > 0 else i + 8000]
seg = "\n".join(l for l in seg_raw.splitlines() if not l.lstrip().startswith(("//", "*", "/*")))

# ---- A. no direct .join( on the shape-polymorphic fields -------------------
bad = [n for n in ("j.deps", "j.blocked_by", "j.labels")
       if re.search(re.escape(n) + r"\s*\|\|\s*\[\]\)\.join", seg)]
check("A2 no (.join) directly on deps/blocked_by/labels", not bad, str(bad))

# ---- B. the formatter exists and handles the object case ------------------
sh = re.search(r"const shape = \(v\) => \{([\s\S]*?)\n  \};", seg)
check("B1 the shape() formatter exists inside _showJobThread", bool(sh))
B = sh.group(1) if sh else ""
check("B2 shape() returns '' for empty/undefined (no row noise)",
      "return \"\"" in B)
check("B3 shape() handles the ARRAY case", "Array.isArray(v)" in B)
check("B4 shape() handles the OBJECT case (the measured defect)",
      re.search(r"typeof\s+v\s*===\s*[\"']object[\"']", B) is not None
      and "Object.entries" in B)
check("B5 shape() handles the scalar case", re.search(r"return String\(v\)", B) is not None)

# ---- C. the rows read through shape() -------------------------------------
# Direct literals, not a cross-line regex: the row chain spans two lines and a
# nested-call regex (row("deps", shape(j.deps))) breaks the naive [^)]* scan.
check("C1 the deps row reads through shape()",
      'row("deps", shape(j.deps))' in seg)
check("C2 the blocked_by row reads through shape()",
      'row("blocked_by", shape(j.blocked_by))' in seg)
check("C3 the labels row reads through shape()",
      'row("labels", shape(j.labels))' in seg)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
