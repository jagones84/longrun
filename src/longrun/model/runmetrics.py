#!/usr/bin/env python3
"""Per-run metrics (JAG-129E): how much a run worked.

Writes data/runs/<key>.json with: started, ended, duration_s, iterations, steps,
tokens, model, outcome, stop_reason. `human()` produces the plain-text line.
"""
import json
import os
import time

import threading

from longrun.util import paths
from longrun.util.fswrite import safe_id, write_json
from longrun.util.paths import REPO_ROOT as REPO
RUNS_DIR = os.environ.get("LONGRUN_RUNS_DIR", os.path.join(paths.DATA_DIR, "runs"))
_START = {}
_LOCK = threading.Lock()
#: Live counters of the turn IN FLIGHT (2026-12-08): `start()` writes zeros, and a
#: turn that DIES mid-work used to be closed by the error path of `httpapi` with the
#: defaults, so the operator read "turn took 8m 07s · 0 rounds · 0 steps" for a turn
#: that had run ~100 steps. `touch()` is an in-memory note (no disk write) that
#: `finish()` reads when the caller does not pass its own numbers.
_LIVE = {}


def path(key):
    return os.path.join(RUNS_DIR, safe_id(key) + ".json")


# B-4 (9f44a624a35a): the FOUR buckets the benchmark procedure names before any code is
# touched. A stop reason that is one of these is enough on its own; anything else
# falls through to the error text.
_BUDGET_STOPS = ("budget", "wall", "tokens", "max_steps", "timeout")
_MODEL_STOPS = ("empty_reply", "invalid_reply", "no_action", "unparsable",
                "model_error")
# The loop's own "I got nowhere" stops: the model did not fail and no budget was
# reached, so this is the harness losing the work — the only bucket that is a bug.
# Checked explicitly because EVERY agent turn ends with `outcome="done"`, so the
# residual could not see them (found in independent review 2026-11-05:
# `no_progress` was reported as a clean run).
_HARNESS_STOPS = ("no_progress", "stalled", "stale", "loop")

# G4 (2026-12-26): the taxonomy's THREE engineering layers a failure belongs to
# (Harness / Loop / Graph engineering). `classify_cause` stays the finer 4-bucket
# cause; `classify_layer` rolls it up into the LAYER the fix must be made in, so
# "the model drifted" (loop) stops sharing one bucket with "the topology is
# wrong" (graph). A graph signal is recognised from its own stop reason / code
# FIRST (the 4-bucket cause has no graph bucket by design); otherwise the cause
# maps 1:1. KEEP the 4 buckets — this roll-up is ADDITIVE.
_GRAPH_STOPS = ("cycle", "unknown_dep", "unreachable", "topology", "bad_plan",
                "malformed_plan", "orphan_step", "deadlock")
# A delegated EXTERNAL harness's own stop (harness/execution/external.py
# FAIL_STOP): the failure sits in the harness layer BY NAME - without this,
# the residual cause bucket would roll it up to the loop layer, blaming the
# in-process loop for a turn it never ran (review G1, 2026-12-26).
_HARNESS_LAYER_STOPS = ("external_harness",)
_CAUSE_LAYER = {"provider": "harness", "budget": "harness",
                "model": "loop", "harness": "loop"}


def classify_cause(outcome="done", stop_reason=None, error=None, code=None):
    """The ONE cause of a failed run: `provider` | `budget` | `model` | `harness`.

    `None` for a clean run. A 5xx/quota is the PROVIDER, a wall-clock/token stop
    is the BUDGET, a reply the loop could not use is the MODEL, and whatever is
    left is the HARNESS — the loop lost the work, which is the only bucket that is
    a harness bug. Reuses the classifiers that already exist (`diagnostics` codes,
    `rllm.classify_retry`) instead of a third spelling of the same rules
    ("Failure Attribution Standard", 2026-11-05: an attribution with no recorded
    counterfactual carries no attribution).
    """
    stop = str(stop_reason or "").strip().lower()
    out = str(outcome or "done").strip().lower()
    # Round 92: a turn killed by a restart is not a failure of any of the four
    # buckets — nothing about the provider, the budget, the model or the loop
    # caused it. `reconcile_stale` writes this outcome at boot.
    if out in ("user_abort", "interrupted"):
        return None
    if stop in _BUDGET_STOPS:
        return "budget"
    if stop in _MODEL_STOPS:
        return "model"
    if stop in _HARNESS_STOPS:
        return "harness"
    if str(code or "").startswith("provider."):
        return "provider"
    text = str(error or "").lower()
    if "empty message" in text or "invalid reply" in text or "no valid action" in text:
        return "model"
    if text:
        try:
            from longrun.model import rllm
            disp = rllm.classify_retry(text).get("disposition")
        except Exception:  # noqa: BLE001 — classification must never raise
            disp = None
        if disp in ("quota", "transient", "fatal", "budget"):
            return "provider"
    # The residual bucket is the HARNESS — but only when the turn actually FAILED.
    # A CLEAN turn ends with `outcome="done"` and one of the keeper's own reasons
    # (`goal_reached`, `plan_only`, `no_progress`, `blocked`, `need_input`…), so
    # keying on "the stop reason is unknown" labelled every tool-using success a
    # harness failure (found in independent review 2026-11-05).
    if out not in ("", "done", "completed", "ok", "success"):
        return "harness"
    return None


def classify_layer(cause=None, outcome="done", stop_reason=None, code=None,
                   error=None):
    """The engineering LAYER a failure sits in: `harness` | `loop` | `graph`.

    `None` for a clean run (matching `classify_cause`). This is the coarse
    roll-up of the 4-bucket cause onto the layer where the fix goes:
    `provider`/`budget` are the HARNESS (plumbing + caps), `model` and the
    residual "the loop lost the work" are the LOOP. A GRAPH failure has no
    4-bucket cause of its own — it is recognised from a topology stop reason
    or a `graph.*` / `plan.topology` code, and ONLY then. `cause` is the
    `classify_cause` result; pass it to avoid classifying twice (absent, it is
    derived here from the same inputs with the same classifier).
    """
    stop = str(stop_reason or "").strip().lower()
    cd = str(code or "").strip().lower()
    if stop in _GRAPH_STOPS or cd.startswith("graph.") or cd.startswith("plan.topology"):
        return "graph"
    if stop in _HARNESS_LAYER_STOPS:
        return "harness"
    if cause is None:
        cause = classify_cause(outcome, stop_reason, error, code)
    return _CAUSE_LAYER.get(str(cause or "").strip().lower())


def start(key, model=None):
    rec = {"key": key, "model": model, "started": round(time.time(), 3),
           "ended": None, "duration_s": None, "iterations": 0, "steps": 0,
           "tokens": 0, "outcome": "running", "stop_reason": None,
           "difficulty": None, "code": None}
    with _LOCK:
        if len(_START) > 512:
            _START.pop(next(iter(_START)), None)
        _START[key] = rec["started"]
    _write(key, rec)
    return rec


def touch(key, **fields):
    """Keep the IN-FLIGHT counters in memory for a later `finish()` (no disk write).

    Called once per loop iteration by the chat turn, so an error path that does not
    know the counters still closes the record with the REAL rounds/steps instead of
    the `start()` zeros. Best-effort: bookkeeping must never break a turn.
    """
    try:
        with _LOCK:
            if len(_LIVE) > 512:
                _LIVE.pop(next(iter(_LIVE)), None)
            rec = _LIVE.setdefault(key, {})
            rec.update({k: v for k, v in fields.items() if v is not None})
        return True
    except Exception:  # noqa: BLE001 — a counter note is never a gate
        return False


def finish(key, outcome="done", stop_reason=None, iterations=None, steps=None,
           tokens=None,
           prompt_tokens=0, completion_tokens=0, model=None, difficulty=None,
           error=None, code=None, usd=None, duration_s=None, goal_turn=None):
    """Close a run record. `duration_s` lets the CALLER own the clock.

    2026-11-15: a chat turn now prints its duration under the persisted answer, so
    the same number must feed the ledger — otherwise the summary and `data/runs/`
    could report two different times for one turn. Absent, the wall clock from
    `start()` is used (unchanged behaviour for every other caller).

    2026-12-08: `iterations`/`steps`/`tokens` default to None = "the caller does not
    know" → the value `touch()` recorded for the live turn is kept (else the record's
    own value). An error path therefore never zeroes what the turn really did.
    """
    rec = get(key)
    if not rec:
        rec = start(key)
    with _LOCK:
        live = dict(_LIVE.pop(key, {}) or {})

    def _pick(name, given):
        if given is not None:
            return int(given)
        try:
            return int(live.get(name, rec.get(name) or 0))
        except (TypeError, ValueError):
            return 0

    now = round(time.time(), 3)
    # B-4: one classified cause, always present (None = a clean run). G4: the
    # coarse layer that cause sits in, next to it (additive).
    _cause = classify_cause(outcome, stop_reason, error, code)
    rec.update({"ended": now,
                "iterations": _pick("iterations", iterations),
                "steps": _pick("steps", steps),
                "tokens": _pick("tokens", tokens),
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
                "outcome": outcome, "stop_reason": stop_reason,
                # S1 (2026-11-15): keep the RAW exit code too — the local optimizer
                # reads it as evidence (the classified `failure_cause` alone loses the
                # distinction between, e.g., a timeout and a blocked call).
                "code": code,
                "failure_cause": _cause,
                "failure_layer": classify_layer(cause=_cause, stop_reason=stop_reason,
                                                 code=code, error=error)})
    if goal_turn is not None:
        rec["goal_turn"] = bool(goal_turn)
    if usd is not None:
        # R6: the priced half of the same turn, from the cost ledger that already
        # owns it. Absent stays absent (a fake 0 would read as "free").
        try:
            rec["usd"] = round(float(usd), 6)
        except (TypeError, ValueError):
            pass
    if model:
        rec["model"] = model
    if difficulty is not None:
        rec["difficulty"] = difficulty
    with _LOCK:
        started = _START.pop(key, None) or rec.get("started") or now
    if duration_s is not None:
        try:
            rec["duration_s"] = round(float(duration_s), 1)
        except (TypeError, ValueError):
            rec["duration_s"] = round(now - float(started), 1)
    else:
        rec["duration_s"] = round(now - float(started), 1)
    _write(key, rec)
    return rec


def _write(key, rec):
    write_json(path(key), rec)


def get(key):
    try:
        with open(path(key), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def aggregate(records):
    """Latency + quality over FINISHED ledger records — DERIVED, never stored.

    The observability layer (Instagram-schema gap audit 2026-12-21, row #9)
    found every piece present but scattered: this ledger owns `duration_s`,
    `outcome` and `failure_cause` per run, yet no surface aggregated them.
    This is that aggregate, computed from the records themselves so the
    number has exactly one owner.

    Honesty rules (the ledger's own): a record still `running` is not a
    result and is excluded; success is a finished record whose classified
    cause is None — the `failure_cause` `finish()` wrote, or `classify_cause`
    applied on the spot to a legacy record that predates the field; latency
    aggregates only over records carrying a numeric `duration_s`; with no
    finished records the rate and durations are None, never fake zeros.
    """
    finished = []
    for rec in records or ():
        if not isinstance(rec, dict):
            continue
        if rec.get("outcome") == "running" or rec.get("ended") is None:
            continue
        finished.append(rec)
    durations = []
    causes = {}
    layers = {}
    successes = 0
    for rec in finished:
        cause = rec.get("failure_cause")
        if "failure_cause" not in rec:
            cause = classify_cause(rec.get("outcome"), rec.get("stop_reason"),
                                   rec.get("error"), rec.get("code"))
        if cause is None:
            successes += 1
        else:
            causes[str(cause)] = causes.get(str(cause), 0) + 1
            # G4: the coarse layer, derived from the record's own classification
            # (a legacy record is classified on the spot, like `cause` above).
            layer = rec.get("failure_layer")
            if "failure_layer" not in rec:
                layer = classify_layer(cause=cause, outcome=rec.get("outcome"),
                                       stop_reason=rec.get("stop_reason"),
                                       code=rec.get("code"), error=rec.get("error"))
            if layer:
                layers[str(layer)] = layers.get(str(layer), 0) + 1
        try:
            durations.append(float(rec["duration_s"]))
        except (KeyError, TypeError, ValueError):
            pass
    durations.sort()
    n = len(durations)
    return {
        "runs": len(finished),
        "successes": successes,
        "success_rate": (round(successes / len(finished), 4)
                         if finished else None),
        "duration_mean_s": (round(sum(durations) / n, 3) if n else None),
        "duration_median_s": (round(durations[n // 2], 3) if n % 2 == 1
                              else round((durations[n // 2 - 1]
                                          + durations[n // 2]) / 2, 3)
                              if n else None),
        "failure_causes": causes,
        "failure_layers": layers,
    }


def observability(limit=50):
    """`aggregate` over the most recent ledgers on disk. Never raises."""
    try:
        names = [n for n in os.listdir(RUNS_DIR) if n.endswith(".json")]
        names.sort(key=lambda n: os.path.getmtime(os.path.join(RUNS_DIR, n)),
                   reverse=True)
        records = [get(n[:-5]) for n in names[:max(1, int(limit))]]
        return aggregate([r for r in records if isinstance(r, dict)])
    except Exception:  # noqa: BLE001 — a status block must never break status
        return aggregate([])


def reconcile_stale(before=None, outcome="interrupted",
                    stop_reason="interrupted-by-restart"):
    """Close the records of turns a restart killed (round 92).

    `start()` writes `outcome: "running"` and only `finish()` replaces it, so a
    process killed mid-turn leaves that row for ever — measured 2026-11-18: 19 of
    141 records, the oldest 45 days old. The harness record
    (`harness/record.py:258`) and `self.info` read this outcome, so those phantom
    turns were reported as still running. The `runs` table already has this sweep
    (`tracing.reconcile_orphans`, called at boot); the metrics ledger did not.

    `before` is the boot clock: a record STARTED after it belongs to a turn this
    process did not orphan and is never touched. Unreadable files are skipped,
    `ended` stays None (the real end is unknown), and a second call is a no-op.
    Returns {"closed": <n>, "keys": [...]}.
    """
    cut = time.time() if before is None else float(before)
    closed, keys = 0, []
    try:
        names = [n for n in os.listdir(RUNS_DIR) if n.endswith(".json")]
    except OSError:
        return {"closed": 0, "keys": []}
    for name in names:
        key = name[:-5]
        rec = get(key)
        if not isinstance(rec, dict) or rec.get("outcome") != "running":
            continue
        try:
            started = float(rec.get("started"))
        except (TypeError, ValueError):
            started = 0.0
        if started >= cut:
            continue
        rec["outcome"] = outcome
        rec["stop_reason"] = stop_reason
        rec["failure_cause"] = classify_cause(outcome, stop_reason)
        rec["failure_layer"] = classify_layer(outcome=outcome, stop_reason=stop_reason)
        _write(key, rec)
        closed += 1
        keys.append(key)
    return {"closed": closed, "keys": sorted(keys)}
