#!/usr/bin/env python3
"""5c29d81ea4b7 — a restart never waits on a turn that no longer exists

WHY (operator report 2026-12-12, measured live):

    restart ticket written 19:05, still unconsumed at 19:12
    inflight: ['architect', 'telegram']
    events.session_active('telegram') -> False
    events.turn_active('telegram')    -> False
    telegram's last event: run.metrics, age 6s   (the turn had ENDED)

`_others_running()` (restart.py) builds its wait set from
`inflight.snapshot()` ALONE, and `inflight` has no TTL and no reaper: a row left
behind by a turn that ended (or by a process that died) keeps the restart
deferred until `restart_idle_wait_secs` (1800 s) expires. The operator is told
`ok:true, deferred:true` and nothing else — no bound, no force, no reason.

A turn is LIVE when `events.turn_active(sid)` says so; the inflight row is a
registration, not proof of work. The restart must consult the live predicate.

Run: python3 tests/acceptance/5c29d81ea4b7_a_restart_never_waits_on_a_dead_turn.py
"""
import inspect
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("%-5s " % ("PASS" if ok else "FAIL")) + name
          + (("  [" + str(detail)[:180] + "]") if detail else ""))


from longrun.core import restart as R  # noqa: E402

src = inspect.getsource(R._others_running)

check('A1 the waiter helper exists', '_others_running' in dir(R))
check('A2 it still excludes the requester', 'discard(sid)' in src, src[:150])
check('A3 it consults the LIVE turn predicate, not only the registration',
      'turn_active' in src or 'session_active' in src,
      'inflight.snapshot() alone keeps a DEAD turn waiting 30 min')

# ------------------------------------------------ behaviour, with a dead row
from longrun.core import inflight, events  # noqa: E402

DEAD = 'acc-5c29d81ea4b7-dead'
LIVE = 'acc-5c29d81ea4b7-live'

try:
    inflight.register(DEAD, turn='t-dead') if hasattr(inflight, 'register') else None
    running = R._others_running('acc-requester')
    check('B1 a session with NO live turn is not "running"',
          DEAD not in running, sorted(running)[:5])
    check('B2 the requester never appears', 'acc-requester' not in running)
finally:
    try:
        if hasattr(inflight, 'clear'):
            inflight.clear(DEAD)
    except Exception:
        pass

# --------------------------------------- the wait set is bounded and explained
sig = inspect.signature(R.schedule_restart)
check('C1 schedule_restart can be forced', 'force' in sig.parameters, list(sig.parameters))
_src_sched = inspect.getsource(R.schedule_restart)
check('C2 a deferred answer carries the bound it will wait for',
      'force_after' in _src_sched or 'wait_secs' in _src_sched,
      'the caller learns NOTHING about when it lands')

print()
print('%d/%d PASS' % (len(PASS), len(PASS) + len(FAIL)))
sys.exit(0 if not FAIL else 1)
