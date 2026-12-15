#!/usr/bin/env python3
"""026089a4080d — operator memory store supersede and boot context block

WHY: longrun had project memory but no cross-project OPERATOR memory.
A fact told once (a preference, a standing rule) had no separate, explicit
store, no supersession, and no bounded block in the boot context.

Run: python3 tests/acceptance/026089a4080d_operator_memory_store_supersede_and_boot_context_block.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="operator-memory-")
os.environ["LONGRUN_OPERATOR_MEMORY_FILE"] = os.path.join(TMP, "operator_memory.jsonl")
os.environ["LONGRUN_DATA_DIR"] = TMP
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import operator_memory as OM  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# (4) empty store -> empty context block
check("empty store gives empty context_block", OM.context_block() == "")

# (1) add/list round-trip on the temp store
r1 = OM.add_fact("Operator prefers concise replies", source="operator:chat-2026-12-15")
check("add_fact returns id/source/created_at",
      bool(r1.get("id")) and r1.get("source") == "operator:chat-2026-12-15"
      and bool(r1.get("created_at")), r1)
check("add_fact record is active", r1.get("active") is True, r1)
facts = OM.list_facts()
check("list_facts round-trip",
      len(facts) == 1 and facts[0]["fact"] == "Operator prefers concise replies", facts)
check("get(id) round-trip", (OM.get(r1["id"]) or {}).get("fact") == r1["fact"])
check("store file is JSONL under the override path",
      os.path.isfile(os.environ["LONGRUN_OPERATOR_MEMORY_FILE"]))

# (3) empty source -> error, nothing written
try:
    OM.add_fact("should not be stored", source="  ")
    check("empty source raises", False)
except ValueError:
    check("empty source raises", True)
check("rejected fact was not stored", len(OM.list_facts(active_only=False)) == 1)

# (2) correct() supersedes: old fact leaves active list and context_block
r2 = OM.correct(r1["id"], "Operator prefers terse replies, code verbatim",
                source="operator:chat-2026-12-15")
active = OM.list_facts(active_only=True)
check("correct returns record superseding the old id", r2.get("supersedes") == r1["id"], r2)
check("old fact gone from active list",
      [f["id"] for f in active] == [r2["id"]], active)
check("old fact still in full history, inactive",
      len(OM.list_facts(active_only=False)) == 2
      and OM.get(r1["id"])["active"] is False)
block = OM.context_block()
check("context_block drops superseded fact", "concise replies" not in block, block)
check("context_block carries corrected fact", "terse replies" in block, block)

# (4) context_block format: header + bullet lines
check("context_block format is header plus bullets",
      block.startswith("Operator memory:") and "\n- " in block, repr(block))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
