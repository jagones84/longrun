#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (cold diagnostics placeholder is not a countable issue.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""2e06e85796eb — cold diagnostics placeholder is not a countable issue.

WHY (measured 2026-12-27 20:50, Architect): badge showed "1 issue"
(diagnostics.unavailable) while collect() returned 2 warnings and NO
unavailable issue. collect_bounded cold (deadline 1.0s, TTL 5s) returns a
placeholder dict with summary actionable=1 when the first collect exceeds
the deadline — the WebUI badge counts summary.actionable verbatim
(17-settings-window.js:106-111), so a still-computing report reads as one
fake issue forever under load. Same placeholder in api_v02 on exception,
silently (no log).

Fix pinned here (minimal, (c)+(d) from the brief):
  A  cold collect_bounded with slow collect_fn (>deadline): computing=True
     but summary actionable/warnings/errors == 0 (badge stays hidden).
  B  queue_active_issue_notes never queues diagnostics.unavailable/computing.
  C  api_v02 exception path logs the exception (source) and its placeholder
     summary actionable == 0.
  D  a real report still returns through the cache after compute lands.

Run: python3 tests/acceptance/2e06e85796eb_*.py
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
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import diagnostics as D  # noqa: E402

D._COLLECT_CACHE.update({"key": None, "ts": 0.0, "report": None})
D._COLLECT_GLOBAL.update({"ts": 0.0, "report": None})
D._COLLECT_RUNNING["on"] = False
D._COLLECT_EVENT.set()


def _slow(**k):
    time.sleep(1.6)
    return {"ok": True, "generated_at": time.time(),
            "summary": {"errors": 0, "warnings": 2, "info": 0, "actionable": 2},
            "issues": [{"code": "auth.token_missing", "severity": "warning"},
                       {"code": "telegram.stopped", "severity": "warning"}]}


# ---- A) cold placeholder not countable ---------------------------------------
r = D.collect_bounded(session_id="pin-cold", collect_fn=_slow)
summ = r.get("summary") or {}
check("A1 cold slow collect returns computing placeholder",
      r.get("computing") is True, r)
check("A2 placeholder summary actionable/warnings/errors all zero",
      summ.get("actionable") == 0 and summ.get("warnings") == 0
      and summ.get("errors") == 0, summ)

# ---- B) computing never queued as an issue note -------------------------------
try:
    D._ISSUE_SIG.pop("pin-cold", None)
except Exception:
    pass
note = D.queue_active_issue_notes("pin-cold")
check("B1 queue_active_issue_notes does not queue the computing placeholder",
      note is None or "diagnostics.unavailable" not in str(note), note)

# ---- C) api_v02 exception path logs + zero actionable (source) ----------------
API = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
           encoding="utf-8").read()
seg = API[API.index("report = diagnostics.collect_bounded("):]
seg = seg[:seg.index("return _r(handler, 200, report)")]
check("C1 api_v02 placeholder summary actionable is 0",
      '"actionable": 0' in seg, seg[:400])
check("C2 api_v02 exception path logs (logger/exception/print to stderr)",
      ("getLogger" in seg and "exception" in seg) or "traceback" in seg
      or "print(" in seg, seg[:400])

# ---- D) real report lands in cache --------------------------------------------
time.sleep(2.0)
r2 = D.collect_bounded(session_id="pin-cold", collect_fn=_slow)
check("D1 after compute lands, real report served (not computing)",
      r2.get("computing") is not True and (r2.get("summary") or {}).get("actionable") == 2,
      r2.get("summary"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
