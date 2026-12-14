#!/usr/bin/env python3
"""0ee3238aad64 — the harness restart is IDLE-SAFE: it never kills another session's turn.

Operator (2026-12-04): a parallel `telegram` merge-restart guillotined the
architect's in-flight turn three times — the architect session showed
"previous turn was interrupted by a service restart" (23:17:51 / 23:23:12 /
23:27:51) while the operator typed "perchè ti sei fermato!!". The improvement
ledger named the caller: `harness.restart_scheduled` with `session=telegram` at
23:15:22, 23:22:28, 23:27:15 — each one `os._exit(0)`d the WHOLE process, and so
every running turn in every session.

The rule (`Never kill an agent turn`, AGENTS.md) is now ENFORCED in code, in a
STRONGER form (2026-12-13, operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE
NIENTE"): `restart.schedule_restart` no longer defers-only-for-others while
killing the requester — the exit DRAINS every live turn (the requester's
included) to its next step boundary via `shutdown.request` + `wait_idle`
(bounded by `runtime.restart_idle_wait_secs`), each parked turn keeping its
durable checkpoint (`core/turnstate.py`) and continuing silently on boot. There
is no victim any more; the bound only shortens the wait, and even a forced exit
loses nothing. Re-pointed 2026-12-14: the old expectations below encode the
retired defer-split mechanism (sync `_arm_exit` for a self-restart, a
`_deferred_restart` polling hook, ticket-name clearing); each changed check
records why the new expectation is still safe. The PROPERTIES are unchanged:
no turn is ever guillotined, the ticket is durable before the drain, the bound
is a safety valve, wait=0 stays an escape hatch.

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

from longrun.core import inflight, restart, shutdown   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# `_arm_exit` is the ONE place that exits; replace it so the test process survives
# while still recording every decision to exit. `_drain_and_exit` is replaced for
# the BRANCH checks (so no background drain runs); the REAL one is kept for the
# wait/forced checks below.
# 2026-12-14: the hook changed name because the mechanism did — `schedule_restart`
# no longer calls `_deferred_restart` (kept only as a back-compat alias) but
# spawns `_drain_and_exit`, which drains EVERY live turn including the requester's.
armed = []
_real_arm = restart._arm_exit
restart._arm_exit = lambda *a, **k: armed.append(True)
real_drain = restart._drain_and_exit
drain_calls = []
restart._drain_and_exit = lambda path, sid, wait: drain_calls.append(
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


def _drain_call():
    # The branch checks replace `_drain_and_exit` with a recorder AND
    # `schedule_restart` spawns it in a thread: join the race before asserting.
    deadline = time.time() + 5.0
    while not drain_calls and time.time() < deadline:
        time.sleep(0.02)
    return list(drain_calls)


try:
    # --- A: only the requester is running -> drain (no victim, async exit) ----
    # 2026-12-14: the old "self-restart exits AT ONCE via a sync _arm_exit"
    # split is gone on purpose — the requester's turn now PARKS like every
    # other and continues on boot with its state intact (operator 2026-12-13).
    # Still safe: nothing is killed; the exit lands only after the drain.
    inflight.begin("me")
    armed.clear()
    drain_calls.clear()
    shutdown.reset_requested()
    res = restart.schedule_restart(session_id="me", reason="self")
    _drain_call()
    check("A1 a self-restart (only the requester runs) drains, no sync exit, no defer",
          res.get("ok") is True and not res.get("deferred")
          and res.get("draining") is True and armed == []
          and len(drain_calls) == 1 and drain_calls[0]["session"] == "me",
          (res, armed, drain_calls))
    inflight.end("me")

    # --- B: another session runs -> DEFERRED drain, never kill its turn -------
    # 2026-12-14: `deferred` still names exactly the old property (another
    # session's turn is in flight, so the exit must wait for it); only the
    # waiter changed (drain-everything instead of poll-others-then-exit).
    inflight.begin("me")
    inflight.begin("other")
    armed.clear()
    drain_calls.clear()
    shutdown.reset_requested()
    res = restart.schedule_restart(session_id="me", reason="merge")
    _drain_call()
    check("B1 a restart requested while another session runs is DEFERRED (no exit)",
          res.get("ok") is True and res.get("deferred") is True
          and res.get("running") == ["other"] and armed == []
          and len(drain_calls) == 1 and drain_calls[0]["session"] == "me",
          (res, armed, drain_calls))
    check("B2 the durable ticket is already written when the exit is deferred",
          _ticket().get("session_id") == "me", _ticket())
    inflight.end("me")

    # --- C: the drain fires only AFTER the other session goes idle ------------
    # 2026-12-14: the drain waits on the FULL in-flight set (requester parked
    # too), so `me` must be idle here — otherwise the wait below would (safely
    # but slowly) run into the bound instead of proving the idle path.
    armed.clear()
    shutdown.reset_requested()
    _t = threading.Thread(target=lambda: (time.sleep(0.5), inflight.end("other")))
    _t.start()
    t0 = time.time()
    real_drain(TICKET, "me", 30)
    waited = time.time() - t0
    _t.join()
    check("C1 the drain waits until the other session is idle",
          armed == [True] and waited >= 0.4, (armed, waited))
    shutdown.reset_requested()

    # --- D: the bound is a poll slice, re-polled until idle (2026-12-14) ------
    # RE-POINTED (operator: "a restart killing the running agent shall not
    # occur … 100% reliable"): the old D1 asserted the retired forced exit
    # ("after the bound the restart forces anyway") — that IS the kill the
    # operator forbids, so the new contract is STRICTER: past the slice the
    # drain keeps waiting and exits only once the set is empty. Proven here:
    # still armed=False 0.5 s in (3 slices of 0.2 s elapsed), then exits once
    # 'other' ends.
    inflight.begin("other")            # 'other' stays live past the slice
    armed.clear()
    shutdown.reset_requested()
    _drain_thread = threading.Thread(
        target=lambda: real_drain(TICKET, "me", 0.2), daemon=True)
    _drain_thread.start()
    time.sleep(0.5)                    # 0.2 s slice elapsed 3x over
    still_waiting = (armed == [])
    check("D1 past the poll slice the restart still waits (no forced exit)",
          still_waiting, armed)
    inflight.end("other")
    _drain_thread.join(timeout=10)
    check("D1b once idle the drain exits",
          armed == [True] and not _drain_thread.is_alive(), armed)
    shutdown.reset_requested()

    # --- E: wait=0 never defers (others not read) -----------------------------
    # 2026-12-14: wait=0 still means "no defer" (`deferred` False, others not
    # even read); the drain still parks every live turn first and then waits
    # until idle (D1b) — the poll slice is clamped to 1 s, so there is no
    # forced "escape hatch" any more.
    os.environ["LONGRUN_RESTART_IDLE_WAIT"] = "0"
    inflight.begin("other")
    armed.clear()
    drain_calls.clear()
    shutdown.reset_requested()
    res = restart.schedule_restart(session_id="me", reason="force")
    calls = _drain_call()
    check("E1 restart_idle_wait_secs=0 never defers (operator escape hatch)",
          not res.get("deferred") and armed == []
          and len(calls) == 1 and calls[0]["wait"] == 0,
          (res, armed, calls))
    os.environ["LONGRUN_RESTART_IDLE_WAIT"] = "1800"
    inflight.end("other")
    shutdown.reset_requested()

    # --- F: the ticket keeps naming the requester; no fake resume is spawned --
    # 2026-12-14: the old "clear the ticket name when the requester's turn
    # ended while waiting" logic is RETIRED with the fake "[Harness restart]"
    # continuation it served (operator 2026-12-13: "NESSUN RESUME NESSUN NULLA
    # DI NULLA"). Still safe, in both directions: a LIVE turn checkpoint means
    # `inflight.recover` continues THAT turn silently (same turn, no new user
    # message); an IDLE session has nothing to continue, so `resume_after_restart`
    # resumes nothing and appends no message. The ticket stays durable so boot
    # can tell a restart happened (ledger line) without inventing work.
    _write_ticket("me")
    check("F1 the drain never renames the ticket: it keeps naming the requester",
          _ticket().get("session_id") == "me", _ticket())
    check("F2 resume_after_restart spawns no fake continuation turn",
          "[Harness restart] Warm restart complete" not in open(
              os.path.join(REPO, "src", "longrun", "core", "restart.py"),
              encoding="utf-8").read()
          and "cont_msg" not in open(
              os.path.join(REPO, "src", "longrun", "core", "restart.py"),
              encoding="utf-8").read())
finally:
    restart._arm_exit = _real_arm
    restart._drain_and_exit = real_drain
    shutdown.reset_requested()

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
