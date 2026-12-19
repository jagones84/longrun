#!/usr/bin/env python3
"""01666a0748be — preship gate blocks ship on a red required step and passes only with an independent review

WHY: evolve.review (LLM + signals) alone did not stop bad ships: no deterministic
gate owned the sequence scope -> tests -> secrets -> health -> independent
review, with a retry cap and structured evidence. This pin locks the PURE
verdict: a red/missing required step blocks, a review by the author blocks,
attempts past the cap escalate (block), unexercised required work blocks.

Run: python3 tests/acceptance/01666a0748be_preship_gate_blocks_ship_on_a_red_required_step_and_passes_only_with_an_independent_review.py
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


from longrun.harness.checks import preship_gate as G  # noqa: E402


def base():
    return {
        "format": G.FORMAT, "author": "alice", "attempt": 1, "max_attempts": 3,
        "runtime_changed": False,
        "steps": [
            {"name": "scope", "status": "pass", "required": True},
            {"name": "guardrail", "status": "pass", "required": True},
            {"name": "targeted_tests", "status": "pass", "required": True},
            {"name": "secret_scan", "status": "pass", "required": True},
            {"name": "health", "status": "skip", "required": False},
        ],
        "review": {"reviewer": "bob", "verdict": "pass", "head": "abc"},
        "head": "abc", "not_exercised": [],
    }


v = G.evaluate(base())
check("complete evidence + independent passing review ships",
      v["verdict"] == "pass" and v["blocked"] is False, v)

r = base(); r["steps"][2]["status"] = "fail"
v = G.evaluate(r)
check("a red required step blocks ship", v["verdict"] == "block"
      and any("targeted_tests" in x for x in v["reasons"]), v)

r = base(); r["steps"] = [s for s in r["steps"] if s["name"] != "secret_scan"]
v = G.evaluate(r)
check("a MISSING required step blocks (not silently skipped)",
      v["verdict"] == "block" and any("secret_scan" in x for x in v["reasons"]), v)

r = base(); r["review"]["reviewer"] = "alice"
v = G.evaluate(r)
check("review by the AUTHOR blocks (reviewer != author)",
      v["verdict"] == "block" and any("review" in x for x in v["reasons"]), v)

r = base(); r["review"] = None
v = G.evaluate(r)
check("no review evidence blocks", v["verdict"] == "block", v)

r = base(); r["review"]["head"] = "different"
v = G.evaluate(r)
check("review of a DIFFERENT head blocks (stale review)", v["verdict"] == "block", v)

# 2026-12-19 (evolve.review findings on the spec-program commits, verified):
# a review that does not NAME its head, a record that does not name the
# shipping head, and an unnamed author all used to PASS — independence and
# head-binding must be POSITIVELY established, never defaulted.
r = base(); del r["review"]["head"]
v = G.evaluate(r)
check("review WITHOUT a head blocks (head-binding is positive, not defaulted)",
      v["verdict"] == "block" and any("head" in x for x in v["reasons"]), v)

r = base(); r["head"] = ""
v = G.evaluate(r)
check("record WITHOUT the shipping head blocks", v["verdict"] == "block", v)

r = base(); r["author"] = ""
v = G.evaluate(r)
check("EMPTY author blocks (independence cannot be established)",
      v["verdict"] == "block" and any("author" in x for x in v["reasons"]), v)

r = base(); r["steps"][2]["status"] = "fail"
r["steps"].append({"name": "targeted_tests", "status": "pass", "required": True})
v = G.evaluate(r)
check("a DUPLICATE pass step does not mask the failed one (worst status wins)",
      v["verdict"] == "block" and any("targeted_tests" in x for x in v["reasons"]), v)

r = base(); r["attempt"] = 4
v = G.evaluate(r)
check("attempts past the cap escalate: block + escalate flag",
      v["verdict"] == "block" and v["escalate"] is True, v)

r = base(); r["runtime_changed"] = True
v = G.evaluate(r)
check("runtime changed + health only skipped blocks (post-restart proof owed)",
      v["verdict"] == "block" and any("health" in x for x in v["reasons"]), v)

r = base(); r["not_exercised"] = ["live surface turn"]
v = G.evaluate(r)
check("declared not_exercised work is carried in the verdict, not hidden",
      v["verdict"] == "pass" and v["not_exercised"] == ["live surface turn"], v)

check("evaluate never raises on garbage", G.evaluate(None)["verdict"] == "block"
      and G.evaluate({"steps": "x"})["verdict"] == "block")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
