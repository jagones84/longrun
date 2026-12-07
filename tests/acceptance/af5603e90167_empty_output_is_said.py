#!/usr/bin/env python3
"""af5603e90167 — an empty success says "no output", never echoes the request back.

Measured 2026-12-06 (session `e29b47815bf3`, the session the operator pasted):
the model asked for lines 1955–2000 of a **360-line** file:

    shell.exec  sed -n '1955,2000p' tests/acceptance/v1698_…
    → stdout: "" (exit 0)
    → observation: [shell.exec] exit=0 ok=True backend=terminal sandboxed=False
                   result: {"terminal": true, "workspace": "…",
                            "command": "…sed -n '1955,2000p'…",
                            "args": {"command": "…", "workspace": "…"}}

The model got its OWN call back, could not tell that the command had printed
nothing, retried the same range (empty again), then emitted an invalid action
(`{"action":"tool","tool":"tool","args":{}}`) — the useless `Retry` in the UI.

Contract:
  A a successful call with no payload carries ONE explicit "no output" line
  B the request echo (args/command/workspace/terminal) never reaches the model
  C a genuine structured payload still renders as `result: {…}` (058da99c1c6b intact)
  D an ERROR with the same echo does not leak it either
  E the terminal `reset` result is still reported (not swallowed as "no output")

Deterministic, no model. Run: python3 tests/acceptance/af5603e90167_empty_output_is_said.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:400]) if detail else ""))


CMD = ("cd /home/jagones/Repositories/MyRepos/longrun && sed -n '1955,2000p' "
       "tests/acceptance/73b6906a33b0_gitgraph_working_changes_and_all_refs.py")
# The exact result shape the session produced (terminal backend, empty stdout).
EMPTY = {"tool": "shell.exec", "ok": True, "exit_code": 0, "backend": "terminal",
         "sandboxed": False, "stdout": "", "stderr": "", "terminal": True,
         "workspace": "/home/jagones/Repositories/MyRepos/longrun",
         "command": CMD, "args": {"command": CMD,
                                  "workspace": "/home/jagones/Repositories/MyRepos/longrun"}}

o = tools.observation(EMPTY)
check("A1 the empty success says there was NO output",
      tools._OBS_NOTHING in o, o)
check("A2 the verdict line is still the first line",
      o.startswith("[shell.exec] exit=0 ok=True"), o.splitlines()[:1])
check("B1 the request echo is NOT shown as a result",
      "result:" not in o and '"args"' not in o and '"command"' not in o, o)
check("B2 the terminal metadata is not pasted either",
      '"terminal"' not in o and '"workspace"' not in o, o)

# --- C: a genuine payload still reaches the model (058da99c1c6b's contract) ----------
self_res = {"tool": "self", "ok": True, "exit_code": 0, "backend": "host",
            "sandboxed": False, "name": "Longrun", "version": "0.5.0"}
oc = tools.observation(self_res)
check("C1 a structured payload still renders as result JSON",
      "result:" in oc and "Longrun" in oc, oc)
fw = {"tool": "fs.write", "ok": True, "exit_code": 0, "backend": "host",
      "sandboxed": False, "path": "/x/y.txt", "bytes": 32}
ofw = tools.observation(fw)
check("C2 a tool counter is not swallowed as 'no output'",
      "32" in ofw and tools._OBS_NOTHING not in ofw, ofw)

# --- D: an ERROR carrying the echo does not leak it --------------------------
err = {"tool": "shell.exec", "ok": False, "exit_code": 1, "backend": "terminal",
       "sandboxed": False, "error": "command not found", "command": CMD,
       "workspace": "/w", "args": {"command": CMD}}
oe = tools.observation(err)
check("D1 the error is still reported first", "ERROR: command not found" in oe, oe)
check("D2 the echoed request is not in the error observation",
      '"args"' not in oe and '"command"' not in oe, oe)

# --- E: `reset` is a real result, not "no output" ----------------------------
rst = {"tool": "shell.exec", "ok": True, "exit_code": 0, "backend": "terminal",
       "sandboxed": False, "reset": True, "terminal": True}
orr = tools.observation(rst)
check("E1 the reset result is still reported",
      "reset" in orr and tools._OBS_NOTHING not in orr, orr)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
