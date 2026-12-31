#!/usr/bin/env python3
"""pts20261228 - prompt-trim-sections compression pins (J29.1).

WHY: branch prompt-trim-sections (76d03c28, 3c9225a7, 3f3cf55e, 7e00e2d1)
compresses ENGINEERING_POLICY / SYSTEM_PROMPT prose. evolve.merge refuses a
src/longrun/ change with NO test change. This pin asserts the compressed text
still carries every pinned phrase, the dedup moves of 7e00e2d1 hold (one home
per concept), and prompts.py still compiles and imports.

Run: python3 tests/acceptance/be2bcd808b44_prompt_trim_sections_pinned_phrases_and_dedup.py
"""
import io
import os
import py_compile
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []

def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))

def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()

_PROMPTS_PY = os.path.join(REPO, "src", "longrun", "agent", "prompts.py")
try:
    py_compile.compile(_PROMPTS_PY, doraise=True)
    check("C1 prompts.py compiles", True)
except Exception as e:
    check("C1 prompts.py compiles", False, e)

try:
    from longrun.agent import prompts as P
    check("C2 prompts.py imports", True)
except Exception as e:
    check("C2 prompts.py imports", False, e)
    P = None

RAW = _read("src/longrun/agent/prompts.py")

if P is not None:
    ENG = P.ENGINEERING_POLICY
    for phrase in (
        "error CLASS",
        "not noticed alone",
        "CACHED observation for a read",
        "name your loop",
        "stale description is a defect",
    ):
        check("A1 ENGINEERING_POLICY keeps %r exactly once" % phrase,
              ENG.count(phrase) == 1, "count=%d" % ENG.count(phrase))
    check("A2 live-proof verdict vocabulary survives verbatim",
          "S1\u2013S7 in ONE \u226415 min run, each a row DONE / VERIFIED "
          "(run_id, marker, timestamp) / REMAINS" in ENG
          and ENG.count("DONE / VERIFIED") == 1
          and ENG.count("REMAINS") == 1)
    _ALL = "\n".join(getattr(P, n) for n in dir(P) if n.isupper()
                      and isinstance(getattr(P, n), str))
    # 2026-12-29: mandatory skills are references, not embedded bodies
    # (see 01e1125f766f). The canonical text lives ONCE, in SYSTEM_PROMPT.
    check("B1 mandatory-skills text lives ONCE (SYSTEM_PROMPT identity)",
          _ALL.count("THREE core skills are mandatory but not embedded") == 1
          and P.SYSTEM_PROMPT.count("THREE core skills are mandatory") == 1
          and "loaded IN FULL every turn" not in _ALL)
    check("B2 task-list canonical body lives ONCE on the TASK_POLICY side",
          P.TASK_POLICY.count("## Your task list") == 1
          and "Work ONE step at a time" in P.TASK_POLICY)
    check("B3 SYSTEM_PROMPT carries only the task-list pointer, not the body",
          P.SYSTEM_PROMPT.count(
              "- The task list: canonical rules in `## Your task list` below.") == 1
          and "Work ONE step at a time" not in P.SYSTEM_PROMPT
          and "one step at a time, evidence to close" not in P.SYSTEM_PROMPT)
    check("B4 duplicated 'Never show JSON to the user.' absent from SYSTEM_PROMPT",
          "Never show JSON to the user." not in P.SYSTEM_PROMPT)
    check("B5 'Never show JSON to the user.' lives ONCE, in CHAT_TOOL_PROMPT",
          P.CHAT_TOOL_PROMPT.count("Never show JSON to the user.") == 1
          and _ALL.count("Never show JSON to the user.") == 1)
    check("B6 code-wins/code-test dedup: 'never a rule' clause once, old line gone",
          P.RULES_POLICY.count("code -> code plus a test, never a rule") == 1
          and "CODE behaviour -> code plus a test, never rule" not in RAW)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
