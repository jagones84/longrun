#!/usr/bin/env python3
"""b23c45d67e89 (AUTO-SCHEDULED 2026-12-12 WT): compaction cache-invalidation + tool-result clearing.

Source: docs/RESEARCH-frontier-harnesses-2026-12-11.md §7 (Zylos KV-cache bug,
Anthropic context editing, CompAct-Bench). Tests harness/compaction_cache.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import compaction_cache  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


rec = compaction_cache.invalidation_record("b-42", run_id="r-1")
check("1a invalidation record carries boundary",
      rec.get("drop_prefixes_through") == "b-42", str(rec.get("drop_prefixes_through")))
check("1b invalidation record carries run",
      rec.get("run_id") == "r-1")

msgs = [
    {"role": "user", "content": "fix the crash"},
    {"role": "tool", "tool_name": "shell", "status": "ok", "content": "x" * 5000},
    {"role": "tool", "tool_name": "read", "status": "ok", "content": "short"},
]
out = compaction_cache.clear_tool_results(msgs, max_bytes=2000)
check("2a one bulky tool result cleared", out.get("cleared") == 1, str(out.get("cleared")))
check("2b user turn untouched",
      out["messages"][0].get("content") == "fix the crash")
check("2c tombstone keeps tool name + status",
      "shell" in out["messages"][1].get("content", "") and "ok" in out["messages"][1].get("content", ""),
      out["messages"][1].get("content", "")[:80])
check("2d small tool result kept",
      out["messages"][2].get("content") == "short")
check("2e saved bytes positive", out.get("saved_bytes", 0) > 0, str(out.get("saved_bytes")))
check("3a inputs not mutated", msgs[1].get("content") == "x" * 5000)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
