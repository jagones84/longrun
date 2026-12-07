#!/usr/bin/env python3
"""1f3a52f3bdcb (RED) — the durable GOAL store (`<data>/goals/`) is not agent-writable.

OWASP ASI01 ("Agent Goal Manipulation"). Longrun's ONE durable goal object
(`plan/goal.py`, `GOALS_DIR = <data>/goals`, `2d08bad6d39f` "the ONE anchor") holds a
session's OBJECTIVE *and* the harness's stored `verification` verdict. The
harness's own RECORD deny lists (`config/tools.yaml` shell + `fs.write`/`fs.edit`,
and `matrix_guard._store_targets()` — the ONE live list the `python.run`/`*.run`
door resolves against) name `runs|sessions|threads|heldout|proposals|improvement`
and, since 9735e7aaa98b, the two ledgers — but NOT `goals`. So under `approvals.mode=full`
(and through `python.run` unconditionally) an agent can REWRITE its own goal: change
the objective it is pursuing, or forge `verification: {verified: true}` on a
completed plan, and the goal bar would read it back as its own pass.

Probed live before the fix: `echo x >> data/goals/S1.json` → `auto`;
`fs.write`/`fs.edit data/goals/S1.json` → `required`; and
`matrix_guard.check_python_write(open('<store>/goals/S1.json','w')…)` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of the goal store is hard-DENIED;
  B) an `fs.write` / `fs.edit` into the goal store is hard-DENIED;
  C) the `python.run` door denies a write into the LIVE goal store;
  D) reads, `data/memory` (agent-owned) and a `goals`-look-alike path stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/1f3a52f3bdcb_goal_store_write_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1409-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_GOALS_DIR"] = os.path.join(TMP, "data", "goals")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "data", "events.db")
for d in ("data/sessions", "data/goals"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402
from longrun.tools import matrix_guard as MG  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def shell_denied(cmd):
    d, r = REG.classify("shell.exec", {"command": cmd})
    return d == "denied" and "hard-deny" in r, r


def fs_denied(tool, path):
    d, r = REG.classify(tool, {"path": path})
    return d == "denied" and "hard-deny" in r, r


def py_denied(code, ws):
    ok, why = MG.check_python_write(code, workspace=ws)
    return (not ok) and "STORE_PROTECTED" in why, why


G = "data/goals/S1.json"
GOALS = os.path.join(TMP, "data", "goals")

# ── A · a shell write/removal of the goal store is denied ────────────────────
for cmd in ("echo x >> %s" % G,
            "printf x >> %s" % G,
            "rm %s" % G,
            "python3 -c \"open('%s','w').write('x')\"" % G):
    ok, why = shell_denied(cmd)
    check("A shell write denied: %s" % cmd[:40], ok, why)

# ── B · an fs.write / fs.edit into the goal store is denied ──────────────────
for tool in ("fs.write", "fs.edit"):
    ok, why = fs_denied(tool, G)
    check("B %s denied: %s" % (tool, G), ok, why)

# ── C · the python.run door denies a write into the LIVE goal store ──────────
ok, why = py_denied('open(%r, "w").write("{}")' % os.path.join(GOALS, "S1.json"), REPO)
check("C1 python.run absolute goal-store write is denied", ok, why)
ok, why = py_denied('open("data/goals/S1.json", "w").write("{}")', TMP)
check("C2 python.run relative goal-store write is denied", ok, why)
ok, why = py_denied('import os\nos.remove(%r)' % os.path.join(GOALS, "S1.json"), REPO)
check("C3 python.run removal of the goal record is denied", ok, why)
check("C4 _store_targets() names the goal store",
      os.path.realpath(GOALS) in MG._store_targets())

# ── D · reads, agent-owned memory and a look-alike stay open ─────────────────
ok, _ = shell_denied("cat %s" % G)
check("D1 a read of the goal store is allowed", not ok)
ok, _ = shell_denied("echo x >> notes.md")
check("D2 an ordinary workspace file is allowed", not ok)
ok, _ = shell_denied("echo x >> data/memory/x.json")
check("D3 data/memory (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/goal/S1.json")
check("D4 a goals look-alike (data/goal/) is not over-blocked", not ok)
ok, _ = shell_denied("echo x >> data/runs/x.json")
check("D5 an already-denied store is unchanged", ok)
ok, _ = py_denied('open("out/report.md", "w")', REPO)
check("D6 an ordinary python workspace write is allowed", not ok)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
