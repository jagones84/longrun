#!/usr/bin/env python3
"""d03cdd488101 — the WRITE file door obeys the same hard-deny as the `fs.write` TOOL.

Gap against live `src/`: 9aaea934e791 wired the operator's READ/PREVIEW doors
(`GET /api/fs/read|structured|sheet|raw`) through the ONE hard-deny judge
(`api_v02._fs_deny` -> `registry.deny_hit`), so the repo `.env` has a single
answer. The WRITE door was missed: `POST /api/fs/write` (`api_v02.fs_write`,
the editor's Save) never consulted the judge, so a path the `fs.write` TOOL
refuses — the repo `.env` (the API bearer + every provider key), the policy
overlay, the run/transcript stores — could still be OVERWRITTEN through the API.
One rule, two answers (measured: `registry.deny_hit("fs.write", {".env"})` names
the rule, but `inspect.getsource(fs_write)` holds no `_fs_deny` call).

What this pins:

  A  `fs_write` on a `.env` path is DENIED and the file is NOT modified
  B  the deny is the SAME rule the `fs.write` tool publishes (one judge)
  C  a normal file still writes (the guard is not a blanket refusal)
  D  the READ door still denies `.env` (no regression of the 9aaea934e791 fix)
  E  fail-CLOSED: an empty/unknown path never reaches the write

Deterministic: temp roots, no model, no network, no server.
Run: python3 tests/acceptance/d03cdd488101_fs_write_deny.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-v1383-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "SUBAGENT_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
# The temp dir IS the only browse root, so every path below is otherwise allowed.
os.environ["LONGRUN_BROWSE_ROOTS"] = TMP

from longrun.core import api_v02  # noqa: E402
from longrun.tools import registry  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


ENV = os.path.join(TMP, ".env")
with open(ENV, "w", encoding="utf-8") as fh:
    fh.write("LONGRUN_TOKEN=secret\nOPENROUTER_API_KEY=secret\n")
NOTES = os.path.join(TMP, "notes.txt")
with open(NOTES, "w", encoding="utf-8") as fh:
    fh.write("original\n")

# ── A · the write door refuses a hard-denied path ───────────────────────────
out = api_v02.fs_write({"path": ENV, "content": "TAMPERED", "session": "s"})
check("A1 fs_write on .env is denied",
      isinstance(out, dict) and out.get("error", "").startswith("denied"), repr(out)[:160])
with open(ENV, encoding="utf-8") as fh:
    body = fh.read()
check("A2 the .env file is NOT modified", "TAMPERED" not in body and "secret" in body, body[:40])

# ── B · the deny is the SAME rule the fs.write tool publishes ────────────────
rule = registry.deny_hit("fs.write", {"path": ENV})
check("B1 the fs.write tool names the rule for the same path", bool(rule), repr(rule))
check("B2 the door's refusal quotes that rule", rule in out.get("error", ""), out.get("error", ""))

# ── C · a normal file still writes ──────────────────────────────────────────
out2 = api_v02.fs_write({"path": NOTES, "content": "updated\n", "session": "s"})
with open(NOTES, encoding="utf-8") as fh:
    nbody = fh.read()
check("C1 a normal file writes", out2.get("ok") is True and nbody == "updated\n", repr(out2))

# ── D · the READ door still denies (no regression of 9aaea934e791) ─────────────────
r = api_v02.fs_read({"path": ENV})
check("D1 fs_read on .env is still denied",
      isinstance(r, dict) and r.get("error", "").startswith("denied"), repr(r)[:160])

# ── E · fail-CLOSED / no path never writes ──────────────────────────────────
e1 = api_v02.fs_write({"content": "x"})
e2 = api_v02.fs_write({"path": "", "content": "x"})
check("E1 an empty path is refused",
      e1.get("error") and e2.get("error"), repr(e1)[:120] + " | " + repr(e2)[:120])

print("---")
ok = sum(1 for c in CHECKS if c not in FAILED)
print("%d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
