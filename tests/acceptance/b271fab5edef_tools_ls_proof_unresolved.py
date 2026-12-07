#!/usr/bin/env python3
"""b271fab5edef — `forge.py tools ls` names a `proof:` that resolves to no test.

a8bf7670167c made `policy_report()` count a never-fired guardrail as PROVEN only when its
`proof:` id RESOLVES to a real acceptance test, and NAMED a dangling id in a new
`proof_unresolved` list. `/api/tools` carries it (the route returns `policy_report()`
verbatim), but the operator's CLI — which already surfaces `invalid_rules` (b272b765ec64/
903880d4ab55) and `shadowed_rules` (a391e8df4e3f) — did not print it, so a typo that UN-proves a
rule stayed invisible from the terminal. `tools ls` now names it too.

Contract:
  A) the block prints the dangling count beside invalid/shadowed;
  B) a dangling proof is NAMED in the output;
  C) with none, the count is 0 and nothing is named;
  D) no `rule_firings` -> the block is skipped, no crash.

Deterministic: `forge.req` is stubbed, stdout captured; no server, no model.
Run: python3 tests/acceptance/b271fab5edef_tools_ls_proof_unresolved.py
"""
import io
import os
import sys
import contextlib
import tempfile
import types

TMP = tempfile.mkdtemp(prefix="sf-v1421-")
os.environ["LONGRUN_DATA_DIR"] = TMP
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge as F  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def run_ls(tools_out):
    F.req = lambda *a, **k: tools_out
    args = types.SimpleNamespace(action="ls", value=None, value2=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        F.cmd_tools(args)
    return buf.getvalue()


def base(rf):
    return {"tools": [{"name": "shell.exec", "enabled": True, "approval": "auto",
                       "auto_approve": [], "description": "run a command"}],
            "sandbox": {"backend": "none", "isolated": False},
            "rule_firings": rf}


# --- A/B: a dangling proof is counted and named -----------------------------
DANGLING = "shell.exec:deny:^rm -> v1378_control_api_host_alias"
out = run_ls(base({
    "configured_rules": 20, "fired_rules": 18, "never_fired": ["a", "b"],
    "never_fired_unproven": ["a"], "retired_rules": [],
    "invalid_rules": [], "shadowed_rules": [],
    "proof_unresolved": [DANGLING],
}))
check("A1 the dangling count prints", "dangling=1" in out, out.replace("\n", " | ")[:200])
check("B1 the dangling proof is named", DANGLING in out, out.replace("\n", " | ")[:200])

# --- C: with none, the count is 0 and nothing is named ----------------------
out2 = run_ls(base({
    "configured_rules": 20, "fired_rules": 18, "never_fired": [],
    "never_fired_unproven": [], "retired_rules": [],
    "invalid_rules": [], "shadowed_rules": [], "proof_unresolved": [],
}))
check("C1 the dangling count is 0", "dangling=0" in out2, out2.replace("\n", " | ")[:200])
check("C2 an old payload with no key reads as 0",
      "dangling=0" in out2 and "->" not in out2.split("policy rules:")[-1],
      out2.replace("\n", " | ")[:200])

# --- D: no rule_firings -> no block ----------------------------------------
out3 = run_ls({"tools": [], "sandbox": {"backend": "none"}})
check("D1 no rule_firings -> no policy block, no crash",
      "policy rules:" not in out3 and "sandbox:" in out3, out3.replace("\n", " | ")[:120])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
