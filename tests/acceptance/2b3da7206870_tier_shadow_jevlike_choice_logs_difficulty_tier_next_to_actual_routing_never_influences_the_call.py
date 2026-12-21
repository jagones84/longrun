#!/usr/bin/env python3
"""2b3da7206870 — tier shadow jevlike choice logs difficulty tier next to actual routing, never influences the call

WHY: the Jev pilot's decision point changed (operator, 2026-12-21): not
answer grounding but the CHOICE of difficulty tier (cheap/standard/strong)
for a task — the choice `routing.difficulty_routing` would make if it were
enabled (it ships OFF with no live caller). The scorer is the operator's
LOCAL jevlike clone (option-attention: context + N options -> one
probability per option, one pass), trained on longrun's own recorded run
history. SHADOW ONLY: at run start (util/tracing.RunTrace, the one place
that knows goal + model before the first call) the shadow choice is
logged as a `routing.tier_shadow` event NEXT TO the tier routing actually
used; it never influences the call, the model, or the run. Fail-open: any
shadow failure (no checkpoint, jevlike unavailable, exception) means the
shadow is simply absent. Zero paid APIs: jevlike runs locally on CPU.

Contract:
  T) module + tier map: the recorded-history tier derivation is ONE
     function (tier_of_model), tiers ordered cheap < standard < strong;
  O) observe() with an injected predictor returns the record: argmax
     tier, probabilities, actual tier, agreement, latency — and emits it
     through the injected emitter;
  N) observe() never raises and never returns anything a caller could
     act on differently: predictor explosion -> None; disabled -> None;
     missing checkpoint -> None;
  C) config: routing DEFAULT_CONFIG carries tier_shadow (enabled,
     checkpoint, jevlike_path); env LONGRUN_TIER_SHADOW=off disables;
  H) the hook exists in util/tracing.py RunTrace (goal + model known).

Run: python3 tests/acceptance/2b3da7206870_tier_shadow_jevlike_choice_logs_difficulty_tier_next_to_actual_routing_never_influences_the_call.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


try:
    from longrun.model import tier_shadow as TS
    check("T0 tier_shadow importable without jevlike/torch loaded",
          "jevlike" not in sys.modules and "torch" not in sys.modules)
except Exception as exc:
    check("T0 tier_shadow importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

check("T1 format declared", getattr(TS, "FORMAT", None) == "longrun-tier-shadow/1",
      getattr(TS, "FORMAT", None))
check("T2 tiers ordered cheap/standard/strong",
      tuple(getattr(TS, "TIERS", ())) == ("cheap", "standard", "strong"), getattr(TS, "TIERS", None))
check("T3 cheap tier: deepseek flash + free refs",
      TS.tier_of_model("deepseek:deepseek-flash") == "cheap"
      and TS.tier_of_model("openrouter:meta/muse-ember-1.1:free") == "cheap")
check("T4 standard tier: glm flash",
      TS.tier_of_model("openrouter:z-ai/glm-5.3-flash") == "standard")
check("T5 strong tier: ember family",
      TS.tier_of_model("openrouter:meta/muse-ember-1.1") == "strong"
      and TS.tier_of_model("openrouter:meta/muse-ember") == "strong")
from longrun.util.paths import DATA_DIR as _DD
check("T7 default checkpoint is DATA_DIR/tier_shadow/model.pt (no double data/)",
      TS._checkpoint_path({}) == os.path.join(_DD, "tier_shadow", "model.pt"),
      TS._checkpoint_path({}))
check("T6 unknown model has no tier (never guessed)",
      TS.tier_of_model("acme:whatever-9") is None and TS.tier_of_model("") is None
      and TS.tier_of_model(None) is None)

emitted = []
CFG = {"enabled": True, "checkpoint": "/nonexistent/model.pt", "jevlike_path": "/nonexistent"}


def _pred_cheap(text):
    return [0.7, 0.2, 0.1]


def _pred_strong(text):
    return [0.1, 0.2, 0.7]


rec = TS.observe("reload the current window please", "deepseek:deepseek-flash",
                 run_id="r1", session="s1", cfg=CFG, predict_fn=_pred_cheap,
                 emit_fn=lambda kind, data: emitted.append((kind, data)))
check("O1 record returned with shadow + actual tier",
      rec is not None and rec.get("shadow_tier") == "cheap"
      and rec.get("actual_tier") == "cheap", rec)
check("O2 agreement computed", rec is not None and rec.get("agree") is True, rec)
check("O3 probabilities carried, latency recorded",
      rec is not None and abs(sum(rec.get("probabilities") or []) - 1.0) < 1e-6
      and isinstance(rec.get("latency_ms"), (int, float)), rec)
check("O4 emitted as routing.tier_shadow event",
      len(emitted) == 1 and emitted[0][0] == "routing.tier_shadow"
      and emitted[0][1].get("shadow_tier") == "cheap", emitted)
rec = TS.observe("build a complex multi agent plan", "deepseek:deepseek-flash",
                 cfg=CFG, predict_fn=_pred_strong, emit_fn=lambda k, d: None)
check("O5 disagreement recorded as agree=False",
      rec is not None and rec.get("shadow_tier") == "strong" and rec.get("agree") is False, rec)


def _boom(text):
    raise RuntimeError("jevlike exploded")


check("N1 predictor exception -> None, no raise",
      TS.observe("x task", "deepseek:deepseek-flash", cfg=CFG, predict_fn=_boom,
                 emit_fn=lambda k, d: None) is None)
check("N2 disabled in cfg -> None",
      TS.observe("x task", "deepseek:deepseek-flash",
                 cfg={"enabled": False}, predict_fn=_pred_cheap,
                 emit_fn=lambda k, d: None) is None)
check("N3 missing checkpoint and no injected predictor -> None",
      TS.observe("x task", "deepseek:deepseek-flash", cfg=CFG,
                 emit_fn=lambda k, d: None) is None)
check("N4 empty goal -> None",
      TS.observe("", "deepseek:deepseek-flash", cfg=CFG, predict_fn=_pred_cheap,
                 emit_fn=lambda k, d: None) is None)
_old = os.environ.get("LONGRUN_TIER_SHADOW")
os.environ["LONGRUN_TIER_SHADOW"] = "off"
try:
    check("N5 env LONGRUN_TIER_SHADOW=off disables",
          TS.observe("x task", "deepseek:deepseek-flash", cfg=CFG,
                     predict_fn=_pred_cheap, emit_fn=lambda k, d: None) is None)
finally:
    if _old is None:
        os.environ.pop("LONGRUN_TIER_SHADOW", None)
    else:
        os.environ["LONGRUN_TIER_SHADOW"] = _old

try:
    from longrun.model import routing as _routing
    _ts = (_routing.DEFAULT_CONFIG or {}).get("tier_shadow") or {}
    check("C1 routing DEFAULT_CONFIG carries tier_shadow enabled",
          _ts.get("enabled") is True and "checkpoint" in _ts and "jevlike_path" in _ts, _ts)
except Exception as exc:
    check("C1 routing DEFAULT_CONFIG carries tier_shadow enabled", False, exc)

with open(os.path.join(SRC, "longrun", "util", "tracing.py"), encoding="utf-8") as fh:
    _trace_src = fh.read()
check("H1 RunTrace hooks tier_shadow.observe",
      "tier_shadow" in _trace_src and "observe" in _trace_src)
with open(os.path.join(SRC, "longrun", "model", "tier_shadow.py"), encoding="utf-8") as fh:
    _ts_src = fh.read()
check("H2 shadow module never imports a provider/router call path",
      "router_stream" not in _ts_src and "providers" not in _ts_src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
