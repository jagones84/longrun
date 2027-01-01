#!/usr/bin/env python3
"""d666309a8946 — no duplicate skill names; chrome-cdp lives only in verify.

WHY (2026-12-29): chrome-cdp-auth-testing existed twice and differed
(skills/core 12630 B vs skills/verify 12660 B). Core holds only
always-loaded/fundamental skills; a login-gated CDP testing skill is
topical (verify/). The tracked repo carries skills/core/** only
(.gitignore: skills/* except core), so the core copy is deleted; the
verify copy is the canonical live home. No other duplicate names.

Run: python3 tests/acceptance/d666309a8946_no_duplicate_skill_names_chrome_cdp_only_in_verify_not_core.py
"""
import os, collections
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))

names = collections.defaultdict(list)
for root, dirs, files in os.walk(os.path.join(REPO, "skills")):
    if "SKILL.md" in files:
        names[os.path.basename(root)].append(os.path.relpath(root, REPO))
dups = {k: v for k, v in names.items() if len(v) > 1}
check("A1 no duplicate skill names in tracked skills/core", not dups, dups)
check("A2 chrome-cdp-auth-testing absent from skills/core",
      not os.path.exists(os.path.join(REPO, "skills/core/chrome-cdp-auth-testing/SKILL.md")))
# 2027-01-01: the count was a moving target — `graph-engineering` joined core on
# 2026-12-29 (a fundamental skill the operator asked for), so 8 became 9 and the
# check went red on a LEGITIMATE addition. What the pin is for is the SET: every
# core skill is a fundamental one, and a TOPICAL skill is never in core (that is
# what `chrome-cdp-auth-testing` was). So the allowlist is explicit and a new
# core skill must be ADDED HERE deliberately — the check still bites on a
# topical skill that creeps in, and it no longer breaks on an intended addition.
FUNDAMENTAL = {
    "archify-1to1", "architecture-docs", "autodebug", "debug", "gitevolve",
    "graph-engineering", "preship", "repo-orientation", "report-to-user",
}
core = sorted(os.listdir(os.path.join(REPO, "skills/core")))
_intruders = sorted(set(core) - FUNDAMENTAL)
_missing = sorted(FUNDAMENTAL - set(core))
check("A3 core holds only fundamental skills (no topical one crept in)",
      not _intruders, _intruders)
check("A3b every fundamental skill is still in core", not _missing, _missing)
check("A3c the chrome-cdp topical skill is not in core",
      "chrome-cdp-auth-testing" not in core, core)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
