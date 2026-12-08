#!/usr/bin/env python3
"""fee64d969fd9 — the discovery contract must expose the hard-deny guards (JAG-665).

Operator-measured cost (2026-12-08, 182 session files / 5981 tool cards / 423 failures):
127 of those failures (30%) were POLICY BLOCKS the tool contract never declared —
74 `matches hard-deny pattern '<regex>'` (71 on shell.exec), 27 `permission_denied`,
26 `NUCLEOUS_PROTECTED`. The agent learned the boundary only by spending a call that
was certain to fail. Discovery exposed `roots` but stayed silent about the deny
patterns and the immutable zone.

This pins the fix mechanically on ONE source of truth: the index entry and the
single-tool reply must BOTH carry the same `deny` list, and that list must be the
one the classifier actually enforces (`registry._deny_patterns`) — never a second
hand-written copy. `shell.exec` is the measured case (74 of the 74+ deny hits).

Deterministic: imports diag + registry only. No server, model or network.
Run: python3 tests/acceptance/fee64d969fd9_...py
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


TOOL = "shell.exec"

# ---- A. the enforced list is non-empty (the premise of the test) ----------
spec = registry.tool_spec(TOOL) or {}
enforced = registry._deny_patterns(TOOL, spec)
check("A1 the classifier enforces a non-empty hard-deny list for shell.exec",
      bool(enforced), "%d pattern(s)" % len(enforced))

# ---- B. the INDEX entry carries the guards --------------------------------
idx = diag.tools_report() or {}
if TOOL not in (idx.get("tools") or {}):
    # The index is capped: ask for the tool explicitly rather than fail on the cap.
    one = diag.tools_report(tool=TOOL) or {}
    entry = ((one.get("tool") or {}) if one.get("ok") else {})
else:
    entry = idx["tools"][TOOL]
idx_deny = list(entry.get("deny") or [])
check("B1 the index entry for shell.exec carries a NON-EMPTY deny list",
      bool(idx_deny), "%d pattern(s)" % len(idx_deny))

# ---- C. every guard is a pattern the classifier really enforces -----------
unknown = [p for p in idx_deny if p not in enforced]
check("C1 every exposed guard is one the classifier enforces (one source of truth)",
      not unknown, str(unknown[:3]))

# ---- D. the single-tool reply mirrors the SAME list ----------------------
one = diag.tools_report(tool=TOOL) or {}
one_deny = list((one.get("tool") or {}).get("deny") or [])
check("D1 the single-tool reply details the SAME guards the index previews",
      bool(one_deny) and set(idx_deny) <= set(one_deny)
      and one_deny == enforced,
      "index=%d reply=%d enforced=%d" % (len(idx_deny), len(one_deny), len(enforced)))
check("D2 the single-tool reply still carries the documented contract fields",
      bool((one.get("tool") or {}).get("required")) is not None
      and "properties" in (one.get("tool") or {}),
      str(sorted((one.get("tool") or {}).keys())))

# ---- E. the hint WARNS, only when a deny list exists ----------------------
hint = str(one.get("hint") or "")
check("E1 the hint warns that a deny-matching call is refused before it runs",
      "deny" in hint.lower(), hint[:120])

clean = diag.tools_report(tool="self.tools") or {}
clean_tool = clean.get("tool") or {}
clean_hint = str(clean.get("hint") or "")
check("E2 a tool with NO deny list does not grow the warning",
      not clean_tool.get("deny") or "deny" not in clean_hint.lower(),
      "deny=%r hint=%r" % (clean_tool.get("deny"), clean_hint[:60]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
