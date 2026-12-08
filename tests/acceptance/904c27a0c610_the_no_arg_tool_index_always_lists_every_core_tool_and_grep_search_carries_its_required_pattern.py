#!/usr/bin/env python3
"""904c27a0c610 — the discovery INDEX must contain every CORE tool (JAG-664).

Measured defect (2026-12-08): `diag.tools_report()` with no query is the index the
model reads for discovery, capped at `diag.TOOL_INDEX_LIMIT` (80). The cap was a
plain ALPHABETICAL slice over the whole catalogue, so `grep.search` (alphabetical
position 119) was cut — and so were 17 of the 23 CORE tools in
`registry._NATIVE_PRIORITY`: fs.read, shell.exec, python.run, self.tools,
grep.search, web.search, web.fetch, web.deep_search, memory.recall, memory.core,
skills.search, skills.read, sessions.list, sessions.read, sessions.send, job.create,
job.get, human.ask. The model's index therefore did not list the tools whose SCHEMAS
it had just been sent, and `6ef4bc2f4d32` D1 failed because the grep.search entry did
not exist at all.

The fix orders the kept names core-first (imported from `registry._NATIVE_PRIORITY`,
never copied) then alphabetically. This pins it: every core tool is in the no-arg
index, `grep.search` carries `required == ['pattern']`, and the cap still holds.

Deterministic: imports diag + registry only. No server, model or network.
Run: python3 tests/acceptance/904c27a0c610_...py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import diag      # noqa: E402
from longrun.tools import registry  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


idx = diag.tools_report() or {}
tools = idx.get("tools") or {}
core = list(registry._NATIVE_PRIORITY)

# ---- A. every CORE tool is discoverable -----------------------------------
missing = [n for n in core if n not in tools]
check("A1 the no-arg index lists EVERY core tool", not missing, str(missing))
check("A2 the core list is non-empty (the check is not vacuous)",
      len(core) >= 10, "%d core tools" % len(core))

# ---- B. the reported tool carries its contract ----------------------------
gs = tools.get("grep.search") or {}
check("B1 grep.search is IN the index (it was cut at alphabetical 119)",
      bool(gs), "entry present" if gs else "ABSENT")
check("B2 its entry names the REQUIRED argument",
      gs.get("required") == ["pattern"], str(gs.get("required")))

# ---- C. the cap still holds and says the truth ----------------------------
shown = len(tools)
total = len(registry.catalog())
check("C1 the index is still capped at TOOL_INDEX_LIMIT",
      shown <= diag.TOOL_INDEX_LIMIT, "%d shown (limit %d)"
      % (shown, diag.TOOL_INDEX_LIMIT))
check("C2 the capped message names the core-tools guarantee",
      (not idx.get("capped")) or "core tools" in str(idx.get("capped")),
      str(idx.get("capped"))[:120])
check("C3 the cap is not hiding the tail silently",
      shown >= min(total, diag.TOOL_INDEX_LIMIT), "%d of %d" % (shown, total))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
