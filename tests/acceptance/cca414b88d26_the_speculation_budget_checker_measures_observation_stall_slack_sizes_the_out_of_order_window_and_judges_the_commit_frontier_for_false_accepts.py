#!/usr/bin/env python3
"""cca414b88d26 — the speculation budget checker measures observation-stall slack, sizes the out-of-order window and judges the commit frontier for false accepts

Source: arXiv:2609.38201 (TomasuLLM: Out-of-Order Speculative Execution for LLM
Agents, 2026-09-22), newly searched for the 2026-12-26 auto-scheduled harness
update. The target ships only an OFF read-only stub (`model/decision.py:249`)
and measures no observation-stall slack. `harness/checks/speculation.py` is the
pure, report-only half: a caller-supplied record of tool calls and speculative
results in, a deterministic verdict out, reached through
`python3 forge.py speculation <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `slack` sums total, blocking-stall and draftable latency from the calls;
  3. `window` sizes `k = floor(draftable / avg_action)` and refuses a too-small
     slack instead of rounding it up to one;
  4. `validate` counts accepted / squashed and flags a published mismatch as a
     `false-accept`, which makes the frontier `unsafe`;
  5. an empty record is `insufficient-data`, never a silent green;
  6. `advise` maps a harness profile onto the speculation readiness it lacks;
  7. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `slack` is exercised on an empty record and on a single call.

Deterministic: no server, no model, no sandbox.
Run: python3 tests/acceptance/cca414b88d26_the_speculation_budget_checker_measures_observation_stall_slack_sizes_the_out_of_order_window_and_judges_the_commit_frontier_for_false_accepts.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-187-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import speculation as SP  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def near(a, b):
    return isinstance(a, (int, float)) and abs(a - b) < 1e-6


CALLS = [
    {"tool": "compile", "latency_ms": 1200, "blocking": True, "draftable": True},
    {"tool": "grep", "latency_ms": 300, "blocking": True, "draftable": False},
]

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: slack of an empty record is insufficient-data",
      SP.slack({})["verdict"] == "insufficient-data")
check("self-test: a single blocking call is its own stall",
      near(SP.slack({"calls": [{"latency_ms": 500}]})["stall_ms"], 500.0))

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(SP.FORMAT, str) and SP.FORMAT.strip() != "")
s = SP.slack({"calls": CALLS})
check("slack sums total / stall / draftable latency",
      near(s["total_ms"], 1500.0) and near(s["stall_ms"], 1500.0)
      and near(s["draftable_ms"], 1200.0), s)
check("slack carries the module FORMAT and counts the calls",
      s["format"] == SP.FORMAT and s["calls"] == 2)
check("a call with no latency is skipped, not counted",
      SP.slack({"calls": [{"latency_ms": "nope"}, {"latency_ms": 100}]})["calls"] == 2
      and near(SP.slack({"calls": [{"latency_ms": "nope"}, {"latency_ms": 100}]})["stall_ms"], 100.0))

# ---- 2. the speculation window ---------------------------------------------
w = SP.window({"calls": CALLS, "avg_action_ms": 300.0})
check("window sizes k = floor(draftable / avg_action)",
      w["k"] == 4 and w["verdict"] == "window-available", w)
check("window carries the module FORMAT",
      w["format"] == SP.FORMAT)
small = SP.window({"calls": [{"latency_ms": 100, "draftable": True}],
                   "avg_action_ms": 300.0})
check("a slack below one action is too-small, never rounded to one",
      small["k"] == 0 and small["verdict"] == "too-small", small)
check("window without an action cost is insufficient-data",
      SP.window({"calls": CALLS})["verdict"] == "insufficient-data")

# ---- 3. the commit frontier: false accepts make it unsafe -------------------
ok = SP.validate({"speculative": [{"matched": True, "published": True},
                                  {"matched": False, "published": False}]})
check("a validated result is accepted and a mismatch is squashed",
      ok["accepted"] == 1 and ok["squashed"] == 1 and ok["false_accepts"] == 0
      and ok["verdict"] == "safe", ok)
bad = SP.validate({"speculative": [{"matched": False, "published": True}]})
check("a published mismatch is a false accept and makes the frontier unsafe",
      bad["false_accepts"] == 1 and bad["verdict"] == "unsafe"
      and any(f["kind"] == "false-accept" for f in bad["findings"]), bad)
check("an empty frontier is insufficient-data",
      SP.validate({})["verdict"] == "insufficient-data")

# ---- 4. advise maps a harness profile onto the readiness it lacks -----------
check("a speculation-ready harness has no gaps",
      SP.advise({"records_tool_latency": True, "isolates_drafts": True,
                 "validates_before_commit": True, "squashes_mismatch": True,
                 "readonly_first": True})["findings"] == [])
gaps = SP.advise({})
check("an unprepared harness is told what it lacks",
      any(f["kind"] == "no-commit-frontier" for f in gaps["findings"])
      and any(f["kind"] == "no-squash" for f in gaps["findings"]), gaps)

# ---- 4b. non-finite / negative latencies are rejected -----------------------
import math as _math
_inf = _math.inf
_mixed = SP.slack({"calls": [{"latency_ms": 100, "draftable": True},
                            {"latency_ms": _inf, "draftable": True},
                            {"latency_ms": -50, "draftable": True},
                            {"latency_ms": "inf", "draftable": True},
                            {"latency_ms": "nan", "draftable": True}]})
check("inf/negative/NaN latencies are skipped, not summed",
      _mixed["total_ms"] == 100 and _mixed["draftable_ms"] == 100, _mixed)
_allbad = SP.slack({"calls": [{"latency_ms": _inf}, {"latency_ms": -1}, {"latency_ms": "x"}]})
check("all-invalid latencies are insufficient-data, not no-slack",
      _allbad["verdict"] == "insufficient-data" and _allbad["total_ms"] == 0
      and any(f["kind"] == "no-valid-latency" for f in _allbad["findings"]), _allbad)
check("window with an inf/negative avg_action_ms is insufficient-data",
      SP.window({"calls": CALLS, "avg_action_ms": _inf})["verdict"] == "insufficient-data"
      and SP.window({"calls": CALLS, "avg_action_ms": -5})["verdict"] == "insufficient-data")

# ---- 5. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes a speculation group", "speculation" in sub.choices)
spec_cmd = sub.choices["speculation"].get_default("fn") if "speculation" in sub.choices else None
check("the speculation handler is a round group `cmd_harness` will list",
      spec_cmd is not None
      and (getattr(spec_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["speculation"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches slack/window/validate/advise",
      {"slack", "window", "validate", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
