#!/usr/bin/env python3
"""2c7ca7241c71 — a batched subagent honours the configured max_steps instead of a hardcoded 32

WHY: `session_jobs._steps` carried a SECOND copy of the child step budget as a
literal `32`, while `config/subagents.yaml` ships the value and
`subagent.DEFAULT_CFG` agrees with it. `subagent.default_steps()` returned the
configured value and every batched child (a batch runs as a Session Job) was still
cut at 32 — two coder children died `stopped at max_steps=32` mid-work, leaving
dirty trees. The budget has ONE home: the config. `_steps(None)` must therefore
equal `subagent.default_steps()`, and an EXPLICIT per-job value still wins.

2026-12-14 (operator: "subagent max turns 64 is too small, increase to 1000"): the
shipped value moved 64 -> 1000, so this pin no longer hardcodes a literal — it
reads the config and asserts the code AGREES with it (the actual one-home contract)
plus the operator's 1000 floor.

Run: python3 tests/acceptance/2c7ca7241c71_a_batched_subagent_honours_the_configured_max_steps_instead_of_a_hardcoded_32.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

# Sandbox the stores BEFORE importing anything from longrun (the module-level
# constants are bound at import time).
TMP = tempfile.mkdtemp(prefix="sf-steps-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# core/server.py imports the prompt constants out of agent.py, so import it first.
from longrun.core import server as _server  # noqa: E402,F401
from longrun.agent import session_jobs as SJ  # noqa: E402
from longrun.agent import subagent as SUB  # noqa: E402

CFG = SUB.default_steps()

# The shipped config is the ONE home: read it, never hardcode the number here.
with open(os.path.join(REPO, "config", "subagents.yaml"), encoding="utf-8") as _f:
    _cfg_txt = _f.read()
_m = re.search(r"^max_steps:\s*(\d+)", _cfg_txt, re.M)
SHIPPED = int(_m.group(1)) if _m else None

check("A1 the configured child budget IS the shipped config value (ONE home)",
      SHIPPED is not None and CFG == SHIPPED, (CFG, SHIPPED))
check("A1b the operator's floor: a child gets at least 1000 steps",
      CFG >= 1000, CFG)
check("A2 a subjob with no max_steps gets the configured budget",
      SJ._steps(None) == CFG, (SJ._steps(None), CFG))
check("A3 an empty/garbage max_steps gets the configured budget",
      SJ._steps("") == CFG, (SJ._steps(""), CFG))
check("A4 an explicit per-job override still wins",
      SJ._steps(7) == 7, SJ._steps(7))
check("A5 the old hardcoded 32 cap is GONE (regression pin)",
      SJ._steps(None) > 32, SJ._steps(None))
check("A6 an explicit override is not clamped at 32 either",
      SJ._steps(40) == 40, SJ._steps(40))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
