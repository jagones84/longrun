#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (autodebug core skill is mandatory always-injected and names the central register outside the rep) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""9173d56d0754 — autodebug core skill is mandatory always-injected and names the central register outside the repo

WHY: before this change only `gitevolve` was `always: true`, so no procedure
told an agent to record the STRUCTURAL problems it hits mid-task (tool errors,
retries, harness lies): they vanished with the session and the next agent hit
them again. This pin locks the mechanism: the `autodebug` core skill exists,
is referenced always-on in every system prompt via `mandatory_bodies()`
(compact reference only since 2026-12-29; full body loads via skills.read),
names
the ONE central register OUTSIDE the repo (`~/.longrun/autodebug/`), and
carries the dedup + fix/rename protocol. Deterministic: no model, no server.

Run: python3 tests/acceptance/9173d56d0754_autodebug_core_skill_is_mandatory_always_injected_and_names_the_central_register_outside_the_repo.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SKILL = os.path.join(REPO, "skills", "core", "autodebug", "SKILL.md")
check("A1 the autodebug core skill exists", os.path.isfile(SKILL), SKILL)

text = ""
if os.path.isfile(SKILL):
    with open(SKILL, encoding="utf-8") as f:
        text = f.read()
fm = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
check("A2 frontmatter declares name: autodebug",
      bool(fm) and re.search(r"^name:\s*autodebug\s*$", fm.group(1), re.M) is not None)
check("A3 frontmatter declares always: true (mandatory, like gitevolve)",
      bool(fm) and re.search(r"^always:\s*true\s*$", fm.group(1), re.M) is not None)
check("A4 the register named is ~/.longrun/autodebug/ (data home, outside the repo)",
      "~/.longrun/autodebug/" in text)
check("A5 the register is explicitly NOT the in-repo .longrun/",
      "NOT `<repo>/.longrun/`" in text)
check("A6 dedup rule present (scan open files, increment occurrences)",
      "occurrences" in text and "do NOT create a duplicate" in text)
check("A7 fix protocol renames with --FIXED-<date> and never deletes",
      "--FIXED-<YYYYMMDD>" in text and "NEVER delete" in text)
check("A8 obsolete protocol renames with --OBSOLETE-<date>",
      "--OBSOLETE-<YYYYMMDD>" in text)
check("A9 error->pin guard: a --FIXED rename requires pin: or pin_exempt:",
      "pin: <pin id or test/check path>" in text and "pin_exempt:" in text)
check("A10 janitor triage section names the dedicated recurring session",
      "janitor" in text and "autodebug-janitor" in text)

bodies = ""
try:
    from longrun.memory import skills
    bodies = skills.mandatory_bodies()
except Exception as e:  # noqa: BLE001
    check("B0 mandatory_bodies() runs", False, e)
# 2026-12-29: mandatory_bodies() is a compact REFERENCE, not the embedded
# head (see 01e1125f766f). It names the register + the skills.read door;
# the Fix protocol body itself lives only in SKILL.md (A7 above).
check("B1 mandatory_bodies() references autodebug (register + skills.read, body not embedded)",
      "~/.longrun/autodebug/" in bodies and "skills.read" in bodies and "Fix protocol" not in bodies)
check("B2 mandatory_bodies() still injects gitevolve too",
      "gitevolve" in bodies.lower() or "git/evolve" in bodies)

prompts = ""
with open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py"),
          encoding="utf-8") as f:
    prompts = f.read()
check("C1 the system prompt names autodebug as mandatory",
      "THREE core skills are mandatory" in prompts and "`autodebug`" in prompts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
