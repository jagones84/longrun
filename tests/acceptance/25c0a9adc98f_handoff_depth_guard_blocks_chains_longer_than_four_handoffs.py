#!/usr/bin/env python3
"""25c0a9adc98f — handoff depth guard blocks chains longer than four handoffs

WHY: Microsoft via Zaninotto Sep 2026: >4 agent-to-agent handoffs almost
always fail. Longrun governed handoff CONTENT but had no deterministic DEPTH
bound, so a chain could delegate 6-8 deep. This pins allow<4/warn=4/block>4.

Run: python3 tests/acceptance/25c0a9adc98f_handoff_depth_guard_blocks_chains_longer_than_four_handoffs.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.harness.checks import handoff_depth

check("depth 0..3 allows", all(handoff_depth.check(i)["verdict"] == "allow" for i in (0, 1, 2, 3)))
r4 = handoff_depth.check([{"to": "a"}, {"to": "b"}, {"to": "c"}, {"to": "d"}])
check("depth 4 warns with consolidation reason",
      r4["verdict"] == "warn" and "consolidate" in r4["reason"], repr(r4))
r6 = handoff_depth.check([1, 2, 3, 4, 5, 6])
check("depth 6 blocks and returns work to coordinator",
      r6["verdict"] == "block" and r6["depth"] == 6, repr(r6))
check("int and list chains agree",
      handoff_depth.check(5)["verdict"] == handoff_depth.check([0] * 5)["verdict"] == "block")
adv = handoff_depth.advise()
check("advise names the 4-bound and fan-out rule",
      adv["max_handoffs"] == 4 and any("fan" in r.upper() or "fan" in r for r in adv["rules"]), repr(adv))
check("never raises on garbage",
      handoff_depth.check(None)["verdict"] == "allow"
      and handoff_depth.check("xx")["verdict"] in ("allow", "warn", "block"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
