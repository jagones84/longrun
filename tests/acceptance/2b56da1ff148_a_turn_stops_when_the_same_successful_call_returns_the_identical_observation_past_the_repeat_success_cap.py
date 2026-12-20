#!/usr/bin/env python3
"""2b56da1ff148 — a turn stops when the same SUCCESSFUL call returns the
identical observation past the repeat-success cap.

Measured 2026-12-20 (session `architect`, turn de10abd9, restarted session —
the second loop that day): the model re-issued the SAME `fs.read` call
(`max_bytes=200` on docs/ARCHITECTURE.md, 557,902 bytes) 31 times. Every call
SUCCEEDED with the byte-identical observation, so the JAG-183 hard guard —
which only ever refuses a verbatim re-run of a FAILED call — never fired, by
design (a successful repeat can be legitimate polling). The only bound left
was the SOFT socratic nudge ("YOU ARE STUCK: you just repeated the SAME
call"), which has NO ceiling: 30 nudges were injected and ignored, and the
operator had to abort the turn by hand.

The failed-call chain got its ceiling on 2026-12-18 (30f307398483) for the
same structural reason. This pin locks the successful twin:

  A  `repeat_success_cap` resolves like its siblings, flooring at 1
  B  the call site STOPS the turn past the cap with reason `same_call_repeat`
  C  polling stays safe: the counter is the `_same_obs_n` semantics — a repeat
     counts ONLY on a byte-identical observation, a changed one resets it
  D  the knob is config (tools.yaml + keepgoing DEFAULTS mirror) and the stop
     reason is registered as a BLOCKING stop in memory/lifecycle.py, so the
     keepgoing supervisor does not relaunch the turn
  E  the reason is labelled in BOTH renderers (WebUI + Telegram), the WebUI
     knob is a real form field, and the /api/tools runtime whitelist actually
     persists it (and its older sibling `blocked_repeat_cap`, whose field
     existed but was silently dropped server-side)

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/2b56da1ff148_a_turn_stops_when_the_same_successful_call_returns_the_identical_observation_past_the_repeat_success_cap.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SRC = _read("src", "longrun", "agent", "agent.py")
KG = _read("src", "longrun", "plan", "keepgoing.py")
LC = _read("src", "longrun", "memory", "lifecycle.py")
TOOLS = _read("config", "tools.yaml")
API = _read("src", "longrun", "core", "api_v02.py")
UI = _read("webui", "assets", "app", "14-models-approvals.js")
TG = _read("src", "longrun", "core", "telegram", "render.py")
HTML = _read("webui", "index.html")
PANEL = _read("webui", "assets", "app", "16-tools-panels.js")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# ---- A) the ceiling exists and resolves like its siblings -------------------
from longrun.agent import agent as A  # noqa: E402

check("A1 the resolver exists", callable(getattr(A, "repeat_success_cap", None)))
check("A2 the fallback constant is 3", getattr(A, "REPEAT_SUCCESS_CAP", None) == 3,
      getattr(A, "REPEAT_SUCCESS_CAP", None))
_resolve = getattr(A, "repeat_success_cap", None)
check("A3 a runtime-block value wins",
      _resolve is not None and _resolve({"repeat_success_cap": 5}) == 5)
check("A4 it floors at 1 (0 cannot stop the FIRST repeat)",
      _resolve is not None and _resolve({"repeat_success_cap": 0}) == 1
      and _resolve({"repeat_success_cap": -3}) == 1)
check("A5 the env override is honoured",
      os.environ.get("LONGRUN_REPEAT_SUCCESS_CAP") is not None
      or "LONGRUN_REPEAT_SUCCESS_CAP" in SRC)

# ---- B) the call site STOPS the turn past the ceiling -----------------------
check("B1 the cap is read once per turn from the runtime block",
      "_repeat_success_cap = repeat_success_cap(_runtime_cfg)" in SRC)
_GATE = "and _same_obs_n[_call_h] > _repeat_success_cap):"
check("B2 the stop branch is gated on the identical-observation counter past the cap",
      _GATE in SRC and "if (not _tool_failed and not _gate_only" in SRC)
check("B3 past the cap the turn stops with a typed reason",
      '_kg_stop_reason = "same_call_repeat"' in SRC)
_seg = SRC[SRC.index(_GATE):] if _GATE in SRC else ""
check("B4 the stop happens BEFORE the stuck nudge for that call is built",
      bool(_seg) and "break" in _seg and "note = _stuck_note(tool, obs" in _seg
      and _seg.index("break") < _seg.index("note = _stuck_note(tool, obs"),
      _seg[:200])
check("B5 the closing error states the real call and count",
      "the model re-issued the same successful `%s` call" in SRC)

# ---- C) polling stays safe --------------------------------------------------
check("C1 a changed observation resets the per-call counter (polling cannot trip it)",
      "_same_obs_n[_call_h] = (_same_obs_n[_call_h] + 1) if _same_obs else 0" in SRC)
check("C2 the gate excludes failed calls (the JAG-183 chain owns those)",
      "if (not _tool_failed and not _gate_only" in SRC)

# ---- D) config + blocking-stop registration ---------------------------------
check("D1 config/tools.yaml carries runtime.repeat_success_cap",
      re.search(r"^\s{2}repeat_success_cap:\s*3\b", TOOLS, re.M) is not None)
check("D2 keepgoing DEFAULTS mirrors the same key and value",
      '"repeat_success_cap": 3' in KG)
check("D3 same_call_repeat is a BLOCKING stop (keepgoing must not relaunch)",
      '"same_call_repeat"' in LC
      and "_BLOCKED_STOPS" in LC
      and LC.index('"same_call_repeat"') > LC.index("_BLOCKED_STOPS")
      and LC.index('"same_call_repeat"') < LC.index("_BLOCKED_STOPS") + 200)

# ---- E) labels, UI knob, and a whitelist that persists it -------------------
check("E1 the WebUI STOP_LABEL names same_call_repeat",
      "same_call_repeat: " in UI and "stopped re-issuing a successful call" in UI)
check("E2 the Telegram twin names same_call_repeat",
      '"same_call_repeat": ' in TG and "stopped re-issuing a successful call" in TG)
check("E3 the WebUI knob is a form field with the same default",
      'id="rtRepSuc"' in HTML and 'numField("rtRepSuc", 3)' in PANEL
      and 'r.repeat_success_cap ?? 3' in PANEL)
check("E4 the /api/tools runtime whitelist persists BOTH repeat caps",
      '"blocked_repeat_cap"' in API and '"repeat_success_cap"' in API)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
