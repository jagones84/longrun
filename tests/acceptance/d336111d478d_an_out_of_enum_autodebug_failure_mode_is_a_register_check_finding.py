#!/usr/bin/env python3
"""d336111d478d — an out-of-enum autodebug failure_mode is a register check finding

WHY: `failure_mode:` is a FIXED, small enum (MAST-inspired). A value outside it —
a typo, a hand-edited file, a stale schema — must be REPORTED, not kept silently,
or the distribution and the graduation clusters key on garbage. This pin locks
the check: an entry whose explicit `failure_mode:` is not in `FAILURE_MODES` is a
`bad-failure-mode` finding and a `--strict` failure; a legacy entry with no field
falls back to the deterministic classifier (a valid in-enum value, no finding).

Deterministic: register text in a temp dir, no model, no server, no network.
Run: python3 tests/acceptance/d336111d478d_*.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.harness.checks import autodebug_register as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


BAD = R.parse("---\nid: bad\nstatus: open\nfailure_mode: totally-made-up\n---\n"
              "# a bad mode\n## Symptom\nx\n", "20261217-0700-s-bad.md")
GOOD = R.parse("---\nid: good\nstatus: open\nfailure_mode: tool_error\n---\n"
               "# a good mode\n## Symptom\nx\n", "20261217-0800-s-good.md")
LEGACY = R.parse("---\nid: legacy\nstatus: open\n---\n# read loop re-read\n"
                 "## Symptom\nread-loop re-read of a path\n", "20261217-0900-s-legacy-read-loop-x.md")

check("A1 an explicit value outside the enum is not valid",
      BAD["failure_mode_explicit"] and not BAD["failure_mode_valid"], BAD["failure_mode"])
check("A2 an in-enum value is valid",
      GOOD["failure_mode_valid"] and GOOD["failure_mode"] == "tool_error")
check("A3 a legacy entry (no field) gets a valid fallback from the classifier",
      not LEGACY["failure_mode_explicit"] and LEGACY["failure_mode"] in R.FAILURE_MODES,
      LEGACY["failure_mode"])

rep = R.report([BAD, GOOD, LEGACY])
kinds = {f.get("kind") for f in rep["findings"]}
check("B1 the out-of-enum entry is a bad-failure-mode finding",
      any(f.get("kind") == "bad-failure-mode" and "bad" in (f.get("ids") or [])
          for f in rep["findings"]), rep["findings"])
check("B2 it is in the strict failure set",
      (rep.get("strict") or {}).get("bad_failure_mode") == 1, rep.get("strict"))
check("B3 the valid and the legacy entries are NOT flagged",
      (rep.get("strict") or {}).get("bad_failure_mode") == 1 and "bad-failure-mode" in kinds)
check("B4 the card names the closure failure",
      "failure_mode outside the enum" in R.render(rep), R.render(rep)[-300:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
