#!/usr/bin/env python3
"""687da525ecca — sessions.peek is registered callable in canonical schemas and the sessions action enum

WHY: the implementation and the guidance existed (`tools.py` handles
`action in ("peek", "summary", "outline", "thread")`; `_SUBTOOL_GUIDANCE`
documented it) but the NAME was never registered: the `sessions.action` enum had
no `peek`, `_SUBTOOL_FIELDS["sessions"]` had no `peek` entry and
`_SUBTOOL_REQUIRED` had no `sessions.peek` row, so `self.tools {tool:"sessions.peek"}`
answered `unknown tool` and discovery never listed it. This pin makes the
registration itself the assertion so the name can never regress to dead.

Run: python3 tests/acceptance/687da525ecca_sessions_peek_is_registered_callable_in_canonical_schemas_and_the_sessions_action_enum.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.tools import registry as R  # noqa: E402

# 1. The canonical map carries the name (discovery and self.tools read THIS).
canonical = R._build_canonical_schemas()
check("P1 sessions.peek in _build_canonical_schemas()",
      "sessions.peek" in canonical,
      sorted(k for k in canonical if k.startswith("sessions.")))

# 2. The action enum names peek (the model-facing contract).
enum = R.LEGACY_SCHEMAS["sessions"]["properties"]["action"]["enum"]
check("P2 'peek' in the sessions action enum", "peek" in enum, enum)

# 3. The contract requires session (peek without one is a usage error).
spec = canonical.get("sessions.peek") or {}
check("P3 sessions.peek requires 'session'",
      spec.get("required") == ["session"], spec.get("required"))

# 4. tool_names() agrees (the registry's own index).
check("P4 sessions.peek in R.tool_names()",
      "sessions.peek" in R.tool_names(),
      [n for n in R.tool_names() if n.startswith("sessions.")])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
