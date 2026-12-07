#!/usr/bin/env python3
"""95321bd2a517 — the per-session OFFLOAD folder is swept when its owner is gone.

The boot sweep moves a gone session's per-session FOLDERS to trash
(`stores.sweep_session_folders`, 725f250ea9e0) and FILES (`sweep_session_files`, 24c0503f2a78).
The rule is the module's own: an artifact whose OWNER is gone is unreachable and
"must not pile up in the data home". `offload/` — written by
`offload_observation` as `offload/<sid>/`, the SAME shape as `sandbox` and
`attachments` — was MISSED from the folder list, so a session that disappeared
WITHOUT the delete path (`purge_offload`) left its folder forever. Measured
2026-12-01 in the LIVE data home: **49 of 88 `offload/<sid>/` had no live
session**.

  A  an orphan `offload` folder (owner gone, past the grace) moves to trash
  B  a LIVE session's offload folder and a FRESH orphan (inside the grace) stay
  C  `offload` is one of the swept per-session folder stores (one truth)
  D  the siblings (`attachments`, `sandbox`) are swept the same way
  E  the recovery is the TRASH (recoverable), never unlink
  F  `dry_run` lists the victims without moving them
  G  no sessions dir → an explicit error

Deterministic: temp stores, no model, no network, no server.
Run: python3 tests/acceptance/95321bd2a517_offload_orphan_sweep.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-v1390-")
os.environ["LONGRUN_DATA_DIR"] = TMP
SD = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SESSIONS_DIR"] = SD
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


OLD = time.time() - 40 * 86400          # well past the 14-day grace
NOW = time.time()


def make_folder(sub, sid, old=True):
    d = os.path.join(TMP, sub, sid)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "001_tool.txt"), "w", encoding="utf-8") as fh:
        fh.write("payload\n")
    t = OLD if old else NOW
    os.utime(d, (t, t))
    return d


def live_session(sid):
    with open(os.path.join(SD, sid + ".json"), "w", encoding="utf-8") as fh:
        fh.write("{}")


# A live session S1; orphans O1 (old), O2 (fresh).
live_session("S1")
make_folder("offload", "S1", old=True)      # live owner — MUST stay
make_folder("offload", "O1", old=True)      # orphan, past grace — swept
make_folder("offload", "O2", old=False)     # orphan, inside grace — stays
make_folder("sandbox", "O1", old=True)
make_folder("attachments", "O1", old=True)

# ── C · the list includes offload (one truth) ───────────────────────────────
check("C1 `offload` is a swept per-session folder store",
      "offload" in stores.SESSION_FOLDER_STORES, stores.SESSION_FOLDER_STORES)

# ── F · dry_run lists without moving ────────────────────────────────────────
dry = stores.sweep_session_folders(dry_run=True)
listed = set(dry.get("removed") or [])
check("F1 dry_run lists the orphan offload", "offload/O1" in listed, sorted(listed))
check("F2 dry_run did NOT move it", os.path.isdir(os.path.join(TMP, "offload", "O1")))

# ── A + E · the real sweep ──────────────────────────────────────────────────
res = stores.sweep_session_folders()
check("A1 the sweep ran", res.get("ok") is True, res)
check("A2 the orphan offload folder is gone",
      not os.path.isdir(os.path.join(TMP, "offload", "O1")))
check("E1 recovery is the trash (recoverable, not unlinked)",
      os.path.isdir(os.path.join(TMP, "trash", "O1")), os.listdir(os.path.join(TMP, "trash")) if os.path.isdir(os.path.join(TMP, "trash")) else "no trash")

# ── H · three SAME-NAMED folders all reach the trash (no leak, no overwrite) ─
_tnames = os.listdir(os.path.join(TMP, "trash")) if os.path.isdir(os.path.join(TMP, "trash")) else []
_o1 = [n for n in _tnames if n == "O1" or n.endswith("-O1")]
check("H1 all three same-named orphans reached the trash (none leaked)",
      len(_o1) >= 3, _tnames)
check("H2 every trashed folder still holds its payload (none overwritten)",
      all(os.path.isfile(os.path.join(TMP, "trash", n, "001_tool.txt")) for n in _o1),
      _o1)

# ── B · a live owner and a fresh orphan stay ────────────────────────────────
check("B1 a LIVE session's offload folder is kept",
      os.path.isdir(os.path.join(TMP, "offload", "S1")))
check("B2 a FRESH orphan (inside the grace) is kept",
      os.path.isdir(os.path.join(TMP, "offload", "O2")))

# ── D · the siblings are swept the same way ─────────────────────────────────
check("D1 the orphan sandbox folder is swept",
      not os.path.isdir(os.path.join(TMP, "sandbox", "O1")))
check("D2 the orphan attachments folder is swept",
      not os.path.isdir(os.path.join(TMP, "attachments", "O1")))

# ── G · no sessions dir → explicit error ────────────────────────────────────
os.rename(SD, SD + ".moved")
try:
    res2 = stores.sweep_session_folders()
    check("G1 no sessions dir → an explicit error", res2.get("ok") is False, res2)
finally:
    os.rename(SD + ".moved", SD)

print("---")
ok = len(CHECKS) - len(FAILED)
print("95321bd2a517: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
