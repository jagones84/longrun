#!/usr/bin/env python3
"""After-stage governance — output guardrail on a turn's final answer.

Gap 4 of the per-concept audit: governance.decide() carried the guardrail
`stage` (before / before_tool / after) but never interpreted `after`, and
answer_grounding.audit() was evaluation-only — nothing in the running app
imported it, so a fabricated final answer riding on good retrieval shipped
unchecked.

This module is the runtime half:

  * the EVALUATOR is answer_grounding.audit(): the turn's final answer is
    judged claim-by-claim against the retrieved hits the turn already had
    (ctx_stats["memories"] on the chat path);
  * the VERDICT is recorded through governance.decide(stage="after") over a
    one-action ontology (`deliver_answer` requires the `answer-grounded`
    obligation), so an after-stage record has exactly the shape of a
    before_tool decision: {format, decision, action, stage, why, missing,
    recoverable} plus the grounding detail and the enforcement mode;
  * ENFORCEMENT is config-driven (`runtime.after_stage_mode` in
    config/tools.yaml; see `resolve_mode` for the exact chain — the live
    agent.py call site passes no cfg, so in production the chain is
    LONGRUN_AFTER_STAGE_MODE -> tools.yaml -> default):

      off      — no evaluation happens at all;
      log-only — DEFAULT: the verdict is recorded, the answer is delivered
                 byte-identical to the pre-guardrail behaviour;
      block    — only when explicitly configured: a `forbidden` verdict
                 replaces the answer with a flag text naming the verdict.

    What `block` replacement does and does NOT reach (stated exactly, so
    nobody over-reads it): the replacement applies ONLY to the content
    this function returns, which is what the caller then persists and
    returns. On a STREAMED turn the answer's deltas have already been
    emitted to the client before this stage runs, so the original text
    has already been shown and cannot be recalled; and the model-facing
    transcript (the session history the model reads on later turns)
    keeps the ORIGINAL text — only the persisted/returned content is
    replaced. Block mode is therefore a record/return-time replacement,
    not an erasure of what was streamed or of what the model saw.

Safety contract (this guardrail must never break a live turn):
  * a turn with NO retrieved hits is a clean SKIP — recorded as
    decision="skipped" / why="no-evidence: ..." — never a crash, never a
    block (with no evidence there is nothing to ground against, and
    answer_grounding would score every claim unsupported);
  * ANY exception inside the after-stage path fails OPEN: the original
    answer is delivered and the failure is recorded as decision="error".

The grounding threshold is answer_grounding.GROUNDED_THRESHOLD, reused —
never re-declared here.

SHADOW (Jev pilot, 2026-12-21, operator-approved, shadow-only): when
`runtime.after_stage_shadow` is on (the default), the SAME claims are also
scored by a small LOCAL decision model (`harness/after_stage_shadow.py`:
embedding cosine per claim against the hits, on the MiniLM embedder the
memory already loads — no network, no API spend, no downloads) and the
shadow verdict is attached to the record as `rec["shadow"]`, next to the
grounding verdict, so agreement can be measured. The shadow NEVER feeds
the decision, the blocking or the delivered answer — in every mode,
including `block` — and any shadow failure is recorded on the record and
otherwise ignored (fail-open, like the rest of this stage).
"""
from __future__ import annotations

import os

from longrun.harness import answer_grounding, governance

#: Enforcement modes for the after stage, in increasing strength.
MODES = ("off", "log-only", "block")
DEFAULT_MODE = "log-only"

#: The one action the after stage judges: delivering the turn's final answer.
ACTION = "deliver_answer"
#: The obligation a grounded answer satisfies.
OBLIGATION = "answer-grounded"

#: Ontology for the after-stage decision. `deliver_answer` requires the
#: grounding obligation and the obligation is NOT recoverable at this stage
#: (the answer already exists; there is nothing to replan), so an ungrounded
#: answer decides `forbidden` and a grounded one `ready` — decide()'s own
#: vocabulary, no new outcomes.
ONTOLOGY = {ACTION: {"requires": [OBLIGATION]}, "recoverable": []}

#: Replacement text when block mode stops an answer. It names the stage and
#: the governance decision so the operator can see WHY nothing was delivered.
BLOCKED_TEXT = (
    "⚠ The persisted/returned answer was replaced by the after-stage "
    "guardrail (governance decision: forbidden, stage: after): its claims "
    "are not carried by the evidence retrieved for this turn (%s). "
    "If this turn was streamed, the original text was already shown as "
    "deltas and remains in the model-facing transcript — this flag "
    "replaces only the stored/returned content. "
    "Ask me to continue and I will re-check the sources before answering."
)


def resolve_mode(cfg=None):
    """The after-stage enforcement mode.

    Priority: an explicit `cfg` dict, WHEN a caller passes one ->
    `LONGRUN_AFTER_STAGE_MODE` (tests / one-off run) -> the
    `runtime.after_stage_mode` of config/tools.yaml -> DEFAULT_MODE.
    The live call site (agent.py) passes NO cfg — `resolve_mode()` — so
    in production the explicit-cfg step simply does not occur and the
    effective chain is env -> tools.yaml -> default; the cfg parameter
    exists for tests and for any future caller that carries a runtime
    block. An unknown value at any level falls back to DEFAULT_MODE
    (log-only): a typo must never silently become `block`, and never
    disable the recording either. A config read must never break a turn.
    """
    try:
        if isinstance(cfg, dict) and cfg.get("after_stage_mode") is not None:
            value = str(cfg["after_stage_mode"]).strip().lower()
            return value if value in MODES else DEFAULT_MODE
        env = os.environ.get("LONGRUN_AFTER_STAGE_MODE")
        if env not in (None, ""):
            value = str(env).strip().lower()
            return value if value in MODES else DEFAULT_MODE
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("after_stage_mode")
        if got is not None:
            value = str(got).strip().lower()
            return value if value in MODES else DEFAULT_MODE
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return DEFAULT_MODE


#: Shadow modes: the scorer only ever logs, so the vocabulary is binary.
SHADOW_MODES = ("off", "on")
DEFAULT_SHADOW = "on"


def resolve_shadow(cfg=None):
    """Whether the shadow scorer runs. Mirrors `resolve_mode`'s chain:
    explicit `cfg` dict (`after_stage_shadow`) -> env
    `LONGRUN_AFTER_STAGE_SHADOW` -> `runtime.after_stage_shadow` of
    config/tools.yaml -> DEFAULT_SHADOW ("on": like log-only, the pilot
    default is to record). An unknown value falls back to "on" — the
    shadow cannot affect delivery, so a typo may never silently disable
    the measurement either."""
    try:
        if isinstance(cfg, dict) and cfg.get("after_stage_shadow") is not None:
            got0 = cfg["after_stage_shadow"]
            if isinstance(got0, bool):
                return "on" if got0 else "off"
            value = str(got0).strip().lower()
            return value if value in SHADOW_MODES else DEFAULT_SHADOW
        env = os.environ.get("LONGRUN_AFTER_STAGE_SHADOW")
        if env not in (None, ""):
            value = str(env).strip().lower()
            return value if value in SHADOW_MODES else DEFAULT_SHADOW
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("after_stage_shadow")
        if got is not None:
            if isinstance(got, bool):  # a bare YAML on/off arrives as a bool
                return "on" if got else "off"
            value = str(got).strip().lower()
            return value if value in SHADOW_MODES else DEFAULT_SHADOW
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return DEFAULT_SHADOW


def _emit(record, rec):
    """Hand `rec` to the record callback; a recorder must never break a turn."""
    if record is None:
        return
    try:
        record(rec)
    except Exception:  # noqa: BLE001 — recording is best-effort by contract
        pass


def evaluate(answer, hits, mode=None, cfg=None, audit_fn=None, decide_fn=None,
             record=None, shadow_fn=None):
    """Run the after stage over one final answer. Returns (delivered, record).

    `answer` is the turn's final text; `hits` are the retrieved hits already
    available in the turn's context (dicts with `content`/`text`, or plain
    strings). `record` is an optional callable receiving the one record dict
    (the governance surface); the same dict is also returned. With mode
    `off` nothing is evaluated or recorded and the record is None.

    Fail-open: any exception from the evaluator or the decision is caught,
    recorded as decision="error", and the ORIGINAL answer is returned.
    """
    mode = mode if mode in MODES else resolve_mode(cfg)
    if mode == "off":
        return answer, None
    if not hits:
        rec = {"format": governance.FORMAT, "decision": "skipped",
               "action": ACTION, "stage": "after",
               "why": "no-evidence: this turn retrieved no hits to ground "
                      "the answer against",
               "missing": [], "recoverable": False,
               "mode": mode, "grounding": None}
        _emit(record, rec)
        return answer, rec
    audit_fn = audit_fn or answer_grounding.audit
    decide_fn = decide_fn or governance.decide
    try:
        audit = audit_fn({"hits": list(hits), "answer": answer})
        state = {"done": [OBLIGATION] if audit.get("grounded") else []}
        decision = decide_fn({"action": ACTION}, ONTOLOGY, state, stage="after")
        rec = dict(decision)
        rec["mode"] = mode
        rec["grounding"] = {
            "format": audit.get("format"),
            "verdict": audit.get("verdict"),
            "grounded": bool(audit.get("grounded")),
            "score": audit.get("score"),
            "threshold": audit.get("threshold",
                                   answer_grounding.GROUNDED_THRESHOLD),
            "supported": audit.get("supported"),
            "total": audit.get("total"),
        }
        # SHADOW: score the same claims with the local decision model and
        # attach the verdict NEXT TO the grounding one. Nested fail-open:
        # a shadow failure is recorded on the record and can never reach
        # the decision, the blocking or the delivered answer.
        if resolve_shadow(cfg) == "on":
            try:
                if shadow_fn is None:
                    from longrun.harness import after_stage_shadow
                    shadow_fn = after_stage_shadow.score
                rec["shadow"] = shadow_fn(answer, list(hits))
            except Exception as exc:  # noqa: BLE001 — shadow is fail-open
                rec["shadow"] = {
                    "format": "longrun-after-stage-shadow/1",
                    "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    except Exception as exc:  # noqa: BLE001 — fail OPEN, by contract above
        rec = {"format": governance.FORMAT, "decision": "error",
               "action": ACTION, "stage": "after",
               "why": "after-stage evaluation failed (%s: %s); answer "
                      "delivered unchecked"
                      % (type(exc).__name__, str(exc)[:200]),
               "missing": [], "recoverable": False,
               "mode": mode, "grounding": None}
        _emit(record, rec)
        return answer, rec
    _emit(record, rec)
    if mode == "block" and rec.get("decision") == "forbidden":
        detail = "grounding score %s against threshold %s" % (
            rec["grounding"].get("score"), rec["grounding"].get("threshold"))
        return BLOCKED_TEXT % detail, rec
    return answer, rec
