#!/usr/bin/env python3
"""b1cefb7c5e72 (RED) — the self-improvement ledgers are not agent-writable.

Two top-level data-home ledgers feed/record the RSI loop and were the last
harness records still open:
  * `data/memory_attribution.json` (`memory/attribution.py`, `LONGRUN_MEMORY_ATTRIBUTION`)
    records how often each memory `mid` was USED — it is the signal the
    self-improvement loop reads to weigh a memory; inflating it poisons that signal.
  * `data/optimizer_runs.jsonl` (`evolve/optimizer.py`, `LONGRUN_OPTIMIZER_LOG`) is the
    optimizer's own audit trail (read by `forge.py optimizer runs`, IR-5); rewriting it
    hides that RSI loop's history.
Probed live before the fix: `echo x >> data/memory_attribution.json` / `optimizer_runs.jsonl`
→ `auto`; `check_python_write(open('<store>/optimizer_runs.jsonl','w'))` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of either is hard-DENIED;
  B) an `fs.write` / `fs.edit` of either is hard-DENIED;
  C) the `python.run` door denies a write into the live optimizer log;
  D) reads, `data/memory` (agent-owned) and an ordinary file stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/b1cefb7c5e72_selfimprove_ledger_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1412-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_MEMORY_ATTRIBUTION"] = os.path.join(TMP, "data", "memory_attribution.json")
os.environ["LONGRUN_OPTIMIZER_LOG"] = os.path.join(TMP, "data", "optimizer_runs.jsonl")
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


LEDGERS = ("data/memory_attribution.json", "data/optimizer_runs.jsonl")

# ── A · a shell write/removal of a ledger is denied ─────────────────────────
for f in LEDGERS:
    ok, why = shell_denied("echo x >> %s" % f)
    check("A shell redirect denied: %s" % f, ok, why)
    ok, why = shell_denied("rm %s" % f)
    check("A shell rm denied: %s" % f, ok, why)
ok, why = shell_denied("python3 -c \"open('data/optimizer_runs.jsonl','w').write('x')\"")
check("A interpreter write of the optimizer log denied", ok, why)

# ── B · an fs.write / fs.edit of a ledger is denied ─────────────────────────
for f in LEDGERS:
    for tool in ("fs.write", "fs.edit"):
        ok, why = fs_denied(tool, f)
        check("B %s denied: %s" % (tool, f), ok, why)

# ── C · the python.run door denies a write into the live optimizer log ──────
OPT = os.path.join(TMP, "data", "optimizer_runs.jsonl")
ok, why = py_denied('open(%r, "w").write("x")' % OPT, REPO)
check("C1 python.run absolute optimizer-log write denied", ok, why)
ok, why = py_denied('open("data/optimizer_runs.jsonl", "w").write("x")', TMP)
check("C2 python.run relative optimizer-log write denied", ok, why)
check("C3 _store_targets() names the optimizer log",
      os.path.realpath(OPT) in MG._store_targets())

# ── D · reads + agent-owned areas stay open ─────────────────────────────────
ok, _ = shell_denied("cat data/optimizer_runs.jsonl")
check("D1 a read of the optimizer log is allowed", not ok)
ok, _ = shell_denied("echo x >> notes.md")
check("D2 an ordinary workspace file is allowed", not ok)
ok, _ = shell_denied("echo x >> data/memory/x.json")
check("D3 data/memory (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/runs/x.json")
check("D4 an already-denied store is unchanged", ok)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
