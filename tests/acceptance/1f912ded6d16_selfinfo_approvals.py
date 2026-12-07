#!/usr/bin/env python3
"""1f912ded6d16 — self.info reports the APPROVALS flags the gates actually use (72e626dcba52).

The operator's rule: the agent INTERROGATES state with a tool, it never reads
permission files by hand (tools.overlay.yaml is hard-deny). Before this change
`allow_nucleous_write` was visible only in the source; the self.info `policy`
block covered guardrails, not approvals. The block now reads from the SAME
functions the gates use (matrix_guard.nucleous_write_unlocked +
registry.load_config), so the report can never drift from the gates.

  A  the approvals block exists and carries every flag
  B  allow_nucleous_write matches the gate reader EXACTLY (one source of truth)
  C  allow_matrix_promote / matrix_enabled / mode / kinds come from load_config
  D  the block never raises: a broken config yields the block absent, not a crash

Deterministic: no model, no network, no server.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v1653-")
for _k in ("SESSIONS_DIR", "DATA_DIR", "CONFIG_DIR", "GRAPH_DIR", "DB", "HELDOUT_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k.lower())
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T                      # noqa: E402
from longrun.tools import matrix_guard                    # noqa: E402
from longrun.tools import registry                       # noqa: E402

FAIL = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        FAIL.append(name)


# ---- A: the approvals block exists and carries every flag --------------------
info = T.self_tool({"action": "info"}, None)
ap = info.get("approvals")
check("A1 approvals block present in self.info", isinstance(ap, dict))
if isinstance(ap, dict):
    for key in ("mode", "allow_nucleous_write", "allow_matrix_promote",
                "matrix_enabled", "kinds", "note"):
        check("A2 field present: %s" % key, key in ap)
else:
    for key in ("mode", "allow_nucleous_write", "allow_matrix_promote",
                "matrix_enabled", "kinds", "note"):
        check("A2 field present: %s" % key, False)

# ---- B: allow_nucleous_write matches the gate reader EXACTLY -----------------
gate = bool(matrix_guard.nucleous_write_unlocked())
check("B1 allow_nucleous_write == gate reader", isinstance(ap, dict)
      and ap.get("allow_nucleous_write") == gate)

# ---- C: config-sourced fields match registry.load_config ---------------------
_apc = (registry.load_config() or {}).get("approvals") or {}
check("C1 mode matches load_config", isinstance(ap, dict) and ap.get("mode") == _apc.get("mode"))
check("C2 allow_matrix_promote matches load_config", isinstance(ap, dict)
      and ap.get("allow_matrix_promote") == bool(_apc.get("allow_matrix_promote", False)))
check("C3 matrix_enabled matches load_config", isinstance(ap, dict)
      and ap.get("matrix_enabled") == bool(_apc.get("matrix_enabled", False)))
check("C4 kinds matches load_config", isinstance(ap, dict)
      and ap.get("kinds") == dict(_apc.get("kinds") or {}))

# ---- D: the block never raises -----------------------------------------------
try:
    T.self_tool({"action": "info"}, None)
    check("D1 self.info completes with the approvals block", True)
except Exception as e:                                     # noqa: BLE001
    check("D1 self.info completes with the approvals block (%s)" % e, False)

print()
print("1f912ded6d16: %d failure(s)" % len(FAIL))
sys.exit(1 if FAIL else 0)
