#!/usr/bin/env python3
"""cd5d234fda6d — frontier-design fixes: one source for the compaction cap, and a bounded worker fan-out.

Two defects found by a live design audit (2026-12-03), each fixed here:

  F1  `context_engine.COMBINED_SUMMARY_MAX_CHARS` was a HARD-CODED `6000` that
      mirrored only the SHIPPED default of `summarizer.output_max_chars`; a raised
      cap (`compaction.local.yaml: output_max_chars: 20000`, measured live) was
      silently IGNORED, so every compaction truncated the carried summary to 6000
      and the operator lost the context they asked to keep. The cap now reads the
      ONE source — the summarizer's own effective output bound.

  F2  `config/jobs.yaml` shipped `max_parallel_subjobs: 0` (unlimited) while the
      code comment recommends ~4 "so a wide job cannot thrash the router" on a
      single-GPU host. The shipped default is now 4 (0 stays available as an
      explicit opt-in).

Contract:
  A) `combined_summary_cap()` == `rllm.SUMMARIZER_OUTPUT_CHARS` (one source);
  B) the legacy name `COMBINED_SUMMARY_MAX_CHARS` is DYNAMIC (follows a policy
     override), never a frozen literal;
  C) `compact()` prunes the combined body to the EFFECTIVE cap, not a literal;
  D) the worker fan-out default is bounded (config + code agree at 4).

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/cd5d234fda6d_compaction_cap_and_fanout.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.model import context_engine as CE  # noqa: E402
from longrun.model import rllm  # noqa: E402
from longrun.orchestrate import jobs as JOBS  # noqa: E402

CHECKS, FAILED = [], []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


# ── A · one source of truth ─────────────────────────────────────────────────
check("A1 the cap IS the summarizer's effective output bound",
      CE.combined_summary_cap() == int(rllm.SUMMARIZER_OUTPUT_CHARS),
      "cap=%s bound=%s" % (CE.combined_summary_cap(), rllm.SUMMARIZER_OUTPUT_CHARS))
check("A2 the legacy module name resolves to the same value (no frozen literal)",
      CE.COMBINED_SUMMARY_MAX_CHARS == CE.combined_summary_cap(),
      "%s vs %s" % (CE.COMBINED_SUMMARY_MAX_CHARS, CE.combined_summary_cap()))

# ── B · the cap follows the live policy (a raised cap is honoured) ───────────
try:
    rllm.set_policy_override(summarizer={"output_max_chars": 12345})
    check("B1 a raised output_max_chars moves the cap (config is honoured)",
          CE.combined_summary_cap() == 12345 and CE.COMBINED_SUMMARY_MAX_CHARS == 12345,
          "cap=%s" % CE.combined_summary_cap())

    # ── C · compact() prunes to the EFFECTIVE cap ────────────────────────────
    prev = {"role": "system", "content": CE.SUMMARY_PREFIX + "H" + "P" * 9000}
    out, _st = CE.compact([prev,
                           {"role": "user", "content": "fresh turn"},
                           {"role": "user", "content": "keep me"}],
                          50, keep_recent=1,
                          summarizer=lambda fresh: "NEW" + "x" * 200, force=True)
    body = (out[0].get("content") or "")
    check("C1 the combined body is pruned to the overridden cap, not 6000",
          len(body) <= len(CE.SUMMARY_PREFIX) + 12345 and "NEW" in body,
          "len=%d cap=%d" % (len(body), CE.combined_summary_cap()))
    check("C2 a >6000-char carried body survives a cap of 12345 (the old literal truncated it)",
          len(body) > 6000, "len=%d" % len(body))
finally:
    rllm.clear_policy_override()

check("D0 clearing the override returns the shipped cap",
      CE.combined_summary_cap() == int(rllm.SUMMARIZER_OUTPUT_CHARS),
      "cap=%s" % CE.combined_summary_cap())

# ── E · the worker fan-out default is bounded (F2) ──────────────────────────
_yaml = open(os.path.join(REPO, "config", "jobs.yaml"), encoding="utf-8").read()
_m = re.search(r"max_parallel_subjobs:\s*(\d+)", _yaml)
_shipped = int(_m.group(1)) if _m else None
check("E1 the shipped jobs.yaml bounds the fan-out (>=1)", _shipped is not None and _shipped >= 1,
      "shipped=%s" % _shipped)
check("E2 the code default agrees with the shipped value",
      JOBS._JOBS_DEFAULTS.get("max_parallel_subjobs") == _shipped,
      "code=%s shipped=%s" % (JOBS._JOBS_DEFAULTS.get("max_parallel_subjobs"), _shipped))
check("E3 jobs.config() reports the bounded default",
      JOBS.config().get("max_parallel_subjobs") == _shipped,
      "eff=%s" % JOBS.config().get("max_parallel_subjobs"))

print("---")
ok = sum(1 for c in CHECKS if c not in FAILED)
print("%d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
