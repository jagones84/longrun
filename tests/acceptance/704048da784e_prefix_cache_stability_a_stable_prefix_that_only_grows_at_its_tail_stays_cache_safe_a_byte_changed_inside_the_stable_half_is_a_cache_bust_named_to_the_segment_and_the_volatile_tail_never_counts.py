#!/usr/bin/env python3
"""704048da784e — prefix-cache stability: a stable prefix that only grows at its tail stays cache-safe, a byte changed inside the stable half is a cache bust named to the segment, and the volatile tail never counts

WHY: Longrun ORDERS the prompt cache-safely (`model/prompt.py` "CACHE-SAFE
ORDERING"; `context_engine.py` keeps volatile text last) and `context_cost.py`
prices cached vs uncached input — but nothing asserts the stable prefix is
byte-stable between turns, and nothing detects a cache bust: a mutation that
lands inside the stable half instead of being pushed to the volatile tail.
`harness/checks/prefix_stability.py` is that assertion. This pin locks its
contract: identical prefixes are `stable`; a prefix that only grew at its tail is
`appended` (still cache-safe, no re-read); a byte changed inside the stable half is
`moved` (a bust, with the offending segment named); volatile text never affects the
verdict, and `track`/`advise` count the busts and the re-read cost.

Run: python3 tests/acceptance/704048da784e_prefix_cache_stability_a_stable_prefix_that_only_grows_at_its_tail_stays_cache_safe_a_byte_changed_inside_the_stable_half_is_a_cache_bust_named_to_the_segment_and_the_volatile_tail_never_counts.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []

from longrun.harness.checks import prefix_stability as ps  # noqa: E402


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def seg(name, kind, text):
    return {"name": name, "kind": kind, "text": text}


def turn(stable, volatile=""):
    parts = [seg("rules", "stable", stable[0]), seg("retrieved", "stable", stable[1])]
    if volatile:
        parts.append(seg("turn", "volatile", volatile))
    return {"segments": parts}


print("format", ps.FORMAT)
check("format is declared", ps.FORMAT == "longrun-prefix-stability/1", ps.FORMAT)

# 1. identical stable halves -> stable, cache-safe, nothing to re-read.
d = ps.divergence(turn(("RULES", "DOC")), turn(("RULES", "DOC")))
check("identical prefix is stable", d["action"] == "stable" and d["cache_safe"] is True, d)
check("nothing re-read", d["reread_chars"] == 0 and d["first_divergence"] is None, d)

# 2. growth purely at the tail -> appended, still cache-safe.
base = {"segments": [seg("rules", "stable", "RULES"), seg("retrieved", "stable", "DOC")]}
grown = {"segments": [seg("rules", "stable", "RULES"), seg("retrieved", "stable", "DOC"),
                      seg("extra", "stable", "MORE")]}
d2 = ps.divergence(base, grown)
check("tail growth is appended", d2["action"] == "appended", d2)
check("tail growth stays cache-safe", d2["cache_safe"] is True and d2["warm_chars"] == 8, d2)

# 3. a byte changed inside the stable half -> moved, a cache bust.
d = ps.divergence(turn(("RULES", "DOC")), turn(("RULEZ", "DOC")))
check("mid-prefix change is moved", d["action"] == "moved" and d["cache_safe"] is False, d)
check("the bust names the segment", d["first_changed_segment"] == "rules", d)
check("the bust is priced", d["reread_chars"] == 4 and d["first_divergence"] == 4, d)

# 4. a change ONLY in the volatile tail never moves the stable prefix.
d = ps.divergence(turn(("RULES", "DOC"), "turn one"), turn(("RULES", "DOC"), "turn two"))
check("volatile tail never counts", d["action"] == "stable" and d["cache_safe"] is True, d)

# 5. inserting a stable segment in the middle is a bust; appending one is not.
mid_prev = {"segments": [seg("a", "stable", "AAA"), seg("b", "stable", "BBB")]}
mid_cur = {"segments": [seg("a", "stable", "AAA"), seg("x", "stable", "ZZZ"), seg("b", "stable", "BBB")]}
check("mid insertion busts", ps.divergence(mid_prev, mid_cur)["action"] == "moved",
      ps.divergence(mid_prev, mid_cur))
tail_cur = {"segments": [seg("a", "stable", "AAA"), seg("b", "stable", "BBB"), seg("c", "stable", "CCC")]}
check("tail append does not bust", ps.divergence(mid_prev, tail_cur)["action"] == "appended",
      ps.divergence(mid_prev, tail_cur))

# 6. track across a conversation: one bust, one append, first_break points at it.
rep = ps.track([turn(("RULES", "DOC")), turn(("RULES", "DOC")),
                turn(("RULEZ", "DOC")), turn(("RULEZ", "DOC"))])
check("track finds the first break", rep["cache_safe"] is False and rep["first_break"] == 2, rep)
check("track prices the re-read", rep["reread_chars"] == 4, rep)

# 7. a clean conversation is cache-safe end to end.
rep = ps.track([turn(("RULES", "DOC")), turn(("RULES", "DOC")), turn(("RULES", "DOC"))])
check("clean run is cache-safe", rep["cache_safe"] is True and rep["first_break"] is None, rep)

# 8. advise: the verdict and the write policy are stated for the batch.
rep = ps.advise({"turns": [turn(("RULES", "DOC")), turn(("RULEZ", "DOC"))]})
check("advise states a verdict", "cache-busting" in rep["verdict"], rep)
check("advise states the write policy", "volatile" in rep["write_policy"], rep)

# 9. review-hardening: a volatile segment BEFORE a stable one is a bust even when the
#    concatenated stable text is byte-identical; a trailing volatile is not.
bad = {"segments": [seg("early", "volatile", "turn 1"),
                    seg("rules", "stable", "RULES"), seg("retrieved", "stable", "DOC")]}
d = ps.divergence(bad, bad)
check("volatile before stable is moved", d["action"] == "moved" and d["cache_safe"] is False, d)
check("the misorder names the segment", d["first_changed_segment"] == "early"
      and d["misordered_segment"] == "early", d)

# 10. review-hardening: a SHRINKING stable prefix is a bust, not a cache-safe append.
shrink = ps.divergence(grown, base)
check("shrink is moved", shrink["action"] == "moved" and shrink["cache_safe"] is False, shrink)

# 11. a segment RENAME with identical text keeps the prefix byte-stable: the verdict
#     is stable and NO bust is named (there is nothing to re-read).
renamed = {"segments": [seg("rules2", "stable", "RULES"), seg("retrieved", "stable", "DOC")]}
rn = ps.divergence(base, renamed)
check("rename-only stays stable with no bust named",
      rn["action"] == "stable" and rn["first_changed_segment"] is None, rn)

# 12. kind tags are case-insensitive: 'STABLE'/'Stable' still form the stable prefix.
upper = {"segments": [seg("rules", "STABLE", "RULES"), seg("retrieved", "Stable", "DOC")]}
check("kind tags are case-insensitive", ps.divergence(upper, base)["action"] == "stable",
      ps.divergence(upper, base))

# 13. a segment tagged neither stable nor volatile is SURFACED, not silently dropped
#     (a change to it would otherwise read as a false `stable`).
odd = {"segments": [seg("rules", "stable", "RULES"), seg("sys", "system", "SYS")]}
check("unknown segment kinds are surfaced", ps.divergence(base, odd)["unknown_kinds"] == ["system"],
      ps.divergence(base, odd))
check("track surfaces unknown kinds too",
      ps.track([base, odd])["unknown_kinds"] == ["system"], ps.track([base, odd]))

# 14. the kind FILTER is normalised like the tag: segments(turn, "STABLE") matches.
check("kind filter is case-insensitive too",
      len(ps.segments(upper, "STABLE")) == 2 and len(ps.segments(base, "STABLE")) == 2,
      (ps.segments(upper, "STABLE"), ps.segments(base, "STABLE")))

# 15. an unknown kind makes the verdict PROVISIONAL: `verified` is False even when the
#     observed prefix is byte-stable, and the run-level verdict says so.
same = {"segments": [seg("rules", "stable", "RULES"), seg("retrieved", "stable", "DOC")]}
odd2 = {"segments": [seg("rules", "stable", "RULES"), seg("retrieved", "stable", "DOC"),
                     seg("sys", "system", "SYS")]}
d = ps.divergence(same, odd2)
check("unknown kind is provisional, not certified",
      d["action"] == "stable" and d["verified"] is False
      and d["unknown_kinds"] == ["system"], d)
check("a fully-tagged pair is verified", ps.divergence(base, base)["verified"] is True,
      ps.divergence(base, base))
rep = ps.advise({"turns": [odd2, odd2]})
check("track/advise flag the provisional verdict",
      rep["verified"] is False and "provisional" in rep["verdict"], rep)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
