#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (openrouter reasoning_details streams as think and identical narration rows are deduped) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""6237ee648f77 — openrouter reasoning_details streams as think and identical narration rows are deduped

WHY: <the measurement that shows the defect>.

Run: python3 tests/acceptance/6237ee648f77_openrouter_reasoning_details_streams_as_think_and_identical_narration_rows_are_deduped.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))



# --- A. reasoning_details is parsed as think (OpenRouter dialect) ------------
import tempfile
tmp = tempfile.mkdtemp(prefix="6237-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
for _d in ("cfg", "sessions", "data"):
    os.makedirs(os.path.join(tmp, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import server as _srv  # noqa: E402,F401
from longrun.model import rllm as RL  # noqa: E402
from longrun.agent import agent as A  # noqa: E402

check("A1 helper exists", callable(RL._reasoning_delta_text))
check("A2 flat reasoning_content wins", RL._reasoning_delta_text({"reasoning_content": "flat"}) == "flat")
check("A3 flat reasoning wins", RL._reasoning_delta_text({"reasoning": "flat2"}) == "flat2")
check("A4 reasoning_details text", RL._reasoning_delta_text({"reasoning_details": [{"text": "hello "}, {"text": "world"}]}) == "hello world")
check("A5 reasoning_details summary", RL._reasoning_delta_text({"reasoning_details": [{"summary": "sum"}]}) == "sum")
check("A6 reasoning_details content", RL._reasoning_delta_text({"reasoning_details": [{"content": "c"}]}) == "c")
check("A7 empty delta yields empty", RL._reasoning_delta_text({"content": "answer"}) == "")
check("A8 non-dict yields empty", RL._reasoning_delta_text(None) == "")
check("A9 non-streaming msg shape", RL._reasoning_delta_text({"reasoning_details": [{"text": "x"}]}) == "x")

# --- B. identical narration is deduped (one owner: _last_say) -----------------
src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
check("B1 dedupe state exists", '_last_say = {"t": ""}' in src)
check("B2 dedupe compares normalized", '_say_norm != _last_say["t"]' in src)
check("B3 dedupe records the last", '_last_say["t"] = _say_norm' in src)


print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
