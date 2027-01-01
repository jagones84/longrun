#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=0354f9c0696d642dbec93297c84e9cd61ee73b6eb7bef6d363c27ffa27793c5f checks=9 justification: prompts.py doctrine (pin-design mandate): tool trust now requires a BEHAVIOURAL pin; the frozen phrase follows the deliberate prompt change
"""9ed81e7c03e3 — the prompt hardcodes the autogoal sweep + the tool-trust rule

WHY: operator spec Prompt-AI §4 (autogoal sweep: fix clarity/hygiene/
self-coherence, keep every entry point runnable by agents, without touching
user-visible behaviour) and Spec-1 §10 (context saving: a tool must be
exercised by a SESSION and pinned, not trusted by schema) were only in the
operator's global rules, not the harness prompt. This pin locks both homes in
the pure `prompts` module AND proves they reach the assembled prompt.

Deterministic: the pure `prompts` module + an ISOLATED prompt assembly, no
model, no server.
Run: python3 tests/acceptance/9ed81e7c03e3_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-9ed81e7c-")
atexit.register(lambda: shutil.rmtree(_tmp, ignore_errors=True))
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")
for _d in ("cfg", "sessions"):
    os.makedirs(os.path.join(_tmp, _d), exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import prompts as P  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


RULES = P.RULES_POLICY
ENG = P.ENGINEERING_POLICY

check("A1 RULES_POLICY hardcodes the autogoal hygiene sweep",
      "Autogoal sweep" in RULES)
check("A2 the sweep says fix, not file-and-wait",
      "never file it and wait" in RULES)
check("A3 the sweep keeps every entry point runnable by an agent",
      "runnable by an agent" in RULES)
check("A4 the sweep is scoped OFF user-visible behaviour changes",
      "USER-VISIBLE behaviour change still needs an explicit order" in RULES)
check("B1 ENGINEERING_POLICY says a tool is trusted only after a session exercises it",
      "SESSION exercises it" in ENG)
check("B2 it also requires a deterministic pin",
      "AND a deterministic BEHAVIOURAL pin covers it" in ENG)

# the two rules REACH the assembled prompt (not only the constant)
try:
    from longrun.core import httpapi  # noqa: E402
    plain = {"id": "sess-9ed81e7c", "workspace": _tmp, "messages": [],
             "tool_cards": [], "injects": []}
    sp = httpapi.chat_system_prompt(plain)
except Exception as e:  # noqa: BLE001
    sp = "ERR:" + str(e)
check("C1 the assembled prompt carries the autogoal sweep",
      "Autogoal sweep" in sp, sp[:80])
check("C2 the assembled prompt carries the tool-trust rule",
      "SESSION exercises it" in sp, sp[:80])

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
