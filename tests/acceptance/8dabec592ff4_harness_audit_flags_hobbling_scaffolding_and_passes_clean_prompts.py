#!/usr/bin/env python3
"""8dabec592ff4 — harness audit flags hobbling scaffolding and passes clean prompts

WHY: the harness-audit auditor must flag cost-without-gain scaffolding
(Anthropic "Unhobbling agent harnesses" playbook, 2026-12-08, UNVERIFIED
figures) and pass clean prompts, so hobbling text cannot land unnoticed.

Run: python3 tests/acceptance/8dabec592ff4_harness_audit_flags_hobbling_scaffolding_and_passes_clean_prompts.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.harness import harness_audit as ha

clean = ha.audit({"prompts.py": "You are a helpful assistant. Answer the question."})
check("clean text -> verdict clean", clean["verdict"] == "clean", repr(clean))
check("clean text -> no findings", clean["findings"] == []
      and clean["flagged"] == 0, repr(clean))

hobbled = ha.audit({"sys.txt":
                    "Please double-check your work. "
                    "IMPORTANT: you MUST verify every tool call. "
                    "Then hand off to a sub-agent for the rest."})
ids = sorted(f["id"] for f in hobbled["findings"])
check("3+ patterns flagged", len(hobbled["findings"]) >= 3, repr(ids))
check("HA1 flagged", "HA1" in ids, repr(ids))
check("HA3 flagged", "HA3" in ids, repr(ids))
check("HA4 flagged", "HA4" in ids, repr(ids))
check("verdict warn", hobbled["verdict"] == "warn", repr(hobbled))

check("JSON shape", set(("verdict", "findings", "scanned", "flagged")) <= set(hobbled),
      repr(sorted(hobbled)))
check("scanned counts texts", hobbled["scanned"] == 1, repr(hobbled))

with open(os.path.join(REPO, "src", "longrun", "core", "forge.py"),
          encoding="utf-8") as fh:
    forge_src = fh.read()
check("forge wiring exists", '"harness-audit"' in forge_src or "'harness-audit'" in forge_src
      or "harness-audit" in forge_src, "harness-audit not in forge.py")


print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
