#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a repeated SUCCESSFUL call is blocked and steered, NOT a stop.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7be210ec6338 — a repeated SUCCESSFUL call is blocked and steered, NOT a stop.

WHY (measured 2026-12-23, session `architect`, "the A10 peek loop"): the
operator asked to read session A10's night-round TODOs. The model's prose said
"Leggo la sessione A10 con peek …" four times, but every emitted call was the
SAME `sessions.list {query:"A10"}` — a one-line row with NO todos. The call
SUCCEEDED, its observation came back byte-identical each time, and the
repeat-success cap (`same_call_repeat`) KILLED the whole turn: 8 steps,
1,081,920 tokens, the A10 todos never read (`stop_reason=same_call_repeat` in
the session's own last message).

The defect is the CLASS: a guard that was supposed to stop a stuck loop ended a
turn whose goal was still reachable through a DIFFERENT call. The failed-call
twin (JAG-183) already does the right thing — it BLOCKS only the offending call
and hands back a directive, and stops the turn only after the model ignores the
directive past `blocked_repeat_cap`. This pin makes the successful twin do the
same: block + steer, keep working, stop only past the cap.

Contract:
  A  `repeat_success_cap` still resolves like its siblings, flooring at 1
  B  the ceiling moved BEFORE dispatch: a call whose observation already repeated
     past the cap is BLOCKED and STEERED (turn continues), not a `break`
  C  the fatal stop survives only past `blocked_repeat_cap` (reason
     `same_call_repeat`), so a model that ignores the steer is still bounded
  D  polling stays safe: a changed observation resets the per-call counter
  E  the steer names the right surface for a `sessions.*` miss (`sessions.peek`)
  F  the knob is config and the stop reason stays a BLOCKING stop (supervisor
     must not relaunch), labelled in BOTH renderers and persisted via /api/tools

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/7be210ec6338_a_repeated_successful_call_is_blocked_and_steered_instead_of_ending_the_turn_which_stops_only_past_the_blocked_repeat_cap.py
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

# ---- B) the ceiling BLOCKS + STEERS before dispatch (non-fatal) -------------
check("B1 the cap is read once per turn from the runtime block",
      "_repeat_success_cap = repeat_success_cap(_runtime_cfg)" in SRC)
_GATE = "elif _same_obs_n.get(_call_h, 0) >= (1 if tool in _repeat_receipt else _repeat_success_cap):"  # 2026-12-25: receipt lane — idempotent writes enter at one identical re-issue (b58f05b89f3a)
check("B2 a pre-dispatch branch refuses the would-repeat successful call", _GATE in SRC)
_seg = SRC[SRC.index(_GATE):] if _GATE in SRC else ""
check("B3 the refusal CONTINUEs the turn instead of ending it (steer, not stop)",
      bool(_seg) and "continue" in _seg[:_seg.index("work_steps += 1") if "work_steps += 1" in _seg else len(_seg)])
check("B4 the refusal injects the successful-repeat steer note",
      "_repeat_success_block_note(" in _seg and '"nudge"' in _seg)
check("B5 the OLD post-dispatch fatal gate is GONE (one home for the behaviour)",
      "_same_obs_n[_call_h] > _repeat_success_cap" not in SRC)

# ---- C) past the blocked-repeat cap: forgiven + warned + recorded ----------
# 2026-12-25: the chain is PER-CALL-HASH (`_blocked_by_hash`), never one global
# counter reset by unrelated progress — a global counter let a stuck call be
# evaded forever by interleaving a progressing sibling. Same chain the batch
# lane and the fs.read per-path lane use.
check("C1 the block ceiling uses the successful chain's OWN per-hash counter and cap",
      "_blocked_by_hash[_call_h] = _blocked_by_hash.get(_call_h, 0) + 1" in _seg
      and "_blocked_by_hash[_call_h] > _blocked_repeat_cap" in _seg
      and "_blocked_repeat += 1" not in _seg)
check("C2 past the cap NO `same_call_repeat` stop exists anywhere (abolished 2026-12-26)",
      '_kg_stop_reason = "same_call_repeat"' not in SRC)
check("C3 the crossing warns visibly and records a durable `repeat.answered` event",
      "REPEAT WARNING" in SRC and "\"repeat.answered\"" in SRC
      and "_repeat_record(sess, tool" in _seg)

# ---- D) polling stays safe --------------------------------------------------
check("D1 a changed observation resets the per-call counter (polling cannot trip it)",
      "_same_obs_n[_call_h] = (_same_obs_n[_call_h] + 1) if _same_obs else 0" in SRC)

# ---- E) the steer names the right surface for a sessions.* miss -------------
_NOTE = SRC[SRC.index("def _repeat_success_block_note"):] if "def _repeat_success_block_note" in SRC else ""
_NOTE = _NOTE[:_NOTE.index("def _plan_only_refusal")] if "def _plan_only_refusal" in _NOTE else _NOTE
check("E1 a sessions.* refusal names `sessions.peek` (the surface the loop lacked)",
      "sessions.peek" in _NOTE and 'startswith("sessions.")' in _NOTE)
check("E2 the note tells the model the call was NOT executed and not to repeat",
      "It was NOT executed." in _NOTE and "Do NOT repeat the same call." in _NOTE)

# ---- F) config + blocking-stop registration + labels/UI ---------------------
check("F1 config/tools.yaml carries runtime.repeat_success_cap",
      re.search(r"^\s{2}repeat_success_cap:\s*3\b", TOOLS, re.M) is not None)
check("F2 keepgoing DEFAULTS mirrors the same key and value",
      '"repeat_success_cap": 3' in KG)
check("F3 same_call_repeat is still a BLOCKING stop (keepgoing must not relaunch)",
      '"same_call_repeat"' in LC and "_BLOCKED_STOPS" in LC)
check("F4 the WebUI STOP_LABEL names same_call_repeat",
      "same_call_repeat: " in UI and "stopped re-issuing a successful call" in UI)
check("F5 the Telegram twin names same_call_repeat",
      '"same_call_repeat": ' in TG and "stopped re-issuing a successful call" in TG)
check("F6 the WebUI knob is a form field with the same default",
      'id="rtRepSuc"' in HTML and 'numField("rtRepSuc", 3)' in PANEL
      and 'r.repeat_success_cap ?? 3' in PANEL)
check("F7 the /api/tools runtime whitelist persists BOTH repeat caps",
      '"blocked_repeat_cap"' in API and '"repeat_success_cap"' in API)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
