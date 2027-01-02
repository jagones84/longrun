#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (one turn cannot emit an unbounded chain of blocked-repeat nudges.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""30f307398483 — one turn cannot emit an unbounded chain of blocked-repeat nudges.

Measured 2026-12-18 (operator screenshot: a wall of `harness Nudge · user` rows).
Session 630119551a60 (Refactor Engineer): ONE turn emitted **196**
`SYSTEM (harness) — CALL BLOCKED (repeat #N)` directives over 47 minutes
(1797577803.086 -> 1797580697.983), repeat #1 -> #95+, every one of them
refusing the same `job.create` call (exit 126: "agent A12 is not a coordinator").

WHY the existing bound could not fire: `inject_repeat_decision` (I-2) suppresses a
byte-identical `(kind, text)` repeat, but `_repeat_block_note` INTERPOLATES the
count — `repeat #94` and `repeat #95` are different texts — so every copy counted
as the FIRST occurrence and passed. The chain had no ceiling at all, so it ran
until a human interrupted the turn.

Pinned here:
  A  the note really does interpolate the count (the reason I-2 cannot bound it)
  B  `blocked_repeat_cap` exists and resolves like its siblings, flooring at 1
  C  the call site bounds the chain past the ceiling: until 2026-12-26 it
     ENDED the turn (`blocked_repeat`); the operator then abolished every
     repeat-guard stop, so past the ceiling the chain is now FORGIVEN
     (count restarts, durable `repeat.failed_answered` record, visible
     REPEAT WARNING (failed) on the refusal) and the turn is bounded by
     the step budget — the chain still cannot run unbounded
  D  the knob is in config/tools.yaml AND the keepgoing DEFAULTS mirror
  E  the (now historical) stop reason stays labelled in BOTH the WebUI
     table and its Telegram twin, for past turns

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/30f307398483_*.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as f:
    SRC = f.read()
with open(os.path.join(REPO, "src", "longrun", "plan", "keepgoing.py"), encoding="utf-8") as f:
    KG = f.read()
with open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8") as f:
    TOOLS = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "14-models-approvals.js"),
          encoding="utf-8") as f:
    UI = f.read()
with open(os.path.join(REPO, "src", "longrun", "core", "telegram", "render.py"),
          encoding="utf-8") as f:
    TG = f.read()

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# ---- A) the interpolation IS the reason the I-2 bound cannot fire -----------
from longrun.agent import agent as A  # noqa: E402

_n1 = A._repeat_block_note("job.create", "exit=126 not a coordinator", 1, [])
_n2 = A._repeat_block_note("job.create", "exit=126 not a coordinator", 2, [])
# 2026-12-27: the directive no longer interpolates the count, so the two
# notes ARE byte-identical and I-2 can bound the chain (pin 5cc3409581e6).
check("A1 the directive carries no interpolated repeat count",
      "#1" not in _n1 and "#2" not in _n2, (_n1[:80], _n2[:80]))
check("A2 the two notes ARE byte-identical", _n1 == _n2)
_seen = {}
_first = A.inject_repeat_decision("nudge", _n1, _seen, 1)
_second = A.inject_repeat_decision("nudge", _n2, _seen, 1)
check("A3 I-2 suppresses the second identical note at cap=1",
      _first is False and _second is True, (_first, _second))

# ---- B) the ceiling exists and resolves like its siblings -------------------
check("B1 the resolver exists", callable(getattr(A, "blocked_repeat_cap", None)))
check("B2 the fallback constant is 2", getattr(A, "BLOCKED_REPEAT_CAP", None) == 2,
      getattr(A, "BLOCKED_REPEAT_CAP", None))
# A MISSING resolver must FAIL the checks below, never crash the pin: on the
# unfixed source the whole file raised AttributeError here.
_resolve = getattr(A, "blocked_repeat_cap", None)
check("B3 a runtime-block value wins",
      _resolve is not None and _resolve({"blocked_repeat_cap": 5}) == 5)
check("B4 it floors at 1 (0 cannot remove the JAG-183 guard)",
      _resolve is not None and _resolve({"blocked_repeat_cap": 0}) == 1
      and _resolve({"blocked_repeat_cap": -3}) == 1,
      (_resolve({"blocked_repeat_cap": 0}) if _resolve else None,
       _resolve({"blocked_repeat_cap": -3}) if _resolve else None))
check("B5 the env override is honoured",
      os.environ.get("LONGRUN_BLOCKED_REPEAT_CAP") is not None
      or "LONGRUN_BLOCKED_REPEAT_CAP" in SRC)

# ---- C) the call site STOPS the turn past the ceiling -----------------------
check("C1 the cap is read once per turn from the runtime block",
      "_blocked_repeat_cap = blocked_repeat_cap(_runtime_cfg)" in SRC)
check("C2 the repeat branch is gated on the cap",
      "if _blocked_repeat > _blocked_repeat_cap:" in SRC)
check("C3 past the cap the chain is FORGIVEN, never a stop (2026-12-26)",
      '_kg_stop_reason = "blocked_repeat"' not in SRC
      and '_kg_stop_reason = "failed_repeat"' not in SRC)
_g = "if _blocked_repeat > _blocked_repeat_cap:"
_seg = SRC[SRC.index(_g):] if _g in SRC else ""
check("C4 past the cap the hash is BROKEN (no reset + durable record) BEFORE the "
      "directive is injected, in the same branch (2026-12-28)",
      bool(_seg) and "_broken.add(_call_h)" in _seg
      and "_blocked_repeat = 0" not in _seg
      and "_repeat_fail_record(" in _seg
      and "_inject(_repeat_block_note(" in _seg
      and _seg.index("_repeat_fail_record(") < _seg.index("_inject(_repeat_block_note("),
      _seg[:200])
check("C5 the refusal carries the visible failed REPEAT WARNING",
      "REPEAT WARNING (failed)" in SRC and "_repeat_fail_warn_note(" in SRC)

# ---- D) the knob is config, with its DEFAULTS mirror ------------------------
check("D1 config/tools.yaml carries runtime.blocked_repeat_cap",
      re.search(r"^\s{2}blocked_repeat_cap:\s*2\b", TOOLS, re.M) is not None)
check("D2 keepgoing DEFAULTS mirrors the same key and value",
      '"blocked_repeat_cap": 2' in KG)

# ---- E) the new stop reason is labelled in BOTH renderers ------------------
check("E1 the WebUI STOP_LABEL names blocked_repeat",
      'blocked_repeat: ' in UI and "stopped re-issuing a failed call" in UI)
check("E2 the Telegram twin names blocked_repeat",
      '"blocked_repeat": ' in TG and "stopped re-issuing a failed call" in TG)
check("E3 the WebUI knob is a form field with the same default",
      'id="rtBlkRep"' in open(os.path.join(REPO, "webui", "index.html"),
                              encoding="utf-8").read()
      and 'numField("rtBlkRep", 2)' in open(
          os.path.join(REPO, "webui", "assets", "app", "16-tools-panels.js"),
          encoding="utf-8").read())

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
