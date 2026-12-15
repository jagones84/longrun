#!/usr/bin/env python3
"""e0eb6af1553e — the subagent STEP cap is 10000 in the shipped config AND the code,
and every companion that must follow it really follows it.

Operator (2026-12-15): "max turns 1000 far too small, I want 10000" (the 2026-12-14
raise to 1000 — "max turns 64 far too small, I want 1000" — still cut a long child).
Raising the knob is not enough — the persisted-trace slice and the wait ceiling were
pinned to the old 64 budget, so a longer child would have had its later steps silently
dropped from the WebUI replay and been guillotined by a 40-minute wait. This pins the
whole set:

  A  `config/subagents.yaml` ships `max_steps: 10000`
  B  `subagent.DEFAULT_CFG['max_steps']` carries the SAME number (the parity test
     c7ad83796ee2 checks equality; this one checks the ACTUAL value is 10000)
  C  the loader returns 10000 with no operator overlay in the way
  D  `subagent._trace_slice()` no longer caps at a literal 64 — its default follows
     `default_steps()`, so a long child's trace survives persistence
  E  the wait ceiling was raised with it: `config/tools.yaml` context.subagent_wait_secs
     and `model.context_limits.DEFAULTS` agree and are large enough for a 10000-step child

Deterministic and offline: reads the shipped files, imports the module, no service.
Run: python3 tests/acceptance/e0eb6af1553e_subagent_default_max_steps_is_10000_in_shipped_config_and_code.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-e0eb-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
# No operator overlay in the way: the shipped file's value must be what we read.
os.environ["LONGRUN_SUBAGENTS_OVERLAY"] = os.path.join(TMP, "subagents.overlay.yaml")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:200]) if detail and not ok else ""))


WANT = 10000

# ---- A. the shipped config --------------------------------------------------
CFG = os.path.join(REPO, "config", "subagents.yaml")
text = open(CFG, encoding="utf-8").read()
m = re.search(r"^max_steps:\s*(\d+)\s*$", text, re.MULTILINE)
check("A1 the shipped config declares max_steps", m is not None)
file_val = int(m.group(1)) if m else -1
check("A2 the shipped max_steps is 10000", file_val == WANT, file_val)

# ---- B. the code fallback ---------------------------------------------------
from longrun.agent import subagent as SA  # noqa: E402

fallback = int(SA.DEFAULT_CFG.get("max_steps", -1))
check("B1 DEFAULT_CFG carries 10000 too", fallback == WANT, fallback)

# ---- C. the loader returns it ----------------------------------------------
loaded = int(SA.load_cfg().get("max_steps", -1))
check("C1 load_cfg() returns 10000", loaded == WANT, loaded)
check("C2 default_steps() is the ONE reader and returns 10000",
      int(SA.default_steps()) == WANT, SA.default_steps())

# ---- D. the trace slice follows the budget (not a literal 64) ---------------
entries = [{"action": "tool", "tool": "fs.read", "i": n, "thought": "x"}
           for n in range(WANT + 500)]
sliced = SA._trace_slice(entries)
check("D1 the trace slice keeps more than the old 64-step bound",
      len(sliced) > 64, len(sliced))
check("D2 the trace slice keeps exactly the step budget (%d)" % WANT,
      len(sliced) == WANT, len(sliced))

# ---- E. the wait ceiling was raised with the budget -------------------------
TOOLS = os.path.join(REPO, "config", "tools.yaml")
ttext = open(TOOLS, encoding="utf-8").read()
wm = re.search(r"^\s*subagent_wait_secs:\s*(\d+)\s*$", ttext, re.MULTILINE)
check("E1 config/tools.yaml declares context.subagent_wait_secs", wm is not None)
wait_file = int(wm.group(1)) if wm else -1
check("E2 the shipped wait ceiling is well above the old 2400 s",
      wait_file >= 7200, wait_file)

from longrun.model import context_limits as CL  # noqa: E402

check("E3 context_limits.DEFAULTS agrees with the shipped wait",
      int(CL.DEFAULTS.get("subagent_wait_secs", -1)) == wait_file,
      CL.DEFAULTS.get("subagent_wait_secs"))
check("E4 the resolver returns the shipped wait (config-first, no drift)",
      int(CL.get("subagent_wait_secs")) == wait_file,
      CL.get("subagent_wait_secs"))

# ---- F. the PER-RUN budget, raised with it (2026-12-14, same operator session) --
# "Max per run 24 no! more!" — the row bounds LIVE children per parent run (a slot
# frees on child end, `7d41d9ed1f89` 3a), so it is a refusal threshold, not a
# concurrency raise. Shipped file + code fallback must agree (`c7ad83796ee2`).
WANT_PER_RUN = 200
_prm = re.search(r"^max_per_run:\s*(\d+)\s*$", text, re.MULTILINE)
check("F1 the shipped config declares max_per_run", _prm is not None)
per_run_file = int(_prm.group(1)) if _prm else -1
check("F2 the shipped max_per_run is the operator's floor (%d)" % WANT_PER_RUN,
      per_run_file >= WANT_PER_RUN, per_run_file)
check("F3 DEFAULT_CFG carries the same per-run budget",
      int(SA.DEFAULT_CFG.get("max_per_run", -1)) == per_run_file,
      SA.DEFAULT_CFG.get("max_per_run"))
check("F4 load_cfg() returns it (no stale fallback literal in the way)",
      int(SA.load_cfg().get("max_per_run", -1)) == per_run_file,
      SA.load_cfg().get("max_per_run"))
check("F5 the spawn guard reads the configured row, not a hardcoded 24",
      'load_cfg().get("max_per_run", 24)' not in open(
          os.path.join(REPO, "src", "longrun", "agent", "subagent.py"),
          encoding="utf-8").read())

_BAD = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _BAD, len(RESULTS),
                                  "" if not _BAD else " — FAILED"))
sys.exit(1 if _BAD else 0)
