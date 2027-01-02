#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (dispatch survives a restart: idempotent on EVERY door, and the parent reads the child) — pins wording/structure/call-shape in agent, orchestrate, src/longrun/agent; drift reddens it with the behaviour intact
"""5f11a9d6944d — dispatch survives a restart: idempotent on EVERY door, and the parent reads the child

Operator mandate 2027-01-01 ("e' davvero importante"): turns, parent->child calls
and waits must ALL survive a restart, and the parent must be able to tell whether its
child is working (or blocked, and on what).

Measured live that day: 118 session->session delegations, 90 exact duplicate
deliveries; the `job.subjob.duplicate` guard fired ONCE because it covered ONE door
(`orchestrate/jobs.py`'s own retry loop) while the traffic went through the
session->session doors (`sessions.send`, `agentcall.steer`), which never consulted
it. Exemplar J19.1 -> session 0ee599763a5f: five deliveries in thirteen minutes —
the sender re-sent because it never received the conclusion; each resend preempted
the turn that was about to conclude. A livelock by dispatch.

Contract locked here:
  * ONE durable receipt `(job, subjob, attempt)` is the only delivery truth and every
    door consults it; a redelivery of a subjob already DELIVERED and OPEN is a no-op
    with a `job.subjob.duplicate` receipt and NEVER preempts the running turn;
  * the refused duplicate hands the sender the ORIGINAL message_id, so its retry is a
    WAIT on the conclusion instead of a blind resend;
  * the receipt is honoured by ANY live owner, not only the claiming process;
  * the parent reads the child as ONE durable fact (state / units) — working, waiting
    (on what), parked, done, failed — identical before and after a restart.

Deterministic: the actual dispatch is stubbed (no model, no server). Isolated: tmp dirs.

Run: python3 tests/acceptance/5f11a9d6944d_dispatch_is_idempotent_on_every_door_and_the_parent_reads_the_child_durable_state.py
"""
import glob
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-5f11-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "DATA_DIR", "GRAPH_DIR", "RUNS_DIR",
           "THREADS_DIR", "EDITS_DIR", "ROLES_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "prices.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import jobs as J  # noqa: E402
from longrun.orchestrate import receipts as R  # noqa: E402
from longrun.util import delivery as D  # noqa: E402
from longrun.util import inbox as IB  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


JOBS_SRC = _read("src", "longrun", "orchestrate", "jobs.py")
REC_SRC = _read("src", "longrun", "orchestrate", "receipts.py")
DEL_SRC = _read("src", "longrun", "util", "delivery.py")
ARCH_SRC = _read("src", "longrun", "agent", "architect.py")
PR_SRC = _read("src", "longrun", "agent", "prompts.py")
TOOLS_SRC = _read("src", "longrun", "tools", "tools.py")
AC_SRC = _read("src", "longrun", "tools", "promoted", "agentcall.py")
REG_SRC = _read("src", "longrun", "tools", "registry.py")

# --- A. the mechanism exists, once, and on every door -------------------------
check("A1 the receipt honours ANY live owner, not only the claiming process",
      '_pid_alive(rec.get("pid"))' in REC_SRC)
check("A2 the delivery engine gates on the unit before delivering anything",
      "claim_delivery_once" in DEL_SRC and 'subjob=""' in DEL_SRC)
check("A3 the is-open read is DURABLE (the job store, never process memory)",
      "def subjob_is_open" in REC_SRC and "JOBS.get(jid)" in REC_SRC)
check("A4 the parent's durable per-unit read exists",
      "def subjob_units" in REC_SRC)
check("A4b the receipt has ONE home — the job engine does not re-implement it",
      "def claim_delivery" not in JOBS_SRC and "DISPATCH_RECEIPT =" not in JOBS_SRC)
check("A5 delegate.status exposes the durable child state",
      '"state": child_state' in ARCH_SRC and '"units": units' in ARCH_SRC)
check("A6 the sessions door forwards the unit",
      'subjob=str(args.get("subjob")' in TOOLS_SRC)
check("A7 the agentcall door forwards the unit",
      'subjob=str(args.get("subjob")' in AC_SRC)
check("A8 both doors DECLARE the unit in their schema",
      '"subjob": {"type": "string"' in REG_SRC
      and '"subjob": {"type": "string"' in AC_SRC)
check("A9 a duplicate gate returns BEFORE any delivery (no preemption possible)",
      DEL_SRC.index("duplicate delivery of subjob")
      < DEL_SRC.index("res = inbox_mod.deliver(target, payload"))
check("A10 the rule names every door and the duplicate receipt",
      "job.subjob.duplicate" in PR_SRC and "on EVERY door" in PR_SRC)
check("A11 the parent-knows-child rule is in the prompt",
      "The parent KNOWS its child" in PR_SRC)


# --- B. behaviour: the door really refuses the second delivery -----------------
CALLS = []


def _fake_deliver(sid, text, from_session=None, kind=None, sender=None, payload=None):
    """The real dispatch boundary, stubbed: counts a REAL delivery, no model."""
    CALLS.append({"session": sid, "text": text, "from": from_session})
    return {"ok": True, "mode": "steer", "session": sid, "messages": 0,
            "queue_depth": len(CALLS)}


IB.deliver = _fake_deliver

# An OPEN subjob: delivered, not terminal (the exact state a delegate is in).
J.write_json(J.JOBS_FILE, {"jobs": {"J7": {
    "id": "J7", "status": "running", "coordinator": "A1", "agents": ["A9"],
    "subjobs": {"J7.1": {"id": "J7.1", "agent": "A9", "status": "running"}}}},
    "seq": 7})

r1 = D.send("sX", "do J7.1", from_session="parent", via="sessions.send",
            job="J7", subjob="J7.1")
check("B1 the FIRST delivery of an open subjob is real",
      r1.get("ok") is True and not r1.get("duplicate"), r1)
check("B2 exactly one real delivery reached the peer", len(CALLS) == 1)

r2 = D.send("sX", "do J7.1 (retry)", from_session="parent", via="sessions.send",
            job="J7", subjob="J7.1")
check("B3 the SECOND delivery is a no-op duplicate",
      bool(r2.get("duplicate")) and r2.get("ok") is True, r2)
check("B4 nothing was delivered again — the running turn is NOT preempted",
      len(CALLS) == 1)
check("B5 the duplicate names the unit it refused",
      r2.get("subjob") == "J7.1" and r2.get("job") == "J7")
check("B6 the duplicate hands back the ORIGINAL message_id, so the sender WAITS",
      bool(r2.get("message_id")) and r2.get("message_id") == r1.get("message_id"),
      (r1.get("message_id"), r2.get("message_id")))
_w = D.wait_on(r1.get("message_id"), timeout_secs=0)
check("B7 that handle is a LIVE wait (no blind resend needed)",
      bool(_w.get("ok")) and _w.get("state") in ("running", "done"), _w)

# A THIRD door (agentcall) hits the same receipt — one truth, every door.
r3 = D.send("sX", "do J7.1 (other door)", from_session="A2", via="agentcall.steer",
            job="J7", subjob="J7.1")
check("B8 a different door gets the same refusal (ONE receipt, not one per door)",
      bool(r3.get("duplicate")) and len(CALLS) == 1, r3)

# A NEW attempt is a NEW unit: a genuine retry after a real ending is allowed.
r4 = D.send("sX", "do J7.1 attempt 2", from_session="parent", via="sessions.send",
            job="J7", subjob="J7.1", attempt=2)
check("B9 a new ATTEMPT of the same subjob is a new unit (not a false duplicate)",
      bool(r4.get("ok")) and not r4.get("duplicate") and len(CALLS) == 2, r4)


# --- C. the parent's read is DURABLE: same answer before and after a restart ----
U = R.subjob_units("A9")
check("C1 the child's unit is reported from the store (working)",
      bool(U) and U[0].get("subjob") == "J7.1" and U[0].get("status") == "running", U)
check("C2 is_open is read from the job file, not from memory",
      R.subjob_is_open("J7", "J7.1") is True)
# "After the restart": rewrite the SAME durable file, then read again — the answer
# must follow the store, never a stale in-process copy.
J.write_json(J.JOBS_FILE, {"jobs": {"J7": {
    "id": "J7", "status": "done", "coordinator": "A1", "agents": ["A9"],
    "subjobs": {"J7.1": {"id": "J7.1", "agent": "A9", "status": "done",
                         "ended": 123.0}}}}, "seq": 7})
U2 = R.subjob_units("A9")
check("C3 after the ending the same read says done — the child is never 'lost'",
      bool(U2) and U2[0].get("status") == "done", U2)
check("C4 a terminal subjob is not 'open' (so its unit may be re-run)",
      R.subjob_is_open("J7", "J7.1") is False)


# --- D. the receipt: a dead owner is reaped, a LIVE owner is honoured ----------
J.write_json(R.DISPATCH_RECEIPT, {"J8/J8.1/1": {"pid": 99999999, "ts": 1.0,
                                                "jid": "J8", "subjob": "J8.1",
                                                "attempt": 1}})
check("D1 a receipt owned by a DEAD process is reaped (boot re-arm is fresh)",
      R.claim_delivery("J8", "J8.1", 1)[0] is True)
check("D2 the SAME live unit is never a second run (this process)",
      R.claim_delivery("J8", "J8.1", 1)[0] is False)
J.write_json(R.DISPATCH_RECEIPT, {"J8/J8.1/1": {"pid": 1, "ts": 1.0, "jid": "J8",
                                                "subjob": "J8.1", "attempt": 1}})
check("D3 ANY live owner is honoured, not only the claiming process",
      R.claim_delivery("J8", "J8.1", 1)[0] is False)


# --- E. the named regression pins are present and unchanged in role ------------
for _pid in ("e5c1a7b39d24", "c67f811f4858", "61af4e060552", "8781b8b3589f"):
    _hits = glob.glob(os.path.join(REPO, "tests", "acceptance", _pid + "*"))
    check("E the regression pin %s is present" % _pid, bool(_hits))

_n = len(RESULTS)
_ok = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (_ok, _n))
sys.exit(0 if _ok == _n else 1)
