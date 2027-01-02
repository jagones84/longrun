#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (sessions.peek/lifecycle ride natively (the peek surface is REACHABLE).) — pins wording/structure/call-shape in src/longrun/tools, tools; drift reddens it with the behaviour intact
"""ba49904b6d64 — sessions.peek/lifecycle ride natively (the peek surface is REACHABLE).

WHY (measured 2026-12-23, session `architect`, "the A10 peek loop"): the operator
asked for session A10's night-round TODOs. The model's prose said "Leggo la
sessione A10 con peek …" but it emitted `sessions.list` every time — because the
model calls tools NATIVELY (`"_native": true`) and `llm.native_tools_max: 23`
sent only `_NATIVE_PRIORITY`, which carried `sessions.list`/`sessions.read`/
`sessions.send` but NOT `sessions.peek` or `sessions.lifecycle`. The surface its
own prose named had no schema in the request, so it could not be called natively
and the model fell back to the one session verb it had — a list with no todos.

Live proof at write time: `openai_tools(limit=23)` returned `sessions.peek` NOT
in the sent names. This pin locks the fix: the peek surface is documented AND
reachable on the native lane, and the cap never drops a priority tool.

Contract:
  A  `sessions.peek` and `sessions.lifecycle` are in `_NATIVE_PRIORITY`
  B  the LIVE native request (cap from config) actually carries them
  C  the cap >= the priority list length, so no core tool is silently dropped
  D  the surface stays advertised in `_SUBTOOL_GUIDANCE` (docs and reach agree)
  E  the two knobs/steps move together: raising `_NATIVE_PRIORITY` needs the cap

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/ba49904b6d64_sessions_peek_and_lifecycle_ride_natively_so_the_peek_surface_is_reachable_on_the_native_lane.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.tools import registry as R  # noqa: E402

TOOLS = _read("config", "tools.yaml")
REG = _read("src", "longrun", "tools", "registry.py")

# ---- A) both surfaces are in the native priority list -----------------------
_prio = list(R._NATIVE_PRIORITY)
check("A1 `sessions.peek` is in `_NATIVE_PRIORITY`", "sessions.peek" in _prio)
check("A2 `sessions.lifecycle` is in `_NATIVE_PRIORITY`", "sessions.lifecycle" in _prio)

# ---- B) the LIVE native request actually carries them -----------------------
cfg = R.section_config("llm", {}) or {}
cap = int(cfg.get("native_tools_max") or 0)
sent = [t["function"]["name"] for t in R.openai_tools(limit=(cap or None))]
check("B1 the native `tools=` list carries `sessions__peek`",
      "sessions__peek" in sent, sent[:30])
check("B2 the native `tools=` list carries `sessions__lifecycle`",
      "sessions__lifecycle" in sent)
check("B3 the sibling session verbs are still native (no regression)",
      "sessions__list" in sent and "sessions__read" in sent and "sessions__send" in sent)

# ---- C) the cap never drops a priority tool ---------------------------------
check("C1 `native_tools_max` (config) >= len(_NATIVE_PRIORITY)",
      (cap or len(_prio)) >= len(_prio),
      "cap=%s priority=%d" % (cap, len(_prio)))
check("C2 every priority tool survives the live cap",
      all(n.replace(".", "__") in sent for n in _prio),
      [n for n in _prio if n.replace(".", "__") not in sent])

# ---- D) docs and reach agree ------------------------------------------------
check("D1 `sessions.peek` stays advertised in the guidance table",
      '"sessions.peek":' in REG)
_cfgcap = re.search(r"native_tools_max:\s*(\d+)", TOOLS)
check("D2 the config names an explicit cap, matching the live cap and >= the priority list",
      _cfgcap is not None and int(_cfgcap.group(1)) == (cap or 0)
      and int(_cfgcap.group(1)) >= len(_prio))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
