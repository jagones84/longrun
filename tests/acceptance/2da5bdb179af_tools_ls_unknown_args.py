#!/usr/bin/env python3
"""2da5bdb179af — `forge.py tools ls` shows the R4 staging (undeclared arguments).

The policy hit ledger records an UNDECLARED argument that still RUNS its call and
only warns (the R4 staging, `registry` `unknown_args`) — the count is the evidence
that decides whether the refusal may ship. It reaches `/api/tools` and the
Permissions page, but `tools ls` did not show it AT ALL (not even the count). This
names the most-staged arguments beside the other policy-health lists.

Contract:
  A) the summary line prints `unknown=N` (the number of staged args);
  B) the staged args are NAMED, most-staged first;
  C) an empty `unknown_args` -> `unknown=0`, no name lines;
  D) no `rule_firings` -> the block is skipped, no crash.

Deterministic: `forge.req` is stubbed, stdout captured; no server, no model.
Run: python3 tests/acceptance/2da5bdb179af_tools_ls_unknown_args.py
"""
import io
import os
import sys
import contextlib
import tempfile
import types

TMP = tempfile.mkdtemp(prefix="sf-v1430-")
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


def payload(rf):
    return {"tools": [{"name": "shell.exec", "enabled": True, "approval": "auto",
                       "auto_approve": [], "description": "run a command"}],
            "sandbox": {"backend": "none", "isolated": False}, "rule_firings": rf}


BASE = {"configured_rules": 20, "fired_rules": 18, "never_fired": [], "never_fired_unproven": [],
        "never_fired_proof": {}, "retired_rules": [], "invalid_rules": [], "shadowed_rules": [],
        "proof_unresolved": []}

# ---- A/B: the count AND the names, most-staged first -------------------------
rf = dict(BASE)
rf["unknown_args"] = {
    "fs.write:unknown_arg:bar": {"n": 1},
    "shell.exec:unknown_arg:foo": {"n": 3},
}
out = run_ls(payload(rf))
check("A1 the summary line prints unknown=2 (the count of staged args)", "unknown=2" in out,
      out.replace("\n", " | ")[:220])
check("B1 the top staged arg is NAMED with its count",
      "shell.exec:unknown_arg:foo (n=3)" in out)
check("B2 the second staged arg is NAMED", "fs.write:unknown_arg:bar (n=1)" in out)
check("B3 the most-staged arg is listed BEFORE the less-staged one",
      out.find("foo") < out.find("bar"), out.replace("\n", " | ")[-200:])

# ---- C: empty staging -> count only ------------------------------------------
rf2 = dict(BASE)
rf2["unknown_args"] = {}
out2 = run_ls(payload(rf2))
check("C1 unknown=0 prints and NO staged line appears",
      "unknown=0" in out2 and "~ staged" not in out2, out2.replace("\n", " | ")[:200])

# ---- D: no rule_firings -> no policy block -----------------------------------
out3 = run_ls({"tools": [], "sandbox": {"backend": "none"}})
check("D1 no rule_firings -> no policy block, no crash",
      "policy rules:" not in out3 and "sandbox:" in out3 and "~ staged" not in out3,
      out3.replace("\n", " | ")[:160])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
