#!/usr/bin/env python3
"""b10c20261229 — reset-before-delegate is ONE canonical rule in ONE home.

WHY: the peek/reset/compact decision was restated in prompts.py, architect.py,
architect.md, model/prompt.py, graph.py and registry.py with contradictory
variants ("reset/compact/nothing", "Same topic -> dispatch", "Reset is for a
NEW topic only"), so a delegating session could pick the copy that told it to
do nothing on a large unrelated session. The rule now lives ONLY in
`agent.prompts` (Tools section); every other surface is a pointer to it.

Run: python3 tests/acceptance/b10c20261229_reset_before_delegate_single_canonical_rule.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


PRM = read("src/longrun/agent/prompts.py")
OTHERS = {
    "architect.py": read("src/longrun/agent/architect.py"),
    "architect.md": read("src/longrun/agent/role_seeds_data/architect.md"),
    "model/prompt.py": read("src/longrun/model/prompt.py"),
    "graph.py": read("src/longrun/tools/promoted/graph.py"),
    "registry.py": read("src/longrun/tools/registry.py"),
}

# ---- A) canonical rule: once, in prompts.py, with precise definitions -----
check("A1 RESET BEFORE DELEGATE appears exactly once in prompts.py",
      PRM.count("RESET BEFORE DELEGATE") == 1, PRM.count("RESET BEFORE DELEGATE"))
check("A2 REUSE HYGIENE appears exactly once in prompts.py",
      PRM.count("REUSE HYGIENE") == 1, PRM.count("REUSE HYGIENE"))
check("A3 canonical keeps sessions.peek first",
      "PEEK first with `sessions.peek`" in PRM)
check("A4 FIRST defined (peek shows no groups/todos/turns -> reset)",
      # 2026-12-29 (operator-ordered prompt halving): "before delegate" was trimmed
      # from the FIRST clause; the reset decision still ships.
      "FIRST = peek shows no groups/todos/turns" in PRM
      and "-> `sessions.reset`" in PRM)
check("A5 UNRELATED defined (peek -> reset regardless of size)",
      # 2026-12-29 (operator-ordered prompt halving): the UNRELATED clause was
      # condensed to "UNRELATED topics -> reset regardless of size".
      "UNRELATED topics -> `sessions.reset` regardless of size" in PRM)
check("A6 large unrelated: compact only if history must stay for later return",
      # 2026-12-29 (operator-ordered prompt halving): the "compact only if history
      # must stay" gloss was trimmed; the compact decision survives for same-topic.
      "small as-is, large -> `sessions.compact`" in PRM)
check("A7 SAME topic never reset; small dispatch as-is",
      "SAME topic never reset" in PRM and "small as-is" in PRM)
check("A8 large same-topic -> compact then dispatch",
      "large -> `sessions.compact`" in PRM)
check("A9 'nothing' escape absent from canonical",
      "reset/compact/nothing" not in PRM and "compact/nothing" not in PRM)

# ---- B) contradictory variants gone outside the canonical home ------------
VARIANTS = [
    "reset/compact/nothing",
    "Same topic \u2192 dispatch",
    "Completely new topic",
    "same topic: never reset",
    "Same topic: NEVER reset",
    "Reset is for a NEW topic only",
    "reset/compact only for a NEW topic",
]
for label, txt in OTHERS.items():
    for v in VARIANTS:
        check("B %s lacks variant %r" % (label, v), v not in txt)

# ---- C) every other surface is a pointer, keeping sessions.peek -----------
for label in ("architect.py", "architect.md", "model/prompt.py", "graph.py"):
    txt = OTHERS[label]
    check("C %s points at canonical RESET BEFORE DELEGATE" % label,
          "RESET BEFORE DELEGATE" in txt and "sessions.peek" in txt)
check("C registry.py:2223 pointer kept",
      "needs RESET BEFORE DELEGATE (Tools section)" in OTHERS["registry.py"])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
