#!/usr/bin/env python3
"""0640f1f3befb — `tools ls` states the R4 staging FREQUENCY, not just the key count.

The R4 staging (`registry` `unknown_args`) records an UNDECLARED argument that
still runs its call and only warns; the decision whether the refusal may ship
turns on how OFTEN it happens. `tools ls` printed `unknown=N` where N is the
number of DISTINCT staged keys, never the total occurrences — so the same 132
events spread over 70 keys read as "70". The line now carries both.

Contract:
  A) the summary prints `unknown=<keys> key(s)/<events> event(s)`, events = sum of
     each key's `n`;
  B) an empty staging prints `unknown=0 key(s)/0 event(s)`;
  C) a key with no `n` counts as 0 events (never crashes);
  D) no `rule_firings` -> the block is skipped, no crash.

Deterministic: `forge.req` is stubbed, stdout captured; no server, no model.
Run: python3 tests/acceptance/0640f1f3befb_tools_ls_staging_events.py
"""
import io
import os
import sys
import contextlib
import tempfile
import types

TMP = tempfile.mkdtemp(prefix="sf-v1431-")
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

# ---- A: keys AND events ------------------------------------------------------
rf = dict(BASE)
rf["unknown_args"] = {"shell.exec:unknown_arg:foo": {"n": 3}, "fs.write:unknown_arg:bar": {"n": 1}}
out = run_ls(payload(rf))
check("A1 the line prints the DISTINCT key count and the EVENT total",
      "unknown=2 key(s)/4 event(s)" in out, out.replace("\n", " | ")[:240])

# ---- B: empty -> 0/0 ---------------------------------------------------------
rf2 = dict(BASE)
rf2["unknown_args"] = {}
out2 = run_ls(payload(rf2))
check("B1 an empty staging prints unknown=0 key(s)/0 event(s)",
      "unknown=0 key(s)/0 event(s)" in out2, out2.replace("\n", " | ")[:220])

# ---- C: a key with no `n` counts as 0 events --------------------------------
rf3 = dict(BASE)
rf3["unknown_args"] = {"shell.exec:unknown_arg:foo": {}, "fs.write:unknown_arg:bar": {"n": 2}}
out3 = run_ls(payload(rf3))
check("C1 a key without `n` is 0 events (2 keys / 2 events)",
      "unknown=2 key(s)/2 event(s)" in out3, out3.replace("\n", " | ")[:220])

# ---- D: no rule_firings -> no policy block -----------------------------------
out4 = run_ls({"tools": [], "sandbox": {"backend": "none"}})
check("D1 no rule_firings -> no policy block, no crash",
      "policy rules:" not in out4 and "sandbox:" in out4, out4.replace("\n", " | ")[:160])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
