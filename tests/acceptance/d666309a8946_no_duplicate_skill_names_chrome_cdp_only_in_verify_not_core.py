#!/usr/bin/env python3
# PIN-LANE: quarantine (enumeration-ratchet) — core-skill allowlist FUNDAMENTAL is a hand-maintained enumeration; a new deliberate core skill reddens it until the list is updated
# REPIN-LOG 2027-01-01 sha256=796ba38bb20683a10e8b3384d97ea6443c1e35cd86abd437ecdace2f34e57f0b checks=7 justification: expectations unchanged; enumeration de-coupled into the git index (git ls-files) (merge e552b626) — the pin now derives it
# REPIN-LOG 2027-01-02 sha256=1f099f69c191ae16e233dc985253c3e4a4b6b44815ce4cd55d34809489855c20 checks=7 justification: deliberate livetest core skill (merge 021a30f1): the generic live-verification method is fundamental, allowlist updated
"""d666309a8946 — no duplicate skill names; chrome-cdp lives only in verify.

WHY (2026-12-29): chrome-cdp-auth-testing existed twice and differed
(skills/core 12630 B vs skills/verify 12660 B). Core holds only
always-loaded/fundamental skills; a login-gated CDP testing skill is
topical (verify/). The tracked repo carries skills/core/** only
(.gitignore: skills/* except core), so the core copy is deleted; the
verify copy is the canonical live home. No other duplicate names.

Run: python3 tests/acceptance/d666309a8946_no_duplicate_skill_names_chrome_cdp_only_in_verify_not_core.py
"""
import os, collections, subprocess
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))

# 2027-01-01 (pin-design mandate, item 5): the tree this pin judges is
# the GIT INDEX, never the working tree. The os.walk/listdir version read
# host dirt: a local gitignored skill dir (the archify-1to1 case) changed
# the verdict on machines that had it and not on machines that did not —
# the pin measured the host, not the repo. `git ls-files` is the one
# derivation every checkout agrees on; if git cannot answer, the pin
# fails LOUDLY (A0) instead of falling back to the walk.
_ls = subprocess.run(["git", "-C", REPO, "ls-files", "skills"],
                     capture_output=True, text=True)
TRACKED = [ln for ln in _ls.stdout.splitlines() if ln]
check("A0 the skill tree comes from the git index",
      _ls.returncode == 0 and len(TRACKED) > 0,
      _ls.stderr.strip()[:200] if _ls.returncode else "empty index")
SKILL_DIRS = sorted({os.path.dirname(p) for p in TRACKED
                     if os.path.basename(p) == "SKILL.md"})
names = collections.defaultdict(list)
for d in SKILL_DIRS:
    names[os.path.basename(d)].append(d)
dups = {k: v for k, v in names.items() if len(v) > 1}
check("A1 no duplicate skill names in tracked skills/core", not dups, dups)
check("A2 chrome-cdp-auth-testing absent from skills/core",
      "skills/core/chrome-cdp-auth-testing/SKILL.md" not in TRACKED)
# 2027-01-01: the count was a moving target — `graph-engineering` joined core on
# 2026-12-29 (a fundamental skill the operator asked for), so 8 became 9 and the
# check went red on a LEGITIMATE addition. What the pin is for is the SET: every
# core skill is a fundamental one, and a TOPICAL skill is never in core (that is
# what `chrome-cdp-auth-testing` was). So the allowlist is explicit and a new
# core skill must be ADDED HERE deliberately — the check still bites on a
# topical skill that creeps in, and it no longer breaks on an intended addition.
FUNDAMENTAL = {
    "archify-1to1", "architecture-docs", "autodebug", "debug", "gitevolve",
    "graph-engineering", "livetest", "preship", "repo-orientation",
    "report-to-user",
}
core = sorted({os.path.basename(d) for d in SKILL_DIRS
               if d.startswith("skills/core/")})
_intruders = sorted(set(core) - FUNDAMENTAL)
_missing = sorted(FUNDAMENTAL - set(core))
check("A3 core holds only fundamental skills (no topical one crept in)",
      not _intruders, _intruders)
check("A3b every fundamental skill is still in core", not _missing, _missing)
check("A3c the chrome-cdp topical skill is not in core",
      "chrome-cdp-auth-testing" not in core, core)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
raise SystemExit(0 if all(RESULTS) else 1)
