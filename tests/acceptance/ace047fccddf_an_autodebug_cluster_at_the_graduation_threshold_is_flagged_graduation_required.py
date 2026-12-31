#!/usr/bin/env python3
"""ace047fccddf — a cluster at the graduation threshold is flagged graduation: required

WHY: the same failure CLASS (one `failure_mode` + one class slug) recurring N times
was answered every night with another LLM-handled instance fix — never with the
deterministic guard the recurrence demands. This pin locks the determinism
GRADUATION: the register READ clusters entries, and a cluster at/over the
config-bound threshold marks each of its entries `graduation: required`, surfaces
the clusters in the report (`graduations`) and as a finding, and (below the
threshold) flags nothing.

Deterministic: register text in a temp dir, no model, no server, no network.
Run: python3 tests/acceptance/ace047fccddf_*.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.harness.checks import autodebug_register as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entry(day, sess, mode="step_repetition"):
    """One entry of the SAME class: the id differs only by date + 8-hex session."""
    name = "202612%s-0800-%s-read-loop.md" % (day, sess)
    text = ("---\nid: %s\nfound_at: 2026-12-%s 08:00\nstatus: open\n"
            "failure_mode: %s\n---\n# the same class recurs\n## Symptom\nx\n"
            % (name[:-3], day, mode))
    return R.parse(text, name)


# The three ids differ ONLY by a dropped date and a dropped 8-hex session token.
a = entry("20", "aabbccdd")
b = entry("21", "11223344")
c = entry("22", "99aabbcc")
check("A1 the three entries share ONE cluster key",
      len({R.cluster_key(e) for e in [a, b, c]}) == 1,
      [R.cluster_key(e) for e in [a, b, c]])

below = R.report([a, b], cluster_threshold=3)
check("B1 below the threshold: no graduation",
      below["graduations"] == [] and not (below.get("open") or [{}])[0].get("graduation"),
      below["graduations"])

at = R.report([a, b, c], cluster_threshold=3)
check("C1 at the threshold the cluster is surfaced",
      len(at["graduations"]) == 1 and at["graduations"][0]["n"] == 3,
      at["graduations"])
check("C2 every entry of the cluster is marked graduation: required",
      all(r.get("graduation") == "required" for r in at["open"]),
      [r.get("graduation") for r in at["open"]])
check("C3 the report carries a graduation-required finding",
      any(f.get("kind") == "graduation-required" for f in at["findings"]), at["findings"])
check("C4 the card names the graduation duty",
      "graduation required" in R.render(at), R.render(at)[-300:])

# A config-bound threshold: two recurrences suffice when the bound is 2.
two = R.report([a, b], cluster_threshold=2)
check("D1 the threshold is config-bound (2 flags a cluster of 2)",
      len(two["graduations"]) == 1 and two["graduations"][0]["n"] == 2, two["graduations"])

# A graduated cluster (the durable record) is marked, never re-hidden.
rec = R.report([a, b, c], cluster_threshold=3, graduated=[R.cluster_key(a)])
check("E1 the durable record marks the cluster graduated",
      rec["graduations"][0]["graduated"] is True, rec["graduations"])

# 2026-12-31: the REAL filing shape — the same class filed at DIFFERENT minutes
# must still cluster. The clock lives in the file name (`YYYYMMDD-HHMM-…`); before
# the fix it survived `normalise_slug`, so two real entries never shared a cluster
# and graduation could never fire outside these fixtures.
def entry_hhmm(day, hhmm, sess):
    nam = "202612%s-%s-%s-read-loop.md" % (day, hhmm, sess)
    txt = ("---\nid: %s\nfound_at: 2026-12-%s 08:00\nstatus: open\n"
           "failure_mode: step_repetition\n---\n# same class, different clock\n"
           "## Symptom\nx\n" % (nam[:-3], day))
    return R.parse(txt, nam)


d = entry_hhmm("20", "0800", "aabbccdd")
e = entry_hhmm("21", "1547", "11223344")
f = entry_hhmm("22", "0305", "99aabbcc")
check("F1 the same class filed at DIFFERENT minutes shares ONE cluster",
      len({R.cluster_key(x) for x in [d, e, f]}) == 1,
      [R.cluster_key(x) for x in [d, e, f]])
check("F2 that realistic cluster reaches the graduation threshold",
      len(R.report([d, e, f], cluster_threshold=3)["graduations"]) == 1,
      R.report([d, e, f], cluster_threshold=3)["graduations"])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
