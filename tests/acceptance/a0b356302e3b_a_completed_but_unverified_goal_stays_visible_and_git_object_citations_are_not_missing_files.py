#!/usr/bin/env python3
"""a0b356302e3b — a completed but unverified goal stays visible and git object citations are not missing files

WHY: on 2026-12-13 the operator showed the `architect` chat: the goal bar had
*vanished* while the harness footer still read "goal not verified · turn took
40.0s". Two coherence defects, plus the reason the verifier kept rejecting:

  (1) `goalVisible()` hid EVERY `completed` goal, verified or not — so a
      non-verified completion looked "annulled" while its stale footer said
      unverified: two surfaces, two answers for one state.
  (2) A turn that ended without touching the goal still stamped its verdict
      onto the answer (`_stamp_goal_verdict` unconditional), so the footer could
      contradict the recorded state with an old check.
  (3) `telegram`'s goal re-failed the SAME line every round: a citation
      `refs/notes/longrun@<sha>` names a git OBJECT, but `_path_candidate`'s
      shape test could not exclude it, so `_check_artifacts` reported a git
      citation as a file "not found" — the artefact layer blamed a file that
      never existed, and the judge never ran.
  (4) The `goal.unverified` chat line said only "the check failed", never WHICH
      items were missing (the missing list the agent must fix).

Run: python3 tests/acceptance/a0b356302e3b_a_completed_but_unverified_goal_stays_visible_and_git_object_citations_are_not_missing_files.py
"""
import os
import sys

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src"))

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.plan import goal as G      # noqa: E402

# ---- A. the bar hides ONLY when the independent check passed -----------------
check("A1 is_visible: only a VERIFIED completion hides",
      G.is_visible({}) is False
      and G.is_visible({"status": "active"}) is True
      and G.is_visible({"status": "paused"}) is True
      and G.is_visible({"status": "completed",
                        "verification": {"verified": True}}) is False
      and G.is_visible({"status": "completed",
                        "verification": {"verified": False}}) is True
      and G.is_visible({"status": "completed"}) is True)
_st = G.status("no-such-session")
check("A2 status() carries the server's own `visible` verdict for the bar",
      isinstance(_st, dict) and _st.get("visible") is False)

# ---- B. a git-object citation is NEVER a missing file ------------------------
check("B1 refs/notes/longrun@<sha> is not a path claim",
      G._path_candidate("refs/notes/longrun@d63f9849aec02f49516ae6fa083b6723fde1feb4") == "")
check("B2 a WHITESPACE git ref `ref@sha` as two words is not a path either",
      G._path_candidate("refs/notes/longrun@abc123") == "")
check("B3 a real path still passes the shape test",
      G._path_candidate("src/longrun/plan/goal.py") != ""
      and G._path_candidate("/home/jagones/Repositories/MyRepos/longrun/README.md") != "")
check("B4 the existing non-path shapes still pass (command, prose, flag)",
      G._path_candidate("git log -1 --format=%H") == ""
      and G._path_candidate("a sentence about the file") == ""
      and G._path_candidate("some/path --flag") == "")

# ---- C. the footer cannot outrun the record ---------------------------------
_http = _read("src/longrun/core/httpapi.py")
check("C1 the unverified event carries the concrete missing items",
      'missing=[str(m)[:200]' in _http and 'for m in (verdict.get("missing") or [])[:6]' in _http)
check("C2 stamping is conditional on the turn re-verifying the goal",
      'if bool((verdict or {}).get("verified")) or goal_mod.progress(' in _http
      and "_stamp_goal_verdict(sess, verdict)" in _http)

# ---- D. the chat line names WHAT must be fixed -------------------------------
_feed = _read("webui/assets/app/15-feed.js")
check("D1 the unverified chat line names the missing items",
      "the check could not confirm: " in _feed and "(d.missing || [])" in _feed
      and "miss.slice(0, 3)" in _feed)

# ---- E. the bar reads the server's verdict ----------------------------------
_ui13 = _read("webui/assets/app/13-plan-goal.js")
check("E1 goalVisible() delegates to the server `visible` flag",
      'if (typeof goalRec.visible === "boolean") return goalRec.visible;' in _ui13
      and "return !v.verified;" in _ui13)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
