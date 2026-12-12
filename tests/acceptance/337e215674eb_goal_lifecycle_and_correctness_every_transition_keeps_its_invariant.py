#!/usr/bin/env python3
"""Every documented goal transition keeps the invariant it carries.

WHY THIS EXISTS (operator, 2026-12-12: "just a goal lifecycle and correctness
test, test it"). The goal record is the ONLY thing that makes a completion claim
honest: `status`, `effective_status`, `progress` and `verification` are read by
the WebUI bar, by the keepgoing supervisor and by the end-of-turn verifier. Each
of them is pinned somewhere, but the TRANSITIONS between them were not: nothing
asserted that pause/resume/edit/settle/delete leave the record in a state the
next reader can trust.

It runs against the REAL `longrun.plan.goal` and `longrun.plan.taskgraph`
modules — no mocks, no HTTP, no model call — because the defects this pins were
all in the record arithmetic, not in the caller.

The invariants, in the order a goal actually lives them:

  A  creation       a start creates an ACTIVE record with turn 1 and an empty
                    plan is NOT 'complete' (nothing done is not success)
  B  pause/resume   a paused goal REFUSES can_start, resume clears the note and
                    resets auto_rounds; both are idempotent (None, never a
                    silent second state)
  C  edit           replaces the objective, RESETS auto_rounds (a new objective
                    must not inherit the old budget), refuses empty text
  D  progress       struck nodes (cancelled/superseded) are counted but never
                    block; a `done` node WITHOUT evidence is UNPROVEN
  E  reopen         a goal claimed complete over a plan with an open step has
                    effective_status 'reopened', and settle() writes the
                    truthful 'active' back
  F  completion     every actionable step done + nothing unproven = complete,
                    and a completion over a closed plan STAYS completed
  G  emptied plan   an EMPTY plan is not a reopening: a completed goal keeps
                    its verdict and stays resumable (the `todo.write`-replaces-
                    the-list case, pinned in 9d2f6b1c4e87 for the verified
                    variant)
  H  verification   a verdict survives a closed plan, and a verdict OLDER than
                    the plan is marked stale with the reason
  I  delete         the record is gone and a new start begins at turn 1

A synthetic session id keeps live data untouched; every artefact created is
removed in `finally`, so the test is re-runnable and leaves no residue.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'src'))

from longrun.plan import goal, taskgraph  # noqa: E402

SID = 'acc-337e215674eb-%d' % int(time.time())
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%-5s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  [" + str(detail)[:170] + "]") if detail else ""))


def cleanup():
    try:
        goal.delete(SID)
    except Exception:
        pass
    try:
        p = taskgraph.path(SID)
        if os.path.exists(p):
            os.remove(p)
    except Exception:
        pass


cleanup()
try:
    # ---- A. creation -------------------------------------------------------
    check("A0 no goal before start", goal.load(SID) is None)
    check("A1 can_start is allowed with no goal", goal.can_start(SID) == (True, ""))

    rec = goal.start(SID, "lifecycle probe objective")
    check("A2 start creates an ACTIVE record", rec.get("status") == "active", rec.get("status"))
    check("A3 start counts turn 1", rec.get("turns") == 1, rec.get("turns"))
    check("A4 objective stored verbatim", rec.get("objective") == "lifecycle probe objective")
    check("A5 record persisted to disk", goal.load(SID) is not None)
    check("A6 status is one of the documented STATUSES", rec.get("status") in goal.STATUSES)

    pr = goal.progress(SID)
    check("A7 empty plan is not 'complete'", pr["complete"] is False, pr)
    check("A8 empty plan has 0 open and 0 done", (pr["open"], pr["done"]) == (0, 0), pr)

    # ---- B. pause / can_start refuses / resume -----------------------------
    rec = goal.start(SID, "")
    check("B1 a continuation counts another turn", rec.get("turns") == 2, rec.get("turns"))

    paused = goal.pause(SID, "operator paused")
    check("B2 pause sets status=paused", bool(paused) and paused.get("status") == "paused", paused)
    check("B3 pause stores the note", (paused or {}).get("note") == "operator paused")
    allowed, why = goal.can_start(SID)
    check("B4 can_start REFUSES a paused goal", allowed is False and "paused" in why, why)
    check("B5 pausing twice is a no-op (already paused -> None)", goal.pause(SID) is None)

    resumed = goal.resume(SID)
    check("B6 resume reactivates", bool(resumed) and resumed.get("status") == "active", resumed)
    check("B7 resume clears the pause note", "note" not in (resumed or {}))
    check("B8 resume resets auto_rounds", (resumed or {}).get("auto_rounds") == 0)
    check("B9 can_start allows again", goal.can_start(SID)[0] is True)
    check("B10 resume on a non-paused goal is None", goal.resume(SID) is None)

    # ---- C. edit -----------------------------------------------------------
    edited = goal.edit(SID, "edited objective")
    check("C1 edit replaces the objective", (edited or {}).get("objective") == "edited objective")
    check("C2 edit resets auto_rounds", (edited or {}).get("auto_rounds") == 0)
    check("C3 edit on a missing goal is None", goal.edit("zz-none-%d" % int(time.time()), "x") is None)
    check("C4 edit with empty text is refused", goal.edit(SID, "   ") is None)

    # ---- D. plan correctness: only ACTIONABLE steps count ------------------
    # Use the REAL constructor: an address resolved by hand puts the graph in a
    # file load(SID) never reads (measured: total=0 while 5 nodes were saved).
    graph = taskgraph.ensure(SID, session_id=SID, goal="edited objective")
    graph["nodes"] = [
        {"id": "n1", "label": "done with evidence", "status": "done",
         "evidence": [{"text": "ran the probe, exit 0"}],
         "sources": ["src/longrun/plan/goal.py:105"]},
        {"id": "n2", "label": "open step", "status": "todo"},
        {"id": "n3", "label": "cancelled step", "status": "cancelled"},
        {"id": "n4", "label": "superseded step", "status": "superseded"},
        {"id": "n5", "label": "done WITHOUT evidence", "status": "done"},
    ]
    graph["updated"] = time.time()
    taskgraph.save(graph)

    pr = goal.progress(SID)
    check("D1 total counts every node", pr["total"] == 5, pr)
    check("D2 done counts the two done nodes", pr["done"] == 2, pr)
    check("D3 open counts only the truly open node", pr["open"] == 1, pr)
    check("D4 struck counts cancelled+superseded", pr["struck"] == 2, pr)
    check("D5 steps = done+open (struck excluded)", pr["steps"] == 3, pr)
    check("D6 an evidence-less done node is UNPROVEN", pr["unproven"] == 1, pr)
    check("D7 plan is not complete with an open step", pr["complete"] is False, pr)

    # ---- E. completed goal whose plan reopened -----------------------------
    goal.complete(SID, "claimed done")
    st = goal.status(SID)
    check("E1 stored status=completed", (st.get("goal") or {}).get("status") == "completed")
    check("E2 effective_status is 'reopened' (open work remains)",
          st.get("effective_status") == "reopened", st.get("effective_status"))
    settled = goal.settle(SID)
    check("E3 settle writes the truthful state back to active",
          (settled or {}).get("status") == "active", (settled or {}).get("status"))

    # ---- F. genuine completion --------------------------------------------
    good = dict(graph)
    good["nodes"] = [
        {"id": "n1", "label": "step one", "status": "done",
         "evidence": [{"text": "probe exit 0"}], "sources": ["src/longrun/plan/goal.py:105"]},
        {"id": "n2", "label": "step two", "status": "done",
         "evidence": [{"text": "probe exit 0 again"}]},
        {"id": "n3", "label": "abandoned", "status": "superseded"},
    ]
    good["updated"] = time.time() + 1
    taskgraph.save(good)
    pr = goal.progress(SID)
    check("F1 every actionable step is done", pr["open"] == 0, pr)
    check("F2 nothing unproven", pr["unproven"] == 0, pr)
    check("F3 goal_complete() says complete", pr["complete"] is True, pr)
    goal.complete(SID, "goal complete")
    st = goal.status(SID)
    check("F4 a completed goal over a closed plan stays completed",
          st.get("effective_status") == "completed"
          and (st.get("goal") or {}).get("stopped") == "goal complete",
          st.get("effective_status"))

    # ---- G. an EMPTIED plan is not a reopening -----------------------------
    empty = taskgraph.ensure(SID, session_id=SID, goal="edited objective")
    empty["nodes"] = []
    empty["updated"] = time.time() + 2
    taskgraph.save(empty)
    pr = goal.progress(SID)
    check("G1 emptied plan reports total=0", pr["total"] == 0, pr)
    check("G2 emptied plan keeps the goal completed",
          goal.status(SID).get("effective_status") == "completed")
    check("G3 an emptied completed goal is resumable",
          (goal.resume(SID) or {}).get("status") == "active")

    # ---- H. the verification contract (no model call) ----------------------
    verified = dict(good)
    verified["updated"] = time.time() + 3
    taskgraph.save(verified)
    rec = goal.load(SID)
    rec["verification"] = {"verified": True, "at": time.time() + 10, "missing": []}
    goal.save(rec)
    st = goal.status(SID)
    check("H1 a verified verdict survives a closed plan",
          (st.get("verification") or {}).get("verified") is True, st.get("verification"))
    rec = goal.load(SID)
    rec["verification"] = {"verified": True, "at": time.time() - 9999, "missing": []}
    goal.save(rec)
    st = goal.status(SID)
    check("H2 a verdict OLDER than the plan is marked stale",
          (st.get("verification") or {}).get("stale") is True, st.get("verification"))

    # ---- I. delete ---------------------------------------------------------
    goal.delete(SID)
    check("I1 delete removes the record", goal.load(SID) is None)
    check("I2 a deleted goal starts fresh", goal.start(SID, "new").get("turns") == 1)
    goal.delete(SID)

finally:
    cleanup()

print("\n%d PASS / %d FAIL" % (len(PASS), len(FAIL)))
if FAIL:
    print("FAILED: " + "; ".join(FAIL))
sys.exit(1 if FAIL else 0)
