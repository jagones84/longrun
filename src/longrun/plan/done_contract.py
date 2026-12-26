"""Done contract — the ONE declared read of the three "done" notions (G5).

Longrun decides a run/turn is done in THREE independent places:

- ``acceptance``  (``agent.acceptance``)  deterministic predicates over the trace
- ``turn_verify`` (``plan.turn_verify``)  an INDEPENDENT model reads request vs reply
- ``keepgoing``   (``plan.keepgoing``)    the loop's own continue/stop judge

They live in different modules and are consumed in different places, so nobody
can answer "what does 'done' mean for THIS turn?" in one place. This module is
that ONE place, and it is READ-ONLY and ADDITIVE:

- ``status()``   declares which layers apply and where each is read from.
- ``assemble()`` merges verdicts a caller ALREADY holds into one shape.
- ``done()``     reads the derived verdict — a convenience, never a gate.

Nothing in the run loop imports this module, so it changes no behaviour: it
does NOT decide when a run closes or retries. A stronger, binding accept gate
is deliberately out of scope (needs an explicit operator order).

Exposed read-only at ``GET /api/done-contract``.
"""

#: The three layers, in PRIORITY order (deterministic first, model last).
LAYERS = ("acceptance", "turn_verify", "keepgoing")

#: Where each layer actually lives — the source of truth this module reads.
SOURCES = {
    "acceptance": "longrun.agent.acceptance",
    "turn_verify": "longrun.plan.turn_verify",
    "keepgoing": "longrun.plan.keepgoing",
}

#: What each layer answers, in one plain question.
QUESTIONS = {
    "acceptance": "do the declared predicates hold on the run's trace?",
    "turn_verify": "did the reply actually answer the operator's request?",
    "keepgoing": "must the loop keep working (an open step remains)?",
}

#: The config section each configurable layer reads (acceptance has none).
CONFIG_SECTIONS = {
    "acceptance": None,
    "turn_verify": "turn_verify",
    "keepgoing": "runtime",
}

#: The boolean that switches each configurable layer on, and its default.
ENABLED_KEYS = {
    "acceptance": (None, True),          # always available (caller-supplied)
    "turn_verify": ("enabled", True),
    "keepgoing": ("autocontinue", True),
}


def _section(name, defaults, override):
    """Read ONE config section (merged over defaults), never raising."""
    try:
        from longrun.tools import registry
        return registry.section_config(name, defaults, override) or {}
    except Exception:  # noqa: BLE001 — a broken config falls back to defaults
        return dict(defaults)


def status(override=None):
    """Declare the three layers and whether each is enabled right now.

    `override` (optional) maps a config section to a partial block, so a caller
    can ask "would this layer apply IF the config said X?" without touching
    disk. Returns ``{"layers": [...], "any_enabled": bool}``.
    """
    ov = override if isinstance(override, dict) else {}
    layers = []
    for name in LAYERS:
        key, default = ENABLED_KEYS[name]
        section = CONFIG_SECTIONS[name]
        if section is None:
            enabled = True
        else:
            enabled = bool(
                _section(section, {key: default}, ov.get(section)).get(key, default)
            )
        layers.append({
            "name": name,
            "module": SOURCES[name],
            "config": section,
            "question": QUESTIONS[name],
            "enabled": enabled,
        })
    return {"layers": layers, "any_enabled": any(l["enabled"] for l in layers)}


def _norm_acceptance(verdict):
    if verdict is None:
        return {"present": False, "ok": None, "n": 0}
    preds = verdict if isinstance(verdict, dict) else {}
    if not preds:
        # An EMPTY verdict holds no predicates: it is not evidence of done -
        # a vacuous all_hold would derive done=True from nothing at all.
        return {"present": False, "ok": None, "n": 0}
    try:
        from longrun.agent import acceptance as _acc
        ok = bool(_acc.all_hold(preds))
    except Exception:  # noqa: BLE001 — mirror all_hold: every predicate holds
        ok = all(bool(d.get("holds")) if isinstance(d, dict) else False
                 for d in preds.values())
    return {"present": True, "ok": ok, "n": len(preds)}


def _norm_turn_verify(verdict):
    if not isinstance(verdict, dict):
        return {"present": False, "complete": None, "missing": []}
    return {"present": True, "complete": bool(verdict.get("ok")),
            "missing": list(verdict.get("missing") or [])}


def _norm_keepgoing(verdict):
    if not isinstance(verdict, dict):
        return {"present": False, "continue": None, "reason": None}
    return {"present": True, "continue": bool(verdict.get("continue")),
            "reason": verdict.get("reason")}


def _derive_done(layers):
    """True only when EVERY present layer says done; None when none is present."""
    if not any(l["present"] for l in layers.values()):
        return None
    if layers["acceptance"]["present"] and layers["acceptance"]["ok"] is False:
        return False
    if layers["turn_verify"]["present"] and layers["turn_verify"]["complete"] is False:
        return False
    if layers["keepgoing"]["present"] and layers["keepgoing"]["continue"] is True:
        return False
    return True


def assemble(acceptance=None, turn_verify=None, keepgoing=None):
    """Merge the three verdicts a caller already holds into ONE shape.

    Each verdict keeps its own native shape (acceptance = `check_predicates`
    output, turn_verify = `{ok, missing}`, keepgoing = `{continue, reason}`);
    this only NORMALISES and derives `done`. Read-only, decides nothing.
    Enablement is NOT consulted here - that is `status()`'s job; assemble
    merges exactly the verdicts the caller chose to hold.
    """
    layers = {
        "acceptance": _norm_acceptance(acceptance),
        "turn_verify": _norm_turn_verify(turn_verify),
        "keepgoing": _norm_keepgoing(keepgoing),
    }
    return {"layers": layers, "done": _derive_done(layers)}


def done(contract):
    """The derived verdict of an `assemble()` result (None when unknown)."""
    if isinstance(contract, dict):
        return contract.get("done")
    return None
