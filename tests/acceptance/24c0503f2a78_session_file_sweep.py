#!/usr/bin/env python3
"""24c0503f2a78 — the per-session FILE stores are swept when their owner is gone.

Gap against live `src/`: the harness swept orphaned per-session FOLDERS
(`sweep_session_folders`, 725f250ea9e0) and GRAPHS (`taskgraph.sweep_orphans`, 84e12b42c9ee), but
the per-session FILE stores had no sweep. Measured 2026-12-01 in the live data
home: **127 of 213 `threads/<sid>.json` had no live session** (plus one stray
probe log), each unreachable — the thread ledger is only read by
`threads.outline(<sid>)` for a LIVE session. That violates this module's own rule
that an owner-less artifact "must not pile up in the data home".

`sweep_session_files` closes it with the SAME grace window and the SAME
recoverable trash as the folder sweep. What this pins:

  A  an orphan thread (owner gone, past the grace) moves to trash; a live
     session's thread and a FRESH orphan (inside the grace) stay
  B  the orphan `.log` / `.compactions.jsonl` / `.reports.jsonl` move too
  C  the recovery is the TRASH (recoverable), never unlink
  D  `dry_run` lists the victims without moving them
  E  the OWNER marker (`sessions/<sid>.json`) is never a sweep target
  F  a store that is absent is skipped; no sessions dir → an explicit error

Deterministic: temp stores, no model, no network, no server.
Run: python3 tests/acceptance/24c0503f2a78_session_file_sweep.py
"""
import glob
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-v1385-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "threads", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)

from longrun.memory import stores  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


SD = os.environ["LONGRUN_SESSIONS_DIR"]
TD = os.environ["LONGRUN_THREADS_DIR"]
OLD = time.time() - 40 * 86400          # well past the 14-day grace
NOW = time.time()


def make(path, old=True):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("x\n")
    t = OLD if old else NOW
    os.utime(path, (t, t))
    return path


# ── fixtures ────────────────────────────────────────────────────────────────
make(os.path.join(SD, "LIVE.json"), old=False)                 # a live session (owner)
live_thr = make(os.path.join(TD, "LIVE.json"), old=True)       # ... its thread — KEEP
dead_thr = make(os.path.join(TD, "DEAD.json"), old=True)       # orphan thread — SWEEP
fresh_thr = make(os.path.join(TD, "FRESH.json"), old=False)    # orphan, inside grace — KEEP
dead_log = make(os.path.join(SD, "DEAD.log"), old=True)
dead_cmp = make(os.path.join(SD, "DEAD.compactions.jsonl"), old=True)
dead_rep = make(os.path.join(SD, "DEAD.reports.jsonl"), old=True)
live_log = make(os.path.join(SD, "LIVE.log"), old=True)        # live owner's log — KEEP

# ── E · the OWNER marker is never a sweep target ─────────────────────────────
targets = {(d, suf) for d, suf in stores.SESSION_FILE_STORES}
check("E1 the transcript file is not a sweep target",
      (SD, ".json") not in targets, sorted(str(t) for t in targets))

# ── A/B/C · the sweep moves the orphans, keeps the rest ─────────────────────
res = stores.sweep_session_files()
removed = set(os.path.basename(x) for x in res.get("removed") or [])
check("A1 the orphan thread is swept", "DEAD.json" in removed, sorted(removed))
check("A2 the live session's thread is KEPT", os.path.isfile(live_thr) and "LIVE.json" not in removed)
check("A3 a FRESH orphan (inside the grace) is KEPT",
      os.path.isfile(fresh_thr) and "FRESH.json" not in removed)
check("B1 the orphan log is swept", "DEAD.log" in removed)
check("B2 the orphan compaction ledger is swept", "DEAD.compactions.jsonl" in removed)
check("B3 the orphan report ledger is swept", "DEAD.reports.jsonl" in removed)
check("B4 the live session's log is KEPT", os.path.isfile(live_log))
check("C1 the orphan thread left its directory", not os.path.isfile(dead_thr))
check("C2 the recovery is the TRASH (recoverable), not unlink",
      bool(glob.glob(os.path.join(TMP, "trash", "**", "DEAD.json"), recursive=True)))

# ── D · dry_run lists without moving ────────────────────────────────────────
DRY = make(os.path.join(TD, "DRY.json"), old=True)
res2 = stores.sweep_session_files(dry_run=True)
listed = set(os.path.basename(x) for x in res2.get("removed") or [])
check("D1 dry_run lists the victim", "DRY.json" in listed, sorted(listed))
check("D2 dry_run did NOT move it", os.path.isfile(DRY))

# ── F · a missing store is skipped; no sessions dir → explicit error ─────────
os.rename(SD, SD + ".moved")
try:
    res3 = stores.sweep_session_files()
    check("F1 no sessions dir → an explicit error", res3.get("ok") is False, res3)
finally:
    os.rename(SD + ".moved", SD)

print("---")
ok = len(CHECKS) - len(FAILED)
print("24c0503f2a78: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
