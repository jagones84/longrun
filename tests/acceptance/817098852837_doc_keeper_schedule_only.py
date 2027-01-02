#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (doc-keeper-schedule-only — the Doc Keeper takes turns only from its routine and the operator.) — pins wording/structure/call-shape in core, orchestrate; drift reddens it with the behaviour intact
"""doc-keeper-schedule-only — the Doc Keeper takes turns only from its routine and the operator.

Measured live, 2027-01-01: the resident `doc-keeper` session took 19 turns
in one day and NONE was its scheduled round (cron `30 4 * * *`). AX
(Telegram) and the Architect delegated "DOC KEEPER ROUND" subjobs (J104,
J105, J108 — J108.1 alone redelivered 12 times; J113), and a peer woke it
via `sessions.send` over a `docs.stamp_unreviewed` diagnostic. The operator:
the doc updater runs ONCE A DAY, scheduled like the Janitor — it is not
called on cause by other agents.

Invariants:
  A. `doc_keeper.refusal_for` refuses every AGENT origin for the keeper
     session, and nothing else: routine and operator origins pass, other
     sessions are untouched.
  B. The message door (`util.inbox.deliver` — sessions.send / agentcall /
     dual) enforces it BEFORE any wake/reactivation: an agent send to the
     keeper is refused and starts nothing; a routine handoff and an
     operator message still deliver.
  C. The delegation door (job dispatch `_one_impl`) consults the same
     policy for the worker session and closes the subjob without a turn.
  D. The diagnostics that used to send agents running (`docs.*`) now name
     the daily scheduled ownership and forbid triggering a round.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="dk-sched-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import doc_keeper as DK  # noqa: E402
from longrun.util import inbox  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# --------------------------------------------------------------------- A
r = DK.refusal_for("doc-keeper", "agent")
check("A1 agent origin to the keeper is refused, naming the schedule",
      bool(r) and "schedule-only" in r and "once a day" in r, (r or "")[:80])
check("A2 routine origin passes", DK.refusal_for("doc-keeper", "routine") is None)
check("A3 operator origin passes", DK.refusal_for("doc-keeper", "operator") is None)
check("A4 other sessions are untouched by the policy",
      DK.refusal_for("architect", "agent") is None
      and DK.refusal_for("bfd5e48fdc50", "agent") is None)

# --------------------------------------------------------------------- B
from longrun.core import server as SRV  # noqa: E402

SRV.load_session = lambda sid: {"id": sid, "messages": [], "title": sid}

res = inbox.deliver("doc-keeper", "DOC KEEPER ROUND — run it now",
                    from_session="architect")
check("B1 agent sessions.send to the keeper is refused at the inbox door",
      res.get("ok") is False and "schedule-only" in str(res.get("error") or ""),
      res.get("error"))

_typed = []
inbox._deliver_typed = lambda sid, body, before, kind, sender, payload: (
    _typed.append(kind) or {"ok": True, "mode": "handoff", "session": sid})
res = inbox.deliver("doc-keeper", "[routine r1] round result", kind="handoff",
                    sender={"type": "routine", "id": "r1"},
                    payload={"routine": "r1", "status": "done", "text": "x"})
check("B2 the routine's own handoff still delivers",
      res.get("ok") is True and _typed == ["handoff"], res)

inbox._busy = lambda sid: True
inbox._recent_turn = lambda sid: False
inbox._queue = lambda sid, body, before, sender: {"ok": True, "mode": "steer",
                                                  "session": sid}
res = inbox.deliver("doc-keeper", "operator note, queued behind a live turn")
check("B3 an operator-origin delivery is not refused",
      res.get("ok") is True and "schedule-only" not in str(res.get("error") or ""), res)

res = inbox.deliver("architect", "peer note", from_session="telegram")
check("B4 agent sends to OTHER sessions still deliver",
      res.get("ok") is True, res)

# --------------------------------------------------------------------- C/D
_jobs = open(os.path.join(REPO, "src", "longrun", "orchestrate", "jobs.py"),
             encoding="utf-8").read()
check("C1 the job dispatcher consults the policy for the worker session",
      'refusal_for(sid, "agent")' in _jobs and "_dk_refusal" in _jobs)
_diag = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics.py"),
             encoding="utf-8").read()
check("D1 diagnostics no longer tell agents to run the round now",
      "run it now with" not in _diag
      and _diag.count("agent-triggered rounds are") >= 2
      and _diag.count("do NOT delegate") >= 2,
      _diag.count("agent-triggered rounds are"))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
