#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the active diagnostics issues reach the working session as one harness note, deduped by issue se) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""8dcac096b495 — the active diagnostics issues reach the working session as one harness note, deduped by issue set

WHY: the diagnostics issues reach an agent ONLY as a WebUI badge and a tool it
must remember to call, so an agent that never calls
`self.diagnostics` never learns its infrastructure is broken
(the buffered auto-notes fired on recorded FAILURES only, and `note_from_issue`
dropped every issue without a session — i.e. all the global ones). Operator
2026-12-27: send ONE `[harness]` note naming the active issues, to the session
that is WORKING, at the next turn's context — never mid-run.

Deterministic: pure function calls against a stubbed report, no writes, no
network, no server.

Run: python3 tests/acceptance/8dcac096b495_the_active_diagnostics_issues_reach_the_working_session_as_one_harness_note_deduped_by_issue_set.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _report(*severity_codes):
    return {"issues": [{"code": c, "severity": s, "title": c}
                       for s, c in severity_codes]}


SESSION = "pinsess"
# The report is the ONE owner (`collect_bounded`); stub it so the pin is pure and
# the auto-note switch is forced on regardless of the local config.
diagnostics._auto_enabled = lambda: True
diagnostics.collect_bounded = lambda session_id=None, model=None, host="127.0.0.1", \
    collect_fn=None: _report(
        ("error", "provider.request_failed"),
        ("warning", "backup.stale"),
        ("info", "sandbox.note"))
diagnostics.reset_auto_notes()
diagnostics._ISSUE_SIG.clear()

# 1. FIRST turn: one note naming the ACTIVE (error+warning) codes, info ignored.
diagnostics.queue_active_issue_notes(SESSION)
_notes = diagnostics.drain_auto_notes(SESSION)
check("one harness note is queued and drained for the working session",
      len(_notes) == 1, repr(_notes))
check("the note names the actionable codes and NEVER the info one",
      bool(_notes) and "provider.request_failed" in _notes[0]
      and "backup.stale" in _notes[0] and "sandbox.note" not in _notes[0],
      repr(_notes))
check("the note points the agent at the diagnostics tool",
      bool(_notes) and 'self.diagnostics' in _notes[0],
      repr(_notes))

# 2. SAME issue set, next turn: nothing re-sent (no per-turn nag).
diagnostics.queue_active_issue_notes(SESSION)
check("an UNCHANGED set is not re-sent on the next turn",
      diagnostics.drain_auto_notes(SESSION) == [])

# 3. The set CHANGES: a fresh note.
diagnostics.collect_bounded = lambda session_id=None, model=None, host="127.0.0.1", \
    collect_fn=None: _report(("error", "service.stale"))
diagnostics.queue_active_issue_notes(SESSION)
_notes2 = diagnostics.drain_auto_notes(SESSION)
check("a CHANGED set re-notifies once",
      len(_notes2) == 1 and "service.stale" in _notes2[0], repr(_notes2))

# 4. No actionable issue: no note; a resolved-then-returning issue notifies again.
diagnostics.collect_bounded = lambda session_id=None, model=None, host="127.0.0.1", \
    collect_fn=None: _report(("info", "sandbox.note"))
diagnostics.queue_active_issue_notes(SESSION)
check("no actionable issue = no note",
      diagnostics.drain_auto_notes(SESSION) == [])
diagnostics.collect_bounded = lambda session_id=None, model=None, host="127.0.0.1", \
    collect_fn=None: _report(("error", "service.stale"))
diagnostics.queue_active_issue_notes(SESSION)
check("a resolved-then-returning issue notifies again",
      len(diagnostics.drain_auto_notes(SESSION)) == 1)

# 5. Wiring: the turn loop announces the issues BEFORE it drains them.
AGENT = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
             encoding="utf-8").read()
check("the turn loop calls queue_active_issue_notes before drain_auto_notes",
      "queue_active_issue_notes" in AGENT
      and AGENT.index("queue_active_issue_notes") < AGENT.index("drain_auto_notes"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
