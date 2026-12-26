#!/usr/bin/env python3
"""7ae644cc2936 — deliveries only in scratch, clean-checkout sweep.

WHY: agents wrote delivery/report .md files at the shared-checkout root
(FIX-DELIVERY-FINAL.md etc., J51/J52), dirtying Experimental-Refactor.
guard_git blocks git mutations, not fs.write, so the rule must be in the
system prompt AND the gitevolve skill, with an end-of-turn git-status sweep.

Run: python3 tests/acceptance/7ae644cc2936_deliveries_only_in_scratch_no_root_files_clean_checkout_sweep.py
"""
import os, sys
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))
prompts = open(os.path.join(REPO, "src/longrun/agent/prompts.py"), encoding="utf-8").read()
skill = open(os.path.join(REPO, "skills/core/gitevolve/SKILL.md"), encoding="utf-8").read()
gitignore = open(os.path.join(REPO, ".gitignore"), encoding="utf-8").read()
check("prompt: deliveries only in .longrun/scratch", "deliveries" in prompts.lower() and ".longrun/scratch/" in prompts)
check("prompt: never repo root for deliveries", "never" in prompts and "tree root" in prompts)
check("prompt: end-of-turn git status sweep", "git status" in prompts)
check("skill gitevolve: deliveries scratch-only", ".longrun/scratch/" in skill and "delivery" in skill.lower())
check("skill gitevolve: end-of-turn sweep", "git status" in skill)
check("gitignore: .mcp-gateway/ ignored", ".mcp-gateway/" in gitignore)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
