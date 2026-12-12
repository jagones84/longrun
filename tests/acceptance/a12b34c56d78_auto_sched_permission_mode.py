#!/usr/bin/env python3
"""a12b34c56d78 (AUTO-SCHEDULED 2026-12-12 WT): denyInsteadOfPrompt + strict auto-mode.

Source: docs/RESEARCH-frontier-harnesses-2026-12-11.md §4 (Gemini denyInsteadOfPrompt,
Claude Code strict auto-mode, Dec 2026). Tests tools/permission_mode.resolve.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import permission_mode  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("1a required asks by default",
      permission_mode.resolve("required") == "ask")
check("1b required denies with denyInsteadOfPrompt",
      permission_mode.resolve("required", deny_instead_of_prompt=True) == "deny")
check("2a denied always denies",
      permission_mode.resolve("denied", deny_instead_of_prompt=False) == "deny")
check("3a auto allows in lenient mode",
      permission_mode.resolve("auto") == "allow")
check("3b strict auto never classifier-approves (allow->ask)",
      permission_mode.resolve("auto", classifier="allow", gateway_strict=True) == "ask")
check("3c strict auto denies on classifier deny",
      permission_mode.resolve("auto", classifier="deny", gateway_strict=True) == "deny")
check("4a from_config honors deny flag",
      permission_mode.from_config({"kinds": {"memory": "required"},
                                   "deny_instead_of_prompt": True}, "memory") == "deny")
check("4b unknown kind degrades to required->ask",
      permission_mode.from_config({}, "nope") == "ask")

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
