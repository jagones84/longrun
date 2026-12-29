#!/usr/bin/env python3
"""f35c3180dcb9 — the speculation group predicts the next tool from history and gates a draft behind a fail-closed side effect allowlist

Source: PASTE / ToolVisor speculative tool calling (predict the next calls, run
them ahead in an isolated sandbox, commit only the read-only ones) plus the
TomasuLLM observation-stall stub (`model/decision.py:249`, `{"enabled": False,
"k": 2, "readonly_only": True}`) that names a window `k` but predicts nothing and
gates nothing. Searched for the 2026-12-29 auto-scheduled harness update. The
extended `harness/checks/speculation.py` adds the missing half — a predictor and
a side-effect allowlist — reached through
`python3 forge.py speculation effects|predict FILE.json`.

This pin fixes the contract:

  1. `side_effect` classifies a call read-only / idempotent-write / mutating /
     irreversible, and an UNDECLARED effect fails closed to `unknown`;
  2. `may_speculate` allows a read-only call by default and refuses everything
     else — including an unknown effect — unless the caller passes an allowlist;
  3. `predict` ranks the first-order successors of the last observed tool by
     frequency, tie-broken by first occurrence, and caps the list at `k`;
  4. fewer than two observations is `insufficient-history`, never a silent guess;
  5. the existing slack/window/validate/advise contract is untouched;
  6. the CLI group reaches the new effects/predict actions.

Anti-vacuity: an undeclared effect and a one-tool history are both exercised.

Deterministic: no server, no model, no sandbox.
Run: python3 tests/acceptance/f35c3180dcb9_the_speculation_group_predicts_the_next_tool_from_history_and_gates_a_draft_behind_a_fail_closed_side_effect_allowlist.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-187b-")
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


# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: an undeclared effect is unknown, never assumed read-only",
      SP.side_effect({}) == "unknown")
check("self-test: a one-tool history is insufficient-history",
      SP.predict(["only"], k=2)["verdict"] == "insufficient-history")

# ---- 1. side_effect (fail-closed) -------------------------------------------
check("an explicit read_only flag is read-only",
      SP.side_effect({"read_only": True}) == SP.READONLY_CLASS)
check("a declared read effect is read-only",
      SP.side_effect({"effect": "read"}) == SP.READONLY_CLASS)
check("an idempotent write is classified as such",
      SP.side_effect({"effect": "idempotent"}) == "idempotent-write")
check("a delete effect is irreversible",
      SP.side_effect({"effect": "delete"}) == "irreversible")
check("a bare write is mutating",
      SP.side_effect({"effect": "write"}) == "mutating")
check("an unknown effect is unknown",
      SP.side_effect({"tool": "mystery"}) == "unknown")

# ---- 2. may_speculate -------------------------------------------------------
allow = SP.may_speculate({"read_only": True})
check("a read-only call is draftable by default",
      allow["allowed"] is True and allow["format"] == SP.FORMAT, allow)
check("a mutating call is refused by default",
      SP.may_speculate({"effect": "delete"})["allowed"] is False)
check("an unknown effect fails closed (not allowed)",
      SP.may_speculate({})["allowed"] is False
      and SP.may_speculate({})["class"] == "unknown")
check("an explicit allowlist can admit a mutating class",
      SP.may_speculate({"effect": "delete"}, allow=["irreversible"])["allowed"] is True)

# ---- 3. predict -------------------------------------------------------------
p = SP.predict(["t", "a", "t", "b", "t"], k=2)
check("predict ranks the successors of the last tool by frequency",
      [x["tool"] for x in p["predictions"]] == ["a", "b"]
      and all(abs(x["confidence"] - 0.5) < 1e-9 for x in p["predictions"]), p)
check("predict caps the list at k",
      SP.predict(["t", "a", "t", "b", "t"], k=1)["k"] == 1)
check("predict carries the module FORMAT and names the last tool",
      p["format"] == SP.FORMAT and p["last"] == "t")
freq = SP.predict(["t", "a", "t", "b", "t", "a", "t"], k=2)
check("a more frequent successor ranks first",
      freq["predictions"][0]["tool"] == "a"
      and freq["predictions"][0]["count"] == 2, freq)
check("predict on no history is insufficient-history, never a guess",
      SP.predict([], k=2)["verdict"] == "insufficient-history")

# ---- 4. the existing contract is untouched ----------------------------------
check("slack still measures the observation-stall slack",
      SP.slack({"calls": [{"latency_ms": 500, "draftable": True}]})["stall_ms"] == 500.0)
check("validate still flags a published mismatch as a false accept",
      SP.validate({"speculative": [{"matched": False, "published": True}]})["verdict"] == "unsafe")

# ---- 5. the CLI group reaches the new actions -------------------------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py still exposes a speculation group", "speculation" in sub.choices)
acts = ([a.choices for a in sub.choices["speculation"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches effects and predict",
      {"effects", "predict", "slack", "window", "validate", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
