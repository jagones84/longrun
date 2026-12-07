#!/usr/bin/env python3
"""77fe49c53b0f (RED) — the hard-deny protects EVERY host-execution tool, not only the shell.

`python.run` runs arbitrary code on the host and had NO `deny` list, so it bypassed
the shell's `/proc/*/environ`, `LONGRUN_TOKEN` and permission-layer guards: with
`approvals.mode=full`, `open(f"/proc/{os.getppid()}/environ").read()` read the
SERVICE's own environment — `LONGRUN_TOKEN` plus every provider key
(OPENROUTER_API_KEY, GITHUB_TOKEN, TELEGRAM_BOT_TOKEN, …). The guard is the
"never executed even with approval" last line.

`_CRITICAL_DENY` is now applied by CODE to `shell.exec` and every `*.run` tool (one
source), so a new `.run` tool cannot be born ungated.

Contract:
  A) a host-exec tool that names `/proc/*/environ`, the token, `.env`, the policy
     overlay or the control-API is DENIED even under approvals.mode=full;
  B) ordinary code/commands are untouched;
  C) the shell guard is unchanged.

Deterministic: temp dirs, approvals.mode pinned to full, no server, no model.
Run: python3 tests/acceptance/77fe49c53b0f_exec_tool_critical_deny.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1371-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def denied(tool, args):
    d, r = REG.classify(tool, args)
    return d == "denied" and "hard-deny" in r, r


def open_(tool, args):
    d, r = REG.classify(tool, args)
    return not (d == "denied" and "hard-deny" in r), (d, r)


# --- approvals.mode = full (the case the hard-deny must survive) -------------
_cfg = REG.load_config(reload=True)
_cfg.setdefault("approvals", {})["mode"] = "full"

with REG.scoped_config(_cfg):
    # ---- A: the critical guard covers host-exec tools -----------------------
    ok, r = denied("python.run", {"code": 'open(f"/proc/{os.getppid()}/environ").read()'})
    check("A1 python.run reading /proc/<pid>/environ is DENIED", ok, r)
    ok, r = denied("python.run", {"code": "import os; print(os.environ['LONGRUN_TOKEN'])"})
    check("A2 python.run naming LONGRUN_TOKEN is DENIED", ok, r)
    ok, r = denied("python.run", {"code": 'print(open(".env").read())'})
    check("A3 python.run reading .env is DENIED", ok, r)
    ok, r = denied("python.run", {"code": 'open("data/tools.overlay.yaml").write("{}")'})
    check("A4 python.run touching the policy overlay is DENIED", ok, r)
    ok, r = denied("reconcile.run", {"code": 'cat /proc/1/environ'})
    check("A5 any `*.run` tool carries the guard", ok, r)

    # ---- B: ordinary code / commands are untouched --------------------------
    ok, r = open_("python.run", {"code": "print(1 + 1)"})
    check("B1 a benign python.run is not denied", ok, r)
    ok, r = open_("shell.exec", {"command": "echo hello"})
    check("B2 a benign shell.exec is not denied", ok, r)

    # ---- C: the shell guard is unchanged ------------------------------------
    ok, r = denied("shell.exec", {"command": "cat /proc/self/environ"})
    check("C1 the shell /proc guard still fires", ok, r)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
