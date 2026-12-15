#!/usr/bin/env python3
"""de32f120c199 — a red diagnostic blocks done until fixed.

Diagnostics were pull-only: `closeout_gate` never consulted
`diagnostics.collect()`, so a step with an error-level diagnostic issue still
closed (as UNVERIFIED under the default `"auto"` closeout) — the red was
visible and nothing acted on it. This pins the gate:

* an error-level issue keeps the step open and names the offending codes;
* warning-only diagnostics leave closeout behaviour unchanged;
* clean diagnostics leave closeout behaviour unchanged.

Deterministic: a fake diagnostics collector, no network, no router.
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix="sf-diag-gate-")
atexit.register(lambda: shutil.rmtree(tmp, ignore_errors=True))
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = tmp
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(tmp, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(tmp, "runs")
os.environ["LONGRUN_WORKSPACES_ROOT"] = os.path.join(tmp, "ws")
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "1"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "6"
for d in ("cfg", "sessions", "graphs", "edits", "runs", "ws"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}

from longrun.plan import verify as V  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def green(workspace=None, c=None, run_id=None):
    return True, "ok"


def err_diag():
    return {"ok": True, "issues": [{
        "code": "provider.key_missing", "severity": "error",
        "message": "Set DEEPSEEK_API_KEY in Settings -> Keys."}]}


def warn_diag():
    return {"ok": True, "issues": [{
        "code": "auth.token_missing", "severity": "warning",
        "message": "No Longrun token is set."}]}


def clean_diag():
    return {"ok": True, "issues": []}


V.reset_closeout_memo()
node = {"id": "n1", "mutated": 11, "paths": ["src/app.py"]}
bare = os.path.join(tmp, "bare")

ok, rep, obs = V.closeout_gate(node, workspace=bare,
                               c={"closeout": "auto", "command": ""},
                               check=green, diag=err_diag)
check("error-level diagnostic blocks done and names the code",
      ok is False and "provider.key_missing" in str(rep) and obs is False, rep)

ok, rep, obs = V.closeout_gate(node, workspace=bare,
                               c={"closeout": "auto", "command": ""},
                               check=green, diag=warn_diag)
check("warning-only diagnostics still close (UNVERIFIED, never blocked)",
      ok is True and rep.get("unavailable") is True and obs is False, rep)

ok, rep, obs = V.closeout_gate(node, workspace=bare,
                               c={"closeout": "auto", "command": ""},
                               check=green, diag=clean_diag)
check("clean diagnostics still close (UNVERIFIED, never blocked)",
      ok is True and rep.get("unavailable") is True and obs is False, rep)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
