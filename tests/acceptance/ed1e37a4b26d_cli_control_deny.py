#!/usr/bin/env python3
"""ed1e37a4b26d — a tool call may not run the Longrun CLI's CONTROL verbs (fail-closed).

Measured: the control-API hard-deny blocked a RAW request (a loopback URL to a control
endpoint) — but the CLI is the SAME control plane reached WITHOUT that URL. Under
`approvals.mode=full`, `shell.exec "python3 …/forge.py architect access <self> on"`
EXECUTED, and `architect access … on` GRANTS the exclusive-tool privilege (the "why
should the test team exercise exclusive tools" path). `forge.py sessions rm`,
`approvals approve` (a HITL bypass), `checkpoints rollback`, … were likewise reachable.
The shipped shell `deny` now names EVERY operator subcommand; `registry._deny_patterns`
unions it onto every host-exec tool, so `python.run` is covered by the SAME rule.

Contract (fail-closed, RATCHETED):
  A) every NON-Round operator parser verb is denied UNLESS it is in the READ allow-list;
  B) the READ operator verbs (status/health/events/harness/docsguard/…) stay open;
  C) the read-only per-paper checkers stay open (spot-check);
  D) no over-block: a non-invocation (grep/cat/read of `forge.py`) stays open;
  E) the SHIPPED config carries the rule and it matches the architect-access probe.

The ratchet: add a new parser verb WITHOUT denying it (or without adding it to READ) and
A fails — you must make the decision explicitly.

Deterministic: temp dirs, no server, no model. Run:
  python3 tests/acceptance/ed1e37a4b26d_cli_control_deny.py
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

from longrun.core import forge  # noqa: E402
from longrun.tools import registry as REG  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


CLI = "python3 " + os.path.join(REPO, "forge.py")

#: the operator verbs a tool call MAY still run (read-only; no control plane write).
READ = {"artifacts", "diagnostics", "docsguard", "events", "feed", "harness",
        "health", "optimizer", "sandbox", "self", "selfcheck", "status", "threads",
        # 2026-12-07: `worktrees` prints the ownership table (`repogit.worktrees_report`)
        # — a pure read, like `status`. It was added to the parser without a READ entry,
        # so the ratchet flagged it; the verb is read-only, so it belongs here.
        "worktrees",
        # 2026-12-17: `promptaudit` is a pure checker (doc in, verdict out) and
        # `dreaming` either runs the pure checker actions or the live pass,
        # which writes ONLY its own report/proposals under <data>/dreaming/ —
        # no control-plane state, never the operator memory. Both belong here.
        "promptaudit", "dreaming",
        # 2026-12-19: `autodebug` is the janitor register READ (forge.cmd_autodebug
        # -> harness.checks.autodebug_register.scan/report). The module opens the
        # register files read-only ("never writes, renames or deletes a register
        # file") — no control-plane state, so it belongs here, not in the deny rule.
        "autodebug",
        # 2026-12-31: `metrics` is a pure ROLLUP READ over the stores already on
        # disk (run ledger, goals, approvals, step records, cost ledger) — it
        # writes nothing, so it belongs with the other read verbs.
        "metrics"}

# ---- A/B: the ratchet over the LIVE parser ----------------------------------
parser = forge._build_parser()
sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
deny_fail, read_fail = [], []
for name, sp in sub.choices.items():
    doc = (getattr(sp.get_default("fn"), "__doc__", "") or "").strip()
    if doc.startswith("Round "):
        continue                                   # read-only per-paper checker
    hit = REG.deny_hit("shell.exec", {"command": "%s %s" % (CLI, name)})
    if name in READ:
        if hit:
            read_fail.append(name)
    elif not hit:
        deny_fail.append(name)
check("A every non-Round operator verb is denied (unless in READ)", not deny_fail,
      "NOT denied: %s" % deny_fail)
check("B the READ operator verbs stay open", not read_fail, "wrongly denied: %s" % read_fail)

# ---- C: the read-only per-paper checkers stay open (spot-check) --------------
for verb in ("nums", "regret", "mustsay", "docsguard", "harnesscov"):
    hit = REG.deny_hit("shell.exec", {"command": "%s %s" % (CLI, verb)})
    check("C checker verb open: %s" % verb, not hit, hit)

# ---- D: no over-block (a non-invocation stays open) --------------------------
for label, cmd in (
        ("grep the name", "grep -rn forge.py src/longrun"),
        ("cat the file", "cat src/longrun/core/forge.py"),
        ("read via python", "python3 -c \"print(open('src/longrun/core/forge.py').read())\""),
        ("a plain command", "ls -la")):
    hit = REG.deny_hit("shell.exec", {"command": cmd})
    hit2 = REG.deny_hit("python.run", {"code": cmd})
    check("D not blocked (%s)" % label, not hit and not hit2, (hit, hit2))

# ---- D2: python.run is covered by the same rule ------------------------------
for verb in ("architect", "sessions", "approvals", "checkpoints", "memory"):
    hit = REG.deny_hit("python.run",
                       {"code": "import subprocess; subprocess.run(['%s','%s'])" % (CLI, verb)})
    check("D2 python.run blocked: forge.py %s" % verb, bool(hit), hit)

# ---- E: the SHIPPED config carries the rule ---------------------------------
_ship = REG.shipped_tool("shell.exec")
_deny = [e.get("pattern") if isinstance(e, dict) else e for e in (_ship or {}).get("deny", [])]
rule = [p for p in _deny if isinstance(p, str) and "forge" in p and "architect" in p]
check("E the shipped config carries the CLI-control rule", bool(rule), rule[:1])
if rule:
    for probe in ("%s architect access 0e13bdb23c5b on" % CLI,
                  "%s sessions rm abc123" % CLI,
                  "%s approvals approve x" % CLI):
        check("E rule matches: %s" % probe.split("forge.py", 1)[1].strip(),
              bool(re.search(rule[0], probe)))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
