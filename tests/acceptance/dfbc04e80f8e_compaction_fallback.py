#!/usr/bin/env python3
"""dfbc04e80f8e (RED) — the stdlib-only compaction-policy reader must parse the SHIPPED file.

Source: arXiv:2611.03223 (2026-11-02, "Do Agents Still Follow the Rules?
Benchmarking Rule Compliance under Agent Context Compaction") — a compaction
summary MUST carry the operating rules/constraints, or the later turns violate
them (the paper measures ~2x violations even when the rule survives). Longrun
keeps ONE owner of the summarizer instruction, `config/compaction.yaml`, and it
explicitly KEEPS "explicit commitments, promises and constraints the user stated
… never drop these".

Longrun advertises a stdlib-only core (`requirements.txt`; `AGENTS.md`
"Stdlib-only Python agent harness"), so `compaction_config._fallback_yaml` is the
designed reader when PyYAML is absent — but it mis-parses THIS file shape:
  * the `instruction: |` block scalar is stored as the literal string "|";
  * the 2-space root scalars (`trigger_pct`/`keep_recent`) are read as empty
    SECTIONS, so both thresholds vanish.
A fallback install then serves a garbage summarizer instruction ("|") and drops
the thresholds — every compaction corrupts the transcript it was meant to shrink.

This pins `_fallback_yaml` against the REAL file, in PARITY with PyYAML.
Deterministic: no model, no network.
Run: python3 tests/acceptance/dfbc04e80f8e_compaction_fallback.py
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

from longrun.model import compaction_config as cc  # noqa: E402

try:
    import yaml as _yaml  # noqa: E402
except ImportError:  # pragma: no cover
    _yaml = None

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


PATH = cc.path()
POL = (cc._fallback_yaml(PATH) or {}).get("compaction") or {}
SUMM = POL.get("summarizer") or {}
INSTR = SUMM.get("instruction")

# A — the fallback parses the shipped file the way the real loader needs.
check("A1 fallback reads trigger_pct=70 (was dropped as a section)",
      POL.get("trigger_pct") == 70, "got %r" % (POL.get("trigger_pct"),))
check("A2 fallback reads keep_recent=4 (was dropped as a section)",
      POL.get("keep_recent") == 4, "got %r" % (POL.get("keep_recent"),))
check("A3 fallback reads target_pct=30 and overflow_note=True",
      POL.get("target_pct") == 30 and POL.get("overflow_note") is True,
      "target=%r overflow=%r" % (POL.get("target_pct"), POL.get("overflow_note")))
check("A4 fallback reads the summarizer scalars",
      SUMM.get("mode") == "llm" and SUMM.get("input_max_chars") == 40000
      and SUMM.get("output_max_chars") == 6000 and SUMM.get("max_parts") == 24,
      "summ=%s" % {k: SUMM.get(k) for k in ("mode", "input_max_chars",
                                            "output_max_chars", "max_parts")})
check("A5 the `|` block scalar is real prose, not the string '|'",
      isinstance(INSTR, str) and len(INSTR) > 200 and INSTR.strip() != "|",
      "len=%s head=%r" % (len(INSTR) if isinstance(INSTR, str) else None,
                          (INSTR or "")[:40]))
check("A6 the instruction KEEPS the user's commitments clause",
      # 2026-12-13: reworded to "keep their preferences and any commitment they
      # stated" (the clause survives, the exact wording changed).
      isinstance(INSTR, str) and "commitment" in INSTR,
      "has-clause=%s" % ("commitment" in (INSTR or "")))

# B — PARITY: the fallback must equal PyYAML on the SAME bytes (the real proof).
if _yaml is not None:
    with open(PATH, encoding="utf-8") as f:
        _real = (_yaml.safe_load(f) or {}).get("compaction") or {}
    check("B1 fallback POLICY == PyYAML policy for the shipped file",
          POL == _real,
          "keys fb=%s / real=%s" % (sorted(POL), sorted(_real)))
else:  # pragma: no cover — this host has PyYAML
    check("B1 parity with PyYAML (skipped: no PyYAML here)", True, "n/a")

# C — the designed StdLib-only path (yaml is None) serves the SAME policy.
_saved = cc.yaml
try:
    cc.yaml = None
    cc.reset_cache()
    live = cc._read_file(PATH)
    check("C1 _read_file without PyYAML keeps trigger_pct=70",
          (live.get("trigger_pct") == 70), "got %r" % (live.get("trigger_pct"),))
    _i = (live.get("summarizer") or {}).get("instruction")
    check("C2 _read_file without PyYAML keeps the real instruction (not '|')",
          isinstance(_i, str) and len(_i) > 200 and "commitment" in _i,
          "len=%s" % (len(_i) if isinstance(_i, str) else None))
finally:
    cc.yaml = _saved
    cc.reset_cache()

passed = sum(1 for r in results if r)
print("\nv1360: %d/%d" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
