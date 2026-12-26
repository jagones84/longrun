#!/usr/bin/env python3
"""7ae644cc2936 — deliveries only in scratch, clean-checkout sweep.

WHY: agents wrote delivery/report .md files at the shared-checkout root
(FIX-DELIVERY-FINAL.md etc., J51/J52), dirtying Experimental-Refactor.
guard_git blocks git mutations, not fs.write, so the rule must be in the
system prompt AND the gitevolve skill, with an end-of-turn git-status sweep.
Assertions use the exact new phrases (absent pre-change) so the pin is red
on the old code, plus a real `git check-ignore` for .mcp-gateway/.

Run: python3 tests/acceptance/7ae644cc2936_deliveries_only_in_scratch_no_root_files_clean_checkout_sweep.py
"""
import os, subprocess, sys
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))
def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()
prompts = read("src/longrun/agent/prompts.py")
skill = read("skills/core/gitevolve/SKILL.md")
check("prompt: exact deliveries-scratch phrase", "Deliveries, reports and summaries are scratch: write them ONLY under `.longrun/scratch/`" in prompts)
check("prompt: exact end-of-turn sweep phrase", "a dirty shared checkout is a defect" in prompts and "git status --short" in prompts)
check("skill: exact deliveries-are-scratch phrase", "**Deliveries are scratch, never root files.**" in skill)
check("skill: exact sweep requirement", "moves/deletes any untracked root file it created before finishing" in skill)
r = subprocess.run(["git", "check-ignore", "-q", ".mcp-gateway/probe"], cwd=REPO)
check("gitignore: git actually ignores .mcp-gateway/", r.returncode == 0, r.returncode)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
