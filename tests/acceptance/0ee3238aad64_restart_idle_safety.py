#!/usr/bin/env python3
"""0ee3238aad64 — the harness restart is IDLE-SAFE: it never kills another session's turn.

Operator (2026-12-04): a parallel `telegram` merge-restart guillotined the
architect's in-flight turn three times — the architect session showed
"previous turn was interrupted by a service restart" (23:17:51 / 23:23:12 /
23:27:51) while the operator typed "perchè ti sei fermato!!". The improvement
ledger named the caller: `harness.restart_scheduled` with `session=telegram` at
23:15:22, 23:22:28, 23:27:15 — each one `os._exit(0)`d the WHOLE process, and so
every running turn in every session.

The rule (`Never kill an agent turn`, AGENTS.md) is now ENFORCED in code: when a
session OTHER than the requester has a turn in flight, `restart.schedule_restart`
does NOT exit at once — the durable ticket is written and the exit is DEFERRED
until that set is empty (bounded by `runtime.restart_idle_wait_secs`). The
requester's OWN turn is excluded: a self-restart still exits at once, and its
ticket resumes it.

Deterministic: no model, no network, no server. `os._exit` is replaced by a flag
in-process, and the real exit is exercised in a subprocess.

Run: python3 tests/acceptance/0ee3238aad64_restart_idle_safety.py
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1610-")
DATA = os.path.join(TMP, "data")
os.makedirs(DATA, exist_ok=True)
os.environ["LONGRUN_DATA_DIR"] = DATA
os.environ["LONGRUN_RESTART_IDLE_WAIT"] = "1800"
# 2026-12-08: this file's subject is the IDLE-SAFE wait, not the (new) same-build
# guard: the test process serves the same checkout, so the guard would refuse every
# request below. It is exercised by its own test; here it is switched off.
os.environ["LONGRUN_RESTART_SAME_BUILD"] = "0"
sys.path.insert(0, SRC)

from longrun.core import inflight, restart   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# `_arm_exit` is the ONE place that exits; replace it so the test process survives
# while still recording every decision to exit. `_deferred_restart` is replaced for
# the BRANCH checks (so no background thread runs); the REAL one is kept for the
# wait/forced checks below.
armed = []
_real_arm = restart._arm_exit
restart._arm_exit = lambda *a, **k: armed.append(True)
restart._POLL_SECS = 0.05
real_deferred = restart._deferred_restart
deferred_calls = []
restart._deferred_restart = lambda path, sid, wait: deferred_calls.append(
    {"path": path, "session": sid, "wait": wait})
TICKET = restart._ticket_path()


def _ticket():
    try:
        with open(TICKET, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def _write_ticket(sid):
    with open(TICKET, "w", encoding="utf-8") as fh:
        json.dump({"session_id": sid, "reason": "t", "ts": 0}, fh)


try:
    # --- A: only the requester is running -> exit at once (self-restart) ------
    inflight.begin("me")
    armed.clear()
    deferred_calls.clear()
    res = restart.schedule_restart(session_id="me", reason="self")
    check("A1 a self-restart (only the requester runs) exits at once, no defer",
          res.get("ok") is True and not res.get("deferred")
          and armed == [True] and deferred_calls == [], (res, armed, deferred_calls))

    # --- B: another session runs -> DEFER, never kill its turn ----------------
    inflight.begin("other")
    armed.clear()
    deferred_calls.clear()
    res = restart.schedule_restart(session_id="me", reason="merge")
    check("B1 a restart requested while another session runs is DEFERRED (no exit)",
          res.get("ok") is True and res.get("deferred") is True
          and res.get("running") == ["other"] and armed == []
          and len(deferred_calls) == 1 and deferred_calls[0]["session"] == "me",
          (res, armed, deferred_calls))
    check("B2 the durable ticket is already written when the exit is deferred",
          _ticket().get("session_id") == "me", _ticket())

    # --- C: the deferred exit fires only AFTER the other session goes idle ----
    armed.clear()
    _t = threading.Thread(target=lambda: (time.sleep(0.3), inflight.end("other")))
    _t.start()
    t0 = time.time()
    real_deferred(TICKET, "me", 30)
    waited = time.time() - t0
    _t.join()
    check("C1 the deferred exit waits until the other session is idle",
          armed == [True] and waited >= 0.25, (armed, waited))

    # --- D: the bound is a safety valve -> force after it elapses -------------
    inflight.begin("other")            # 'other' never goes idle here
    armed.clear()
    t0 = time.time()
    real_deferred(TICKET, "me", 0.2)
    forced_after = time.time() - t0
    check("D1 after the bound elapses the restart forces anyway (a stuck turn "
          "cannot block it forever)",
          armed == [True] and 0.15 <= forced_after < 5, (armed, forced_after))
    inflight.end("other")

    # --- E: wait=0 restores the old behaviour (never defer) -------------------
    os.environ["LONGRUN_RESTART_IDLE_WAIT"] = "0"
    inflight.begin("other")
    armed.clear()
    deferred_calls.clear()
    res = restart.schedule_restart(session_id="me", reason="force")
    check("E1 restart_idle_wait_secs=0 never defers (operator escape hatch)",
          not res.get("deferred") and armed == [True] and deferred_calls == [],
          (res, armed, deferred_calls))
    os.environ["LONGRUN_RESTART_IDLE_WAIT"] = "1800"
    inflight.end("other")

    # --- F: the ticket names the requester ONLY while its turn is still live --
    inflight.end("me")
    _write_ticket("me")
    armed.clear()
    real_deferred(TICKET, "me", 5)
    check("F1 a requester whose turn ENDED while waiting gets no spurious resume",
          _ticket().get("session_id") == "", _ticket())
    inflight.begin("me")
    _write_ticket("me")
    armed.clear()
    real_deferred(TICKET, "me", 5)
    check("F2 a requester still in flight keeps its ticket name (one resume owner)",
          _ticket().get("session_id") == "me", _ticket())
    inflight.end("me")
finally:
    restart._arm_exit = _real_arm
    restart._deferred_restart = real_deferred

# --- G: the REAL exit still terminates the process with code 0 ----------------
_imm = ("import sys; sys.path.insert(0, %r);"
        "from longrun.core import restart; restart._arm_exit(0.05);"
        "import time; time.sleep(5); print('NOT_EXITED')") % SRC
_sub = os.path.join(TMP, "sub")
os.makedirs(_sub, exist_ok=True)
p = subprocess.run([sys.executable, "-c", _imm],
                   env=dict(os.environ, LONGRUN_DATA_DIR=_sub),
                   capture_output=True, text=True, timeout=30)
check("G1 the armed exit really terminates the process with code 0",
      p.returncode == 0 and "NOT_EXITED" not in (p.stdout,),
      (p.returncode, p.stdout[-200:], p.stderr[-200:]))

# --- E2E: a restart while another session runs leaves the process ALIVE until
# that session ends, then exits 0 (the operator's defect, end to end) ----------
probe = os.path.join(TMP, "probe.py")
with open(probe, "w", encoding="utf-8") as fh:
    fh.write(
        "import sys, time\n"
        "sys.path.insert(0, %r)\n"
        "from longrun.core import inflight, restart\n"
        "inflight.begin('other')\n"
        "restart._POLL_SECS = 0.05\n"
        "r = restart.schedule_restart(session_id='me', reason='e2e')\n"
        "print('deferred', r.get('deferred'))\n"
        "sys.stdout.flush()\n"
        "time.sleep(0.5)\n"
        "print('alive_after_0.5s')\n"
        "sys.stdout.flush()\n"
        "inflight.end('other')\n"
        "time.sleep(3.0)\n"
        "print('NOT_EXITED')\n" % SRC
    )
p2 = subprocess.run([sys.executable, probe],
                    env=dict(os.environ, LONGRUN_DATA_DIR=_sub,
                             LONGRUN_RESTART_IDLE_WAIT="30"),
                    capture_output=True, text=True, timeout=30)
check("E2E a restart while another session runs keeps the process ALIVE until "
      "that session ends, then exits 0",
      p2.returncode == 0 and "deferred True" in p2.stdout
      and "alive_after_0.5s" in p2.stdout and "NOT_EXITED" not in p2.stdout,
      (p2.returncode, p2.stdout[-300:], p2.stderr[-300:]))

# --- cleanup ------------------------------------------------------------------
for _sid in ("me", "other"):
    try:
        inflight.end(_sid)
    except Exception:  # noqa: BLE001
        pass

print("\n---")
print("0ee3238aad64: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
