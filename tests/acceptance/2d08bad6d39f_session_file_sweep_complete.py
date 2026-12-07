#!/usr/bin/env python3
"""2d08bad6d39f — the per-session FILE sweep covers EVERY purely session-keyed store.

`stores.sweep_session_files` (24c0503f2a78) moves a gone session's derived per-session
FILES to trash — the module's own rule: an artifact whose OWNER is gone is
unreachable and "must not pile up in the data home". A store audit (2d08bad6d39f,
2026-12-01) found TWO purely session-keyed stores still missing from the list:
the goal record (`goals/<sid>.json`, `plan/goal.py`) and the per-session ROLE.md
(`roles/<sid>.md`, `orchestrate/roles.py`). Both are read only for a LIVE session,
so an orphan is dead weight. They now join the sweep, their path anchors moved to
`util/paths.py` (the ONE place for path anchors) so both the writer and the sweep
name them once.

Two stores are DELIBERATELY left out and pinned here so a future "completeness"
edit cannot add them by mistake: `costs/<sid>.json` is a HISTORICAL ledger summed
across the whole directory (`tools/promoted/cost.py`), and `edits/<key>.json` is
MIXED-key (a session id OR a run id, `tools/tools.py`).

  A  the sweep lists the goal + role stores, and each writer resolves the SAME anchor
  B  an orphan goal/role file is swept; a live session's and a fresh orphan's stay
  C  the recovery is the TRASH (recoverable), never unlink
  D  `costs/` and `edits/` are NOT swept (historical / mixed-key, deliberate)
  E  `dry_run` lists the victims without moving them

Deterministic: temp stores, no model, no network, no server.
Run: python3 tests/acceptance/2d08bad6d39f_session_file_sweep_complete.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-v1391-")
GOALS = os.path.join(TMP, "goals")
ROLES = os.path.join(TMP, "roles")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_GOALS_DIR"] = GOALS
os.environ["LONGRUN_ROLES_DIR"] = ROLES
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "threads", "goals", "roles", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)

from longrun.memory import stores          # noqa: E402
from longrun.util import paths             # noqa: E402
from longrun.plan import goal              # noqa: E402
from longrun.orchestrate import roles      # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


OLD = time.time() - 40 * 86400          # well past the 14-day grace
NOW = time.time()


def make(sub, name, old=True):
    p = os.path.join(TMP, sub, name)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("x\n")
    t = OLD if old else NOW
    os.utime(p, (t, t))


with open(os.path.join(TMP, "sessions", "S1.json"), "w", encoding="utf-8") as fh:
    fh.write("{}")
make("goals", "O1.json")                 # orphan, old  → swept
make("goals", "O2.json", old=False)      # orphan, fresh → kept
make("goals", "S1.json")                 # live owner → kept
make("roles", "O1.md")                   # orphan, old  → swept
make("roles", "S1.md")                   # live owner → kept

_roots = [r for r, _ in stores.SESSION_FILE_STORES]

# ── A · the sweep lists them, and the writers name the SAME anchor ──────────
check("A1 the goal store is swept", GOALS in _roots, _roots)
check("A2 the role store is swept", ROLES in _roots, _roots)
check("A3 goal._dir() is the ONE anchor", goal._dir() == paths.GOALS_DIR, goal._dir())
check("A4 roles.roles_dir() is the ONE anchor", roles.roles_dir() == paths.ROLES_DIR,
      roles.roles_dir())

# ── D · the deliberate exclusions ───────────────────────────────────────────
check("D1 costs/ is NOT swept (a historical ledger)", os.path.join(paths.DATA_DIR, "costs") not in _roots)
check("D2 edits/ is NOT swept (mixed session/run keys)", os.path.join(paths.DATA_DIR, "edits") not in _roots)

# ── E · dry_run lists without moving ────────────────────────────────────────
dry = stores.sweep_session_files(dry_run=True)
listed = set(dry.get("removed") or [])
check("E1 dry_run lists the orphan goal", "goals/O1.json" in listed, sorted(listed))
check("E2 dry_run lists the orphan role", "roles/O1.md" in listed, sorted(listed))
check("E3 dry_run did NOT move them",
      os.path.isfile(os.path.join(GOALS, "O1.json")) and os.path.isfile(os.path.join(ROLES, "O1.md")))

# ── B + C · the real sweep ──────────────────────────────────────────────────
res = stores.sweep_session_files()
check("B1 the sweep ran", res.get("ok") is True, res)
check("B2 the orphan goal file is gone", not os.path.isfile(os.path.join(GOALS, "O1.json")))
check("B3 the orphan role file is gone", not os.path.isfile(os.path.join(ROLES, "O1.md")))
check("B4 a LIVE session's goal + role are kept",
      os.path.isfile(os.path.join(GOALS, "S1.json")) and os.path.isfile(os.path.join(ROLES, "S1.md")))
check("B5 a FRESH orphan goal is kept", os.path.isfile(os.path.join(GOALS, "O2.json")))
check("C1 recovery is the trash (recoverable)",
      os.path.isfile(os.path.join(TMP, "trash", "O1.json"))
      or os.path.isfile(os.path.join(TMP, "trash", "O1.md")),
      os.listdir(os.path.join(TMP, "trash")) if os.path.isdir(os.path.join(TMP, "trash")) else "no trash")

print("---")
ok = len(CHECKS) - len(FAILED)
print("2d08bad6d39f: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
