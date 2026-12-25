#!/usr/bin/env python3
"""61494d8e3858 — the optimizer's reproduce-or-revert gate sees LIVE evidence (ITER-01 / R162).

`improve._reproduction_gate` (VERSE, arXiv:2610.02616 §2.2) reverts a proposal whose
recorded OUTCOME CHANGE did not reproduce. It was DEAD for real proposals: `optimizer.run()`
never put `failure_mode` / `outcome_change` / `reproduces` in its evidence, and `_submit`
forwards them only "when the evidence has them" — so the gate could never fire. That is the
carried-forward open item 3 of the ITER-01 closure (`.agent/docs/research/2026-11-20_iter54-closure.md`).
`optimizer._reproduction_evidence` now derives the three keys from this session's record and
the parent window (`RUNS_DIR`).

Contract:
  A a clean session that behaves as its parents carries NO failure_mode / outcome_change,
    so the gate never touches an ordinary proposal
  B a non-clean session carries its classified failure mode (`failure_cause`)
  C a ONE-OFF deviation records outcome_change + reproduces=False, and approving it is
    REVERTED (the noise control)
  D a deviation already seen in the window records reproduces=True, and approving it
    applies the delta

Deterministic: isolated temp stores, stubbed model, no network, no server.
Run: python3 tests/acceptance/61494d8e3858_optimizer_reproduction_gate.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1348-")
RUNS = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_RUNS_DIR"] = RUNS
os.environ["LONGRUN_OPTIMIZER_LOG"] = os.path.join(TMP, "optimizer_runs.jsonl")
os.environ["LONGRUN_PROPOSALS_DIR"] = os.path.join(TMP, "proposals")
os.environ["LONGRUN_IMPROVEMENT_DIR"] = os.path.join(TMP, "improvement")
os.makedirs(RUNS, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import runmetrics       # noqa: E402
from longrun.evolve import optimizer        # noqa: E402
from longrun.util import improve            # noqa: E402
from longrun.tools import registry          # noqa: E402

registry._external_tools = lambda: {}       # no external MCP scan

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def reset_runs():
    for n in os.listdir(RUNS):
        try:
            os.remove(os.path.join(RUNS, n))
        except OSError:
            pass
    runmetrics._START.clear()


def parent(key, outcome, code=None, age=100):
    """A PARENT run record (a previous session's row) with an older mtime."""
    rec = {"key": key, "outcome": outcome, "tokens": 10, "steps": 1}
    if code is not None:
        rec["code"] = code
        rec["failure_cause"] = runmetrics.classify_cause(outcome, None, None, code)
    p = os.path.join(RUNS, key + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(rec, f)
    t = time.time() - age
    os.utime(p, (t, t))


def current(sid, outcome, code=None, steps=3):
    runmetrics.start(sid)
    runmetrics.finish(sid, tokens=500, steps=steps, outcome=outcome,
                      code=code, model="test-model")


def fresh_delta(tag):
    """A registry delta the applier would NOT drop as a no-op (ef493c9c02e3's pattern)."""
    live = (registry.tool_spec("shell.exec") or {}).get("auto_approve") or []
    entry = "^%s(\\s|$)" % tag
    n = 0
    while entry in live:
        n += 1
        entry = "^%s-%d(\\s|$)" % (tag, n)
    return {"target": "shell.exec", "field": "auto_approve", "add": [entry],
            "reason": "repeated friction", "confidence": "medium",
            "prediction": {"fixes": ["repeated friction"],
                           "risks": ["shell.exec auto_approve regression"]}}


# ── A · a clean session that behaves as its parents is left alone ──────────
reset_runs()
parent("a1", "done")
parent("a2", "done")
current("c-clean", "done")
optimizer._call_model = lambda prompt, model=None: json.dumps(fresh_delta("v1348a"))
r = optimizer.run("c-clean")
ev = r.get("evidence") or {}
check("A1 a clean session carries no failure mode", "failure_mode" not in ev, ev)
check("A2 and no outcome change (it behaves as usual)", "outcome_change" not in ev, ev)
check("A3 the run submitted a proposal", bool(r.get("proposal_id")), r)
exp_a = (improve.get_proposal(r.get("proposal_id")) or {}).get("experiment") or {}
check("A4 the experiment carries no outcome change",
      exp_a.get("outcome_change") is None, exp_a)

# ── B · a non-clean session carries its classified failure mode ────────────
reset_runs()
parent("b1", "done")
parent("b2", "done")
current("c-fail", "error", code=1)
optimizer._call_model = lambda prompt, model=None: json.dumps(fresh_delta("v1348b"))
r = optimizer.run("c-fail")
ev = r.get("evidence") or {}
check("B1 the failure mode is the classified cause (harness)",
      ev.get("failure_mode") == "harness", ev)
check("B2 the deviation is recorded as an outcome change",
      ev.get("outcome_change") == "error", ev)
check("B3 a one-off deviation does not reproduce", ev.get("reproduces") is False, ev)

# ── C · approving a non-reproducing change is REVERTED ─────────────────────
pid = r.get("proposal_id")
exp_c = (improve.get_proposal(pid) or {}).get("experiment") or {}
check("C1 the proposal carried the verdict into its experiment",
      exp_c.get("reproduces") is False and exp_c.get("failure_mode") == "harness", exp_c)
dec = improve.decide(pid, "approve")
check("C2 approval is refused as not-reproduced",
      dec.get("ok") is False and dec.get("error") == "not-reproduced", dec)
me = improve.get_proposal(pid) or {}
check("C3 the row is stamped reverted to its parent",
      me.get("status") == "reverted" and me.get("reverted_to") == "parent", me)

# ── D · a deviation already seen in the window reproduces, and applies ─────
reset_runs()
parent("d1", "done")
parent("d2", "done")
parent("d3", "error", code=1)
current("c-fail2", "error", code=1)
optimizer._call_model = lambda prompt, model=None: json.dumps(fresh_delta("v1348d"))
r = optimizer.run("c-fail2")
ev = r.get("evidence") or {}
check("D1 the deviation is still recorded", ev.get("outcome_change") == "error", ev)
check("D2 a deviation seen in the window reproduces", ev.get("reproduces") is True, ev)
dec = improve.decide(r.get("proposal_id"), "approve")
check("D3 the reproducing change is approved and applied",
      dec.get("ok") is True and (dec.get("applied") or {}).get("ok") is True, dec)

print("---")
passed = sum(RESULTS)
print("61494d8e3858: %d/%d PASS" % (passed, len(RESULTS)))
raise SystemExit(0 if passed == len(RESULTS) else 1)
