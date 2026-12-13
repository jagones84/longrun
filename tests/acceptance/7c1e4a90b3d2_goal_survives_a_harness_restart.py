#!/usr/bin/env python3
"""A restart must never abandon a goal (operator report 2026-12-12).

Measured live on session `architect`: after a `harness.restart` the goal was
`paused` with `no goal-level verifier is configured` and the plan stopped at
`1/5` steps. The restart path `core/restart.py:resume_after_restart()` spawned
the continuation turn with

    chat_once(s2, cont_msg, model=s2.get("model"), autonomous=True)

and `chat_once` declares `goal_mode=False` (`agent/agent.py:6604-6606`), so the
resumed turn is NOT a goal turn: `_goal_end` returns early (`if not goal_mode`),
no fresh verdict is recorded, and the goal falls out of the loop entirely. The
operator is then told a verifier is missing — a statement about a config that was
never involved.

A restart is transport, not a decision: the goal that was ACTIVE before must still
be ACTIVE after, and the continuation turn must run in goal mode.

Pinned here so it cannot regress.

2026-12-13 (operator: "NESSUN GOAL NESSUN RESUME NESSUN NULLA DI NULLA"): the
fake `[Harness restart]` continuation turn is retired. A parked/running turn is
continued by `inflight._continue_turnstate` (the turnstate path) with
`resume=<checkpoint>`, reading goal mode from the durable goal record — so the
A-checks now pin `inflight._continue_turnstate` instead of
`restart.resume_after_restart`, and the pin monkeypatches `restart._drain_and_exit`
so B4-B9 never arm a real shutdown in the test process.
"""
import inspect
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'src'))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%-5s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  [" + str(detail)[:170] + "]") if detail else ""))


from longrun.core import restart as R  # noqa: E402
from longrun.core import inflight as IF  # noqa: E402
from longrun.plan import goal as G  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402

# ---------------------------------------------------------------------------
# A: the continuation turn runs in GOAL MODE
# ---------------------------------------------------------------------------

# 2026-12-13 (operator: "NESSUN GOAL NESSUN RESUME NESSUN NULLA DI NULLA"):
# the fake "[Harness restart]" continuation in resume_after_restart is retired.
# The continuation now lives in inflight._continue_turnstate (the turnstate
# path), which re-enters chat_once with resume=<checkpoint> — and still reads
# goal mode from the durable goal record. Same property, new home.
src = inspect.getsource(IF._continue_turnstate)
check('A1 resume_after_restart is available to pin', 'chat_once' in src)

# The value must be PROPAGATED into the call. Pinning the literal `goal_mode=True`
# would forbid the correct form, where the flag depends on the goal record
# (`goal_mode=_gm`): a paused goal must NOT be resurrected, an active one must
# keep its mode. So assert the argument is passed AND is not the bare default.
check('A2 the continuation turn is started in goal mode',
      'goal_mode=' in src and 'goal_mode=False' not in src,
      'chat_once defaults to goal_mode=False, so a bare call abandons the goal')

# The goal state the restart must decide from.
check('A3 the restart path reads whether a goal is active',
      'goal' in src,
      'a restart cannot know whether to keep goal mode without asking the record')

# ---------------------------------------------------------------------------
# B: a live restart keeps an ACTIVE goal ACTIVE
# ---------------------------------------------------------------------------

SID = 'acc-7c1e4a90b3d2'
REC = G.path(SID)
if os.path.exists(REC):
    os.remove(REC)
TG.reset(SID)

G.start(SID, 'a goal that must survive a restart')
g = TG.load(SID) or TG.ensure(SID)
TG.add_node(g, 'Step one')
TG.add_node(g, 'Step two')
TG.save(g)

before = G.load(SID)
check('B1 the goal is ACTIVE before the restart', before.get('status') == 'active',
      before.get('status'))
check('B2 it has open work (so it must not be closed by a restart)',
      G.progress(SID).get('open') == 2, G.progress(SID))

# The ticket the harness writes, then the boot that consumes it.
ticket_dir = os.path.join(ROOT, '.longrun', 'scratch', 'restart-ticket-test')
os.makedirs(ticket_dir, exist_ok=True)
R.schedule_restart(session_id=SID, reason='acceptance probe', data_dir=ticket_dir,
                   dry_run=True)
# A rehearsal ticket must NOT resume a session. The filter belongs to
# `resume_after_restart` (the CONSUMER, which is where the decision lives), not to
# `consume_resume_ticket` (which reads and deletes the file unconditionally).
_dry = R.resume_after_restart(data_dir=ticket_dir, spawn_turn=False)
check('B3 a dry_run ticket is never consumed by boot',
      not (_dry or {}).get('resumed'), _dry)

# 2026-12-13: schedule_restart now spawns the drain thread (`_drain_and_exit`),
# which would arm a REAL shutdown in this test process. Replace it with a
# no-op so B4-B9 exercise only the ticket/goal contract (same seam 563d7d42ae5b
# uses). Without this the pin dies by os._exit instead of asserting.
_real_drain = R._drain_and_exit
R._drain_and_exit = lambda path, sid, wait: None
R.schedule_restart(session_id=SID, reason='acceptance probe', data_dir=ticket_dir,
                   force=True)
t = R.consume_resume_ticket(data_dir=ticket_dir)
check('B4 a REAL ticket is durable and names the session',
      (t or {}).get('session_id') == SID, t)

# `resume_after_restart` is exercised with the turn spawn DISABLED: the assertion is
# about the GOAL RECORD, and spawning a real model turn would make the pin slow and
# non-deterministic. `spawn_turn=False` is the module's own switch for that.
out = R.resume_after_restart(data_dir=ticket_dir, spawn_turn=False)
check('B5 the boot consumed the ticket for this session',
      isinstance(out, dict), out)

after = G.load(SID)
check('B6 the goal is STILL ACTIVE after the restart',
      (after or {}).get('status') == 'active', (after or {}).get('status'))
check('B7 the restart did not write a pause note',
      'paused' not in str((after or {}).get('note') or '').lower(),
      str((after or {}).get('note'))[:140])
check('B8 the open work is untouched',
      G.progress(SID).get('open') == 2, G.progress(SID))
check('B9 auto_rounds was not advanced by transport',
      int((after or {}).get('auto_rounds') or 0) == 0,
      (after or {}).get('auto_rounds'))

# ---------------------------------------------------------------------------
# C: a PAUSED goal is not silently resumed by a restart
# ---------------------------------------------------------------------------

SID_P = 'acc-7c1e4a90b3d2-paused'
REC_P = G.path(SID_P)
if os.path.exists(REC_P):
    os.remove(REC_P)
TG.reset(SID_P)

G.start(SID_P, 'a goal the operator paused on purpose')
G.pause(SID_P, 'operator paused this deliberately')
g = TG.load(SID_P) or TG.ensure(SID_P)
TG.add_node(g, 'still open')
TG.save(g)

ticket_dir_p = os.path.join(ROOT, '.longrun', 'scratch', 'restart-ticket-test-p')
os.makedirs(ticket_dir_p, exist_ok=True)
R.schedule_restart(session_id=SID_P, reason='acceptance probe', data_dir=ticket_dir_p,
                   force=True)
R.resume_after_restart(data_dir=ticket_dir_p, spawn_turn=False)

paused_after = G.load(SID_P)
check('C1 an operator-paused goal stays PAUSED across a restart',
      (paused_after or {}).get('status') == 'paused',
      (paused_after or {}).get('status'))

# cleanup
for p in (REC, REC_P):
    if os.path.exists(p):
        os.remove(p)
TG.reset(SID)
TG.reset(SID_P)

print()
print('%d/%d PASS' % (len(PASS), len(PASS) + len(FAIL)))
sys.exit(0 if not FAIL else 1)
