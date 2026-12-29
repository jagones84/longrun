#!/usr/bin/env python3
"""974f9b370067 — closure check: the same agent verdicts its own last response.

Premature stops closed turns silently. The fix: an explicit
`{"action":"finish","summary":"..."}` ends the turn cleanly and disarms the
check; a turn that would otherwise end WITH work open gets a bounded
(max 2/turn) fixed harness prompt asking the agent itself to verdict
complete (finish) or keep working. Bounded counter + disarm = no regress.

Deterministic, no model, no network.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.core import server as _srv  # noqa: E402,F401 — first: breaks the agent<->server cycle
from longrun.agent import agent as _ag  # noqa: E402

# ---- F1: explicit finish recognition -------------------------------------------
check("F1a finish with summary is an explicit verdict",
      _ag._is_explicit_finish({"action": "finish", "summary": "did X, found Y"}) is True)
check("F1b bare finish stays a made-up envelope (old swallow)",
      _ag._is_explicit_finish({"action": "finish"}) is False)
check("F1c answer/finish synonyms are not the verdict",
      _ag._is_explicit_finish({"action": "answer", "text": "done"}) is False)
check("F1d non-dict is not a verdict",
      _ag._is_explicit_finish("finish") is False)

# ---- F2: fixed verdict prompt ---------------------------------------------------
p = _ag._closure_check_prompt()
check("F2 prompt asks for finish-or-keep-working",
      "finish" in p and "COMPLETE" in p and "keep working" in p, p[:80])

import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the prose is found wherever the split put it (2026-12-08).
_SRC = _prompt_source.prompt_text()

# ---- F3: finish ends the turn and disarms ----------------------------------------
_seg = _SRC[_SRC.find("if _is_explicit_finish(act):"):]
_seg = _seg[:_seg.find("if _term_action(act):")]
check("F3 finish branch sets the clean flag and breaks",
      "_finished_cleanly = True" in _seg and "break" in _seg)

# ---- F4: bounded self-check at every silent end -----------------------------------
check("F4a check budget is a small constant",
      _ag._SELFCHECK_MAX == 2, _ag._SELFCHECK_MAX)
check("F4b two silent ends consult the raw check",
      _SRC.count("_selfcheck_left > 0 and _turn_unfinished(sess, goal_mode)") == 2,
      _SRC.count("_selfcheck_left > 0 and _turn_unfinished(sess, goal_mode)"))
check("F4b2 the explicit-finish gate consults _finish_gated once",
      _SRC.count("_selfcheck_left > 0 and _finish_gated(sess, goal_mode)") == 1,
      _SRC.count("_selfcheck_left > 0 and _finish_gated(sess, goal_mode)"))
check("F4c every check decrements and re-enters bounded (15e18ffa8fb9 added the 4th; "
      "EV-41 added the failed-call verdict in the finish + prose paths)",
      _SRC.count("_selfcheck_left -= 1") == 8,
      _SRC.count("_selfcheck_left -= 1"))
check("F4d a finish WITH open work faces the check (15e18ffa8fb9 done-gate); a clean "
      "finish still disarms it",
      "_closure_check_prompt" in _seg and "_finish_gated(" in _seg)

# ---- F5: prompt teaches the contract by default -------------------------------------
_AP = _ag.CHAT_PROMPT if hasattr(_ag, "CHAT_PROMPT") else _SRC
check("F5 prompt teaches finish-as-verdict plus the check",
      # 2026-12-29 (operator-ordered prompt halving): "verdict your own last
      # response" was condensed; the finish-as-verdict contract survives.
      '"finish"' in _AP and "close the turn yourself" in _AP)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
