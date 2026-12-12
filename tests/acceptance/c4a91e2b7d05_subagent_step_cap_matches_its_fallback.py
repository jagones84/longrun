#!/usr/bin/env python3
"""c4a91e2b7d05 — the subagent step cap is ONE number in TWO homes that must agree.

MEASURED 2026-12-12: four children in this session died the same way —
`sub_531f8882f4`, `sub_bb1a8437a3`, `sub_8d3b473c14` all carried
`model: deepseek:deepseek-flash`, `status: done`, `error: subagent truncated:
termination=max_steps`, `steps: 33`. The model and the key were fine (a live ping on
`deepseek:deepseek-flash` answered HTTP 200); the STEP BUDGET was the wall, and a
multi-file fix needs more than 32 steps.

Contract pinned here — the file is the source of truth and the code default is its
fallback, so the two can never drift again:
  A `config/subagents.yaml` ships a max_steps high enough for a multi-file fix;
  B `DEFAULT_CFG['max_steps']` carries the SAME number (a lower fallback silently
    re-imposes the old wall on a broken or missing config file);
  C the loader really returns the file's value when the file exists.

Deterministic and offline: reads the shipped files, imports the module, no service.
Run: python3 tests/acceptance/c4a91e2b7d05_subagent_step_cap_matches_its_fallback.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


CFG = os.path.join(REPO, "config", "subagents.yaml")
text = open(CFG, encoding="utf-8").read()

# ---- A. the shipped file ----------------------------------------------------
m = re.search(r"^max_steps:\s*(\d+)\s*$", text, re.MULTILINE)
check("A1 the shipped config declares max_steps", m is not None)
file_val = int(m.group(1)) if m else -1
check("A2 a multi-file fix budget (>= 64), not the old 32", file_val >= 64, file_val)

# ---- B. the code fallback --------------------------------------------------
from longrun.agent import subagent as SA
fallback = int(SA.DEFAULT_CFG.get("max_steps", -1))
check("B1 DEFAULT_CFG carries the same number as the file",
      fallback == file_val, "file=%s fallback=%s" % (file_val, fallback))

# ---- C. the loader returns the file's value --------------------------------
loaded = int(SA.load_cfg().get("max_steps", -1))
check("C1 the loader returns the file's max_steps", loaded == file_val,
      "loaded=%s file=%s" % (loaded, file_val))

# ---- D. the truncation is still REPORTED (not silently swallowed) ----------
try:
    v = SA._verdict({"status": "done", "termination": "max_steps"})
except Exception as e:  # noqa: BLE001
    v = (False, str(e))
_ok, _why = (v if isinstance(v, tuple) and len(v) == 2
             else (v.get("ok", True), v.get("error")) if isinstance(v, dict) else (True, v))
check("D1 a max_steps truncation is still a NOT-ok verdict with its cause",
      _ok is False and "max_steps" in str(_why or ""), v)

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
