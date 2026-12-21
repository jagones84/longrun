#!/usr/bin/env python3
"""Tier SHADOW — a local Jev-like CHOICE of difficulty tier, logged only.

The Jev pilot's decision point (operator, 2026-12-21): not a gate on
answers, but the CHOICE `routing.difficulty_routing` would make if it
were enabled — which difficulty tier (cheap / standard / strong) should
a task start on. `difficulty_routing` ships OFF with no live caller, so
nothing in production makes that choice today; this module shadows it.

The scorer is the operator's LOCAL jevlike clone
(`~/Repositories/third-parties/jevlike`, vinnylarouge/jevlike: an
option-attention head — context + N options in, one probability per
option out, one forward pass), trained on longrun's OWN recorded run
history (see `scripts/train_tier_shadow.py` for the label construction
and its honesty caveats). It runs locally on CPU: zero paid APIs, zero
marginal cost, no downloads (the tiny encoder is trained from scratch;
its checkpoint lives in the data home, never in the repo).

SHADOW ONLY, by contract:
  * `observe()` is called from `util/tracing.RunTrace` — the one place
    that knows a run's goal and model before its first call — and emits
    ONE `routing.tier_shadow` event: the shadow tier next to the tier
    routing actually used. Nothing reads the record to decide anything;
    the function returns it for tests and logging only.
  * Fail-open: disabled, no checkpoint, jevlike unavailable, or ANY
    exception -> the shadow is absent (None) and the run is untouched.
  * The module imports nothing from the provider/router call path: it
    cannot spend money even by accident.

Config: the DECISION ROLE — `roles.decision.model` of the routing
config, resolved by `model/decision_source.py` (the one model list;
Settings ▸ Models edits it). A `jevlike:<checkpoint>` ref makes THIS
scorer the source (empty checkpoint = `<data home>/tier_shadow/model.pt`,
the same DATA_DIR convention as the costs ledger; the code clone is
`decision.jevlike_path`); a chat/embedding ref is served by
decision_source's choice factory instead. NO decision role = the
shadow is ABSENT, whatever the code defaults say — the defaults below
(`routing.DEFAULT_CONFIG`'s `tier_shadow` block) only shape an explicit
cfg dict. Env `LONGRUN_TIER_SHADOW=off` disables outright.
"""
from __future__ import annotations

import os
import time

FORMAT = "longrun-tier-shadow/1"

#: The choice set, ordered cheapest -> strongest. jevlike's options, in
#: this order, are the strings themselves.
TIERS = ("cheap", "standard", "strong")

_DEFAULTS = {"enabled": True, "checkpoint": "", "jevlike_path": ""}

_STATE = {"loaded": False, "unavailable": False, "model": None,
          "collator": None, "device": None}


def tier_of_model(ref):
    """The tier a recorded model ref belongs to — ONE derivation, used
    by the training-data builder and by `observe()` alike.

    cheap    — the flash-class workhorses and any `:free` ref;
    standard — the mid flash tier (GLM flash, contributor spark);
    strong   — the frontier working models (Ember family, Spark,
               DeepSeek Pro, local DGX refs);
    None     — an unknown ref: no tier is guessed, ever.
    """
    m = str(ref or "").strip().lower()
    if not m:
        return None
    if m.endswith(":free") or "deepseek-flash" in m or "deepseek-v4.1-flash" in m:
        return "cheap"
    if "glm-5.3" in m or "spark-1.3-contributor" in m:
        return "standard"
    known_strong = ("muse-ember", "muse-spark-1.3", "deepseek-v4-pro",
                    "qwen4", "dgx:")
    if any(k in m for k in known_strong):
        return "strong"
    return None


def _cfg(cfg=None):
    """Effective tier_shadow config: explicit cfg -> DECISION ROLE ->
    defaults. Never raises (a config hiccup disables nothing loudly —
    it just leaves the defaults, and `observe` still fails open).

    Live path (no explicit cfg): the config is DERIVED from the resolved
    decision source (`model/decision_source.resolve`). No source (role
    unset or `decision.enabled` false) -> the shadow is absent
    (enabled=False), even though the code defaults say enabled: the
    role is the live source of truth, the defaults only shape an
    explicit cfg dict (tests, the training script).
    """
    out = dict(_DEFAULTS)
    try:
        if isinstance(cfg, dict):
            out.update({k: v for k, v in cfg.items() if v is not None})
            return out
        from longrun.model import decision_source
        src = decision_source.resolve()
        if src is None:
            out["enabled"] = False
            return out
        out["_source"] = src
        if src.get("kind") == "jevlike":
            out["checkpoint"] = src.get("checkpoint") or ""
            out["jevlike_path"] = src.get("jevlike_path") or ""
    except Exception:  # noqa: BLE001 — config must never break a run
        pass
    return out


def _enabled(cfg):
    if str(os.environ.get("LONGRUN_TIER_SHADOW") or "").strip().lower() == "off":
        return False
    return bool(cfg.get("enabled", True))


def _checkpoint_path(cfg):
    path = str(cfg.get("checkpoint") or "").strip()
    if path:
        return os.path.expanduser(path)
    from longrun.util.paths import DATA_DIR
    return os.path.join(DATA_DIR, "tier_shadow", "model.pt")


def _jevlike_path(cfg):
    path = str(cfg.get("jevlike_path") or "").strip()
    return os.path.expanduser(path) if path else os.path.expanduser(
        "~/Repositories/third-parties/jevlike")


def _load_predictor(cfg):
    """Load the jevlike checkpoint ONCE (CPU). None when unavailable."""
    if _STATE["loaded"]:
        return _STATE["model"] is not None
    _STATE["loaded"] = True
    try:
        import sys
        path = _checkpoint_path(cfg)
        if not os.path.isfile(path):
            _STATE["unavailable"] = True
            return False
        root = _jevlike_path(cfg)
        if root not in sys.path:
            sys.path.insert(0, root)
        import torch  # noqa: F401 — jevlike's own dependency
        from jevlike.model import load_checkpoint, select_device
        device = select_device("cpu")
        model, collator, _config = load_checkpoint(path, device)
        model.eval()
        _STATE.update(model=model, collator=collator, device=device)
        return True
    except Exception:  # noqa: BLE001 — shadow is fail-open by contract
        _STATE["unavailable"] = True
        return False


def jevlike_probs(text, options, cfg=None):
    """Probabilities over `options` from the loaded jevlike checkpoint.

    The PUBLIC face of the predictor state above: `decision_source`
    serves a jevlike decision ref for ANY option set through here, so
    no other module reaches into `_STATE`/`_load_predictor`. None when
    the checkpoint is unavailable (fail-open, like everything here).
    """
    if not _load_predictor(cfg if isinstance(cfg, dict) else {}):
        return None
    import torch
    from jevlike.data import ChoiceExample
    batch = _STATE["collator"]([ChoiceExample(str(text), list(options), 0)])
    batch = {k: v.to(_STATE["device"]) for k, v in batch.items()}
    with torch.no_grad():
        probs = _STATE["model"](batch).softmax(-1)[0]
    return [round(float(p), 6) for p in probs[:len(options)].tolist()]


def _jevlike_predict(cfg):
    """A predict_fn(text) -> [p_cheap, p_standard, p_strong] via jevlike."""
    if not _load_predictor(cfg):
        return None

    def _predict(text):
        return jevlike_probs(text, TIERS, cfg)

    return _predict


def observe(goal, model, run_id=None, session=None, cfg=None,
            predict_fn=None, emit_fn=None):
    """Log the shadow tier choice for one starting run. Returns the
    record, or None when the shadow is absent. NEVER raises, NEVER
    influences the run: the caller ignores the return value.

    Record: {format, run_id, session, shadow_tier, probabilities,
    actual_tier, actual_model, agree, latency_ms}.
    """
    started = time.perf_counter()
    try:
        cfg = _cfg(cfg)
        if not _enabled(cfg):
            return None
        text = str(goal or "").strip()
        if not text:
            return None
        if predict_fn is None:
            src = cfg.get("_source") if isinstance(cfg, dict) else None
            if src and src.get("kind") in ("chat", "embedding"):
                # The decision source is not jevlike: its choice factory
                # serves the tier choice (judge pick / embedding cosine).
                from longrun.model import decision_source
                predict_fn = decision_source.choice_predict(TIERS, src=src)
            else:
                predict_fn = _jevlike_predict(cfg)
            if predict_fn is None:
                return None
        probs = [float(p) for p in predict_fn(text)]
        if len(probs) != len(TIERS):
            return None
        best = max(range(len(TIERS)), key=lambda i: probs[i])
        actual = tier_of_model(model)
        rec = {"format": FORMAT,
               "decision_ref": (cfg.get("_source") or {}).get("ref"),
               "run_id": run_id, "session": session,
               "shadow_tier": TIERS[best],
               "probabilities": [round(p, 6) for p in probs],
               "actual_tier": actual, "actual_model": model,
               "agree": (actual is not None and TIERS[best] == actual),
               "latency_ms": round((time.perf_counter() - started) * 1000.0, 2)}
        if emit_fn is None:
            from longrun.core import events as _events
            emit_fn = lambda kind, data: _events.publish(kind, **data)  # noqa: E731
        emit_fn("routing.tier_shadow", rec)
        return rec
    except Exception:  # noqa: BLE001 — shadow is fail-open by contract
        return None
