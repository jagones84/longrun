#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`goal_verified` is PUBLIC and no private cross-module import remains.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""7073798fd9d4 — `goal_verified` is PUBLIC and no private cross-module import remains.

2026-12-15 (S1): `agent/agent.py` reached into `core/httpapi.py` for the
private `_goal_verified` — the single private cross-module import left in the
tree (guardrail-baseline private_imports=1, healed 2026-12-13 with the note
"Expose a public accessor to lower it"). The accessor is now public
(`httpapi.goal_verified`, same function, same verdict), the agent imports the
public name, and the ratchet drops to 0.

Covers:
  A  the public accessor exists and is importable in a FRESH interpreter, and
     an unknown session reads as not verified (False/None, never raises)
  B  the agent loop imports/calls the public name, not the private one
  C  scripts/count_private_imports.py measures 0 on this tree (the ratchet
     value in scripts/guardrail-baseline.txt)

Deterministic and offline: a subprocess with temp dirs for the import, the
real counter for the count; no model, no network, no server.
Run: python3 tests/acceptance/7073798fd9d4_goal_verified_is_public_and_no_private_cross_module_imports_remain.py
"""
import importlib.util
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-verified-public-")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A. the public accessor imports and answers in a fresh interpreter ------
_env = dict(os.environ)
_env.update({
    "PYTHONPATH": os.path.join(REPO, "src"),
    "LONGRUN_DATA_DIR": os.path.join(TMP, "data"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_OFFLINE": "1",
    "LONGRUN_OPTIMIZER": "0",
})
for _d in ("data", "cfg", "sessions"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
_probe = (
    "from longrun.core.httpapi import goal_verified\n"
    "assert callable(goal_verified)\n"
    "v = goal_verified('no-such-session')\n"
    "assert v in (False, None), v\n"
    "print('ok', v)\n"
)
_proc = subprocess.run([sys.executable, "-c", _probe], env=_env,
                       capture_output=True, text=True, timeout=120)
check("A1 httpapi.goal_verified is public, importable, unknown sid not verified",
      _proc.returncode == 0 and _proc.stdout.strip().startswith("ok"),
      (_proc.returncode, _proc.stdout, _proc.stderr[-500:]))

# ---- B. the agent uses the public name --------------------------------------
_agent = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
              encoding="utf-8").read()
check("B1 agent imports the public accessor",
      "from longrun.core.httpapi import goal_verified" in _agent)
check("B2 no private _goal_verified reach remains in agent",
      "_goal_verified" not in _agent, _agent.count("_goal_verified"))

# ---- C. the measured count is 0, matching the lowered ratchet ---------------
_spec = importlib.util.spec_from_file_location(
    "count_private_imports",
    os.path.join(REPO, "scripts", "count_private_imports.py"))
_counter = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_counter)
_n = _counter.count(REPO)
check("C1 count_private_imports == 0", _n == 0, _n)
_baseline = open(os.path.join(REPO, "scripts", "guardrail-baseline.txt"),
                 encoding="utf-8").read()
check("C2 guardrail baseline ratchet is private_imports=0",
      "\nprivate_imports=0\n" in "\n" + _baseline)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
