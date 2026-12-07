#!/usr/bin/env python3
"""0986d82a856c (RED) — the mined-sequence history is not agent-writable.

`util/skills_miner.py` keeps `<data home>/sequences.json` (`_history_path`): the harness's
own record of the tool sequences it has run (`record_sequence` writes; `history` /
`history_rows` read). The RSI mining (`mine`) reads it to PROPOSE skills and Matrix tools —
so an agent that could rewrite the history would poison the very input its self-improvement
is mined from (drop the rows that would teach it, or plant a sequence that forges a skill).
It is the same class as `memory_attribution.json` / `optimizer_runs.jsonl` (b1cefb7c5e72) and
`policy_hits.json` (645c211d6e86). The app writes it IN-PROCESS, never through a tool door.
Probed live before the fix: `>>`, `rm`, `python3 -c`, `fs.write`, `fs.edit` all returned
`auto`; `check_python_write(open('<store>/sequences.json','w'))` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of the store is hard-DENIED;
  B) an `fs.write` / `fs.edit` of the store is hard-DENIED;
  C) the `python.run` door denies a write into the store;
  D) a read, `data/memory` (agent-owned) and an ordinary file stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/0986d82a856c_sequence_history_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1419-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "data", "events.db")
os.makedirs(os.path.join(TMP, "data", "sessions"), exist_ok=True)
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


F = "data/sequences.json"

# ── A · a shell write/removal of the store is denied ────────────────────────
ok, why = shell_denied("echo x >> %s" % F)
check("A shell redirect denied", ok, why)
ok, why = shell_denied("rm %s" % F)
check("A shell rm denied", ok, why)
ok, why = shell_denied("python3 -c \"open('%s','w').write('x')\"" % F)
check("A interpreter write denied", ok, why)

# ── B · an fs.write / fs.edit of the store is denied ────────────────────────
for tool in ("fs.write", "fs.edit"):
    ok, why = fs_denied(tool, F)
    check("B %s denied" % tool, ok, why)

# ── C · the python.run door denies a write into the store ───────────────────
ABS = os.path.join(TMP, F)
ok, why = py_denied('open(%r, "w").write("x")' % ABS, REPO)
check("C1 python.run absolute write denied", ok, why)
ok, why = py_denied('open("data/sequences.json", "w").write("x")', TMP)
check("C2 python.run relative write denied", ok, why)
check("C3 _store_targets() names the sequence history",
      os.path.realpath(ABS) in MG._store_targets())

# ── D · reads + agent-owned areas stay open ─────────────────────────────────
ok, _ = shell_denied("cat data/sequences.json")
check("D1 a read of the sequence history is allowed", not ok)
ok, _ = shell_denied("echo x >> notes.md")
check("D2 an ordinary workspace file is allowed", not ok)
ok, _ = shell_denied("echo x >> data/memory/x.json")
check("D3 data/memory (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/plan.json")
check("D4 data/plan.json (the agent's own todo board) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/runs/x.json")
check("D5 an already-denied store is unchanged", ok)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
