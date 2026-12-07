#!/usr/bin/env python3
"""786b63595551 (RED) — the routine registry and the price cache are not agent-writable.

Two data-home files the harness reads LIVE but that were open on every door:
  * `data/routines.json` (`orchestrate/routines.py`, `LONGRUN_ROUTINES_FILE`) is the durable
    ROUTINE registry — the named, scheduled automations. A write would let an agent register
    or rewrite a routine that fires later (a persistence foothold), or clear the operator's.
    It is operator config (Settings ▸ Automation) and the app writes it IN-PROCESS.
  * `data/prices.json` (`model/costs.py`, `LONGRUN_PRICES_FILE`) is the model-price CACHE
    written by `refresh_openrouter` and read to price every turn — a write would falsify
    the cost accounting the operator and the RSI loop read. The app refreshes it in-process.
Probed live before the fix: every door (`>>`, `rm`, `python3 -c`, `fs.write`, `fs.edit`) of
either returned `auto`, and `check_python_write(open('<store>','w'))` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of either is hard-DENIED;
  B) an `fs.write` / `fs.edit` of either is hard-DENIED;
  C) the `python.run` door denies a write into either;
  D) a read, `data/memory` (agent-owned) and an ordinary file stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/786b63595551_routine_and_price_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1418-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_ROUTINES_FILE"] = os.path.join(TMP, "data", "routines.json")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "data", "prices.json")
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


FILES = ("data/routines.json", "data/prices.json")

# ── A · a shell write/removal of a record is denied ─────────────────────────
for f in FILES:
    ok, why = shell_denied("echo x >> %s" % f)
    check("A shell redirect denied: %s" % f, ok, why)
    ok, why = shell_denied("rm %s" % f)
    check("A shell rm denied: %s" % f, ok, why)
    ok, why = shell_denied("python3 -c \"open('%s','w').write('x')\"" % f)
    check("A interpreter write denied: %s" % f, ok, why)

# ── B · an fs.write / fs.edit of a record is denied ─────────────────────────
for f in FILES:
    for tool in ("fs.write", "fs.edit"):
        ok, why = fs_denied(tool, f)
        check("B %s denied: %s" % (tool, f), ok, why)

# ── C · the python.run door denies a write into either store ────────────────
for f in FILES:
    abs_p = os.path.join(TMP, f)
    ok, why = py_denied('open(%r, "w").write("x")' % abs_p, REPO)
    check("C1 python.run absolute write denied: %s" % f, ok, why)
    ok, why = py_denied('open(%r, "w").write("x")' % f, TMP)
    check("C2 python.run relative write denied: %s" % f, ok, why)
    check("C3 _store_targets() names %s" % f,
          os.path.realpath(abs_p) in MG._store_targets())

# ── D · reads + agent-owned areas stay open ─────────────────────────────────
ok, _ = shell_denied("cat data/routines.json")
check("D1 a read of the routine registry is allowed", not ok)
ok, _ = shell_denied("cat data/prices.json")
check("D2 a read of the price cache is allowed", not ok)
ok, _ = shell_denied("echo x >> notes.md")
check("D3 an ordinary workspace file is allowed", not ok)
ok, _ = shell_denied("echo x >> data/memory/x.json")
check("D4 data/memory (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/runs/x.json")
check("D5 an already-denied store is unchanged", ok)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
