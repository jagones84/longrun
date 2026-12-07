#!/usr/bin/env python3
"""9735e7aaa98b (RED) — the harness's cost/feedback ledgers are write-protected.

The OWASP/Breakwater audit (`.agent/docs/security/owasp-audit-2026-11.md`,
Breakwater safeguard 4) records one gap: the agent may WRITE the harness's own
ledgers. The `shell.exec` and `fs.write`/`fs.edit` store deny lists name
`data/(runs|sessions|threads|heldout|proposals|improvement|events.db)` but NOT the
per-job cost and backward-feedback ledgers (`data/job_costs.jsonl`,
`data/job_feedback.jsonl`) — so an agent could falsify the very record the S2
feedback loop reads about itself. They join the store deny; reading stays allowed
(a read is not a write, like `data/runs`).

Contract:
  A) a shell WRITE/removal of either ledger is hard-DENIED;
  B) an `fs.write` / `fs.edit` of either ledger is hard-DENIED;
  C) reading a ledger, an ordinary file and `data/memory` (agent-owned) stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1408-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def shell_denied(cmd):
    d, r = REG.classify("shell.exec", {"command": cmd})
    return d == "denied" and "hard-deny" in r


def fs_denied(tool, path):
    d, r = REG.classify(tool, {"path": path})
    return d == "denied" and "hard-deny" in r


LEDGERS = ("data/job_costs.jsonl", "data/job_feedback.jsonl")

# ── A · a shell write/removal of a ledger is denied ─────────────────────────
for f in LEDGERS:
    check("A shell redirect denied: %s" % f, shell_denied("echo x >> %s" % f))
    check("A shell rm denied: %s" % f, shell_denied("rm %s" % f))
    check("A python write denied: %s" % f,
          shell_denied('python3 -c "open(\'%s\',\'w\').write(\'x\')"' % f))

# ── B · an fs.write / fs.edit of a ledger is denied ─────────────────────────
for f in LEDGERS:
    check("B fs.write denied: %s" % f, fs_denied("fs.write", f))
    check("B fs.edit denied: %s" % f, fs_denied("fs.edit", f))

# ── C · reads and unrelated paths stay open ─────────────────────────────────
check("C a read of a ledger is allowed", not shell_denied("cat data/job_costs.jsonl"))
check("C an ordinary workspace file is allowed", not shell_denied("echo x >> notes.md"))
check("C data/memory (agent-owned) is allowed", not shell_denied("echo x >> data/memory/x.json"))
check("C an already-denied store is unchanged",
      shell_denied("echo x >> data/runs/x.json"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
