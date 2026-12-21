#!/usr/bin/env python3
"""408d3ed55c6e — answer grounding check hits support claims ragas threshold

WHY: no harness check took (retrieved hits, answer) and judged whether the
answer's claims are actually carried by those hits. Neighbours do other jobs
(operational_policy grounds claims in observations, usage_signal attributes by
word overlap). A fabricated claim in an otherwise retrieved answer passed
every existing check.

Contract:
  A) module declares FORMAT and GROUNDED_THRESHOLD == 0.8, exposes audit(data);
  B) a fully supported answer scores 1.0 and is grounded;
  C) one fabricated claim is flagged unsupported (exactly that claim),
     score < threshold, not grounded;
  D) empty hits => nothing supported, score 0.0, not grounded;
  E) empty answer => defined behaviour: no claims, score 0.0, not grounded,
     no crash.

Deterministic Tier-0: lexical overlap only, no model, no network.
Run: python3 tests/acceptance/408d3ed55c6e_answer_grounding_check_hits_support_claims_ragas_threshold.py
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


try:
    from longrun.harness.checks import answer_grounding as AG
except Exception as exc:  # module missing = the defect this pin locks down
    check("A0 module importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

HITS = [
    {"id": "h1", "content": "The Eiffel Tower is located in Paris and was completed in 1889."},
    {"id": "h2", "text": "Paris is the capital city of France."},
]

check("A1 FORMAT declared", getattr(AG, "FORMAT", None) == "longrun-answer-grounding/1",
      getattr(AG, "FORMAT", None))
check("A2 threshold constant is 0.8", getattr(AG, "GROUNDED_THRESHOLD", None) == 0.8,
      getattr(AG, "GROUNDED_THRESHOLD", None))
check("A3 public audit(data) exposed", callable(getattr(AG, "audit", None)))

_b = AG.audit({"hits": HITS,
               "answer": "Paris is the capital city of France. "
                         "The Eiffel Tower is located in Paris and was completed in 1889."})
check("B1 fully supported answer scores 1.0", _b.get("score") == 1.0, json.dumps(_b))
check("B2 fully supported answer is grounded", _b.get("grounded") is True, json.dumps(_b))
check("B3 every claim supported, with hit ids",
      len(_b.get("claims") or []) == 2
      and all(c.get("status") == "supported" and c.get("supporting_hits") for c in _b["claims"]),
      json.dumps(_b))

_c = AG.audit({"hits": HITS,
               "answer": "Paris is the capital city of France. "
                         "The Eiffel Tower is made of solid gold."})
_unsup = [c for c in _c.get("claims") or [] if c.get("status") == "unsupported"]
check("C1 fabricated claim flagged unsupported, exactly that one",
      len(_unsup) == 1 and "gold" in _unsup[0].get("claim", ""), json.dumps(_c))
check("C2 score below threshold and not grounded",
      _c.get("score") is not None and _c["score"] < AG.GROUNDED_THRESHOLD
      and _c.get("grounded") is False, json.dumps(_c))

_d = AG.audit({"hits": [], "answer": "Paris is the capital city of France."})
check("D1 empty hits => nothing supported",
      _d.get("score") == 0.0 and _d.get("grounded") is False
      and all(c.get("status") == "unsupported" and not c.get("supporting_hits")
              for c in _d.get("claims") or []),
      json.dumps(_d))

_e = AG.audit({"hits": HITS, "answer": ""})
check("E1 empty answer => no claims, score 0.0, not grounded, no crash",
      _e.get("claims") == [] and _e.get("score") == 0.0 and _e.get("grounded") is False,
      json.dumps(_e))
_e2 = AG.audit({})
check("E2 empty input dict => same defined behaviour",
      _e2.get("claims") == [] and _e2.get("score") == 0.0 and _e2.get("grounded") is False,
      json.dumps(_e2))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
