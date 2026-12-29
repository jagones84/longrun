#!/usr/bin/env python3
"""c0b8ad0bf8eb — the prompt must say WHERE a new instruction goes, not only that rules exist.

2026-12-05 (operator): "Matrix generica non e specifica per Longrun... devi scrivere bene
dove: Project rules sono solo del workspace, le cose generiche possono andare in Matrix o
nelle Global rules, oppure nelle memorie... deve essere chiaro quando devi aggiornare
qualcosa dove" — the agent was choosing a destination by habit, and the SAME class of
instruction could land in three different places.

The policy now names the destination for each CASE, so the choice is mechanical:

  A) the placement section exists inside RULES_POLICY (not a stray comment);
  B) it names every destination that actually exists on disk;
  C) it states the decision RULE (narrowest still correct), not just a list;
  D) it encodes the hard constraint: agent-rewritable rules cannot live in the
     Nucleous surfaces, they go to the Matrix rules dir (reread every turn);
  E) it says code belongs in code, not in a rule that will go stale;
  F) the existing rules-policy wording is INTACT (nothing was replaced);
  G) the rendered prompt really carries it.

Run: python tests/acceptance/c0b8ad0bf8eb_rule_placement_policy.py
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


PROBE = r'''
import sys, json
sys.path.insert(0, %r)
from longrun.agent.agent import RULES_POLICY
from longrun.model import prompt as P
rendered = P.render_sections()
print(json.dumps({"policy": RULES_POLICY, "rendered_has": "WHERE a new instruction goes" in (rendered or "")}))
''' % SRC
r = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=120)
check("A0 the probe ran", r.returncode == 0, (r.stderr or "").strip()[:250])
import json
try:
    o = json.loads((r.stdout or "{}").strip().splitlines()[-1])
except Exception:  # noqa: BLE001
    o = {}
pol = o.get("policy") or ""

# ---- A. the section exists ----------------------------------------------
check("A1 a placement section exists in RULES_POLICY",
      "WHERE a new instruction goes" in pol)
check("A2 it is substantial, not a heading", len(pol) > 1200, len(pol))

# ---- B. every real destination is named --------------------------------
for dest, label in ((".longrun/rules", "workspace project rules"),
                    ("Global_rules.md", "operator global rules"),
                    ("AGENTS.md", "harness default"),
                    ("memory.store", "memory"),
                    ("matrix/rules", "agent-rewritable rules")):
    check("B %s -> %s" % (label, dest), dest in pol)

# ---- C. the decision rule, not just a list -----------------------------
check("C1 it states the NARROWEST-first rule",
      "NARROWEST" in pol)
check("C2 it warns against the widest file",
      "WIDEST" in pol)
check("C3 it forbids a second disagreeing rule",
      "two rules that disagree" in pol)

# ---- D. the hard constraint -------------------------------------------
check("D1 agent-rewritable rules are routed to the Matrix dir",
      "matrix/rules" in pol)
check("D2 it marks the Matrix dir as the ONE writable layer",
      # 2026-12-29 (operator-ordered prompt halving): the "Nucleous /
      # prompt-injection" gloss was trimmed; the hard constraint survives — the
      # agent-rewritable rules are the ONE writable layer.
      "ONE writable layer" in pol)
check("D3 it says they are reread every turn",
      "every turn" in pol)

# ---- E. code is code ---------------------------------------------------
check("E1 a code behaviour is routed to code + test",
      "code plus a test" in pol)
check("E2 a rule describing code is called a stale rule",
      "stale rule" in pol)

# ---- F. the ORIGINAL policy is intact ----------------------------------
check("F1 the global/project precedence sentence survives",
      "override global ones on conflict" in pol
      and "GLOBAL rules apply to EVERY project" in pol)
check("F2 the code-wins sentence survives",
      "the CODE wins" in pol)

# ---- G. the live prompt carries it -------------------------------------
check("G1 the rendered system prompt contains the placement section",
      o.get("rendered_has") is True, o.get("rendered_has"))

print("\nv1612: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
