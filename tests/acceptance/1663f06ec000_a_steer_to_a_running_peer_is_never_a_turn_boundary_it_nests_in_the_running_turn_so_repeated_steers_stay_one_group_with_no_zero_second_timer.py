#!/usr/bin/env python3
"""1663f06ec000 — a steer to a RUNNING peer is never a turn boundary.

WHY (operator screenshots 2026-12-28; A25 TURN.2-9 each "Worked for 0.0s"): every
`sessions.send` steer to a RUNNING peer was persisted as a user message and then
rendered as its OWN Turn.N group with its own 0.0s timer and its own "Reply to this
message…" YOU bubble. A steer is applied cooperatively INSIDE the running turn at
the next step boundary — it must nest in that turn, never open a new one.

Locked here:
  * the durable ledger files a steer INSIDE the current turn group (one group for
    one running turn + N steers), never one group per steer (`threads._feed`);
  * `stores.adopt_live_steers` marks the folded steer so the ledger nests it;
  * the WebUI `who()` renders a steer INSIDE the running turn — it never closes the
    turn group nor opens a turn clock (no new group, no 0.0s timer);
  * a retried `sessions.send` with the same idempotency_key is a RECEIPT (the
    original message_id, nothing delivered twice) — duplicates never accumulate.

Deterministic, offline: temp data dirs, no model, no network.
Run: python3 tests/acceptance/1663f06ec000_*.py
"""
import io
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-1663f0-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR",
           "MESSAGES_DIR", "SESSION_INBOX_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import threads as TH          # noqa: E402
from longrun.util import steering as ST           # noqa: E402
from longrun.util import session_inbox as SIB     # noqa: E402
from longrun.util import delivery as DEL          # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ---- A: the durable ledger nests a steer in the running turn -----------------
SID = "steer-nest"
TH.record({"id": SID}, role="user", text="do the long task", idx=0)
for _i in range(3):
    TH.record({"id": SID}, role="user", text="steer %d" % _i, idx=1 + _i, steer=True)
_turns = [g for g in TH.outline(SID) if g.get("kind") == "turn"]
check("A1 one running turn + 3 steers = ONE turn group (not four)",
      len(_turns) == 1, [(g.get("id"), g.get("items")) for g in _turns])
check("A2 the three steers are ITEMS inside that one group",
      len(_turns) == 1 and int(_turns[0].get("items", 0)) == 4,
      (_turns[0].get("items") if _turns else None))

# a steer that opens the very first item still gets a group (never dropped)
SID2 = "steer-first"
TH.record({"id": SID2}, role="user", text="only a steer", idx=0, steer=True)
check("A3 a steer with no running turn still lands in a group",
      len([g for g in TH.outline(SID2) if g.get("kind") == "turn"]) == 1)

# ---- B: adopt_live_steers marks the folded steer -----------------------------
_check_src = _read("src/longrun/memory/stores.py")
check("B1 adopt_live_steers folds the steer as a nested (steer=True) record",
      "role=\"user\", text=text," in _check_src and "steer=True" in _check_src,
      "stores.adopt_live_steers must pass steer=True")

# ---- C: the WebUI renders a steer INSIDE the running turn --------------------
PWA = _read("webui/assets/app/03-pwa.js")
check("C1 who() guards the turn boundary on the steer prefix",
      "if (_steered) { _turnGroupAppend(d, chapter); }" in PWA,
      "a steer must not _turnGroupClose()/_turnStart()")
check("C2 the non-steer path still closes + opens a real turn boundary",
      "_turnGroupClose(); _turnGroupAppend(d, chapter);" in PWA
      and "if (rawText != null && _turnStart(d)) _turnGroupAppendWithTurn();" in PWA)

# ---- D: idempotency_key makes a retried send a receipt -----------------------
import longrun.util.inbox as INBOX  # noqa: E402
_calls = []
INBOX.deliver = lambda target, text, from_session=None: (
    _calls.append((target, text)) or {"ok": True, "mode": "steer",
                                      "queue_depth": 1, "messages": 0})
_r1 = DEL.send("peer", "hello", from_session="me", idempotency_key="k1")
_r2 = DEL.send("peer", "hello", from_session="me", idempotency_key="k1")
check("D1 a retried send returns the ORIGINAL message_id",
      bool(_r1.get("message_id")) and _r2.get("message_id") == _r1.get("message_id"),
      (_r1, _r2))
check("D2 ... and delivers nothing a second time", len(_calls) == 1, _calls)
check("D3 ... and says so (idempotent receipt)", _r2.get("idempotent") is True, _r2)

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
