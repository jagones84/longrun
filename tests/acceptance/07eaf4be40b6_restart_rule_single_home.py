#!/usr/bin/env python3
"""07eaf4be40b6 — the restart procedure has ONE home: the built-in Operating discipline.

Measured 2026-12-06: the procedure was split so that NO copy was complete. The
built-in bullet (`RULES_POLICY`) carried the ACTIVE verdict, the mtime comparison,
`harness.restart` and the deferred exit, but NOT the two endpoints to check, the
hard browser reload or the "prove it shipped" steps; `AGENTS.md` carried those steps
plus the code reference; `Global_rules.md` carried the operator copy. An agent
reading one half could not know the other existed — and the repo's own rule already
forbade it:

  `RULES_POLICY`: "Two copies of one rule are a bug: they drift, and the agent then
  obeys whichever it read last. Leave behind at most a pointer, never the text."

The fix makes the built-in bullet the WHOLE procedure and turns `AGENTS.md` into a
pointer. `Global_rules.md` is the OPERATOR's file (4a4fc2f8bddc E1 pins its copy; the two
must only not contradict), so it is deliberately NOT touched here.

Run: python tests/acceptance/07eaf4be40b6_restart_rule_single_home.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# =====================================================================
# A. the built-in bullet is the COMPLETE procedure
# =====================================================================
try:
    from longrun.agent import agent as A
    policy = A.RULES_POLICY
except Exception as e:  # noqa: BLE001
    print("FATAL: cannot import agent:", e)
    sys.exit(1)

check("A1 it names the two endpoints to check",
      "/api/chat/live" in policy and "/api/tools/running" in policy)
check("A2 it says they are checked one at a time (never chained)",
      # 2026-12-14 (minimal prompt): the clause was condensed to "empty, one at a
      # time" — the "never chained with `&&`" gloss was trimmed; the rule (check the
      # two endpoints one at a time) survives.
      re.search(r"one at a time", policy, re.I) is not None
      and "empty, one at a time" in policy)
check("A3 it names harness.restart", "harness.restart" in policy)
check("A4 it says the turn is RESUMED at boot",
      re.search(r"resumes\s+the turn", policy) is not None)
check("A5 it says the exit is DEFERRED for another session's turn",
      re.search(r"defers exit while another session's turn", policy) is not None)
check("A6 it carries the WebUI self-reload step",
      # 2026-12-14 (minimal prompt): the manual hard-reload step is GONE — the
      # policy now makes the harness reload every open tab ITSELF via
      # `harness.reload` (`webui.reload`), so no "HARD reload"/"Ctrl+Shift+R"
      # step is left for the operator to perform.
      "harness.reload" in policy and "webui.reload" in policy
      and "reloads ITSELF" in policy)
check("A7 it carries the PROVE-it step", "`GET /`" in policy)
check("A8 it still forbids killing another session's turn by force",
      # 2026-12-14: "by force" was trimmed; the prohibition on killing another
      # session's turn survives verbatim in the bullet.
      "kill another session's turn" in policy)
check("A9 the ACTIVE verdict requirement survives", "ACTIVE" in policy)

# =====================================================================
# B. AGENTS.md POINTS at it instead of restating the steps
# =====================================================================
AGENTS = os.path.join(REPO, "AGENTS.md")
agents = open(AGENTS, encoding="utf-8").read() if os.path.isfile(AGENTS) else ""

check("B0 AGENTS.md exists", bool(agents), AGENTS)
check("B1 AGENTS.md no longer restates the endpoints",
      "/api/chat/live" not in agents and "/api/tools/running" not in agents)
check("B2 AGENTS.md no longer restates the hard reload",
      "Ctrl+Shift+R" not in agents)
check("B3 it POINTS at the built-in Operating discipline",
      re.search(r"Operating\s+discipline", agents) is not None)
check("B4 it keeps the human label of the non-negotiable",
      "Never kill an agent turn" in agents)
check("B5 it keeps the code reference to the idle-safety",
      "core/restart.py" in agents)

# =====================================================================
# C. the operator copy may stay, but must not CONTRADICT the built-in
#    (the contradiction pin is 4a4fc2f8bddc's; here we only assert agreement)
# =====================================================================
GR = os.path.expanduser("~/.longrun/config/Global_rules.md")
gr = open(GR, encoding="utf-8").read() if os.path.isfile(GR) else ""
if gr:
    check("C1 a present Global_rules.md does not CONTRADICT the built-in",
          # 2026-12-13: the operator rewrote the home copy (no restart line at
          # all, neither restated nor deferred). The property is NO
          # CONTRADICTION — i.e. no ban string — which is robust to the copy
          # being a restatement, a deferral, or silent.
          all(bad not in gr for bad in
              ("Never restart on your own initiative", "Non si riavvia",
               "riavvio vietato")))
    check("C2 the built-in does not contradict it",
          "Never restart on your own initiative" not in policy)
else:
    check("C1 Global_rules.md is optional and absent — nothing to contradict", True)

print()
passed = sum(1 for r in RESULTS if r)
print("07eaf4be40b6: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
