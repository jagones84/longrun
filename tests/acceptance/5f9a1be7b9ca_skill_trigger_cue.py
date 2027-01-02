#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract ((RED) — a skill should name WHEN to use it (a trigger), not only WHAT.) — pins wording/structure/call-shape in memory, tools; drift reddens it with the behaviour intact
"""5f9a1be7b9ca (RED) — a skill should name WHEN to use it (a trigger), not only WHAT.

Source: Harness² (Google Cloud AI Research, 2026-10; video `youtube:yCgfyQmqhPM`)
— "every skill needs a trigger line … the most violated rule by a wide margin".
Longrun selects a skill by name/title/description keyword overlap
(`memory.skills.skills_context`), so a skill that never states a CONDITION is
hard to match and is effectively unreachable.

This pins the report-only check: `memory.skills.trigger_cue(text)` (a pure
heuristic — a `trigger:` frontmatter line or a when-to-use phrase) and the
`no_trigger` list in `audit_skills()`. Deterministic: no model, no network.
Measured 2026-12-01: 70/427 installed skills flagged.
Run: python3 tests/acceptance/5f9a1be7b9ca_skill_trigger_cue.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _repo(start):
    p = start
    while True:
        if os.path.isdir(os.path.join(p, "src", "longrun")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            raise SystemExit("repository root not found from %s" % start)
        p = parent


REPO = _repo(HERE)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import skills  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


cue = getattr(skills, "trigger_cue", None)

WITH_BODY = "# Reconcile\n\nLists the files. Use when the user asks to reconcile invoices.\n"
WITH_FM = "---\nname: reconcile\ntrigger: the user asks to reconcile invoices\n---\n\nDoes it.\n"
WITH_NONE = "# Format\n\nPretty-prints JSON.\nPrints the keys and their types.\n"

if callable(cue):
    check("A1 a 'use when' body cue is a trigger", cue(WITH_BODY) is True)
    check("A2 a `trigger:` frontmatter line is a trigger", cue(WITH_FM) is True)
    check("A3 a skill with no condition has no trigger cue", cue(WITH_NONE) is False)
    check("A4 'activate when' / 'invoke when' count",
          cue("Activate when the user mentions X.") is True
          and cue("Invoke when you see a Y file.") is True)
    check("A5 empty/None input has no cue", cue("") is False and cue(None) is False)
else:
    for n in ("A1", "A2", "A3", "A4", "A5"):
        check(n, False, "trigger_cue missing")

# ---- B: audit_skills reports the gap ---------------------------------------
try:
    rep = skills.audit_skills()
    nt = rep.get("no_trigger")
    check("B1 audit_skills() reports a 'no_trigger' list", isinstance(nt, list))
    check("B2 every entry is a skill name",
          all(isinstance(x, str) for x in (nt or [])))
except Exception as e:  # noqa: BLE001
    check("B1 audit_skills() reports a 'no_trigger' list", False, "harness error: %s" % e)
    check("B2 every entry is a skill name", False, "skipped")

# ---- C: structural wiring ---------------------------------------------------
try:
    with open(os.path.join(REPO, "src", "longrun", "memory", "skills.py"),
              encoding="utf-8") as f:
        _src = f.read()
except OSError:
    _src = ""
check("C1 audit_skills() consults trigger_cue", "trigger_cue(text)" in _src
      and "no_trigger" in _src)
try:
    with open(os.path.join(REPO, "src", "longrun", "tools", "tools.py"),
              encoding="utf-8") as f:
        _t = f.read()
except OSError:
    _t = ""
check("C2 the `skills audit` tool surfaces the gap", "no trigger cue" in _t)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
