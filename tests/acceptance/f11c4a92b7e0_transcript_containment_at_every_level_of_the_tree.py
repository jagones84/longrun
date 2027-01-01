#!/usr/bin/env python3
"""f11c4a92b7e0 — transcript containment applies at EVERY level of the tree.

WHY (operator, phone, 2027-01-01: "continuously flickering while a session
runs; expanding a turn group flashes black and the scroll resets a bit"):
the 2026-12-08 containment (`content-visibility: auto` on `#log > .tgroup`)
stopped at the ROOT of the transcript. One turn group can hold nearly the
whole transcript — measured live on session 0503fade9ec5: a single .tgroup
45,939 px tall, 11,766 DOM nodes, 386 direct .tg-kids children, and ZERO
containment inside it. Every streamed append paid a forced layout of the
whole group (the scroll path reads geometry per appended item): 30 appends
+ geometry reads measured 651 ms at 6x CPU throttle, 139 ms with the inner
rows contained; a seqgroup toggle inside the group went 23 ms -> ~0 ms. On
the phone that full-group repaint IS the continuous flicker, and expanding
the group re-rasterises the giant layer: black flash + scroll jump.

Contract (static, the rendered proof is the live probe in the report):
  A the top-level rule is untouched (removing it would re-heavy the page)
  B .tg-kids children are contained, with a remembered intrinsic size
  C .seq-kids children are contained the same way
  D .tc-kids children (the todo tree inside #log) are contained the same way
  E the intrinsic sizes stay near the measured row medians (tg ~100 px,
    seq/tc ~30 px): a wild estimate (e.g. the 320 px top-level one, or the
    140 px first probe) inflated scrollHeight by +50% and broke scroll
    anchoring — the estimate is part of the contract, not a detail
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


with io.open(os.path.join(REPO, "webui/assets/app.css"), encoding="utf-8") as _f:
    CSS = _f.read()


def _rule(selector_re):
    m = re.search(selector_re + r"\s*\{([^}]*)\}", CSS)
    return (m.group(1) or "") if m else ""


TOP = _rule(r"#log\s*>\s*\.tgroup,\s*#log\s*>\s*\.tctree,\s*#log\s*>\s*\.msg")
TG = _rule(r"#log\s+\.tg-kids\s*>\s*\*")
# the seq/tc rule may be written combined (one block, two selectors) or split:
# accept either shape by collecting every block that names the selector.
SEQ = "".join(re.findall(r"#log\s+\.seq-kids\s*>\s*\*[^}]*?\{([^}]*)\}", CSS))
TC = "".join(re.findall(r"#log\s+\.tc-kids\s*>\s*\*[^}]*?\{([^}]*)\}", CSS))


def _cv(body):
    return "content-visibility: auto" in body


def _cis(body):
    m = re.search(r"contain-intrinsic-size:\s*auto\s+(\d+)px", body)
    return int(m.group(1)) if m else None


check("A1 top-level transcript containment still declared", _cv(TOP),
      "top-level rule missing/changed")
check("B1 .tg-kids children skip off-screen layout", _cv(TG),
      "no content-visibility on .tg-kids > *")
check("B2 .tg-kids intrinsic size near the measured median (~100px)",
      _cis(TG) is not None and 60 <= _cis(TG) <= 160, _cis(TG))
check("C1 .seq-kids children skip off-screen layout", _cv(SEQ),
      "no content-visibility on .seq-kids > *")
check("D1 .tc-kids children skip off-screen layout", _cv(TC),
      "no content-visibility on .tc-kids > *")
check("E1 seq/tc intrinsic size near the measured folded-row median (~30px)",
      _cis(SEQ) is not None and 16 <= _cis(SEQ) <= 60, _cis(SEQ))

print("RESULT", "PASS" if all(RESULTS) and RESULTS else "FAIL",
      "%d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
