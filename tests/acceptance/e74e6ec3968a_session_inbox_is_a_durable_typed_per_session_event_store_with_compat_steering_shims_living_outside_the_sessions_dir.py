#!/usr/bin/env python3
"""e74e6ec3968a — the orchestrator SessionInbox: a durable, TYPED, per-session
event store (its OWN dir), with `util.steering` as compat shims over it.

WHY (orchestrator mandate 2026-12-23, W0): steering used to be TWO in-memory
dicts (`STEER_INBOX` queue + `STEER_LOG` fold source) with no kind, no sender and
no ack state — the queue died with the process, so a steer typed while a turn was
blocked had no trace and was lost on restart. The ONE home is now
`util.session_inbox`: five typed kinds (`user_msg`/`steer_add`/`steer_redirect`/
`handoff`/`stop`), one durable JSON doc per session under its OWN directory (the
`data/sessions/` glob trap once killed `/api/sessions` — see `session_jobs.py`).
`util.steering` keeps its original API as shims so the ~50 `is_aborted` sites and
every door keep working with NO behaviour change.

Contract:
  A  append is typed + idempotent on the event id; depth reports per-kind counts
  B  drain is strict FIFO and moves pending -> applied; ack -> consumed
  C  the store SURVIVES a restart (a second process reads the same file)
  D  the ledger lives in its OWN dir, never under `data/sessions/`
  E  the `steering` shims keep their exact contract over the inbox
  F  `stores.adopt_live_steers` still folds a recorded steer as a user message
  G  the delete cascade purges the inbox ledger

Deterministic: temp data dirs, no network, no model, no server.
Run: python3 tests/acceptance/e74e6ec3968a_....py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="lr-e74e6-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(TMP, "session_inbox")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
for _k in ("GRAPH_DIR", "EDITS_DIR", "RUNS_DIR", "WORKSPACES_ROOT", "THREADS_DIR",
           "COSTS_DIR", "ROLES_DIR"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k.lower()))
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import session_inbox as IB   # noqa: E402
from longrun.util import steering as ST        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


SID = "sess-w0"

# ---- A: typed append, idempotent on id, depth ------------------------------
e1 = IB.append(SID, "steer_add", text="do X", event_id="ev-1")
check("A1 append returns a typed event", bool(e1) and e1["kind"] == "steer_add"
      and e1["state"] == "pending")
check("A2 an unknown kind is refused (None), not stored",
      IB.append(SID, "bogus_kind", text="x") is None)
e1b = IB.append(SID, "steer_add", text="CHANGED", event_id="ev-1")
check("A3 append is idempotent on the event id (first wins)",
      e1b["text"] == "do X" and len(IB.events(SID)) == 1)
IB.append(SID, "handoff", text="job done", job_id="J1")
d = IB.depth(SID)
check("A4 depth reports per-kind counts and pending total",
      d["pending"] == 2 and d["by_kind"].get("steer_add") == 1
      and d["by_kind"].get("handoff") == 1, d)

# ---- B: drain FIFO + ack ---------------------------------------------------
p = IB.pending(SID, kinds=IB.STEER_KINDS)
check("B1 pending filters by kind (only the steer)", len(p) == 1 and p[0]["text"] == "do X")
got = IB.drain(SID, kinds=IB.STEER_KINDS)
check("B2 drain returns the steers and moves them to applied",
      [g["text"] for g in got] == ["do X"]
      and IB.depth(SID)["pending"] == 1 and IB.depth(SID)["applied"] == 1)
n = IB.ack(SID, [got[0]["id"]], "consumed")
check("B3 ack consumes by id", n == 1 and IB.depth(SID)["consumed"] == 1)

# ---- C: survives a restart (another process reads the same file) -----------
IB.append(SID, "user_msg", text="ping")
_script = ("import os,sys;sys.path.insert(0,%r);"
           "from longrun.util import session_inbox as IB;"
           "print(IB.depth('%s')['pending'])" % (os.path.join(REPO, "src"), SID))
r = subprocess.run([sys.executable, "-c", _script], capture_output=True, text=True,
                   env=dict(os.environ))
check("C1 a SECOND process reads the pending event (durable on disk)",
      r.returncode == 0 and r.stdout.strip() == "2", r.stdout.strip() + r.stderr[-200:])

# ---- D: own dir, never under data/sessions --------------------------------
pp = IB.path_for(SID)
check("D1 the ledger path is under the inbox dir, not sessions",
      os.path.dirname(pp) == os.environ["LONGRUN_SESSION_INBOX_DIR"]
      and os.environ["LONGRUN_SESSIONS_DIR"] not in pp, pp)
check("D2 no *.json leaked into the sessions dir", os.listdir(os.environ["LONGRUN_SESSIONS_DIR"]) == [])

# ---- E: the steering shims keep their contract -----------------------------
S2 = "sess-w0-shim"
check("E1 push_steer returns the new depth", ST.push_steer(S2, "steer one") == 1)
ST.push_steer(S2, "steer two")
check("E2 pending_count / has_steer", ST.pending_count(S2) == 2 and ST.has_steer(S2))
check("E3 drain_steer returns both texts in order",
      ST.drain_steer(S2) == ["steer one", "steer two"])
check("E4 after drain nothing is pending", ST.pending_count(S2) == 0)
sis = ST.record_steer(S2, "logged")
check("E5 record_steer returns an id and appears in live_steers",
      bool(sis) and any(x["id"] == sis for x in ST.live_steers(S2)))
ST.push_steer(S2, "stranded")
check("E6 take_stranded pops the pending steer",
      ST.take_stranded(S2) == ["stranded"])
ST.drop_log_texts(S2, ["logged"])
check("E7 drop_log_texts consumes it (no longer live)",
      all(x["text"] != "logged" for x in ST.live_steers(S2)))

# ---- F: the fold still renders a steer as a real user message --------------
from longrun.memory import stores as M   # noqa: E402
S3 = "sess-w0-fold"
mid = ST.record_steer(S3, "operator words")
sess = {"id": S3, "messages": []}
M.adopt_live_steers(sess)
check("F1 the steer is folded as a user message keyed by steer_id",
      any(m.get("steer") and m.get("steer_id") == mid and m.get("content") == "operator words"
          for m in sess["messages"]), sess["messages"])
M.adopt_live_steers(sess)   # idempotent
check("F2 folding twice adds no duplicate",
      sum(1 for m in sess["messages"] if m.get("steer")) == 1)

# ---- G: the delete cascade purges the inbox --------------------------------
before = os.path.exists(IB.path_for(S3))
M.purge_session_artifacts(S3)
check("G1 purge removes the inbox ledger", before and not os.path.exists(IB.path_for(S3)))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
