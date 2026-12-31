#!/usr/bin/env python3
"""93ad19c8adfe (RED) — a PER-SESSION "full approval": one session writes ANYWHERE.

WHY: `registry.resolve_path` lifts the fs allow-list only on the GLOBAL
`approvals.mode=full`. There was no way to open the filesystem boundary for ONE
session without turning FULL on for the whole harness (every session, every
later turn). Wanted: the operator marks one session `trust: full` and ITS fs
tools reach the whole host, while the global mode — and every other session —
stays unchanged.

The slice:
- `sandbox.TRUST_PROFILES` gains `"full"`; `trust_profile("full")` is IDENTICAL
  to `standard` for SANDBOX isolation (backend None, not isolated-required) —
  the profile only lifts the fs/APPROVAL boundary, never the sandbox.
- `registry.approvals_full(session=None)`: True when the global mode is
  full/auto/yolo OR the named session's trust is `full`. Global config is read
  FIRST so the common case adds no per-call session read; the session lookup is
  an in-process cache invalidated by `stores.set_session_trust`.
- `registry.resolve_path(..., session=None)` and `classify(...)` honour it;
  hard-deny/plan-lock (and every earlier gate) still WIN.
- THE DOOR: `POST /api/sessions/<sid>/trust` (operator-only) — no TOOL sets it.

This pin proves (a) full writes OUTSIDE the workspace, (b) standard still
refused, (c) the `.env` hard-deny still DENIES a full session, (d) `classify`
is `auto` for a full session but plan-lock still denies it, (e) the global
answer is unchanged when no session is passed, and (f) the hot path does NOT
read the session file when the global mode already answers.

Deterministic: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/93ad19c8adfe_per_session_full_approval_writes_outside_workspace.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-full-93ad-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "SUBAGENT_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores            # noqa: E402
from longrun.tools import registry           # noqa: E402
from longrun.tools import tools as _toolsmod  # noqa: E402

WS = os.path.join(TMP, "workspace")          # the session's workspace
os.makedirs(WS, exist_ok=True)
OUTSIDE = os.path.join(TMP, "outside")       # NOT under the workspace, NOT a root
os.makedirs(OUTSIDE, exist_ok=True)
OUT_FILE = os.path.join(OUTSIDE, "created.txt")
ENV_FILE = os.path.join(WS, ".env")
with open(ENV_FILE, "w", encoding="utf-8") as _fh:
    _fh.write("LONGRUN_TOKEN=secret\n")

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


FULL = stores.get_or_create_session(None, title="full-sess", trust="full")
STD = stores.get_or_create_session(None, title="std-sess", trust="standard")
FULL_ID, STD_ID = FULL["id"], STD["id"]


def fs_write(sid, path, content="hello\n"):
    return _toolsmod._fs_write({"path": path, "content": content, "workspace": WS,
                                "_session": sid}, sid)


# ── A · the full session writes OUTSIDE its workspace ───────────────────────
out_a = fs_write(FULL_ID, OUT_FILE)
check("A1 a full session writes a file OUTSIDE its workspace",
      out_a.get("ok") is True and os.path.isfile(OUT_FILE), repr(out_a)[:160])

# ── B · a standard session is still refused outside ─────────────────────────
out_b = fs_write(STD_ID, os.path.join(OUTSIDE, "std.txt"))
check("B1 a standard session is REFUSED outside its workspace",
      out_b.get("ok") is False and "outside allowed roots" in str(out_b.get("error")),
      repr(out_b)[:160])
check("B2 the standard session's file was NOT created",
      not os.path.isfile(os.path.join(OUTSIDE, "std.txt")))

# ── C · the hard-deny still DENIES a full session ───────────────────────────
deny = registry.deny_hit("fs.write", {"path": ENV_FILE})
check("C1 the .env hard-deny names a rule for fs.write", bool(deny), repr(deny))
dec_c, why_c = registry.classify("fs.write", {"path": ENV_FILE, "_session": FULL_ID})
check("C2 classify DENIES a full session on .env (hard-deny is absolute)",
      dec_c == "denied", "%s :: %s" % (dec_c, why_c))

# ── D · classify: auto for full, plan-lock still denies it ──────────────────
BENIGN = os.path.join(OUTSIDE, "benign.txt")
dec_d, why_d = registry.classify("fs.write", {"path": BENIGN, "_session": FULL_ID})
check("D1 classify returns 'auto' for a full session",
      dec_d == "auto" and "session trust=full" in why_d, "%s :: %s" % (dec_d, why_d))
stores.set_plan_mode(FULL_ID, True)
dec_d2, why_d2 = registry.classify("fs.write", {"path": BENIGN, "_session": FULL_ID})
check("D2 plan-lock STILL denies a full session (lock beats the fast path)",
      dec_d2 == "denied" and "plan mode" in why_d2, "%s :: %s" % (dec_d2, why_d2))
stores.set_plan_mode(FULL_ID, False)

# ── E · the GLOBAL answer is unchanged when no session is passed ────────────
_saved_cfg = registry.load_config
registry.load_config = lambda *a, **k: {"approvals": {"mode": "normal"}}
try:
    check("E1 approvals_full(None) is False with a normal global mode",
          registry.approvals_full(None) is False)
    check("E2 approvals_full(<full session>) is still True (per-session only)",
          registry.approvals_full(FULL_ID) is True)
    p, err = registry.resolve_path(OUT_FILE, session=None, base=WS)
    check("E3 resolve_path with NO session keeps the allow-list (refuses outside)",
          p is None and "outside allowed roots" in str(err), repr(err))
    p2, err2 = registry.resolve_path(OUT_FILE, session=FULL_ID, base=WS)
    check("E4 resolve_path WITH the full session opens the boundary",
          err2 is None and p2 == os.path.realpath(OUT_FILE), repr(err2))
finally:
    registry.load_config = _saved_cfg

# ── F · the hot path does NOT read the session file when the global answers ──
# Creating a session starts a daemon context-backfill worker that reads session
# files for unrelated reasons; stop it so ONLY our hot path is measured.
_backfill_stop = getattr(stores, "_CTX_BACKFILL_STOP", None)
_backfill_worker = getattr(stores, "_CTX_BACKFILL_WORKER", None)
if _backfill_stop is not None:
    _backfill_stop.set()
if _backfill_worker is not None:
    _backfill_worker.join(timeout=5.0)

_calls = {"n": 0}
_real_load = stores.load_session


def _boom(sid):
    _calls["n"] += 1
    raise AssertionError("load_session must not be called on the global fast path")


# Global `full` answers from config alone: 20000 resolve_path calls must never
# touch a session file (every session keyed here is cold/fresh).
stores.load_session = _boom
registry.load_config = lambda *a, **k: {"approvals": {"mode": "full"}}
try:
    for _ in range(20000):
        registry.resolve_path(OUT_FILE, session="F-session-fresh", base=WS)
    check("F1 global-full never reads the session file (20000 calls)",
          _calls["n"] == 0, "load_session calls=%d" % _calls["n"])
finally:
    stores.load_session = _real_load
    registry.load_config = _saved_cfg

# A warm cache answers a session lookup with NO further file reads: one real
# read (warm-up), then 20000 in-memory hits.
registry.load_config = lambda *a, **k: {"approvals": {"mode": "normal"}}
registry.invalidate_session_trust(FULL_ID)
registry.approvals_full(FULL_ID)              # warm-up: the ONE real read
_calls["n"] = 0
stores.load_session = _boom
try:
    for _ in range(20000):
        registry.approvals_full(FULL_ID)
    check("F2 a cached session answers with NO further file read (20000 calls)",
          _calls["n"] == 0, "load_session calls=%d" % _calls["n"])
finally:
    stores.load_session = _real_load
    registry.load_config = _saved_cfg

print("---")
print("%d/%d PASS" % (len(CHECKS) - len(FAILED), len(CHECKS)))
sys.exit(1 if FAILED else 0)
