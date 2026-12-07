#!/usr/bin/env python3
"""3ec509b702fb — `self.info` WARNS about a guardrail `proof:` that names no test.

a8bf7670167c gated a `proof:` that resolves to no acceptance test into
`policy_report.proof_unresolved` and put the COUNT in `self.info.policy`. But
`self.info` already prints a WARNING line for the other two report defects it
knows — `invalid_rules` (903880d4ab55, a regex that does not compile) and
`shadowed_rules` (a391e8df4e3f, a shipped rule the live policy lost) — and NOT for a
dangling proof. So the ONE surface the prompt points the agent at ("read what is
configured with self.info") named a broken regex and a shadowed rule but stayed
silent about a typo'd proof, which is the same class of self-report defect.

Contract:
  A  a dangling proof makes `self/policy_report` non-empty AND `self.info` prints
     a WARNING line naming the offending rule + the unresolved test id;
  B  a RESOLVING proof prints no such WARNING (the state is healthy);
  C  the shipped config (every proof resolves) prints no dangling WARNING;
  D  the count still rides `self.info.policy` (a8bf7670167c not regressed).

Deterministic: config + registry + `self.info`; no server, no model, no network.
Run: python3 tests/acceptance/3ec509b702fb_self_info_dangling_proof_warning.py
"""
import contextlib
import importlib
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1422-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402,F401 — breaks the import cycle
from longrun.tools import registry              # noqa: E402
from longrun.tools import tools as T            # noqa: E402

registry._external_tools = lambda: {}           # never start an MCP client in a test

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def info_stdout():
    """Run the `self.info` tool and return what it printed (the WARNING lines)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        T.execute("self", {"action": "info"})
    return buf.getvalue()


SELF_ID = "3ec509b702fb_self_info_dangling_proof_warning"
DANGLING = "v1422_this_test_does_not_exist"
RULE = "shell.exec:deny:DANGLING-NEVER-FIRES"

# --- A: a dangling proof is WARNED about ------------------------------------
DANGLE = {"tools": {"shell.exec": {"enabled": True, "approval": "auto",
                                   "deny": [{"pattern": "DANGLING-NEVER-FIRES",
                                             "proof": DANGLING}]}},
          "approvals": {"mode": "normal"}}
registry.load_config = lambda reload=False: DANGLE
rep = registry.policy_report()
check("A1 the report names the dangling proof",
      rep.get("proof_unresolved") == [RULE + " -> " + DANGLING], rep.get("proof_unresolved"))
out = info_stdout()
check("A2 self.info prints a WARNING for it",
      "warning" in out.lower() and "name no acceptance test" in out.lower(),
      out.replace("\n", " | ")[:200])
check("A3 the WARNING names the offending rule", "DANGLING-NEVER-FIRES" in out,
      out.replace("\n", " | ")[:200])
check("A4 the WARNING names the unresolved test id", DANGLING in out,
      out.replace("\n", " | ")[:200])

# --- B: a RESOLVING proof is not warned about -------------------------------
PROVEN = {"tools": {"shell.exec": {"enabled": True, "approval": "auto",
                                   "deny": [{"pattern": "PROVEN-NEVER-FIRES",
                                             "proof": SELF_ID}]}},
          "approvals": {"mode": "normal"}}
registry.load_config = lambda reload=False: PROVEN
out2 = info_stdout()
check("B1 a resolving proof prints no dangling WARNING",
      "name no acceptance test" not in out2.replace("\n", " ").lower()
      and "proof_unresolved" not in out2, out2.replace("\n", " | ")[:200])

# --- C: the SHIPPED config is clean -----------------------------------------
importlib.reload(registry)                      # noqa: E402
registry._external_tools = lambda: {}
live = registry.policy_report()
check("C1 every shipped proof resolves",
      live.get("proof_unresolved") == [], live.get("proof_unresolved"))
out3 = info_stdout()
check("C2 the shipped config prints no dangling WARNING",
      "name no acceptance test" not in out3.replace("\n", " ").lower(),
      out3.replace("\n", " | ")[:200])

# --- D: a8bf7670167c's count still rides self.info.policy --------------------------
info = T.execute("self", {"action": "info"})
pol = info.get("policy") or {}
check("D1 self.info.policy still carries proof_unresolved",
      "proof_unresolved" in pol, pol)

print("\n---\nv1422: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
