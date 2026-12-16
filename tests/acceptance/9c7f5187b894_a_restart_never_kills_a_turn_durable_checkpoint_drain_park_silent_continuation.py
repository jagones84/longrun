#!/usr/bin/env python3
"""A harness restart never kills anything (2026-12-13).

Operator: *"IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE DI NINETE NESSUN
GOAL NESSUN RESUME NESSUN NULLA DI NULLA … tutto ciò che stava facendo la
sessione va salvato da qualche parte."*

The mechanism, end to end:
- every turn writes a DURABLE checkpoint (`data/turnstate/<sid>.json`) at each
  step boundary: round counters, work budget, nudges, tool in flight;
- the transcript is flushed mid-turn (rows are marked internal, like the old
  end-of-turn flush) so nothing in flight lives only in memory;
- on a drain (SIGTERM / harness.restart) live turns PARK at the next step
  boundary — never mid-step — and new turns are refused with 503 before the
  user message is appended;
- at boot, `inflight.recover` re-enters the SAME turn with its counters: no
  fake `[Harness restart]` user message, no error banner, no new fold. A tool
  that was in flight at the kill is announced once (result UNKNOWN — re-run);
- a parked turn owes no final reply yet (`ensure_reply_persisted` skips it)
  and is NOT an orphan (`reconcile_orphan_turns` skips it);
- a turn that ended in error FORGETS its checkpoint, so boot never
  resurrects it.

  A1 — turnstate round-trip (real module, temp dir): begin/checkpoint/park/
       load/pending_tool/clear/drop.
  B1 — chat_once wiring: begin + loop-top checkpoint + pending_tool dispatch +
       drain park with a parked reply.
  B2 — per-step durable flush + resume counter restore.
  C1 — shutdown drain primitives exist and work (request/requested/wait_idle).
  D1 — inflight.recover: turnstate branch spawns the silent continuation;
       legacy fake-message path only when NO checkpoint exists.
  D2 — restart: schedule_restart drains (shutdown.request), exit is after the
       drain; resume_after_restart appends NO fake message.
  E1 — ensure_reply_persisted skips a PARKED turn, still answers a running one.
  E2 — reconcile_orphan_turns skips checkpointed sessions.
  E3 — httpapi: SIGTERM drains (request + wait_idle), chat routes 503 while
       draining, error paths drop the checkpoint.
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from longrun.util import fswrite  # noqa: E402
from longrun.core import turnstate  # noqa: E402
from longrun.core import shutdown  # noqa: E402
from longrun.core import inflight  # noqa: E402
from longrun.core import restart  # noqa: E402
from longrun.memory import stores  # noqa: E402

PASS = []


def check(name, ok, detail=""):
    PASS.append((name, bool(ok), detail))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


def read(mod_path):
    with open(mod_path, encoding="utf-8") as fh:
        return fh.read()


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


# ---------------------------------------------------------------- A1 round-trip
tmp = tempfile.mkdtemp(prefix="turnstate-")
turnstate._DIR = os.path.join(tmp, "turnstate")
sid = "sess-a1"
turnstate.begin(sid, iters=0, work_steps=0, total_work_steps=0, nudges=0)
turnstate.checkpoint(sid, iters=4, work_steps=3, total_work_steps=9, nudges=1)
turnstate.pending_tool(sid, "shell.exec", {"cmd": "ls"})
cur = turnstate.load(sid)
check("A1 counters persist", cur and cur["iters"] == 4 and cur["work_steps"] == 3
      and cur["total_work_steps"] == 9 and cur["nudges"] == 1, str(cur))
check("A1 pending_tool recorded", cur and cur["pending_tool"]["tool"] == "shell.exec",
      str(cur.get("pending_tool")))
turnstate.clear_pending_tool(sid)
cur = turnstate.load(sid)
check("A1 pending_tool cleared", cur is not None and cur["pending_tool"] is None)
turnstate.park(sid)
cur = turnstate.load(sid)
check("A1 park marks parked+live", cur and cur["state"] == "parked"
      and turnstate.live(sid) is True)
turnstate.drop(sid)
check("A1 drop removes", turnstate.load(sid) is None
      and turnstate.live(sid) is False)

# ---------------------------------------------------------------- B1 chat_once wiring
_agent_src = read(os.path.join(ROOT, "src/longrun/agent/agent.py"))
check("B1 begin at turn start", "_turnstate.begin(sess[" in _agent_src)
check("B1 loop-top checkpoint", '_turnstate.checkpoint(sess["id"], iters=iters' in _agent_src)
check("B1 pending_tool before dispatch",
      "_turnstate.pending_tool(sess[" in _agent_src
      and "if _turnstate is not None:\n                _turnstate.pending_tool(sess[" in _agent_src)
check("B1 drain park at loop top", "_shutdown.requested()" in _agent_src
      and "chat.parked" in _agent_src and "parked_by_shutdown" in _agent_src)
check("B1 drop at normal end", '_turnstate.drop(sess["id"])' in _agent_src)

# ---------------------------------------------------------------- B2 flush + resume
check("B2 durable flush exists", "def _durable_flush()" in _agent_src
      and "_durable" in _agent_src)
check("B2 end-of-turn flush skips durable rows",
      'and not _m.get("_steer_ctx") and not _m.get("_durable")' in _agent_src)
check("B2 resume restores counters", "isinstance(resume, dict)" in _agent_src
      and 'resume.get("iters")' in _agent_src)
check("B2 resume announces in-flight tool", "result is UNKNOWN" in _agent_src
      and 'resume.get("pending_tool")' in _agent_src)

# ---------------------------------------------------------------- C1 shutdown drain
shutdown.reset_requested()
check("C1 initially not requested", shutdown.requested() is False)
shutdown.request()
check("C1 requested after request()", shutdown.requested() is True)
shutdown.reset_requested()
check("C1 wait_idle trivially true when idle", shutdown.wait_idle(timeout=1.0) is True)

# ---------------------------------------------------------------- D1 recover branches
_inflight_src = read(os.path.join(ROOT, "src/longrun/core/inflight.py"))
check("D1 turnstate branch continues silently",
      '_turnstate.load(sid)' in _inflight_src
      and 'target=_continue_turnstate' in _inflight_src
      and 'args=(sid, _ts)' in _inflight_src)
check("D1 continuation re-enters chat_once", "resume=state" in _inflight_src
      and "def _continue_turnstate" in _inflight_src)
check("D1 legacy path kept for no-checkpoint kills",
      'deliver(sid, RESUME_TEXT % when)' in _inflight_src)
check("D1 deliberate stop drops checkpoints",
      '_turnstate.drop(str(sid))' in _inflight_src)

# ---------------------------------------------------------------- D2 restart drain
_restart_src = read(os.path.join(ROOT, "src/longrun/core/restart.py"))
check("D2 schedule_restart requests the drain",
      "_shutdown.request()" in _restart_src and "harness.restart_draining" in _restart_src)
check("D2 exit waits for idle then exits", "_shutdown.wait_idle(" in _restart_src
      and "def _drain_and_exit" in _restart_src)
check("D2 no fake continuation message", "[Harness restart] Warm restart complete"
      not in _restart_src and "cont_msg" not in _restart_src)
check("D2 resume_after_restart defers to turnstate",
      'turnstate.live(sid)' in _restart_src and '"deferred": "turnstate"' in _restart_src)

# ---------------------------------------------------------------- E1 ensure skips parked
_stores_src = read(os.path.join(ROOT, "src/longrun/memory/stores.py"))
check("E1 ensure_reply_persisted parked skip",
      '_ts.get("state") == "parked"' in _stores_src)
# real behavior: a parked session has no assistant reply yet and gets none
# (the parked branch returns BEFORE any append — no disk write at all).
turnstate.begin("sess-e1")
turnstate.park("sess-e1")
sess_e1 = {"id": "sess-e1", "messages": [{"role": "user", "content": "hi"}]}
before = len(sess_e1["messages"])
out = stores.ensure_reply_persisted(sess_e1, 0, error="stream ended without a reply")
check("E1 parked: no error turn persisted", out is None
      and len(sess_e1["messages"]) == before)
turnstate.drop("sess-e1")

# ---------------------------------------------------------------- E2 reconcile skips
check("E2 reconcile_orphan_turns skips checkpointed",
      "_turnstate.live(sid)" in _stores_src)

# ---------------------------------------------------------------- E3 httpapi drain
_http_src = read(os.path.join(ROOT, "src/longrun/core/httpapi.py"))
# 2026-12-14 RE-POINT (operator: a restart shall never kill a turn): the SIGTERM
# drain is UNBOUNDED (5 s slices re-polled until idle) — the old 60 s bound
# still exited with turns live, which is the kill the rule forbids. Stricter.
check("E3 SIGTERM requests drain + waits unbounded",
      "_shutdown.request()" in _http_src
      and "while not _shutdown.wait_idle(timeout=5.0):" in _http_src)
check("E3 chat routes refuse while draining", "_draining()" in _http_src
      and "service is restarting" in _http_src)
check("E3 error paths drop the checkpoint", "_turnstate" in _http_src
      and "drop(sess" in _http_src)
# 2026-12-16 RE-PIN (operator screenshot: a goal went `paused` at the instant a
# restart was requested): the old assertion demanded the CONTRADICTION — a parked
# turn handed to the goal supervisor as `failed=`, whose `failed` arm parks the
# goal. The rule this pin exists for is the opposite: a parked turn asks the
# supervisor for NOTHING, so the checkpoint continues it on boot.
check("E3 parked goal continuation blocked",
      "parked_by_shutdown" in _http_src
      and "failed=_worker_failed or _parked" not in _http_src
      and 'if meta.get("parked_by_shutdown"):' in _http_src
      and '{"continue": False, "reason": "parked"}' in _http_src)

fails = [p for p in PASS if not p[1]]
print("\n%d/%d checks passed" % (len(PASS) - len(fails), len(PASS)))
sys.exit(1 if fails else 0)
