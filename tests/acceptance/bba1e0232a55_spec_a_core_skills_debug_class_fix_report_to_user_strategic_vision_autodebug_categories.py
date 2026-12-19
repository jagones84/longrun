#!/usr/bin/env python3
"""bba1e0232a55 — spec-A core skills: debug class-fix, report-to-user, strategic vision, autodebug categories

WHY: four operator spec points (1, 2, 6, 13) had no tracked core-skill home.
`systematic-debugging` exists only in the local, gitignored skill library and
never names the failure CLASS; no core skill owned reporting to the user;
CODING_STANDARDS.md had cohesion rules but no strategic perspective and made
refactors sound unwelcome; and `autodebug_register` parsed `category` yet never
surfaced it, so inefficiency entries (effectiveness/timing) were invisible in
the janitor's read. This pin locks all four homes and the category breakdown.

Deterministic: file reads + register text in, no model, no server, no network.
Run: python3 tests/acceptance/bba1e0232a55_spec_a_core_skills_debug_class_fix_report_to_user_strategic_vision_autodebug_categories.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import autodebug_register as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    p = os.path.join(REPO, rel)
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


# --- Point 1: core debug skill — isolate exact cause, generalise to the class
dbg = read("skills/core/debug/SKILL.md")
check("1a debug core skill exists", bool(dbg))
check("1b debug names the exact low-level cause first", "exact" in dbg and "cause" in dbg)
check("1c debug generalises to the failure class", "class" in dbg.lower() and "every" in dbg.lower())
check("1d debug points at systematic-debugging instead of copying it",
      "systematic-debugging" in dbg)
check("1e debug requires a sibling sweep + guard pin", "sibling" in dbg.lower() and "pin" in dbg.lower())

# --- Point 13: core report-to-user skill, always-on like gitevolve/autodebug
rep = read("skills/core/report-to-user/SKILL.md")
check("13a report-to-user core skill exists", bool(rep))
check("13b report-to-user is always:true (injected like the other mandatory core skills)",
      "always: true" in rep)
check("13c report covers intermediate AND final messages",
      "intermediate" in rep.lower() and "final" in rep.lower())
check("13d user instruction prevails except safety",
      "prevail" in rep.lower() and "safety" in rep.lower())
check("13e report includes what does not work + upgrade proposals",
      "not work" in rep.lower() and "upgrade" in rep.lower())

# --- Point 6: strategic vision in the ONE canonical coding-standards home
cs = read("CODING_STANDARDS.md")
check("6a CODING_STANDARDS carries a strategic-perspective section",
      "strategic" in cs.lower())
check("6b strategic section names cohesion/modularity/dependencies",
      all(w in cs.lower() for w in ("cohesion", "modular", "dependenc")))
check("6c conforming refactors are welcome, not drive-by",
      "refactor" in cs.lower() and "welcome" in cs.lower())

# --- Point 2: autodebug read surfaces categories (inefficiencies visible)
def entry(name, category):
    return R.parse("---\nid: %s\nfound_at: 2026-12-19 10:00\nlast_seen: 2026-12-19 10:00\n"
                   "session: s (t)\ntask_context: t\ncategory: %s\nseverity: low\n"
                   "status: open\noccurrences: 1\n---\n# symptom %s\n## Symptom\nx\n"
                   "## Evidence\nx\n## Impact\nx\n## Suspected cause\nx\n## Fix direction\nx\n"
                   % (name, category, name), name + ".md")


rep_model = R.report([entry("e1", "effectiveness"), entry("e2", "timing"), entry("e3", "tool")])
cats = rep_model.get("open_by_category") or {}
check("2a report() counts OPEN entries by category",
      cats.get("effectiveness") == 1 and cats.get("timing") == 1 and cats.get("tool") == 1, cats)
rendered = R.render(rep_model)
check("2b render() shows the category line so inefficiencies are visible",
      "effectiveness" in rendered and "timing" in rendered, rendered.splitlines()[:4])

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
