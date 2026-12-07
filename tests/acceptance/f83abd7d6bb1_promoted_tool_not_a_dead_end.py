#!/usr/bin/env python3
"""f83abd7d6bb1 — testing/promoting a tool ALREADY promoted into the Nucleous is not a dead end.

Live 2026-12-03: `matrix.test target:"tool:skilltemp"` ran a script that does
`from Matrix.tools import skilltemp` — but promotion is ONE-WAY: it copies the tool
into `src/longrun/tools/promoted/` and DELETES the Matrix copy. So the test could
only raise `ImportError: cannot import name 'skilltemp' from 'Matrix.tools'`, the
model retried, and `matrix.promote_to_nucleous` answered PROMOTE_UNVERIFIED. Both
now name the real state instead.

  A  verify_target on an already-promoted tool says ALREADY promoted (not "not found")
  B  run_test(target="tool:X") returns early, already_promoted, no subprocess
  C  a tool still IN Matrix is unaffected (normal verify path)
  D  a name that is NOWHERE is still "not found" (no false positive)

Deterministic: a temp repo_root fixture, no model, no network, no subprocess.
Run: python3 tests/acceptance/f83abd7d6bb1_promoted_tool_not_a_dead_end.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import matrix as M              # noqa: E402
from longrun.tools import matrix_guard as MG      # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _root():
    """A temp repo root with a PROMOTED tool `demo` and the Matrix layout."""
    d = tempfile.mkdtemp(prefix="sf-v1503-")
    pdir = os.path.join(d, "src", "longrun", "tools", "promoted")
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "demo.py"), "w", encoding="utf-8") as f:
        f.write("def execute(*a, **k):\n    return {'ok': True}\n")
    MG.ensure_layout(d)
    return d


# ---- A: verify_target names the promoted copy -------------------------------
r = _root()
v = M.verify_target("tool", "demo", repo_root=r)
check("A1 verify_target reports already_promoted", v.get("already_promoted") is True, v)
check("A2 it names the promoted path",
      "already promoted" in str(v.get("error") or "").lower()
      and "tools/promoted/demo.py" in str(v.get("error") or ""), v.get("error"))
check("A3 it is NOT the old 'not found'",
      "not found" not in str(v.get("error") or "").lower())

# ---- B: run_test returns early, no subprocess -------------------------------
b = M.run_test(target="tool:demo", repo_root=r)
check("B1 run_test reports already_promoted", b.get("already_promoted") is True, b)
check("B2 no script ran (exit 1, no stdout) and no deny-style error leaked",
      b.get("exit_code") == 1 and not str(b.get("stdout") or "").strip()
      and "ImportError" not in str(b.get("error") or ""), b)

# ---- C: a tool still IN Matrix is a NORMAL target ---------------------------
c = _root()
mdir = os.path.join(c, "src", "Matrix", "tools")
os.makedirs(mdir, exist_ok=True)
with open(os.path.join(mdir, "live.py"), "w", encoding="utf-8") as f:
    f.write("TOOL_SCHEMAS = {'live.hi': {'description': 'x', 'parameters': {}}}\n"
            "def execute(args=None, run_id=None, subtool=None):\n    return {'ok': True}\n")
vc = M.verify_target("tool", "live", repo_root=c)
check("C1 a Matrix-resident tool is not flagged already-promoted",
      vc.get("already_promoted") is not True, vc)
check("C2 and it reaches the normal verdict (not tested yet), not 'not found'",
      "PROMOTE_UNVERIFIED" in str(vc.get("error") or ""), vc.get("error"))

# ---- D: a name that is NOWHERE is still 'not found' ------------------------
d = _root()
vv = M.verify_target("tool", "ghost", repo_root=d)
check("D1 an unknown tool is NOT a false 'already promoted'",
      vv.get("already_promoted") is not True and vv.get("ok") is False, vv)

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
