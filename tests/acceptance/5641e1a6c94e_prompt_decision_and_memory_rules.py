#!/usr/bin/env python3
"""5641e1a6c94e — two prompt rules that were missing, each in its ONE owning section.

Live source 2026-12-04 (Research archive `S-2026-12-04-002`, *7 AI Skills You Actually
Need*, IBM Technology): two of the seven durable skills had no instruction behind
them in Longrun.

  * **Judgment under ambiguity** — a model asked to CHOOSE maps the trade-offs and
    then endorses BOTH sides ("agreeable is what it was trained to be"), instead of
    giving the one recommendation the user came for. The honesty contract now names
    a third closing shape, DECISION (`d9c3df5d1a72` stays green: RESULT and BLOCKED are
    untouched).
  * **Memory** — the store must keep what cannot be re-found (a fact, a preference,
    a decision and its reason) and keep a REFERENCE for data that lives in a file,
    sheet, database or page, never a copy that goes stale.

A — the honesty section carries DECISION and still carries RESULT/BLOCKED
B — the memory section carries the reference-not-a-copy rule
C — each rule is rendered exactly ONCE in the assembled system prompt (no second truth)
D — the memory rule is NOT duplicated into the `memory.store` tool description

Deterministic, offline.
Run: python3 tests/acceptance/5641e1a6c94e_prompt_decision_and_memory_rules.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1521-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("cfg", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402
from longrun.model import prompt                # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


HON = server.HONESTY_POLICY or ""
MEM = server.MEMORY_POLICY or ""
HON_LOW = HON.lower()
MEM_LOW = MEM.lower()

# ---- A. DECISION joins the honesty contract --------------------------------
check("A1 the contract counts three shapes", "one of three shapes" in HON_LOW)
check("A2 DECISION is named as a shape", "**decision**" in HON_LOW)
check("A3 it demands ONE recommendation", "one recommendation" in HON_LOW)
check("A4 it names the failure mode (endorsing both sides)",
      "both valid" in HON_LOW and "agreeable is not honest" in HON_LOW)
check("A5 what to do when the evidence cannot separate them",
      "safer side" in HON_LOW)
check("A6 RESULT and BLOCKED are still there (no regression)",
      "**result**" in HON_LOW and "**blocked**" in HON_LOW)

# ---- B. the memory rule ---------------------------------------------------
check("B1 the store keeps only what cannot be re-found",
      "cannot be re-found" in MEM_LOW)
check("B2 it prefers a reference over a copy", "reference" in MEM_LOW
      and "never a copy" in MEM_LOW)
check("B3 the anti-ephemeral and no-secret rules survive",
      "never store ephemeral" in MEM_LOW and "never store secrets" in MEM_LOW)

# ---- C. each rule appears exactly once in the assembled prompt ------------
_rendered = prompt.render_sections(None, None, None)
check("C1 the DECISION shape is in the assembled prompt",
      "**DECISION**" in _rendered or "**DECISION**".lower() in _rendered.lower())
check("C2 the honesty block still appears exactly once",
      _rendered.count("## Honest reporting") == 1,
      str(_rendered.count("## Honest reporting")))
check("C3 the reference-not-a-copy sentence appears exactly once",
      _rendered.count("cannot be re-found") == 1,
      str(_rendered.count("cannot be re-found")))

# ---- D. the tool description is not a second copy of the policy -----------
from longrun.tools import registry as REG       # noqa: E402
_desc = str((REG.TOOL_SCHEMAS.get("memory.store") or {}).get("description") or "")
check("D1 memory.store does not repeat the policy sentence",
      "cannot be re-found" not in _desc.lower(), _desc[:200])

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
