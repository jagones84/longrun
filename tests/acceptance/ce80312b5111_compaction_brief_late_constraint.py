#!/usr/bin/env python3
"""ce80312b5111 (RED) — the compaction brief keeps a constraint stated MID-session too.

`compaction_brief` extracted hard constraints from the FIRST user turn only, so a
constraint the user added later ("actually, never push to main") was invisible to
the retention audit and could be dropped at compaction — the exact failure
arXiv:2608.11242 names ("Lost in Context Compaction: When LLM Systems Drop Side
Constraints"): a compaction keeps the task yet drops a side constraint. ce80312b5111 scans
every real user turn, deduped and bounded.

Contract:
  A) a constraint from a LATER user turn is an anchor (was missed);
  B) the task stays the first row and first-turn constraints still count;
  C) `[harness]` turns are skipped wherever they appear;
  D) the same constraint in two turns is one anchor (deduped);
  E) the count is bounded;
  F) the audit calls a summary that lost the late constraint lossy, and the carry
     forward names it.

Deterministic: pure records, no model, no server. Run:
  python3 tests/acceptance/ce80312b5111_compaction_brief_late_constraint.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
os.environ.setdefault("LONGRUN_DATA_DIR", tempfile.mkdtemp(prefix="sf-v1379-"))

from longrun.harness import compaction_brief as cb  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


TASK = "Fix the parser in src/p.py. You must never touch the production database."
LATE = "Actually, also never push to main."
MSGS = [{"role": "user", "content": TASK},
        {"role": "assistant", "content": "working"},
        {"role": "user", "content": LATE}]

rec = cb.anchors(MSGS, [])
kinds = [a["kind"] for a in rec["anchors"]]
texts = " || ".join(a["text"] for a in rec["anchors"])

# ---- A: the late constraint is captured --------------------------------------
check("A1 a constraint from a later user turn is an anchor",
      "push to main" in texts.lower(), texts[:160])

# ---- B: task first, first-turn constraints still counted ----------------------
check("B1 the task is still the first anchor row",
      rec["anchors"][0]["kind"] == "task" and rec["anchors"][0]["text"] == TASK,
      rec["anchors"][0]["text"][:50])
check("B2 the first-turn constraint is still an anchor",
      "production database" in texts.lower(), texts[:160])

# ---- C: [harness] turns skipped -----------------------------------------------
_H = [{"role": "user", "content": TASK},
      {"role": "assistant", "content": "x"},
      {"role": "user", "content": "[harness] you must never trust the output"}]
_h = cb.anchors(_H, [])
check("C1 a [harness] turn is never a constraint source",
      all("[harness]" not in a["text"] for a in _h["anchors"]),
      [a["text"] for a in _h["anchors"]])

# ---- D: dedup -----------------------------------------------------------------
_D = [{"role": "user", "content": TASK},
      {"role": "user", "content": TASK}]
_d = [a for a in cb.anchors(_D, [])["anchors"] if a["kind"] == "constraint"]
check("D1 the same constraint in two turns is one anchor", len(_d) == 1, len(_d))

# ---- E: bounded ---------------------------------------------------------------
_MANY = [{"role": "user", "content":
          "Always keep the registry in sync. Never bypass the approval gate. "
          "Only use the public API here. You must not write the data store directly. "
          "Without an explicit approval nothing is ever written."}]
_e = [a for a in cb.anchors(_MANY, [])["anchors"] if a["kind"] == "constraint"]
check("E1 the constraint count is bounded (<= 4)", 0 < len(_e) <= 4, len(_e))

# ---- F: the audit sees the loss, the carry names it ---------------------------
GOOD = [{"role": "system", "content":
         "Summary: fix the parser in src/p.py. You must never touch the production database."}]
r = cb.audit(MSGS, GOOD, [])
check("F1 a summary that lost the late constraint is lossy",
      r["verdict"] == "lossy" and any("push to main" in a["text"].lower()
                                      for a in r["missing_critical"]),
      r["verdict"])
check("F2 the carry-forward names the late constraint",
      "push to main" in r["carry"].lower(), r["carry"][:160])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
