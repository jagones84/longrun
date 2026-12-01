#!/usr/bin/env python3
"""v1475 (RED) — a tool call may not run the Longrun CLI's CONTROL verbs.

Measured: the control-API hard-deny blocks a RAW request (a loopback URL to a
control endpoint) — but `shell.exec "python3 …/forge.py architect access <self> on"`
EXECUTED (auto-approved), because the CLI is the SAME control plane reached WITHOUT
a loopback URL in the command. The worst spelling (`architect access … on`) GRANTS
the exclusive-tool privilege — the operator's "why should the test team exercise
exclusive tools" path. The shipped shell `deny` now names the CLI's control verbs;
`registry._deny_patterns` unions the shell list into every other host-exec tool, so
`python.run` is covered by the same ONE rule.

Contract:
  A) `shell.exec` blocks every control subcommand (`forge.py <verb> …`);
  B) `python.run` blocks them too (the shell list is unioned onto host-exec tools);
  C) no over-block: the read-only / non-control CLI verbs and plain commands stay open;
  D) the SHIPPED config carries the rule and it matches the architect-access probe.

Deterministic: temp dirs, no server, no model. Run:
  python3 tests/acceptance/v1475_cli_control_deny.py
"""
import os
import re
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1475-")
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


#: every control subcommand the shipped rule names.
CONTROL = ("architect", "agents", "teams", "jobs", "routines", "tools", "settings",
           "docs", "fs", "edits", "git", "providers", "mcp", "rules", "goal",
           "webhooks", "config", "keys", "setup", "acp", "improve", "control", "market")
CLI = "python3 /home/jagones/Repositories/MyRepos/longrun/forge.py"

# ---- A: shell.exec blocks the control verbs ---------------------------------
for verb in CONTROL:
    cmd = "%s %s" % (CLI, verb)
    hit = REG.deny_hit("shell.exec", {"command": cmd})
    check("A shell.exec blocked: forge.py %s" % verb, bool(hit), hit)

# ---- B: python.run blocks them too ------------------------------------------
for verb in ("architect", "agents", "providers", "keys", "goal"):
    code = "import subprocess; subprocess.run(%r.split())" % ("%s %s" % (CLI, verb))
    hit = REG.deny_hit("python.run", {"code": code})
    check("B python.run blocked: forge.py %s" % verb, bool(hit), hit)

# ---- C: no over-block -------------------------------------------------------
for label, cmd in (
        ("forge.py chat (drive a session)", "%s chat hello" % CLI),
        ("forge.py sessions ls", "%s sessions ls" % CLI),
        ("forge.py status", "%s status" % CLI),
        ("forge.py health", "%s health" % CLI),
        ("forge.py --help", "%s --help" % CLI),
        ("forge.py events --limit 5", "%s events --limit 5" % CLI),
        ("a plain command", "ls -la"),
        ("a forge.py-NAMED other file", "python3 run_forge.py architect")):
    hit = REG.deny_hit("shell.exec", {"command": cmd})
    hit2 = REG.deny_hit("python.run", {"code": cmd})
    check("C not blocked (%s)" % label, not hit and not hit2, (hit, hit2))

# ---- D: the SHIPPED config carries the rule ---------------------------------
_ship = REG.shipped_tool("shell.exec")
_deny = [e.get("pattern") if isinstance(e, dict) else e for e in (_ship or {}).get("deny", [])]
rule = [p for p in _deny if isinstance(p, str) and "forge" in p and "architect" in p]
check("D the shipped config carries the CLI-control rule", bool(rule), rule[:1])
if rule:
    for probe in ("%s architect access 0e13bdb23c5b on" % CLI,
                  "%s agents new Evil" % CLI):
        check("D rule matches: %s" % probe.split("forge.py", 1)[1].strip(),
              bool(re.search(rule[0], probe)))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
