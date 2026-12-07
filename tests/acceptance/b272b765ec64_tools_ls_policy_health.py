#!/usr/bin/env python3
"""b272b765ec64 — `forge.py tools ls` shows the policy-health block.

903880d4ab55 added `invalid_rules` and a391e8df4e3f added `shadowed_rules` to the policy report,
reachable through `/api/tools` and the agent's `self` tool — but the operator's CLI
(which already reads that route) showed only the tool list + sandbox. A broken or
shadowed guardrail was invisible from the terminal. `tools ls` now prints the
counts and names them.

Contract:
  A) with a policy verdict present, the block prints configured/fired/never_fired/
     unproven/retired and the invalid/shadowed counts + names;
  B) a broken guardrail is NAMED in the output;
  C) no `rule_firings` -> the block is skipped, no crash.

Deterministic: `forge.req` is stubbed, stdout captured; no server, no model.
Run: python3 tests/acceptance/b272b765ec64_tools_ls_policy_health.py
"""
import io
import os
import sys
import contextlib
import tempfile
import types

TMP = tempfile.mkdtemp(prefix="sf-v1373-")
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


FULL = {
    "tools": [{"name": "shell.exec", "enabled": True, "approval": "auto",
               "auto_approve": [], "description": "run a command"}],
    "sandbox": {"backend": "none", "isolated": False},
    "rule_firings": {
        "configured_rules": 20, "fired_rules": 18, "never_fired": ["a", "b"],
        "never_fired_unproven": ["a"], "retired_rules": ["r1"],
        "invalid_rules": ["shell.exec:deny:(?:bad"],
        "shadowed_rules": ["git.run:always_ask:^push(\\s|$)"],
    },
}

out = run_ls(FULL)
check("A1 the policy line prints the counts",
      "configured=20" in out and "fired=18" in out and "never_fired=2" in out
      and "unproven=1" in out and "retired=1" in out, out.replace("\n", " | ")[:160])
check("A2 the invalid/shadowed counts print", "invalid=1" in out and "shadowed=1" in out)
check("B1 the broken guardrail is named", "shell.exec:deny:(?:bad" in out)
check("B2 the shadowed guardrail is named", "git.run:always_ask" in out)

out2 = run_ls({"tools": [], "sandbox": {"backend": "none"}})
check("C1 no rule_firings -> no policy block, no crash",
      "policy rules:" not in out2 and "sandbox:" in out2, out2.replace("\n", " | ")[:120])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
