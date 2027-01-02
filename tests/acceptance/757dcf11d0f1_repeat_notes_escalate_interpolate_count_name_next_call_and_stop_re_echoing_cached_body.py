#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (repeat notes escalate: interpolate the blocked count, name) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""757dcf11d0f1 — repeat notes escalate: interpolate the blocked count, name
the next call, and stop re-echoing the cached body.

WHY (measured 2026-12-27, session telegram): after dispatching job J4 the
agent re-emitted `agent.list {}` repeatedly instead of waiting on J4. The
successful-repeat guard answered from cache but every refusal carried a
BYTE-IDENTICAL steer plus the same cached roster re-appended
(`body[:8000]`), re-anchoring the loop. The failed lane already interpolates
its count (`repeat #N`); the successful lanes ignored their `repeats`
argument entirely.

Fix pinned here (harmonised with 5cc3409581e6, which keeps legacy direct
calls byte-identical so I-2 can suppress them):
  A  two consecutive refusals for the same hash (blocked_n=1 then 2) are NOT
     byte-identical and carry the interpolated blocked count.
  B  the cached body appears ONLY on the first refusal of a chain; later
     refusals carry the steer + named next call without the body.
  C  the agent.list note names agentcall.launch / sessions.peek as the
     productive next call; sessions.list and job.get name theirs too.
  D  the forgiveness warning escalates too: it states the chain was forgiven,
     that re-emitting wastes a step, and names the next call.
  E  no turn-stop is introduced on the repeat paths (no stop_reason / exit in
     the note builders), and the first line pins key on is preserved.
  F  the live lanes pass the escalating blocked count (source check).

Run: python3 tests/acceptance/757dcf11d0f1_*.py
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


from longrun.agent import agent as A  # noqa: E402


def _call(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except TypeError as e:
        return None if "blocked_n" in str(e) else (_ for _ in ()).throw(e)


BODY = "ROSTER-BODY-MARKER agent.list cached roster bytes"

# ---- A) escalating, interpolated notes --------------------------------------
n1 = _call(A._repeat_cached_note, "agent.list", 3, BODY, [], blocked_n=1)
n2 = _call(A._repeat_cached_note, "agent.list", 3, BODY, [], blocked_n=2)
check("A1 builders accept the escalating blocked count",
      n1 is not None and n2 is not None, (n1, n2))
check("A2 consecutive refusals are not byte-identical", n1 != n2, (n1, n2))
check("A3 the interpolated count differs per refusal",
      bool(n1) and bool(n2) and "1" in n1 and "2" in n2 and n1 != n2, (n1, n2))
s1 = _call(A._repeat_success_block_note, "agent.list", 3, [], blocked_n=1)
s2 = _call(A._repeat_success_block_note, "agent.list", 3, [], blocked_n=2)
check("A4 success block note escalates too", bool(s1) and bool(s2) and s1 != s2,
      (s1, s2))
r1 = _call(A._repeat_receipt_note, "evolve.commit", 1, BODY, [], blocked_n=1)
r2 = _call(A._repeat_receipt_note, "evolve.commit", 1, BODY, [], blocked_n=2)
check("A5 receipt note escalates too", bool(r1) and bool(r2) and r1 != r2,
      (r1, r2))

# ---- B) cached body only on the first refusal -------------------------------
check("B1 first refusal carries the cached body", bool(n1) and BODY in n1, n1)
check("B2 later refusal does NOT re-echo the body",
      bool(n2) and BODY not in n2, n2)
check("B3 later receipt refusal does NOT re-echo the receipt",
      bool(r2) and BODY not in r2, r2)

# ---- C) the note names the productive next call -----------------------------
check("C1 agent.list note names agentcall.launch",
      bool(n1) and "agentcall.launch" in n1, n1)
check("C2 agent.list note names sessions.peek",
      bool(n1) and "sessions.peek" in n1, n1)
sl = _call(A._repeat_success_block_note, "sessions.list", 3, [], blocked_n=1)
check("C3 sessions.list note names sessions.peek/lifecycle",
      bool(sl) and "sessions.peek" in sl and "sessions.lifecycle" in sl, sl)
jg = _call(A._repeat_success_block_note, "job.get", 3, [], blocked_n=1)
check("C4 job.get note names agentcall.wait and warns against polling",
      bool(jg) and "agentcall.wait" in jg, jg)

# ---- D) forgiveness warning escalates ---------------------------------------
w1 = _call(A._repeat_warn_note, "agent.list", 3, blocked_n=1)
w2 = _call(A._repeat_warn_note, "agent.list", 3, blocked_n=2)
check("D1 warn notes differ per refusal and carry the count",
      bool(w1) and bool(w2) and w1 != w2, (w1, w2))
check("D2 warn note states the chain was forgiven",
      bool(w1) and "forgiven" in w1.lower(), w1)
check("D3 warn note says re-emitting wastes a step",
      bool(w1) and "wastes a step" in w1, w1)
check("D4 warn note names the next call again",
      bool(w1) and "agentcall.launch" in w1, w1)

# ---- E) preserved contract: first line, no turn-stop ------------------------
check("E1 first line preserved (pins key on it)",
      bool(s1) and s1.splitlines()[0]
      == "SYSTEM (harness) — CALL BLOCKED. It was NOT executed.", s1)
SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
_seg = SRC[SRC.index("def _repeat_success_block_note"):
           SRC.index("def _repeat_record")]
check("E2 no turn-stop introduced in the note builders",
      "stop_reason" not in _seg and "sys.exit" not in _seg
      and "blocked_repeat\"" not in _seg,
      _seg[:200])

# ---- F) live lanes pass the escalating count --------------------------------
check("F1 single/batch/readpath lanes pass blocked_n",
      SRC.count("blocked_n=") >= 6, SRC.count("blocked_n="))
check("F2 one home for the next-call map next to the surface hint",
      "_REPEAT_NEXT_CALL" in SRC
      and SRC.index("_REPEAT_NEXT_CALL") < SRC.index("def _repeat_success_block_note"),
      "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
