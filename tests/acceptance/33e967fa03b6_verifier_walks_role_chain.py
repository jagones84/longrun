#!/usr/bin/env python3
"""33e967fa03b6 — `turn_verify.model: ""` must WALK the chain, not bet on one model.

Measured 2026-12-07: the config comment said `"" = the subagent role chain`, but
the call reached `providers.resolve(None)` -> `default_ref()` — ONE model. When a
verifier was pinned to a dead credential (403 "Key limit exceeded", 15 rows in
data/events.db on 2026-12-06) or the model answered empty, `ask_json` returned
None and `verify_turn` answered "no verdict" for EVERY turn, silently — the
operator saw no verification at all and could not tell why.

Contract:
  A an explicit `turn_verify.model` is tried ALONE (the operator named it)
  B an empty `format` walks `routing.model_chain("subagent")` in order
  C a DEAD head is skipped: the verdict comes from the next candidate
  D an unparseable reply (`{"_raw": ...}`) is not a verdict either
  E no candidate answers -> None ("no verdict"), never a crash
  F an empty chain falls back to ONE call on the default model
  G the configured default is appended when the chain omits it

Deterministic and offline: `judge.ask_json` is mocked; no network, no model.
Run: python3 tests/acceptance/33e967fa03b6_verifier_walks_role_chain.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import providers, routing  # noqa: E402
from longrun.plan import judge, turn_verify  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


REQ = "Add the 402 branch and show the passing test."
ANS = "Ora aggiungo il ramo e poi ti faccio sapere."


class Fake:
    """Records every ask_json call and replays a scripted answer per model."""

    def __init__(self, answers):
        self.answers = answers      # model -> reply (or an Exception instance)
        self.calls = []

    def __call__(self, prompt, model=None, timeout=None):
        self.calls.append(model)
        got = self.answers.get(model, None)
        if isinstance(got, Exception):
            return None             # a transport failure is a None verdict
        return got


real_ask = judge.ask_json
real_chain = routing.model_chain
real_default = providers.default_ref


def run(cfg, answers, chain=None, default="deepseek:deepseek-flash"):
    fake = Fake(answers)
    judge.ask_json = fake
    routing.model_chain = lambda role: list(chain or [])
    providers.default_ref = lambda: default
    try:
        got = turn_verify.verify_turn(REQ, ANS, ["run the tests"], [], cfg)
    finally:
        judge.ask_json = real_ask
        routing.model_chain = real_chain
        providers.default_ref = real_default
    return got, fake.calls


# ---- A: an explicit model is the whole contract --------------------------
got, calls = run({"enabled": True, "model": "openrouter:x/y"},
                 {"openrouter:x/y": {"complete": True, "missing": []}})
check("A1 an explicit model is tried alone", calls == ["openrouter:x/y"], calls)
check("A2 its verdict is returned", got == {"ok": True, "missing": []}, got)

# ---- B/C: the empty value walks the chain, a dead head is skipped --------
got, calls = run({"enabled": True, "model": ""},
                 {"dead:model": None,
                  "live:model": {"complete": False, "missing": ["the test output"]}},
                 chain=["dead:model", "live:model"])
check("B1 every candidate is tried in ORDER", calls[:2] == ["dead:model", "live:model"], calls)
check("B2 it STOPS at the first verdict", len(calls) == 2, calls)
check("C1 the verdict comes from the live candidate",
      got == {"ok": False, "missing": ["the test output"]}, got)

# ---- D: a malformed reply is not a verdict -------------------------------
got, calls = run({"enabled": True, "model": ""},
                 {"a:one": {"_raw": "I think it is fine"},
                  "b:two": {"complete": True, "missing": []}},
                 chain=["a:one", "b:two"])
check("D1 `_raw` is skipped, the next candidate answers",
      got == {"ok": True, "missing": []}, got)
check("D2 it kept walking", calls == ["a:one", "b:two"], calls)

# ---- E: nobody answers -> None, never a crash ----------------------------
got, _calls = run({"enabled": True, "model": ""},
                  {"a:one": None, "b:two": {"_raw": "no json"}},
                  chain=["a:one", "b:two"])
check("E1 no candidate answers -> None", got is None, got)

# ---- F: an empty chain is ONE call on the default ------------------------
got, calls = run({"enabled": True, "model": ""},
                 {"deepseek:deepseek-flash": {"complete": True, "missing": []}},
                 chain=[], default="deepseek:deepseek-flash")
check("F1 an empty chain falls back to the default", calls == ["deepseek:deepseek-flash"], calls)
check("F2 and still returns its verdict", got == {"ok": True, "missing": []}, got)

# ---- G: the default is appended when the chain omits it ------------------
got, calls = run({"enabled": True, "model": ""},
                 {"a:one": None, "deepseek:deepseek-flash": {"complete": True, "missing": []}},
                 chain=["a:one"], default="deepseek:deepseek-flash")
check("G1 the default is appended as last resort",
      calls == ["a:one", "deepseek:deepseek-flash"], calls)

# ---- H: disabled stays disabled ------------------------------------------
got, calls = run({"enabled": False, "model": ""}, {}, chain=["a:one"])
check("H1 disabled makes no call at all", got is None and calls == [], (got, calls))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
