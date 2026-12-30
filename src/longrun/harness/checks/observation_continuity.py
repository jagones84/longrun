#!/usr/bin/env python3
"""Observation continuity — a failed observation step aborts the run, never a corrupted picture.

Source: Mastra Observational Memory (2026) and Anthropic Claude Managed Agents
"Dreaming" (2026). Mastra's harness replaces lossy compaction with an append-only,
dated observation log produced by a background Observer and a Reflector that
condenses the log past a token threshold. Two properties the frontier states as
hard requirements — and that a harness which merely compacts does not hold:

  * **append-only and dated**: observations are added, never rewritten in place,
    and each carries a date, so the log records what happened as it happened
    rather than a one-time summary of what remained.
  * **fail-closed**: "if, for any reason, the observer or the buffering step
    fails, the harness aborts the run rather than continuing on a corrupted
    picture of the session" — the frontier refuses to trade correctness for
    uptime, because a thinner picture is indistinguishable from a good one.

Longrun runs a two-stage context pipeline (`model/context_engine.py`) and a batch
dreaming pass (`memory/dreaming_runner.py`), but neither records whether a failed
observation step ABORTED or silently continued on a partial picture: a compaction
that returns a thinner summary is indistinguishable from a good one. This module
is the missing measurement — a caller-supplied record of an observation pipeline
in, a deterministic verdict out.

  * `append_only(entries)` — the log is append-only and dated, or it was rewritten.
  * `continuity(record)`   — did a failed observer/buffer step abort the run, or did
                             the run continue on a corrupted picture?
  * `audit(record)`        — the continuity verdict over the whole record.
  * `advise(profile)`      — map a harness profile onto the continuity it lacks.

Pure: dicts/lists in, findings out; inputs never mutated; never raises.
"""
from __future__ import annotations

FORMAT = "longrun-observation-continuity/1"

VERDICTS = ("continuous", "aborted-as-required", "continued-on-corrupted-picture",
            "log-rewritten", "insufficient-data")

#: The observation-pipeline steps the record may report as failed. A `False` on any
#: of these is a failed step; the name before `_ok` is what the verdict reports.
_STEP_FLAGS = ("observer_ok", "buffer_ok", "reflector_ok", "summarizer_ok")


def _text(value):
    try:
        return str(value or "").strip()
    except Exception:
        return ""


def _entries(record):
    # A list passed straight in IS the log; anything else non-dict has none.
    if isinstance(record, list):
        return [r for r in record if isinstance(r, dict)]
    rec = record if isinstance(record, dict) else {}
    for key in ("observation_log", "observations", "entries"):
        rows = rec.get(key)
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict)]
    return []


def _date(entry):
    return (_text(entry.get("date")) or _text(entry.get("ts"))
            or _text(entry.get("observed_at")) or _text(entry.get("reflected_at")))


def _date_key(value):
    """A comparable instant for ordering, or the raw string when unparseable.

    Lexicographic comparison misorders mixed forms ('9' > '10') and ignores
    offsets, so a dated log was judged rewritten on a format difference alone.
    """
    s = _text(value)
    num = None
    try:
        num = float(s)
    except Exception:  # noqa: BLE001 — a date string is the common case
        num = None
    if num is not None:
        return (1, num, "")
    try:
        from datetime import datetime
        iso = s.replace("Z", "+00:00")
        d = datetime.fromisoformat(iso)
        if d.tzinfo is not None:
            d = d.astimezone().replace(tzinfo=None)
        return (1, d.timestamp(), "")
    except Exception:  # noqa: BLE001 — fall back to the string order
        return (0, 0.0, s)


def append_only(entries):
    """The observation log is appended, never rewritten in place, and every entry is dated.

    A dated entry EARLIER than its predecessor, or a repeated id, is the signature
    of a rewrite: the log no longer records what happened as it happened.
    """
    if isinstance(entries, dict):
        entries = [entries]
    rows = [e for e in (entries or []) if isinstance(e, dict)]
    findings = []
    prev = None
    seen = set()
    for i, e in enumerate(rows):
        oid = _text(e.get("id")) or _text(e.get("key"))
        d = _date(e)
        if not d:
            findings.append({"kind": "undated-observation", "index": i,
                             "why": "an observation with no date cannot be placed in the "
                                    "record of what happened"})
        elif prev is not None and _date_key(d) < _date_key(prev):
            findings.append({"kind": "rewrite-out-of-order", "index": i, "date": d,
                             "why": "a dated entry earlier than its predecessor means the "
                                    "log was rewritten, not appended"})
        if d:
            prev = d
        if oid:
            if oid in seen:
                findings.append({"kind": "duplicate-id", "index": i, "id": oid,
                                 "why": "the same observation id twice: an append-only log "
                                        "has unique ids"})
            seen.add(oid)
    return {"format": FORMAT, "entries": len(rows), "findings": findings}


def _failed_steps(record):
    rec = record if isinstance(record, dict) else {}
    failed = [flag[:-3] for flag in _STEP_FLAGS if rec.get(flag) is False]
    names = rec.get("failed_steps")
    if isinstance(names, str):
        names = [names]   # a bare string is ONE step, never its characters
    for name in names or []:
        name = _text(name)
        if name and name not in failed:
            failed.append(name)
    return failed


def continuity(record):
    """Did a failed observation step abort the run, or did the run continue anyway?

    * `continuous` — no pipeline step failed; the observation log carried the run.
    * `aborted-as-required` — a step failed AND the record says the run aborted.
    * `continued-on-corrupted-picture` — a step failed and the run did NOT abort:
      the failure the frontier refuses, because a thinner picture looks like a good one.
    """
    rec = record if isinstance(record, dict) else {}
    failed = _failed_steps(rec)
    if not failed:
        verdict = "continuous"
    elif rec.get("aborted") is True:
        verdict = "aborted-as-required"
    else:
        verdict = "continued-on-corrupted-picture"
    return {"format": FORMAT, "verdict": verdict, "failed_steps": failed,
            "aborted": rec.get("aborted") is True}


def audit(record):
    """The continuity verdict over the whole record.

    A failed step the run did not abort on is `continued-on-corrupted-picture` and
    dominates every other finding. A log that was rewritten in place is
    `log-rewritten`. A record with neither a log nor a reported step is
    `insufficient-data` — never a silent green.
    """
    rec = record if isinstance(record, dict) else {}
    entries = _entries(record if isinstance(record, (dict, list)) else {})
    ao = append_only(entries)
    cont = continuity(rec)
    findings = list(ao["findings"])
    if cont["verdict"] == "continued-on-corrupted-picture":
        findings.append({"kind": "continued-on-corrupted-picture",
                         "why": "an observation step failed and the run continued anyway; a "
                                "thinner picture of the session is indistinguishable from a "
                                "good one, so resume only from a verified log or abort"})
    if not entries and not cont["failed_steps"]:
        return {"format": FORMAT, "verdict": "insufficient-data", "entries": 0,
                "failed_steps": [], "findings": [
                    {"kind": "no-log",
                     "why": "an observation-continuity check needs the observation log"}]}
    if cont["verdict"] == "continued-on-corrupted-picture":
        verdict = "continued-on-corrupted-picture"
    elif ao["findings"]:
        verdict = "log-rewritten"
    elif cont["verdict"] == "aborted-as-required":
        verdict = "aborted-as-required"
    else:
        verdict = "continuous"
    return {"format": FORMAT, "verdict": verdict, "entries": len(entries),
            "failed_steps": cont["failed_steps"], "findings": findings}


def advise(profile):
    """Map a harness profile onto the continuity it lacks.

    Each required key is a property the frontier shows a harness needs before its
    long-running session can survive a failed observation step.
    """
    prof = profile if isinstance(profile, dict) else {}
    have = {str(k) for k, v in prof.items() if v}
    findings = []
    checks = (
        ("append_only_log", "no-append-only",
         "keep an append-only observation log; a rewrite in place loses what happened "
         "as it happened"),
        ("observations_dated", "no-dates",
         "date each observation, or it cannot be placed in the record — temporal "
         "reasoning is the hardest case"),
        ("traces_observations_to_source", "no-source",
         "each observation names its archived source, so a resumed run can verify it"),
        ("aborts_on_failed_observer", "no-abort",
         "a failed observer/buffer step must ABORT the run, never continue on a "
         "corrupted picture"),
        ("resumes_from_log", "no-resume",
         "a resumed run reconstructs from the observation log, not from a rewritten "
         "summary"),
    )
    for key, kind, why in checks:
        if key not in have:
            findings.append({"kind": kind, "why": why})
    return {"format": FORMAT, "findings": findings}
