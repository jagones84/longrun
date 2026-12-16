#!/usr/bin/env python3
"""62fa3687b4b2 — the persisted goal verdict carries its missing evidence

WHY: operator screenshot (2026-12-16): the expandable `harness Verifier` row
under a turn showed a void body after a reload. Root cause, two halves:
(1) `httpapi._stamp_goal_verdict` persisted only the boolean
`meta.goal_verdict = 'verified'|'unverified'` — no objective/how/missing;
(2) the reload path (`10-session-actions.js`) called `_goalVerdictRow(d, ok)`
with no detail, so the row's body stayed empty. The live path carries detail
from the event; the persisted path must carry it too.

Run: python3 tests/acceptance/62fa3687b4b2_persisted_goal_verdict_carries_missing_evidence.py
"""
import inspect
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="goal-verdict-detail-")
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GOALS_DIR",
             "GRAPH_DIR", "RUNS_DIR", "EDITS_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key.lower())
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi as H  # noqa: E402
from longrun.plan import goal as G  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


G.start("verdict-detail-test", "make the requested artifact")
_sess = {"id": "verdict-detail-test",
         "messages": [{"role": "assistant", "content": "answer"}]}
_verdict = {"verified": False,
            "missing": ["the plan is not complete: 1/2 steps still open",
                        "no independent goal verification passed"]}
H._stamp_goal_verdict(_sess, _verdict)
_meta = (_sess["messages"][-1].get("meta") or {})
_gv = _meta.get("goal_verdict")
_gd = _meta.get("goal_verdict_detail") or {}
check("the persisted verdict still stamps the boolean the footer reads",
      _gv == "unverified", _gv)
check("the persisted verdict carries the missing evidence",
      any("steps still open" in str(m) for m in _gd.get("missing") or []), _gd)
check("the persisted verdict carries the how line",
      "did not pass" in str(_gd.get("how") or ""), _gd)
check("the persisted verdict carries the objective",
      "make the requested artifact" in str(_gd.get("objective") or ""), _gd)

# The reload renderer must pass the stored detail into the row.
_js = os.path.join(REPO, "webui", "assets", "app", "10-session-actions.js")
with open(_js, encoding="utf-8") as _f:
    _src = _f.read()
check("the reload passes the stored verdict detail to the row",
      "_goalVerdictRow(d, _gv === \"verified\", _gvDetail)" in _src
      or "_goalVerdictRow(d, _gv === \"verified\", _detail)" in _src, "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
