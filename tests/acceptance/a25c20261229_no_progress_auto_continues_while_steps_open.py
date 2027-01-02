#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (b — no_progress with OPEN steps auto-continues, never closes.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""a25c20261229b — no_progress with OPEN steps auto-continues, never closes.

Operator 2026-12-29: "I don't want to see anymore agents blocked by no
progress ... the verifier shall look for remaining and make continue the
another turn automatically, not close the session until no remaining
 exist."

Measured class: keepgoing stopped ordinary turns as `no_progress` after
`no_progress_rounds` stale rounds, and the fact-free cap stopped the
iteration loop the same way — both closed the turn with steps open (the
05:22 screenshot: "no progress · 0/5 tasks"). The verifier fix
(a25c20261229) made that close HONEST; this pin makes it NOT CLOSE:

- keepgoing.decide: stale + open_nodes>0 + recoveries left ->
  {continue: True, reason: "no_progress_recovery"}; past the bound
  (`no_progress_recoveries` config, default 3) -> honest no_progress.
- stale + open_nodes==0 -> unchanged (nothing to recover for).
- goal_mode arm unchanged (2x stale -> no_progress).
- agent.py: fact-free cap recovers the same way (reset _fact_stale/_kg_stale,
  inject _no_progress_recovery_text, continue) and both decide sites pass
  no_progress_recoveries_used=_np_recoveries.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/a25c20261229_no_progress_auto_continues_while_steps_open.py
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.plan import keepgoing as KG  # noqa: E402

NOW = time.time()


def dec(**kw):
    base = dict(open_nodes=3, rounds=1, stale=99, started=NOW, now=NOW)
    base.update(kw)
    return KG.decide(**base)


check("A stale + open + recoveries left -> auto-continue",
      dec(no_progress_recoveries_used=0)
      == {"continue": True, "reason": "no_progress_recovery"})
check("A2 stale + open + recoveries left (2/3) -> auto-continue",
      dec(no_progress_recoveries_used=2)["continue"] is True)
check("B stale + open + recoveries spent -> honest no_progress",
      dec(no_progress_recoveries_used=3)
      == {"continue": False, "reason": "no_progress"})
check("B2 recoveries=0 config -> old hard stop",
      dec(no_progress_recoveries_used=0,
          override={"no_progress_recoveries": 0})
      == {"continue": False, "reason": "no_progress"})
check("C stale + nothing open -> unchanged close",
      dec(open_nodes=0, no_progress_recoveries_used=0)["continue"] is False)
# 2026-12-29 remote-etiology fix: the goal arm now ALSO recovers (bounded)
# before the honest stop — pin 2c6f54628e1f_no_progress_remote_etiologies
# locks the new arm; here the spent-bound stop is what remains.
check("D goal_mode arm recovers first, honest no_progress past bound",
      dec(goal_mode=True, goal_complete=False,
          no_progress_recoveries_used=0)
      == {"continue": True, "reason": "no_progress_recovery"}
      and dec(goal_mode=True, goal_complete=False,
              no_progress_recoveries_used=3)
      == {"continue": False, "reason": "no_progress"})
check("E fresh progress -> continue as before",
      dec(stale=0)["continue"] is True)
check("F config default bounds the recoveries",
      int(KG.cfg().get("no_progress_recoveries", 0) or 0) >= 1)

SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
check("G fact-free cap recovers instead of closing (open steps)",
      "turn.no_progress_recovery" in SRC
      and "_inject(_no_progress_recovery_text(sess), \"continue\")" in SRC)
check("G2 both decide sites pass recoveries used",
      SRC.count("no_progress_recoveries_used=_np_recoveries") == 2)
check("G3 recovery text exists and names open steps",
      "def _no_progress_recovery_text(" in SRC
      and "NO_PROGRESS RECOVERY" in SRC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
