#!/usr/bin/env python3
# REPIN-LOG 2027-01-02 sha256=d0c0916aad313684aefea49418f81b61fb603e238b35570eb3f3a4ec02df6af3 checks=20 justification: Operator order 2027-01-02: two mandatory rules (never break what works; machinery proportional to the item) added to the gitevolve blast-radius section, full text in prompt Change discipline. The B3 baseline for gitevolve is re-measured 15730 -> 16350 so the >=30% compression ratchet guards from the new accepted size; the C-section phrase checks are untouched and all pass — no existing rule or phrase was removed or simplified to make room.
"""01e1125f766f — mandatory core skills are references, not embedded bodies.

WHY: `mandatory_bodies()` embedded the always-on heads of the three core
skills (measured 10,117 chars before this change) into every system prompt,
and `agent/prompts.py` claimed they were "loaded IN FULL every turn". The
skills stay mandatory (`always: true`, frontmatter intact) but the prompt
now carries only a compact reference: name + when to read it via
`skills.read`. Full procedures live in the SKILL.md files, loaded on demand.
This pin also locks the >=30% compression of the three SKILL.md files
(measured before at the 2026-12-31 trunk: gitevolve=15730, autodebug=8919, report-to-user=2841)
without losing their pinned phrases/concepts.

Run: python3 tests/acceptance/01e1125f766f_mandatory_core_skills_are_references_not_embedded_bodies.py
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


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


SKILLS = {
    "gitevolve": "skills/core/gitevolve/SKILL.md",
    "autodebug": "skills/core/autodebug/SKILL.md",
    "report-to-user": "skills/core/report-to-user/SKILL.md",
}
BEFORE = {"gitevolve": 16350, "autodebug": 8919, "report-to-user": 2841}

# --- A: mandatory_bodies() is a compact reference block ---------------------
try:
    from longrun.memory import skills
    bodies = skills.mandatory_bodies()
    check("A0 mandatory_bodies() runs", True)
except Exception as e:  # noqa: BLE001
    check("A0 mandatory_bodies() runs", False, e)
    bodies = ""

check("A1 reference block is <=700 chars", 0 < len(bodies) <= 700,
      "len=%d" % len(bodies))
check("A2 names autodebug register path", "~/.longrun/autodebug/" in bodies)
check("A3 names gitevolve loop", "status" in bodies and "merge" in bodies
      and "gitevolve" in bodies)
check("A4 names report-to-user verdict shape",
      "report-to-user" in bodies and "DONE" in bodies)
check("A5 tells the model to read via skills.read",
      "skills.read" in bodies)
# Body sentences that must NOT be embedded any more (they live in SKILL.md).
for phrase in (
    "The shared checkout is READ-ONLY for agents",
    "git worktree add ~/.config/superpowers/worktrees/",
    "prediction_fixes:",
    "APPLIED in the same turn",
    "A delegation is not delivery until its COMMIT is in the trunk",
):
    check("A6 body phrase not embedded: %r" % phrase[:40], phrase not in bodies)

# --- B: skills stay mandatory, frontmatter intact, compressed >=30% --------
for name, rel in SKILLS.items():
    text = read(rel)
    fm = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
    check("B1 %s frontmatter name intact" % name,
          bool(fm) and re.search(r"^name:\s*%s\s*$" % re.escape(name),
                                 fm.group(1), re.M) is not None)
    check("B2 %s frontmatter always: true intact" % name,
          bool(fm) and re.search(r"^always:\s*true\s*$", fm.group(1), re.M) is not None)
    check("B3 %s compressed >=30%% (before=%d now=%d)"
          % (name, BEFORE[name], len(text)),
          len(text) <= int(BEFORE[name] * 0.70),
          "now=%d ceiling=%d" % (len(text), int(BEFORE[name] * 0.70)))

# --- C: pinned phrases/concepts survive compression in the SKILL.md files --
git = read(SKILLS["gitevolve"])
for phrase in (
    "The shared checkout is READ-ONLY for agents",
    "git worktree add ~/.config/superpowers/worktrees/",
    "evolve{action:'merge'}",
    "git worktree remove <path>",
    "git branch -d <branch>",
    "A delegation is not delivery until its COMMIT is in the trunk",
    "merge-base --is-ancestor <sha> <base>",
    "rev-parse --abbrev-ref HEAD",
    "git status --short",
    "**Deliveries are scratch, never root files.**",
    "ADOPT only if complete",
    "null = fix a COPY in your tree",
    "battery needs NO restart",
    "`fs.write` to shared-checkout root paths is forbidden",
    "deliveries = scratch only",
    "end-of-turn `git status` sweep",
    "improve.propose(scope=project)",
    "CALL `webui.reload`",
    "without a `git.note_add` reason is a defect",
):
    check("C1 gitevolve keeps %r" % phrase[:44], phrase in git)

auto = read(SKILLS["autodebug"])
for phrase in (
    "~/.longrun/autodebug/",
    "NOT `<repo>/.longrun/`",
    "do NOT create a duplicate",
    "--FIXED-<YYYYMMDD>",
    "--OBSOLETE-<YYYYMMDD>",
    "pin: <pin id or test/check path>",
    "pin_exempt:",
    "NEVER delete",
    "occurrences",
    "janitor",
    "autodebug-janitor",
    "falsifiable prediction",
    "prediction_fixes: ",
    "prediction_risks: ",
    "## Suspected cause",
    "Fix protocol",
):
    check("C2 autodebug keeps %r" % phrase[:44], phrase in auto)

rep = read(SKILLS["report-to-user"])
for phrase in (
    "APPLIED in the same turn",
    "branch/commit/entry",
    "NOT applied",
    "what was filed",
):
    check("C3 report-to-user keeps %r" % phrase[:44], phrase in rep)
check("C4 report-to-user forbids prose-only", "prose-only" in rep and "forbidden" in rep)
check("C5 report-to-user drops proposal wording",
      "concrete upgrade proposal" not in rep and "proposes upgrades" not in rep)

# --- D: prompt identity wording is mandatory-not-embedded ------------------
prompts = read("src/longrun/agent/prompts.py")
check("D1 prompt no longer claims IN FULL embedding",
      "loaded IN FULL every turn" not in prompts)
check("D2 prompt names the three mandatory skills",
      "`gitevolve`" in prompts and "`autodebug`" in prompts
      and "`report-to-user`" in prompts)
check("D3 prompt says read-before-use via skills.read",
      "skills.read" in prompts and "not embedded" in prompts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
