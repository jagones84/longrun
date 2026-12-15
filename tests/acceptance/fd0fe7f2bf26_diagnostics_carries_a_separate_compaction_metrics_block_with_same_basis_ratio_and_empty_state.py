#!/usr/bin/env python3
"""fd0fe7f2bf26 — diagnostics carries a separate compaction metrics block

WHY: `/api/diagnostics` (diagnostics.collect) returned ONLY an issue list.
Compaction quality (anchors lost, carry-forward repairs, real shrink ratio)
was invisible: the brief ledger (`<sid>.compactions.jsonl`, stores.py) and the
per-session `compaction` record existed but nothing aggregated them. Measured
at the base commit: 39 session files, 0 with a compaction record and 0
ledgers in the live store — so the empty state must read as honest zeros /
null rates, never a fabricated 0% or 100%.

The ratio trap this pins: `compact_session` stats carry BOTH a transcript-only
pair (`input_tokens`/`tokens_after`) and a prompt-basis pair
(`tokens_before` = prompt_tokens_before, session record `tokens_after` =
prompt_tokens_after, system prompt included on both sides). A ratio mixing
bases (e.g. transcript-after over prompt-before) understates the shrink by
exactly the system prompt. The metrics block must use ONE basis — the session
record pair, both prompt-basis — and say so.

Run: python3 tests/acceptance/fd0fe7f2bf26_diagnostics_carries_a_separate_compaction_metrics_block_with_same_basis_ratio_and_empty_state.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="lr-compact-metrics-")


def _write(name, text):
    with open(os.path.join(TMP, name), "w", encoding="utf-8") as f:
        f.write(text)


# Session A: one compaction record (prompt-basis pair 10000 -> 4000).
_write("sessA.json", json.dumps({
    "id": "sessA",
    "compaction": {"origin": "auto", "tokens_before": 10000,
                   "tokens_after": 4000, "shrank": True,
                   "system_tokens": 15000, "ts": 100.0}}))
# Session B: second record (20000 -> 5000); totals 30000 -> 9000, ratio 0.3.
_write("sessB.json", json.dumps({
    "id": "sessB",
    "compaction": {"origin": "manual", "tokens_before": 20000,
                   "tokens_after": 5000, "shrank": True, "ts": 200.0}}))
# Session C: never compacted — must not enter the ratio.
_write("sessC.json", json.dumps({"id": "sessC", "messages": []}))
# Ledger for A: 2 events. Event 1: 4 anchors, 3 retained, 1 critical missing
# WITH a carry block (repair offered). Event 2: 2 anchors, 2 retained.
_write("sessA.compactions.jsonl", "\n".join([
    json.dumps({"ts": 90.0, "verdict": "lossy", "anchors": 4, "retained": 3,
                "missing": [{"kind": "task", "critical": True}],
                "missing_critical": [{"kind": "task", "critical": True}],
                "carry": "[harness] carry-forward ..."}),
    json.dumps({"ts": 95.0, "verdict": "complete", "anchors": 2, "retained": 2,
                "missing": [], "missing_critical": [], "carry": ""}),
    "{not json — a corrupt line must be skipped, not fatal}",
]) + "\n")

m = diagnostics.compaction_metrics(sessions_dir=TMP)
check("M1 events counted from the brief ledger", m["events"] == 2, m)
check("M2 sessions scanned / with ledger / with record",
      m["sessions_total"] == 3 and m["sessions_with_ledger"] == 1
      and m["sessions_with_compaction_record"] == 2, m)
check("M3 anchors lost = total - retained",
      m["anchors_total"] == 6 and m["anchors_retained"] == 5
      and m["anchors_lost"] == 1, m)
check("M4 anchor retention rate on the ledger basis",
      m["anchor_retention_rate"] == round(5 / 6, 4), m)
check("M5 carry-forward: 1 event lost anchors, 1 carried a repair block",
      m["events_with_missing_anchors"] == 1
      and m["carry_forward_repairs"] == 1
      and m["carry_forward_repair_rate"] == 1.0, m)
check("M6 ratio on ONE basis (prompt pair): 9000/30000 = 0.3",
      m["tokens_before"] == 30000 and m["tokens_after"] == 9000
      and m["prompt_ratio_after_before"] == 0.3
      and m["ratio_basis"] == "prompt_tokens (system + turn context + transcript, both sides)", m)
check("M7 last compaction ts is the newest record ts", m["last_compaction_ts"] == 200.0, m)
check("M8 corrupt ledger lines counted, not fatal", m["corrupt_ledger_lines"] == 1, m)

# Empty store: honest zeros, null rates, explicit note.
EMPTY = tempfile.mkdtemp(prefix="lr-compact-metrics-empty-")
e = diagnostics.compaction_metrics(sessions_dir=EMPTY)
check("E1 empty store: zero events and sessions",
      e["events"] == 0 and e["sessions_total"] == 0, e)
check("E2 empty store: rates are null, never fabricated",
      e["anchor_retention_rate"] is None
      and e["carry_forward_repair_rate"] is None
      and e["prompt_ratio_after_before"] is None, e)
check("E3 empty store says so", "no compactions recorded" in str(e.get("note") or ""), e)

# collect() carries the block SEPARATELY from the issue list.
rep = diagnostics.collect()
check("C1 collect() has a metrics.compaction block beside issues/summary",
      isinstance(rep.get("metrics"), dict)
      and isinstance(rep["metrics"].get("compaction"), dict)
      and isinstance(rep.get("issues"), list)
      and "events" in rep["metrics"]["compaction"], list(rep.keys()))


# Type ratchet for this file (added with the mypy-red fix, 2026-12-15): the
# metrics block must not ADD mypy errors to diagnostics.py. At HEAD 795a1390
# the file carried 56 errors, 51 of them from compaction_metrics (the
# unannotated heterogeneous `out` literal inferred str|int|None, plus the
# sessions_dir join narrowing); the other 5 pre-date the block (137, 254,
# 559, 663, 1507). This check is RED at that HEAD and GREEN after the fix.
import shutil  # noqa: E402
import subprocess  # noqa: E402

_mypy = os.path.join(REPO, ".venv", "bin", "mypy")
if not os.path.exists(_mypy):
    _mypy = shutil.which("mypy") or ""
if _mypy:
    _r = subprocess.run(
        [_mypy, "src/longrun/core/diagnostics.py",
         "--ignore-missing-imports", "--follow-imports=silent",
         "--no-error-summary", "--no-incremental"],
        cwd=REPO, capture_output=True, text=True)
    _n = _r.stdout.count("error:")
    check("T1 diagnostics.py mypy errors stay at the pre-block count (<= 5)",
          _n <= 5, _n)
else:
    print("SKIP T1 (mypy not installed)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
