#!/usr/bin/env python3
"""a9db357246de — meter budget and hint block are surfaced to the model

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/a9db357246de_meter_budget_and_hint_block_are_surfaced_to_the_model.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))



# --- A. the meter + hint block exists and is bounded --------------------------
import tempfile
tmp = tempfile.mkdtemp(prefix="a9db-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
for _d in ("cfg", "sessions", "data"):
    os.makedirs(os.path.join(tmp, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import server as _srv  # noqa: E402,F401
from longrun.model import prompt as P  # noqa: E402
from longrun.model import context_limits as CL  # noqa: E402
from longrun.agent import agent as A  # noqa: E402

check("A1 meter_hint_block is a callable", callable(P.meter_hint_block))
check("A2 meter caps are config keys", CL.get("meter_hint_max_chars") > 0 and CL.get("meter_hint_lessons_cap") > 0)
blk = P.meter_hint_block({"id": "sess-test", "workspace": tmp}, ws=tmp, history=[])
check("A3 block renders non-empty", bool(blk) and "Meter" in blk, blk[:80])
check("A4 block is bounded by meter_hint_max_chars", len(blk) <= CL.get("meter_hint_max_chars") + 40, "len=%d" % len(blk))
check("A5 block names the budget", "Budget:" in blk and "tokens" in blk, blk[:120])

# --- B. it rides the user turn (volatile, cache-safe) -------------------------
ctx = A.user_turn_context(session_id="sess-test", sess={"id": "sess-test", "workspace": tmp, "messages": []}, history=[])
check("B1 user_turn_context carries the meter", "Meter" in ctx, ctx[:200])
# The meter is volatile (used tokens change every turn) so it must ride the
# user turn, never a system-prompt section — a system section would invalidate
# the provider prefix cache on every turn (JAG-276).
check("B1b meter is NOT a system-prompt section", not any(s["id"] == "meter" for s in P.SECTIONS))
check("B1c meter block is bounded", len(P.meter_hint_block({"id": "sess-test", "workspace": tmp}, ws=tmp, history=[])) <= CL.get("meter_hint_max_chars") + 40)
check("B2 user_turn_context carries no system-prompt section id", "## Identity" not in ctx)

# --- C. config wiring (d9ec5b4753bb contract) ----------------------------------
import yaml
with open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8") as _f:
    _y = (yaml.safe_load(_f) or {}).get("context") or {}
check("C1 tools.yaml declares meter_hint_max_chars", "meter_hint_max_chars" in _y, sorted(_y)[:5])
check("C2 tools.yaml declares meter_hint_lessons_cap", "meter_hint_lessons_cap" in _y)
check("C3 resolver knows both keys", "meter_hint_max_chars" in CL.DEFAULTS and "meter_hint_lessons_cap" in CL.DEFAULTS)


print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
