#!/usr/bin/env python3
"""7a57f3e4b097 (RED) — the event log's SQLite SIDECAR files are covered by the store deny.

`events.db` is the harness's audit log (every run, event, approval). SQLite keeps a
write-ahead log and a shared-memory file beside it (`events.db-wal`, `events.db-shm`,
and `events.db-journal` in rollback mode) — corrupting a sidecar corrupts the log the
same way editing the DB does.

The deny missed them because its two rods measure differently:
  * the SHELL rule is unanchored (`data/(...|events\\.db|...)`), so it happens to catch
    `events.db-wal` — the shell door was fine;
  * the `fs.write`/`fs.edit` rule is `(^|/)data/events\\.db$` — `$` anchors at `.db`, so
    the sidecars do not match;
  * `matrix_guard._store_targets()` holds the FILE `events.db`, and `_is_store` matches
    `rp == root or rp.startswith(root + os.sep)` — a sibling `events.db-wal` matches
    neither, so the `python.run` door allowed it.
Probed live before the fix: `fs.write data/events.db-wal` → `required`;
`check_python_write(open('<store>events.db-wal','w'))` → `(True, '')`.

Contract:
  A) an `fs.write` / `fs.edit` of `events.db` / `-wal` / `-shm` / `-journal` is hard-DENIED;
  B) the `python.run` door denies a write into a sidecar;
  C) a READ stays allowed; a name that merely starts with `events.db` (`events.dbx`,
     `events.db-old`) is not over-blocked.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/7a57f3e4b097_eventsdb_sidecar_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1411-")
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


def fs_denied(tool, path):
    d, r = REG.classify(tool, {"path": path})
    return d == "denied" and "hard-deny" in r, r


def py_denied(code, ws):
    ok, why = MG.check_python_write(code, workspace=ws)
    return (not ok) and "STORE_PROTECTED" in why, why


SIDECARS = ("data/events.db", "data/events.db-wal", "data/events.db-shm",
            "data/events.db-journal")

# ── A · fs.write / fs.edit of the DB and every sidecar is denied ─────────────
for f in SIDECARS:
    for tool in ("fs.write", "fs.edit"):
        ok, why = fs_denied(tool, f)
        check("A %s denied: %s" % (tool, f), ok, why)

# ── B · the python.run door denies a write into a sidecar ────────────────────
for name in ("events.db-wal", "events.db-shm"):
    p = os.path.join(TMP, "data", name)
    ok, why = py_denied('open(%r, "w").write("x")' % p, REPO)
    check("B python.run denied: %s" % name, ok, why)
check("B _store_targets() names the sidecars",
      os.path.join(os.path.realpath(os.path.join(TMP, "data")), "events.db-wal")
      in MG._store_targets())

# ── C · reads + look-alikes stay open ────────────────────────────────────────
d, _ = REG.classify("shell.exec", {"command": "cat data/events.db-wal"})
check("C1 a read of a sidecar is allowed", d != "denied")
for f in ("data/events.dbx", "data/events.db-old"):
    ok, why = fs_denied("fs.write", f)
    check("C2 not over-blocked: %s" % f, not ok, why)
ok, _ = py_denied('open("out/report.md", "w")', REPO)
check("C3 an ordinary python workspace write is allowed", not ok)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
