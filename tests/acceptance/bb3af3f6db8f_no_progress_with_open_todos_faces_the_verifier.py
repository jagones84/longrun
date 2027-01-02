#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a `no_progress` stop with OPEN todos must face the verifier.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""a25c20261229 — a `no_progress` stop with OPEN todos must face the verifier.

Operator screenshot 2026-12-29 05:22: a turn closed ``no progress · 0/5
tasks`` with 5 steps still open and the independent verifier never ran.
Root cause in ``agent/agent.py``:

- ``_blocked_stop("no_progress")`` returned True, so the normal close
  skipped ``_turn_verify_bounce`` entirely;
- ``_verifier_ok`` hard-excluded ``_kg_stop_reason != "no_progress"``, so
  the forced-close verifier was off too.

The anti-spin rationale (2026-12-26/27) is preserved for the case it was
measured on — a fact-free stop with NOTHING open still skips the verifier
and cannot re-arm the spin. Lifecycle blockers (same_call_repeat,
blocked_repeat, delegation_failed) still outrank the verifier always.

This pin locks:
  A  `_blocked_stop("no_progress", sess=<open>)` is False (verifier runs);
  B  `_blocked_stop("no_progress", sess=<done>)` is True (anti-spin kept);
  C  `_blocked_stop("no_progress")` without sess keeps the old skip;
  D  lifecycle blockers stay blocked even with open todos;
  E  ordinary stops stay unblocked;
  F  both close sites pass sess/goal_mode and `_verifier_ok` no longer
     hard-excludes no_progress by literal.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/bb3af3f6db8f_no_progress_with_open_todos_faces_the_verifier.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="a25-np-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.agent import agent as AG  # noqa: E402
from longrun.plan import taskgraph as TG  # noqa: E402


def _sess_with(statuses):
    sid = "a25-np-%s" % str(abs(hash(tuple(statuses))))[:8]
    TG.save({"key": sid, "run_id": sid, "plan": 1, "plan_base": 1, "nodes": [
        {"id": "n%d" % i, "label": "step %d" % i, "status": st, "deps": [],
         "plan": 1}
        for i, st in enumerate(statuses)]})
    return {"id": sid}


open_sess = _sess_with(["todo", "done"])
done_sess = _sess_with(["done", "done"])

check("A no_progress + open todos -> verifier NOT blocked",
      AG._blocked_stop("no_progress", sess=open_sess) is False)
check("B no_progress + nothing open -> anti-spin skip kept",
      AG._blocked_stop("no_progress", sess=done_sess) is True)
check("C no_progress without sess -> anti-spin skip kept",
      AG._blocked_stop("no_progress") is True)
check("D lifecycle blocker + open todos -> still blocked",
      AG._blocked_stop("same_call_repeat", sess=open_sess) is True
      and AG._blocked_stop("delegation_failed", sess=open_sess) is True)
check("E ordinary stops stay unblocked",
      AG._blocked_stop("incomplete", sess=open_sess) is False
      and AG._blocked_stop(None, sess=open_sess) is False)

SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
check("F normal close passes sess/goal_mode to _blocked_stop",
      "if not _blocked_stop(_kg_stop_reason, sess=sess, goal_mode=goal_mode):"
      in SRC)
check("F _verifier_ok uses _blocked_stop, no hard no_progress exclusion",
      'and _kg_stop_reason != "no_progress"' not in SRC
      and "not _blocked_stop(_kg_stop_reason, sess=sess," in SRC)
check("F closure door unchanged (closure=True still opens for no_progress)",
      "and not _blocked_stop(_kg_stop_reason, closure=True)):" in SRC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
